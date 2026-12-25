"""The one installation a helper manages: its phase, its progress, and the engine child process that does the work.

The helper never installs anything itself. ``start`` validates the request with the engine's own plan rules and its own
target safety rules, writes a plan (no secret in it) and starts ``python3 -m installer`` as a child with the passphrase
on its standard input. A reader thread turns the child's JSON-lines events into progress. The recovery key is a file
the engine writes; it is handed out through ``recovery_key`` until ``acknowledge`` deletes it. The passphrase is kept
only as long as the engine runs, and only to mask it in what the engine says.

Phases: ``idle`` -> ``running`` -> ``succeeded`` | ``failed``. A failed installation may be started again; a succeeded
one may not, so one boot cannot go on to wipe a second disk after a good install.
"""

from __future__ import annotations

import json
import logging
import posixpath
import sys
import threading
from typing import Any

from installer import timeouts
from installer.accounts import SystemFiles, require_free_name
from installer.context import DEFAULT_WORK_DIR
from installer.errors import CommandError, InstallerError, PlanError, SafetyError
from installer.helper import errors
from installer.helper.disks import DiskInfo, list_disks
from installer.helper.errors import HelperError
from installer.host import Host
from installer.log import LOGGER_NAME, redact, register_secret, unregister_secret
from installer.plan import MAX_PASSPHRASE_LENGTH, MIN_PASSPHRASE_LENGTH, PLAN_VERSION, Plan, TargetSpec, parse_plan
from installer.runner import Commander, Launcher, Runner, Spawned
from installer.steps.copy import discover_live_layers
from installer.target import DEV, resolve_target

log = logging.getLogger(f"{LOGGER_NAME}.helper")

IDLE = "idle"
RUNNING = "running"
SUCCEEDED = "succeeded"
FAILED = "failed"

KEY_NONE = "none"
KEY_PENDING = "pending"
KEY_ACKNOWLEDGED = "acknowledged"

DEFAULT_HOSTNAME = "pai"
# The engine is started from here (the image's code directory) as ``python3 -m installer``.
ENGINE_CODE_DIR = "/opt/pai"
ENGINE_COMMAND = (sys.executable or "python3", "-s", "-m", "installer")
HELPER_DIR_NAME = "helper"
_MAX_PROGRESS_ENTRIES = 64
_MAX_TEXT = 2000


class InstallJob:
    def __init__(
        self,
        host: Host,
        launcher: Launcher,
        runner: Runner,
        *,
        work_dir: str = DEFAULT_WORK_DIR,
        code_dir: str = ENGINE_CODE_DIR,
    ) -> None:
        self._host = host
        self._launcher = launcher
        self._commander = Commander(runner)
        self._code_dir = code_dir
        self._plan_path = posixpath.join(work_dir, HELPER_DIR_NAME, "plan.json")
        self._recovery_key_path = posixpath.join(work_dir, HELPER_DIR_NAME, "recovery-key")
        self._lock = threading.RLock()
        self._phase = IDLE
        self._progress: list[dict[str, str]] = []
        self._error = ""
        self._key_acknowledged = False
        self._reader: threading.Thread | None = None

    # ------------------------------------------------------------------------------------------------- reading
    def state(self) -> dict[str, Any]:
        with self._lock:
            return {
                "phase": self._phase,
                "progress": [dict(entry) for entry in self._progress],
                "error": self._error,
                "recovery_key": self._recovery_key_status(),
                "rules": {
                    "min_passphrase_length": MIN_PASSPHRASE_LENGTH,
                    "max_passphrase_length": MAX_PASSPHRASE_LENGTH,
                },
                "defaults": {"hostname": DEFAULT_HOSTNAME},
            }

    def disks(self) -> list[DiskInfo]:
        return list_disks(self._host)

    def _recovery_key_status(self) -> str:
        if self._phase != SUCCEEDED:
            return KEY_NONE
        return KEY_ACKNOWLEDGED if self._key_acknowledged else KEY_PENDING

    # ------------------------------------------------------------------------------------------------- starting
    def start(
        self, *, disk: str, size_bytes: int, confirm_name: str, username: str, hostname: str, passphrase: str
    ) -> None:
        with self._lock:
            if self._phase in (RUNNING, SUCCEEDED):
                raise HelperError(errors.WRONG_PHASE, f"an installation is {self._phase}; it cannot be started again")
            document = self._plan_document(disk, username, hostname, self._recovery_key_path)
            plan = self._validated_plan(document, passphrase)
            self._confirm_target(plan.target, disk, size_bytes, confirm_name)
            self._confirm_account(plan.username)
            self._write_plan(document)
            register_secret(passphrase)  # masked in every log line and event until the engine has ended
            try:
                child = self._launcher.spawn(
                    [*ENGINE_COMMAND, "--plan", self._plan_path],
                    stdin=passphrase.encode("utf-8") + b"\n",
                    cwd=self._code_dir,
                )
            except OSError as exc:
                log.error("the installer engine could not be started: %s", redact(str(exc)))
                unregister_secret(passphrase)
                raise HelperError(errors.UNAVAILABLE, "the installer engine could not be started") from None
            self._phase, self._progress, self._error, self._key_acknowledged = RUNNING, [], "", False
            self._reader = threading.Thread(
                target=self._follow, args=(child, passphrase), name="install-events", daemon=True
            )
            self._reader.start()
        log.info("installation started on %s", disk)

    @staticmethod
    def _plan_document(disk: str, username: str, hostname: str, recovery_key_file: str) -> dict[str, object]:
        return {
            "version": PLAN_VERSION,
            "target": {"path": f"{DEV}/{disk}"},
            "confirm_wipe": True,
            "hostname": hostname,
            "username": username,
            "passphrase_source": "stdin",
            "recovery_key_file": recovery_key_file,
            "after": "none",
        }

    @staticmethod
    def _validated_plan(document: dict[str, object], passphrase: str) -> Plan:
        """The engine's own validation: the rules for names and passphrases live in one place, ``installer.plan``."""
        try:
            return parse_plan(document).with_passphrase(passphrase)
        except PlanError as exc:
            raise HelperError(errors.REFUSED, str(exc), reason="invalid-input") from None

    def _confirm_target(self, spec: TargetSpec, disk: str, size_bytes: int, confirm_name: str) -> None:
        try:
            target = resolve_target(spec, self._host)
        except SafetyError as refusal:
            raise HelperError(errors.REFUSED, str(refusal), reason=refusal.reason) from None
        if confirm_name != target.name:
            raise HelperError(
                errors.REFUSED, f"the confirmation does not match the disk {disk}", reason="confirmation-mismatch"
            )
        if size_bytes != target.size_bytes:
            raise HelperError(
                errors.REFUSED, f"{disk} is not the size that was shown; list the disks again", reason="size-changed"
            )

    def _confirm_account(self, username: str) -> None:
        """The engine's own check, asked before it is started: the person hears it while they can still act on it."""
        try:
            require_free_name(username, SystemFiles(self._host, discover_live_layers(self._host)))
        except PlanError as exc:
            raise HelperError(errors.REFUSED, str(exc), reason="invalid-input") from None
        except SafetyError as refusal:
            raise HelperError(errors.REFUSED, str(refusal), reason=refusal.reason) from None
        except InstallerError as exc:
            raise HelperError(errors.UNAVAILABLE, str(exc)) from None

    def _write_plan(self, document: dict[str, object]) -> None:
        self._host.remove_file(self._plan_path)
        self._host.remove_file(self._recovery_key_path)  # the engine refuses to overwrite a key file
        self._host.write_secret_file(self._plan_path, json.dumps(document))

    # ------------------------------------------------------------------------------------------------- progress
    def _follow(self, child: Spawned, passphrase: str) -> None:
        """The reader thread: follow the engine to its end, then forget the passphrase."""
        ok, error = self._read_events(child)
        unregister_secret(passphrase)  # first: a new start may register one as soon as the phase says it may
        self._finish(ok, error)

    def _read_events(self, child: Spawned) -> tuple[bool, str]:
        """Turn the engine's events into progress until it has ended. Returns whether it succeeded, or why not."""
        result: dict[str, Any] | None = None
        try:
            for line in child.lines():
                event = _parse_event(line)
                if event is None:
                    continue
                if event.get("event") == "result":
                    result = event
                self._apply(event)
            exit_status = child.wait()
        except Exception:  # the reader must always end the run: a crash here must not leave "running" forever
            log.exception("reading the installer's events failed")
            self._stop(child)  # never report "failed" (which allows a new start) while an engine may still be writing
            return False, "the helper lost track of the installer; check the disk before trying again"
        if result is None:
            return False, f"the installer ended without a result (exit status {exit_status})"
        if result.get("ok") is True and exit_status == 0:
            return True, ""
        return False, _text(result.get("error")) or f"the installer failed (exit status {exit_status})"

    @staticmethod
    def _stop(child: Spawned) -> None:
        try:
            child.terminate()
            child.wait()
        except Exception:  # best effort: the run is being reported as failed either way
            log.exception("the installer could not be stopped")

    def _apply(self, event: dict[str, Any]) -> None:
        with self._lock:
            kind = event.get("event")
            if kind == "plan" and isinstance(event.get("steps"), list):
                names = [_text(name, 80) for name in event["steps"] if isinstance(name, str)]
                self._progress = [
                    {"name": name, "state": "pending", "detail": ""} for name in names[:_MAX_PROGRESS_ENTRIES]
                ]
            elif kind == "step":
                self._apply_step(
                    _text(event.get("name"), 80), _text(event.get("state"), 16), _text(event.get("detail"))
                )

    def _apply_step(self, name: str, state: str, detail: str) -> None:
        if not name or state not in {"start", "done", "failed"}:
            return
        shown = {"start": "running", "done": "done", "failed": "failed"}[state]
        for entry in self._progress:
            if entry["name"] == name:
                entry["state"], entry["detail"] = shown, detail
                return
        if len(self._progress) < _MAX_PROGRESS_ENTRIES:  # a step the plan did not list (the rollback after a failure)
            self._progress.append({"name": name, "state": shown, "detail": detail})

    def _finish(self, ok: bool, error: str) -> None:
        with self._lock:
            self._phase = SUCCEEDED if ok else FAILED
            self._error = error
        log.info("installation %s", "succeeded" if ok else "failed")

    # ------------------------------------------------------------------------------------------------- the end
    def recovery_key(self) -> str:
        with self._lock:
            if self._phase != SUCCEEDED or self._key_acknowledged:
                raise HelperError(errors.WRONG_PHASE, "there is no recovery key to show")
            try:
                key = self._host.read_text(self._recovery_key_path).strip()
            except OSError:
                raise HelperError(errors.UNAVAILABLE, "the recovery key file cannot be read") from None
        if not key:
            raise HelperError(errors.UNAVAILABLE, "the recovery key file is empty")
        return key

    def acknowledge(self) -> None:
        with self._lock:
            if self._phase != SUCCEEDED:
                raise HelperError(errors.WRONG_PHASE, "there is nothing to acknowledge")
            self._host.remove_file(self._recovery_key_path)
            self._key_acknowledged = True

    def reboot(self) -> None:
        with self._lock:
            if self._phase != SUCCEEDED or not self._key_acknowledged:
                raise HelperError(errors.WRONG_PHASE, "restart is possible after the recovery key has been confirmed")
        try:
            self._commander.run(["systemctl", "--no-block", "reboot"], timeout=timeouts.QUICK)
        except CommandError as exc:
            log.error("reboot was not accepted: %s", redact(str(exc)))
            raise HelperError(errors.UNAVAILABLE, "the restart was not accepted by the system") from None


def _parse_event(line: str) -> dict[str, Any] | None:
    try:
        event = json.loads(line)
    except ValueError:
        return None
    return event if isinstance(event, dict) else None


def _text(value: object, limit: int = _MAX_TEXT) -> str:
    return redact(value)[:limit] if isinstance(value, str) else ""
