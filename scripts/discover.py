"""Run the live discovery exercise and verify stored results without displaying raw chat or IDs."""
import argparse
from collections import Counter
from getpass import getpass
from secrets import token_hex

from agent.setup import SetupError
from scripts.examples import DISCOVERY
from scripts.stack import Stack


def question(name):
    return (
        f"Use only {DISCOVERY}. Discover the schema from its mapping and records, then execute "
        f"build_cohort now with cohort_name {name} for patients over 60 with DM2 and current "
        "tobacco use. DM2 is the exact diagnosis label. Use only structured evidence, no semantic "
        "pass. Include age bands that overlap as probable. Report counts and the field names you "
        "mapped. Do not quote individual values, patient names or identifiers, even as examples."
    )


def verify(reply, get_rows, name):
    """Verify discovery and execution separately from the model's natural-language summary."""
    steps = [step for step in reply.get("steps", []) if step.get("type") == "tool_call"]
    tools = [step.get("tool_id") for step in steps]
    builds = [s for s in steps if s.get("tool_id") == "build_cohort"
              and s.get("params", {}).get("cohort_name") == name]
    if not builds:
        raise SetupError("No build_cohort call for this run. Check the conversation for a clarification.")
    before = set(tools[:steps.index(builds[-1])])
    if not {"platform.core.get_index_mapping", "platform.core.search"} <= before:
        raise SetupError("Could not verify mapping inspection and sampling before the build.")
    params = builds[-1]["params"]
    if params.get("age_min") != "61" or params.get("smoking") != "true":
        raise SetupError("The agent selected different eligibility bounds. Inspect the workflow inputs.")
    expected = Counter({(DISCOVERY, "1", "structured", "strict"): 1,
                        (DISCOVERY, "3", "structured", "probable"): 1})
    rows = get_rows(name)
    actual = Counter((row["source_index"], row["source_doc_id"], row["match_method"],
                      row["match_confidence"]) for row in rows)
    if actual != expected:
        raise SetupError("Stored results differ from the fixture. Check the workflow mapping and criteria.")
    if len({row.get("patient_id") for row in rows if row.get("patient_id")}) != 2:
        raise SetupError("Expected two distinct patient IDs. Check the identifier binding.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--username", help="Demo account, prompts for its password (defaults to configured account)")
    args = parser.parse_args()
    stack = Stack()
    if args.username:
        stack.es_auth = stack.kb_auth = (args.username, getpass("Demo password: "))
    name = "dunes_" + token_hex(6)
    print(f"Running discovery for cohort_{name}.", flush=True)
    result = stack.converse(question(name))
    verify(result, stack.cohort, name)
    print("Verified mapping lookup, sample search, and workflow execution. One strict and one probable record.")


if __name__ == "__main__":
    try:
        main()
    except SetupError as exc:
        raise SystemExit(str(exc)) from None
