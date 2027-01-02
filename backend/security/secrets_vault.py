"""Encrypted secrets vault (M5.2): AI sees names only; values go only to approved tools.

Uses Python stdlib only (HKDF-style SHA-256 key derivation + SHA-256 CTR stream + HMAC-SHA256 encrypt-then-MAC).
Must NOT import ``backend.llm``, ``backend.agents``, or ``model_runtime``.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from backend.database import migrate
from backend.security.audit import AuditLog

VAULT_SETTING_KEY = "secrets_vault"
SECRET_NAME_RE = re.compile(r"^[a-z][a-z0-9_.-]{0,63}$")
_NONCE_BYTES = 16
_TAG_BYTES = 32
_KEY_BYTES = 32


def _now_ms() -> int:
    return time.time_ns() // 1_000_000


def _derive_subkeys(master_key: bytes, salt: bytes) -> tuple[bytes, bytes]:
    enc_key = hmac.new(master_key, b"enc:" + salt, hashlib.sha256).digest()
    mac_key = hmac.new(master_key, b"mac:" + salt, hashlib.sha256).digest()
    return enc_key, mac_key


def _keystream(enc_key: bytes, nonce: bytes, length: int) -> bytes:
    out = bytearray()
    counter = 0
    while len(out) < length:
        block = hmac.new(enc_key, nonce + counter.to_bytes(8, "big"), hashlib.sha256).digest()
        out.extend(block)
        counter += 1
    return bytes(out[:length])


def _encrypt(master_key: bytes, name: str, plaintext: str) -> str:
    salt = secrets.token_bytes(_NONCE_BYTES)
    nonce = secrets.token_bytes(_NONCE_BYTES)
    enc_key, mac_key = _derive_subkeys(master_key, salt)
    raw = plaintext.encode("utf-8")
    stream = _keystream(enc_key, nonce, len(raw))
    ct = bytes(a ^ b for a, b in zip(raw, stream, strict=True))
    aad = name.encode("ascii")
    tag = hmac.new(mac_key, aad + b"|" + salt + nonce + ct, hashlib.sha256).digest()
    return (salt + nonce + tag + ct).hex()


def _decrypt(master_key: bytes, name: str, blob_hex: str) -> str:
    blob = bytes.fromhex(blob_hex)
    header = _NONCE_BYTES + _NONCE_BYTES + _TAG_BYTES
    if len(blob) < header:
        raise VaultError("corrupt-entry", "Stored secret could not be verified.")
    salt = blob[:_NONCE_BYTES]
    nonce = blob[_NONCE_BYTES : _NONCE_BYTES * 2]
    tag = blob[_NONCE_BYTES * 2 : header]
    ct = blob[header:]
    enc_key, mac_key = _derive_subkeys(master_key, salt)
    aad = name.encode("ascii")
    expected = hmac.new(mac_key, aad + b"|" + salt + nonce + ct, hashlib.sha256).digest()
    if not hmac.compare_digest(tag, expected):
        raise VaultError("tampered-entry", "Stored secret failed integrity verification.")
    stream = _keystream(enc_key, nonce, len(ct))
    raw = bytes(a ^ b for a, b in zip(ct, stream, strict=True))
    return raw.decode("utf-8")


def load_or_create_master_key(key_path: Path) -> bytes:
    if key_path.is_file():
        data = bytes.fromhex(key_path.read_text(encoding="ascii").strip())
        if len(data) != _KEY_BYTES:
            raise VaultError("bad-key", "Vault master key has invalid length.")
        return data
    key_path.parent.mkdir(parents=True, exist_ok=True)
    key = secrets.token_bytes(_KEY_BYTES)
    key_path.write_text(key.hex(), encoding="ascii")
    if os.name == "posix":
        os.chmod(key_path, 0o600)
    return key


class VaultError(Exception):
    def __init__(self, reason: str, detail: str) -> None:
        super().__init__(detail)
        self.reason = reason
        self.detail = detail


@dataclass(frozen=True, slots=True)
class SecretMetadata:
    name: str
    updated_at: int


class SecretsVault:
    """Encrypted key-value store keeping secret values hidden from the AI and logs."""

    def __init__(
        self,
        database: Path,
        key_path: Path,
        *,
        clock: Callable[[], int] = _now_ms,
    ) -> None:
        self._database = database
        self._key_path = key_path
        self._clock = clock
        self._audit = AuditLog(database, clock=clock)

    def _connect(self) -> sqlite3.Connection:
        return migrate.connect(self._database)

    def _key(self) -> bytes:
        return load_or_create_master_key(self._key_path)

    def _read_map(self, conn: sqlite3.Connection) -> dict[str, dict[str, object]]:
        row = conn.execute(
            "SELECT value_json FROM app_settings WHERE user_id IS NULL AND key = ?",
            (VAULT_SETTING_KEY,),
        ).fetchone()
        if row is None:
            return {}
        data = json.loads(str(row[0]))
        return data if isinstance(data, dict) else {}

    def _write_map(self, conn: sqlite3.Connection, entries: dict[str, dict[str, object]]) -> None:
        now = self._clock()
        payload = json.dumps(entries, sort_keys=True, separators=(",", ":"))
        existing = conn.execute(
            "SELECT id FROM app_settings WHERE user_id IS NULL AND key = ?",
            (VAULT_SETTING_KEY,),
        ).fetchone()
        if existing is None:
            conn.execute(
                "INSERT INTO app_settings (user_id, key, value_json, updated_at) VALUES (NULL, ?, ?, ?)",
                (VAULT_SETTING_KEY, payload, now),
            )
        else:
            conn.execute(
                "UPDATE app_settings SET value_json = ?, updated_at = ? WHERE id = ?",
                (payload, now, int(existing[0])),
            )

    def _validate_name(self, name: str) -> str:
        if not isinstance(name, str) or not SECRET_NAME_RE.fullmatch(name):
            raise VaultError(
                "invalid-name",
                "Secret name must start with a lowercase letter and use only a-z, 0-9, '.', '_', or '-'.",
            )
        return name

    def list_names(self) -> list[SecretMetadata]:
        """Return names and timestamps only — never secret values."""
        conn = self._connect()
        try:
            entries = self._read_map(conn)
            return sorted(
                (SecretMetadata(name=k, updated_at=int(v["updated_at"])) for k, v in entries.items()),
                key=lambda item: item.name,
            )
        finally:
            conn.close()

    def set_secret(self, name: str, value: str) -> SecretMetadata:
        clean_name = self._validate_name(name)
        if not isinstance(value, str) or not value:
            raise VaultError("empty-value", "Secret value cannot be empty.")
        key = self._key()
        now = self._clock()
        blob = _encrypt(key, clean_name, value)
        conn = self._connect()
        try:
            entries = self._read_map(conn)
            existed = clean_name in entries
            entries[clean_name] = {"blob": blob, "updated_at": now}
            self._write_map(conn, entries)
            conn.commit()
        finally:
            conn.close()
        self._audit.record(
            category="secrets",
            severity="notice",
            actor="user",
            action="replace" if existed else "add",
            subject=clean_name,
        )
        return SecretMetadata(name=clean_name, updated_at=now)

    def delete_secret(self, name: str) -> bool:
        clean_name = self._validate_name(name)
        conn = self._connect()
        try:
            entries = self._read_map(conn)
            if clean_name not in entries:
                return False
            del entries[clean_name]
            self._write_map(conn, entries)
            conn.commit()
        finally:
            conn.close()
        self._audit.record(
            category="secrets",
            severity="notice",
            actor="user",
            action="delete",
            subject=clean_name,
        )
        return True

    def get_for_approved_tool(self, name: str, *, approval_id: str) -> str:
        """Release a secret value only when an approved/consumed approval record exists."""
        clean_name = self._validate_name(name)
        conn = self._connect()
        try:
            arow = conn.execute(
                "SELECT status, expires_at FROM approvals WHERE id = ?",
                (approval_id,),
            ).fetchone()
            if arow is None or str(arow[0]) not in {"approved", "consumed"}:
                raise VaultError("approval-required", "An approved action is required to read this secret.")
            if str(arow[0]) == "approved" and self._clock() >= int(arow[1]):
                raise VaultError("approval-expired", "The approval for reading this secret has expired.")
            entries = self._read_map(conn)
            entry = entries.get(clean_name)
            if entry is None:
                raise VaultError("not-found", "No secret exists with that name.")
            plaintext = _decrypt(self._key(), clean_name, str(entry["blob"]))
        finally:
            conn.close()
        self._audit.record(
            category="secrets",
            severity="notice",
            actor="tool",
            action="read",
            subject=clean_name,
            details={"approval_id": approval_id},
        )
        return plaintext
