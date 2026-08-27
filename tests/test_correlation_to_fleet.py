from __future__ import annotations

import inspect
from pathlib import Path

import pytest

from core.defender import CorrelationToFleetWrapper, DefenderAI, SubCheckResult
from core.mining import CorrelationFleetMonitor, CorrelationTracker
from memory_bank.ingest_api import MemoryBankWriter
from memory_bank.query_api import MemoryBankQueryAPI
from storage.trial_record_storage import TrialRecord, TrialRecordStorage


DATES = ["2026-01-01", "2026-01-02", "2026-01-03", "2026-01-04"]


def _series(values: list[float]) -> dict[str, float]:
    return dict(zip(DATES, values))


def _record(trial_id: str, values: list[float]) -> TrialRecord:
    return TrialRecord(
        trial_id=trial_id,
        created_at=f"2026-01-0{len(trial_id)}T00:00:00+00:00",
        expression_text=f"rank({trial_id})",
        pnl_series=_series(values),
        final_decision="kept",
    )


def _real_monitor(tmp_path: Path) -> tuple[CorrelationFleetMonitor, TrialRecordStorage]:
    storage = TrialRecordStorage(tmp_path / "fleet.db")
    storage.create_trial(_record("trend", [1.0, 2.0, 3.0, 4.0]))
    monitor = CorrelationFleetMonitor(
        MemoryBankQueryAPI(storage=storage),
        CorrelationTracker(tmp_path / "correlations.db"),
    )
    return monitor, storage


@pytest.mark.parametrize(
    ("candidate", "expected_correlation", "expected_score"),
    [
        ([2.0, 4.0, 6.0, 8.0], 1.0, 0.0),
        ([1.0, -1.0, -1.0, 1.0], 0.0, 1.0),
    ],
    ids=["correlated", "uncorrelated"],
)
def test_real_32_output_is_preserved_without_information_loss(
    tmp_path: Path,
    candidate: list[float],
    expected_correlation: float,
    expected_score: float,
) -> None:
    monitor, storage = _real_monitor(tmp_path)
    payload = {
        "expression_text": "rank(candidate)",
        "pnl_series": _series(candidate),
    }
    raw = monitor.evaluate_candidate(
        expression=payload["expression_text"],
        returns=payload["pnl_series"],
    )
    adapted = CorrelationToFleetWrapper(monitor).evaluate(payload)

    assert raw["pairwise"]["trend"] == pytest.approx(expected_correlation)
    assert raw["probability_of_real"] == pytest.approx(expected_score)
    assert adapted.details == raw
    assert adapted.probability_of_real == raw["probability_of_real"]
    assert adapted.reasoning == raw["reasoning"]
    storage.close()


class FixedCheck:
    def __init__(self, name: str) -> None:
        self.check_name = name

    def evaluate(self, simulation_result: object) -> SubCheckResult:
        return SubCheckResult(self.check_name, 0.5, f"{self.check_name} complete")


def test_real_32_result_flows_through_defender_22_and_memory_bank(
    tmp_path: Path,
) -> None:
    monitor, fleet_storage = _real_monitor(tmp_path)
    defender_storage = TrialRecordStorage(tmp_path / "defender.db")
    writer = MemoryBankWriter(storage=defender_storage)
    query = MemoryBankQueryAPI(storage=defender_storage)
    trial_id = writer.log_trial({"expression_text": "rank(candidate)"})
    defender = DefenderAI(
        [CorrelationToFleetWrapper(monitor)]
        + [FixedCheck(f"check-{index}") for index in range(5)],
        writer,
    )

    verdict = defender.evaluate(
        {"expression_text": "rank(candidate)", "pnl_series": _series([2, 4, 6, 8])},
        target_trial_id=trial_id,
    )

    raw = monitor.evaluate_candidate(
        expression="rank(candidate)", returns=_series([2, 4, 6, 8])
    )
    correlation_result = verdict.subcheck_results[0]
    assert correlation_result["check_name"] == "correlation_to_fleet"
    assert correlation_result["details"] == raw
    persisted = query.get_by_id(trial_id)
    assert persisted is not None
    assert persisted.defender_verdict["subcheck_results"][0]["details"] == raw
    fleet_storage.close()
    defender_storage.close()


def test_real_32_failures_propagate_instead_of_becoming_safe_results(
    tmp_path: Path,
) -> None:
    monitor, storage = _real_monitor(tmp_path)
    wrapper = CorrelationToFleetWrapper(monitor)

    with pytest.raises(ValueError, match="non-empty"):
        wrapper.evaluate({"expression_text": "rank(candidate)", "pnl_series": {}})
    with pytest.raises(ValueError, match="provide pnl_series or returns"):
        wrapper.evaluate({"expression_text": "rank(candidate)"})
    with pytest.raises(ValueError, match="provide expression_text"):
        wrapper.evaluate({"pnl_series": _series([1, 2, 3, 4])})
    storage.close()


def test_empty_fleet_is_explicitly_no_evidence_not_fake_safe(tmp_path: Path) -> None:
    storage = TrialRecordStorage(tmp_path / "empty.db")
    monitor = CorrelationFleetMonitor(MemoryBankQueryAPI(storage=storage))

    result = CorrelationToFleetWrapper(monitor).evaluate(
        {"expression_text": "rank(candidate)", "pnl_series": _series([1, 2, 3, 4])}
    )

    assert result.probability_of_real == 0.0
    assert result.details["fleet_member_ids"] == []
    assert result.details["evaluated_pair_count"] == 0
    assert "no redundancy evidence" in result.reasoning.lower()
    storage.close()


def test_26_is_only_an_adapter_and_has_no_simulation_dependency() -> None:
    import core.defender.correlation_to_fleet as module

    source = inspect.getsource(module)
    assert "calculate_pairwise_correlation" not in source
    assert "CorrelationTracker" not in source
    assert "SimulatorTester" not in source
    assert "submit_simulation" not in source
    assert "requests" not in source
