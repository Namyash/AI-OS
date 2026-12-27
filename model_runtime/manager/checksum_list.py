"""Lists of checksums, as the program ``sha256sum`` writes them: on each line a SHA-256 and the file it is for."""

from __future__ import annotations

import re
from collections.abc import Mapping

# The list of the models that are here lies beside them. The store writes it, and ``sha256sum --check SHA256SUMS`` in
# that folder finds a model that has changed since it came.
LIST = "SHA256SUMS"

_LINE = re.compile(r"([0-9a-f]{64})(?: [ *](.+))?", re.IGNORECASE)


def read_list(raw: bytes) -> list[tuple[str, str]]:
    """The file and its checksum from every line that has one. The file is empty when the line does not name any."""
    lines = (_LINE.fullmatch(line.strip()) for line in raw.decode("utf-8-sig", errors="replace").split("\n"))
    return [(line[2] or "", line[1].lower()) for line in lines if line]


def write_list(checksums: Mapping[str, str]) -> bytes:
    return "".join(f"{checksum}  {file}\n" for file, checksum in sorted(checksums.items())).encode("utf-8")
