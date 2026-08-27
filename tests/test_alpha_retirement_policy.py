from dataclasses import replace

from core.portfolio import MarginalValueResult
from core.retirement import AlphaRetirementPolicy
from evolution.alpha_quality_monitor import AlphaHealthStatus, AlphaQualityMonitor
from memory_bank.ingest_api import MemoryBankWriter
from memory_bank.query_api import MemoryBankQueryAPI
from storage.trial_record_storage import TrialRecordStorage


def _health(alpha_id, status, *, sufficient=True, degrading=None, records=11):
    return AlphaHealthStatus(
        alpha_id=alpha_id,
        status=status,
        is_degrading=degrading,
        health_score=0.4 if status == "degrading" else 0.9,
        num_records=records,
        sufficient_history=sufficient,
        reasoning=f"synthetic {status}",
    )


def _marginal(trial_id, classification, sufficient=True):
    return MarginalValueResult(
        candidate_trial_id=trial_id,
        marginal_value_score=0.2 if classification == "LOW MARGINAL VALUE" else 0.85,
        classification=classification,
        reasoning="synthetic 2.12 evidence",
        defender_evidence={"probability_of_real": 0.8},
        fleet_evidence={"probability_of_real": 0.2},
        evidence_sufficient=sufficient,
        limitations=(),
    )


def test_plateaued_alpha_retires_and_healthy_alpha_is_kept(tmp_path):
    storage = TrialRecordStorage(tmp_path / "retirement.db")
    policy = AlphaRetirementPolicy(query_api=MemoryBankQueryAPI(storage))
    retired = policy.decide(
        _health("plateau", "degrading", degrading=True),
        _marginal("plateau", "LOW MARGINAL VALUE"),
        decision_timestamp="2026-08-18T00:00:00+00:00",
    )
    kept = policy.decide(
        _health("healthy", "healthy", degrading=False),
        _marginal("healthy", "HIGH MARGINAL VALUE"),
        decision_timestamp="2026-08-18T00:00:00+00:00",
    )
    assert retired.decision == "RETIRE"
    assert retired.resulting_tracking_status == "retired"
    assert kept.decision == "KEEP"
    assert kept.resulting_tracking_status == "active"
    storage.close()


def test_healthy_but_redundant_is_kept_without_calling_it_unhealthy(tmp_path):
    storage = TrialRecordStorage(tmp_path / "retirement.db")
    policy = AlphaRetirementPolicy(query_api=MemoryBankQueryAPI(storage))
    result = policy.decide(
        _health("redundant", "healthy", degrading=False),
        _marginal("redundant", "LOW MARGINAL VALUE"),
        decision_timestamp="2026-08-18T00:00:00+00:00",
    )
    assert result.decision == "KEEP"
    assert "healthy" in result.reasoning
    assert "health failure" in result.reasoning
    storage.close()


def test_single_bad_or_insufficient_health_observation_does_not_retire(tmp_path):
    storage = TrialRecordStorage(tmp_path / "retirement.db")
    policy = AlphaRetirementPolicy(query_api=MemoryBankQueryAPI(storage))
    result = policy.decide(
        _health("new", "insufficient_data", sufficient=False, degrading=None, records=1),
        _marginal("new", "LOW MARGINAL VALUE"),
        decision_timestamp="2026-08-18T00:00:00+00:00",
    )
    assert result.decision == "NO_DECISION"
    assert result.resulting_tracking_status == "active"
    storage.close()


def test_missing_upstream_evidence_is_explicit_no_decision(tmp_path):
    storage = TrialRecordStorage(tmp_path / "retirement.db")
    policy = AlphaRetirementPolicy(query_api=MemoryBankQueryAPI(storage))
    missing_health = policy.decide(None, _marginal("x", "LOW MARGINAL VALUE"))
    missing_marginal = policy.decide(_health("x", "degrading", degrading=True), None)
    assert missing_health.decision == "NO_DECISION"
    assert missing_marginal.decision == "NO_DECISION"
    assert missing_health.applied_trial_ids == ()
    storage.close()


def test_real_3_4_status_and_2_12_result_are_consumed_deterministically(tmp_path):
    storage = TrialRecordStorage(tmp_path / "retirement.db")
    query = MemoryBankQueryAPI(storage)
    policy = AlphaRetirementPolicy(query_api=query)
    health = _health("x", "degrading", degrading=True)
    marginal = _marginal("x", "LOW MARGINAL VALUE")
    first = policy.decide(health, marginal, decision_timestamp="2026-08-18T00:00:00+00:00")
    second = policy.decide(health, marginal, decision_timestamp="2026-08-18T00:00:00+00:00")
    assert first.to_dict() == second.to_dict()
    assert first.policy_version == "retirement-policy-v1"
    storage.close()


def test_real_1_12_family_scope_persists_and_reverses_tracking_only(tmp_path):
    storage = TrialRecordStorage(tmp_path / "retirement.db")
    writer = MemoryBankWriter(storage)
    query = MemoryBankQueryAPI(storage)
    root_id = writer.log_trial({"expression_text": "rank(close)", "final_decision": "kept"})
    child_id = writer.log_trial({"expression_text": "rank(close)", "parent_trial_ids": [root_id], "final_decision": "kept"})
    monitor = AlphaQualityMonitor()
    for sharpe in [1.0, *([0.1] * 10)]:
        monitor.track_alpha(child_id, {"sharpe": sharpe, "fitness": 1.0, "returns": 0.01})
    policy = AlphaRetirementPolicy(
        query_api=query,
        health_monitor=monitor,
        writer=writer,
    )
    decision = policy.evaluate_trial(
        child_id,
        _marginal(child_id, "LOW MARGINAL VALUE"),
        decision_timestamp="2026-08-18T00:00:00+00:00",
    )
    assert decision.decision == "RETIRE"
    assert set(decision.family_member_ids) == {root_id, child_id}
    applied = policy.apply(decision)
    assert applied.applied_trial_ids == tuple(sorted((child_id, root_id)))
    assert query.get_by_id(root_id).tracking_status == "retired"
    assert query.get_by_id(child_id).tracking_status == "retired"
    assert {record.trial_id for record in query.query(tracking_status="retired")} == {root_id, child_id}
    assert query.get_by_id(child_id).parent_trial_ids == [root_id]

    restored = replace(decision, decision="KEEP", resulting_tracking_status="active")
    restored = policy.apply(restored)
    assert restored.applied_trial_ids == tuple(sorted((child_id, root_id)))
    assert query.get_by_id(root_id).tracking_status == "active"
    assert query.get_by_id(child_id).tracking_status == "active"
    assert query.get_by_id(child_id).parent_trial_ids == [root_id]
    storage.close()
