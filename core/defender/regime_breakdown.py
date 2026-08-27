"""Module 2.7: performance diagnostics conditioned on real 4.1 labels.

This module never creates market regimes. 4.1 owns benchmark windows and their
labels; 2.7 only joins those windows to a trial's date-keyed PnL and reports
what can responsibly be observed on that PnL scale.
"""
from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import asdict
from datetime import date
from typing import Any

from .contracts import SubCheckResult


class RegimeBreakdown:
    """Join Trial Record PnL to a real ``MarketRegimeTagger``.

    ``min_observations`` is an evidence annotation, not a pass/fail policy.
    Trial PnL units are preserved: the repository does not establish that the
    series is percentage returns, so this class never labels a statistic Sharpe.
    """

    check_name = "regime_conditioned_breakdown"

    def __init__(self, query_api: Any, regime_tagger: Any, *, min_observations: int = 20) -> None:
        if min_observations < 2:
            raise ValueError("min_observations must be at least 2")
        self.query_api = query_api
        self.regime_tagger = regime_tagger
        self.min_observations = min_observations

    def evaluate(self, simulation_result: Any) -> SubCheckResult:
        data = simulation_result if isinstance(simulation_result, Mapping) else vars(simulation_result)
        trial_id = data.get("trial_id") or data.get("target_trial_id")
        if not isinstance(trial_id, str) or not trial_id.strip():
            raise ValueError("simulation_result must provide trial_id or target_trial_id")
        record = self.query_api.get_by_id(trial_id)
        if record is None:
            raise KeyError(f"unknown trial_id {trial_id!r}")
        if not record.region:
            raise ValueError("Trial Record must provide region for regime tagging")
        pnl = record.pnl_series
        if not isinstance(pnl, Mapping) or not pnl:
            raise ValueError("Trial Record must provide a non-empty date-to-PnL mapping")
        labels = self._load_labels(record.region, pnl)
        return self.evaluate_labeled(
            pnl,
            labels,
            trial_id=trial_id,
            region=record.region,
            universe=record.universe,
        )

    def _load_labels(self, region: str, pnl: Mapping[str, Any]) -> Sequence[Any]:
        dates = self._parse_dates(pnl)
        return self.regime_tagger.tag_region(
            region=region,
            start=min(dates),
            end=max(dates),
        )

    def evaluate_labeled(
        self,
        pnl: Mapping[str, Any],
        labels: Sequence[Any],
        *,
        trial_id: str | None = None,
        region: str | None = None,
        universe: str | None = None,
    ) -> SubCheckResult:
        """Evaluate against labels already produced by the real 4.1 tagger."""
        normalized_pnl = self._normalize_pnl(pnl)
        if not labels:
            raise ValueError("no regime labels were supplied")
        normalized_labels = [self._label_dict(label) for label in labels]
        self._validate_windows(normalized_labels)
        views = {
            "classification": self._join(normalized_pnl, normalized_labels, "classification"),
            "trend": self._join(normalized_pnl, normalized_labels, "trend_regime"),
            "volatility": self._join(normalized_pnl, normalized_labels, "volatility_regime"),
        }
        classification = views["classification"]
        sufficient = [item for item in classification.values() if item["sufficient_evidence"]]
        if not sufficient:
            raise ValueError(
                "no regime has sufficient observations for a diagnostic score; "
                "inspect the raw insufficient-data breakdown"
            )
        score = sum(item["mean_pnl"] >= 0.0 for item in sufficient) / len(sufficient)
        matched_dates = sorted({date_value for item in classification.values() for date_value in item["dates"]})
        unmatched_pnl_dates = sorted(set(normalized_pnl) - set(matched_dates))
        return SubCheckResult(
            check_name=self.check_name,
            probability_of_real=float(score),
            reasoning=self._reasoning(classification, unmatched_pnl_dates),
            details={
                "trial_id": trial_id,
                "region": region,
                "universe": universe,
                "min_observations": self.min_observations,
                "pnl_semantics": "date-keyed Trial Record PnL; units are not assumed to be percentage returns",
                "score_semantics": "fraction of sufficiently sampled classification regimes with non-negative mean PnL; diagnostic, not a calibrated probability",
                "matched_observation_count": len(matched_dates),
                "unmatched_pnl_dates": unmatched_pnl_dates,
                "label_windows": normalized_labels,
                "breakdowns": views,
            },
        )

    def _join(self, pnl: Mapping[str, float], labels: Sequence[dict[str, Any]], field: str) -> dict[str, dict[str, Any]]:
        groups: dict[str, list[tuple[str, float]]] = {}
        for label in labels:
            key = label[field]
            window_dates = [day for day in pnl if label["window_start"] <= day <= label["window_end"]]
            groups.setdefault(key, []).extend((day, pnl[day]) for day in window_dates)
        result: dict[str, dict[str, Any]] = {}
        for key, observations in groups.items():
            observations.sort()
            dates = [day for day, _ in observations]
            values = [value for _, value in observations]
            count = len(values)
            mean = sum(values) / count if count else None
            std = self._sample_std(values)
            result[key] = {
                "regime": key,
                "dates": dates,
                "window_coverage": self._coverage(labels, field, key),
                "observation_count": count,
                "total_pnl": sum(values) if values else None,
                "mean_pnl": mean,
                "sample_std_pnl": std,
                "positive_observation_fraction": (sum(value > 0 for value in values) / count if count else None),
                "sufficient_evidence": count >= self.min_observations,
                "insufficient_reason": None if count >= self.min_observations else f"{count} observations; minimum is {self.min_observations}",
            }
        return result

    @staticmethod
    def _coverage(labels: Sequence[dict[str, Any]], field: str, key: str) -> list[dict[str, Any]]:
        return [
            {"window_start": label["window_start"], "window_end": label["window_end"], "observation_count": label["observation_count"], "classification": label["classification"]}
            for label in labels if label[field] == key
        ]

    @staticmethod
    def _sample_std(values: Sequence[float]) -> float | None:
        if len(values) < 2:
            return None
        mean = sum(values) / len(values)
        return math.sqrt(sum((value - mean) ** 2 for value in values) / (len(values) - 1))

    @staticmethod
    def _label_dict(label: Any) -> dict[str, Any]:
        if hasattr(label, "to_dict"):
            value = label.to_dict()
        elif isinstance(label, Mapping):
            value = dict(label)
        else:
            value = asdict(label)
        required = ("window_start", "window_end", "observation_count", "classification", "trend_regime", "volatility_regime")
        missing = [key for key in required if key not in value]
        if missing:
            raise ValueError(f"regime label missing required fields: {missing}")
        for key in ("window_start", "window_end"):
            if not isinstance(value[key], str):
                raise TypeError(f"regime label {key} must be an ISO date string")
            date.fromisoformat(value[key])
        return value

    @staticmethod
    def _normalize_pnl(pnl: Mapping[str, Any]) -> dict[str, float]:
        if not isinstance(pnl, Mapping) or not pnl:
            raise ValueError("PnL must be a non-empty date-to-number mapping")
        output: dict[str, float] = {}
        for key, value in pnl.items():
            if not isinstance(key, str):
                raise TypeError("PnL dates must be ISO date strings")
            date.fromisoformat(key)
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
                raise ValueError(f"invalid PnL value for {key!r}")
            if key in output:
                raise ValueError(f"duplicate PnL date: {key}")
            output[key] = float(value)
        return dict(sorted(output.items()))

    @staticmethod
    def _parse_dates(pnl: Mapping[str, Any]) -> list[date]:
        return [date.fromisoformat(key) for key in pnl]

    @staticmethod
    def _validate_windows(labels: Sequence[dict[str, Any]]) -> None:
        ordered = sorted(labels, key=lambda item: item["window_start"])
        for previous, current in zip(ordered, ordered[1:]):
            if current["window_start"] <= previous["window_end"]:
                raise ValueError("overlapping regime windows are ambiguous for daily PnL attribution")

    @staticmethod
    def _reasoning(classification: Mapping[str, dict[str, Any]], unmatched: Sequence[str]) -> str:
        limited = [key for key, item in classification.items() if not item["sufficient_evidence"]]
        positive = [key for key, item in classification.items() if item["sufficient_evidence"] and item["mean_pnl"] >= 0]
        negative = [key for key, item in classification.items() if item["sufficient_evidence"] and item["mean_pnl"] < 0]
        message = f"Sufficient regimes with non-negative mean PnL: {positive}; negative: {negative}."
        if limited:
            message += f" Limited-evidence regimes excluded from the diagnostic score: {limited}."
        if unmatched:
            message += f" {len(unmatched)} PnL dates had no 4.1 window label."
        return message
