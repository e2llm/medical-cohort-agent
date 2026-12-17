"""Cohort definition checks and optional behavior tests against a disposable Elasticsearch."""

import os
from pathlib import Path
from uuid import uuid4

import pytest
import requests
import yaml


ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def workflow():
    return yaml.safe_load((ROOT / "workflow" / "build_cohort.yaml").read_text())


def test_structured_and_semantic_passes_share_create_only_normalization(workflow):
    steps = {step["name"]: step for step in workflow["steps"]}
    structured = steps["reindex_facilities"]["steps"][0]["with"]["body"]
    search, candidate, status = steps["semantic_candidates"]["steps"]
    semantic = candidate["with"]["body"]
    assert structured["script"]["source"] == semantic["script"]["source"]
    assert structured["dest"] == semantic["dest"]
    assert semantic["dest"]["op_type"] == "create"
    assert semantic["conflicts"] == "proceed"
    assert search["with"]["body"]["knn"]["k"] == 12
    assert status["with"]["semantic_status"] == "completed"
    assert "slice: 0, 1" in steps["semantic_candidates"]["foreach"]
    assert "delete_existing" not in steps
    assert list(steps).index("validate_request") < list(steps).index("create_cohort_index")
    assert "consts.semantic_enabled" in steps["parse_request"]["with"]["knn_facilities_json"]


@pytest.fixture(scope="module")
def es():
    url = os.environ.get("COHORT_TEST_ES_URL")
    if not url:
        pytest.skip("Set COHORT_TEST_ES_URL for tests against a disposable Elasticsearch")
    with requests.Session() as client:
        username = os.environ.get("COHORT_TEST_ES_USER")
        if username:
            client.auth = (username, os.environ["COHORT_TEST_ES_PASSWORD"])

        def request(method, path, body=None):
            return client.request(method, f"{url.rstrip('/')}{path}", json=body, timeout=30)

        yield request


def validate(es, workflow, **overrides):
    params = {
        "cohort_name": "cohort_test",
        "source_prefix": "medical_",
        "source_indices": "medical_test_visit",
        "facilities": [{"index_pattern": "medical_test_visit", "display_name": "Fixture"}],
        "knn_facilities": [],
        "conditions": [],
        "medications": [],
        "icd10": [],
        "gender": "",
        "smoking": "",
        "age_min": "",
        "age_max": "",
    }
    params.update(overrides)
    return es("POST", "/_scripts/painless/_execute", {
        "script": {"source": workflow["consts"]["validate_request"], "params": params},
    })


def test_request_validation_rejects_untrusted_scope_and_invalid_criteria(es, workflow):
    facility = {"index_pattern": "medical_test_visit", "display_name": "Fixture"}
    response = validate(es, workflow,
                        facilities=[{**facility, "f_conditions": "labels"}],
                        conditions=[["type 2 diabetes"], ["hypertension", "high blood pressure"]])
    assert response.ok, response.text
    assert response.json()["result"] == "cohort_test"
    assert validate(es, workflow).ok  # Deliberate unfiltered normalization
    for invalid in (
        {"search_text": "narrative alone"},
        {"search_text": "narrative alone", "knn_facilities": [facility]},
        {"cohort_name": "x/_delete_by_query"},
        {"age_min": "80", "age_max": "60"},
        {"conditions": ["valid", []]},
        {"conditions": ["unbound condition"]},
        {"facilities": [{**facility, "t_conditions": "labels"}]},
        {"facilities": [{**facility, "smoking_aliases": {"Y": "true"}}]},
        {"knn_facilities": [{"index_pattern": "medical_unapproved"}]},
        {"facilities": [{"index_pattern": "medical_test_*", "display_name": "Wildcard"}]},
        {"facilities": [{"index_pattern": "medical_test_visit,cohort_other", "display_name": "Multi"}]},
        {"facilities": [{"index_pattern": "medical_test_visit", "display_name": "Fixture", "patient_id_width": 3.5}]},
        {
            "source_indices": "medical_test_visit,medical_test_lab",
            "facilities": [
                {"index_pattern": "medical_test_visit", "display_name": "Visits"},
                {"index_pattern": "medical_test_lab", "display_name": "Labs"},
            ],
            "knn_facilities": [
                {"index_pattern": "medical_test_visit"},
                {"index_pattern": "medical_test_lab", "embedding_field": "other_vector"},
            ],
        },
    ):
        response = validate(es, workflow, **invalid)
        assert response.status_code == 400, response.text


@pytest.fixture
def indices(es, workflow):
    suffix = uuid4().hex
    source, destination = f"medical_workflow_test_{suffix}", f"cohort_workflow_test_{suffix}"
    target_mapping = next(step for step in workflow["steps"] if step["name"] == "create_cohort_index")
    created = []
    try:
        response = es("PUT", f"/{source}", {"mappings": {"dynamic": False}})
        assert response.ok, response.text
        created.append(source)
        response = es("PUT", f"/{destination}", target_mapping["with"]["body"])
        assert response.ok, response.text
        created.append(destination)
        yield source, destination
    finally:
        for index in reversed(created):
            es("DELETE", f"/{index}")


def run_pass(es, workflow, indices, params, query=None):
    source, destination = indices
    body = {
        "source": {"index": source},
        "dest": {"index": destination, "op_type": "create"},
        "script": {"source": workflow["consts"]["normalize_record"], "params": params},
    }
    if query is not None:
        body["source"]["query"] = query
        body["conflicts"] = "proceed"
    result = es("POST", "/_reindex?refresh=true", body)
    assert result.ok, result.text
    assert result.json()["failures"] == []
    return result.json()


def test_reindex_preserves_evidence_and_confidence_for_multilingual_values(es, workflow, indices):
    source, destination = indices
    base = {
        "المعرف": 23041.0,
        "الديموغرافيا": {"age": "٦٥–٧٥", "sex": "أنثى"},
        "smoke": "غير مدخن",
        "labels": ["سكري النوع الثاني", "hypertension, treated"],
        "كود": "E11.9",
        "story": "Synthetic test record",
    }
    documents = {
        "strict": base,
        "short-no": {**base, "smoke": "N"},
        "partial": {**base, "الديموغرافيا": {"age": "٥٥–٧٥", "sex": "أنثى"}},
        "unknown-smoking": {key: value for key, value in base.items() if key != "smoke"},
        "explicit-unknown-smoking": {**base, "smoke": "unknown"},
        "malformed-age": {**base, "الديموغرافيا": {"age": [65, 75], "sex": "أنثى"}},
        "unknown-gender": {**base, "الديموغرافيا": {"age": "65-75"}},
        "contradictory-age": {**base, "الديموغرافيا": {"age": "35-45", "sex": "أنثى"}},
        "contradictory-gender": {**base, "الديموغرافيا": {"age": "65-75", "sex": "ذكر"}},
        "contradictory-smoking": {**base, "smoke": "مدخن"},
        "condition-substring": {**base, "labels": ["سكري النوع الثاني", "not hypertension, treated"]},
        "code-substring": {**base, "كود": "E11.90"},
    }
    for doc_id, doc in documents.items():
        response = es("PUT", f"/{source}/_doc/{doc_id}?refresh=true", doc)
        assert response.ok, response.text

    facility = {
        "index_pattern": source,
        "display_name": "Fixture",
        "f_patient_id": "المعرف",
        "t_patient_id": "float",
        "patient_id_width": 10,
        "f_age": "الديموغرافيا.age",
        "f_gender": "الديموغرافيا.sex.keyword",
        "f_smoking": "smoke",
        "f_conditions": "labels.keyword",
        "f_icd10": "كود",
        "f_notes": "story",
        "gender_aliases": {"أنثى": "female", "ذكر": "male"},
        "smoking_aliases": {"غير مدخن": "false", "مدخن": "true", "unknown": "false"},
        "conditions_aliases": {"type 2 diabetes": ["سكري النوع الثاني"]},
    }
    result = run_pass(es, workflow, indices, {
        "facility": facility,
        "source_prefix": "medical_",
        "age_min": "60",
        "age_max": "80",
        "gender": "female",
        "smoking": "false",
        "conditions": [["type 2 diabetes"], ["Hypertension, treated"]],
        "medications": [],
        "icd10": ["E11.9"],
    })
    assert result["created"] == 3
    assert result["noops"] == 9

    hits = [
        {"_index": source, "_id": "strict", "_score": 0.95},
        {"_index": source, "_id": "unknown-smoking", "_score": 0.8},
        {"_index": source, "_id": "unknown-gender", "_score": 0.75},
        {"_index": source, "_id": "malformed-age", "_score": 0.6},
        {"_index": "medical_another_index", "_id": "explicit-unknown-smoking", "_score": 0.5},
        {"_index": source, "_id": "contradictory-age", "_score": 0.97},
        {"_index": source, "_id": "contradictory-gender", "_score": 0.97},
        {"_index": source, "_id": "contradictory-smoking", "_score": 0.97},
    ]
    result = run_pass(es, workflow, indices, {
        "facilities": [facility],
        "semantic_patterns": [source],
        "source_prefix": "medical_",
        "age_min": "60",
        "age_max": "80",
        "gender": "female",
        "smoking": "false",
        "hits": hits,
    }, {"ids": {"values": [hit["_id"] for hit in hits]}})
    assert result["created"] == 3
    assert result["version_conflicts"] == 1
    assert result["noops"] == 4

    response = es("GET", f"/{destination}/_search")
    assert response.ok, response.text
    rows = {hit["_source"]["source_doc_id"]: hit["_source"] for hit in response.json()["hits"]["hits"]}
    assert set(rows) == {"strict", "short-no", "partial", "unknown-smoking", "unknown-gender", "malformed-age"}
    assert rows["short-no"]["smoking"] == "false"
    strict = rows["strict"]
    assert strict["match_confidence"] == "strict"
    assert strict["match_method"] == "structured"
    assert strict["patient_id"] == "0000023041"
    assert strict["patient_id_raw"] == "23041.0"
    assert (strict["age_min"], strict["age"], strict["age_max"], strict["age_raw"]) == (65, 70, 75, "٦٥–٧٥")
    assert strict["conditions"] == ["سكري النوع الثاني", "hypertension, treated"]
    assert strict["icd10_codes"] == ["E11.9"]
    assert strict["source_index"] == source
    assert strict["source_field_map"]["gender"] == "الديموغرافيا.sex"
    assert strict["source_field_map"]["conditions"] == "labels"
    assert strict["evidence_snippet"] == "Synthetic test record"
    assert rows["partial"]["match_confidence"] == "probable"
    assert rows["partial"]["match_method"] == "structured"
    candidate = rows["unknown-smoking"]
    assert candidate["match_method"] == "semantic"
    assert candidate["match_confidence"] == "probable"
    assert candidate["smoking"] == "unknown"
    assert candidate["knn_score"] == pytest.approx(0.8)
    assert rows["unknown-gender"]["gender"] == "unknown"
    assert rows["malformed-age"].get("age") is None
