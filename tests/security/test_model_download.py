"""Contracts of the service that fetches models from the internet: its gate in the firewall, its units and folders, who
may ask the resolver while the gate is open, and all halves together.

That the gate really opens and shuts, and who gets through it, is shown with the real firewall and the real systemd:
model_runtime/tests/integration/download_in_container.py. The rules of the firewall themselves: test_os_hardening.py.
"""

from __future__ import annotations

import ipaddress
import logging
import os
from pathlib import Path
from typing import Any

import pytest

from helper_service.protocol import Dispatcher
from model_runtime.downloads import service as downloads
from model_runtime.downloads.downloader import STOPPING
from model_runtime.downloads.hub import PATIENCE, Hub
from model_runtime.downloads.internet import is_outside
from model_runtime.store import service as store
from model_runtime.store.importer import Importer
from model_runtime.tests import downloads_support, store_support
from model_runtime.tests.store_support import wait_for
from model_runtime.tests.toy_model import toy_model
from tests.security.test_install_wizard import loopback, sections
from tests.security.test_model_store import SLOW_START
from tests.security.test_systemd_units import _runs_as_root, discover_units, parse_unit

REPO = Path(__file__).resolve().parents[2]
ROOTFS = REPO / "os" / "llm" / "rootfs"
UNITS = ROOTFS / "etc" / "systemd" / "system"
SOCKET, SERVICE, STORE = (
    sections(UNITS / name) for name in ("pai-download.socket", "pai-download.service", "pai-models.service")
)
UNIT = SERVICE["Service"]
BACKEND = sections(REPO / "os" / "systemd" / "rootfs" / "etc" / "systemd" / "system" / "pai-backend.service")
ACCOUNTS = (REPO / "os" / "systemd" / "rootfs" / "usr" / "lib" / "sysusers.d" / "pai.conf").read_text(encoding="utf-8")
FOLDERS = (ROOTFS / "usr" / "lib" / "tmpfiles.d" / "pai-download.conf").read_text(encoding="utf-8")
RESOLVER_SETTING = ROOTFS / "usr" / "lib" / "pai" / "download-resolv.conf"
HOOK = (REPO / "os" / "llm" / "hooks" / "0500-enable-pai-llm.hook.chroot").read_text(encoding="utf-8")
RESOLVER_FOLDER = "/run/systemd/resolve"


def lines(text: str) -> list[list[str]]:
    return [line.split() for line in text.splitlines() if line.strip() and not line.startswith("#")]


# ------------------------------------------------------------------------------------------------ the units
def test_the_backend_looks_for_the_service_and_its_note_where_they_are() -> None:
    from backend.core.config import DEFAULT_DOWNLOADS_SOCKET, DEFAULT_DOWNLOADS_STATE

    assert SOCKET["Socket"]["ListenStream"] == [DEFAULT_DOWNLOADS_SOCKET.as_posix()]
    assert downloads.STATE_DIR == DEFAULT_DOWNLOADS_STATE


def test_only_the_backends_account_may_ask_the_service() -> None:
    backend_user = BACKEND["Service"]["User"][0]
    assert SOCKET["Socket"]["SocketUser"] == [backend_user]
    assert SOCKET["Socket"]["SocketMode"] == ["0600"], "no group: the window's account shares the backend's"
    command = UNIT["ExecStart"][0].split()
    assert command == ["/usr/bin/python3", "-s", "-m", "model_runtime.downloads", "--allow-user", backend_user]
    assert (REPO / "model_runtime" / "downloads" / "__main__.py").is_file()


def test_it_starts_with_a_request_and_never_by_itself() -> None:
    """Whenever it starts the firewall opens. So neither the boot nor a crash may start it."""
    assert SERVICE["Unit"]["Requires"] == ["pai-download.socket"] and "Install" not in SERVICE
    assert UNIT["Restart"] == ["no"]
    enabled = next(line for line in HOOK.splitlines() if line.startswith("systemctl enable")).split()
    assert "pai-download.socket" in enabled and "pai-download.service" not in enabled


# ------------------------------------------------------------------------------------------------ the gate
def test_the_gate_is_opened_and_shut_by_systemd_and_by_nothing_else() -> None:
    empty = "flush set inet pai_filter download_gate"
    fill = "add element inet pai_filter download_gate { 53 timeout 25h, 443 timeout 25h }"
    assert UNIT["ExecStartPre"] == [f'+/usr/sbin/nft "{empty}; {fill}"']
    # Without a "-" in front: when it cannot be shut, the service counts as failed, and that can be seen.
    assert UNIT["ExecStopPost"] == [f'+/usr/sbin/nft "{empty}"']
    assert not {"ExecStartPost", "ExecStop", "ExecReload", "ExecCondition"} & set(UNIT)
    assert "nftables.service" in SERVICE["Unit"]["After"][0].split()


def test_the_gate_is_shut_from_outside_as_well_when_the_service_did_not_end_in_order() -> None:
    """Whoever kills everything that belongs to the service also kills the command that shuts the gate."""
    shut = sections(UNITS / "pai-download-shut.service")
    assert SERVICE["Unit"]["OnFailure"] == ["pai-download-shut.service"]
    after = [unit for value in SERVICE["Unit"]["After"] for unit in value.split()]
    assert "pai-download-shut.service" in after, "it must not shut the gate that the next start has just opened"
    assert shut["Service"]["ExecStart"] == [UNIT["ExecStopPost"][0].lstrip("+")], "the same command"
    assert shut["Service"]["Type"] == ["oneshot"] and "Install" not in shut
    assert shut["Service"]["CapabilityBoundingSet"] == ["CAP_NET_ADMIN"]
    assert shut["Service"]["RestrictAddressFamilies"] == ["AF_NETLINK"] and "PrivateNetwork" not in shut["Service"]


def test_the_gate_does_not_stand_open_for_longer_than_a_day_whatever_happens() -> None:
    assert UNIT["RuntimeMaxSec"] == ["24h"], "and after 25 hours the kernel takes the ports out of the gate by itself"
    assert int(UNIT["TimeoutStartSec"][0]) <= 60
    assert STOPPING < int(UNIT["TimeoutStopSec"][0]) <= 60, "enough to write down how far it is"


def test_an_answer_comes_before_the_backend_gives_up() -> None:
    from backend.core.helper import DEFAULT_TIMEOUT_SECONDS

    assert SLOW_START + max(PATIENCE, STOPPING) + 2 <= DEFAULT_TIMEOUT_SECONDS


# ------------------------------------------------------------------------------------------------ what it can reach
def test_it_can_reach_the_internet_and_the_resolver_and_nothing_else() -> None:
    assert UNIT["RestrictAddressFamilies"] == ["AF_INET AF_INET6"], "no connection to any service of this machine"
    assert UNIT["IPAddressAllow"] == ["127.0.0.53"]
    words = [word for value in UNIT["IPAddressDeny"] for word in value.split()]
    named = {"localhost": ["127.0.0.0/8", "::1/128"], "link-local": ["169.254.0.0/16", "fe80::/64"],
             "multicast": ["224.0.0.0/4", "ff00::/8"]}  # fmt: skip
    denied = [ipaddress.ip_network(part) for word in words for part in named.get(word, [word])]

    def is_denied(address: str) -> bool:
        found = ipaddress.ip_address(address)
        return any(found.version == network.version and found in network for network in denied)

    inside = (
        "127.0.0.1", "10.0.0.1", "172.16.0.1", "192.168.1.1", "169.254.1.1", "100.64.0.1", "198.18.0.1",
        "0.0.0.0", "224.0.0.1", "255.255.255.255",  # noqa: S104 - nobody listens there, it is an address like the others
        "::1", "fe80::1", "fc00::1", "fd00::1", "ff02::1", "64:ff9b::1",
    )  # fmt: skip
    outside = ("18.164.174.23", "8.8.8.8", "172.32.0.1", "2600:9000::1", "2a00::1", "3000::1")
    assert [address for address in inside if not is_denied(address)] == []
    assert [address for address in outside if is_denied(address) or not is_outside(address)] == []


def test_the_image_knows_who_may_vouch_for_a_host() -> None:
    """Without them every certificate is wrong, and it would look as if there was no connection."""
    packages = (REPO / "os/configuration/package-lists/pai-base.list.chroot").read_text(encoding="utf-8").splitlines()
    assert {"ca-certificates", "systemd-resolved"} <= set(packages)


def test_names_are_looked_up_by_the_resolver_of_this_machine_and_soon() -> None:
    setting = lines(RESOLVER_SETTING.read_text(encoding="utf-8"))
    assert setting == [["nameserver", UNIT["IPAddressAllow"][0]], ["options", "timeout:3", "attempts:2", "edns0"]]
    path = "/" + RESOLVER_SETTING.relative_to(ROOTFS).as_posix()
    assert UNIT["BindReadOnlyPaths"] == [f"{path}:/etc/resolv.conf"], "the image has an empty one"
    assert PATIENCE > 3 * 2


def test_it_has_two_folders_and_no_right() -> None:
    assert UNIT["ProtectSystem"] == ["strict"] and "ReadWritePaths" not in UNIT and "SupplementaryGroups" not in UNIT
    folders = [downloads.WAITING_DIR.as_posix(), downloads.STATE_DIR.as_posix()]
    assert UNIT["BindPaths"][0].split() == folders, "all it can write but for its own temporary files"
    assert UNIT["CapabilityBoundingSet"] == UNIT["AmbientCapabilities"] == [""]
    assert UNIT["TemporaryFileSystem"] == ["/run:ro,noexec /var:ro,noexec"], "there lies what belongs to the others"


def test_apart_from_the_network_it_is_locked_in_like_the_store() -> None:
    its_own = {
        "User", "Group", "ExecStart", "ExecStartPre", "ExecStopPost", "SyslogIdentifier", "RuntimeMaxSec",
        "TimeoutStartSec", "TimeoutStopSec", "BindPaths", "BindReadOnlyPaths", "RestrictAddressFamilies",
        "IPAddressDeny", "IPAddressAllow",
    }  # fmt: skip
    # What the store has because it reads discs, and because it needs no network.
    the_stores = {"SupplementaryGroups", "DevicePolicy", "DeviceAllow", "PrivateDevices", "PrivateNetwork"}
    ours = {name: value for name, value in UNIT.items() if name not in its_own | {"PrivateDevices"}}
    assert ours == {name: value for name, value in STORE["Service"].items() if name not in its_own | the_stores}
    assert UNIT["PrivateDevices"] == ["yes"]


# ------------------------------------------------------------------------------------------------ accounts and folders
def test_its_account_joins_no_group_and_only_the_backend_is_in_its_own() -> None:
    entries = lines(ACCOUNTS)
    assert UNIT["User"] == UNIT["Group"] == ["pai-download"]
    assert [entry[1] for entry in entries if entry[0] == "u"].count("pai-download") == 1
    members = [(entry[1], entry[2]) for entry in entries if entry[0] == "m" and "pai-download" in entry]
    assert members == [("pai", "pai-download")], "the backend reads the note, and nobody gets into the waiting folder"


def test_the_store_may_take_a_download_and_the_backend_may_only_read_the_note() -> None:
    waiting, note, resolver = lines(FOLDERS)
    assert waiting[:5] == ["d", downloads.WAITING_DIR.as_posix(), "2770", "pai-download", "pai-models"]
    assert waiting[4] == STORE["Service"]["Group"][0], "the store reads the file, and deletes it afterwards"
    assert note[:5] == ["d", downloads.STATE_DIR.as_posix(), "0750", "pai-download", "pai-download"]
    assert resolver[:3] == ["d", RESOLVER_FOLDER, "0755"]


# -------------------------------------------------------------------------------------------- who may ask the resolver
# While the gate is open the resolver sends out the names it is asked for, and a name can carry a message. Over the
# network and over the message bus nobody can ask it (test_os_hardening.py). Here is how each service of the image is
# kept from its private connection. A new service is not in this list, so the test fails until somebody has decided.
HIDDEN = "the folder of the connection is hidden from it"
EMPTY = "its /run is empty, so the connection is not there. Whoever loosens that lets it out as well"
ROOT = "it is root, which could open the gate by itself"
CHECK = "it only runs when the kernel command line asks for a check of the image, and reads nothing but the own disk"
KEPT_FROM_THE_RESOLVER = {
    "pai-backend.service": HIDDEN,
    "pai-kiosk.service": HIDDEN,
    "pai-selfcheck.service": HIDDEN,
    "pai-llm.service": EMPTY,
    "pai-models.service": EMPTY,
    "pai-download.service": EMPTY,
    "pai-download-shut.service": ROOT,
    "pai-install-auto.service": ROOT,
    "pai-install-helper.service": ROOT,
    "pai-selfcheck-crypt.service": CHECK,
}


def test_it_is_decided_for_every_service_how_it_is_kept_from_the_resolver() -> None:
    assert {path.name for path in discover_units()} == set(KEPT_FROM_THE_RESOLVER)


@pytest.mark.parametrize("path", discover_units(), ids=lambda path: path.name)
def test_no_service_can_reach_the_resolver_while_the_gate_is_open(path: Path) -> None:
    unit, how = sections(path), KEPT_FROM_THE_RESOLVER[path.name]
    settings = unit["Service"]
    binds = [*settings.get("BindPaths", []), *settings.get("BindReadOnlyPaths", [])]
    bound = [word for value in binds for word in value.split()]
    assert not [word for word in bound if word.lstrip("-").startswith("/run/systemd")], "that would bring it back"
    if how is HIDDEN:
        hidden = [word for value in settings["InaccessiblePaths"] for word in value.split()]
        assert f"-{RESOLVER_FOLDER}" in hidden
        # The "-" passes over a folder that is not there. So it has to be there before the service starts:
        # systemd-tmpfiles makes it, and the resolver itself starts before every ordinary service.
        after = {word for value in unit["Unit"]["After"] for word in value.split()}
        made_first = {"systemd-resolved.service", "systemd-tmpfiles-setup.service"}
        assert made_first <= after or "multi-user.target" in after
        assert "DefaultDependencies" not in unit["Unit"]
        assert ["d", RESOLVER_FOLDER] in [line[:2] for line in lines(FOLDERS)]
    elif how is EMPTY:
        assert "/run:ro,noexec" in settings["TemporaryFileSystem"][0].split()
    elif how is ROOT:
        assert _runs_as_root(parse_unit(path.name, path.read_text(encoding="utf-8")))
    else:
        assert unit["Unit"]["ConditionKernelCommandLine"] == ["pai.selfcheck=1"]


# ------------------------------------------------------------------------------------------------ all halves together
# The backend reads the note while the service replaces it.
on_linux = pytest.mark.skipif(os.name != "posix", reason="elsewhere a file that is being read cannot be replaced")


@pytest.fixture
def system(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """The real routes, the real download service with a made-up hub, and the real store, in folders of the test."""
    pytest.importorskip("fastapi")
    from backend.api.app import create_app
    from backend.core.config import load_settings
    from backend.llm import downloads as handing_over
    from backend.tests.api.support import ORIGIN, PORT, client_for
    from backend.tests.settings_support import settings_environment

    monkeypatch.setattr(handing_over, "LOOK_EVERY", 0.05)
    monkeypatch.setattr("model_runtime.downloads.state._is_running", lambda _folder: True)
    (tmp_path / "internet").mkdir()
    (tmp_path / "house").mkdir()
    internet, house = downloads_support.Computer(tmp_path / "internet"), store_support.Computer(tmp_path / "house")
    log = logging.getLogger("models")
    importer = Importer(house.drives, house.folder, internet.waiting, log)
    keeper = Dispatcher(store.operations(house.drives, house.folder, importer), log)
    downloader = internet.downloader()
    fetcher = Dispatcher(downloads.operations(Hub(internet.internet), downloader), log)
    paths = {"PAI_PORT": str(PORT), "PAI_DOWNLOADS_STATE": str(internet.notes), "PAI_MODELS_DIR": str(house.models)}
    settings = load_settings(settings_environment(tmp_path, **paths))
    app = create_app(settings, models_helper=loopback(keeper), downloads_helper=loopback(fetcher))
    with client_for(app) as client:
        token = settings.token_file.read_text(encoding="ascii")
        client.headers.update({"Authorization": f"Bearer {token}", "Origin": ORIGIN})
        yield client, internet, house
    internet.hub.close()


@on_linux
def test_a_model_comes_from_the_internet_into_the_list_without_anybody_doing_anything_more(system: Any) -> None:
    client, internet, house = system
    wanted = internet.publish(toy_model(), "Q4/Toy.gguf")
    (found,) = client.post("/v1/downloads/search", json={"words": "toy"}).json()["repositories"]
    there = client.post("/v1/downloads/files", json={"repository": found["id"]}).json()
    (file,) = there["files"]
    assert (file["file"], file["reason"]) == ("Q4/Toy.gguf", None)
    asked = {"repository": there["repository"], "revision": there["revision"]}
    asked |= {name: file[name] for name in ("file", "size_bytes", "sha256")}
    assert client.post("/v1/downloads", json=asked).status_code == 202
    wait_for(lambda: house.stored() == ["Toy.gguf"], "the model")
    wait_for(lambda: internet.here() == {}, "the end of the waiting file")
    (model,) = client.get("/v1/models").json()["models"]
    assert (model["file"], model["sha256"]) == ("Toy.gguf", wanted.sha256)
    end = client.get("/v1/models").json()["importing"]
    assert (end["phase"], end["compared"]) == ("done", True), "the store compares its own copy with the checksum again"
    assert client.get("/v1/downloads").json()["phase"] == "received"
    again = client.post("/v1/downloads", json=asked).json()["error"]
    assert (again["code"], again["reason"]) == ("download_refused", "already-there")


@on_linux
def test_what_is_no_model_does_not_come_into_the_list_and_the_page_hears_why(system: Any) -> None:
    client, internet, house = system
    wanted = internet.publish(b"GGUF" + bytes(500_000), "nonsense.gguf")
    asked = {"repository": wanted.repository, "revision": wanted.revision, "file": wanted.file}
    asked |= {"size_bytes": wanted.size_bytes, "sha256": wanted.sha256}
    assert client.post("/v1/downloads", json=asked).status_code == 202
    wait_for(lambda: client.get("/v1/downloads").json()["phase"] == "failed", "the word about it")
    end = client.get("/v1/downloads").json()
    assert end["reason"] not in (None, "no-connection") and end["message"].endswith(".")
    assert house.stored() == [] and internet.here() == {}
    assert client.delete("/v1/downloads").json()["phase"] == "failed", "nothing is left that could be deleted"
