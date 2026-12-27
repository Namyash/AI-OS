"""Files with the build of known models and empty weights, to measure how much memory the engine really needs for them.

That depends on how a model is built (how many layers, how wide, how compressed) and not on what its weights say. So
such a file can stand in for the real one: nothing has to be downloaded, and no licence is involved. The builds were
read on 25 December 2026 from the published models on huggingface.co: from config.json in the repository named with
each, and the size of the file from a repository with the compressed files. The compression is the rule by which the
engine's own tool makes a "Q4_K_M" file. That all of this is right shows in the size: test_known_models.py compares it.

usage: python -m model_runtime.tests.known_models <name of a model> <file>
"""

from __future__ import annotations

import sys
from collections.abc import Iterator
from dataclasses import dataclass, replace
from itertools import product
from pathlib import Path

from model_runtime.tests.model_writer import Value, Weights, write_empty_model

CHAT_TEMPLATE = "{% for m in messages %}{{ m['role'] }}: {{ m['content'] }}\n{% endfor %}assistant:"
NORMAL, CONTROL, BYTE = 1, 3, 6  # kinds of tokens


@dataclass(frozen=True)
class KnownModel:
    kind: str  # the engine's name for this kind of model
    layers: int
    width: int
    heads: int
    heads_kv: int  # how many heads of the conversation's memory a layer has
    head_size: int
    feed_forward: int
    dictionary: int
    merges: int  # rules that join tokens; 0: this kind of dictionary has none
    context: int
    published_size: int  # of the real file, in bytes
    source: str
    own_output: bool = False  # the last table is not the first one used again
    window: int = 0  # layers that remember only so many tokens
    attention_layers: tuple[int, ...] | None = None  # the others keep a state of fixed size instead of the conversation
    experts: int = 0
    experts_used: int = 0


KNOWN_MODELS = {
    "Llama 3.2 1B": KnownModel(
        "llama", 16, 2048, 32, 8, 64, 8192, 128_256, 280_147, 131_072, 807_694_368, "unsloth/Llama-3.2-1B-Instruct"
    ),
    "Llama 3.2 3B": KnownModel(
        "llama", 28, 3072, 24, 8, 128, 8192, 128_256, 280_147, 131_072, 2_019_377_600, "unsloth/Llama-3.2-3B-Instruct"
    ),
    "Granite 4.0 H Micro": KnownModel(
        "granitehybrid", 40, 2048, 32, 8, 64, 8192, 100_352, 100_000, 131_072, 1_942_564_512,
        "ibm-granite/granite-4.0-h-micro", attention_layers=(5, 15, 25, 35),
    ),
    "Gemma 3 4B": KnownModel(
        "gemma3", 34, 2560, 8, 4, 256, 10_240, 262_208, 0, 131_072, 2_489_757_856, "unsloth/gemma-3-4b-it", window=1024
    ),
    "Phi-4 mini": KnownModel(
        "phi3", 32, 3072, 24, 8, 128, 8192, 200_064, 199_742, 131_072, 2_491_874_272, "microsoft/Phi-4-mini-instruct"
    ),
    "Qwen3 4B": KnownModel(
        "qwen3", 36, 2560, 32, 8, 128, 9728, 151_936, 151_387, 40_960, 2_497_280_256, "Qwen/Qwen3-4B"
    ),
    "Qwen3.5 4B": KnownModel(
        "qwen35", 32, 2560, 16, 4, 256, 9216, 248_320, 247_587, 262_144, 2_707_513_696, "Qwen/Qwen3.5-4B",
        attention_layers=tuple(range(3, 32, 4)),
    ),
    "Mistral 7B": KnownModel(
        "llama", 32, 4096, 32, 8, 128, 14_336, 32_768, 0, 32_768, 4_372_812_000,
        "unsloth/mistral-7b-instruct-v0.3", own_output=True,
    ),
    "Qwen3 8B": KnownModel(
        "qwen3", 36, 4096, 32, 8, 128, 12_288, 151_936, 151_387, 40_960, 5_027_783_488, "Qwen/Qwen3-8B", own_output=True
    ),
    "gpt-oss 20B": KnownModel(
        "gpt-oss", 24, 2880, 64, 8, 64, 2880, 201_088, 446_189, 131_072, 12_109_566_624, "openai/gpt-oss-20b",
        own_output=True, window=128, experts=32, experts_used=4,
    ),
}  # fmt: skip


# ---------------------------------------------------------------------------------------------- the dictionary
def _names_of_bytes() -> list[str]:
    """How such a dictionary writes the 256 bytes: the printable ones as they are, the others as other letters."""
    printable = [*range(33, 127), *range(161, 173), *range(174, 256)]
    others = iter(range(256, 512))
    return [chr(byte) if byte in printable else chr(next(others)) for byte in range(256)]


def _words() -> Iterator[tuple[str, str]]:
    """More words than any dictionary has, about as long as real ones, each as the two parts it is joined from."""
    letters = "abcdefghijklmnopqrstuvwxyz"
    for first in product(letters, repeat=6):
        for last in letters:
            yield "".join(first), last


def _dictionary(model: KnownModel) -> dict[str, Value]:
    special = [f"<|special_{number}|>" for number in range(16)]
    as_bytes = _names_of_bytes() if model.merges else [f"<0x{byte:02X}>" for byte in range(256)]
    words = _words()
    pairs = [next(words) for _ in range(model.dictionary - len(as_bytes) - len(special))]
    tokens = [*special, *as_bytes, *(first + last for first, last in pairs)]
    kinds = [CONTROL] * len(special) + [NORMAL if model.merges else BYTE] * len(as_bytes) + [NORMAL] * len(pairs)
    values: dict[str, Value] = {
        "tokenizer.ggml.tokens": tokens,
        "tokenizer.ggml.token_type": kinds,
        "tokenizer.ggml.bos_token_id": 0,
        "tokenizer.ggml.eos_token_id": 1,
        "tokenizer.chat_template": CHAT_TEMPLATE,
    }
    if not model.merges:
        return values | {"tokenizer.ggml.model": "llama", "tokenizer.ggml.scores": [0.0] * len(tokens)}
    # More rules than words: then several of them make the same word, as in a real dictionary.
    rules = [f"{first} {last}" for first, last in pairs]
    rules += [f"{word[0]} {word[1:]}" for word in tokens[len(special) + len(as_bytes) :]]
    rules += [f"{word[:2]} {word[2:]}" for word in tokens[len(special) + len(as_bytes) :]]
    return values | {
        "tokenizer.ggml.model": "gpt2",
        "tokenizer.ggml.pre": "llama-bpe",
        "tokenizer.ggml.merges": rules[: model.merges],
    }


# ---------------------------------------------------------------------------------------------- the head
def _values(name: str, model: KnownModel) -> dict[str, Value]:
    kind, layers = model.kind, model.layers
    remembers = range(layers) if model.attention_layers is None else model.attention_layers
    values: dict[str, Value] = {
        "general.architecture": kind,
        "general.type": "model",
        "general.name": name,
        "general.file_type": 15,  # Q4_K_M
        f"{kind}.context_length": model.context,
        f"{kind}.embedding_length": model.width,
        f"{kind}.block_count": layers,
        f"{kind}.feed_forward_length": model.feed_forward,
        f"{kind}.attention.head_count": model.heads,
        f"{kind}.attention.head_count_kv": model.heads_kv,
        f"{kind}.attention.key_length": model.head_size,
        f"{kind}.attention.value_length": model.head_size,
        f"{kind}.attention.layer_norm_rms_epsilon": 1e-5,
        f"{kind}.rope.freq_base": 10_000.0,
        f"{kind}.rope.dimension_count": model.head_size,
    }
    if model.window:
        values[f"{kind}.attention.sliding_window"] = model.window
    if model.experts:
        values |= {
            f"{kind}.expert_count": model.experts,
            f"{kind}.expert_used_count": model.experts_used,
            f"{kind}.expert_feed_forward_length": model.feed_forward,
        }
    if kind == "phi3":
        values[f"{kind}.rope.dimension_count"] = model.head_size * 3 // 4
        values[f"{kind}.rope.scaling.original_context_length"] = 4096
    if kind == "granitehybrid":
        values |= {
            f"{kind}.attention.head_count_kv": [model.heads_kv if n in remembers else 0 for n in range(layers)],
            f"{kind}.ssm.conv_kernel": 4,
            f"{kind}.ssm.state_size": 128,
            f"{kind}.ssm.group_count": 1,
            f"{kind}.ssm.inner_size": 2 * model.width,
            f"{kind}.ssm.time_step_rank": 64,
            f"{kind}.rope.scaling.finetuned": False,
        }
    if kind == "qwen35":
        values |= {
            f"{kind}.attention.recurrent_layers": [n not in remembers for n in range(layers)],
            f"{kind}.rope.dimension_count": model.head_size // 4,
            f"{kind}.rope.dimension_sections": [11, 11, 10, 0],
            f"{kind}.ssm.conv_kernel": 4,
            f"{kind}.ssm.state_size": 128,
            f"{kind}.ssm.group_count": 16,
            f"{kind}.ssm.inner_size": 32 * 128,
            f"{kind}.ssm.time_step_rank": 32,
        }
    return values


# ---------------------------------------------------------------------------------------------- the weights
def _finer(number: int, total: int) -> bool:
    """Whether the rule for Q4_K_M keeps this one of the more sensitive tables in the finer form."""
    return number < total // 8 or number >= 7 * total // 8 or (number - total // 8) % 3 == 2


def _attention(model: KnownModel, layer: int, number: int, total: int) -> list[Weights]:
    """Layers that remember the conversation. ``number``: which of the ``total`` tables that are kept finer."""
    at, width = f"blk.{layer}", model.width
    asks, remembers = model.heads * model.head_size, model.heads_kv * model.head_size
    out = Weights(f"{at}.attn_output.weight", (asks, width), "Q4_K")
    finer = "Q6_K" if _finer(number, total) else "Q4_K"
    if model.kind == "phi3":
        return [Weights(f"{at}.attn_qkv.weight", (width, asks + 2 * remembers), finer), out]
    asks *= 2 if model.kind == "qwen35" else 1  # half of it is a gate
    tables = [
        Weights(f"{at}.attn_q.weight", (width, asks), "Q4_K"),
        Weights(f"{at}.attn_k.weight", (width, remembers), "Q4_K"),
        Weights(f"{at}.attn_v.weight", (width, remembers), finer),
        out,
    ]
    if model.kind in {"qwen3", "qwen35", "gemma3"}:
        tables += [Weights(f"{at}.attn_{part}_norm.weight", (model.head_size,)) for part in ("q", "k")]
    return tables


def _state(model: KnownModel, layer: int, number: int, total: int) -> list[Weights]:
    """Layers that keep a state of fixed size instead of the conversation."""
    at, width = f"blk.{layer}", model.width
    if model.kind == "granitehybrid":
        inner, state, groups = 2 * width, 128, 64
        return [
            Weights(f"{at}.ssm_in.weight", (width, 2 * inner + 2 * state + groups), "Q4_K"),
            Weights(f"{at}.ssm_conv1d.weight", (4, inner + 2 * state)),
            Weights(f"{at}.ssm_conv1d.bias", (inner + 2 * state,)),
            Weights(f"{at}.ssm_dt.bias", (groups,)),
            Weights(f"{at}.ssm_a", (1, groups)),
            Weights(f"{at}.ssm_d", (1, groups)),
            Weights(f"{at}.ssm_norm.weight", (inner,)),
            Weights(f"{at}.ssm_out.weight", (inner, width), "Q4_K"),
        ]
    keys, values = 16 * 128, 32 * 128
    return [
        Weights(f"{at}.attn_qkv.weight", (width, 2 * keys + values), "Q6_K" if _finer(number, total) else "Q4_K"),
        Weights(f"{at}.attn_gate.weight", (width, values), "Q4_K"),
        Weights(f"{at}.ssm_conv1d.weight", (4, 2 * keys + values)),
        Weights(f"{at}.ssm_dt.bias", (32,)),
        Weights(f"{at}.ssm_a", (32,)),
        Weights(f"{at}.ssm_beta.weight", (width, 32), "Q4_K"),
        Weights(f"{at}.ssm_alpha.weight", (width, 32), "Q4_K"),
        Weights(f"{at}.ssm_norm.weight", (128,)),
        Weights(f"{at}.ssm_out.weight", (values, width), "Q4_K"),
    ]


def _feed_forward(model: KnownModel, layer: int) -> list[Weights]:
    at, width, inner = f"blk.{layer}", model.width, model.feed_forward
    down = "Q6_K" if _finer(layer, model.layers) else "Q4_K"
    if model.experts:
        shapes = {"gate": (width, inner), "down": (inner, width), "up": (width, inner)}
        tables = [Weights(f"{at}.ffn_gate_inp.weight", (width, model.experts))]
        tables.append(Weights(f"{at}.ffn_gate_inp.bias", (model.experts,)))
        for part, (row, rows) in shapes.items():
            tables.append(Weights(f"{at}.ffn_{part}_exps.weight", (row, rows, model.experts), "MXFP4"))
            tables.append(Weights(f"{at}.ffn_{part}_exps.bias", (rows, model.experts)))
        return tables
    if model.kind == "phi3":  # the gate and the other half are one table
        up = [Weights(f"{at}.ffn_up.weight", (width, 2 * inner), "Q4_K")]
    else:
        up = [Weights(f"{at}.ffn_{part}.weight", (width, inner), "Q4_K") for part in ("gate", "up")]
    return [*up, Weights(f"{at}.ffn_down.weight", (inner, width), down)]


def _weights(model: KnownModel) -> list[Weights]:
    width, layers = model.width, range(model.layers)
    remembers = list(layers if model.attention_layers is None else model.attention_layers)
    # Where a table serves twice, or stands last, the rule keeps it finer.
    first = "Q4_K" if model.own_output else "Q6_K"
    tables = [Weights("token_embd.weight", (width, model.dictionary), first), Weights("output_norm.weight", (width,))]
    if model.own_output:
        tables.append(Weights("output.weight", (width, model.dictionary), "Q6_K"))
    if model.kind == "phi3":
        tables += [Weights(f"rope_factors_{which}.weight", (model.head_size * 3 // 8,)) for which in ("long", "short")]
    counted = remembers if model.kind == "granitehybrid" else list(layers)  # what the rule counts through
    for layer in layers:
        at = f"blk.{layer}"
        tables.append(Weights(f"{at}.attn_norm.weight", (width,)))
        part = _attention if layer in remembers else _state
        tables += part(model, layer, counted.index(layer) if layer in counted else 0, len(counted))
        if model.kind == "gpt-oss":
            tables += [
                Weights(f"{at}.attn_{part}.bias", (size,))
                for part, size in (
                    ("q", model.heads * model.head_size),
                    ("k", model.heads_kv * model.head_size),
                    ("v", model.heads_kv * model.head_size),
                    ("output", width),
                )
            ]
            tables.append(Weights(f"{at}.attn_sinks.weight", (model.heads,)))
        if model.kind == "gemma3":
            norms = ("post_attention_norm", "ffn_norm", "post_ffw_norm")
            tables += [Weights(f"{at}.{norm}.weight", (width,)) for norm in norms]
        else:
            norm = "post_attention_norm" if model.kind in {"qwen35", "gpt-oss"} else "ffn_norm"
            tables.append(Weights(f"{at}.{norm}.weight", (width,)))
        tables += _feed_forward(model, layer)
    if model.kind == "gpt-oss":  # published in a compression of its own, in which only the experts are that small
        return [replace(table, kind="Q8_0") if table.kind.startswith("Q") else table for table in tables]
    return tables


def build(name: str, *, dictionary: bool = True) -> tuple[dict[str, Value], list[Weights]]:
    """The values and the tables of the file. A dictionary takes a moment to make and to read, and few tests need it."""
    model = KNOWN_MODELS[name]
    return _values(name, model) | (_dictionary(model) if dictionary else {}), _weights(model)


def write_known_model(name: str, path: Path) -> None:
    write_empty_model(path, *build(name))


if __name__ == "__main__":
    write_known_model(sys.argv[1], Path(sys.argv[2]))
