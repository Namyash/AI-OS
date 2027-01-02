"""Encrypted backup & restore (M5.4): clean SQLite snapshot + authenticated encrypted tar archive.

Uses Python stdlib only (``sqlite3.Connection.backup``, ``tarfile``, ``hashlib.scrypt``, HMAC-SHA256).
Must NOT import ``backend.llm``, ``backend.agents``, or ``model_runtime``.
"""

from __future__ import annotations

import hashlib
import hmac
import io
import os
import secrets
import sqlite3
import tarfile
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from backend.security.audit import AuditLog

MAGIC = b"PAIBKP01"
MIN_PASSPHRASE_LENGTH = 12
_SALT_BYTES = 16
_NONCE_BYTES = 16
_TAG_BYTES = 32
_SCRYPT_N = 16384
_SCRYPT_R = 8
_SCRYPT_P = 1


def _now_ms() -> int:
    return time.time_ns() // 1_000_000


def _derive_keys(passphrase: str, salt: bytes) -> tuple[bytes, bytes]:
    master = hashlib.scrypt(
        passphrase.encode("utf-8"),
        salt=salt,
        n=_SCRYPT_N,
        r=_SCRYPT_R,
        p=_SCRYPT_P,
        dklen=64,
    )
    return master[:32], master[32:]


def _keystream(enc_key: bytes, nonce: bytes, length: int) -> bytes:
    out = bytearray()
    counter = 0
    while len(out) < length:
        out.extend(hmac.new(enc_key, nonce + counter.to_bytes(8, "big"), hashlib.sha256).digest())
        counter += 1
    return bytes(out[:length])


class BackupError(Exception):
    def __init__(self, reason: str, detail: str) -> None:
        super().__init__(detail)
        self.reason = reason
        self.detail = detail


@dataclass(frozen=True, slots=True)
class BackupSummary:
    archive_path: Path
    file_count: int
    size_bytes: int


def _validate_passphrase(passphrase: str) -> None:
    if not isinstance(passphrase, str) or len(passphrase) < MIN_PASSPHRASE_LENGTH:
        raise BackupError(
            "weak-passphrase",
            f"Backup passphrase must be at least {MIN_PASSPHRASE_LENGTH} characters.",
        )


def _safe_member_path(name: str, target_root: Path) -> Path:
    if not name or name.startswith(("/", "\\")) or "\x00" in name:
        raise BackupError("unsafe-archive", "Archive contains an unsafe path.")
    normalized = name.replace("\\", "/")
    if ".." in normalized.split("/"):
        raise BackupError("unsafe-archive", "Archive contains a path traversal entry.")
    root = Path(os.path.realpath(target_root))
    dest = Path(os.path.realpath(root / normalized))
    if not dest.is_relative_to(root):
        raise BackupError("unsafe-archive", "Archive member escapes destination folder.")
    return dest


def create_backup(
    *,
    database: Path,
    extra_paths: list[Path],
    archive_path: Path,
    passphrase: str,
    clock: Callable[[], int] = _now_ms,
) -> BackupSummary:
    """Create a consistent SQLite snapshot and encrypt it together with ``extra_paths``."""
    _validate_passphrase(passphrase)
    buf = io.BytesIO()
    file_count = 0

    with tempfile.TemporaryDirectory() as tmp_dir, tarfile.open(fileobj=buf, mode="w:gz") as tar:
        if database.is_file():
            snap_path = Path(tmp_dir) / "pai.sqlite3"
            src = sqlite3.connect(database)
            dst = sqlite3.connect(snap_path)
            try:
                src.backup(dst)
            finally:
                dst.close()
                src.close()
            tar.add(snap_path, arcname="database/pai.sqlite3")
            file_count += 1

        for item in extra_paths:
            if item.is_file():
                tar.add(item, arcname=f"files/{item.name}")
                file_count += 1
            elif item.is_dir():
                for root, _dirs, files in os.walk(item, followlinks=False):
                    for fname in sorted(files):
                        fpath = Path(root) / fname
                        if fpath.is_symlink():
                            continue
                        rel = fpath.relative_to(item).as_posix()
                        tar.add(fpath, arcname=f"files/{item.name}/{rel}")
                        file_count += 1

    plaintext = buf.getvalue()
    salt = secrets.token_bytes(_SALT_BYTES)
    nonce = secrets.token_bytes(_NONCE_BYTES)
    enc_key, mac_key = _derive_keys(passphrase, salt)
    stream = _keystream(enc_key, nonce, len(plaintext))
    ciphertext = bytes(a ^ b for a, b in zip(plaintext, stream, strict=True))
    header = MAGIC + salt + nonce
    tag = hmac.new(mac_key, header + ciphertext, hashlib.sha256).digest()
    payload = header + tag + ciphertext

    archive_path.parent.mkdir(parents=True, exist_ok=True)
    archive_path.write_bytes(payload)

    if database.is_file():
        AuditLog(database, clock=clock).record(
            category="backup",
            severity="notice",
            actor="user",
            action="create",
            subject=archive_path.name,
            details={"file_count": file_count, "size_bytes": len(payload)},
        )
    return BackupSummary(archive_path=archive_path, file_count=file_count, size_bytes=len(payload))


def _decrypt_archive(archive_path: Path, passphrase: str) -> bytes:
    if not archive_path.is_file():
        raise BackupError("not-found", "Backup archive does not exist.")
    raw = archive_path.read_bytes()
    header_len = len(MAGIC) + _SALT_BYTES + _NONCE_BYTES
    min_len = header_len + _TAG_BYTES
    if len(raw) < min_len or not raw.startswith(MAGIC):
        raise BackupError("invalid-archive", "That file is not a valid Private AI OS backup.")
    salt = raw[len(MAGIC) : len(MAGIC) + _SALT_BYTES]
    nonce = raw[len(MAGIC) + _SALT_BYTES : header_len]
    tag = raw[header_len : header_len + _TAG_BYTES]
    ciphertext = raw[header_len + _TAG_BYTES :]
    enc_key, mac_key = _derive_keys(passphrase, salt)
    expected = hmac.new(mac_key, raw[:header_len] + ciphertext, hashlib.sha256).digest()
    if not hmac.compare_digest(tag, expected):
        raise BackupError("auth-failed", "Wrong backup passphrase or damaged archive.")
    stream = _keystream(enc_key, nonce, len(ciphertext))
    return bytes(a ^ b for a, b in zip(ciphertext, stream, strict=True))


def list_backup(archive_path: Path, passphrase: str) -> list[str]:
    plaintext = _decrypt_archive(archive_path, passphrase)
    with tarfile.open(fileobj=io.BytesIO(plaintext), mode="r:gz") as tar:
        return [m.name for m in tar.getmembers() if m.isfile()]


def restore_backup(
    *,
    archive_path: Path,
    destination: Path,
    passphrase: str,
    only_member: str | None = None,
) -> list[Path]:
    """Restore all files (or a single named member) into ``destination`` safely."""
    plaintext = _decrypt_archive(archive_path, passphrase)
    destination.mkdir(parents=True, exist_ok=True)
    restored: list[Path] = []
    with tarfile.open(fileobj=io.BytesIO(plaintext), mode="r:gz") as tar:
        for member in tar.getmembers():
            if not member.isfile():
                continue
            if only_member is not None and member.name != only_member:
                continue
            dest = _safe_member_path(member.name, destination)
            extracted = tar.extractfile(member)
            if extracted is None:
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(extracted.read())
            restored.append(dest)
    if only_member is not None and not restored:
        raise BackupError("member-not-found", "That file is not in the backup archive.")
    return restored
