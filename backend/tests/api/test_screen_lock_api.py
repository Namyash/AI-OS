"""API tests for M2.8 screen lock: locked sessions block every sensitive endpoint with 423."""

from __future__ import annotations

import logging
from pathlib import Path

import pytest

from backend.api.app import create_app
from backend.core.config import load_settings
from backend.tests.api.support import ORIGIN, PORT, FakeHelper, client_for
from backend.tests.settings_support import settings_environment


def _setup_app(tmp_path: Path):
    static_dir = tmp_path / "ui"
    static_dir.mkdir()
    (static_dir / "index.html").write_text("<html><body>lock-ui</body></html>", encoding="utf-8")
    settings = load_settings(settings_environment(tmp_path, PAI_STATIC_DIR=str(static_dir), PAI_PORT=str(PORT)))
    helper = FakeHelper({"state": {"available": False}})
    app = create_app(settings, install_helper=helper, models_helper=helper, downloads_helper=helper)
    return app, settings


def test_locked_screen_blocks_api_and_schema_until_unlocked(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    app, settings = _setup_app(tmp_path)

    with client_for(app) as client:
        token = settings.token_file.read_text(encoding="ascii")
        auth = {"Authorization": f"Bearer {token}", "Origin": ORIGIN}

        # Initially disabled & unlocked
        status = client.get("/v1/lock", headers=auth)
        assert status.status_code == 200
        assert status.json() == {
            "enabled": False,
            "locked": False,
            "idle_minutes": 15,
            "retry_after_seconds": 0,
        }

        # Set PIN & lock
        set_pin = client.post("/v1/lock/pin", headers=auth, json={"pin": "7391", "idle_minutes": 5})
        assert set_pin.status_code == 200
        assert set_pin.json()["enabled"] is True
        assert set_pin.json()["idle_minutes"] == 5

        locked = client.post("/v1/lock", headers=auth)
        assert locked.status_code == 200
        assert locked.json()["locked"] is True

        # Unauthenticated request still gets 401 (never reveals lock state)
        assert client.get("/v1/lock").status_code == 401

        # Protected API & OpenAPI schema answer HTTP 423 screen_locked
        for path in ("/v1/conversations", "/v1/models", "/v1/assistant", "/openapi.json"):
            blocked = client.get(path, headers=auth)
            assert blocked.status_code == 423, path
            assert blocked.json()["error"]["code"] == "screen_locked"

        # Mutating lock settings is also blocked while locked
        assert client.post("/v1/lock/idle", headers=auth, json={"idle_minutes": 0}).status_code == 423
        assert client.post("/v1/lock/disable", headers=auth, json={"current_pin": "7391"}).status_code == 423

        # Allowed while locked: health, lock status, static UI
        assert client.get("/health", headers=auth).status_code == 200
        assert client.get("/v1/lock", headers=auth).json()["locked"] is True
        ui = client.get("/", headers=auth)
        assert ui.status_code == 200
        assert "lock-ui" in ui.text

        # Wrong PIN refused
        wrong = client.post("/v1/lock/unlock", headers=auth, json={"pin": "0000"})
        assert wrong.status_code == 422
        assert wrong.json()["error"]["code"] == "lock_refused"
        assert wrong.json()["error"]["reason"] == "wrong-pin"

        # Correct PIN unlocks and restores API
        unlocked = client.post("/v1/lock/unlock", headers=auth, json={"pin": "7391"})
        assert unlocked.status_code == 200
        assert unlocked.json()["locked"] is False
        assert client.get("/v1/conversations", headers=auth).status_code == 200

        # PIN never appears in logs
        assert "7391" not in caplog.text
        assert "0000" not in caplog.text
