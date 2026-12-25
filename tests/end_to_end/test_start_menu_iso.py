"""Starts the built ISO the way a person does: from the optical drive, through the start menu that is on it.

The other tests load the kernel straight from the ISO, so they would not notice a medium that cannot start by itself.
Here the boot loader on the medium does the work (ISOLINUX under BIOS, GRUB under UEFI); Enter is pressed at its menu,
and the installer's first page must come up. Slow (minutes for each firmware) and needs Docker plus an ISO:

    python -m pytest tests/end_to_end/test_start_menu_iso.py -m e2e

It skips, with the reason, when Docker or an ISO is missing. How to read a failure: docs/development/BOOT_TESTING.md.
"""

from __future__ import annotations

import os
import secrets

import pytest

from tests.end_to_end.boot_harness import (
    BootEnvironmentError,
    ConfigError,
    IsoNotFoundError,
    docker_unavailable_reason,
    ensure_image,
    locate_iso,
)
from tests.end_to_end.install_harness import InstallConfig, InstallSession
from tests.end_to_end.install_plan import Secret

pytestmark = pytest.mark.e2e


@pytest.mark.parametrize("firmware", ["bios", "uefi"])
def test_the_medium_starts_by_itself_and_shows_the_installer(firmware: str) -> None:
    if reason := docker_unavailable_reason():
        pytest.skip(f"cannot run the start menu test: {reason}")
    try:
        iso, config = locate_iso(), InstallConfig.from_env(os.environ)
        with InstallSession(ensure_image(), config, passphrase=Secret(secrets.token_hex(12))) as session:
            if firmware == "uefi" and not session.probe_uefi():
                pytest.skip("the QEMU image has no UEFI firmware")
            result = session.start_from_menu(iso, firmware)
    except IsoNotFoundError as error:
        pytest.skip(str(error))
    except (BootEnvironmentError, ConfigError) as error:
        pytest.fail(f"cannot run the start menu test: {error}", pytrace=False)
    print(f"console log: {result.log}")
    if result.problems:
        pytest.fail(
            "\n".join(["the medium did not start by itself:", *result.problems, "", result.tail()]), pytrace=False
        )
