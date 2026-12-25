"""Contracts of the install wizard: the helper's units, the socket path both sides name, and the two halves together.

The backend and the helper share no code (the backend must not import the privileged package), so what keeps them
honest is this file: the units match the backend's defaults and the engine's sandbox, and the real helper answers
the real backend routes end to end.
"""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

import pytest

from tests.security.test_systemd_units import Unit, parse_unit

REPO = Path(__file__).resolve().parents[2]
UNIT_DIR = REPO / "os" / "installer" / "rootfs" / "etc" / "systemd" / "system"
SOCKET_UNIT = UNIT_DIR / "pai-install-helper.socket"
SERVICE_UNIT = UNIT_DIR / "pai-install-helper.service"
AUTO_UNIT = UNIT_DIR / "pai-install-auto.service"
BACKEND_UNIT = REPO / "os" / "systemd" / "rootfs" / "etc" / "systemd" / "system" / "pai-backend.service"
HOOK = REPO / "os" / "installer" / "hooks" / "0400-enable-pai-installer.hook.chroot"


def sections(path: Path) -> dict[str, dict[str, list[str]]]:
    """``{section: {key: [values]}}`` of a unit file (the repository's linter only reads [Service])."""
    result: dict[str, dict[str, list[str]]] = {}
    current = ""
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith(("#", ";")):
            continue
        if line.startswith("[") and line.endswith("]"):
            current = line[1:-1]
            result.setdefault(current, {})
        elif "=" in line and current:
            key, _, value = line.partition("=")
            result[current].setdefault(key.strip(), []).append(value.strip())
    return result


def service(path: Path) -> Unit:
    return parse_unit(path.name, path.read_text(encoding="utf-8"))


# ------------------------------------------------------------------------------------------------ the units
def test_the_socket_is_where_the_backend_looks_for_it() -> None:
    from backend.core.config import DEFAULT_INSTALL_SOCKET

    assert sections(SOCKET_UNIT)["Socket"]["ListenStream"] == [DEFAULT_INSTALL_SOCKET.as_posix()]


def test_only_the_backends_account_may_connect_and_only_on_a_live_session_that_is_not_an_unattended_install() -> None:
    parsed = sections(SOCKET_UNIT)
    backend_user = sections(BACKEND_UNIT)["Service"]["User"][0]
    assert parsed["Socket"]["SocketUser"] == [backend_user]
    assert parsed["Socket"]["SocketMode"] == ["0600"], "no group or other access: the kiosk account shares the group"
    assert parsed["Socket"]["Accept"] == ["no"]
    assert parsed["Unit"]["ConditionKernelCommandLine"] == ["boot=live", "!pai.install=auto"]
    assert sections(SERVICE_UNIT)["Unit"]["ConditionKernelCommandLine"] == ["boot=live", "!pai.install=auto"]


def test_the_helper_answers_the_backends_account_and_not_the_kiosks() -> None:
    command = sections(SERVICE_UNIT)["Service"]["ExecStart"][0]
    backend_user = sections(BACKEND_UNIT)["Service"]["User"][0]
    allowed = [word for flag, word in zip(command.split(), command.split()[1:], strict=False) if flag == "--allow-user"]
    assert allowed == [backend_user]
    assert "pai-ui" not in command


def test_the_helper_is_started_by_its_socket_and_is_not_restarted_after_a_crash() -> None:
    parsed = sections(SERVICE_UNIT)
    assert parsed["Unit"]["Requires"] == ["pai-install-helper.socket"]
    assert parsed["Service"]["Restart"] == ["no"]
    assert parsed["Service"]["Type"] == ["simple"]
    assert "Install" not in parsed, "it starts on a connection, never at boot"


def test_the_helper_runs_the_module_that_exists_with_user_site_code_off() -> None:
    command = sections(SERVICE_UNIT)["Service"]["ExecStart"][0].split()
    assert command[:4] == ["/usr/bin/python3", "-s", "-m", "installer.helper"]
    assert (REPO / "installer" / "helper" / "__main__.py").is_file()


def test_the_helper_keeps_no_core_file_because_the_passphrase_passes_through_it() -> None:
    assert sections(SERVICE_UNIT)["Service"]["LimitCORE"] == ["0"]


SANDBOX_THAT_MUST_MATCH_THE_ENGINES = (
    "NoNewPrivileges",
    "CapabilityBoundingSet",
    "AmbientCapabilities",
    "ProtectSystem",
    "ProtectHome",
    "PrivateTmp",
    "PrivateDevices",
    "ProtectKernelTunables",
    "ProtectKernelModules",
    "ProtectProc",
    "ProcSubset",
    "RestrictNamespaces",
    "RestrictSUIDSGID",
    "MemoryDenyWriteExecute",
    "SystemCallFilter",
    "RestrictAddressFamilies",
    "IPAddressDeny",
    "ReadWritePaths",
    "RuntimeDirectory",
    "UMask",
)


@pytest.mark.parametrize("directive", SANDBOX_THAT_MUST_MATCH_THE_ENGINES)
def test_the_helper_has_the_sandbox_of_the_unit_that_runs_the_same_engine(directive: str) -> None:
    """The helper's child is the engine, and it inherits the helper's sandbox: a narrower one would fail the install, a
    wider one would be a second, unreviewed way to run the engine. ``pai-install-auto.service`` is the measured one."""
    helper, auto = sections(SERVICE_UNIT)["Service"], sections(AUTO_UNIT)["Service"]
    if directive == "ReadWritePaths":  # the auto unit also mounts its plan medium; the helper has none
        assert helper[directive] == ["/run/pai-install /mnt"]
        assert set(helper[directive][0].split()) <= set(auto[directive][0].split())
    elif directive == "RuntimeDirectory":
        assert helper[directive] == ["pai-install cryptsetup"]
        assert set(helper[directive][0].split()) <= set(auto[directive][0].split())
    else:
        assert helper[directive] == auto[directive]


def test_the_helper_is_justified_as_root_and_can_not_gain_privileges() -> None:
    unit = service(SERVICE_UNIT)
    assert unit.justifications.get("root-justified")
    assert unit.scalar("NoNewPrivileges") == "yes"


def test_the_hook_enables_the_socket_and_never_the_service() -> None:
    text = HOOK.read_text(encoding="utf-8")
    enable = next(line for line in text.splitlines() if line.startswith("systemctl enable"))
    assert "pai-install-helper.socket" in enable and "pai-install-helper.service" not in enable


# ------------------------------------------------------------------------------------------------ both halves together
def _loopback_helper(job: Any):
    from backend.core.install_helper import _interpret
    from installer.helper.protocol import Dispatcher

    dispatcher = Dispatcher(job)

    class Loopback:
        def call(self, op: str, **fields: object) -> dict[str, Any]:
            return _interpret(dispatcher.handle(json.dumps({"op": op, **fields}).encode()).rstrip(b"\n"))

    return Loopback()


@pytest.fixture
def wizard(tmp_path: Path):
    """The real backend routes in front of the real helper dispatcher, on the installer tests' fake machine."""
    pytest.importorskip("fastapi")
    from backend.api.app import create_app
    from backend.core.config import load_settings
    from backend.tests.api.support import PORT, client_for
    from installer.tests.fakes import FakeSystem
    from installer.tests.helper_support import FakeLauncher, make_job

    system, looked = FakeSystem.live_machine(), threading.Event()
    job, _, _ = make_job(system, FakeLauncher(system, gate=looked))
    settings = load_settings(
        {
            "PAI_PORT": str(PORT),
            "PAI_DATA_DIR": str(tmp_path / "state"),
            "PAI_TOKEN_FILE": str(tmp_path / "run" / "token"),
            "PAI_ENDPOINT_FILE": str(tmp_path / "run" / "endpoint"),
            "PAI_STATIC_DIR": str(tmp_path / "ui"),
            "PAI_INSTALL_SOCKET": str(tmp_path / "run" / "install.sock"),
        }
    )
    with client_for(create_app(settings, install_helper=_loopback_helper(job))) as client:
        token = settings.token_file.read_text(encoding="ascii")
        yield client, {"Authorization": f"Bearer {token}", "Origin": f"http://127.0.0.1:{PORT}"}, looked, system


def test_the_wizards_whole_flow_works_through_the_real_backend_and_the_real_helper(wizard) -> None:
    from installer.tests.helper_support import START_ARGUMENTS, wait_for
    from installer.tests.support import RECOVERY_TEXT

    client, headers, looked, system = wizard
    state = client.get("/v1/install/state", headers=headers).json()
    assert state["available"] is True and state["phase"] == "idle"

    disks = client.get("/v1/install/disks", headers=headers).json()["disks"]
    assert {disk["name"]: (disk["eligible"], disk["reason"]) for disk in disks} == {
        "sda": (True, None),
        "sdb": (False, "live-medium"),
    }

    started = client.post("/v1/install", headers=headers, json=START_ARGUMENTS)
    assert started.status_code == 202 and started.json()["phase"] == "running"
    looked.set()  # without this the fake engine may have finished before the answer is made up
    wait_for(
        lambda: client.get("/v1/install/state", headers=headers).json()["phase"] == "succeeded", "the installation"
    )
    finished = client.get("/v1/install/state", headers=headers).json()
    assert finished["recovery_key"] == "pending"
    assert [entry["state"] for entry in finished["progress"]] == ["done", "done", "done"]

    assert client.post("/v1/install/reboot", headers=headers).json()["error"]["code"] == "install_wrong_phase"
    assert client.post("/v1/install/recovery-key", headers=headers).json() == {"recovery_key": RECOVERY_TEXT}
    assert client.post("/v1/install/acknowledge", headers=headers).json()["recovery_key"] == "acknowledged"
    assert client.post("/v1/install/reboot", headers=headers).status_code == 202
    assert [call.argv for call in system.commands("systemctl")] == [["systemctl", "--no-block", "reboot"]]


@pytest.mark.parametrize(
    ("overrides", "reason"),
    [
        ({"confirm_name": "sdb"}, "confirmation-mismatch"),
        ({"disk": "sdb", "confirm_name": "sdb", "size_bytes": 8 * 1024**3}, "live-medium"),
        ({"username": "root"}, "invalid-input"),
        ({"passphrase": "too short"}, "invalid-input"),
    ],
)
def test_the_helpers_refusals_reach_the_browser_with_their_reason(wizard, overrides: dict, reason: str) -> None:
    from installer.tests.helper_support import START_ARGUMENTS
    from installer.tests.support import PASSPHRASE

    client, headers, _job, system = wizard
    response = client.post("/v1/install", headers=headers, json={**START_ARGUMENTS, **overrides})
    error = response.json()["error"]
    assert response.status_code == 422
    assert (error["code"], error["reason"]) == ("install_refused", reason)
    assert error["detail"] and PASSPHRASE not in json.dumps(error)
    assert not system.secret_files, "a refused start wrote nothing"
