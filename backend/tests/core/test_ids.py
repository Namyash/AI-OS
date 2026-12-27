"""Ids: in the form of the standard, never the same, and in the order in which they were made."""

from __future__ import annotations

import time
import uuid

from backend.core import ids
from backend.core.ids import new_id


def test_an_id_is_a_uuid_of_version_7_with_the_time_in_front() -> None:
    before = time.time_ns() // 1_000_000
    made = uuid.UUID(new_id())
    assert (made.version, made.variant) == (7, uuid.RFC_4122)
    assert before <= made.int >> 80 <= time.time_ns() // 1_000_000


def test_ids_are_all_different_and_sort_by_the_time_they_were_made(monkeypatch) -> None:
    assert len({new_id() for _ in range(10_000)}) == 10_000
    made = []
    for moment in (1, 2, 255, 256, 1_790_000_000_000, 2**47):
        monkeypatch.setattr(ids.time, "time_ns", lambda moment=moment: moment * 1_000_000)
        made.append(new_id())
    assert made == sorted(made)
