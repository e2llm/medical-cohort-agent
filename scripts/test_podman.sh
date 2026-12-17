#!/usr/bin/env bash
# Disposable rootful Podman test. No API keys, provider requests or network pulls.
set -euo pipefail
repo=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
if [[ ${1:-} != --sanitized ]]; then
  exec env -i PATH="$PATH" HOME="$HOME" LANG=C.UTF-8 \
    XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}" bash "$repo/scripts/test_podman.sh" --sanitized
fi
[[ $(podman info --format '{{.Host.Security.Rootless}}') == false ]] || { echo 'Requires rootful Podman'; exit 1; }
for image in docker.elastic.co/elasticsearch/elasticsearch:9.6.0 docker.elastic.co/kibana/kibana:9.6.0 docker.io/library/python:3.12-slim; do
  podman image exists "$image" || { echo "Stage $image first"; exit 1; }
done
python3 -c 'import pytest, medsynth, elasticsearch, yaml, requests, dotenv'
workdir=$(mktemp -d)
project=cohorttest$(python3 -c 'import secrets;print(secrets.token_hex(5))')
export COMPOSE_PROJECT_NAME=$project
cd "$workdir"
cp -R "$repo"/{scripts,tests,workflow,examples,agent,elasticsearch,sample_data} .
cp "$repo"/{.env.example,pytest.ini,docker-compose.yml,compose.offline.yml,compose.podman-cloud.yml,kibana.yml} .
python3 scripts/init_env.py
cat >>.env <<CONF

COMPOSE_PROJECT_NAME=$project
ES_PORT=19200
KIBANA_PORT=15601
LOCAL_EMBED_MODEL=test-embedding
LOCAL_CHAT_MODEL=test-chat
CONF
compose=(podman-compose -p "$project" -f docker-compose.yml -f compose.offline.yml)
cleanup() {
  podman rm -f "$project-fixture" >/dev/null 2>&1 || true
  "${compose[@]}" down -v >cleanup.log 2>&1 || echo "Check test project $project for leftover resources"
  cd "$repo"
  python3 -c 'import shutil,sys;shutil.rmtree(sys.argv[1])' "$workdir"
}
trap cleanup EXIT
trap 'exit 143' TERM
trap 'exit 130' INT
echo "Running isolated project $project"
"${compose[@]}" up -d elasticsearch >compose.log 2>&1
[[ $(podman network inspect "${project}_default" --format '{{.Internal}}') == true ]] || { echo 'Network not internal'; exit 1; }
podman run -d --pull=never --name "$project-fixture" --user 1000:1000 --read-only --cap-drop=all \
  --network "${project}_default" --network-alias model-server \
  -v ./tests/fixtures/inference_stub.py:/fixture.py:ro,Z docker.io/library/python:3.12-slim \
  python -B /fixture.py >/dev/null
python3 -m medsynth.generate --num-patients 50 --seed 42 --locale ar_SA --output-dir dataset --ground-truth-dir labels
PYTHONUNBUFFERED=1 bash scripts/demo_setup.sh --data-dir dataset
python3 -u agent/setup.py --demo --skip-compose --data-dir dataset
python3 -m scripts.examples discovery
python3 agent/setup.py --data-dir dataset --include-source medical_dunes_encounter
python3 -m scripts.examples maintenance --verify
python3 - <<'PY'
import os, sys
from scripts.stack import Stack
s = Stack()
os.environ.update(COHORT_TEST_ES_URL=s.es_url, COHORT_TEST_ES_USER=s.es_auth[0],
                  COHORT_TEST_ES_PASSWORD=s.es_auth[1], COHORT_TEST_LIVE="1")
os.execv(sys.executable, [sys.executable, "-m", "pytest", "-q", "--tb=short"])
PY
python3 -m scripts.evaluate --run-reference --truth-dir labels --age-min 41 --icd10 E11 --search-text 'السكري النوع الثاني'
for locale in es_MX he_IL ar_EG es_AR es_ES; do
  python3 -u agent/setup.py --demo --skip-compose --locale "$locale" --no-embed
  python3 - "$locale" <<'PY'
from secrets import token_hex
import sys
from agent.setup import WORKFLOW_ID
from scripts.stack import Stack
from scripts.evaluate import reference_inputs
from medsynth import load_locale
from medsynth.schemas import all_index_configs

code = sys.argv[1]
manifest = {"locale": code, "indices": [index for index, _, _ in all_index_configs(load_locale(code))]}
name = "verify_" + token_hex(5)
stack = Stack()
execution = stack.run_workflow(WORKFLOW_ID, reference_inputs(manifest, {"age_min": 40}, name, "test"))
assert not any(step["stepId"] == "knn_search" for step in execution["stepExecutions"])
rows = stack.cohort(name)
assert rows and all(r["match_method"] == "structured" for r in rows)
print(f"Verified {len(rows)} nonsemantic rows for {code}.")
PY
done
