from pathlib import Path
import pytest
from core.defender import CorrelationToFleetWrapper
from core.mining import CorrelationFleetMonitor, CorrelationTracker
from memory_bank.query_api import MemoryBankQueryAPI
from storage.trial_record_storage import TrialRecord, TrialRecordStorage

DATES = ["2026-01-01", "2026-01-02", "2026-01-03", "2026-01-04"]
def series(values): return dict(zip(DATES, values))
def record(trial_id, values, decision="kept", archived_at=None):
    return TrialRecord(trial_id=trial_id, created_at=f"2026-01-0{len(trial_id)}T00:00:00+00:00", expression_text=f"rank({trial_id})", pnl_series=series(values), final_decision=decision, archived_at=archived_at)

@pytest.fixture
def monitor(tmp_path: Path):
    storage = TrialRecordStorage(tmp_path / "memory.db")
    for item in (record("A", [1,2,3,4]), record("B", [2,4,6,8], "submitted"), record("C", [4,3,2,1]), record("D", [1,-1,-1,1]), record("rejected", [1,2,3,4], "rejected"), record("pending", [1,2,3,4], None), record("archived", [1,2,3,4], "kept", "2026-02-01")):
        storage.create_trial(item)
    yield CorrelationFleetMonitor(MemoryBankQueryAPI(storage=storage), CorrelationTracker(tmp_path / "unused.db"))
    storage.close()

def test_hand_computed_multi_member_matrix_and_real_13_selection(monitor):
    result = monitor.build_matrix()
    assert result["member_ids"] == ["A", "B", "C", "D"]
    assert result["matrix"]["A"]["B"] == pytest.approx(1.0)
    assert result["matrix"]["A"]["C"] == pytest.approx(-1.0)
    assert result["matrix"]["A"]["D"] == pytest.approx(0.0)
    for left in result["member_ids"]:
        assert result["matrix"][left][left] == 1.0
        for right in result["member_ids"]:
            assert result["matrix"][left][right] == result["matrix"][right][left]

def test_candidate_query_and_real_26_compatibility(monitor):
    raw = monitor.evaluate_candidate(expression="rank(candidate)", returns=series([1,2,3,4]))
    assert raw["pairwise"]["A"] == pytest.approx(1.0)
    assert raw["pairwise"]["C"] == pytest.approx(-1.0)
    assert raw["probability_of_real"] == pytest.approx(0.0)
    wrapped = CorrelationToFleetWrapper(monitor).evaluate({"expression_text": "rank(candidate)", "pnl_series": series([1,2,3,4])})
    assert wrapped.details["pairwise"] == raw["pairwise"]

def test_empty_one_member_missing_and_invalid_inputs(tmp_path: Path):
    empty_storage = TrialRecordStorage(tmp_path / "empty.db")
    empty = CorrelationFleetMonitor(MemoryBankQueryAPI(storage=empty_storage))
    assert empty.build_matrix()["matrix"] == {}
    empty_result = empty.evaluate_candidate(expression="x", returns=[1,2])
    assert empty_result["probability_of_real"] == 0.0
    assert "no redundancy evidence" in empty_result["reasoning"].lower()
    one_storage = TrialRecordStorage(tmp_path / "one.db")
    one_storage.create_trial(record("A", [1,1,1,1]))
    one = CorrelationFleetMonitor(MemoryBankQueryAPI(storage=one_storage))
    assert one.build_matrix()["matrix"] == {"A": {"A": 1.0}}
    assert one.evaluate_candidate(expression="x", returns=series([1,2,3]))["pairwise"]["A"] is None
    with pytest.raises(ValueError): one.evaluate_candidate(expression="x", returns=[])
    with pytest.raises(ValueError): one.evaluate_candidate(expression=" ", returns=[1,2])
    empty_storage.close(); one_storage.close()

def test_real_tracker_alignment_mismatch_and_bad_data():
    tracker = CorrelationTracker(":memory:")
    assert tracker.calculate_pairwise_correlation({"d1":1,"d2":2,"x":99}, {"d1":2,"d2":4}) == pytest.approx(1.0)
    assert tracker.calculate_pairwise_correlation([1,2], [1]) is None
    with pytest.raises(ValueError): tracker.calculate_pairwise_correlation([1,"bad"], [1,2])
