"""What Debian's own tools say about the files the image is made of.

The other tests in this directory read these files with the project's own eyes. A mistake that only the real program
notices (an unknown setting, a rule it cannot parse) would otherwise be found when the finished image is booted.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from tests.security.test_offline_runner import SKIPPED_DIRECTORIES

REPO = Path(__file__).resolve().parents[2]
RULESET = REPO / "os" / "security" / "rootfs" / "etc" / "nftables.conf"
UNIT_KINDS = {".service", ".socket", ".target", ".timer", ".path", ".mount"}


def needs(program: str) -> pytest.MarkDecorator:
    return pytest.mark.skipif(shutil.which(program) is None, reason=f"needs {program}")


def output_of(*command: str, **environment: str) -> tuple[int, str]:
    done = subprocess.run(  # noqa: S603 - fixed programs on the repository's own files
        command, capture_output=True, text=True, check=False, timeout=120, cwd=REPO, env={**os.environ, **environment}
    )
    return done.returncode, done.stdout + done.stderr


def shell_scripts() -> list[str]:
    """Every file that says in its first line that it is a shell script, whatever its name (a hook ends in .chroot)."""
    found = []
    folders = [path for path in REPO.iterdir() if path.is_dir() and path.name not in SKIPPED_DIRECTORIES]
    for folder in folders:
        for path in folder.rglob("*"):
            if path.is_file():
                with path.open("rb") as file:
                    if re.match(rb"#!.*\b(ba)?sh\b", file.readline(200)):
                        found.append(path.relative_to(REPO).as_posix())
    return sorted(found)


@needs("shellcheck")
def test_shellcheck_warns_about_no_script() -> None:
    scripts = shell_scripts()
    assert len(scripts) > 10, f"the search found only {scripts}"
    code, output = output_of("shellcheck", "--severity=warning", "--format=gcc", *scripts)
    assert code == 0, output


@needs("systemd-analyze")
def test_systemd_understands_every_line_of_every_unit(tmp_path: Path) -> None:
    for folder in sorted((REPO / "os").glob("*/rootfs/etc/systemd/system")):
        # Contents only: the build sets the modes, and a checkout on Windows calls every file executable.
        shutil.copytree(folder, tmp_path, dirs_exist_ok=True, copy_function=shutil.copyfile)
    units = sorted(path.name for path in tmp_path.iterdir() if path.suffix in UNIT_KINDS)
    assert len(units) > 5, f"the search found only {units}"
    # The colon at the end adds the system's own units, which ours refer to.
    _code, output = output_of("systemd-analyze", "verify", "--man=no", *units, SYSTEMD_UNIT_PATH=f"{tmp_path}:")
    # The image's programs and accounts do not exist on the machine that runs the tests; they are checked elsewhere.
    absent = re.compile(r"is not executable: No such file or directory|Failed to resolve (user|group)")
    assert [line for line in output.splitlines() if line and not absent.search(line)] == []


@needs("nft")
@pytest.mark.root
@pytest.mark.skipif(not hasattr(os, "geteuid") or os.geteuid() != 0, reason="nft talks to the kernel even to check")
def test_nft_accepts_the_ruleset(tmp_path: Path) -> None:
    """``--check`` changes nothing. nft looks accounts up, so the image's own are replaced by one that exists here."""
    ruleset = tmp_path / "nftables.conf"
    ruleset.write_text(
        re.sub(r'skuid "[^"]+"', 'skuid "nobody"', RULESET.read_text(encoding="utf-8")), encoding="utf-8"
    )
    code, output = output_of("nft", "--check", "--file", str(ruleset))
    if "Operation not permitted" in output:
        pytest.skip("this container may not use the kernel's firewall (it needs CAP_NET_ADMIN)")
    assert code == 0, output
