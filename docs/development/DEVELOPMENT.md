# Development Guide

## Prerequisites

- Python ≥ 3.12 (the image ships Debian's 3.13; the backend tests are also run there in a container)
- Docker (building the ISO, boot tests, validating firewall rules and unit files; no hypervisor is required)
- Git Bash or any POSIX shell for `os/build/build-iso.sh`
- Node 20.19, 22.12 or 24, or a later release of these lines, for the frontend (Debian 13's own Node 20.19 with npm 9 works)

One command sets up everything the Python tests need (the `dev` extra includes the `api` extra):

```bash
python -m venv .venv
./.venv/Scripts/python.exe -m pip install -e ".[dev]"     # Windows; use .venv/bin/python elsewhere
```

Only the tests of the interface's pictures (`tests/design`) need more, the `design` extra, and are skipped without it.

## Everyday commands

```bash
python -m pytest            # backend, security-policy and fast boot-harness tests (e2e boots are deselected)
python -m ruff check .      # lint
python -m ruff format .     # format
```

```bash
cd frontend && npm ci && npm run typecheck && npm test && npm run build && npm run lint
```

### Running every test offline

```bash
bash scripts/test/run-offline.sh              # every suite at once, one line for each, exit status 0 only when all pass
bash scripts/test/run-offline.sh --coverage   # also lists the lines and branches of the Python code no test ran
```

This is the run to trust. It uses Debian with the versions the image ships, an unprivileged user and a **container without a
network**, so a test that needs the internet, root or something on your machine fails here. It runs the backend, the kiosk, the
installer, everything about the AI models, the security policies, the boot harness, the self-check script, the interface's pictures and the frontend (type check,
lint, tests, build). It needs Docker; only the first run downloads anything. `tests/security/test_offline_runner.py` fails when a test file is not part of it.

**How a test waits.** A limit on something that must happen is there to end a test that hangs, not to measure: `HANG_TIMEOUT` (30 s)
in the Python suites, 10 s for `findBy...` and `waitFor` in the interface's (`src/test/setup.ts`). Only a test about a limit sets a short
one. What may be over before the test looks is held back until it has looked (`gate` in `installer/tests/helper_support.py`), and effort is
measured in the program's own processor time. Otherwise a test fails on a busy machine for no reason, and nobody believes the next failure.

What it leaves out needs a network, a privileged container or the finished ISO. Run these by hand before a release, and after a
change to what they cover:

| Command | What it proves | Takes about |
|---|---|---|
| `bash installer/tests/integration/run.sh` | The installer's disk steps with the real `cryptsetup`, `sfdisk`, `mkfs` and `rsync` on a loop device | 1 min |
| `bash kiosk/tests/integration/run.sh` | The real launcher, cage and Chromium against the real backend | 3 min |
| `bash model_runtime/tests/integration/run.sh` | The real engine for AI models, the real model store and the real download in their real services, under systemd: a conversation with a toy model through the code of the backend, answers in a fixed form by the rules of 82 published models, damaged models, crashes, too little memory; a model that comes in from a disc and answers; one that comes from a made-up internet through the real firewall, whose gate is shut after every end; and a stranger's program in the place of each that tries to get out. A part of it alone: with its name, for example `download_in_container` | 6 min (the first time up to half an hour more, to compile the engine) |
| `bash model_runtime/tests/integration/real_model.sh <repository> <file> <folder> [part]...` | **A real model**, only when you name one: it is downloaded from huggingface.co with our own service through the real firewall, brought in, loaded, measured (memory, speed, long conversations, stopping) given the tasks that every model gets once, held to the contract that the stand-in of the offline tests keeps as well (`model_runtime/tests/provider_contract.py`), and asked 14 questions five times each. All answers are printed, and judged by `model_runtime/tests/questions.py`. For comparing models. Parts of it alone: `speed`, `tasks`, `contract`, `answers`. A model that turns texts into numbers is asked for these instead | the download, and 15 min |
| `bash model_runtime/tests/integration/fit.sh` | What we say about a model is true: whether one can talk to it, for a tiny one of each of 156 kinds, loaded with the options of the image; and how much memory it needs, for nearly every kind the engine knows in three sizes, and for two known models loaded with exactly the memory we say they need. With `all` nine known models, in 20 minutes and up to 7 GB of memory | 2 min |
| `python -m pytest -m e2e tests/end_to_end -s` | The ISO: its own start menu, the boot, the engine for AI models and the gate for downloads, an unattended installation, the wizard, a model from a disc and a conversation with it (next section) | 1 to 2 h |

Details for the UI: [FRONTEND.md](FRONTEND.md). The backend's contract: [API_DOCUMENTATION.md](API_DOCUMENTATION.md).

## Building and booting the ISO

```bash
bash os/build/build-iso.sh                      # builds dist/*.iso + .sha256 inside a container (many minutes)
python -m pytest -m e2e tests/end_to_end -s     # boots dist/*.iso under QEMU (software emulation) in a container
```

Build inputs (environment variables, all optional): `PAI_DISTRIBUTION`, `PAI_ARCH`, `PAI_MIRROR`,
`PAI_SNAPSHOT` (e.g. `20251101T000000Z`; pins the package set to a snapshot.debian.org timestamp for reproducibility),
`PAI_BUILDER_IMAGE`. See `.env.example`. For a release build also pin the builder's base image by digest.

Boot-test inputs and how to read a failure: [BOOT_TESTING.md](BOOT_TESTING.md). A boot only counts as a pass when the guest prints
the final `PAI-SELFCHECK|RESULT|PASS` line; a run that checked nothing, or never printed it, is a failure.

## Layout and layering

See [ARCHITECTURE](../architecture/ARCHITECTURE.md) §4. Dependencies point downward; `backend/security` must never import
`backend/llm` or `backend/agents`; `backend/core` imports nothing else from the project (both enforced by tests).
Each source directory has a `README.md` stating its responsibility.

## Image sources

Each component `os/<name>/` may hold `package-lists/`, `rootfs/` (copied onto the image root) and `hooks/`
(`*.hook.chroot`, run inside the image at build time). `os/build/assemble-config.sh` discovers components, refuses two
components shipping the same file, normalises modes (directories 0755, files 0644, `#!` scripts 0755) and installs
the code of the services (the list `CODE_PACKAGES` in it) under `/opt/pai` without tests or caches. `tests/security/test_image_assembly.py` runs that same script
against a scratch directory.

Hooks run in the order of their names, after those that live-build brings. The last one, `0900-compile-python`, compiles every Python file of the image,
ours and the libraries. Python usually does that by itself and keeps the result, but our services may not write to the system, and what Debian's
packages had compiled is deleted by live-build (its hook `9010-remove-python-pyc`). Nothing fails without it, but everything was compiled again at every
start. Measured in a container, side by side: the backend was ready to answer after 7.5 s and is now after 3.4 s, the model store after 1.4 s and now after
0.4 s, the program that starts the window after 1.7 s and now after 0.6 s. What is compiled carries a checksum of its source (`checked-hash`), so a source that is changed later is never
ignored. `test_engine_iso.py` looks for files that were missed on the finished image.

Policy about the image is enforced as tests, not convention. They are tables you change deliberately, with a reason:
- `tests/security/test_os_hardening.py`: firewall defaults, forbidden/required packages, sysctl values, module lockdown, LF endings, shell fail-fast.
- `tests/security/test_systemd_units.py`: every unit under `os/**` must carry the sandbox baseline; a root unit needs a
  `# pai-lint: root-justified: <reason>` comment and a narrow capability set.
- `tests/security/test_real_tools.py`: Debian's own `nft`, `systemd-analyze verify` and ShellCheck accept the ruleset, every unit and every
  script. It needs Linux and, for `nft`, root, so it is the offline run that executes it.
- `os/security/rootfs/usr/lib/pai/security-selfcheck.sh` re-checks the same posture on the booted image.

Image sources must use LF line endings (`.gitattributes` enforces it; a test rejects CRLF).

## Database changes

Add a new `NNNN_name.sql` under `backend/database/migrations/`. Never edit an applied migration (the runner checksums them).
`backend/tests/database/test_schema_rules.py` needs a valid row for a new table and a broken one for a new rule. Update `docs/database/DATABASE_SCHEMA.md`.

## Conventions

- Type annotations everywhere; Pydantic models at every external boundary; explicit exception handling; structured logging.
- Reuse and extend before adding. Remove what a change makes obsolete. Tests accompany every behaviour change.
- No secrets, keys or credentials in code, logs or fixtures.
- A security control that no test can fail is not a control: new controls come with a test that fails when the control is removed.
- Windows note: debootstrap cannot run on bind-mounted Windows directories, which is why the build work directory is a Docker volume
  (`pai-live-build`). Remove it with `docker volume rm pai-live-build` to force a clean build. The Windows `bash` on PATH is often the
  WSL launcher with no distribution behind it; tests that need bash look for a working one (Git Bash).
