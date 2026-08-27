from pathlib import Path

import pytest

from core.defender import PBOCalculator
from memory_bank.ingest_api import MemoryBankWriter
from memory_bank.query_api import MemoryBankQueryAPI
from storage.trial_record_storage import TrialRecordStorage


def test_synthetic_overfitting_example_has_high_raw_pbo():
    # The in-sample winner is systematically poor out of sample.
    result = PBOCalculator.calculate(
        {
            "winner": [3, 3, 3, 3, -1, -1, -1, -1],
            "alternative": [1, 1, 1, 1, 2, 2, 2, 2],
        },
        partition_count=2,
    )
    assert result.pbo == 1.0
    assert result.fold_count == 2
    assert result.partition_count == 2


def test_stable_candidates_have_lower_pbo_than_overfit_case():
    overfit = PBOCalculator.calculate(
        {"a": [3, 3, 3, 3, -1, -1, -1, -1], "b": [1, 1, 1, 1, 2, 2, 2, 2]},
        partition_count=2,
    )
    stable = PBOCalculator.calculate(
        {"a": [2, 3, 2, 3, 2, 3, 2, 3], "b": [-1, 1, -1, 1, -1, 1, -1, 1]},
        partition_count=2,
    )
    assert stable.pbo < overfit.pbo


def test_real_13_query_supplies_full_daily_pnl_and_auditable_output(tmp_path: Path):
    storage = TrialRecordStorage(tmp_path / "trials.db")
    writer = MemoryBankWriter(storage=storage)
    pnl = {f"2026-01-{day:02d}": value for day, value in enumerate([3, 3, 3, 3, -1, -1, -1, -1], 1)}
    target_id = writer.log_trial({"expression_text": "target", "region": "USA", "universe": "TOP3000", "pnl_series": pnl})
    writer.log_trial({"expression_text": "alternative", "region": "USA", "universe": "TOP3000", "pnl_series": {date: value for date, value in zip(pnl, [1, 1, 1, 1, 2, 2, 2, 2])}})
    check = PBOCalculator(MemoryBankQueryAPI(storage=storage), partition_count=2)
    result = check.evaluate({"trial_id": target_id})
    assert result.check_name == "pbo_cscv_calculator"
    assert result.details["pbo"] == 1.0
    assert result.details["fold_count"] == 2
    assert result.details["observation_count"] == 8
    assert len(result.details["aligned_dates"]) == 8
    assert result.probability_of_real == 0.0


def test_domain_constraints_are_explicit():
    with pytest.raises(ValueError, match="even"):
        PBOCalculator.calculate({"a": [1] * 8, "b": [2] * 8}, partition_count=3)
    with pytest.raises(ValueError, match="at least two"):
        PBOCalculator.calculate({"a": [1] * 4, "b": [2] * 4}, partition_count=4)
