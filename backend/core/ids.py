"""Ids for what the database keeps: UUIDs of version 7, which sort in the order in which they were made."""

from __future__ import annotations

import secrets
import time
import uuid


def new_id() -> str:
    """48 bits of the time in milliseconds, then chance (RFC 9562, section 5.7). Python 3.14 brings this along."""
    number = time.time_ns() // 1_000_000 << 80 | secrets.randbits(80)
    number = number & ~(0xF << 76) | 7 << 76  # the version
    number = number & ~(0b11 << 62) | 0b10 << 62  # and the variant
    return str(uuid.UUID(int=number))
