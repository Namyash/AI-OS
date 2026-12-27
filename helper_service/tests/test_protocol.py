"""The wire protocol: a closed list of operations, strict fields, answers that never repeat the request."""

from __future__ import annotations

import json
import logging
from typing import Any

import pytest

from helper_service import errors
from helper_service.errors import HelperError
from helper_service.protocol import text, whole_number
from helper_service.tests.support import a_dispatcher, answer, request


@pytest.fixture(autouse=True)
def everything_is_logged(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)


def refusal(raw: bytes) -> dict[str, str]:
    reply = answer(a_dispatcher(), raw)
    assert reply["ok"] is False and reply["error"]["code"] == errors.BAD_REQUEST
    return reply["error"]


def test_an_operation_gets_its_fields_and_answers_with_its_result() -> None:
    assert answer(a_dispatcher(), request("repeat", word="ha", times=3)) == {"ok": True, "result": {"said": "hahaha"}}


@pytest.mark.parametrize(
    "raw",
    [
        b"",
        b"not json",
        b"[]",
        b'"state"',
        b"{}",
        b'{"op": 1}',
        b'{"op": "format-everything"}',
        b'{"op": "state", "extra": 1}',
        b'{"op": "repeat"}',
        b"\xff\xfe",
        b"[" * 16_000,
        b'{"op": "repeat", "word": "a", "times": ' + b"9" * 5_000 + b"}",
    ],
)
def test_malformed_requests_are_refused_without_echoing_them(raw: bytes) -> None:
    assert raw == b"" or raw.decode("latin-1") not in refusal(raw)["message"]


def test_a_missing_field_and_one_too_many_are_refused_and_the_right_ones_are_named() -> None:
    assert "times" in refusal(request("repeat", word="a"))["message"]
    refusal(request("repeat", word="a", times=1, loud=True))


@pytest.mark.parametrize("value", ["1", 0, -1, True, 1.5, None, [1]])
def test_a_number_has_to_be_one_and_not_too_small(value: object) -> None:
    refusal(request("repeat", word="a", times=value))
    assert not whole_number(least=1)(value)


@pytest.mark.parametrize("value", ["123456789", "\u00fc\u00fc\u00fc\u00fc\u00fc", "half a pair \ud800", 5, None, ["a"]])
def test_a_text_has_to_be_one_and_not_too_long(value: object) -> None:
    refusal(request("repeat", word=value, times=1))
    assert not text(8)(value)


def test_a_refusal_carries_its_code_its_reason_and_one_line(caplog: pytest.LogCaptureFixture) -> None:
    reply = answer(a_dispatcher(), request("refuse"))
    assert reply == {"ok": False, "error": {"code": errors.REFUSED, "message": "not today", "reason": "closed"}}
    assert caplog.messages == ["operation refuse refused: refused"]


def test_a_bug_answers_internal_and_says_nothing_else(caplog: pytest.LogCaptureFixture) -> None:
    reply = answer(a_dispatcher(), request("fall-over"))
    assert reply == {"ok": False, "error": {"code": errors.INTERNAL, "message": "the helper failed"}}
    assert "nobody's business" in caplog.text, "but whoever looks after the system can read it"


def test_the_request_body_is_never_logged(caplog: pytest.LogCaptureFixture) -> None:
    for fields in ({"word": "tulip", "times": 1}, {"word": "tulip" * 9, "times": 1}, {"word": "tulip"}):
        answer(a_dispatcher(), request("repeat", **fields))
    assert "operation repeat done" in caplog.messages and "tulip" not in caplog.text


def test_every_operation_is_logged_but_the_question_that_is_asked_every_second(
    caplog: pytest.LogCaptureFixture,
) -> None:
    for _ in range(100):
        assert answer(a_dispatcher(), request("state"))["ok"] is True
    answer(a_dispatcher(), request("repeat", word="a", times=1))
    assert caplog.messages == ["operation repeat done"]


def test_a_helper_cannot_invent_a_code_that_no_client_knows() -> None:
    codes: list[Any] = [errors.BAD_REQUEST, errors.REFUSED, errors.WRONG_PHASE, errors.UNAVAILABLE, errors.INTERNAL]
    assert set(codes) == errors.ERROR_CODES
    assert json.dumps([HelperError(code, "x").code for code in codes])
    with pytest.raises(ValueError, match="maybe"):
        HelperError("maybe", "x")
