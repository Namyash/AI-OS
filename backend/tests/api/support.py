"""Helpers shared by the API tests (kept out of conftest.py, which pytest owns)."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient

PORT = 18765
ORIGIN = f"http://127.0.0.1:{PORT}"


class FakeHelper:
    """A helper that answers from a table, records every call, and can be told to fail like the real one."""

    def __init__(self, answers: Mapping[str, Any]) -> None:
        self.calls: list[tuple[str, dict[str, object]]] = []
        self.answers = dict(answers)
        self.during: Callable[[str, dict[str, object]], None] | None = None

    def call(self, op: str, **fields: object) -> dict[str, Any]:
        self.calls.append((op, fields))
        if self.during is not None:
            self.during(op, fields)
        answer = self.answers[op]
        if isinstance(answer, Exception):
            raise answer
        return answer  # type: ignore[no-any-return]


def client_for(app: FastAPI, port: int = PORT) -> TestClient:
    """A client whose Host header is a legitimate one for ``port``. Server-side failures become 500 responses."""
    return TestClient(app, base_url=f"http://127.0.0.1:{port}", raise_server_exceptions=False)
