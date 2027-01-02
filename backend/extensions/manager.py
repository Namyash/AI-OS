"""Signed, permission-scoped extensions manager (M6.6).

Every extension must declare its exact capabilities in a manifest and carry a valid signature.
Any runtime request for a capability outside the declared manifest is denied fail-closed.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict, Field

EXT_NAME_RE = re.compile(r"^[a-z][a-z0-9-]{1,47}$")
ALLOWED_EXT_CAPABILITIES = frozenset({"fs.read", "fs.write", "sys.read", "memory.read", "tasks.read", "notify"})


class ExtensionManifest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str = Field(pattern=EXT_NAME_RE.pattern)
    version: str = Field(min_length=1, max_length=32)
    description: str = Field(min_length=1, max_length=300)
    capabilities: tuple[str, ...] = ()
    entrypoint: str = Field(min_length=1, max_length=128)


def canonical_manifest_bytes(manifest: ExtensionManifest) -> bytes:
    return json.dumps(
        manifest.model_dump(mode="json"), sort_keys=True, separators=(",", ":"), ensure_ascii=True
    ).encode()


def sign_manifest(secret: bytes, manifest: ExtensionManifest) -> str:
    return hmac.new(secret, canonical_manifest_bytes(manifest), hashlib.sha256).hexdigest()


class ExtensionError(Exception):
    def __init__(self, reason: str, detail: str) -> None:
        super().__init__(detail)
        self.reason = reason
        self.detail = detail


@dataclass(slots=True)
class InstalledExtension:
    manifest: ExtensionManifest
    signature: str
    enabled: bool = True


class ExtensionManager:
    """Install, verify signatures, enable/disable, remove, and enforce declared capabilities."""

    def __init__(self, signing_secret: bytes) -> None:
        if len(signing_secret) < 16:
            raise ValueError("signing_secret must be at least 16 bytes")
        self._secret = signing_secret
        self._installed: dict[str, InstalledExtension] = {}

    def install(self, manifest: ExtensionManifest, signature: str) -> InstalledExtension:
        for cap in manifest.capabilities:
            if cap not in ALLOWED_EXT_CAPABILITIES:
                raise ExtensionError("unknown-capability", f"Capability '{cap}' is not allowed for extensions.")
        expected = sign_manifest(self._secret, manifest)
        if not hmac.compare_digest(signature, expected):
            raise ExtensionError("bad-signature", "Extension signature verification failed.")
        ext = InstalledExtension(manifest=manifest, signature=signature, enabled=True)
        self._installed[manifest.name] = ext
        return ext

    def set_enabled(self, name: str, enabled: bool) -> InstalledExtension:
        ext = self._installed.get(name)
        if ext is None:
            raise ExtensionError("not-found", f"Extension '{name}' is not installed.")
        ext.enabled = enabled
        return ext

    def remove(self, name: str) -> bool:
        return self._installed.pop(name, None) is not None

    def list_extensions(self) -> list[InstalledExtension]:
        return [self._installed[name] for name in sorted(self._installed)]

    def authorize(self, name: str, capability: str) -> bool:
        """Return True only if the extension is installed, enabled, and explicitly declared ``capability``."""
        ext = self._installed.get(name)
        if ext is None or not ext.enabled:
            return False
        return capability in ext.manifest.capabilities
