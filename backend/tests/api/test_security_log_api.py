"""Tests for M5.5 security audit log API, tamper detection, and permission revocation."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from backend.api.app import create_app
from backend.core.config import load_settings
from backend.core.ids import new_id
from backend.database import migrate
from backend.security.audit import AuditLog, verify_chain_on
from backend.security.guard import Guard
from backend.tests.api.support import ORIGIN, PORT, FakeHelper, client_for
from backend.tests.settings_support import settings_environment


def test_security_log_api_export_and_permission_revoke(tmp_path: Path) -> None:
    static_dir = tmp_path / "ui"
    static_dir.mkdir()
    (static_dir / "index.html").write_text("<html></html>", encoding="utf-8")
    settings = load_settings(settings_environment(tmp_path, PAI_STATIC_DIR=str(static_dir), PAI_PORT=str(PORT)))
    helper = FakeHelper({"state": {"available": False}})
    app = create_app(settings, install_helper=helper, models_helper=helper, downloads_helper=helper)

    with client_for(app) as client:
        token = settings.token_file.read_text(encoding="ascii")
        auth = {"Authorization": f"Bearer {token}", "Origin": ORIGIN}

        # Seed a user, permission rule, and audit event
        conn = migrate.connect(settings.database_path)
        user_id = new_id()
        conn.execute(
            "INSERT INTO users (id, username, display_name, created_at) VALUES (?, 'alice', 'Alice', 1000)",
            (user_id,),
        )
        conn.commit()
        conn.close()

        guard = Guard(settings.database_path)
        rule = guard.permissions.grant(
            user_id=user_id,
            capability="fs.read",
            scope="/home/alice",
            max_level=1,
            mode="allow",
        )
        AuditLog(settings.database_path).record(
            category="permission",
            severity="info",
            actor="user",
            action="grant",
            subject="fs.read",
            user_id=user_id,
        )

        # List events + verify chain intact
        ev = client.get("/v1/security/events", headers=auth)
        assert ev.status_code == 200
        body = ev.json()
        assert body["chain"]["ok"] is True
        assert body["chain"]["count"] == 1
        assert body["events"][0]["action"] == "grant"

        # Export events
        exp = client.get("/v1/security/events/export", headers=auth)
        assert exp.status_code == 200
        assert len(exp.json()["events"]) == 1

        # List and revoke permission rule
        rules = client.get("/v1/security/permissions", headers=auth)
        assert rules.status_code == 200
        assert [r["id"] for r in rules.json()["rules"]] == [rule.id]

        rev = client.delete(f"/v1/security/permissions/{rule.id}", headers=auth)
        assert rev.status_code == 200
        assert rev.json() == {"revoked": True}
        assert client.get("/v1/security/permissions", headers=auth).json()["rules"] == []


def test_tampered_audit_entry_is_detected(tmp_path: Path) -> None:
    db = tmp_path / "tamper.sqlite3"
    conn = migrate.connect(db)
    migrate.apply_migrations(conn)
    conn.close()

    audit = AuditLog(db)
    audit.record(category="auth", severity="info", actor="system", action="start")
    audit.record(category="permission", severity="notice", actor="guard", action="allow")
    assert audit.verify_chain().ok is True

    # Simulate an offline attacker altering the SQLite file after dropping the append-only trigger.
    raw = sqlite3.connect(db)
    raw.execute("DROP TRIGGER security_events_no_update")
    raw.execute("UPDATE security_events SET action = 'evil' WHERE id = 1")
    raw.commit()
    verification = verify_chain_on(raw)
    raw.close()
    assert verification.ok is False
    assert verification.broken_id == 1
