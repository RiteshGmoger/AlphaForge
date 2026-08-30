"""B5 section 13 tests 14-20: every attempt counts, and only quota is optional."""
import sqlite3

import pytest

from core.governance import (
    BASE_LOSER_OUTCOMES,
    LOCAL_PATHS,
    LOSER_OUTCOMES,
    REMOTE_CHILD_LOSER_OUTCOMES,
    REMOTE_PATHS,
    UNRESOLVED_OUTCOMES,
    AttemptLedger,
    BudgetGate,
    classify_path,
)
from core.quartermaster.reservation_store import ReservationStore

#: Tables that hold platform quota. B5 must never write to any of them.
QUOTA_TABLES = (
    "qm_slots",
    "qm_reservations",
    "qm_rate_limit_observations",
    "qm_submission_ledger",
)


def _gate(tmp_path, *, budget=20, quartermaster_db_path=None):
    gate = BudgetGate(
        tmp_path / "g.db",
        program_trial_budget=10_000,
        quartermaster_db_path=quartermaster_db_path,
    )
    gate.register_family("f", program_id="p", trial_budget=budget)
    return gate


def _quota_counts(path):
    connection = sqlite3.connect(path)
    try:
        return {
            table: connection.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
            for table in QUOTA_TABLES
        }
    finally:
        connection.close()


def test_a_submitted_trial_consumes_budget(tmp_path):
    """13.14 -- the remote path is the one everybody already counts."""
    gate = _gate(tmp_path)
    attempt = gate.record_attempt(
        "f", outcome="SUBMITTED", simulation_path="REMOTE_API", config_hash="a"
    )
    assert attempt.consumed is True
    assert gate.state("f").consumed == 1


def test_a_pre_screen_rejection_consumes_budget_and_no_quota(tmp_path):
    """13.15 -- a rejected candidate is a trial of the search, but costs no quota."""
    quartermaster_db = tmp_path / "qm.db"
    ReservationStore(quartermaster_db)
    before = _quota_counts(quartermaster_db)
    gate = _gate(tmp_path, quartermaster_db_path=quartermaster_db)
    ledger = AttemptLedger(tmp_path / "g.db", quartermaster_db_path=quartermaster_db)
    attempt = ledger.record_pre_screen_rejection(
        "f", "critic rejected the candidate", config_hash="a", budget_gate=gate
    )
    assert attempt.consumed is True and attempt.is_loser
    assert gate.state("f").consumed == 1
    assert _quota_counts(quartermaster_db) == before, "quota tables must be untouched"


def test_a_pre_acceptance_failure_consumes_budget_and_no_quota(tmp_path):
    """13.16 -- a candidate that fails before submission still narrowed the search."""
    quartermaster_db = tmp_path / "qm.db"
    ReservationStore(quartermaster_db)
    before = _quota_counts(quartermaster_db)
    gate = _gate(tmp_path, quartermaster_db_path=quartermaster_db)
    attempt = gate.record_attempt(
        "f", outcome="PRE_ACCEPTANCE_FAILURE", simulation_path="LOCAL_PIPELINE",
        config_hash="a", reason="rule book refused",
    )
    assert attempt.consumed is True and attempt.is_loser
    assert gate.state("f").consumed == 1
    assert _quota_counts(quartermaster_db) == before


def test_a_local_brainlabs_screen_consumes_budget(tmp_path):
    """13.17 -- the free-compute trap: free quota is not free statistics."""
    quartermaster_db = tmp_path / "qm.db"
    ReservationStore(quartermaster_db)
    before = _quota_counts(quartermaster_db)
    gate = _gate(tmp_path, quartermaster_db_path=quartermaster_db)
    ledger = AttemptLedger(tmp_path / "g.db", quartermaster_db_path=quartermaster_db)
    for index in range(5):
        ledger.record_local_screen("f", f"cfg{index}", budget_gate=gate)
    assert gate.state("f").consumed == 5
    assert _quota_counts(quartermaster_db) == before
    assert ledger.count("f").local == 5
    with pytest.raises(ValueError):
        ledger.record_local_screen("f", "cfg", budget_gate=None)
    with pytest.raises(ValueError):
        ledger.record_pre_screen_rejection("f", "reason", budget_gate=None)


def test_a_cache_hit_consumes_neither(tmp_path):
    """13.18 -- a cache hit is the same trial retrieved, not a new one."""
    quartermaster_db = tmp_path / "qm.db"
    ReservationStore(quartermaster_db)
    before = _quota_counts(quartermaster_db)
    gate = _gate(tmp_path, quartermaster_db_path=quartermaster_db)
    first = gate.record_attempt(
        "f", outcome="CACHE_HIT", simulation_path="CACHE", config_hash="cached"
    )
    assert first.consumed is False
    assert gate.state("f").consumed == 0
    # Repeating the identical cache hit replays the same row.
    second = gate.record_attempt(
        "f", outcome="CACHE_HIT", simulation_path="CACHE", config_hash="cached"
    )
    assert second.attempt_id == first.attempt_id
    assert gate.state("f").consumed == 0
    assert _quota_counts(quartermaster_db) == before


def test_count_includes_losers_by_default(tmp_path):
    """13.19 -- a search whose failures are invisible cannot be corrected for."""
    gate = _gate(tmp_path)
    outcomes = (
        ("SUBMITTED", "REMOTE_API"),
        ("PRE_SCREEN_REJECTION", "LOCAL_PIPELINE"),
        ("PRE_ACCEPTANCE_FAILURE", "REMOTE_API"),
        ("FAILED", "REMOTE_API"),
        ("REJECTED", "REMOTE_API"),
        ("LOCAL_SCREEN", "BRAINLABS_LOCAL"),
    )
    for index, (outcome, path) in enumerate(outcomes):
        gate.record_attempt(
            "f", outcome=outcome, simulation_path=path, config_hash=str(index)
        )
    ledger = AttemptLedger(tmp_path / "g.db")
    default = ledger.count("f")
    assert int(default) == 6 and default.include_losers is True
    assert default.losers == 4
    assert default.prescreen_rejected == 1
    survivors = ledger.count("f", include_losers=False)
    assert int(survivors) == 2 and survivors.include_losers is False
    assert {attempt.outcome for attempt in ledger.losers("f")} == BASE_LOSER_OUTCOMES
    assert BASE_LOSER_OUTCOMES <= LOSER_OUTCOMES
    assert default.unresolved == 0


def test_platform_child_statuses_are_losers_and_unknown_is_neither(tmp_path):
    """B7 writes one row per multisim child carrying the platform's own status verbatim.

    Four of those words mean the trial produced nothing, so they have to be losers or a
    batch of failed children would inflate the survivor count. ``UNKNOWN`` -- a child B7
    asked about and could not read -- is deliberately neither: it is counted as a trial
    but claimed as neither a hit nor a miss.
    """
    gate = _gate(tmp_path)
    outcomes = (
        ("COMPLETE", "REMOTE_MULTISIM"),
        ("WARNING", "REMOTE_MULTISIM"),
        ("ERROR", "REMOTE_MULTISIM"),
        ("TIMEOUT", "REMOTE_MULTISIM"),
        ("FAIL", "REMOTE_MULTISIM"),
        ("CANCELLED", "REMOTE_MULTISIM"),
        ("UNKNOWN", "REMOTE_MULTISIM"),
    )
    for index, (outcome, path) in enumerate(outcomes):
        gate.record_attempt(
            "f", outcome=outcome, simulation_path=path, config_hash=str(index)
        )
    ledger = AttemptLedger(tmp_path / "g.db")
    default = ledger.count("f")
    assert int(default) == 7 and default.remote == 7
    assert default.losers == 4
    assert default.unresolved == 1
    assert {attempt.outcome for attempt in ledger.losers("f")} == REMOTE_CHILD_LOSER_OUTCOMES
    assert [attempt.outcome for attempt in ledger.unresolved("f")] == ["UNKNOWN"]
    survivors = ledger.count("f", include_losers=False)
    assert int(survivors) == 2, "COMPLETE and WARNING; UNKNOWN is not a survivor"
    assert {attempt.outcome for attempt in ledger.attempts("f") if attempt.is_unresolved} == UNRESOLVED_OUTCOMES
    assert not (LOSER_OUTCOMES & UNRESOLVED_OUTCOMES)


def test_by_path_separates_remote_and_local_counts(tmp_path):
    """13.20 -- 10,000 local screens are not 200 remote trials."""
    gate = _gate(tmp_path, budget=40)
    for index in range(3):
        gate.record_attempt(
            "f", outcome="SUBMITTED", simulation_path="REMOTE_API",
            config_hash=f"r{index}",
        )
    for index in range(4):
        gate.record_attempt(
            "f", outcome="LOCAL_SCREEN", simulation_path="BRAINLABS_LOCAL",
            config_hash=f"l{index}",
        )
    ledger = AttemptLedger(tmp_path / "g.db")
    assert ledger.by_path("f") == {"REMOTE_API": 3, "BRAINLABS_LOCAL": 4}
    counted = ledger.count("f")
    assert (counted.remote, counted.local, counted.unclassified) == (3, 4, 0)


def test_path_classification_is_explicit_and_reports_the_unknown(tmp_path):
    """A path nobody recognised must be reported, not silently counted as zero."""
    for name in REMOTE_PATHS:
        assert classify_path(name) == "remote"
    for name in LOCAL_PATHS:
        assert classify_path(name) == "local"
    assert classify_path("remote_api") == "remote", "matching is case-insensitive"
    assert classify_path("SOMETHING_NEW") == "unclassified"
    gate = _gate(tmp_path)
    gate.record_attempt(
        "f", outcome="SUBMITTED", simulation_path="SOMETHING_NEW", config_hash="a"
    )
    counted = AttemptLedger(tmp_path / "g.db").count("f")
    assert (counted.remote, counted.local, counted.unclassified) == (0, 0, 1)


def test_b3_remote_attempts_are_read_into_the_family_count(tmp_path):
    """6 -- B3 owns remote attempts; neither half alone is the search history."""
    quartermaster_db = tmp_path / "qm.db"
    ReservationStore(quartermaster_db)
    # The gate exists first, so the two rows below arrive after the last import
    # and the un-imported read path is the one under test.
    gate = _gate(tmp_path, quartermaster_db_path=quartermaster_db)
    connection = sqlite3.connect(quartermaster_db)
    try:
        for index in range(2):
            connection.execute(
                "INSERT INTO qm_attempt_ledger VALUES(?,?,?,?,?,?,?,?)",
                (
                    f"qm-{index}", f"key-{index}", "v1", "f", "SUBMITTED", 1,
                    "REMOTE_API", "2026-08-01T00:00:00+00:00",
                ),
            )
        connection.commit()
    finally:
        connection.close()
    ledger = AttemptLedger(tmp_path / "g.db", quartermaster_db_path=quartermaster_db)
    # Read through the ledger alone: the Quartermaster rows are visible.
    assert int(ledger.count("f")) == 2
    assert ledger.count("f").sources == {"qm_attempt_ledger": 2}
    # A state() read imports them, and they then consume family budget.
    assert gate.state("f").consumed == 2
    # After the import, the same attempts are counted once, not twice.
    assert int(ledger.count("f")) == 2
    assert ledger.count("f").sources == {"gov_attempt_ledger": 2}
    assert {attempt.program_id for attempt in ledger.attempts("f")} == {"p"}


def test_the_import_is_idempotent_across_repeated_reads(tmp_path):
    quartermaster_db = tmp_path / "qm.db"
    ReservationStore(quartermaster_db)
    connection = sqlite3.connect(quartermaster_db)
    try:
        connection.execute(
            "INSERT INTO qm_attempt_ledger VALUES(?,?,?,?,?,?,?,?)",
            ("qm-1", "k", "v1", "f", "SUBMITTED", 1, "REMOTE_API",
             "2026-08-01T00:00:00+00:00"),
        )
        connection.commit()
    finally:
        connection.close()
    gate = _gate(tmp_path, quartermaster_db_path=quartermaster_db)
    for _ in range(4):
        gate.state("f")
    assert gate.state("f").consumed == 1


def test_the_quartermaster_may_share_the_governance_database(tmp_path):
    """The same-file layout must not deadlock on a second write connection."""
    gate = BudgetGate(
        tmp_path / "g.db", program_trial_budget=100,
        quartermaster_db_path=tmp_path / "g.db",
    )
    gate.register_family("f", program_id="p", trial_budget=5)
    connection = sqlite3.connect(tmp_path / "g.db")
    try:
        connection.executescript(
            """CREATE TABLE IF NOT EXISTS qm_attempt_ledger (
                attempt_id TEXT PRIMARY KEY, reservation_key TEXT,
                hypothesis_version_id TEXT, family_id TEXT, outcome TEXT NOT NULL,
                quota_cost INTEGER NOT NULL, simulation_path TEXT NOT NULL,
                recorded_at TEXT NOT NULL
            );"""
        )
        connection.execute(
            "INSERT INTO qm_attempt_ledger VALUES(?,?,?,?,?,?,?,?)",
            ("qm-1", "k", "v1", "f", "SUBMITTED", 1, "REMOTE_API",
             "2026-08-01T00:00:00+00:00"),
        )
        connection.commit()
    finally:
        connection.close()
    assert gate.state("f").consumed == 1


def test_losers_complete_is_derived_from_arithmetic_not_promised(tmp_path):
    """Missing attempts are detectable: spent capacity must equal recorded rows."""
    gate = _gate(tmp_path)
    ledger = AttemptLedger(tmp_path / "g.db")
    assert ledger.losers_complete("f") is True
    gate.record_attempt(
        "f", outcome="PRE_SCREEN_REJECTION", simulation_path="LOCAL_PIPELINE",
        config_hash="a", reason="rejected",
    )
    assert ledger.losers_complete("f") is True
    # An open reservation is not yet a hole: nothing has been spent against it.
    gate.reserve("f", 3)
    assert ledger.losers_complete("f") is True
    # Capacity spent with no attempt row behind it is a hole, and is detected
    # by arithmetic alone -- no caller has to declare the ledger complete.
    connection = sqlite3.connect(tmp_path / "g.db")
    try:
        connection.execute(
            "INSERT INTO gov_budget_reservation("
            "reservation_id,family_id,program_id,trials,remaining,state,path,"
            "created_at) VALUES('lost','f','p',3,0,'CONSUMED','REMOTE_API',?)",
            ("2026-08-01T00:00:00+00:00",),
        )
        connection.commit()
    finally:
        connection.close()
    assert ledger.losers_complete("f") is False


def test_an_unknown_family_reads_as_empty_rather_than_crashing(tmp_path):
    ledger = AttemptLedger(_gate(tmp_path).db_path)
    assert int(ledger.count("nobody")) == 0
    assert ledger.by_path("nobody") == {}
    assert ledger.losers("nobody") == []


def test_a_missing_quartermaster_database_is_not_an_error(tmp_path):
    gate = BudgetGate(
        tmp_path / "g.db", program_trial_budget=10,
        quartermaster_db_path=tmp_path / "absent.db",
    )
    gate.register_family("f", program_id="p", trial_budget=2)
    assert gate.state("f").consumed == 0
    ledger = AttemptLedger(
        tmp_path / "g.db", quartermaster_db_path=tmp_path / "absent.db"
    )
    assert int(ledger.count("f")) == 0
