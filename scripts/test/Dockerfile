# The machine run-offline.sh runs the tests on: Debian 13 with the distribution's own Python and Node packages, which are
# the versions the image ships, and the frontend's packages as its lockfile pins them. Building it is the only step that
# needs a network; it is repeated only when this file or the lockfile changes.
ARG DEBIAN_TAG=trixie-slim
FROM debian:${DEBIAN_TAG}

# python3-*: what the backend imports, the test tools, and numpy and Pillow for the script that computes the interface's
# pictures. nodejs, npm: the frontend. nftables, shellcheck, systemd: they judge the files of the image
# (tests/security/test_real_tools.py). apt and dpkg, which Debian always has, are used too.
RUN apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
        python3 python3-fastapi python3-httpx python3-pydantic python3-pytest python3-pytest-cov python3-uvicorn \
        python3-yaml python3-numpy python3-pil nodejs npm \
        nftables shellcheck systemd genisoimage xorriso \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home tester

# npm ci checks every package against the hash in the lockfile. The directory belongs to the test user because Vite keeps
# its cache inside node_modules.
WORKDIR /opt/frontend
COPY frontend/package.json frontend/package-lock.json frontend/.npmrc ./
RUN npm ci --no-audit && chown -R tester:tester /opt/frontend
