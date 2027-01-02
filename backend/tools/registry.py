"""Registry for all AI tools: unknown tools, duplicate names, and extra fields are refused (M3.1)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from pydantic import ValidationError

from backend.tools.contract import Tool, ToolError, ToolInput


class ToolRegistry:
    """Closed set of validated tools."""

    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}

    def register(self, tool: Tool) -> None:
        if tool.name in self._tools:
            raise ValueError(f"Tool already registered: {tool.name}")
        if tool.input_model.model_config.get("extra") != "forbid":
            raise ValueError(f"Tool {tool.name} input_model must set extra='forbid'")
        self._tools[tool.name] = tool

    def get(self, name: str) -> Tool:
        tool = self._tools.get(name)
        if tool is None:
            raise ToolError("unknown-tool", f"Unknown tool: {name}")
        return tool

    def names(self) -> tuple[str, ...]:
        return tuple(sorted(self._tools))

    def all(self) -> tuple[Tool, ...]:
        return tuple(self._tools[name] for name in self.names())

    def validate_args(self, name: str, raw_args: Mapping[str, Any]) -> tuple[Tool, ToolInput]:
        tool = self.get(name)
        try:
            parsed = tool.input_model.model_validate(dict(raw_args))
        except ValidationError as exc:
            raise ToolError("invalid-args", f"Invalid arguments for {name}.") from exc
        return tool, parsed

    def schemas(self) -> list[dict[str, Any]]:
        """JSON schemas for every registered tool (for structured planning in M3.4)."""
        return [
            {
                "name": tool.name,
                "version": tool.version,
                "capability": tool.capability,
                "description": tool.description,
                "max_level": tool.max_level,
                "idempotent": tool.idempotent,
                "input_schema": tool.input_model.model_json_schema(),
            }
            for tool in self.all()
        ]
