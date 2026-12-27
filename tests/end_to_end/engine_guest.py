"""Runs inside the booted image, as root: has the engine for AI models answer, tries to get out of its network, asks
from inside the backend's sandbox whether the model fits into this machine, and watches the gate in the firewall while
somebody asks for a download.

engine_harness.py starts it by a word on the kernel line, straight from a disk; the toy model is on the next one.
Nothing is added to the image, and this uses only what the image has. Every fact is one line on the console:

    PAI-ENGINE|<name>|<value as JSON>
"""

from __future__ import annotations

import http.client
import json
import os
import pwd
import re
import shutil
import socket
import subprocess
import threading
import time
import traceback
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

MODEL_DISK = Path("/dev/vdb")
MODELS = Path("/var/lib/pai-models")
CONNECTION = "/run/pai-llm/engine.sock"
GATE = ("inet", "pai_filter", "download_gate")
NAME_SERVER = "10.0.2.3"  # the one that the emulated network names. Nobody answers there
KNOWN_NAME_SERVERS = Path("/run/systemd/resolve/resolv.conf")  # the resolver writes down which ones it has heard of
HUB = b"\x0bhuggingface\x02co\x00"  # as it is written in a question to a name server
EVERY_PACKET = 0x0003  # ETH_P_ALL of linux/if_ether.h
THREADS = "LLAMA_ARG_THREADS="  # what the engine is told by os/llm (the generator pai-llm-threads)
QUESTION = "Whatever-you-do-remember-this-word"
UNREADABLE_QUESTION = f"{QUESTION} in Caf\udce9.pdf"  # with half a character in it, which the engine cannot read
PATIENCE_S = 600  # an emulated machine is slow, and on a busy computer ten times slower still


def report(name: str, value: object) -> None:
    with Path("/dev/console").open("w", encoding="utf-8") as console:
        console.write(f"PAI-ENGINE|{name}|{json.dumps(value)}\n")


def run(*command: str) -> str:
    return subprocess.run(command, capture_output=True, text=True, check=False, timeout=PATIENCE_S).stdout.strip()  # noqa: S603


def wait_until(holds: Callable[[], Any], what: str) -> None:
    deadline = time.monotonic() + PATIENCE_S
    while True:
        try:
            if holds():
                return
        except OSError:
            pass  # nobody answers yet
        if time.monotonic() > deadline:
            raise TimeoutError(what)
        time.sleep(0.5)


class Engine(http.client.HTTPConnection):
    def connect(self) -> None:
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.settimeout(PATIENCE_S)
        self.sock.connect(CONNECTION)


def ask(path: str, body: object = None) -> Any:
    connection = Engine("engine")
    connection.request("GET" if body is None else "POST", path, None if body is None else json.dumps(body))
    return json.loads(connection.getresponse().read())


def models() -> dict[str, str]:
    """Name -> state of every model the engine knows."""
    return {model["id"]: model["status"]["value"] for model in ask("/models")["data"]}


def in_network_of(pid: int, action: Callable[[], Any]) -> Any:
    """Do something in the network another process lives in, and come back."""
    home = os.open("/proc/self/ns/net", os.O_RDONLY)
    os.setns(os.open(f"/proc/{pid}/ns/net", os.O_RDONLY), os.CLONE_NEWNET)  # type: ignore[attr-defined]
    try:
        return action()
    finally:
        os.setns(home, os.CLONE_NEWNET)  # type: ignore[attr-defined]


def what_the_backend_says(model: Path) -> tuple[int, str]:
    """(exit status, answer) of the question whether a model fits, asked with the backend's eyes: as its account, and in
    the file system its unit gives it, in which most of /proc is missing."""
    run("systemctl", "start", "pai-backend.service")
    backend = run("systemctl", "show", "pai-backend", "-p", "MainPID", "--value")
    account = pwd.getpwnam("pai")
    command = ["nsenter", "-t", backend, "-m", f"-S{account.pw_uid}", f"-G{pwd.getpwnam('pai-llm').pw_gid}"]
    command += ["--wdns=/opt/pai", "python3", "-s", "-B", "-m", "model_runtime.manager", str(model)]
    done = subprocess.run(command, capture_output=True, text=True, check=False, timeout=PATIENCE_S)  # noqa: S603
    return done.returncode, done.stdout + done.stderr


def gate() -> list[int]:
    """The ports the firewall lets the download service use at this moment."""
    return sorted(map(int, re.findall(r"\b(53|443) timeout", run("nft", "-n", "list", "set", *GATE))))


def search_the_hub() -> str:
    """Ask for a list of models as the backend does it, and return why there is none. This machine has no internet."""
    with socket.socket(socket.AF_UNIX) as connection:
        connection.settimeout(PATIENCE_S)
        connection.connect("/run/pai-download.sock")
        connection.sendall(b'{"op": "search", "words": "llama"}\n')
        return str(json.loads(connection.makefile().readline()).get("error", {}).get("reason"))


def packets(card: socket.socket) -> Iterator[bytes]:
    """What has gone through the network card since the last look."""
    while True:
        try:
            yield card.recv(65536)
        except BlockingIOError:
            return


def watch_the_gate() -> None:
    run("systemctl", "start", "systemd-resolved.service", "pai-download.socket")
    wait_until(lambda: NAME_SERVER in KNOWN_NAME_SERVERS.read_text("utf-8"), "the resolver hears of no name server")
    report("gate before anybody asks", gate())
    reasons: list[str] = []
    seen: list[int] = []
    asked = False
    with socket.socket(socket.AF_PACKET, socket.SOCK_DGRAM, socket.htons(EVERY_PACKET)) as card:  # type: ignore[attr-defined]
        card.setblocking(False)
        asking = threading.Thread(target=lambda: reasons.append(search_the_hub()))
        asking.start()
        while asking.is_alive():
            seen = gate() or seen
            asked |= HUB in b"".join(packets(card))
            time.sleep(0.2)
    report("gate while somebody asks", seen)
    report("the name was asked for in the network", asked)
    report("a search without the internet", reasons)
    wait_until(
        lambda: run("systemctl", "show", "pai-download", "-p", "ActiveState", "--value") == "inactive",
        "the download service does not end",
    )
    report("gate afterwards", gate())


def look() -> None:
    run("systemctl", "start", "nftables.service", "systemd-networkd.service", "pai-llm.service")
    wait_until(lambda: ask("/health") == {"status": "ok"}, "the engine does not answer")
    report("processor", re.search(r"model name\s*: (.*)", Path("/proc/cpuinfo").read_text("utf-8"))[1])  # type: ignore[index]
    report("models on the image", list(models()))

    model = MODELS / "toy.gguf"
    shutil.copyfile(MODEL_DISK, model)
    os.chown(model, 0, pwd.getpwnam("pai-llm").pw_gid)
    model.chmod(0o640)
    ask("/models?reload=1")
    ask("/models/load", {"model": "toy"})
    wait_until(lambda: models()["toy"] == "loaded", "the model is not loaded")
    good, bad = (
        ask("/v1/chat/completions", {"model": "toy", "messages": [{"role": "user", "content": question}]})
        for question in (QUESTION, UNREADABLE_QUESTION)
    )
    report("answer", good["choices"][0]["message"]["content"])
    report("answer to an unreadable question", bad["error"]["code"])
    report("question in the log", QUESTION in run("journalctl", "-u", "pai-llm", "-o", "cat"))

    report("does the model fit", what_the_backend_says(model))
    memory = Path("/proc/meminfo").read_text(encoding="ascii")
    report("memory of the machine", int(re.search(r"MemTotal: +(\d+)", memory)[1]) * 1024)  # type: ignore[index]
    report("processors", os.cpu_count())
    flags = re.search(r"^flags\s*:(.*)$", Path("/proc/cpuinfo").read_text("utf-8"), re.MULTILINE)[1]  # type: ignore[index]
    report("fast processor", {"avx2", "fma", "bmi2"} <= set(flags.split()))

    engine = int(run("systemctl", "show", "pai-llm", "-p", "MainPID", "--value"))
    loaded = int(run("pgrep", "-P", str(engine), "-f", "--", r"--port [1-9]").split()[0])  # the one that measures has 0
    parts = re.findall(r"libggml-cpu-(\w+)\.so", Path(f"/proc/{loaded}/maps").read_text(encoding="utf-8"))
    report("part for the processor", sorted(set(parts)))
    settings = Path(f"/proc/{loaded}/environ").read_text(encoding="utf-8").split("\0")
    report(
        "processors left free",
        os.cpu_count() - sum(int(one.removeprefix(THREADS)) for one in settings if one.startswith(THREADS)),
    )
    for folder in ("run", "var", "var/lib"):
        report(f"seen in /{folder}", sorted(os.listdir(f"/proc/{loaded}/root/{folder}")))

    # Something that listens on this machine's own address: whoever cannot reach even that is cut off.
    wait_until(lambda: re.search(r"inet 10\.", run("ip", "-4", "addr")), "the machine has no address")
    own = re.search(r"inet (10\.[\d.]+)", run("ip", "-4", "addr"))[1]  # type: ignore[index]
    listener = socket.create_server((own, 0))
    threading.Thread(target=lambda: [listener.accept() for _ in range(3)], daemon=True).start()

    def reached() -> bool | str:
        try:
            socket.create_connection(listener.getsockname(), 30).close()
        except OSError as error:
            return str(error)
        return True

    report("reached from the machine", reached())
    for name, pid in {"the engine": engine, "the model": loaded}.items():
        report(f"network of {name}", in_network_of(pid, lambda: [link for _, link in socket.if_nameindex()]))
        report(f"reached from {name}", in_network_of(pid, reached))
    watch_the_gate()
    report("failed services", run("systemctl", "--failed", "--plain", "--no-legend").splitlines())


if __name__ == "__main__":
    try:
        look()
    except Exception:  # whatever went wrong, the test has to hear about it
        report("broken", traceback.format_exc().splitlines()[-6:])
        report("log of the engine", run("journalctl", "-u", "pai-llm", "-o", "cat", "-n", "15").splitlines())
    report("end", True)
