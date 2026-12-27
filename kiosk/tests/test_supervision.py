"""The launcher's own decisions, in this process and on clocks the tests hold: when a session is renewed, when a page
counts as broken, and that the clean-up finishes whatever goes wrong in it."""

from __future__ import annotations

import json
import signal
from collections.abc import Callable, Mapping
from pathlib import Path
from types import SimpleNamespace
from typing import Any, NoReturn

import pytest

from kiosk import launcher
from kiosk.cdp import CdpError, CdpTimeout
from kiosk.errors import EXIT_FAILURE, EXIT_OK, KioskError
from kiosk.handoff import Endpoint, Session
from kiosk.launcher import PageDriver, StopRequested
from kiosk.readiness import PageProbe

ORIGIN = "http://127.0.0.1:8765"
HEALTHY = PageProbe(ORIGIN, True, True, "Backend connected")
NO_SHELL = PageProbe(ORIGIN, True, False, None)
HOUR = 3600.0


class Clock:
    """Both clocks. ``sleep`` moves them together; a test can move one alone, as a correction or a suspend does."""

    def __init__(self) -> None:
        self.wall, self.running = 1_000_000.0, 50.0

    def time(self) -> float:
        return self.wall

    def monotonic(self) -> float:
        return self.running

    def sleep(self, seconds: float) -> None:
        self.wall += seconds
        self.running += seconds


class EndOfTest(BaseException):
    """Ends ``supervise``, which never returns."""


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    clock = Clock()
    monkeypatch.setattr(launcher, "time", clock)
    monkeypatch.setattr(launcher.handoff, "time", clock)
    return clock


class Desk:
    """A ``PageDriver`` with everything around it replaced: what each look finds comes from ``see``."""

    def __init__(self, clock: Clock, see: Callable[[float], PageProbe | Exception], *, until: float) -> None:
        self.clock, self.published, self.minted, self.cookies = clock, [], [], []  # type: ignore[var-annotated]
        self.started = clock.running
        self.renewal_error: KioskError | None = None
        settings: Any = SimpleNamespace(
            status_interval=5.0, render_timeout=120.0, browser_timeout=60.0, request_timeout=1.0,
            endpoint_file=Path("/e"), token_file=Path("/t"),
        )  # fmt: skip
        self.cdp: Any = SimpleNamespace(closed=False)
        browser: Any = SimpleNamespace(poll=lambda: None)
        ready: Any = SimpleNamespace(publish=self.published.append)
        self.driver = PageDriver(settings, Endpoint(ORIGIN), browser, self.cdp, ready)

        def look() -> PageProbe:
            if clock.running - self.started > until:
                raise EndOfTest
            found = see(clock.running - self.started)
            if isinstance(found, Exception):
                raise found
            return found

        self.driver._look = look  # type: ignore[method-assign]
        self.driver.install_cookie = self.cookies.append  # type: ignore[method-assign]

    def new_session(self, expires_in: float) -> Session:
        return Session(f"session-number-{len(self.minted)}", expires_in, self.clock.wall, self.clock.running)

    def supervise(self, monkeypatch: pytest.MonkeyPatch, expires_in: float = 12 * HOUR) -> None:
        def mint(*_args: object, **_kwargs: object) -> Session:
            if self.renewal_error is not None:
                raise self.renewal_error
            self.minted.append(self.clock.running - self.started)
            return self.new_session(expires_in)

        monkeypatch.setattr(launcher.handoff, "wait_for_handoff", lambda *_args: (Endpoint(ORIGIN), "token-value-0123"))
        monkeypatch.setattr(launcher.handoff, "mint_session", mint)
        self.driver.supervise(self.new_session(expires_in))


# ------------------------------------------------------------------------------------------------ renewing the session
def test_a_session_is_renewed_after_four_fifths_of_its_life(clock: Clock, monkeypatch: pytest.MonkeyPatch) -> None:
    desk = Desk(clock, lambda _t: HEALTHY, until=9 * HOUR)
    with pytest.raises(EndOfTest):
        desk.supervise(monkeypatch)
    assert desk.minted == [], "nine of twelve hours: not yet"

    desk = Desk(clock, lambda _t: HEALTHY, until=20 * HOUR)
    with pytest.raises(EndOfTest):
        desk.supervise(monkeypatch)
    assert [round(at / HOUR, 1) for at in desk.minted] == [9.6, 19.2] and len(desk.cookies) == 2


def test_a_clock_that_is_set_back_does_not_delay_the_renewal(clock: Clock, monkeypatch: pytest.MonkeyPatch) -> None:
    """A machine that keeps local time in its hardware clock starts hours ahead and is corrected later. The backend
    counts running time, so waiting for the wall clock would leave the page without a session for hours."""

    def see(elapsed: float) -> PageProbe:
        if elapsed < 60 and clock.wall > 1_000_000:
            clock.wall -= 5.5 * HOUR
        return HEALTHY

    desk = Desk(clock, see, until=10 * HOUR)
    with pytest.raises(EndOfTest):
        desk.supervise(monkeypatch)
    assert [round(at / HOUR, 1) for at in desk.minted] == [9.6]


def test_a_machine_that_was_suspended_past_the_cookies_end_gets_a_new_one_at_once(
    clock: Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    nights = [13 * HOUR]

    def see(elapsed: float) -> PageProbe:
        if elapsed >= 60 and nights:
            clock.wall += nights.pop()  # the lid was closed over night
        return HEALTHY

    desk = Desk(clock, see, until=120)
    with pytest.raises(EndOfTest):
        desk.supervise(monkeypatch)
    assert len(desk.minted) == 1 and 60 <= desk.minted[0] < 70


def test_the_old_session_is_kept_while_renewing_fails_and_the_run_ends_when_it_is_over(
    clock: Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    warnings: list[str] = []
    monkeypatch.setattr(launcher.logger, "warning", lambda message, *_values: warnings.append(message))
    desk = Desk(clock, lambda _t: HEALTHY, until=24 * HOUR)
    desk.renewal_error = KioskError("cannot reach the backend")
    with pytest.raises(KioskError, match="expired and could not be renewed: cannot reach"):
        desk.supervise(monkeypatch)
    assert 12 * HOUR <= clock.running - desk.started < 12 * HOUR + 10
    assert sum("renewal failed, will retry" in text for text in warnings) > 1000, "every 5 s for 2.4 hours"


# ------------------------------------------------------------------------------------------------ a page that broke
@pytest.mark.parametrize(
    ("finding", "why"),
    [
        (NO_SHELL, "the app shell is not in the page"),
        (CdpTimeout("Runtime.evaluate: no reply"), "cannot look at the page"),
        (KioskError("the page probe did not return text"), "cannot read the page"),
    ],
    ids=["blank", "frozen", "nonsense"],
)
def test_a_page_without_its_shell_is_given_the_render_timeout_and_not_more(
    clock: Clock, monkeypatch: pytest.MonkeyPatch, finding: PageProbe | Exception, why: str
) -> None:
    desk = Desk(clock, lambda elapsed: HEALTHY if elapsed < 300 else finding, until=1000)
    with pytest.raises(KioskError, match=f"gone for 120 s: {why}"):
        desk.supervise(monkeypatch)
    assert 300 + 110 <= clock.running - desk.started <= 300 + 130


def test_a_page_that_comes_back_in_time_starts_from_zero(clock: Clock, monkeypatch: pytest.MonkeyPatch) -> None:
    """A machine under load may miss many looks in a row; only an unbroken run of them counts."""
    desk = Desk(clock, lambda elapsed: NO_SHELL if elapsed % 110 > 10 else HEALTHY, until=2000)
    with pytest.raises(EndOfTest):
        desk.supervise(monkeypatch)
    assert HEALTHY in desk.published and NO_SHELL in desk.published


def test_a_closed_pipe_is_the_end_at_once(clock: Clock, monkeypatch: pytest.MonkeyPatch) -> None:
    desk = Desk(clock, lambda _t: CdpError("the browser closed the DevTools pipe"), until=1000)
    desk.cdp.closed = True
    with pytest.raises(KioskError, match="lost the DevTools pipe"):
        desk.supervise(monkeypatch)
    assert clock.running - desk.started < 10


# ------------------------------------------------------------------------------------------------ the clean-up
class Stage:
    """``run`` with a browser that starts and a page that fails, recording the clean-up in order."""

    def __init__(
        self,
        monkeypatch: pytest.MonkeyPatch,
        *,
        retire_fails: bool = False,
        pipe_closed: bool = False,
        exit_status: Callable[[], int | None] = lambda: None,
    ) -> None:
        self.happened: list[str] = []

        class Ready:
            def __init__(ready, _path: Path) -> None: ...

            def retire(ready) -> None:
                self.happened.append("readiness file")
                if retire_fails:
                    raise OSError(28, "No space left on device")

        def fail(*_args: object) -> NoReturn:
            raise KioskError("the page failed")

        browser = SimpleNamespace(
            pid=1, reply_fd=-1, command_fd=-1, poll=exit_status, stop=lambda _grace: self.happened.append("browser")
        )
        pipe = SimpleNamespace(closed=pipe_closed, close=lambda: self.happened.append("pipe"))
        session = Session("session-0123456789", HOUR, 0.0, 0.0)
        monkeypatch.setattr(launcher, "resolve_executable", lambda _name: "/usr/bin/browser")
        monkeypatch.setattr(launcher, "build_command", lambda *_args: ["browser"])
        monkeypatch.setattr(launcher, "build_environment", lambda *_args: {})
        monkeypatch.setattr(launcher, "prepare_profile", lambda _path: None)
        monkeypatch.setattr(launcher, "ReadyFile", Ready)
        monkeypatch.setattr(launcher, "spawn", lambda *_args: browser)
        monkeypatch.setattr(launcher, "CdpClient", lambda *_args: pipe)
        monkeypatch.setattr(launcher.handoff, "wait_for_handoff", lambda *_args: (Endpoint(ORIGIN), "token-value-0123"))
        monkeypatch.setattr(launcher.handoff, "mint_session", lambda *_args, **_kwargs: session)
        monkeypatch.setattr(PageDriver, "attach_page", fail)

    def run(self) -> None:
        settings: Any = SimpleNamespace(
            chromium="browser", ready_file=Path("/r"), endpoint_file=Path("/e"), token_file=Path("/t"),
            handoff_timeout=1.0, request_timeout=1.0, profile_dir=Path("/p"),
        )  # fmt: skip
        launcher.run(settings, {}, lambda: self.happened.append("stop requests held"))


def test_stop_requests_are_held_before_anything_is_cleaned_up(monkeypatch: pytest.MonkeyPatch) -> None:
    stage = Stage(monkeypatch)
    with pytest.raises(KioskError, match="the page failed"):
        stage.run()
    assert stage.happened == ["stop requests held", "readiness file", "browser", "pipe"]


def test_a_browser_that_dies_is_reported_with_its_status_even_when_its_pipe_is_missed_first(
    clock: Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    died = clock.running + 0.5
    stage = Stage(monkeypatch, pipe_closed=True, exit_status=lambda: 7 if clock.running >= died else None)
    with pytest.raises(KioskError, match=r"exited unexpectedly \(status 7\)"):
        stage.run()
    assert stage.happened == ["stop requests held", "readiness file", "browser", "pipe"]


def test_a_browser_that_goes_on_without_its_pipe_is_not_waited_for_long(
    clock: Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    began = clock.running
    with pytest.raises(KioskError, match="the page failed"):
        Stage(monkeypatch, pipe_closed=True).run()
    assert clock.running - began <= 3


def test_a_readiness_file_that_cannot_be_written_does_not_leave_the_browser_running(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stage = Stage(monkeypatch, retire_fails=True)
    with pytest.raises(OSError, match="No space left"):
        stage.run()
    assert stage.happened[-2:] == ["browser", "pipe"]


@pytest.mark.parametrize("number", [signal.SIGTERM, signal.SIGINT])
def test_the_first_stop_request_is_raised_and_the_ones_after_it_are_ignored(
    monkeypatch: pytest.MonkeyPatch, number: signal.Signals
) -> None:
    seen: list[object] = []

    def run(_settings: object, _environ: Mapping[str, str], _hold: Callable[[], None]) -> NoReturn:
        try:
            signal.raise_signal(number)
        except StopRequested:
            seen.extend([signal.getsignal(signal.SIGTERM), signal.getsignal(signal.SIGINT)])
            raise
        raise AssertionError("the signal did nothing")

    before = signal.getsignal(signal.SIGTERM), signal.getsignal(signal.SIGINT)
    monkeypatch.setattr(launcher, "run", run)
    monkeypatch.setattr(launcher, "load_settings", lambda _environ: None)
    assert launcher.main({}) == EXIT_OK
    assert seen == [signal.SIG_IGN, signal.SIG_IGN]
    assert (signal.getsignal(signal.SIGTERM), signal.getsignal(signal.SIGINT)) == before


def test_a_bug_ends_as_a_logged_failure(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    def broken(*_args: object) -> NoReturn:
        raise ZeroDivisionError("oops")

    monkeypatch.setattr(launcher, "run", broken)
    monkeypatch.setattr(launcher, "load_settings", lambda _environ: None)
    assert launcher.main({}) == EXIT_FAILURE
    assert "unexpected failure" in capsys.readouterr().err


# ------------------------------------------------------------------------------------------------ waiting for the page
class Looks:
    """A ``PageDriver`` whose DevTools calls are answered from a list, on the test's own clock."""

    def __init__(self, clock: Clock, *answers: Any) -> None:
        self.clock, self.answers, self.published = clock, list(answers), []  # type: ignore[var-annotated]
        settings: Any = SimpleNamespace(status_interval=5.0, render_timeout=10.0, browser_timeout=60.0)
        self.cdp: Any = SimpleNamespace(closed=False, call=self.call)
        browser: Any = SimpleNamespace(poll=lambda: None)
        ready: Any = SimpleNamespace(publish=self.published.append)
        self.driver = PageDriver(settings, Endpoint(ORIGIN), browser, self.cdp, ready)

    def call(self, _method: str, _params: object = None, **_options: object) -> Any:
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, Exception):
            raise answer
        return answer


def page(*, complete: bool = True, shell: bool = True) -> dict[str, Any]:
    value = json.dumps({"origin": ORIGIN, "complete": complete, "shell": shell, "status": "Backend connected"})
    return {"result": {"value": value}}


def test_a_page_that_is_between_documents_or_still_loading_is_asked_again(clock: Clock) -> None:
    looks = Looks(clock, CdpTimeout("no reply"), page(complete=False), page())
    looks.driver.wait_for_shell()
    assert [probe.shell_rendered for probe in looks.published] == [True]


def test_a_page_that_never_finishes_loading_says_so(clock: Clock) -> None:
    looks = Looks(clock, page(complete=False))
    with pytest.raises(KioskError, match="did not render within 10 s: the document is still loading"):
        looks.driver.wait_for_shell()
    assert looks.published == [None]


def test_a_pipe_that_closes_while_waiting_is_not_waited_for(clock: Clock) -> None:
    looks = Looks(clock, CdpError("the browser closed the DevTools pipe"))
    looks.cdp.closed = True
    with pytest.raises(CdpError, match="closed the DevTools pipe"):
        looks.driver.wait_for_shell()


def test_a_script_error_in_the_page_ends_the_wait(clock: Clock) -> None:
    looks = Looks(clock, {"exceptionDetails": {"text": "Uncaught"}})
    with pytest.raises(KioskError, match="raised an exception in the page"):
        looks.driver.wait_for_shell()


@pytest.mark.parametrize("session", [None, "", 5])
def test_a_page_that_cannot_be_attached_to_is_reported(clock: Clock, session: object) -> None:
    looks = Looks(clock, {"targetInfos": [{"type": "page", "targetId": "P1"}]}, {"sessionId": session})
    with pytest.raises(KioskError, match="returned no DevTools session"):
        looks.driver.attach_page()
