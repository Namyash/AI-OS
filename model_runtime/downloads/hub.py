"""What huggingface.co knows: which models there are, which files belong to one, and the files themselves.

All of it is written by strangers. So of every answer only the fields that are needed are taken, each only when it looks
as it should, and an entry that does not is left out. A name is shown, and asked for; it is never opened as a path.

How the hub answers was looked up on 26 December 2026: https://huggingface.co/.well-known/openapi.md
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass
from time import monotonic
from typing import Any
from urllib.parse import quote, urlencode

from model_runtime.downloads.internet import REFUSED, Answer, HubError, Internet, Wait
from model_runtime.store.folder import ENDING

HUB = "https://huggingface.co"
PATIENCE = 10.0  # seconds for a question; whoever asked is waiting
MOST_REPOSITORIES, MOST_FILES = 30, 500
LARGEST_ANSWER = 4 * 1024**2  # bytes. One with a thousand files has a quarter of a megabyte
LARGEST_LIST = 200 * 1024  # of the files as we pass it on; the backend reads at most 256 KiB
LONGEST_PATH = 300  # letters

NOT_FOUND, GATED, CHECKSUM = "not-found", "gated", "checksum"

_NAME = r"[A-Za-z0-9_][A-Za-z0-9._-]{0,95}"
_REPOSITORY = re.compile(rf"(?:{_NAME}/)?{_NAME}")
_REVISION = re.compile(r"[0-9a-f]{40}")
_CHECKSUM = re.compile(r"[0-9a-f]{64}")
_LICENCE = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ._+-]{0,59}")
_PLACE = re.compile(r"bytes (\d{1,18})-(\d{1,18})/(\d{1,18})")


def is_repository(value: object) -> bool:
    return isinstance(value, str) and _REPOSITORY.fullmatch(value) is not None and ".." not in value


def is_revision(value: object) -> bool:
    return isinstance(value, str) and _REVISION.fullmatch(value) is not None


def is_checksum(value: object) -> bool:
    return isinstance(value, str) and _CHECKSUM.fullmatch(value) is not None


def is_model_file(value: object) -> bool:
    """A file as the hub names it, with its folders, that ends in ``.gguf``."""
    return (
        isinstance(value, str)
        and len(value) <= LONGEST_PATH
        and value.isprintable()
        and "\\" not in value
        and value.lower().endswith(ENDING)
        and all(part.strip(".") for part in value[: -len(ENDING)].split("/"))
    )


@dataclass(frozen=True, slots=True)
class Wanted:
    """A file, exactly as it was shown to the person who allowed it."""

    repository: str
    revision: str
    file: str
    size_bytes: int
    sha256: str


@dataclass(frozen=True, slots=True)
class Repository:
    id: str
    licence: str | None  # None when its publisher names none
    downloads: int
    gated: bool  # whether it is only given to people with an account


class Hub:
    def __init__(self, internet: Internet) -> None:
        self._internet = internet

    # ---------------------------------------------------------------------------------------------- questions
    def search(self, words: str) -> dict[str, Any]:
        """What fits these words and has model files, the most downloaded first."""
        question = {"search": words, "filter": "gguf", "sort": "downloads", "direction": -1, "limit": MOST_REPOSITORIES}
        entries = self._ask("/api/models", question, ("downloads", "gated", "tags"))
        if not isinstance(entries, list):
            raise _unreadable()
        found = [repository for entry in entries if (repository := _repository(entry))]
        found.sort(key=lambda repository: -repository.downloads)
        return {"repositories": [asdict(repository) for repository in found[:MOST_REPOSITORIES]]}

    def files(self, repository: str) -> dict[str, Any]:
        """The model files of a repository as it is at this moment, which ``revision`` names."""
        fields = ("sha", "gated", "tags", "cardData", "siblings")
        entry = self._ask(f"/api/models/{repository}", {"blobs": "true"}, fields)
        if not isinstance(entry, dict) or not is_revision(entry.get("sha")):
            raise _unreadable()
        return {
            "repository": repository,
            "licence": _licence(entry),
            "gated": _is_gated(entry),
            "revision": entry["sha"],
            "files": _short_enough(_files(entry.get("siblings"))),
        }

    def _ask(self, path: str, question: Mapping[str, object], fields: Iterable[str]) -> Any:
        """``fields``: which ones we need. Without naming them, everything comes: whole descriptions of every model."""
        query = urlencode([*question.items(), *(("expand[]", name) for name in fields)])
        with self._internet.ask(f"{HUB}{path}?{query}", Wait(monotonic() + PATIENCE)) as answer:
            if answer.status != 200:
                raise _refusal(answer)
            raw = answer.whole(LARGEST_ANSWER)
        try:
            return json.loads(raw)
        except (ValueError, RecursionError):
            raise _unreadable() from None

    # ---------------------------------------------------------------------------------------------- a file
    def content(self, wanted: Wanted, start: int, wait: Wait) -> tuple[Answer, int]:
        """The file from this byte on, and with which byte it really begins: this one, or the first. The caller closes
        the answer."""
        url = f"{HUB}/{wanted.repository}/resolve/{wanted.revision}/{quote(wanted.file)}"
        answer = self._internet.ask(url, wait, {"Range": f"bytes={start}-"} if start else None)
        try:
            return answer, _begins(answer, start, wanted.size_bytes)
        except BaseException:
            answer.close()
            raise


# ---------------------------------------------------------------------------------------------- reading the answers
def _unreadable() -> HubError:
    return HubError(REFUSED, "huggingface.co sent an answer that cannot be understood.")


def another_file() -> HubError:
    return HubError(CHECKSUM, "huggingface.co sends another file than the one that was shown. It was not kept.")


def _refusal(answer: Answer) -> HubError:
    """What an answer means that is not the one we want. For what is not there or secret, the hub says 401 as well."""
    code = answer.header("X-Error-Code")
    if code == "GatedRepo":
        return HubError(GATED, "This model is only given to people with an account there, which cannot be used here.")
    if answer.status in (401, 404, 410):
        return HubError(NOT_FOUND, "huggingface.co does not have this, or it is not open to everybody.")
    if answer.status == 429:
        message = "huggingface.co was asked too often from this network. Try again in some minutes."
        return HubError(REFUSED, message, passing=True)
    if answer.status == 408 or answer.status >= 500:
        message = f"huggingface.co has a problem of its own (answer {answer.status}). Try again later."
        return HubError(REFUSED, message, passing=True)
    return HubError(REFUSED, f"huggingface.co does not give this out (answer {answer.status}).")


def _begins(answer: Answer, start: int, size: int) -> int:
    """With which byte of the file the content of this answer begins, when it can be the file that is wanted."""
    if answer.status == 200:  # the whole file, also when we asked for less
        length = answer.header("Content-Length")
        if length and length != str(size):
            raise another_file()
        return 0
    if answer.status == 206:
        place = _PLACE.fullmatch(answer.header("Content-Range"))
        if place is None or [int(number) for number in place.groups()] != [start, size - 1, size]:
            raise another_file()
        return start
    if answer.status == 416:  # it ends before the byte we asked for
        raise another_file()
    raise _refusal(answer)


def _repository(entry: object) -> Repository | None:
    if not isinstance(entry, dict) or not is_repository(entry.get("id")) or not _is_count(entry.get("downloads")):
        return None
    return Repository(entry["id"], _licence(entry), entry["downloads"], _is_gated(entry))


def _is_count(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and 0 <= value < 2**53  # larger ones no page can read


def _is_gated(entry: Mapping[str, Any]) -> bool:
    """``false``, or how somebody gets it: "auto", "manual"."""
    return bool(entry.get("gated"))


def _licence(entry: Mapping[str, Any]) -> str | None:
    """The licence is one of the tags. When that says "other", the description may have its name."""
    tags = entry.get("tags")
    names = [tag.removeprefix("license:") for tag in _texts(tags) if tag.startswith("license:")]
    name = next((name for name in names if _LICENCE.fullmatch(name)), None)
    description = entry.get("cardData")
    own = description.get("license_name") if isinstance(description, dict) else None
    if name == "other" and isinstance(own, str) and _LICENCE.fullmatch(own):
        return f"other ({own})"
    return name


def _texts(value: object) -> list[str]:
    return [entry for entry in value if isinstance(entry, str)] if isinstance(value, list) else []


def _files(siblings: object) -> Iterable[dict[str, Any]]:
    """Those that are models and have a checksum. The hub has one for every large file."""
    for entry in siblings if isinstance(siblings, list) else []:
        large = entry.get("lfs") if isinstance(entry, dict) else None
        if not isinstance(large, dict):
            continue
        file, size, sha256 = entry.get("rfilename"), large.get("size"), large.get("sha256")
        if is_model_file(file) and is_checksum(sha256) and _is_count(size) and size:
            yield {"file": file, "size_bytes": size, "sha256": sha256}


def _short_enough(files: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """As many as can be passed on."""
    kept: list[dict[str, Any]] = []
    room = LARGEST_LIST
    for file in files:
        room -= len(json.dumps(file)) + 1
        if room < 0 or len(kept) == MOST_FILES:
            break
        kept.append(file)
    return kept
