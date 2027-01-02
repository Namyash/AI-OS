"""Loading a model and talking to it through the API: what the page sends, and what it gets to hear."""

from __future__ import annotations

import http.client
import json
import socket
import sqlite3
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
import uvicorn
from fastapi.testclient import TestClient

from backend.api import app as module
from backend.api.app import create_app
from backend.core.config import load_settings
from backend.llm.library import Library
from backend.memory.conversations import Conversations
from backend.tests.api.support import ORIGIN, PORT, client_for
from backend.tests.llm.scripted_engine import HANG_TIMEOUT, UNTIL_STOPPED, ScriptedEngine
from backend.tests.llm.talk_support import GIB, wait_for
from backend.tests.settings_support import settings_environment
from model_runtime.adapters.llama_cpp import EngineUnavailable, Piece
from model_runtime.manager.machine import Machine
from model_runtime.tests.toy_model import toy_model

NOTHING = {"state": "none", "model": None, "message": ""}
TOY = {"file": "toy.gguf", "name": "Toy model"}


@pytest.fixture
def engine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> ScriptedEngine:
    folder = tmp_path / "models"
    folder.mkdir()
    (folder / "toy.gguf").write_bytes(toy_model())
    library = module.Library
    machine = Machine(8 * GIB, 5 * GIB, 4, 3, ())
    monkeypatch.setattr(module, "Library", lambda models, database: library(models, database, lambda: machine))
    return ScriptedEngine(folder)


@pytest.fixture
def app(tmp_path: Path, engine: ScriptedEngine) -> Any:
    return create_app(load_settings(settings_environment(tmp_path, PAI_PORT=str(PORT))), engine=engine)


@pytest.fixture
def client(tmp_path: Path, app: Any) -> Iterator[TestClient]:
    with client_for(app) as client:
        token = (tmp_path / "run" / "token").read_text(encoding="ascii")
        client.headers.update({"Authorization": f"Bearer {token}", "Origin": ORIGIN})
        yield client


def use_the_toy(client: TestClient) -> None:
    assert client.post("/v1/assistant", json={"file": "toy.gguf"}).status_code == 202
    wait_for(lambda: client.get("/v1/assistant").json()["state"] == "ready", "the model")


def events(raw: str) -> list[tuple[str, dict[str, Any]]]:
    found = []
    for block in raw.split("\n\n"):
        if block and not block.startswith(":"):
            name, data = block.split("\n")
            found.append((name.removeprefix("event: "), json.loads(data.removeprefix("data: "))))
    return found


def test_a_model_that_was_loaded_is_tried_and_the_page_hears_how_it_did(client: TestClient) -> None:
    def tasks() -> object:
        (toy,) = client.get("/v1/models").json()["models"]
        return toy["tasks"]

    assert tasks() is None
    use_the_toy(client)
    wait_for(lambda: tasks() is not None, "the end of the trial")
    # The script fills in the simplest thing that has the form: nothing is to be done.
    assert tasks() == {"asked": 5, "kept": 5, "right": 1}


def test_whatever_the_person_wants_ends_the_trial_of_a_model(client: TestClient, engine: ScriptedEngine) -> None:
    engine.speaks.clear()
    use_the_toy(client)
    wait_for(lambda: len(engine.writings) == 1, "the first task")
    assert client.delete("/v1/assistant").json() == NOTHING
    assert engine.writings[0].stopped.is_set() and len(engine.writings) == 1


def say(client: TestClient, content: str, conversation: str | None = None) -> list[tuple[str, dict[str, Any]]]:
    response = client.post("/v1/messages", json={"conversation_id": conversation, "content": content})
    assert response.status_code == 200, response.json()
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.headers["cache-control"] == "no-store"
    return events(response.text)


def error(response: Any) -> tuple[int, str]:
    return response.status_code, response.json()["error"]["code"]


# ------------------------------------------------------------------------------------------------ the model in use
def test_a_model_is_used_and_no_longer_used(client: TestClient, engine: ScriptedEngine) -> None:
    assert client.get("/v1/assistant").json() == NOTHING
    engine.loads.clear()
    loading = client.post("/v1/assistant", json={"file": "toy.gguf"})
    assert (loading.status_code, loading.json()) == (202, {"state": "loading", "model": TOY, "message": ""})
    engine.loads.set()
    wait_for(lambda: client.get("/v1/assistant").json()["state"] == "ready", "the model")
    ready = client.get("/v1/assistant")
    assert ready.json() == {"state": "ready", "model": TOY, "message": ""}
    assert ready.headers["cache-control"] == "no-store"
    assert client.delete("/v1/assistant").json() == NOTHING


def test_a_model_that_cannot_be_used_is_refused_with_a_sentence(client: TestClient) -> None:
    response = client.post("/v1/assistant", json={"file": "missing.gguf"})
    assert error(response) == (422, "model_refused")
    assert response.json()["error"]["reason"] == "not-there"
    assert response.json()["error"]["detail"] == "This model is not here any more."
    assert error(client.post("/v1/assistant", json={"file": "toy.gguf", "now": True})) == (422, "validation_error")


def fails_with(problem: Exception) -> Callable[..., None]:
    def fails(*_arguments: object) -> None:
        raise problem

    return fails


@pytest.mark.parametrize(
    ("problem", "expected"),
    [
        (sqlite3.OperationalError("database is locked"), (503, "database_unavailable")),
        (PermissionError(13, "Permission denied"), (502, "model_store_unavailable")),
    ],
    ids=["database", "folder"],
)
def test_a_model_cannot_be_used_while_nobody_can_read_which_there_are(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, problem: Exception, expected: tuple[int, str]
) -> None:
    monkeypatch.setattr(Library, "models", fails_with(problem))
    assert error(client.post("/v1/assistant", json={"file": "toy.gguf"})) == expected


def test_without_the_database_there_are_no_conversations(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    broken = fails_with(sqlite3.DatabaseError("database disk image is malformed"))
    for what in ("all", "one", "delete"):
        monkeypatch.setattr(Conversations, what, broken)
    for method, path in (("GET", ""), ("GET", "/some"), ("DELETE", "/some")):
        assert error(client.request(method, f"/v1/conversations{path}")) == (503, "database_unavailable")


def test_without_an_engine_the_page_hears_that(client: TestClient, engine: ScriptedEngine) -> None:
    engine.away = True
    assert client.get("/v1/assistant").json()["state"] == "unavailable"


# ------------------------------------------------------------------------------------------------ talking
def test_a_conversation_from_the_first_word_to_the_last(client: TestClient, engine: ScriptedEngine) -> None:
    use_the_toy(client)
    engine.says = [Piece("Hm.", thinking=True), "Hello, ", "Grüße\n\nall."]
    begin, *pieces, end = say(client, "Who are\nyou?")
    assert begin[0] == "begin" and begin[1]["left_out"] == 0
    conversation, question = begin[1]["conversation"], begin[1]["question"]
    assert conversation["title"] == "Who are you?" and set(conversation) == {"id", "title", "updated_at"}
    assert (question["role"], question["content"], question["state"]) == ("user", "Who are\nyou?", "complete")
    assert pieces == [
        ("thinking", {"text": "Hm."}),
        ("piece", {"text": "Hello, "}),
        ("piece", {"text": "Grüße\n\nall."}),
    ]
    answer = end[1]["answer"]
    assert end[0] == "end" and end[1]["problem"] == "" and answer["id"] == begin[1]["answer_id"]
    assert (answer["content"], answer["state"], answer["model_name"]) == (
        "Hello, Grüße\n\nall.",
        "complete",
        "Toy model",
    )

    whole = client.get(f"/v1/conversations/{conversation['id']}").json()
    assert whole["messages"] == [question, answer] and whole["title"] == "Who are you?"
    again = say(client, "And now?", conversation["id"])
    assert again[0][1]["conversation"]["id"] == conversation["id"]
    assert [one["id"] for one in client.get("/v1/conversations").json()["conversations"]] == [conversation["id"]]
    assert client.delete(f"/v1/conversations/{conversation['id']}").json() == {}
    assert client.get("/v1/conversations").json() == {"conversations": []}
    assert error(client.get(f"/v1/conversations/{conversation['id']}")) == (404, "not_found")


def test_what_is_refused_before_anything_is_said(client: TestClient, engine: ScriptedEngine) -> None:
    def refused(content: str = "Hello", conversation: str | None = None, **more: object) -> tuple[int, str]:
        body = {"conversation_id": conversation, "content": content, **more}
        return error(
            client.post("/v1/messages", content=json.dumps(body), headers={"Content-Type": "application/json"})
        )

    assert refused() == (409, "assistant_not_ready")
    use_the_toy(client)
    for content in ("", " \n ", "x" * 32_001, "half a letter \ud800"):
        assert refused(content) == (422, "validation_error")
    assert refused(role="system") == (422, "validation_error")
    assert refused(conversation="missing") == (404, "not_found")
    assert refused("word " * 900) == (422, "message_refused")
    assert client.get("/v1/conversations").json() == {"conversations": []}


def test_an_answer_that_breaks_off_is_told_in_the_stream(client: TestClient, engine: ScriptedEngine) -> None:
    use_the_toy(client)
    engine.says = ["Half", EngineUnavailable("gone")]
    end = say(client, "Hello")[-1][1]
    assert (end["answer"]["state"], end["answer"]["content"]) == ("failed", "Half") and "ended by itself" in end[
        "problem"
    ]


# ---------------------------------------------------------------------------------------- over a real connection
@pytest.fixture
def served(tmp_path: Path, app: Any) -> Iterator[tuple[int, dict[str, str]]]:
    """A real server, because only that notices that a page goes away."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    settings = load_settings(settings_environment(tmp_path, PAI_PORT=str(port)))
    engine = ScriptedEngine(tmp_path / "models")
    engine.says = ["Once ", UNTIL_STOPPED]
    served_app = create_app(settings, engine=engine)
    served_app.state.engine = engine
    server = uvicorn.Server(uvicorn.Config(served_app, host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    wait_for(lambda: server.started, "the server")
    token = settings.token_file.read_text(encoding="ascii")
    app.state.engine = engine
    yield port, {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    server.should_exit = True
    thread.join(HANG_TIMEOUT)


def ask(port: int, headers: dict[str, str], method: str, path: str, body: object = None) -> http.client.HTTPResponse:
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=HANG_TIMEOUT)
    connection.request(method, path, json.dumps(body) if body is not None else None, headers)
    return connection.getresponse()


def begin_a_story(port: int, headers: dict[str, str]) -> tuple[http.client.HTTPResponse, str]:
    assert ask(port, headers, "POST", "/v1/assistant", {"file": "toy.gguf"}).status == 202
    wait_for(lambda: json.load(ask(port, headers, "GET", "/v1/assistant"))["state"] == "ready", "the model")
    stream = ask(port, headers, "POST", "/v1/messages", {"conversation_id": None, "content": "A story"})
    assert stream.status == 200
    lines = [stream.readline() for _ in range(6)]
    assert lines[3] == b"event: piece\n", "the first word is there while the answer goes on"
    return stream, json.loads(lines[1].removeprefix(b"data: "))["conversation"]["id"]


def test_the_words_come_at_once_and_stop_ends_them(served: tuple[int, dict[str, str]]) -> None:
    port, headers = served
    stream, conversation = begin_a_story(port, headers)
    second = ask(port, headers, "POST", "/v1/messages", {"conversation_id": None, "content": "Another"})
    assert second.status == 409
    assert ask(port, headers, "DELETE", "/v1/assistant").status == 409, "the model stays while it answers"
    assert ask(port, headers, "POST", "/v1/messages/stop").status == 200
    rest = stream.read()
    assert b'"state":"stopped"' in rest and b"event: end" in rest
    messages = json.load(ask(port, headers, "GET", f"/v1/conversations/{conversation}"))["messages"]
    assert [(one["content"], one["state"]) for one in messages] == [("A story", "complete"), ("Once ", "stopped")]


def test_a_page_that_goes_away_ends_the_answer(served: tuple[int, dict[str, str]], app: Any) -> None:
    port, headers = served
    stream, conversation = begin_a_story(port, headers)
    began = time.monotonic()
    stream.close()
    wait_for(app.state.engine.writings[-1].stopped.is_set, "the end of the answer")
    assert time.monotonic() - began < 10
    wait_for(
        lambda: len(json.load(ask(port, headers, "GET", f"/v1/conversations/{conversation}"))["messages"]) == 2,
        "what was written",
    )
