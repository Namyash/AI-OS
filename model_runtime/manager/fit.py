"""Says before a model is loaded whether it fits into the memory of this computer, and how long a conversation may get.

The engine itself does not say so: it starts loading, and when the memory runs out it is ended. So the need is
calculated from what the model file says (model_build.py). Five things take memory: the weights; what the engine
remembers of the conversation; copies of that; its working memory; and the engine itself with the dictionary. The rules
are the engine's own, found in its source and confirmed by measuring (docs/architecture/LOCAL_AI_DESIGN.md, section 9).
They hold for the options with which pai-llm.service starts it, named below; tests keep the two together.
"""

from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass
from enum import StrEnum

from model_runtime.manager.machine import Machine
from model_runtime.manager.model_build import NUMBER, REMEMBERED_NUMBER, ModelBuild

MIB, GIB = 1024**2, 1024**3

# What pai-llm.service tells the engine: --ctx-size, --ctx-checkpoints, and with how many tokens it calculates at once
# (--batch-size, --ubatch-size). A checkpoint is a copy of everything in what the engine remembers that cannot be
# undone. It needs one to go back when a conversation goes on differently.
CONVERSATION = 8192
CHECKPOINTS = 2
BATCH = 128
# What the engine does by itself: it makes room for conversations in steps.
STEP = 256

# The engine without a model and its threads, and about as much again in reserve, because some kinds of models need more
# working memory than the rule below says. And what it keeps for each entry of the dictionary. Measured.
ENGINE = 80 * MIB
DICTIONARY_ENTRY = 192

# So much has to stay free for everything else: a browser that shows a long conversation grows as well.
RESERVE = 512 * MIB
# With less than this (about three pages) there is no point in talking to a model.
SHORTEST_CONVERSATION = 2048
WORDS_PER_TOKEN = 0.75  # in English; other languages need more tokens for the same text


class Fit(StrEnum):
    FITS = "fits"
    TIGHT = "tight"
    TOO_LARGE = "too large"


@dataclass(frozen=True, slots=True)
class Need:
    """The memory a model needs, in bytes."""

    weights: int
    conversation: int
    checkpoints: int
    work: int
    engine: int

    @property
    def total(self) -> int:
        return self.weights + self.conversation + self.checkpoints + self.work + self.engine


@dataclass(frozen=True, slots=True)
class Answer:
    fit: Fit
    need: int  # bytes, for the conversation that was asked about
    available: int  # bytes
    conversation: int  # tokens
    longest: int  # tokens: the longest conversation with which it fits; 0 when not even a short one does

    def in_words(self, name: str) -> str:
        """The answer for a person. ``name``: what to call the model."""
        needs = f"it needs {_gib(self.need)} of memory, and {_gib(self.available)} are free"
        longest = f" With a conversation of up to {words_in(self.longest)} words it fits well." if self.longest else ""
        match self.fit:
            case Fit.FITS:
                return f"{name} fits: {needs}.{longest}"
            case Fit.TIGHT:
                return f"{name} is tight: {needs}, so little is left for everything else.{longest}"
        if not self.longest:
            return f"{name} is too large for this computer: {needs}."
        return f"{name} is too large for a conversation of {words_in(self.conversation)} words: {needs}.{longest}"


def _gib(size: int) -> str:
    return f"{size / GIB:.1f} GiB"


def words_in(tokens: int) -> str:
    """Roughly how many words that is, for a person."""
    words = int(tokens * WORDS_PER_TOKEN)
    step = 100 if words >= 1000 else 10
    return f"{words // step * step:,}"


def _rounded_up(number: int, step: int) -> int:
    return -(-number // step) * step


def memory_needed(model: ModelBuild, conversation: int = CONVERSATION) -> Need:
    """What the model needs when the engine makes room for a conversation of so many tokens."""
    tokens = _rounded_up(conversation, STEP)
    seen = min(tokens, _rounded_up(model.window + BATCH, STEP)) if model.window else 0
    not_undoable = model.per_token_in_window * seen + model.states
    return Need(
        weights=model.weights,
        conversation=model.per_token * tokens + not_undoable,
        checkpoints=CHECKPOINTS * not_undoable,
        work=BATCH * ((model.handled + model.pairs * tokens) * NUMBER + (tokens + seen) * REMEMBERED_NUMBER),
        engine=ENGINE + model.dictionary * DICTIONARY_ENTRY,
    )


def longest_conversation(model: ModelBuild, memory: int) -> int:
    """How many tokens a conversation may have so that all fits into so much memory; 0 when it is not worth it."""
    lengths = range(0, model.context + 1, STEP)
    fitting = bisect_right(lengths, memory, key=lambda tokens: memory_needed(model, tokens).total)
    longest = lengths[fitting - 1] if fitting else 0
    return longest if longest >= SHORTEST_CONVERSATION else 0


def judge(model: ModelBuild, machine: Machine, conversation: int = CONVERSATION) -> Answer:
    """Whether the model fits into this computer, with room for a conversation of so many tokens."""
    need = memory_needed(model, conversation).total
    if need + RESERVE <= machine.available:
        fit = Fit.FITS
    elif need <= machine.available:
        fit = Fit.TIGHT
    else:
        fit = Fit.TOO_LARGE
    return Answer(fit, need, machine.available, conversation, longest_conversation(model, machine.available - RESERVE))
