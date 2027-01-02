"""Runs INSIDE the container that real_model.sh starts, as root: a real model, from huggingface.co to a conversation.
Does it come in through our own service and the firewall of the image? How much memory does it take, how fast is it, and
are its answers of any use?

What is real: huggingface.co and the internet, the services with their units, accounts and rules as on the image, and
the code of the backend that loads the model and talks to it. What is not: the kernel (the computer's own), the routes
in front of the backend, and the page.

The questions are the same for every model (../questions.py), and each is asked several times, because one answer can be
luck. A few words decide whether an answer is right. A person sees more than that, so every answer is printed.

A model that does not talk but turns texts into numbers is asked for these instead: do they stand for the meaning?
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import sys
import threading
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from backend.core.ids import new_id
from backend.database import migrate
from backend.llm.assistant import InUse
from backend.llm.tasks import FORM, INSTRUCTIONS, LONGEST_ANSWER, TASKS, Tried
from backend.llm.trial import Trial
from backend.memory.conversations import Conversation, Message
from model_runtime.manager.fit import GIB, judge
from model_runtime.manager.machine import read_machine
from model_runtime.manager.model_build import ModelBuild
from model_runtime.manager.model_file import read_head
from model_runtime.manager.purpose import GIVES_NUMBERS, why_it_cannot_talk
from model_runtime.tests.integration.download_in_container import (
    SERVICE,
    WAITING,
    ask,
    gate,
    install_the_download,
    is_over,
    note,
    reached,
)
from model_runtime.tests.integration.in_container import (
    MODELS,
    check,
    eventually,
    go_through,
    look_again,
    model_process,
    run,
    show,
    start_with,
)
from model_runtime.tests.integration.store_in_container import store
from model_runtime.tests.integration.talk_in_container import (
    ASSISTANT,
    CONVERSATIONS,
    DATABASE,
    ENGINE,
    LIBRARY,
    TALK,
    TURN,
    for_numbers,
    keeps,
)
from model_runtime.tests.provider_contract import gives_no_numbers, gives_numbers, talks
from model_runtime.tests.questions import QUESTIONS

KEPT = Path("/kept")  # a folder of the computer: what is there need not be downloaded again
HOUR = 3600
MB = 1000**2
TICKS = os.sysconf("SC_CLK_TCK")
ROUNDS = 5


def tell(what: str, value: object) -> None:
    print(f"      {what}: {value}", flush=True)


# ---------------------------------------------------------------------------------------------- the way in
def check_the_ground() -> None:
    server = re.search(r"^nameserver (\S+)", Path("/etc/resolv.conf").read_text(encoding="ascii"), re.MULTILINE)
    install_the_download(f"DNS={server[1]}" if server else "")
    run("systemctl", "restart", "nftables")
    check("the rules of the image are loaded", show("ActiveState", "nftables") == "active", show("Result", "nftables"))
    migrate_the_database()
    use_as_many_threads_as_on_the_image()
    check("the engine starts", start_with())


def use_as_many_threads_as_on_the_image() -> None:
    """With fewer processors than the computer has (PAI_PROCESSORS in real_model.sh) it is like a virtual machine, where
    the generator of the image leaves one of them free. Here Linux still names all of them, so it is said by hand."""
    usable = len(os.sched_getaffinity(0))
    if 1 < usable < (os.cpu_count() or 1):
        folder = Path("/run/systemd/system/pai-llm.service.d")
        folder.mkdir(parents=True)
        setting = f"[Service]\nEnvironment=LLAMA_ARG_THREADS={usable - 1}\n"
        (folder / "threads.conf").write_text(setting, encoding="ascii")
    tell("processors", usable)


def migrate_the_database() -> None:
    database = migrate.connect(DATABASE)
    migrate.apply_migrations(database)
    database.close()


def fingerprint(file: Path) -> str:
    with file.open("rb") as content:
        return hashlib.file_digest(content, "sha256").hexdigest()


def fetch(repository: str, file: str) -> None:
    """From huggingface.co into the list of the models, with the service killed once on the way."""
    began = time.monotonic()
    found = ask("files", repository=repository)
    took = f"{time.monotonic() - began:.1f} s"
    check("the service lists the files", found.get("ok") is True, found.get("error", took))
    there = found["result"]
    (entry,) = [one for one in there["files"] if one["file"] == file]
    size = entry["size_bytes"]
    tell("the file", f"{file}, {size / MB:.0f} MB, licence {there['licence']}")
    wanted = {"repository": repository, "revision": there["revision"], **entry}

    began = time.monotonic()
    begun = ask("start", **wanted)
    check("the download begins", begun.get("ok") is True, begun.get("error", ""))
    address = re.search(r"\b\d+\.\d+\.\d+\.\d+\b", run("resolvectl", "query", "-4", "--legend=no", "huggingface.co"))
    hub = {"huggingface.co": ("tcp", address[0], 443)} if address else {}
    others = {account: reached(account, hub) for account in ("pai", "pai-ui", "nobody", "root")}
    check("while it runs nobody else gets there", hub != {} and not any(others.values()), others)
    eventually(lambda: note()["received_bytes"] > size // 3 or note()["phase"] != "downloading", HOUR)
    run("systemctl", "kill", "--signal=KILL", SERVICE)
    eventually(is_over)
    (part,) = WAITING.iterdir()
    here = part.stat().st_size
    check("when it is killed in the middle the gate is shut", eventually(lambda: gate() == [], 10), gate())
    ask("start", **wanted)
    check("it goes on where it was", note()["received_bytes"] >= here, f"{here / MB:.0f} MB were here")
    eventually(lambda: note()["phase"] != "downloading", HOUR)
    seconds = time.monotonic() - began
    end = note()
    check("all of it arrives, and its checksum is right", end["phase"] == "received", end)
    tell("the download took", f"{seconds:.0f} s, {size / MB / seconds:.0f} MB a second")
    check("the gate is shut again", eventually(lambda: is_over() and gate() == [], 30), gate())

    began = time.monotonic()
    taken = store("take", file=end["path"], sha256=entry["sha256"])
    check("the store takes it", taken.get("ok") is True, taken.get("error", ""))
    eventually(lambda: store("state")["result"]["phase"] != "copying", HOUR)
    end = store("state")["result"]
    check("and brings it in", (end["phase"], end["compared"]) == ("done", True), end["message"])
    tell("checking and copying took", f"{time.monotonic() - began:.0f} s")
    keep(MODELS / end["file"], entry["sha256"])


def keep(model: Path, checksum: str) -> None:
    shutil.copyfile(model, KEPT / model.name)
    (KEPT / f"{model.name}.sha256").write_text(f"{checksum}  {model.name}\n", encoding="ascii")


def is_kept(file: str) -> bool:
    note_beside = KEPT / f"{file}.sha256"
    return note_beside.is_file() and fingerprint(KEPT / file) == note_beside.read_text(encoding="ascii").split()[0]


def bring(repository: str, file: str) -> Path:
    name = Path(file).name
    if is_kept(name):
        print(f"\n{name} was downloaded before", flush=True)
        shutil.copyfile(KEPT / name, MODELS / name)
        shutil.chown(MODELS / name, "pai-models", "pai-llm")
        (MODELS / name).chmod(0o640)
    else:
        fetch(repository, file)
    look_again()
    return MODELS / name


# ---------------------------------------------------------------------------------------------- memory and speed
def used_memory(of: str = "MemoryCurrent") -> float:
    return int(show(of)) / GIB


def processor_time(pid: int) -> float:
    fields = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8").rpartition(")")[2].split()
    return (int(fields[11]) + int(fields[12])) / TICKS


@dataclass(frozen=True, slots=True)
class Spoken:
    conversation: Conversation
    text: str
    state: str
    first: float  # seconds until the first word
    tokens: int  # of the answer
    seconds: float  # from the first word to the last
    processors: float  # that were busy meanwhile

    @property
    def speed(self) -> float:
        return self.tokens / self.seconds if self.seconds > 0 else 0.0


def say(model: InUse, text: str, conversation: str | None = None) -> Spoken:
    pid = model_process()
    assert pid is not None, "the model has gone"
    began, first, busy = time.monotonic(), None, processor_time(pid)
    answer = TALK.begin(conversation, text)
    while (event := answer.next(HOUR)) is not None and event.name != "end":
        first = first or time.monotonic()
    ended = time.monotonic()
    assert event is not None and event.answer is not None, "it says nothing any more"
    first = first or ended
    return Spoken(
        answer.conversation,
        event.answer.content,
        event.answer.state,
        first - began,
        ENGINE.count(model.engine_name, event.answer.content),
        ended - first,
        (processor_time(pid) - busy) / (ended - began),
    )


def load(file: Path) -> InUse:
    with file.open("rb") as content:
        build = ModelBuild.of(read_head(content))
    judged = judge(build, read_machine())
    tell("we say", judged.in_words(file.stem).replace("\n", " "))
    before, began = used_memory(), time.monotonic()
    ASSISTANT.use(file.name)
    eventually(lambda: ASSISTANT.look().state != "loading", HOUR)
    now = ASSISTANT.look()
    check("it is loaded", now.state == "ready", now)
    tell("loading took", f"{time.monotonic() - began:.1f} s")
    tell("it can remember", f"{ASSISTANT.context()} tokens")
    tell("memory after loading", f"{used_memory() - before:.2f} GiB")
    return now


SENTENCE = "The committee met again on Tuesday and talked for a long time about the new bridge over the river. "


def measure(model: InUse, need: float) -> None:
    short = say(model, "Tell me in about a hundred words what a computer is.")
    tell("the first word of a short question", f"after {short.first:.1f} s")
    tell("the answer", f"{short.speed:.1f} tokens a second, with {short.processors:.1f} processors")
    # Most of what it can remember, in one message: what a long text costs, in time and in memory.
    copies = ASSISTANT.context() * 6 // 10 // ENGINE.count(model.engine_name, SENTENCE)
    long = say(model, SENTENCE * copies + "What was the committee talking about?")
    tokens = copies * ENGINE.count(model.engine_name, SENTENCE)
    tell(f"reading {tokens} tokens", f"{long.first:.0f} s, {tokens / long.first:.0f} a second")
    tell("the answer after that", f"{long.speed:.1f} tokens a second: {long.text.strip()[:120]!r}")
    peak = used_memory("MemoryPeak")
    check("it never took more memory than we said", peak <= need, f"{peak:.2f} of {need:.2f} GiB")
    after_a_stop(model, SENTENCE * copies, long.first)
    in_a_long_conversation(model)


def after_a_stop(model: InUse, text: str, whole: float) -> None:
    """Somebody pastes a long text, changes their mind and asks something else. ``whole``: how long reading it takes."""
    answer = TALK.begin(None, f"Once more: {text}")
    time.sleep(1)
    TALK.stop()
    while (event := answer.next(HOUR)) is not None and event.name != "end":
        pass
    after = say(model, "What is a river?").first
    check("after a stop the next question does not wait long", after < max(3, whole / 5), f"{after:.1f} s")


def in_a_long_conversation(model: InUse) -> None:
    """Longer than the model can remember. It has to read a good part of it once, and not again for every question."""
    conversation, tokens = None, 0
    while tokens < 1.5 * ASSISTANT.context():
        said = [f"After {tokens} words: {SENTENCE * 6}", f"I see. {SENTENCE * 6}"]
        conversation, _ = CONVERSATIONS.ask(conversation.id if conversation else None, said[0])
        answer = Message(new_id(), "assistant", said[1], time.time_ns() // 1_000_000, model.name, "complete")
        CONVERSATIONS.answer(conversation.id, answer, model.file)
        tokens += ENGINE.count(model.engine_name, "".join(said))
    questions = ("What is a hill?", "What is a village?", "What is a night?", "What is a bridge?")
    first, *others = [say(model, question, conversation.id).first for question in questions]
    others_took = f"then {', '.join(f'{other:.1f}' for other in others)} s"
    check(
        "in a long conversation it does not read everything again",
        max(others) < first / 4,
        f"{first:.0f} s, {others_took}",
    )


# ---------------------------------------------------------------------------------------------- what it says
def talk(model: InUse) -> None:
    print("\nQuestions and answers\n", flush=True)
    right = 0
    for question in QUESTIONS:
        good = 0
        print(f"{question.what}: {question.before} {question.text}".replace(":  ", ": "))
        for _ in range(ROUNDS):
            conversation = say(model, question.before).conversation.id if question.before else None
            answer = say(model, question.text, conversation).text
            ok = question.is_right(answer)
            good += ok
            print(f"  {'good ' if ok else 'WRONG'} {answer.strip()}".replace("\n", "\n        "))
        print(f"  {good} of {ROUNDS}\n", flush=True)
        right += good
    print(f"{right} of {len(QUESTIONS) * ROUNDS} answers are as they should be", flush=True)


# ---------------------------------------------------------------------------------------------- what it is able to do
def give_it_the_tasks(model: InUse) -> None:
    """The few that every model gets once, behind the back of the person. Nobody has to wait for that."""
    trial = Trial(ENGINE, LIBRARY, TURN)
    behind = threading.Thread(target=trial.run, args=(model,))
    behind.start()
    time.sleep(2)
    waited = say(model, "What is a river?").first
    behind.join()
    check("who asks something meanwhile does not wait long", waited < 6, f"{waited:.1f} s")
    check("and what was not finished is left for later", not LIBRARY.tried(model.file).is_complete)
    began, asked = time.monotonic(), len(TASKS) - LIBRARY.tried(model.file).asked
    trial.run(model)
    tried = LIBRARY.tried(model.file)
    tell("the tasks took", f"{(time.monotonic() - began) / asked:.1f} s each")
    check("it was given every task", tried.is_complete, tried)
    for task in TASKS:
        messages = [{"role": "system", "content": INSTRUCTIONS}, {"role": "user", "content": task.text}]
        said = "".join(piece.text for piece in ENGINE.answer(model.engine_name, messages, LONGEST_ANSWER, FORM))
        good = Tried().with_answer(task, said).right
        print(f"  {'good ' if good else 'WRONG'} {task.text} {' '.join(said.split())}", flush=True)


def keep_to_the_contract(model: InUse) -> None:
    ASSISTANT.stop_using()
    eventually(lambda: ENGINE.models()[model.engine_name].value == "unloaded")
    keeps(talks(ENGINE, model.engine_name))
    keeps(gives_no_numbers(ENGINE, model.engine_name))


# Of the first of each three the second has the same meaning and other words, and the third has a word of it and another
# meaning.
MEANINGS = (
    ("How do I bake bread?", "Instructions for making a loaf at home", "I earn my bread as a teacher"),
    ("The doctor is ill today", "Our physician is sick this morning", "The doctor bought a new car"),
    ("My train was late", "The railway did not run on time", "I train every day in the gym"),
    ("The bank raised its interest rates", "Borrowing money has become dearer", "We sat on the bank of the river"),
    ("A small dog barked all night", "The puppy was loud until morning", "Small print is hard to read"),
)


def look_at_its_numbers(name: str) -> None:
    check("the engine starts for numbers, in the same cage", start_with(for_numbers))
    ENGINE.load(name)
    eventually(lambda: ENGINE.models()[name].value == "loaded", HOUR)
    keeps(gives_numbers(ENGINE, name))
    right = 0
    for text, same, other in MEANINGS:
        rows = ENGINE.embed(name, [text, same, other])
        near, far = (sum(a * b for a, b in zip(rows[0], row, strict=True)) for row in rows[1:])
        right += near > far
        print(f"  {'good ' if near > far else 'WRONG'} {text}: {near:.2f} {same}; {far:.2f} {other}", flush=True)
    check(
        "they stand for the meaning, and not for the words", right >= len(MEANINGS) - 1, f"{right} of {len(MEANINGS)}"
    )
    began = time.monotonic()
    ENGINE.embed(name, [SENTENCE * 3] * 20)
    tell("20 texts of about 60 words took", f"{time.monotonic() - began:.1f} s")
    tell("memory", f"{used_memory():.2f} GiB")


PARTS = ("speed", "tasks", "contract", "answers")


def try_it(repository: str, file: str, parts: Sequence[str]) -> None:
    model_file = bring(repository, file)
    with model_file.open("rb") as content:
        head = read_head(content)
    print(flush=True)
    if why := why_it_cannot_talk(head):
        tell("we say", why)
        check("then it gives numbers", why == GIVES_NUMBERS)
        return look_at_its_numbers(model_file.stem)
    model = load(model_file)
    if "speed" in parts:
        measure(model, judge(ModelBuild.of(head), read_machine()).need / GIB)
    if "tasks" in parts:
        give_it_the_tasks(model)
    if "contract" in parts:
        keep_to_the_contract(model)
        model = load(model_file)
    if "answers" in parts:
        talk(model)


def main(arguments: list[str]) -> int:
    if len(arguments) < 2 or set(arguments[2:]) - set(PARTS):
        print(f"usage: real_model_in_container <repository> <file> [{' | '.join(PARTS)}]...", file=sys.stderr)
        return 2
    repository, file, *parts = arguments
    return go_through(check_the_ground, lambda: try_it(repository, file, parts or PARTS))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
