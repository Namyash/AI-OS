"""Discs: what the maker writes, what other programs write, and what a stranger may write to do harm."""

from __future__ import annotations

import hashlib
import io
import os
import random
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from model_runtime.store import disc as reader
from model_runtime.store.disc import SECTOR, Disc, DiscError
from scripts.vm import make_model_disc as maker

LONG_NAME = "Llama-3.2-1B-Instruct-Q4_K_M (copy) Größe.gguf"
FILES = {LONG_NAME: random.Random(1).randbytes(10_000), "two.gguf": b"GGUF" * 1024, "empty.txt": b""}  # noqa: S311


def made(folder: Path, files: dict[str, bytes]) -> bytes:
    """The image of a disc with these files."""
    folder.mkdir(parents=True, exist_ok=True)
    for name, content in files.items():
        (folder / name).write_bytes(content)
    image = io.BytesIO()
    maker.write_disc(image, [folder / name for name in files])
    return image.getvalue()


def contents(image: bytes) -> dict[str, bytes]:
    disc = Disc(io.BytesIO(image))
    return {file.path: disc.open(file).read() for file in disc.files}


def refusal(image: bytes) -> str:
    with pytest.raises(DiscError) as caught:
        contents(image)
    assert str(caught.value).endswith("."), "a sentence that can be shown to a person"
    return caught.value.reason


@pytest.fixture(scope="module")
def image(tmp_path_factory: pytest.TempPathFactory) -> bytes:
    return made(tmp_path_factory.mktemp("files"), FILES)


# ---------------------------------------------------------------------------------------------- our own maker
def test_what_the_maker_writes_comes_back_with_its_names_and_checksums(image: bytes) -> None:
    disc = Disc(io.BytesIO(image))
    assert disc.label == "MODELS"
    found = contents(image)
    sums = found.pop("SHA256SUMS").decode("utf-8")
    assert found == FILES
    assert sums == "".join(f"{hashlib.sha256(content).hexdigest()}  {name}\n" for name, content in FILES.items())
    assert len(image) % SECTOR == 0


@pytest.mark.parametrize("piece", [SECTOR, 3 * SECTOR])
def test_a_file_too_large_for_one_piece_lies_in_several(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, piece: int
) -> None:
    monkeypatch.setattr(maker, "LARGEST_PIECE", piece)
    image = made(tmp_path, FILES)
    disc = Disc(io.BytesIO(image))
    large = next(file for file in disc.files if file.path == LONG_NAME)
    assert large.size == 10_000 and len(large.pieces) == -(-10_000 // piece)
    assert contents(image)[LONG_NAME] == FILES[LONG_NAME]
    # Reading from the middle, over the edge between two pieces, and behind the end.
    file = disc.open(large)
    assert file.seek(piece - 5) == piece - 5
    assert file.read(10) == FILES[LONG_NAME][piece - 5 : piece + 5]
    assert file.seek(-3, os.SEEK_END) == 9_997 and file.read() == FILES[LONG_NAME][-3:]
    file.seek(20_000)
    assert file.read(1) == b""


def test_the_largest_piece_is_what_the_format_can_say_and_fills_its_sectors() -> None:
    assert maker.LARGEST_PIECE % SECTOR == 0 and 2**32 - SECTOR <= maker.LARGEST_PIECE < 2**32


def test_a_folder_with_many_files_goes_over_several_sectors(tmp_path: Path) -> None:
    many = {f"model number {number:03} with a rather long name.gguf": bytes([number]) for number in range(100)}
    found = contents(made(tmp_path, many))
    assert found.pop("SHA256SUMS").count(b"\n") == 100
    assert found == many


def test_the_maker_refuses_what_would_not_come_back(tmp_path: Path) -> None:
    def refused(*names: str) -> str:
        with pytest.raises(maker.DiscError) as caught:
            maker.write_disc(io.BytesIO(), [tmp_path / name for name in names])
        return str(caught.value)

    for name in ("a.gguf", "sha256sums", "x" * 104):
        (tmp_path / name).write_bytes(b"x")
    (tmp_path / "again").mkdir()
    (tmp_path / "again" / "A.gguf").write_bytes(b"x")
    assert "no file" in refused()
    assert "not a file" in refused("missing.gguf")
    assert "same name" in refused("a.gguf", "again/A.gguf")
    assert "same name" in refused("sha256sums"), "it would hide the checksums"
    assert "rename it" in refused("x" * 104)


def test_the_command_writes_a_disc_shows_the_checksums_and_never_overwrites(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    model, image = tmp_path / "model.gguf", tmp_path / "models.iso"
    model.write_bytes(b"GGUF" + bytes(5000))
    assert maker.main([str(model), "--output", str(image)]) == 0
    out, err = capsys.readouterr()
    assert out == f"{hashlib.sha256(model.read_bytes()).hexdigest()}  model.gguf\n"
    assert "model.gguf: 100 %" in err
    assert contents(image.read_bytes())["model.gguf"] == model.read_bytes()

    before = image.read_bytes()
    assert maker.main([str(model), "--output", str(image)]) == 1
    assert "already there" in capsys.readouterr().err and image.read_bytes() == before

    assert maker.main([str(tmp_path / "missing.gguf"), "--output", str(tmp_path / "other.iso")]) == 1
    assert "was not made" in capsys.readouterr().err
    assert not (tmp_path / "other.iso").exists(), "half a disc is not left behind"


# ---------------------------------------------------------------------------------------------- other names
def without_windows_names(image: bytes) -> bytes:
    """The second description becomes one of a kind that nobody has to know."""
    return image[: 17 * SECTOR] + b"\x03" + image[17 * SECTOR + 1 :]


def test_without_long_names_the_short_ones_are_shown_as_linux_does(image: bytes) -> None:
    assert set(contents(without_windows_names(image))) == {"sha256.sum", "model001.ggu", "model002.ggu", "model003.ggu"}


def noted(record: bytes, *notes: bytes) -> bytes:
    """An entry of a folder with the notes of Rock Ridge behind it."""
    body = record[1:] + b"".join(notes)
    body += bytes(1 - len(body) % 2)
    return bytes([len(body) + 1]) + body


def note(kind: bytes, content: bytes) -> bytes:
    return kind + bytes([4 + len(content), 1]) + content


def unix_disc(
    *files: tuple[list[bytes], bytes],
    skipped: int = 0,
    elsewhere: bytes = b"",
    mark: bytes = b"\xbe\xef",
    in_front: bytes = b"",
    above: int = 20,
) -> bytes:
    """A disc as Unix programs write them: the long names are in notes. Each file: (its notes, its content)."""
    begin = note(b"SP", mark + bytes([skipped]))
    records = [
        noted(maker._record(b"\0", 20, SECTOR, 2, 0), in_front, begin),
        maker._record(b"\1", above, SECTOR, 2, 0),
    ]
    for number, (notes, content) in enumerate(files):
        plain = maker._record(f"FILE{number}.;1".encode(), 22 + number, len(content), 0, 0)
        records.append(noted(plain, bytes(skipped), *notes))
    sectors = [
        *[b""] * 16,
        maker._description(False, 22 + len(files), 18, 20, SECTOR),
        b"\xffCD001\x01",
        b"",
        b"",
        b"".join(records),
        elsewhere,
        *(content for _, content in files),
    ]
    return b"".join(sector.ljust(SECTOR, b"\0") for sector in sectors)


@pytest.mark.parametrize("skipped", [0, 6])
def test_the_names_of_unix_come_from_the_notes(skipped: int) -> None:
    whole = note(b"NM", b"\0" + "Größe.gguf".encode())
    in_parts = [note(b"PX", bytes(32)), note(b"NM", b"\x01two "), note(b"NM", b"\0parts.gguf"), note(b"ST", b"")]
    found = contents(unix_disc(([whole], b"one"), (in_parts, b"two"), ([], b"three"), skipped=skipped))
    assert found == {"Größe.gguf": b"one", "two parts.gguf": b"two", "file2": b"three"}


def test_notes_that_say_something_else_are_no_names() -> None:
    whole = note(b"NM", b"\0long.gguf")
    this_folder, behind_the_end = note(b"NM", b"\2x"), [whole, note(b"ST", b""), note(b"NM", b"\0.exe")]
    assert set(contents(unix_disc(([this_folder], b"")))) == {"file0"}
    assert set(contents(unix_disc((behind_the_end, b"")))) == {"long.gguf"}
    assert set(contents(unix_disc(([whole], b""), mark=b"??"))) == {"file0"}, "this disc has no notes of Rock Ridge"


def test_discs_with_notes_of_their_own_in_front_are_read_too() -> None:
    """CD-ROM XA, as some burning programs write it: 14 bytes stand before the notes in every entry."""
    names = [note(b"NM", b"\0long.gguf")]
    assert contents(unix_disc((names, b"one"), skipped=14, in_front=bytes(14))) == {"long.gguf": b"one"}


def test_the_folder_above_is_not_looked_at_wherever_it_is_said_to_be() -> None:
    raw = unix_disc(([], b""), above=21, elsewhere=unix_disc(([], b""))[20 * SECTOR : 21 * SECTOR])
    assert set(contents(raw)) == {"file0"}


def test_the_content_begins_behind_the_attributes_that_a_file_may_have_in_front(image: bytes) -> None:
    at = image.index("two.gguf;1".encode("utf-16-be")) - 33
    start = int.from_bytes(image[at + 2 : at + 6], "little")
    image = changed(changed(image, at + 1, b"\x01"), at + 2, (start - 1).to_bytes(4, "little"))
    assert contents(image)["two.gguf"] == FILES["two.gguf"]


def test_a_name_may_go_on_somewhere_else_on_the_disc() -> None:
    def goes_on(offset: int, size: int) -> bytes:
        return note(b"CE", maker._both(21) + maker._both(offset) + maker._both(size))

    rest = note(b"NM", b"\0a very long name.gguf")
    first = [note(b"NM", b"\x01this is "), goes_on(10, len(rest))]
    assert set(contents(unix_disc((first, b"x"), elsewhere=bytes(10) + rest))) == {"this is a very long name.gguf"}
    in_a_circle = goes_on(0, 28)
    assert set(contents(unix_disc(([in_a_circle], b"x"), elsewhere=in_a_circle))) == {"file0"}


# ---------------------------------------------------------------------------------------------- real programs
def written_by(tmp_path: Path, *command: str) -> bytes:
    if shutil.which(command[0]) is None:
        pytest.skip(f"needs {command[0]}")
    source = tmp_path / "source"
    (source / "a folder" / "deeper").mkdir(parents=True)
    for name, content in FILES.items():
        (source / name).write_bytes(content)
        (source / "a folder" / "deeper" / name).write_bytes(content[::-1])
    image = tmp_path / "disc.iso"
    subprocess.run([*command, "-o", str(image), str(source)], check=True, capture_output=True, timeout=60)  # noqa: S603
    return image.read_bytes()


@pytest.mark.parametrize("names", [["-r"], ["-J"], ["-r", "-J"]], ids=["unix", "windows", "both"])
@pytest.mark.parametrize(
    "program", [["genisoimage", "-quiet"], ["xorriso", "-as", "mkisofs"]], ids=["genisoimage", "xorriso"]
)
def test_discs_of_other_programs_are_read(tmp_path: Path, program: list[str], names: list[str]) -> None:
    found = contents(written_by(tmp_path, *program, *names, "-V", "A LABEL", "-iso-level", "3"))
    assert found == FILES | {f"a folder/deeper/{name}": content[::-1] for name, content in FILES.items()}


def test_a_plain_disc_of_another_program_is_read_with_its_short_names(tmp_path: Path) -> None:
    found = contents(written_by(tmp_path, "genisoimage", "-quiet"))
    assert sorted(found.values()) == sorted([*FILES.values(), *(content[::-1] for content in FILES.values())])
    assert "two.ggu" in found, sorted(found)


@pytest.mark.parametrize("piece", [maker.LARGEST_PIECE, 3 * SECTOR], ids=["whole files", "files in pieces"])
def test_another_program_reads_the_discs_of_our_maker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, piece: int
) -> None:
    if shutil.which("xorriso") is None:
        pytest.skip("needs xorriso")
    monkeypatch.setattr(maker, "LARGEST_PIECE", piece)
    (tmp_path / "disc.iso").write_bytes(made(tmp_path / "files", FILES))
    out = tmp_path / "out"
    command = ["xorriso", "-osirrox", "on", "-indev", str(tmp_path / "disc.iso"), "-extract", "/", str(out)]
    subprocess.run(command, check=True, capture_output=True, timeout=60)  # noqa: S603
    found = {path.name: path.read_bytes() for path in out.iterdir()}
    assert found.pop("SHA256SUMS").count(b"\n") == len(FILES)
    assert found == FILES


# ---------------------------------------------------------------------------------------------- strangers
def changed(image: bytes, position: int, new: bytes) -> bytes:
    return image[:position] + new + image[position + len(new) :]


def folder_at(image: bytes) -> int:
    """Where the folder with the names of Windows lies."""
    return int.from_bytes(image[17 * SECTOR + 158 : 17 * SECTOR + 162], "little") * SECTOR


@pytest.mark.parametrize(
    "raw",
    [b"", b"GGUF" * 100, bytes(SECTOR * 40), bytes(16 * SECTOR) + b"\0BEA01"],
    ids=["nothing", "a file", "zeros", "UDF"],
)
def test_something_else_is_not_a_disc(raw: bytes) -> None:
    assert refusal(raw) == "other-format"


def test_of_several_descriptions_the_first_counts_and_none_behind_the_end(image: bytes) -> None:
    """The new ones lie over the tables of the folders, which nobody needs who reads the folders themselves."""
    plain, windows, end = (image[number * SECTOR : (number + 1) * SECTOR] for number in (16, 17, 18))
    second = [one.replace(b"\0M\0O", b"\0X\0X").replace(b"MODELS", b"OTHERS") for one in (plain, windows)]
    empty = changed(second[1], 156 + 2, (100_000).to_bytes(4, "little"))  # its folder lies nowhere
    disc = Disc(io.BytesIO(changed(image, 16 * SECTOR, plain + windows + second[0] + empty + end)))
    assert disc.label == "MODELS" and len(disc.files) == 4
    assert Disc(io.BytesIO(changed(image, 17 * SECTOR, second[0] + end))).label == "MODELS"
    assert set(contents(changed(image, 17 * SECTOR, end + windows))) == set(contents(without_windows_names(image)))


def test_a_second_description_of_another_kind_is_not_taken_for_the_names_of_windows(image: bytes) -> None:
    other_kind = changed(image, 17 * SECTOR + 88, bytes(3))
    assert set(contents(other_kind)) == set(contents(without_windows_names(image)))


def test_a_first_folder_that_is_a_file_is_damage(image: bytes) -> None:
    with pytest.raises(DiscError, match="first folder"):
        Disc(io.BytesIO(changed(image, 17 * SECTOR + 156 + 25, b"\0")))


def test_a_disc_for_something_else_than_data_is_refused(image: bytes) -> None:
    assert refusal(changed(image, 16 * SECTOR + 128, b"\0\x02")) == "other-format"


def test_a_disc_that_was_cut_is_refused_where_something_is_missing(image: bytes) -> None:
    complete = contents(image)
    for sectors in range(len(image) // SECTOR):
        cut = image[: sectors * SECTOR]
        try:
            found = contents(cut)
        except DiscError as error:
            assert error.reason in {"other-format", "damaged"}
        else:
            assert all(complete[name] == content for name, content in found.items())
    assert refusal(image[:-SECTOR]) == "damaged"


def test_the_list_is_there_although_the_end_of_a_file_is_missing(image: bytes) -> None:
    disc = Disc(io.BytesIO(image[:-SECTOR]))
    assert len(disc.files) == 4
    with pytest.raises(DiscError, match="behind its end"):
        disc.open(next(file for file in disc.files if file.path == "two.gguf")).read()


def test_random_damage_never_leads_to_anything_but_files_or_a_refusal(image: bytes) -> None:
    chance = random.Random(20261226)  # noqa: S311 - the same damage in every run
    first, last = 16 * SECTOR, folder_at(image) + SECTOR
    began, refused = time.monotonic(), 0
    for _ in range(3000):
        raw = bytearray(image)
        for _ in range(chance.choice((1, 2, 5, 40))):
            raw[chance.randrange(first, last)] = chance.choice((0, 1, 2, 0x22, 0x7F, 0x80, 0xFF, chance.randrange(256)))
        try:
            contents(bytes(raw))
        except DiscError:
            refused += 1
    assert refused > 100
    assert time.monotonic() - began < 60


def test_folders_in_a_circle_are_looked_at_once(image: bytes) -> None:
    at = folder_at(image)
    inside = maker._record("again".encode("utf-16-be"), at // SECTOR, SECTOR, 2, 0)
    end = image.index(bytes(50), at)
    end += (end - at) % 2
    assert set(contents(changed(image, end, inside))) == {*FILES, "SHA256SUMS"}


def endless(entry: bytes, sectors: int, image: bytes) -> bytes:
    """The disc with a folder that has nothing but this entry in it, over and over."""
    lines = [maker._record(name, 0, 0, 2, 0) for name in (b"\0", b"\1")]
    first = b"".join(lines).ljust(SECTOR, b"\0")
    other = (entry * (SECTOR // len(entry))).ljust(SECTOR, b"\0")
    root = maker._record(b"\0", len(image) // SECTOR, (sectors + 1) * SECTOR, 2, 0)
    return changed(image, 17 * SECTOR + 156, root) + first + other * sectors


def test_the_work_ends_however_much_a_disc_claims_to_have(image: bytes) -> None:
    name = "a".encode("utf-16-be")
    long = {
        "very many files": endless(maker._record(name, 1, 1, 0, 0), 300, image),
        "folders of a gigabyte": endless(maker._record(name, 16, 1, 2, 0), 16 * 1024**2 // SECTOR, image),
    }
    for what, raw in long.items():
        began = time.monotonic()
        disc = Disc(io.BytesIO(raw))
        assert disc.unseen.startswith("Not all of it") and len(disc.files) <= reader.MAX_ENTRIES, what
        assert time.monotonic() - began < 10, what
    with pytest.raises(DiscError, match="more pieces"):
        Disc(io.BytesIO(endless(maker._record(name, 1, 1, 0x80, 0), 300, image)))


def test_on_a_slow_drive_it_is_enough_after_a_while(image: bytes, monkeypatch: pytest.MonkeyPatch) -> None:
    now = [0.0]

    def later() -> float:
        now[0] += reader.PATIENCE
        return now[0]

    monkeypatch.setattr(reader, "monotonic", later)
    disc = Disc(io.BytesIO(image))
    assert len(disc.files) == 4 and disc.unseen == "", "one folder is always looked at"
    at = folder_at(image)
    end = image.index(bytes(50), at)
    end += (end - at) % 2
    deeper = maker._record("b".encode("utf-16-be"), at // SECTOR + 1, SECTOR, 2, 0)
    disc = Disc(io.BytesIO(changed(image, end, deeper)))
    assert len(disc.files) == 4 and disc.unseen.startswith("Not all of it")


def test_the_files_of_the_first_folder_come_first_however_many_lie_below(tmp_path: Path) -> None:
    if shutil.which("genisoimage") is None:
        pytest.skip("needs genisoimage")
    for folder in ("a", "b/c", "z"):
        (tmp_path / "source" / folder).mkdir(parents=True)
        (tmp_path / "source" / folder / "x.txt").write_bytes(b"x")
    (tmp_path / "source" / "model.gguf").write_bytes(b"x")
    command = ["genisoimage", "-quiet", "-J", "-R", "-o", str(tmp_path / "disc.iso"), str(tmp_path / "source")]
    subprocess.run(command, check=True, capture_output=True, timeout=60)  # noqa: S603
    disc = Disc(io.BytesIO((tmp_path / "disc.iso").read_bytes()))
    assert [file.path for file in disc.files] == ["model.gguf", "a/x.txt", "z/x.txt", "b/c/x.txt"]


def test_a_second_list_in_a_format_that_cannot_be_read_is_mentioned(image: bytes) -> None:
    assert Disc(io.BytesIO(image)).unseen == ""
    bridge = Disc(io.BytesIO(changed(image, 19 * SECTOR, b"\0BEA01\x01".ljust(SECTOR, b"\0"))))
    assert "UDF" in bridge.unseen and len(bridge.files) == 4


def test_a_disc_knows_whether_it_is_long_enough_for_a_file(image: bytes) -> None:
    whole, cut = Disc(io.BytesIO(image)), Disc(io.BytesIO(image[:-SECTOR]))
    assert all(whole.has_all_of(file) for file in whole.files)
    missing = {file.path for file in cut.files if not cut.has_all_of(file)}
    assert "two.gguf" in missing and LONG_NAME not in missing


def test_folders_in_folders_without_end_do_not_fill_the_memory() -> None:
    """Every folder and every file has the names of all folders above it in its path."""
    name = note(b"NM", b"\0" + b"x" * 200)
    lines = [b"".join(maker._record(own, 20, SECTOR, 2, 0) for own in (b"\0", b"\1"))] * 900
    folders = [
        (above + noted(maker._record(b"F", 23 + number, SECTOR, 2, 0), name)).ljust(SECTOR, b"\0")
        for number, above in enumerate(lines)
    ]
    raw = unix_disc()[: 20 * SECTOR] + noted(maker._record(b"\0", 20, SECTOR, 2, 0), note(b"SP", b"\xbe\xef\0"))
    raw += maker._record(b"\1", 20, SECTOR, 2, 0) + noted(maker._record(b"F", 22, SECTOR, 2, 0), name)
    disc = Disc(io.BytesIO(raw.ljust(22 * SECTOR, b"\0") + b"".join(folders)))
    assert disc.files == () and disc.unseen.startswith("Not all of it")


@pytest.mark.parametrize(
    ("offset", "new", "what"),
    [
        (0, b"\x05", "impossible entry"),  # shorter than any entry
        (32, b"\xf0", "impossible entry"),  # a name longer than the entry
        (32, b"\0", "impossible entry"),  # no name at all
        (26, b"\x01", "impossible entry"),  # its sectors alternate with those of another file
    ],
)
def test_an_impossible_entry_is_damage(image: bytes, offset: int, new: bytes, what: str) -> None:
    with pytest.raises(DiscError, match=what):
        Disc(io.BytesIO(changed(image, folder_at(image) + offset, new)))


def test_a_name_that_would_be_a_path_or_cannot_be_seen_is_made_harmless(image: bytes) -> None:
    names = {"two.gguf": "../..//x", "empty.txt": "a\0b\u202ec.txt"}
    for old, new in names.items():
        image = image.replace(f"{old};1".encode("utf-16-be"), f"{new[: len(old)]};1".encode("utf-16-be"))
    assert set(contents(image)) == {"SHA256SUMS", LONG_NAME, "..\ufffd..\ufffd\ufffdx", "a\ufffdb\ufffdc.txt"}


def test_a_drive_that_gives_less_than_it_is_asked_for_is_asked_again(image: bytes) -> None:
    class Slow(io.BytesIO):
        def read(self, size: int | None = -1) -> bytes:
            return super().read(min(size or 0, 700))

    disc = Disc(Slow(image))
    assert {file.path: disc.open(file).read() for file in disc.files} == contents(image)


def test_a_drive_that_gives_nothing_any_more_is_not_the_end_of_a_file(image: bytes) -> None:
    class Dry(io.BytesIO):
        dry = False

        def read(self, size: int | None = -1) -> bytes:
            return b"" if self.dry else super().read(size)

    source = Dry(image)
    disc = Disc(source)
    source.dry = True
    with pytest.raises(DiscError, match="ends too early"):
        disc.open(disc.files[0]).read()


def test_the_limits_leave_room_for_every_real_disc() -> None:
    assert reader.MAX_PIECES * maker.LARGEST_PIECE > 10 * 1024**4
