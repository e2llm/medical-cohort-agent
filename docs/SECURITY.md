# Security scope and image findings

Use a dedicated, single-node demo deployment with fictional records. Protect model endpoints, workflow history, chat transcripts, evidence snippets, cohort indices and source samples like the data they contain. Generated IDs may coincide with real identifiers. Keep all clinical systems separate.

## Operating boundaries

- Use local inference and the [internal network](OFFLINE.md) for disconnected demos. A cloud model receives prompts, tool outputs and samples, and a cloud embedding service receives source narratives and questions. Source data can contain malicious instructions. Treat model-generated plans as untrusted input and inspect them before high-impact operations.
- Use the [presenter role](DEMO-ROLE.md) for demos. The agent's instructions guide discovery. Elasticsearch permissions enforce access. Workflow validation separately checks target names, source scopes, bindings and predicates. Restrict who can edit workflows or tools.
- Only bind published ports to loopback. The container network uses HTTP and basic authentication. Put shared access behind authenticated TLS with a trusted CA. A LAN model host needs its own network controls. This stack is unsuitable for public exposure.
- Keep `.env` owner-readable. Generate a unique encryption key per stack. Never publish Compose config output, raw debug traces, credentials or private evaluation labels. The model can repeat synthetic identifiers even when asked to omit them. The scripted discovery check prints verified counts instead of raw chat. It cannot redact Kibana history.
- Keep demo data immutable while scoring. The loader requires explicit `--replace-source` to delete matching registered indices. This option can remove data in existing indices of the same name. Use it only on a disposable stack. No cleanup tool should delete unrelated volumes.

## Before running a demo

This project uses Elasticsearch and Kibana 9.6.0 on Linux. We found upstream dependency alerts in both images, including high-severity package findings. Keep the demo isolated and check [Elastic security announcements](https://discuss.elastic.co/c/announcements/security-announcements/31) before choosing an image for a shared environment. The [upgrade notes](UPGRADE.md) cover retesting after a change.
