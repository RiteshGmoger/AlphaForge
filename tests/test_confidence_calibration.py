from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from core.calibration import (
    CalibrationObservation,
    CalibrationSourceSpec,
    ConfidenceCalibrationTracker,
)
from memory_bank.ingest_api import MemoryBankWriter
from memory_bank.query_api import MemoryBankQueryAPI
from storage.trial_record_storage import TrialRecordStorage


def _observation(identifier: str, prediction: float, outcome: int, *, source: str = "fixture", timestamp: str = "2026-01-01T00:00:00+00:00") -> CalibrationObservation:
    return CalibrationObservation(identifier, identifier, source, prediction, outcome, timestamp, None, identifier)


def _framework(tmp_path: Path):
    storage = TrialRecordStorage(str(tmp_path / "calibration.db"))
    writer = MemoryBankWriter(storage=storage)
    query = MemoryBankQueryAPI(storage=storage)
    return storage, writer, query


def test_known_brier_case_matches_hand_calculation():
    tracker = ConfidenceCalibrationTracker(minimum_observations=1)
    report = tracker.report_observations([
        _observation("a", 0.8, 1),
        _observation("b", 0.6, 0),
        _observation("c", 0.2, 0),
    ])
    expected = ((0.8 - 1) ** 2 + (0.6 - 0) ** 2 + (0.2 - 0) ** 2) / 3
    assert report.metrics[0].brier_score == round(expected, 10)


def test_perfect_calibration_has_zero_brier():
    report = ConfidenceCalibrationTracker(minimum_observations=1).report_observations([
        _observation("a", 1.0, 1), _observation("b", 0.0, 0),
    ])
    assert report.metrics[0].brier_score == 0.0


def test_overconfidence_has_high_error_and_positive_bias():
    report = ConfidenceCalibrationTracker(minimum_observations=1).report_observations([
        _observation("a", 0.95, 0), _observation("b", 0.9, 0),
    ])
    metric = report.metrics[0]
    assert metric.brier_score > 0.8
    assert metric.bias > 0


def test_underconfidence_is_reported_by_negative_bias():
    report = ConfidenceCalibrationTracker(minimum_observations=1).report_observations([
        _observation("a", 0.2, 1), _observation("b", 0.3, 1),
    ])
    metric = report.metrics[0]
    assert metric.bias < 0
    assert metric.observed_frequency > metric.mean_prediction


def test_insufficient_sample_does_not_claim_precision():
    report = ConfidenceCalibrationTracker(minimum_observations=3).report_observations([
        _observation("a", 0.8, 1),
    ])
    assert report.status == "INSUFFICIENT_DATA"
    assert report.metrics[0].status == "INSUFFICIENT_DATA"


def test_default_agent_confidence_semantics_are_separate_and_unavailable(tmp_path: Path):
    storage, writer, query = _framework(tmp_path)
    writer.log_trial({
        "trial_id": "agents",
        "expression_text": "rank(close)",
        "final_decision": "kept",
        "critic_verdict": {"confidence": 1.0, "verdict": "pass"},
        "defender_verdict": {"probability_of_real": 0.8},
        "skeptic_verdict": {"confidence": 1.0, "verdict": "robust_under_tests"},
        "judge_verdict": {"final_verdict": "KEEP"},
    })
    report = ConfidenceCalibrationTracker(query_api=query, minimum_observations=1).report()
    assert [metric.source for metric in report.metrics] == ["critic_ai", "defender_ai", "judge_ai", "skeptic_ai"]
    assert all(metric.status == "UNAVAILABLE_SEMANTICS" for metric in report.metrics)
    assert all(metric.brier_score is None for metric in report.metrics)
    storage.close()


def test_missing_outcome_is_excluded_from_real_1_3_observations(tmp_path: Path):
    storage, writer, query = _framework(tmp_path)
    writer.log_trial({"trial_id": "pending", "expression_text": "rank(close)", "critic_verdict": {"confidence": .8}})
    spec = CalibrationSourceSpec("critic_survival", "critic_verdict", compatible=True, semantics="explicit test mapping to survival")
    report = ConfidenceCalibrationTracker(query_api=query, minimum_observations=1, source_specs=[spec]).report()
    assert report.status == "INSUFFICIENT_DATA"
    assert report.metrics == ()
    storage.close()


def test_duplicate_observation_is_counted_once():
    item = _observation("same", 0.8, 1)
    report = ConfidenceCalibrationTracker(minimum_observations=1).report_observations([item, item])
    assert report.metrics[0].observation_count == 1
    assert report.duplicate_observations_removed == 1


def test_time_breakdown_is_deterministic_with_real_query_api(tmp_path: Path):
    storage, writer, query = _framework(tmp_path)
    spec = CalibrationSourceSpec("fixture_probability", "critic_verdict", compatible=True, semantics="explicit probability of survival")
    for trial_id, created_at, confidence, decision in (
        ("old", "2026-01-01T00:00:00+00:00", .9, "rejected"),
        ("recent-1", "2026-08-10T00:00:00+00:00", .9, "kept"),
        ("recent-2", "2026-08-11T00:00:00+00:00", .8, "kept"),
    ):
        writer.log_trial({"trial_id": trial_id, "created_at": created_at, "expression_text": "rank(close)", "critic_verdict": {"confidence": confidence, "timestamp": created_at}, "final_decision": decision})
    tracker = ConfidenceCalibrationTracker(query_api=query, minimum_observations=1, recent_days=30, source_specs=[spec])
    first = tracker.report(now=datetime(2026, 8, 19, tzinfo=timezone.utc)).to_dict()
    second = tracker.report(now=datetime(2026, 8, 19, tzinfo=timezone.utc)).to_dict()
    assert first == second
    assert first["metrics"][0]["observation_count"] == 3
    assert first["recent_metrics"][0]["observation_count"] == 2
    assert first["recent_metrics"][0]["brier_score"] < first["metrics"][0]["brier_score"]
    storage.close()


def test_real_1_3_integration_and_no_side_effects(tmp_path: Path):
    storage, writer, query = _framework(tmp_path)
    spec = CalibrationSourceSpec("explicit_defender_survival", "defender_verdict", confidence_field="probability_of_real", compatible=True, semantics="explicit project test mapping")
    for i, (prediction, decision) in enumerate(((.9, "kept"), (.2, "rejected"), (.7, "submitted"))):
        writer.log_trial({"trial_id": f"t{i}", "expression_text": "rank(close)", "defender_verdict": {"probability_of_real": prediction, "target_trial_id": f"t{i}"}, "final_decision": decision})
    before = [(record.trial_id, record.defender_verdict, record.final_decision) for record in query.query()]
    report = ConfidenceCalibrationTracker(query_api=query, minimum_observations=1, source_specs=[spec]).report(now=datetime(2026, 8, 19, tzinfo=timezone.utc))
    after = [(record.trial_id, record.defender_verdict, record.final_decision) for record in query.query()]
    assert report.metrics[0].observation_count == 3
    assert [item.trial_id for item in report.metrics[0].observations] == ["t0", "t1", "t2"]
    assert before == after
    storage.close()
