"""The connection to the engine, against a stand-in that speaks as the engine does, and against one that does not."""

from __future__ import annotations

import json
import os
import socket
import threading
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any

import pytest

from model_runtime.adapters import llama_cpp as module
from model_runtime.adapters.llama_cpp import Condition, EngineError, EngineUnavailable, LlamaCpp, Piece, at_socket

HANG_TIMEOUT = 30.0  # seconds to wait for what must come: only a test that hangs takes this long


class StandIn:
    """Answers every request with what the test says, and remembers what it was asked."""

    def __init__(self) -> None:
        self.asked: list[tuple[str, str, Any]] = []
        self.answers: dict[str, Callable[[BaseHTTPRequestHandler], None]] = {}
        stand_in = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                stand_in.asked.append((self.command, self.path, json.loads(body) if body else None))
                stand_in.answers[self.path.partition("?")[0]](self)

            do_GET = do_POST

            def log_message(self, *_arguments: object) -> None: ...

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.server.handle_error = lambda *_arguments: None  # type: ignore[method-assign] # the client went away
        threading.Thread(target=self.server.serve_forever, args=(0.01,), daemon=True).start()

    def connect(self, seconds: float) -> socket.socket:
        return socket.create_connection(self.server.server_address[:2], timeout=min(seconds, HANG_TIMEOUT))


@pytest.fixture
def stand_in() -> Iterator[StandIn]:
    stand_in = StandIn()
    yield stand_in
    stand_in.server.shutdown()
    stand_in.server.server_close()


@pytest.fixture
def engine(stand_in: StandIn) -> LlamaCpp:
    return LlamaCpp(stand_in.connect)


def says(body: object, status: int = 200) -> Callable[[BaseHTTPRequestHandler], None]:
    raw = body if isinstance(body, bytes) else json.dumps(body).encode()

    def answer(handler: BaseHTTPRequestHandler) -> None:
        handler.send_response(status)
        handler.send_header("Content-Length", str(len(raw)))
        handler.end_headers()
        handler.wfile.write(raw)

    return answer


def event(delta: dict[str, Any], reason: str | None = None) -> bytes:
    return (
        b"data: " + json.dumps({"choices": [{"delta": delta, "finish_reason": reason, "index": 0}]}).encode() + b"\n\n"
    )


def streams(*lines: bytes) -> Callable[[BaseHTTPRequestHandler], None]:
    def answer(handler: BaseHTTPRequestHandler) -> None:
        handler.send_response(200)
        handler.send_header("Content-Type", "text/event-stream")
        handler.end_headers()
        for line in lines:
            handler.wfile.write(line)

    return answer


# ---------------------------------------------------------------------------------------------- the models
def test_the_models_and_how_each_is_doing(stand_in: StandIn, engine: LlamaCpp) -> None:
    stand_in.answers["/models"] = says(
        {
            "data": [
                {"id": "a", "status": {"value": "loaded", "args": ["x"]}, "meta": {"n_ctx": 8192, "n_vocab": 7}},
                {"id": "b", "status": {"value": "unloaded", "failed": True, "exit_code": 1}},
                {"id": "c", "status": {"value": "loading"}, "context_length": 512},
            ]
        }
    )
    assert engine.models() == {
        "a": Condition("loaded", context=8192),
        "b": Condition("unloaded", failed=True),
        "c": Condition("loading"),
    }


def test_what_is_asked_of_the_engine(stand_in: StandIn, engine: LlamaCpp) -> None:
    for path in ("/models", "/models/load", "/models/unload"):
        stand_in.answers[path] = says({"success": True, "data": []})
    stand_in.answers["/tokenize"] = says({"tokens": [1, 2, 3]})
    engine.look_again()
    engine.load("a")
    engine.unload("a")
    assert engine.count("a", "Größe") == 3
    assert stand_in.asked == [
        ("GET", "/models?reload=1", None),
        ("POST", "/models/load", {"model": "a"}),
        ("POST", "/models/unload", {"model": "a"}),
        ("POST", "/tokenize", {"model": "a", "content": "Größe"}),
    ]


@pytest.mark.parametrize(
    "body", [b"", b"not json", b"[1]", b"[" * 100_000, b'{"tokens": 5}', b'{"x": "' + b"x" * 9_000_000]
)
def test_an_engine_that_talks_nonsense_is_as_good_as_none(stand_in: StandIn, engine: LlamaCpp, body: bytes) -> None:
    stand_in.answers["/tokenize"] = says(body)
    with pytest.raises(EngineUnavailable):
        engine.count("a", "x")


def test_an_engine_that_says_no_is_there(stand_in: StandIn, engine: LlamaCpp) -> None:
    stand_in.answers["/models/load"] = says({"error": {"message": "File Not Found"}}, 404)
    with pytest.raises(EngineError) as caught:
        engine.load("a")
    assert not isinstance(caught.value, EngineUnavailable)


def test_nobody_there() -> None:
    def refused(_seconds: float) -> socket.socket:
        raise FileNotFoundError("no such socket")

    with pytest.raises(EngineUnavailable):
        LlamaCpp(refused).models()
    with pytest.raises(EngineUnavailable):
        LlamaCpp(refused).answer("a", [], 10)


@pytest.mark.skipif(not hasattr(socket, "AF_UNIX"), reason="Unix sockets: Linux only")
def test_on_the_image_it_is_a_unix_socket(tmp_path: Any) -> None:
    path = tmp_path / "engine.sock"
    with pytest.raises(EngineUnavailable):
        LlamaCpp(at_socket(path)).models()
    listener = socket.socket(socket.AF_UNIX)
    listener.bind(str(path))
    listener.listen()

    def answer() -> None:
        connection, _ = listener.accept()
        connection.recv(4096)
        connection.sendall(b'HTTP/1.1 200 OK\r\nContent-Length: 11\r\n\r\n{"data":[]}')
        connection.close()

    thread = threading.Thread(target=answer)
    thread.start()
    assert LlamaCpp(at_socket(path)).models() == {}
    thread.join(HANG_TIMEOUT)
    listener.close()


# ---------------------------------------------------------------------------------------------- an answer
CHAT = "/v1/chat/completions"


@pytest.fixture(autouse=True)
def plain_rules(stand_in: StandIn) -> None:
    stand_in.answers["/props"] = says({"chat_template": "{{ messages }}"})


@pytest.mark.parametrize(
    ("rules", "said"),
    [
        ("{% if enable_thinking %}", {"enable_thinking": False}),
        ("{% if enable_thinking %}{{ reasoning_effort }}", {"enable_thinking": False}),
        ("{{ reasoning_effort }}", {"reasoning_effort": "low"}),
        ("{{ messages }}", {}),
        (None, {}),
    ],
)
def test_a_model_is_asked_to_think_little_in_the_words_it_knows(
    stand_in: StandIn, engine: LlamaCpp, rules: str | None, said: dict[str, object]
) -> None:
    stand_in.answers["/props"] = says({"chat_template": rules})
    stand_in.answers[CHAT] = streams(event({"content": "Yes"}, "stop"))
    list(engine.answer("a b", [], 10))
    assert [path for _, path, _ in stand_in.asked] == ["/props?model=a%20b", CHAT]
    assert stand_in.asked[1][2]["chat_template_kwargs"] == said


def test_the_pieces_of_an_answer(stand_in: StandIn, engine: LlamaCpp) -> None:
    stand_in.answers[CHAT] = streams(
        event({"role": "assistant", "content": None}),
        event({"reasoning_content": "Hm."}),
        b": a remark\n\n",
        event({"content": "Grüße"}),
        event({"content": ""}),
        event({"content": "\n!"}),
        event({}, "stop"),
        b'data: {"choices": [], "usage": {}}\n\n',
        b"data: [DONE]\n\n",
    )
    messages = [{"role": "user", "content": "Hi"}]
    answer = engine.answer("a", messages, 100)
    assert list(answer) == [Piece("Hm.", thinking=True), Piece("Grüße"), Piece("\n!")] and answer.cut_off is False
    method, path, asked = stand_in.asked[-1]
    assert (method, path) == ("POST", CHAT)
    assert (asked["model"], asked["messages"], asked["stream"], asked["max_tokens"]) == ("a", messages, True, 100)


def test_an_answer_that_ran_out_of_room_says_so(stand_in: StandIn, engine: LlamaCpp) -> None:
    stand_in.answers[CHAT] = streams(event({"content": "As much as"}), event({}, "length"), b"data: [DONE]\n\n")
    answer = engine.answer("a", [], 2)
    assert list(answer) == [Piece("As much as")] and answer.cut_off is True


@pytest.mark.parametrize(
    ("answer", "error"),
    [
        (streams(event({"content": "Half"})), EngineUnavailable),  # its program has ended
        (streams(event({"content": "Half"}), b'data: {"error": {"message": "x"}}\n\n'), EngineError),
        (streams(b"data: {broken\n\n"), EngineUnavailable),
        (streams(b"data: [1]\n\n"), EngineError),
        (says({"error": "x"}, 500), EngineError),
    ],
)
def test_an_answer_that_breaks_off_is_an_error(
    stand_in: StandIn, engine: LlamaCpp, answer: Callable[[BaseHTTPRequestHandler], None], error: type[Exception]
) -> None:
    stand_in.answers[CHAT] = answer
    with pytest.raises(EngineError) as caught:
        list(engine.answer("a", [], 10))
    assert type(caught.value) is error


@pytest.mark.skipif(os.name != "posix", reason="Windows does not wake somebody who waits at a connection that is ended")
@pytest.mark.parametrize("begun", [False, True])
def test_an_answer_can_be_stopped_from_outside_also_before_the_first_word(
    stand_in: StandIn, engine: LlamaCpp, begun: bool
) -> None:
    asked, over = threading.Event(), threading.Event()

    def hangs(handler: BaseHTTPRequestHandler) -> None:
        if begun:
            streams(event({"content": "Once"}))(handler)
        asked.set()
        over.wait(HANG_TIMEOUT)

    stand_in.answers[CHAT] = hangs
    answer = engine.answer("a", [], 10)
    pieces: list[Piece] = []
    reader = threading.Thread(target=lambda: pieces.extend(answer))
    reader.start()
    assert asked.wait(HANG_TIMEOUT)
    answer.stop()
    answer.stop()
    reader.join(HANG_TIMEOUT)
    assert not reader.is_alive() and pieces == [Piece("Once")] * begun
    over.set()


def test_an_answer_that_was_stopped_before_it_began_asks_nothing(stand_in: StandIn, engine: LlamaCpp) -> None:
    answer = engine.answer("a", [], 10)
    answer.stop()
    assert list(answer) == [] and CHAT not in [path for _, path, _ in stand_in.asked]


def test_the_first_word_may_take_long(engine: LlamaCpp) -> None:
    assert module.PATIENCE_SECONDS >= 600
