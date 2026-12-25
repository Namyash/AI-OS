"""The installation job: what it refuses, what it runs, what it reports, and that no secret is kept or leaked."""

from __future__ import annotations

import io
import json
import threading
from typing import Any

import pytest

from installer import log
from installer.helper import errors
from installer.helper.errors import HelperError
from installer.helper.job import FAILED, IDLE, RUNNING, SUCCEEDED
from installer.log import redact
from installer.tests.fakes import GIB, FakeSystem
from installer.tests.helper_support import (
    PLAN_PATH,
    RECOVERY_KEY_PATH,
    START_ARGUMENTS,
    FakeLauncher,
    make_job,
    plan_event,
    result_event,
    step_event,
    successful_run,
    wait_for,
    wait_for_phase,
)
from installer.tests.support import PASSPHRASE, RECOVERY_TEXT


def refusal(job, **overrides: Any) -> HelperError:
    with pytest.raises(HelperError) as caught:
        job.start(**{**START_ARGUMENTS, **overrides})
    return caught.value


# ------------------------------------------------------------------------------------------------ starting and progress
def test_a_new_job_is_idle_and_tells_the_front_end_the_rules_it_will_be_held_to() -> None:
    job, _, _ = make_job()
    state = job.state()
    assert state["phase"] == IDLE and state["progress"] == [] and state["error"] == ""
    assert state["recovery_key"] == "none"
    assert state["rules"] == {"min_passphrase_length": 12, "max_passphrase_length": 512}
    assert state["defaults"] == {"hostname": "pai"}


def test_start_runs_the_engine_with_a_plan_that_holds_no_secret_and_the_passphrase_on_stdin_only() -> None:
    job, _, launcher = make_job()
    job.start(**START_ARGUMENTS)
    wait_for_phase(job, SUCCEEDED)

    ((argv, stdin, cwd),) = launcher.spawned
    assert argv[-4:] == ["-m", "installer", "--plan", PLAN_PATH] and cwd == "/opt/pai"
    assert stdin == PASSPHRASE.encode() + b"\n"
    assert all(PASSPHRASE not in part for part in argv)
    plan = json.loads(launcher.plan_text_at_spawn)
    assert plan == {
        "version": 1,
        "target": {"path": "/dev/sda"},
        "confirm_wipe": True,
        "hostname": "pai",
        "username": "owner",
        "passphrase_source": "stdin",
        "recovery_key_file": RECOVERY_KEY_PATH,
        "after": "none",
    }
    assert PASSPHRASE not in launcher.plan_text_at_spawn


def test_progress_follows_the_engines_events_and_a_step_the_plan_did_not_list_is_added() -> None:
    gate = threading.Event()
    events = [
        plan_event("one", "two", "three"),
        step_event("one", "start"),
        step_event("one", "done", "first"),
        step_event("two", "start"),
        step_event("two", "failed", "it broke"),
        step_event("rollback", "start"),
        step_event("rollback", "done", "everything released"),
        result_event(False, "step two failed: it broke"),
    ]
    system = FakeSystem.live_machine()
    job, _, _ = make_job(system, FakeLauncher(system, events, exit_status=1, gate=gate, hold_after=4))
    job.start(**START_ARGUMENTS)

    wait_for(
        lambda: job.state()["progress"][1:2] == [{"name": "two", "state": "running", "detail": ""}], "step two running"
    )
    assert job.state()["phase"] == RUNNING
    assert [entry["state"] for entry in job.state()["progress"]] == ["done", "running", "pending"]

    gate.set()
    wait_for_phase(job, FAILED)
    progress = job.state()["progress"]
    assert [(entry["name"], entry["state"]) for entry in progress] == [
        ("one", "done"),
        ("two", "failed"),
        ("three", "pending"),
        ("rollback", "done"),
    ]
    assert progress[1]["detail"] == "it broke"
    assert job.state()["error"] == "step two failed: it broke"


def test_the_job_is_running_while_the_engine_runs_and_refuses_a_second_start() -> None:
    gate = threading.Event()
    system = FakeSystem.live_machine()
    job, _, launcher = make_job(system, FakeLauncher(system, gate=gate, hold_after=1))
    job.start(**START_ARGUMENTS)
    assert job.state()["phase"] == RUNNING
    assert refusal(job).code == errors.WRONG_PHASE
    gate.set()
    wait_for_phase(job, SUCCEEDED)
    assert len(launcher.spawned) == 1


def test_a_succeeded_installation_cannot_be_started_again_but_a_failed_one_can() -> None:
    system = FakeSystem.live_machine()
    job, _, launcher = make_job(
        system, FakeLauncher(system, [plan_event("a"), result_event(False, "no")], exit_status=1)
    )
    job.start(**START_ARGUMENTS)
    wait_for_phase(job, FAILED)

    launcher.events, launcher.exit_status = successful_run("a"), 0
    job.start(**START_ARGUMENTS)
    wait_for_phase(job, SUCCEEDED)
    assert job.state()["error"] == ""
    assert refusal(job).code == errors.WRONG_PHASE


# ------------------------------------------------------------------------------------------------ how a run ends
def test_an_engine_that_ends_without_a_result_is_a_failure_never_a_success() -> None:
    system = FakeSystem.live_machine()
    job, _, _ = make_job(system, FakeLauncher(system, [plan_event("a"), step_event("a", "start")], exit_status=137))
    job.start(**START_ARGUMENTS)
    wait_for_phase(job, FAILED)
    assert "without a result" in job.state()["error"] and "137" in job.state()["error"]


def test_a_successful_result_with_a_failing_exit_status_is_a_failure() -> None:
    system = FakeSystem.live_machine()
    job, _, _ = make_job(system, FakeLauncher(system, successful_run("a"), exit_status=1))
    job.start(**START_ARGUMENTS)
    wait_for_phase(job, FAILED)
    assert "exit status 1" in job.state()["error"]


def test_lines_that_are_not_events_are_ignored() -> None:
    system = FakeSystem.live_machine()
    noisy = ["", "garbage", "[1, 2]", '{"event":', *successful_run("a")]
    job, _, _ = make_job(system, FakeLauncher(system, noisy))
    job.start(**START_ARGUMENTS)
    wait_for_phase(job, SUCCEEDED)
    assert [entry["name"] for entry in job.state()["progress"]] == ["a"]


def test_text_from_the_engine_is_bounded_and_redacted_before_it_is_shown() -> None:
    system = FakeSystem.live_machine()
    events = [
        plan_event("a"),
        step_event("a", "failed", f"x{PASSPHRASE}" + "y" * 5000),
        result_event(False, PASSPHRASE),
    ]
    job, _, _ = make_job(system, FakeLauncher(system, events, exit_status=1))
    job.start(**START_ARGUMENTS)
    wait_for_phase(job, FAILED)
    shown = json.dumps(job.state())
    assert PASSPHRASE not in shown
    assert len(job.state()["progress"][0]["detail"]) <= 2000


def test_a_reader_that_crashes_ends_the_run_as_failed_instead_of_leaving_it_running() -> None:
    class Exploding(FakeLauncher):
        def spawn(self, argv, *, stdin, cwd):
            child = super().spawn(argv, stdin=stdin, cwd=cwd)
            child.lines = lambda: (_ for _ in ()).throw(RuntimeError("boom"))  # type: ignore[method-assign]
            return child

    system = FakeSystem.live_machine()
    launcher = Exploding(system)
    job, _, _ = make_job(system, launcher)
    job.start(**START_ARGUMENTS)
    wait_for_phase(job, FAILED)
    assert "lost track" in job.state()["error"] and "boom" not in job.state()["error"]
    assert [child.terminated for child in launcher.children] == [True], (
        "the engine is stopped before the run is reported as failed, so a retry cannot start a second one"
    )


def test_an_engine_that_cannot_be_started_is_reported_and_leaves_the_job_idle() -> None:
    system = FakeSystem.live_machine()
    job, _, _ = make_job(system, FakeLauncher(system, refuse_to_start=True))
    error = refusal(job)
    assert error.code == errors.UNAVAILABLE
    assert job.state()["phase"] == IDLE


# ------------------------------------------------------------------------------------------------ what it refuses
@pytest.mark.parametrize(
    ("overrides", "reason"),
    [
        ({"confirm_name": "sdb"}, "confirmation-mismatch"),
        ({"confirm_name": ""}, "confirmation-mismatch"),
        ({"size_bytes": 63 * GIB}, "size-changed"),
        ({"disk": "sdb", "confirm_name": "sdb", "size_bytes": 8 * GIB}, "live-medium"),
        ({"disk": "nope", "confirm_name": "nope"}, "not-found"),
        ({"username": "root"}, "invalid-input"),
        ({"username": "Not Valid"}, "invalid-input"),
        ({"hostname": "bad host!"}, "invalid-input"),
        ({"passphrase": "short"}, "invalid-input"),
        ({"passphrase": "a" * 20}, "invalid-input"),
        ({"passphrase": "contrase\u00f1a-segura"}, "invalid-input"),
        ({"username": "staff"}, "invalid-input"),
        ({"username": "daemon"}, "invalid-input"),
    ],
)
def test_start_refuses_what_the_engines_own_rules_refuse_before_anything_is_written(
    overrides: dict[str, Any], reason: str
) -> None:
    job, system, launcher = make_job()
    error = refusal(job, **overrides)
    assert (error.code, error.reason) == (errors.REFUSED, reason)
    assert launcher.spawned == [] and system.secret_files == {}
    assert job.state()["phase"] == IDLE


def test_a_refusal_never_repeats_the_passphrase() -> None:
    job, _, _ = make_job()
    for bad in ("short", "a" * 20, "has\ttab-and-long-enough"):
        assert bad not in refusal(job, passphrase=bad).message


def test_a_disk_in_use_is_refused_with_the_engines_reason() -> None:
    system = FakeSystem.live_machine()
    system.add_mount("8:0", "/mnt/data", "ext4", "/dev/sda")
    job, _, _ = make_job(system)
    assert refusal(job).reason == "mounted"


# ------------------------------------------------------------------------------------------------ secrets
def test_the_passphrase_is_in_no_log_line_no_state_and_is_not_kept(log_buffer: io.StringIO) -> None:
    job, _, _ = make_job()
    job.start(**START_ARGUMENTS)
    wait_for_phase(job, SUCCEEDED)
    refusal(job)  # a second start, refused: logs too
    assert PASSPHRASE not in log_buffer.getvalue()
    assert PASSPHRASE not in json.dumps(job.state())
    # What the job itself holds, not what its collaborators recorded (the fake launcher keeps the stdin it was given).
    held = {name: value for name, value in vars(job).items() if name not in {"_launcher", "_host", "_commander"}}
    assert PASSPHRASE not in repr(held)


# ------------------------------------------------------------------------------------------------ the recovery key
def started_and_succeeded():
    job, system, launcher = make_job()
    job.start(**START_ARGUMENTS)
    wait_for_phase(job, SUCCEEDED)
    return job, system, launcher


def test_the_recovery_key_is_pending_after_success_and_can_be_read_until_it_is_acknowledged() -> None:
    job, system, _ = started_and_succeeded()
    assert job.state()["recovery_key"] == "pending"
    assert job.recovery_key() == RECOVERY_TEXT
    assert job.recovery_key() == RECOVERY_TEXT, "reading it does not use it up: a re-drawn page must not lose it"

    job.acknowledge()
    assert job.state()["recovery_key"] == "acknowledged"
    assert RECOVERY_KEY_PATH not in system.secret_files, "the file is deleted once the user has confirmed"
    assert refusal_of(job.recovery_key).code == errors.WRONG_PHASE


def refusal_of(call) -> HelperError:
    with pytest.raises(HelperError) as caught:
        call()
    return caught.value


def test_there_is_no_recovery_key_before_success_or_after_a_failure() -> None:
    job, _, _ = make_job()
    assert refusal_of(job.recovery_key).code == errors.WRONG_PHASE
    system = FakeSystem.live_machine()
    job, _, _ = make_job(system, FakeLauncher(system, [plan_event("a"), result_event(False, "no")], exit_status=1))
    job.start(**START_ARGUMENTS)
    wait_for_phase(job, FAILED)
    assert refusal_of(job.recovery_key).code == errors.WRONG_PHASE
    assert refusal_of(job.acknowledge).code == errors.WRONG_PHASE


def test_a_missing_or_empty_recovery_key_file_is_reported_not_invented() -> None:
    job, system, _ = started_and_succeeded()
    system.secret_files[RECOVERY_KEY_PATH] = ("\n", 0o600)
    assert refusal_of(job.recovery_key).code == errors.UNAVAILABLE
    del system.secret_files[RECOVERY_KEY_PATH]
    assert refusal_of(job.recovery_key).code == errors.UNAVAILABLE


def test_a_retry_after_a_failure_starts_without_the_key_file_of_the_failed_run_in_the_way() -> None:
    system = FakeSystem.live_machine()
    job, _, launcher = make_job(
        system, FakeLauncher(system, [plan_event("a"), result_event(False, "no")], exit_status=1)
    )
    job.start(**START_ARGUMENTS)
    wait_for_phase(job, FAILED)
    system.secret_files[RECOVERY_KEY_PATH] = ("left over", 0o600)  # a failed run that did not clean up
    launcher.events, launcher.exit_status = successful_run("a"), 0
    job.start(**START_ARGUMENTS)  # the engine refuses to overwrite a key file, so the helper clears it first
    wait_for_phase(job, SUCCEEDED)
    assert job.recovery_key() == RECOVERY_TEXT


# ------------------------------------------------------------------------------------------------ restart
def test_restart_needs_a_succeeded_installation_and_a_confirmed_recovery_key() -> None:
    job, system, _ = make_job()
    assert refusal_of(job.reboot).code == errors.WRONG_PHASE
    job, system, _ = started_and_succeeded()
    assert refusal_of(job.reboot).code == errors.WRONG_PHASE, "the key has not been confirmed"
    assert not system.commands("systemctl")

    job.acknowledge()
    job.reboot()
    (call,) = system.commands("systemctl")
    assert call.argv == ["systemctl", "--no-block", "reboot"]


def test_a_restart_the_system_does_not_accept_is_reported_as_unavailable() -> None:
    job, system, _ = started_and_succeeded()
    job.acknowledge()
    system.fail_on("systemctl", stderr="Access denied")
    assert refusal_of(job.reboot).code == errors.UNAVAILABLE


# ------------------------------------------------------------------------------------------------ odd machines
def test_a_machine_without_a_live_system_is_refused_before_the_engine_starts() -> None:
    system = FakeSystem.live_machine()
    system.mounts = [mount for mount in system.mounts if mount[2] != "squashfs"]
    job, _, launcher = make_job(system)
    error = refusal(job)
    assert (error.code, error.reason) == (errors.REFUSED, "no-live-system") and launcher.spawned == []


def test_an_image_whose_accounts_cannot_be_read_is_reported_as_unavailable() -> None:
    system = FakeSystem.live_machine()
    for tree in system.source_trees.values():
        del tree["/etc/group"]
    job, _, launcher = make_job(system)
    assert refusal(job).code == errors.UNAVAILABLE and launcher.spawned == []


def test_an_engine_that_cannot_be_stopped_still_ends_the_run_as_failed(log_buffer: io.StringIO) -> None:
    class Unstoppable(FakeLauncher):
        def spawn(self, argv, *, stdin, cwd):
            child = super().spawn(argv, stdin=stdin, cwd=cwd)
            child.lines = lambda: (_ for _ in ()).throw(RuntimeError("boom"))  # type: ignore[method-assign]
            child.terminate = lambda: (_ for _ in ()).throw(PermissionError("no"))  # type: ignore[method-assign]
            return child

    system = FakeSystem.live_machine()
    job, _, _ = make_job(system, Unstoppable(system))
    job.start(**START_ARGUMENTS)
    wait_for_phase(job, FAILED)
    assert "could not be stopped" in log_buffer.getvalue()


def test_step_events_that_make_no_sense_change_nothing_and_the_list_stays_bounded() -> None:
    system = FakeSystem.live_machine()
    events = [
        plan_event(*(f"step-{number}" for number in range(100))),
        step_event("", "start"),
        step_event("step-1", "sideways"),
        {"event": "step", "name": 5, "state": "start"},
        step_event("one-too-many", "start"),
        {"event": "weather"},
        result_event(True),
    ]
    job, _, _ = make_job(system, FakeLauncher(system, events))
    job.start(**START_ARGUMENTS)
    wait_for_phase(job, SUCCEEDED)
    progress = job.state()["progress"]
    assert len(progress) == 64 and {entry["state"] for entry in progress} == {"pending"}


def test_only_the_documented_error_codes_exist() -> None:
    with pytest.raises(ValueError, match="unknown helper error code"):
        HelperError("made-up", "x")


def test_the_passphrase_is_masked_while_the_engine_runs_and_forgotten_when_it_has_ended() -> None:
    """The design's promise: "not kept by the helper afterwards". The list of masked secrets counts as keeping it."""
    gate = threading.Event()
    system = FakeSystem.live_machine()
    job, _, _ = make_job(system, FakeLauncher(system, gate=gate, hold_after=1))
    job.start(**START_ARGUMENTS)
    assert redact(f"x {PASSPHRASE}") == "x [REDACTED]"
    gate.set()
    wait_for_phase(job, SUCCEEDED)
    assert PASSPHRASE not in log._secrets


def test_the_passphrase_is_forgotten_when_the_engine_could_not_be_started() -> None:
    system = FakeSystem.live_machine()
    job, _, _ = make_job(system, FakeLauncher(system, refuse_to_start=True))
    refusal(job)
    assert PASSPHRASE not in log._secrets
