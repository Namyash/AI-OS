"""Contracts of the model store: its units, the folder it shares with the engine, and both halves together.

The backend and the store share no code but the way of asking whether a model fits. What keeps them honest is this file:
the units match the settings of both, and the real store answers the real routes of the backend.
"""

from __future__ import annotations

import hashlib
import logging
from pathlib import Path
from typing import Any

import pytest

from helper_service.protocol import Dispatcher
from model_runtime.store import disc, drives
from model_runtime.store import service as store
from model_runtime.store.importer import Importer
from model_runtime.tests.store_support import TOY, Computer, wait_for
from tests.security.test_install_wizard import loopback, sections

REPO = Path(__file__).resolve().parents[2]
UNITS = REPO / "os" / "llm" / "rootfs" / "etc" / "systemd" / "system"
SOCKET, SERVICE, ENGINE = (
    sections(UNITS / f"pai-{name}") for name in ("models.socket", "models.service", "llm.service")
)
BACKEND = sections(REPO / "os" / "systemd" / "rootfs" / "etc" / "systemd" / "system" / "pai-backend.service")
ACCOUNTS = (REPO / "os" / "systemd" / "rootfs" / "usr" / "lib" / "sysusers.d" / "pai.conf").read_text(encoding="utf-8")
FOLDERS = (REPO / "os" / "llm" / "rootfs" / "usr" / "lib" / "tmpfiles.d" / "pai-models.conf").read_text(
    encoding="utf-8"
)
HOOK = (REPO / "os" / "llm" / "hooks" / "0500-enable-pai-llm.hook.chroot").read_text(encoding="utf-8")

# Seconds until a service that starts with the first question answers it, on a computer as slow as an emulated one.
SLOW_START = 40


def lines(text: str) -> list[list[str]]:
    return [line.split() for line in text.splitlines() if line.strip() and not line.startswith("#")]


# ------------------------------------------------------------------------------------------------ the units
def test_the_backend_looks_for_the_engine_where_it_answers() -> None:
    from backend.core.config import DEFAULT_ENGINE_SOCKET

    assert f"--host {DEFAULT_ENGINE_SOCKET.as_posix()} " in (UNITS / "pai-llm.service").read_text(encoding="utf-8")


def test_the_backend_looks_for_the_store_and_its_folder_where_they_are() -> None:
    from backend.core.config import DEFAULT_MODELS_DIR, DEFAULT_MODELS_SOCKET

    assert SOCKET["Socket"]["ListenStream"] == [DEFAULT_MODELS_SOCKET.as_posix()]
    assert store.MODELS_DIR == DEFAULT_MODELS_DIR


def test_only_the_backends_account_may_ask_the_store() -> None:
    backend_user = BACKEND["Service"]["User"][0]
    assert SOCKET["Socket"]["SocketUser"] == [backend_user]
    assert SOCKET["Socket"]["SocketMode"] == ["0600"], "no group: the window's account shares the backend's"
    command = SERVICE["Service"]["ExecStart"][0].split()
    assert command == ["/usr/bin/python3", "-s", "-m", "model_runtime.store", "--allow-user", backend_user]
    assert (REPO / "model_runtime" / "store" / "__main__.py").is_file()


def test_the_store_starts_with_the_first_request_and_is_not_restarted() -> None:
    assert SERVICE["Unit"]["Requires"] == ["pai-models.socket"]
    assert SERVICE["Service"]["Restart"] == ["no"]
    assert "Install" not in SERVICE
    enabled = next(line for line in HOOK.splitlines() if line.startswith("systemctl enable")).split()
    assert "pai-models.socket" in enabled and "pai-models.service" not in enabled


def test_an_answer_about_a_slow_disc_comes_before_the_backend_gives_up() -> None:
    from backend.core.helper import DEFAULT_TIMEOUT_SECONDS

    spin_up = 30  # what Linux gives a drive for one command (SR_TIMEOUT)
    looking = disc.PATIENCE + drives.PATIENCE
    assert SLOW_START + spin_up + looking + 10 <= DEFAULT_TIMEOUT_SECONDS, "10: for the last file it looks at"


def test_the_store_has_three_rights_and_no_others() -> None:
    """Disc drives, for reading, the finished downloads, and the folder of the models. All else is taken from it."""
    unit = SERVICE["Service"]
    assert (unit["SupplementaryGroups"], unit["DevicePolicy"], unit["DeviceAllow"]) == (
        ["cdrom"],
        ["closed"],
        ["block-sr r"],
    )
    assert unit["ProtectSystem"] == ["strict"] and "ReadWritePaths" not in unit
    writable = f"{store.MODELS_DIR.as_posix()} -{store.DOWNLOADS_DIR.as_posix()}"
    assert unit["BindPaths"] == [writable], "all it can write but for its own temporary files"
    assert unit["CapabilityBoundingSet"] == unit["AmbientCapabilities"] == [""]
    assert unit["PrivateNetwork"] == ["yes"] and unit["RestrictAddressFamilies"] == ["AF_UNIX"]
    empty = unit["TemporaryFileSystem"][0].split()
    assert empty == ["/run:ro,noexec", "/var:ro,noexec"], "there lie the connections and the data of the others"


def test_nobody_is_in_the_group_of_the_store_and_it_joins_none() -> None:
    entries = lines(ACCOUNTS)
    assert [entry[1] for entry in entries if entry[0] == "u"].count("pai-models") == 1
    assert not [entry for entry in entries if entry[0] == "m" and "pai-models" in entry]
    assert SERVICE["Service"]["User"] == SERVICE["Service"]["Group"] == ["pai-models"]


# ------------------------------------------------------------------------------------------------ the folder
def test_only_the_store_can_change_the_models_and_the_engine_reads_the_same_folder() -> None:
    ((kind, path, mode, owner, group, *_),) = lines(FOLDERS)
    assert (kind, path, owner) == ("d", store.MODELS_DIR.as_posix(), "pai-models")
    assert group == ENGINE["Service"]["Group"][0], (
        "the engine's group, whose other members are the backend and the check"
    )
    assert mode == "2750", "the group reads, and every new file belongs to it"
    assert ENGINE["Service"]["BindReadOnlyPaths"] == [path]
    assert f"--models-dir {path} " in (UNITS / "pai-llm.service").read_text(encoding="utf-8")


# ------------------------------------------------------------------------------------------------ both halves together
@pytest.fixture
def system(tmp_path: Path):
    """The real routes of the backend in front of the real store, on a computer made of files."""
    pytest.importorskip("fastapi")
    from backend.api.app import create_app
    from backend.core.config import load_settings
    from backend.tests.api.support import ORIGIN, PORT, client_for
    from backend.tests.settings_support import settings_environment

    computer, log = Computer(tmp_path), logging.getLogger("models")
    importer = Importer(computer.drives, computer.folder, computer.waiting, log)
    dispatcher = Dispatcher(store.operations(computer.drives, computer.folder, importer), log)
    settings = load_settings(settings_environment(tmp_path, PAI_PORT=str(PORT)))
    with client_for(create_app(settings, models_helper=loopback(dispatcher))) as client:
        token = settings.token_file.read_text(encoding="ascii")
        client.headers.update({"Authorization": f"Bearer {token}", "Origin": ORIGIN})
        yield client, computer


def test_a_model_comes_in_from_a_disc_is_listed_and_deleted_again(system: Any) -> None:
    client, computer = system
    assert client.get("/v1/models").json()["models"] == []
    computer.insert({"toy.gguf": TOY, "letter.gguf": b"Dear Sir"})
    (disc,) = client.get("/v1/models/discs").json()["discs"]
    assert {model["path"]: (model["reason"], model["fit"]) for model in disc["models"]} == {
        "toy.gguf": (None, "fits"),
        "letter.gguf": ("not-a-model", None),
    }
    toy = next(model for model in disc["models"] if model["path"] == "toy.gguf")
    asked = {"drive": disc["drive"], "path": toy["path"], "size_bytes": toy["size_bytes"]}
    begun = client.post("/v1/models/import", json=asked)
    assert begun.status_code == 202, begun.json()
    wait_for(lambda: client.get("/v1/models").json()["importing"]["phase"] == "done", "the import")

    answer = client.get("/v1/models").json()
    (model,) = answer["models"]
    assert (model["file"], model["name"]) == ("toy.gguf", "Toy model")
    assert model["sha256"] == hashlib.sha256(TOY).hexdigest() and answer["importing"]["compared"] is True

    again = client.post("/v1/models/import", json=asked).json()["error"]
    assert (again["code"], again["reason"]) == ("model_refused", "already-there")
    assert client.delete("/v1/models/toy.gguf").status_code == 200
    assert client.get("/v1/models").json()["models"] == [] and computer.stored() == []
    assert client.delete("/v1/models/toy.gguf").status_code == 200, "the answer to the first time may have got lost"


def test_a_model_that_was_damaged_on_its_way_is_refused_with_the_reason(system: Any) -> None:
    client, computer = system
    computer.insert({"toy.gguf": TOY})
    computer.damage("toy.gguf")
    asked = {"drive": "sr0", "path": "toy.gguf", "size_bytes": len(TOY)}
    assert client.post("/v1/models/import", json=asked).status_code == 202
    wait_for(lambda: client.get("/v1/models").json()["importing"]["phase"] != "copying", "the end of it")
    answer = client.get("/v1/models").json()
    assert (answer["models"], answer["importing"]["phase"], answer["importing"]["reason"]) == ([], "failed", "checksum")


def test_an_import_can_be_stopped(system: Any) -> None:
    client, computer = system
    computer.insert({"toy.gguf": TOY})
    assert client.delete("/v1/models/import").json()["phase"] == "idle"
