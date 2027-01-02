"""Which models one can talk to. That the engine agrees is shown by integration/fit.sh, with nearly every kind."""

from __future__ import annotations

import io

import pytest

from model_runtime.manager.model_file import read_head
from model_runtime.manager.purpose import DOES_SOMETHING_ELSE, GIVES_NUMBERS, why_it_cannot_talk
from model_runtime.tests.known_models import KNOWN_MODELS, build
from model_runtime.tests.model_writer import UnwrittenModel, Value
from model_runtime.tests.toy_model import toy_model


@pytest.mark.parametrize("name", KNOWN_MODELS)
def test_one_can_talk_to_the_models_people_talk_to(name: str) -> None:
    assert why_it_cannot_talk(read_head(UnwrittenModel(*build(name, dictionary=False)))) == ""


@pytest.mark.parametrize(
    ("more", "why"),
    [
        ({"llama.pooling_type": 1}, GIVES_NUMBERS),
        ({"llama.pooling_type": 2, "llama.attention.causal": False}, GIVES_NUMBERS),
        ({"llama.pooling_type": 3}, GIVES_NUMBERS),
        ({"llama.pooling_type": 4}, DOES_SOMETHING_ELSE),  # it puts texts in an order
        ({"llama.attention.causal": False}, DOES_SOMETHING_ELSE),  # it does not write word by word
        ({"llama.pooling_type": 0, "llama.attention.causal": False}, DOES_SOMETHING_ELSE),
        ({"llama.decision.labels": 3}, DOES_SOMETHING_ELSE),
        ({}, ""),
        ({"llama.pooling_type": 0}, ""),
        ({"llama.pooling_type": 2**32 - 1, "llama.attention.causal": True}, ""),  # as the engine writes it by itself
        ({"bert.pooling_type": 1, "bert.attention.causal": False}, ""),  # about another kind than its own
        ({"llama.pooling_type": "mean"}, ""),
    ],
)
def test_the_file_says_what_a_model_was_made_for(more: dict[str, Value], why: str) -> None:
    assert why_it_cannot_talk(read_head(io.BytesIO(toy_model(more=more)))) == why


def test_the_reason_is_a_sentence_for_a_person() -> None:
    for why in (GIVES_NUMBERS, DOES_SOMETHING_ELSE):
        assert why.startswith("This model does not talk") and why.endswith(".")
