#!/usr/bin/env bash
# Connected staging host. Use the same Python minor version, OS and architecture as the offline host.
set -euo pipefail
cd "$(dirname "$0")/.."
target=${1:-wheelhouse}
medsynth=${2:-e2llm-medsynth==0.2.0}
if [[ -e "$target" ]]; then
  echo "Use a new wheelhouse directory." >&2
  exit 1
fi
mkdir -p "$target"
python3 -m pip download --only-binary=:all: -r requirements.txt --dest "$target"
python3 -m pip wheel --no-deps "$medsynth" --wheel-dir "$target"
cd "$target"
test -f e2llm_medsynth-0.2.0-py3-none-any.whl
sha256sum ./*.whl >SHA256SUMS
echo "Staged $(wc -l <SHA256SUMS) wheels. Transfer the manifest over an authenticated channel."
