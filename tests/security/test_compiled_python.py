"""Every Python file on the image is compiled while the image is built (os/configuration/hooks/0900-compile-python).

When that is missing nothing fails: every service only starts two to three times slower, and nobody would notice. Here
the hook runs on small trees; tests/end_to_end/engine_guest.py looks at the finished image, where live-build deletes
such files.
"""

from __future__ import annotations

import importlib.util
import os
import subprocess
from pathlib import Path

import pytest

OS_DIR = Path(__file__).resolve().parents[2] / "os"
HOOK = OS_DIR / "configuration" / "hooks" / "0900-compile-python.hook.chroot"
LIBRARIES = "usr/lib/python3/dist-packages"  # where Debian's packages have theirs
OURS = "opt/pai"

pytestmark = pytest.mark.skipif(os.name != "posix", reason="runs sh and Debian's python3")


def run_hook(root: Path) -> subprocess.CompletedProcess[str]:
    environment = {**os.environ, "PAI_HOOK_ROOT": str(root)}
    return subprocess.run(["sh", str(HOOK)], env=environment, capture_output=True, text=True, check=False)  # noqa: S603, S607


def write(root: Path, path: str, text: str = "WHO = 'first'\n") -> Path:
    file = root / path
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(text, encoding="utf-8")
    return file


def who(root: Path) -> tuple[str, bool]:
    """What the program says when it is started as our services are, and whether it had been compiled."""
    done = subprocess.run(
        ["python3", "-s", "-v", "-c", "import program; print(program.WHO)"],  # noqa: S607
        cwd=root / OURS,
        env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
        capture_output=True,
        text=True,
        check=True,
    )
    return done.stdout.strip(), f"matches {root / OURS / 'program.py'}" in done.stderr


def test_every_program_and_library_is_compiled_and_everybody_may_read_it(tmp_path: Path) -> None:
    paths = (f"{OURS}/program.py", f"{OURS}/service/deep/down/__init__.py", f"{LIBRARIES}/library/part.py")
    sources = [write(tmp_path, path) for path in paths]
    done = run_hook(tmp_path)
    assert done.returncode == 0, done.stderr
    for source in sources:
        compiled = Path(importlib.util.cache_from_source(str(source)))
        assert compiled.stat().st_mode & 0o777 == 0o644 and compiled.parent.stat().st_mode & 0o777 == 0o755
    assert who(tmp_path) == ("first", True)


def test_what_runs_is_always_what_the_source_says_whatever_time_its_file_has(tmp_path: Path) -> None:
    source = write(tmp_path, f"{OURS}/program.py")
    assert run_hook(tmp_path).returncode == 0
    then = source.stat().st_mtime_ns
    os.utime(source, ns=(1, 1))
    assert who(tmp_path) == ("first", True), "a copy with another time is still as quick"
    source.write_text("WHO = 'later'\n", encoding="utf-8")  # as long as before
    os.utime(source, ns=(then, then))
    assert who(tmp_path) == ("later", False), "an update must never be ignored"


@pytest.mark.parametrize("folder", [OURS, LIBRARIES])
def test_a_file_that_cannot_be_compiled_stops_the_build(folder: str, tmp_path: Path) -> None:
    write(tmp_path, f"{OURS}/program.py")
    write(tmp_path, f"{folder}/broken.py", "def (:\n")
    done = run_hook(tmp_path)
    assert done.returncode != 0 and "broken.py" in done.stdout + done.stderr


def test_it_is_the_last_of_our_hooks() -> None:
    """live-build runs them in the order of their names, and one that comes later could bring another Python file."""
    assert max(path.name for path in OS_DIR.glob("*/hooks/*")) == HOOK.name
