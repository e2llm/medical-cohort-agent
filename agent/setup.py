#!/usr/bin/env python3
"""Provision the cohort demo on Elastic Stack 9.6."""

import argparse
from dataclasses import dataclass, field
from ipaddress import ip_address
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import NamedTemporaryFile
import time
from urllib.parse import urlsplit

from dotenv import dotenv_values, load_dotenv
import requests
import yaml

ROOT = Path(__file__).resolve().parents[1]
AGENT_ID = "medical-data-agent"
WORKFLOW_PATH = ROOT / "workflow" / "build_cohort.yaml"
WORKFLOW_ID = "workflow-build-patient-cohort"
DEFAULT_CHAT_MODEL = "gpt-6.1-terra"
TOOL_IDS = [
    "platform.core.execute_esql",
    "platform.core.generate_esql",
    "platform.core.list_indices",
    "platform.core.get_index_mapping",
    "platform.core.search",
]
WORKFLOW_DESCRIPTION = (
    "Builds a normalized patient cohort using discovered source fields and structured eligibility "
    "criteria. When semantic matching is enabled, search_text is the research question in the "
    "source language and can retrieve probable matches. Returns cohort counts and source breakdowns."
)
HEADERS = {"kbn-xsrf": "true", "Content-Type": "application/json"}
ID_PATTERN = re.compile(r"[a-z][a-z0-9_-]{0,99}")
SOURCE_INDEX_PATTERN = re.compile(r"medical_[a-z0-9][a-z0-9_-]{0,246}")


class SetupError(RuntimeError):
    pass


@dataclass(frozen=True)
class Endpoint:
    task: str
    id: str
    url: str
    model: str
    api_key: str = field(repr=False)
    dimensions: int | None = None


def validate_url(value, variable, *, offline=False):
    """Validate service URLs before sending credentials or persisting a model endpoint."""
    try:
        url = urlsplit(value)
        host = url.hostname
        url.port
    except ValueError:
        raise SetupError(f"Set {variable} to a valid HTTP(S) URL.") from None
    if (
        url.scheme not in {"http", "https"} or not host or url.username is not None
        or url.query or url.fragment or any(char.isspace() for char in value)
    ):
        raise SetupError(f"Set {variable} to an HTTP(S) URL without credentials, query or fragment.")
    if offline:
        try:
            address = ip_address(host)
        except ValueError:
            local = "." not in host or host.endswith((".internal", ".local", ".lan", ".localhost"))
        else:
            local = (address.is_private or address.is_loopback) and not address.is_unspecified
        if not local:
            raise SetupError(f"Set {variable} to a private address or local hostname in offline mode.")
    return value.rstrip("/")


def require_env(env, name):
    value = env.get(name)
    if not value:
        raise SetupError(f"Set {name} in the environment or .env.")
    return value


def cloud_key(env, base, custom_variable):
    """Never forward the ambient OpenAI token to another model provider."""
    parts = urlsplit(base)
    if parts.scheme == "https" and parts.hostname == "api.openai.com" and parts.port in (None, 443):
        return require_env(env, "OPENAI_API_KEY")
    return require_env(env, custom_variable)


def configured_endpoints(env, *, no_embed=False):
    mode = env.get("INFERENCE_MODE", "offline")
    if mode not in {"cloud", "offline"}:
        raise SetupError("Set INFERENCE_MODE to cloud or offline.")
    offline = mode == "offline"
    chat_id = env.get("CHAT_INFERENCE_ID") or ("cohort-chat-local" if offline else "cohort-chat")
    embed_id = env.get("EMBED_INFERENCE_ID") or ("cohort-embed-local" if offline else "e5_embedder")
    if not ID_PATTERN.fullmatch(chat_id) or (not no_embed and not ID_PATTERN.fullmatch(embed_id)):
        raise SetupError("Inference IDs must start with a lowercase letter and use lowercase letters, digits, '_' or '-'.")
    if not no_embed and chat_id == embed_id:
        raise SetupError("CHAT_INFERENCE_ID and EMBED_INFERENCE_ID must be distinct.")

    if offline:
        chat_base = validate_url(require_env(env, "LOCAL_CHAT_API_BASE"), "LOCAL_CHAT_API_BASE", offline=True)
        chat_model = require_env(env, "LOCAL_CHAT_MODEL")
        chat_key = env.get("LOCAL_CHAT_API_KEY") or "ignored"
    else:
        chat_base = validate_url(env.get("OPENAI_CHAT_API_BASE") or "https://api.openai.com/v1", "OPENAI_CHAT_API_BASE")
        chat_model = env.get("OPENAI_MODEL") or DEFAULT_CHAT_MODEL
        chat_key = cloud_key(env, chat_base, "CLOUD_CHAT_API_KEY")
    chat = Endpoint("chat_completion", chat_id, f"{chat_base}/chat/completions", chat_model, chat_key)
    if no_embed:
        return mode, chat, None

    try:
        dimensions = int(env.get("EMBED_DIMS") or "1024")
    except ValueError:
        raise SetupError("EMBED_DIMS must be a positive integer.") from None
    if not 1 <= dimensions <= 4096:
        raise SetupError("EMBED_DIMS must be in the range 1 through 4096.")
    if offline:
        embed_base = validate_url(require_env(env, "LOCAL_EMBED_API_BASE"), "LOCAL_EMBED_API_BASE", offline=True)
        embed_model = require_env(env, "LOCAL_EMBED_MODEL")
        embed_key = env.get("LOCAL_EMBED_API_KEY") or "ignored"
    else:
        embed_base = validate_url(env.get("OPENAI_API_BASE") or "https://api.openai.com/v1", "OPENAI_API_BASE")
        embed_model = env.get("EMBED_MODEL") or "text-embedding-3-small"
        embed_key = cloud_key(env, embed_base, "CLOUD_EMBED_API_KEY")
    return mode, chat, Endpoint("text_embedding", embed_id, f"{embed_base}/embeddings", embed_model, embed_key, dimensions)


def call_api(url, auth, method, path, *, body=None, params=None, missing_ok=False, timeout=45):
    """Call an Elastic API and keep request and response payloads out of error logs."""
    try:
        with requests.Session() as session:
            session.trust_env = False
            response = session.request(
                method, f"{url.rstrip('/')}{path}", auth=auth, headers=HEADERS,
                json=body, params=params, timeout=timeout, allow_redirects=False,
            )
    except requests.RequestException:
        raise SetupError(f"{method} {path} could not reach the Elastic service.") from None
    if response.status_code == 404 and missing_ok:
        return None
    if not 200 <= response.status_code < 300:
        raise SetupError(f"{method} {path} returned HTTP {response.status_code}.")
    try:
        return response.json() if response.content else {}
    except ValueError:
        raise SetupError(f"{method} {path} returned invalid JSON.") from None


def setup_inference(es_url, auth, endpoint):
    path = f"/_inference/{endpoint.task}/{endpoint.id}"
    existing = call_api(es_url, auth, "GET", path, missing_ok=True)
    settings = {"url": endpoint.url, "model_id": endpoint.model}
    if endpoint.dimensions is not None:
        settings["dimensions"] = endpoint.dimensions
    if existing is None:
        call_api(
            es_url, auth, "PUT", path, timeout=125, params={"timeout": "120s"},
            body={"service": "openai", "service_settings": {**settings, "api_key": endpoint.api_key}},
        )
        print(f"Created {endpoint.task} inference endpoint {endpoint.id}.")
        return endpoint.id

    models = existing.get("endpoints", [])
    if len(models) != 1 or models[0].get("service") != "openai":
        raise SetupError(f"Inference ID {endpoint.id} is already in use. Configure a different ID.")
    current_settings = models[0].get("service_settings", {})
    if any(current_settings.get(key) != value for key, value in settings.items()):
        raise SetupError(
            f"Inference endpoint {endpoint.id} uses a different URL, model or dimensions. "
            "Configure a new inference ID to use the requested settings."
        )
    call_api(
        es_url, auth, "PUT", f"{path}/_update", timeout=125, params={"timeout": "120s"},
        body={"service_settings": {"api_key": endpoint.api_key}},
    )
    print(f"Updated credentials for {endpoint.task} inference endpoint {endpoint.id}.")
    return endpoint.id


def extra_source_indices(es_url, auth, included, managed):
    names = list(dict.fromkeys(included))
    for name in names:
        if not SOURCE_INDEX_PATTERN.fullmatch(name):
            raise SetupError("--include-source requires an exact lowercase medical_* index name.")
        if name in managed:
            raise SetupError(f"Index {name} is already managed by the selected source files.")
        present = call_api(es_url, auth, "GET", f"/{name}/_mapping", missing_ok=True)
        if present is None or list(present) != [name]:
            raise SetupError(f"Additional source {name} must be an existing concrete index.")
    return names


def render_workflow(path, constants):
    """Replace configured scalar constants while preserving workflow YAML and scripts."""
    source = path.read_text(encoding="utf-8")
    document = yaml.compose(source)
    mapping = next((value for key, value in document.value if key.value == "consts"), None)
    existing = {key.value: value for key, value in mapping.value} if mapping else {}
    edits = []
    for name, value in constants.items():
        node = existing.get(name)
        if not isinstance(node, yaml.ScalarNode):
            raise SetupError(f"Workflow is missing scalar constant {name}.")
        edits.append((node.start_mark.index, node.end_mark.index, json.dumps(value)))
    for start, end, value in sorted(edits, reverse=True):
        source = source[:start] + value + source[end:]
    return source


def import_workflow(
    kibana_url, auth, *, workflow_path=WORKFLOW_PATH, workflow_name=None,
    workflow_id=WORKFLOW_ID, workflow_yaml=None,
):
    """Update a stable workflow, adopting an earlier upload with the exact name."""
    source = workflow_yaml if workflow_yaml is not None else Path(workflow_path).read_text(encoding="utf-8")
    name = workflow_name or yaml.safe_load(source)["name"]
    base = "/api/workflows/workflow"
    existing = call_api(kibana_url, auth, "GET", f"{base}/{workflow_id}", missing_ok=True)
    if existing is None:
        matches = []
        page = 1
        while True:
            result = call_api(
                kibana_url, auth, "GET", "/api/workflows",
                params={"query": name, "size": 100, "page": page},
            )
            matches.extend(item["id"] for item in result["results"] if item["name"] == name)
            if page * 100 >= result["total"]:
                break
            page += 1
        if len(matches) > 1:
            raise SetupError(f"Multiple workflows named {name!r} exist. Set the exact workflow ID.")
        if matches:
            workflow_id = matches[0]
            existing = call_api(kibana_url, auth, "GET", f"{base}/{workflow_id}")
    if existing is not None:
        if existing["name"] != name:
            raise SetupError(f"Workflow ID {workflow_id} belongs to a different workflow.")
        if existing.get("yaml") == source and existing.get("valid", True):
            print(f"Workflow {workflow_id} is current.")
            return workflow_id
        saved = call_api(kibana_url, auth, "PUT", f"{base}/{workflow_id}", body={"yaml": source}, timeout=90)
    else:
        saved = call_api(kibana_url, auth, "POST", base, body={"id": workflow_id, "yaml": source}, timeout=90)
    if saved.get("valid") is False:
        raise SetupError(f"Kibana marked workflow {workflow_id} invalid. Review it in the Workflows editor.")
    print(f"Saved workflow {saved['id']}.")
    return saved["id"]


def setup_workflow_tool(kibana_url, auth, workflow_id, *, tool_id="build_cohort", description=WORKFLOW_DESCRIPTION):
    if not workflow_id:
        raise SetupError("The workflow must be saved before registering its tool.")
    base = "/api/agent_builder/tools"
    tool = call_api(kibana_url, auth, "GET", f"{base}/{tool_id}", missing_ok=True)
    configuration = {"workflow_id": workflow_id}
    body = {"description": description, "configuration": configuration}
    if tool is None:
        call_api(kibana_url, auth, "POST", base, body={**body, "id": tool_id, "type": "workflow"})
    elif tool["type"] != "workflow":
        raise SetupError(f"Tool ID {tool_id} is already in use by a different tool type.")
    elif tool["description"] != description or tool["configuration"] != configuration:
        call_api(kibana_url, auth, "PUT", f"{base}/{tool_id}", body=body)
    print(f"Workflow tool {tool_id} is ready.")
    return tool_id


def setup_agent(kibana_url, auth, tool_ids, *, agent_id=AGENT_ID, agent_config=None, extra_instructions=""):
    if agent_config is None:
        agent_config = Path(__file__).with_name("agent_config.json")
    if isinstance(agent_config, (str, Path)):
        agent_config = json.loads(Path(agent_config).read_text(encoding="utf-8"))
    base = "/api/agent_builder/agents"
    agent = call_api(kibana_url, auth, "GET", f"{base}/{agent_id}", missing_ok=True)
    configuration = {
        "instructions": agent_config["instructions"] + extra_instructions,
        "tools": [{"tool_ids": tool_ids}],
    }
    body = {"name": agent_config["name"], "description": agent_config["description"], "configuration": configuration}
    if agent is None:
        call_api(kibana_url, auth, "POST", base, body={**body, "id": agent_id})
    elif (
        agent["name"] != body["name"] or agent["description"] != body["description"]
        or any(agent["configuration"].get(key) != value for key, value in configuration.items())
    ):
        call_api(kibana_url, auth, "PUT", f"{base}/{agent_id}", body=body)
    print(f"Agent {agent_id} is ready.")
    return agent_id


def wait_for_service(url, auth, path, *, seconds, available=lambda data: True):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            result = call_api(url, auth, "GET", path, timeout=3)
            if available(result):
                return
        except SetupError:
            pass
        time.sleep(2)
    raise SetupError(f"Timed out waiting for {path}. Check service status and configured credentials.")


def compose_project(env):
    name = env.get("COMPOSE_PROJECT_NAME") or ROOT.name.lower()
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", name):
        raise SetupError("Set COMPOSE_PROJECT_NAME to a lowercase Compose project name.")
    return name


def stack_endpoints_path(env):
    return ROOT / ".private" / compose_project(env) / "stack.env"


def load_stack_endpoints():
    """Load discovered rootful Podman addresses for the current offline project."""
    if os.getenv("INFERENCE_MODE", "offline") != "offline" or os.getenv("OFFLINE_ALLOW_LAN", "").lower() == "true":
        return
    path = stack_endpoints_path(os.environ)
    if path.is_file():
        values = dotenv_values(path, interpolate=False)
        for name in ("ES_URL", "KIBANA_URL"):
            if values.get(name):
                os.environ.setdefault(name, validate_url(values[name], name, offline=True))


def save_stack_endpoints(env, es_url, kibana_url):
    path = stack_endpoints_path(env)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
        stream.write(f"ES_URL={es_url}\nKIBANA_URL={kibana_url}\n")
        temporary_path = Path(stream.name)
    temporary_path.replace(path)
    print(f"Saved Elasticsearch and Kibana addresses to {path.relative_to(ROOT)}.")


def podman_service_url(project, service, port):
    result = subprocess.run(
        [
            "podman", "ps", "--quiet", "--filter", f"label=io.podman.compose.project={project}",
            "--filter", f"label=com.docker.compose.service={service}",
        ],
        capture_output=True, text=True,
    )
    containers = result.stdout.split()
    if result.returncode or len(containers) != 1:
        raise SetupError(f"Could not identify the running {service} container for Compose project {project}.")
    network = f"{project}_default"
    result = subprocess.run(["podman", "inspect", containers[0]], capture_output=True, text=True)
    if result.returncode:
        raise SetupError(f"Could not inspect the {service} container.")
    try:
        address = ip_address(json.loads(result.stdout)[0]["NetworkSettings"]["Networks"][network]["IPAddress"])
    except (KeyError, IndexError, ValueError):
        raise SetupError(f"Could not determine the {service} address on internal network {network}.") from None
    if address.version != 4 or not address.is_private:
        raise SetupError(f"Podman did not assign a private IPv4 address to {service}.")
    return f"http://{address}:{port}"


def compose_up(mode, es_url, es_auth, kibana_url, kibana_auth):
    kibana_password = require_env(os.environ, "KIBANA_PASSWORD")
    if len(require_env(os.environ, "KIBANA_ENCRYPTION_KEY")) < 32:
        raise SetupError("KIBANA_ENCRYPTION_KEY must have at least 32 characters.")
    if shutil.which("podman-compose"):
        engine, command = "podman", ["podman-compose"]
    elif shutil.which("docker") and subprocess.run(["docker", "compose", "version"], capture_output=True).returncode == 0:
        engine, command = "docker", ["docker", "compose"]
    elif shutil.which("docker-compose"):
        engine, command = "docker", ["docker-compose"]
    else:
        raise SetupError("Install Podman Compose or Docker Compose, or start the stack separately.")

    model_secrets = {"OPENAI_API_KEY", "LOCAL_CHAT_API_KEY", "LOCAL_EMBED_API_KEY",
                     "CLOUD_CHAT_API_KEY", "CLOUD_EMBED_API_KEY"}
    compose_env = {key: value for key, value in os.environ.items() if key not in model_secrets}
    compose_env["INFERENCE_MODE"] = mode
    project = compose_project(compose_env)
    command.extend(["-p", project])
    version = compose_env.get("ELASTIC_VERSION") or "9.6.0"
    direct_podman = False
    if mode == "cloud" and compose_env.get("PODMAN_CLOUD_BRIDGE", "").lower() == "true":
        if engine != "podman":
            raise SetupError("PODMAN_CLOUD_BRIDGE requires podman-compose.")
        command.extend(["-f", "docker-compose.yml", "-f", "compose.podman-cloud.yml"])
    if mode == "offline":
        allow_lan = compose_env.get("OFFLINE_ALLOW_LAN", "false").lower()
        if allow_lan not in {"true", "false"}:
            raise SetupError("Set OFFLINE_ALLOW_LAN to true or false.")
        if allow_lan == "false":
            command.extend(["-f", "docker-compose.yml", "-f", "compose.offline.yml"])
            direct_podman = engine == "podman"
            if direct_podman:
                result = subprocess.run(
                    ["podman", "info", "--format", "{{.Host.Security.Rootless}}"],
                    capture_output=True, text=True,
                )
                if result.returncode or result.stdout.strip() != "false":
                    raise SetupError(
                        "The internal Podman network requires rootful Podman for host access. "
                        "Use rootful Podman or set OFFLINE_ALLOW_LAN=true on a disconnected host."
                    )
                result = subprocess.run(
                    ["podman", "network", "inspect", f"{project}_default"],
                    capture_output=True, text=True,
                )
                if result.returncode == 0 and not json.loads(result.stdout)[0]["internal"]:
                    raise SetupError("The existing Compose network is external. Choose a fresh COMPOSE_PROJECT_NAME for offline setup.")
        for name in ("elasticsearch", "kibana"):
            image = f"docker.elastic.co/{name}/{name}:{version}"
            if subprocess.run([engine, "image", "inspect", image], capture_output=True).returncode:
                raise SetupError(f"Stage the image {image} locally before running offline setup.")

    def start(service):
        result = subprocess.run(
            [*command, "up", "-d", service], cwd=ROOT, env=compose_env, capture_output=True,
        )
        if result.returncode:
            raise SetupError(f"Compose could not start {service}. Check that the {version} images are staged and the ports are available.")

    print("Starting Elasticsearch.", flush=True)
    start("elasticsearch")
    if direct_podman:
        es_url = podman_service_url(project, "elasticsearch", 9200)
    wait_for_service(es_url, es_auth, "/_cluster/health", seconds=180)
    call_api(
        es_url, es_auth, "POST", "/_security/user/kibana_system/_password",
        body={"password": kibana_password},
    )
    print("Starting Kibana.", flush=True)
    start("kibana")
    if direct_podman:
        kibana_url = podman_service_url(project, "kibana", 5601)
    wait_for_service(
        kibana_url, kibana_auth, "/api/status", seconds=240,
        available=lambda result: result.get("status", {}).get("overall", {}).get("level") == "available",
    )
    if direct_podman:
        save_stack_endpoints(compose_env, es_url, kibana_url)
    return es_url, kibana_url


def main():
    load_dotenv(ROOT / ".env", override=False)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--demo", action="store_true", help="Start the stack and load the demo sources")
    parser.add_argument("--skip-compose", action="store_true", help="Use a stack that is already running")
    parser.add_argument("--es-url")
    parser.add_argument("--kibana-url")
    parser.add_argument("--kibana-user", default=os.getenv("KIBANA_USER", "elastic"))
    parser.add_argument("--locale", default=os.getenv("MEDSYNTH_LOCALE") or "ar_SA")
    parser.add_argument("--data-dir", type=Path)
    parser.add_argument("--templates-dir", type=Path)
    parser.add_argument("--include-source", action="append", default=[],
                        help="Include an existing exact medical_* index in discovery without loading its data")
    parser.add_argument("--no-embed", action="store_true", help="Use structured matching only")
    parser.add_argument("--replace-source", action="store_true", help="Replace only registered source indices represented by the input NDJSON files")
    parser.add_argument("--skip-workflow", action="store_true", help="Leave the existing workflow and its tool configuration as-is")
    args = parser.parse_args()
    if args.skip_workflow and args.no_embed:
        parser.error("--no-embed requires updating the workflow to disable semantic matching.")
    if args.replace_source and not args.demo:
        parser.error("--replace-source requires --demo.")
    if args.skip_compose or not args.demo:
        load_stack_endpoints()

    mode, chat, embedding = configured_endpoints(os.environ, no_embed=args.no_embed)
    es_url = args.es_url or os.getenv("ES_URL") or f"http://localhost:{os.getenv('ES_PORT', '9200')}"
    kibana_url = args.kibana_url or os.getenv("KIBANA_URL") or f"http://localhost:{os.getenv('KIBANA_PORT', '5601')}"
    es_url = validate_url(es_url, "ES_URL", offline=mode == "offline")
    kibana_url = validate_url(kibana_url, "KIBANA_URL", offline=mode == "offline")
    password = require_env(os.environ, "ELASTIC_PASSWORD")
    es_auth = (os.getenv("ES_USER", "elastic"), password)
    kibana_auth = (args.kibana_user, password)

    # The loader lives beside the templates to keep bulk_index.py runnable on its own.
    sys.path.insert(0, str(ROOT / "elasticsearch"))
    from bulk_index import SourceError, load_sources, read_sources

    try:
        sources = read_sources(args.locale, args.data_dir, args.templates_dir)
    except SourceError as exc:
        raise SetupError(str(exc)) from None
    if args.demo and not args.skip_compose:
        es_url, kibana_url = compose_up(mode, es_url, es_auth, kibana_url, kibana_auth)
    source_names = [*sources, *extra_source_indices(es_url, es_auth, args.include_source, sources)]
    setup_inference(es_url, es_auth, chat)
    if embedding is not None:
        setup_inference(es_url, es_auth, embedding)
    if args.demo:
        try:
            load_sources(es_url, es_auth, sources, embedding=embedding, replace_source=args.replace_source)
        except SourceError as exc:
            raise SetupError(str(exc)) from None

    tools = TOOL_IDS.copy()
    if not args.skip_workflow:
        source = render_workflow(WORKFLOW_PATH, {
            "embedding_inference_id": embedding.id if embedding is not None else "",
            "semantic_enabled": embedding is not None,
            "source_indices": ",".join(source_names),
        })
        workflow_id = import_workflow(kibana_url, kibana_auth, workflow_yaml=source)
        description = WORKFLOW_DESCRIPTION if embedding is not None else (
            "Builds a normalized patient cohort using discovered source fields and structured eligibility criteria. "
            "Returns cohort counts and source breakdowns."
        )
        tools.append(setup_workflow_tool(kibana_url, kibana_auth, workflow_id, description=description))
    elif call_api(kibana_url, kibana_auth, "GET", "/api/agent_builder/tools/build_cohort", missing_ok=True):
        tools.append("build_cohort")
    instructions = (
        f"\n\nThis deployment uses locale {args.locale}. Use only these exact source index names "
        f"for cohort discovery and facility index_pattern values: {', '.join(source_names)}."
    )
    if embedding is None:
        instructions += " Semantic matching is disabled. Use structured criteria and omit knn_facilities and search_text."
    setup_agent(kibana_url, kibana_auth, tools, extra_instructions=instructions)
    print(f"Open {kibana_url} → Agent Builder → Medical Cohort Agent. Select model {chat.id}.")
    print(f"For the Converse API, send inference_id={chat.id}.")
    if mode == "cloud" and chat.model.startswith(("gpt-6.1-terra", "gpt-6-sol")):
        print("Use python3 -m scripts.chat or select reasoning level None for Chat Completions tools.")


if __name__ == "__main__":
    try:
        main()
    except (SetupError, OSError, ImportError, KeyError, TypeError, ValueError, yaml.YAMLError) as exc:
        # Values from JSON/YAML parsers and upstream API bodies may contain source data.
        if isinstance(exc, SetupError):
            print(f"Setup failed. {exc}", file=sys.stderr)
        elif isinstance(exc, ImportError):
            print("Setup failed. Install the project's staged Python dependencies first.", file=sys.stderr)
        else:
            print(f"Setup failed while reading configuration or source files ({type(exc).__name__}).", file=sys.stderr)
        sys.exit(1)
