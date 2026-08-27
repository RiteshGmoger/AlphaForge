from pathlib import Path

import pytest

from core.defender import CrossRegionTransferTester
from core.simulator_tester import SimulationResult, SimulationSettings
from memory_bank.ingest_api import MemoryBankWriter
from memory_bank.query_api import MemoryBankQueryAPI
from storage.backtest_storage import BacktestStorage
from storage.trial_record_storage import TrialRecordStorage


def _result(expression: str, region: str, success: bool, sharpe: float) -> SimulationResult:
    return SimulationResult(
        template=expression,
        region=region,
        settings=SimulationSettings(region=region),
        success=success,
        sharpe=sharpe,
        fitness=sharpe / 2,
        returns=sharpe / 10,
        alpha_id=f"{region}-alpha",
    )


def _tester(tmp_path: Path, expression: str):
    trials = TrialRecordStorage(tmp_path / "trials.db")
    writer = MemoryBankWriter(storage=trials)
    trial_id = writer.log_trial({"expression_text": expression, "region": "USA", "universe": "TOP3000"})
    backtests = BacktestStorage(str(tmp_path / "backtests.db"))
    return CrossRegionTransferTester(MemoryBankQueryAPI(storage=trials), backtests), backtests, trial_id


def test_known_transfer_uses_real_simulator_storage_and_13(tmp_path: Path) -> None:
    expression = "rank(close)"
    tester, storage, trial_id = _tester(tmp_path, expression)
    for region, sharpe in (("EUR", 1.2), ("GLB", 1.1), ("IND", 0.9)):
        assert storage.store_result(_result(expression, region, True, sharpe))
    output = tester.evaluate({"trial_id": trial_id})
    assert output.details["classification"] == "transfers"
    assert output.probability_of_real == 1.0
    assert {item["region"] for item in output.details["regional_evidence"]} == {"EUR", "GLB", "IND"}


def test_known_non_transfer_preserves_regional_evidence(tmp_path: Path) -> None:
    expression = "ts_rank(volume, 20)"
    tester, storage, trial_id = _tester(tmp_path, expression)
    storage.store_result(_result(expression, "EUR", True, 1.0))
    storage.store_result(_result(expression, "GLB", False, -0.2))
    storage.store_result(_result(expression, "IND", True, 0.7))
    output = tester.evaluate({"target_trial_id": trial_id})
    assert output.details["classification"] == "does_not_transfer"
    assert output.probability_of_real == pytest.approx(2 / 3)
    glb = next(item for item in output.details["regional_evidence"] if item["region"] == "GLB")
    assert glb["classification"] == "failed_transfer"
    assert glb["sharpe"] == -0.2


def test_missing_existing_results_does_not_trigger_simulation(tmp_path: Path) -> None:
    tester, _, trial_id = _tester(tmp_path, "rank(open)")
    with pytest.raises(ValueError, match="no existing"):
        tester.evaluate({"trial_id": trial_id})
