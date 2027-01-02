"""Every model is tried once, and nobody has to wait for that."""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
from pathlib import Path

import pytest

from backend.llm.tasks import EDITION, FORM, INSTRUCTIONS, LONGEST_ANSWER, TASKS, Tried
from backend.llm.trial import _Asking
from backend.tests.llm.talk_support import Place, wait_for
from backend.tests.llm.test_talk import say
from model_runtime.adapters.llama_cpp import EngineError, EngineUnavailable
from model_runtime.tests.provider_contract import written

ALL = len(TASKS)
RIGHT = [written({"steps": task.steps}) for task in TASKS]


@pytest.fixture
def place(tmp_path: Path) -> Place:
    place = Place(tmp_path, "small", "other", tries_them=True)
    place.engine.fills_in = [*RIGHT]
    return place


def tried(place: Place, name: str = "small") -> Tried:
    return next(model.tried for model in place.library.models() if model.file == f"{name}.gguf")


def wait_until_tried(place: Place, name: str = "small") -> Tried:
    wait_for(lambda: tried(place, name).is_complete, "the end of the trial")
    return tried(place, name)


def asked(place: Place) -> list[str]:
    """The tasks it was given so far."""
    return [messages[-1]["content"] for messages in place.engine.asked if messages[0]["content"] == INSTRUCTIONS]


def test_a_model_gets_every_task_once_it_is_loaded_and_how_it_did_stays(place: Place) -> None:
    place.use("small")
    assert wait_until_tried(place) == Tried(ALL, ALL, ALL)
    assert asked(place) == [task.text for task in TASKS]
    assert place.engine.forms == [FORM] * ALL and set(place.engine.most) == {LONGEST_ANSWER}
    ((stored,),) = place.rows("SELECT capabilities_json FROM model_configs WHERE source = 'small.gguf'")
    assert json.loads(stored) == {"tasks": {"edition": EDITION, "asked": ALL, "kept": ALL, "right": ALL}}
    assert tried(place, "other") == Tried(), "it says nothing about another one"


def test_it_is_not_tried_twice(place: Place, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)
    place.use("small")
    wait_until_tried(place)
    place.use("other")
    wait_until_tried(place, "other")
    place.use("small")
    place.restart()
    place.assistant.resume()
    place.settled()
    say(place, "Who are you?")
    assert len(asked(place)) == 2 * ALL
    assert caplog.text.count("a model was tried") == 2, "and nobody says that it was"


def test_what_it_answers_is_weighed(place: Place) -> None:
    place.engine.fills_in = [RIGHT[0], RIGHT[0], ["Of course."], ["{"] * (LONGEST_ANSWER + 1), RIGHT[4]]
    place.use("small")
    assert wait_until_tried(place) == Tried(ALL, 3, 2)


def test_a_person_goes_first_and_the_rest_follows_the_next_time(place: Place) -> None:
    place.engine.speaks.clear()
    assert place.use("small").state == "ready", "one can talk to it at once"
    wait_for(lambda: len(asked(place)) == 1, "the first task")
    trial = place.engine.writings[0]
    answer = place.talk.begin(None, "Who are you?")
    assert trial.stopped.is_set()
    place.engine.speaks.set()
    assert (event := answer.next(30)) is not None and event.text == "Hello, "
    assert tried(place) == Tried(), "an answer that was not finished says nothing"

    place.engine.fills_in = [*RIGHT]
    place.assistant.stop_using()
    place.use("small")
    assert wait_until_tried(place) == Tried(ALL, ALL, ALL)


def test_a_person_who_comes_while_a_task_is_prepared_does_not_wait_for_its_answer(place: Place) -> None:
    ready = Place(place.folder.parent / "another", "small")  # one that tries nothing by itself
    asking = _Asking(ready.engine, ready.use("small"))
    answer = ready.engine.answer
    ready.engine.answer = lambda *what: (asking.give_way(), answer(*what))[1]  # type: ignore[method-assign]
    assert asking.ask(TASKS[0]) is None and not ready.engine.writings[0].begun


def test_it_goes_on_with_the_task_it_was_at(place: Place) -> None:
    place.engine.fills_in = [RIGHT[0], RIGHT[1], [EngineUnavailable("busy")]]
    place.use("small")
    wait_for(lambda: len(asked(place)) == 3, "the third task")
    wait_for(lambda: tried(place) == Tried(2, 2, 2), "what it did until then")
    place.engine.fills_in = RIGHT[2:]
    place.assistant.stop_using()
    place.use("small")
    assert wait_until_tried(place) == Tried(ALL, ALL, ALL)
    assert asked(place)[3:] == [task.text for task in TASKS[2:]]


def test_whoever_wants_another_model_goes_first_as_well(place: Place) -> None:
    place.engine.speaks.clear()
    place.use("small")
    wait_for(lambda: len(asked(place)) == 1, "the first task")
    with place.talk.nobody_talks():
        place.assistant.use("other.gguf")
    place.engine.speaks.set()
    assert place.settled().file == "other.gguf"
    assert tried(place) == Tried()


def test_when_the_person_was_faster_it_is_left_for_the_next_time(place: Place) -> None:
    with place.talk.nobody_talks():
        place.use("small")
        wait_for(lambda: "load" not in {thread.name for thread in threading.enumerate()}, "the end of loading")
    assert tried(place) == Tried() and asked(place) == []


def test_a_model_that_ends_because_of_a_task_is_not_given_another(
    place: Place, caplog: pytest.LogCaptureFixture
) -> None:
    """Otherwise it would end again every time it is loaded, and after some times it would not be loaded any more."""
    place.engine.speaks.clear()
    place.use("small")
    wait_for(lambda: len(asked(place)) == 1, "the first task")
    answer = place.engine.answer
    place.engine.answer = lambda *what: (place.engine.crash(), answer_after_the_crash(answer, *what))[1]  # type: ignore
    place.engine.speaks.set()
    assert wait_until_tried(place) == Tried(ALL, 1, 1)
    place.engine.answer = answer  # type: ignore[method-assign]
    assert place.settled().state == "ready", "it is loaded again"
    assert say(place, "Who are you?")[1].problem == "" and len(asked(place)) == 1
    assert "could not be tried" in caplog.text


def answer_after_the_crash(_answer: object, *_what: object) -> object:
    raise EngineUnavailable("its program has ended")


def test_a_form_that_the_engine_cannot_force_on_a_model_is_the_end_of_its_trial(place: Place) -> None:
    place.engine.fills_in = [[EngineError("status 400")]]
    place.use("small")
    assert wait_until_tried(place) == Tried(ALL, 0, 0) and len(asked(place)) == 1


def test_an_engine_that_does_not_answer_says_nothing_about_the_model(place: Place) -> None:
    place.engine.speaks.clear()
    place.engine.fills_in = [[EngineUnavailable("the engine is away")]]
    place.use("small")
    wait_for(lambda: len(asked(place)) == 1, "the first task")
    place.engine.away = True
    place.engine.speaks.set()
    wait_for(lambda: place.turn.take_aside(lambda: None), "the end of the trial")
    place.turn.give_back()
    place.engine.away = False
    assert tried(place) == Tried()


@pytest.mark.parametrize("ours", ["tried", "remember_tried"])
def test_a_trial_that_cannot_be_stored_takes_nothing_away(
    place: Place, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, ours: str
) -> None:
    def broken(*_what: object) -> None:
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(place.library, ours, broken)
    assert place.use("small").state == "ready"
    wait_for(lambda: "a model could not be tried" in caplog.text, "the note in the log")
    assert say(place, "Who are you?")[1].problem == ""


def test_what_was_stored_about_other_tasks_says_nothing_about_these(place: Place) -> None:
    place.library.models()
    connection = sqlite3.connect(place.database)
    old = json.dumps({"tasks": {"edition": EDITION - 1, "asked": 9, "kept": 9, "right": 9}})
    connection.execute("UPDATE model_configs SET capabilities_json = ?", (old,))
    connection.commit()
    connection.close()
    assert tried(place) == Tried() == place.library.tried("small.gguf")
    place.use("small")
    assert wait_until_tried(place) == Tried(ALL, ALL, ALL)


def test_another_model_under_the_same_name_is_tried_anew(place: Place) -> None:
    place.use("small")
    wait_until_tried(place)
    (place.folder / "small.gguf").unlink()
    place.library.models()
    place.put("small")
    assert tried(place) == Tried()
    assert place.library.tried("missing.gguf") == Tried()
