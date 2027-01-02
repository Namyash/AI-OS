# Screen Lock (M2.8)

The disk passphrase protects the machine while it is switched off. The **screen lock** protects an already-unlocked session when the person steps away from the computer.

## Decisions

- **Short numeric PIN (4–12 digits)**, separate from the disk passphrase. The disk passphrase remains required at boot.
- **Stored hashed in `app_settings`** (`user_id IS NULL`, `key = 'screen_lock'`) using Python stdlib `hashlib.scrypt` (`n=16384, r=8, p=1, dklen=32`) with a fresh 16-byte random salt on every set or change, compared with `hmac.compare_digest`. The salt and hash never leave the backend.
- **Locked state survives restarts:** `locked` is persisted in SQLite, so restarting `pai-backend` does not unlock a locked screen.
- **Fail-closed API enforcement:** While locked, `BoundaryGuard` answers HTTP `423 Locked` (`screen_locked`) on every API route and `/openapi.json`. Only these paths remain reachable so the lock screen can render, report status, and unlock:
  - `GET /health`
  - `GET /v1/lock`
  - `POST /v1/lock/unlock`
  - `DELETE /v1/session`
  - Static UI files (`GET`/`HEAD` outside `/v1/` and `/openapi.json`)
- **Stepped backoff on wrong PINs:** After 3 consecutive wrong attempts the backend enforces a wait before checking again (30 s, 60 s, 120 s, then capped at 300 s). Checking the current PIN to change or disable it shares the same backoff.
- **Idle auto-lock:** Default `15` minutes (`0` means manual lock only, allowed range `0..120`). The UI tracks user interaction and calls `POST /v1/lock` when idle expires.
- **No leak in the UI:** When locked, `App` unmounts the conversation, earlier chats, and model pages completely and renders only `LockScreen`.

## Out of scope

- Protecting against a host/hypervisor reading guest memory (covered by `THREAT_MODEL.md`).
- Replacing the LUKS2 disk passphrase.
- Multi-user accounts.
- Locking Linux virtual terminals (already disabled via `NAutoVTs=0`).
