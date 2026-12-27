"""Opening a file in a folder where another account can write as well: one that talks to strangers, for example, and
could have been taken over by them. Whatever lies there, looking at it must neither lead anywhere else nor take long.
"""

from __future__ import annotations

import errno
import os
import stat
from pathlib import Path
from typing import BinaryIO

_NOT_A_LINK = getattr(os, "O_NOFOLLOW", 0)
_WITHOUT_WAITING = getattr(os, "O_NONBLOCK", 0)
_BINARY = getattr(os, "O_BINARY", 0)  # Windows would change the line ends otherwise


def open_plain(path: Path, flags: int = os.O_RDONLY, mode: str = "rb") -> BinaryIO:
    """``OSError`` when it is no plain file: whoever opened a pipe would wait until somebody writes into it, and a link
    can lead anywhere. It is judged after it was opened, so nobody can swap it in between."""
    opened = os.open(path, flags | _NOT_A_LINK | _WITHOUT_WAITING | _BINARY, 0o600)
    if not stat.S_ISREG(os.fstat(opened).st_mode):
        os.close(opened)
        raise OSError(errno.EINVAL, "this is not a plain file")
    return open(opened, mode)
