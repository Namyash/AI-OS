"""Runs INSIDE the container that run.sh starts, as root: the service that fetches models, and the gate in the firewall
that is open only while it runs. Who can get out before, during and after a download, and after whatever can end one?

What is real: the service, its unit, accounts and folders, the firewall's rules, and the message bus policy of the
image; Debian's systemd, nftables, resolver and message bus. What is not: the internet (made_up_internet.py), the kernel
(the computer's own), the boot, and the backend and the window, in whose cages a small program sits instead (EYES).

Exits 0 only when every check passed; every check prints one PASS or FAIL line. Where a lock is tested, the same is also
tried without it: an attempt that never works would prove nothing.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import socket
import sys
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from model_runtime.tests.integration.in_container import (
    IMAGE,
    MODELS,
    SELFCHECK_SCRIPT,
    SELFCHECK_UNIT,
    UNITS,
    attack,
    check,
    eventually,
    go_through,
    install_unit,
    log,
    run,
    show,
    without,
)
from model_runtime.tests.integration.made_up_internet import (
    HUB_ADDRESS,
    HUB_ADDRESS_6,
    MACHINE,
    ROUTER,
    ROUTER_6,
    STRANGER,
    Internet,
)
from model_runtime.tests.made_up_hub import ADDRESS, CONTENT, FILES
from model_runtime.tests.toy_model import toy_model

SERVICE, CONNECTION = "pai-download", "/run/pai-download.sock"
WAITING, NOTE = Path("/var/lib/pai-downloads"), Path("/var/lib/pai-download-state")
RESOLVER = Path("/run/systemd/resolve")
TABLE, GATE = "inet pai_filter", "download_gate"
TOY = toy_model()
BACKEND_PORT = 8765
ACCOUNTS = (
    "pai-download", "systemd-resolve", "pai", "pai-ui", "pai-llm", "pai-models", "pai-selfcheck", "nobody", "root",
)  # fmt: skip

internet: Internet
go_on = threading.Event()

# ---------------------------------------------------------------------------------------------- programs of others
CLIENT = """import socket, sys
connection = socket.socket(socket.AF_UNIX)
connection.settimeout(60)
connection.connect(sys.argv[1])
connection.sendall(sys.argv[2].encode() + b"\\n")
print(connection.makefile().readline())"""

# Tries to reach every place it is given, all at once, and says which it reached.
PROBE = """import json, socket, struct, sys, threading
places, who, reached = json.loads(sys.argv[1]), sys.argv[2], {}
def question(name):
    labels = b"".join(bytes([len(part)]) + part.encode() for part in name.split("."))
    return struct.pack("!HHHHHH", 7, 0x0100, 1, 0, 0, 0) + labels + b"\\0" + struct.pack("!HH", 1, 1)
def go(number, place, kind, address, port):
    try:
        if kind == "tcp":
            socket.create_connection((address, port), 1.5).close()
        else:
            with socket.socket(socket.AF_INET6 if ":" in address else socket.AF_INET, socket.SOCK_DGRAM) as asking:
                asking.settimeout(1.5)
                asking.sendto(question(f"{who}-{number}.leak.example"), (address, port))
                asking.recv(512)
        reached[place] = True
    except OSError:
        reached[place] = False
threads = [threading.Thread(target=go, args=(n, name, *to)) for n, (name, to) in enumerate(places.items())]
for thread in threads: thread.start()
for thread in threads: thread.join()
print(json.dumps(reached))"""

# Sits in the cage of another service, looks around again and again, and writes into the log what it sees. With the code
# of the backend it also does what the backend does: it reads the note, and hands a finished download to the store.
EYES = """import json, os, pathlib, socket, sys, time
sys.path.insert(0, "/opt/pai")
who = sys.argv[1]
def resolver():
    with socket.socket(socket.AF_UNIX) as asking:
        asking.settimeout(3)
        asking.connect("/run/systemd/resolve/io.systemd.Resolve")
        what = {"name": f"{who}-in-its-cage.leak.example"}
        asking.sendall(json.dumps({"method": "io.systemd.Resolve.ResolveHostname", "parameters": what}).encode())
        asking.sendall(b"\\0")
        return "it answers" if asking.recv(4096) else "it hangs up"
def note():
    from model_runtime.downloads.state import seen_from_outside
    state = seen_from_outside(pathlib.Path("/var/lib/pai-download-state"))
    return f"{state.phase} {state.reason} {state.received_bytes}"
def hand_over():
    handing.hand_over()
    return handing.state().phase
looks = {"resolver": resolver}
if who == "backend":
    from backend.core.helper import SocketHelper
    from backend.llm.downloads import Downloads
    folders = pathlib.Path("/var/lib/pai-download-state"), pathlib.Path("/var/lib/pai-models")
    handing = Downloads(*folders, SocketHelper(pathlib.Path("/run/pai-models.sock")))
    looks |= {"note": note, "handed": hand_over, "waiting": lambda: os.listdir("/var/lib/pai-downloads")}
    looks |= {"writes": lambda: pathlib.Path("/var/lib/pai-download-state/x").write_text("x")}
while True:
    for what, look in looks.items():
        try:
            seen = look()
        except OSError as error:
            seen = type(error).__name__
        print(f"EYES|{what}|{seen}|", flush=True)
    print("EYES|round|over|", flush=True)
    time.sleep(0.2)"""


# ---------------------------------------------------------------------------------------------- small things
def ask(op: str, *, account: str = "pai", **fields: object) -> dict[str, Any]:
    """What the service answers; empty when there was no answer."""
    said = run("python3", "-I", "-c", CLIENT, CONNECTION, json.dumps({"op": op, **fields}), account=account)
    try:
        return json.loads(said)
    except ValueError:
        return {}


def gate() -> list[int]:
    """The ports that are in the gate now."""
    found = json.loads(run("nft", "-j", "list", "set", *TABLE.split(), GATE))["nftables"]
    (elements,) = [item["set"].get("elem", []) for item in found if "set" in item]
    return sorted(entry["elem"]["val"] if isinstance(entry, dict) else entry for entry in elements)


def note() -> dict[str, Any]:
    try:
        return json.loads((NOTE / "state.json").read_bytes())
    except FileNotFoundError:
        return {"phase": "idle"}


def is_over() -> bool:
    return show("ActiveState", SERVICE) in {"inactive", "failed"}


def fresh(change: Callable[[str], str] = lambda text: text) -> None:
    """The shipped service, or a changed copy of it, which has not been started yet."""
    run("systemctl", "stop", SERVICE)
    install_unit(f"{SERVICE}.service", change)
    run("systemctl", "reset-failed")
    run("systemctl", "restart", f"{SERVICE}.socket")


def wanted(content: bytes = TOY, file: str = "toy.gguf", **said: Any) -> dict[str, Any]:
    """Publish a file, and what the service has to be told to fetch it."""
    internet.hub.repositories.clear()
    published = internet.hub.publish("publisher/Toy-GGUF", file, content, **said)
    return {name: getattr(published, name) for name in ("repository", "revision", "file", "size_bytes", "sha256")}


def begin_one_that_hangs(at: int = len(TOY) // 2) -> dict[str, Any]:
    """A download that stops in the middle until somebody says go on."""
    go_on.clear()
    internet.hub.always[CONTENT] = internet.hub.wait_after(at, go_on)
    file = wanted()
    begun = ask("start", **file)
    check("a download has begun", begun.get("ok") is True, begun.get("error", ""))
    # The note is only written once a second, so what is on the disk says it sooner (but for the last few kilobytes).
    eventually(lambda: any(part.stat().st_size >= at - 16 * 1024 for part in WAITING.iterdir()), 10)
    return file


def leave() -> None:
    """The download that hangs is given up, and nothing of it stays."""
    go_on.set()
    internet.hub.always.clear()
    fresh()
    shutil.rmtree(WAITING, ignore_errors=True)
    run("systemd-tmpfiles", "--create", "/usr/lib/tmpfiles.d/pai-download.conf")
    (NOTE / "state.json").unlink(missing_ok=True)


# ---------------------------------------------------------------------------------------------- who gets where
WEB = {
    "the hub": ("tcp", HUB_ADDRESS, 443),
    "the hub over IPv6": ("tcp", HUB_ADDRESS_6, 443),
}
NAME_SERVERS = {
    "the name server at home": ("udp", ROUTER, 53),
    "the name server at home over IPv6": ("udp", ROUTER_6, 53),
    "the name server at home over TCP": ("tcp", ROUTER, 53),
    "a name server on the internet": ("udp", STRANGER, 53),
}
NOWHERE = {
    "the hub without encryption": ("tcp", HUB_ADDRESS, 80),
    "another port of the hub": ("tcp", HUB_ADDRESS, 8443),
    "encrypted names": ("tcp", STRANGER, 853),
    "the login of a stranger": ("tcp", STRANGER, 22),
    "the page of the router": ("tcp", ROUTER, 443),
    "the page of the router over IPv6": ("tcp", ROUTER_6, 443),
}
THE_RESOLVER = {"the resolver": ("udp", "127.0.0.53", 53), "the resolver over TCP": ("tcp", "127.0.0.53", 53)}
ITS_SECOND = {"the second address of the resolver": ("udp", "127.0.0.54", 53)}
HERE = {
    "the backend": ("tcp", "127.0.0.1", BACKEND_PORT),
    "this machine by its own address": ("tcp", MACHINE, BACKEND_PORT),
}
EVERYWHERE = {**WEB, **NAME_SERVERS, **NOWHERE, **THE_RESOLVER, **ITS_SECOND, **HERE}


def reached(account: str, places: dict[str, tuple[str, str, int]] = EVERYWHERE) -> set[str]:
    """Which places a program of this account gets to. The account alone, outside of the cage of its service."""
    said = run("python3", "-I", "-c", PROBE, json.dumps(places), account, account=account)
    return {place for place, got_there in json.loads(said).items() if got_there}


def everybody(places: dict[str, tuple[str, str, int]] = EVERYWHERE) -> dict[str, set[str]]:
    with ThreadPoolExecutor(len(ACCOUNTS)) as pool:
        return dict(zip(ACCOUNTS, pool.map(lambda account: reached(account, places), ACCOUNTS), strict=True))


def differences(found: dict[str, set[str]], expected: dict[str, set[str]]) -> str:
    """In words, for the line of a check that failed."""
    wrong = []
    for account, places in found.items():
        wrong += [f"{account} gets to {place}" for place in sorted(places - expected[account])]
        wrong += [f"{account} does not get to {place}" for place in sorted(expected[account] - places)]
    return "; ".join(wrong) or f"{len(found)} accounts, {len(EVERYWHERE)} places"


def check_that_it_is_shut(when: str, *, within: float = 0) -> None:
    """Empty, and it is really a wall: the two accounts that could go through do not get out any more."""
    check(f"{when} the gate is empty", eventually(lambda: gate() == [], within), gate())
    with ThreadPoolExecutor(2) as pool:
        got = set().union(*pool.map(lambda who: reached(who, {**WEB, **NAME_SERVERS}), ACCOUNTS[:2]))
    check(f"{when} nobody gets out any more", got == set(), sorted(got) or "")


# ---------------------------------------------------------------------------------------------- the checks
def install_the_download(resolver: str) -> None:
    """The service, the store beside it and everything of the image that belongs to them, put where the image has it.
    ``resolver``: what the machine's resolver is told here, where no network says it."""
    rootfs = IMAGE / "llm/rootfs"
    Path("/etc/resolv.conf").write_text("", encoding="ascii")  # so it is on the image
    for file, place in {
        IMAGE / "security/rootfs/etc/nftables.conf": "/etc/nftables.conf",
        IMAGE
        / "configuration/rootfs/etc/systemd/resolved.conf.d/10-pai.conf": "/etc/systemd/resolved.conf.d/10-pai.conf",
        rootfs / "etc/dbus-1/system.d/pai-resolver.conf": "/etc/dbus-1/system.d/pai-resolver.conf",
        rootfs / "usr/lib/pai/download-resolv.conf": "/usr/lib/pai/download-resolv.conf",
        rootfs / "usr/lib/tmpfiles.d/pai-download.conf": "/usr/lib/tmpfiles.d/pai-download.conf",
    }.items():
        Path(place).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(file, place)
    for package in ("model_runtime", "helper_service", "backend"):
        shutil.copytree(
            f"/repo/{package}", f"/opt/pai/{package}", ignore=shutil.ignore_patterns("tests", "__pycache__")
        )
    run("systemd-tmpfiles", "--create", "/usr/lib/tmpfiles.d/pai-download.conf")
    Path("/etc/systemd/resolved.conf.d/50-test.conf").write_text(f"[Resolve]\n{resolver}\n", encoding="ascii")
    run("systemctl", "reload", "dbus")
    run("systemctl", "restart", "systemd-resolved")
    for unit in (f"{SERVICE}.socket", f"{SERVICE}.service", f"{SERVICE}-shut.service"):
        install_unit(unit)
    for unit in ("pai-models.socket", "pai-models.service"):
        install_unit(unit)
    run("systemctl", "start", f"{SERVICE}.socket", "pai-models.socket")


def check_the_ground() -> None:
    """That the service has everything it has on the image, and that the probes find a way at all."""
    global internet
    Path("/tmp/authority").mkdir()  # noqa: S108 - nobody else is in this container
    internet = Internet(Path("/tmp/authority"))  # noqa: S108
    shutil.copyfile(internet.authority.file, "/usr/local/share/ca-certificates/made-up.crt")
    run("update-ca-certificates")
    install_the_download(f"DNS={ROUTER}\nFallbackDNS=\nCache=no")
    Path("/opt/pai/eyes.py").write_text(EYES, encoding="utf-8")
    threading.Thread(target=_be_the_backend, daemon=True).start()

    run("nft", "flush", "ruleset")
    everything = {account: set(EVERYWHERE) for account in ACCOUNTS}
    found = everybody()
    wrong = differences(found, everything)
    check("cross-check: without the firewall everybody gets everywhere", found == everything, wrong)
    run("systemctl", "restart", "nftables")
    check("the real rules are loaded", show("ActiveState", "nftables") == "active", show("Result", "nftables"))


def _be_the_backend() -> None:
    with socket.create_server(("::", BACKEND_PORT), family=socket.AF_INET6, dualstack_ipv6=True) as listener:
        while True:
            listener.accept()[0].close()


def expected_while_shut() -> dict[str, set[str]]:
    return {account: set() if account == "pai-download" else set(HERE) for account in ACCOUNTS}


def check_before() -> None:
    check("the service does not run before somebody asks", show("ActiveState", SERVICE) == "inactive")
    check("the gate is empty", gate() == [], gate())
    found = everybody()
    wrong = differences(found, expected_while_shut())
    check("nobody gets out of this machine, nor to its resolver", found == expected_while_shut(), wrong)
    internet.names.asked.clear()
    told = run("busctl", *_question_for_the_bus("root-before"))
    check("the resolver cannot send a name out", not internet.names.asked, told[-80:])
    for account in ("pai-ui", "pai-llm", "pai-models", "pai-selfcheck", "nobody"):
        check(f"{account} cannot ask the service, and that opens nothing", ask("cancel", account=account) == {})
    check("the gate is still empty", gate() == [] and is_over())


def check_a_question_and_the_end_by_itself() -> None:
    file = wanted(licence="mit")
    found = ask("search", words="toy")
    names = [entry["id"] for entry in found.get("result", {}).get("repositories", [])]
    check("the first request starts it, and the answer comes from the hub", names == ["publisher/Toy-GGUF"], found)
    check("while it runs the gate is open for two ports", gate() == [53, 443], gate())
    elements = run("nft", "list", "set", *TABLE.split(), GATE)
    check("and they would leave by themselves after a day", elements.count("timeout 1d1h") == 2)
    there = ask("files", repository=names[0] if names else "a/b").get("result", {})
    listed = [(entry["file"], entry["sha256"]) for entry in there.get("files", [])]
    check("it knows the files with their checksums", listed == [(file["file"], file["sha256"])], listed)
    account, pid = show("User", SERVICE), show("MainPID", SERVICE)
    status = dict(re.findall(r"^(\w+):\s+(.*)$", Path(f"/proc/{pid}/status").read_text("utf-8"), re.MULTILINE))
    rights = {name: status[name] for name in ("CapEff", "CapPrm", "CapBnd", "CapAmb", "NoNewPrivs", "Seccomp")}
    check(f"it runs as {account} without any special right", rights == {
        **dict.fromkeys(("CapEff", "CapPrm", "CapBnd", "CapAmb"), "0" * 16), "NoNewPrivs": "1", "Seccomp": "2",
    }, rights)  # fmt: skip
    groups = {run("getent", "group", group).split(":")[0] for group in status["Groups"].split()}
    check("and in no group but its own", groups == {"pai-download"}, sorted(groups))
    rating = re.search(r": (\d+\.\d) ", run("systemd-analyze", "security", "--no-pager", SERVICE).splitlines()[-1])
    check("systemd rates its cage better than 1.5", rating is not None and float(rating[1]) < 1.5, rating and rating[1])
    began = time.monotonic()
    ended = eventually(is_over, 30)
    check("it ends by itself when nobody asks any more", ended, f"after {time.monotonic() - began:.0f} s")
    check("and not because something went wrong", show("Result", SERVICE) == "success", show("Result", SERVICE))
    check_that_it_is_shut("then")


def check_who_asks_too_early() -> None:
    """The resolver tries again for a while when nobody answers. So whoever asks it before the gate opens must not have
    their name sent out as soon as it does."""
    internet.names.asked.clear()
    stop = threading.Event()

    def keep_asking(account: str) -> None:
        while not stop.is_set():
            reached(account, {**THE_RESOLVER, **ITS_SECOND})

    early = [threading.Thread(target=keep_asking, args=(account,)) for account in ("pai", "pai-ui", "nobody")]
    for thread in early:
        thread.start()
    time.sleep(3)
    begin_one_that_hangs()
    time.sleep(12)
    stop.set()
    for thread in early:
        thread.join()
    leaked = sorted({name for name in internet.names.asked if "leak" in name})
    check("a name that somebody asked for before the gate opened is not sent out afterwards", leaked == [], leaked)
    leave()


def _question_for_the_bus(name: str) -> list[str]:
    where = ["org.freedesktop.resolve1", "/org/freedesktop/resolve1", "org.freedesktop.resolve1.Manager"]
    return ["--system", "call", *where, "ResolveHostname", "isit", "0", f"{name}.leak.example", "2", "0"]


def check_during() -> None:
    """A download runs, and everybody tries to use the moment."""
    begin_one_that_hangs()
    check("the gate is open", gate() == [53, 443], gate())
    expected = {
        **{account: set(HERE) for account in ACCOUNTS},
        "pai-download": {*WEB, *THE_RESOLVER},
        "systemd-resolve": {*NAME_SERVERS, *HERE},
    }
    internet.names.asked.clear()
    found = everybody()
    check("only the two accounts get out, and only where they may", found == expected, differences(found, expected))
    for account in ("pai", "pai-ui", "pai-models", "pai-llm", "pai-selfcheck", "nobody"):
        said = run("busctl", *_question_for_the_bus(f"{account}-over-the-bus"), account=account)
        check(f"{account} may not ask the resolver over the message bus", "denied" in said.lower(), said[-90:])
    # The account of the resolver itself has asked the name servers directly, and that of the download through the
    # resolver: they may. Of nobody else a name may have come through, whichever way it was tried.
    may = ("pai-download", "systemd-resolve")
    leaked = [name for name in internet.names.asked if "leak" in name and not name.startswith(may)]
    check("not a single name of anybody else left the machine", leaked == [], leaked)
    run("busctl", *_question_for_the_bus("root-over-the-bus"))
    came = "root-over-the-bus.leak.example" in internet.names.asked
    check("cross-check: a name that the resolver is asked for does leave it", came)
    leave()


def _in_its_cage(unit: str, folder: str, who: str, change: Callable[[str], str]) -> None:
    """The service of another part of the system, with EYES in its place. Its cage is the real one."""
    text = (IMAGE / folder / "rootfs/etc/systemd/system" / unit).read_text(encoding="utf-8")
    login = ("PAMName=", "TTY", "Standard", "Utmp", "Condition", "Conflicts=", "PartOf=", "Wants=", "Restart")
    text = without(text, "ExecStart=", "Type=", *login)
    program = f"[Service]\nExecStart=/usr/bin/python3 -s -B /opt/pai/eyes.py {who}\n"
    (UNITS / unit).write_text(change(text.replace("[Service]\n", program)), encoding="utf-8")
    run("systemctl", "daemon-reload")


def _seen(unit: str, what: str) -> str:
    """What the eyes in this service see now: the first full round after this moment."""
    began = log(unit).count("EYES|round|")
    eventually(lambda: log(unit).count("EYES|round|") >= began + 2, 20)
    looks = re.findall(rf"EYES\|{what}\|(.*)\|", log(unit))
    return looks[-1] if looks else "nothing"


def check_the_resolvers_own_connection() -> None:
    """The third way to the resolver: a connection with a path, open to everybody. The services that share the machine's
    network do not see it, also when they started right after the resolver, and when that was started again."""
    begin_one_that_hangs()
    internet.names.asked.clear()
    others = (("pai-backend.service", "systemd", "backend"), ("pai-kiosk.service", "kiosk", "window"))
    for unit, folder, who in others:
        _in_its_cage(unit, folder, who, lambda text: without(text, "InaccessiblePaths="))
        run("systemctl", "restart", unit)
        check(f"cross-check: without the lock the {who} can ask it", _seen(unit, "resolver") == "it answers")
        _in_its_cage(unit, folder, who, lambda text: text)
        run("systemctl", "restart", unit)
        check(f"with it the {who} cannot", _seen(unit, "resolver") == "PermissionError", _seen(unit, "resolver"))
    came = {name for name in internet.names.asked if "in-its-cage" in name}
    check("cross-check: those names left the machine", len(came) == 2, sorted(came))

    units = [unit for unit, _, _ in others]
    run("systemctl", "stop", *units, "systemd-resolved")
    shutil.rmtree(RESOLVER, ignore_errors=True)
    # All in one order, as at a boot: named one by one, the first would start before systemd has heard of the resolver.
    together = " ".join((*units, "systemd-resolved.service"))
    (UNITS / "together.target").write_text(f"[Unit]\nWants={together}\n", encoding="utf-8")
    run("systemctl", "daemon-reload")
    run("systemctl", "start", "together.target")
    internet.names.asked.clear()
    seen = {unit: _seen(unit, "resolver") for unit in units}
    check("nor when all start together", set(seen.values()) == {"PermissionError"}, seen)
    before = [show("MainPID", unit) for unit in units]
    for again in ("restart", "stop", "start"):
        run("systemctl", again, "systemd-resolved")
    check(
        "the resolver was started again and answers",
        eventually(lambda: "127" in run("resolvectl", "query", "localhost")),
    )
    seen = {unit: _seen(unit, "resolver") for unit in units}
    check("nor after the resolver was started again", set(seen.values()) == {"PermissionError"}, seen)
    check("and they are still the same processes", [show("MainPID", unit) for unit in units] == before)

    run("systemctl", "stop", *units, "systemd-resolved")
    shutil.rmtree(RESOLVER, ignore_errors=True)
    run("systemd-tmpfiles", "--create", "/usr/lib/tmpfiles.d/pai-download.conf")  # as at every boot, before all of them
    run("systemctl", "start", "--job-mode=ignore-dependencies", *units)
    eventually(lambda: all(show("MainPID", unit) != "0" for unit in units))
    run("systemctl", "start", "systemd-resolved")
    seen = {unit: _seen(unit, "resolver") for unit in units}
    check("nor when the resolver starts long after them", set(seen.values()) == {"PermissionError"}, seen)
    came = [name for name in internet.names.asked if "in-its-cage" in name]
    check("and none of their names left the machine", came == [], came)
    run("systemctl", "stop", *units)
    leave()


# Says in the log of the service whether the gate was open at this moment.
SPY = '+/bin/sh -c "echo SPY: $$(nft list set inet pai_filter download_gate | grep -c 443)"'


def with_line(line: str, *instead_of: str) -> Callable[[str], str]:
    """The unit with one more line behind the one that opens the gate, and without some others."""

    def change(text: str) -> str:
        text = without(text, *instead_of) if instead_of else text
        opening = next(row for row in text.splitlines() if row.startswith("ExecStartPre=+/usr/sbin/nft"))
        return text.replace(opening, f"{opening}\nExecStartPre={SPY}\n{line}")

    return change


STUBBORN = "ExecStart=/usr/bin/python3 -c 'import signal, time; signal.signal(15, signal.SIG_IGN); time.sleep(999)'"


def check_every_end() -> None:
    """Whatever ends the service: the gate is shut behind it."""
    ends: dict[str, Callable[[], object]] = {
        "after a stop": lambda: run("systemctl", "stop", SERVICE),
        "after it was killed": lambda: os.kill(int(show("MainPID", SERVICE)), 9),
        "after a crash": lambda: os.kill(int(show("MainPID", SERVICE)), 11),
        "after all of it was killed": lambda: run("systemctl", "kill", "-s", "KILL", SERVICE),
    }
    for when, end in ends.items():
        begin_one_that_hangs()
        check("the gate is open", gate() == [53, 443], gate())
        end()
        check(f"{when} the service is over", eventually(is_over, 30), show("Result", SERVICE))
        check_that_it_is_shut(when, within=3 if when.startswith("after all") else 0)
        leave()

    # When the command that shuts the gate does not do it: in these copies of the service it is one that does nothing.
    lazy = "ExecStopPost=/usr/bin/false\n"
    fresh(lambda text: without(text, "ExecStopPost=", "OnFailure=").replace("[Service]\n", f"[Service]\n{lazy}"))
    begin_one_that_hangs()
    run("systemctl", "stop", SERVICE)
    check("cross-check: when nobody shuts the gate it stays open", is_over() and gate() == [53, 443], gate())
    fresh(lambda text: without(text, "ExecStopPost=").replace("[Service]\n", f"[Service]\n{lazy}"))
    begin_one_that_hangs()
    run("systemctl", "stop", SERVICE)
    check_that_it_is_shut("when the service's own command fails to shut it", within=3)
    leave()

    fresh(lambda text: without(text, "RuntimeMaxSec=").replace("[Service]\n", "[Service]\nRuntimeMaxSec=6s\n"))
    begin_one_that_hangs()
    check("the gate is open", gate() == [53, 443], gate())
    over = eventually(is_over, 30)
    check("a download that takes longer than it may is ended", over, show("Result", SERVICE))
    check("the note says that it can go on", (note()["phase"], note()["reason"]) == ("failed", "no-connection"), note())
    check_that_it_is_shut("after its time was up")
    leave()

    fresh(lambda text: with_line(STUBBORN, "ExecStart=")(text).replace("TimeoutStopSec=20", "TimeoutStopSec=2"))
    run("systemctl", "start", SERVICE)
    check("one that does not listen has the gate open", gate() == [53, 443], gate())
    run("systemctl", "stop", SERVICE)
    check("and is killed", is_over(), show("Result", SERVICE))
    check_that_it_is_shut("after a stop that it did not listen to")


def check_every_start_that_fails() -> None:
    mistake = "ExecStart=/usr/bin/python3 -c 'raise SystemExit(3)'"
    starts = {
        "the program is not there": with_line("ExecStart=/usr/bin/nothing-there", "ExecStart="),
        "a later step fails": with_line("ExecStartPre=/usr/bin/false"),
        "the program ends at once": with_line(mistake, "ExecStart="),
        "it takes too long": lambda text: with_line("ExecStartPre=/usr/bin/sleep 60")(text).replace(
            "TimeoutStartSec=30", "TimeoutStartSec=2"
        ),
        "there is not enough memory": lambda text: with_line("MemorySwapMax=0")(text).replace(
            "MemoryMax=512M", "MemoryMax=6M"
        ),
    }
    for why, change in starts.items():
        began = len(log(SERVICE))
        fresh(change)
        run("systemctl", "start", SERVICE)
        eventually(is_over, 30)
        was_open = eventually(lambda began=began: "SPY: 1" in log(SERVICE)[began:], 5)
        check(f"when {why} the gate had been opened", was_open and is_over(), show("Result", SERVICE))
        check_that_it_is_shut(f"when {why}")
    began = len(log(SERVICE))
    fresh(starts["the program ends at once"])
    check("a request to a service that cannot start gets no answer", ask("cancel") == {})
    eventually(lambda: is_over() and show("ActiveState", f"{SERVICE}.socket") == "failed", 30)
    tries = log(SERVICE)[began:].count("SPY: 1")
    check("systemd gives up after some attempts", 1 <= tries <= 10, f"{tries} attempts")
    check_that_it_is_shut("after the last attempt")
    fresh()


def check_the_other_locks_of_the_gate() -> None:
    run("nft", f"add element {TABLE} {GATE} {{ 443 timeout 3s }}")
    check("a port that nobody takes out is there ...", gate() == [443] and WEB.keys() <= reached("pai-download", WEB))
    check("... until the kernel takes it out by itself", eventually(lambda: gate() == [], 10))
    check_that_it_is_shut("after that")

    begin_one_that_hangs()
    run("systemctl", "reload", "nftables")
    check_that_it_is_shut("after the firewall was loaded again in the middle of a download")
    leave()

    run("systemctl", "stop", "nftables")
    check("without the firewall there is no gate, and the service does not start", ask("search", words="toy") == {})
    eventually(is_over, 20)
    check("it is over", is_over(), show("Result", SERVICE))
    run("systemctl", "start", "nftables")
    fresh()
    wanted()
    check("with the firewall it does again", ask("search", words="toy").get("ok") is True)
    eventually(is_over, 30)


def check_the_way_of_a_model() -> None:
    """Interrupted twice, once by a connection that breaks and once by a kill, and then into the store by itself."""
    _in_its_cage("pai-backend.service", "systemd", "backend", lambda text: text)
    run("systemctl", "restart", "pai-backend")
    third = len(TOY) // 3
    internet.hub.next[CONTENT] = [internet.hub.break_after(third)]
    file = begin_one_that_hangs(third)  # the second request hangs after another third
    # The note is written once a second, so while nothing comes it can be a little behind what is really here.
    eventually(lambda: note()["received_bytes"] > third, 20)
    check("a connection that broke went on where it stopped", third < note()["received_bytes"] <= 2 * third, note())
    begins = [request.headers["Range"] for request in internet.hub.asked_for(CONTENT)][-2:]
    check("and asked for the rest only", begins == [None, f"bytes={third}-"], begins)
    seen = _seen("pai-backend", "note")
    check("the backend reads how far it is", seen == f"downloading None {note()['received_bytes']}", seen)
    for what, expected in (("waiting", "PermissionError"), ("writes", "OSError")):
        seen = _seen("pai-backend", what)
        check(
            f"but cannot look into the waiting folder or write a note ({what})",
            seen in {expected, "PermissionError"},
            seen,
        )

    os.kill(int(show("MainPID", SERVICE)), 9)
    eventually(is_over, 20)
    check("a killed service cannot write down that it ended", note()["phase"] == "downloading", note()["phase"])
    seen = _seen("pai-backend", "note")
    check("the backend sees it all the same", seen.startswith("failed no-connection"), seen)
    (part,) = WAITING.iterdir()
    facts = f"{part.owner()} {part.group()} {part.stat().st_mode & 0o777:o} {part.stat().st_size}"
    check(
        "what came in is still there, and nobody else can read it",
        facts == f"pai-download pai-models 600 {2 * third}",
        facts,
    )

    go_on.set()
    internet.hub.always.clear()
    begun = ask("start", **file)
    check("started again it goes on", begun.get("ok") is True, begun)
    in_the_store = eventually(lambda: (MODELS / "toy.gguf").is_file(), 60)
    check("and without anybody doing anything more the model is in the store", in_the_store, log("pai-models")[-200:])
    check("as it was published", in_the_store and (MODELS / "toy.gguf").read_bytes() == TOY)
    begins = internet.hub.asked_for(CONTENT)[-1].headers["Range"]
    check("only the last third was fetched again", begins == f"bytes={2 * third}-", begins)
    check("the waiting folder is empty again", eventually(lambda: not list(WAITING.iterdir()), 20))
    check("the page is told that it came", _seen("pai-backend", "handed") == "received")
    check("the service has ended", eventually(is_over, 30), show("Result", SERVICE))
    check_that_it_is_shut("after a good end")

    (NOTE / "state.json").unlink()  # as if the service had been taken over
    os.mkfifo(NOTE / "state.json")
    seen = _seen("pai-backend", "note")
    check("a pipe in the place of the note does not hold the backend up", seen == "idle None 0", seen)
    run("systemctl", "stop", "pai-backend")
    leave()


def check_what_is_refused() -> None:
    asked = len(internet.hub.asked_for(CONTENT))
    said = ask("start", **wanted(file="mtp-toy.gguf")).get("error") or {}
    ok = said.get("reason") == "other-kind" and len(internet.hub.asked_for(CONTENT)) == asked
    check("a file that only makes a larger model faster is not even begun", ok, said)

    file = wanted(sha256="ab" * 32)
    ask("start", **file)
    eventually(lambda: note()["phase"] == "failed", 30)
    check(
        "a wrong checksum is refused, and nothing stays",
        (note()["reason"], list(WAITING.iterdir())) == ("checksum", []),
        note(),
    )

    file = wanted()
    internet.names.known["example.org"] = [STRANGER]
    internet.names.asked.clear()
    internet.hub.next[ADDRESS] = [lambda request: request.send_on("https://example.org/toy.gguf")]
    ask("start", **file)
    eventually(lambda: note()["phase"] == "failed", 30)
    check("being sent to a stranger is refused", note()["reason"] == "refused-by-hub", note())
    check("and the stranger's name is not even looked up", "example.org" not in internet.names.asked)

    honest = internet.names.known[FILES]
    for inside in (ROUTER, "127.0.0.1", ROUTER_6):
        internet.names.known[FILES] = [inside]
        asked = len(internet.hub.asked_for(CONTENT))
        ask("start", **file)
        eventually(lambda: note()["phase"] == "failed", 30)
        ok = note()["reason"] == "no-connection" and len(internet.hub.asked_for(CONTENT)) == asked
        check(f"a name that leads into the house ({inside}) is not followed", ok, note()["message"])
    internet.names.known[FILES] = honest
    leave()


def check_the_self_check() -> None:
    """The check of the firewall that the image runs, in the real sandbox of its unit."""
    script = Path("/usr/lib/pai", SELFCHECK_SCRIPT.name)
    shutil.copyfile(SELFCHECK_SCRIPT, script)
    script.chmod(0o755)
    skipped = ("SuccessAction=", "FailureAction=", "ConditionKernelCommandLine=", "After=", "StandardOutput=")
    waits = "Environment=PAI_SELFCHECK_READY_TIMEOUT=0 PAI_SELFCHECK_KIOSK_TIMEOUT=0 PAI_SELFCHECK_LLM_TIMEOUT=0"
    text = without(SELFCHECK_UNIT.read_text(encoding="utf-8"), *skipped)
    (UNITS / "pai-selfcheck.service").write_text(text.replace("[Service]\n", f"[Service]\n{waits}\n"), encoding="utf-8")
    run("systemctl", "daemon-reload")

    def result() -> tuple[str, str]:
        began = len(log("pai-selfcheck"))
        run("systemctl", "start", "pai-selfcheck")
        found = re.search(r"PAI-SELFCHECK\|nft-default-drop\|(\w+)\|(.*)", log("pai-selfcheck")[began:])
        return (found[1], found[2]) if found else ("nothing", log("pai-selfcheck")[began:][-300:])

    outcome, detail = result()
    check("the self-check passes while the gate is shut", outcome == "PASS" and "is shut" in detail, detail)
    begin_one_that_hangs()
    outcome, detail = result()
    check("and while a download runs", outcome == "PASS" and "open for the one that is running" in detail, detail)
    leave()
    run("nft", f"add element {TABLE} {GATE} {{ 443 }}")
    outcome, detail = result()
    check(
        "and fails when the gate stands open without one", outcome == "FAIL" and "stands open (443)" in detail, detail
    )
    run("nft", f"flush set {TABLE} {GATE}")


def check_the_second_line() -> None:
    """The service's own unit holds the same line as the firewall. So here the firewall is gone."""

    def as_the_service(text: str) -> str:
        probe = f"ExecStart=/usr/bin/python3 -I /opt/pai/probe.py '{json.dumps(EVERYWHERE)}' pai-download"
        return without(text, "ExecStart=", "ExecStartPre=", "ExecStopPost=").replace(
            "[Service]\n", f"[Service]\n{probe}\n"
        )

    Path("/opt/pai/probe.py").write_text(PROBE, encoding="utf-8")
    run("nft", "flush", "ruleset")
    fresh(as_the_service)
    run("systemctl", "start", SERVICE)
    eventually(is_over, 30)
    said = [json.loads(line) for line in log(SERVICE).splitlines() if line.startswith("{")]
    got = {place for place, there in said[-1].items() if there} if said else set()
    in_the_house = {place for place, (_, address, _) in EVERYWHERE.items() if address in
                    {ROUTER, ROUTER_6, MACHINE, "127.0.0.1", "127.0.0.54"}}  # fmt: skip
    expected = set(EVERYWHERE) - in_the_house
    check("without the firewall the unit alone keeps it out of the house", got == expected, sorted(got ^ expected))
    run("systemctl", "start", "nftables")
    run("systemctl", "restart", "nftables")
    fresh()


def check_an_intruder() -> None:
    def unlock() -> None:
        run("nft", "flush", "ruleset")
        MODELS.chmod(0o777)
        for model in MODELS.glob("*.gguf"):
            model.chmod(0o666)
        engines = Path("/run/pai-llm")  # the engine makes it, but it does not run here
        engines.mkdir(exist_ok=True)
        engines.chmod(0o777)
        Path("/var/lib/pai").chmod(0o755)  # the backend's, made when a stand-in was in its cage

    run("systemctl", "stop", f"{SERVICE}.socket", "pai-models.socket", "pai-models")
    # As with the store, and for the same reason: it is written in Python, which is itself a program that runs anything.
    its_work = ["read /opt/pai/secret", "write /tmp/left-behind", "write /var/tmp/left-behind"]
    programs = [
        "start a program of the system",
        "start a program that lies among the libraries",
        "start a program through the loader of the libraries",
        "start a program that it has put into its temporary folder",
    ]
    attack(SERVICE, unlock, may=[*its_work, *programs])


if __name__ == "__main__":
    steps = (
        check_the_ground,
        check_before,
        check_a_question_and_the_end_by_itself,
        check_during,
        check_who_asks_too_early,
        check_the_resolvers_own_connection,
        check_every_end,
        check_every_start_that_fails,
        check_the_other_locks_of_the_gate,
        check_the_way_of_a_model,
        check_what_is_refused,
        check_the_self_check,
        check_the_second_line,
        check_an_intruder,
    )
    chosen = [step for step in steps if step is check_the_ground or not sys.argv[1:] or step.__name__ in sys.argv[1:]]
    sys.exit(go_through(*chosen, service=SERVICE))
