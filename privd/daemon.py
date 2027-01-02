"""pai-privd core dispatcher (M3.6): stdlib-only privileged operation gatekeeper.

Every request must carry a closed operation name, strictly validated arguments, and an approval proof bound to the
exact SHA-256 canonical operation hash. ``pai-privd`` recomputes the hash itself and refuses anything mismatched,
expired, consumed, or outside its fixed allowlists.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

# Strict allowlists: no arbitrary shell commands, no arbitrary package flags, no arbitrary services.
PACKAGE_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9+.-]{0,63}$")
ALLOWED_SERVICES = frozenset({"pai-backend", "pai-llm", "pai-models", "pai-download"})
ALLOWED_OPS = frozenset({"pkg.install", "pkg.remove", "pkg.update", "service.restart"})


def canonical_priv_hash(op: str, args: Mapping[str, Any]) -> str:
    payload = json.dumps({"op": op, "args": dict(args)}, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(payload.encode()).hexdigest()


class PrivdError(Exception):
    def __init__(self, reason: str, detail: str) -> None:
        super().__init__(detail)
        self.reason = reason
        self.detail = detail


@dataclass(frozen=True, slots=True)
class ApprovalTicket:
    """Self-contained approval proof signed by the guard with a shared secret key."""

    approval_id: str
    op: str
    operation_hash: str
    level: int
    expires_at_ms: int
    signature: str


def sign_ticket(
    secret: bytes,
    *,
    approval_id: str,
    op: str,
    operation_hash: str,
    level: int,
    expires_at_ms: int,
) -> ApprovalTicket:
    body = json.dumps(
        {
            "approval_id": approval_id,
            "op": op,
            "operation_hash": operation_hash,
            "level": level,
            "expires_at_ms": expires_at_ms,
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    )
    sig = hmac.new(secret, body.encode(), hashlib.sha256).hexdigest()
    return ApprovalTicket(
        approval_id=approval_id,
        op=op,
        operation_hash=operation_hash,
        level=level,
        expires_at_ms=expires_at_ms,
        signature=sig,
    )


def _validate_package(value: Any) -> str:
    if not isinstance(value, str) or not PACKAGE_NAME_RE.fullmatch(value):
        raise PrivdError("invalid-package", "Package name is not valid.")
    return value


def _validate_service(value: Any) -> str:
    if not isinstance(value, str) or value not in ALLOWED_SERVICES:
        raise PrivdError("forbidden-service", "That service is not on the allowlist.")
    return value


CommandRunner = Callable[[tuple[str, ...]], tuple[int, str]]


@dataclass(frozen=True, slots=True)
class PrivdResult:
    op: str
    ok: bool
    verified: bool
    detail: str
    network_window_used: bool = False


class PrivdDispatcher:
    """Validates, verifies approval HMACs, replays-guards, runs allowlisted commands, and verifies outcomes."""

    def __init__(
        self,
        secret: bytes,
        runner: CommandRunner,
        *,
        clock_ms: Callable[[], int],
    ) -> None:
        if len(secret) < 16:
            raise ValueError("secret must be at least 16 bytes")
        self._secret = secret
        self._runner = runner
        self._clock_ms = clock_ms
        self._consumed: set[str] = set()

    def _validate_request(self, op: Any, args: Any) -> tuple[str, dict[str, Any]]:
        if not isinstance(op, str) or op not in ALLOWED_OPS:
            raise PrivdError("unknown-op", "That operation is not allowed.")
        if not isinstance(args, Mapping):
            raise PrivdError("invalid-args", "Arguments must be an object.")
        if op in {"pkg.install", "pkg.remove"}:
            if set(args.keys()) != {"package"}:
                raise PrivdError("invalid-args", "Only 'package' is accepted.")
            return op, {"package": _validate_package(args["package"])}
        if op == "pkg.update":
            if args:
                raise PrivdError("invalid-args", "pkg.update takes no arguments.")
            return op, {}
        # service.restart
        if set(args.keys()) != {"service"}:
            raise PrivdError("invalid-args", "Only 'service' is accepted.")
        return op, {"service": _validate_service(args["service"])}

    def _verify_ticket(self, op: str, clean_args: Mapping[str, Any], ticket: ApprovalTicket | None) -> None:
        if ticket is None:
            raise PrivdError("approval-required", "An approval ticket is required for privileged operations.")
        if not isinstance(ticket, ApprovalTicket):
            raise PrivdError("invalid-ticket", "Malformed approval ticket.")
        if ticket.approval_id in self._consumed:
            raise PrivdError("ticket-reused", "That approval ticket was already used.")
        if self._clock_ms() >= ticket.expires_at_ms:
            raise PrivdError("ticket-expired", "That approval ticket has expired.")
        if ticket.level < 3:
            raise PrivdError("level-too-low", "Privileged operations require level 3 or higher approval.")
        expected_hash = canonical_priv_hash(op, clean_args)
        if ticket.op != op or not hmac.compare_digest(ticket.operation_hash, expected_hash):
            raise PrivdError("hash-mismatch", "Approval ticket does not match this exact operation.")
        expected = sign_ticket(
            self._secret,
            approval_id=ticket.approval_id,
            op=ticket.op,
            operation_hash=ticket.operation_hash,
            level=ticket.level,
            expires_at_ms=ticket.expires_at_ms,
        )
        if not hmac.compare_digest(ticket.signature, expected.signature):
            raise PrivdError("bad-signature", "Approval ticket signature is invalid.")
        self._consumed.add(ticket.approval_id)

    def dispatch(self, op: Any, args: Any, ticket: ApprovalTicket | None) -> PrivdResult:
        clean_op, clean_args = self._validate_request(op, args)
        self._verify_ticket(clean_op, clean_args, ticket)

        if clean_op == "pkg.install":
            pkg = str(clean_args["package"])
            code, _ = self._runner(("apt-get", "install", "-y", "--", pkg))
            if code != 0:
                return PrivdResult(
                    clean_op, ok=False, verified=False, detail=f"Install failed for {pkg}.", network_window_used=True
                )
            vcode, vout = self._runner(("dpkg-query", "-W", "-f=${Status}", pkg))
            verified = vcode == 0 and "install ok installed" in vout
            return PrivdResult(
                clean_op,
                ok=verified,
                verified=verified,
                detail=f"{pkg} installed and verified." if verified else f"{pkg} install could not be verified.",
                network_window_used=True,
            )

        if clean_op == "pkg.remove":
            pkg = str(clean_args["package"])
            code, _ = self._runner(("apt-get", "remove", "-y", "--", pkg))
            if code != 0:
                return PrivdResult(clean_op, ok=False, verified=False, detail=f"Removal failed for {pkg}.")
            vcode, vout = self._runner(("dpkg-query", "-W", "-f=${Status}", pkg))
            verified = vcode != 0 or "install ok installed" not in vout
            return PrivdResult(
                clean_op,
                ok=verified,
                verified=verified,
                detail=f"{pkg} removed and verified." if verified else f"{pkg} removal could not be verified.",
            )

        if clean_op == "pkg.update":
            code, _ = self._runner(("apt-get", "update"))
            ok = code == 0
            return PrivdResult(
                clean_op,
                ok=ok,
                verified=ok,
                detail="Package index updated." if ok else "Package index update failed.",
                network_window_used=True,
            )

        # service.restart
        svc = str(clean_args["service"])
        code, _ = self._runner(("systemctl", "restart", svc))
        if code != 0:
            return PrivdResult(clean_op, ok=False, verified=False, detail=f"Restart failed for {svc}.")
        vcode, vout = self._runner(("systemctl", "is-active", svc))
        verified = vcode == 0 and vout.strip() == "active"
        return PrivdResult(
            clean_op,
            ok=verified,
            verified=verified,
            detail=f"{svc} restarted and active." if verified else f"{svc} is not active after restart.",
        )
