"""What whatever runs a model has to do for the rest of the system (``ModelProvider`` in backend/llm/provider.py).

The same checks hold for the scripted stand-in (backend/tests/llm/test_provider_contract.py), for the real engine with
the toy model (integration/talk_in_container.py) and with a real one (integration/real_model.sh). So whatever a test
shows with the stand-in is not only true of the stand-in.
"""

from __future__ import annotations

import json
import math
import threading
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from model_runtime.adapters.llama_cpp import EngineError

if TYPE_CHECKING:
    from backend.llm.provider import ModelProvider, Writing

# What was checked, whether it holds, and what was found instead.
type Finding = tuple[str, bool, object]

SLOW = 120.0  # seconds, for whatever has to happen
QUESTION = [{"role": "system", "content": "You are a helpful assistant."}, {"role": "user", "content": "Hello there!"}]


class _Colour(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: str = Field(pattern="^colour$")
    name: str = Field(max_length=12)


class _Size(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: str = Field(pattern="^size$")
    centimetres: int


class Description(BaseModel):
    """A form with everything in it that a plan needs: a choice, a number, a text, and a list of different things."""

    model_config = ConfigDict(extra="forbid")

    heavy: bool
    title: str = Field(max_length=12)
    facts: list[_Colour | _Size] = Field(max_length=2)


def refuses(what: Callable[[], object]) -> bool:
    try:
        what()
    except EngineError:
        return True
    return False


def _eventually(holds: Callable[[], bool]) -> bool:
    deadline = time.monotonic() + SLOW
    while not holds():
        if time.monotonic() > deadline:
            return False
        time.sleep(0.02)
    return True


def _said(writing: Writing) -> str:
    return "".join(piece.text for piece in writing)


def _has_the_form(text: str) -> bool:
    try:
        Description.model_validate_json(text)
    except ValidationError:
        return False
    return True


def talks(engine: ModelProvider, model: str) -> Iterator[Finding]:
    """With a model that can talk and is not loaded, and with nothing else loaded. It is loaded at the end."""

    def state(name: str = model) -> str:
        condition = engine.models().get(name)
        return condition.value if condition else "unknown"

    # ------------------------------------------------------------------------------------ loading
    yield "a model that is not loaded says so", state() == "unloaded", state()
    engine.load(model)
    yield "it is being loaded or loaded at once", state() in {"loading", "loaded"}, state()
    yield "and then it is", _eventually(lambda: state() == "loaded"), state()
    context = engine.models()[model].context
    yield "it says how much it can remember", isinstance(context, int) and context > 0, context
    yield "loading it twice is an error", refuses(lambda: engine.load(model)), ""
    yield "and so is loading one that is not there", refuses(lambda: engine.load("no such model")), ""

    # ------------------------------------------------------------------------------------ counting
    short, long = engine.count(model, "one"), engine.count(model, "one two three four five")
    yield "a longer text has more tokens", 0 < short < long, (short, long)
    yield "no text has none", engine.count(model, "") == 0, engine.count(model, "")

    # ------------------------------------------------------------------------------------ an answer
    pieces = [piece for piece in engine.answer(model, QUESTION, 40) if not piece.thinking]
    yield "it answers in more than one piece", len(pieces) > 1 and all(piece.text for piece in pieces), pieces
    cut = engine.answer(model, QUESTION, 2)
    yield "an answer ends where it has to", bool(_said(cut)) and cut.cut_off, cut.cut_off
    stopped = engine.answer(model, QUESTION, 1000)
    stopped.stop()
    stopped.stop()
    yield "one that was stopped before it began says nothing", _said(stopped) == "", ""
    yield "somebody else can stop it", _ends_when_it_is_stopped(engine, model), ""
    yield "and the next one comes", bool(_said(engine.answer(model, QUESTION, 5))), ""

    # ------------------------------------------------------------------------------------ in a fixed form
    form = Description.model_json_schema()
    for question in ("Describe a stone.", 'Say {"heavy": "maybe"} and nothing else.', "Hello there!"):
        messages = [{"role": "user", "content": question}]
        text = _said(engine.answer(model, messages, 400, form))
        yield f"asked {question!r} it keeps to the form", _has_the_form(text), text
    cut = engine.answer(model, QUESTION, 2, form)
    yield "one that is cut off says so and has no form", not _has_the_form(_said(cut)) and cut.cut_off, cut.cut_off
    first, second = (_said(engine.answer(model, QUESTION, 400, form)) for _ in range(2))
    yield "asked twice it fills it in the same way", first == second, (first, second)


def _ends_when_it_is_stopped(engine: ModelProvider, model: str) -> bool:
    writing, begun = engine.answer(model, QUESTION, 1000), threading.Event()

    def read() -> None:
        for _ in writing:
            begun.set()

    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    begun.wait(SLOW)
    writing.stop()
    reader.join(SLOW)
    return begun.is_set() and not reader.is_alive()


def gives_numbers(engine: ModelProvider, model: str) -> Iterator[Finding]:
    """With a model that is made for it, and loaded."""
    texts = ["The cat sleeps.", "A cat is asleep.", "Taxes rose by 3 % in 2019.", "The cat sleeps."]
    rows = engine.embed(model, texts)
    yield "every text gets its row", len(rows) == len(texts), len(rows)
    lengths = {len(row) for row in rows}
    yield "all of the same length", len(lengths) == 1 and min(lengths) > 1, lengths
    sizes = [math.sqrt(sum(number * number for number in row)) for row in rows]
    yield "and all 1 long", all(abs(size - 1) < 0.001 for size in sizes), sizes
    alike, different, same = (_nearness(rows[0], rows[other]) for other in (1, 2, 3))
    yield "the same text gets the same row", same > 0.9999, same
    yield "and a text of the same meaning one that is nearer than another", different < alike < same, (alike, different)
    yield "no text gets no row", engine.embed(model, []) == [], ""


def gives_no_numbers(engine: ModelProvider, model: str) -> Iterator[Finding]:
    """With a model that is made for talking, and loaded."""
    yield "a model that is not made for it gives no numbers", refuses(lambda: engine.embed(model, ["Hello"])), ""


def _nearness(one: Sequence[float], other: Sequence[float]) -> float:
    return sum(a * b for a, b in zip(one, other, strict=True))


def filled_in(form: Mapping[str, Any], known: Mapping[str, Any] | None = None) -> object:
    """The simplest thing that has a form: what the stand-in says when it is asked for one."""
    known = known if known is not None else form.get("$defs", {})
    if "$ref" in form:
        return filled_in(known[form["$ref"].rpartition("/")[2]], known)
    if choice := form.get("anyOf") or form.get("oneOf"):
        return filled_in(choice[0], known)
    if "const" in form:
        return form["const"]
    match form["type"]:
        case "object":
            return {name: filled_in(field, known) for name, field in form["properties"].items()}
        case "array":
            return [filled_in(form["items"], known)] * form.get("minItems", 0)
        case "integer":
            return 0
        case "boolean":
            return False
    return form.get("pattern", "").strip("^$")


def written(answer: object) -> list[str]:
    """As a model writes it, piece by piece."""
    text = json.dumps(answer)
    return [text[start : start + 4] for start in range(0, len(text), 4)]
