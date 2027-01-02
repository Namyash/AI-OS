"""Tests for M6.7 workspace files API: list, preview, and strict path confinement."""

from __future__ import annotations

from pathlib import Path

from backend.api.app import create_app
from backend.core.config import load_settings
from backend.tests.api.support import ORIGIN, PORT, FakeHelper, client_for
from backend.tests.settings_support import settings_environment


def test_files_api_lists_previews_and_blocks_escapes(tmp_path: Path) -> None:
    static_dir = tmp_path / "ui"
    static_dir.mkdir()
    (static_dir / "index.html").write_text("<html></html>", encoding="utf-8")
    settings = load_settings(settings_environment(tmp_path, PAI_STATIC_DIR=str(static_dir), PAI_PORT=str(PORT)))
    helper = FakeHelper({"state": {"available": False}})
    app = create_app(settings, install_helper=helper, models_helper=helper, downloads_helper=helper)

    workspace = settings.data_dir / "workspace"
    (workspace / "notes").mkdir(parents=True)
    (workspace / "notes" / "todo.txt").write_text("Finish phase 6", encoding="utf-8")
    (tmp_path / "outside.txt").write_text("secret", encoding="utf-8")

    with client_for(app) as client:
        token = settings.token_file.read_text(encoding="ascii")
        auth = {"Authorization": f"Bearer {token}", "Origin": ORIGIN}

        root_list = client.get("/v1/files", headers=auth)
        assert root_list.status_code == 200
        assert [e["name"] for e in root_list.json()["entries"]] == ["notes"]

        preview = client.get("/v1/files/preview?path=notes/todo.txt", headers=auth)
        assert preview.status_code == 200
        assert preview.json()["content"] == "Finish phase 6"

        # Path traversal refused
        assert client.get("/v1/files?path=..", headers=auth).status_code == 422
        assert client.get(f"/v1/files/preview?path={tmp_path / 'outside.txt'}", headers=auth).status_code == 422
