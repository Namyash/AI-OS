"""PROJECT_PLAN.md: a box is ticked only after its proof, and the numbers at the top say the same as the boxes below.

The plan is where the owner sees how far the project is. Numbers kept by hand would drift from the boxes within weeks.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from pathlib import Path

PLAN = (Path(__file__).resolve().parents[1] / "PROJECT_PLAN.md").read_text(encoding="utf-8")
PHASE_TABLE = PLAN[PLAN.index("### 4.1 ") : PLAN.index("### 4.2 ")]
Box = tuple[bool, str]


def read_plan() -> tuple[dict[int, dict[str, list[Box]]], dict[int, Counter[str]]]:
    """(phase -> heading -> its boxes, phase -> how many of its parts are done, partly there and open)."""
    boxes: dict[int, dict[str, list[Box]]] = defaultdict(lambda: defaultdict(list))
    parts: dict[int, Counter[str]] = defaultdict(Counter)
    phase, heading = None, ""
    for line in PLAN.splitlines():
        if title := re.match(r"(#+) (.+)", line):
            heading = title[2]
            if named := re.match(r"(?:\d+\. )?Phase (\d)", heading):
                phase = int(named[1])
            elif title[1] == "##":
                phase = None
        elif phase is not None and (box := re.match(r"- \[([ x])\] (.+)", line)):
            boxes[phase][heading].append((box[1] == "x", box[2]))
        elif phase is not None and (state := re.match(r"\|[^|]+\| \**(done|partly|open)\b", line)):
            parts[phase][state[1]] += 1
    # Phase 0 has no steps: each of its boxes is one of its parts.
    parts[0].update("done" if box else "open" for box, _ in boxes[0]["Phase 0: the design"])
    return boxes, parts


BOXES, PARTS = read_plan()
STEPS = {
    phase: {heading: found for heading, found in headings.items() if re.match(r"M\d\.\d", heading)}
    for phase, headings in BOXES.items()
}


def ticked(boxes: list[Box]) -> int:
    return sum(done for done, _ in boxes)


def test_the_plan_was_read() -> None:
    assert sorted(BOXES) == sorted(PARTS) == list(range(8))
    assert all(STEPS[phase] for phase in range(1, 8))
    headings = re.findall(r"(?m)^#### (M\d\.\d.*)$", PLAN)
    assert sorted(headings) == sorted(heading for steps in STEPS.values() for heading in steps), "a step without boxes"


def test_every_part_has_a_state_that_is_counted() -> None:
    """A state in other words, like "nearly done", would drop out of all numbers without a sign."""
    tables = re.findall(r"(?m)^\| Part \| State .*\n\|[-| ]+\n((?:\|.*\n)+)", PLAN)
    rows = [row for table in tables for row in table.splitlines()]
    assert len(rows) == sum(parts.total() for phase, parts in PARTS.items() if phase > 0), [
        row for row in rows if not re.match(r"\|[^|]+\| \**(done|partly|open)\b", row)
    ]


def test_the_proof_is_the_last_box_of_every_step_and_is_ticked_last() -> None:
    for steps in STEPS.values():
        for heading, boxes in steps.items():
            proofs = [number for number, (_, text) in enumerate(boxes) if text.startswith("**Proof:**")]
            assert proofs == [len(boxes) - 1], heading
            assert not boxes[-1][0] or ticked(boxes) == len(boxes), f"{heading}: proven, but not all of it is built"


def test_a_phase_is_finished_only_when_everything_in_it_is() -> None:
    for phase in range(1, 8):
        *others, (finished, text) = [box for boxes in BOXES[phase].values() for box in boxes]
        assert text.startswith(f"**Phase {phase} is finished:**")
        everything = ticked(others) == len(others) and set(PARTS[phase]) == {"done"}
        assert finished == everything, f"phase {phase}"


def test_the_table_of_phases_agrees_with_the_boxes() -> None:
    for phase in range(8):
        row = re.search(rf"(?m)^\| {phase} \|.*$", PHASE_TABLE)
        assert row is not None
        steps, boxes = STEPS[phase].values(), [box for found in BOXES[phase].values() for box in found]
        counts = [
            f"{PARTS[phase]['done']} of {PARTS[phase].total()}",
            f"{sum(ticked(step) == len(step) for step in steps)} of {len(steps)}" if steps else "none",
            f"{ticked(boxes)} of {len(boxes)}",
        ]
        assert " | ".join(counts) in row[0], f"phase {phase}: the boxes say {' | '.join(counts)}"


def test_every_sentence_with_a_number_agrees_with_the_boxes() -> None:
    of_phase = {phase: [box for found in headings.values() for box in found] for phase, headings in BOXES.items()}
    boxes = [box for found in of_phase.values() for box in found]
    parts = sum(PARTS.values(), Counter[str]())
    steps = [step for found in STEPS.values() for step in found.values()]
    finished = sum(ticked(found) == len(found) for found in of_phase.values())
    for sentence in (
        f"Phases finished | {finished} of {len(of_phase)}",
        f"{ticked(boxes)} of {len(boxes)} boxes are ticked",
        f"{parts['done']} of {parts.total()} planned parts are finished, {parts['partly']} are partly there, "
        f"{parts['open']} are open",
        f"{sum(ticked(step) < len(step) for step in steps)} steps are left",
    ):
        anywhere = re.findall(re.sub(r"\d+", r"\\d+", re.escape(sentence)), PLAN)
        assert set(anywhere) == {sentence}, f"the boxes say: {sentence}"
