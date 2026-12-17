# Model setup for Elastic Agent Builder 9.6

The demo uses an Elasticsearch `chat_completion` inference endpoint for Agent Builder and, when enabled, a `text_embedding` endpoint for source indexing and semantic lookup. The chat model server must accept OpenAI-format `tools` and stream structured `tool_calls`. With multilingual data, test model behavior in the source locale even when presenting the demo in English. [Agent Builder model configuration](https://www.elastic.co/docs/explore-analyze/ai-features/agent-builder/models) · [OpenAI-compatible model endpoints](https://www.elastic.co/docs/solutions/search/semantic-search/using-openai-compatible-models)

## Offline with a local model server

Before moving into the offline environment, stage the Elasticsearch and Kibana 9.6.0 images, the project and its Python dependencies (including MedSynth), the model server and model weights, and the synthetic data you intend to use. MedSynth includes packaged samples. The demo uses the repository's Arabic `ar_SA` sample by default. Setup uses the artifacts already present on the machine.

Start the model server with local weights and an OpenAI-compatible listener. For example, with Ollama, start it after staging the chat and embedding models. With vLLM, use the tool-call parser and chat template for the selected checkpoint, and enable automatic tool choice. [Ollama tool calling](https://docs.ollama.com/capabilities/tool-calling) · [vLLM tool calling](https://docs.vllm.ai/en/latest/features/tool_calling/) · [Elastic's air-gapped vLLM guide](https://www.elastic.co/docs/explore-analyze/ai-features/llm-guides/connect-to-vLLM)

Set these in `.env`. Use a model server address reachable **from the Elasticsearch container** on the offline network. An address inside the Elasticsearch container such as `localhost` works only if the model listener runs in that same network namespace.

```dotenv
INFERENCE_MODE=offline
LOCAL_CHAT_API_BASE=http://model-server:11434/v1
LOCAL_CHAT_MODEL=qwen3:30b
LOCAL_EMBED_API_BASE=http://model-server:11434/v1
LOCAL_EMBED_MODEL=qllama/multilingual-e5-large
EMBED_DIMS=1024
```

If your server requires authentication, set `LOCAL_CHAT_API_KEY` and `LOCAL_EMBED_API_KEY`. For an unauthenticated server, setup uses the placeholder `ignored` because the Elasticsearch OpenAI service requires a nonempty key. The embedding listener must accept arrays of strings and return the configured number of numeric dimensions for each input. Choose a model that supports the source languages. For example, a 1024-dimensional multilingual embedding model can be served alongside the chat model or on a separate local listener. [Create an OpenAI inference endpoint](https://www.elastic.co/docs/api/elasticsearch/operation/operation-inference-put-openai)

Offline setup uses an internal Compose network. Start Elasticsearch first to create the network, then join it with your pre-staged model container. This example uses the project name `cohortdemo`, an Ollama image tagged `cohort-ollama:offline`, and a directory with Ollama's pre-staged model files.

```bash
export COMPOSE_PROJECT_NAME=cohortdemo
podman-compose -f docker-compose.yml -f compose.offline.yml up -d elasticsearch
podman run --detach --pull=never --name cohort-model-server \
  --network "${COMPOSE_PROJECT_NAME}_default" --network-alias model-server \
  -e OLLAMA_HOST=0.0.0.0:11434 \
  -v /path/to/staged-ollama:/root/.ollama:Z \
  cohort-ollama:offline
```

With rootful Podman, use the private Kibana address printed by setup to open the UI on the Podman host. Setup discovers both container IPs and records them in `.private/<project>/stack.env`. The demo scripts read that file automatically. A container replacement can change the addresses. Re-run setup after replacing a container.

If your local model server is on a separate private LAN host, set `OFFLINE_ALLOW_LAN=true` and put its private address in the model base URLs. This uses the standard Compose network and keeps the model configuration in offline mode. For rootless Podman, use the same setting on a disconnected host or private demo network. Use a fresh Compose project name when changing between standard and internal network configurations.

Run `bash scripts/demo_setup.sh`. Use `--skip-compose` when Elasticsearch and Kibana are already running. Use `--no-embed` to index the data without vectors and run only structured matching. Strict-only setup requires the chat settings and skips the embedding endpoint.

To discover an additional source you have already indexed, repeat `--include-source` with each exact index name, such as `--include-source medical_dunes_encounter`. Setup checks the index exists before adding it to discovery and the workflow's allowed source list.

## Cloud with OpenAI

Set `INFERENCE_MODE=cloud` explicitly and set `OPENAI_API_KEY`. The defaults are `OPENAI_MODEL=gpt-6.1-terra`, `EMBED_MODEL=text-embedding-3-small`, and `EMBED_DIMS=1024`. Set `OPENAI_CHAT_API_BASE` to override the chat base URL and `OPENAI_API_BASE` to override the embedding base URL. Both default to `https://api.openai.com/v1`. Only the official HTTPS OpenAI origin receives the OpenAI key. Custom bases require a separate CLOUD_CHAT_API_KEY or CLOUD_EMBED_API_KEY for the respective provider. Use trusted HTTPS endpoints. Elasticsearch sends each provider its credentials and inference inputs.

Run `bash scripts/demo_setup.sh`. The default chat inference IDs are `cohort-chat` for cloud and `cohort-chat-local` for offline. In Kibana, open **Agent Builder**, select **Medical Cohort Agent**, and choose the corresponding chat model. When invoking the Converse API, set `inference_id` to the chat ID. Set `CHAT_INFERENCE_ID` or `EMBED_INFERENCE_ID` to create a differently named endpoint when changing its provider URL, model or dimensions. To change vector dimensions for data already indexed, re-run setup with the source files and `--replace-source`. [Converse API](https://www.elastic.co/docs/api/kibana/operation/operation-post-agent-builder-converse)

### Terra and tool calls

For the direct OpenAI integration use `python3 -m scripts.chat --username cohort-demo` or the [Dunes discovery check](../examples/discovery/README.md). Both send `reasoning_level: "none"` with `inference_id` when the cloud model is `gpt-6.1-terra` or `gpt-6-sol`. We verified this setting through Kibana 9.6.0 and the OpenAI endpoint with Terra. Without it, the provider rejected tool requests. When using the Kibana UI select None for reasoning if available. If the control is missing, use the terminal client. A successful endpoint creation alone does not test tools.

The demo uses [Elastic's Converse API](https://www.elastic.co/docs/explore-analyze/ai-features/agent-builder/models) with OpenAI Chat Completions. Other GPT-6 models may require the Responses API for tools. Check [OpenAI's model guidance](https://developers.openai.com/api/docs/guides/latest-model) before substituting a different ID. For a custom gateway, confirm that it forwards the reasoning setting correctly.

### Podman hosts with restricted outbound routing

If the host can reach OpenAI but the project's own Compose bridge cannot, check whether your network policy allows provider access through Podman's default bridge. With `INFERENCE_MODE=cloud`, set `PODMAN_CLOUD_BRIDGE=true` on an approved, trusted host before starting a **fresh** project. Setup adds [the optional overlay](../compose.podman-cloud.yml) and gives Elasticsearch a second network attachment to `podman`. Kibana stays on the project network. This option leaves host routing and firewall settings alone. Other containers on the shared bridge can reach the authenticated Elasticsearch service. Use only trusted peers and synthetic data. Do not use this configuration to enforce isolation.

For manual lifecycle commands include both files, for example `podman-compose -f docker-compose.yml -f compose.podman-cloud.yml stop` with the original project name. In offline mode setup ignores the cloud bridge option.

## Check streaming tool calls

Run this against a pre-staged local chat listener. Adjust the hostname, model name, and Authorization header for the server.

```bash
curl --no-buffer http://model-server:11434/v1/chat/completions \
  -H 'Content-Type: application/json' \
  -d '{
    "model": "qwen3:30b",
    "stream": true,
    "messages": [{"role": "user", "content": "Use the list_indices tool to list the available medical indices."}],
    "tools": [{
      "type": "function",
      "function": {
        "name": "list_indices",
        "description": "List available medical indices",
        "parameters": {"type": "object", "properties": {}}
      }
    }],
    "tool_choice": "auto"
  }'
```

Look for `delta.tool_calls` with the requested function name and JSON arguments in the streamed events. Free-form text alone shows that the chat listener responds, while the tool call confirms that the model and server emit the data Agent Builder needs. If the call works on the model host but fails through Elastic, verify access to the model listener from the Elasticsearch network and check the registered inference endpoint.
