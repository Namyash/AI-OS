"""The routes for fetching a model: nobody is asked without need, and what a stranger says is checked."""

from __future__ import annotations

import logging
import time
from collections.abc import Iterator
from dataclasses import asdict, replace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend.api.app import create_app
from backend.core.config import Settings
from backend.core.helper import HelperAbsent, HelperRefusal, HelperUnreachable
from backend.llm import downloads as module
from backend.tests.api.support import ORIGIN, FakeHelper, client_for
from model_runtime.downloads.state import DOWNLOADING, FAILED, RECEIVED, State, write_state

SUM, VERSION = "ab" * 32, "0123456789" * 4
FOUND = {"id": "publisher/Toy-GGUF", "licence": "mit", "downloads": 7, "gated": False}
FILE = {"file": "Q4/Toy.gguf", "size_bytes": 9, "sha256": SUM}
FILES = {"repository": "publisher/Toy-GGUF", "licence": None, "gated": False, "revision": VERSION, "files": [FILE]}
BODY = {"repository": "publisher/Toy-GGUF", "revision": VERSION, **FILE}
RUNNING = State(DOWNLOADING, "publisher/Toy-GGUF", "Q4/Toy.gguf", 9, 4, sha256=SUM)
STATE_FIELDS = {"phase", "repository", "file", "size_bytes", "received_bytes", "reason", "message", "path"}

ROUTES: list[tuple[str, str, Any]] = [
    ("GET", "/v1/downloads", None),
    ("POST", "/v1/downloads/search", {"words": "toy"}),
    ("POST", "/v1/downloads/files", {"repository": "publisher/Toy-GGUF"}),
    ("POST", "/v1/downloads", BODY),
    ("DELETE", "/v1/downloads", None),
]


@pytest.fixture
def service() -> FakeHelper:
    return FakeHelper(
        {
            "search": {"repositories": [FOUND]},
            "files": FILES,
            "start": asdict(RUNNING),
            "cancel": asdict(replace(RUNNING, phase="stopped", received_bytes=0)),
        }
    )


@pytest.fixture
def store() -> FakeHelper:
    return FakeHelper({"state": {"phase": "idle"}, "take": {"phase": "copying"}})


@pytest.fixture
def client(
    settings: Settings, service: FakeHelper, store: FakeHelper, monkeypatch: pytest.MonkeyPatch
) -> Iterator[TestClient]:
    monkeypatch.setattr("model_runtime.downloads.state._is_running", lambda _folder: True)
    settings.models_dir.mkdir()
    settings.downloads_state.mkdir()
    with client_for(create_app(settings, models_helper=store, downloads_helper=service)) as running:
        yield running


def ask(client: TestClient, auth: dict[str, str], method: str, path: str, body: object = None):
    return client.request(method, path, json=body, headers={**auth, "Origin": ORIGIN})


# ------------------------------------------------------------------------------------------------ who may
@pytest.mark.parametrize(("method", "path", "body"), ROUTES)
def test_every_route_needs_authentication(
    client: TestClient, service: FakeHelper, method: str, path: str, body: object
) -> None:
    assert client.request(method, path, json=body).status_code == 401
    assert service.calls == []


@pytest.mark.parametrize(("method", "path", "body"), [route for route in ROUTES if route[0] != "GET"])
def test_another_page_cannot_reach_out_to_the_internet_through_the_browsers_session(
    client: TestClient, auth: dict[str, str], service: FakeHelper, method: str, path: str, body: object
) -> None:
    session = client.post("/v1/session", headers=auth).json()["session_id"]
    for origin in ({}, {"Origin": "http://example.org"}):
        headers = {"Cookie": f"pai_session={session}", **origin}
        assert client.request(method, path, json=body, headers=headers).status_code == 403
    assert service.calls == []


# ------------------------------------------------------------------------------------------------ the way of a download
def test_searching_looking_into_one_and_starting(client: TestClient, auth: dict[str, str], service: FakeHelper) -> None:
    answer = ask(client, auth, "POST", "/v1/downloads/search", {"words": "toy"})
    assert (answer.status_code, answer.json()) == (200, {"repositories": [FOUND]})
    assert answer.headers["cache-control"] == "no-store"
    files = ask(client, auth, "POST", "/v1/downloads/files", {"repository": FOUND["id"]}).json()
    (file,) = files.pop("files")
    assert files == {key: value for key, value in FILES.items() if key != "files"}
    assert set(file) == {*FILE, "reason", "message"} and file["reason"] is None
    begun = ask(client, auth, "POST", "/v1/downloads", BODY)
    assert begun.status_code == 202 and set(begun.json()) == STATE_FIELDS
    assert (begun.json()["phase"], begun.json()["path"]) == ("downloading", None)
    assert service.calls == [
        ("search", {"words": "toy"}),
        ("files", {"repository": FOUND["id"]}),
        ("start", BODY),
    ]


def test_every_file_comes_with_what_we_have_to_say_about_it(
    client: TestClient, auth: dict[str, str], service: FakeHelper, settings: Settings
) -> None:
    (settings.models_dir / "here.gguf").write_bytes(b"x")
    names = ["here.gguf", "a-00001-of-00002.gguf", "mmproj-a.gguf", "huge.gguf", "good.gguf"]
    listed = [{**FILE, "file": name, "size_bytes": 2**60 if name == "huge.gguf" else 9} for name in names]
    service.answers["files"] = {**FILES, "files": listed}
    files = ask(client, auth, "POST", "/v1/downloads/files", {"repository": "a/b"}).json()["files"]
    assert [file["reason"] for file in files] == ["already-there", "one-part", "other-kind", "no-room", None]
    assert all(file["message"].endswith(".") for file in files[:4])


@pytest.mark.parametrize("change", [{"file": "a-00001-of-00002.gguf"}, {"size_bytes": 2**60}, {"file": "here.gguf"}])
def test_what_cannot_be_fetched_is_refused_without_opening_the_firewall(
    client: TestClient, auth: dict[str, str], service: FakeHelper, settings: Settings, change: dict[str, Any]
) -> None:
    (settings.models_dir / "here.gguf").write_bytes(b"x")
    error = ask(client, auth, "POST", "/v1/downloads", {**BODY, **change})
    assert (error.status_code, error.json()["error"]["code"]) == (422, "download_refused")
    assert error.json()["error"]["reason"] in {"one-part", "no-room", "already-there"}
    assert error.json()["error"]["detail"].endswith(".") and service.calls == []


# ------------------------------------------------------------------------------------------- nobody is asked in vain
def test_how_far_it_is_comes_from_the_note(
    client: TestClient, auth: dict[str, str], service: FakeHelper, settings: Settings
) -> None:
    nothing = {**asdict(State())}
    del nothing["sha256"]
    assert ask(client, auth, "GET", "/v1/downloads").json() == nothing
    write_state(settings.downloads_state, RUNNING, lasting=False)
    answer = ask(client, auth, "GET", "/v1/downloads")
    assert set(answer.json()) == STATE_FIELDS and answer.json()["received_bytes"] == 4
    assert answer.headers["cache-control"] == "no-store" and service.calls == []


def test_only_what_is_there_is_stopped(
    client: TestClient, auth: dict[str, str], service: FakeHelper, settings: Settings
) -> None:
    assert ask(client, auth, "DELETE", "/v1/downloads").json()["phase"] == "idle"
    write_state(settings.downloads_state, replace(RUNNING, phase=FAILED, reason="checksum"), lasting=False)
    assert ask(client, auth, "DELETE", "/v1/downloads").json()["reason"] == "checksum"
    assert service.calls == [], "that would open the firewall for nothing"
    write_state(settings.downloads_state, RUNNING, lasting=False)
    assert ask(client, auth, "DELETE", "/v1/downloads").json()["phase"] == "stopped"
    assert service.calls == [("cancel", {})]


def test_a_finished_download_goes_to_the_store_while_no_page_is_open(
    settings: Settings, store: FakeHelper, service: FakeHelper, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(module, "LOOK_EVERY", 0.02)
    settings.models_dir.mkdir()
    settings.downloads_state.mkdir()
    write_state(settings.downloads_state, replace(RUNNING, phase=RECEIVED, path="Toy.gguf"), lasting=False)
    with client_for(create_app(settings, models_helper=store, downloads_helper=service)):
        deadline = time.monotonic() + 20
        while ("take", {"file": "Toy.gguf", "sha256": SUM}) not in store.calls:
            assert time.monotonic() < deadline
            time.sleep(0.01)
    assert service.calls == []


# ------------------------------------------------------------------------------------------------ what is not passed on
@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("/search", {}),
        ("/search", {"words": "x" * 101}),
        ("/search", {"words": 7}),
        ("/search", {"words": "x", "limit": 1000}),
        ("/files", {"repository": ""}),
        ("/files", {"repository": "x" * 201}),
        ("", {**BODY, "size_bytes": 0}),
        ("", {**BODY, "size_bytes": "x"}),
        ("", {**BODY, "sha256": SUM[1:]}),
        ("", {**BODY, "file": ""}),
        ("", {**BODY, "url": "https://example.org"}),
        ("", {key: value for key, value in BODY.items() if key != "revision"}),
    ],
)
def test_an_absurd_request_does_not_reach_the_service(
    client: TestClient, auth: dict[str, str], service: FakeHelper, path: str, body: dict[str, Any]
) -> None:
    response = ask(client, auth, "POST", f"/v1/downloads{path}", body)
    assert (response.status_code, response.json()["error"]["code"]) == (422, "validation_error")
    assert service.calls == []


@pytest.mark.parametrize(
    ("said", "status", "error"),
    [
        (
            HelperRefusal("refused", "There is no connection to huggingface.co.", "no-connection"),
            422,
            {
                "code": "download_refused",
                "message": "The download service refused this request",
                "reason": "no-connection",
                "detail": "There is no connection to huggingface.co.",
            },
        ),
        (
            HelperRefusal("wrong-phase", "x"),
            409,
            {"code": "download_busy", "message": "The download service is busy with another model"},
        ),
        (HelperAbsent(), 502, {"code": "download_unavailable", "message": "The download service did not answer"}),
        (HelperUnreachable(), 502, {"code": "download_unavailable", "message": "The download service did not answer"}),
        (
            HelperRefusal("internal", "x"),
            502,
            {"code": "download_unavailable", "message": "The download service did not answer"},
        ),
    ],
    ids=["refused", "busy", "absent", "silent", "failed"],
)  # fmt: skip
def test_what_the_service_says_reaches_the_page_in_the_words_of_the_api(
    client: TestClient, auth: dict[str, str], service: FakeHelper, said: Exception, status: int, error: dict[str, str]
) -> None:
    service.answers.update(search=said, files=said, start=said)
    for path, body in (("/search", {"words": "x"}), ("/files", {"repository": "a/b"}), ("", BODY)):
        response = ask(client, auth, "POST", f"/v1/downloads{path}", body)
        assert (response.status_code, response.json()) == (status, {"error": error})


@pytest.mark.parametrize(
    ("op", "path", "body", "answer"),
    [
        ("search", "/search", {"words": "x"}, {}),
        ("search", "/search", {"words": "x"}, {"repositories": [{**FOUND, "downloads": "many"}]}),
        ("files", "/files", {"repository": "a/b"}, {**FILES, "revision": None}),
        ("files", "/files", {"repository": "a/b"}, {**FILES, "files": [{"file": "x"}]}),
        ("start", "", BODY, {"phase": "flying"}),
    ],
)
def test_an_answer_of_another_shape_is_a_fault_and_never_passed_on(
    client: TestClient,
    auth: dict[str, str],
    service: FakeHelper,
    op: str,
    path: str,
    body: object,
    answer: object,
    caplog: pytest.LogCaptureFixture,
) -> None:
    service.answers[op] = answer
    with caplog.at_level(logging.ERROR):
        response = ask(client, auth, "POST", f"/v1/downloads{path}", body)
    assert (response.status_code, response.json()["error"]["code"]) == (502, "download_unavailable")
    assert "the download service answered with an unexpected shape" in caplog.text
