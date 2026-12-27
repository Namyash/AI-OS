#!/usr/bin/env bash
# Runs every automated test of the project that needs no virtual machine, no network and no privileged container: on Debian
# (the system the image is made of), as an unprivileged user (but for the few that need root), and WITHOUT A NETWORK, so a
# test that needs the internet fails here.
#
# usage: bash scripts/test/run-offline.sh [--coverage]
#   --coverage   also measure which lines and branches of the Python code the tests run, and list the ones they do not
#
# Needs Docker; works from Linux, macOS, or Git Bash on Windows. The first run downloads Debian and npm packages to build
# the test machine (scripts/test/Dockerfile); later runs download nothing. The source tree is mounted read-only and tested
# as a snapshot. PAI_TEST_IMAGE names the Docker image (default: pai-tests).
#
# Not part of this: the tests marked e2e, which boot the finished ISO (docs/development/BOOT_TESTING.md), and the three with
# the real disk tools, the real browser and the real engine for AI models (docs/development/DEVELOPMENT.md).
set -euo pipefail

usage() {
    echo "usage: $0 [--coverage]" >&2
    exit 2
}

coverage=0
[ "$#" -le 1 ] || usage
case "${1:-}" in
    "") ;;
    --coverage) coverage=1 ;;
    *) usage ;;
esac

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# `pwd -W` gives the Windows path docker needs under Git Bash and does not exist elsewhere (as in os/build/build-iso.sh).
ROOT="$(cd "$SCRIPT_DIR/../.." && (pwd -W 2>/dev/null || pwd))"
IMAGE="${PAI_TEST_IMAGE:-pai-tests}"
export MSYS_NO_PATHCONV=1 # stop Git Bash rewriting container-side paths

echo "Preparing the test machine (downloads packages the first time)"
# Docker gets the four files the image is made of, not the whole tree with its ISO and node_modules.
tar -C "$SCRIPT_DIR/../.." -cf - \
    scripts/test/Dockerfile frontend/package.json frontend/package-lock.json frontend/.npmrc |
    docker build --quiet --tag "$IMAGE" --file scripts/test/Dockerfile - >/dev/null

echo "Running every suite without a network"
# NET_ADMIN lets root in the container, not the test user, ask nft whether it accepts the firewall rules. What it could
# change is the container's own, empty network.
docker run --rm --network none --cap-add NET_ADMIN --env PAI_TEST_COVERAGE="$coverage" --volume "$ROOT:/src:ro" \
    "$IMAGE" bash /src/scripts/test/in-container.sh
