"""Every link inside the documents leads somewhere: to a file that is there, and to a heading that is in it."""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
# Not looked into: other people's packages and build results.
SKIPPED = {"node_modules", ".venv", "dist", ".git", ".pytest_cache"}
DOCUMENTS = sorted(path for path in REPO.rglob("*.md") if not SKIPPED & set(path.relative_to(REPO).parts))


def prose(document: Path) -> str:
    """The text without code, where a bracket means something else."""
    text = re.sub(r"(?ms)^\s*```.*?^\s*```", "", document.read_text(encoding="utf-8"))
    return re.sub(r"`[^`\n]*`", lambda code: code[0].strip("`") if "](" not in code[0] else "", text)


def links(text: str) -> list[str]:
    return [link for link in re.findall(r"\]\(<?([^)\s>]+)>?\)", text) if not re.match(r"[a-z]+:", link)]


def headings(text: str) -> set[str]:
    """The names under which a link can reach the headings: small letters, no punctuation, a hyphen for each space."""
    names: set[str] = set()
    seen: Counter[str] = Counter()
    for title in re.findall(r"(?m)^#{1,6} +(.+?)\s*$", text):
        shown = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", title)
        name = re.sub(r"[^\w\- ]", "", shown.lower()).replace(" ", "-")
        names.add(f"{name}-{seen[name]}" if seen[name] else name)
        seen[name] += 1
    return names


def dead_links(document: Path) -> list[str]:
    dead = []
    for link in links(prose(document)):
        path, _, heading = link.partition("#")
        target = (document.parent / path).resolve() if path else document
        if not target.exists() or (heading and heading not in headings(prose(target))):
            dead.append(link)
    return dead


def test_every_link_leads_to_a_file_and_a_heading_that_exist() -> None:
    assert sum(len(links(prose(document))) for document in DOCUMENTS) > 100, "this looked at too little"
    dead = {document.relative_to(REPO).as_posix(): found for document in DOCUMENTS if (found := dead_links(document))}
    assert dead == {}


def test_a_dead_link_is_found(tmp_path: Path) -> None:
    (tmp_path / "other.md").write_text("# One\n## Two, and `three`: 4\n## One\n", encoding="utf-8")
    document = tmp_path / "document.md"
    good = "[a](other.md) [b](other.md#two-and-three-4) [c](other.md#one-1) [d](#here) [e](https://example.org/x)"
    document.write_text(f"# Here\n{good}\n```\n[not a link](nowhere.md)\n```\n", encoding="utf-8")
    assert dead_links(document) == []
    document.write_text("[a](missing.md) [b](other.md#five) [c](#nowhere)", encoding="utf-8")
    assert dead_links(document) == ["missing.md", "other.md#five", "#nowhere"]
