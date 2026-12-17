"""Shared API client for experiments on a dedicated local demo stack."""
import os
import re
import time
from pathlib import Path

from dotenv import load_dotenv

from agent.setup import DEFAULT_CHAT_MODEL, SetupError, call_api, load_stack_endpoints, require_env, validate_url

ROOT = Path(__file__).resolve().parents[1]


class Stack:
    def __init__(self):
        load_dotenv(ROOT / ".env", override=False)
        load_stack_endpoints()
        offline = os.getenv("INFERENCE_MODE", "offline") != "cloud"
        self.es_url = validate_url(os.getenv("ES_URL") or f"http://localhost:{os.getenv('ES_PORT', '9200')}",
                                   "ES_URL", offline=offline)
        self.kb_url = validate_url(os.getenv("KIBANA_URL") or f"http://localhost:{os.getenv('KIBANA_PORT', '5601')}",
                                   "KIBANA_URL", offline=offline)
        password = require_env(os.environ, "ELASTIC_PASSWORD")
        self.es_auth = (os.getenv("ES_USER", "elastic"), password)
        self.kb_auth = (os.getenv("KIBANA_USER", "elastic"), password)

    def es(self, path, method="GET", **kwargs):
        return call_api(self.es_url, self.es_auth, method, path, **kwargs)

    def kb(self, path, method="GET", **kwargs):
        return call_api(self.kb_url, self.kb_auth, method, path, **kwargs)

    def converse(self, question, agent_id="medical-data-agent", conversation_id=None):
        cloud = os.getenv("INFERENCE_MODE") == "cloud"
        default = "cohort-chat" if cloud else "cohort-chat-local"
        body = {"agent_id": agent_id, "inference_id": os.getenv("CHAT_INFERENCE_ID") or default,
                "input": question}
        if conversation_id:
            body["conversation_id"] = conversation_id
        model = os.getenv("OPENAI_MODEL") or DEFAULT_CHAT_MODEL
        if cloud and model.startswith(("gpt-6.1-terra", "gpt-6-sol")):
            # Elastic 9.6 maps this to reasoning_effort on OpenAI Chat Completions.
            body["reasoning_level"] = "none"
        return self.kb("/api/agent_builder/converse", "POST", timeout=300, body=body)

    def workflow_for(self, tool_id):
        tool = self.kb(f"/api/agent_builder/tools/{tool_id}")
        workflow_id = tool.get("configuration", {}).get("workflow_id")
        if tool.get("type") != "workflow" or not re.fullmatch(r"[a-zA-Z0-9_-]+", workflow_id or ""):
            raise SetupError(f"Missing workflow for {tool_id}. Run setup first.")
        return workflow_id

    def run_workflow(self, workflow_id, inputs, timeout=180):
        result = self.kb(f"/api/workflows/workflow/{workflow_id}/run", "POST",
                         body={"inputs": inputs})
        run_id = result["workflowExecutionId"]
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            execution = self.kb(f"/api/workflows/executions/{run_id}")
            status = execution["status"]
            if status == "completed":
                return execution
            if status not in ("queued", "running", "pending", "waiting", "waiting_for_child"):
                raise SetupError(f"Workflow execution {run_id} ended with status {status}. Check Workflows history.")
            time.sleep(1)
        raise SetupError(f"Workflow execution {run_id} timed out. Check Workflows history before retrying.")

    def cohort(self, name):
        if not re.fullmatch(r"[a-z0-9][a-z0-9_]{0,63}", name):
            raise ValueError("Invalid cohort suffix")
        # A completed workflow writes one record per (source index, source ID).
        body = {"size": 500, "track_total_hits": True, "sort": ["source_index", "source_doc_id"],
                "_source": ["source_index", "source_doc_id", "patient_id", "age_min", "age_max",
                            "gender", "smoking", "match_method", "match_confidence"]}
        result = []
        while True:
            data = self.es(f"/cohort_{name}/_search", "POST", body=body,
                           params={"allow_partial_search_results": "false"})
            page = data["hits"]["hits"]
            if data["timed_out"]:
                raise SetupError("Timed out reading cohort")
            result.extend(hit["_source"] for hit in page)
            if len(result) == data["hits"]["total"]["value"]:
                return result
            if not page:
                raise SetupError("Incomplete or changing cohort")
            body["search_after"] = page[-1]["sort"]
