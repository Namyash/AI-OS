"""The backend's side of a helper's socket. The helpers are small services that do what the backend may not: install the
system (docs/architecture/INSTALL_WIZARD_DESIGN.md), or keep the models (docs/architecture/LOCAL_AI_DESIGN.md).

One request per connection: a JSON line out, a JSON line back. Nothing here logs a request, because a request can carry
the passphrase, and no error text repeats one. A socket file that is not there means that this system has no such helper
(``HelperAbsent``; the installer's exists on a live session only), which is a normal answer and not a fault.

This module speaks the protocol from its documentation, not by importing ``helper_service``: the backend shares no code
with what has other rights than it. ``tests/security`` runs the real helpers behind the backend's routes, so the two
sides cannot drift apart unnoticed.
"""

from __future__ import annotations

import json
import socket
from pathlib import Path
from time import monotonic
from typing import Any, Protocol

# For a whole exchange: connecting, sending and the complete answer. It is there to end a wait that would last for ever,
# and has to be far above what a slow computer needs: the first question also starts the helper, a disc has to spin up
# before it can be read, and a helper answers one question after the other. (systemd gives a start 90 s as well.)
DEFAULT_TIMEOUT_SECONDS = 90.0
# What a helper can answer is a few kilobytes (lists of disks or models); anything near this is not a helper.
MAX_ANSWER_BYTES = 256 * 1024


class HelperAbsent(Exception):
    """There is no socket: this system does not have the helper (or this platform has none at all)."""


class HelperUnreachable(Exception):
    """The socket exists but the helper did not answer properly: refused, timed out, closed early, or spoke nonsense."""


class HelperRefusal(Exception):
    """The helper answered, and the answer was no. ``code`` and ``reason`` come from its closed vocabulary."""

    def __init__(self, code: str, message: str, reason: str | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.reason = reason


class Helper(Protocol):
    def call(self, op: str, **fields: object) -> dict[str, Any]:
        """The helper's ``result`` for ``op``. Raises ``HelperAbsent``, ``HelperUnreachable`` or ``HelperRefusal``."""
        ...


class SocketHelper:
    def __init__(self, path: Path, timeout: float = DEFAULT_TIMEOUT_SECONDS) -> None:
        self._path = path
        self._timeout = timeout

    def call(self, op: str, **fields: object) -> dict[str, Any]:
        request = json.dumps({"op": op, **fields}, separators=(",", ":")).encode("utf-8") + b"\n"
        return _interpret(self._exchange(request))

    def _exchange(self, request: bytes) -> bytes:
        if not hasattr(socket, "AF_UNIX"):  # a platform without Unix sockets has no helper
            raise HelperAbsent
        deadline = monotonic() + self._timeout
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
                connection.settimeout(self._timeout)
                connection.connect(str(self._path))
                connection.sendall(request)
                return _read_line(connection, deadline)
        except FileNotFoundError:
            raise HelperAbsent from None
        except OSError:  # refused, permission denied, deadline, reset: the helper is there but did not answer
            raise HelperUnreachable from None


def _read_line(connection: socket.socket, deadline: float) -> bytes:
    buffer = bytearray()
    while len(buffer) <= MAX_ANSWER_BYTES:
        remaining = deadline - monotonic()
        if remaining <= 0:  # an answer that keeps coming in pieces does not get a new deadline with each one
            raise TimeoutError
        connection.settimeout(remaining)
        chunk = connection.recv(65536)
        if not chunk:
            break
        buffer += chunk
        if b"\n" in chunk:
            break
    line, _, _ = bytes(buffer).partition(b"\n")
    return line


def _interpret(raw: bytes) -> dict[str, Any]:
    try:
        answer = json.loads(raw.decode("utf-8"))
    except (ValueError, RecursionError):  # not UTF-8, not JSON, or nested without end
        raise HelperUnreachable from None
    if not isinstance(answer, dict) or not isinstance(answer.get("ok"), bool):
        raise HelperUnreachable
    if answer["ok"]:
        result = answer.get("result")
        if not isinstance(result, dict):
            raise HelperUnreachable
        return result
    error = answer.get("error")
    if not isinstance(error, dict) or not isinstance(error.get("code"), str):
        raise HelperUnreachable
    message, reason = error.get("message"), error.get("reason")
    raise HelperRefusal(
        error["code"], message if isinstance(message, str) else "", reason if isinstance(reason, str) else None
    )
