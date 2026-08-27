"""2.14 Pyramid/Expert-aware research prioritization.

This module combines existing 1.7/3.6 evidence with caller-supplied
constraints. It does not generate expressions or allocate simulations.
"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from typing import Any, Mapping, Optional, Sequence

from evolution.advanced_bandits import HypothesisIdea, IdeaPriorityScorer


@dataclass(frozen=True)
class ResearchDirection:
    direction: str
    hypothesis: str
    datasets: tuple[str, ...] = ()
    operators: tuple[str, ...] = ()
    pyramid_gap: Optional[float] = None
    pyramid_source: str = "unavailable"


@dataclass(frozen=True)
class PlannerConfig:
    deadline: Optional[datetime] = None
    now: Optional[datetime] = None
    pyramid_multipliers: Mapping[str, float] = field(default_factory=dict)
    blocked_directions: frozenset[str] = frozenset()


@dataclass(frozen=True)
class PlannerResult:
    direction: str
    rank: int
    priority_score: float
    executable: bool
    reasons: tuple[str, ...]
    idea_priority: Optional[Mapping[str, Any]]
    ledger_evidence: Mapping[str, Any]
    deadline_factor: Optional[float]
    pyramid_factor: Optional[float]
    pyramid_source: str
    rule_status: str
    uncertainty: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class PlannerAI:
    """Small transparent aggregation layer over the existing dependencies."""

    def __init__(self, scorer: IdeaPriorityScorer, rule_book: Any = None):
        self.scorer = scorer
        self.rule_book = rule_book

    @staticmethod
    def _urgency(config: PlannerConfig) -> Optional[float]:
        if config.deadline is None:
            return None
        now = config.now or datetime.now(timezone.utc)
        deadline = config.deadline
        if deadline.tzinfo is None:
            deadline = deadline.replace(tzinfo=timezone.utc)
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        days = (deadline - now).total_seconds() / 86400.0
        return max(0.0, min(1.0, 1.0 - days / 90.0))

    def prioritize(self, directions: Sequence[ResearchDirection], config: PlannerConfig = PlannerConfig()) -> list[PlannerResult]:
        scored = []
        urgency = self._urgency(config)
        for d in directions:
            idea = HypothesisIdea(d.direction, d.hypothesis, tuple(d.datasets), tuple(d.operators))
            ip = self.scorer.score_hypothesis(idea)
            base = ip.priority_score if ip.priority_score is not None else 0.0
            pyramid = config.pyramid_multipliers.get(d.direction, d.pyramid_gap)
            source = "configured" if pyramid is not None else d.pyramid_source
            score = base + (0.20 * float(pyramid) if pyramid is not None else 0.0) + (0.20 * urgency if urgency is not None else 0.0)
            verdicts = self.rule_book.check_candidate(d.direction) if self.rule_book is not None else []
            rule_failed = any(getattr(v, "verdict", None) == "fail" for v in verdicts)
            blocked = d.direction in config.blocked_directions or rule_failed
            rule_status = "fail" if blocked else ("pass" if verdicts else "unavailable")
            uncertainty = []
            if ip.priority_score is None: uncertainty.append("3.6 priority unavailable")
            if pyramid is None: uncertainty.append("Pyramid multiplier/gap unavailable or unverified")
            if urgency is None: uncertainty.append("deadline unavailable or unverified")
            reasons = ["3.6: " + ip.reasoning]
            if pyramid is not None: reasons.append(f"Configured Pyramid factor: {pyramid:g}")
            if urgency is not None: reasons.append(f"Deadline urgency factor: {urgency:.6f}")
            if blocked: reasons.append("Blocked by an explicit RuleBook/configuration restriction")
            evidence = {"datasets": [d.datasets and x for x in d.datasets], "operators": list(d.operators), "evidence_items": ip.evidence_items, "observations": ip.evidence_observations, "missing_datasets": list(ip.missing_datasets), "missing_operators": list(ip.missing_operators)}
            scored.append((score, d.direction, PlannerResult(d.direction, 0, score, not blocked, tuple(reasons), ip.to_dict(), evidence, urgency, pyramid, source, rule_status, tuple(uncertainty))))
        scored.sort(key=lambda x: (-x[0], x[1]))
        return [PlannerResult(**{**r.to_dict(), "rank": i}) for i, (_, _, r) in enumerate(scored, 1)]
