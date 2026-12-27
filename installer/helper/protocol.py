"""What the wizard may ask the install helper for (INSTALL_WIZARD_DESIGN.md): a closed list of operations.

The protocol itself is ``helper_service.protocol``. Nothing a client sends is ever a command, a path or a fragment of a
plan.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from helper_service.protocol import Dispatcher, Operation, text, whole_number
from installer.helper.disks import DISK_NAME
from installer.helper.job import InstallJob
from installer.log import LOGGER_NAME
from installer.plan import MAX_PASSPHRASE_LENGTH

_MAX_NAME_LENGTH = 64
# The passphrase is checked against the engine's rules; this only stops an absurd value before it is looked at.
_MAX_PASSPHRASE_BYTES = MAX_PASSPHRASE_LENGTH * 4 + 16

_START_FIELDS = {
    "disk": lambda value: isinstance(value, str) and DISK_NAME.fullmatch(value) is not None,
    "size_bytes": whole_number(least=1),
    "confirm_name": text(_MAX_NAME_LENGTH),
    "username": text(_MAX_NAME_LENGTH),
    "hostname": text(_MAX_NAME_LENGTH),
    "passphrase": text(_MAX_PASSPHRASE_BYTES),
}


def operations(job: InstallJob) -> dict[str, Operation]:
    def then_the_state(action: Callable[..., None]) -> Callable[..., dict[str, Any]]:
        def run(**fields: Any) -> dict[str, Any]:
            action(**fields)
            return job.state()

        return run

    def reboot() -> dict[str, Any]:
        job.reboot()
        return {}

    return {
        "state": Operation(job.state, quiet=True),
        "disks": Operation(lambda: {"disks": [disk.to_json() for disk in job.disks()]}),
        "start": Operation(then_the_state(job.start), _START_FIELDS),
        "recovery-key": Operation(lambda: {"recovery_key": job.recovery_key()}),
        "acknowledge": Operation(then_the_state(job.acknowledge)),
        "reboot": Operation(reboot),
    }


def dispatcher_for(job: InstallJob) -> Dispatcher:
    return Dispatcher(operations(job), logging.getLogger(f"{LOGGER_NAME}.helper"))
