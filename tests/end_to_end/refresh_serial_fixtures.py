"""Makes the recorded console logs of the parser tests (fixtures/serial_*.log) again, from the last real boots.

Run it after a check was added to the self-check, and the image that has it passed its boot test and its install test:

    python -m tests.end_to_end.refresh_serial_fixtures

A recording is an excerpt: the head of the log, what stands before the first check, every line of the self-check, and
the beginning of the shutdown. The two recordings of a boot that went wrong are made from the good one: no real boot
fails on demand.
"""

from __future__ import annotations

import re
from pathlib import Path

from tests.end_to_end.boot_harness import SERIAL_LOG
from tests.end_to_end.install_harness import LOG_DIR
from tests.end_to_end.selfcheck_output import parse_selfcheck

FIXTURES = Path(__file__).parent / "fixtures"
INSTALLED_LOG = LOG_DIR / "pai-e2e-last-installed-boot-bios.log"
HEAD_LINES, NOISE_LINES, SHUTDOWN_LINES = 22, 24, 2
# The words of the script from a boot whose systemd-resolved answered on the LLMNR port.
LISTENING = "listening beyond loopback: tcp 0.0.0.0:5355, tcp6 [::]:5355, udp 0.0.0.0:5355, udp6 [::]:5355"


def excerpt(log: str) -> str:
    """The parts of a console log that a recording keeps."""
    lines = log.splitlines(keepends=True)
    checks = [number for number, line in enumerate(lines) if parse_selfcheck(line)]
    first, last = checks[0], checks[-1]
    kept = {*range(HEAD_LINES), *range(first - NOISE_LINES, first), *checks, *range(last, last + 1 + SHUTDOWN_LINES)}
    return "".join(lines[number] for number in sorted(kept))


def with_a_failure(good: str) -> str:
    """The recording as if one check had failed, with the summary that follows from it."""
    failed = re.sub(r"(\|no-external-listeners\|)PASS\|.*", rf"\1FAIL|{LISTENING}", good)
    return re.sub(r"\|RESULT\|PASS\|(\d+)/(\d+)", lambda n: f"|RESULT|FAIL|{int(n[1]) - 1}/{n[2]}", failed)


def cut_short(good: str) -> str:
    """The recording as if the console had been cut in the middle of the self-check."""
    lines = good.splitlines(keepends=True)
    return "".join(lines[: 1 + next(n for n, line in enumerate(lines) if "|backend-health|" in line)])


def main() -> None:
    live = excerpt(SERIAL_LOG.read_text(encoding="utf-8"))
    installed = excerpt(INSTALLED_LOG.read_text(encoding="utf-8"))
    for name, text in {
        "serial_all_pass.log": live,
        "serial_one_failure.log": with_a_failure(live),
        "serial_no_result.log": cut_short(live),
        "serial_installed_all_pass.log": installed,
    }.items():
        (FIXTURES / name).write_text(text, encoding="utf-8", newline="\n")
        print(f"{name}: {len(text.splitlines())} lines, {len(parse_selfcheck(text))} of the self-check")


if __name__ == "__main__":
    main()
