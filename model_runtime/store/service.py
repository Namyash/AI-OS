"""``python3 -m model_runtime.store --allow-user NAME``: serve the backend's requests on the socket systemd passed in.

Exit status 77 when run as root, which it has no use for; 78 when the arguments or the socket activation are wrong; 0
when stopped by a signal.
"""

from __future__ import annotations

import argparse
import logging
import os
import re
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from helper_service.protocol import Dispatcher, Operation, text, whole_number
from helper_service.server import run_helper
from model_runtime.store.drives import DRIVE, Drives
from model_runtime.store.folder import MODEL_FILE, Folder
from model_runtime.store.importer import Importer

MODELS_DIR = Path("/var/lib/pai-models")
DOWNLOADS_DIR = Path("/var/lib/pai-downloads")
DEVICES_DIR = Path("/dev")
EXIT_REFUSED_ROOT = 77

log = logging.getLogger("models")


def _is_a_model(value: object) -> bool:
    return isinstance(value, str) and MODEL_FILE.fullmatch(value) is not None


def _is_a_checksum_or_none(value: object) -> bool:
    return value is None or (isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None)


def operations(drives: Drives, folder: Folder, importer: Importer) -> Mapping[str, Operation]:
    def begin(drive: str, path: str, size_bytes: int) -> dict[str, Any]:
        importer.start(drive, path, size_bytes)
        return importer.state()

    def take(file: str, sha256: str | None) -> dict[str, Any]:
        importer.take(file, sha256)
        return importer.state()

    def cancel() -> dict[str, Any]:
        importer.cancel()
        return importer.state()

    def delete(file: str) -> dict[str, Any]:
        folder.delete(file)
        return {}

    return {
        "discs": Operation(lambda: {"discs": drives.show()}),
        "import": Operation(
            begin,
            {
                "drive": lambda value: isinstance(value, str) and DRIVE.fullmatch(value) is not None,
                "path": text(4096),
                "size_bytes": whole_number(),
            },
        ),
        "take": Operation(take, {"file": _is_a_model, "sha256": _is_a_checksum_or_none}),
        "state": Operation(importer.state, quiet=True),
        "cancel": Operation(cancel),
        "delete": Operation(delete, {"file": _is_a_model}),
    }


def main(argv: Sequence[str] | None = None, *, geteuid: Callable[[], int] | None = None, **for_tests: Any) -> int:
    """Run the store. The keyword arguments are for tests: who is asking, and what ``run_helper`` takes."""
    parser = argparse.ArgumentParser(prog="python3 -m model_runtime.store", description="Keeps the AI models.")
    parser.add_argument(
        "--allow-user", action="append", required=True, metavar="NAME", help="an account whose requests are answered"
    )
    arguments = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

    if (geteuid or getattr(os, "geteuid", lambda: -1))() == 0:
        log.error("the store has no use for the rights of root and refuses them")
        return EXIT_REFUSED_ROOT
    folder = Folder(MODELS_DIR)
    drives = Drives(DEVICES_DIR, folder)
    dispatcher = Dispatcher(operations(drives, folder, Importer(drives, folder, DOWNLOADS_DIR, log)), log)
    return run_helper(dispatcher, arguments.allow_user, **for_tests)
