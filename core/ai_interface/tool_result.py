"""Uniform result envelope for the bounded AI surface."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class ToolResult:
    tool: str
    ok: bool
    data: Any | None = None
    citations: tuple[str, ...] = ()
    packet_hash: str | None = None
    error_code: str | None = None
    provider: str | None = None
    model: str | None = None
    latency_ms: int | None = None

    @classmethod
    def denied(cls, tool: str, reason: str = "tool is denied") -> "ToolResult":
        return cls(tool=tool, ok=False, data={"reason": reason}, error_code="TOOL_DENIED")

    @classmethod
    def invalid(cls, tool: str, reason: str, *, citation: str | None = None) -> "ToolResult":
        return cls(tool=tool, ok=False, data={"reason": reason}, citations=(citation,) if citation else (), error_code="PRECONDITION_FAILED")
