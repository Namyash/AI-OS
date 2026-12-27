"""The disc with models that the image test puts into the installed system's drive: one good model, and three that must
not come in. It is made by the same tool a person uses (scripts/vm/make_model_disc.py), on the computer that runs the
test.
"""

from __future__ import annotations

import tempfile
from pathlib import Path
from unittest import mock

from model_runtime.store.disc import Disc
from model_runtime.tests.toy_model import toy_model
from scripts.vm import make_model_disc as maker

GOOD, DAMAGED, HUGE = "Toy model", "Bad model", "Big model"  # what they call themselves, all equally long
# In the order in which the page shows them: what cannot be brought in comes first, and is read without scrolling.
FILES = {
    "1-letter.gguf": b"Dear Sir or Madam, this is a letter and not a model.",
    "2-huge.gguf": toy_model().replace(GOOD.encode(), HUGE.encode()),
    "3-damaged.gguf": toy_model().replace(GOOD.encode(), DAMAGED.encode()),
    "4-toy.gguf": toy_model(),
}
CLAIMED_PIECES = 2000  # of 4 GB each: more than fits on any disk


def _lay_down(entry: maker._Entry, sector: int, real=maker._Entry.lay_down) -> int:
    """The huge file says that it goes on for 8 TB more. Only its start is really there."""
    after = real(entry, sector)
    if entry.name == "2-huge.gguf":
        entry.pieces += [(after + number, maker.LARGEST_PIECE) for number in range(CLAIMED_PIECES)]
    return after


def write_models_disc(image: Path) -> None:
    with tempfile.TemporaryDirectory() as folder:
        paths = [Path(folder, name) for name in FILES]
        for path in paths:
            path.write_bytes(FILES[path.name])
        with mock.patch.object(maker._Entry, "lay_down", _lay_down), image.open("wb") as disc:
            maker.write_disc(disc, paths)
    with image.open("r+b") as disc:
        start, size = next(file.pieces[0] for file in Disc(disc).files if file.path == "3-damaged.gguf")
        disc.seek(start + size - 100)
        before = disc.read(1)
        disc.seek(start + size - 100)
        disc.write(bytes([before[0] ^ 1]))
