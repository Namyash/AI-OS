# build

Container-based ISO build (live-build): `build-iso.sh` on the host, `in-container-build.sh` inside.

| File | Purpose |
|---|---|
| `Dockerfile` | The builder image: live-build and its tools, plus Debian's own `nodejs` and `npm` for the UI build. A stage of its own compiles the engine for AI models (llama.cpp) from a pinned source, without a network. |
| `build-iso.sh` | Host entry point. Mounts `os/`, `frontend/` and our Python packages read-only into the container. |
| `in-container-build.sh` | Builds the UI, assembles the live-build tree, runs `lb build`, copies the ISO out. |
| `build-frontend.sh` | `npm ci` (lockfile integrity, no install scripts) and `npm run build` in a copy of `frontend/`; outputs only the contents of `dist/`. |
| `assemble-config.sh` | Fills live-build's `config/` from `os/*` components and installs our Python packages (the list `CODE_PACKAGES` in it; no tests, caches or documentation) and `/opt/pai/frontend` (the build output) and `/usr/lib/pai/llama` (the compiled engine for AI models) as root-owned, never group- or world-writable files. |
