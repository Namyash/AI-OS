"""What a model file may say about how the model is built, and what the engine makes of it."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace

import pytest

from model_runtime.manager import model_build
from model_runtime.manager.fit import MIB
from model_runtime.manager.model_build import ModelBuild
from model_runtime.manager.model_file import ModelFileError, read_head
from model_runtime.tests.known_models import build
from model_runtime.tests.model_writer import UnwrittenModel, Value, Weights

FIRST = Weights("token_embd.weight", (64, 1000))


def model(kind: str = "new", tables: Sequence[Weights] = (FIRST,), **values: Value) -> ModelBuild:
    """A small model: 4 layers, 64 wide, with 4 heads. Dots in the names of values are written as two underscores."""
    usual: dict[str, Value] = {
        "context_length": 4096,
        "embedding_length": 64,
        "block_count": 4,
        "feed_forward_length": 128,
        "attention.head_count": 4,
    }
    said = usual | {name.replace("__", "."): value for name, value in values.items()}
    head = {"general.architecture": kind} | {f"{kind}.{name}": value for name, value in said.items()}
    return ModelBuild.of(read_head(UnwrittenModel(head, tables)))


# For a token, in one layer with 4 heads of 64 / 4 numbers for the key and as many for the value, of 2 bytes each.
LAYER = 4 * (16 + 16) * 2


def per_token(build: ModelBuild) -> tuple[int, int]:
    return build.per_token, build.per_token_in_window


# ---------------------------------------------------------------------------------------------- the conversation
def test_what_a_file_does_not_say_follows_from_the_rest() -> None:
    assert per_token(model()) == (4 * LAYER, 0)
    assert per_token(model(attention__head_count_kv=1)) == (4 * LAYER // 4, 0)
    assert per_token(model(attention__head_count_kv=[4, 4, 1, 1])) == ((4 + 4 + 1 + 1) * 32 * 2, 0)
    assert per_token(model(attention__key_length=32)) == (4 * 4 * (32 + 16) * 2, 0)
    assert per_token(model(attention__head_count=[2, 4, 4, 4])) == (4 * 4 * (32 + 32) * 2, 0), "the engine asks layer 0"


def test_a_model_that_goes_through_its_layers_several_times_remembers_each_time() -> None:
    assert per_token(model(num_loops=3)) == (3 * 4 * LAYER, 0)
    assert per_token(model(num_loops=0)) == (4 * LAYER, 0)


def test_layers_with_a_window_remember_less() -> None:
    window: dict[str, Value] = {"attention__sliding_window": 512}
    listed = model("gemma4", **window, attention__sliding_window_pattern=[True, True, True, False])
    assert (*per_token(listed), listed.window) == (LAYER, 3 * LAYER, 512)
    assert per_token(model("gemma4", **window, attention__sliding_window_pattern=2)) == (2 * LAYER, 2 * LAYER)
    assert per_token(model("gemma2", **window)) == (2 * LAYER, 2 * LAYER), "the engine knows it: every second one"
    smaller = model("gemma2", **window, attention__key_length_swa=8, attention__value_length_swa=8)
    assert per_token(smaller) == (2 * LAYER, 2 * LAYER // 2), "these layers can have heads of another size"


@pytest.mark.parametrize(
    ("kind", "values"),
    [
        ("new", {"attention__sliding_window": 512, "attention__sliding_window_pattern": [True] * 4}),
        ("exaone4", {"attention__sliding_window": 512, "attention__sliding_window_pattern": [True] * 4}),
        ("gemma4", {"attention__sliding_window": 512}),
        ("gemma4", {"attention__sliding_window_pattern": [True] * 4}),
        ("gemma4", {"attention__sliding_window": 0, "attention__sliding_window_pattern": [True] * 4}),
    ],
    ids=["unknown kind", "the engine does not follow it", "not where", "not how long", "of no length"],
)
def test_a_window_counts_only_where_we_know_that_the_engine_follows_it(kind: str, values: dict[str, Value]) -> None:
    found = model(kind, **values)
    assert (*per_token(found), found.window) == (4 * LAYER, 0, 0)


STATE: dict[str, Value] = {
    "ssm__inner_size": 128,
    "ssm__state_size": 16,
    "ssm__conv_kernel": 4,
    "ssm__group_count": 1,
}
STATE_SIZE = (3 * (128 + 2 * 16) + 16 * 128) * 4


def test_layers_that_keep_a_state_instead_of_the_conversation() -> None:
    for said in ({"attention__recurrent_layers": [True, True, True, False]}, {"full_attention_interval": 4}):
        found = model("qwen35", **STATE, **said)
        assert (*per_token(found), found.states) == (LAYER, 0, 3 * STATE_SIZE)
    found = model(**STATE, attention__head_count_kv=[0, 4, 0, 4])
    assert (*per_token(found), found.states) == (2 * LAYER, 0, 2 * STATE_SIZE), "without heads they cannot remember it"


@pytest.mark.parametrize(
    ("kind", "said"),
    [
        ("new", {"attention__recurrent_layers": [True, True, True, False]}),
        ("new", {"full_attention_interval": 4}),
        ("qwen35", {"attention__recurrent_layers": [True] * 4}),
        ("qwen35", {}),
    ],
    ids=["unknown kind", "unknown kind with an interval", "all of them", "nothing said"],
)
def test_otherwise_every_layer_may_have_both(kind: str, said: dict[str, Value]) -> None:
    found = model(kind, **STATE, **said)
    assert (*per_token(found), found.states) == (4 * LAYER, 0, 4 * STATE_SIZE)


def test_which_layer_has_a_state_matters_when_they_differ() -> None:
    found = model("qwen35", **STATE, full_attention_interval=4, attention__head_count_kv=[1, 1, 1, 4])
    assert per_token(found) == (LAYER, 0)


def test_a_state_of_unknown_size_is_taken_as_a_large_one() -> None:
    assert model(attention__head_count_kv=[0, 4, 4, 4]).states == model_build.UNKNOWN_STATE
    half_said = model(attention__head_count_kv=[0, 4, 4, 4], ssm__inner_size=128, ssm__conv_kernel=4)
    assert half_said.states == model_build.UNKNOWN_STATE
    assert model().states == 0


# ---------------------------------------------------------------------------------------------- the working memory
def test_the_widest_place_decides_about_the_working_memory() -> None:
    assert model().handled == 3 * 128 + 5 * 64
    assert model(feed_forward_length=[128, 512, 0, 0]).handled == 3 * 512 + 5 * 64
    assert model(expert_used_count=4).handled == 4 * 3 * 128 + 5 * 64
    assert model(expert_used_count=4, expert_feed_forward_length=256).handled == 4 * 3 * 256 + 5 * 64
    assert model(expert_used_count=4, expert_feed_forward_length=0).handled == 4 * 3 * 128 + 5 * 64
    assert model(embedding_length_per_layer_input=16).handled == 3 * 128 + 5 * (64 + 4 * 16)
    assert model(hyper_connection__count=4).handled == 3 * 128 + 5 * 4 * 64, "its width four times, side by side"
    assert model(hyper_connection__count=0).handled == 3 * 128 + 5 * 64
    one_with_state = model(**STATE, attention__head_count_kv=[0, 4, 4, 4])
    assert one_with_state.handled == 4 * (128 + 32) + 5 * 64
    assert model(**STATE).handled == 4 * (128 + 32) + 4 * 64 + 5 * 64, "both at once where each layer has both"


@pytest.mark.parametrize(
    ("kind", "said"),
    [
        ("grok", {}),
        ("t5", {"attention__relative_buckets_count": 32}),
        ("new", {"attention__indexer__key_length": 8}),
    ],
)
def test_some_kinds_write_down_who_sees_whom(kind: str, said: dict[str, Value]) -> None:
    assert model(kind, **said).pairs == model_build.PAIRS * 4
    assert model().pairs == 0


def test_an_index_is_remembered_for_every_token() -> None:
    assert per_token(model(attention__indexer__key_length=8)) == (4 * 4 * (16 + 16 + 8) * 2, 0)
    listed: dict[str, Value] = {"attention__sliding_window": 512, "attention__sliding_window_pattern": [True] * 4}
    assert per_token(model("gemma4", **listed, attention__indexer__key_length=8)) == (0, 4 * 4 * (16 + 16 + 8) * 2)


# ---------------------------------------------------------------------------------------------- the weights
@pytest.mark.parametrize(
    ("kind", "own_last_table", "engine_says"),
    # In MiB, from the log of the engine for Llama 3.2 1B with its first table packed in these ways.
    [("Q4_K", False, 838.5), ("Q4_0", False, 838.5), ("Q6_K", False, 762.2), ("Q8_0", False, 822.9), ("Q4_K", True, 0)],
)
def test_a_first_table_that_is_used_again_can_be_in_memory_twice(
    kind: str, own_last_table: bool, engine_says: float
) -> None:
    values, weights = build("Llama 3.2 1B", dictionary=False)
    weights = [replace(table, kind=kind) if table.name == model_build.FIRST_TABLE else table for table in weights]
    if own_last_table:
        weights.append(Weights(model_build.LAST_TABLE, (2048, 128_256), "Q6_K"))
        engine_says = sum(table.size for table in weights) / MIB  # once each
    found = ModelBuild.of(read_head(UnwrittenModel(values, weights)))
    assert found.weights / MIB == pytest.approx(engine_says, abs=0.8)


# ---------------------------------------------------------------------------------------------- nonsense
@pytest.mark.parametrize("name", ["block_count", "embedding_length", "context_length"])
@pytest.mark.parametrize("value", [0, "many"])
def test_a_head_that_says_nonsense_is_refused(name: str, value: Value) -> None:
    with pytest.raises(ModelFileError):
        model(**{name: value})


@pytest.mark.parametrize("layers", [513, 2_000_000_000])
def test_more_layers_than_the_engine_has_room_for_are_refused(layers: int) -> None:
    with pytest.raises(ModelFileError):
        model(block_count=layers)
    assert model(block_count=512).per_token == 512 * LAYER
