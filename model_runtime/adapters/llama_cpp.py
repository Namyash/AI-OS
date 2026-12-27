"""Speaks with the engine on the image: llama.cpp's server, which loads one model at a time and answers over its private
connection (os/llm, docs/architecture/LOCAL_AI_DESIGN.md).

The engine reads files of strangers, so it may be taken over one day. What it says is therefore limited in size,
checked, and never more than text.
"""

from __future__ import annotations

import contextlib
import http.client
import json
import socket
import threading
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import quote

MAX_ANSWER_BYTES = 8 * 1024**2  # of anything but the text of an answer
MAX_LINE_BYTES = 1024**2
QUICK_SECONDS = 10.0
# Before the first word of an answer the engine reads the whole conversation, which can take minutes on a slow computer.
# Nothing depends on this limit: whoever waits can stop it.
PATIENCE_SECONDS = 1800.0


class EngineError(Exception):
    """The engine did not do it. The text is for the log; what a person reads is written where it is known what for."""


class EngineUnavailable(EngineError):
    """Nobody answers, or not as agreed."""


@dataclass(frozen=True, slots=True)
class Condition:
    """How a model is doing in the engine."""

    value: str  # "unloaded", "loading" or "loaded"; whatever else it says one day is none of these
    failed: bool = False  # the last attempt to load it, or its program, ended badly
    context: int | None = None  # tokens it can remember, once it is loaded


@dataclass(frozen=True, slots=True)
class Piece:
    text: str
    thinking: bool = False  # part of what some models write for themselves before they answer


type Connect = Callable[[float], socket.socket]


def at_socket(path: Path) -> Connect:
    def connect(seconds: float) -> socket.socket:
        connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        connection.settimeout(seconds)
        try:
            connection.connect(str(path))
        except BaseException:
            connection.close()
            raise
        return connection

    return connect


class _Connection(http.client.HTTPConnection):
    """HTTP over whatever ``connect`` opens."""

    def __init__(self, connect: Connect, seconds: float) -> None:
        super().__init__("engine", timeout=seconds)
        self._open, self._seconds = connect, seconds

    def connect(self) -> None:
        self.sock = self._open(self._seconds)


class Answering:
    """An answer while it is being written: go through its pieces in one thread, and ``stop`` it from any other."""

    def __init__(self, connect: Connect, request: Mapping[str, Any]) -> None:
        self._connection = _Connection(connect, PATIENCE_SECONDS)
        self._request = json.dumps(request).encode("utf-8")
        self._socket: socket.socket | None = None
        self._stopped = threading.Event()
        self.cut_off = False  # the model had more to say, but no room left to remember it

    def stop(self) -> None:
        self._stopped.set()
        if self._socket is not None:
            with contextlib.suppress(OSError):  # it is over already
                self._socket.shutdown(socket.SHUT_RDWR)

    def __iter__(self) -> Iterator[Piece]:
        try:
            self._connection.connect()
            self._socket = self._connection.sock
            if self._stopped.is_set():
                return
            headers = {"Content-Type": "application/json", "Accept": "text/event-stream"}
            self._connection.request("POST", "/v1/chat/completions", self._request, headers)
            yield from self._pieces(self._connection.getresponse())
        except (OSError, http.client.HTTPException, ValueError) as error:
            if not self._stopped.is_set():
                raise EngineUnavailable(f"the answer broke off: {type(error).__name__}") from error
        finally:
            self._connection.close()

    def _pieces(self, response: http.client.HTTPResponse) -> Iterator[Piece]:
        if response.status != http.HTTPStatus.OK:
            raise EngineError(f"the engine refused to answer with status {response.status}")
        ended = False
        while line := response.readline(MAX_LINE_BYTES):
            if not line.startswith(b"data:"):
                continue
            data = line.removeprefix(b"data:").strip()
            if data == b"[DONE]":
                return
            event = json.loads(data)
            if not isinstance(event, dict) or "error" in event:
                raise EngineError("the engine broke off with an error of its own")
            for choice in event.get("choices") or ():
                delta = choice.get("delta") or {}
                for key, thinking in (("reasoning_content", True), ("content", False)):
                    if isinstance(text := delta.get(key), str) and text:
                        yield Piece(text, thinking)
                if reason := choice.get("finish_reason"):
                    ended, self.cut_off = True, reason == "length"
        if not ended and not self._stopped.is_set():
            raise EngineUnavailable("the answer broke off")


class LlamaCpp:
    def __init__(self, connect: Connect) -> None:
        self._connect = connect

    def models(self) -> dict[str, Condition]:
        """Every model the engine knows, by its name: that of its file without the ending."""
        found = {}
        answer = self._ask("GET", "/models")
        for model in answer.get("data") or ():
            status, meta = model.get("status") or {}, model.get("meta") or {}
            context = meta.get("n_ctx")
            found[str(model.get("id"))] = Condition(
                str(status.get("value")), status.get("failed") is True, context if isinstance(context, int) else None
            )
        return found

    def look_again(self) -> None:
        """Have it look for new files. It forgets with that which models could not be loaded."""
        self._ask("GET", "/models?reload=1")

    def load(self, model: str) -> None:
        """Begin to load it; ``models`` says how it goes."""
        self._ask("POST", "/models/load", {"model": model})

    def unload(self, model: str) -> None:
        self._ask("POST", "/models/unload", {"model": model})

    def count(self, model: str, text: str) -> int:
        """How many tokens a text has for the loaded model."""
        tokens = self._ask("POST", "/tokenize", {"model": model, "content": text}).get("tokens")
        if not isinstance(tokens, list):
            raise EngineUnavailable("the engine did not count")
        return len(tokens)

    def answer(self, model: str, messages: Sequence[Mapping[str, str]], most: int) -> Answering:
        """Begin an answer of at most so many tokens. ``messages``: each has a ``role`` and its ``content``."""
        request = {"model": model, "messages": list(messages), "chat_template_kwargs": self._think_little(model)}
        return Answering(self._connect, {**request, "stream": True, "max_tokens": most})

    def _think_little(self, model: str) -> dict[str, Any]:
        """Some models write down long thoughts before they answer. Without a graphics card that takes minutes, so they
        are asked not to, or at least to be brief. Every model has its own rules for how a conversation is written down;
        there it says which of the two it knows. To say both at once is an error for some."""
        rules = str(self._ask("GET", f"/props?model={quote(model)}").get("chat_template"))
        if "enable_thinking" in rules:
            return {"enable_thinking": False}
        return {"reasoning_effort": "low"} if "reasoning_effort" in rules else {}

    def _ask(self, method: str, path: str, body: Mapping[str, Any] | None = None) -> dict[str, Any]:
        connection = _Connection(self._connect, QUICK_SECONDS)
        try:
            raw = None if body is None else json.dumps(body).encode("utf-8")
            connection.request(method, path, raw, {"Content-Type": "application/json"} if raw else {})
            response = connection.getresponse()
            data = response.read(MAX_ANSWER_BYTES)  # what is cut off here cannot be read below
            if response.status != http.HTTPStatus.OK:
                raise EngineError(f"the engine refused {path.partition('?')[0]} with status {response.status}")
            answer = json.loads(data)
        except (OSError, http.client.HTTPException, ValueError, RecursionError) as error:
            raise EngineUnavailable(f"the engine does not answer: {type(error).__name__}") from error
        finally:
            connection.close()
        if not isinstance(answer, dict):
            raise EngineUnavailable("the engine answers with something else")
        return answer
