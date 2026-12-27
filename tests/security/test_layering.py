"""Who may import whom: the security engine must work with the LLM absent, and what runs with more rights than the
backend, or reads files of strangers for it, needs nothing but Python's own library."""

from __future__ import annotations

import ast
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SECURITY_PACKAGE = REPO / "backend" / "security"
FORBIDDEN_FOR_SECURITY = ("backend.llm", "backend.agents", "model_runtime")


def _imported_modules(source: str) -> set[str]:
    modules: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            modules.add(node.module)
    return modules


def forbidden_imports(package_dir: Path, forbidden: tuple[str, ...]) -> list[str]:
    """Return 'file: module' for every import under package_dir that is, or is inside, a forbidden module."""
    violations: list[str] = []
    for path in sorted(package_dir.rglob("*.py")):
        for module in sorted(_imported_modules(path.read_text(encoding="utf-8"))):
            if any(module == name or module.startswith(f"{name}.") for name in forbidden):
                violations.append(f"{path.name}: {module}")
    return violations


def test_security_package_does_not_import_llm_or_agents() -> None:
    assert forbidden_imports(SECURITY_PACKAGE, FORBIDDEN_FOR_SECURITY) == []


def test_checker_detects_violations(tmp_path: Path) -> None:
    (tmp_path / "bad.py").write_text("import backend.llm.provider\nfrom backend.agents import planner\n")
    (tmp_path / "good.py").write_text("import json\nfrom backend.core import config\n")
    assert forbidden_imports(tmp_path, FORBIDDEN_FOR_SECURITY) == [
        "bad.py: backend.agents",
        "bad.py: backend.llm.provider",
    ]


def test_checker_does_not_flag_similarly_named_modules(tmp_path: Path) -> None:
    (tmp_path / "ok.py").write_text("import backend.llm_notes\n")
    assert forbidden_imports(tmp_path, FORBIDDEN_FOR_SECURITY) == []


@pytest.mark.parametrize(
    ("package", "besides"), [("helper_service", set()), ("model_runtime", {"helper_service"})], ids=str
)
def test_a_helper_needs_nothing_but_the_standard_library_and_the_shared_part(package: str, besides: set[str]) -> None:
    """Fewer lines of other people that could have a hole; and none of the backend's, which it must not trust."""
    files = [path for path in (REPO / package).rglob("*.py") if "tests" not in path.relative_to(REPO).parts]
    imported = {
        module.partition(".")[0] for path in files for module in _imported_modules(path.read_text(encoding="utf-8"))
    }
    assert len(files) >= 3 and package in imported, "it is not looking at the code"
    assert imported - {package} - besides <= set(sys.stdlib_module_names)
