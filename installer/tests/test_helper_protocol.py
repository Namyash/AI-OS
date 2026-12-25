"""The wire protocol: a closed set of operations, strict fields, answers that never repeat the request."""

from __future__ import annotations

import io
import json
import threading
from typing import Any

import pytest

from installer.helper import errors
from installer.helper.errors import HelperError
from installer.helper.protocol import MAX_REQUEST_BYTES, OPERATIONS, Dispatcher, parse_request
from installer.tests.fakes import GIB, FakeSystem
from installer.tests.helper_support import START_ARGUMENTS, FakeLauncher, make_job, wait_for_phase
from installer.tests.support import PASSPHRASE, RECOVERY_TEXT


def request(op: str, **fields: Any) -> bytes:
    return json.dumps({"op": op, **fields}).encode()


def answer(dispatcher: Dispatcher, raw: bytes) -> dict[str, Any]:
    reply = dispatcher.handle(raw)
    assert reply.endswith(b"\n") and reply.count(b"\n") == 1, "exactly one line"
    return json.loads(reply)


def bad_request(raw: bytes) -> HelperError:
    with pytest.raises(HelperError) as caught:
        parse_request(raw)
    assert caught.value.code == errors.BAD_REQUEST
    return caught.value


# ------------------------------------------------------------------------------------------------ parsing
def test_every_operation_parses_with_exactly_its_fields() -> None:
    assert set(OPERATIONS) == {"state", "disks", "start", "recovery-key", "acknowledge", "reboot"}
    for op in OPERATIONS:
        fields = START_ARGUMENTS if op == "start" else {}
        assert parse_request(request(op, **fields)) == (op, fields)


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
        b'{"op": "start"}',
        b"\xff\xfe",
        b"[" * 16_000,
        b'{"op": "start", "size_bytes": ' + b"9" * 5_000 + b"}",
    ],
)
def test_malformed_requests_are_refused_without_echoing_them(raw: bytes) -> None:
    error = bad_request(raw)
    assert raw.decode("latin-1") not in error.message or raw == b""


@pytest.mark.parametrize(
    "overrides",
    [
        {"disk": "../sda"},
        {"disk": "sda/../sdb"},
        {"disk": ""},
        {"disk": "x" * 33},
        {"disk": 1},
        {"size_bytes": 0},
        {"size_bytes": -1},
        {"size_bytes": True},
        {"size_bytes": "64"},
        {"size_bytes": 1.5},
        {"confirm_name": 1},
        {"username": None},
        {"hostname": ["pai"]},
        {"passphrase": 12345678901234},
        {"passphrase": "x" * 3000},
        {"passphrase": "half a surrogate pair \ud800"},
        {"username": "\udcff"},
    ],
)
def test_start_fields_are_checked_for_type_and_size_before_anything_looks_at_them(overrides: dict[str, Any]) -> None:
    bad_request(request("start", **{**START_ARGUMENTS, **overrides}))


def test_a_start_with_a_missing_or_extra_field_is_refused() -> None:
    missing = {key: value for key, value in START_ARGUMENTS.items() if key != "hostname"}
    assert "hostname" in bad_request(request("start", **missing)).message
    bad_request(request("start", **START_ARGUMENTS, target="/dev/sda"))
    bad_request(request("start", **START_ARGUMENTS, after="reboot"))


def test_a_request_over_the_size_limit_is_refused() -> None:
    bad_request(b"x" * (MAX_REQUEST_BYTES + 1))


# ------------------------------------------------------------------------------------------------ answers
def test_state_and_disks_answer_with_the_jobs_data() -> None:
    job, _, _ = make_job()
    dispatcher = Dispatcher(job)
    state = answer(dispatcher, request("state"))
    assert state["ok"] is True and state["result"]["phase"] == "idle"
    disks = answer(dispatcher, request("disks"))["result"]["disks"]
    assert {disk["name"]: disk["eligible"] for disk in disks} == {"sda": True, "sdb": False}


def test_a_refusal_carries_its_code_and_reason_but_never_the_passphrase(log_buffer: io.StringIO) -> None:
    job, _, _ = make_job()
    dispatcher = Dispatcher(job)
    reply = answer(dispatcher, request("start", **{**START_ARGUMENTS, "confirm_name": "sdb"}))
    assert reply["ok"] is False
    assert reply["error"]["code"] == errors.REFUSED and reply["error"]["reason"] == "confirmation-mismatch"
    assert PASSPHRASE not in json.dumps(reply) and PASSPHRASE not in log_buffer.getvalue()


def test_the_full_flow_through_the_protocol() -> None:
    system, looked = FakeSystem.live_machine(), threading.Event()
    job, _, _ = make_job(system, FakeLauncher(system, gate=looked))
    dispatcher = Dispatcher(job)
    started = answer(dispatcher, request("start", **START_ARGUMENTS))
    assert started["ok"] is True and started["result"]["phase"] == "running"
    looked.set()  # without this the fake engine may have finished before the answer is made up
    wait_for_phase(job, "succeeded")

    assert answer(dispatcher, request("recovery-key"))["result"] == {"recovery_key": RECOVERY_TEXT}
    assert answer(dispatcher, request("reboot"))["error"]["code"] == errors.WRONG_PHASE
    assert answer(dispatcher, request("acknowledge"))["result"]["recovery_key"] == "acknowledged"
    assert answer(dispatcher, request("reboot")) == {"ok": True, "result": {}}
    assert system.commands("systemctl")


def test_a_wrong_phase_operation_is_reported_as_such() -> None:
    dispatcher = Dispatcher(make_job()[0])
    for op in ("recovery-key", "acknowledge", "reboot"):
        assert answer(dispatcher, request(op))["error"]["code"] == errors.WRONG_PHASE


def test_a_bug_answers_internal_and_says_nothing_else(log_buffer: io.StringIO) -> None:
    job, _, _ = make_job()

    def explode() -> None:
        raise RuntimeError(f"secret detail {PASSPHRASE}")

    job.state = explode  # type: ignore[method-assign]
    reply = answer(Dispatcher(job), request("state"))
    assert reply == {"ok": False, "error": {"code": errors.INTERNAL, "message": "the helper failed"}}
    assert "secret detail" not in json.dumps(reply)


def test_the_request_body_is_never_logged(log_buffer: io.StringIO) -> None:
    job, _, _ = make_job()
    dispatcher = Dispatcher(job)
    answer(dispatcher, request("start", **{**START_ARGUMENTS, "size_bytes": 1 * GIB}))
    answer(dispatcher, request("start", **{**START_ARGUMENTS, "passphrase": "x" * 3000}))
    log = log_buffer.getvalue()
    assert PASSPHRASE not in log and "owner" not in log
    assert "operation start refused" in log


def test_every_operation_is_logged_but_the_question_the_page_asks_every_second(log_buffer: io.StringIO) -> None:
    dispatcher = Dispatcher(make_job()[0])
    for _ in range(100):
        assert answer(dispatcher, request("state"))["ok"] is True
    answer(dispatcher, request("disks"))
    assert [line for line in log_buffer.getvalue().splitlines() if "operation" in line] == [
        "INFO installer: operation disks done"
    ]
