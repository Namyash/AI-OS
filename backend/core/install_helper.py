"""The backend's side of the install helper's socket (docs/architecture/INSTALL_WIZARD_DESIGN.md).

One request per connection: a JSON line out, a JSON line back. The backend runs without privileges; the helper is the
root service that actually installs. Nothing here logs a request, because a request can carry the passphrase, and no
error text repeats one. The socket file only exists on a live session, so its absence is a normal answer
(``HelperAbsent``: "this system cannot be installed from here"), not a fault.

This module speaks the helper's protocol from its documentation, not by importing it: the backend and the installer
share no code. ``tests/security/test_install_wizard.py`` runs the real helper's dispatcher behind the backend's routes,
so the two cannot drift apart unnoticed.
"""

from __future__ import annotations

import json
import socket
from pathlib import Path
from time import monotonic
from typing import Any, Protocol

DEFAULT_TIMEOUT_SECONDS = 15.0  # for a whole exchange: connecting, sending and the complete answer
# What the helper can answer is a few kilobytes (a disk list, a progress list); anything near this is not the helper.
MAX_ANSWER_BYTES = 256 * 1024


class HelperAbsent(Exception):
    """There is no helper socket: this is not a live session (or not a platform that has one)."""


class HelperUnreachable(Exception):
    """The socket exists but the helper did not answer properly: refused, timed out, closed early, or spoke nonsense."""


class HelperRefusal(Exception):
    """The helper answered, and the answer was no. ``code`` and ``reason`` come from its closed vocabulary."""

    def __init__(self, code: str, message: str, reason: str | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.reason = reason


class InstallHelper(Protocol):
    def call(self, op: str, **fields: object) -> dict[str, Any]:
        """The helper's ``result`` for ``op``. Raises ``HelperAbsent``, ``HelperUnreachable`` or ``HelperRefusal``."""
        ...


class SocketInstallHelper:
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
