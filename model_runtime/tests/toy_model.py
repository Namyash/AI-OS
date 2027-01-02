"""Writes a tiny but real model file (GGUF), whose answer is always the same sentence.

The engine cannot tell it from any other model: it reads the header, measures the memory, loads the weights and
computes. But the weights are not trained, they are set: attention and feed-forward add nothing, so what comes out
depends only on the last token, and each token of ANSWER has the next one as its successor. So the tests can check an
answer word for word, nothing has to be downloaded, and no model's licence is involved.

usage: python -m model_runtime.tests.toy_model <file>
"""

from __future__ import annotations

import sys
from array import array
from collections.abc import Iterable, Mapping
from pathlib import Path

from model_runtime.tests.model_writer import Value, Weights, model_bytes

ANSWER = "Hello, I am the toy model."
# Rendered by the engine for every conversation. It ends in the token after which the answer begins.
CHAT_TEMPLATE = "{% for m in messages %}{{ m['role'] }}: {{ m['content'] }}\n{% endfor %}assistant:"
# With this in its head the same model is one that turns texts into numbers. Every token has a direction of its own, so
# a row says how often each letter is in the text.
GIVES_NUMBERS = {"llama.pooling_type": 1}
CONTEXT_LENGTH = 512
LAYERS, HEADS, FEED_FORWARD = 1, 2, 32
# And with this it is a helper that only guesses for a larger model: it has no other layers.
ONLY_GUESSES = {"llama.nextn_predict_layers": LAYERS}
# What the format calls the kinds of tokens.
NORMAL, UNKNOWN, CONTROL, BYTE = 1, 2, 3, 6


def _vocabulary() -> list[tuple[str, int]]:
    """(text, kind) of every token: the special ones, one for each byte so any text can be read, and the answer's."""
    special = [("<unk>", UNKNOWN), ("<s>", CONTROL), ("</s>", CONTROL)]
    every_byte = [(f"<0x{value:02X}>", BYTE) for value in range(256)]
    words = [(word.replace(" ", "▁"), NORMAL) for word in _answer_tokens()]
    return [*special, *every_byte, (":", NORMAL), *words]


def _answer_tokens() -> list[str]:
    first, *others = ANSWER.split(" ")
    return [first, *(f" {word}" for word in others)]


def _table(name: str, shape: tuple[int, ...], ones: Iterable[tuple[int, int]] = ()) -> Weights:
    """All zeros but for the given (row, column) places."""
    columns, rows = shape
    numbers = array("f", bytes(4 * rows * columns))
    for row, column in ones:
        numbers[row * columns + column] = 1.0
    return Weights(name, shape, data=numbers.tobytes())


def toy_model(rules: str = CHAT_TEMPLATE, more: Mapping[str, Value] | None = None) -> bytes:
    """The bytes of the model file. ``more``: what its head says besides."""
    tokens = _vocabulary()
    names = [text for text, _ in tokens]
    # Every token is a direction of its own, so the width is the size of the vocabulary, rounded up to fit the heads.
    width = -(-len(tokens) // 32) * 32
    chain = [names.index(":"), *(names.index(word.replace(" ", "▁")) for word in _answer_tokens()), names.index("</s>")]
    follows = list(zip(chain[1:], chain[:-1], strict=True))  # (the next token, the one before it)

    values = {
        "general.architecture": "llama",
        "general.name": "Toy model",
        "llama.context_length": CONTEXT_LENGTH,
        "llama.embedding_length": width,
        "llama.block_count": LAYERS,
        "llama.feed_forward_length": FEED_FORWARD,
        "llama.attention.head_count": HEADS,
        "llama.attention.layer_norm_rms_epsilon": 1e-5,
        "tokenizer.ggml.model": "llama",
        "tokenizer.ggml.tokens": names,
        "tokenizer.ggml.scores": [0.0] * len(tokens),
        "tokenizer.ggml.token_type": [kind for _, kind in tokens],
        "tokenizer.ggml.unknown_token_id": names.index("<unk>"),
        "tokenizer.ggml.bos_token_id": names.index("<s>"),
        "tokenizer.ggml.eos_token_id": names.index("</s>"),
        "tokenizer.chat_template": rules,
        **(more or {}),
    }

    def flat(name: str) -> Weights:
        return Weights(name, (width,), data=array("f", [1.0] * width).tobytes())

    weights = [
        _table("token_embd.weight", (width, len(tokens)), ((n, n) for n in range(len(tokens)))),
        flat("output_norm.weight"),
        _table("output.weight", (width, len(tokens)), follows),
    ]
    for layer in range(LAYERS):
        weights += [
            flat(f"blk.{layer}.attn_norm.weight"),
            *(_table(f"blk.{layer}.attn_{part}.weight", (width, width)) for part in ("q", "k", "v")),
            _table(f"blk.{layer}.attn_output.weight", (width, width)),
            flat(f"blk.{layer}.ffn_norm.weight"),
            _table(f"blk.{layer}.ffn_gate.weight", (width, FEED_FORWARD)),
            _table(f"blk.{layer}.ffn_up.weight", (width, FEED_FORWARD)),
            _table(f"blk.{layer}.ffn_down.weight", (FEED_FORWARD, width)),
        ]
    return model_bytes(values, weights)


if __name__ == "__main__":
    Path(sys.argv[1]).write_bytes(toy_model())
