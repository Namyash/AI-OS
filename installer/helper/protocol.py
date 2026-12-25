"""The wire protocol: one JSON line in, one JSON line out, a closed set of operations (INSTALL_WIZARD_DESIGN.md).

A request is ``{"op": "<name>", ...fields}``; an answer is ``{"ok": true, "result": {...}}`` or
``{"ok": false, "error": {"code", "message", "reason"?}}``. Each operation lists the fields it takes and nothing else
is accepted: unknown operations, missing fields, extra fields and wrongly typed fields are all ``bad-request``. Nothing
a client sends is ever a command, a path or a fragment of a plan.

Request bodies are never logged (``start`` carries the passphrase); a log line names the operation and the outcome.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from typing import Any

from installer.helper import errors
from installer.helper.disks import DISK_NAME
from installer.helper.errors import HelperError
from installer.helper.job import InstallJob
from installer.log import LOGGER_NAME
from installer.plan import MAX_PASSPHRASE_LENGTH

log = logging.getLogger(f"{LOGGER_NAME}.helper")

MAX_REQUEST_BYTES = 16 * 1024
_MAX_NAME_LENGTH = 64
# The passphrase is checked against the engine's rules; this only stops an absurd value before it is looked at.
_MAX_PASSPHRASE_BYTES = MAX_PASSPHRASE_LENGTH * 4 + 16

OPERATIONS = ("state", "disks", "start", "recovery-key", "acknowledge", "reboot")


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _text(limit: int) -> Callable[[object], bool]:
    def accepts(value: object) -> bool:
        try:
            return isinstance(value, str) and len(value.encode("utf-8")) <= limit
        except UnicodeEncodeError:  # half of a surrogate pair: JSON can spell it, but it is not text
            return False

    return accepts


# Field name -> the check its value must pass, per operation. Every field of an operation is required.
_FIELDS: dict[str, dict[str, Callable[[object], bool]]] = {
    "state": {},
    "disks": {},
    "start": {
        "disk": lambda value: isinstance(value, str) and DISK_NAME.fullmatch(value) is not None,
        "size_bytes": lambda value: _is_int(value) and int(value) > 0,  # type: ignore[call-overload]
        "confirm_name": _text(_MAX_NAME_LENGTH),
        "username": _text(_MAX_NAME_LENGTH),
        "hostname": _text(_MAX_NAME_LENGTH),
        "passphrase": _text(_MAX_PASSPHRASE_BYTES),
    },
    "recovery-key": {},
    "acknowledge": {},
    "reboot": {},
}


def parse_request(raw: bytes) -> tuple[str, dict[str, Any]]:
    """The operation and its fields, or ``HelperError(bad-request)``. The message never repeats what was sent."""
    if len(raw) > MAX_REQUEST_BYTES:
        raise HelperError(errors.BAD_REQUEST, "the request is too large")
    try:
        document = json.loads(raw.decode("utf-8"))
    except (ValueError, RecursionError):  # not UTF-8, not JSON, a number too long to read, or nested too deeply
        raise HelperError(errors.BAD_REQUEST, "the request is not valid JSON") from None
    if not isinstance(document, dict) or not isinstance(document.get("op"), str):
        raise HelperError(errors.BAD_REQUEST, "the request must be a JSON object with an operation")
    op = document["op"]
    if op not in _FIELDS:
        raise HelperError(errors.BAD_REQUEST, "unknown operation")
    fields = {key: value for key, value in document.items() if key != "op"}
    expected = _FIELDS[op]
    if set(fields) != set(expected):
        raise HelperError(errors.BAD_REQUEST, f"the operation {op} takes exactly: {', '.join(expected) or 'no fields'}")
    for name, accepts in expected.items():
        if not accepts(fields[name]):
            raise HelperError(errors.BAD_REQUEST, f"the field {name} is not valid")
    return op, fields


class Dispatcher:
    """Turns one request line into one answer line by calling the job. Never raises."""

    def __init__(self, job: InstallJob) -> None:
        self._job = job
        self._handlers: dict[str, Callable[..., dict[str, Any]]] = {
            "state": lambda: self._job.state(),
            "disks": lambda: {"disks": [disk.to_json() for disk in self._job.disks()]},
            "start": self._start,
            "recovery-key": lambda: {"recovery_key": self._job.recovery_key()},
            "acknowledge": self._acknowledge,
            "reboot": self._reboot,
        }

    def handle(self, raw: bytes) -> bytes:
        op = "?"
        try:
            op, fields = parse_request(raw)
            result = self._handlers[op](**fields)
        except HelperError as refusal:
            log.info("operation %s refused: %s", op, refusal.code)
            return _encode({"ok": False, "error": _error_body(refusal)})
        except Exception:  # the boundary: a bug must answer "internal" and say nothing else
            log.exception("operation %s failed unexpectedly", op)
            return _encode({"ok": False, "error": {"code": errors.INTERNAL, "message": "the helper failed"}})
        # The page asks for the state every second of an installation. Logged, that would bury every line that matters.
        log.log(logging.DEBUG if op == "state" else logging.INFO, "operation %s done", op)
        return _encode({"ok": True, "result": result})

    def _start(self, **fields: Any) -> dict[str, Any]:
        self._job.start(**fields)
        return self._job.state()

    def _acknowledge(self) -> dict[str, Any]:
        self._job.acknowledge()
        return self._job.state()

    def _reboot(self) -> dict[str, Any]:
        self._job.reboot()
        return {}


def _error_body(error: HelperError) -> dict[str, str]:
    body = {"code": error.code, "message": error.message}
    if error.reason is not None:
        body["reason"] = error.reason
    return body


def _encode(document: dict[str, Any]) -> bytes:
    return json.dumps(document, separators=(",", ":")).encode("utf-8") + b"\n"
