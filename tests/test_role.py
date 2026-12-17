from unittest.mock import Mock

import pytest

from scripts import demo_role


def test_role_reads_concrete_sources_and_creates_only_cohort_documents():
    role = demo_role.role_body(
        "medical", ["medical_riyadh_discharge", "medical_dunes_encounter", "medical_riyadh_discharge"], "medical",
    )
    assert role["elasticsearch"]["cluster"] == [
        "monitor_inference", "cluster:admin/scripts/painless/execute",
    ]
    sources, output = role["elasticsearch"]["indices"]
    assert sources == {
        "names": ["medical_dunes_encounter", "medical_riyadh_discharge"],
        "privileges": ["read", "view_index_metadata"],
    }
    assert output == {
        "names": ["cohort_*"],
        "privileges": [
            "read", "view_index_metadata", "create_index", "create_doc",
            "indices:data/write/reindex", "indices:admin/refresh",
        ],
    }
    assert role["kibana"] == [{
        "base": [],
        "feature": {"agentBuilder": ["read"], "workflowsManagement": ["read", "workflow_execute"]},
        "spaces": ["medical"],
    }]


def test_maintenance_role_uses_fleet_output_only():
    role = demo_role.role_body("maintenance", ["maintenance_north_jobs"], "default")
    assert role["elasticsearch"]["indices"][1]["names"] == ["fleet_*"]


@pytest.mark.parametrize("source", ["medical_*", "medical_", "medical_abc,secret", "metrics-123"])
def test_role_rejects_patterns_and_other_namespaces(source):
    with pytest.raises(demo_role.SetupError, match="exact medical_"):
        demo_role.role_body("medical", [source], "default")


def test_provision_keeps_existing_user_and_role(monkeypatch):
    call = Mock(side_effect=[None, {"role": "already exists"}])
    monkeypatch.setattr(demo_role, "call_api", call)
    with pytest.raises(demo_role.SetupError, match="Role demo-role already exists"):
        demo_role.provision(
            "http://elastic", "http://kibana", ("elastic", "admin-password"), "demo", "example-password",
            variant="medical", sources=["medical_dunes_encounter"], space="default", agent_id="medical-data-agent",
        )
    assert [request.args[2] for request in call.call_args_list] == ["GET", "GET"]


def test_private_agent_grant_preserves_existing_principals():
    owners = [{"id": "u_admin", "type": "user", "role": "manager", "added_at": "2026-08-10T12:00:00Z"}]
    entries = demo_role.agent_access_entries(owners, "demo")
    assert entries == [
        {"id": "u_admin", "type": "user", "role": "manager"},
        {"name": "demo", "type": "user", "role": "user"},
    ]
    assert demo_role.agent_access_entries(entries, "demo") == entries
