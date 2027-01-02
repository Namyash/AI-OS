"""Runs INSIDE the QEMU container for the wizard test: boots the live ISO with its kiosk, then does what a person does,
typing on the guest's keyboard and reading its screen, until the installation has run and the guest restarts.

How it sees and acts (nothing in the guest is changed for the test):

* **Keyboard.** QEMU's monitor socket takes ``sendkey``; the guest receives real key presses, like a keyboard on a real
  machine, and the kiosk's browser handles them as it would from a person. A key is sent only after the screen has shown
  the text the step expects, never after a guessed delay.
* **Screen.** ``screendump`` writes what the emulated display shows; ``tesseract`` reads the text from it. A step starts
  when its heading is on screen and the run fails, with the text last seen, if it never appears.
* **Console.** QEMU's serial console is passed through to this process's standard output, so the host harness sees and
  scrubs it exactly as in the other steps (the guest forwards its journal there, which is where the installer helper's
  log lines show up).

The screen and the keyboard are the only ways in. Secrets (the passphrase) come from a file in the shared volume that
the harness wrote from its standard input, are typed and never printed; the screenshot of the page that shows the
recovery key is read in memory and not kept. The pure parts (key names, image encoding, text matching, the stage
runner) are unit-tested without QEMU; only ``main`` touches the system.
"""

from __future__ import annotations

import argparse
import json
import os
import socket
import struct
import subprocess
import sys
import tarfile
import threading
import time
import zlib
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import Path

try:  # imported by the tests as part of the package
    from tests.end_to_end import container_boot as _boot
    from tests.end_to_end import container_install as _install
except ImportError:  # run as a script in the container, where the harness directory is mounted flat and is sys.path[0]
    import container_boot as _boot  # type: ignore[no-redef]
    import container_install as _install  # type: ignore[no-redef]

WORK_DIR = _boot.WORK_DIR
MONITOR_SOCKET = WORK_DIR / "monitor.sock"
SCREEN_FILE = WORK_DIR / "screen.ppm"
SHOTS_DIR = _install.DISKS_DIR / "shots"
WIZARD_INPUT = _install.DISKS_DIR / "wizard.json"

# The live ISO's own boot words (container_boot.KERNEL_ARGS) without the flag that runs the self-check (which would
# power the guest off), with the guest's journal on the serial console: the installer helper's log lines are the proof
# that a request reached it. The kiosk is NOT masked: it is what is being driven.
WIZARD_KERNEL_ARGS = " ".join(
    [
        *(word for word in _boot.KERNEL_ARGS.split() if word != "pai.selfcheck=1"),
        "systemd.journald.forward_to_console=1",
    ]
)

# The kernel's name for the first virtio disk, which is what the install test's target disk is (container_install).
TARGET_DISK_NAME = "vda"

KEY_DELAY_S = 0.25  # between key presses: the emulated keyboard controller and the guest are slow
SCREEN_POLL_S = 6.0
MONITOR_CONNECT_TIMEOUT_S = 60.0
READING_TIMEOUT_S = 600.0  # of one picture; the longest seen took 106 s, on a computer that was short of memory
PROMPT = b"(qemu) "

# How the driver ends when the screen did not show what it had to. That says something about the system that was
# started; every other failing status says that the tools around it did not work.
STAGE_FAILED_EXIT_STATUS = 4

# ---------------------------------------------------------------------------------------------------------------- keys

_NAMED_KEYS = {" ": "spc", "-": "minus", "_": "shift-minus", ".": "dot", "\n": "ret", "\t": "tab"}


def key_for(character: str) -> str:
    """The monitor's name for the key that types ``character`` (letters, digits, space, '-', '_', '.' and newline)."""
    if len(character) != 1:
        raise ValueError("one character at a time")
    if character in _NAMED_KEYS:
        return _NAMED_KEYS[character]
    if "a" <= character <= "z" or "0" <= character <= "9":
        return character
    if "A" <= character <= "Z":
        return f"shift-{character.lower()}"
    raise ValueError("this character has no key in the test's keyboard map")


def keys_for_text(text: str) -> list[str]:
    return [key_for(character) for character in text]


# --------------------------------------------------------------------------------------------------------------- images


def parse_ppm(data: bytes) -> tuple[int, int, bytes]:
    """(width, height, RGB bytes) of a binary PPM (what ``screendump`` writes). Anything else is a ValueError."""
    fields: list[bytes] = []
    position = 0
    while len(fields) < 4:
        while position < len(data) and data[position : position + 1].isspace():
            position += 1
        start = position
        while position < len(data) and not data[position : position + 1].isspace():
            position += 1
        if start == position:
            raise ValueError("not a PPM image")
        fields.append(data[start:position])
    position += 1  # the single whitespace byte after the maximum value
    magic, width_text, height_text, maximum = fields
    if magic != b"P6" or maximum != b"255":
        raise ValueError("not an 8-bit binary PPM image")
    width, height = int(width_text), int(height_text)
    pixels = data[position : position + width * height * 3]
    if width < 1 or height < 1 or len(pixels) != width * height * 3:
        raise ValueError("the PPM image is cut short")
    return width, height, pixels


def png_bytes(width: int, height: int, rgb: bytes) -> bytes:
    """An RGB PNG of the pixels (filter 0 on every row): enough to keep a screenshot, with no imaging library."""

    def chunk(kind: bytes, payload: bytes) -> bytes:
        body = kind + payload
        return struct.pack(">I", len(payload)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)

    rows = b"".join(b"\x00" + rgb[row * width * 3 : (row + 1) * width * 3] for row in range(height))
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(rows, 6)) + chunk(b"IEND", b"")


def enlarge(width: int, height: int, rgb: bytes, factor: int = 2) -> tuple[int, int, bytes]:
    """The image ``factor`` times larger (each pixel repeated): text is read better when its letters are bigger."""
    rows = []
    for row in range(height):
        line = rgb[row * width * 3 : (row + 1) * width * 3]
        wide = b"".join(line[i : i + 3] * factor for i in range(0, len(line), 3))
        rows.extend([wide] * factor)
    return width * factor, height * factor, b"".join(rows)


def ppm_bytes(width: int, height: int, rgb: bytes) -> bytes:
    return f"P6\n{width} {height}\n255\n".encode("ascii") + rgb


# ------------------------------------------------------------------------------------------------------- text matching


def normalise(text: str) -> str:
    """Lower case, letters and digits only, one space between words: how a read screen and a phrase are compared."""
    return " ".join("".join(char if char.isalnum() else " " for char in text.lower()).split())


def phrase_present(screen_text: str, phrase: str, threshold: float = 0.82) -> bool:
    """Whether ``phrase`` is on the screen, allowing for the odd wrong letter an OCR makes (a similarity of at least
    ``threshold`` against some stretch of the screen's text, so a different sentence does not match)."""
    wanted, seen = normalise(phrase), normalise(screen_text)
    if not wanted:
        raise ValueError("an empty phrase is on every screen")
    if wanted in seen:
        return True
    width = len(wanted)
    for start in range(0, max(1, len(seen) - width + 1)):
        for length in (width - 2, width, width + 2):
            window = seen[start : start + length]
            if window and SequenceMatcher(None, wanted, window).ratio() >= threshold:
                return True
    return False


# ------------------------------------------------------------------------------------------------------- the guest


class HmpMonitor:
    """QEMU's human monitor on a Unix socket: one command, one reply (read up to the next prompt)."""

    def __init__(
        self,
        path: Path,
        *,
        connect_timeout_s: float = MONITOR_CONNECT_TIMEOUT_S,
        connection: socket.socket | None = None,
    ) -> None:
        if connection is not None:  # an already open connection (the unit tests', or one a caller made)
            self._socket = connection
            self._socket.settimeout(30)
            self._read_to_prompt()  # the greeting
            return
        deadline = time.monotonic() + connect_timeout_s
        while True:
            try:
                self._socket = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                self._socket.connect(str(path))
                break
            except OSError:
                self._socket.close()
                if time.monotonic() > deadline:
                    raise RuntimeError("the QEMU monitor did not come up") from None
                time.sleep(0.5)
        self._socket.settimeout(30)
        self._read_to_prompt()  # the greeting

    def _read_to_prompt(self) -> str:
        buffer = b""
        while not buffer.endswith(PROMPT):
            chunk = self._socket.recv(4096)
            if not chunk:
                raise RuntimeError("the QEMU monitor closed")
            buffer += chunk
        return buffer[: -len(PROMPT)].decode("utf-8", errors="replace")

    def command(self, line: str) -> str:
        try:
            self._socket.sendall(line.encode("utf-8") + b"\n")
            return self._read_to_prompt()
        except OSError:  # a reset or an abort on the way is the same as the end of the stream: it is gone
            raise RuntimeError("the QEMU monitor closed") from None

    def sendkey(self, key: str) -> None:
        self.command(f"sendkey {key}")

    def screendump(self, path: Path) -> None:
        reply = self.command(f"screendump {path}")
        if "rror" in reply:
            raise RuntimeError(f"the screen could not be dumped: {reply.strip()[:200]}")

    def quit(self) -> None:
        """Ask QEMU to exit. It closes the monitor as it goes, so there is no reply to wait for: the end of the
        stream is the answer."""
        try:
            self._socket.sendall(b"quit\n")
            while self._socket.recv(4096):
                pass
        except OSError:
            pass  # the connection was already gone: QEMU is exiting, which is what was asked for

    def close(self) -> None:
        self._socket.close()


def read_screen(monitor: HmpMonitor, *, run: Callable[[Sequence[str]], str] | None = None) -> tuple[str, bytes]:
    """(the text on the guest's screen, the screen as a PPM).

    The text is read four ways and the readings are joined, because no one mode reads every page: automatic layout
    and sparse text read a large heading (a forced single block did not when it had a focus frame), an enlarged copy
    read as one block gets the small print right, and the enlarged copy with its colours inverted reads the
    light-on-dark text of the unlock prompt (the guest's text console).
    """
    monitor.screendump(SCREEN_FILE)
    data = SCREEN_FILE.read_bytes()
    width, height, rgb = parse_ppm(data)
    execute = run or _tesseract

    def read(mode: int) -> str:
        return execute(["tesseract", SCREEN_FILE.as_posix(), "stdout", "--psm", str(mode), "-l", "eng"])

    readings = [read(3), read(11)]
    SCREEN_FILE.write_bytes(ppm_bytes(*enlarge(width, height, rgb)))
    readings.append(read(6))
    SCREEN_FILE.write_bytes(ppm_bytes(*enlarge(width, height, bytes(255 - value for value in rgb))))
    readings.append(read(6))
    return " ".join(readings), data


def _tesseract(argv: Sequence[str]) -> str:
    # One thread. With its usual four it needs three to eleven times the processor time for the same text (measured),
    # and took more of the computer than the guest it looks at.
    environment = {**os.environ, "OMP_THREAD_LIMIT": "1"}
    done = subprocess.run(  # noqa: S603
        list(argv), capture_output=True, text=True, check=False, timeout=READING_TIMEOUT_S, env=environment
    )
    if done.returncode != 0:
        raise RuntimeError(f"tesseract failed: {done.stderr.strip()[-200:]}")
    return done.stdout


# ------------------------------------------------------------------------------------------------------------ stages


class StageError(Exception):
    """A step of the wizard did not happen. The message says which, and what the screen showed (unless it must not)."""


@dataclass
class Driver:
    """What a stage may do: look at the screen, press keys, save a screenshot. Everything goes through callables, so the
    stage runner is tested with a scripted screen and a recorded keyboard."""

    screen: Callable[[], tuple[str, bytes]]
    press: Callable[[str], None]
    save: Callable[[str, bytes], None]
    sleep: Callable[[float], None] = time.sleep
    clock: Callable[[], float] = time.monotonic
    say: Callable[[str], None] = field(default=lambda text: print(text, flush=True))
    key_delay_s: float = KEY_DELAY_S
    poll_s: float = SCREEN_POLL_S

    def type(self, text: str) -> None:
        for key in keys_for_text(text):
            self.press(key)
            self.sleep(self.key_delay_s)

    def keys(self, *names: str) -> None:
        for name in names:
            self.press(name)
            self.sleep(self.key_delay_s)

    def wait_for(
        self, phrase: str, timeout_s: float, *, stage: str, sensitive: bool = False, unless: str = ""
    ) -> bytes:
        """Block until ``phrase`` is on screen and return that screenshot; StageError after ``timeout_s``, or as soon as
        ``unless`` is on screen: the text of a page after which ``phrase`` cannot come any more."""
        deadline = self.clock() + timeout_s
        seen = ""
        while True:
            seen, image = self.screen()
            if phrase_present(seen, phrase):
                return image
            if unless and phrase_present(seen, unless):
                self.save("failed", image)
                raise StageError(f"stage {stage}: {phrase!r} will not come; the screen shows: {normalise(seen)[:600]}")
            if self.clock() >= deadline:
                shown = (
                    "(not shown: it may hold a secret)" if sensitive else normalise(seen)[:400] or "(nothing readable)"
                )
                raise StageError(
                    f"stage {stage}: {phrase!r} never appeared within {timeout_s:.0f} s; the screen showed: {shown}"
                )
            self.sleep(self.poll_s)


# The first page of a machine that was just started: its whole boot, then the kiosk's start with all its limits.
FIRST_PAGE_TIMEOUT_S = 2400.0
FIRST_STEP_LABEL = "Checking the chosen disk"  # what the progress page calls the installer's first step
INSTALLATION_FAILED = "The last installation did not finish"  # said above the list of disks, with the reason after it
STEPS_VISIBLE_TIMEOUT_S = 180.0  # the encryption, which keeps every processor busy, takes about as long in the emulator


@dataclass(frozen=True)
class Stage:
    name: str
    heading: str  # the text that says the page for this stage is up
    act: Callable[[Driver], None]
    timeout_s: float = 600.0
    keep_screenshot: bool = True  # False for the page that shows the recovery key
    unless: str = ""  # the text of a page after which this one cannot come any more; that page must hold no secret


def run_stages(stages: Sequence[Stage], driver: Driver, prefix: str = "") -> None:
    for number, stage in enumerate(stages, start=1):
        driver.say(f"[pai-e2e] wizard: waiting for stage {stage.name!r} ({stage.heading!r})")
        image = driver.wait_for(
            stage.heading,
            stage.timeout_s,
            stage=stage.name,
            sensitive=not stage.keep_screenshot,
            unless=stage.unless,
        )
        if stage.keep_screenshot:
            driver.save(f"{prefix}{number:02d}-{stage.name}", image)
        driver.say(f"[pai-e2e] wizard: stage {stage.name!r} is on screen")
        stage.act(driver)
        driver.say(f"[pai-e2e] wizard: stage {stage.name!r} done")


def wizard_stages(
    username: str, passphrase: str, disk: str = TARGET_DISK_NAME, install_timeout_s: float = 5400.0
) -> list[Stage]:
    """What a person does in the wizard, one stage per page.

    Keyboard only: the browser starts each page at its heading, so the first Tab reaches the page's first control. A
    radio group is one stop, Enter in a text field submits its form, and a disabled button is skipped.
    """

    def choose_disk(driver: Driver) -> None:
        driver.wait_for("GiB", 300, stage="disk")  # the list of disks has arrived
        driver.keys("tab", "spc", "tab", "ret")  # the disk, then Continue

    def name_the_account(driver: Driver) -> None:
        driver.keys("tab")
        driver.type(username)
        driver.keys("ret")  # the computer name keeps the installer's default

    def choose_the_passphrase(driver: Driver) -> None:
        driver.keys("tab")
        driver.type(passphrase)
        driver.keys("tab")
        driver.type(passphrase)
        driver.keys("ret")

    def confirm(driver: Driver) -> None:
        driver.keys("tab")
        driver.type(disk)
        driver.keys("ret")  # "Erase the disk and install"

    def watch_it_run(driver: Driver) -> None:
        # The list of steps must be on the screen while the installer works, not only in the page: once the page knew it
        # and the screen still showed the first moment, because drawing it had to wait for the busy processor.
        image = driver.wait_for(FIRST_STEP_LABEL, STEPS_VISIBLE_TIMEOUT_S, stage="installing")
        driver.save("05b-installing-later", image)

    def keep_the_key(driver: Driver) -> None:
        driver.keys("tab", "ret")  # "Show the recovery key"
        driver.wait_for("written the recovery key down", 300, stage="key", sensitive=True)
        driver.keys("tab", "spc", "tab", "ret")  # the box, then Continue

    def restart(driver: Driver) -> None:
        driver.keys("tab", "ret")

    return [
        Stage("disk", "Choose the disk to install on", choose_disk, timeout_s=FIRST_PAGE_TIMEOUT_S),
        Stage("account", "Name the account and the computer", name_the_account),
        Stage("passphrase", "Choose the passphrase", choose_the_passphrase),
        Stage("review", "Check, then install", confirm),
        Stage("installing", "Installing", watch_it_run, timeout_s=300),
        Stage(
            "recovery-key",
            "Installed. Keep the recovery key.",
            keep_the_key,
            timeout_s=install_timeout_s,
            keep_screenshot=False,
            unless=INSTALLATION_FAILED,
        ),
        # Text only this page has. "Installed" alone is also in the recovery key page's heading, which would be found at
        # once, photographed and acted on while that page is still up.
        Stage("restart", "Remove the installation medium", restart, timeout_s=300),
    ]


def start_menu_stages(boot_timeout_s: float = FIRST_PAGE_TIMEOUT_S) -> list[Stage]:
    """What a person sees who starts the medium: its own menu, which waits for Enter, then the installer. The menu is
    ISOLINUX's under BIOS and GRUB's under UEFI; both offer the fail-safe mode as the second entry."""

    def choose_the_first_entry(driver: Driver) -> None:
        driver.keys("ret")

    def installer_is_up(driver: Driver) -> None:
        driver.wait_for("Backend connected", 300, stage="installer")

    return [
        Stage("menu", "fail-safe mode", choose_the_first_entry),
        Stage("installer", "Choose the disk to install on", installer_is_up, timeout_s=boot_timeout_s),
    ]


def installed_stages(
    passphrase: str, boot_timeout_s: float = FIRST_PAGE_TIMEOUT_S, *, with_models: bool = False
) -> list[Stage]:
    """What a person does at the first start of the installed system: type the passphrase at the unlock prompt (on the
    screen: the installed kernel line has no serial console, as a real one has none), then wait for the assistant.
    ``with_models``: the disc of models_disc.py is in the drive. The person brings a model in and talks to it.

    The installer's own page must not come up: an installed system has no helper, so nothing there can start an
    installation.
    """

    def assistant_is_up(driver: Driver) -> None:
        driver.wait_for("Backend connected", 300, stage="assistant")
        text, _ = driver.screen()
        if phrase_present(text, "Choose the disk to install on"):
            raise StageError("stage assistant: the installed system shows the install wizard")
        if with_models:
            driver.keys("tab", "ret")  # the button "Models"

    return [
        unlock_stage(passphrase, boot_timeout_s),
        Stage("assistant", "Choose a model to begin", assistant_is_up, timeout_s=boot_timeout_s),
        *(models_stages() if with_models else []),
    ]


def unlock_stage(passphrase: str, boot_timeout_s: float) -> Stage:
    def unlock(driver: Driver) -> None:
        driver.type(passphrase)
        driver.keys("ret")

    return Stage("unlock", "unlock disk cryptroot", unlock, timeout_s=boot_timeout_s, keep_screenshot=False)


FIRST_QUESTION, SECOND_QUESTION = "what is a toy", "good morning"
ANSWER = "Hello, I am the toy model."  # whatever it is asked (model_runtime/tests/toy_model.py)


def ask(question: str) -> Callable[[Driver], None]:
    """Type into the message box, which has the focus as soon as something can be written, and wait for the answer."""

    def act(driver: Driver) -> None:
        driver.type(question)
        driver.keys("ret")
        driver.wait_for(ANSWER, 600, stage="answer")

    return act


def models_stages() -> list[Stage]:
    """On the page of the models: what must not come in does not, a good model does. Then the person uses it and asks it
    something.

    Keyboard only. A page and a note that replaces something take the focus, so the next Tab leads to the next control.
    """

    def bring_in_the_damaged_one(driver: Driver) -> None:
        text, _ = driver.screen()
        if not phrase_present(text, "This is not a model file"):
            raise StageError("stage models: the letter on the disc is not called one")
        driver.keys("tab", "ret")  # the first model that has a button

    def bring_in_the_good_one(driver: Driver) -> None:
        driver.keys("tab", "tab", "ret")  # past the damaged one, which could be tried again

    def use_it(driver: Driver) -> None:
        driver.keys("tab", "ret")

    def go_back(driver: Driver) -> None:
        # Past its checksum, the damaged model on the disc and the search field, to the button "Back".
        driver.keys("tab", "tab", "tab", "tab", "ret")

    return [
        Stage("models", "There is not enough room on the disk", bring_in_the_damaged_one),
        Stage("damaged", "Bad model was not brought in. The file is damaged", bring_in_the_good_one),
        Stage("brought-in", "Its checksum matches the one on the disc", use_it),
        Stage("in-use", "In use. To delete it, stop using it first", go_back),
        Stage("talk", "Talk to Toy model", ask(FIRST_QUESTION)),
        Stage("answer", ANSWER, lambda _driver: None),
    ]


def stages_after_a_restart(passphrase: str, boot_timeout_s: float = FIRST_PAGE_TIMEOUT_S) -> list[Stage]:
    """The next start of the same system, without the disc: the model is loaded again by itself and answers, and the
    conversation of before is still there."""

    def ask_and_look_back(driver: Driver) -> None:
        ask(SECOND_QUESTION)(driver)
        driver.wait_for("Message the assistant", 300, stage="answer")  # the answer has ended, so the box is empty again
        driver.keys("tab", "tab", "ret")  # past "Models" to "Earlier conversations"

    return [
        unlock_stage(passphrase, boot_timeout_s),
        Stage("talk", "Talk to Toy model", ask_and_look_back, timeout_s=boot_timeout_s),
        Stage("earlier", FIRST_QUESTION, lambda _driver: None),
    ]


# ------------------------------------------------------------------------------------------------------------- the run


def wizard_command(*, kernel: Path, initrd: Path, iso: Path, memory_mib: int, cpus: int) -> list[str]:
    """QEMU for the wizard boot: the live ISO and the blank target disk, the monitor on a socket."""
    return _boot.qemu_command(
        kernel=kernel,
        initrd=initrd,
        iso=iso,
        memory_mib=memory_mib,
        cpus=cpus,
        kernel_args=WIZARD_KERNEL_ARGS,
        extra_args=_install.target_drive_options(_install.TARGET_IMAGE),
        monitor=f"unix:{MONITOR_SOCKET},server,nowait",
    )


def _pass_console_through(process: subprocess.Popen[bytes]) -> threading.Thread:
    def copy() -> None:
        assert process.stdout is not None  # stdout=PIPE below
        for chunk in iter(lambda: process.stdout.read1(4096), b""):  # type: ignore[union-attr]
            sys.stdout.buffer.write(chunk)
            sys.stdout.buffer.flush()

    thread = threading.Thread(target=copy, name="console", daemon=True)
    thread.start()
    return thread


def failed(label: str, error: Exception) -> int:
    """Says on the console what went wrong, and gives the exit status for it."""
    print(f"[pai-e2e] {label}: ERROR: {error}", flush=True)
    return STAGE_FAILED_EXIT_STATUS if isinstance(error, StageError) else 1


def run_wizard(args: argparse.Namespace) -> int:
    settings = json.loads(WIZARD_INPUT.read_text(encoding="utf-8"))
    boot_files = _boot.select_boot_files(_boot.list_iso_files(args.iso))
    kernel, initrd = WORK_DIR / "kernel", WORK_DIR / "initrd"
    _boot.extract_iso_file(args.iso, boot_files.kernel, kernel)
    _boot.extract_iso_file(args.iso, boot_files.initrd, initrd)
    SHOTS_DIR.mkdir(parents=True, exist_ok=True)
    command = wizard_command(kernel=kernel, initrd=initrd, iso=args.iso, memory_mib=args.memory_mib, cpus=args.cpus)
    print(f"[pai-e2e] wizard: starting QEMU (monitor on {MONITOR_SOCKET})", flush=True)
    process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)  # noqa: S603
    console = _pass_console_through(process)
    try:
        monitor = HmpMonitor(MONITOR_SOCKET)

        def save(name: str, ppm: bytes) -> None:
            width, height, rgb = parse_ppm(ppm)
            (SHOTS_DIR / f"{name}.png").write_bytes(png_bytes(width, height, rgb))

        driver = Driver(screen=lambda: read_screen(monitor), press=monitor.sendkey, save=save)
        stages = wizard_stages(settings["username"], settings["passphrase"], install_timeout_s=args.install_timeout)
        if args.stop_after:  # a debugging aid: walk the first pages only (never past the page that starts the install)
            names = [stage.name for stage in stages]
            if args.stop_after not in names[:-4]:
                raise ValueError(f"--stop-after takes one of {names[:-4]}")
            stages = stages[: names.index(args.stop_after) + 1]
        run_stages(stages, driver)
        if args.stop_after:
            driver.sleep(30)
            driver.save("99-after-stop", driver.screen()[1])  # what the last typed key led to
            print(f"[pai-e2e] wizard: stopped after {args.stop_after!r} as asked", flush=True)
            return 0
        print("[pai-e2e] wizard: every stage done; waiting for the guest to restart", flush=True)
        try:
            process.wait(timeout=300)
        except subprocess.TimeoutExpired:
            raise StageError("the guest did not restart after 'Restart now'") from None
        console.join(10)
        print("[pai-e2e] wizard: done", flush=True)
        return 0
    except (StageError, RuntimeError, OSError, ValueError) as error:
        return failed("wizard", error)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()


def drive_to_the_last_page(label: str, command: Sequence[str], stages: Sequence[Stage]) -> int:
    """Starts QEMU, walks `stages` on its screen, and switches it off. `label` names the run on the console and in the
    names of its pictures."""
    SHOTS_DIR.mkdir(parents=True, exist_ok=True)
    print(f"[pai-e2e] {label}: starting QEMU (monitor on {MONITOR_SOCKET})", flush=True)
    process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)  # noqa: S603
    console = _pass_console_through(process)
    try:
        monitor = HmpMonitor(MONITOR_SOCKET)

        def save(name: str, ppm: bytes) -> None:
            width, height, rgb = parse_ppm(ppm)
            (SHOTS_DIR / f"{label}-{name}.png").write_bytes(png_bytes(width, height, rgb))

        run_stages(stages, Driver(screen=lambda: read_screen(monitor), press=monitor.sendkey, save=save))
        monitor.quit()
        process.wait(timeout=60)
        console.join(10)
        print(f"[pai-e2e] {label}: done", flush=True)
        return 0
    except (StageError, RuntimeError, OSError, ValueError, subprocess.TimeoutExpired) as error:
        return failed(label, error)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()


MONITOR_OPTION = f"unix:{MONITOR_SOCKET},server,nowait"


def run_installed(args: argparse.Namespace) -> int:
    """Boots the installed disk through its own GRUB and types the passphrase at the unlock prompt it shows. With a disc
    in the drive it goes on to the page of the models."""
    settings = json.loads(WIZARD_INPUT.read_text(encoding="utf-8"))
    command = _install.disk_boot_command(
        memory_mib=args.memory_mib, cpus=args.cpus, firmware=None, monitor=MONITOR_OPTION, disc=args.disc
    )
    if args.again:
        return drive_to_the_last_page(
            "again", command, stages_after_a_restart(settings["passphrase"], args.boot_timeout)
        )
    stages = installed_stages(settings["passphrase"], args.boot_timeout, with_models=args.disc is not None)
    return drive_to_the_last_page("installed", command, stages)


def run_start_menu(args: argparse.Namespace) -> int:
    """Starts the ISO from the optical drive through its own boot loader, and chooses what its menu offers first."""
    firmware, variables = _install.prepare_firmware(args.firmware)
    command = _install.medium_boot_command(
        iso=args.iso,
        memory_mib=args.memory_mib,
        cpus=args.cpus,
        firmware=firmware,
        variables=variables,
        monitor=MONITOR_OPTION,
    )
    return drive_to_the_last_page("start-menu", command, start_menu_stages(args.boot_timeout))


def look(args: argparse.Namespace) -> int:
    """Debugging aid: boot, wait ``--seconds``, print what the screen shows and keep its picture."""
    boot_files = _boot.select_boot_files(_boot.list_iso_files(args.iso))
    kernel, initrd = WORK_DIR / "kernel", WORK_DIR / "initrd"
    _boot.extract_iso_file(args.iso, boot_files.kernel, kernel)
    _boot.extract_iso_file(args.iso, boot_files.initrd, initrd)
    SHOTS_DIR.mkdir(parents=True, exist_ok=True)
    command = wizard_command(kernel=kernel, initrd=initrd, iso=args.iso, memory_mib=args.memory_mib, cpus=args.cpus)
    process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)  # noqa: S603
    _pass_console_through(process)
    try:
        monitor = HmpMonitor(MONITOR_SOCKET)
        time.sleep(args.seconds)
        text, ppm = read_screen(monitor)
        width, height, rgb = parse_ppm(ppm)
        (SHOTS_DIR / "look.png").write_bytes(png_bytes(width, height, rgb))
        print(f"[pai-e2e] look: {width}x{height}; the screen reads: {normalise(text)[:600]!r}", flush=True)
        return 0
    finally:
        process.kill()
        process.wait()


MAX_INPUT_BYTES = 4096
BYTES_PER_GIB = 1024**3


def prepare(disk_gib: int) -> int:
    """Writes what the run types (from standard input, never argv) and creates the blank target disk."""
    raw = sys.stdin.buffer.read(MAX_INPUT_BYTES + 1)
    try:
        settings = json.loads(raw)
        if len(raw) > MAX_INPUT_BYTES or not all(
            isinstance(settings.get(key), str) for key in ("username", "passphrase")
        ):
            raise ValueError
        keys_for_text(settings["username"] + settings["passphrase"])  # every character can be typed
    except (ValueError, AttributeError):
        print(
            "[pai-e2e] ERROR: the input is not a username and passphrase the test can type", file=sys.stderr, flush=True
        )
        return 2
    WIZARD_INPUT.unlink(missing_ok=True)
    descriptor = os.open(WIZARD_INPUT, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        json.dump({"username": settings["username"], "passphrase": settings["passphrase"]}, handle)
    _install.create_sparse_disk(_install.TARGET_IMAGE, disk_gib * BYTES_PER_GIB)
    print(f"[pai-e2e] wizard input and target disk {_install.TARGET_IMAGE} ready", flush=True)
    return 0


def export_shots() -> int:
    """The screenshots as a tar stream on standard output, for the host to keep."""
    with tarfile.open(fileobj=sys.stdout.buffer, mode="w|") as archive:
        for path in sorted(SHOTS_DIR.glob("*.png")):
            archive.add(path, arcname=path.name)
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Drive the install wizard of a live ISO under QEMU.")
    modes = parser.add_subparsers(dest="mode", required=True)
    for name in ("run", "look", "start-menu"):
        mode = modes.add_parser(name)
        mode.add_argument("iso", type=Path)
        mode.add_argument("--memory-mib", type=int, required=True)
        mode.add_argument("--cpus", type=int, required=True)
    modes.choices["run"].add_argument("--install-timeout", type=float, default=5400.0)
    modes.choices["run"].add_argument("--stop-after", default="", help="debugging: stop after this stage")
    modes.choices["look"].add_argument("--seconds", type=float, default=240.0)
    modes.choices["start-menu"].add_argument("--firmware", choices=("bios", "uefi"), required=True)
    modes.choices["start-menu"].add_argument("--boot-timeout", type=float, default=FIRST_PAGE_TIMEOUT_S)
    installed = modes.add_parser("boot-installed")
    installed.add_argument("--memory-mib", type=int, required=True)
    installed.add_argument("--cpus", type=int, required=True)
    installed.add_argument("--boot-timeout", type=float, default=FIRST_PAGE_TIMEOUT_S)
    installed.add_argument("--disc", type=Path, help="the image of a disc with models for the drive")
    installed.add_argument("--again", action="store_true", help="the start after the one with the disc")
    modes.add_parser("prepare").add_argument("--disk-gib", type=int, required=True)
    modes.add_parser("export-shots")
    args = parser.parse_args(argv)
    if args.mode == "prepare":
        return prepare(args.disk_gib)
    if args.mode == "export-shots":
        return export_shots()
    if args.mode == "boot-installed":
        return run_installed(args)
    if args.mode == "start-menu":
        return run_start_menu(args)
    return run_wizard(args) if args.mode == "run" else look(args)


if __name__ == "__main__":
    sys.exit(main())
