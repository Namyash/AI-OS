"""The wire protocol of a helper: one JSON line in, one JSON line out, a closed list of operations.

A request is ``{"op": "<name>", ...fields}``; an answer is ``{"ok": true, "result": {...}}`` or
``{"ok": false, "error": {"code", "message", "reason"?}}``. Each operation lists the fields it takes and nothing else
is accepted: unknown operations, missing fields, extra fields and wrongly typed fields are all ``bad-request``.

Request bodies are never logged (one can carry a passphrase); a log line names the operation and the outcome.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from helper_service import errors
from helper_service.errors import HelperError

# Whether the value of a field may be looked at any further.
type Check = Callable[[object], bool]


def whole_number(least: int = 0) -> Check:
    return lambda value: isinstance(value, int) and not isinstance(value, bool) and value >= least


def text(most_bytes: int) -> Check:
    def accepts(value: object) -> bool:
        try:
            return isinstance(value, str) and len(value.encode("utf-8")) <= most_bytes
        except UnicodeEncodeError:  # half of a surrogate pair: JSON can spell it, but it is not text
            return False

    return accepts


@dataclass(frozen=True, slots=True)
class Operation:
    """One thing a client may ask for. ``run`` gets the fields by their names; every one of them is required."""

    run: Callable[..., dict[str, Any]]
    fields: Mapping[str, Check] = field(default_factory=dict)
    quiet: bool = False  # asked every second while something runs: logged, it would bury every line that matters


def parse_request(raw: bytes, operations: Mapping[str, Operation]) -> tuple[str, dict[str, Any]]:
    """The operation and its fields, or ``HelperError(bad-request)``. The message never repeats what was sent."""
    try:
        document = json.loads(raw.decode("utf-8"))
    except (ValueError, RecursionError):  # not UTF-8, not JSON, a number too long to read, or nested too deeply
        raise HelperError(errors.BAD_REQUEST, "the request is not valid JSON") from None
    if not isinstance(document, dict) or not isinstance(document.get("op"), str):
        raise HelperError(errors.BAD_REQUEST, "the request must be a JSON object with an operation")
    op = document["op"]
    if op not in operations:
        raise HelperError(errors.BAD_REQUEST, "unknown operation")
    fields = {key: value for key, value in document.items() if key != "op"}
    expected = operations[op].fields
    if set(fields) != set(expected):
        raise HelperError(errors.BAD_REQUEST, f"the operation {op} takes exactly: {', '.join(expected) or 'no fields'}")
    for name, accepts in expected.items():
        if not accepts(fields[name]):
            raise HelperError(errors.BAD_REQUEST, f"the field {name} is not valid")
    return op, fields


class Dispatcher:
    """Turns one request line into one answer line by running the operation. Never raises."""

    def __init__(self, operations: Mapping[str, Operation], log: logging.Logger) -> None:
        self._operations = dict(operations)
        self.log = log

    def handle(self, raw: bytes) -> bytes:
        op = "?"
        try:
            op, fields = parse_request(raw, self._operations)
            result = self._operations[op].run(**fields)
        except HelperError as refusal:
            self.log.info("operation %s refused: %s", op, refusal.code)
            return _encode({"ok": False, "error": _error_body(refusal)})
        except Exception:  # the boundary: a bug must answer "internal" and say nothing else
            self.log.exception("operation %s failed unexpectedly", op)
            return _encode({"ok": False, "error": {"code": errors.INTERNAL, "message": "the helper failed"}})
        self.log.log(logging.DEBUG if self._operations[op].quiet else logging.INFO, "operation %s done", op)
        return _encode({"ok": True, "result": result})


def _error_body(error: HelperError) -> dict[str, str]:
    body = {"code": error.code, "message": error.message}
    if error.reason is not None:
        body["reason"] = error.reason
    return body


def _encode(document: dict[str, Any]) -> bytes:
    return json.dumps(document, separators=(",", ":")).encode("utf-8") + b"\n"
