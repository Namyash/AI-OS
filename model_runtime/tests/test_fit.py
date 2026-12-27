"""The calculation: does a model fit? The expected numbers are the engine's own, and what it was measured to use."""

from __future__ import annotations

import re
import shlex
from dataclasses import replace
from functools import cache
from pathlib import Path

import pytest

from model_runtime.manager import fit
from model_runtime.manager.fit import (
    GIB,
    MIB,
    RESERVE,
    Answer,
    Fit,
    judge,
    longest_conversation,
    memory_needed,
)
from model_runtime.manager.machine import Machine
from model_runtime.manager.model_build import ModelBuild
from model_runtime.manager.model_file import read_head
from model_runtime.tests.known_models import KNOWN_MODELS, build
from model_runtime.tests.model_writer import UnwrittenModel

REPO = Path(__file__).resolve().parents[2]
UNIT = REPO / "os/llm/rootfs/etc/systemd/system/pai-llm.service"


@cache
def known(name: str) -> ModelBuild:
    """Of the dictionary only the length matters here; test_known_models.py has it read."""
    found = ModelBuild.of(read_head(UnwrittenModel(*build(name, dictionary=False))))
    return replace(found, dictionary=KNOWN_MODELS[name].dictionary + KNOWN_MODELS[name].merges)


def machine(available: int) -> Machine:
    return Machine(memory=2 * available, available=available, processors=4, generation=3, graphics=())


# ---------------------------------------------------------------------------------------------- the engine's numbers
# From its log when it loads, in MiB, with room for 2048, 8192 and 16384 tokens: the weights, what it remembers, and its
# working memory.
ENGINE_SAYS = {
    "Llama 3.2 1B": (762.8, {2048: (64.0, 17.5), 8192: (256.0, 19.0), 16384: (512.0, 21.0)}),
    "Llama 3.2 3B": (1918.3, {2048: (224.0, 20.0), 8192: (896.0, 21.5), 16384: (1792.0, 23.5)}),
    "Granite 4.0 H Micro": (1849.2, {2048: (89.8, 18.0), 8192: (137.8, 19.5), 16384: (201.8, 21.5)}),
    "Gemma 3 4B": (2368.3, {2048: (185.0, 22.1), 8192: (305.0, 23.6), 16384: (465.0, 25.6)}),
    "Phi-4 mini": (2370.4, {2048: (256.0, 20.0), 8192: (1024.0, 21.5), 16384: (2048.0, 23.5)}),
    "Qwen3 4B": (2375.9, {2048: (288.0, 21.0), 8192: (1152.0, 22.5), 16384: (2304.0, 24.5)}),
    "Qwen3.5 4B": (2572.9, {2048: (114.2, 20.3), 8192: (306.2, 21.8), 16384: (562.2, 23.8)}),
    "Mistral 7B": (4169.5, {2048: (256.0, 31.5), 8192: (1024.0, 33.0), 16384: (2048.0, 35.0)}),
    "Qwen3 8B": (4789.2, {2048: (288.0, 28.5), 8192: (1152.0, 30.0), 16384: (2304.0, 32.0)}),
    "gpt-oss 20B": (11536.2, {2048: (54.0, 24.5), 8192: (198.0, 26.0), 16384: (390.0, 28.0)}),
}
# What the models really used, in MiB, in the service of the image: with room for 8192 tokens, after a conversation that
# filled everything the engine keeps. Measured with integration/fit.sh all, which gives each model exactly the memory we
# say it needs, and then a tenth less than it used.
REALLY_USED = {
    "Llama 3.2 1B": 1129,
    "Granite 4.0 H Micro": 2217,
    "Llama 3.2 3B": 2928,
    "Gemma 3 4B": 3009,
    "Qwen3.5 4B": 3131,
    "Phi-4 mini": 3534,
    "Qwen3 4B": 3629,
    "Mistral 7B": 5271,
    "Qwen3 8B": 6061,
}


@pytest.mark.parametrize("name", REALLY_USED)
def test_the_calculation_is_never_below_what_was_really_used_and_not_far_above(name: str) -> None:
    need = memory_needed(known(name)).total / MIB
    assert REALLY_USED[name] + 25 < need < 1.06 * REALLY_USED[name]


@pytest.mark.parametrize("name", ENGINE_SAYS)
def test_the_calculation_is_the_engines(name: str) -> None:
    weights, for_tokens = ENGINE_SAYS[name]
    for tokens, (remembered, work) in for_tokens.items():
        need = memory_needed(known(name), tokens)
        assert need.weights / MIB == pytest.approx(weights, abs=0.1)
        assert need.conversation / MIB == pytest.approx(remembered, abs=0.1)
        # Some kinds take a little less than the rule for all kinds says, and some a little more. That is in reserve in
        # the fixed part, for the engine itself (integration/fit_in_container.py says how much).
        assert work - 1 <= need.work / MIB <= work + 12


def test_the_copies_are_counted_because_they_come_with_the_conversation() -> None:
    """Of a conversation that is remembered completely the engine makes none: it can go back without."""

    def copies(name: str) -> int:
        return memory_needed(known(name)).checkpoints

    assert copies("Llama 3.2 3B") == 0
    assert copies("Granite 4.0 H Micro") == 2 * 36 * (3 * (4096 + 2 * 128) + 128 * 4096) * 4, "36 layers keep a state"
    assert copies("Gemma 3 4B") == 2 * 29 * 1280 * 4 * (256 + 256) * 2, "29 layers remember the last 1024 tokens"


def test_a_window_is_never_longer_than_the_conversation() -> None:
    gemma = known("Gemma 3 4B")
    assert memory_needed(gemma, 512).conversation == (gemma.per_token + gemma.per_token_in_window) * 512


def test_kinds_that_write_down_who_sees_whom_need_that_for_every_pair_of_tokens() -> None:
    build = known("Llama 3.2 1B")
    with_pairs = memory_needed(replace(build, pairs=10), 4096).work - memory_needed(build, 4096).work
    assert with_pairs == fit.BATCH * 4096 * 10 * 4


def test_the_options_of_the_service_are_the_ones_that_are_calculated_with() -> None:
    unit = UNIT.read_text(encoding="utf-8").replace("\\\n", " ")
    command = re.search(r"^ExecStart=(.*)$", unit, re.MULTILINE)
    assert command is not None
    words = shlex.split(command[1])
    options = {word: value for word, value in zip(words, [*words[1:], ""], strict=True) if word.startswith("--")}
    assert options["--ctx-size"] == str(fit.CONVERSATION)
    assert options["--ctx-checkpoints"] == str(fit.CHECKPOINTS)
    assert options["--batch-size"] == options["--ubatch-size"] == str(fit.BATCH)
    assert options["--parallel"] == "1", "each further conversation at the same time needs the same again"
    assert options["--cache-ram"] == "0", "nothing is kept of earlier questions"
    assert options["--load-mode"] == "none", "the weights are in memory once, and whether they fit shows at once"
    # What is not named here has the engine's own value, which the calculation knows.
    assert not {"--cache-type-k", "--cache-type-v", "--swa-full"} & options.keys()


# ---------------------------------------------------------------------------------------------- the answer
@pytest.mark.parametrize("name", ENGINE_SAYS)
def test_longer_conversations_never_need_less(name: str) -> None:
    needs = [memory_needed(known(name), tokens).total for tokens in range(0, 40_000, 256)]
    assert needs == sorted(needs)
    assert memory_needed(known(name), 8193) == memory_needed(known(name), 8448), "the engine makes room in steps"


@pytest.mark.parametrize("name", ENGINE_SAYS)
def test_the_answer_changes_exactly_where_the_memory_does(name: str) -> None:
    build = known(name)
    need = memory_needed(build).total
    for available, expected in [
        (need + RESERVE, Fit.FITS),
        (need + RESERVE - 1, Fit.TIGHT),
        (need, Fit.TIGHT),
        (need - 1, Fit.TOO_LARGE),
        (0, Fit.TOO_LARGE),
    ]:
        answer = judge(build, machine(available))
        assert (answer.fit, answer.need, answer.available) == (expected, need, available)
        assert answer.longest == longest_conversation(build, available - RESERVE), "with it the model fits well"


def test_the_longest_conversation_is_the_longest_one_that_fits() -> None:
    build = known("Llama 3.2 3B")
    for memory in (3 * GIB, 4 * GIB, 6 * GIB):
        longest = longest_conversation(build, memory)
        assert longest % fit.STEP == 0
        assert memory_needed(build, longest).total <= memory < memory_needed(build, longest + fit.STEP).total


def test_the_longest_conversation_is_not_longer_than_the_model_can_and_not_uselessly_short() -> None:
    build = known("Mistral 7B")
    assert longest_conversation(build, 1024 * GIB) == build.context == 32_768
    shortest = memory_needed(build, fit.SHORTEST_CONVERSATION).total
    assert longest_conversation(build, shortest) == fit.SHORTEST_CONVERSATION
    assert longest_conversation(build, shortest - 1) == 0


def test_the_design_note_shows_what_the_code_says() -> None:
    note = (REPO / "docs/architecture/LOCAL_AI_DESIGN.md").read_text(encoding="utf-8")
    example = "Llama 3.2 3B"
    assert f"\n> {judge(known(example), machine(int(5.2 * GIB))).in_words(example)}\n" in note
    for name, model in KNOWN_MODELS.items():
        row = re.search(rf"(?m)^\| {re.escape(name)}(?: \([^|]+\))? \|(.+)$", note)
        assert row is not None, name
        file, need = [cell.strip() for cell in row[1].split("|")][:2]
        assert file == f"{model.published_size / 1000**3:.1f} GB", name
        assert need == f"{memory_needed(known(name)).total / GIB:.1f} GiB", name


def test_the_answer_in_words() -> None:
    def said(fits: Fit, need: float, free: float, longest: int) -> str:
        return Answer(fits, int(need * GIB), int(free * GIB), 8192, longest).in_words("Llama")

    assert said(Fit.FITS, 2.94, 5.2, 20_000) == (
        "Llama fits: it needs 2.9 GiB of memory, and 5.2 GiB are free. "
        "With a conversation of up to 15,000 words it fits well."
    )
    assert said(Fit.TIGHT, 5, 5.2, 4096) == (
        "Llama is tight: it needs 5.0 GiB of memory, and 5.2 GiB are free, so little is left for everything else. "
        "With a conversation of up to 3,000 words it fits well."
    )
    assert said(Fit.TIGHT, 5, 5.2, 0).endswith("so little is left for everything else.")
    assert said(Fit.FITS, 1, 5.2, 0).endswith("and 5.2 GiB are free."), "a model that was made for short texts"
    assert said(Fit.TOO_LARGE, 6, 5.2, 2048) == (
        "Llama is too large for a conversation of 6,100 words: it needs 6.0 GiB of memory, and 5.2 GiB are free. "
        "With a conversation of up to 1,500 words it fits well."
    )
    assert said(Fit.TOO_LARGE, 9, 5.2, 0) == (
        "Llama is too large for this computer: it needs 9.0 GiB of memory, and 5.2 GiB are free."
    )
