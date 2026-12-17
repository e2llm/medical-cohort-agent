# Restricted demo account

Run stack and dataset setup with an administrator. Then create a native user for the demo itself. The role grants read access to the specified source indices, creates cohort documents in the demo output namespace, and lets the user open the agent and execute workflows in one Kibana space. [Agent Builder permissions](https://www.elastic.co/docs/explore-analyze/ai-features/agent-builder/permissions) · [Workflows permissions](https://www.elastic.co/docs/explore-analyze/workflows/get-started/setup)

For the full Saudi demo including Dunes, load [the additional clinic](../examples/discovery/README.md#add-the-source) first. Create the account once, after you decide which sources the presenter should see. For the ten Saudi indices alone, omit the final `--source-index medical_dunes_encounter` argument.

```bash
source_args=()
for file in sample_data/ar_SA/*.ndjson; do
  index="${file##*/}"
  source_args+=(--source-index "${index%.ndjson}")
done
python3 scripts/demo_role.py --username cohort-demo "${source_args[@]}" --source-index medical_dunes_encounter
```

An existing presenter will not automatically gain access to new sources. Use a fresh username if you change the scope. For other locales or generated data, use your actual source directory or specify each loaded source explicitly. The script prompts for a password and checks that the new user can open the agent. It creates a role named after the username with a `-role` suffix and leaves existing users and roles intact.

For the maintenance example, after provisioning that dataset and agent, run:

```bash
python3 scripts/demo_role.py --variant maintenance --username fleet-demo \
  --agent-id fleet-maintenance \
  --source-index maintenance_north_jobs \
  --source-index maintenance_port_inspections
```

Sign in to Kibana with the demo account and select the loaded agent and chat inference model. Supply `--space` when you installed the demo agent and workflow in a different Kibana space. For a private agent, setup grants the new user the **User** access level without changing the agent's visibility. [Per-agent access controls](https://www.elastic.co/docs/explore-analyze/ai-features/agent-builder/custom-agents#per-agent-access-controls)

## What the demo account can do

| Scope | Granted operations |
| --- | --- |
| Exact source indices | Read documents and mappings |
| `cohort_*` for medical, `fleet_*` for maintenance | Create indices and documents, reindex into those indices, refresh and read results |
| Elasticsearch cluster | Discover and invoke inference endpoints and run the workflow's inline Painless validation |
| Selected Kibana space | Read Agent Builder assets and use the agent, read and execute accessible workflows |

The Painless, reindex, and refresh permissions use exact Elasticsearch action names checked against 9.6.0. The role excludes source writes, output deletion, and agent, tool, workflow, and inference endpoint administration. Use a dedicated demo space when limiting which workflows the user can execute. [Elasticsearch privileges](https://www.elastic.co/docs/reference/elasticsearch/security-privileges) · [Kibana feature privileges](https://www.elastic.co/docs/deploy-manage/users-roles/cluster-or-deployment-auth/kibana-privileges)
