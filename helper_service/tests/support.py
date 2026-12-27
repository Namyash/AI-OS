"""A small helper to test the shared part with: it says how it is, repeats a word, and has a bug."""

from __future__ import annotations

import json
import logging
from typing import Any

from helper_service import errors
from helper_service.errors import HelperError
from helper_service.protocol import Dispatcher, Operation, text, whole_number

HANG_TIMEOUT = 30.0  # seconds to wait for what must come: only a test that hangs takes this long
LOGGER = logging.getLogger("a-helper")


def _refuse() -> dict[str, Any]:
    raise HelperError(errors.REFUSED, "not today", reason="closed")


def _fall_over() -> dict[str, Any]:
    raise RuntimeError("a detail that is nobody's business")


def a_dispatcher() -> Dispatcher:
    return Dispatcher(
        {
            "state": Operation(lambda: {"phase": "idle"}, quiet=True),
            "repeat": Operation(
                lambda word, times: {"said": word * times}, {"word": text(8), "times": whole_number(least=1)}
            ),
            "refuse": Operation(_refuse),
            "fall-over": Operation(_fall_over),
        },
        LOGGER,
    )


def request(op: str, **fields: Any) -> bytes:
    return json.dumps({"op": op, **fields}).encode()


def answer(dispatcher: Dispatcher, raw: bytes) -> dict[str, Any]:
    reply = dispatcher.handle(raw)
    assert reply.endswith(b"\n") and reply.count(b"\n") == 1, "exactly one line"
    return json.loads(reply)
