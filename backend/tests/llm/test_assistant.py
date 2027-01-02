"""Which model is in use: loading, switching, failing, crashing, and what is left of it after a restart."""

from __future__ import annotations

import threading
import time
from dataclasses import replace
from pathlib import Path

import pytest

from backend.core.errors import ModelRefused
from backend.llm import assistant as module
from backend.llm.assistant import MOST_CRASHES, NOT_LOADED, InUse
from backend.tests.llm.talk_support import GIB, TOY, Place, wait_for
from model_runtime.adapters.llama_cpp import EngineError, EngineUnavailable
from model_runtime.manager.machine import Machine
from model_runtime.tests.toy_model import GIVES_NUMBERS, toy_model


@pytest.fixture
def place(tmp_path: Path) -> Place:
    return Place(tmp_path, "small", "other")


def test_a_model_is_loaded_when_the_person_wants_it(place: Place) -> None:
    assert place.assistant.look() == InUse()
    place.engine.loads.clear()
    loading = place.assistant.use("small.gguf")
    assert loading == InUse("loading", "small.gguf", "The small") == place.assistant.look()
    place.engine.loads.set()
    assert place.settled() == InUse("ready", "small.gguf", "The small")
    assert place.remembered() == ["small.gguf"] and place.assistant.context() == 1000


def test_whoever_wants_to_know_hears_of_every_model_that_is_ready(place: Place) -> None:
    ready: list[tuple[str, str]] = []
    place.assistant._when_ready = lambda model: ready.append((model.file, place.assistant.look().state))
    place.use("small")
    place.engine.cannot_load.add("other")
    place.use("other")
    place.engine.loads.clear()
    place.assistant.use("small.gguf")
    place.assistant.stop_using()  # before it is loaded
    place.engine.loads.set()
    wait_for(lambda: "load" not in {thread.name for thread in threading.enumerate()}, "the end of all loading")
    assert ready == [("small.gguf", "ready")]


def test_nobody_hears_of_a_model_that_is_not_wanted_any_more_when_it_is_ready(place: Place) -> None:
    ready: list[InUse] = []
    remember = place.assistant._remember

    def changes_their_mind(file: str | None) -> None:
        remember(file)
        if file is not None:  # it is loaded, and this is the last moment
            place.assistant._remember = remember  # type: ignore[method-assign]
            place.assistant.stop_using()

    place.assistant._remember, place.assistant._when_ready = changes_their_mind, ready.append  # type: ignore[method-assign]
    place.assistant.use("small.gguf")
    wait_for(lambda: "load" not in {thread.name for thread in threading.enumerate()}, "the end of loading")
    assert ready == [] and place.assistant.look() == InUse()


def test_another_model_takes_the_place_of_the_first(place: Place) -> None:
    place.use("small")
    place.engine.calls.clear()
    assert place.use("other").file == "other.gguf"
    assert place.engine.calls == ["unload small", "load other"] and place.remembered() == ["other.gguf"]


def test_should_the_machine_stop_while_a_model_is_loaded_it_is_not_tried_again_by_itself(place: Place) -> None:
    place.use("small")
    place.engine.loads.clear()
    place.assistant.use("other.gguf")
    wait_for(lambda: "load other" in place.engine.calls, "the loading")
    assert place.remembered() == []
    place.engine.loads.set()
    place.settled()


def test_loading_does_not_go_on_for_ever(place: Place, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(module, "LOADING_SECONDS", 0.05)
    place.engine.loads.clear()
    assert place.use("small").state == "failed"


def test_whoever_changes_their_mind_gets_what_they_wanted_last(place: Place) -> None:
    place.engine.loads.clear()
    place.assistant.use("small.gguf")
    wait_for(lambda: "load small" in place.engine.calls, "the first one")
    place.assistant.use("other.gguf")
    place.engine.loads.set()
    assert place.settled() == InUse("ready", "other.gguf", "The other")
    wait_for(lambda: place.remembered() == ["other.gguf"], "the note about it")
    assert place.assistant.look().file == "other.gguf"
    wait_for(lambda: "load" not in {thread.name for thread in threading.enumerate()}, "the first one to give up")


def test_a_model_that_came_in_a_moment_ago_is_found(place: Place) -> None:
    place.put("new")
    assert place.use("new").state == "ready"
    assert place.engine.calls == ["look again", "load new"]


def test_what_cannot_work_is_refused_with_a_way_out(place: Place) -> None:
    place.put("broken", TOY[:1000])
    place.put("numbers", toy_model(more=GIVES_NUMBERS))
    for file, reason, text in (
        ("missing.gguf", "not-there", "not here any more"),
        ("broken.gguf", "unusable", "not complete"),
        ("numbers.gguf", "unusable", "does not talk"),
    ):
        with pytest.raises(ModelRefused) as caught:
            place.assistant.use(file)
        assert caught.value.reason == reason and text in str(caught.value.detail)
    place.machine = Machine(8 * GIB, 1000, 4, 3, ())
    with pytest.raises(ModelRefused) as caught:
        place.assistant.use("small.gguf")
    assert caught.value.reason == "too-large" and "is here and fits" not in str(caught.value.detail)
    assert place.assistant.look() == InUse() and place.engine.calls == []


def test_a_model_that_is_too_large_comes_with_the_name_of_one_that_fits(
    place: Place, monkeypatch: pytest.MonkeyPatch
) -> None:
    models = place.library.models()
    sized = [replace(one, fit="too large" if one.file == "small.gguf" else "fits") for one in models]
    monkeypatch.setattr(place.library, "models", lambda: sized)
    with pytest.raises(ModelRefused) as caught:
        place.assistant.use("small.gguf")
    assert str(caught.value.detail).endswith("The other is here and fits.")


def test_a_model_that_cannot_be_loaded_says_so_and_is_not_tried_again_by_itself(place: Place) -> None:
    place.engine.cannot_load.add("small")
    failed = place.use("small")
    assert (failed.state, failed.file) == ("failed", "small.gguf") and failed.message.startswith(
        "It could not be loaded."
    )
    assert place.assistant.look() == failed and place.remembered() == []
    assert place.use("other").state == "ready"


def test_a_model_that_crashes_is_loaded_again_but_not_for_ever(place: Place) -> None:
    place.use("small")
    for _ in range(MOST_CRASHES):
        place.engine.loads.clear()
        place.engine.crash()
        again = place.assistant.look()
        assert (again.state, again.message) == ("loading", "It has ended by itself and is being loaded again.")
        place.engine.loads.set()
        assert place.settled().state == "ready"
    place.engine.crash()
    failed = place.assistant.look()
    assert (failed.state, failed.message) == ("failed", "It has ended by itself again and again.")
    assert place.use("small").state == "ready", "the person may try as often as they want"
    place.engine.crash()
    assert place.assistant.look().state == "loading"


def test_a_wish_at_the_moment_of_a_crash_counts_more_than_the_crash(
    place: Place, monkeypatch: pytest.MonkeyPatch
) -> None:
    place.use("small")
    place.engine.crash()
    models = place.engine.models

    def meanwhile() -> object:
        found = models()
        monkeypatch.setattr(place.engine, "models", models)
        place.assistant.use("other.gguf")
        return found

    monkeypatch.setattr(place.engine, "models", meanwhile)
    assert place.assistant.look().file == "other.gguf"
    assert place.settled() == InUse("ready", "other.gguf", "The other")


def test_an_engine_that_is_away_is_not_the_fault_of_the_model(place: Place) -> None:
    place.engine.away = True
    assert place.assistant.look().state == "unavailable"
    place.engine.away = False
    place.use("small")
    place.engine.away = True
    away = place.assistant.look()
    assert (away.state, away.file) == ("unavailable", "small.gguf")
    place.engine.away = False
    assert place.assistant.look().state == "ready"
    place.engine.loads.clear()
    place.assistant.use("other.gguf")
    wait_for(lambda: "load other" in place.engine.calls, "the loading")
    place.assistant._pause = lambda _seconds: None if place.engine.away else time.sleep(0.001)
    looks = [place.assistant.look().state for _ in range(1)]
    place.engine.away = True
    place.settled()
    place.engine.away = False
    failed = place.assistant.look()
    assert looks == ["loading"]
    assert (failed.state, failed.message) == ("failed", "The engine for AI models did not answer.")


def test_a_file_that_the_engine_does_not_take_cannot_be_used(place: Place, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(place.engine, "look_again", lambda: None)  # it never hears of the next one
    place.put("late")
    refused = place.use("late")
    assert (refused.state, refused.file, refused.message) == ("failed", "late.gguf", NOT_LOADED)
    # The engine only says that it did not work. So the person hears everything that it can be: a checksum that matches
    # and enough memory leave one reason, and that has to be among them.
    assert all(reason in NOT_LOADED for reason in ("too new for this system", "damaged", "memory"))


def test_how_much_a_model_can_remember_is_only_known_while_it_is_loaded(place: Place) -> None:
    place.use("small")
    place.engine.crash()
    with pytest.raises(EngineUnavailable):
        place.assistant.context()


def test_a_model_is_no_longer_used_although_the_engine_does_not_let_go_of_it(
    place: Place, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuses(_model: str) -> None:
        raise EngineError("not now")

    place.use("small")
    monkeypatch.setattr(place.engine, "unload", refuses)
    assert place.assistant.stop_using() == InUse() == place.assistant.look() and place.remembered() == []


def test_using_none_frees_the_memory_and_stays_so_after_a_restart(place: Place) -> None:
    place.use("small")
    assert place.assistant.stop_using() == InUse() and place.engine.calls[-1] == "unload small"
    assert place.remembered() == []
    place.engine.loads.clear()
    place.assistant.use("other.gguf")
    wait_for(lambda: "load other" in place.engine.calls, "the loading")
    place.assistant.stop_using()
    place.engine.loads.set()
    place.restart()
    place.assistant.resume()
    assert place.assistant.look() == InUse()


def test_after_a_restart_the_last_model_is_loaded_again_once_the_engine_is_there(place: Place) -> None:
    place.use("small")
    place.engine.unload("small")
    place.restart()
    place.engine.away = True
    looks = []

    def later(_seconds: float) -> None:
        looks.append(1)
        place.engine.away = len(looks) < 3

    place.assistant._pause = later
    place.assistant.resume()
    assert place.settled() == InUse("ready", "small.gguf", "The small") and len(looks) >= 3


def test_a_model_that_is_still_loaded_after_a_restart_of_ours_is_taken_as_it_is(place: Place) -> None:
    place.use("small")
    place.restart()
    place.engine.calls.clear()
    place.assistant.resume()
    assert place.settled() == InUse("ready", "small.gguf", "The small") and place.engine.calls == []


def test_after_a_restart_the_person_comes_first(place: Place) -> None:
    place.use("small")
    place.restart()
    place.use("other")
    place.assistant.resume()
    assert place.settled().file == "other.gguf"


def test_the_person_also_comes_first_when_the_engine_was_late(place: Place) -> None:
    place.use("small")
    place.engine.unload("small")
    place.restart()
    place.engine.away = True

    def meanwhile(_seconds: float) -> None:
        if place.engine.away:
            place.engine.away = False
            place.assistant._pause = lambda _seconds: time.sleep(0.001)
            place.assistant.use("other.gguf")

    place.assistant._pause = meanwhile
    place.assistant.resume()
    assert place.settled().file == "other.gguf"


def test_a_last_model_that_is_gone_is_no_reason_not_to_start(place: Place) -> None:
    place.use("small")
    (place.folder / "small.gguf").unlink()
    place.restart()
    place.assistant.resume()
    assert place.assistant.look() == InUse()


def test_a_mistake_of_ours_ends_the_loading_too(place: Place, monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*_arguments: object) -> None:
        raise ArithmeticError("a mistake")

    monkeypatch.setattr(place.assistant, "_bring_up", broken)
    assert place.use("small").state == "failed"
