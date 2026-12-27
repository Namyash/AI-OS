"""``python3 -m installer.helper --allow-user NAME``: serve the wizard's requests on the socket systemd passed in.

Root only. Exit status 77 when not root, 78 when the arguments or the socket activation are wrong (the same meanings as
the engine's), 0 when stopped by a signal.
"""

from __future__ import annotations

import argparse
import os
from collections.abc import Callable, Sequence
from typing import Any

from helper_service.server import run_helper
from installer.errors import EXIT_NOPERM
from installer.helper.job import InstallJob
from installer.helper.protocol import dispatcher_for
from installer.host import LinuxHost
from installer.log import configure_logging
from installer.runner import SubprocessLauncher, SubprocessRunner


def main(argv: Sequence[str] | None = None, *, geteuid: Callable[[], int] | None = None, **for_tests: Any) -> int:
    """Run the helper. The keyword arguments are for tests: who is asking, and what ``run_helper`` takes."""
    parser = argparse.ArgumentParser(prog="python3 -m installer.helper", description="Install helper for the wizard.")
    parser.add_argument(
        "--allow-user", action="append", required=True, metavar="NAME", help="an account whose requests are answered"
    )
    arguments = parser.parse_args(argv)
    logger = configure_logging()

    effective_uid = geteuid() if geteuid is not None else (os.geteuid() if hasattr(os, "geteuid") else -1)
    if effective_uid != 0:
        logger.error("the install helper must run as root")
        return EXIT_NOPERM
    job = InstallJob(LinuxHost(), SubprocessLauncher(), SubprocessRunner())
    return run_helper(dispatcher_for(job), arguments.allow_user, **for_tests)
