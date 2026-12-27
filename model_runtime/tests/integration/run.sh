#!/usr/bin/env bash
# Integration test of the engine for AI models and of the store that brings them in: the real programs in their real
# services, under a real systemd, each in a container. They are asked, crashed and attacked; in_container.py and
# store_in_container.py say how. See docs/architecture/LOCAL_AI_DESIGN.md.
#
# usage: bash model_runtime/tests/integration/run.sh [in_container | store_in_container | talk_in_container | download_in_container]
# (without a name: all). download_in_container.py: the service that fetches models, with the real firewall and a made-up internet.
#
# Needs Docker, and a network when something has to be built (the engine is compiled the first time, which takes up to half
# an hour; Docker keeps the result). The test itself needs no network. The container is privileged because the systemd in it
# has to build the service's cage out of namespaces and mounts, which Docker otherwise forbids.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# Every path handed to docker uses ROOT, the form the docker client understands (see os/build/build-iso.sh).
ROOT="$(cd "$SCRIPT_DIR/../../.." && (pwd -W 2>/dev/null || pwd))"
export MSYS_NO_PATHCONV=1
IMAGE=pai-llm-it

docker build -t "$IMAGE-engine" --target engine "$ROOT/os/build"
docker build -q -t "$IMAGE" --target service --build-arg "ENGINE=$IMAGE-engine" "$ROOT/model_runtime/tests/integration" \
    >/dev/null

parts=("$@")
[ "$#" -gt 0 ] || parts=(in_container store_in_container talk_in_container download_in_container)
containers=()
trap 'docker rm -f "${containers[@]}" >/dev/null 2>&1' EXIT
for part in "${parts[@]}"; do
    name="$IMAGE-$(date +%s)-$$-${#containers[@]}" # of its own, so that two runs at once do not remove each other's
    containers+=("$name")
    target=$IMAGE network=bridge
    if [ "$part" = download_in_container ]; then # it makes an internet of its own, and must never meet the real one
        target=$IMAGE-download network=none
        docker build -q -t "$target" --target download --build-arg "ENGINE=$IMAGE-engine" \
            "$ROOT/model_runtime/tests/integration" >/dev/null
    fi
    docker run -d --name "$name" --network "$network" --privileged --cgroupns=private --tmpfs /run:exec --tmpfs /tmp:exec \
        -v "$ROOT:/repo:ro" "$target" >/dev/null
    docker exec -w /repo "$name" python3 -B -m "model_runtime.tests.integration.$part"
done
