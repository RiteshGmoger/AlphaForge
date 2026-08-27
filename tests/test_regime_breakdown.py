from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from core.defender import DefenderAI, RegimeBreakdown, SubCheckResult
from core.market_regime import MarketRegimeTagger, RegimePolicy
from data_fetcher.market_data import MarketBar, MarketDataAPI, MarketDataCache, MarketSeries
from memory_bank.ingest_api import MemoryBankWriter
from memory_bank.query_api import MemoryBankQueryAPI
from storage.trial_record_storage import TrialRecordStorage


def _market_api(tmp_path: Path, closes: list[float]) -> MarketDataAPI:
    dates = [f"2026-01-{index + 1:02d}" for index in range(len(closes))]
    series = MarketSeries(
        "X", "X", "USA", "index", "1d", "UTC", "fixture", "now",
        tuple(MarketBar(day, value, value, value, value, value, 1.0) for day, value in zip(dates, closes)),
    )
    class Provider:
        name = "fixture"
        def fetch(self, *, symbol, start, end, frequency):
            return series
    return MarketDataAPI(Provider(), MarketDataCache(tmp_path), {"USA": "X"})


def _labels(tmp_path: Path):
    tagger = MarketRegimeTagger(
        _market_api(tmp_path, [100, 102, 104, 106, 108, 106, 104, 102, 100, 98]),
        RegimePolicy(window_size=5, step_size=5, bull_return_threshold=0.02, bear_return_threshold=-0.02),
    )
    return tagger, tagger.tag_region(region="USA", start=date(2026, 1, 1), end=date(2026, 1, 10))


def _check(tmp_path: Path, pnl: dict[str, float], min_observations: int = 2):
    storage = TrialRecordStorage(tmp_path / "trials.db")
    writer = MemoryBankWriter(storage=storage)
    query = MemoryBankQueryAPI(storage=storage)
    trial_id = writer.log_trial({"expression_text": "rank(close)", "region": "USA", "universe": "TOP3000", "pnl_series": pnl})
    tagger, labels = _labels(tmp_path)
    return RegimeBreakdown(query, tagger, min_observations=min_observations), trial_id, labels, storage


def test_real_41_regime_dependent_case_surfaces_dependence(tmp_path: Path):
    pnl = {f"2026-01-{index + 1:02d}": value for index, value in enumerate([2, 2, 2, 2, 2, -2, -2, -2, -2, -2])}
    check, trial_id, labels, storage = _check(tmp_path, pnl)
    result = check.evaluate({"trial_id": trial_id})
    breakdown = result.details["breakdowns"]["classification"]
    bull_key = next(item.classification for item in labels if item.trend_regime == "bull")
    bear_key = next(item.classification for item in labels if item.trend_regime == "bear")
    assert breakdown[bull_key]["mean_pnl"] == pytest.approx(2.0)
    assert breakdown[bear_key]["mean_pnl"] == pytest.approx(-2.0)
    assert result.probability_of_real == pytest.approx(0.5)
    assert isinstance(result, SubCheckResult)
    storage.close()


def test_robust_multi_regime_case_has_nonnegative_means(tmp_path: Path):
    pnl = {f"2026-01-{index + 1:02d}": 1.0 for index in range(10)}
    check, trial_id, _, storage = _check(tmp_path, pnl)
    result = check.evaluate({"trial_id": trial_id})
    assert result.probability_of_real == 1.0
    assert all(item["mean_pnl"] == 1.0 for item in result.details["breakdowns"]["classification"].values())
    storage.close()


def test_alignment_reports_unmatched_pnl_and_rejects_overlapping_windows(tmp_path: Path):
    check, _, labels, storage = _check(tmp_path, {"2026-01-01": 1, "2026-01-02": 1, "2026-01-11": 1}, min_observations=2)
    result = check.evaluate_labeled({"2026-01-01": 1, "2026-01-02": 1, "2026-01-11": 1}, labels)
    assert result.details["unmatched_pnl_dates"] == ["2026-01-11"]
    overlap = [dict(labels[0].to_dict(), window_start="2026-01-05", window_end="2026-01-08") , labels[1]]
    with pytest.raises(ValueError, match="overlapping"):
        check.evaluate_labeled({"2026-01-06": 1, "2026-01-07": 1}, overlap)
    storage.close()


def test_insufficient_regime_is_explicit_and_not_scored(tmp_path: Path):
    pnl = {"2026-01-01": 1, "2026-01-02": 1, "2026-01-03": 1, "2026-01-06": -5}
    check, _, labels, storage = _check(tmp_path, pnl, min_observations=3)
    result = check.evaluate_labeled(pnl, labels)
    limited = [item for item in result.details["breakdowns"]["classification"].values() if not item["sufficient_evidence"]]
    assert limited and limited[0]["insufficient_reason"]
    assert "Limited-evidence" in result.reasoning
    storage.close()


def test_empty_invalid_and_no_label_inputs_fail_explicitly(tmp_path: Path):
    check, _, labels, storage = _check(tmp_path, {"2026-01-01": 1, "2026-01-02": 1})
    with pytest.raises(ValueError, match="non-empty"):
        check.evaluate_labeled({}, labels)
    with pytest.raises(ValueError, match="no regime labels"):
        check.evaluate_labeled({"2026-01-01": 1}, [])
    with pytest.raises(ValueError, match="invalid PnL"):
        check.evaluate_labeled({"2026-01-01": float("nan")}, labels)
    storage.close()


def test_defender_contract_and_no_simulation_dependency():
    import inspect
    import core.defender.regime_breakdown as module
    assert "SimulatorTester" not in inspect.getsource(module)
    assert "submit_simulation" not in inspect.getsource(module)


def test_real_defender_22_consumes_and_persists_27_result(tmp_path: Path):
    pnl = {f"2026-01-{index + 1:02d}": 1.0 for index in range(10)}
    check, trial_id, _, storage = _check(tmp_path, pnl)
    writer = MemoryBankWriter(storage=storage)

    class FixedCheck:
        check_name = "fixed"
        def evaluate(self, simulation_result):
            return SubCheckResult(self.check_name, 0.5, "fixed evidence")

    verdict = DefenderAI([check] + [FixedCheck() for _ in range(5)], writer).evaluate(
        {"trial_id": trial_id}, target_trial_id=trial_id
    )

    regime_result = verdict.subcheck_results[0]
    assert regime_result["check_name"] == "regime_conditioned_breakdown"
    persisted = MemoryBankQueryAPI(storage=storage).get_by_id(trial_id)
    assert persisted is not None
    assert persisted.defender_verdict["subcheck_results"][0] == regime_result
    storage.close()
