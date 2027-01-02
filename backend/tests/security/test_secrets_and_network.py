"""Tests for M5.2 encrypted secrets vault and M5.3 per-account network controls."""

from __future__ import annotations

import logging
import sqlite3
from pathlib import Path

import pytest

from backend.api.app import create_app
from backend.core.config import load_settings
from backend.database import migrate
from backend.security.audit import AuditLog
from backend.security.guard import Guard
from backend.security.network_policy import NetworkPolicy, NetworkPolicyError
from backend.security.secrets_vault import SecretsVault, VaultError
from backend.tests.api.support import ORIGIN, PORT, FakeHelper, client_for
from backend.tests.settings_support import settings_environment


def _make_db(tmp_path: Path) -> Path:
    db = tmp_path / "pai.sqlite3"
    conn = migrate.connect(db)
    migrate.apply_migrations(conn)
    conn.close()
    return db


def test_secrets_vault_encrypts_at_rest_and_requires_approval(tmp_path: Path) -> None:
    db = _make_db(tmp_path)
    vault = SecretsVault(db, tmp_path / "vault.key")
    guard = Guard(db)

    secret_value = "super-sensitive-api-key-999"  # noqa: S105 - synthetic test value
    meta = vault.set_secret("github_token", secret_value)
    assert meta.name == "github_token"
    assert [m.name for m in vault.list_names()] == ["github_token"]

    # Raw database must NEVER contain plaintext secret value.
    conn = sqlite3.connect(db)
    raw_dump = "\n".join(str(r[0]) for r in conn.execute("SELECT value_json FROM app_settings").fetchall())
    conn.close()
    assert secret_value not in raw_dump

    # Reading without an approved record fails.
    with pytest.raises(VaultError) as exc:
        vault.get_for_approved_tool("github_token", approval_id="missing")
    assert exc.value.reason == "approval-required"

    # Reading with a valid approved record returns exact plaintext.
    req = guard.approvals.request(
        tool_name="secret.use",
        operation_hash="a" * 64,
        level=3,
        preview={"summary": "Use github_token"},
        tainted=False,
    )
    guard.approvals.decide(req.id, approve=True)
    assert vault.get_for_approved_tool("github_token", approval_id=req.id) == secret_value

    # Delete removes it cleanly and chain stays intact.
    assert vault.delete_secret("github_token") is True
    assert vault.list_names() == []
    assert AuditLog(db).verify_chain().ok is True


def test_network_policy_default_deny_once_session_and_llm_blocked(tmp_path: Path) -> None:
    db = _make_db(tmp_path)
    policy = NetworkPolicy(db)

    # Default deny
    assert policy.check_and_consume(account="pai-download", host="huggingface.co") is False
    assert policy.dns_allowed(account="pai-download", host="huggingface.co") is False

    # pai-llm is never allowed network access
    with pytest.raises(NetworkPolicyError) as exc:
        policy.allow(account="pai-llm", host="example.com", duration="always")
    assert exc.value.reason == "forbidden-account"

    # Invalid host refused
    with pytest.raises(NetworkPolicyError):
        policy.allow(account="pai-download", host="http://bad/path", duration="once")

    # Once rule works exactly once
    once_rule = policy.allow(account="pai-download", host="huggingface.co", duration="once")
    assert policy.dns_allowed(account="pai-download", host="huggingface.co") is True
    assert policy.check_and_consume(account="pai-download", host="huggingface.co") is True
    assert policy.check_and_consume(account="pai-download", host="huggingface.co") is False
    assert policy.dns_allowed(account="pai-download", host="huggingface.co") is False
    assert policy.revoke(once_rule.id) is True

    # Session rule stays active until revoked
    sess = policy.allow(account="pai-browser", host="example.org", duration="session")
    assert policy.check_and_consume(account="pai-browser", host="example.org") is True
    assert policy.check_and_consume(account="pai-browser", host="example.org") is True
    assert policy.revoke(sess.id) is True
    assert policy.check_and_consume(account="pai-browser", host="example.org") is False

    assert AuditLog(db).verify_chain().ok is True


def test_secrets_and_network_api_never_leak_values_to_logs(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)
    static_dir = tmp_path / "ui"
    static_dir.mkdir()
    (static_dir / "index.html").write_text("<html></html>", encoding="utf-8")
    settings = load_settings(settings_environment(tmp_path, PAI_STATIC_DIR=str(static_dir), PAI_PORT=str(PORT)))
    helper = FakeHelper({"state": {"available": False}})
    app = create_app(settings, install_helper=helper, models_helper=helper, downloads_helper=helper)

    secret_val = "top-secret-token-value-xyz123"  # noqa: S105 - synthetic test value
    with client_for(app) as client:
        token = settings.token_file.read_text(encoding="ascii")
        auth = {"Authorization": f"Bearer {token}", "Origin": ORIGIN}

        added = client.post("/v1/secrets", headers=auth, json={"name": "api_key", "value": secret_val})
        assert added.status_code == 200
        assert added.json()["name"] == "api_key"
        assert secret_val not in added.text

        listed = client.get("/v1/secrets", headers=auth)
        assert listed.status_code == 200
        assert [s["name"] for s in listed.json()["secrets"]] == ["api_key"]
        assert secret_val not in listed.text

        rule = client.post(
            "/v1/network/rules",
            headers=auth,
            json={"account": "pai-download", "host": "huggingface.co", "duration": "once"},
        )
        assert rule.status_code == 200
        rid = rule.json()["id"]
        assert client.delete(f"/v1/network/rules/{rid}", headers=auth).status_code == 200
        assert client.delete("/v1/secrets/api_key", headers=auth).status_code == 200

    assert secret_val not in caplog.text
