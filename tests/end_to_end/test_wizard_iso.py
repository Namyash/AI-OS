"""Installs the built ISO through its own install wizard under QEMU (software emulation) in a container.

Very slow (the kiosk runs while the system is copied through an encrypted volume) and needs Docker plus an ISO that
contains the wizard, so it is deselected by default:

    python -m pytest tests/end_to_end/test_wizard_iso.py -m e2e

Unlike test_install_iso.py, nothing here is a plan file: the live ISO boots with its kiosk, and the test does what a
person does, typing on the guest's keyboard and reading its screen (tests/end_to_end/container_wizard.py). It picks the
disk, names the account, types the passphrase twice and the disk's name, waits through the installation, shows the
recovery key, confirms it and presses "Restart now". Then the installed disk is booted and must unlock with that
passphrase, as a person would (on the screen: the wizard adds no serial console to the installed kernel line), and
show the assistant. In its drive lies a disc with models (models_disc.py): on the page of the models one is brought in,
and three that must not come in do not. The person uses it and asks it something. After another start it is loaded again
by itself and answers, and the first conversation is still there. The machine has no way to the internet in all of this.
A screenshot of every page is kept (not the ones that show the recovery key and the unlock prompt).

The passphrase is random per run and never printed. Variables, defaults and how to read a failure:
docs/development/INSTALL_TESTING.md.
"""

from __future__ import annotations

import os
import secrets
from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.end_to_end.boot_harness import (
    BootEnvironmentError,
    ConfigError,
    IsoNotFoundError,
    docker_unavailable_reason,
    ensure_image,
    locate_iso,
)
from tests.end_to_end.install_harness import SCREENSHOT_DIR, InstallConfig, InstallSession, StepResult
from tests.end_to_end.install_plan import Secret
from tests.end_to_end.models_disc import write_models_disc

pytestmark = pytest.mark.e2e


def _fail(headline: str, step: StepResult) -> None:
    pytest.fail(
        "\n".join([headline, *step.problems, "", f"last console lines ({step.log}):", step.tail()]), pytrace=False
    )


@pytest.fixture(scope="module")
def prerequisites() -> tuple[Path, InstallConfig]:
    if reason := docker_unavailable_reason():
        pytest.skip(f"cannot run the wizard test: {reason}")
    try:
        return locate_iso(), InstallConfig.from_env(os.environ)
    except IsoNotFoundError as error:
        pytest.skip(str(error))
    except ConfigError as error:
        pytest.fail(str(error), pytrace=False)


@pytest.fixture(scope="module")
def session(prerequisites: tuple[Path, InstallConfig]) -> Iterator[InstallSession]:
    """The run's volume with the blank disk and what the wizard run types. The passphrase uses only lower-case letters
    and digits: it is typed one key at a time into a slow emulated keyboard, and a shifted key is one more thing to
    drop."""
    _, config = prerequisites
    try:
        with InstallSession(ensure_image(), config, passphrase=Secret(secrets.token_hex(12))) as running:
            running.prepare_wizard()
            yield running
    except BootEnvironmentError as error:
        pytest.fail(f"cannot run the wizard test: {error}", pytrace=False)


@pytest.fixture(scope="module")
def wizard(session: InstallSession, prerequisites: tuple[Path, InstallConfig]) -> StepResult:
    try:
        result = session.drive_wizard(prerequisites[0])
        shots = session.keep_screenshots()
    except BootEnvironmentError as error:
        pytest.fail(f"cannot run the wizard test: {error}", pytrace=False)
    print(f"wizard console log: {result.log}")
    print(f"screenshots ({len(shots)}): {SCREENSHOT_DIR}")
    return result


def test_the_wizard_installs_the_iso_and_the_guest_restarts(wizard: StepResult) -> None:
    if wizard.problems:
        _fail("the wizard run did not install the system:", wizard)


def test_the_system_the_wizard_installed_unlocks_brings_in_a_model_and_answers_with_it(
    session: InstallSession, wizard: StepResult, tmp_path: Path
) -> None:
    """A person's first start: the unlock prompt is on the screen (the wizard adds no serial console to the kernel
    line), the passphrase typed in the wizard opens the disk, and what comes up is the assistant, not the installer.
    From there it goes on to the models and back: the drive, the store, the engine and the pages are the real ones."""
    if wizard.problems:
        _fail("the wizard run did not install the system, so there is nothing to boot:", wizard)
    write_models_disc(tmp_path / "models.iso")
    result = session.boot_installed_by_screen(tmp_path / "models.iso")
    print(f"installed boot console log: {result.log}")
    if result.problems:
        _fail("the system installed through the wizard did not start up for a person at the screen:", result)


def test_after_a_restart_the_model_answers_again_and_the_conversation_is_still_there(
    session: InstallSession, wizard: StepResult
) -> None:
    if wizard.problems:
        _fail("the wizard run did not install the system, so there is nothing to boot:", wizard)
    result = session.boot_installed_again()
    print(f"console log of the next boot: {result.log}")
    if result.problems:
        _fail("after a restart the system was not as the person had left it:", result)


def test_a_screenshot_of_every_page_was_kept(session: InstallSession, wizard: StepResult) -> None:
    session.keep_screenshots()  # after the installed boots, so their pictures are included (and kept when one failed)
    names = {path.name for path in SCREENSHOT_DIR.glob("*.png")}
    wizards = ("01-disk", "02-account", "03-passphrase", "04-review", "05-installing", "07-restart")
    models = ("02-assistant", "03-models", "04-damaged", "05-brought-in", "06-in-use", "07-talk", "08-answer")
    for stage in (*wizards, *(f"installed-{stage}" for stage in models), "again-02-talk", "again-03-earlier"):
        assert f"{stage}.png" in names, f"no screenshot of the {stage} page was kept: {sorted(names)}"
    assert not any("recovery-key" in name or "unlock" in name for name in names), (
        "the pages that show the recovery key and the typed passphrase must not be kept"
    )
