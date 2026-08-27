from pathlib import Path

from memory_bank.ingest_api import MemoryBankWriter
from memory_bank.query_api import MemoryBankQueryAPI
from memory_bank.regret_ledger import RegretLedger
from storage.trial_record_storage import TrialRecordStorage

def test_regret_report_flags_only_later_disagreement(tmp_path: Path) -> None:
    storage = TrialRecordStorage(tmp_path / "trials.db")
    writer = MemoryBankWriter(storage=storage)
    query = MemoryBankQueryAPI(storage=storage)
    ids = []
    for expression, reasoning in (("alpha_a", "trivial"), ("alpha_b", "duplicate"), ("alpha_c", "rule")):
        ids.append(writer.log_trial({"expression_text": expression, "critic_verdict": {
            "agent_name": "critic_ai", "agent_version": "2.1.0",
            "target_trial_id": "pending", "verdict": "fail", "score": 0.0,
            "confidence": 1.0, "reasoning": reasoning, "model": "test",
            "prompt": "test", "timestamp": "2026-01-01T00:00:00+00:00",
        }}))
    outcomes = {ids[0]: {"verdict": "fail", "reasoning": "still trivial"}, ids[1]: {"verdict": "pass", "reasoning": "later result was robust"}, ids[2]: {"verdict": "fail", "reasoning": "still invalid"}}
    report = RegretLedger(query).re_evaluate(lambda record: outcomes[record.trial_id])
    assert report.evaluated_count == 3
    assert report.disagreement_count == 1
    flagged = [entry for entry in report.entries if entry.disagreement]
    assert flagged[0].trial_id == ids[1]
    assert flagged[0].original_critic_verdict["verdict"] == "fail"
    assert flagged[0].later_outcome["verdict"] == "pass"
    assert query.get_by_id(ids[1]).critic_verdict["reasoning"] == "duplicate"

def test_non_rejected_trials_are_not_evaluated(tmp_path: Path) -> None:
    storage = TrialRecordStorage(tmp_path / "trials.db")
    writer = MemoryBankWriter(storage=storage)
    writer.log_trial({"expression_text": "clean", "critic_verdict": {"verdict": "pass", "reasoning": "ok"}})
    calls = []
    report = RegretLedger(MemoryBankQueryAPI(storage=storage)).re_evaluate(lambda record: calls.append(record.trial_id) or {"verdict": "pass"})
    assert report.evaluated_count == 0
    assert calls == []
