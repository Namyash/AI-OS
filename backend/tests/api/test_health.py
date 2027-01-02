"""GET /health: authenticated, reports the migrated schema version, and never blocks the event loop."""

from __future__ import annotations

import asyncio
import sqlite3
import threading

import pytest
from fastapi.testclient import TestClient

from backend.core.config import Settings
from backend.core.version import __version__
from backend.database import migrate


def test_health_reports_status_schema_version_and_package_version(client: TestClient, auth: dict[str, str]) -> None:
    response = client.get("/health", headers=auth)
    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "schema_version": max(m.version for m in migrate.discover()),
        "version": __version__,
    }


def test_schema_version_is_read_from_the_database_not_from_the_source_tree(
    client: TestClient, auth: dict[str, str], settings: Settings
) -> None:
    connection = sqlite3.connect(settings.database_path)
    try:
        connection.execute("DELETE FROM schema_migrations WHERE version > 0")
        connection.commit()
    finally:
        connection.close()
    assert client.get("/health", headers=auth).json()["schema_version"] == 0


def test_health_requires_authentication(client: TestClient) -> None:
    assert client.get("/health").status_code == 401


def test_blocking_database_work_runs_off_the_event_loop(
    client: TestClient, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    ran_on_event_loop: list[bool] = []
    real_connect = migrate.connect

    def observing_connect(path: object, **options: bool) -> sqlite3.Connection:
        try:
            asyncio.get_running_loop()
        except RuntimeError:  # no running loop in this thread: a worker thread, as intended
            ran_on_event_loop.append(False)
        else:
            ran_on_event_loop.append(True)
        return real_connect(path, **options)  # type: ignore[arg-type]

    monkeypatch.setattr("backend.api.health.migrate.connect", observing_connect)
    assert client.get("/health", headers=auth).status_code == 200
    assert ran_on_event_loop == [False]


def remove_the_database(settings: Settings) -> None:
    """With what SQLite keeps beside it. The start still reads it for a moment, and Windows deletes no file in use."""
    for thread in [one for one in threading.enumerate() if one.name == "resume"]:
        thread.join(30)
    for ending in ("", "-wal", "-shm"):
        (settings.data_dir / f"{settings.database_path.name}{ending}").unlink(missing_ok=True)


def test_a_database_that_has_gone_is_reported_and_not_replaced_by_an_empty_one(
    client: TestClient, auth: dict[str, str], settings: Settings
) -> None:
    remove_the_database(settings)
    response = client.get("/health", headers=auth)
    assert response.status_code == 503 and response.json()["error"]["code"] == "database_unavailable"
    assert not settings.database_path.exists(), "asking for the health of a database must not create one"


def test_a_file_that_is_not_a_database_is_reported(
    client: TestClient, auth: dict[str, str], settings: Settings
) -> None:
    remove_the_database(settings)
    settings.database_path.write_bytes(b"this is not a database, " * 100)
    assert client.get("/health", headers=auth).status_code == 503
