from datetime import datetime, timezone

from core.multiple_testing import MultipleTestingBudgetTracker, MultipleTestingConfig
from memory_bank.query_api import MemoryBankQueryAPI
from storage.trial_record_storage import TrialRecord, TrialRecordStorage


def _record(i, stamp, decision=None):
    return TrialRecord(trial_id=f"t{i}", created_at=stamp, expression_text=f"x{i}", final_decision=decision)


def test_quarter_budget_and_boundaries(tmp_path):
    store = TrialRecordStorage(tmp_path / "m.db")
    for rec in [_record(1, "2026-01-01T00:00:00+00:00", "rejected"), _record(2, "2026-03-31T23:59:59+00:00", "kept"), _record(3, "2026-04-01T00:00:00+00:00")]:
        store.create_trial(rec)
    result = MultipleTestingBudgetTracker(MemoryBankQueryAPI(storage=store), MultipleTestingConfig(.05, 10)).status("2026-Q1")
    assert result.trial_count == 2
    assert result.budget_consumed == .01
    assert result.status == "within_budget"
    assert result.counted_trial_ids == ("t1", "t2")


def test_over_budget_and_empty(tmp_path):
    store = TrialRecordStorage(tmp_path / "m.db")
    for i in range(3):
        store.create_trial(_record(i, f"2026-07-0{i+1}T00:00:00+00:00"))
    tracker = MultipleTestingBudgetTracker(MemoryBankQueryAPI(storage=store), MultipleTestingConfig(.05, 2))
    assert tracker.status("2026-Q3").status == "over_budget"
    assert tracker.status("2026-Q2").trial_count == 0
