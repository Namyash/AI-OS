"""What is shown of the discs: which files are models, whether they fit, and if not, why not."""

from __future__ import annotations

import errno
import io
from pathlib import Path
from typing import Any

import pytest

from model_runtime.manager.machine import Machine, MachineError
from model_runtime.store import drives as module
from model_runtime.store.disc import DiscError, DiscFile
from model_runtime.store.drives import MAX_MODELS, Drives
from model_runtime.tests.known_models import build
from model_runtime.tests.model_writer import head
from model_runtime.tests.store_support import GIB, TOY, Computer
from model_runtime.tests.toy_model import GIVES_NUMBERS, ONLY_GUESSES, toy_model


@pytest.fixture
def computer(tmp_path: Path) -> Computer:
    return Computer(tmp_path)


def models(computer: Computer) -> dict[str, dict[str, Any]]:
    (disc,) = computer.drives.show()
    assert disc["reason"] is None, disc
    return {model["path"]: model for model in disc["models"]}  # type: ignore[attr-defined]


def test_a_model_is_shown_with_its_name_and_whether_it_fits(computer: Computer) -> None:
    computer.insert({"toy.gguf": TOY, "read me.txt": b"hello"})
    assert computer.drives.show() == [
        {
            "drive": "sr0",
            "label": "MODELS",
            "reason": None,
            "message": "",
            "models": [
                {
                    "path": "toy.gguf",
                    "size_bytes": len(TOY),
                    "name": "Toy model",
                    "checksum": True,
                    "reason": None,
                    "message": "This model fits: it needs 0.1 GiB of memory, and 5.0 GiB are free.",
                    "fit": "fits",
                }
            ],
            "more": 0,
        }
    ]


def test_a_model_that_does_not_fit_into_the_memory_can_be_brought_in_all_the_same(computer: Computer) -> None:
    computer.insert({"toy.gguf": TOY})
    computer.machine = Machine(GIB, 1024, 1, 3, ())
    toy = models(computer)["toy.gguf"]
    assert (toy["fit"], toy["reason"]) == ("too large", None), "somebody may give the machine more memory"
    assert toy["message"].startswith("This model is too large for this computer")


def test_a_model_one_cannot_talk_to_can_be_brought_in_but_says_so_before(computer: Computer) -> None:
    computer.insert({"numbers.gguf": toy_model(more=GIVES_NUMBERS)})
    numbers = models(computer)["numbers.gguf"]
    assert (numbers["fit"], numbers["reason"], numbers["name"]) == (None, None, "Toy model")
    assert numbers["message"].startswith("This model does not talk.")


def test_a_computer_that_does_not_say_what_it_has_is_no_reason_to_refuse_a_model(computer: Computer) -> None:
    def silent() -> Machine:
        raise MachineError("This computer does not say what it has.")

    computer.insert({"toy.gguf": TOY})
    computer.drives = Drives(computer.dev, computer.folder, silent)
    toy = models(computer)["toy.gguf"]
    assert (toy["fit"], toy["reason"], toy["message"]) == (None, None, "This computer does not say what it has.")


def test_what_cannot_be_brought_in_says_why(computer: Computer, monkeypatch: pytest.MonkeyPatch) -> None:
    values, weights = build("Llama 3.2 1B", dictionary=False)
    adapter = head({**values, "general.type": "adapter"}, weights)
    helper = toy_model(more=ONLY_GUESSES)
    computer.insert(
        {
            "toy.gguf": TOY,
            "letter.gguf": b"Dear Sir",
            "cut.gguf": TOY[:-100],
            "adapter.gguf": adapter,
            "helper.gguf": helper,
            "here.gguf": TOY,
        }
    )
    (computer.models / "here.gguf").write_bytes(b"")
    found = models(computer)
    assert {path: model["reason"] for path, model in found.items()} == {
        "toy.gguf": None,
        "letter.gguf": "not-a-model",
        "cut.gguf": "cut-off",
        "adapter.gguf": "other-kind",
        "helper.gguf": "other-kind",
        "here.gguf": "already-there",
    }
    assert all(model["message"].endswith(".") for model in found.values())
    assert found["letter.gguf"]["name"] == "letter", "what it is called on the disc, as it says nothing of its own"

    monkeypatch.setattr(computer.folder, "room", lambda: 1000)
    assert models(computer)["toy.gguf"]["reason"] == "no-room"
    assert "there are 0.0 GiB for models" in models(computer)["toy.gguf"]["message"]


def test_models_are_found_by_their_ending_however_it_is_written(computer: Computer) -> None:
    computer.insert({"a.gguf": TOY, "B.GGUF": TOY, "c.ggu": TOY, "weights.bin": TOY, "gguf": TOY})
    assert set(models(computer)) == {"a.gguf", "B.GGUF", "c.ggu"}


def test_a_list_of_checksums_that_cannot_be_read_spoils_the_models_it_is_for(
    computer: Computer, monkeypatch: pytest.MonkeyPatch
) -> None:
    def unreadable(*_arguments: object) -> set[str]:
        raise DiscError("damaged", "The disc is damaged: it ends too early.")

    computer.insert({"toy.gguf": TOY})
    monkeypatch.setattr(module, "checksums", unreadable)
    assert models(computer)["toy.gguf"]["reason"] == "damaged"


def test_a_model_whose_end_is_missing_on_the_disc_is_not_offered(computer: Computer) -> None:
    computer.insert({"toy.gguf": TOY})
    image = computer.dev / "sr0"
    image.write_bytes(image.read_bytes()[:-4096])
    toy = models(computer)["toy.gguf"]
    assert (toy["reason"], toy["message"]) == ("cut-off", "The disc is cut off: the end of this file is missing.")


def test_what_is_not_here_yet_comes_first_so_every_model_of_a_disc_can_be_reached(
    computer: Computer, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(module, "MAX_MODELS", 2)
    computer.insert({f"{letter}.gguf": TOY for letter in "abcd"})
    assert list(models(computer)) == ["a.gguf", "b.gguf"]
    for letter in "ac":
        (computer.models / f"{letter}.gguf").write_bytes(b"")
    assert list(models(computer)) == ["b.gguf", "d.gguf"]


@pytest.mark.parametrize("unseen", ["", "Not all of it was looked at."])
def test_a_disc_without_a_model_says_when_not_all_of_it_was_seen(
    computer: Computer, monkeypatch: pytest.MonkeyPatch, unseen: str
) -> None:
    class Opened(module.Disc):  # type: ignore[misc, name-defined]
        def __init__(self, source: Any) -> None:
            super().__init__(source)
            self.unseen = unseen

    monkeypatch.setattr(module, "Disc", Opened)
    computer.insert({"letter.txt": b"x"})
    (disc,) = computer.drives.show()
    expected = (("not-all-seen", f"No model was found on this disc. {unseen}"), (None, ""))[not unseen]
    assert (disc["reason"], disc["message"], disc["models"]) == (*expected, [])
    computer.insert({"toy.gguf": TOY})
    assert set(models(computer)) == {"toy.gguf"}, "with a model on it nobody has to worry about the rest"


def test_of_very_many_models_only_the_first_are_looked_at_and_the_rest_is_counted(computer: Computer) -> None:
    computer.insert({f"{number:02}.gguf": b"x" for number in range(MAX_MODELS + 3)})
    (disc,) = computer.drives.show()
    assert (len(disc["models"]), disc["more"]) == (MAX_MODELS, 3)  # type: ignore[arg-type]


def test_on_a_slow_drive_the_list_comes_in_time_with_at_least_one_model_of_every_disc(
    computer: Computer, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = [0.0]
    monkeypatch.setattr(module, "monotonic", lambda: now[0])
    look_at = Drives.look_at

    def slowly(drives: Drives, *arguments: Any) -> object:
        now[0] += module.PATIENCE / 2
        return look_at(drives, *arguments)

    monkeypatch.setattr(Drives, "look_at", slowly)
    for drive in ("sr0", "sr1"):
        computer.insert({f"{number}.gguf": b"x" for number in range(9)}, drive=drive)
    assert [(len(disc["models"]), disc["more"]) for disc in computer.drives.show()] == [(3, 6), (1, 8)]  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("said", "shown"),
    [
        ("Llama 3.2\n 1B", "Llama 3.2 1B"),
        ("evil \u202etxt.exe\x1b[31m", "evil txt.exe [31m"),
        ("x" * 500, "x" * 80),
        ("x" * 5000, "toy"),  # so long that the reader did not even keep it
        ("\u200b\n", "toy"),
        (17, "toy"),
    ],
)
def test_the_name_a_stranger_gave_a_model_is_made_harmless(computer: Computer, said: Any, shown: str) -> None:
    values, weights = build("Llama 3.2 1B", dictionary=False)
    table = weights[0].__class__("token_embd.weight", (32, 4))
    content = head({**values, "general.name": said}, [table])
    computer.insert({"toy.gguf": content + bytes(1024)})
    assert models(computer)["toy.gguf"]["name"] == shown


# ---------------------------------------------------------------------------------------------- drives
def test_every_drive_is_shown_and_nothing_else(computer: Computer) -> None:
    computer.insert({"toy.gguf": TOY}, drive="sr0")
    computer.insert({"other.gguf": TOY}, drive="sr1")
    for name in ("sda", "srx", "sr0x", "sr"):
        (computer.dev / name).write_bytes(b"")
    assert [disc["drive"] for disc in computer.drives.show()] == ["sr0", "sr1"]


def test_a_drive_without_a_disc_and_one_that_cannot_be_read_say_so(
    computer: Computer, monkeypatch: pytest.MonkeyPatch
) -> None:
    (computer.dev / "sr0").write_bytes(b"not a disc")
    assert [(disc["reason"], disc["models"]) for disc in computer.drives.show()] == [("other-format", [])]
    for number, reason in ((module._NO_MEDIUM, "no-disc"), (errno.EACCES, "unreadable"), (errno.EIO, "unreadable")):

        def fails(*_arguments: object, number: int = number, **_options: object) -> None:
            raise OSError(number, "x")

        monkeypatch.setattr(Path, "open", fails)
        (disc,) = computer.drives.show()
        assert disc["reason"] == reason and str(disc["message"]).endswith(".")


def test_a_drive_with_something_unreadable_in_it_is_closed_again(
    computer: Computer, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The kernel locks the tray as long as somebody has the drive open."""
    opened = []

    def unreadable(source: Any) -> None:
        opened.append(source)
        raise DiscError("other-format", "x")

    monkeypatch.setattr(module, "Disc", unreadable)
    (computer.dev / "sr0").write_bytes(b"x")
    computer.drives.show()
    assert [source.closed for source in opened] == [True]


# ---------------------------------------------------------------------------------------------- checksums on the disc
SUM, OTHER = "ab" * 32, "cd" * 32


@pytest.mark.parametrize(
    ("lists", "said"),
    [
        ({"SHA256SUMS": f"{SUM}  a.gguf\n{OTHER}  b.gguf\n"}, {SUM}),
        ({"sha256sum.txt": f"{SUM} *a.gguf\r\n"}, {SUM}),
        ({"sha256sums": f"\ufeff{SUM.upper()}  a.gguf"}, {SUM}),
        ({"a.gguf.sha256": f"{SUM}\n"}, {SUM}),
        ({"A.GGUF.SHA256SUM": f"{SUM}  a.gguf\n"}, {SUM}),
        ({"SHA256SUMS": f"{SUM}  a.gguf\n", "a.gguf.sha256": OTHER}, {SUM, OTHER}),
        ({"SHA256SUMS": f"{SUM}\n{OTHER}  b.gguf\n{SUM}  sub/a.gguf\n"}, set()),
        ({"b.gguf.sha256": SUM, "notes.txt": f"{SUM}  a.gguf"}, set()),
        ({"SHA256SUMS": f"{SUM[:-1]}  a.gguf\n{SUM}0  a.gguf\n"}, set()),
        ({"SHA256SUMS": f"{SUM}  a.gguf\n" + "#" * 70_000}, set()),
    ],
    ids=["a list", "of windows", "with a mark in front", "beside it", "beside it with a name", "two that disagree",
         "of others", "elsewhere", "not a checksum", "too long for a list"],
)  # fmt: skip
def test_checksums_are_found_where_programs_put_them(computer: Computer, lists: dict[str, str], said: set[str]) -> None:
    content = {name: text.encode("utf-8") for name, text in lists.items()}
    # The maker of the disc puts its own list there, so these get their real names afterwards.
    names = {f"{number}{name[1:]}": name for number, name in enumerate(content)}
    computer.insert({"a.gguf": b"x", **{other: content[name] for other, name in names.items()}}, checksums=False)
    for other, name in names.items():
        computer.change(f"{other};1".encode("utf-16-be"), f"{name};1".encode("utf-16-be"))
    with computer.drives.open("sr0") as disc:
        file = next(file for file in disc.files if file.path == "a.gguf")
        assert module.checksums(disc, file) == said


@pytest.mark.parametrize(
    ("lists", "file", "said"),
    [
        ({"one/SHA256SUMS": f"{SUM}  a.gguf", "SHA256SUMS": f"{OTHER}  a.gguf"}, "one/a.gguf", {SUM}),
        ({"one/SHA256SUMS": f"{SUM}  a.gguf", "SHA256SUMS": f"{OTHER}  a.gguf"}, "a.gguf", {OTHER}),
        ({"one/SHA256SUMS": f"{SUM}  a.gguf", "SHA256SUMS": f"{OTHER}  a.gguf"}, "two/a.gguf", set()),
        ({"SHA256SUMS": f"{SUM}  ./a.gguf\n{OTHER}  ./one/a.gguf"}, "one/a.gguf", {OTHER}),
        ({"SHA256SUMS": f"{SUM} *one\\a.gguf"}, "one/a.gguf", {SUM}),
        ({"oneself/SHA256SUMS": f"{SUM}  ../one/a.gguf"}, "one/a.gguf", set()),
        ({"one/a.gguf.sha256": f"{SUM}  /home/me/models/a.gguf"}, "one/a.gguf", {SUM}),
        ({"one/a.gguf.sha256": f"{SUM}  b.gguf"}, "one/a.gguf", set()),
        ({"a.gguf.sha256": SUM}, "one/a.gguf", set()),
        # What cannot be shown is replaced in the names of a disc, and so it has to be in the list.
        ({"SHA256SUMS": f"{SUM}  a\u00a0model\u200c.gguf"}, "a\ufffdmodel\ufffd.gguf", {SUM}),
    ],
)
def test_a_list_says_where_the_files_are_as_seen_from_its_own_place(
    lists: dict[str, str], file: str, said: set[str]
) -> None:
    class Folders:
        files = tuple(DiscFile(path, len(content), ()) for path, content in lists.items())

        def open(self, file: DiscFile) -> io.BytesIO:
            return io.BytesIO(lists[file.path].encode())

    disc: Any = Folders()
    assert module.checksums(disc, DiscFile(file, 1, ())) == said


def test_a_disc_full_of_lists_of_checksums_does_not_take_long(computer: Computer) -> None:
    """A hundred files may well have the same name on a disc that somebody made on purpose."""
    lists = {f"LIST{number:06}": f"{SUM}  other.gguf\n".encode() * 800 for number in range(100)}
    computer.insert({"a.gguf": b"x", **lists}, checksums=False)
    raw = (computer.dev / "sr0").read_bytes()
    for name in lists:
        raw = raw.replace(f"{name};1".encode("utf-16-be"), "SHA256SUMS;1".encode("utf-16-be"))
    (computer.dev / "sr0").write_bytes(raw)
    with computer.drives.open("sr0") as disc:
        assert sum(file.path == "SHA256SUMS" for file in disc.files) == 100
        file, pieces = next(file for file in disc.files if file.path == "a.gguf"), []
        read = disc.read
        disc.read = lambda *where: pieces.append(where) or read(*where)  # type: ignore[method-assign, func-returns-value]
        assert module.checksums(disc, file) == set()
        assert sum(size for _, size in pieces) <= 8 * 64 * 1024
