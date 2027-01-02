"""Release checksum generator and verifier (M7.8)."""

from __future__ import annotations

import argparse
import hashlib
from pathlib import Path


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(64 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def write_checksum_file(artifact: Path) -> Path:
    digest = sha256_file(artifact)
    out = artifact.with_suffix(artifact.suffix + ".sha256")
    out.write_text(f"{digest}  {artifact.name}\n", encoding="ascii")
    return out


def verify_checksum_file(artifact: Path, checksum_file: Path) -> bool:
    expected_line = checksum_file.read_text(encoding="ascii").strip()
    if not expected_line:
        return False
    expected_hash = expected_line.split()[0].lower()
    return sha256_file(artifact).lower() == expected_hash


def main() -> int:
    parser = argparse.ArgumentParser(description="Create or verify SHA-256 release checksums.")
    sub = parser.add_subparsers(dest="cmd", required=True)
    create = sub.add_parser("create")
    create.add_argument("artifact", type=Path)
    verify = sub.add_parser("verify")
    verify.add_argument("artifact", type=Path)
    verify.add_argument("checksum", type=Path)
    args = parser.parse_args()

    if args.cmd == "create":
        out = write_checksum_file(args.artifact)
        print(f"Wrote {out}")
        return 0
    ok = verify_checksum_file(args.artifact, args.checksum)
    print("OK" if ok else "MISMATCH")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
