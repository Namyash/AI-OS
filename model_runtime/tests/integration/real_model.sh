#!/usr/bin/env bash
# Tries a real model: fetches it from huggingface.co with our own service, through the firewall of the image, brings it in,
# measures how much memory it takes and how fast it is, and asks it the same questions as every other.
# real_model_in_container.py says how.
#
# usage: bash model_runtime/tests/integration/real_model.sh <repository> <file> <folder> [speed | tasks | contract | answers]...
#
# Without a part all of them, which takes about a quarter of an hour with a small model, nearly all of it for the answers.
# For example: bartowski/Llama-3.2-1B-Instruct-GGUF Llama-3.2-1B-Instruct-Q4_K_M.gguf models
# <folder> is where the file is kept, so that the next run need not download it again.
#
# By hand only, and never part of another test: it downloads what you name, which can be many gigabytes, and you should
# know the licence. PAI_PROCESSORS (for example 0-3) limits it to these processors, as in a virtual machine that has only
# four. Needs the same as run.sh, and the internet.
set -euo pipefail

if [ "$#" -lt 3 ]; then
    echo "usage: $0 <repository> <file> <folder> [speed | tasks | contract | answers]..." >&2
    exit 2
fi
mkdir -p "$3"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# Every path handed to docker uses the form the docker client understands (see os/build/build-iso.sh).
ROOT="$(cd "$SCRIPT_DIR/../../.." && (pwd -W 2>/dev/null || pwd))"
FOLDER="$(cd "$3" && (pwd -W 2>/dev/null || pwd))"
export MSYS_NO_PATHCONV=1
IMAGE=pai-llm-it
NAME="$IMAGE-real-$(date +%s)-$$" # of its own, so that two runs at once do not remove each other's container

docker build -q -t "$IMAGE-engine" --target engine "$ROOT/os/build" >/dev/null
docker build -q -t "$IMAGE-download" --target download --build-arg "ENGINE=$IMAGE-engine" \
    "$ROOT/model_runtime/tests/integration" >/dev/null

trap 'docker rm -f "$NAME" >/dev/null 2>&1' EXIT
docker run -d --name "$NAME" --privileged --cgroupns=private --cpuset-cpus "${PAI_PROCESSORS:-}" --tmpfs /run:exec --tmpfs /tmp:exec \
    -v "$ROOT:/repo:ro" -v "$FOLDER:/kept" "$IMAGE-download" >/dev/null
docker exec -w /repo "$NAME" python3 -B -m model_runtime.tests.integration.real_model_in_container "$1" "$2" "${@:4}"
