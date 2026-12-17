# Upgrade and maintenance

## From the hackathon or the 9.4 demo

Use a **fresh project and volumes** for the new demo. The project uses Compose-managed volume names. Back up old data and the original encryption settings before any migration. Connecting a fresh key to old saved objects can make existing connector credentials unreadable. Do not attach this demo directly to a production cluster.

Compare your local `.env` with `.env.example`. Keep your previous file private. If you use an existing directory, preserve the original environment outside the checkout, then run `python3 scripts/init_env.py`. Set `ELASTIC_VERSION=9.6.0`, a new project name, and explicit model routing. Offline is the default. The previous OpenAI-only cloud demo requires `INFERENCE_MODE=cloud`. A previously configured OpenAI key does not enable cloud access by itself.

| Earlier setup | Current behavior |
|---|---|
| Manual Kibana GenAI connector and `connector_id` | Elasticsearch `chat_completion` inference endpoint and `inference_id`. [Model configuration](https://www.elastic.co/docs/explore-analyze/ai-features/agent-builder/models) |
| Internal workflow import and conditional Liquid guard | Public [Workflows APIs](https://www.elastic.co/docs/api/kibana/operation/operation-get-workflows), stable IDs and an optional single semantic search |
| Regenerate all templates, recreate every index | Generate in memory, explicit source scopes, reuse content hashes and one-based source line IDs |
| Cached Israeli field maps and global nine-digit ID padding | Discover from live records, configure ID width only with source-specific evidence |
| Destructive cohort rebuild | A fresh suffix on every run. Use the saved index for follow-ups |
| E5 presumed everywhere | Select a multilingual embedding model explicitly. The cloud endpoint ID `e5_embedder` is a compatibility name only |

Check [Kibana breaking changes](https://www.elastic.co/docs/release-notes/kibana/breaking-changes) and [Elasticsearch release notes](https://www.elastic.co/docs/release-notes/elasticsearch) when changing versions. The original infographic and legacy Hebrew mappings remain as historical material. For current mappings, run `python3 elasticsearch/generate_templates.py --locale ar_SA --output-dir output/templates`.

## Local verification and release order

1. Build and test MedSynth first. Its distribution name is `e2llm-medsynth`. The module and executable are both `medsynth`. Validate that the wheel includes all six locales, excludes private labels and installs without the LLM extra.
2. With the two checkouts side by side, install `python3 -m pip install -r requirements-dev.txt ../medsynth` and run `python3 -m pytest -q`. Refresh the Saudi and Mexican sample directories from the paired package when its seeded generation changes. Keep the legacy Hebrew regression corpus intact.
3. Run [the Podman verification](OFFLINE.md#disconnected-integration-test) and the live [discovery demo](../examples/discovery/README.md). Compare workflow and agent [scores](EVALUATION.md). Confirm resource isolation and review the [demo boundaries](SECURITY.md).
4. For each paired release, verify MedSynth on PyPI first. The cohort CI job installs the exact public version. There is no cohort release or publication step in CI.

Refresh dependency pins with `uv pip compile requirements.in --upgrade --no-emit-index-url -o requirements.txt`. Check the resulting pins, audit them and rebuild the wheelhouse. Keep image versions aligned in Compose, configuration examples, setup, staging and integration tests. Dependabot covers pip and Actions. The optional manual image scan reports upstream package findings separately.
