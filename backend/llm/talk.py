"""Writes an answer: chooses how much of the conversation the model gets to see, passes its words on as they come, and
stores them on the way. One answer at a time, because there is one model and one processor for it.
"""

from __future__ import annotations

import logging
import queue
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Literal

from backend.core.errors import AssistantBusy, AssistantNotReady, MessageRefused
from backend.core.ids import new_id
from backend.llm.assistant import Assistant, InUse
from backend.llm.provider import ModelProvider, Writing
from backend.memory.conversations import Conversation, Conversations, Message, State
from model_runtime.adapters.llama_cpp import EngineError
from model_runtime.manager.fit import words_in

logger = logging.getLogger(__name__)

# True for every model and every computer, and it keeps the model from promising what this system cannot do yet. It says
# what the model has to work with, and never what it "cannot" do or "does not know": a small model takes such words for
# everything, and refused a translation, a summary and even a sum. Measured before every change with
# model_runtime/tests/integration/real_model.sh (docs/architecture/LOCAL_AI_DESIGN.md, "A real model").
INSTRUCTIONS = (
    "You are a helpful assistant. You answer from what you have learned and from what stands in this conversation;"
    " files and the internet are out of your reach."
)
# What the template of a model puts around each message, in tokens. Generous: it is a few for every model we know.
AROUND_A_MESSAGE = 12
# So much of what the model can remember is kept free for its answer: a quarter, but not more than this.
MOST_FOR_THE_ANSWER = 2048
STORED_EVERY_SECONDS = 2.0

type EventName = Literal["thinking", "piece", "end"]


@dataclass(frozen=True, slots=True)
class Event:
    name: EventName
    text: str = ""
    answer: Message | None = None  # with "end"
    problem: str = ""


class Answer:
    """An answer while it is being written, for whoever shows it: ``next`` gives what is new."""

    def __init__(self, conversation: Conversation, question: Message, left_out: int, writing: Writing) -> None:
        self.conversation, self.question, self.left_out = conversation, question, left_out
        self.id = new_id()
        self._writing = writing
        self._events: queue.SimpleQueue[Event] = queue.SimpleQueue()
        self.stopped = threading.Event()

    def next(self, seconds: float) -> Event | None:
        """The next event; None when there was none for so long."""
        try:
            return self._events.get(timeout=seconds)
        except queue.Empty:
            return None

    def tell(self, event: Event) -> None:
        self._events.put(event)

    def stop(self) -> None:
        """End it. What was written until now stays."""
        self.stopped.set()
        self._writing.stop()


class Talk:
    def __init__(self, engine: ModelProvider, assistant: Assistant, conversations: Conversations) -> None:
        self._engine, self._assistant, self._conversations = engine, assistant, conversations
        self._turn = threading.Lock()  # held while an answer is written
        self._answer: Answer | None = None
        # The model file and the conversation of the last answer, and how many messages were left out of it.
        self._last: tuple[str, str | None, int] = ("", None, 0)
        self._lengths: dict[str, int] = {}  # of the messages the engine has counted for this model, in tokens

    @contextmanager
    def nobody_talks(self) -> Iterator[None]:
        """For changing the model: ``AssistantBusy`` while an answer is being written, and none can begin meanwhile."""
        if not self._turn.acquire(blocking=False):
            raise AssistantBusy
        try:
            yield
        finally:
            self._turn.release()

    def begin(self, conversation: str | None, question: str) -> Answer:
        """Store the question and begin to answer it. Raises when that is not possible; then nothing was stored."""
        if not self._turn.acquire(blocking=False):
            raise AssistantBusy
        try:
            model = self._assistant.look()
            if model.state != "ready":
                raise AssistantNotReady
            earlier = self._conversations.one(conversation)[1] if conversation is not None else []
            try:
                seen, left_out, most = self._what_fits(model, conversation, earlier, question)
                writing = self._engine.answer(model.engine_name, seen, most)
            except EngineError as error:
                logger.error("a question could not be prepared: %s", error)
                raise AssistantNotReady from error
            answer = Answer(*self._conversations.ask(conversation, question), left_out, writing)
            self._answer, self._last = answer, (model.file, answer.conversation.id, left_out)
            threading.Thread(target=self._write, args=(answer, model, writing), name="answer", daemon=True).start()
        except BaseException:
            self._turn.release()
            raise
        return answer

    def stop(self) -> None:
        if (answer := self._answer) is not None:
            answer.stop()

    # ------------------------------------------------------------------------------------------ what the model sees
    def _what_fits(
        self, model: InUse, conversation: str | None, earlier: list[Message], question: str
    ) -> tuple[list[dict[str, str]], int, int]:
        """The messages the model gets, how many earlier ones it does not, and how long its answer may be."""
        remembers = self._assistant.context()
        for_the_answer = min(MOST_FOR_THE_ANSWER, remembers // 4)
        room = remembers - for_the_answer

        def cost(text: str) -> int:
            return self._engine.count(model.engine_name, text) + AROUND_A_MESSAGE

        def cost_of(message: Message) -> int:
            if message.id not in self._lengths:
                self._lengths[message.id] = cost(message.content)
            return self._lengths[message.id]

        used = cost(INSTRUCTIONS) + (asked := cost(question))
        if used > room:
            fits = room - used + asked - AROUND_A_MESSAGE
            raise MessageRefused(
                "too-long",
                f"This message is too long for this model: about {words_in(asked)} words, and {words_in(fits)} fit.",
            )
        file, talked_in, begins = self._last
        if file != model.file:  # every model counts in its own way
            self._lengths.clear()
        if (file, talked_in) != (model.file, conversation):
            begins = 0
        begins, needs = _beginning(earlier, begins, room - used, cost_of)
        used += needs
        seen = [{"role": "system", "content": INSTRUCTIONS}]
        for role, content in [*((one.role, one.content) for one in earlier[begins:]), ("user", question)]:
            if not content.strip():
                continue
            if seen[-1]["role"] == role:  # and that the two take turns, also when an answer has failed
                seen[-1]["content"] += f"\n\n{content}"
            else:
                seen.append({"role": role, "content": content})
        return seen, begins, remembers - used

    # ------------------------------------------------------------------------------------------ in a thread of its own
    def _write(self, answer: Answer, model: InUse, writing: Writing) -> None:
        began, words = time.time_ns() // 1_000_000, []
        stored, state, problem = time.monotonic(), "failed", ""

        def store(state: State) -> Message:
            message = Message(answer.id, "assistant", "".join(words), began, model.name, state)
            if words or state == "failed":
                self._conversations.answer(answer.conversation.id, message, model.file)
            return message

        try:
            for piece in writing:
                answer.tell(Event("thinking" if piece.thinking else "piece", piece.text))
                if not piece.thinking:
                    words.append(piece.text)
                if words and time.monotonic() - stored >= STORED_EVERY_SECONDS:
                    store("stopped")  # which it is, should the power fail now
                    stored = time.monotonic()
            if answer.stopped.is_set():
                state = "stopped"
            elif writing.cut_off:
                state, problem = "stopped", "The answer ends here: this is all the model can remember at once."
            elif words:
                state = "complete"
            else:
                problem = "The model gave no answer."
        except EngineError as error:
            logger.error("an answer broke off: %s", error)
            problem = "The answer broke off, because the model has ended by itself."
        except Exception:  # the page would wait for the end without end
            logger.exception("an answer failed unexpectedly")
            problem = "The answer broke off, because something went wrong."
        finally:
            writing.stop()
        try:
            message = store(state)
        except Exception:
            logger.exception("an answer could not be stored")
            message = Message(answer.id, "assistant", "".join(words), began, model.name, state)
            problem = problem or "This answer could not be stored."
        self._answer = None
        self._turn.release()  # first, so that whoever hears the end can ask the next question at once
        answer.tell(Event("end", answer=message, problem=problem))


def _beginning(messages: list[Message], last: int, room: int, cost: Callable[[Message], int]) -> tuple[int, int]:
    """With which of the messages the model begins to read, and how many tokens it reads from there on.

    ``last``: where it began the last time. The engine remembers what it has read for as long as that begins in the same
    way. When the beginning moves, it reads all of it again, and nobody gets a word meanwhile: a minute and a half with
    a small model on a usual processor. So the beginning stays where it was. When there is no room for that any more, it
    moves so far that half of the room is free again, for many more questions. What was said last is not left out for
    that: it can be a long text that the next question is about.
    """
    needs, possible = 0, []
    for number in reversed(range(last, len(messages))):
        needs += cost(messages[number])
        if needs > room:
            break
        if messages[number].role == "user":  # some models insist that the person speaks first
            possible.append((number, needs))
    else:
        return possible[-1] if possible else (len(messages), 0)
    good = [(number, needs) for number, needs in possible if needs <= room // 2]
    return (good[-1:] or possible[:1] or [(len(messages), 0)])[0]
