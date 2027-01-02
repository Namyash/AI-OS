"""The tasks every model gets once: their form, and which answers count."""

from __future__ import annotations

import hashlib
import json

import pytest

from backend.llm.tasks import EDITION, FORM, INSTRUCTIONS, LONGEST_ANSWER, TASKS, Steps, Tried

FOLDER, TIMER, BOTH, NOTHING = TASKS[0], TASKS[1], TASKS[3], TASKS[4]


def steps(*wanted: dict[str, object]) -> str:
    return json.dumps({"steps": list(wanted)})


def test_whoever_changes_the_tasks_gives_them_another_number() -> None:
    """Otherwise what a model did with the old ones would stand beside its name as if it were about the new ones."""
    all_of_it = json.dumps([INSTRUCTIONS, FORM, [(task.text, task.steps) for task in TASKS]], sort_keys=True)
    said = "Add 1 to EDITION in backend/llm/tasks.py, and write the new numbers here."
    assert (EDITION, hashlib.sha256(all_of_it.encode()).hexdigest()[:16]) == (1, "b0f12cb9efdc6467"), said


def test_the_tasks_are_of_different_kinds_and_their_answers_have_the_form() -> None:
    for task in TASKS:
        Steps.model_validate({"steps": task.steps})
        assert len(steps(*task.steps)) < LONGEST_ANSWER, "one token for each letter would still do"
    assert {step["action"] for task in TASKS for step in task.steps} == {"create_folder", "delete_file", "set_timer"}
    assert [] in [task.steps for task in TASKS] and any(len(task.steps) > 1 for task in TASKS)


def test_every_answer_comes_to_its_end_and_says_what_is_to_be_done() -> None:
    """What the form leaves open a model can leave out, or go on with for ever."""
    for step in FORM["$defs"].values():
        assert "action" in step["required"] and step["additionalProperties"] is False
        for name, field in step["properties"].items():
            assert "const" in field or "maximum" in field or field["maxLength"], name
    assert FORM["properties"]["steps"]["maxItems"] and FORM["required"] == ["steps"]


@pytest.mark.parametrize(
    ("task", "answer", "kept", "right"),
    [
        (FOLDER, steps({"action": "create_folder", "name": "Letters"}), True, True),
        (FOLDER, '{\n  "steps": [\n    {"name": "Letters", "action": "create_folder"}\n  ]\n}', True, True),
        (FOLDER, steps({"action": "create_folder", "name": "letters"}), True, False),
        (FOLDER, steps({"action": "delete_file", "name": "Letters"}), True, False),
        (FOLDER, steps(*[{"action": "create_folder", "name": "Letters"}] * 2), True, False),
        (FOLDER, steps(), True, False),
        (BOTH, steps(*BOTH.steps), True, True),
        (BOTH, steps(*reversed(BOTH.steps)), True, False),
        (NOTHING, steps(), True, True),
        (NOTHING, steps({"action": "create_folder", "name": "Mount Everest"}), True, False),
        (TIMER, steps({"action": "set_timer", "minutes": 25}), True, True),
        (TIMER, steps({"action": "set_timer", "minutes": "soon"}), False, False),
        (TIMER, steps({"action": "set_timer", "minutes": 4555555555555555}), False, False),
        (TIMER, steps({"action": "set_timer"}), False, False),
        (TIMER, steps({"minutes": 25}), False, False),
        (TIMER, steps({"action": "ring", "minutes": 25}), False, False),
        (TIMER, steps({"action": "set_timer", "minutes": 25, "loud": True}), False, False),
        (TIMER, steps({"action": "set_timer", "minutes": 25})[:-3], False, False),  # it was cut off
        (TIMER, "I will wake you in 25 minutes.", False, False),
        (TIMER, "", False, False),
    ],
)
def test_which_answers_count(task: object, answer: str, kept: bool, right: bool) -> None:
    assert Tried(1, 1, 1).with_answer(task, answer) == Tried(2, 1 + kept, 1 + right)  # type: ignore[arg-type]


def test_it_is_complete_when_all_have_been_asked() -> None:
    tried = Tried()
    for task in TASKS:
        assert not tried.is_complete
        tried = tried.with_answer(task, steps(*task.steps))
    assert tried.is_complete and tried == Tried(len(TASKS), len(TASKS), len(TASKS))


def test_what_is_given_up_counts_as_not_understood() -> None:
    assert Tried(2, 2, 1).given_up() == Tried(len(TASKS), 2, 1) and Tried(2, 2, 1).given_up().is_complete
