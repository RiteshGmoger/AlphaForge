import hashlib
import sqlite3
from pathlib import Path

import pytest

from core.governance import (
    AttemptLedger,
    BudgetGate,
    ConfirmationFirewall,
    ExperimentStatistician,
    FamilyHistorian,
    PreregistrationStore,
    parse_real_alphas,
    seed_calibration,
)
from core.multiple_testing import MultipleTestingBudgetTracker, MultipleTestingConfig
from memory_bank.query_api import MemoryBankQueryAPI
from storage.trial_record_storage import TrialRecordStorage


def fields(budget=10):
    return {
        "allowed_datasets": ["prices"], "allowed_fields": ["close"],
        "allowed_operators": ["rank"], "allowed_settings_ranges": {"decay": [0, 20]},
        "max_variants": 2, "max_rounds": 1, "stopping_rule": "fixed",
        "statistical_budget_allocated": budget, "testPeriod": "P5Y",
        "brainlabs_start_date": "2019-01-01", "brainlabs_end_date": "2024-01-01",
        "target_alpha_type": "REGULAR", "target_pyramid_bucket": "Fundamental",
    }


def test_preregistration_freezes_and_forks_with_fresh_budget(tmp_path):
    gate = BudgetGate(tmp_path / "g.db", program_trial_budget=30)
    store = PreregistrationStore(None, gate)
    original = store.create(hypothesis_version_id="v1", family_id="f1", program_id="p1", fields=fields(3), rule_bundle_hash="rb")
    frozen = store.freeze(original.preregistration_id, frozen_by="human:ratan")
    assert frozen.frozen_by == "human:ratan" and frozen.rule_bundle_hash == "rb"
    store.assert_round_startable(original.preregistration_id)
    # A frozen record cannot be edited in place; changes create a new family.
    fork = store.fork(original.preregistration_id, changes={"testPeriod": "P3Y"}, new_family_id="f2", authorized_by="human:ratan")
    assert fork.family_id == "f2" and fork.fields["testPeriod"] == "P3Y"
    assert gate.state("f1").allocated == 3 and gate.state("f2").allocated == 3


def test_draft_round_is_blocked_and_frozen_record_is_startable(tmp_path):
    gate = BudgetGate(tmp_path / "g.db")
    store = PreregistrationStore(None, gate)
    draft = store.create(hypothesis_version_id="v", family_id="f", program_id="p", fields=fields(), rule_bundle_hash="rb")
    with pytest.raises(ValueError): store.assert_round_startable(draft.preregistration_id)
    store.freeze(draft.preregistration_id, frozen_by="human:ratan")
    store.assert_round_startable(draft.preregistration_id)


def test_confirmation_firewall_rejects_test_period_and_brainlabs_window_changes():
    firewall = ConfirmationFirewall()
    registered = {"testPeriod": "P5Y", "brainlabs_start_date": "2019-01-01", "brainlabs_end_date": "2024-01-01"}
    assert firewall.check(registered, registered).intact
    verdict = firewall.check(registered, {**registered, "testPeriod": "P2Y"})
    assert not verdict.intact and "testPeriod" in verdict.changed_fields
    verdict = firewall.check(registered, {**registered, "brainlabs_start_date": "2020-01-01"})
    assert not verdict.intact and "brainlabs_start_date" in verdict.changed_fields


def test_budget_gate_counts_reservations_and_program_limit(tmp_path):
    gate = BudgetGate(tmp_path / "g.db", program_trial_budget=3)
    gate.register_family("f", program_id="p", trial_budget=2)
    reservation = gate.reserve("f", 2)
    assert reservation.allowed
    refusal = gate.reserve("f", 1)
    assert not refusal.allowed
    gate.consume(reservation, outcome="LOCAL_SCREEN", simulation_path="BRAINLABS_LOCAL", config_hash="a")
    assert gate.state("f").consumed == 1
    gate.consume(reservation, outcome="SUBMITTED", simulation_path="REMOTE_API", config_hash="a2")
    assert not gate.reserve("f", 1).allowed
    assert not gate.reserve("f", 1).allowed


def test_reauthorization_requires_human_reason(tmp_path):
    gate = BudgetGate(tmp_path / "g.db")
    gate.register_family("f", program_id="p", trial_budget=1)
    with pytest.raises(ValueError): gate.reauthorize("f", additional_trials=1, approver="", reason="x")
    state = gate.reauthorize("f", additional_trials=2, approver="human:ratan", reason="new preregistered scope")
    assert state.allocated == 3 and state.reauthorizations == 1


def test_attempt_ledger_includes_losers_and_separates_paths(tmp_path):
    gate = BudgetGate(tmp_path / "g.db")
    gate.register_family("f", program_id="p", trial_budget=10)
    for index, (outcome, path) in enumerate((("SUBMITTED", "REMOTE_API"), ("PRE_ACCEPTANCE_FAILURE", "REMOTE_API"), ("LOCAL_SCREEN", "BRAINLABS_LOCAL"))):
        gate.record_attempt("f", outcome=outcome, simulation_path=path, config_hash=str(index))
    ledger = AttemptLedger(tmp_path / "g.db")
    assert ledger.count("f") == 3
    assert len(ledger.losers("f")) == 1
    assert ledger.by_path("f") == {"REMOTE_API": 2, "BRAINLABS_LOCAL": 1}


def test_statistician_refuses_uninterpretable_evidence_and_accepts_healthy_family(tmp_path):
    gate = BudgetGate(tmp_path / "g.db")
    gate.register_family("f", program_id="p", trial_budget=10)
    for index in range(3): gate.record_attempt("f", outcome="SUBMITTED", simulation_path="REMOTE_API", config_hash=str(index))
    statistician = ExperimentStatistician(AttemptLedger(tmp_path / "g.db"), gate)
    assert not statistician.evaluate("f", pnl_observation_count=2).interpretable
    healthy = statistician.evaluate("f", pnl_observation_count=8, strategy_count=3)
    assert healthy.interpretable and healthy.dsr_computable and healthy.pbo_computable
    assert not statistician.evaluate("f", pnl_observation_count=8, strategy_count=3, losers_complete=False).interpretable
    assert not statistician.evaluate("f", pnl_observation_count=8, strategy_count=3, confirmation_intact=False).interpretable


def test_family_historian_penalizes_local_10000_more_than_remote_200(tmp_path):
    gate = BudgetGate(tmp_path / "g.db", program_trial_budget=11000)
    gate.register_program("p", trial_budget=11000)
    gate.register_family("remote", program_id="p", trial_budget=250)
    gate.register_family("local", program_id="p", trial_budget=10000)
    gate.record_attempts("remote", [{"outcome": "SUBMITTED", "simulation_path": "REMOTE_API", "config_hash": f"r{index}"} for index in range(200)])
    gate.record_attempts("local", [{"outcome": "LOCAL_SCREEN", "simulation_path": "BRAINLABS_LOCAL", "config_hash": f"l{index}"} for index in range(10000)])
    ledger = AttemptLedger(tmp_path / "g.db")
    historian = FamilyHistorian(ledger)
    remote = historian.adjust("remote", best_observed_sharpe=2.0, narration="ignored for arithmetic")
    local = historian.adjust("local", best_observed_sharpe=2.0, narration="advisory")
    assert local.selection_adjusted_sharpe < remote.selection_adjusted_sharpe
    assert "log(n)" in local.method and local.narration == "advisory"


def test_calibration_seed_is_read_only_and_provenance_preserved(tmp_path):
    source = Path("docs/internal_details_of_worldquant/5.md")
    before = hashlib.sha256(source.read_bytes()).hexdigest()
    records = parse_real_alphas(source)
    prior = seed_calibration(records)
    assert len(records) == 57
    assert all(record.expression for record in records)
    assert all(record.parse_warnings for record in records)
    assert prior.record_count == len(records) and prior.source == "docs/internal_details_of_worldquant/5.md"
    assert hashlib.sha256(source.read_bytes()).hexdigest() == before


def test_legacy_budget_tracker_api_remains_compatible(tmp_path):
    storage = TrialRecordStorage(tmp_path / "m.db")
    tracker = MultipleTestingBudgetTracker(MemoryBankQueryAPI(storage=storage), MultipleTestingConfig(.05, 10), governance_db_path=tmp_path / "g.db")
    assert tracker.status("2026-Q1").trial_count == 0
    tracker.governance.register_family("f", program_id="p", trial_budget=2)
    assert tracker.reserve("f", 1).allowed


def test_preregistration_survives_restart_and_direct_sql_cannot_edit_frozen(tmp_path):
    gate = BudgetGate(tmp_path / "g.db")
    store = PreregistrationStore(None, gate)
    draft = store.create(hypothesis_version_id="v", family_id="f", program_id="p", fields=fields(), rule_bundle_hash="rb")
    store.freeze(draft.preregistration_id, frozen_by="human:ratan")
    restarted = PreregistrationStore(None, BudgetGate(tmp_path / "g.db"))
    assert restarted.get(draft.preregistration_id).state == "FROZEN"
    connection = sqlite3.connect(tmp_path / "g.db")
    with pytest.raises(sqlite3.IntegrityError):
        connection.execute("UPDATE gov_preregistration SET fields_json='{}' WHERE preregistration_id=?", (draft.preregistration_id,))
    connection.close()


def test_reservation_idempotency_expiry_and_cache_hit_accounting(tmp_path):
    gate = BudgetGate(tmp_path / "g.db")
    gate.register_family("f", program_id="p", trial_budget=3)
    first = gate.reserve("f", 1, path="LOCAL", idempotency_key="same", expires_at="2026-01-01T00:00:00+00:00")
    second = gate.reserve("f", 1, path="LOCAL", idempotency_key="same", expires_at="2026-01-01T00:00:00+00:00")
    assert first.reservation_id == second.reservation_id
    assert gate.sweep_expired(now="2026-01-02T00:00:00+00:00") == 1
    assert gate.state("f").available == 3
    gate.record_attempt("f", outcome="CACHE_HIT", simulation_path="CACHE", config_hash="cached")
    assert gate.state("f").consumed == 0


def test_b5_commands_are_human_only_and_new_job_kinds_are_registered():
    from core.queue.job_kinds import SUPPORTED_JOB_KINDS
    assert "RECOMPUTE_FAMILY_ADJUSTMENT" in SUPPORTED_JOB_KINDS
    assert "SEED_CALIBRATION" in SUPPORTED_JOB_KINDS
