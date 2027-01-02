"""Runs INSIDE the container that fit.sh starts, as root: is it true what we say about the memory a model needs?

First the reader, with real files of published models, and with every kind of model the engine knows. The engine's own
test program writes a tiny one of each: our reader has to understand all of them. And the engine builds each kind in
three sizes, up to that of a model with 7 billion weights, without taking the memory: what we calculate must not be
below what it says it would take. With each of the tiny ones the engine also has to write two words: with those that say
in their head that they cannot talk it must not be able to, and with all others it must.

Then known models, in the real service with its cage. Each gets exactly as much memory as we say it needs. It has to be
loaded, and to work through a conversation that fills everything the engine keeps. Then it gets a tenth less than it
really used, and that must not be enough: otherwise the measurement would mean nothing.

Exits 0 only when every check passed; every check prints one PASS or FAIL line, and every known model a line for the
table in docs/architecture/LOCAL_AI_DESIGN.md.
"""

from __future__ import annotations

import http.client
import json
import re
import runpy
import socket
import subprocess
import sys
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from functools import partial
from pathlib import Path

from model_runtime.manager.fit import CONVERSATION, MIB, memory_needed
from model_runtime.manager.model_build import FIRST_TABLE, ModelBuild
from model_runtime.manager.model_file import TABLE_KINDS, ModelFileError, ModelHead, Value, read_head
from model_runtime.manager.purpose import why_it_cannot_talk
from model_runtime.tests.integration.in_container import (
    ENGINE,
    MODELS,
    SHIPPED_UNITS,
    ask,
    check,
    eventually,
    go_through,
    load,
    models,
    run,
    start_with,
)
from model_runtime.tests.known_models import KNOWN_MODELS, build, write_known_model
from model_runtime.tests.model_writer import WEIGHT_TYPES, write_empty_model

GROUP = Path("/sys/fs/cgroup/system.slice/pai-llm.service")
CONTAINER_LIMIT = Path("/sys/fs/cgroup/memory.max")
# How many times as wide as the tiny models: as they are, like a model with 1 billion weights, and like one with 7.
SIZES = (1, 8, 16)
# So much of the fixed part of our calculation is in reserve, for kinds that need a little more working memory than the
# rule for all kinds says; and so much the engine adds by rounding every table up, and for its answer.
IN_RESERVE, ROUNDING = 30 * MIB, MIB // 4
# For these we are known to say too little, and why that does not matter.
KNOWN_TO_NEED_MORE = {
    "glm5-next-moe": "a giant with hundreds of billions of weights, of which 11 MiB more do not decide anything",
    "t5-dense": "it translates and cannot be talked to; 20 MiB more than what is in reserve, in the largest size",
}
USUAL = ("Llama 3.2 1B", "Granite 4.0 H Micro")  # one that remembers the whole conversation, one that needs copies
# The options of the service that concern a single model. An option can be harmless for most kinds and keep others from
# being loaded: with --embeddings two of them end the engine.
ABOUT_THE_ENGINE = ("--host", "--models-", "--no-models-")


# ---------------------------------------------------------------------------------------------- every kind
def check_how_weights_are_packed() -> None:
    """Our list against the engine's own, a Python file that comes with its source."""
    sizes = runpy.run_path("/engine/constants.py")["GGML_QUANT_SIZES"]
    theirs = {int(kind): (kind.name, *size) for kind, size in sizes.items()}
    check("we know every way in which weights can be packed", theirs == TABLE_KINDS, f"{len(theirs)} ways")


def check_real_files() -> None:
    """The dictionaries of published models, written by the official program. That they have no weights is all that our
    reader may say against them, and it says so last."""
    said = {}
    for path in sorted(Path("/engine/dictionaries").iterdir()):
        try:
            with path.open("rb") as file:
                read_head(file)
            said[path.stem] = "nothing"
        except ModelFileError as error:
            said[path.stem] = error.reason
    count, others = len(said), {name: reason for name, reason in said.items() if reason != "other-kind"}
    check("our reader goes through real files to their end", count > 15 and not others, others or count)


def measured() -> dict[str, dict]:
    """What the engine says it needs for the models in the folder."""
    return {name: model["memory"]["min"] for name, model in models().items() if model["memory"]["status"] == "measured"}


def check_the_files_of_every_kind() -> None:
    run(str(ENGINE.parent / "test-llama-archs"), "-o", str(MODELS))
    check_which_of_them_can_talk(sorted(MODELS.iterdir()))
    # The weights of these are not packed. So here is one whose first table serves as the last one too, in each packing.
    values, weights = build(USUAL[0])
    for kind in WEIGHT_TYPES:
        packed = [replace(table, kind=kind) if table.name == FIRST_TABLE else table for table in weights]
        write_empty_model(MODELS / f"first-table-{kind}.gguf", values, packed)
    builds, refused = {}, []
    for path in sorted(MODELS.iterdir()):
        try:
            with path.open("rb") as file:
                builds[path.stem] = ModelBuild.of(read_head(file))
        except ModelFileError as error:
            refused.append(f"{path.stem}: {error}")
    check("our reader understands a file of every kind", len(builds) > 150 and not refused, refused or len(builds))

    start_with()
    everything = eventually(lambda: len(measured()) == len(builds), 120)
    check("the engine has measured all of them", everything, len(measured()))
    theirs = {name: sum(device["model"] for device in says["devices"]) for name, says in measured().items()}
    too_low = [name for name, size in theirs.items() if builds[name].weights + ROUNDING < size]
    check("we do not say less than the engine about the weights of any", not too_low, too_low or "")
    file = (MODELS / "first-table-Q4_K.gguf").stat().st_size
    check("cross-check: a first table that serves twice can be in memory twice", theirs["first-table-Q4_K"] > file)
    for path in MODELS.iterdir():
        path.unlink()


def options_of_the_image() -> list[str]:
    unit = (SHIPPED_UNITS / "pai-llm.service").read_text(encoding="utf-8")
    command = unit.partition("\nExecStart=")[2].replace("\\\n", " ").partition("\n")[0]
    options = re.findall(r"--\S+(?: (?!--)\S+)?", command)
    return [word for option in options if not option.startswith(ABOUT_THE_ENGINE) for word in option.split()]


def writes(path: Path) -> bool | None:
    """Whether the engine can write with this model, as it is started on the image; None when it does not load it."""
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    command = [str(ENGINE), "--model", str(path), "--port", str(port), "--threads", "1", *options_of_the_image()]
    engine = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd="/")  # noqa: S603

    def asked(method: str, about: str, body: object = None) -> int:
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
        try:
            connection.request(method, about, json.dumps(body), {"Content-Type": "application/json"})
            return connection.getresponse().status
        except OSError:
            return 0
        finally:
            connection.close()

    try:
        eventually(lambda: engine.poll() is not None or asked("GET", "/health") == 200, 60)
        if engine.poll() is not None:
            return None
        return asked("POST", "/completion", {"prompt": [5, 6, 7, 8], "n_predict": 2, "temperature": 0}) == 200
    finally:
        engine.kill()
        engine.wait()


def check_which_of_them_can_talk(paths: list[Path]) -> None:
    """These files have no dictionary, so the engine is asked with numbers instead of words."""
    with ThreadPoolExecutor(8) as several:
        found = dict(zip([path.stem for path in paths], several.map(writes, paths), strict=True))
    we_say = {}
    for path in paths:
        with path.open("rb") as file:
            we_say[path.stem] = why_it_cannot_talk(read_head(file)) == ""
    not_loaded = [name for name, can in found.items() if can is None]
    check("with the options of the image the engine loads every kind", not not_loaded, not_loaded or len(found))
    wrong = {name: can for name, can in found.items() if can is not None and can != we_say[name]}
    silent = [name for name, can in found.items() if can is False]
    check("we know of every kind whether one can talk to it", not wrong and len(silent) > 2, wrong or silent)


def head_with(settings: Mapping[str, int | list[int]]) -> ModelHead:
    """The head of a model with these settings and without any weights."""
    kind = next(key for key in settings if key.endswith(".block_count")).removesuffix(".block_count")
    values: dict[str, Value] = {"general.architecture": kind}
    return ModelHead(values | {k: tuple(v) if isinstance(v, list) else v for k, v in settings.items()}, ())


def kinds_that_need_more(times: int) -> dict[str, set[str]]:
    """The kinds for which we say less than the engine about a part of the memory, with models that are so many times as
    wide as the tiny ones."""
    answers = run(str(ENGINE.parent / "every-kind"), str(ENGINE.parent), str(times), str(CONVERSATION)).splitlines()
    built = [answer for answer in map(json.loads, answers) if "context" in answer]
    count = f"{len(built)} of {len(answers)}"
    check(f"the engine can build nearly every kind, {times} times as wide", len(built) >= 170, count)
    more: dict[str, set[str]] = {"conversation": set(), "work": set()}
    for answer in built:
        # "given" has settings that mean nothing to this kind. They must not lead us to a smaller number, but they can
        # lead to a larger one; so the working memory is compared with what the engine made of them, where it is known.
        for settings in ("given", "understood"):
            if settings not in answer:
                continue
            need = memory_needed(ModelBuild.of(head_with(answer[settings])), CONVERSATION)
            if need.conversation + ROUNDING < answer["context"]:
                more["conversation"].add(answer["kind"])
            if (settings == "understood" or "understood" not in answer) and need.work + IN_RESERVE < answer["compute"]:
                more["work"].add(answer["kind"])
    return more


def check_every_kind_in_real_size() -> None:
    exceptions: set[str] = set()
    for times in SIZES:
        for part, kinds in kinds_that_need_more(times).items():
            unexpected = sorted(kinds - KNOWN_TO_NEED_MORE.keys())
            name = f"we do not say less than the engine about the {part} of any, {times} times as wide"
            check(name, not unexpected, unexpected or "")
            exceptions |= kinds
    check("and every exception is still one", exceptions == KNOWN_TO_NEED_MORE.keys(), ", ".join(sorted(exceptions)))


# ---------------------------------------------------------------------------------------------- known models
def really_used() -> int:
    """Without the files the kernel remembers: these it gives back when somebody needs the memory."""
    sizes = dict(line.split() for line in (GROUP / "memory.stat").read_text(encoding="ascii").splitlines())
    return sum(int(sizes[name]) for name in ("anon", "kernel", "shmem"))


def ended_for_lack_of_memory() -> int:
    events = dict(line.split() for line in (GROUP / "memory.events").read_text(encoding="ascii").splitlines())
    return int(events["oom_kill"])


def start_with_memory(size: int) -> None:
    start_with()
    run("systemctl", "set-property", "--runtime", "pai-llm", f"MemoryMax={size}")


def talk(name: str) -> tuple[list[int], int]:
    """Three questions, each with all that was said before, but for the answers. (How much was read for each one, the
    most memory that was used.) The first fills what the engine keeps for models that remember only a part."""
    said: list[int] = []
    read, most = [], 0
    for length in (1600, 300, 20):
        said += [1000 + len(said) + number for number in range(length)]
        status, answer = ask(
            "/completion", {"model": name, "prompt": said, "n_predict": 4, "temperature": 0}, seconds=600
        )
        if status != 200:
            break
        read.append(int(re.search(r'"prompt_n":(\d+)', answer)[1]))  # type: ignore[index]
        most = max(most, really_used())
    return read, most


def check_a_known_model(name: str) -> None:
    file = "known"
    write_known_model(name, MODELS / f"{file}.gguf")
    with (MODELS / f"{file}.gguf").open("rb") as opened:
        need = memory_needed(ModelBuild.of(read_head(opened)), CONVERSATION).total
    limit = CONTAINER_LIMIT.read_text(encoding="ascii").strip()
    if limit != "max" and need > int(limit) - 512 * MIB:
        print(f"SKIP  {name}: it needs {need / MIB:.0f} MiB, more than this container has", flush=True)
        return

    start_with_memory(need)
    loaded = load(file, seconds=300) == "loaded"
    read, used = talk(file)
    enough = loaded and len(read) == 3 and ended_for_lack_of_memory() == 0
    check(
        f"{name}: works with exactly the memory we say it needs", enough, f"{need / MIB:.0f} MiB, {used / MIB:.0f} used"
    )
    check(
        f"{name}: and we do not say much too much",
        used <= need <= 1.12 * used,
        f"{100 * need / max(1, used) - 100:.0f} % more",
    )
    # Without a copy to go back to, the engine would read everything from the start again.
    check(f"{name}: it goes on where the conversation changed", len(read) == 3 and max(read[1:]) < 400, read)

    start_with_memory(int(0.9 * used))
    works = load(file, seconds=300) == "loaded" and len(talk(file)[0]) == 3
    check(f"{name}: with a tenth less than it used it does not work", not works and ended_for_lack_of_memory() > 0)
    print(f"TABLE | {name} | {need / MIB:.0f} | {used / MIB:.0f} |", flush=True)
    run("systemctl", "stop", "pai-llm")
    run("systemctl", "revert", "pai-llm")
    (MODELS / f"{file}.gguf").unlink()


if __name__ == "__main__":
    names = sys.argv[1:] or USUAL
    names = KNOWN_MODELS if names == ["all"] else names
    known_ones = [partial(check_a_known_model, name) for name in names]
    files = (check_how_weights_are_packed, check_real_files, check_the_files_of_every_kind)
    sys.exit(go_through(*files, check_every_kind_in_real_size, *known_ones))
