"""What can be said about a file before it is fetched, from its name and its size alone.

The backend shows it beside every file, and the service goes by it when it is told to begin. The words are those of the
model store (model_runtime/manager/model_file.py), which finds out the same when it looks into the file.
"""

from __future__ import annotations

import re

GIB = 1024**3

_NUMBERED = re.compile(r"-\d{5}-of-(\d{5})\.gguf$", re.IGNORECASE)
# The part of a model that looks at pictures has this in its name, wherever it is published.
_FOR_PICTURES = "mmproj"


def room_needed(size: int, here: int = 0) -> int:
    """For a moment there are two of it: the download, and the copy that the store makes. ``here``: what has come in."""
    return 2 * size - here


def objection(file: str, size: int, room: int, here: int = 0) -> tuple[str, str] | None:
    """Why this file cannot be fetched, for programs and for a person. ``room``: what may be written to the disk."""
    parts = _NUMBERED.search(file)
    if parts and int(parts[1]) > 1:
        return "one-part", "This is one of several parts of a model. The model is needed as one file."
    if _FOR_PICTURES in file.rpartition("/")[2].lower():
        return "other-kind", "This file belongs to a model but is not one."
    if (needed := room_needed(size, here)) > room:
        for_it = f"for a moment it takes {needed / GIB:.1f} GiB, and there are {max(0, room) / GIB:.1f} GiB for it"
        return "no-room", f"There is not enough room on the disk: {for_it}."
    return None
