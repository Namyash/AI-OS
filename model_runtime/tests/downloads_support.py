"""A computer with a made-up internet that has nothing but huggingface.co in it, and a waiting folder."""

from __future__ import annotations

import logging
import tempfile
from collections.abc import Callable
from functools import cache
from pathlib import Path

from model_runtime.downloads.downloader import Downloader
from model_runtime.downloads.folder import WaitingFolder
from model_runtime.downloads.hub import Hub, Wanted
from model_runtime.downloads.internet import Internet, safe_context
from model_runtime.downloads.state import DOWNLOADING, State
from model_runtime.tests.certificates import Authority
from model_runtime.tests.made_up_hub import FILES, HUB, MadeUpHub
from model_runtime.tests.store_support import wait_for

LOG = logging.getLogger("downloads")
HERE = "127.0.0.1"
REPOSITORY = "publisher/Toy-GGUF"
TOY = b"GGUF" + bytes(range(256)) * 4096  # a megabyte; for a download it is any file


@cache
def certificates() -> tuple[Path, Path, tempfile.TemporaryDirectory[str]]:
    """Who vouches for the made-up hub, and its certificate. Made once, because it takes a moment."""
    folder = tempfile.TemporaryDirectory(prefix="pai-hub-")
    authority = Authority(Path(folder.name))
    return authority.file, authority.vouch_for(HUB, "cdn-lfs.huggingface.co", FILES, "cdn.hf.co"), folder


class Computer:
    def __init__(self, base: Path) -> None:
        self.base = base
        self.waiting, self.notes = base / "waiting", base / "notes"
        self.waiting.mkdir()
        self.notes.mkdir()
        self.authority, certificate, _ = certificates()
        self.hub = MadeUpHub(certificate)
        self.addresses = {HUB: [HERE], FILES: [HERE]}
        self.internet = self.connected()

    def connected(self, allowed: Callable[[str], bool] = lambda address: address == HERE) -> Internet:
        return Internet(self.look_up, allowed, self.hub.port, safe_context(str(self.authority)))

    def look_up(self, host: str) -> list[str]:
        if host not in self.addresses:
            raise OSError("no such name")
        return self.addresses[host]

    def downloader(self) -> Downloader:
        """The service as it is after a start."""
        return Downloader(Hub(self.internet), WaitingFolder(self.waiting), self.notes, LOG)

    def publish(self, content: bytes = TOY, file: str = "toy.gguf", **said: object) -> Wanted:
        return self.hub.publish(REPOSITORY, file, content, **said)

    def here(self) -> dict[str, int]:
        """What lies in the waiting folder, and how large it is."""
        return {path.name: path.stat().st_size for path in self.waiting.iterdir()}


def finished(downloader: Downloader) -> State:
    wait_for(lambda: not downloader.busy(), "the end of the download")
    assert downloader.state().phase != DOWNLOADING
    return downloader.state()
