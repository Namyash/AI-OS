"""Whose turn it is: a person before the system, and never two at once."""

from __future__ import annotations

import threading
import time

import pytest

from backend.core.errors import AssistantBusy
from backend.llm import turn as module
from backend.llm.turn import Turn
from backend.tests.llm.scripted_engine import HANG_TIMEOUT


@pytest.fixture
def turn() -> Turn:
    return Turn()


def test_one_at_a_time(turn: Turn) -> None:
    turn.take()
    with pytest.raises(AssistantBusy):
        turn.take()
    assert turn.take_aside(lambda: None) is False, "and the system does not push in"
    turn.give_back()
    turn.take()


def works_aside(turn: Turn) -> tuple[threading.Event, threading.Thread]:
    """Something that the system does by itself, until it is told to give way."""
    told = threading.Event()
    assert turn.take_aside(told.set)
    worker = threading.Thread(target=lambda: told.wait(HANG_TIMEOUT) and turn.give_back())
    worker.start()
    return told, worker


def test_the_system_gives_way_to_a_person(turn: Turn) -> None:
    told, worker = works_aside(turn)
    assert turn.take_aside(lambda: None) is False and not told.is_set(), "but not to itself"
    began = time.monotonic()
    turn.take()
    assert told.is_set()
    worker.join(HANG_TIMEOUT)
    with pytest.raises(AssistantBusy):
        turn.take()
    assert time.monotonic() - began < module.GIVE_WAY_SECONDS / 2, "and nobody waits longer than for that"


def test_of_two_people_at_once_one_gets_it_and_the_other_hears_so_soon(turn: Turn) -> None:
    told = threading.Event()
    assert turn.take_aside(told.set)
    outcomes: list[str] = []

    def want() -> None:
        try:
            turn.take()
            outcomes.append("mine")
        except AssistantBusy:
            outcomes.append("busy")

    people = [threading.Thread(target=want) for _ in range(2)]
    for person in people:
        person.start()
    assert told.wait(HANG_TIMEOUT)
    turn.give_back()
    for person in people:
        person.join(module.GIVE_WAY_SECONDS / 2)
    assert sorted(outcomes) == ["busy", "mine"]


def test_what_does_not_give_way_does_not_hold_up_a_person_for_ever(turn: Turn, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(module, "GIVE_WAY_SECONDS", 0.05)
    assert turn.take_aside(lambda: None)
    with pytest.raises(AssistantBusy):
        turn.take()
    turn.give_back()
    turn.take()
