"""The accounts of the system image: which names are taken, and which account belongs to the live session only.

``useradd`` refuses a name that an account or a group already has (``backup``, ``games``, ``staff``, the services' own
accounts). In the engine it runs near the end, when the disk has long been erased and the system copied, so the same
question is asked first, of the image's own account files. No list of names is kept here. The live session's user does
not count: the engine deletes it before it creates the new account.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from installer.errors import InstallerError, PlanError
from installer.host import Host

ACCOUNT_FILES = ("/etc/passwd", "/etc/group")
DEFAULT_LIVE_USER = "user"  # live-config's own default when no other name is configured

_USER_NAME = re.compile(r"[a-z_][a-z0-9_-]{0,31}")
_LIVE_USERNAME = re.compile(r"""^\s*(?:export\s+)?LIVE_USERNAME\s*=\s*["']?([^"'\s#]+)["']?""", re.MULTILINE)


@dataclass(frozen=True)
class SystemFiles:
    """The files of a system that lies below one directory, or below several stacked ones (base first)."""

    host: Host
    roots: Sequence[str]

    def read(self, path: str) -> str | None:
        """The text of ``path``, from the last root that has it (a later layer's file replaces an earlier one's)."""
        for root in reversed(self.roots):
            try:
                return self.host.read_text(f"{root.rstrip('/')}{path}")
            except OSError:
                continue
        return None

    def entries(self, directory: str) -> list[str]:
        """The names in ``directory`` over all roots; empty when none has it."""
        found: set[str] = set()
        for root in self.roots:
            try:
                found.update(self.host.listdir(f"{root.rstrip('/')}{directory}"))
            except OSError:
                continue
        return sorted(found)


def parse_names(text: str) -> set[str]:
    """The names in a passwd or a group file (both start each line with one)."""
    return {line.split(":", 1)[0] for line in text.splitlines() if line and not line.startswith("#")}


def live_user(files: SystemFiles) -> str | None:
    """The live session's user: from live-config's configuration, else its default; only if the account exists."""
    name = DEFAULT_LIVE_USER
    for path in (
        "/etc/live/config.conf",
        *(f"/etc/live/config.conf.d/{e}" for e in files.entries("/etc/live/config.conf.d")),
    ):
        found = _LIVE_USERNAME.findall(files.read(path) or "")
        if found:
            name = found[-1]
    if not _USER_NAME.fullmatch(name):
        raise InstallerError("the live session's user name in /etc/live is not a valid account name")
    return name if name in parse_names(files.read("/etc/passwd") or "") and name != "root" else None


def names_in_use(files: SystemFiles) -> frozenset[str]:
    """Every account and group name the installed system will have before the new account is created."""
    names: set[str] = set()
    for path in ACCOUNT_FILES:
        text = files.read(path)
        if text is None:
            raise InstallerError(f"the live system has no readable {path}")
        names |= parse_names(text)
    return frozenset(names - {live_user(files)})


def require_free_name(username: str, files: SystemFiles) -> None:
    """``PlanError`` when the system to be installed already has an account or a group called ``username``."""
    if username in names_in_use(files):
        raise PlanError("username is already the name of an account or a group of the system; choose another one")
