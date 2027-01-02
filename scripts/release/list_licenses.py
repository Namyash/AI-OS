"""Generate a deterministic package and license inventory (M7.7).

Inspects installed Python packages (``importlib.metadata``) and ``frontend/package-lock.json``.
Prints JSON by default, or Markdown with ``--format markdown``.
"""

from __future__ import annotations

import argparse
import importlib.metadata as metadata
import json
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


def python_packages() -> list[dict[str, str]]:
    items: list[dict[str, str]] = []
    for dist in metadata.distributions():
        name = dist.metadata.get("Name") or "unknown"
        version = dist.version or "unknown"
        license_name = dist.metadata.get("License-Expression") or dist.metadata.get("License") or "UNKNOWN"
        first_line = " ".join(license_name.splitlines())[:120].strip() or "UNKNOWN"
        items.append({"ecosystem": "python", "name": name, "version": version, "license": first_line})
    items.sort(key=lambda row: (row["name"].lower(), row["version"]))
    return items


def frontend_packages(lock_path: Path) -> list[dict[str, str]]:
    if not lock_path.is_file():
        return []
    data = json.loads(lock_path.read_text(encoding="utf-8"))
    packages = data.get("packages", {})
    items: list[dict[str, str]] = []
    for key, info in packages.items():
        if not key or not isinstance(info, dict):
            continue
        name = key.removeprefix("node_modules/")
        version = str(info.get("version", "unknown"))
        license_name = str(info.get("license", "UNKNOWN"))
        items.append({"ecosystem": "npm", "name": name, "version": version, "license": license_name})
    items.sort(key=lambda row: (row["name"].lower(), row["version"]))
    return items


def render_markdown(items: list[dict[str, str]]) -> str:
    lines = ["# Third-Party License Inventory", "", "| Ecosystem | Package | Version | License |", "|---|---|---|---|"]
    for row in items:
        lines.append(f"| {row['ecosystem']} | {row['name']} | {row['version']} | {row['license']} |")
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="List Python and frontend package licenses.")
    parser.add_argument("--format", choices=("json", "markdown"), default="json")
    args = parser.parse_args()

    items = [*python_packages(), *frontend_packages(REPO / "frontend" / "package-lock.json")]
    if args.format == "markdown":
        print(render_markdown(items), end="")
    else:
        print(json.dumps({"count": len(items), "packages": items}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
