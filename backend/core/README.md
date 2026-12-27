# core

Configuration, logging, ids, error types. Imports nothing else from the project (enforced by `backend/tests/core/test_layering.py`, which follows relative imports and nested modules).

| Module | Responsibility |
|---|---|
| `config.py` | Immutable `Settings` loaded from `PAI_*` environment variables by `load_settings` (paths, port, session lifetime, ...); the only place defaults live. Defaults are validated like explicit values. |
| `logging.py` | JSON logging to stdout with secret redaction (linear-time; header values masked to the end of their line; the live token and session ids masked wherever they appear). |
| `errors.py` | Error classes carrying a stable code, an HTTP status and a fixed message. |
| `helper.py` | The client of the helpers' sockets: one JSON line out, one back, with one deadline for the whole exchange. No socket means that this system does not have the helper. |
| `ids.py` | Ids for the database: UUIDs of version 7, which sort in the order in which they were made. |
| `exit_codes.py` | The exit codes of `python -m backend` (77 root refused, 78 bad configuration, 3 startup failed), importable without the web stack. |
| `version.py` | The backend version (kept equal to `pyproject.toml` by a test). |
