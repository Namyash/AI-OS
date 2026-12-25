"""The hypervisor kit: the generated VMware file turns every host-to-guest channel off and is a well-formed .vmx."""

from __future__ import annotations

import importlib.util
import re
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "vm" / "make_vmx.py"
_spec = importlib.util.spec_from_file_location("make_vmx", SCRIPT)
assert _spec is not None and _spec.loader is not None
make_vmx = importlib.util.module_from_spec(_spec)
sys.modules["make_vmx"] = make_vmx  # dataclasses look their module up here
_spec.loader.exec_module(make_vmx)

CONFIG = make_vmx.VmxConfig(iso="C:/isos/pai.iso")


def parse(text: str) -> dict[str, str]:
    """A .vmx as VMware reads it: `key = "value"` lines; a line starting with # is a comment and nothing else is."""
    values: dict[str, str] = {}
    for line in text.splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        match = re.fullmatch(r'([A-Za-z0-9_.:]+) = "([^"]*)"', line)
        assert match, f'not a key = "value" line: {line!r}'
        assert match[1] not in values, f"{match[1]} is set twice"
        values[match[1]] = match[2]
    return values


def test_every_host_to_guest_channel_is_closed() -> None:
    values = parse(make_vmx.render_vmx(CONFIG))
    for key, value, _meaning in make_vmx.ISOLATION:
        assert values[key] == value, key


def test_the_channels_the_documentation_names_are_in_the_list() -> None:
    keys = {key for key, _, _ in make_vmx.ISOLATION}
    assert {
        "isolation.tools.copy.disable",
        "isolation.tools.paste.disable",
        "isolation.tools.dnd.disable",
        "isolation.tools.hgfs.disable",
        "sharedFolder.maxNum",
        "suspend.disabled",
        "snapshot.disabled",
    } <= keys


def test_the_hardware_is_what_was_asked_for() -> None:
    values = parse(
        make_vmx.render_vmx(make_vmx.VmxConfig(iso="/i.iso", name="my pai", memory_mib=6144, cpus=2, firmware="efi"))
    )
    assert (values["displayName"], values["memsize"], values["numvcpus"], values["firmware"]) == (
        "my pai",
        "6144",
        "2",
        "efi",
    )
    assert values["sata0:1.fileName"] == "/i.iso" and values["sata0:1.deviceType"] == "cdrom-image"
    assert values["sata0:0.fileName"] == "pai-disk.vmdk"


def test_the_machine_has_a_network_card_by_default_and_none_when_asked() -> None:
    assert parse(make_vmx.render_vmx(CONFIG))["ethernet0.connectionType"] == "nat"
    assert parse(make_vmx.render_vmx(make_vmx.VmxConfig(iso="/i.iso", network="none")))["ethernet0.present"] == "FALSE"


def test_a_serial_console_is_added_only_when_asked() -> None:
    assert not any(key.startswith("serial") for key in parse(make_vmx.render_vmx(CONFIG)))
    values = parse(make_vmx.render_vmx(make_vmx.VmxConfig(iso="/i.iso", serial_file="C:/out/pai-serial.log")))
    assert values["serial0.fileType"] == "file" and values["serial0.fileName"] == "C:/out/pai-serial.log"


def test_the_file_is_plain_ascii_with_unix_line_ends_and_no_trailing_comments() -> None:
    text = make_vmx.render_vmx(CONFIG)
    text.encode("ascii")
    assert "\r" not in text and text.endswith("\n")
    assert not any(" #" in line for line in text.splitlines() if not line.startswith("#"))


@pytest.mark.parametrize(
    "overrides",
    [
        {"iso": 'C:/a"b.iso'},
        {"iso": "C:/a\nb.iso"},
        {"iso": ""},
        {"name": "bad/name"},
        {"name": ""},
        {"disk_file": 'x".vmdk'},
        {"serial_file": 'x"\nsound.present = "TRUE'},
        {"firmware": "uefi"},
        {"network": "bridged"},
        {"memory_mib": 1024},
        {"memory_mib": 8191},
        {"cpus": 0},
    ],
)
def test_a_value_that_would_change_the_files_meaning_is_refused(overrides: dict[str, object]) -> None:
    kwargs = {"iso": "/i.iso", **overrides}
    with pytest.raises(make_vmx.VmxError):
        make_vmx.render_vmx(make_vmx.VmxConfig(**kwargs))  # type: ignore[arg-type]


def test_a_refused_value_cannot_smuggle_a_setting_in_through_a_path() -> None:
    with pytest.raises(make_vmx.VmxError):
        make_vmx.render_vmx(make_vmx.VmxConfig(iso='/i.iso"\nisolation.tools.copy.disable = "FALSE'))


def test_the_sign_vmware_uses_for_escapes_is_written_as_itself() -> None:
    """``|22`` in a .vmx is a quote: left alone, a path could end its own value and start another setting."""
    text = make_vmx.render_vmx(make_vmx.VmxConfig(iso="/isos/a|22b|0Ac.iso"))
    assert parse(text)["sata0:1.fileName"] == "/isos/a|7C22b|7C0Ac.iso"


def run_script(*arguments: str) -> subprocess.CompletedProcess[str]:
    command = [sys.executable, str(SCRIPT), *arguments]
    return subprocess.run(command, capture_output=True, text=True, check=False)  # noqa: S603 - this repository's script


def test_the_command_writes_the_file_to_standard_output_and_refuses_bad_input_with_status_2() -> None:
    good = run_script("--iso", "/i.iso")
    assert good.returncode == 0 and parse(good.stdout)["numvcpus"] == "4"
    bad = run_script("--iso", "/i.iso", "--cpus", "0")
    assert bad.returncode == 2 and bad.stdout == "" and "cpus" in bad.stderr


def test_the_file_is_written_as_the_utf8_it_says_it_is_even_for_a_path_with_other_letters(tmp_path: Path) -> None:
    target = tmp_path / "pai.vmx"
    done = run_script("--iso", "/isos/\u0394\u03bf\u03ba\u03b9\u03bc\u03ae.iso", "--output", str(target))
    assert done.returncode == 0 and done.stdout == "", done.stderr
    data = target.read_bytes()
    assert data.startswith(b'.encoding = "UTF-8"\n') and b"\r" not in data
    assert parse(data.decode("utf-8"))["sata0:1.fileName"] == "/isos/\u0394\u03bf\u03ba\u03b9\u03bc\u03ae.iso"


def test_an_existing_machine_file_is_never_overwritten(tmp_path: Path) -> None:
    target = tmp_path / "pai.vmx"
    target.write_text("a machine that has been started", encoding="utf-8")
    done = run_script("--iso", "/i.iso", "--output", str(target))
    assert done.returncode == 2 and "already exists" in done.stderr
    assert target.read_text(encoding="utf-8") == "a machine that has been started"


def test_a_folder_that_does_not_exist_is_reported(tmp_path: Path) -> None:
    done = run_script("--iso", "/i.iso", "--output", str(tmp_path / "absent" / "pai.vmx"))
    assert done.returncode == 2 and "cannot write" in done.stderr and "Traceback" not in done.stderr


def test_the_guide_does_not_tell_anybody_to_redirect_the_output() -> None:
    guide = (SCRIPT.parents[2] / "docs" / "installation" / "HYPERVISORS.md").read_text(encoding="utf-8")
    commands = [line for line in guide.splitlines() if line.startswith("python scripts/vm/make_vmx.py")]
    assert commands and all("--output" in line and ">" not in line for line in commands)
