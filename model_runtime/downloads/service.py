"""``python3 -m model_runtime.downloads --allow-user NAME``: serve the backend's requests on the socket of systemd.

The firewall is open for as long as this runs. So it ends by itself as soon as nothing is being fetched and nobody has
asked for some seconds; the socket stays, and the next request starts it again.

Exit status 77 when run as root, which it has no use for; 78 when the arguments or the socket activation are wrong; 0
otherwise.
"""

from __future__ import annotations

import argparse
import logging
import os
import socket
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict
from pathlib import Path
from time import monotonic
from typing import Any

from helper_service import errors
from helper_service.errors import HelperError
from helper_service.protocol import Dispatcher, Operation, text, whole_number
from helper_service.server import ConnectionPolicy, run_helper, serve_connection
from model_runtime.downloads.downloader import Downloader
from model_runtime.downloads.folder import WaitingFolder
from model_runtime.downloads.hub import Hub, Wanted, is_checksum, is_model_file, is_repository, is_revision
from model_runtime.downloads.internet import HubError, Internet
from model_runtime.downloads.state import Running

WAITING_DIR = Path("/var/lib/pai-downloads")
STATE_DIR = Path("/var/lib/pai-download-state")
QUIET = 5.0  # seconds without a request
LOOK_AROUND = 0.5  # seconds after which it looks again whether it is still needed
MOST_WORDS = 400  # bytes
EXIT_REFUSED_ROOT = 77

log = logging.getLogger("downloads")

type Serve = Callable[[socket.socket, Dispatcher, ConnectionPolicy], None]


def operations(hub: Hub, downloader: Downloader) -> Mapping[str, Operation]:
    def asking(question: Callable[[str], dict[str, Any]], what: str) -> dict[str, Any]:
        try:
            return question(what)
        except HubError as error:
            raise HelperError(errors.REFUSED, str(error), error.reason) from None

    def start(**wanted: Any) -> dict[str, Any]:
        downloader.start(Wanted(**wanted))
        return asdict(downloader.state())

    def cancel() -> dict[str, Any]:
        downloader.cancel()
        return asdict(downloader.state())

    return {
        "search": Operation(lambda words: asking(hub.search, words), {"words": text(MOST_WORDS)}),
        "files": Operation(lambda repository: asking(hub.files, repository), {"repository": is_repository}),
        "start": Operation(
            start,
            {
                "repository": is_repository,
                "revision": is_revision,
                "file": is_model_file,
                "size_bytes": whole_number(1),
                "sha256": is_checksum,
            },
        ),
        "cancel": Operation(cancel),
    }


def serve_while_needed(busy: Callable[[], bool], quiet: float = QUIET) -> Serve:
    """Like ``helper_service.server.serve_forever``, one connection at a time, but with an end."""

    def serve(listener: socket.socket, dispatcher: Dispatcher, policy: ConnectionPolicy) -> None:
        listener.settimeout(LOOK_AROUND)
        last = monotonic()
        while busy() or monotonic() - last < quiet:
            try:
                connection, _address = listener.accept()
            except TimeoutError:
                continue
            serve_connection(connection, dispatcher, policy)
            last = monotonic()
        dispatcher.log.info("nobody needs it any more")

    return serve


def main(argv: Sequence[str] | None = None, *, geteuid: Callable[[], int] | None = None, **for_tests: Any) -> int:
    """Run the service. The keyword arguments are for tests: who is asking, and what ``run_helper`` takes."""
    parser = argparse.ArgumentParser(
        prog="python3 -m model_runtime.downloads", description="Fetches AI models from huggingface.co."
    )
    parser.add_argument(
        "--allow-user", action="append", required=True, metavar="NAME", help="an account whose requests are answered"
    )
    arguments = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

    if (geteuid or getattr(os, "geteuid", lambda: -1))() == 0:
        log.error("the download service has no use for the rights of root and refuses them")
        return EXIT_REFUSED_ROOT
    running = Running(STATE_DIR)
    hub = Hub(Internet())
    downloader = Downloader(hub, WaitingFolder(WAITING_DIR), STATE_DIR, log)
    dispatcher = Dispatcher(operations(hub, downloader), log)
    how = {"serve": serve_while_needed(downloader.busy), **for_tests}
    try:
        return run_helper(dispatcher, arguments.allow_user, **how)
    finally:
        downloader.close()
        running.close()
