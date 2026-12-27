"""How a model is built, as far as it decides how much memory it needs: its layers, their width, what they remember.

The engine knows about 170 kinds of models, and their files say it in different ways. Here it becomes a few numbers.
Where a file does not say enough, the larger number is taken. And what it says makes the need smaller only for kinds of
which we know that the engine follows it there. So the result can be too careful, but not too hopeful. (A file made to
deceive can still make the engine take more than we say. Then the limit of the engine's service ends it.)

model_runtime/tests/integration/fit.sh compares the result with the engine's own numbers, for every kind.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from model_runtime.manager.model_file import MAX_LAYERS, ModelHead

# Bytes of a number: in what the engine remembers of the conversation, and where it calculates.
REMEMBERED_NUMBER, NUMBER = 2, 4

# These kinds remember only the last part of the conversation in most of their layers: in all but every n-th. 0: only
# the file can say which layers these are. (In the engine's source: swa_type in src/models.)
WINDOW_KINDS = {
    **{"gemma2": 2, "gemma3": 6, "gemma3n": 5, "gpt-oss": 2, "plamo3": 8, "ricursive": 5},
    **dict.fromkeys(["afmoe", "cohere2", "ergo", "exaone-moe", "limite", "mellum", "muse-glimmer", "olmo2"], 4),
    **dict.fromkeys(["beam", "bienenelfe1", "cohere2moe", "domynedge", "flint", "gemma4", "granite_swa", "laguna"], 0),
    **dict.fromkeys(["maion-coder", "maple", "mimo2", "muse-spark", "smallthinker", "spark2_5", "step35"], 0),
}
# In these kinds a layer with a state does not remember the conversation, although the file gives it heads for that.
STATE_KINDS = frozenset({"clover_moe", "minimax-01", "qwen35", "qwen35moe", "qwen3next", "qwen4exp", "zonos3"})
# Of a state whose size the file does not say. A large one: 2 MiB for each layer.
UNKNOWN_STATE = 2 * 1024**2
# Usually the engine never writes down who sees whom, for every head and every pair of tokens. For these kinds it does,
# and for those with an index of tokens or with distances between them ("relative buckets"): up to three times at once.
PAIRS_KINDS = frozenset({"grok", "inkling2", "metis16"})
PAIRS = 3
# Weights packed in these ways the engine sorts anew for the processor (ggml-cpu/repack.cpp). A model without a last
# table of its own uses its first one again: sorted at the end and as it is at the start, so it is in memory twice.
# Server processors with AMX sort more kinds; for these the reserve has to do (fit.py).
SORTED_KINDS = frozenset({"IQ4_NL", "MXFP4", "Q2_K", "Q4_0", "Q4_K"})
FIRST_TABLE, LAST_TABLE = "token_embd.weight", "output.weight"
MAX_CONTEXT = 2**31 - 1  # tokens: the engine counts them with 32 bits
DICTIONARY = ("tokenizer.ggml.tokens", "tokenizer.ggml.merges")


def _weights(head: ModelHead) -> int:
    size = sum(table.size for table in head.tables)
    if not any(table.name == LAST_TABLE for table in head.tables):
        size += sum(table.size for table in head.tables if table.name == FIRST_TABLE and table.kind in SORTED_KINDS)
    return size


def _state_numbers(head: ModelHead) -> tuple[int, int]:
    """Of a layer with a state of fixed size: (how many numbers the state has, how many it handles for a token)."""
    inner, state = head.number("ssm.inner_size", 0), head.number("ssm.state_size", 0)
    handled = inner + 2 * head.number("ssm.group_count", 0) * state
    history = max(0, head.number("ssm.conv_kernel", 0) - 1) * handled
    return (history + state * inner if state * inner else 0), handled


def _layers_with_state(head: ModelHead, layers: int, heads: Sequence[int]) -> list[bool]:
    """Where nothing is said about it and there is a state, all layers have one."""
    if head.architecture in STATE_KINDS:
        if any(marked := head.numbers("attention.recurrent_layers", layers, 0)):
            return [entry != 0 for entry in marked]
        if interval := head.number("full_attention_interval", 0):
            return [(layer + 1) % interval != 0 for layer in range(layers)]
    if any(without_heads := [count == 0 for count in heads]):
        return without_heads
    return [_state_numbers(head)[0] > 0] * layers


def _layers_with_window(head: ModelHead, layers: int) -> list[bool]:
    if head.architecture not in WINDOW_KINDS or not head.number("attention.sliding_window", 0):
        return [False] * layers
    if isinstance(head.values.get(f"{head.architecture}.attention.sliding_window_pattern"), tuple):
        return [entry != 0 for entry in head.numbers("attention.sliding_window_pattern", layers, 0)]
    every = head.number("attention.sliding_window_pattern", WINDOW_KINDS[head.architecture])
    return [every != 0 and (layer + 1) % every != 0 for layer in range(layers)]


@dataclass(frozen=True, slots=True)
class ModelBuild:
    weights: int  # bytes
    per_token: int  # bytes the engine remembers for a token, in the layers that remember the whole conversation
    per_token_in_window: int  # and in the layers that remember only its last part
    window: int  # how many tokens these layers remember; 0 without such layers
    states: int  # bytes of the layers that keep a state of fixed size
    handled: int  # numbers the engine handles for each token it calculates with, where a layer is widest
    pairs: int  # and for each pair of tokens; 0 for most kinds
    dictionary: int  # entries
    context: int  # tokens: the longest conversation the model was made for

    @classmethod
    def of(cls, head: ModelHead) -> ModelBuild:
        """``ModelFileError`` when what the file says makes no sense or is not enough."""
        layers = head.number("block_count", least=1, most=MAX_LAYERS)
        width = head.number("embedding_length", least=1)
        all_heads = head.numbers("attention.head_count", layers, 0)
        heads = head.numbers("attention.head_count_kv", layers, max(all_heads))
        size = width // max(1, all_heads[0])
        key, value = head.number("attention.key_length", size), head.number("attention.value_length", size)
        index = head.number("attention.indexer.key_length", 0)  # one more key for every token
        in_window = head.number("attention.key_length_swa", key) + head.number("attention.value_length_swa", value)
        times = max(1, head.number("num_loops", 1)) * REMEMBERED_NUMBER  # some go through their layers several times
        streams = max(1, head.number("hyper_connection.count", 1))  # some have their width several times, side by side

        # A layer remembers the conversation or keeps a state. Only where all of them have a state, each has both.
        state, state_handled = _state_numbers(head)
        has_state, has_window = _layers_with_state(head, layers, heads), _layers_with_window(head, layers)
        has_both = all(has_state)
        full_heads = window_heads = 0
        for count, with_state, with_window in zip(heads, has_state, has_window, strict=True):
            if with_state and not has_both:
                continue
            if with_window:
                window_heads += count
            else:
                full_heads += count

        dense = max(head.numbers("feed_forward_length", layers, 0))
        expert = max(head.numbers("expert_feed_forward_length", layers, 0)) or dense
        experts = max(head.numbers("expert_used_count", layers, 0))
        widest = max(3 * dense, 3 * experts * expert, 4 * state_handled + (4 * width if has_both else 0))
        by_pairs = index or head.number("attention.relative_buckets_count", 0) or head.architecture in PAIRS_KINDS
        return cls(
            weights=_weights(head),
            per_token=full_heads * (key + value + index) * times,
            per_token_in_window=window_heads * (in_window + index) * times,
            window=head.number("attention.sliding_window", 0) if window_heads else 0,
            states=sum(has_state) * (state * NUMBER or UNKNOWN_STATE),
            handled=widest + 5 * (streams * width + layers * head.number("embedding_length_per_layer_input", 0)),
            pairs=PAIRS * max(all_heads) if by_pairs else 0,
            dictionary=sum(head.length(key) for key in DICTIONARY),
            context=head.number("context_length", least=1, most=MAX_CONTEXT),
        )
