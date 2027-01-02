"""M5.8 adversarial & fuzz tests: random malformed inputs must fail closed without crashing."""

from __future__ import annotations

import io
import random
from pathlib import Path

from backend.memory.documents import extract_document_pages
from backend.tools.contract import ToolError
from backend.tools.roots import resolve_allowed_path
from model_runtime.manager.model_file import ModelFileError, read_head
from privd.daemon import PrivdDispatcher, PrivdError


def test_fuzz_gguf_head_reader_never_crashes() -> None:
    rng = random.Random(1337)  # noqa: S311 - deterministic fuzz seed
    for _ in range(300):
        size = rng.randint(0, 512)
        blob = rng.randbytes(size)
        if rng.random() < 0.3 and size >= 4:
            blob = b"GGUF" + blob[4:]
        try:
            read_head(io.BytesIO(blob))
        except ModelFileError:
            continue


def test_fuzz_document_extractor_handles_corrupt_files(tmp_path: Path) -> None:
    rng = random.Random(2027)  # noqa: S311 - deterministic fuzz seed
    for ext in (".txt", ".md", ".docx", ".xlsx", ".pdf", ".bin"):
        for idx in range(20):
            sample = tmp_path / f"fuzz_{idx}{ext}"
            sample.write_bytes(rng.randbytes(rng.randint(0, 2048)))
            pages = extract_document_pages(sample)
            assert isinstance(pages, list)


def test_fuzz_path_confinement_never_escapes(tmp_path: Path) -> None:
    root = tmp_path / "allowed"
    root.mkdir()
    outside = tmp_path / "secret.txt"
    outside.write_text("nope", encoding="utf-8")

    attacks = [
        "../secret.txt",
        "..\\secret.txt",
        "a/../../secret.txt",
        "/etc/passwd",
        str(outside),
        "ok\x00../secret.txt",
        "foo/bar/../../../secret.txt",
        "",
        "   ",
    ]
    for attack in attacks:
        try:
            resolved = resolve_allowed_path(attack, (root,), must_exist=False)
        except ToolError:
            continue
        assert resolved.is_relative_to(root.resolve())


def test_fuzz_privd_dispatcher_refuses_random_requests() -> None:
    rng = random.Random(9001)  # noqa: S311 - deterministic fuzz seed
    calls: list[tuple[str, ...]] = []
    dispatcher = PrivdDispatcher(b"k" * 32, lambda cmd: (calls.append(cmd), (0, ""))[1], clock_ms=lambda: 1000)

    ops = ["pkg.install", "pkg.remove", "pkg.update", "service.restart", "shell.exec", "", None]
    bad_vals = ["-y", "curl;id", "$(id)", "../../etc", "sshd", "a" * 200, 123, None, []]
    for _ in range(200):
        op = rng.choice(ops)
        args = {rng.choice(["package", "service", "cmd", "extra"]): rng.choice(bad_vals)}
        try:
            dispatcher.dispatch(op, args, None)
        except PrivdError:
            continue
        raise AssertionError(f"Unexpectedly accepted {op} {args}")
    assert calls == []
