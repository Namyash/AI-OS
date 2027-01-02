"""The strict contract every AI tool must obey (M3.1)."""

from __future__ import annotations

import hashlib
import json
from abc import ABC, abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

PermissionLevel = Literal[1, 2, 3, 4]


def canonical_json(data: Mapping[str, Any]) -> str:
    """Deterministic JSON representation used for hashing operations and audit events."""
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def canonical_operation_hash(tool_name: str, tool_version: str, args: Mapping[str, Any]) -> str:
    """SHA-256 hex fingerprint binding an approval to one exact tool, version, and argument set."""
    payload = canonical_json({"tool": tool_name, "version": tool_version, "args": dict(args)})
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class ToolInput(BaseModel):
    """Base model for tool inputs: unknown fields are always rejected."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class ToolOutput(BaseModel):
    """Base model for tool outputs."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class Preview(BaseModel):
    """Human-readable preview of what a tool call would do, produced without side effects."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    summary: str = Field(min_length=1, max_length=300)
    targets: tuple[str, ...] = ()
    effects: tuple[str, ...] = ()
    reversible: bool = True
    rollback_hint: str | None = None


class Verification(BaseModel):
    """Result of re-observing the world after a tool executed."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    ok: bool
    detail: str = Field(min_length=1, max_length=300)


@dataclass(frozen=True, slots=True)
class ToolContext:
    """Runtime boundaries passed to every tool execution."""

    allowed_roots: tuple[Path, ...]
    max_output_bytes: int = 64 * 1024
    max_entries: int = 500
    max_scan_files: int = 2_000


class ToolError(Exception):
    """A safe, user-facing refusal or failure from a tool."""

    def __init__(self, reason: str, detail: str) -> None:
        super().__init__(detail)
        self.reason = reason
        self.detail = detail


class Tool(ABC):
    """Abstract base class for every typed tool."""

    name: str
    version: str
    capability: str
    description: str
    max_level: PermissionLevel
    idempotent: bool = False
    input_model: type[ToolInput]
    output_model: type[ToolOutput]

    @abstractmethod
    def level(self, args: ToolInput) -> PermissionLevel:
        """Deterministic permission level (1..4) for this call."""

    @abstractmethod
    def scope(self, args: ToolInput, ctx: ToolContext) -> str:
        """Scope string checked against ``user_permissions``."""

    @abstractmethod
    def preview(self, args: ToolInput, ctx: ToolContext) -> Preview:
        """Describe exact effects without modifying anything."""

    @abstractmethod
    def execute(self, args: ToolInput, ctx: ToolContext) -> ToolOutput:
        """Perform the tool operation within ``ctx`` bounds."""

    @abstractmethod
    def verify(self, args: ToolInput, output: ToolOutput, ctx: ToolContext) -> Verification:
        """Re-observe the world and confirm the outcome."""

    def rollback_hint(self, args: ToolInput, output: ToolOutput) -> str | None:
        return None
