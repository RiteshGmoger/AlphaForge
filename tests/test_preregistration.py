"""B5 section 13 tests 1-5 plus the fork invariants the spec asserts elsewhere.

Numbers in comments refer to ``docs/backend/B5.md`` section 13.
"""
import sqlite3

import pytest

from core.governance import BudgetGate, PreregistrationStore, require_human_actor
from core.governance.contracts import GovernanceCommand, HumanCommand

from .b5_fixtures import prereg_fields

def _store(tmp_path, *, program_trial_budget=30):
    gate = BudgetGate(tmp_path / "g.db", program_trial_budget=program_trial_budget)
    return gate, PreregistrationStore(None, gate)


def test_frozen_preregistration_cannot_be_written(tmp_path):
    """13.1 -- the freeze boundary is enforced by the database, not by callers."""
    gate, store = _store(tmp_path)
    record = store.create(
        hypothesis_version_id="v1", family_id="f1", program_id="p1",
        fields=prereg_fields(3), rule_bundle_hash="rb",
    )
    store.freeze(record.preregistration_id, frozen_by="human:ratan")
    connection = sqlite3.connect(tmp_path / "g.db")
    try:
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "UPDATE gov_preregistration SET fields_json='{}' "
                "WHERE preregistration_id=?",
                (record.preregistration_id,),
            )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "DELETE FROM gov_preregistration WHERE preregistration_id=?",
                (record.preregistration_id,),
            )
    finally:
        connection.close()
    assert store.get(record.preregistration_id).fields["testPeriod"] == "P5Y"


def test_only_a_draft_may_freeze_and_freeze_is_not_repeatable(tmp_path):
    """13.1 -- a second freeze is refused rather than silently re-stamped."""
    gate, store = _store(tmp_path)
    record = store.create(
        hypothesis_version_id="v1", family_id="f1", program_id="p1",
        fields=prereg_fields(3), rule_bundle_hash="rb",
    )
    store.freeze(record.preregistration_id, frozen_by="human:ratan")
    with pytest.raises(ValueError):
        store.freeze(record.preregistration_id, frozen_by="human:ratan")


def test_changing_a_frozen_field_forks_a_new_family(tmp_path):
    """13.2 -- the change lands in a new family_id; the old one is superseded."""
    gate, store = _store(tmp_path)
    record = store.create(
        hypothesis_version_id="v1", family_id="f1", program_id="p1",
        fields=prereg_fields(3), rule_bundle_hash="rb",
    )
    store.freeze(record.preregistration_id, frozen_by="human:ratan")
    fork = store.fork(
        record.preregistration_id, changes={"testPeriod": "P3Y"},
        new_family_id="f2", authorized_by="human:ratan",
    )
    assert fork.family_id == "f2" != record.family_id
    assert fork.fields["testPeriod"] == "P3Y"
    parent = store.get(record.preregistration_id)
    assert parent.state == "SUPERSEDED"
    assert parent.superseded_by == fork.preregistration_id
    # The parent's own frozen fields are untouched by the fork.
    assert parent.fields["testPeriod"] == "P5Y"


def test_a_fork_may_not_reuse_the_parent_family(tmp_path):
    """13.2 -- reusing the family_id would merge two searches into one budget."""
    gate, store = _store(tmp_path)
    record = store.create(
        hypothesis_version_id="v1", family_id="f1", program_id="p1",
        fields=prereg_fields(3), rule_bundle_hash="rb",
    )
    store.freeze(record.preregistration_id, frozen_by="human:ratan")
    with pytest.raises(ValueError):
        store.fork(
            record.preregistration_id, changes={"testPeriod": "P3Y"},
            new_family_id="f1", authorized_by="human:ratan",
        )


def test_fork_gets_a_fresh_budget_and_the_old_family_keeps_its_spend(tmp_path):
    """13.3 -- forking must not launder an exhausted family into a fresh one."""
    gate, store = _store(tmp_path)
    record = store.create(
        hypothesis_version_id="v1", family_id="f1", program_id="p1",
        fields=prereg_fields(3), rule_bundle_hash="rb",
    )
    store.freeze(record.preregistration_id, frozen_by="human:ratan")
    for index in range(2):
        gate.record_attempt(
            "f1", outcome="SUBMITTED", simulation_path="REMOTE_API",
            config_hash=f"c{index}",
        )
    fork = store.fork(
        record.preregistration_id, changes={"max_variants": 3},
        new_family_id="f2", authorized_by="human:ratan",
    )
    assert gate.state("f1").consumed == 2
    assert gate.state("f1").allocated == 3
    assert gate.state(fork.family_id).allocated == 3
    assert gate.state(fork.family_id).consumed == 0


def test_family_budget_rows_are_referenced_by_a_real_foreign_key(tmp_path):
    """Acceptance -- 'forks a family, enforced by foreign key'.

    The fork is only meaningful if a family identity is a real row that
    reservations and attempts point at. Both are asserted: the declared foreign
    keys exist, and an attempt for an unallocated family is refused.
    """
    gate, store = _store(tmp_path)
    connection = sqlite3.connect(tmp_path / "g.db")
    try:
        for table in ("gov_budget_reservation", "gov_attempt_ledger"):
            parents = {
                row[2]
                for row in connection.execute(
                    f"PRAGMA foreign_key_list({table})"
                ).fetchall()
            }
            assert "gov_budget_allocation" in parents, table
    finally:
        connection.close()
    with pytest.raises(KeyError):
        gate.record_attempt(
            "never-allocated", outcome="SUBMITTED",
            simulation_path="REMOTE_API", config_hash="x",
        )


def test_frozen_by_and_rule_bundle_hash_are_recorded(tmp_path):
    """13.4 -- who froze it, and against which rule bundle."""
    gate, store = _store(tmp_path)
    record = store.create(
        hypothesis_version_id="v1", family_id="f1", program_id="p1",
        fields=prereg_fields(3), rule_bundle_hash="rb-2026-08",
    )
    frozen = store.freeze(record.preregistration_id, frozen_by="human:ratan")
    assert frozen.frozen_by == "human:ratan"
    assert frozen.frozen_at
    assert frozen.rule_bundle_hash == "rb-2026-08"
    reloaded = PreregistrationStore(None, BudgetGate(tmp_path / "g.db"))
    assert reloaded.get(record.preregistration_id).frozen_by == "human:ratan"


def test_an_unfrozen_round_cannot_start(tmp_path):
    """13.5 -- a draft is not a preregistration."""
    gate, store = _store(tmp_path)
    draft = store.create(
        hypothesis_version_id="v1", family_id="f1", program_id="p1",
        fields=prereg_fields(), rule_bundle_hash="rb",
    )
    with pytest.raises(ValueError):
        store.assert_round_startable(draft.preregistration_id)
    assert store.is_frozen("f1") is False
    assert store.confirmation_fields("f1") is None
    store.freeze(draft.preregistration_id, frozen_by="human:ratan")
    store.assert_round_startable(draft.preregistration_id)
    assert store.is_frozen("f1") is True
    assert store.confirmation_fields("f1") == {
        "testPeriod": "P5Y",
        "brainlabs_start_date": "2019-01-01",
        "brainlabs_end_date": "2024-01-01",
    }


def test_governance_commands_require_a_human_actor(tmp_path):
    """I4 -- an automation that can freeze its own preregistration is not a gate."""
    gate, store = _store(tmp_path)
    record = store.create(
        hypothesis_version_id="v1", family_id="f1", program_id="p1",
        fields=prereg_fields(3), rule_bundle_hash="rb",
    )
    for actor in ("system", "AGENT", "scheduler:nightly", "", None, "  "):
        with pytest.raises(ValueError):
            store.freeze(record.preregistration_id, frozen_by=actor)
    assert require_human_actor("human:ratan") == "human:ratan"
    with pytest.raises(ValueError):
        HumanCommand(GovernanceCommand.FREEZE_PREREGISTRATION, "automation")
    assert HumanCommand(GovernanceCommand.FORK_PREREGISTRATION, "human:ratan").actor


def test_preregistration_validation_refuses_unbounded_or_empty_policy(tmp_path):
    """4.1 -- a preregistration missing its own caps is not a preregistration."""
    gate, store = _store(tmp_path)
    incomplete = prereg_fields()
    del incomplete["stopping_rule"]
    with pytest.raises(ValueError):
        store.create(
            hypothesis_version_id="v", family_id="fa", program_id="p",
            fields=incomplete, rule_bundle_hash="rb",
        )
    for override in (
        {"statistical_budget_allocated": 0},
        {"stopping_rule": "   "},
        {"max_variants": 99},
    ):
        with pytest.raises(ValueError):
            store.create(
                hypothesis_version_id="v", family_id="fb", program_id="p",
                fields={**prereg_fields(), **override}, rule_bundle_hash="rb",
            )
    with pytest.raises(ValueError):
        store.create(
            hypothesis_version_id="v", family_id="fc", program_id="p",
            fields=prereg_fields(), rule_bundle_hash="",
        )


def test_fork_refuses_unknown_fields_no_change_and_a_thin_reason(tmp_path):
    """4.2 -- a fork is a policy change, so it must name a preregistered field."""
    gate, store = _store(tmp_path)
    record = store.create(
        hypothesis_version_id="v1", family_id="f1", program_id="p1",
        fields=prereg_fields(3), rule_bundle_hash="rb",
    )
    store.freeze(record.preregistration_id, frozen_by="human:ratan")
    with pytest.raises(ValueError):
        store.fork(
            record.preregistration_id, changes={"not_a_frozen_field": 1},
            new_family_id="fx", authorized_by="human:ratan",
        )
    with pytest.raises(ValueError):
        store.fork(
            record.preregistration_id, changes={"testPeriod": "P5Y"},
            new_family_id="fx", authorized_by="human:ratan",
        )
    with pytest.raises(ValueError):
        store.fork(
            record.preregistration_id, changes={"testPeriod": "P1Y"},
            new_family_id="fx", authorized_by="human:ratan", reason="short",
        )


def test_preregistration_emits_its_own_audit_events(tmp_path):
    """B5 event vocabulary -- drafted, frozen, forked are all observable."""
    gate, store = _store(tmp_path)
    record = store.create(
        hypothesis_version_id="v1", family_id="f1", program_id="p1",
        fields=prereg_fields(3), rule_bundle_hash="rb",
    )
    store.freeze(record.preregistration_id, frozen_by="human:ratan")
    store.fork(
        record.preregistration_id, changes={"testPeriod": "P1Y"},
        new_family_id="f2", authorized_by="human:ratan",
    )
    kinds = [event["event_type"] for event in gate.events()]
    assert kinds.count("PreregistrationDrafted") == 2
    assert kinds.count("PreregistrationFrozen") == 2
    assert kinds.count("PreregistrationForked") == 1
    forked = gate.events(event_type="PreregistrationForked")[0]
    assert "forked from family f1" in forked["detail"]
    assert forked["family_id"] == "f2"


def test_a_preregistration_never_exists_without_its_budget(tmp_path):
    """5.2 -- the family budget is registered before the record is inserted."""
    gate, store = _store(tmp_path)
    record = store.create(
        hypothesis_version_id="v1", family_id="f1", program_id="p1",
        fields=prereg_fields(7), rule_bundle_hash="rb",
    )
    assert gate.state(record.family_id).allocated == 7
    assert store.for_family("f1").preregistration_id == record.preregistration_id


def test_store_refuses_to_run_without_a_durable_path():
    """A governance store with no durable file is a governance store in name only."""
    with pytest.raises(ValueError):
        PreregistrationStore(None, None)
