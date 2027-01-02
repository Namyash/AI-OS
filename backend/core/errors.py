"""Application errors: a stable machine-readable code plus an HTTP status and a fixed, client-safe message.

Messages are class constants on purpose. Nothing a caller passes in (exception text, file paths, secrets)
can reach a response body, so an error response can only ever say what the class says.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from types import MappingProxyType
from typing import ClassVar


def error_body(
    code: str, message: str, reason: str | None = None, detail: str | None = None
) -> dict[str, dict[str, str]]:
    """The one JSON error shape every API response uses. ``reason`` and ``detail`` are there only when set."""
    body = {"code": code, "message": message}
    if reason is not None:
        body["reason"] = reason
    if detail is not None:
        body["detail"] = detail
    return {"error": body}


class AppError(Exception):
    """Base class. Used as-is it is the generic internal error: the client learns nothing but that it failed."""

    status: ClassVar[int] = 500
    code: ClassVar[str] = "internal_error"
    message: ClassVar[str] = "Internal server error"
    headers: ClassVar[Mapping[str, str]] = MappingProxyType({})
    # Most errors say nothing beyond their class. The few that relay a reason from a trusted local component (a helper's
    # closed vocabulary) set these on the instance, and only after bounding and cleaning them.
    reason: str | None = None
    detail: str | None = None


class InvalidHost(AppError):
    status = 400
    code = "invalid_host"
    message = "Invalid Host header"


class Unauthorized(AppError):
    status = 401
    code = "unauthorized"
    message = "Authentication required"
    headers = MappingProxyType({"WWW-Authenticate": "Bearer"})


class ForbiddenOrigin(AppError):
    status = 403
    code = "forbidden_origin"
    message = "Cross-origin requests are not allowed"


class NotFound(AppError):
    status = 404
    code = "not_found"
    message = "Resource not found"


class MethodNotAllowed(AppError):
    status = 405
    code = "method_not_allowed"
    message = "Method not allowed"


class ValidationFailed(AppError):
    status = 422
    code = "validation_error"
    message = "The request is invalid"


class DatabaseUnavailable(AppError):
    status = 503
    code = "database_unavailable"
    message = "The database is unavailable"


class InstallUnavailable(AppError):
    status = 404
    code = "install_unavailable"
    message = "Installation is not available on this system"


class InstallHelperUnavailable(AppError):
    status = 502
    code = "install_helper_unavailable"
    message = "The installer service did not answer"


class InstallWrongPhase(AppError):
    status = 409
    code = "install_wrong_phase"
    message = "That does not apply to the installation as it is now"


class Refused(AppError):
    """A helper said no. ``reason`` is its stable identifier and ``detail`` its one line of explanation."""

    status = 422
    code = "refused"
    message = "The request was refused"

    def __init__(self, reason: str, detail: str) -> None:
        super().__init__()
        self.reason = reason if _SAFE_REASON.fullmatch(reason) else "refused"
        self.detail = _clean_detail(detail)


_SAFE_REASON = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")
_MAX_DETAIL_LENGTH = 300


def _clean_detail(text: str) -> str:
    """One printable line of at most ``_MAX_DETAIL_LENGTH`` characters: what a person can be shown."""
    printable = "".join(char if 0x20 <= ord(char) < 0x7F else " " for char in text)
    return " ".join(printable.split())[:_MAX_DETAIL_LENGTH]


class InstallRefused(Refused):
    code = "install_refused"
    message = "The installer refused this request"


class ModelStoreUnavailable(AppError):
    status = 502
    code = "model_store_unavailable"
    message = "The model store did not answer"


class ModelStoreBusy(AppError):
    status = 409
    code = "model_store_busy"
    message = "The model store is busy with another model"


class ModelRefused(Refused):
    code = "model_refused"
    message = "This cannot be done with this model"


class DownloadUnavailable(AppError):
    status = 502
    code = "download_unavailable"
    message = "The download service did not answer"


class DownloadBusy(AppError):
    status = 409
    code = "download_busy"
    message = "The download service is busy with another model"


class DownloadRefused(Refused):
    code = "download_refused"
    message = "The download service refused this request"


class AssistantNotReady(AppError):
    status = 409
    code = "assistant_not_ready"
    message = "No model is ready to answer"


class AssistantBusy(AppError):
    status = 409
    code = "assistant_busy"
    message = "An answer is being written"


class MessageRefused(Refused):
    code = "message_refused"
    message = "This message cannot be answered"


class ScreenLocked(AppError):
    status = 423
    code = "screen_locked"
    message = "The screen is locked"


class LockRefused(Refused):
    code = "lock_refused"
    message = "That screen lock change was refused"
