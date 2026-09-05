"""The Quartermaster database's owners were never designed together.

B3's slots and `qm_attempt_ledger` live in it; B5 opens the *same file* as a second
connection to import those rows (`AttemptLedger._quartermaster_rows`,
`BudgetGate._sync_quartermaster_attempts`); and the pre-B0 miner layer and the GUI both
default to `generation_two_backtests.db`. Three parts and two generations of the system,
none aware of the others. Every store that owns its own file sets `journal_mode=WAL`;
this one did not.

These tests exist because that was invisible. The store was already correct under
concurrency — `BEGIN IMMEDIATE`, `busy_timeout=30000`, and
`test_atomic_concurrent_reservations_never_share_slots` green — so nothing failed. What
rollback-journal mode costs is measured in the second test below, and it runs in the
direction that is easy to state backwards: an open *reader* blocks a *writer's commit*,
so B5 reading the attempt ledger stalls B3 committing a reservation on the submission
path, for as long as thirty seconds before it becomes an error.

The pragma alone is not what is asserted. Three tests: that the file really converts,
that the blocking is genuinely gone, and that the write lock is still exclusive — the
thing WAL must not be mistaken for relaxing (B3 §3.2).
"""

import sqlite3

import pytest

from core.quartermaster import Quartermaster, Reservation
from core.quartermaster.reservation_store import ReservationStore


def config(index=0):
    return {
        "type": "REGULAR",
        "settings": {"region": "USA", "universe": "TOP3000", "delay": 1,
                     "language": "FASTEXPR", "decay": 0},
        "regular": f"rank(field_{index})",
    }


def quartermaster(tmp_path):
    return Quartermaster(
        tmp_path / "qm.db", project_parent_ceiling=6, safety_floor=10,
        permissions=("MULTI_SIMULATION",),
        quota_headers={"X-Ratelimit-Limit": "5000", "X-Ratelimit-Remaining": "100"},
    )


def test_the_reservation_database_is_in_wal_mode(tmp_path):
    """Read from a *fresh* connection: WAL is a property of the file, not of a session."""
    path = tmp_path / "qm.db"
    ReservationStore(path, max_parents=4)

    observer = sqlite3.connect(path)
    try:
        mode = observer.execute("PRAGMA journal_mode").fetchone()[0]
    finally:
        observer.close()
    assert mode.lower() == "wal", (
        f"the Quartermaster database is in {mode!r}, where a reservation write blocks "
        "every reader of qm_attempt_ledger — B4.md:218 is the house reason for WAL"
    )


def test_an_open_reader_does_not_block_a_reservation_from_committing(tmp_path):
    """The direction that is actually mode-dependent, measured rather than assumed.

    In rollback-journal mode a writer mid-transaction does *not* block a new reader —
    the pages it has changed are still in its own cache. What it cannot do is COMMIT,
    because that needs an EXCLUSIVE lock and an open reader holds SHARED. So the
    blocking runs reader -> writer, not writer -> reader: B5 reading
    `qm_attempt_ledger` stalls B3 committing a reservation. In WAL neither direction
    blocks.

    The writer here takes `timeout=0` so the refusal is immediate and deterministic.
    The store's own connections carry `busy_timeout=30000`, which is why this was
    invisible in production: the symptom is a submission path that waits, up to thirty
    seconds, and only then fails.
    """
    qm = quartermaster(tmp_path)
    assert isinstance(qm.reserve([config(1)]), Reservation)

    reader = sqlite3.connect(qm.store.db_path, timeout=0)
    reader.execute("BEGIN")
    reader.execute("SELECT count(*) FROM qm_slots").fetchone()
    try:
        writer = sqlite3.connect(qm.store.db_path, timeout=0, isolation_level=None)
        try:
            writer.execute("BEGIN IMMEDIATE")
            writer.execute(
                "UPDATE qm_slots SET state='ACTIVE' "
                "WHERE slot_id=(SELECT min(slot_id) FROM qm_slots)"
            )
            writer.execute("COMMIT")
        finally:
            writer.close()
    finally:
        reader.rollback()
        reader.close()


def test_the_write_lock_is_still_exclusive_under_wal(tmp_path):
    """WAL means readers do not block; it does not mean two writers may proceed.

    B3 §3.2 chose `BEGIN IMMEDIATE` so that two callers cannot both believe they hold a
    slot. `test_reserve_transaction_takes_an_immediate_write_lock` asserts the same
    thing in `tests/test_quartermaster_completion.py`; this one asserts the journal mode
    did not quietly take it away.
    """
    qm = quartermaster(tmp_path)
    with qm.store.transaction():
        competitor = sqlite3.connect(qm.store.db_path, timeout=0)
        try:
            with pytest.raises(sqlite3.OperationalError, match="locked"):
                competitor.execute("BEGIN IMMEDIATE")
        finally:
            competitor.close()
