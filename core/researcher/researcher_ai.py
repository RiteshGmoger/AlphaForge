"""Module 2.11: evidence-grounded research hypotheses.

This module is deliberately a read-only adapter over the real 1.7 and 1.9
public contracts.  It proposes what is worth testing; it does not generate
expressions, run simulations, or claim that a proposed mechanism is true.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Mapping, Optional, Sequence

from evolution.advanced_bandits import HypothesisIdea, IdeaPriorityScorer


POLICY_VERSION = "researcher-policy-v1"
VALID_RESULT_STATES = ("PROPOSED", "NO_HYPOTHESIS")
VALID_LINEAGE_TYPES = ("NEW", "DERIVED_FROM_FAILURE", "RECOMBINATION")


@dataclass(frozen=True)
class ResearcherConfig:
    """Transparent thresholds for deciding whether evidence is usable."""

    min_item_observations: int = 3
    min_survival_rate: float = 0.50
    strong_survival_rate: float = 0.65
    min_failure_support: int = 3
    min_failure_confidence: float = 0.50
    max_hypotheses: int = 5

    def __post_init__(self) -> None:
        if self.min_item_observations < 1:
            raise ValueError("min_item_observations must be positive")
        if self.min_failure_support < 1:
            raise ValueError("min_failure_support must be positive")
        if not 0.0 <= self.min_survival_rate <= 1.0:
            raise ValueError("min_survival_rate must be in [0, 1]")
        if not 0.0 <= self.strong_survival_rate <= 1.0:
            raise ValueError("strong_survival_rate must be in [0, 1]")
        if self.max_hypotheses < 1:
            raise ValueError("max_hypotheses must be positive")


@dataclass(frozen=True)
class EvidenceReference:
    """Auditable pointer to an actual 1.7 or 1.9 evidence item."""

    source: str
    evidence_id: str
    kind: str
    summary: str
    details: Mapping[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class Hypothesis:
    """A research proposal, never an alpha expression or validity claim."""

    hypothesis_id: str
    title: str
    economic_mechanism: str
    expected_relationship: str
    research_direction: str
    datasets: tuple[str, ...]
    operators: tuple[str, ...]
    region: Optional[str]
    supporting_evidence: tuple[EvidenceReference, ...]
    contradictory_evidence: tuple[EvidenceReference, ...]
    evidence_strength: str
    provenance: str
    lineage_type: str
    parent_hypothesis_id: Optional[str]
    limitations: tuple[str, ...]
    generated_at: str
    policy_version: str = POLICY_VERSION
    research_priority: Optional[float] = None

    @property
    def hypothesis_text(self) -> str:
        """Plain-language text accepted by the existing Generator boundary."""
        return self.expected_relationship

    @property
    def proposed_datasets(self) -> list[str]:
        return list(self.datasets)

    @property
    def proposed_operators(self) -> list[str]:
        return list(self.operators)

    def to_generator_prompt(self) -> str:
        """Return a hypothesis-only prompt fragment; no expression is made."""
        return self.expected_relationship

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class ResearcherResult:
    """Structured result with an explicit insufficient-evidence state."""

    status: str
    hypotheses: tuple[Hypothesis, ...]
    reasoning: str
    evidence_snapshot_id: str
    generated_at: str
    policy_version: str = POLICY_VERSION
    limitations: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.status not in VALID_RESULT_STATES:
            raise ValueError(f"status must be one of {VALID_RESULT_STATES}")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class _EvidenceSnapshot:
    scorecard: Any
    patterns: tuple[Any, ...]
    snapshot_id: str
    generated_at: str
    limitations: tuple[str, ...]


class ResearcherAI:
    """Propose hypotheses from actual 1.7 and 1.9 ledger evidence.

    ``dataset_operator_ledger`` must expose 1.7's ``build_scorecard`` and
    ``lessons_learned_ledger`` must expose 1.9's
    ``extract_failure_patterns``.  Both dependencies are read-only here.
    """

    def __init__(
        self,
        dataset_operator_ledger: Any,
        lessons_learned_ledger: Any,
        *,
        config: ResearcherConfig = ResearcherConfig(),
        priority_scorer: Optional[IdeaPriorityScorer] = None,
    ) -> None:
        self.dataset_operator_ledger = dataset_operator_ledger
        self.lessons_learned_ledger = lessons_learned_ledger
        self.config = config
        self.priority_scorer = priority_scorer or _optional_priority_scorer(dataset_operator_ledger)

    def research(
        self,
        *,
        region: Optional[str] = None,
        count: Optional[int] = None,
        timestamp: Optional[str] = None,
    ) -> ResearcherResult:
        """Return proposals or an explicit ``NO_HYPOTHESIS`` result."""
        if count is not None and count < 0:
            raise ValueError("count must be non-negative")
        snapshot = self._snapshot(region=region, timestamp=timestamp)
        limit = min(self.config.max_hypotheses if count is None else count, self.config.max_hypotheses)
        hypotheses = self._build_hypotheses(snapshot, region=region, limit=limit)
        if not hypotheses:
            reason = (
                "No hypothesis was proposed because the supplied 1.7/1.9 snapshot "
                "contains no evidence meeting the configured support thresholds."
            )
            return ResearcherResult(
                status="NO_HYPOTHESIS",
                hypotheses=(),
                reasoning=reason,
                evidence_snapshot_id=snapshot.snapshot_id,
                generated_at=snapshot.generated_at,
                limitations=snapshot.limitations,
            )
        return ResearcherResult(
            status="PROPOSED",
            hypotheses=tuple(hypotheses),
            reasoning=(
                "Proposals are research directions grounded in observed 1.7 survival "
                "scorecards and/or recurring 1.9 failure patterns; they are not claims of validity."
            ),
            evidence_snapshot_id=snapshot.snapshot_id,
            generated_at=snapshot.generated_at,
            limitations=snapshot.limitations,
        )

    def propose_hypotheses(
        self,
        region: Optional[str] = None,
        count: int = 3,
        *,
        timestamp: Optional[str] = None,
    ) -> list[Hypothesis]:
        """Compatibility convenience returning only proposed hypotheses."""
        return list(self.research(region=region, count=count, timestamp=timestamp).hypotheses)

    def propose_avoiding_failures(
        self,
        region: Optional[str] = None,
        count: int = 3,
        *,
        timestamp: Optional[str] = None,
    ) -> list[Hypothesis]:
        """Return failure-derived refinement proposals only."""
        snapshot = self._snapshot(region=region, timestamp=timestamp)
        patterns = snapshot.patterns[: max(0, min(count, self.config.max_hypotheses))]
        return [self._failure_hypothesis(pattern, snapshot, region) for pattern in patterns]

    def _snapshot(self, *, region: Optional[str], timestamp: Optional[str]) -> _EvidenceSnapshot:
        limitations: list[str] = []
        scorecard = None
        patterns: tuple[Any, ...] = ()
        try:
            scorecard = self.dataset_operator_ledger.build_scorecard()
        except Exception as exc:  # dependency failure becomes explicit unavailable evidence
            limitations.append(f"1.7 scorecard unavailable: {type(exc).__name__}: {exc}")

        try:
            kwargs: dict[str, Any] = {
                "dimensions": ("dataset", "operator"),
                "min_support": self.config.min_failure_support,
                "min_confidence": self.config.min_failure_confidence,
            }
            if region is not None:
                kwargs["region"] = region
            patterns = tuple(self.lessons_learned_ledger.extract_failure_patterns(**kwargs))
        except Exception as exc:
            limitations.append(f"1.9 failure patterns unavailable: {type(exc).__name__}: {exc}")

        if region is not None and scorecard is not None:
            limitations.append("1.7 scorecard evidence is global; region filtering is applied only to 1.9 patterns.")

        scorecard_payload = scorecard.to_dict() if scorecard is not None else None
        if isinstance(scorecard_payload, dict):
            # The scorecard timestamp describes when it was read, not the
            # evidence itself; excluding it keeps identity deterministic for
            # repeated reads of an unchanged ledger snapshot.
            scorecard_payload = dict(scorecard_payload)
            scorecard_payload.pop("generated_at", None)
        payload = {
            "scorecard": scorecard_payload,
            "patterns": [_pattern_dict(p) for p in patterns],
            "region": region,
            "config": asdict(self.config),
        }
        snapshot_id = "snapshot:" + hashlib.sha256(
            json.dumps(payload, sort_keys=True, default=str).encode("utf-8")
        ).hexdigest()[:16]
        generated_at = timestamp or getattr(scorecard, "generated_at", None) or _utcnow()
        return _EvidenceSnapshot(scorecard, patterns, snapshot_id, generated_at, tuple(limitations))

    def _build_hypotheses(
        self, snapshot: _EvidenceSnapshot, *, region: Optional[str], limit: int
    ) -> list[Hypothesis]:
        hypotheses: list[Hypothesis] = []
        items = self._usable_items(snapshot.scorecard)

        # Failure-derived proposals come first: repeated failures identify a
        # concrete unresolved research question rather than a generic hunch.
        for pattern in snapshot.patterns:
            if len(hypotheses) >= limit:
                break
            hypotheses.append(self._failure_hypothesis(pattern, snapshot, region))

        # Then propose a recombination only from items that actually have
        # decided survival evidence in 1.7.
        datasets = [item for item in items if item[0] == "dataset"]
        operators = [item for item in items if item[0] == "operator"]
        if len(hypotheses) < limit and datasets:
            best_dataset = datasets[0]
            best_operator = operators[0] if operators else None
            hypotheses.append(self._survival_hypothesis(best_dataset, best_operator, snapshot, region))
        return hypotheses[:limit]

    def _usable_items(self, scorecard: Any) -> list[tuple[str, str, Any]]:
        if scorecard is None:
            return []
        result: list[tuple[str, str, Any]] = []
        for kind, values in (("dataset", getattr(scorecard, "datasets", {})), ("operator", getattr(scorecard, "operators", {}))):
            for name, item in values.items():
                rate = getattr(item, "survival_rate", None)
                total = getattr(item, "total", 0)
                if isinstance(name, str) and name and isinstance(total, int) and total >= self.config.min_item_observations and isinstance(rate, (int, float)) and rate >= self.config.min_survival_rate:
                    result.append((kind, name, item))
        result.sort(key=lambda row: (-float(row[2].survival_rate), -int(row[2].total), row[0], row[1]))
        return result

    def _survival_hypothesis(
        self,
        dataset: tuple[str, str, Any],
        operator: Optional[tuple[str, str, Any]],
        snapshot: _EvidenceSnapshot,
        region: Optional[str],
    ) -> Hypothesis:
        _, dataset_name, dataset_item = dataset
        operators = (operator[1],) if operator is not None else ()
        supporting = [_item_evidence("1.7", "dataset", dataset_name, dataset_item)]
        contradictory = _contradiction_for_item("dataset", dataset_name, dataset_item)
        if operator is not None:
            supporting.append(_item_evidence("1.7", "operator", operator[1], operator[2]))
            contradictory.extend(_contradiction_for_item("operator", operator[1], operator[2]))
        title = f"Test {dataset_name} with {operators[0]}" if operators else f"Test {dataset_name} exposure"
        relationship = (
            f"Test whether historical survival associated with {dataset_name}"
            + (f" and {operators[0]}" if operators else "")
            + " persists out of sample; the association is a reason to investigate, not proof of an economic edge."
        )
        priority = self._priority(title, relationship, (dataset_name,), operators)
        return self._make_hypothesis(
            title=title,
            mechanism="Observed historical survival association; the causal/economic mechanism remains unverified.",
            relationship=relationship,
            direction="Run a controlled research experiment using only the evidenced dataset/operator items.",
            datasets=(dataset_name,),
            operators=operators,
            region=region,
            supporting=tuple(supporting),
            contradictory=tuple(contradictory),
            evidence_strength=_strength(dataset_item.survival_rate, self.config),
            provenance="1.7 DatasetOperatorLedger scorecard",
            lineage_type="RECOMBINATION" if operator is not None else "NEW",
            parent_hypothesis_id=None,
            snapshot=snapshot,
            priority=priority,
        )

    def _failure_hypothesis(self, pattern: Any, snapshot: _EvidenceSnapshot, region: Optional[str]) -> Hypothesis:
        dimension = str(getattr(pattern, "dimension", "unknown"))
        value = str(getattr(pattern, "value", "unknown"))
        category = str(getattr(pattern, "category", "unclassified"))
        datasets = (value,) if dimension == "dataset" else ()
        operators = (value,) if dimension == "operator" else ()
        supporting = (_pattern_evidence(pattern),)
        contradictory: list[EvidenceReference] = []
        scorecard = snapshot.scorecard
        collection = getattr(scorecard, f"{dimension}s", {}) if scorecard is not None else {}
        item = collection.get(value) if hasattr(collection, "get") else None
        if item is not None and getattr(item, "survival_rate", None) is not None:
            contradictory.extend(_contradiction_for_item(dimension, value, item))
        relationship = (
            f"Repeated {category} failures associated with {dimension}={value} justify testing a constrained refinement "
            "that avoids the documented failure condition; the failure pattern is evidence about risk, not proof that every use fails."
        )
        priority = self._priority(f"Refine {dimension}={value} after {category} failures", relationship, datasets, operators)
        return self._make_hypothesis(
            title=f"Refine {dimension}={value} after {category} failures",
            mechanism=f"Repeated {category} failures are associated with {dimension}={value}.",
            relationship=relationship,
            direction="Design a controlled variant that explicitly tests the failure condition and records the result.",
            datasets=datasets,
            operators=operators,
            region=region,
            supporting=supporting,
            contradictory=tuple(contradictory),
            evidence_strength=_pattern_strength(pattern),
            provenance="1.9 LessonsLearnedLedger.extract_failure_patterns",
            lineage_type="DERIVED_FROM_FAILURE",
            parent_hypothesis_id=None,
            snapshot=snapshot,
            priority=priority,
        )

    def _make_hypothesis(self, *, title: str, mechanism: str, relationship: str, direction: str, datasets: tuple[str, ...], operators: tuple[str, ...], region: Optional[str], supporting: tuple[EvidenceReference, ...], contradictory: tuple[EvidenceReference, ...], evidence_strength: str, provenance: str, lineage_type: str, parent_hypothesis_id: Optional[str], snapshot: _EvidenceSnapshot, priority: Optional[float]) -> Hypothesis:
        identity = {
            "title": title,
            "datasets": datasets,
            "operators": operators,
            "region": region,
            "support": [(e.source, e.evidence_id) for e in supporting],
            "contradiction": [(e.source, e.evidence_id) for e in contradictory],
            "snapshot": snapshot.snapshot_id,
        }
        hypothesis_id = "hypothesis:" + hashlib.sha256(
            json.dumps(identity, sort_keys=True, default=str).encode("utf-8")
        ).hexdigest()[:16]
        limitations = list(snapshot.limitations)
        limitations.extend((
            "Evidence is observational and may be correlated across trials; it is not causal proof or calibrated probability.",
            "The existing Generator must convert this proposal into an expression and validation remains mandatory.",
            "No canonical hypothesis genealogy store exists; parent_hypothesis_id is therefore unset.",
        ))
        return Hypothesis(
            hypothesis_id=hypothesis_id,
            title=title,
            economic_mechanism=mechanism,
            expected_relationship=relationship,
            research_direction=direction,
            datasets=tuple(sorted(set(datasets))),
            operators=tuple(sorted(set(operators))),
            region=region,
            supporting_evidence=tuple(supporting),
            contradictory_evidence=tuple(contradictory),
            evidence_strength=evidence_strength,
            provenance=provenance,
            lineage_type=lineage_type,
            parent_hypothesis_id=parent_hypothesis_id,
            limitations=tuple(dict.fromkeys(limitations)),
            generated_at=snapshot.generated_at,
            research_priority=priority,
        )

    def _priority(self, hypothesis_id: str, text: str, datasets: tuple[str, ...], operators: tuple[str, ...]) -> Optional[float]:
        if self.priority_scorer is None:
            return None
        try:
            result = self.priority_scorer.score_hypothesis(HypothesisIdea(hypothesis_id, text, datasets, operators))
            return result.priority_score
        except Exception:
            return None


def _optional_priority_scorer(ledger: Any) -> Optional[IdeaPriorityScorer]:
    if hasattr(ledger, "build_scorecard"):
        return IdeaPriorityScorer(ledger)
    return None


def _item_evidence(source: str, kind: str, name: str, item: Any) -> EvidenceReference:
    return EvidenceReference(
        source=source,
        evidence_id=f"{kind}:{name}",
        kind=f"{kind}_survival",
        summary=f"{name}: {item.survived}/{item.total} survived ({item.survival_rate:.3f})",
        details={"name": name, "total": item.total, "survived": item.survived, "died": item.died, "survival_rate": item.survival_rate},
    )


def _contradiction_for_item(kind: str, name: str, item: Any) -> list[EvidenceReference]:
    if getattr(item, "died", 0) <= 0:
        return []
    return [EvidenceReference(
        source="1.7",
        evidence_id=f"{kind}:{name}:rejections",
        kind=f"{kind}_contradiction",
        summary=f"{name} also appears in {item.died} rejected decided trials.",
        details={"name": name, "died": item.died, "total": item.total},
    )]


def _pattern_evidence(pattern: Any) -> EvidenceReference:
    dimension = str(getattr(pattern, "dimension", "unknown"))
    value = str(getattr(pattern, "value", "unknown"))
    return EvidenceReference(
        source="1.9",
        evidence_id=f"pattern:{dimension}:{value}",
        kind="failure_pattern",
        summary=str(getattr(pattern, "statement", "Recurring failure pattern")),
        details=_pattern_dict(pattern),
    )


def _pattern_dict(pattern: Any) -> dict[str, Any]:
    return {
        "dimension": getattr(pattern, "dimension", None),
        "value": getattr(pattern, "value", None),
        "category": getattr(pattern, "category", None),
        "occurrences": getattr(pattern, "occurrences", None),
        "dead_total": getattr(pattern, "dead_total", None),
        "trial_total": getattr(pattern, "trial_total", None),
        "confidence": getattr(pattern, "confidence", None),
        "example_trial_ids": list(getattr(pattern, "example_trial_ids", ()) or ()),
    }


def _pattern_strength(pattern: Any) -> str:
    confidence = float(getattr(pattern, "confidence", 0.0) or 0.0)
    occurrences = int(getattr(pattern, "occurrences", 0) or 0)
    if confidence >= 0.75 and occurrences >= 5:
        return "HIGH"
    if confidence >= 0.50 and occurrences >= 3:
        return "MODERATE"
    return "LOW"


def _strength(rate: float, config: ResearcherConfig) -> str:
    return "HIGH" if rate >= config.strong_survival_rate else "MODERATE"


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()
