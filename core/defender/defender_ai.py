"""Module 2.2 -- Defender AI orchestrator."""
from __future__ import annotations
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any, Iterable, Sequence
try:
    from memory_bank.ingest_api import MemoryBankWriter
except ImportError:
    from ...memory_bank.ingest_api import MemoryBankWriter
from .contracts import DefenderSubCheck, SubCheckResult

@dataclass(frozen=True)
class DefenderVerdict:
    target_trial_id: str
    probability_of_real: float
    reasoning: str
    hardened_variant: str | None
    subcheck_results: tuple[dict[str, Any], ...]
    agent_name: str = "defender_ai"
    agent_version: str = "2.2.0"
    timestamp: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

class DefenderAI:
    """Invoke six injected checks, aggregate, explain, and persist."""
    def __init__(self, subchecks: Sequence[DefenderSubCheck], writer: MemoryBankWriter, *, agent_version: str = "2.2.0") -> None:
        if len(subchecks) != 6:
            raise ValueError(f"Defender requires exactly six sub-checks (2.3-2.8), got {len(subchecks)}")
        self.subchecks = tuple(subchecks)
        self.writer = writer
        self.agent_version = agent_version

    def evaluate(self, simulation_result: Any, *, target_trial_id: str) -> DefenderVerdict:
        results = tuple(check.evaluate(simulation_result) for check in self.subchecks)
        if any(not isinstance(result, SubCheckResult) for result in results):
            raise TypeError("every Defender sub-check must return SubCheckResult")
        score = sum(result.probability_of_real for result in results) / len(results)
        reasoning = " ".join(f"{result.check_name}: {result.reasoning}" for result in results)
        suggestions = []
        for result in results:
            suggestion = result.hardened_variant_suggestion
            if suggestion and suggestion not in suggestions:
                suggestions.append(suggestion)
        verdict = DefenderVerdict(
            target_trial_id=target_trial_id, probability_of_real=score,
            reasoning=reasoning, hardened_variant="; ".join(suggestions) or None,
            subcheck_results=tuple(asdict(result) for result in results),
            agent_version=self.agent_version, timestamp=datetime.now(timezone.utc).isoformat(),
        )
        self.writer.log_trial({"defender_verdict": verdict.to_dict()}, trial_id=target_trial_id)
        return verdict
