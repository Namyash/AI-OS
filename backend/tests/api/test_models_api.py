"""The routes for the local models: what the store says is checked, and what the person may do is passed on."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend.api.app import create_app
from backend.core.config import Settings
from backend.core.helper import HelperAbsent, HelperRefusal, HelperUnreachable
from backend.llm.library import Library
from backend.llm.tasks import Tried
from backend.tests.api.support import ORIGIN, FakeHelper, client_for
from model_runtime.manager.checksum_list import LIST, write_list
from model_runtime.tests.toy_model import toy_model

SUM = "ab" * 32
IDLE = {
    "phase": "idle",
    "name": "",
    "file": "",
    "size_bytes": 0,
    "copied_bytes": 0,
    "compared": False,
    "reason": None,
    "message": "",
}
COPYING = {**IDLE, "phase": "copying", "name": "Toy model", "file": "toy.gguf", "size_bytes": 9, "copied_bytes": 4}
DONE = {**COPYING, "phase": "done", "copied_bytes": 9, "compared": True}
ON_DISC = {
    "path": "toy.gguf",
    "size_bytes": 9,
    "name": "Toy model",
    "checksum": True,
    "reason": None,
    "message": "This model fits.",
    "fit": "fits",
}
DISC = {"drive": "sr0", "label": "MODELS", "reason": None, "message": "", "models": [ON_DISC], "more": 0}
BODY = {"drive": "sr0", "path": "toy.gguf", "size_bytes": 9}

ROUTES: list[tuple[str, str, Any]] = [
    ("GET", "/v1/models", None),
    ("GET", "/v1/models/discs", None),
    ("POST", "/v1/models/import", BODY),
    ("DELETE", "/v1/models/import", None),
    ("DELETE", "/v1/models/toy.gguf", None),
]


@pytest.fixture
def store() -> FakeHelper:
    return FakeHelper(
        {
            "state": IDLE,
            "discs": {"discs": [DISC]},
            "import": COPYING,
            "cancel": {**COPYING, "phase": "stopped"},
            "delete": {},
        }
    )


@pytest.fixture
def client(settings: Settings, store: FakeHelper) -> Iterator[TestClient]:
    settings.models_dir.mkdir()
    with client_for(create_app(settings, models_helper=store)) as running:
        yield running


def ask(client: TestClient, auth: dict[str, str], method: str, path: str, body: object = None):
    return client.request(method, path, json=body, headers={**auth, "Origin": ORIGIN})


# ------------------------------------------------------------------------------------------------ who may
@pytest.mark.parametrize(("method", "path", "body"), ROUTES)
def test_every_route_needs_authentication(
    client: TestClient, store: FakeHelper, method: str, path: str, body: object
) -> None:
    assert client.request(method, path, json=body).status_code == 401
    assert store.calls == []


@pytest.mark.parametrize(("method", "path", "body"), [route for route in ROUTES if route[0] != "GET"])
def test_another_page_cannot_change_anything_through_the_browsers_session(
    client: TestClient, auth: dict[str, str], store: FakeHelper, method: str, path: str, body: object
) -> None:
    session = client.post("/v1/session", headers=auth).json()["session_id"]
    for origin in ({}, {"Origin": "http://example.org"}):
        headers = {"Cookie": f"pai_session={session}", **origin}
        assert client.request(method, path, json=body, headers=headers).status_code == 403
    assert store.calls == []


# ------------------------------------------------------------------------------------------------ what is here
def test_the_list_has_the_models_and_how_far_the_import_is(
    client: TestClient, auth: dict[str, str], store: FakeHelper, settings: Settings
) -> None:
    (settings.models_dir / "toy.gguf").write_bytes(toy_model())
    (settings.models_dir / LIST).write_bytes(write_list({"toy.gguf": SUM}))
    store.answers["state"] = DONE
    response = ask(client, auth, "GET", "/v1/models")
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    answer = response.json()
    assert answer["importing"] == DONE
    (model,) = answer["models"]
    assert (model["file"], model["name"], model["context_length"]) == ("toy.gguf", "Toy model", 512)
    assert model["sha256"] == SUM, "what the store has written down beside the models"
    fields = {"file", "name", "size_bytes", "context_length", "sha256", "added_at", "fit", "message", "tasks"}
    assert set(model) == fields


def test_how_a_model_did_is_told_when_it_has_had_every_task(
    client: TestClient, auth: dict[str, str], settings: Settings
) -> None:
    (settings.models_dir / "toy.gguf").write_bytes(toy_model())
    library = Library(settings.models_dir, settings.database_path)
    for tried, shown in (
        (Tried(), None),
        (Tried(4, 4, 4), None),
        (Tried(5, 5, 4), {"asked": 5, "kept": 5, "right": 4}),
    ):
        library.models()
        library.remember_tried("toy.gguf", tried)
        (model,) = ask(client, auth, "GET", "/v1/models").json()["models"]
        assert model["tasks"] == shown


@pytest.mark.parametrize(
    "answer", [HelperAbsent(), HelperUnreachable(), HelperRefusal("internal", "x"), {"phase": "?"}]
)
def test_the_models_are_listed_although_the_store_does_not_answer(
    client: TestClient, auth: dict[str, str], store: FakeHelper, settings: Settings, answer: object
) -> None:
    (settings.models_dir / "toy.gguf").write_bytes(toy_model())
    store.answers["state"] = answer
    found = ask(client, auth, "GET", "/v1/models").json()
    assert found["importing"] is None and [model["file"] for model in found["models"]] == ["toy.gguf"]


def test_a_list_that_cannot_be_made_is_an_error_and_not_an_empty_list(
    client: TestClient, auth: dict[str, str], settings: Settings, caplog: pytest.LogCaptureFixture
) -> None:
    settings.models_dir.rmdir()
    response = ask(client, auth, "GET", "/v1/models")
    assert (response.status_code, response.json()["error"]["code"]) == (502, "model_store_unavailable")
    settings.models_dir.mkdir()
    settings.database_path.write_bytes(b"not a database, and longer than one hundred bytes " * 4)
    response = ask(client, auth, "GET", "/v1/models")
    assert (response.status_code, response.json()["error"]["code"]) == (503, "database_unavailable")
    assert caplog.text.count("the models could not be listed") == 2


# ------------------------------------------------------------------------------------------------ the store
def test_the_discs_and_the_import_are_passed_on(client: TestClient, auth: dict[str, str], store: FakeHelper) -> None:
    assert ask(client, auth, "GET", "/v1/models/discs").json() == {"discs": [DISC]}
    begun = ask(client, auth, "POST", "/v1/models/import", BODY)
    assert (begun.status_code, begun.json()) == (202, COPYING)
    assert ask(client, auth, "DELETE", "/v1/models/import").json()["phase"] == "stopped"
    assert ask(client, auth, "DELETE", "/v1/models/toy.gguf").json() == {}
    assert store.calls == [("discs", {}), ("import", BODY), ("cancel", {}), ("delete", {"file": "toy.gguf"})]


@pytest.mark.parametrize(
    "changed",
    [
        {"drive": ""},
        {"drive": "x" * 17},
        {"path": ""},
        {"path": "x" * 1025},
        {"size_bytes": -1},
        {"size_bytes": "x"},
        {"sha256": SUM},
    ],
)  # fmt: skip
def test_an_absurd_request_does_not_reach_the_store(
    client: TestClient, auth: dict[str, str], store: FakeHelper, changed: dict[str, object]
) -> None:
    response = ask(client, auth, "POST", "/v1/models/import", {**BODY, **changed})
    assert (response.status_code, response.json()["error"]["code"]) == (422, "validation_error")
    assert store.calls == []


@pytest.mark.parametrize(
    ("refusal", "status", "error"),
    [
        (
            HelperRefusal("refused", "The disk is full.", "no-room"),
            422,
            {"code": "model_refused", "message": "This cannot be done with this model", "reason": "no-room",
             "detail": "The disk is full."},
        ),
        (
            HelperRefusal("wrong-phase", "x"),
            409,
            {"code": "model_store_busy", "message": "The model store is busy with another model"},
        ),
        (HelperAbsent(), 502, {"code": "model_store_unavailable", "message": "The model store did not answer"}),
        (HelperUnreachable(), 502, {"code": "model_store_unavailable", "message": "The model store did not answer"}),
        (HelperRefusal("bad-request", "x"), 422, {"code": "validation_error", "message": "The request is invalid"}),
    ],
    ids=["refused", "busy", "absent", "silent", "not understood"],
)  # fmt: skip
def test_what_the_store_says_reaches_the_page_in_the_words_of_the_api(
    client: TestClient, auth: dict[str, str], store: FakeHelper, refusal: Exception, status: int, error: dict[str, str]
) -> None:
    store.answers["import"] = refusal
    response = ask(client, auth, "POST", "/v1/models/import", BODY)
    assert (response.status_code, response.json()) == (status, {"error": error})


@pytest.mark.parametrize(
    "answer", [{}, {"discs": [{}]}, {"discs": [{**DISC, "models": [{**ON_DISC, "fit": "maybe"}]}]}]
)
def test_an_answer_of_another_shape_is_a_fault_and_never_passed_on(
    client: TestClient, auth: dict[str, str], store: FakeHelper, answer: object, caplog: pytest.LogCaptureFixture
) -> None:
    store.answers["discs"] = answer
    with caplog.at_level(logging.ERROR):
        response = ask(client, auth, "GET", "/v1/models/discs")
    assert (response.status_code, response.json()["error"]["code"]) == (502, "model_store_unavailable")
    assert "the model store answered with an unexpected shape" in caplog.text
