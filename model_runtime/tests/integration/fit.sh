#!/usr/bin/env bash
# Is it true what we say about the memory a model needs? The engine is asked about nearly every kind of model it knows, in
# three sizes, and known models are loaded in the real service with exactly the memory that we say is enough.
# fit_in_container.py says how.
#
# usage: bash model_runtime/tests/integration/fit.sh [<name of a known model>... | all]
#
# Without a name two small models are loaded, one of each sort (about two minutes). "all" are those in
# model_runtime/tests/known_models.py for which there is enough memory (about a quarter of an hour, and up to 8 GB). Their
# weights are empty, so nothing is downloaded and the files take no room on the disk. Needs the same as run.sh.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# Every path handed to docker uses ROOT, the form the docker client understands (see os/build/build-iso.sh).
ROOT="$(cd "$SCRIPT_DIR/../../.." && (pwd -W 2>/dev/null || pwd))"
export MSYS_NO_PATHCONV=1
IMAGE=pai-llm-it
NAME="$IMAGE-fit-$(date +%s)-$$" # of its own, so that two runs at once do not remove each other's container

docker build -q -t "$IMAGE-engine" --target engine "$ROOT/os/build" >/dev/null
docker build -q -t "$IMAGE-fit" --target fit --build-arg "ENGINE=$IMAGE-engine" "$ROOT/model_runtime/tests/integration" \
    >/dev/null

trap 'docker rm -f "$NAME" >/dev/null 2>&1' EXIT
# The limit protects whatever else runs on this computer from a model that takes more than it should.
docker run -d --name "$NAME" --privileged --cgroupns=private --memory 8g --memory-swap 8g --tmpfs /run:exec --tmpfs /tmp:exec \
    -v "$ROOT:/repo:ro" "$IMAGE-fit" >/dev/null
docker exec -w /repo "$NAME" python3 -B -m model_runtime.tests.integration.fit_in_container "$@"
