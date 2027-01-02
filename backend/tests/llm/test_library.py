"""The list of the local models: folder and database in step, whatever happened in between."""

from __future__ import annotations

import os
import sqlite3
import struct
import threading
from pathlib import Path

import pytest

from backend.database import migrate
from backend.llm import library as module
from backend.llm.library import Library
from backend.llm.tasks import Tried
from model_runtime.manager.checksum_list import LIST, write_list
from model_runtime.manager.machine import Machine, MachineError
from model_runtime.manager.model_file import BELONGS_TO_A_MODEL
from model_runtime.tests.toy_model import GIVES_NUMBERS, ONLY_GUESSES, toy_model

GIB = 1024**3
TOY = toy_model()
SUM = "ab" * 32
HANG_TIMEOUT = 30.0  # seconds to wait for what must come: only a test that hangs takes this long


class Place:
    def __init__(self, base: Path) -> None:
        self.folder, self.database = base / "models", base / "pai.sqlite3"
        self.folder.mkdir()
        connection = migrate.connect(self.database)
        migrate.apply_migrations(connection)
        connection.close()
        self.machine = Machine(8 * GIB, 5 * GIB, 4, 3, ())
        self.library = Library(self.folder, self.database, lambda: self.machine)

    def put(self, name: str, content: bytes = TOY, when: int = 1_000) -> None:
        """A file that came at this moment, in seconds."""
        (self.folder / name).write_bytes(content)
        os.utime(self.folder / name, (when, when))

    def note(self, **checksums: str) -> None:
        """What the store writes down: ``toy=SUM`` for toy.gguf."""
        (self.folder / LIST).write_bytes(write_list({f"{name}.gguf": said for name, said in checksums.items()}))

    def rows(self, columns: str = "source, sha256, created_at") -> list[tuple]:
        connection = migrate.connect(self.database, create=False)
        try:
            return connection.execute(f"SELECT {columns} FROM model_configs ORDER BY source").fetchall()  # noqa: S608
        finally:
            connection.close()

    def execute(self, statement: str, *values: object) -> None:
        connection = migrate.connect(self.database, create=False)
        try:
            connection.execute(statement, values)
        finally:
            connection.close()


@pytest.fixture
def place(tmp_path: Path) -> Place:
    return Place(tmp_path)


def test_a_model_is_listed_with_what_it_says_whether_it_fits_and_its_checksum(place: Place) -> None:
    place.put("toy.gguf")
    place.note(toy=SUM, other="cd" * 32)
    (model,) = place.library.models()
    assert (model.file, model.name, model.size_bytes, model.context_length) == ("toy.gguf", "Toy model", len(TOY), 512)
    assert (model.sha256, model.added_at, model.fit) == (SUM, 1_000_000, "fits")
    assert model.message.startswith("This model fits: it needs 0.1 GiB of memory")
    assert place.rows("name, runtime, source, sha256, context_length, created_at, is_cloud") == [
        ("Toy model", "llama.cpp", "toy.gguf", SUM, 512, 1_000_000, 0)
    ]


def test_a_model_one_cannot_talk_to_says_so_and_is_kept_like_every_other(place: Place) -> None:
    """The engine loads it as well, so the person would only find out from an answer that never comes."""
    place.put("numbers.gguf", toy_model(more=GIVES_NUMBERS))
    place.note(numbers=SUM)
    (model,) = place.library.models()
    assert (model.name, model.fit, model.context_length, model.sha256) == ("Toy model", None, None, SUM)
    assert model.message.startswith("This model does not talk. It turns texts into numbers")
    assert place.rows() == [("numbers.gguf", SUM, 1_000_000)]


def test_a_helper_that_was_taken_for_a_model_before_says_what_it_is(place: Place) -> None:
    """Such files came in as models once. Nothing can be done with them but to delete them."""
    place.put("model-toy.gguf", toy_model(more=ONLY_GUESSES))
    (helper,) = place.library.models()
    assert (helper.file, helper.fit, helper.context_length) == ("model-toy.gguf", None, None)
    assert helper.message == BELONGS_TO_A_MODEL


def test_how_a_model_did_belongs_to_its_file(place: Place) -> None:
    place.put("toy.gguf")
    place.put("other.gguf")
    assert [model.tried for model in place.library.models()] == [Tried(), Tried()]
    place.library.remember_tried("toy.gguf", Tried(3, 2, 1))
    again = Library(place.folder, place.database, lambda: place.machine)  # as after a restart
    assert {model.file: model.tried for model in again.models()} == {"other.gguf": Tried(), "toy.gguf": Tried(3, 2, 1)}
    assert again.tried("toy.gguf") == Tried(3, 2, 1)
    place.note(toy=SUM)
    (model,) = [model for model in again.models() if model.file == "toy.gguf"]
    assert (model.sha256, model.tried) == (SUM, Tried(3, 2, 1)), "a checksum that comes later does not wipe it"


def test_the_list_is_in_the_order_of_the_names(place: Place) -> None:
    for name in ("b.gguf", "d.gguf", "a.gguf", "c.gguf"):
        place.put(name)
    assert [model.file for model in place.library.models()] == ["a.gguf", "b.gguf", "c.gguf", "d.gguf"]


def test_an_empty_folder_is_an_empty_list(place: Place) -> None:
    assert place.library.models() == []


def test_a_model_keeps_its_id_and_its_checksum_as_long_as_it_is_here(place: Place) -> None:
    place.put("toy.gguf")
    place.note(toy=SUM)
    place.library.models()
    before = place.rows("id, sha256")
    (place.folder / LIST).unlink()  # the database has not forgotten it
    again = Library(place.folder, place.database, lambda: place.machine)  # as after a restart
    assert [model.sha256 for model in again.models()] == [SUM]
    assert place.rows("id, sha256") == before


def test_a_checksum_that_is_known_only_later_is_added_and_never_replaced(
    place: Place, caplog: pytest.LogCaptureFixture
) -> None:
    place.put("toy.gguf")
    assert [model.sha256 for model in place.library.models()] == [None]
    assert caplog.text == "", "that nothing is noted yet is no mistake"
    place.note(toy=SUM)
    assert [model.sha256 for model in place.library.models()] == [SUM]
    place.note(toy="cd" * 32)
    assert [model.sha256 for model in place.library.models()] == [SUM]


def test_a_list_of_checksums_that_cannot_be_read_does_not_hide_the_models(place: Place) -> None:
    place.put("toy.gguf")
    (place.folder / LIST).mkdir()  # an error that is not "there is none"
    assert [(model.file, model.sha256) for model in place.library.models()] == [("toy.gguf", None)]


def test_a_model_that_is_gone_is_forgotten_and_its_conversations_stay(place: Place) -> None:
    place.put("toy.gguf")
    place.put("other.gguf")
    place.library.models()
    ((model_id,), _) = place.rows("id")
    place.execute("INSERT INTO users (id, username, display_name, created_at) VALUES ('u', 'u', 'U', 1)")
    place.execute("INSERT INTO conversations (id, user_id, created_at, updated_at) VALUES ('c', 'u', 1, 1)")
    place.execute(
        "INSERT INTO messages (id, conversation_id, seq, role, content, model_config_id, model_name, created_at)"
        " VALUES ('m', 'c', 0, 'assistant', 'Hello', ?, 'Toy model', 1)",
        model_id,
    )
    (place.folder / "other.gguf").unlink()
    assert [model.file for model in place.library.models()] == ["toy.gguf"]
    assert [source for (source,) in place.rows("source")] == ["toy.gguf"]
    connection = migrate.connect(place.database, create=False)
    assert connection.execute("SELECT content, model_config_id, model_name FROM messages").fetchall() == [
        ("Hello", None, "Toy model")
    ]
    connection.close()


def test_another_model_under_the_same_name_is_another_model(place: Place) -> None:
    place.put("toy.gguf")
    place.note(toy=SUM)
    place.library.models()
    ((before,),) = place.rows("id")
    place.note()
    place.put("toy.gguf", when=2_000)
    assert [(model.sha256, model.added_at) for model in place.library.models()] == [(None, 2_000_000)]
    ((after,),) = place.rows("id")
    assert after != before


def test_a_file_that_is_no_model_any_more_is_shown_with_what_is_wrong_and_not_remembered(place: Place) -> None:
    place.put("broken.gguf", TOY[:1000])
    place.put("toy.gguf")
    place.note(broken=SUM)
    broken, toy = place.library.models()
    assert (broken.name, broken.fit, broken.context_length, broken.sha256) == ("broken", None, None, None)
    assert broken.message == "The model file is not complete: it ends too early."
    assert toy.fit == "fits"
    assert [source for (source,) in place.rows("source")] == ["toy.gguf"]


def test_a_model_that_cannot_be_read_for_a_while_keeps_its_id_and_its_checksum(
    place: Place, monkeypatch: pytest.MonkeyPatch
) -> None:
    place.put("toy.gguf")
    place.note(toy=SUM)
    place.library.models()
    before = place.rows("id, sha256")

    def fails(_file: object) -> None:
        raise OSError("Input/output error")

    again = Library(place.folder, place.database, lambda: place.machine)
    with monkeypatch.context() as for_a_while:
        for_a_while.setattr(module, "read_head", fails)
        assert [(model.name, model.message) for model in again.models()] == [
            ("toy", "The file of this model cannot be read.")
        ]
    assert place.rows("id, sha256") == before
    assert [(model.name, model.fit) for model in again.models()] == [("Toy model", "fits")], "it is tried again"


@pytest.mark.parametrize("ours", ["ModelBuild", "judge"])
def test_a_mistake_of_ours_about_one_file_does_not_hide_the_others(
    place: Place, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, ours: str
) -> None:
    def broken(_what: object, *_more: object) -> None:
        raise ArithmeticError("a mistake")

    place.put("toy.gguf")
    monkeypatch.setattr(module, ours, type("Broken", (), {"of": broken}) if ours == "ModelBuild" else broken)
    (model,) = place.library.models()
    assert model.fit is None and model.message.endswith(".") and "a mistake" not in model.message
    assert "a mistake" in caplog.text


def test_an_impossible_number_in_a_file_does_not_spoil_the_list(place: Place) -> None:
    """One that no database can hold broke the list for good, and with it the button to delete the file."""
    length, impossible = (b"llama.context_length" + struct.pack("<II", 4, tokens) for tokens in (512, 2**32 - 1))
    assert TOY.count(length) == 1
    place.put("large.gguf", TOY.replace(length, impossible))
    place.put("toy.gguf")
    large, toy = place.library.models()
    assert large.fit is None and "context_length" in large.message and toy.fit == "fits"


@pytest.mark.parametrize("moment", ["before it is looked at", "before it is read"])
def test_a_model_that_is_deleted_at_this_very_moment_is_simply_not_in_the_list(
    place: Place, monkeypatch: pytest.MonkeyPatch, moment: str
) -> None:
    place.put("a.gguf")
    place.put("b.gguf")
    read, scan = module._read, module.os.scandir

    def deleted_then_read(path: Path, facts: os.stat_result) -> object:
        if path.name == "a.gguf":
            path.unlink()
        return read(path, facts)

    class Entries:
        """Those that were there when the folder was opened."""

        def __init__(self, folder: Path) -> None:
            self.entries = list(scan(folder))
            (folder / "a.gguf").unlink()
            # Windows remembers the facts from the listing, Linux asks for them; here they are asked for.
            self.entries = [Entry(entry) for entry in self.entries]

        def __enter__(self) -> list[object]:
            return self.entries

        def __exit__(self, *_error: object) -> None:
            pass

    class Entry:
        def __init__(self, entry: os.DirEntry[str]) -> None:
            self.name, self.path, self.is_file = entry.name, entry.path, entry.is_file

        def stat(self, *, follow_symlinks: bool) -> os.stat_result:
            return os.stat(self.path, follow_symlinks=follow_symlinks)

    if moment == "before it is read":
        monkeypatch.setattr(module, "_read", deleted_then_read)
    else:
        monkeypatch.setattr(module.os, "scandir", Entries)
    assert [model.file for model in place.library.models()] == ["b.gguf"]


def test_only_files_that_can_be_models_are_looked_at(place: Place) -> None:
    for name in (".incoming", "notes.txt", "toy.gguf.part"):
        place.put(name)
    (place.folder / "folder.gguf").mkdir()
    assert place.library.models() == []


def test_whether_it_fits_is_asked_anew_every_time_but_the_file_is_read_once(
    place: Place, monkeypatch: pytest.MonkeyPatch
) -> None:
    times: list[str] = []
    read = module._read
    monkeypatch.setattr(module, "_read", lambda path, facts: times.append(path.name) or read(path, facts))
    place.put("toy.gguf")
    assert place.library.models()[0].fit == "fits"
    place.machine = Machine(8 * GIB, 1024, 4, 3, ())
    assert place.library.models()[0].fit == "too large"
    assert times == ["toy.gguf"]
    place.put("toy.gguf", when=2_000)
    place.library.models()
    assert times == ["toy.gguf"] * 2, "a file that has changed is read again"


def test_a_computer_that_does_not_say_what_it_has_shows_its_models_all_the_same(place: Place) -> None:
    def silent() -> Machine:
        raise MachineError("This computer does not say what it has.")

    place.put("toy.gguf")
    (model,) = Library(place.folder, place.database, silent).models()
    assert (model.name, model.fit, model.message) == ("Toy model", None, "This computer does not say what it has.")


def test_two_requests_at_the_same_moment_do_not_add_a_model_twice(place: Place) -> None:
    for number in range(5):
        place.put(f"{number}.gguf")
    libraries = [Library(place.folder, place.database, lambda: place.machine) for _ in range(4)]
    failures: list[Exception] = []

    def ask(library: Library) -> None:
        try:
            for _ in range(5):
                assert len(library.models()) == 5
        except Exception as error:
            failures.append(error)

    threads = [threading.Thread(target=ask, args=(library,)) for library in libraries]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert failures == [] and len(place.rows()) == 5


def test_a_request_that_looked_earlier_does_not_undo_what_a_later_one_has_written(
    place: Place, monkeypatch: pytest.MonkeyPatch
) -> None:
    look, looked, go_on = Library._look, threading.Event(), threading.Event()

    def slowly(library: Library) -> object:
        files = look(library)
        if not looked.is_set():
            looked.set()
            assert go_on.wait(HANG_TIMEOUT)
        return files

    monkeypatch.setattr(Library, "_look", slowly)
    first = threading.Thread(target=place.library.models)
    second = threading.Thread(target=place.library.models)
    first.start()
    assert looked.wait(HANG_TIMEOUT)
    place.note(toy=SUM)
    place.put("toy.gguf")
    second.start()
    second.join(0.5)  # it has to wait for the first one; otherwise it would be done by now
    go_on.set()
    first.join(HANG_TIMEOUT)
    second.join(HANG_TIMEOUT)
    assert place.rows("source, sha256") == [("toy.gguf", SUM)]


def test_a_folder_or_a_database_that_cannot_be_read_is_not_an_empty_list(place: Place, tmp_path: Path) -> None:
    with pytest.raises(OSError):
        Library(tmp_path / "missing", place.database, lambda: place.machine).models()
    with pytest.raises(sqlite3.Error):
        Library(place.folder, tmp_path / "missing.sqlite3", lambda: place.machine).models()
    assert not (tmp_path / "missing.sqlite3").exists()


def test_a_failure_in_the_middle_changes_nothing(place: Place, monkeypatch: pytest.MonkeyPatch) -> None:
    place.put("a.gguf")
    place.library.models()
    (place.folder / "a.gguf").unlink()
    place.put("b.gguf")

    def fails(*_arguments: object) -> None:
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(module, "_remember", fails)
    with pytest.raises(sqlite3.Error):
        place.library.models()
    assert [source for (source,) in place.rows("source")] == ["a.gguf"]
