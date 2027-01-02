"""Tests for M5.4 encrypted backup & restore: round-trip, single-file restore, wrong passphrase, tampering."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from backend.core.ids import new_id
from backend.database import migrate
from backend.security.audit import AuditLog
from backend.security.backup import BackupError, create_backup, list_backup, restore_backup


def test_backup_round_trip_single_file_and_tamper_detection(tmp_path: Path) -> None:
    db = tmp_path / "pai.sqlite3"
    conn = migrate.connect(db)
    migrate.apply_migrations(conn)
    user_id = new_id()
    conn.execute(
        "INSERT INTO users (id, username, display_name, created_at) VALUES (?, 'alice', 'Alice', 1000)",
        (user_id,),
    )
    conn.commit()
    conn.close()

    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "plan.txt").write_text("Top secret local plan", encoding="utf-8")
    (docs / "notes.md").write_text("Backup test notes", encoding="utf-8")

    archive = tmp_path / "backups" / "snapshot.paibkp"
    passphrase = "correct-horse-battery-staple"  # noqa: S105 - synthetic test passphrase

    with pytest.raises(BackupError) as exc:
        create_backup(database=db, extra_paths=[docs], archive_path=archive, passphrase="short")  # noqa: S106
    assert exc.value.reason == "weak-passphrase"

    summary = create_backup(database=db, extra_paths=[docs], archive_path=archive, passphrase=passphrase)
    assert summary.file_count == 3
    assert archive.is_file()
    assert b"Top secret local plan" not in archive.read_bytes()

    # List archive members
    members = list_backup(archive, passphrase)
    assert "database/pai.sqlite3" in members
    assert "files/docs/plan.txt" in members

    # Wrong passphrase refused
    with pytest.raises(BackupError) as exc:
        restore_backup(archive_path=archive, destination=tmp_path / "bad", passphrase="wrong-passphrase-123")  # noqa: S106
    assert exc.value.reason == "auth-failed"

    # Full restore into a brand new folder matches original DB & files
    restored_root = tmp_path / "restored"
    restore_backup(archive_path=archive, destination=restored_root, passphrase=passphrase)
    assert (restored_root / "files" / "docs" / "plan.txt").read_text(encoding="utf-8") == "Top secret local plan"
    restored_conn = sqlite3.connect(restored_root / "database" / "pai.sqlite3")
    username = restored_conn.execute("SELECT username FROM users").fetchone()[0]
    restored_conn.close()
    assert username == "alice"

    # Single-file restore
    single_root = tmp_path / "single"
    restored_one = restore_backup(
        archive_path=archive,
        destination=single_root,
        passphrase=passphrase,
        only_member="files/docs/notes.md",
    )
    assert len(restored_one) == 1
    assert restored_one[0].read_text(encoding="utf-8") == "Backup test notes"

    # Flipping a single byte in the archive is rejected
    tampered = tmp_path / "tampered.paibkp"
    data = bytearray(archive.read_bytes())
    data[-1] ^= 0xFF
    tampered.write_bytes(bytes(data))
    with pytest.raises(BackupError) as exc:
        list_backup(tampered, passphrase)
    assert exc.value.reason == "auth-failed"

    # Audit trail records the backup cleanly
    assert AuditLog(db).verify_chain().ok is True
