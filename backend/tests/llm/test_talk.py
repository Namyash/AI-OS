"""Writing an answer: what the model gets to see, what the person sees, and what stays, however it ends."""

from __future__ import annotations

import re
from itertools import pairwise
from pathlib import Path

import pytest

from backend.core.errors import AssistantBusy, AssistantNotReady, MessageRefused
from backend.llm import talk as module
from backend.llm.talk import INSTRUCTIONS, Answer, Event
from backend.memory.conversations import NoSuchConversation
from backend.tests.llm.scripted_engine import HANG_TIMEOUT, UNTIL_STOPPED
from backend.tests.llm.talk_support import Place, wait_for
from model_runtime.adapters.llama_cpp import EngineUnavailable, Piece


@pytest.fixture
def place(tmp_path: Path) -> Place:
    place = Place(tmp_path, "small", "other")
    place.use("small")
    return place


def events_of(answer: Answer) -> list[Event]:
    events = []
    while not events or events[-1].name != "end":
        event = answer.next(HANG_TIMEOUT)
        assert event is not None, "the end never came"
        events.append(event)
    return events


def say(place: Place, question: str, conversation: str | None = None) -> tuple[str, Event]:
    answer = place.talk.begin(conversation, question)
    return answer.conversation.id, events_of(answer)[-1]


def stored(place: Place, conversation: str) -> list[tuple[str, str, str]]:
    return [(one.role, one.content, one.state) for one in place.conversations.one(conversation)[1]]


def test_the_words_come_one_after_the_other_and_question_and_answer_stay(place: Place) -> None:
    answer = place.talk.begin(None, "Who are you?")
    *pieces, end = events_of(answer)
    assert [(piece.name, piece.text) for piece in pieces] == [
        ("piece", "Hello, "),
        ("piece", "I am "),
        ("piece", "a script."),
    ]
    assert end.answer is not None and end.problem == ""
    assert (end.answer.id, end.answer.content, end.answer.state) == (answer.id, "Hello, I am a script.", "complete")
    assert end.answer.model_name == "The small" and answer.left_out == 0
    assert stored(place, answer.conversation.id) == [
        ("user", "Who are you?", "complete"),
        ("assistant", "Hello, I am a script.", "complete"),
    ]
    ((source,),) = place.rows("SELECT source FROM model_configs JOIN messages ON model_config_id = model_configs.id")
    assert source == "small.gguf"


def test_thoughts_are_passed_on_but_not_kept(place: Place) -> None:
    place.engine.says = [Piece("Hm. ", thinking=True), "Yes."]
    answer = place.talk.begin(None, "Is it so?")
    assert [(event.name, event.text) for event in events_of(answer)[:-1]] == [("thinking", "Hm. "), ("piece", "Yes.")]
    assert stored(place, answer.conversation.id)[1] == ("assistant", "Yes.", "complete")


def test_the_model_sees_the_conversation_in_turns_and_knows_what_it_can_do(place: Place) -> None:
    conversation, _ = say(place, "One")
    place.engine.says = [EngineUnavailable("gone")]
    say(place, "Two", conversation)  # nothing came of this one
    place.engine.says = ["Three it is."]
    say(place, "Three", conversation)
    assert place.engine.asked[-1] == [
        {"role": "system", "content": INSTRUCTIONS},
        {"role": "user", "content": "One"},
        {"role": "assistant", "content": "Hello, I am a script."},
        {"role": "user", "content": "Two\n\nThree"},
    ]


def test_the_model_is_not_told_what_it_cannot_do() -> None:
    """A small real model took "you cannot open files" and "if you do not know it, say so" for everything: 69 of 100
    answers were right. Told what it has to work with instead, 79 were."""
    assert not re.search(r"\b(cannot|not|never|unable)\b|n't", INSTRUCTIONS)
    assert "files" in INSTRUCTIONS and "internet" in INSTRUCTIONS, "or it makes up what is in them"


def test_of_a_long_conversation_it_sees_the_last_part_and_the_person_is_told(place: Place) -> None:
    """The scripted engine counts words, and remembers 1000 of them. A quarter stays free for the answer."""
    conversation, _ = say(place, "first " * 300)
    say(place, "second " * 200, conversation)
    answer = place.talk.begin(conversation, "third " * 300)
    events_of(answer)
    seen = place.engine.asked[-1]
    assert [one["role"] for one in seen] == ["system", "user", "assistant", "user"]
    assert seen[1]["content"].startswith("second") and answer.left_out == 2
    words = sum(len(one["content"].split()) + module.AROUND_A_MESSAGE for one in seen)
    assert words + place.engine.most[-1] == 1000 and place.engine.most[-1] >= 250


def test_a_conversation_that_is_too_long_begins_in_the_same_way_for_many_questions(place: Place) -> None:
    """The engine remembers what it has read for as long as that begins in the same way. After every new beginning it
    reads all of it again, which took a minute and a half with a small real model."""
    conversation, begins, words = None, [], []
    for number in range(40):
        conversation, _ = say(place, f"{number} " + "word " * 40, conversation)
        seen = place.engine.asked[-1]
        begins.append(seen[1]["content"].split()[0])
        words.append(sum(len(one["content"].split()) + module.AROUND_A_MESSAGE for one in seen))
        assert words[-1] + place.engine.most[-1] == 1000 and place.engine.most[-1] >= 250
    moves = sum(before != after for before, after in pairwise(begins))
    assert 3 <= moves <= 6, f"{moves} new beginnings in 40 questions: {begins}"
    assert min(words[12:]) > 300, "and it always sees a good part of it"


def test_a_long_text_from_a_moment_ago_is_not_left_out(place: Place) -> None:
    """Somebody pastes a text and asks something about it. It takes most of the room, but it is what matters."""
    conversation, _ = say(place, "old " * 200)
    say(place, "text " * 500, conversation)
    say(place, "What is it about?", conversation)
    assert [one["content"].split()[0] for one in place.engine.asked[-1][1:]] == ["text", "Hello,", "What"]


def test_after_a_restart_an_overlong_conversation_leaves_room_for_more_at_once(place: Place) -> None:
    conversation = None
    for number in range(14):
        conversation, _ = say(place, f"{number} " + "word " * 40, conversation)
    place.restart()
    place.use("small")
    begins = []
    for number in range(4):
        say(place, f"later {number}", conversation)
        begins.append(place.engine.asked[-1][1]["content"].split()[0])
    assert len(set(begins)) == 1 and int(begins[0]) >= 8, begins


def test_what_was_counted_once_is_not_counted_again_but_by_another_model(place: Place) -> None:
    conversation = None
    for number in range(5):
        conversation, _ = say(place, f"question {number}", conversation)
    place.engine.counted.clear()
    say(place, "one more", conversation)
    assert place.engine.counted == [INSTRUCTIONS, "one more", "Hello, I am a script.", "question 4"]
    place.use("other")
    place.engine.tokens_in_a_word = 10
    say(place, "and now", conversation)
    seen = [one["content"] for one in place.engine.asked[-1]]
    assert "question 0" not in seen, "for this one the same words are longer"


def test_when_the_last_exchange_is_long_nothing_else_stays(place: Place) -> None:
    """What is before it would still fit, but then the next question would have to move the beginning again."""
    conversation, _ = say(place, "first " * 121)
    say(place, "second " * 71, conversation)
    say(place, "text " * 371, conversation)
    assert place.engine.asked[-1][1]["content"].startswith("first "), "until here there is room for everything"
    say(place, "question " * 88, conversation)
    assert place.engine.asked[-1][1]["content"].startswith("text ")


def too_long(place: Place) -> str:
    conversation, _ = say(place, "long " * 300)
    say(place, "longer " * 300, conversation)
    say(place, "longest " * 300, conversation)
    assert place.engine.asked[-1][1]["content"].startswith("longer "), "something was left out"
    return conversation


def test_going_back_to_another_conversation_shows_that_one_from_its_beginning(place: Place) -> None:
    short, _ = say(place, "short")
    say(place, "still short", short)
    too_long(place)
    answer = place.talk.begin(short, "And here?")
    events_of(answer)
    assert place.engine.asked[-1][1]["content"] == "short" and answer.left_out == 0


def test_a_model_that_remembers_more_sees_more_of_the_same_conversation(place: Place) -> None:
    conversation = too_long(place)
    place.engine.context_of["other"] = 5000
    place.use("other")
    say(place, "And now?", conversation)
    assert place.engine.asked[-1][1]["content"].startswith("long ")


def test_a_question_that_does_not_fit_is_refused_and_not_stored(place: Place) -> None:
    with pytest.raises(MessageRefused) as caught:
        place.talk.begin(None, "word " * 900)
    assert caught.value.reason == "too-long" and "too long for this model" in str(caught.value.detail)
    assert place.conversations.all() == []
    assert say(place, "Short")[1].answer is not None, "and the next one works"


def test_it_can_be_stopped_and_what_was_written_stays(place: Place) -> None:
    place.engine.says = ["Once ", "upon ", UNTIL_STOPPED, "a time."]
    answer = place.talk.begin(None, "Tell me a story")
    assert [answer.next(HANG_TIMEOUT), answer.next(HANG_TIMEOUT)] == [Event("piece", "Once "), Event("piece", "upon ")]
    place.talk.stop()
    end = events_of(answer)[-1]
    assert end.answer is not None and (end.answer.state, end.answer.content) == ("stopped", "Once upon ")
    assert end.problem == "", "whoever has stopped it knows why it ends"
    assert stored(place, answer.conversation.id)[1] == ("assistant", "Once upon ", "stopped")
    place.talk.stop()  # there is nothing left to stop, and that is fine


def test_stopped_before_the_first_word_leaves_only_the_question(place: Place) -> None:
    place.engine.speaks.clear()
    answer = place.talk.begin(None, "Well?")
    answer.stop()
    end = events_of(answer)[-1]
    assert end.answer is not None and (end.answer.state, end.answer.content) == ("stopped", "")
    assert stored(place, answer.conversation.id) == [("user", "Well?", "complete")]


@pytest.mark.parametrize(
    ("says", "no_room", "state", "content", "problem"),
    [
        (["Half a ", EngineUnavailable("gone")], False, "failed", "Half a ", "ended by itself"),
        (["Half a ", ArithmeticError("ours")], False, "failed", "Half a ", "something went wrong"),
        ([], False, "failed", "", "gave no answer"),
        (["As much as fits"], True, "stopped", "As much as fits", "all the model can remember"),
    ],
)
def test_an_answer_that_does_not_come_to_its_end_says_why(
    place: Place, says: list[str | Exception], no_room: bool, state: str, content: str, problem: str
) -> None:
    place.engine.says, place.engine.runs_out_of_room = list(says), no_room
    conversation, end = say(place, "Well?")
    assert end.answer is not None and (end.answer.state, end.answer.content) == (state, content)
    assert problem in end.problem and end.problem.endswith(".")
    assert stored(place, conversation)[1] == ("assistant", content, state)
    place.engine.says, place.engine.runs_out_of_room = ["Now."], False
    assert say(place, "Again", conversation)[1].answer is not None


def test_one_answer_at_a_time_and_the_model_stays_meanwhile(place: Place) -> None:
    place.engine.speaks.clear()
    answer = place.talk.begin(None, "First")
    with pytest.raises(AssistantBusy):
        place.talk.begin(None, "Second")
    with pytest.raises(AssistantBusy), place.talk.nobody_talks():
        pass
    place.engine.speaks.set()
    events_of(answer)
    with place.talk.nobody_talks(), pytest.raises(AssistantBusy):
        place.talk.begin(None, "Third")
    assert say(place, "Fourth")[1].answer is not None
    assert len(place.conversations.all()) == 2


def test_without_a_model_there_is_no_answer_and_nothing_is_stored(
    place: Place, caplog: pytest.LogCaptureFixture
) -> None:
    place.assistant.stop_using()
    with pytest.raises(AssistantNotReady):
        place.talk.begin(None, "Is anybody there?")
    assert caplog.text == "", "that no model is loaded is no mistake"
    place.use("small")
    count = place.engine.count
    place.engine.count = lambda *_what: (_ for _ in ()).throw(EngineUnavailable("gone"))  # type: ignore[method-assign]
    with pytest.raises(AssistantNotReady):
        place.talk.begin(None, "And now?")
    place.engine.count = count  # type: ignore[method-assign]
    assert place.conversations.all() == []
    assert say(place, "And now?")[1].answer is not None


def test_a_conversation_that_is_not_there_is_an_error_and_blocks_nobody(place: Place) -> None:
    with pytest.raises(NoSuchConversation):
        place.talk.begin("missing", "Hello?")
    assert say(place, "Hello?")[1].answer is not None


def test_an_answer_is_stored_while_it_is_being_written(place: Place, monkeypatch: pytest.MonkeyPatch) -> None:
    """A power failure costs what was written since the last time, and what is there does not pretend to be whole."""
    monkeypatch.setattr(module, "STORED_EVERY_SECONDS", 0.0)
    place.engine.says = ["A long ", *["story "] * 50]
    answer = place.talk.begin(None, "Tell me a story")
    answer.next(HANG_TIMEOUT)
    place.engine.speaks.clear()
    conversation = answer.conversation.id
    wait_for(lambda: len(stored(place, conversation)) == 2, "the first words in the database")
    assert stored(place, conversation)[1][2] == "stopped"
    place.engine.speaks.set()
    end = events_of(answer)[-1]
    assert end.answer is not None and stored(place, conversation)[1] == ("assistant", end.answer.content, "complete")


def test_a_conversation_may_be_deleted_while_the_answer_is_written(place: Place) -> None:
    place.engine.speaks.clear()
    answer = place.talk.begin(None, "Forget this")
    place.conversations.delete(answer.conversation.id)
    place.engine.speaks.set()
    end = events_of(answer)[-1]
    assert end.answer is not None and end.answer.state == "complete" and end.problem == ""
    assert place.conversations.all() == [] and place.rows("SELECT * FROM messages") == []


def test_an_answer_that_cannot_be_stored_reaches_the_person_all_the_same(
    place: Place, monkeypatch: pytest.MonkeyPatch
) -> None:
    def full(*_what: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(place.conversations, "answer", full)
    _, end = say(place, "Who are you?")
    assert end.answer is not None and end.answer.content == "Hello, I am a script."
    assert end.problem == "This answer could not be stored."
