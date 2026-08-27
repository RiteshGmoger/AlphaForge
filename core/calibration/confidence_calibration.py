"""Module 5.4: read-only confidence calibration reporting.

Only explicitly declared probability semantics are scored. Existing AlphaForge
agent fields are intentionally not silently converted: Critic/Skeptic
``confidence`` values are subjective verdict confidence, while Defender's
``probability_of_real`` is a bounded evidence score, not a calibrated event
probability. Those sources therefore report as unavailable unless a caller
provides an explicit semantic mapping.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable, Mapping, Optional

from memory_bank.query_api import MemoryBankQueryAPI


@dataclass(frozen=True)
class CalibrationSourceSpec:
    """Declares when a verdict field may be interpreted as a probability."""

    source: str
    verdict_field: str
    confidence_field: str = "confidence"
    event: str = "survival"
    semantics: str = ""
    compatible: bool = False


@dataclass(frozen=True)
class CalibrationObservation:
    observation_id: str
    trial_id: str
    source: str
    prediction: float
    outcome: int
    timestamp: str
    outcome_timestamp: Optional[str]
    source_verdict_id: str
    region: Optional[str] = None
    universe: Optional[str] = None


@dataclass(frozen=True)
class CalibrationBin:
    lower: float
    upper: float
    count: int
    mean_prediction: Optional[float]
    observed_frequency: Optional[float]


@dataclass(frozen=True)
class CalibrationMetric:
    source: str
    status: str
    observation_count: int
    brier_score: Optional[float]
    mean_prediction: Optional[float]
    observed_frequency: Optional[float]
    bias: Optional[float]
    period_start: Optional[str]
    period_end: Optional[str]
    outcome_definition: str
    observations: tuple[CalibrationObservation, ...] = ()
    bins: tuple[CalibrationBin, ...] = ()
    limitations: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "status": self.status,
            "observation_count": self.observation_count,
            "brier_score": self.brier_score,
            "mean_prediction": self.mean_prediction,
            "observed_frequency": self.observed_frequency,
            "bias": self.bias,
            "period_start": self.period_start,
            "period_end": self.period_end,
            "outcome_definition": self.outcome_definition,
            "observations": [observation.__dict__ for observation in self.observations],
            "bins": [item.__dict__ for item in self.bins],
            "limitations": list(self.limitations),
        }


@dataclass(frozen=True)
class CalibrationReport:
    status: str
    metrics: tuple[CalibrationMetric, ...]
    recent_metrics: tuple[CalibrationMetric, ...]
    total_records_scanned: int
    duplicate_observations_removed: int
    outcome_definition: str
    limitations: tuple[str, ...] = ()
    prior_source: Optional[str] = None
    prior_record_count: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "metrics": [metric.to_dict() for metric in self.metrics],
            "recent_metrics": [metric.to_dict() for metric in self.recent_metrics],
            "total_records_scanned": self.total_records_scanned,
            "duplicate_observations_removed": self.duplicate_observations_removed,
            "outcome_definition": self.outcome_definition,
            "limitations": list(self.limitations),
            "prior_source": self.prior_source,
            "prior_record_count": self.prior_record_count,
        }


class ConfidenceCalibrationTracker:
    """Read-only calibration analytics over real 1.3 Trial Records."""

    OUTCOME_DEFINITION = (
        "outcome=1 when final_decision is kept or submitted; "
        "outcome=0 when final_decision is rejected; pending and retired-only "
        "records are excluded; submitted is not accepted"
    )

    DEFAULT_SOURCES = (
        CalibrationSourceSpec(
            "critic_ai", "critic_verdict", semantics="subjective confidence in screening verdict", compatible=False
        ),
        CalibrationSourceSpec(
            "defender_ai", "defender_verdict", confidence_field="probability_of_real",
            semantics="bounded aggregate evidence score, explicitly not a calibrated probability", compatible=False
        ),
        CalibrationSourceSpec(
            "skeptic_ai", "skeptic_verdict", semantics="subjective confidence in adversarial finding", compatible=False
        ),
        CalibrationSourceSpec(
            "judge_ai", "judge_verdict", semantics="no confidence field in current Judge contract", compatible=False
        ),
    )

    def __init__(
        self,
        query_api: Optional[MemoryBankQueryAPI] = None,
        *,
        minimum_observations: int = 5,
        recent_days: int = 30,
        bin_count: int = 10,
        source_specs: Optional[Iterable[CalibrationSourceSpec]] = None,
        db_path: str = "generation_two_memory_bank.db",
        prior: Any | None = None,
    ) -> None:
        if minimum_observations < 1:
            raise ValueError("minimum_observations must be positive")
        if recent_days < 1:
            raise ValueError("recent_days must be positive")
        if bin_count < 1:
            raise ValueError("bin_count must be positive")
        self.query_api = query_api or MemoryBankQueryAPI(db_path=db_path)
        self.minimum_observations = minimum_observations
        self.recent_days = recent_days
        self.bin_count = bin_count
        self.source_specs = tuple(source_specs or self.DEFAULT_SOURCES)
        self.prior = prior

    def report(
        self,
        *,
        now: Optional[datetime] = None,
        sources: Optional[Iterable[str]] = None,
    ) -> CalibrationReport:
        records = self.query_api.query(include_archived=True)
        requested = set(sources) if sources is not None else None
        observations: list[CalibrationObservation] = []
        unavailable: list[CalibrationMetric] = []
        duplicate_count = 0
        seen: set[str] = set()
        for spec in self.source_specs:
            if requested is not None and spec.source not in requested:
                continue
            if not spec.compatible:
                unavailable.append(self._unavailable_metric(spec))
                continue
            for record in records:
                observation = self._observation(record, spec)
                if observation is None:
                    continue
                if observation.observation_id in seen:
                    duplicate_count += 1
                    continue
                seen.add(observation.observation_id)
                observations.append(observation)

        metrics = list(unavailable)
        for source in sorted({item.source for item in observations}):
            metrics.append(self._metric(source, [item for item in observations if item.source == source]))
        metrics.sort(key=lambda item: item.source)
        reference_now = _as_utc(now or datetime.now(timezone.utc))
        cutoff = reference_now - timedelta(days=self.recent_days)
        recent = [item for item in observations if _parse_time(item.timestamp) is not None and _parse_time(item.timestamp) >= cutoff]
        recent_metrics = [self._metric(source, [item for item in recent if item.source == source]) for source in sorted({item.source for item in recent})]
        status = "OK" if any(item.status == "OK" for item in metrics) else "INSUFFICIENT_DATA"
        limitations = (
            "Calibration is reporting-only; no agent, prompt, threshold, or routing behavior is modified.",
            "Synthetic or explicitly mapped probability semantics must not be presented as proof of production calibration.",
        ) + self._prior_limitations()
        return CalibrationReport(
            status, tuple(metrics), tuple(recent_metrics), len(records), duplicate_count,
            self.OUTCOME_DEFINITION, limitations, *self._prior_provenance(),
        )

    def report_observations(self, observations: Iterable[CalibrationObservation]) -> CalibrationReport:
        """Score explicit probability observations for deterministic tests/tools."""
        unique: dict[str, CalibrationObservation] = {}
        duplicates = 0
        for observation in observations:
            self._validate_observation(observation)
            if observation.observation_id in unique:
                duplicates += 1
                continue
            unique[observation.observation_id] = observation
        values = list(unique.values())
        metrics = tuple(self._metric(source, [item for item in values if item.source == source]) for source in sorted({item.source for item in values}))
        status = "OK" if any(item.status == "OK" for item in metrics) else "INSUFFICIENT_DATA"
        return CalibrationReport(
            status, metrics, (), len(values), duplicates, self.OUTCOME_DEFINITION,
            self._prior_limitations(), *self._prior_provenance(),
        )

    def _prior_limitations(self) -> tuple[str, ...]:
        """Carry the seed's own caveats into the report that cites it.

        A prior accepted but never surfaced would be indistinguishable from no
        prior at all, and its limitations -- the seed is an empirical read, not a
        calibrated production probability -- belong wherever its provenance is
        shown.
        """
        limitations = getattr(self.prior, "limitations", None) or ()
        return tuple(str(item) for item in limitations)

    def _prior_provenance(self) -> tuple[Optional[str], int]:
        if self.prior is None:
            return None, 0
        source = getattr(self.prior, "source", None)
        count = getattr(self.prior, "record_count", 0)
        return (str(source) if source else None), int(count or 0)

    def _observation(self, record: Any, spec: CalibrationSourceSpec) -> Optional[CalibrationObservation]:
        if record.final_decision not in {"kept", "submitted", "rejected"}:
            return None
        verdict = getattr(record, spec.verdict_field, None)
        if not isinstance(verdict, Mapping):
            return None
        prediction = verdict.get(spec.confidence_field)
        if isinstance(prediction, bool) or not isinstance(prediction, (int, float)) or not 0.0 <= float(prediction) <= 1.0:
            return None
        outcome = 1 if record.final_decision in {"kept", "submitted"} else 0
        source_id = verdict.get("verdict_id") or verdict.get("timestamp") or _stable_id(verdict)
        return CalibrationObservation(
            observation_id=f"{record.trial_id}:{spec.source}:{source_id}",
            trial_id=record.trial_id,
            source=spec.source,
            prediction=float(prediction),
            outcome=outcome,
            timestamp=record.created_at,
            outcome_timestamp=None,
            source_verdict_id=str(source_id),
            region=record.region,
            universe=record.universe,
        )

    def _metric(self, source: str, observations: list[CalibrationObservation]) -> CalibrationMetric:
        observations.sort(key=lambda item: (item.timestamp, item.trial_id, item.observation_id))
        limitations: list[str] = []
        if len(observations) < self.minimum_observations:
            limitations.append(f"At least {self.minimum_observations} observations are required by project policy.")
        status = "OK" if len(observations) >= self.minimum_observations else "INSUFFICIENT_DATA"
        if not observations:
            return CalibrationMetric(source, status, 0, None, None, None, None, None, None, self.OUTCOME_DEFINITION, (), (), tuple(limitations + ["No compatible probability observations were found."]))
        predictions = [item.prediction for item in observations]
        outcomes = [item.outcome for item in observations]
        brier = sum((prediction - outcome) ** 2 for prediction, outcome in zip(predictions, outcomes)) / len(observations)
        bins = self._bins(observations)
        return CalibrationMetric(
            source, status, len(observations), round(brier, 10), round(sum(predictions) / len(predictions), 10),
            round(sum(outcomes) / len(outcomes), 10), round(sum(prediction - outcome for prediction, outcome in zip(predictions, outcomes)) / len(observations), 10),
            observations[0].timestamp, observations[-1].timestamp, self.OUTCOME_DEFINITION,
            tuple(observations), tuple(bins), tuple(limitations),
        )

    def _bins(self, observations: list[CalibrationObservation]) -> list[CalibrationBin]:
        bins: list[CalibrationBin] = []
        width = 1.0 / self.bin_count
        for index in range(self.bin_count):
            lower = index * width
            upper = 1.0 if index == self.bin_count - 1 else (index + 1) * width
            selected = [item for item in observations if (lower <= item.prediction < upper) or (index == self.bin_count - 1 and item.prediction == 1.0)]
            bins.append(CalibrationBin(lower, upper, len(selected), round(sum(item.prediction for item in selected) / len(selected), 10) if selected else None, round(sum(item.outcome for item in selected) / len(selected), 10) if selected else None))
        return bins

    def _unavailable_metric(self, spec: CalibrationSourceSpec) -> CalibrationMetric:
        return CalibrationMetric(spec.source, "UNAVAILABLE_SEMANTICS", 0, None, None, None, None, None, None, self.OUTCOME_DEFINITION, limitations=(f"Not scored: {spec.semantics}.",))

    @staticmethod
    def _validate_observation(observation: CalibrationObservation) -> None:
        if not observation.trial_id or not observation.source or not observation.observation_id:
            raise ValueError("calibration observation identity fields must be non-empty")
        if not 0.0 <= observation.prediction <= 1.0:
            raise ValueError("prediction must be between 0 and 1")
        if observation.outcome not in {0, 1}:
            raise ValueError("outcome must be binary 0 or 1")


def _as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def _parse_time(value: str) -> Optional[datetime]:
    try:
        return _as_utc(datetime.fromisoformat(value))
    except (TypeError, ValueError):
        return None


def _stable_id(value: Mapping[str, Any]) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()[:16]
