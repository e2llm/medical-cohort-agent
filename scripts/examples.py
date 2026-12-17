"""Load a surprise source or a separate fleet maintenance scenario."""
import argparse
from hashlib import sha256
import json
import re
from secrets import token_hex

from agent import setup
from scripts.stack import ROOT, Stack

EXAMPLES = ROOT / "examples"
FLEET_SOURCES = ("maintenance_north_jobs", "maintenance_port_inspections")
FLEET_WORKFLOW = "workflow-build-fleet-review"
FLEET_TOOL = "build_fleet_review"
DISCOVERY = "medical_dunes_encounter"


def load_fixture(stack, folder, index):
    raw = (EXAMPLES / folder / f"{index}.ndjson").read_bytes()
    digest = sha256(raw).hexdigest()
    docs = [json.loads(line) for line in raw.splitlines()]
    current = stack.es(f"/{index}/_mapping", missing_ok=True)
    if current is None:
        stack.es(f"/{index}", "PUT", body={
            "settings": {"number_of_replicas": 0},
            "mappings": {"_meta": {"example_digest": digest}, "date_detection": False},
        })
    elif current.get(index, {}).get("mappings", {}).get("_meta", {}).get("example_digest") != digest:
        raise setup.SetupError(f"Refusing to modify existing source {index}")
    for number, document in enumerate(docs, 1):
        path = f"/{index}/_doc/{number}"
        previous = stack.es(path, missing_ok=True)
        if previous is None:
            stack.es(f"/{index}/_create/{number}", "PUT", body=document)
        elif previous["_source"] != document:
            raise setup.SetupError(f"Existing example {index} differs, use a fresh project.")
    stack.es(f"/{index}/_refresh", "POST")
    print(f"{index} ready with {len(docs)} fixture documents.")


# Translate whole identifiers in the shared workflow before importing it. No source
# bindings or user input go through this translation. The resulting tool, mappings,
# script params, output fields and aggregations all use the fleet vocabulary.
FLEET_TERMS = {
    "patient": "asset", "patients": "assets", "Patient": "Asset",
    "facility": "depot", "facilities": "depots", "Facility": "Depot",
    "gender": "powertrain", "male": "diesel", "female": "electric",
    "smoking": "under_warranty", "conditions": "faults", "medications": "repairs",
    "icd10": "fault", "diagnosis": "finding", "clinical": "work",
    "department": "workshop", "medical": "maintenance", "cohort": "fleet",
}


def fleet_workflow():
    # Source scope is a deployment decision. Individual field maps are agent decisions.
    text = setup.render_workflow(setup.WORKFLOW_PATH, {
        "source_prefix": "maintenance_", "source_indices": ",".join(FLEET_SOURCES),
        "semantic_enabled": False, "embedding_inference_id": "",
    })
    text = text.replace("Build Patient Cohort", "Build Fleet Review").replace("ICD-10", "fault")
    return re.sub(r"[A-Za-z0-9]+", lambda match: FLEET_TERMS.get(match[0], match[0]), text)


def configure_fleet(stack):
    args = stack.kb_url, stack.kb_auth
    workflow_id = setup.import_workflow(*args, workflow_id=FLEET_WORKFLOW, workflow_yaml=fleet_workflow())
    tool_id = setup.setup_workflow_tool(
        *args, workflow_id, tool_id=FLEET_TOOL,
        description="Normalize independently discovered depot job records into a new fleet_<fleet_name> index.",
    )
    config = json.loads((EXAMPLES / "maintenance" / "agent.json").read_text(encoding="utf-8"))
    setup.setup_agent(*args, [*setup.TOOL_IDS, tool_id], agent_id="fleet-maintenance", agent_config=config)


def verify_fleet(stack):
    # Known bindings only for the reproducible smoke test, never part of the agent prompt.
    depots = [
        {"index_pattern": FLEET_SOURCES[0], "display_name": "North", "f_asset_id": "reg",
         "f_age": "service_years", "f_faults": "work_codes", "f_under_warranty": "covered",
         "f_powertrain": "fuel", "f_notes": "tech_note", "f_date": "logged"},
        {"index_pattern": FLEET_SOURCES[1], "display_name": "Port", "f_asset_id": "unidad",
         "f_age": "años", "f_faults": "hallazgos", "f_under_warranty": "garantía",
         "f_powertrain": "motor", "f_notes": "nota", "f_date": "fecha",
         "under_warranty_aliases": {"no": "false", "sí": "true"},
         "powertrain_aliases": {"D": "diesel", "E": "electric"},
         "faults_aliases": {"brake wear": ["frenos gastados"]}},
    ]
    name = "review_" + token_hex(5)
    stack.run_workflow(stack.workflow_for(FLEET_TOOL), {
        "fleet_name": name, "depots": json.dumps(depots, ensure_ascii=False),
        "faults": '["brake wear"]', "under_warranty": "false", "age_min": "5",
    })
    hits = stack.es(f"/fleet_{name}/_search")["hits"]["hits"]
    actual = sorted((hit["_source"]["asset_id"], hit["_source"]["match_confidence"]) for hit in hits)
    if actual != [("007", "strict"), ("007", "strict"), ("014", "probable")]:
        raise setup.SetupError("Unexpected fleet results")
    print(f"Verified fleet_{name}. Two strict jobs on one asset, one uncertain age range on a second.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scenario", choices=["discovery", "maintenance"])
    parser.add_argument("--verify", action="store_true", help="Run a deterministic fleet smoke test")
    args = parser.parse_args()
    if args.scenario == "discovery" and args.verify:
        parser.error("--verify applies to maintenance only")
    stack = Stack()
    if args.scenario == "discovery":
        load_fixture(stack, args.scenario, DISCOVERY)
        print(f"Re-run agent/setup.py with your original options plus --include-source {DISCOVERY}.")
    else:
        for name in FLEET_SOURCES:
            load_fixture(stack, args.scenario, name)
        configure_fleet(stack)
        if args.verify:
            verify_fleet(stack)


if __name__ == "__main__":
    try:
        main()
    except setup.SetupError as exc:
        raise SystemExit(str(exc)) from None
