"""Per-account outbound network policy & allowlist manager (M5.3).

Default-deny: nothing is allowed unless explicitly granted for ``once``, ``session``, or ``always``.
Every grant, consumption, and revocation is recorded in the hash-chained ``security_events`` audit log.
"""

from __future__ import annotations

import json
import re
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from backend.core.ids import new_id
from backend.database import migrate
from backend.security.audit import AuditLog

NETWORK_SETTING_KEY = "network_policy"
ALLOWED_ACCOUNTS = frozenset({"pai-download", "pai-privd", "pai-browser", "pai-llm", "pai-backend"})
_HOST_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*$")

Duration = Literal["once", "session", "always"]


def _now_ms() -> int:
    return time.time_ns() // 1_000_000


class NetworkPolicyError(Exception):
    def __init__(self, reason: str, detail: str) -> None:
        super().__init__(detail)
        self.reason = reason
        self.detail = detail


@dataclass(frozen=True, slots=True)
class NetworkRule:
    id: str
    account: str
    host: str
    duration: Duration
    created_at: int
    used: bool = False


class NetworkPolicy:
    """Stores per-account outbound host rules and answers allow/deny checks."""

    def __init__(self, database: Path, *, clock: Callable[[], int] = _now_ms) -> None:
        self._database = database
        self._clock = clock
        self._audit = AuditLog(database, clock=clock)
        self._session_rules: dict[str, NetworkRule] = {}

    def _connect(self) -> sqlite3.Connection:
        return migrate.connect(self._database)

    def _read_persistent(self, conn: sqlite3.Connection) -> list[NetworkRule]:
        row = conn.execute(
            "SELECT value_json FROM app_settings WHERE user_id IS NULL AND key = ?",
            (NETWORK_SETTING_KEY,),
        ).fetchone()
        if row is None:
            return []
        raw = json.loads(str(row[0]))
        if not isinstance(raw, list):
            return []
        return [
            NetworkRule(
                id=str(item["id"]),
                account=str(item["account"]),
                host=str(item["host"]),
                duration=item["duration"],
                created_at=int(item["created_at"]),
                used=bool(item.get("used", False)),
            )
            for item in raw
        ]

    def _write_persistent(self, conn: sqlite3.Connection, rules: list[NetworkRule]) -> None:
        now = self._clock()
        payload = json.dumps(
            [
                {
                    "id": r.id,
                    "account": r.account,
                    "host": r.host,
                    "duration": r.duration,
                    "created_at": r.created_at,
                    "used": r.used,
                }
                for r in rules
            ],
            sort_keys=True,
            separators=(",", ":"),
        )
        existing = conn.execute(
            "SELECT id FROM app_settings WHERE user_id IS NULL AND key = ?",
            (NETWORK_SETTING_KEY,),
        ).fetchone()
        if existing is None:
            conn.execute(
                "INSERT INTO app_settings (user_id, key, value_json, updated_at) VALUES (NULL, ?, ?, ?)",
                (NETWORK_SETTING_KEY, payload, now),
            )
        else:
            conn.execute(
                "UPDATE app_settings SET value_json = ?, updated_at = ? WHERE id = ?",
                (payload, now, int(existing[0])),
            )

    def list_rules(self) -> list[NetworkRule]:
        conn = self._connect()
        try:
            persistent = self._read_persistent(conn)
        finally:
            conn.close()
        return sorted([*persistent, *self._session_rules.values()], key=lambda r: r.created_at, reverse=True)

    def allow(self, *, account: str, host: str, duration: Duration) -> NetworkRule:
        clean_host = host.strip().lower().rstrip(".")
        if account not in ALLOWED_ACCOUNTS:
            raise NetworkPolicyError("unknown-account", "That service account is not recognized.")
        if account == "pai-llm":
            raise NetworkPolicyError("forbidden-account", "The local AI engine is never allowed network access.")
        if not clean_host or not _HOST_RE.fullmatch(clean_host):
            raise NetworkPolicyError("invalid-host", "Enter a valid host name (e.g. huggingface.co).")
        if duration not in {"once", "session", "always"}:
            raise NetworkPolicyError("invalid-duration", "Duration must be once, session, or always.")

        rule = NetworkRule(
            id=new_id(),
            account=account,
            host=clean_host,
            duration=duration,
            created_at=self._clock(),
            used=False,
        )
        if duration == "session":
            self._session_rules[rule.id] = rule
        else:
            conn = self._connect()
            try:
                rules = self._read_persistent(conn)
                rules.append(rule)
                self._write_persistent(conn, rules)
                conn.commit()
            finally:
                conn.close()
        self._audit.record(
            category="network",
            severity="notice",
            actor="user",
            action="allow",
            subject=f"{account}:{clean_host}",
            details={"duration": duration, "rule_id": rule.id},
        )
        return rule

    def revoke(self, rule_id: str) -> bool:
        removed: NetworkRule | None = self._session_rules.pop(rule_id, None)
        if removed is None:
            conn = self._connect()
            try:
                rules = self._read_persistent(conn)
                kept = [r for r in rules if r.id != rule_id]
                if len(kept) != len(rules):
                    removed = next(r for r in rules if r.id == rule_id)
                    self._write_persistent(conn, kept)
                    conn.commit()
            finally:
                conn.close()
        if removed is None:
            return False
        self._audit.record(
            category="network",
            severity="notice",
            actor="user",
            action="revoke",
            subject=f"{removed.account}:{removed.host}",
            details={"rule_id": rule_id},
        )
        return True

    def check_and_consume(self, *, account: str, host: str) -> bool:
        """Return True only when an active rule permits ``account`` -> ``host`` (consumes ``once`` rules)."""
        clean_host = host.strip().lower().rstrip(".")
        if account == "pai-llm":
            return False
        for rule in self._session_rules.values():
            if rule.account == account and rule.host == clean_host:
                return True
        conn = self._connect()
        try:
            rules = self._read_persistent(conn)
            for idx, rule in enumerate(rules):
                if rule.account == account and rule.host == clean_host and not rule.used:
                    if rule.duration == "once":
                        rules[idx] = NetworkRule(
                            id=rule.id,
                            account=rule.account,
                            host=rule.host,
                            duration=rule.duration,
                            created_at=rule.created_at,
                            used=True,
                        )
                        self._write_persistent(conn, rules)
                        conn.commit()
                        self._audit.record(
                            category="network",
                            severity="info",
                            actor=account,
                            action="consume_once",
                            subject=f"{account}:{clean_host}",
                            details={"rule_id": rule.id},
                        )
                    return True
            return False
        finally:
            conn.close()

    def dns_allowed(self, *, account: str, host: str) -> bool:
        """Names may be looked up only for hosts the account is currently allowed to reach."""
        clean_host = host.strip().lower().rstrip(".")
        if account == "pai-llm":
            return False
        return any(r.account == account and r.host == clean_host and not r.used for r in self.list_rules())
