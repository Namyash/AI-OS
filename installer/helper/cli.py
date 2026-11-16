"""``python3 -m installer.helper --allow-user NAME``: serve the wizard's requests on the socket systemd passed in.

Root only. Exit status 77 when not root, 78 when the arguments or the socket activation are wrong (the same meanings as
the engine's), 0 when stopped by a signal.
"""

from __future__ import annotations

import argparse
import os
import signal
import socket
from collections.abc import Callable, Mapping, Sequence

from installer.errors import EXIT_CONFIG, EXIT_NOPERM, EXIT_OK
from installer.helper.job import InstallJob
from installer.helper.protocol import Dispatcher
from installer.helper.server import ConnectionPolicy, SocketActivationError, inherited_socket, serve_forever
from installer.host import LinuxHost
from installer.log import configure_logging
from installer.runner import SubprocessLauncher, SubprocessRunner


def _stop(_signum: int, _frame: object) -> None:
    raise SystemExit(EXIT_OK)


def _account_uid(name: str) -> int:
    import pwd  # not on every platform the tests run on, and only needed when the helper really starts

    return pwd.getpwnam(name).pw_uid


def resolve_uids(names: Sequence[str], lookup: Callable[[str], int] | None = None) -> frozenset[int]:
    """The uids of the named accounts. An account that does not exist is an error: a typo must not mean "nobody"."""
    find = lookup or _account_uid
    uids = set()
    for name in names:
        try:
            uids.add(find(name))
        except KeyError:
            raise ValueError(f"there is no account named {name!r}") from None
    return frozenset(uids)


def main(
    argv: Sequence[str] | None = None,
    *,
    environ: Mapping[str, str] | None = None,
    geteuid: Callable[[], int] | None = None,
    listener: socket.socket | None = None,
    serve: Callable[[socket.socket, Dispatcher, ConnectionPolicy], None] = serve_forever,
    lookup: Callable[[str], int] | None = None,
) -> int:
    """Run the helper. The keyword arguments are for tests: a fake environment, user lookup, socket and serve loop."""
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
    try:
        allowed = resolve_uids(arguments.allow_user, lookup)
        sock = listener or inherited_socket(os.environ if environ is None else environ, os.getpid())
    except (ValueError, SocketActivationError) as exc:
        logger.error("%s", exc)
        return EXIT_CONFIG

    job = InstallJob(LinuxHost(), SubprocessLauncher(), SubprocessRunner())
    signal.signal(signal.SIGTERM, _stop)
    logger.info("the install helper is ready")
    try:
        serve(sock, Dispatcher(job), ConnectionPolicy(allowed))
    except SystemExit as stop:
        return int(stop.code or EXIT_OK)
    finally:
        sock.close()
    return EXIT_OK
