from pathlib import Path
from unittest.mock import Mock

import pytest
import yaml

from agent import setup


AUTH = ("elastic", "test-password")
OFFLINE = {
    "INFERENCE_MODE": "offline",
    "LOCAL_CHAT_API_BASE": "http://chat.internal:8000/v1/",
    "LOCAL_CHAT_MODEL": "chat",
    "LOCAL_EMBED_API_BASE": "http://embed:8001/v1",
    "LOCAL_EMBED_MODEL": "embedding",
    "EMBED_DIMS": "8",
    "OPENAI_API_KEY": "cloud-token",
}


def test_offline_endpoints_use_only_local_auth():
    mode, chat, embedding = setup.configured_endpoints(OFFLINE)
    assert mode == "offline"
    assert chat.url == "http://chat.internal:8000/v1/chat/completions"
    assert chat.api_key == embedding.api_key == "ignored"
    assert embedding.url == "http://embed:8001/v1/embeddings"
    assert embedding.dimensions == 8


def test_strict_mode_does_not_require_embedding_settings():
    env = {key: value for key, value in OFFLINE.items() if "EMBED" not in key}
    mode, chat, embedding = setup.configured_endpoints(env, no_embed=True)
    assert mode == "offline"
    assert chat.id == "cohort-chat-local"
    assert embedding is None


def test_cloud_is_explicit_and_preserves_provider_settings():
    env = {
        "OPENAI_API_KEY": "test-cloud-api-key",
        "OPENAI_MODEL": "configured-chat",
        "OPENAI_API_BASE": "https://embeddings.example.com/v1",
        "EMBED_MODEL": "configured-embeddings",
    }
    with pytest.raises(setup.SetupError, match="LOCAL_CHAT_API_BASE"):
        setup.configured_endpoints(env)
    with pytest.raises(setup.SetupError, match="CLOUD_EMBED_API_KEY"):
        setup.configured_endpoints({**env, "INFERENCE_MODE": "cloud"})
    mode, chat, embedding = setup.configured_endpoints({
        **env, "INFERENCE_MODE": "cloud", "CLOUD_EMBED_API_KEY": "test-embedding-token"
    })
    assert mode == "cloud"
    assert chat.model == "configured-chat"
    assert embedding.model == "configured-embeddings"
    assert embedding.url == "https://embeddings.example.com/v1/embeddings"
    assert embedding.api_key == "test-embedding-token"
    assert chat.api_key == "test-cloud-api-key"
    assert "test-cloud-api-key" not in repr(embedding)


@pytest.mark.parametrize("address", ["https://api.openai.com/v1", "http://token@localhost/v1", "http://localhost/v1?key=secret"])
def test_offline_rejects_public_or_credentialed_urls(address):
    with pytest.raises(setup.SetupError) as error:
        setup.configured_endpoints({**OFFLINE, "LOCAL_CHAT_API_BASE": address})
    assert address not in str(error.value)


def test_inference_rerun_keeps_existing_endpoint(monkeypatch):
    _, chat, _ = setup.configured_endpoints(OFFLINE)
    calls = Mock(side_effect=[
        None,
        {},
        {"endpoints": [{"service": "openai", "service_settings": {"url": chat.url, "model_id": chat.model}}]},
        {},
    ])
    monkeypatch.setattr(setup, "call_api", calls)
    setup.setup_inference("http://elastic", AUTH, chat)
    setup.setup_inference("http://elastic", AUTH, chat)
    paths = [(call.args[2], call.args[3]) for call in calls.call_args_list]
    base = "/_inference/chat_completion/cohort-chat-local"
    assert paths == [("GET", base), ("PUT", base), ("GET", base), ("PUT", f"{base}/_update")]
    assert calls.call_args.kwargs["body"] == {"service_settings": {"api_key": "ignored"}}


def test_existing_inference_url_mismatch_does_not_send_key(monkeypatch):
    _, chat, _ = setup.configured_endpoints(OFFLINE)
    calls = Mock(return_value={"endpoints": [
        {"service": "openai", "service_settings": {"url": "https://api.openai.com/v1/chat/completions", "model_id": chat.model}}
    ]})
    monkeypatch.setattr(setup, "call_api", calls)
    with pytest.raises(setup.SetupError, match="different URL, model or dimensions"):
        setup.setup_inference("http://elastic", AUTH, chat)
    calls.assert_called_once_with("http://elastic", AUTH, "GET", "/_inference/chat_completion/cohort-chat-local", missing_ok=True)


def test_workflow_uses_constant_settings(tmp_path: Path):
    path = tmp_path / "workflow.yaml"
    path.write_text(
        "name: Test Workflow\nconsts:\n  semantic_enabled: true\n  embedding_inference_id: e5_embedder\n"
        "  source_indices: ''\nsteps: [] # preserve\n",
        encoding="utf-8",
    )
    settings = {"semantic_enabled": False, "embedding_inference_id": "", "source_indices": "medical_test_1,medical_test_2"}
    rendered = setup.render_workflow(path, settings)
    assert yaml.safe_load(rendered)["consts"] == settings
    assert "# preserve" in rendered


def test_workflow_import_updates_legacy_exact_name(monkeypatch):
    workflow = "name: Build Patient Cohort\nsteps: []\n"
    calls = Mock(side_effect=[
        None,
        {"results": [{"name": "Build Patient Cohort staging", "id": "ignore"},
                     {"name": "Build Patient Cohort", "id": "workflow-legacy"}], "total": 2},
        {"id": "workflow-legacy", "name": "Build Patient Cohort", "yaml": "old"},
        {"id": "workflow-legacy", "name": "Build Patient Cohort", "valid": True},
    ])
    monkeypatch.setattr(setup, "call_api", calls)
    assert setup.import_workflow("http://kibana", AUTH, workflow_yaml=workflow) == "workflow-legacy"
    assert calls.call_args.args[2:] == ("PUT", "/api/workflows/workflow/workflow-legacy")
    assert calls.call_args.kwargs["body"] == {"yaml": workflow}


def test_extra_sources_are_exact_existing_indices(monkeypatch):
    call = Mock(return_value={"medical_dunes_encounter": {"mappings": {}}})
    monkeypatch.setattr(setup, "call_api", call)
    assert setup.extra_source_indices("http://elastic", AUTH, ["medical_dunes_encounter"], {}) == [
        "medical_dunes_encounter",
    ]
    with pytest.raises(setup.SetupError, match="exact lowercase"):
        setup.extra_source_indices("http://elastic", AUTH, ["medical_*"], {})
    with pytest.raises(setup.SetupError, match="already managed"):
        setup.extra_source_indices("http://elastic", AUTH, ["medical_dunes_encounter"], {"medical_dunes_encounter"})
    call.assert_called_once_with("http://elastic", AUTH, "GET", "/medical_dunes_encounter/_mapping", missing_ok=True)


def test_private_stack_addresses_are_project_specific_and_allow_explicit_overrides(tmp_path, monkeypatch):
    monkeypatch.setattr(setup, "ROOT", tmp_path)
    monkeypatch.setenv("INFERENCE_MODE", "offline")
    monkeypatch.delenv("OFFLINE_ALLOW_LAN", raising=False)
    monkeypatch.setenv("COMPOSE_PROJECT_NAME", "cohort-test")
    monkeypatch.delenv("ES_URL", raising=False)
    monkeypatch.setenv("KIBANA_URL", "http://localhost:15601")
    setup.save_stack_endpoints(
        {"COMPOSE_PROJECT_NAME": "cohort-test"}, "http://192.0.2.2:9200", "http://192.0.2.3:5601",
    )
    assert (tmp_path / ".private" / "cohort-test" / "stack.env").stat().st_mode & 0o777 == 0o600
    setup.load_stack_endpoints()
    import os
    assert os.environ["ES_URL"] == "http://192.0.2.2:9200"
    assert os.environ["KIBANA_URL"] == "http://localhost:15601"


def test_cloud_route_is_opt_in_and_ignored_in_offline_mode(monkeypatch):
    monkeypatch.setattr(setup.shutil, "which", lambda name: name == "podman-compose")
    monkeypatch.setenv("COMPOSE_PROJECT_NAME", "cohortcheck")
    monkeypatch.setenv("KIBANA_PASSWORD", "testonly")
    monkeypatch.setenv("KIBANA_ENCRYPTION_KEY", "a" * 40)
    monkeypatch.setenv("OPENAI_API_KEY", "demo-token")
    monkeypatch.setenv("PODMAN_CLOUD_BRIDGE", "true")
    monkeypatch.setenv("OFFLINE_ALLOW_LAN", "true")
    process = Mock(return_value=Mock(returncode=0))
    monkeypatch.setattr(setup.subprocess, "run", process)
    monkeypatch.setattr(setup, "wait_for_service", Mock())
    monkeypatch.setattr(setup, "call_api", Mock())
    for mode in ["cloud", "offline"]:
        process.reset_mock()
        setup.compose_up(mode, "http://localhost:9200", AUTH, "http://localhost:5601", AUTH)
        starts = [call for call in process.call_args_list if "up" in call.args[0]]
        assert len(starts) == 2
        for call in starts:
            assert ("compose.podman-cloud.yml" in call.args[0]) == (mode == "cloud")
            assert "OPENAI_API_KEY" not in call.kwargs["env"]


def test_offline_only_has_internal_network_and_cloud_route_is_es_only():
    root = Path(setup.__file__).resolve().parents[1]
    offline = yaml.safe_load((root / "compose.offline.yml").read_text())
    cloud = yaml.safe_load((root / "compose.podman-cloud.yml").read_text())
    assert offline["networks"] == {"default": {"internal": True}}
    assert list(cloud["services"]) == ["elasticsearch"]
    assert cloud["networks"]["provider"]["external"] is True
