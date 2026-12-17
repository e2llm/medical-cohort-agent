# Fleet maintenance across two depots

Run this after [model and stack setup](../../README.md#run-locally). It adds two fictional maintenance sources, a workflow, a tool and a second agent. The medical demo remains available.

```bash
python3 -m scripts.examples maintenance --verify
```

The verification step runs known reference bindings without sending anything to the chat model. It expects two strict jobs on a single vehicle and one probable job on another vehicle. It leaves a uniquely named `fleet_review_*` index for inspection. Omit `--verify` to provision only.

## Ask Fleet Maintenance

[Create the fleet presenter account](../../docs/DEMO-ROLE.md), then run `python3 -m scripts.chat --fleet --username fleet-demo`.

> Inspect both depots. Which fields describe the vehicle, age, warranty status and brake wear? Show how you would reconcile the English and Spanish labels. Wait for approval.

> Find jobs for out-of-warranty vehicles at least five years old with brake wear. Build a new review index. How many jobs and how many distinct vehicles qualify? Which job is uncertain?

North uses English work codes and booleans. Port uses Spanish findings, local warranty labels and age bands. The two records for vehicle 007 should retain their leading zeros, even though the depots record service age differently. A second vehicle has an age range of 4–6 years. Its record stays probable. Unknown warranty coverage cannot establish eligibility.

## What transfers to another industry

[The scenario adapter](../../scripts/examples.py) substitutes a fixed domain vocabulary in the shared [workflow](../../workflow/build_cohort.yaml) at provision time. It changes input names, output fields, allowed source names, categorical values, and destination prefix. The inspection, source validation, normalization, provenance and counting logic stays shared. Fleet uses structured matching only.

[The agent instructions](agent.json) describe the desired fields. The model must discover actual depot bindings. Reference bindings in the smoke test are never attached to the agent. The adapter fits domains with entity identifiers, event records, categories and numeric ranges. A business rule involving a sequence of repairs or a join across orders would need its own execution logic.
