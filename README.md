# Medical Cohort Agent

Ask a question across unfamiliar databases, inspect how the agent reconciles their fields, and keep the normalized records for follow-up analysis. Run the demonstration in a disconnected network with local models, or choose a cloud provider for synthetic data.

**The agent decides which fields mean the same thing.** It inspects mappings and samples, proposes translations and conversions, and explains gaps. An [Elastic Workflow](workflow/README.md) validates that plan and applies it consistently to each source record. You can inspect the source, field map, evidence and confidence behind each result.

The main example uses fictional Saudi facilities with Arabic and English records. A [fleet maintenance example](examples/maintenance/README.md) applies the same workflow to two depots. The project began at the Elastic Agent Builder hackathon.

> Use only synthetic data on a dedicated evaluation stack. This demonstration has no clinical validation and must never guide patient care. [Security and limitations](docs/SECURITY.md)

## What to show in five minutes

1. **Discover.** Ask Medical Cohort Agent to inspect the available sources and propose a field map. Compare exact ages at a hospital with age bands at a clinic and missing smoking data at a lab.
2. **Introduce an unfamiliar source.** Show [six records from another clinic](examples/discovery/README.md). The agent receives the index name only. Ask how that clinic represents the same concepts.
3. **Build.** Ask for a new cohort of patients over 60 with type 2 diabetes and current tobacco use. Ask which criteria each source can actually establish.
4. **Inspect.** Request counts and uncertain matches by facility. Look at the original field names and age bounds. Ask for another breakdown against the saved cohort.
5. **Change industries.** Find out-of-warranty vehicles with brake wear across English and Spanish service logs.

```mermaid
flowchart LR
  Q[Question] --> A[Agent Builder]
  A <-->|Mappings and samples| S[(Approved source indices)]
  A -->|Criteria and field bindings| W[Elastic Workflow]
  S -->|Original records| W
  W -->|Structured matches| C[(New normalized index)]
  W -->|Optional similarity candidates| C
  C -->|Follow-up queries| A
  G[MedSynth] --> S
  G -.->|Private labels| E[Offline evaluation]
  C -.-> E
```

## Run locally

Use Python 3.11–3.13, Podman with `podman-compose` or Docker Compose, and matching Elasticsearch and Kibana **9.6.0** images. The one-node stack starts a trial on a fresh volume. Continued self-managed use of [Elastic Workflows requires an Enterprise subscription](https://www.elastic.co/docs/explore-analyze/ai-features/agent-builder/agents-and-workflows). Keep your credentials and encryption key with those volumes.

### 1. Stage the application

Start on a connected staging machine. The Python package [MedSynth](https://pypi.org/project/e2llm-medsynth/) supplies the source schemas and the optional data generator.

```bash
git clone https://github.com/e2llm/medical-cohort-agent.git
cd medical-cohort-agent
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install -r requirements.txt e2llm-medsynth==0.2.0
podman pull docker.elastic.co/elasticsearch/elasticsearch:9.6.0
podman pull docker.elastic.co/kibana/kibana:9.6.0
python3 scripts/init_env.py
```

Use `docker pull` with Docker. For a disconnected destination, follow [offline staging](docs/OFFLINE.md). Setup never installs packages or pulls Elastic images.

`init_env.py` creates an owner-only `.env` with random passwords and a Kibana encryption key. It refuses to overwrite an existing file. If you have an old checkout, follow the [migration notes](docs/UPGRADE.md) before starting it.

### 2. Choose model routing

| Mode | Settings in `.env` | Network boundary |
|---|---|---|
| Offline, default | `INFERENCE_MODE=offline` and local chat and embedding URLs and models | Internal container network with the supplied overlay and local model container |
| Private LAN | Offline with `OFFLINE_ALLOW_LAN=true` and private model addresses | Standard networking. Enforce isolation at the host or network boundary |
| Cloud | `INFERENCE_MODE=cloud` and `OPENAI_API_KEY` | The provider receives model inputs including samples, notes, questions and tool results |

**For a first cloud demo**, set `INFERENCE_MODE=cloud` and supply `OPENAI_API_KEY` in `.env`. The default chat model is GPT-6.1 Terra. **For a disconnected demo**, leave the offline default and start your staged model server before the next step. You need a chat model with streaming tool calls even if you skip embeddings.

The [model guide](docs/LLM-TOOL-CALLING.md) covers joining a model server to the internal network, streaming tool calls, embedding dimensions and endpoint configuration. Model URLs must be reachable from Elasticsearch. Synthetic data generation can run entirely without inference.

### 3. Start the demo

```bash
bash scripts/demo_setup.sh
```

Setup starts the services, configures the Kibana system user, creates inference endpoints, loads the selected files and provisions the workflow, tool and agent. For rootful Podman on an internal network, open the printed private Kibana address from the Podman host. The standard loopback address is `http://localhost:5601`.

### 4. Try a six-record mystery clinic

Use the setup account for these commands. They add a clinic with previously unknown fields and grant a fresh presenter account access to just that clinic. Pick a password of at least 12 characters. If you used `--no-embed`, keep that flag on the `agent/setup.py` command.

```bash
python3 -m scripts.examples discovery
python3 agent/setup.py --locale ar_SA --include-source medical_dunes_encounter
python3 scripts/demo_role.py --username dunes-demo --source-index medical_dunes_encounter
python3 -m scripts.discover --username dunes-demo
```

Expect **one strict match and one uncertain age band**. This check calls the chat model, checks that it inspected the mappings and sampled records, and verifies the two stored matches. See the [answer key](examples/discovery/README.md). For open-ended conversation run `python3 -m scripts.chat --username dunes-demo`. Try these two messages in sequence.

> Inspect only medical_dunes_encounter. Show me the field map, then build demo01 for current smokers over 60 with the exact diagnosis DM2. Use structured evidence only. Omit identifiers.

> Explain why one age is uncertain. Use the saved cohort.

To explore the full Saudi corpus, [create a separate presenter account](docs/DEMO-ROLE.md) after loading all sources. Ask for patients aged 41 or older with code E11 across the ten Saudi indices. The structured baseline finds ten records for five people.

You can also use **Agent Builder → Medical Cohort Agent** in Kibana and select the configured chat model. For Terra, the terminal client automatically sends `reasoning_level=none` for tool calls. Use the terminal if the UI doesn't expose that option. Each build needs a new name. Type `/new` to start another conversation or `/quit` to exit.

### Setup options

| Option | Effect |
|---|---|
| `--no-embed` | Skip embedding requests and disable semantic retrieval. Structured age overlaps can still be uncertain |
| `--locale es_MX` | Load Mexican sources and update the agent and workflow scope |
| `--data-dir DIR` | Load registered source names from another directory for this locale |
| `--include-source medical_dunes_encounter` | Allow discovery of an existing additional index without changing its contents |
| `--skip-compose` | Provision a running stack using configured addresses |
| `--replace-source` | **Delete and rebuild** the concrete registered source indices represented by the selected input files |

A repeat setup reuses unchanged, complete sources with matching counts. A changed dataset requires explicit replacement or a fresh stack. Setup updates the same medical agent and workflow in the selected space. Use separate projects for independent demos.

## Interpreting the result

`cohort_<name>` contains one row per matched **source document**. One person may have several rows or appear in multiple confidence groups. The distinct-patient aggregation is an estimate and assumes identifiers share a namespace across sources.

- **Strict** means all requested structured predicates held on that document. Unknown values cannot satisfy a required filter.
- **Probable, structured** covers partial age-band overlap or a source assigned limited confidence.
- **Probable, semantic** means a note was retrieved for review. One search selects up to 12 neighbors across the chosen sources. Contradictory age, gender or smoking evidence excludes the candidate. Similarity alone cannot establish a diagnosis, medication, or negation.

Each build creates a new index. Reusing a name fails safely. Follow-up analysis can use ES|QL on the saved index, for example with a suffix of `demo01`.

```esql
FROM cohort_demo01
| STATS records = COUNT(*), people = COUNT_DISTINCT(patient_id) BY source_facility, match_confidence
| SORT records DESC
```

Inspect `source_field_map`, `source_doc_id`, `source_index`, `evidence_snippet`, `match_method` and `match_explanation`. Check the workflow's semantic status before interpreting zero candidates. A failed build may leave an incomplete index. [Workflow contract](workflow/README.md)

## Data and evaluation

| Locale | Bundled demonstration |
|---|---|
| `ar_SA` | 50 synthetic patients, 188 documents, Arabic and English |
| `es_MX` | 50 synthetic patients, 203 documents, Spanish with varied writing styles |
| `he_IL` | The original 500-patient, 2,053-document regression corpus in the root of `sample_data/` |
| `ar_EG`, `es_ES`, `es_AR` | Supplied by the MedSynth package |

The agent has no cached facility mappings. The indexer uses MedSynth's schemas to create the indices and embed the correct text fields. A separate [evaluation command](docs/EVALUATION.md) uses known bindings to isolate workflow behavior or scores a cohort built by the live agent. Private labels stay outside Elasticsearch.

```bash
python3 scripts/metrics.py
python3 scripts/metrics.py --locale es_MX
python3 -m pip install -r requirements-dev.txt
python3 -m pytest -q
```

The opt-in [Podman integration test](docs/OFFLINE.md#disconnected-integration-test) provisions a disposable stack. See [maintenance and migration](docs/UPGRADE.md) for releases and dependency checks.

## License

[MIT](LICENSE)
