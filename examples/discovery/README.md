# Discover a clinic the agent has never seen

Start the [Saudi demonstration](../../README.md#run-locally). The six records in `medical_dunes_encounter.ndjson` have a different schema from every MedSynth facility. They are synthetic. The fixture loader creates a data index and checks ownership on reruns. It never gives the assistant a field map.

## Add the source

```bash
python3 -m scripts.examples discovery
python3 agent/setup.py --locale ar_SA --include-source medical_dunes_encounter
```

Keep any original `--data-dir` and `--no-embed` options on the second command. Add the new index to the [presenter's allowed source list](../../docs/DEMO-ROLE.md) when creating the demo account. The extra source has no embeddings.

## Run the conversation

Start a new conversation with Medical Cohort Agent. For a presenter with access to only this clinic, run `python3 scripts/demo_role.py --username dunes-demo --source-index medical_dunes_encounter` once, then `python3 -m scripts.chat --username dunes-demo`. If that username already exists, reuse it or choose a fresh one for a different scope. Ask for a draft first.

> Inspect only medical_dunes_encounter. How does it record age, diagnoses and current tobacco use? Propose a field map for people over 60 with the exact diagnosis DM2 who currently use tobacco. Explain the limits of the data. Stop before executing.

Then ask it to apply the mapping. Choose a new suffix each time.

> Build dunes_demo01 now with structured evidence only. Keep partially overlapping age bands as probable. Report document counts and the number of unique people in each group. Omit all identifiers.

Ask for the justification for the probable record using the saved cohort. You can also run the whole check in one request.

```bash
python3 -m scripts.discover --username dunes-demo
```

This calls the selected chat model. In cloud mode this incurs provider cost. It checks the Agent Builder tool trace for a mapping lookup, sampling and a workflow call, then compares the stored rows with the fixture. The script prints a summary without raw chat or identifiers. A live model can make mistakes or pause for clarification. Inspect Workflows history on failure. The model sees source values during discovery and may repeat them in the chat UI, even when asked to omit identifiers.

## Presenter’s answer key

| Source row | Expected outcome | Reason |
|---|---|---|
| 1 | Strict | Age 66, DM2, current use |
| 2 | Excluded | No current use |
| 3 | Probable | Age band 60–70 overlaps the threshold of 61 |
| 4 | Excluded | Age 58 |
| 5 | Excluded | The family-history mention in prose cannot establish the requested structured diagnosis |
| 6 | Excluded | Current use is missing |

A fresh query over `cohort_dunes_demo01` should therefore return **two records and two distinct IDs**. Check `age_raw` and `match_explanation` on each. The scripted verifier checks both original record references so a lucky count alone cannot pass.
