from core.digest import DigestGenerator
from memory_bank.ingest_api import MemoryBankWriter
from memory_bank.query_api import MemoryBankQueryAPI
from storage.trial_record_storage import TrialRecordStorage


def setup(tmp_path):
    storage = TrialRecordStorage(tmp_path / "digest.db")
    writer = MemoryBankWriter(storage)
    return storage, writer, DigestGenerator(MemoryBankQueryAPI(storage))


def add(writer, expression, decision, defender=None, critic=None, created_at=None):
    payload = {"expression_text": expression, "final_decision": decision, "defender_verdict": defender, "critic_verdict": critic}
    if created_at: payload["created_at"] = created_at
    return writer.log_trial(payload)


def test_weekly_digest_survivors_rules_and_1_8_notes(tmp_path):
    storage, writer, generator = setup(tmp_path)
    add(writer, "alpha_low", "kept", {"probability_of_real": .4, "reasoning": "weak"}, created_at="2026-08-10T10:00:00+00:00")
    top = add(writer, "alpha_top", "submitted", {"probability_of_real": .9, "reasoning": "robust"}, created_at="2026-08-11T10:00:00+00:00")
    add(writer, "alpha_bad", "rejected", critic={"verdict": "fail", "reasoning": "rule violation"}, created_at="2026-08-12T10:00:00+00:00")
    result = generator.weekly("2026-08-10T00:00:00+00:00", "2026-08-16T23:59:59+00:00")
    assert result.trial_count == 3 and result.survivor_count == 2 and result.submitted_count == 1
    assert result.content.index(top) < result.content.index("alpha_low")
    assert "rule violation" in result.content
    assert "Research Notes" in result.content and "alpha_top" in result.content
    storage.close()


def test_daily_empty_and_deterministic(tmp_path):
    storage, _, generator = setup(tmp_path)
    first = generator.daily("2026-08-10T00:00:00+00:00", "2026-08-10T23:59:59+00:00")
    second = generator.daily("2026-08-10T00:00:00+00:00", "2026-08-10T23:59:59+00:00")
    assert first.trial_count == 0
    assert "Empty period" in first.content
    assert first.content == second.content
    storage.close()


def test_query_failure_is_unavailable_not_empty():
    class Broken:
        def query(self, **kwargs): raise OSError("offline")
    result = DigestGenerator(Broken()).daily("2026-08-10T00:00:00+00:00", "2026-08-10T23:59:59+00:00")
    assert result.error.startswith("Trial data unavailable:")
    assert "Data Unavailable" in result.content


def test_large_digest_is_bounded_and_reports_shown_total(tmp_path):
    storage, writer, generator = setup(tmp_path)
    for i in range(5):
        add(writer, f"alpha_{i}", "kept", {"probability_of_real": i / 10}, created_at=f"2026-08-1{i + 1}T10:00:00+00:00")
    result = generator.weekly("2026-08-10T00:00:00+00:00", "2026-08-20T23:59:59+00:00", max_items=2)
    assert result.total_count == 5 and result.shown_count == 2
    assert "Detail records shown: 2 / 5" in result.content
    assert "alpha_4" in result.content and "alpha_3" in result.content
    assert "alpha_0" not in result.content
    storage.close()
