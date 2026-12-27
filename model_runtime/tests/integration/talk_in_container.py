"""Runs INSIDE the container that run.sh starts, as root: the backend's own code loads models into the real engine,
talks to them, switches them, and copes with their crashes.

What is real: the engine in its real service, the code of the backend that asks it, and its database. What is not: the
routes in front of it (backend/tests/api) and the page.

Exits 0 only when every check passed; every check prints one PASS or FAIL line.
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

from backend.core.errors import MessageRefused
from backend.database import migrate
from backend.llm.assistant import Assistant, InUse
from backend.llm.library import Library
from backend.llm.talk import INSTRUCTIONS, Answer, Event, Talk
from backend.memory.conversations import Conversations
from model_runtime.adapters.llama_cpp import EngineError, LlamaCpp, at_socket
from model_runtime.tests.integration.in_container import (
    MODELS,
    SOCKET,
    add_models,
    check,
    engine_process,
    eventually,
    go_through,
    model_process,
    run,
    show,
    start_with,
)
from model_runtime.tests.toy_model import ANSWER, toy_model

DATABASE = Path(tempfile.mkdtemp()) / "pai.sqlite3"
ENGINE = LlamaCpp(at_socket(Path(SOCKET)))
LIBRARY = Library(MODELS, DATABASE)
CONVERSATIONS = Conversations(DATABASE)
ASSISTANT = Assistant(ENGINE, LIBRARY, DATABASE)
TALK = Talk(ENGINE, ASSISTANT, CONVERSATIONS)


def settled(assistant: Assistant = ASSISTANT) -> InUse:
    eventually(lambda: assistant.look().state not in {"loading", "unavailable"}, 60)
    return assistant.look()


def use(name: str) -> InUse:
    ASSISTANT.use(f"{name}.gguf")
    return settled()


def heard(answer: Answer) -> list[Event]:
    events = []
    while not events or events[-1].name != "end":
        event = answer.next(60)
        if event is None:
            break
        events.append(event)
    return events


def said(question: str, conversation: str | None = None) -> str:
    end = heard(TALK.begin(conversation, question))[-1]
    return end.answer.content if end.answer is not None else end.problem


def programs_of_models() -> int:
    """How many programs run a model at this moment. (The one that measures a model for a moment has port 0.)"""
    found = 0
    for pid in run("pgrep", "-P", str(engine_process())).split():
        try:
            arguments = Path(f"/proc/{pid}/cmdline").read_text(encoding="utf-8").split("\0")
        except OSError:
            continue
        found += "--port" in arguments and arguments[arguments.index("--port") + 1] != "0"
    return found


# ---------------------------------------------------------------------------------------------- the checks
def check_the_first_conversation() -> None:
    database = migrate.connect(DATABASE)
    migrate.apply_migrations(database)
    database.close()
    check("without the engine the assistant says so", ASSISTANT.look().state == "unavailable", ASSISTANT.look().message)
    check("the engine starts", start_with())
    check("nothing is loaded by itself", ASSISTANT.look() == InUse(), ASSISTANT.look().state)
    add_models(toy=toy_model(), second=toy_model().replace(b"Toy model", b"The other"))
    ready = use("toy")
    check("a model that has just come in is loaded", (ready.state, ready.name) == ("ready", "Toy model"), ready)
    check("the engine says how much it can remember", ASSISTANT.context() == 512, ASSISTANT.context())
    answer = TALK.begin(None, "Who are you?")
    *pieces, end = heard(answer)
    whole = end.answer is not None and (end.answer.content, end.answer.state) == (ANSWER, "complete")
    check("it answers, word by word", whole and len(pieces) > 3, f"{len(pieces)} pieces: {end.answer}")
    check("and again, knowing what was said", said("And now?", answer.conversation.id) == ANSWER)
    stored = [(one.role, one.content) for one in CONVERSATIONS.one(answer.conversation.id)[1]]
    expected = [("user", "Who are you?"), ("assistant", ANSWER), ("user", "And now?"), ("assistant", ANSWER)]
    check("all of it is stored", stored == expected, stored)
    stopped = TALK.begin(None, "Stop")
    TALK.stop()
    check("an answer that is stopped ends", heard(stopped)[-1].name == "end")
    check("and the engine is free for the next one", said("Still there?") == ANSWER)
    try:
        TALK.begin(None, "word " * 3000)
        refused = None
    except MessageRefused as refusal:
        refused = refusal.detail
    check("a question that is too long is refused before it reaches the engine", refused is not None, refused)
    check("and the next one is answered", said("Short") == ANSWER)


def check_switching() -> None:
    use("toy")
    memory = int(show("MemoryCurrent"))
    pids = set()
    states = []
    for number in range(10):
        now = use(("second", "toy")[number % 2])
        states.append(now.state)
        pids.add(model_process())
    check("ten switches in a row all work", states == ["ready"] * 10, states)
    check("each with a program of its own, and one at the end", len(pids) == 10 and programs_of_models() == 1)
    grown = (int(show("MemoryCurrent")) - memory) / 1024**2
    check("and they leave no memory behind", grown < 20, f"{grown:.1f} MiB more")
    check("the last one answers", said("Who are you?") == ANSWER)


def check_crashes() -> None:
    model = model_process()
    assert model is not None, "there is no model to crash"
    os.kill(model, 9)
    noticed = eventually(lambda: ASSISTANT.look().state == "loading" or ASSISTANT.look().message != "", 10)
    check("when the model's program dies it is loaded again", noticed and settled().state == "ready", ASSISTANT.look())
    check("and answers", said("Who are you?") == ANSWER)
    os.kill(engine_process(), 9)
    back = eventually(lambda: engine_process() != 0 and settled().state == "ready", 60)
    check("when the engine itself dies the model comes back with it", back, ASSISTANT.look())
    check("and answers", said("Who are you?") == ANSWER)


def check_the_rules_of_published_models() -> None:
    """Every model says in its file how it wants a conversation to be written down, and some refuse what does not suit
    them. Whether they also answer well, the toy model cannot say; it only lends them its body."""
    published = {path.stem: path.read_text(encoding="utf-8") for path in sorted(Path("/rules").glob("*.jinja"))}
    # Those that turn text into a voice cannot be talked to.
    names = [name for name in published if not name.endswith("-tts")]
    refused, silent = {}, []
    for name in names:
        ASSISTANT.stop_using()
        add_models(borrowed=toy_model(published[name]))
        if (now := use("borrowed")).state != "ready":
            refused[name] = now.message
            continue
        seen: list[dict[str, str]] = [{"role": "system", "content": INSTRUCTIONS}]
        for role, content in (("user", "Hello"), ("assistant", "Hello."), ("user", "And now?")):
            seen.append({"role": role, "content": content})
            if role == "assistant":
                continue
            request = {"model": "borrowed", "messages": seen, "chat_template_kwargs": ENGINE._think_little("borrowed")}
            try:
                prompt = str(ENGINE._ask("POST", "/apply-template", request)["prompt"])
            except EngineError as error:
                refused[name] = str(error)
                break
            if INSTRUCTIONS not in prompt or content not in prompt:
                silent.append(name)
    check(f"{len(names)} published models accept our conversations", len(names) > 70 and not refused, refused)
    check("and get to see all of them", not silent, silent)
    ASSISTANT.stop_using()
    (MODELS / "borrowed.gguf").unlink()


def check_a_restart_of_the_backend() -> None:
    again = Assistant(ENGINE, LIBRARY, DATABASE)
    again.resume()
    last = settled(again)
    check("after a restart the last model is loaded again", (last.state, last.file) == ("ready", "toy.gguf"), last)
    again.stop_using()
    gone = eventually(lambda: programs_of_models() == 0)
    check("a model that is no longer used frees its memory", gone)
    Assistant(ENGINE, LIBRARY, DATABASE).resume()
    check("and is not loaded again by itself", programs_of_models() == 0 and again.look().state == "none")


if __name__ == "__main__":
    steps = (
        check_the_first_conversation,
        check_switching,
        check_crashes,
        check_a_restart_of_the_backend,
        check_the_rules_of_published_models,
    )
    sys.exit(go_through(*steps))
