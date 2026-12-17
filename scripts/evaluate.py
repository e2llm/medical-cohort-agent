"""Score a normalized cohort against private MedSynth labels. Only counts are printed."""
import argparse
from collections import Counter
from datetime import date
import json
from pathlib import Path
import re
from secrets import token_hex

from medsynth import load_locale
from medsynth.schemas import all_index_configs

from agent.setup import SetupError
from scripts.stack import Stack


def read_labels(directory):
    def rows(file):
        with (directory / file).open(encoding="utf-8") as src:
            for line in src:
                yield json.loads(line)

    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    if manifest["version"] != 1:
        raise ValueError("Unsupported label format")
    patients = {}
    for p in rows("patients.ndjson"):
        if p["patient_ref"] in patients:
            raise ValueError("Repeated private patient reference")
        patients[p["patient_ref"]] = p
    labels = {}
    for doc in rows("documents.ndjson"):
        key = doc["index"], str(doc["line"])
        if key in labels or doc["patient_ref"] not in patients:
            raise ValueError("Repeated source record or unknown patient in labels")
        patient = patients[doc["patient_ref"]]
        # Match MedSynth's document-date age convention, not the patient's year-end age.
        days = (date.fromisoformat(doc["document_date"]) - date.fromisoformat(patient["date_of_birth"])).days
        labels[key] = {**patient, "age": days // 365, "source": doc["source"]}
    files = manifest["indices"]
    if not files or set(labels) != {(idx, str(n + 1)) for idx, info in files.items() for n in range(info["lines"])}:
        raise ValueError("Truth manifest and document rows disagree")
    return manifest, labels


def verify_sources(stack, manifest):
    for index, info in manifest["indices"].items():
        if not re.fullmatch("medical_[a-z0-9_]+", index):
            raise ValueError("Invalid source name in manifest")
        mapping = stack.es(f"/{index}/_mapping")[index]["mappings"]
        meta = mapping.get("_meta", {}).get("medsynth_source", {})
        if (meta.get("sha256") != info["sha256"] or meta.get("locale") != manifest["locale"]
                or meta.get("document_ids") != "ndjson-line-v1" or not meta.get("complete")
                or stack.es(f"/{index}/_count")["count"] != info["lines"]):
            raise ValueError(f"Source {index} does not match this generation. Re-index the paired data.")


def matches(patient, filters):
    if not filters.get("age_min", 0) <= patient["age"] <= filters.get("age_max", 999):
        return False
    if any(patient[key] != filters[key] for key in ("gender", "smoking") if key in filters):
        return False
    for key, field in (("conditions", "conditions"), ("medications", "medications"), ("icd10", "icd10_codes")):
        if key in filters:
            observed = {v.lower() for v in patient[field]}
            if not any(term.lower() in observed for term in filters[key]):
                return False
    return True


def scores(actual, expected):
    tp = len(actual & expected)
    return {"expected": len(expected), "returned": len(actual), "true_positive": tp,
            "false_positive": len(actual - expected), "false_negative": len(expected - actual),
            "precision": round(tp / len(actual), 4) if actual else None,
            "recall": round(tp / len(expected), 4) if expected else None}


def evaluate(labels, results, filters):
    keys = set()
    strict = set()
    correct = Counter()
    for row in results:
        key = row["source_index"], row["source_doc_id"]
        if key in keys or key not in labels:
            raise ValueError("Repeated or unknown provenance. Check the cohort, scope and label directory.")
        keys.add(key)
        truth = labels[key]
        if row["match_confidence"] == "strict":
            if row["match_method"] != "structured":
                raise ValueError("Semantic evidence cannot verify eligibility")
            strict.add(key)
        for field in ("patient_id", "gender", "smoking"):
            target = truth["id"] if field == "patient_id" else truth[field]
            correct[field] += row.get(field) == (str(target).lower() if field == "smoking" else target)
        correct["age_in_bounds"] += (row.get("age_min") is not None and row.get("age_max") is not None
                                     and row["age_min"] <= truth["age"] <= row["age_max"])
    eligible = {key for key, truth in labels.items() if matches(truth, filters)}

    def patients(selected):
        return {labels[key]["patient_ref"] for key in selected}

    groups = {}
    for key, truth in labels.items():
        groups.setdefault(truth["source"], set()).add(key)

    def breakdown(selected):
        return {"records": scores(selected, eligible),
                "patients": scores(patients(selected), patients(eligible)),
                "by_source": {source: scores(selected & group, eligible & group)
                              for source, group in sorted(groups.items())}}

    return {"strict": breakdown(strict), "including_candidates": breakdown(keys),
            "normalization": {"records": len(keys), "correct": dict(correct)}}


def reference_inputs(manifest, filters, name, search_text):
    """Oracle field bindings for repeatable workflow tests only. Never supplied to the agent."""
    locale = load_locale(manifest["locale"])
    configs = []
    fields = {"name": "patient_name", "notes": "free_text"}
    for index, facility_id, _ in all_index_configs(locale):
        if index not in manifest["indices"]:
            continue
        fac = locale.facility_by_id[facility_id]
        mapping = locale.field_names[facility_id]
        config = {"index_pattern": index, "display_name": fac["name"],
                  "t_patient_id": fac["id_type"], "patient_id_width": 9 if locale.code == "he_IL" else 0}
        for key in "patient_id name age gender smoking conditions medications icd10 notes department diagnosis date".split():
            config["f_" + key] = mapping.get(fields.get(key, key)) or ""
        configs.append(config)
    if len(configs) != len(manifest["indices"]):
        raise ValueError("Manifest contains indices outside this locale")
    request = {"cohort_name": name, "facilities": json.dumps(configs, ensure_ascii=False)}
    request.update({key: (value if isinstance(value, str) else json.dumps(value, ensure_ascii=False))
                    for key, value in filters.items()})
    if search_text:
        request["search_text"] = search_text
        request["knn_facilities"] = json.dumps([{"index_pattern": c["index_pattern"]} for c in configs])
    return request


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--truth-dir", type=Path, required=True)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--cohort", help="Suffix of an existing agent-built cohort")
    action.add_argument("--run-reference", action="store_true", help="Run the workflow directly with known bindings")
    parser.add_argument("--search-text", help="Enable semantic candidates in a reference run")
    parser.add_argument("--age-min", type=int)
    parser.add_argument("--age-max", type=int)
    parser.add_argument("--gender", choices=["male", "female"])
    parser.add_argument("--smoking", choices=["true", "false"])
    for arg in ("conditions", "medications", "icd10"):
        parser.add_argument("--" + arg, action="append", help="Canonical value. Repeat for alternatives.")
    args = parser.parse_args()
    if args.search_text and not args.run_reference:
        parser.error("--search-text requires --run-reference")
    filters = {key: getattr(args, key) for key in ("age_min", "age_max", "gender", "smoking", "conditions",
                                                  "medications", "icd10") if getattr(args, key) is not None}
    if "smoking" in filters:
        filters["smoking"] = filters["smoking"] == "true"
    if not 0 <= filters.get("age_min", 0) <= filters.get("age_max", 999):
        parser.error("Invalid age bounds")
    stack = Stack()
    manifest, labels = read_labels(args.truth_dir)
    verify_sources(stack, manifest)
    name = args.cohort
    run = {}
    if args.run_reference:
        name = "reference_" + token_hex(6)
        execution = stack.run_workflow(stack.workflow_for("build_cohort"),
                                       reference_inputs(manifest, filters, name, args.search_text))
        run["execution_id"] = execution["id"]
        steps = {step["stepId"]: step["status"] for step in execution["stepExecutions"]}
        if args.search_text and steps.get("record_semantic_status") != "completed":
            raise SetupError(f"Semantic pass disabled or failed in {execution['id']}. Check Workflows history.")
    report = evaluate(labels, stack.cohort(name), filters)
    print(json.dumps({"cohort": name, "locale": manifest["locale"], **run, **report}, indent=2))


if __name__ == "__main__":
    try:
        main()
    except (SetupError, OSError, ValueError, KeyError) as exc:
        raise SystemExit(str(exc) if isinstance(exc, (SetupError, ValueError)) else
                         "Could not load paired labels, source mappings or normalized results.") from None
