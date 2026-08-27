"""2.12 advisory marginal-value assessment over real 2.2 and 3.2 outputs."""
from __future__ import annotations

from dataclasses import dataclass, asdict
from typing import Any, Mapping, Optional


@dataclass(frozen=True)
class MarginalValueResult:
    candidate_trial_id: Optional[str]
    marginal_value_score: Optional[float]
    classification: str
    reasoning: str
    defender_evidence: Mapping[str, Any]
    fleet_evidence: Mapping[str, Any]
    evidence_sufficient: bool
    limitations: tuple[str, ...]
    advisory: bool = True

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class PortfolioManagerAI:
    """Combine existing quality and non-redundancy evidence only."""

    def __init__(self, *, defender_weight: float = 0.6, novelty_weight: float = 0.4):
        if defender_weight < 0 or novelty_weight < 0 or defender_weight + novelty_weight <= 0:
            raise ValueError("weights must be non-negative and have positive sum")
        total = defender_weight + novelty_weight
        self.defender_weight = defender_weight / total
        self.novelty_weight = novelty_weight / total

    def evaluate(self, defender_verdict: Any, fleet_result: Any) -> MarginalValueResult:
        defender = _mapping(defender_verdict)
        fleet = _mapping(fleet_result)
        trial_id = defender.get("target_trial_id") or defender.get("trial_id")
        limitations: list[str] = []
        defender_score = defender.get("probability_of_real")
        if not _bounded_number(defender_score):
            return self._insufficient(trial_id, "Defender probability-of-real is unavailable or invalid.", defender, fleet, ("Defender evidence unavailable",))
        if fleet.get("error") or fleet.get("failure"):
            return self._insufficient(trial_id, "Correlation Fleet Monitor reported a dependency failure; marginal value is not scored.", defender, fleet, ("3.2 dependency failure",))
        novelty = fleet.get("probability_of_real")
        pair_count = fleet.get("evaluated_pair_count")
        members = fleet.get("fleet_member_ids")
        if not _bounded_number(novelty) or not isinstance(pair_count, int) or pair_count <= 0 or not isinstance(members, (list, tuple)) or not members:
            return self._insufficient(trial_id, "Correlation evidence is insufficient; the candidate is not treated as novel.", defender, fleet, ("No valid candidate-to-fleet comparison",))
        # Both dimensions are necessary for marginal value; the weighted
        # geometric mean prevents excellent standalone quality from masking
        # near-total redundancy.
        score = (float(defender_score) ** self.defender_weight) * (float(novelty) ** self.novelty_weight)
        classification = "HIGH MARGINAL VALUE" if score >= 0.7 else ("LOW MARGINAL VALUE" if score < 0.6 else "INTERMEDIATE MARGINAL VALUE")
        nearest = fleet.get("nearest_trial_id")
        reasoning = (f"Standalone Defender evidence is {float(defender_score):.6f}; 3.2 reports non-redundancy {float(novelty):.6f} "
                     f"across {pair_count} fleet comparisons. Weighted advisory score is {score:.6f} "
                     f"({self.defender_weight:.2f} Defender / {self.novelty_weight:.2f} novelty).")
        if nearest:
            reasoning += f" The closest fleet member is {nearest}."
        if classification == "LOW MARGINAL VALUE":
            reasoning += " Strong standalone quality does not overcome weak incremental diversification."
        return MarginalValueResult(trial_id, score, classification, reasoning, defender, fleet, True, tuple(limitations))

    @staticmethod
    def _insufficient(trial_id: Optional[str], reason: str, defender: Mapping[str, Any], fleet: Mapping[str, Any], limitations: tuple[str, ...]) -> MarginalValueResult:
        return MarginalValueResult(trial_id, None, "INSUFFICIENT EVIDENCE", reason, defender, fleet, False, limitations)


def _mapping(value: Any) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    if hasattr(value, "to_dict"):
        result = value.to_dict()
        return dict(result) if isinstance(result, Mapping) else {}
    return {}


def _bounded_number(value: Any) -> bool:
    try:
        number = float(value)
        return number == number and 0.0 <= number <= 1.0
    except (TypeError, ValueError):
        return False
