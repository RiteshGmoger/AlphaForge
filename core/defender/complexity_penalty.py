"""Module 2.8: bounded diagnostic for candidate search-family complexity.

This is deliberately separate from DSR and PBO. It measures only how broad
the recorded search family was, not statistical significance or overfitting.
"""
from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any

from .contracts import SubCheckResult


class PipelineComplexityPenalty:
    """Produce a monotonic penalty from real genealogy or a stored proxy.

    Formula::

        penalty(n) = log(n) / (log(n) + log(reference_count)), n >= 1

    ``reference_count`` is the count at which the bounded penalty equals 0.5.
    The curve is zero for a singleton, monotonic, deterministic, and tends to
    one without reaching it for finite counts. ``1 - penalty`` is projected
    into Defender's required score field; it is not a calibrated probability.
    """

    check_name = "pipeline_complexity_penalty"
    _FALLBACK_KEY = "variant_count"

    def __init__(
        self,
        query_api: Any,
        genealogy_tracker: Any,
        *,
        reference_count: int = 100,
    ) -> None:
        if isinstance(reference_count, bool) or not isinstance(reference_count, int) or reference_count <= 1:
            raise ValueError("reference_count must be an integer greater than 1")
        self.query_api = query_api
        self.genealogy_tracker = genealogy_tracker
        self.reference_count = reference_count

    @staticmethod
    def penalty_for_count(variant_count: int, *, reference_count: int = 100) -> float:
        """Return the bounded complexity penalty for an established count."""
        if isinstance(variant_count, bool) or not isinstance(variant_count, int):
            raise TypeError("variant_count must be an integer")
        if variant_count < 1:
            raise ValueError("variant_count must be at least 1; zero is missing evidence")
        if isinstance(reference_count, bool) or not isinstance(reference_count, int) or reference_count <= 1:
            raise ValueError("reference_count must be an integer greater than 1")
        if variant_count == 1:
            return 0.0
        log_count = math.log(variant_count)
        return log_count / (log_count + math.log(reference_count))

    def evaluate(self, simulation_result: Any) -> SubCheckResult:
        data = simulation_result if isinstance(simulation_result, Mapping) else vars(simulation_result)
        trial_id = data.get("trial_id") or data.get("target_trial_id")
        if not isinstance(trial_id, str) or not trial_id.strip():
            raise ValueError("simulation_result must provide trial_id or target_trial_id")
        record = self.query_api.get_by_id(trial_id)
        if record is None:
            raise KeyError(f"unknown trial_id {trial_id!r}")

        family_ids, missing_parent_ids = self._connected_family(trial_id)
        lineage_count = len(family_ids)
        if lineage_count > 1:
            count = lineage_count
            source = "genealogy_connected_family"
        else:
            fallback = self._fallback_count(record.metrics)
            if fallback is not None:
                count = fallback
                source = "trial_metrics.variant_count"
            elif missing_parent_ids:
                raise ValueError(
                    "lineage is partial and no valid metrics.variant_count fallback exists"
                )
            else:
                count = lineage_count
                source = "genealogy_singleton"

        fallback = self._fallback_count(record.metrics) if lineage_count <= 1 else None

        penalty = self.penalty_for_count(count, reference_count=self.reference_count)
        score = 1.0 - penalty
        completeness = "partial" if missing_parent_ids else "complete"
        return SubCheckResult(
            check_name=self.check_name,
            probability_of_real=score,
            reasoning=(
                f"Variant count {count} from {source} gives pipeline complexity "
                f"penalty {penalty:.6f}. This is a bounded search-complexity "
                "diagnostic, separate from DSR/PBO and not a probability."
            ),
            details={
                "trial_id": trial_id,
                "variant_count": count,
                "variant_count_source": source,
                "lineage_family_count": lineage_count,
                "lineage_family_trial_ids": sorted(family_ids),
                "lineage_completeness": completeness,
                "missing_parent_ids": sorted(missing_parent_ids),
                "fallback_variant_count": fallback,
                "penalty": penalty,
                "defender_score_projection": score,
                "reference_count": self.reference_count,
                "formula": "log(n) / (log(n) + log(reference_count)) for n >= 1",
                "penalty_semantics": "bounded monotonic pipeline/search complexity; not a calibrated probability",
            },
        )

    def _connected_family(self, trial_id: str) -> tuple[set[str], set[str]]:
        """Find the in-store connected component through real 1.12 public calls."""
        family_ids = {trial_id}
        missing_parent_ids: set[str] = set()
        frontier = [trial_id]
        while frontier:
            current = frontier.pop(0)
            tree = self.genealogy_tracker.family_tree(
                current, ancestor_depth=1, descendant_depth=1
            )
            for node in (*tree["ancestors"], *tree["descendants"]):
                if not node.in_store:
                    missing_parent_ids.add(node.trial_id)
                    continue
                if node.trial_id not in family_ids:
                    family_ids.add(node.trial_id)
                    frontier.append(node.trial_id)
        return family_ids, missing_parent_ids

    @classmethod
    def _fallback_count(cls, metrics: Any) -> int | None:
        if not isinstance(metrics, Mapping) or cls._FALLBACK_KEY not in metrics:
            return None
        value = metrics[cls._FALLBACK_KEY]
        if isinstance(value, bool) or not isinstance(value, int):
            raise TypeError("metrics.variant_count must be an integer")
        if value < 1:
            raise ValueError("metrics.variant_count must be at least 1")
        return value
