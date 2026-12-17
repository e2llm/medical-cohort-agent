#!/usr/bin/env python3
"""Create a native demo user with access to the selected synthetic dataset."""

import argparse
from getpass import getpass
import os
from pathlib import Path
import re
import sys

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from agent.setup import call_api, load_stack_endpoints, require_env, SetupError, validate_url  # noqa: E402

ROLE_VARIANTS = {
    "medical": ("medical_", "cohort_*"),
    "maintenance": ("maintenance_", "fleet_*"),
}
NAME_PATTERN = re.compile(r"[a-z0-9][a-z0-9_-]{0,79}")
INDEX_PATTERN = re.compile(r"[a-z0-9][a-z0-9_-]{0,254}")


def role_body(variant, source_indices, space):
    source_prefix, destination = ROLE_VARIANTS[variant]
    sources = sorted(set(source_indices))
    if not sources or any(
        not INDEX_PATTERN.fullmatch(index) or not index.startswith(source_prefix)
        or len(index) == len(source_prefix) for index in sources
    ):
        raise SetupError(f"Provide at least one exact {source_prefix} source index name.")
    if not NAME_PATTERN.fullmatch(space):
        raise SetupError("Use an exact Kibana space ID.")
    return {
        "elasticsearch": {
            "cluster": ["monitor_inference", "cluster:admin/scripts/painless/execute"],
            "indices": [
                {"names": sources, "privileges": ["read", "view_index_metadata"]},
                {
                    "names": [destination],
                    "privileges": [
                        "read", "view_index_metadata", "create_index", "create_doc",
                        "indices:data/write/reindex", "indices:admin/refresh",
                    ],
                },
            ],
        },
        "kibana": [{
            "base": [],
            "feature": {"agentBuilder": ["read"], "workflowsManagement": ["read", "workflow_execute"]},
            "spaces": [space],
        }],
    }


def agent_access_entries(existing, username):
    entries = [
        {key: entry[key] for key in ("type", "id", "name", "role") if key in entry}
        for entry in existing
    ]
    if not any(entry.get("name") == username for entry in entries):
        entries.append({"type": "user", "name": username, "role": "user"})
    return entries


def provision(es_url, kibana_url, admin, username, password, *, variant, sources, space, agent_id):
    role = role_body(variant, sources, space)
    if not NAME_PATTERN.fullmatch(username) or not NAME_PATTERN.fullmatch(agent_id):
        raise SetupError("The username and agent ID must use lowercase letters, digits, '-' or '_'.")
    if len(password) < 12:
        raise SetupError("Choose a demo password with at least 12 characters.")

    role_name = f"{username}-role"
    role_path = f"/api/security/role/{role_name}"
    user_path = f"/_security/user/{username}"
    space_url = kibana_url if space == "default" else f"{kibana_url}/s/{space}"
    access_path = f"/api/agent_builder/agents/{agent_id}/access_control"
    if call_api(es_url, admin, "GET", user_path, missing_ok=True) is not None:
        raise SetupError(f"User {username} already exists. Use a new demo username.")
    if call_api(kibana_url, admin, "GET", role_path, missing_ok=True) is not None:
        raise SetupError(f"Role {role_name} already exists. Use a new demo username.")

    for index in role["elasticsearch"]["indices"][0]["names"]:
        mapping = call_api(es_url, admin, "GET", f"/{index}/_mapping", missing_ok=True)
        if mapping is None or list(mapping) != [index]:
            raise SetupError(f"Source {index} must be an existing concrete Elasticsearch index.")
    access = call_api(space_url, admin, "GET", access_path)
    configuration = access.get("access_control") or {}
    private_agent = configuration.get("access_mode") == "private"
    if private_agent and not access["permissions"]["update_access_control"]:
        raise SetupError(f"The administrator needs permission to grant access to agent {agent_id}.")

    call_api(kibana_url, admin, "PUT", role_path, body=role)
    print(f"Created role {role_name}.")
    call_api(es_url, admin, "POST", user_path, body={"password": password, "roles": [role_name]})
    print(f"Created user {username}.")
    if private_agent:
        entries = agent_access_entries(configuration.get("entries", []), username)
        call_api(space_url, admin, "PUT", access_path, body={"entries": entries})
    call_api(space_url, (username, password), "GET", f"/api/agent_builder/agents/{agent_id}")
    print(f"Verified {username} can open agent {agent_id} in Kibana space {space}.")


def main():
    load_dotenv(ROOT / ".env", override=False)
    load_stack_endpoints()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--username", default="cohort-demo")
    parser.add_argument("--variant", choices=ROLE_VARIANTS, default="medical")
    parser.add_argument("--source-index", action="append", required=True)
    parser.add_argument("--space", default="default")
    parser.add_argument("--agent-id")
    parser.add_argument("--es-url", default=os.getenv("ES_URL") or f"http://localhost:{os.getenv('ES_PORT', '9200')}")
    parser.add_argument("--kibana-url", default=os.getenv("KIBANA_URL") or f"http://localhost:{os.getenv('KIBANA_PORT', '5601')}")
    args = parser.parse_args()
    if args.variant == "maintenance" and not args.agent_id:
        parser.error("--agent-id is required for the maintenance variant.")

    es_url = validate_url(args.es_url, "ES_URL")
    kibana_url = validate_url(args.kibana_url, "KIBANA_URL")
    admin = (os.getenv("ES_USER", "elastic"), require_env(os.environ, "ELASTIC_PASSWORD"))
    password = os.getenv("DEMO_PASSWORD")
    if not password:
        password = getpass(f"Password for {args.username}: ")
        if getpass("Confirm password: ") != password:
            raise SetupError("The passwords did not match.")
    provision(
        es_url, kibana_url, admin, args.username, password, variant=args.variant,
        sources=args.source_index, space=args.space, agent_id=args.agent_id or "medical-data-agent",
    )


if __name__ == "__main__":
    try:
        main()
    except SetupError as exc:
        print(f"Demo account setup failed. {exc}", file=sys.stderr)
        sys.exit(1)
