# Secrets Vault Design Note (M5.2)

## Which key protects the safe?

- The secrets vault (`SecretsVault` in `backend/security/secrets_vault.py`) encrypts every stored value at rest with **authenticated encryption** (per-secret random salt + 256-bit derived key + random nonce + HMAC-SHA256 tag, using Python stdlib only — zero extra dependencies, zero AI imports).
- The master vault key (32 random bytes, `0600` permissions) lives in a dedicated key file outside the SQLite database (default: `<data_dir>/vault.key`), protected on disk by the LUKS2 root encryption when powered off.
- **On Linux deployment (`pai-secretd`)**, the daemon runs under its own unprivileged account so `pai-backend` and `pai-llm` cannot read the key file directly.

## What the AI sees

- The AI **only ever receives secret names** (e.g. `github_token`, `smtp_password`).
- The API never returns a secret value on `GET /v1/secrets`, never logs values, and calls `register_secret(value)` for log redaction during write requests.
- Approved tool executions retrieve a secret strictly through `get_for_approved_tool()`, which verifies an approved `approval_id` matches the target operation before releasing the plaintext value in memory.
