from core.critic.critic_ai import AgentVerdictEnvelope
from core.skeptic import SkepticAI
from memory_bank.ingest_api import MemoryBankWriter
from memory_bank.query_api import MemoryBankQueryAPI
from storage.trial_record_storage import TrialRecordStorage


def setup(tmp_path):
    storage = TrialRecordStorage(tmp_path / "skeptic.db")
    writer = MemoryBankWriter(storage); query = MemoryBankQueryAPI(storage)
    return storage, writer, query, SkepticAI(query, writer)


def add(writer, expression, pnl):
    return writer.log_trial({"expression_text": expression, "pnl_series": pnl, "final_decision": "kept", "defender_verdict": {"probability_of_real": .8}})


def test_planted_lookahead_and_clean_control_persist(tmp_path):
    storage, writer, query, skeptic = setup(tmp_path)
    bad = add(writer, "rank(ts_delay(close, -1))", {"2026-01-01": 1, "2026-01-02": 1, "2026-01-03": 1})
    clean = add(writer, "rank(ts_delay(close, 1))", {"2026-01-01": 1, "2026-01-02": 1, "2026-01-03": 1})
    bad_result = skeptic.evaluate(bad); clean_result = skeptic.evaluate(clean)
    assert isinstance(bad_result, AgentVerdictEnvelope)
    assert bad_result.verdict == "suspected_issue" and bad_result.verdict_payload["lookahead_suspected"]
    assert not clean_result.verdict_payload["lookahead_suspected"]
    assert query.get_by_id(bad).skeptic_verdict["agent_name"] == "skeptic_ai"
    assert query.get_by_id(bad).leakage_verdict is None
    assert query.get_by_id(bad).final_decision == "kept"
    storage.close()


def test_sensitive_robust_auditable_and_deterministic(tmp_path):
    storage, writer, _, skeptic = setup(tmp_path)
    sensitive = add(writer, "rank(close)", {"2026-01-01": 1, "2026-01-02": 1, "2026-01-03": 20})
    robust = add(writer, "rank(volume)", {"2026-01-01": 1, "2026-01-02": 1, "2026-01-03": 1, "2026-01-04": 1})
    one = skeptic.evaluate(sensitive); two = skeptic.evaluate(robust)
    assert one.verdict == "sensitive" and two.verdict == "robust_under_tests"
    for item in one.verdict_payload["perturbations"]:
        assert {"parameters", "original_measurement", "perturbed_measurement", "relative_change", "result"} <= set(item)
    assert skeptic.evaluate(robust).verdict_payload == two.verdict_payload
    storage.close()


def test_missing_pnl_is_explicit(tmp_path):
    storage, writer, _, skeptic = setup(tmp_path)
    result = skeptic.evaluate(add(writer, "rank(close)", {}))
    assert result.verdict == "insufficient_evidence" and result.verdict_payload["perturbations"] == []
    storage.close()
