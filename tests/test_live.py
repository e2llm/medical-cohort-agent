"""Run only in the isolated project created by scripts/test_podman.sh."""
from collections import Counter
import json
import os
from pathlib import Path
from secrets import token_hex

import pytest

from agent.setup import WORKFLOW_ID
from scripts.evaluate import evaluate, read_labels, reference_inputs, verify_sources
from scripts.examples import DISCOVERY
from scripts.stack import Stack

pytestmark = [pytest.mark.live, pytest.mark.skipif(os.getenv("COHORT_TEST_LIVE") != "1",
                                                  reason="requires disposable Podman stack")]


def test_agent_and_discovery_fixture():
    stack = Stack()
    agent = stack.kb("/api/agent_builder/agents/medical-data-agent")
    assert DISCOVERY in agent["configuration"]["instructions"]
    name = "test_" + token_hex(5)
    facility = dict(index_pattern=DISCOVERY, display_name="Synthetic clinic", f_age="سنوات_العمر.keyword",
                    f_patient_id="mrn", f_conditions="تشخيصات", f_smoking="tobacco_now")
    stack.run_workflow(WORKFLOW_ID, {"cohort_name": name, "facilities": json.dumps([facility]),
                                     "age_min": "61", "smoking": "true", "conditions": '["DM2"]'})
    assert {(r["source_doc_id"], r["match_confidence"]) for r in stack.cohort(name)} == {
        ("1", "strict"), ("3", "probable")}


def test_reference_retrieval_and_truth():
    stack = Stack()
    manifest, labels = read_labels(Path("labels"))
    verify_sources(stack, manifest)
    filters = {"icd10": ["E11"], "age_min": 41}
    name = "test_" + token_hex(5)
    stack.run_workflow(WORKFLOW_ID, reference_inputs(manifest, filters, name, "السكري النوع الثاني"))
    rows = stack.cohort(name)
    methods = Counter(r["match_method"] for r in rows)
    assert 0 < methods["semantic"] <= 12
    report = evaluate(labels, rows, filters)
    assert report["strict"]["patients"]["true_positive"] == 5
    assert report["strict"]["records"]["false_positive"] == 0
    assert report["strict"]["records"]["true_positive"] == 10
