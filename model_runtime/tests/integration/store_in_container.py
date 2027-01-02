"""Runs INSIDE the container that run.sh starts, as root: models are brought in from a disc, by the real store in its
real service, and used by the real engine. Then foreign code takes the store's place.

What is real: both services, their units, accounts and folder as on the image, and Debian's systemd. What is not: the
disc drive, which is a file in its place (tests/end_to_end has a real one), the kernel (the computer's own), the boot.

Exits 0 only when every check passed; every check prints one PASS or FAIL line.
"""

from __future__ import annotations

import json
import re
import shutil
import sys
from pathlib import Path
from typing import Any

from model_runtime.manager.checksum_list import LIST
from model_runtime.store.folder import INCOMING, name_for
from model_runtime.tests.integration.in_container import (
    MODELS,
    attack,
    chat,
    check,
    eventually,
    go_through,
    install_unit,
    load,
    look_again,
    models,
    run,
    show,
    start_with,
    words_of,
)
from model_runtime.tests.toy_model import ANSWER, ONLY_GUESSES, toy_model
from scripts.vm.make_model_disc import write_disc
from tests.end_to_end.models_disc import write_models_disc

DRIVE, WORK = Path("/dev/sr0"), Path("/tmp/disc")  # noqa: S108 - nobody else is in this container
CONNECTION = "/run/pai-models.sock"
CLIENT = """import socket, sys
connection = socket.socket(socket.AF_UNIX)
connection.settimeout(60)
connection.connect(sys.argv[1])
connection.sendall(sys.argv[2].encode() + b"\\n")
print(connection.makefile().readline())"""
TOY = toy_model()


def store(op: str, *, account: str = "pai", **fields: object) -> dict[str, Any]:
    """What the store answers to this account; empty when there was no answer."""
    said = run("python3", "-I", "-c", CLIENT, CONNECTION, json.dumps({"op": op, **fields}), account=account)
    try:
        return json.loads(said)
    except ValueError:
        return {}


def insert(**files: bytes) -> None:
    """Put a disc with these files into the drive."""
    shutil.rmtree(WORK, ignore_errors=True)
    WORK.mkdir()
    paths = [WORK / f"{name.replace('__', '-')}.gguf" for name in files]
    for path, content in zip(paths, files.values(), strict=True):
        path.write_bytes(content)
    with DRIVE.open("wb") as disc:
        write_disc(disc, paths)
    close_the_drive()


def close_the_drive() -> None:
    """The drive belongs to whom udev gives it."""
    shutil.chown(DRIVE, "root", "cdrom")
    DRIVE.chmod(0o660)


def shown() -> dict[str, dict[str, Any]]:
    (disc,) = store("discs")["result"]["discs"]
    return {model["path"]: model for model in disc["models"]}


def bring_in(path: str) -> dict[str, Any]:
    """Bring a model in, wait for the end, and return it."""
    answer = store("import", drive=DRIVE.name, path=path, size_bytes=shown()[path]["size_bytes"])
    if not answer.get("ok"):
        return {"phase": "refused", **answer.get("error", {})}
    eventually(lambda: store("state")["result"]["phase"] != "copying", 60)
    return store("state")["result"]


# ---------------------------------------------------------------------------------------------- the checks
def check_the_start_and_who_may_ask() -> None:
    for package in ("model_runtime", "helper_service"):
        shutil.copytree(
            f"/repo/{package}", f"/opt/pai/{package}", ignore=shutil.ignore_patterns("tests", "__pycache__")
        )
    for unit in ("pai-models.socket", "pai-models.service"):
        install_unit(unit)
    run("systemctl", "start", "pai-models.socket")
    check("the store does not run before somebody asks", show("ActiveState", "pai-models") == "inactive")
    for account in ("pai-ui", "pai-llm", "pai-selfcheck", "nobody"):
        check(f"{account} cannot ask it", store("state", account=account) == {})
    insert(toy=TOY)
    check("the backend can, and the store starts with that", store("state").get("ok") is True)
    account, pid = show("User", "pai-models"), show("MainPID", "pai-models")
    status = dict(re.findall(r"^(\w+):\s+(.*)$", Path(f"/proc/{pid}/status").read_text("utf-8"), re.MULTILINE))
    rights = {name: status[name] for name in ("CapEff", "CapPrm", "CapBnd", "CapAmb", "NoNewPrivs", "Seccomp")}
    check(f"it runs as {account} without any special right", rights == {
        **dict.fromkeys(("CapEff", "CapPrm", "CapBnd", "CapAmb"), "0" * 16), "NoNewPrivs": "1", "Seccomp": "2",
    }, rights)  # fmt: skip
    groups = {run("getent", "group", group).split(":")[0] for group in status["Groups"].split()}
    check("and in no group but its own and that of the disc drives", groups == {"cdrom", "pai-models"}, sorted(groups))
    rating = re.search(r": (\d+\.\d) ", run("systemd-analyze", "security", "--no-pager", "pai-models").splitlines()[-1])
    check("systemd rates its cage better than 1.0", rating is not None and float(rating[1]) < 1.0, rating and rating[1])
    for _ in range(8):  # more often than systemd starts a service that fails, unless it is told to
        run("systemctl", "kill", "--signal=KILL", "pai-models")
        eventually(lambda: show("MainPID", "pai-models") == "0")
        back = store("state").get("ok") is True
    check("however often it is killed, it comes back with the next question", back)


def check_a_model_from_the_disc_to_its_first_answer() -> None:
    toy = shown()["toy.gguf"]
    check("the disc shows the model, and that it fits", (toy["reason"], toy["fit"]) == (None, "fits"), toy["message"])
    end = bring_in("toy.gguf")
    check(
        "it is brought in, and its checksum compared", (end["phase"], end["compared"]) == ("done", True), end["phase"]
    )
    file = MODELS / "toy.gguf"
    facts = f"{file.owner()} {file.group()} {file.stat().st_mode & 0o7777:o}"
    check("it belongs to the store, and the engine may only read it", facts == "pai-models pai-llm 640", facts)
    verdict = run("sh", "-c", f"cd {MODELS} && sha256sum --check --strict {LIST}")
    check(
        "its checksum lies beside it, for any program that knows such lists", verdict.strip() == "toy.gguf: OK", verdict
    )
    check("the engine starts with it", start_with())
    check("loads it", eventually(lambda: "toy" in models()) and load("toy") == "loaded")
    check("and answers with it", words_of(chat("toy")[1]) == ANSWER, ANSWER)


def check_what_the_engine_makes_of_the_folder() -> None:
    """It passes over files with some names, and does not start any more when there is a folder that it cannot read."""
    insert(mmproj__toy=TOY, mtp__toy=TOY)
    for path in shown():
        check(f"{path} is brought in", bring_in(path)["phase"] == "done")
    (MODELS / INCOMING).write_bytes(TOY[:5000])
    look_again()
    names = sorted(models())
    renamed = [name_for(f"{name}.gguf").removesuffix(".gguf") for name in ("mmproj-toy", "mtp-toy")]
    check("the engine shows every model, and not the half of one", names == sorted([*renamed, "toy"]), names)
    for name in renamed:
        check(f"{name} is deleted", store("delete", file=f"{name}.gguf").get("ok") is True)
    look_again()
    check("and gone for the engine as well", sorted(models()) == ["toy"], sorted(models()))
    run("systemctl", "stop", "pai-models")
    store("state")
    check("what was left half copied is removed at the next start", not (MODELS / INCOMING).exists())


def check_what_is_refused() -> None:
    insert(cut=TOY[:-100], toy=TOY, helper=toy_model(more=ONLY_GUESSES))
    reasons = {path: bring_in(path).get("reason") for path in shown()}
    write_models_disc(DRIVE)
    close_the_drive()
    reasons |= {path: bring_in(path).get("reason") for path in shown()}
    expected = {
        "cut.gguf": "cut-off",
        "toy.gguf": "already-there",
        "helper.gguf": "other-kind",
        "1-letter.gguf": "not-a-model",
        "2-huge.gguf": "no-room",
        "3-damaged.gguf": "checksum",
        "4-toy.gguf": None,
    }
    check(
        "wrong, cut, damaged, known and too large models are refused, a good one is not", reasons == expected, reasons
    )
    there = sorted(path.name for path in MODELS.iterdir())
    check("and nothing of them stays", there == ["4-toy.gguf", LIST, "toy.gguf"], there)


def check_an_intruder() -> None:
    def unlock() -> None:
        engines = Path("/run/pai-llm")  # the engine makes it, but it is stopped for this
        engines.mkdir(exist_ok=True)
        engines.chmod(0o777)

    run("systemctl", "stop", "pai-llm", "pai-models.socket")
    its_work = ["change a model", "add a model", "read /opt/pai/secret"]
    its_work += ["write /tmp/left-behind", "write /var/tmp/left-behind"]
    # It is written in Python, which is itself a program that can run anything. So there is no list of allowed ones;
    # what it starts is in the same cage.
    programs = [
        "start a program of the system",
        "start a program that lies among the libraries",
        "start a program through the loader of the libraries",
        "start a program that it has put into its temporary folder",
    ]
    attack("pai-models", unlock, may=[*its_work, *programs])


if __name__ == "__main__":
    steps = (
        check_the_start_and_who_may_ask,
        check_a_model_from_the_disc_to_its_first_answer,
        check_what_the_engine_makes_of_the_folder,
        check_what_is_refused,
        check_an_intruder,
    )
    sys.exit(go_through(*steps, service="pai-models"))
