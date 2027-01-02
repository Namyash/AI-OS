"""Says whether a model fits into this computer. Of one that nobody can talk to it says that instead.

usage: python3 -m model_runtime.manager <model file>

Exit status: 0 when the question could be answered, whatever the answer is; 1 when not, with the reason; 2 for a wrong
call.
"""

from __future__ import annotations

import sys
from collections.abc import Sequence
from pathlib import Path

from model_runtime.manager.fit import GIB, judge
from model_runtime.manager.machine import FAST_GENERATION, Machine, MachineError, read_machine
from model_runtime.manager.model_build import ModelBuild
from model_runtime.manager.model_file import ModelFileError, read_head
from model_runtime.manager.purpose import why_it_cannot_talk


def describe(machine: Machine) -> str:
    slow = "" if machine.generation >= FAST_GENERATION else ", an old one that will answer slowly"
    cards = f"graphics: {', '.join(machine.graphics)} (not used)" if machine.graphics else "no graphics card"
    return f"This computer: {machine.memory / GIB:.1f} GiB of memory, {machine.processors} processors{slow}, {cards}."


def main(arguments: Sequence[str]) -> int:
    if len(arguments) != 1:
        print(__doc__, file=sys.stderr)
        return 2
    path = Path(arguments[0])
    try:
        with path.open("rb") as file:
            head = read_head(file)
        model, machine = ModelBuild.of(head), read_machine()
    except (ModelFileError, MachineError, OSError) as error:
        print(error, file=sys.stderr)
        return 1
    print(why_it_cannot_talk(head) or judge(model, machine).in_words(path.stem))
    print(describe(machine))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
