import json
from pathlib import Path
from unittest.mock import Mock

import pytest
import yaml
from medsynth import generate_documents, load_locale

from scripts.evaluate import evaluate, matches, read_labels, reference_inputs, verify_sources
from scripts.examples import DISCOVERY, FLEET_SOURCES, fleet_workflow, load_fixture
from scripts.init_env import initialize
from scripts.metrics import summarize
from agent.setup import SetupError


ROOT = Path(__file__).resolve().parents[1]


def test_random_credentials_and_no_overwrite(tmp_path):
    (tmp_path / ".env.example").write_bytes((ROOT / ".env.example").read_bytes())
    initialize(tmp_path)
    path = tmp_path / ".env"
    before = path.read_bytes()
    assert path.stat().st_mode & 0o777 == 0o600
    with pytest.raises(FileExistsError):
        initialize(tmp_path)
    assert before == path.read_bytes()


def test_scenarios_separate_workflow_contracts():
    workflow = yaml.safe_load(fleet_workflow())
    assert workflow["consts"]["source_indices"] == ",".join(FLEET_SOURCES)
    assert workflow["consts"]["source_prefix"] == "maintenance_"
    assert not workflow["consts"]["semantic_enabled"]
    inputs = {item["name"] for item in workflow["inputs"]}
    assert {"fleet_name", "depots", "age_min", "faults", "under_warranty"} <= inputs
    steps = {step["name"]: step["with"] for step in workflow["steps"] if "with" in step}
    mapping = steps["create_fleet_index"]["body"]["mappings"]["properties"]
    assert {"asset_id", "faults", "source_depot", "powertrain", "work_notes"} <= mapping.keys()
    assert not {"patient_id", "clinical_notes", "conditions"} & mapping.keys()
    for config in ("agent/agent_config.json", "examples/maintenance/agent.json"):
        text = (ROOT / config).read_text()
        assert all(token not in text for token in ("tobacco_now", "تشخيصات", "hallazgos", "unidad"))


def test_fixture_does_not_replace_unmanaged_index():
    stack = Mock()
    stack.es.return_value = {DISCOVERY: {"mappings": {}}}
    with pytest.raises(SetupError, match="Refusing"):
        load_fixture(stack, "discovery", DISCOVERY)
    assert stack.es.call_count == 1


@pytest.mark.parametrize("code", ["ar_SA", "es_MX", "he_IL", "es_ES", "es_AR", "ar_EG"])
def test_registered_sources_and_manifest(tmp_path, code):
    public, truth = tmp_path / "output", tmp_path / "private"
    counts = generate_documents(12, 42, str(public), locale_code=code, ground_truth_dir=truth)
    manifest, labels = read_labels(truth)
    assert len(labels) == sum(counts.values())
    assert len({patient["patient_ref"] for patient in labels.values()}) == 12
    stats = summarize(public, load_locale(code))
    assert stats["notes"] == len(labels)
    inputs = reference_inputs(manifest, {"smoking": False, "age_min": 5}, "test", "")
    assert inputs["smoking"] == "false"
    assert {f["index_pattern"] for f in json.loads(inputs["facilities"])} == set(counts)
    assert "patient_ref" not in json.dumps(inputs)
    assert "knn_facilities" not in inputs
    stack = Mock()
    stack.es.side_effect = lambda path: {path.split("/")[1]: {"mappings": {}}}
    with pytest.raises(ValueError, match="does not match"):
        verify_sources(stack, manifest)


def test_score_includes_misses_and_duplicates_are_rejected():
    patient = dict(patient_ref="a", id="001", age=35, gender="female", smoking=False,
                   conditions=["abc"], medications=[], icd10_codes=["TEST"], source="ocr")
    labels = {("source", "1"): patient, ("source", "2"): patient,
              ("source", "3"): {**patient, "patient_ref": "b", "id": "002", "age": 20}}
    first = dict(source_index="source", source_doc_id="1", patient_id="001", age_min=30,
                 age_max=40, smoking="false", gender="female", match_method="structured",
                 match_confidence="strict")
    extra = dict(first, source_doc_id="3", match_method="semantic", match_confidence="probable")
    filters = {"age_min": 25, "smoking": False, "conditions": ["XYZ", "ABC"]}
    report = evaluate(labels, [first, extra], filters)
    assert report["strict"]["records"]["recall"] == 0.5
    assert report["strict"]["patients"]["recall"] == 1.0
    assert report["including_candidates"]["patients"]["precision"] == 0.5
    assert report["normalization"]["correct"]["patient_id"] == 1
    assert not matches(patient, {"icd10": ["TES"]})
    with pytest.raises(ValueError, match="provenance"):
        evaluate(labels, [first, first], filters)
    with pytest.raises(ValueError, match="Semantic"):
        evaluate(labels, [{**extra, "match_confidence": "strict"}], filters)


def test_live_discovery_needs_both_tools_and_exact_records():
    from scripts.discover import verify
    steps = [{"type": "tool_call", "tool_id": name}
             for name in ("platform.core.get_index_mapping", "platform.core.search", "build_cohort")]
    steps[-1]["params"] = {"cohort_name": "demo", "age_min": "61", "smoking": "true"}
    rows = [{"source_index": DISCOVERY, "match_method": "structured", "source_doc_id": line,
             "match_confidence": result} for line, result in [("1", "strict"), ("3", "probable")]]
    with pytest.raises(SetupError, match="distinct patient"):
        verify({"steps": steps}, lambda _: rows, "demo")
    for row in rows:
        row["patient_id"] = "example-" + row["source_doc_id"]
    verify({"steps": steps}, lambda _: rows, "demo")
    with pytest.raises(SetupError, match="No build_cohort"):
        verify({"steps": []}, lambda _: pytest.fail("No cohort was built"), "demo")
    with pytest.raises(SetupError, match="mapping"):
        verify({"steps": steps[1:]}, lambda _: rows, "demo")
    with pytest.raises(SetupError, match="Stored"):
        verify({"steps": steps}, lambda _: rows[:1], "demo")


def test_terra_chat_includes_none_for_tools_and_keeps_conversation(monkeypatch):
    from scripts.stack import Stack

    stack = Stack.__new__(Stack)
    stack.kb = Mock(return_value={})
    monkeypatch.setenv("INFERENCE_MODE", "cloud")
    monkeypatch.delenv("OPENAI_MODEL", raising=False)
    monkeypatch.delenv("CHAT_INFERENCE_ID", raising=False)
    stack.converse("Group by depot", "fleet-maintenance", "first")
    assert stack.kb.call_args.kwargs["body"] == {
        "agent_id": "fleet-maintenance", "input": "Group by depot",
        "reasoning_level": "none", "conversation_id": "first", "inference_id": "cohort-chat",
    }
    monkeypatch.setenv("INFERENCE_MODE", "offline")
    stack.converse("Draft a cohort")
    body = stack.kb.call_args.kwargs["body"]
    assert body["inference_id"] == "cohort-chat-local"
    assert "reasoning_level" not in body and "conversation_id" not in body


def test_reference_run_resolves_the_installed_tool_workflow():
    from scripts.stack import Stack

    stack = Stack.__new__(Stack)
    stack.kb = Mock(return_value={"type": "workflow", "configuration": {"workflow_id": "legacy-id"}})
    assert stack.workflow_for("build_cohort") == "legacy-id"
    stack.kb.assert_called_once_with("/api/agent_builder/tools/build_cohort")
