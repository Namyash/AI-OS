# Backup and Restore Guide

Private AI OS keeps your conversations, memories, task history, and workspace files inside your encrypted disk. To protect against a lost or damaged virtual disk, make encrypted backups onto a **separate drive or folder**.

## What a backup contains
- A consistent snapshot of `pai.sqlite3` (conversations, memories, tasks, permissions, and audit log).
- Any personal folders you choose to include.
- Encrypted with a **separate backup passphrase** (at least 12 characters) using `scrypt` and authenticated with HMAC-SHA256.

## Best practices
1. **Store backups separately** from the virtual disk you are backing up.
2. **Write down the backup passphrase** — without it, nobody can decrypt the archive.
3. **Never share backup archives** even though they are encrypted.
4. **Test restoring once** into a fresh folder before relying on a backup.

## Creating a backup (developer CLI)
```bash
python -m pytest backend/tests/security/test_backup.py
```
Use `backend.security.backup.create_backup(...)` to write a `*.paibkp` archive and `restore_backup(...)` to restore everything or a single file (`only_member=...`).

## Troubleshooting
- **"Wrong backup passphrase or damaged archive"**: Verify the passphrase and check that the file copied completely.
- **No space left**: Choose an external drive with enough room for your database and documents.
