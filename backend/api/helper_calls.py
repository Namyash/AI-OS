"""Asks a helper, and says in the words of the API what came of it.

The backend is unprivileged and a helper has rights that it has not: a route forwards one closed operation and checks
the shape of the answer before passing it on. A helper is a trusted local service, but a reply that does not match is a
fault, not data to forward.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from fastapi import Response
from pydantic import BaseModel, ValidationError

from backend.core.errors import AppError, ValidationFailed
from backend.core.helper import Helper, HelperAbsent, HelperRefusal, HelperUnreachable

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Words:
    """Which errors of the API stand for what a helper can say."""

    absent: type[AppError]  # this system does not have it
    silent: type[AppError]  # it did not answer, or not as agreed
    wrong_phase: type[AppError]
    refused: Callable[[str, str], AppError]  # made from its reason and its line of explanation


class HelperCalls:
    """``name``: what to call the helper in the log."""

    def __init__(self, helper: Helper, name: str, words: Words) -> None:
        self._helper, self._name, self._words = helper, name, words

    def ask[Reply: BaseModel](self, op: str, shape: type[Reply], **fields: object) -> Reply:
        """The answer to one operation, or the ``AppError`` that says why there is none."""
        result = self._call(op, fields)
        try:
            return shape.model_validate(result)
        except ValidationError:
            self._log_error("answered with an unexpected shape", op)
            raise self._words.silent from None

    def _call(self, op: str, fields: dict[str, object]) -> dict[str, Any]:
        try:
            return self._helper.call(op, **fields)
        except HelperAbsent:
            raise self._words.absent from None
        except HelperUnreachable:
            self._log_error("did not answer properly", op)
            raise self._words.silent from None
        except HelperRefusal as refusal:
            raise self._application_error(op, refusal) from None

    def _application_error(self, op: str, refusal: HelperRefusal) -> AppError:
        if refusal.code == "refused":
            return self._words.refused(refusal.reason or "refused", refusal.message)
        if refusal.code == "unavailable":
            return self._words.refused("unavailable", refusal.message)
        if refusal.code == "wrong-phase":
            return self._words.wrong_phase()
        if refusal.code == "bad-request":
            self._log_error("rejected a request the backend built", op)
            return ValidationFailed()
        self._log_error("failed", op, code=refusal.code)
        return self._words.silent()

    def _log_error(self, what: str, op: str, **more: object) -> None:
        logger.error("the %s %s", self._name, what, extra={"operation": op, **more})


async def no_store(response: Response) -> None:
    """What these routes say is true for a moment only."""
    response.headers["Cache-Control"] = "no-store"
