"""What the helper tells a client when it says no: a stable ``code``, an optional ``reason`` and one line of text.

Texts are built from rule descriptions, device names and step names, never from a secret or from anything the client
sent, so they are safe to show on the console and to pass through the backend.
"""

from __future__ import annotations

BAD_REQUEST = "bad-request"  # not valid JSON, an unknown operation, a missing or unexpected field
REFUSED = "refused"  # understood, and refused: a safety rule, an invalid name or passphrase, a failed confirmation
WRONG_PHASE = "wrong-phase"  # the operation does not apply to the installation's current phase
UNAVAILABLE = "unavailable"  # applies, but cannot be done now (the recovery key is gone, the reboot was not accepted)
INTERNAL = "internal"  # a bug in the helper; the client is told nothing more

ERROR_CODES = frozenset({BAD_REQUEST, REFUSED, WRONG_PHASE, UNAVAILABLE, INTERNAL})


class HelperError(Exception):
    def __init__(self, code: str, message: str, reason: str | None = None) -> None:
        super().__init__(message)
        if code not in ERROR_CODES:
            raise ValueError(f"unknown helper error code {code!r}")
        self.code = code
        self.message = message
        self.reason = reason
