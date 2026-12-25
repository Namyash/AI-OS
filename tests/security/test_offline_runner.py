"""The one-command test run (scripts/test/run-offline.sh): no test file is left out of it, and it really is offline."""

from __future__ import annotations

import re
import shlex
import subprocess
from pathlib import Path

import pytest

from tests.bash_support import find_working_bash

REPO = Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "scripts" / "test"
RUNNER = SCRIPTS / "run-offline.sh"
IN_CONTAINER = SCRIPTS / "in-container.sh"
# Not looked into: other people's packages, build results, and the frontend, whose tests are not Python.
SKIPPED_DIRECTORIES = {"node_modules", ".venv", "dist", ".git", "frontend"}
BASH = find_working_bash()


def suites() -> dict[str, tuple[list[str], list[str]]]:
    """Suite name -> (paths it runs, paths it leaves to another suite), read from the script."""
    found = {}
    for line in IN_CONTAINER.read_text(encoding="utf-8").splitlines():
        if match := re.fullmatch(r"pytest_suite (\S+) (.+) &", line):
            words = shlex.split(match[2])
            ignored = [word.removeprefix("--ignore=") for word in words if word.startswith("--ignore=")]
            found[match[1]] = ([word for word in words if not word.startswith("--")], ignored)
    return found


def python_test_files() -> list[str]:
    folders = [path for path in REPO.iterdir() if path.is_dir() and path.name not in SKIPPED_DIRECTORIES]
    return sorted(path.relative_to(REPO).as_posix() for folder in folders for path in folder.rglob("test_*.py"))


def covers(paths: list[str], file: str) -> bool:
    return any(file == path or file.startswith(f"{path}/") for path in paths)


def test_every_test_file_is_in_exactly_one_suite() -> None:
    files = python_test_files()
    assert len(files) > 50, "the search found too few test files: it is not looking at the repository"
    for file in files:
        homes = [
            name for name, (paths, ignored) in suites().items() if covers(paths, file) and not covers(ignored, file)
        ]
        assert len(homes) == 1, f"{file} is run by {homes or 'no suite'}"


def test_every_suite_that_runs_is_also_reported() -> None:
    text = IN_CONTAINER.read_text(encoding="utf-8")
    listed = re.search(r"^SUITES=\((.*)\)$", text, re.MULTILINE)
    assert listed is not None
    started = re.findall(r"^\s*(?:run|pytest)_suite ([a-z-]+) ", text, re.MULTILINE)
    assert listed[1].split() == started


def test_every_test_that_needs_root_is_marked_so_that_it_is_run_as_root() -> None:
    needing = {file for file in python_test_files() if "geteuid() != 0" in (REPO / file).read_text(encoding="utf-8")}
    needing -= {"tests/security/test_offline_runner.py"}
    assert needing, "no test that needs root was found: this looked at nothing"
    for file in needing:
        text = (REPO / file).read_text(encoding="utf-8")
        assert text.count("pytest.mark.root") == text.count("geteuid() != 0"), file
    command = next(
        line for line in IN_CONTAINER.read_text(encoding="utf-8").splitlines() if "run_suite as-root" in line
    )
    folders = [word for word in shlex.split(command) if "/" in word]
    assert all(covers(folders, file) for file in needing), f"the as-root suite looks in {folders} only"


def test_the_frontend_suite_runs_every_check_the_frontend_has() -> None:
    line = next(line for line in IN_CONTAINER.read_text(encoding="utf-8").splitlines() if "npm run typecheck" in line)
    for check in ("npm run typecheck", "npm run lint", "npm test", "npm run build"):
        assert check in line


def test_the_tests_run_without_a_network_and_cannot_change_the_sources() -> None:
    text = RUNNER.read_text(encoding="utf-8")
    run = text[text.index("docker run") :]
    assert "--network none" in run
    assert ":/src:ro" in run
    assert "--privileged" not in run
    assert "runuser -u tester" in IN_CONTAINER.read_text(encoding="utf-8"), (
        "a test must not pass only because it is root"
    )


@pytest.mark.skipif(BASH is None, reason="no working bash on this machine")
@pytest.mark.parametrize("arguments", [["--covrage"], ["--coverage", "extra"], ["backend"]])
def test_a_mistyped_option_is_refused_before_anything_starts(arguments: list[str]) -> None:
    command = [str(BASH), RUNNER.as_posix(), *arguments]
    done = subprocess.run(command, capture_output=True, text=True, check=False, timeout=30)  # noqa: S603
    assert done.returncode == 2 and "usage:" in done.stderr and "Preparing" not in done.stdout
