# Phase 3 Design Note: Tool Execution & Guard (M3.1–M3.2)

## With whose rights are your files handled?

- **Read-only and user-file tools run unprivileged inside explicitly allowed roots** (never as root and never with arbitrary shell commands).
- On the installed system, user files live under the user's own workspace directory, separate from `/var/lib/pai`, `/var/lib/pai-models`, and system directories. Every file tool resolves paths with `resolve_allowed_path()` before touching the filesystem:
  - Null bytes and control characters are rejected.
  - Relative paths are anchored strictly against the first allowed root (or rejected if ambiguous).
  - `os.path.realpath()` resolves all symlinks and `..` segments; any target outside `allowed_roots` is refused.
  - Directory scans do not follow symlinks that point outside `allowed_roots`.
- **Privileged system operations** (installing packages, restarting services) remain isolated for `pai-privd` (M3.6), which re-verifies every approval hash independently.

## Tool contract (`backend/tools/`)

Every tool declares:
- `name`, `version`, `capability`, `description`, `idempotent`
- Strict Pydantic `input_model` and `output_model` (`extra="forbid"`)
- Deterministic `level(args) -> 1..4` and `scope(args) -> str`
- Side-effect-free `preview(args, ctx)`
- `execute(args, ctx)` (bounded runtime/output caps)
- `verify(args, output, ctx)` (re-observes reality; a task step cannot succeed without it)
- `rollback_hint(args, output)`

`canonical_operation_hash(name, version, args)` produces the SHA-256 hex digest bound to every approval record and `tool_executions` row.

## Guard (`backend/security/`)

- **Zero AI imports:** `backend/security/` must never import `backend.llm`, `backend.agents`, or `model_runtime` (enforced by `tests/security/test_layering.py`).
- **Levels only go up:** Effective level is `max(declared_level, floor)`, clamped to `1..4`.
- **Monotonic taint tracking:** Any `untrusted` text entering a turn marks the turn tainted permanently; tainted turns force approval for every level ≥ 2 step.
- **Fail-closed authorization:** Level 3 and level 4 never auto-allow; level 4 always requires typed confirmation; `deny` rules beat `ask` which beats `allow`; expired rules are ignored.
- **Single-use, 10-minute approvals:** Bound to `operation_hash`, atomically transitioned from `approved` → `consumed` before execution.
- **Append-only hash-chained audit log:** Every event chains `prev_hash` (`0 * 64` for genesis) → `SHA256(prev_hash + canonical_json)` into `security_events`.
