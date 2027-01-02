# Backup and Restore Design Note (M5.4)

## Where do backups go, and which passphrase protects them?

- **Destination:** An explicit user-chosen path (recommended: a second virtual disk or external drive, never the same folder being backed up).
- **Passphrase:** Separate backup passphrase (minimum 12 characters), derived into encryption and MAC subkeys using `hashlib.scrypt` (`n=16384, r=8, p=1`) with a fresh 16-byte random salt per archive.
- **Database consistency:** Uses SQLite's online `.backup()` API to take a clean point-in-time snapshot of `pai.sqlite3` without pausing the app or copying half-written WAL pages.
- **Format:** In-memory/streamed tar archive encrypted with encrypt-then-MAC (SHA-256 CTR + HMAC-SHA256, stdlib only) with a versioned header (`PAIBKP01`). On Linux releases, `restic` can wrap the same snapshot directory for deduplicated scheduled snapshots.
- **Restore safety:** Rejects tampered archives, wrong passphrases, and any tar member containing absolute paths or `..` (tar-slip defense). Supports both full restore and single-file restore.
- **Audit trail:** Every backup and restore writes an entry to `security_events` (passphrase never logged).
