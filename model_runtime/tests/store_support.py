"""A computer with disc drives and a folder for models, all made of files."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import BinaryIO

from model_runtime.manager.checksum_list import LIST
from model_runtime.manager.machine import Machine
from model_runtime.store.drives import Drives
from model_runtime.store.folder import Folder
from model_runtime.tests.toy_model import toy_model
from scripts.vm.make_model_disc import write_disc

GIB = 1024**3
HANG_TIMEOUT = 30.0  # seconds to wait for what must come: only a test that hangs takes this long
TOY = toy_model()


class GatedFolder(Folder):
    """Holds back everything that is written until a test opens the gate, so that it can look at the middle."""

    def __init__(self, path: Path) -> None:
        super().__init__(path)
        self.gate = threading.Event()
        self.gate.set()
        self.error: OSError | None = None

    def receive(self) -> BinaryIO:
        file = super().receive()
        write = file.write

        def gated(data: bytes) -> int:
            assert self.gate.wait(HANG_TIMEOUT), "the test never opened the gate"
            if self.error is not None:
                raise self.error
            return write(data)

        class Gated:
            def __enter__(self) -> Gated:
                return self

            def __exit__(self, *_error: object) -> None:
                file.close()

            def __getattr__(self, name: str) -> object:
                return gated if name == "write" else getattr(file, name)

        return Gated()  # type: ignore[return-value]


class Computer:
    def __init__(self, base: Path) -> None:
        self.base = base
        self.dev, self.models, self.waiting = base / "dev", base / "models", base / "downloads"
        for folder in (self.dev, self.models, self.waiting):
            folder.mkdir()
        self.machine = Machine(8 * GIB, 5 * GIB, 4, 3, ())
        self.folder = GatedFolder(self.models)
        self.drives = Drives(self.dev, self.folder, lambda: self.machine)

    def insert(self, files: dict[str, bytes], drive: str = "sr0", checksums: bool = True) -> None:
        """Put a disc with these files into a drive."""
        source = self.base / f"for-{drive}"
        source.mkdir(exist_ok=True)
        for name, content in files.items():
            (source / name).write_bytes(content)
        with (self.dev / drive).open("wb") as disc:
            write_disc(disc, [source / name for name in files])
        if not checksums:  # the list gets a name that says nothing to anybody
            self.change("SHA256SUMS".encode("utf-16-be"), "SOMENOTES1".encode("utf-16-be"), drive)

    def change(self, old: bytes, new: bytes, drive: str = "sr0") -> None:
        """Change something that is on the disc exactly once."""
        content = (self.dev / drive).read_bytes()
        assert content.count(old) == 1 and len(old) == len(new)
        (self.dev / drive).write_bytes(content.replace(old, new))

    def damage(self, name: str, drive: str = "sr0") -> None:
        """Turn over a single bit near the end of a file on the disc."""
        with self.drives.open(drive) as disc:
            start, size = next(file.pieces[-1] for file in disc.files if file.path == name)
        content = bytearray((self.dev / drive).read_bytes())
        content[start + size - 100] ^= 1
        (self.dev / drive).write_bytes(content)

    def stored(self) -> list[str]:
        """Everything in the folder of the models but the list of their checksums."""
        return sorted(path.name for path in self.models.iterdir() if path.name != LIST)


def wait_for(condition: Callable[[], bool], what: str) -> None:
    deadline = time.monotonic() + HANG_TIMEOUT
    while not condition():
        assert time.monotonic() < deadline, f"timed out waiting for {what}"
        time.sleep(0.005)
