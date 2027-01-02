"""Whether a model was made to talk. Most were. Others turn a text into numbers for its meaning, put texts in an order,
or write a whole text at once instead of word by word. The engine loads these as well, and cannot answer with them.

Their files say so. model_runtime/tests/integration/fit.sh compares this with what the engine can do, for nearly every
kind of model it knows.
"""

from __future__ import annotations

from model_runtime.manager.model_file import ModelHead

# How a model makes one row of numbers out of a whole text, as the format numbers the ways. Only models that are made
# for this name one. Some programs write 0 or a very large number into every file, which means that there is none.
_ROWS_OF_NUMBERS = (1, 2, 3)
_AN_ORDER = 4

GIVES_NUMBERS = (
    "This model does not talk. It turns texts into numbers for their meaning, with which they can be found again."
    " The assistant does not use such models yet."
)
DOES_SOMETHING_ELSE = "This model does not talk: it was made for something else."


def why_it_cannot_talk(head: ModelHead) -> str:
    """In words for a person; empty when it can."""
    kind = head.architecture
    rows = head.values.get(f"{kind}.pooling_type")
    if rows in _ROWS_OF_NUMBERS:
        return GIVES_NUMBERS
    does_not_go_word_by_word = head.values.get(f"{kind}.attention.causal") is False
    decides = any(key.startswith(f"{kind}.decision.") for key in head.values)
    return DOES_SOMETHING_ELSE if rows == _AN_ORDER or does_not_go_word_by_word or decides else ""
