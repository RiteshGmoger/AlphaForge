"""Replaceable interfaces for Defender sub-checks 2.3-2.8."""
from __future__ import annotations
from dataclasses import dataclass, field
from typing import Any, Mapping, Protocol

@dataclass(frozen=True)
class SubCheckResult:
    """One sub-check output; statistical meaning belongs to that sub-check."""
    check_name: str
    probability_of_real: float
    reasoning: str
    hardened_variant_suggestion: str | None = None
    details: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not 0.0 <= self.probability_of_real <= 1.0:
            raise ValueError("probability_of_real must be between 0 and 1")
        if not self.check_name.strip():
            raise ValueError("check_name must be non-empty")

class DefenderSubCheck(Protocol):
    check_name: str
    def evaluate(self, simulation_result: Any) -> SubCheckResult: ...
