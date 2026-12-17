# Run without Internet access

The default offline setup uses a dedicated internal Compose network. Run the local chat server and embedding server on that network with model weights already staged. The host still needs Python, a container engine, and access to the private service addresses. On Podman use rootful mode for this arrangement. For a private model server on a separate machine, see the [LAN option](LLM-TOOL-CALLING.md). LAN mode relies on your network controls for isolation.

## Connected staging machine

Match the target operating system, CPU architecture and Python minor version. Use a clean checkout of the agent. The staging script downloads MedSynth 0.2.0 from PyPI. Stage only public project files and designated artifacts. Leave behind credentials, model caches containing tokens, private labels, machine configuration, and deployment logs.

```bash
bash scripts/stage_wheels.sh wheelhouse e2llm-medsynth==0.2.0
for service in elasticsearch kibana; do
  image="docker.elastic.co/$service/$service:9.6.0"
  podman pull "$image"
  podman save -o "$service.tar" "$image"
done
sha256sum elasticsearch.tar kibana.tar > images.sha256
```

Stage the model server image and weights separately, subject to their licenses. Include `docker.io/library/python:3.12-slim` for the optional protocol test. Verify publisher digests, scan the actual images and transfer the manifests over an authenticated channel. A checksum shipped alongside untrusted files cannot authenticate them.

## Disconnected destination

```bash
sha256sum -c images.sha256
podman load -i elasticsearch.tar
podman load -i kibana.tar
(cd wheelhouse && sha256sum -c SHA256SUMS)
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install --no-index --find-links wheelhouse -r requirements.txt e2llm-medsynth==0.2.0
python3 -m pip check
python3 scripts/init_env.py
```

1. Configure local endpoints in `.env` and keep `INFERENCE_MODE=offline`. Choose a fresh `COMPOSE_PROJECT_NAME`. Do not reuse a network or volumes configured for cloud access.
2. Follow [the model-server example](LLM-TOOL-CALLING.md#offline-with-a-local-model-server) to create the internal network and start the staged listener on it. Ensure the exact model tags and dimensions match your configuration. Keep other network attachments off these containers.
3. Run `bash scripts/demo_setup.sh`. Verify the network with `podman network inspect "${COMPOSE_PROJECT_NAME}_default" --format '{{.Internal}}'` after exporting the project name in your shell. The result should be `true`.
4. Open the printed Kibana address on the same host. On rootful Podman, host port forwarding may be unavailable on internal networks. Setup discovers the private container addresses and saves only their URLs under `.private/<project>/stack.env`. Re-run setup if those addresses change.

To stop the stack, stop your model server and run `podman-compose -f docker-compose.yml -f compose.offline.yml stop` with the same project name. Keep the data volumes and `.env` together. For a truly disconnected deployment, also control the host firewall, DNS, available inference endpoints, installed integrations, log destinations and removable media.

## Disconnected integration test

Use a Linux host with rootful Podman, `podman-compose`, an active development environment, the two Elastic images, and `docker.io/library/python:3.12-slim` already cached. The runtime wheelhouse omits pytest. Install `requirements-dev.txt` on a connected test host or stage the additional dev wheels before disconnecting.

```bash
bash scripts/test_podman.sh
```

The script creates a random Compose project, strips inherited credentials, generates fresh passwords and verifies that its network is internal. A small test service answers OpenAI-compatible requests with deterministic vectors and canned chat content. It exercises setup, reruns, embedding transport, the actual Kibana workflow, provenance, private evaluation, the surprise clinic and fleet scenario. It removes only its temporary project and volumes on exit. Allow ports 19200 and 15601 to be unused. No external model is needed.

This test verifies the integration. Evaluate a real model's tool selection and language quality separately using the [discovery check](../examples/discovery/README.md).

The complete run can take several minutes. Allow enough time for startup and six successive locale checks. If a runner is forcibly terminated, find the random project name in the test output. Inspect its containers and volumes before cleaning up only that project.
