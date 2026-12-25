"""The host side of the wizard test: what makes a console a pass and the Docker commands it builds (no Docker)."""

from __future__ import annotations

import io
import json
import tarfile
from collections.abc import Callable
from pathlib import Path

import pytest

from tests.end_to_end import install_harness
from tests.end_to_end.boot_harness import BootConfig, BootEnvironmentError, StreamOutcome
from tests.end_to_end.install_console import (
    SCREEN_RUNS,
    WIZARD_DONE_LINE,
    WIZARD_ERROR_MARKER,
    WIZARD_HELPER_LINES,
    screen_run_problems,
    wizard_problems,
)
from tests.end_to_end.install_harness import (
    IN_CONTAINER_WIZARD_SCRIPT,
    InstallConfig,
    InstallSession,
    step_command,
    wizard_step_args,
)
from tests.end_to_end.install_plan import Secret

PASSPHRASE = "0123456789abcdef01234567"  # noqa: S105 - a test value


def good_console() -> str:
    helper = "\n".join(
        f"[  300.1] pai-install-helper[1063]: INFO installer: {needle}" for needle, _ in WIZARD_HELPER_LINES
    )
    return f"boot noise\n{helper}\n{WIZARD_DONE_LINE}\n"


def problems(output: str | None = None, **overrides: bool) -> list[str]:
    options = {"timed_out": False, "exited_by_itself": True, "echoed_secret": False, **overrides}
    return wizard_problems(good_console() if output is None else output, **options)


# ------------------------------------------------------------------------------------------------ the judgement
def test_a_console_with_every_request_the_pages_make_and_a_clean_end_is_a_pass() -> None:
    assert problems() == []


@pytest.mark.parametrize(("needle", "meaning"), WIZARD_HELPER_LINES)
def test_a_request_that_never_reached_the_helper_is_named(needle: str, meaning: str) -> None:
    output = good_console().replace(needle, "something else")

    found = problems(output)

    assert len(found) == 1 and meaning in found[0] and needle in found[0]


def test_a_driver_that_did_not_finish_every_stage_is_not_a_pass() -> None:
    assert any("every stage" in text for text in problems(good_console().replace(WIZARD_DONE_LINE, "")))


def test_an_error_the_driver_reports_is_shown_whole_up_to_a_bound() -> None:
    output = good_console() + f"{WIZARD_ERROR_MARKER} stage review: 'x' never appeared " + "y" * 2000 + "\n"

    found = problems(output)

    assert any(text.startswith(WIZARD_ERROR_MARKER) and "stage review" in text and len(text) <= 600 for text in found)


def test_a_failed_installation_is_not_a_pass_even_if_the_pages_were_walked() -> None:
    output = good_console() + "[ 1.0] pai-install-helper[1]: INFO installer: installation failed\n"
    assert any("installation failed" in text for text in problems(output))


def test_a_timeout_a_guest_that_did_not_end_by_itself_and_a_printed_secret_are_each_reported() -> None:
    assert any("timeout" in text for text in problems(timed_out=True, exited_by_itself=False))
    assert any("by itself" in text for text in problems(exited_by_itself=False))
    assert any("passphrase appeared" in text for text in problems(echoed_secret=True))


def test_a_timeout_is_not_also_blamed_on_the_guest_for_not_ending() -> None:
    assert not any("by itself" in text for text in problems(timed_out=True, exited_by_itself=False))


def test_an_empty_console_is_not_a_pass() -> None:
    assert len(problems("")) >= len(WIZARD_HELPER_LINES) + 1


# ------------------------------------------------------------------------------------------------ the commands
def test_the_wizard_step_runs_the_wizard_script_in_the_same_hardened_container_as_the_other_steps() -> None:
    command = step_command(
        "n",
        "tag",
        "vol",
        wizard_step_args(BootConfig(), 1234),
        iso=Path("/x/boot.iso"),
        script=IN_CONTAINER_WIZARD_SCRIPT,
    )

    assert command[command.index("tag") + 1 :][:2] == ["python3", IN_CONTAINER_WIZARD_SCRIPT]
    assert "--network" in command and command[command.index("--network") + 1] == "none"
    assert "--cap-drop" in command and "--read-only" in command
    assert any("target=/iso/boot.iso" in part for part in command)


def test_the_install_step_still_runs_the_install_script_by_default() -> None:
    command = step_command("n", "tag", "vol", ["install"])
    assert command[command.index("tag") + 1 :][:2] == ["python3", install_harness.IN_CONTAINER_SCRIPT]


def test_the_wizard_arguments_carry_the_machine_size_and_the_install_timeout() -> None:
    args = wizard_step_args(BootConfig(memory_mib=4096, cpus=3), 5400.4)
    assert args[0] == "run" and "--memory-mib" in args and args[args.index("--memory-mib") + 1] == "4096"
    assert args[args.index("--cpus") + 1] == "3" and "--install-timeout=5400" in args


def test_no_secret_is_in_any_command_line() -> None:
    session = InstallSession("tag", InstallConfig(boot=BootConfig()), passphrase=Secret(PASSPHRASE))
    commands = [
        step_command("n", "tag", session.volume, ["prepare", "--disk-gib", "20"], script=IN_CONTAINER_WIZARD_SCRIPT),
        step_command("n", "tag", session.volume, wizard_step_args(BootConfig(), 1), script=IN_CONTAINER_WIZARD_SCRIPT),
    ]
    assert all(PASSPHRASE not in part for command in commands for part in command)


def test_the_session_keeps_the_passphrase_it_was_given_and_makes_one_otherwise() -> None:
    config = InstallConfig(boot=BootConfig())
    assert InstallSession("t", config, passphrase=Secret(PASSPHRASE)).passphrase.reveal() == PASSPHRASE
    assert InstallSession("t", config).passphrase.reveal() != InstallSession("t", config).passphrase.reveal()


def test_the_wizard_timeout_is_set_from_the_environment() -> None:
    assert InstallConfig.from_env({install_harness.ENV_WIZARD_TIMEOUT: "123"}).wizard_timeout_s == 123
    assert InstallConfig.from_env({}).wizard_timeout_s == install_harness.DEFAULT_WIZARD_TIMEOUT_S


# ------------------------------------------------------------------------------------------------ the screenshots
class Done:
    def __init__(self, stdout: bytes, returncode: int = 0, stderr: bytes = b"") -> None:
        self.stdout, self.returncode, self.stderr = stdout, returncode, stderr


def tar_of(files: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as archive:
        for name, data in files.items():
            member = tarfile.TarInfo(name)
            member.size = len(data)
            archive.addfile(member, io.BytesIO(data))
    return buffer.getvalue()


@pytest.fixture
def keeper(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    monkeypatch.setattr(install_harness, "SCREENSHOT_DIR", tmp_path / "shots")
    session = InstallSession("tag", InstallConfig(boot=BootConfig()), passphrase=Secret(PASSPHRASE))

    def run(archive: bytes, returncode: int = 0) -> list[Path]:
        monkeypatch.setattr(install_harness.boot_harness, "_docker", lambda *a, **k: Done(archive, returncode))
        return session.keep_screenshots()

    return run


def test_png_screenshots_are_kept_under_their_own_names(keeper, tmp_path: Path) -> None:
    kept = keeper(tar_of({"01-disk.png": b"png-one", "02-account.png": b"png-two"}))

    assert [path.name for path in kept] == ["01-disk.png", "02-account.png"]
    assert (tmp_path / "shots" / "01-disk.png").read_bytes() == b"png-one"


def test_what_is_not_a_flat_png_of_sane_size_is_not_taken_from_the_guests_volume(keeper, tmp_path: Path) -> None:
    kept = keeper(
        tar_of(
            {
                "../escape.png": b"x",
                "dir/inner.png": b"x",
                "notes.txt": b"x",
                "big.png": b"x" * 9_000_000,
                "ok.png": b"y",
            }
        )
    )

    assert [path.name for path in kept] == ["ok.png"]
    assert not (tmp_path / "escape.png").exists()


def test_last_runs_pictures_are_removed_so_they_cannot_pass_for_this_runs(keeper, tmp_path: Path) -> None:
    (tmp_path / "shots").mkdir()
    (tmp_path / "shots" / "stale.png").write_bytes(b"old")

    keeper(tar_of({"01-disk.png": b"new"}))

    assert not (tmp_path / "shots" / "stale.png").exists()


def test_a_failing_export_is_an_environment_error(keeper) -> None:
    with pytest.raises(BootEnvironmentError):
        keeper(b"", returncode=1)


def test_the_json_the_wizard_run_types_is_what_prepare_reads() -> None:
    settings = json.dumps({"username": install_harness.WIZARD_USERNAME, "passphrase": PASSPHRASE})
    assert json.loads(settings) == {"username": "owner", "passphrase": PASSPHRASE}


# ------------------------------------------------------------------------------------ the runs driven on the screen
def screen_problems(label: str, output: str, **overrides: bool) -> list[str]:
    options = {"timed_out": False, "exited_by_itself": True, "echoed_secret": False, **overrides}
    return screen_run_problems(label, f"[pai-e2e] {label}: done\n" if output == "ok" else output, **options)


@pytest.mark.parametrize("label", SCREEN_RUNS)
def test_a_run_that_reached_its_last_page_is_a_pass_and_another_runs_end_is_not(label: str) -> None:
    assert screen_problems(label, "ok") == []
    (other,) = [name for name in SCREEN_RUNS if name != label]
    assert screen_problems(label, f"[pai-e2e] {other}: done\n") == [
        f"the driver did not report that {SCREEN_RUNS[label]}"
    ]


@pytest.mark.parametrize("label", SCREEN_RUNS)
def test_an_error_timeout_missing_end_and_printed_secret_are_each_reported(label: str) -> None:
    error = f"[pai-e2e] {label}: ERROR: stage one: never appeared"
    assert any("stage one" in text for text in screen_problems(label, error))
    assert any("timeout" in text for text in screen_problems(label, "ok", timed_out=True, exited_by_itself=False))
    assert any("did not report" in text for text in screen_problems(label, ""))
    assert any("by itself" in text for text in screen_problems(label, "ok", exited_by_itself=False))
    assert any("passphrase appeared" in text for text in screen_problems(label, "ok", echoed_secret=True))


@pytest.mark.parametrize("firmware", ["bios", "uefi"])
def test_starting_from_the_menu_hands_the_driver_the_medium_and_the_firmware(
    firmware: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    iso = tmp_path / "live.iso"
    iso.touch()
    commands: list[list[str]] = []

    def stream(command: list[str], *_args: object, **_options: object) -> StreamOutcome:
        commands.append(command)
        return StreamOutcome(
            "[pai-e2e] start-menu: done\n",
            timed_out=False,
            ended_by_itself=True,
            stopped_by_handler=False,
            returncode=0,
        )

    monkeypatch.setattr(install_harness, "stream_container", stream)
    monkeypatch.setattr(install_harness, "LOG_DIR", tmp_path)
    result = InstallSession("tag", InstallConfig(boot=BootConfig())).start_from_menu(iso, firmware)

    assert result.problems == [] and result.log.is_file()
    (command,) = commands
    arguments = command[command.index("start-menu") :]
    assert arguments[1] == install_harness.IN_CONTAINER_ISO
    assert arguments[arguments.index("--firmware") + 1] == firmware
    assert any(str(iso) in word and "readonly" in word for word in command), "the medium is there, and read-only"


def test_a_passphrase_on_the_console_of_a_screen_run_is_a_problem_and_is_not_saved(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def stream(*_args: object, scrub: Callable[[str], str], **_options: object) -> StreamOutcome:
        return StreamOutcome(
            scrub(f"typed {PASSPHRASE}\n[pai-e2e] installed: done\n"),
            timed_out=False,
            ended_by_itself=True,
            stopped_by_handler=False,
            returncode=0,
        )

    monkeypatch.setattr(install_harness, "stream_container", stream)
    monkeypatch.setattr(install_harness, "LOG_DIR", tmp_path)
    session = InstallSession("tag", InstallConfig(boot=BootConfig()), passphrase=Secret(PASSPHRASE))
    result = session.boot_installed_by_screen()

    assert [problem for problem in result.problems if "a secret was printed" in problem]
    assert PASSPHRASE not in result.log.read_text(encoding="utf-8")


def test_the_volume_is_kept_only_when_asked_and_says_so(monkeypatch: pytest.MonkeyPatch, capsys) -> None:
    removed: list[tuple[str, ...]] = []
    monkeypatch.setattr(install_harness.boot_harness, "_docker", lambda *args, **kw: removed.append(args) or Done(b""))
    config = InstallConfig(boot=BootConfig())

    kept = InstallSession("t", config)
    kept._volume_created = True
    monkeypatch.setenv(install_harness.ENV_KEEP_VOLUME, "1")
    kept.close()
    assert removed == [] and kept.volume in capsys.readouterr().err

    gone = InstallSession("t", config)
    gone._volume_created = True
    monkeypatch.delenv(install_harness.ENV_KEEP_VOLUME)
    gone.close()
    assert removed and removed[0][:3] == ("volume", "rm", "--force")
