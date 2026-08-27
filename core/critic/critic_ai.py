"""Module 2.1 -- deterministic pre-simulation candidate screening.

The critic only performs cheap pre-simulation checks.  Statistical
validation and simulation scheduling deliberately remain outside this module.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Iterable, Optional

try:
    from ..mining.duplicate_detector import MiningDuplicateDetector
    from memory_bank.ingest_api import MemoryBankWriter
    from rule_book.rule_engine import RuleVerdict
except ImportError:
    from ..mining.duplicate_detector import MiningDuplicateDetector
    from ...memory_bank.ingest_api import MemoryBankWriter
    from ...rule_book.rule_engine import RuleVerdict


@dataclass(frozen=True)
class AgentVerdictEnvelope:
    """Serialized into the real TrialRecord ``critic_verdict`` dict."""

    agent_name: str
    agent_version: str
    target_trial_id: str
    verdict: str
    score: float
    confidence: float
    reasoning: str
    model: str
    prompt: str
    timestamp: str
    verdict_payload: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class CriticAI:
    """Screen expressions and persist the result through Memory Bank 1.2."""

    def __init__(
        self,
        duplicate_detector: Optional[MiningDuplicateDetector] = None,
        writer: Optional[MemoryBankWriter] = None,
        *,
        agent_version: str = "2.1.0",
        model: str = "deterministic-critic",
    ) -> None:
        self.duplicate_detector = duplicate_detector or MiningDuplicateDetector()
        self.writer = writer or MemoryBankWriter()
        self.agent_version = agent_version
        self.model = model

    @staticmethod
    def _is_trivial(expression: str) -> bool:
        normalized = "".join(expression.lower().split())
        if not normalized:
            return True
        # A bare field or a single unary transform is not a meaningful alpha.
        operators = ("rank(", "ts_rank(", "zscore(", "scale(", "log(", "abs(")
        return normalized.isidentifier() or not any(op in normalized for op in operators) and normalized.count("(") == 0

    def evaluate(
        self,
        candidate_expression: str,
        rule_verdicts: Iterable[RuleVerdict],
        *,
        target_trial_id: str,
        region: Optional[str] = None,
        prompt: str = "pre-simulation screening",
    ) -> AgentVerdictEnvelope:
        if not isinstance(candidate_expression, str) or not candidate_expression.strip():
            raise ValueError("candidate_expression must be a non-empty string")

        reasons: list[str] = []
        if self._is_trivial(candidate_expression):
            reasons.append("trivial expression")
        duplicate, duplicate_reason = self.duplicate_detector.is_duplicate(candidate_expression, region)
        if duplicate:
            reasons.append(f"duplicate or near-duplicate: {duplicate_reason or 'detector match'}")

        rules = list(rule_verdicts)
        failures = [v for v in rules if v.verdict == "fail"]
        warnings = [v for v in rules if v.verdict == "warn"]
        if failures:
            reasons.append("rule violation: " + "; ".join(v.reasoning for v in failures))
        if warnings:
            reasons.append("rule warning: " + "; ".join(v.reasoning for v in warnings))

        blocked = bool(reasons) and (self._is_trivial(candidate_expression) or duplicate or bool(failures))
        verdict = "fail" if blocked else "pass"
        envelope = AgentVerdictEnvelope(
            agent_name="critic_ai",
            agent_version=self.agent_version,
            target_trial_id=target_trial_id,
            verdict=verdict,
            score=0.0 if blocked else 1.0,
            confidence=1.0,
            reasoning="; ".join(reasons) if reasons else "Passed triviality, duplicate, and rule screening.",
            model=self.model,
            prompt=prompt,
            timestamp=datetime.now(timezone.utc).isoformat(),
        )
        self.writer.log_trial({"critic_verdict": envelope.to_dict()}, trial_id=target_trial_id)
        return envelope
