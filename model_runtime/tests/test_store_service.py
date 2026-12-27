"""What the backend may ask the store for, and how the store is started."""

from __future__ import annotations

import hashlib
import logging
import runpy
import sys
from pathlib import Path
from typing import Any

import pytest

from helper_service import errors
from helper_service.protocol import Dispatcher
from helper_service.tests.support import answer, request
from model_runtime.store import service
from model_runtime.store.importer import COPYING, Importer
from model_runtime.store.service import EXIT_REFUSED_ROOT, main, operations
from model_runtime.tests.store_support import TOY, Computer, wait_for


@pytest.fixture
def computer(tmp_path: Path) -> Computer:
    return Computer(tmp_path)


@pytest.fixture
def store(computer: Computer) -> Dispatcher:
    log = logging.getLogger("models")
    importer = Importer(computer.drives, computer.folder, computer.waiting, log)
    return Dispatcher(operations(computer.drives, computer.folder, importer), log)


def result(store: Dispatcher, op: str, **fields: Any) -> Any:
    reply = answer(store, request(op, **fields))
    assert reply["ok"] is True, reply
    return reply["result"]


def refused(store: Dispatcher, op: str, **fields: Any) -> tuple[str, str | None]:
    error = answer(store, request(op, **fields))["error"]
    return error["code"], error.get("reason")


def test_the_way_of_a_model_from_the_disc_into_the_folder_and_out_again(computer: Computer, store: Dispatcher) -> None:
    computer.insert({"toy.gguf": TOY})
    (disc,) = result(store, "discs")["discs"]
    (model,) = disc["models"]
    begun = result(store, "import", drive=disc["drive"], path=model["path"], size_bytes=model["size_bytes"])
    assert begun["phase"] in {COPYING, "done"} and begun["file"] == "toy.gguf"
    wait_for(lambda: result(store, "state")["phase"] == "done", "the import")
    assert computer.stored() == ["toy.gguf"]
    assert result(store, "discs")["discs"][0]["models"][0]["reason"] == "already-there"
    assert result(store, "cancel")["phase"] == "done"

    assert result(store, "delete", file="toy.gguf") == {}
    assert computer.stored() == []
    assert result(store, "delete", file="toy.gguf") == {}, "the answer to the first time may have got lost"


def test_the_question_that_comes_every_second_does_not_fill_the_log(
    store: Dispatcher, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.INFO):
        result(store, "state")
        result(store, "discs")
    assert [record.getMessage() for record in caplog.records] == ["operation discs done"]


def test_a_finished_download_is_taken_over(computer: Computer, store: Dispatcher) -> None:
    (computer.waiting / "toy.gguf").write_bytes(TOY)
    begun = result(store, "take", file="toy.gguf", sha256=hashlib.sha256(TOY).hexdigest())
    assert begun["phase"] in {COPYING, "done"} and begun["name"] == "Toy model"
    wait_for(lambda: result(store, "state")["phase"] == "done", "the end of it")
    for fields in ({"file": "../toy.gguf", "sha256": None}, {"file": "toy.gguf", "sha256": "x"}, {"file": "toy.gguf"}):
        assert refused(store, "take", **fields)[0] == errors.BAD_REQUEST


def test_the_store_does_six_things_and_nothing_else(computer: Computer, store: Dispatcher) -> None:
    assert set(store._operations) == {"discs", "import", "take", "state", "cancel", "delete"}


@pytest.mark.parametrize(
    "changed",
    [
        {"drive": "../sda"},
        {"drive": "sda"},
        {"drive": "sr0/../sda"},
        {"drive": "sr0\n"},
        {"drive": 0},
        {"path": 7},
        {"path": "x" * 5000},
        {"size_bytes": -1},
        {"size_bytes": "1"},
    ],
)
def test_the_fields_of_an_import_are_checked_before_anything_looks_at_them(
    store: Dispatcher, changed: dict[str, Any]
) -> None:
    fields = {"drive": "sr0", "path": "toy.gguf", "size_bytes": 1, **changed}
    assert refused(store, "import", **fields) == (errors.BAD_REQUEST, None)


@pytest.mark.parametrize("file", ["../secret.gguf", "/etc/passwd", ".incoming", "secret", "a/b.gguf"])
def test_only_models_can_be_deleted(computer: Computer, store: Dispatcher, file: str) -> None:
    (computer.base / "secret.gguf").write_bytes(b"x")
    (computer.models / "secret").write_bytes(b"x")
    assert refused(store, "delete", file=file) == (errors.BAD_REQUEST, None)
    assert (computer.base / "secret.gguf").exists() and computer.stored() == ["secret"]


# ---------------------------------------------------------------------------------------------- the start
class Listener:
    def close(self) -> None: ...


def test_it_serves_the_accounts_it_is_started_for(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(service, "MODELS_DIR", tmp_path)
    seen: list[Any] = []

    def serve(_listener: Any, dispatcher: Dispatcher, policy: Any) -> None:
        seen.append((result(dispatcher, "state")["phase"], policy.allowed_uids))

    code = main(
        ["--allow-user", "pai"], geteuid=lambda: 985, listener=Listener(), serve=serve, lookup=lambda _name: 989
    )
    assert code == 0 and seen == [("idle", frozenset({989}))]


def test_it_refuses_the_rights_of_root(caplog: pytest.LogCaptureFixture) -> None:
    assert main(["--allow-user", "pai"], geteuid=lambda: 0) == EXIT_REFUSED_ROOT
    assert "no use for the rights of root" in caplog.text


def test_it_can_be_started_as_a_command(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "argv", ["model_runtime.store"])
    with pytest.raises(SystemExit) as ended:
        runpy.run_module("model_runtime.store", run_name="__main__")
    assert ended.value.code == 2, "it says that it has to know whom to answer"
