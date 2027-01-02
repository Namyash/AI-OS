"""What lies in the disc drives, and which of it is a model that could be brought in.

A file is judged before anything is copied, and by the same rules when it is shown and when it is brought in.
"""

from __future__ import annotations

import errno
import posixpath
import re
from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from time import monotonic

from model_runtime.manager.checksum_list import read_list
from model_runtime.manager.fit import GIB, judge
from model_runtime.manager.machine import Machine, MachineError, read_machine
from model_runtime.manager.model_build import ModelBuild
from model_runtime.manager.model_file import ModelFileError, read_head
from model_runtime.manager.purpose import why_it_cannot_talk
from model_runtime.store.disc import Disc, DiscError, DiscFile, printable
from model_runtime.store.folder import ENDING, Folder, name_for
from model_runtime.store.waiting import Waiting

DRIVE = re.compile(r"sr\d{1,3}")
# So many models of a disc are shown. Looking at one takes a moment, on a slow drive some seconds, and somebody waits
# for the list: after so many seconds no further one is looked at.
MAX_MODELS = 30
PATIENCE = 6.0

_ENDINGS = (".gguf", ".ggu")  # on the oldest kind of disc an ending has three letters
_CHECKSUMS = re.compile(r"sha256sums?(\.txt)?", re.IGNORECASE)
_LARGEST_LIST, _MOST_LISTS = 64 * 1024, 8
_NO_MEDIUM = getattr(errno, "ENOMEDIUM", 123)


@dataclass(frozen=True, slots=True)
class Candidate:
    """A file on a disc that looks like a model."""

    path: str
    size_bytes: int
    name: str  # as the model calls itself
    checksum: bool  # whether the disc says what the checksum has to be
    reason: str | None  # why it cannot be brought in, for programs; None when it can
    message: str  # why not, or that one cannot talk to it, or whether it fits into the memory, for a person
    fit: str | None = None


class Drives:
    def __init__(self, dev: Path, folder: Folder, machine: Callable[[], Machine] = read_machine) -> None:
        self._dev, self._folder, self._machine = dev, folder, machine

    def names(self) -> list[str]:
        return sorted(path.name for path in self._dev.glob("sr*") if DRIVE.fullmatch(path.name))

    def open(self, drive: str) -> Disc:
        """The disc in a drive, which stays open until somebody closes it. ``DiscError`` when there is none."""
        try:
            source = (self._dev / drive).open("rb", buffering=0)
        except OSError as error:
            if error.errno == _NO_MEDIUM:
                raise DiscError("no-disc", "There is no disc in this drive.") from None
            raise DiscError("unreadable", "This drive cannot be read.") from error
        try:
            return Disc(source)
        except BaseException:
            source.close()
            raise

    def show(self) -> list[dict[str, object]]:
        """What is in every drive, as it is sent to the page."""
        until = monotonic() + PATIENCE
        return [self._show(drive, until) for drive in self.names()]

    def _show(self, drive: str, until: float) -> dict[str, object]:
        nothing: dict[str, object] = {
            "drive": drive,
            "label": "",
            "reason": None,
            "message": "",
            "models": [],
            "more": 0,
        }
        try:
            with self.open(drive) as disc:
                models = [file for file in disc.files if file.path.lower().endswith(_ENDINGS)]
                models.sort(key=lambda file: self._folder.has(name_for(file.path)))  # what is not here yet comes first
                shown: list[Candidate] = []
                for file in models[:MAX_MODELS]:
                    if shown and monotonic() > until:
                        break
                    shown.append(self.look_at(disc, file))
                if not models and disc.unseen:
                    raise DiscError("not-all-seen", f"No model was found on this disc. {disc.unseen}")
                more = len(models) - len(shown)
                return {**nothing, "label": disc.label, "models": [asdict(model) for model in shown], "more": more}
        except DiscError as error:
            return {**nothing, "reason": error.reason, "message": str(error)}

    def look_at(self, disc: Disc | Waiting, file: DiscFile) -> Candidate:
        """Whether the file could be brought in now, and if not, why."""
        called = name_for(file.path).removesuffix(ENDING)
        found = Candidate(file.path, file.size, called, False, None, "")
        try:
            found = replace(found, checksum=bool(checksums(disc, file)))
            with disc.open(file) as content:
                head = read_head(content)
            build = ModelBuild.of(head)
        except (ModelFileError, DiscError) as error:
            return replace(found, reason=error.reason, message=str(error))
        silent = why_it_cannot_talk(head)
        fit, message = (None, silent) if silent else self._judge(build)
        found = replace(found, name=head.title or called, message=message, fit=fit)
        if self._folder.has(name_for(file.path)):
            return replace(found, reason="already-there", message="A model with this file name is here already.")
        if file.size > (room := self._folder.room()):
            needs = f"it needs {file.size / GIB:.1f} GiB, and there are {room / GIB:.1f} GiB for models"
            return replace(found, reason="no-room", message=f"There is not enough room on the disk: {needs}.")
        if not disc.has_all_of(file):
            return replace(found, reason="cut-off", message="The disc is cut off: the end of this file is missing.")
        return found

    def _judge(self, build: ModelBuild) -> tuple[str | None, str]:
        try:
            answer = judge(build, self._machine())
        except MachineError as error:
            return None, str(error)
        return answer.fit, answer.in_words("This model")


def checksums(disc: Disc | Waiting, file: DiscFile) -> set[str]:
    """What the disc says the checksum of a file is: in a list in its folder or one above it, or in a file beside it."""
    folder, _, name = file.path.rpartition("/")
    said: set[str] = set()
    lists = 0
    for other in disc.files:
        above, _, beside = other.path.rpartition("/")
        for_this = above == folder and beside.lower() in {f"{name}.sha256".lower(), f"{name}.sha256sum".lower()}
        for_many = _CHECKSUMS.fullmatch(beside) and f"/{file.path}".startswith(f"/{above}/" if above else "/")
        if other.size > _LARGEST_LIST or not (for_this or for_many):
            continue
        lists += 1
        if lists > _MOST_LISTS:
            break
        with disc.open(other) as content:
            entries = read_list(content.read())
        for entry, checksum in entries:
            # A list says where a file lies as seen from its own folder. The names on the disc are shown cleaned, and so
            # these have to be compared.
            path = "/".join(map(printable, entry.replace("\\", "/").split("/")))
            if for_this:
                fits = path.rpartition("/")[2] in {"", name}
            else:
                fits = posixpath.normpath(posixpath.join(above, path)) == file.path
            if fits:
                said.add(checksum)
    return said
