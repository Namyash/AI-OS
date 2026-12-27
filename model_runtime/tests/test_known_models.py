"""The files that stand in for known models: are they built like the real ones?"""

from __future__ import annotations

from functools import cache
from pathlib import Path

import pytest

from model_runtime.manager.model_build import ModelBuild
from model_runtime.manager.model_file import read_head
from model_runtime.tests import known_models
from model_runtime.tests.known_models import KNOWN_MODELS, write_known_model
from model_runtime.tests.model_writer import UnwrittenModel, Weights, head, padded, write_empty_model

build = cache(known_models.build)  # a real dictionary takes a moment to make


@pytest.mark.parametrize("name", KNOWN_MODELS)
def test_the_file_is_as_large_as_the_published_one(name: str) -> None:
    """Every table counts for this: one layer too many or a wrong width would show as tens of megabytes. What remains is
    the text of the real dictionary, which is not copied here."""
    values, weights = build(name)
    published = KNOWN_MODELS[name].published_size
    beside_the_weights = published - sum(padded(table.size) for table in weights)
    assert 0 < beside_the_weights < 14_000_000
    assert len(head(values, weights)) == pytest.approx(beside_the_weights, abs=2_100_000)


@pytest.mark.parametrize("name", KNOWN_MODELS)
def test_our_own_reader_understands_it(name: str) -> None:
    values, weights = build(name)
    found = read_head(UnwrittenModel(values, weights))
    assert found.architecture == KNOWN_MODELS[name].kind
    assert [(table.name, table.size) for table in found.tables] == [(table.name, table.size) for table in weights]
    assert found.length("tokenizer.ggml.tokens") == KNOWN_MODELS[name].dictionary
    assert found.length("tokenizer.ggml.merges") == KNOWN_MODELS[name].merges
    model = ModelBuild.of(found)
    assert (model.context, model.dictionary) == (
        KNOWN_MODELS[name].context,
        KNOWN_MODELS[name].dictionary + KNOWN_MODELS[name].merges,
    )


def test_a_file_on_the_disk_is_the_same_as_the_one_in_memory(tmp_path: Path) -> None:
    values, weights = {"general.architecture": "llama"}, [Weights("a", (32, 100)), Weights("b", (7,))]
    write_empty_model(tmp_path / "small.gguf", values, weights)
    unwritten = UnwrittenModel(values, weights)
    assert (tmp_path / "small.gguf").stat().st_size == unwritten.size
    with (tmp_path / "small.gguf").open("rb") as file:
        assert read_head(file) == read_head(unwritten)


def test_a_known_model_can_be_written_by_its_name(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[Path] = []
    monkeypatch.setattr("model_runtime.tests.known_models.write_empty_model", lambda path, *_: asked.append(path))
    write_known_model("Llama 3.2 1B", tmp_path / "model.gguf")
    assert asked == [tmp_path / "model.gguf"]
