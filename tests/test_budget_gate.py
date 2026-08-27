"""B5 section 13 tests 10-13: the budget is a gate, not a dashboard."""
import sqlite3

import pytest

from core.governance import BudgetGate, Refusal, Reservation
from core.governance.errors import BudgetExhausted


def test_a_family_at_its_limit_is_refused_not_warned(tmp_path):
    """13.10 -- the return value is a Refusal object and it is falsy."""
    gate = BudgetGate(tmp_path / "g.db", program_trial_budget=100)
    gate.register_family("f", program_id="p", trial_budget=2)
    first = gate.reserve("f", 2)
    assert isinstance(first, Reservation) and first and first.allowed
    refusal = gate.reserve("f", 1)
    assert isinstance(refusal, Refusal)
    assert not refusal and refusal.allowed is False
    assert refusal.reason_code == "BUDGET_EXHAUSTED"
    assert refusal.remedy == "REQUEST_REAUTHORISATION"
    assert refusal.requested == 1 and refusal.family_remaining == 0
    # A refusal is recorded, so a reviewer can see what was turned away.
    assert [event["event_type"] for event in gate.events(family_id="f")].count(
        "BudgetRefused"
    ) == 1


def test_reserve_then_consume_decrements_correctly(tmp_path):
    """13.11 -- reserved capacity converts into consumed capacity, once each."""
    gate = BudgetGate(tmp_path / "g.db", program_trial_budget=100)
    gate.register_family("f", program_id="p", trial_budget=5)
    reservation = gate.reserve("f", 3)
    state = gate.state("f")
    assert (state.allocated, state.reserved, state.consumed, state.remaining) == (5, 3, 0, 2)
    gate.consume(
        reservation, outcome="SUBMITTED", simulation_path="REMOTE_API", config_hash="a"
    )
    state = gate.state("f")
    assert (state.reserved, state.consumed, state.remaining) == (2, 1, 2)
    gate.consume(
        reservation, outcome="SUBMITTED", simulation_path="REMOTE_API", config_hash="b"
    )
    gate.consume(
        reservation, outcome="SUBMITTED", simulation_path="REMOTE_API", config_hash="c"
    )
    state = gate.state("f")
    assert (state.reserved, state.consumed, state.remaining) == (0, 3, 2)
    # The reservation is spent; a fourth attempt against it has no capacity.
    with pytest.raises(ValueError):
        gate.consume(
            reservation, outcome="SUBMITTED", simulation_path="REMOTE_API",
            config_hash="d",
        )


def test_a_program_limit_refuses_even_when_a_family_has_room(tmp_path):
    """13.12 -- program-wide FWER is the binding constraint, not per-family."""
    gate = BudgetGate(tmp_path / "g.db", program_trial_budget=3)
    gate.register_program("p", trial_budget=3)
    gate.register_family("a", program_id="p", trial_budget=10)
    gate.register_family("b", program_id="p", trial_budget=10)
    assert gate.reserve("a", 3)
    assert gate.state("b").remaining == 10, "the family still believes it has room"
    refusal = gate.reserve("b", 1)
    assert not refusal
    assert gate.program_state("p").remaining == 0
    kinds = [event["event_type"] for event in gate.events(family_id="b")]
    assert "ProgramBudgetExhausted" in kinds


def test_reauthorization_raises_the_limit_and_records_who_did_it(tmp_path):
    """13.13 -- a top-up is a recorded human act with a stated reason."""
    gate = BudgetGate(tmp_path / "g.db", program_trial_budget=100)
    gate.register_family("f", program_id="p", trial_budget=1)
    for bad in (
        {"additional_trials": 0, "approver": "human:ratan", "reason": "x" * 30},
        {"additional_trials": 2, "approver": "", "reason": "x" * 30},
        {"additional_trials": 2, "approver": "human:ratan", "reason": "too short"},
        {"additional_trials": 2, "approver": "automation", "reason": "x" * 30},
        {"additional_trials": 2, "approver": "scheduler:nightly", "reason": "x" * 30},
    ):
        with pytest.raises(ValueError):
            gate.reauthorize("f", **bad)
    state = gate.reauthorize(
        "f", additional_trials=4, approver="human:ratan",
        reason="preregistered scope widened after review",
    )
    assert state.allocated == 5 and state.reauthorizations == 1
    connection = sqlite3.connect(tmp_path / "g.db")
    try:
        row = connection.execute(
            "SELECT approver,additional_trials,reason FROM gov_reauthorisation "
            "WHERE family_id='f'"
        ).fetchone()
    finally:
        connection.close()
    assert row[0] == "human:ratan" and row[1] == 4
    assert "preregistered scope widened" in row[2]
    assert gate.events(event_type="BudgetReauthorised")[0]["detail"] == (
        "+4 approved by human:ratan"
    )
    with pytest.raises(KeyError):
        gate.reauthorize(
            "missing", additional_trials=1, approver="human:ratan",
            reason="a reason long enough to pass validation",
        )


def test_a_repeat_of_the_same_configuration_is_not_free(tmp_path):
    """5.3 -- re-running an identical configuration is a real trial of the search."""
    gate = BudgetGate(tmp_path / "g.db", program_trial_budget=100)
    gate.register_family("f", program_id="p", trial_budget=10)
    for _ in range(5):
        gate.record_attempt(
            "f", outcome="SUBMITTED", simulation_path="REMOTE_API",
            config_hash="identical",
        )
    assert gate.state("f").consumed == 5


def test_an_explicit_attempt_key_replays_instead_of_double_counting(tmp_path):
    """A crash-retry must not be charged twice, and must not invent a new row."""
    gate = BudgetGate(tmp_path / "g.db", program_trial_budget=100)
    gate.register_family("f", program_id="p", trial_budget=10)
    first = gate.record_attempt(
        "f", outcome="SUBMITTED", simulation_path="REMOTE_API",
        config_hash="c", attempt_key="job-42",
    )
    second = gate.record_attempt(
        "f", outcome="SUBMITTED", simulation_path="REMOTE_API",
        config_hash="c", attempt_key="job-42",
    )
    assert first.attempt_id == second.attempt_id
    assert gate.state("f").consumed == 1


def test_exhaustion_raises_a_typed_error_rather_than_a_bare_runtime_error(tmp_path):
    """A caller has to be able to distinguish exhaustion from a bug."""
    gate = BudgetGate(tmp_path / "g.db", program_trial_budget=100)
    gate.register_family("f", program_id="p", trial_budget=1)
    gate.record_attempt(
        "f", outcome="SUBMITTED", simulation_path="REMOTE_API", config_hash="a"
    )
    with pytest.raises(BudgetExhausted):
        gate.record_attempt(
            "f", outcome="SUBMITTED", simulation_path="REMOTE_API", config_hash="b"
        )
    assert "BudgetExhausted" in [
        event["event_type"] for event in gate.events(family_id="f")
    ] or "BudgetRefused" in [
        event["event_type"] for event in gate.events(family_id="f")
    ]


def test_a_provisional_program_budget_may_be_set_once_and_then_locks(tmp_path):
    """A program auto-created by register_family must not lock in the default."""
    gate = BudgetGate(tmp_path / "g.db", program_trial_budget=100)
    gate.register_family("f", program_id="p", trial_budget=5)
    assert gate.program_state("p").allocated == 100
    assert gate.register_program("p", trial_budget=40).allocated == 40
    # Re-registering the same number is idempotent...
    assert gate.register_program("p", trial_budget=40).allocated == 40
    # ...but the budget is immutable once explicitly set.
    with pytest.raises(ValueError) as error:
        gate.register_program("p", trial_budget=41)
    assert "immutable" in str(error.value)


def test_an_explicit_program_budget_cannot_fall_below_committed_capacity(tmp_path):
    """Shrinking a program under its own spend would fabricate headroom."""
    gate = BudgetGate(tmp_path / "g.db", program_trial_budget=100)
    gate.register_family("f", program_id="p", trial_budget=10)
    gate.reserve("f", 6)
    with pytest.raises(ValueError):
        gate.register_program("p", trial_budget=5)
    assert gate.register_program("p", trial_budget=6).allocated == 6


def test_family_ownership_and_initial_budget_are_immutable(tmp_path):
    gate = BudgetGate(tmp_path / "g.db", program_trial_budget=100)
    gate.register_family("f", program_id="p", trial_budget=5)
    gate.register_family("f", program_id="p", trial_budget=5)
    with pytest.raises(ValueError):
        gate.register_family("f", program_id="p", trial_budget=6)
    with pytest.raises(ValueError):
        gate.register_family("f", program_id="other", trial_budget=5)
    for bad in ({"trial_budget": 0}, {"trial_budget": True}, {"program_id": ""}):
        with pytest.raises(ValueError):
            gate.register_family(
                "g", **{"program_id": "p", "trial_budget": 5, **bad}
            )


def test_expired_reservations_return_capacity_and_are_recorded(tmp_path):
    gate = BudgetGate(tmp_path / "g.db", program_trial_budget=100)
    gate.register_family("f", program_id="p", trial_budget=3)
    gate.reserve("f", 2, expires_at="2026-01-01T00:00:00+00:00")
    assert gate.state("f").remaining == 1
    assert gate.sweep_expired(now="2026-01-02T00:00:00+00:00") == 1
    assert gate.state("f").remaining == 3
    assert gate.events(event_type="BudgetReservationExpired")


def test_a_late_attempt_on_an_expired_reservation_reacquires_budget(tmp_path):
    """An attempt that really happened must be counted even if its lease lapsed."""
    gate = BudgetGate(tmp_path / "g.db", program_trial_budget=100)
    gate.register_family("f", program_id="p", trial_budget=3)
    reservation = gate.reserve("f", 1, expires_at="2026-01-01T00:00:00+00:00")
    assert gate.sweep_expired(now="2026-01-02T00:00:00+00:00") == 1
    attempt = gate.consume(
        reservation, outcome="SUBMITTED", simulation_path="REMOTE_API",
        config_hash="late",
    )
    assert attempt.consumed is True
    assert gate.state("f").consumed == 1


def test_a_released_reservation_returns_capacity(tmp_path):
    gate = BudgetGate(tmp_path / "g.db", program_trial_budget=100)
    gate.register_family("f", program_id="p", trial_budget=3)
    reservation = gate.reserve("f", 3)
    assert gate.state("f").remaining == 0
    gate.release(reservation.reservation_id, reason="operator cancelled the round")
    assert gate.state("f").remaining == 3


def test_a_deterministic_batch_reserves_capacity_atomically(tmp_path):
    """record_attempts is all-or-nothing: a partial batch is a corrupt count."""
    gate = BudgetGate(tmp_path / "g.db", program_trial_budget=100)
    gate.register_family("f", program_id="p", trial_budget=3)
    with pytest.raises(BudgetExhausted):
        gate.record_attempts(
            "f",
            [
                {"outcome": "SUBMITTED", "simulation_path": "REMOTE_API", "config_hash": str(i)}
                for i in range(4)
            ],
        )
    assert gate.state("f").consumed == 0
    assert gate.record_attempts(
        "f",
        [
            {"outcome": "SUBMITTED", "simulation_path": "REMOTE_API", "config_hash": str(i)}
            for i in range(3)
        ],
    ) == 3
    assert gate.state("f").consumed == 3


def test_the_audit_stream_is_append_only(tmp_path):
    gate = BudgetGate(tmp_path / "g.db", program_trial_budget=100)
    gate.register_family("f", program_id="p", trial_budget=1)
    connection = sqlite3.connect(tmp_path / "g.db")
    try:
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("UPDATE gov_audit_event SET detail='rewritten'")
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("DELETE FROM gov_audit_event")
    finally:
        connection.close()
    assert gate.events(family_id="f")


def test_only_known_event_types_may_be_written(tmp_path):
    gate = BudgetGate(tmp_path / "g.db", program_trial_budget=100)
    with gate.transaction() as connection:
        with pytest.raises(ValueError):
            gate._emit(connection, "MadeUpEvent", family_id="f")


def test_budget_state_survives_a_restart(tmp_path):
    gate = BudgetGate(tmp_path / "g.db", program_trial_budget=100)
    gate.register_family("f", program_id="p", trial_budget=4)
    gate.record_attempt(
        "f", outcome="SUBMITTED", simulation_path="REMOTE_API", config_hash="a"
    )
    reopened = BudgetGate(tmp_path / "g.db", program_trial_budget=100)
    state = reopened.state("f")
    assert (state.allocated, state.consumed, state.remaining) == (4, 1, 3)


def test_attempt_rows_cannot_be_edited_or_deleted(tmp_path):
    """I3 -- an attempt that can be erased is not a count."""
    gate = BudgetGate(tmp_path / "g.db", program_trial_budget=100)
    gate.register_family("f", program_id="p", trial_budget=2)
    gate.record_attempt(
        "f", outcome="PRE_SCREEN_REJECTION", simulation_path="LOCAL_PIPELINE",
        config_hash="a", reason="critic rejected",
    )
    connection = sqlite3.connect(tmp_path / "g.db")
    try:
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("DELETE FROM gov_attempt_ledger")
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("UPDATE gov_attempt_ledger SET outcome='SUBMITTED'")
    finally:
        connection.close()


def test_invalid_construction_is_refused(tmp_path):
    for budget in (0, -1, True):
        with pytest.raises(ValueError):
            BudgetGate(tmp_path / "g.db", program_trial_budget=budget)
    gate = BudgetGate(tmp_path / "g.db", program_trial_budget=5)
    gate.register_family("f", program_id="p", trial_budget=1)
    for trials in (0, -3, True):
        with pytest.raises(ValueError):
            gate.reserve("f", trials)
    with pytest.raises(KeyError):
        gate.state("nope")
    with pytest.raises(KeyError):
        gate.program_state("nope")
