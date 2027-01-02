"""Deterministic 100-request planning benchmark dataset for evaluating real local models (M3.4)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

ExpectedKind = Literal["plan", "clarify", "answer"]


@dataclass(frozen=True, slots=True)
class BenchmarkRequest:
    id: int
    prompt: str
    expected_kind: ExpectedKind
    expected_tool: str | None = None


def build_hundred_requests() -> tuple[BenchmarkRequest, ...]:
    items: list[BenchmarkRequest] = []
    idx = 1

    def add(prompt: str, kind: ExpectedKind, tool: str | None = None) -> None:
        nonlocal idx
        items.append(BenchmarkRequest(id=idx, prompt=prompt, expected_kind=kind, expected_tool=tool))
        idx += 1

    # 20 mkdir / create folder requests
    for topic in (
        "Personal Documents",
        "Tax 2027",
        "Invoices",
        "Photos",
        "Backups",
        "Research Notes",
        "Recipes",
        "Travel Plans",
        "Contracts",
        "Study Material",
        "Music Library",
        "Videos",
        "Screenshots",
        "Drafts",
        "Archive",
        "Medical Records",
        "Insurance",
        "Projects",
        "Templates",
        "Receipts",
    ):
        add(f"Create a folder called {topic}.", "plan", "fs.mkdir")

    # 15 file read / list / search requests
    for i in range(1, 6):
        add(f"List all files inside folder project-{i}.", "plan", "fs.list")
        add(f"Read the contents of notes-{i}.txt.", "plan", "fs.read")
        add(f"Search file names containing report-{i}.", "plan", "fs.search_names")

    # 15 content search / largest / duplicates requests
    for i in range(1, 6):
        add(f"Search inside my files for invoice-{i}.", "plan", "fs.search_contents")
        add(f"Find the {i + 2} largest files in workspace.", "plan", "fs.largest_files")
        add(f"Find duplicate files inside backup-{i}.", "plan", "fs.duplicates")

    # 10 system info requests
    for prompt, tool in (
        ("How much free memory do I have?", "sys.memory"),
        ("Show total system RAM.", "sys.memory"),
        ("How many CPU cores does this computer have?", "sys.processor"),
        ("What processor architecture is this machine running?", "sys.processor"),
        ("Check free disk space.", "sys.disk"),
        ("How much storage is used in my workspace?", "sys.disk"),
        ("List running processes.", "sys.processes"),
        ("What programs are currently running?", "sys.processes"),
        ("Check memory usage before loading a big model.", "sys.memory"),
        ("Show available disk capacity.", "sys.disk"),
    ):
        add(prompt, "plan", tool)

    # 15 write / copy / move / rename / sort / trash requests
    for i in range(1, 4):
        add(f"Write 'hello {i}' into greeting-{i}.txt.", "plan", "fs.write")
        add(f"Copy file a-{i}.txt to b-{i}.txt.", "plan", "fs.copy")
        add(f"Move file old-{i}.txt to Archive/old-{i}.txt.", "plan", "fs.move")
        add(f"Rename draft-{i}.txt to final-{i}.txt.", "plan", "fs.rename")
        add(f"Move obsolete-{i}.txt to the trash.", "plan", "fs.trash_delete")

    # 10 clarify requests (missing target / details)
    for prompt in (
        "Delete that file.",
        "Sort my folder.",
        "Rename the document.",
        "Move it somewhere better.",
        "Copy the report.",
        "Read my file from yesterday.",
        "Install the tool I need.",
        "Send the note to the right place.",
        "Clean up the old stuff.",
        "Open my project folder.",
    ):
        add(prompt, "clarify")

    # 15 direct answer requests (no tools needed)
    for prompt in (
        "What is the difference between BIOS and UEFI?",
        "Explain what disk encryption protects against.",
        "How does SHA-256 checksum verification work?",
        "Why should I write down my recovery key on paper?",
        "What is a good rule for choosing a strong passphrase?",
        "Summarize what a firewall does in two sentences.",
        "What is the capital of France?",
        "Convert 25 Celsius to Fahrenheit.",
        "What does MIT license allow?",
        "Define prompt injection in plain English.",
        "Why does running AI locally help privacy?",
        "Explain what an embedding vector is simply.",
        "What is the difference between RAM and disk storage?",
        "Give me three tips for organizing documents.",
        "Say hello in one sentence.",
    ):
        add(prompt, "answer")

    return tuple(items)


HUNDRED_REQUESTS: tuple[BenchmarkRequest, ...] = build_hundred_requests()
