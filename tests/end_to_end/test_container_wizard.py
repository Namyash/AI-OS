"""The wizard driver's pure parts: the keyboard map, image encoding, matching what is on a screen, the stage runner and
the QEMU command. Nothing here starts QEMU or Docker; the real run is test_wizard_iso.py."""

from __future__ import annotations

import argparse
import io
import json
import os
import socket
import struct
import subprocess
import sys
import zlib
from pathlib import Path
from unittest.mock import Mock

import pytest

from kiosk import config as kiosk_config
from tests.end_to_end import container_wizard as wizard
from tests.end_to_end.container_wizard import (
    Driver,
    Stage,
    StageError,
    enlarge,
    key_for,
    keys_for_text,
    normalise,
    parse_ppm,
    phrase_present,
    png_bytes,
    ppm_bytes,
    run_stages,
    wizard_stages,
)

PASSPHRASE = "3f9a1c7e5b2d"  # noqa: S105 - a test value


# ------------------------------------------------------------------------------------------------------------- keys
@pytest.mark.parametrize(
    ("character", "key"),
    [
        ("a", "a"),
        ("z", "z"),
        ("0", "0"),
        ("9", "9"),
        (" ", "spc"),
        ("-", "minus"),
        ("_", "shift-minus"),
        (".", "dot"),
        ("\n", "ret"),
        ("\t", "tab"),
        ("A", "shift-a"),
        ("Z", "shift-z"),
    ],
)
def test_a_character_is_typed_with_the_monitors_name_for_its_key(character: str, key: str) -> None:
    assert key_for(character) == key


@pytest.mark.parametrize("character", ["é", "/", "!", "", "ab", "\x00"])
def test_a_character_without_a_key_is_refused_rather_than_typed_wrong(character: str) -> None:
    with pytest.raises(ValueError):
        key_for(character)


def test_a_text_is_its_keys_in_order() -> None:
    assert keys_for_text("a-1 B") == ["a", "minus", "1", "spc", "shift-b"]


def test_every_character_a_generated_passphrase_can_hold_has_a_key() -> None:
    import secrets
    import string

    assert set(secrets.token_urlsafe(32)) <= set(string.ascii_letters + string.digits + "-_")
    assert len(keys_for_text(string.ascii_letters + string.digits + "-_")) == 64


# ----------------------------------------------------------------------------------------------------------- images
def ppm(width: int, height: int, rgb: bytes) -> bytes:
    return ppm_bytes(width, height, rgb)


def test_a_ppm_is_read_back_as_its_size_and_pixels() -> None:
    pixels = bytes(range(12))
    assert parse_ppm(ppm(2, 2, pixels)) == (2, 2, pixels)


def test_a_ppm_with_comments_free_header_and_extra_whitespace_is_read() -> None:
    assert parse_ppm(b"P6\n2\n1\n255\n" + bytes(6)) == (2, 1, bytes(6))


@pytest.mark.parametrize(
    "data", [b"", b"P3\n1 1\n255\n000", b"P6\n1 1\n65535\n" + bytes(6), b"P6\n2 2\n255\n" + bytes(5), b"P6\n0 1\n255\n"]
)
def test_anything_that_is_not_a_whole_8_bit_ppm_is_refused(data: bytes) -> None:
    with pytest.raises(ValueError):
        parse_ppm(data)


def decode_png(data: bytes) -> tuple[int, int, bytes]:
    assert data.startswith(b"\x89PNG\r\n\x1a\n")
    position, header, compressed = 8, b"", b""
    while position < len(data):
        (length,) = struct.unpack(">I", data[position : position + 4])
        kind, payload = data[position + 4 : position + 8], data[position + 8 : position + 8 + length]
        (crc,) = struct.unpack(">I", data[position + 8 + length : position + 12 + length])
        assert crc == zlib.crc32(kind + payload) & 0xFFFFFFFF, "every chunk carries its checksum"
        if kind == b"IHDR":
            header = payload
        elif kind == b"IDAT":
            compressed += payload
        position += 12 + length
    width, height, depth, colour, *_ = struct.unpack(">IIBBBBB", header)
    assert (depth, colour) == (8, 2)
    rows = zlib.decompress(compressed)
    stride = width * 3 + 1
    assert all(rows[row * stride] == 0 for row in range(height)), "filter type 0 on every row"
    return width, height, b"".join(rows[row * stride + 1 : (row + 1) * stride] for row in range(height))


def test_a_png_decodes_to_the_pixels_it_was_made_from() -> None:
    pixels = bytes((index * 7) % 256 for index in range(3 * 5 * 4))
    assert decode_png(png_bytes(5, 4, pixels)) == (5, 4, pixels)


def test_an_enlarged_picture_repeats_each_pixel_in_both_directions() -> None:
    width, height, pixels = enlarge(2, 1, bytes([1, 2, 3, 4, 5, 6]), factor=2)
    assert (width, height) == (4, 2)
    row = bytes([1, 2, 3, 1, 2, 3, 4, 5, 6, 4, 5, 6])
    assert pixels == row + row


# ------------------------------------------------------------------------------------------------------------ text
def test_normalising_keeps_words_and_drops_punctuation_and_case() -> None:
    assert normalise("  Installed.  Keep the recovery-key!\n") == "installed keep the recovery key"


@pytest.mark.parametrize(
    ("screen", "phrase"),
    [
        ("Choose the disk to install on", "Choose the disk to install on"),
        ("private ai os choose the disk to install on everything on the disk", "Choose the disk to install on"),
        ("Choose the dlsk to instal1 on", "Choose the disk to install on"),  # the odd wrong letter
        ("... Check, then install ...", "Check, then install"),
    ],
)
def test_a_phrase_is_found_on_a_screen_even_with_a_misread_letter(screen: str, phrase: str) -> None:
    assert phrase_present(screen, phrase)


@pytest.mark.parametrize(
    ("screen", "phrase"),
    [
        ("Choose the passphrase", "Choose the disk to install on"),
        ("Installed", "Installed. Keep the recovery key."),
        ("", "Installing"),
        ("Backend connected", "Check, then install"),
    ],
)
def test_a_different_page_is_not_mistaken_for_the_phrase(screen: str, phrase: str) -> None:
    assert not phrase_present(screen, phrase)


def test_an_empty_phrase_is_refused_because_it_would_be_on_every_screen() -> None:
    with pytest.raises(ValueError):
        phrase_present("anything", "  !! ")


# ------------------------------------------------------------------------------------------------------ the stages
class Scripted:
    """A screen that shows each text in turn (the last for ever), a recorded keyboard, a clock that sleeping moves."""

    def __init__(self, *screens: str) -> None:
        self.screens = list(screens)
        self.pressed: list[str] = []
        self.saved: list[str] = []
        self.said: list[str] = []
        self.now = 0.0
        self.looks = 0

    def screen(self) -> tuple[str, bytes]:
        text = self.screens[min(self.looks, len(self.screens) - 1)]
        self.looks += 1
        return text, b"picture"

    def sleep(self, seconds: float) -> None:
        self.now += seconds

    def driver(self) -> Driver:
        return Driver(
            screen=self.screen,
            press=self.pressed.append,
            save=lambda name, _data: self.saved.append(name),
            sleep=self.sleep,
            clock=lambda: self.now,
            say=self.said.append,
            key_delay_s=0.0,
            poll_s=1.0,
        )


def test_a_stage_waits_for_its_heading_then_acts_and_keeps_a_picture() -> None:
    script = Scripted("starting", "still starting", "Choose the passphrase")
    stage = Stage("passphrase", "Choose the passphrase", lambda driver: driver.keys("tab", "ret"))

    run_stages([stage], script.driver())

    assert script.pressed == ["tab", "ret"]
    assert script.saved == ["01-passphrase"]
    assert script.looks == 3, "it looked until the heading was there, and not after"


def test_a_stage_that_never_appears_fails_with_what_the_screen_showed_and_presses_nothing() -> None:
    script = Scripted("Backend connected version 0.0.1")
    stage = Stage("review", "Check, then install", lambda driver: driver.keys("ret"), timeout_s=10)

    with pytest.raises(StageError) as caught:
        run_stages([stage], script.driver())

    assert "stage review" in str(caught.value) and "backend connected version 0 0 1" in str(caught.value)
    assert script.pressed == []


def test_a_page_with_a_secret_on_it_is_never_described_or_kept() -> None:
    script = Scripted("recovery key ABCD EFGH")
    stage = Stage("recovery-key", "Something else", lambda driver: None, timeout_s=5, keep_screenshot=False)

    with pytest.raises(StageError) as caught:
        run_stages([stage], script.driver())

    assert "ABCD" not in str(caught.value).upper().replace("RECOVERY KEY", "") and "not shown" in str(caught.value)
    assert script.saved == []

    ok = Scripted("Something else here")
    run_stages([stage], ok.driver())
    assert ok.saved == [], "a page that shows the recovery key is not photographed even when it is found"


def test_the_stages_are_numbered_in_the_order_they_run() -> None:
    script = Scripted("one", "two")
    stages = [
        Stage("first", "one", lambda driver: None),
        Stage("second", "two", lambda driver: None),
    ]

    run_stages(stages, script.driver())

    assert script.saved == ["01-first", "02-second"]


def test_typing_sends_one_key_per_character_with_a_pause_after_each() -> None:
    script = Scripted("x")
    driver = script.driver()
    driver.key_delay_s = 0.25

    driver.type("a-1")

    assert script.pressed == ["a", "minus", "1"]
    assert script.now == pytest.approx(0.75)


# ---------------------------------------------------------------------------------------------- the wizard's script
def stage_named(name: str, username: str = "owner") -> Stage:
    return next(stage for stage in wizard_stages(username, PASSPHRASE) if stage.name == name)


def play(stage: Stage, *screens: str) -> Scripted:
    script = Scripted(*(screens or ("GiB written the recovery key down Restart now",)))
    stage.act(script.driver())
    return script


def test_the_pages_are_walked_in_the_order_of_the_wizard() -> None:
    assert [stage.name for stage in wizard_stages("owner", PASSPHRASE)] == [
        "disk",
        "account",
        "passphrase",
        "review",
        "installing",
        "recovery-key",
        "restart",
    ]


def test_the_disk_is_chosen_with_the_keyboard_and_continue_is_pressed() -> None:
    assert play(stage_named("disk")).pressed == ["tab", "spc", "tab", "ret"]


def test_the_account_name_is_typed_into_the_first_field_and_submitted() -> None:
    assert play(stage_named("account", "alice")).pressed == ["tab", "a", "l", "i", "c", "e", "ret"]


def test_the_passphrase_is_typed_twice_and_never_said() -> None:
    script = play(stage_named("passphrase"))
    typed = "".join(key for key in script.pressed if len(key) == 1)

    assert typed == PASSPHRASE * 2
    assert script.pressed[0] == "tab" and script.pressed[-1] == "ret"
    assert script.pressed.count("tab") == 2
    assert PASSPHRASE not in " ".join(script.said)


def test_the_disk_is_confirmed_by_typing_its_name() -> None:
    assert play(stage_named("review")).pressed == ["tab", "v", "d", "a", "ret"]


def test_the_recovery_key_is_shown_confirmed_and_continued_past() -> None:
    script = play(stage_named("recovery-key"))
    assert script.pressed == ["tab", "ret", "tab", "spc", "tab", "ret"]
    assert script.saved == [], "no picture of the page that shows the key"


def test_the_restart_button_is_pressed_last() -> None:
    assert play(stage_named("restart")).pressed == ["tab", "ret"]


def test_only_the_recovery_key_page_is_not_photographed() -> None:
    kept = {stage.name: stage.keep_screenshot for stage in wizard_stages("owner", PASSPHRASE)}
    assert [name for name, keep in kept.items() if not keep] == ["recovery-key"]


def test_the_steps_must_come_on_the_screen_while_the_installation_runs() -> None:
    script = play(
        stage_named("installing"), "Installing Starting", f"Installing step 1 of 25 {wizard.FIRST_STEP_LABEL}"
    )
    assert script.saved == ["05b-installing-later"] and script.looks == 2


def test_an_installation_page_that_goes_on_saying_that_it_starts_is_a_failure() -> None:
    with pytest.raises(StageError, match=f"{wizard.FIRST_STEP_LABEL}.*never appeared"):
        play(stage_named("installing"), "Installing Do not turn the computer off. Starting.")


def test_every_text_the_driver_waits_for_is_in_the_interface() -> None:
    """A changed wording is found here and not by a run that waits an hour for the old one."""
    source = Path(__file__).resolve().parents[2] / "frontend" / "src"
    files = [path for path in source.rglob("*.ts*") if ".test." not in path.name]
    interface = normalise(" ".join(path.read_text(encoding="utf-8") for path in files))
    pages = (
        wizard_stages("owner", PASSPHRASE) + wizard.installed_stages(PASSPHRASE)[1:] + wizard.start_menu_stages()[1:]
    )
    awaited = [page.heading for page in pages]
    awaited += ["Backend connected", "written the recovery key down", wizard.FIRST_STEP_LABEL]
    awaited += [wizard.INSTALLATION_FAILED]
    assert len(files) > 20 and len(awaited) > 12
    assert [text for text in awaited if normalise(text) not in interface] == []


def test_an_installation_that_failed_ends_the_run_at_once_with_what_the_page_says() -> None:
    """The page after it will never come. Without this the run would wait for it as long as an installation may take."""
    failed = f"Choose the disk to install on {wizard.INSTALLATION_FAILED}. step close failed: umount timed out"
    script = Scripted("Installing Locking the new disk (step 24 of 25)", failed)

    with pytest.raises(StageError, match="step close failed umount timed out"):
        run_stages([stage_named("recovery-key")], script.driver())

    assert script.looks == 2 and script.pressed == []
    assert script.saved == ["failed"], "a picture of it is kept"


def test_an_installation_that_goes_on_is_not_taken_for_one_that_failed() -> None:
    going_on = "Installing Do not turn the computer off. This takes a while. Checking the result (step 23 of 25)"
    script = Scripted(going_on, going_on, "Installed. Keep the recovery key.", "I have written the recovery key down")
    run_stages([stage_named("recovery-key")], script.driver())
    assert script.saved == []


def test_the_installation_may_take_as_long_as_the_run_allows() -> None:
    stages = wizard_stages("owner", PASSPHRASE, install_timeout_s=1234)
    assert next(stage for stage in stages if stage.name == "recovery-key").timeout_s == 1234


# ------------------------------------------------------------------------------------------------- the QEMU command
def command() -> list[str]:
    return wizard.wizard_command(
        kernel=Path("/work/kernel"), initrd=Path("/work/initrd"), iso=Path("/iso/boot.iso"), memory_mib=3072, cpus=2
    )


def test_the_guest_gets_a_monitor_on_a_socket_and_the_serial_console_on_stdio() -> None:
    argv = command()
    assert argv[argv.index("-monitor") + 1] == f"unix:{wizard.MONITOR_SOCKET},server,nowait"
    assert argv[argv.index("-serial") + 1] == "stdio"


def test_the_kiosk_runs_and_the_selfcheck_does_not_so_the_guest_stays_up_for_the_wizard() -> None:
    append = command()[command().index("-append") + 1]
    assert "pai.selfcheck=1" not in append and "pai.install=auto" not in append
    assert "systemd.mask=pai-kiosk.service" not in append
    assert "systemd.journald.forward_to_console=1" in append and "boot=live" in append


def test_the_blank_target_disk_is_attached_and_no_plan_medium_is() -> None:
    joined = " ".join(command())
    assert "serial=" in joined and "target.img" in joined
    assert "PAI-PLAN" not in joined and "plan.iso" not in joined


def test_the_default_machine_still_has_no_monitor() -> None:
    from tests.end_to_end import container_boot

    argv = container_boot.machine_options(1024, 1)
    assert argv[argv.index("-monitor") + 1] == "none"


# ------------------------------------------------------------------------------------------------------ prepare
def test_prepare_writes_the_typed_values_privately_and_makes_the_disk(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(wizard, "WIZARD_INPUT", tmp_path / "wizard.json")
    monkeypatch.setattr(wizard._install, "TARGET_IMAGE", tmp_path / "target.img")
    stdin = io.TextIOWrapper(io.BytesIO(json.dumps({"username": "owner", "passphrase": PASSPHRASE}).encode()))
    monkeypatch.setattr("sys.stdin", stdin)

    assert wizard.prepare(1) == 0

    assert json.loads((tmp_path / "wizard.json").read_text()) == {"username": "owner", "passphrase": PASSPHRASE}
    assert (tmp_path / "target.img").stat().st_size == 1024**3
    if hasattr(__import__("os"), "geteuid"):
        assert (tmp_path / "wizard.json").stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize(
    "text",
    [
        "not json",
        "[]",
        '{"username": "owner"}',
        json.dumps({"username": "owner", "passphrase": 5}),
        json.dumps({"username": "owner", "passphrase": "has/slash"}),
        json.dumps({"username": "x" * 5000, "passphrase": "a"}),
    ],
)
def test_prepare_refuses_input_the_test_could_not_type(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, text: str, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(wizard, "WIZARD_INPUT", tmp_path / "wizard.json")
    monkeypatch.setattr(wizard._install, "TARGET_IMAGE", tmp_path / "target.img")
    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(text.encode())))

    assert wizard.prepare(1) == 2

    assert not (tmp_path / "wizard.json").exists() and not (tmp_path / "target.img").exists()
    assert "has/slash" not in capsys.readouterr().err


# --------------------------------------------------------------------------------------------------- reading the screen
class FakeMonitor:
    def __init__(self, picture: bytes) -> None:
        self.picture = picture
        self.dumped_to: list[Path] = []

    def screendump(self, path: Path) -> None:
        self.dumped_to.append(path)
        path.write_bytes(self.picture)


def test_the_screen_is_read_four_ways_and_the_readings_are_joined(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(wizard, "SCREEN_FILE", tmp_path / "screen.ppm")
    picture = ppm_bytes(2, 1, bytes(range(6)))
    calls: list[tuple[list[str], int]] = []
    inverted_seen: list[bytes] = []

    def run(argv):
        mode = argv[argv.index("--psm") + 1]
        calls.append((list(argv), parse_ppm((tmp_path / "screen.ppm").read_bytes())[0]))
        inverted_seen.append(parse_ppm((tmp_path / "screen.ppm").read_bytes())[2])
        return f"reading-{mode}"

    text, image = wizard.read_screen(FakeMonitor(picture), run=run)  # type: ignore[arg-type]
    inverted = inverted_seen[-1]

    assert image == picture
    assert text == "reading-3 reading-11 reading-6 reading-6"
    assert [width for _, width in calls] == [2, 2, 4, 4], "the last two readings are of the enlarged copy"
    assert inverted == bytes(255 - value for value in wizard.enlarge(2, 1, bytes(range(6)))[2]), (
        "and the last is inverted"
    )
    assert all(argv[:3] == ["tesseract", (tmp_path / "screen.ppm").as_posix(), "stdout"] for argv, _ in calls)


def test_the_reader_keeps_to_one_processor_and_leaves_the_others_to_the_guest(monkeypatch: pytest.MonkeyPatch) -> None:
    started: list[dict[str, str]] = []

    def run(argv, **options):
        started.append(options["env"])
        return subprocess.CompletedProcess(argv, 0, "what it read", "")

    monkeypatch.setenv("PATH", "/usr/bin")
    monkeypatch.setattr(wizard.subprocess, "run", run)
    assert wizard._tesseract(["tesseract", "screen.ppm", "stdout"]) == "what it read"
    assert started == [{**os.environ, "OMP_THREAD_LIMIT": "1"}]


# ------------------------------------------------------------------------------------ the medium's own start menu
def test_enter_is_pressed_at_the_menu_and_the_installer_is_waited_for() -> None:
    stages = wizard.start_menu_stages(boot_timeout_s=1234)
    script = Scripted(
        "Live system (amd64 fail-safe mode)", "Choose the disk to install on", "Backend connected Version"
    )
    run_stages(stages, script.driver())
    assert script.pressed == ["ret"]
    assert [stage.timeout_s for stage in stages][1] == 1234


def test_an_installer_page_whose_backend_does_not_answer_is_not_a_started_medium() -> None:
    script = Scripted("fail-safe mode", "Choose the disk to install on. Backend unreachable")
    with pytest.raises(StageError, match="Backend connected"):
        run_stages(wizard.start_menu_stages(), script.driver())


@pytest.mark.parametrize(("firmware", "flash_drives"), [("bios", 0), ("uefi", 2)])
def test_the_medium_is_started_with_the_firmware_that_was_asked_for(
    firmware: str, flash_drives: int, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    (tmp_path / "template.fd").touch()
    found = wizard._install.Firmware(tmp_path / "code.fd", tmp_path / "template.fd")
    monkeypatch.setattr(wizard._install, "WORK_DIR", tmp_path)
    monkeypatch.setattr(wizard._install, "find_uefi_firmware", lambda: found)
    runs: list[tuple[str, list[str], list[Stage]]] = []
    monkeypatch.setattr(wizard, "drive_to_the_last_page", lambda *run: runs.append(run) or 7)
    options = argparse.Namespace(iso=Path("/live.iso"), firmware=firmware, memory_mib=2048, cpus=2, boot_timeout=99.0)

    assert wizard.run_start_menu(options) == 7, "how the run ended is passed on"

    ((label, command, stages),) = runs
    assert (label, stages[-1].timeout_s) == ("start-menu", 99.0)
    assert sum("if=pflash" in word for word in command) == flash_drives
    assert any(word.startswith("file=/live.iso,media=cdrom") for word in command)


@pytest.mark.parametrize(
    ("error", "status"),
    [
        (StageError("stage x: the page did not come"), wizard.STAGE_FAILED_EXIT_STATUS),
        (RuntimeError("the QEMU monitor closed"), 1),
        (OSError("no space left"), 1),
    ],
)
def test_a_page_that_did_not_come_has_an_exit_status_of_its_own(
    error: Exception, status: int, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    def fail(*_: object) -> None:
        raise error

    monkeypatch.setattr(wizard, "SHOTS_DIR", tmp_path)
    monkeypatch.setattr(wizard, "HmpMonitor", Mock())
    monkeypatch.setattr(wizard, "run_stages", fail)
    assert wizard.drive_to_the_last_page("installed", [sys.executable, "-c", ""], []) == status
    assert f"[pai-e2e] installed: ERROR: {error}" in capfd.readouterr().out
    assert status not in (0, 125, 126, 127, 137), "those are of a good end, and of docker"


def test_the_first_page_may_take_longer_than_the_kiosk_itself_waits() -> None:
    """Or the test gives up on a slow computer that the system would still have served. The boot comes before all that
    and is taken to need as long again."""
    limits = (
        kiosk_config.DEFAULT_HANDOFF_TIMEOUT,
        kiosk_config.DEFAULT_BROWSER_TIMEOUT,
        kiosk_config.DEFAULT_RENDER_TIMEOUT,
    )
    first_page = wizard_stages("owner", PASSPHRASE)[0].timeout_s
    assert first_page == wizard.FIRST_PAGE_TIMEOUT_S and first_page >= 2 * sum(limits)


# ------------------------------------------------------------------------- the installed system's first start
def test_the_installed_system_is_unlocked_on_the_screen_and_its_assistant_is_waited_for() -> None:
    stages = wizard.installed_stages(PASSPHRASE)

    assert [stage.name for stage in stages] == ["unlock", "assistant"]
    unlock = Scripted("x")
    stages[0].act(unlock.driver())
    assert "".join(key for key in unlock.pressed if len(key) == 1) == PASSPHRASE and unlock.pressed[-1] == "ret"
    assert stages[0].heading == "unlock disk cryptroot" and stages[0].keep_screenshot is False


def test_a_picture_of_the_unlock_prompt_is_not_kept_because_the_typed_secret_may_show_in_it() -> None:
    script = Scripted("Please unlock disk cryptroot")
    run_stages(wizard.installed_stages(PASSPHRASE)[:1], script.driver(), prefix="installed-")
    assert script.saved == []


def test_the_assistant_page_is_kept_with_a_prefix_that_tells_it_from_the_wizards_pages() -> None:
    script = Scripted("Choose a model to begin", "Backend connected Version")
    run_stages(wizard.installed_stages(PASSPHRASE)[1:], script.driver(), prefix="installed-")
    assert script.saved == ["installed-01-assistant"]


def test_with_a_disc_in_the_drive_the_person_brings_in_a_model_and_talks_to_it() -> None:
    page = "There is not enough room on the disk. This is not a model file (GGUF)."
    script = Scripted(
        "Choose a model to begin",
        "Backend connected Version",
        "Backend connected Version",
        page,
        page,
        "Bad model was not brought in. The file is damaged: its checksum is not the one on the disc.",
        "Toy model is here. Its checksum matches the one on the disc.",
        "Toy model In use. To delete it, stop using it first.",
        "Talk to Toy model",
        "what is a toy Thinking",
        "what is a toy Hello, I am the toy model.",
        "what is a toy Hello, I am the toy model.",
    )
    run_stages(wizard.installed_stages(PASSPHRASE, with_models=True)[1:], script.driver(), prefix="installed-")
    question = [key if key != " " else "spc" for key in wizard.FIRST_QUESTION]
    assert script.pressed == [
        *("tab", "ret"),
        *("tab", "ret"),
        *("tab", "tab", "ret"),
        *("tab", "ret"),
        *("tab", "tab", "tab", "tab", "ret"),
        *(*question, "ret"),
    ]
    assert script.saved == [
        "installed-01-assistant",
        "installed-02-models",
        "installed-03-damaged",
        "installed-04-brought-in",
        "installed-05-in-use",
        "installed-06-talk",
        "installed-07-answer",
    ]


def test_after_a_restart_the_person_asks_again_and_finds_the_first_conversation() -> None:
    script = Scripted(
        "Talk to Toy model",
        "good morning Hello, I am the toy model.",
        "Hello, I am the toy model. Message the assistant",
        "Earlier conversations good morning what is a toy",
    )
    stages = wizard.stages_after_a_restart(PASSPHRASE)
    assert stages[0].keep_screenshot is False and stages[0].heading == "unlock disk cryptroot"
    run_stages(stages[1:], script.driver(), prefix="again-")
    assert script.pressed[-4:] == ["ret", "tab", "tab", "ret"]
    assert script.saved == ["again-01-talk", "again-02-earlier"]


def test_a_letter_that_is_offered_as_a_model_is_a_failure() -> None:
    script = Scripted("There is not enough room on the disk")
    with pytest.raises(StageError, match="letter"):
        run_stages(wizard.models_stages()[:1], script.driver())


def test_an_installed_system_that_shows_the_install_wizard_is_a_failure() -> None:
    script = Scripted("Choose a model to begin Choose the disk to install on Backend connected")
    with pytest.raises(StageError, match="install wizard"):
        run_stages(wizard.installed_stages(PASSPHRASE)[1:], script.driver())


def test_the_installed_boot_has_a_monitor_and_still_boots_from_the_first_disk() -> None:
    from tests.end_to_end import container_install

    argv = container_install.disk_boot_command(
        memory_mib=1024, cpus=1, firmware=None, monitor="unix:/work/m,server,nowait"
    )
    assert argv[argv.index("-monitor") + 1] == "unix:/work/m,server,nowait"
    assert argv[argv.index("-boot") + 1] == "order=c" and "target.img" in " ".join(argv)
    plain = container_install.disk_boot_command(memory_mib=1024, cpus=1, firmware=None)
    assert plain[plain.index("-monitor") + 1] == "none" and "cdrom" not in " ".join(plain)
    with_disc = container_install.disk_boot_command(memory_mib=1024, cpus=1, firmware=None, disc=Path("/harness/m.iso"))
    assert "file=/harness/m.iso,media=cdrom,readonly=on,format=raw" in with_disc


def test_no_stages_heading_is_also_found_on_another_stages_page() -> None:
    """A heading that is part of another page's text would be found there first: the stage would start (and its
    picture be taken) on the wrong page, which for the recovery key page means a picture of the key."""
    stages = wizard_stages("owner", PASSPHRASE) + wizard.installed_stages(PASSPHRASE, with_models=True)
    stages += wizard.stages_after_a_restart(PASSPHRASE)[2:]
    for one in stages:
        for other in stages:
            if one is not other:
                assert not phrase_present(other.heading, one.heading), f"{one.heading!r} is found in {other.heading!r}"


# ------------------------------------------------------------------------------------------------------ the monitor
def monitor_pair() -> tuple[wizard.HmpMonitor, socket.socket]:
    """A monitor whose QEMU end is a plain socket the test plays: it says its greeting, then the prompt."""
    ours, theirs = socket.socketpair()
    theirs.sendall(b"QEMU 9 monitor - type 'help'\r\n(qemu) ")
    return wizard.HmpMonitor(Path("unused"), connection=ours), theirs


def test_a_command_is_one_line_out_and_the_reply_up_to_the_next_prompt() -> None:
    monitor, qemu = monitor_pair()
    qemu.sendall(b"")

    def serve() -> bytes:
        asked = qemu.recv(100)
        qemu.sendall(b"sendkey a\r\nwas done\r\n(qemu) ")
        return asked

    import threading

    results: list[bytes] = []
    thread = threading.Thread(target=lambda: results.append(serve()))
    thread.start()
    reply = monitor.command("sendkey a")
    thread.join(5)

    assert results == [b"sendkey a\n"] and "was done" in reply and not reply.endswith("(qemu) ")


def test_quitting_ends_cleanly_when_qemu_closes_the_monitor_instead_of_answering() -> None:
    monitor, qemu = monitor_pair()

    import threading

    def go_away() -> None:
        assert qemu.recv(100) == b"quit\n"
        qemu.close()  # what QEMU does: no prompt, just the end of the stream

    thread = threading.Thread(target=go_away)
    thread.start()
    monitor.quit()  # must return, not raise
    thread.join(5)


def test_an_ordinary_command_on_a_monitor_that_closed_is_still_an_error() -> None:
    monitor, qemu = monitor_pair()
    qemu.close()
    with pytest.raises(RuntimeError, match="closed"):
        monitor.command("sendkey a")
