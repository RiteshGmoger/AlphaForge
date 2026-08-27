"""Module 4.2: deterministic structural crowding evidence.

This module is deliberately weaker than duplicate detection. It compares a
candidate with a supplied/queryable research population using the structural
representation owned by ``storage.cluster_analysis.ClusterAnalyzer``. The
score is a bounded heuristic, not a probability and not proof of economic
redundancy or uniqueness.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Optional, Sequence

from memory_bank.genealogy import AlphaGenealogyTracker, TrialNotFoundError
from memory_bank.query_api import MemoryBankQueryAPI
from storage.cluster_analysis import (
    ClusterAnalyzer,
    StructuralSimilarity,
    STRUCTURAL_SIMILARITY_WEIGHTS,
)
from storage.regroup import AlphaRegrouper


NORMALIZATION_VERSION = "cluster-analysis-struct-v1"
SCORING_POLICY = (
    "crowding=max pairwise structural similarity; pair weights="
    + ",".join(f"{name}:{weight:.2f}" for name, weight in STRUCTURAL_SIMILARITY_WEIGHTS.items())
    + "; uniqueness=1-crowding when evidence is sufficient"
)


@dataclass(frozen=True)
class StructuralCandidate:
    """Minimal candidate shape accepted by the estimator."""

    candidate_id: str
    expression: str


@dataclass(frozen=True)
class SimilarityMatch:
    """One auditable comparison against an existing candidate."""

    candidate_id: str
    similarity: float
    family_related: bool
    literal_expression_match: bool
    evidence: StructuralSimilarity


@dataclass(frozen=True)
class CrowdingResult:
    """Advisory crowding/uniqueness result.

    ``crowding_score`` is the maximum structural similarity in the compared
    population. ``uniqueness_score`` is its explicitly documented complement
    only when evidence is sufficient; neither value is calibrated.
    """

    candidate_id: str
    crowding_score: Optional[float]
    uniqueness_score: Optional[float]
    classification: str
    evidence_sufficient: bool
    compared_count: int
    strongest_matches: tuple[SimilarityMatch, ...]
    lineage_ids: tuple[str, ...]
    lineage_complete: Optional[bool]
    operator_group: Optional[str]
    operator_group_size: int
    normalization_version: str
    scoring_policy: str
    reasoning: str
    limitations: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "candidate_id": self.candidate_id,
            "crowding_score": self.crowding_score,
            "uniqueness_score": self.uniqueness_score,
            "classification": self.classification,
            "evidence_sufficient": self.evidence_sufficient,
            "compared_count": self.compared_count,
            "strongest_matches": [
                {
                    "candidate_id": match.candidate_id,
                    "similarity": match.similarity,
                    "family_related": match.family_related,
                    "literal_expression_match": match.literal_expression_match,
                    "evidence": match.evidence.__dict__,
                }
                for match in self.strongest_matches
            ],
            "lineage_ids": list(self.lineage_ids),
            "lineage_complete": self.lineage_complete,
            "operator_group": self.operator_group,
            "operator_group_size": self.operator_group_size,
            "normalization_version": self.normalization_version,
            "scoring_policy": self.scoring_policy,
            "reasoning": self.reasoning,
            "limitations": list(self.limitations),
        }


class CrowdingEstimator:
    """Read-only structural crowding evaluator.

    The estimator performs one candidate-to-population pass, so its comparison
    cost is O(N) for N comparable records. It does not write lineage/clusters,
    run simulations, or invoke literal duplicate detection.
    """

    def __init__(
        self,
        query_api: Optional[MemoryBankQueryAPI] = None,
        genealogy: Optional[AlphaGenealogyTracker] = None,
        cluster_analyzer: Optional[ClusterAnalyzer] = None,
        regrouper: Optional[AlphaRegrouper] = None,
        *,
        high_crowding_threshold: float = 0.70,
        low_crowding_threshold: float = 0.35,
        top_k: int = 5,
        db_path: str = "generation_two_memory_bank.db",
    ):
        if not 0.0 <= low_crowding_threshold < high_crowding_threshold <= 1.0:
            raise ValueError("thresholds must satisfy 0 <= low < high <= 1")
        if top_k < 1:
            raise ValueError("top_k must be positive")
        self.query_api = query_api if query_api is not None else MemoryBankQueryAPI(db_path=db_path)
        self.genealogy = genealogy if genealogy is not None else AlphaGenealogyTracker(query_api=self.query_api)
        self.cluster_analyzer = cluster_analyzer if cluster_analyzer is not None else ClusterAnalyzer()
        self.regrouper = regrouper if regrouper is not None else AlphaRegrouper()
        self.high_crowding_threshold = high_crowding_threshold
        self.low_crowding_threshold = low_crowding_threshold
        self.top_k = top_k

    def evaluate_trial(self, trial_id: str, *, include_archived: bool = True) -> CrowdingResult:
        """Read a real Trial Record through 1.3 and evaluate it."""
        record = self.query_api.get_by_id(trial_id)
        if record is None:
            raise TrialNotFoundError(f"no such trial_id: {trial_id!r}")

        lineage_ids: Optional[tuple[str, ...]] = None
        lineage_complete: Optional[bool] = None
        try:
            tree = self.genealogy.family_tree(trial_id)
            nodes = [*tree["ancestors"], *tree["descendants"]]
            lineage_ids = tuple(sorted({node.trial_id for node in nodes}))
            lineage_complete = all(node.in_store for node in nodes)
        except TrialNotFoundError:
            lineage_ids = None
            lineage_complete = False

        population = [
            StructuralCandidate(candidate_id=item.trial_id, expression=item.expression_text)
            for item in self.query_api.query(include_archived=include_archived)
            if item.trial_id != trial_id
        ]
        return self.evaluate(
            candidate_id=trial_id,
            expression=record.expression_text,
            population=population,
            lineage_ids=lineage_ids,
            lineage_complete=lineage_complete,
        )

    def evaluate(
        self,
        *,
        candidate_id: str,
        expression: str,
        population: Sequence[StructuralCandidate | Mapping[str, Any]],
        lineage_ids: Optional[Sequence[str]] = None,
        lineage_complete: Optional[bool] = None,
    ) -> CrowdingResult:
        """Evaluate a supplied candidate against a supplied population.

        ``lineage_ids=None`` means lineage evidence is unavailable. An empty
        sequence means lineage was checked and no related records were found.
        Missing lineage never becomes positive uniqueness evidence.
        """
        limitations: list[str] = [
            "This is a structural similarity heuristic, not a calibrated probability or economic proof.",
            "Literal duplicate ownership remains with 0.1/2.1; literal matches are reported only as evidence.",
            "No PnL, correlation, region, universe, turnover, cost, or capacity economics are inferred by 4.2.",
        ]
        if lineage_ids is None:
            limitations.append("Genealogy evidence was unavailable; missing lineage is not treated as uniqueness.")
        elif lineage_complete is False:
            limitations.append("Genealogy contains incomplete/out-of-store parent evidence.")

        candidate_features = self.cluster_analyzer.extract_structural_features(expression)
        if not candidate_features["skeleton"]:
            return self._insufficient(
                candidate_id,
                lineage_ids,
                lineage_complete,
                limitations + ["Candidate expression has no usable structural tokens."],
            )

        lineage_set = set(lineage_ids or ())
        normalized_population = [_coerce_candidate(item) for item in population]
        matches: list[SimilarityMatch] = []
        for item in normalized_population:
            if not item.candidate_id or item.candidate_id == candidate_id:
                continue
            features = self.cluster_analyzer.extract_structural_features(item.expression)
            if not features["skeleton"]:
                continue
            evidence = self.cluster_analyzer.compare_template_structure(expression, item.expression)
            matches.append(
                SimilarityMatch(
                    candidate_id=item.candidate_id,
                    similarity=evidence.score,
                    family_related=item.candidate_id in lineage_set,
                    literal_expression_match=_literal_match(expression, item.expression),
                    evidence=evidence,
                )
            )
        matches.sort(key=lambda match: (-match.similarity, match.candidate_id))

        operator_group, operator_group_size = self._operator_group_size(
            candidate_id, expression, normalized_population
        )
        if not matches:
            return self._insufficient(
                candidate_id,
                lineage_ids,
                lineage_complete,
                limitations + ["No comparable population expressions were available."],
                operator_group=operator_group,
                operator_group_size=operator_group_size,
            )

        strongest = tuple(matches[: self.top_k])
        crowding = strongest[0].similarity
        uniqueness = round(1.0 - crowding, 6)
        if crowding >= self.high_crowding_threshold:
            classification = "HIGH_CROWDING"
        elif crowding <= self.low_crowding_threshold:
            classification = "LOW_CROWDING_HIGHER_UNIQUENESS"
        else:
            classification = "INTERMEDIATE_CROWDING"

        best = strongest[0]
        family_note = "; the strongest match is lineage-related" if best.family_related else ""
        literal_note = "; a literal match is visible but remains duplicate-detector-owned" if best.literal_expression_match else ""
        reasoning = (
            f"Strongest structural match is {best.candidate_id} at {best.similarity:.3f} "
            f"using {NORMALIZATION_VERSION}{family_note}{literal_note}. "
            f"Compared {len(matches)} usable population expressions."
        )
        return CrowdingResult(
            candidate_id=candidate_id,
            crowding_score=crowding,
            uniqueness_score=uniqueness,
            classification=classification,
            evidence_sufficient=True,
            compared_count=len(matches),
            strongest_matches=strongest,
            lineage_ids=tuple(sorted(lineage_set)),
            lineage_complete=lineage_complete,
            operator_group=operator_group,
            operator_group_size=operator_group_size,
            normalization_version=NORMALIZATION_VERSION,
            scoring_policy=SCORING_POLICY,
            reasoning=reasoning,
            limitations=tuple(limitations),
        )

    def _operator_group_size(
        self,
        candidate_id: str,
        expression: str,
        population: Sequence[StructuralCandidate],
    ) -> tuple[Optional[str], int]:
        """Reuse regroup.py's operator grouping as contextual evidence."""
        adapted = [
            {"trial_id": item.candidate_id, "template": item.expression}
            for item in [StructuralCandidate(candidate_id, expression), *population]
        ]
        grouped = self.regrouper.regroup_by_operator(adapted)
        for operator, members in grouped.items():
            if any(member["trial_id"] == candidate_id for member in members):
                return operator, len(members)
        return None, 0

    def _insufficient(
        self,
        candidate_id: str,
        lineage_ids: Optional[Sequence[str]],
        lineage_complete: Optional[bool],
        limitations: Sequence[str],
        *,
        operator_group: Optional[str] = None,
        operator_group_size: int = 0,
    ) -> CrowdingResult:
        return CrowdingResult(
            candidate_id=candidate_id,
            crowding_score=None,
            uniqueness_score=None,
            classification="INSUFFICIENT_EVIDENCE",
            evidence_sufficient=False,
            compared_count=0,
            strongest_matches=tuple(),
            lineage_ids=tuple(sorted(lineage_ids or ())),
            lineage_complete=lineage_complete,
            operator_group=operator_group,
            operator_group_size=operator_group_size,
            normalization_version=NORMALIZATION_VERSION,
            scoring_policy=SCORING_POLICY,
            reasoning="Crowding could not be estimated without usable candidate and comparison evidence.",
            limitations=tuple(limitations),
        )


def _coerce_candidate(value: StructuralCandidate | Mapping[str, Any]) -> StructuralCandidate:
    if isinstance(value, StructuralCandidate):
        return value
    if isinstance(value, Mapping):
        candidate_id = value.get("candidate_id", value.get("trial_id", value.get("alpha_id", "")))
        expression = value.get("expression", value.get("expression_text", value.get("template", "")))
        return StructuralCandidate(str(candidate_id or ""), str(expression or ""))
    raise TypeError("population items must be StructuralCandidate or mapping values")


def _literal_match(left: str, right: str) -> bool:
    return "".join(left.lower().split()) == "".join(right.lower().split())
