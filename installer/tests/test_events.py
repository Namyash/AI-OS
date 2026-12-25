"""Progress events: one JSON line each, redacted and bounded, and what happens when nobody reads them any more."""

from __future__ import annotations

import io
import json

import pytest

from installer.errors import ProgressLost
from installer.events import EventSink
from installer.log import REDACTED, register_secret

SECRET = "event-secret-canary-0123"  # noqa: S105 - a test value


class ReaderGone(io.StringIO):
    """A pipe whose reader left: every write fails from the ``alive``-th on."""

    def __init__(self, alive: int = 0, error: Exception | None = None) -> None:
        super().__init__()
        self.alive, self.error, self.attempts = alive, error or BrokenPipeError(32, "Broken pipe"), 0

    def write(self, text: str) -> int:
        self.attempts += 1
        if self.attempts > self.alive:
            raise self.error
        return super().write(text)


def test_every_event_is_one_compact_json_line_in_the_documented_shape() -> None:
    out = io.StringIO()
    sink = EventSink(out)
    sink.plan(["one", "two"])
    sink.step("one", "start")
    sink.step("one", "done", "it worked")
    sink.result(True)
    assert out.getvalue().splitlines() == [
        '{"event":"plan","steps":["one","two"]}',
        '{"event":"step","name":"one","state":"start","detail":""}',
        '{"event":"step","name":"one","state":"done","detail":"it worked"}',
        '{"event":"result","ok":true,"error":""}',
    ]


def test_a_secret_is_masked_wherever_it_stands_and_long_text_is_cut() -> None:
    register_secret(SECRET)
    out = io.StringIO()
    sink = EventSink(out)
    sink.plan([f"step {SECRET}"])
    sink.step("one", "failed", f"bad {SECRET} " + "x" * 5000)
    sink.result(False, f"broke on {SECRET}")
    assert SECRET not in out.getvalue() and REDACTED in out.getvalue()
    assert len(json.loads(out.getvalue().splitlines()[1])["detail"]) == 2000


@pytest.mark.parametrize("send", [lambda s: s.plan(["one"]), lambda s: s.step("one", "start")], ids=["plan", "step"])
@pytest.mark.parametrize(
    "error",
    [BrokenPipeError(32, "Broken pipe"), OSError(5, "I/O error"), ValueError("I/O operation on closed file")],
    ids=["broken-pipe", "io-error", "closed"],
)
def test_losing_the_reader_is_reported_once_as_a_failure_of_the_run(send, error: Exception) -> None:
    stream = ReaderGone(error=error)
    sink = EventSink(stream)
    with pytest.raises(ProgressLost, match="nobody reads"):
        send(sink)
    sink.step("rollback", "start")  # what the roll-back says afterwards goes nowhere, and stops nothing
    sink.step("rollback", "done", "everything released")
    sink.result(False, "x")
    assert stream.attempts == 1, "a stream that failed once is left alone"


def test_the_result_never_raises_because_the_run_is_already_decided() -> None:
    EventSink(ReaderGone()).result(True)
