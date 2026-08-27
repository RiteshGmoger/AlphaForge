"""Module 4.3: evidence-weighted region/universe research advice.

This is an advisory ranking over the real 1.7 aggregate scorecard. It does
not generate expressions, run simulations, or mutate research state. Optional
4.2 results are accepted as already-computed structural evidence; this module
does not recalculate crowding.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Mapping, Optional

from ..crowding.crowding_estimator import CrowdingResult
from memory_bank.intelligence_ledger import DatasetOperatorLedger


@dataclass(frozen=True)
class RegionUniverseConfig:
    """Transparent scoring and evidence policy."""

    minimum_trials: int = 5
    evidence_prior: float = 20.0
    crowding_penalty: float = 0.15

    def __post_init__(self) -> None:
        if self.minimum_trials < 1:
            raise ValueError("minimum_trials must be positive")
        if self.evidence_prior < 0:
            raise ValueError("evidence_prior must be non-negative")
        if not 0.0 <= self.crowding_penalty <= 1.0:
            raise ValueError("crowding_penalty must be between 0 and 1")


@dataclass(frozen=True)
class RegionUniverseRecommendation:
    region: str
    universe: str
    rank: int
    recommendation_score: Optional[float]
    hit_rate: Optional[float]
    trial_count: int
    survivor_count: int
    failure_count: int
    coverage: float
    state: str
    crowding_score: Optional[float] = None
    uniqueness_score: Optional[float] = None
    reasoning: str = ""
    limitations: tuple[str, ...] = field(default_factory=tuple)
    evidence_sufficient: bool = False

    def to_dict(self) -> dict[str, object]:
        return {
            "region": self.region,
            "universe": self.universe,
            "rank": self.rank,
            "recommendation_score": self.recommendation_score,
            "hit_rate": self.hit_rate,
            "trial_count": self.trial_count,
            "survivor_count": self.survivor_count,
            "failure_count": self.failure_count,
            "coverage": self.coverage,
            "state": self.state,
            "crowding_score": self.crowding_score,
            "uniqueness_score": self.uniqueness_score,
            "reasoning": self.reasoning,
            "limitations": list(self.limitations),
            "evidence_sufficient": self.evidence_sufficient,
        }


@dataclass(frozen=True)
class AdvisorResult:
    recommendations: tuple[RegionUniverseRecommendation, ...]
    status: str
    trials_considered: int
    trials_excluded_pending: int
    unscoped_decided_trials: int
    policy: str

    def to_dict(self) -> dict[str, object]:
        return {
            "recommendations": [item.to_dict() for item in self.recommendations],
            "status": self.status,
            "trials_considered": self.trials_considered,
            "trials_excluded_pending": self.trials_excluded_pending,
            "unscoped_decided_trials": self.unscoped_decided_trials,
            "policy": self.policy,
        }


class RegionUniverseAdvisor:
    """Rank research scopes from 1.7 evidence and optional 4.2 evidence."""

    POLICY = (
        "base=hit_rate*total/(total+evidence_prior); "
        "optional crowding adjustment=base*(1-crowding_penalty*crowding); "
        "pending trials excluded; scopes missing region/universe are excluded"
    )

    def __init__(
        self,
        ledger: DatasetOperatorLedger,
        config: Optional[RegionUniverseConfig] = None,
    ) -> None:
        self.ledger = ledger
        self.config = config or RegionUniverseConfig()

    def recommend(
        self,
        crowding: Optional[Mapping[tuple[str, str], CrowdingResult]] = None,
    ) -> AdvisorResult:
        """Return deterministic ranked region/universe recommendations.

        ``crowding`` maps a scope to an already-computed 4.2 result. Since 4.2
        evaluates candidates rather than scopes, absent scope-level evidence is
        intentionally left absent instead of inferred.
        """
        scorecard = self.ledger.build_scorecard()
        scopes = scorecard.scopes
        if not scopes:
            return AdvisorResult(
                recommendations=(),
                status="INSUFFICIENT_EVIDENCE",
                trials_considered=scorecard.trials_considered,
                trials_excluded_pending=scorecard.trials_excluded_pending,
                unscoped_decided_trials=scorecard.trials_considered,
                policy=self.POLICY,
            )

        scoped_total = sum(item.total for item in scopes.values())
        unscoped = max(0, scorecard.trials_considered - scoped_total)
        crowding = crowding or {}
        ranked: list[tuple[float, str, str, RegionUniverseRecommendation]] = []
        insufficient: list[tuple[str, str, RegionUniverseRecommendation]] = []

        for item in scopes.values():
            result = crowding.get((item.region, item.universe))
            crowding_score = result.crowding_score if result and result.evidence_sufficient else None
            uniqueness_score = result.uniqueness_score if result and result.evidence_sufficient else None
            limitations: list[str] = []
            if result is None:
                limitations.append("No 4.2 crowding result was supplied for this scope.")
            elif not result.evidence_sufficient:
                limitations.append("4.2 crowding evidence was insufficient for this scope.")

            if item.total < self.config.minimum_trials or item.survival_rate is None:
                recommendation = RegionUniverseRecommendation(
                    region=item.region,
                    universe=item.universe,
                    rank=0,
                    recommendation_score=None,
                    hit_rate=item.survival_rate,
                    trial_count=item.total,
                    survivor_count=item.survived,
                    failure_count=item.died,
                    coverage=item.total / max(scorecard.trials_considered, 1),
                    state="INSUFFICIENT_EVIDENCE",
                    crowding_score=crowding_score,
                    uniqueness_score=uniqueness_score,
                    reasoning=(
                        f"Only {item.total} decided trials are available; "
                        f"at least {self.config.minimum_trials} are required."
                    ),
                    limitations=tuple(limitations),
                )
                insufficient.append((item.region, item.universe, recommendation))
                continue

            base = item.survival_rate * item.total / (item.total + self.config.evidence_prior)
            score = base
            if crowding_score is not None:
                score *= 1.0 - self.config.crowding_penalty * crowding_score
            score = round(score, 6)
            crowding_note = (
                f" 4.2 crowding {crowding_score:.3f} reduces priority as a diversification factor."
                if crowding_score is not None
                else " No scope-level 4.2 crowding adjustment was applied."
            )
            recommendation = RegionUniverseRecommendation(
                region=item.region,
                universe=item.universe,
                rank=0,
                recommendation_score=score,
                hit_rate=item.survival_rate,
                trial_count=item.total,
                survivor_count=item.survived,
                failure_count=item.died,
                coverage=item.total / max(scorecard.trials_considered, 1),
                state="LOWER_PRIORITY",
                crowding_score=crowding_score,
                uniqueness_score=uniqueness_score,
                reasoning=(
                    f"{item.survived}/{item.total} decided trials survived "
                    f"(raw hit rate {item.survival_rate:.3f}); evidence-adjusted score "
                    f"is {score:.3f}." + crowding_note
                ),
                limitations=tuple(limitations),
                evidence_sufficient=True,
            )
            ranked.append((score, item.region, item.universe, recommendation))

        ranked.sort(key=lambda row: (-row[0], row[1], row[2]))
        insufficient.sort(key=lambda row: (row[0], row[1]))
        recommendations: list[RegionUniverseRecommendation] = []
        ordered = ranked + [(0.0, region, universe, item) for region, universe, item in insufficient]
        for rank, (_, _, _, recommendation) in enumerate(ordered, start=1):
            state = (
                "RECOMMENDED"
                if rank == 1
                and recommendation.evidence_sufficient
                and (recommendation.recommendation_score or 0.0) > 0.0
                else recommendation.state
            )
            recommendations.append(replace(recommendation, rank=rank, state=state))

        return AdvisorResult(
            recommendations=tuple(recommendations),
            status="OK" if ranked else "INSUFFICIENT_EVIDENCE",
            trials_considered=scorecard.trials_considered,
            trials_excluded_pending=scorecard.trials_excluded_pending,
            unscoped_decided_trials=unscoped,
            policy=self.POLICY,
        )
