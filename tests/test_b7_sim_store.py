"""B7's durable store: the eight §23.1 write units, every trigger arm, every replay path.

The shape of this file follows what `sim_store` actually guarantees, which is not "the SQL
works". Three properties are worth a test each and none of them is visible from a happy path:

**A refusal is not a replay.** Every write path is `INSERT`-then-catch (§22, never
`SELECT`-then-`INSERT`), so a foreign-key failure, a `CHECK` and a trigger `RAISE(ABORT)` all
arrive as the same `sqlite3.IntegrityError` a duplicate row does. `_is_duplicate` splits them,
and the tests below assert the split in both directions — a second poll of the same ordinal
returns `False`, a poll of a parent nobody registered raises.

**Immutability is the database's job.** Each guard is asserted by reaching past the store's own
methods and issuing the UPDATE or DELETE directly, because that is the case the trigger exists
for: an application-level check is bypassed by the next author who writes a direct INSERT.

**An unstated fact is never a stated one.** `missing_evidence=None`, a blank quarantine reason,
a machine `human_id`, a `quota_cost` of 0 — each is refused rather than normalised, and each has
a test here that constructs it by mutating a frozen dataclass, since the contracts refuse them
first.
"""

from __future__ import annotations

import inspect
import sqlite3

import pytest

from core.contracts.dtos import (
    Provenance, RecordSetAvailability, RecordSetRef, SimulationPath,
)
from core.simulation.contracts import (
    Batch, ChildResult, EvidencePacket, LocalScreenResult, SimulationConfig, SubmissionIntent,
)
from core.simulation.errors import (
    AuditRequired, AuthorizationDenied, EvidenceRequired, JournalMissing, JournalStateError,
    LedgerRequired, ReservationReleaseRefused, SubmissionAlreadyOpen,
    TransactionBoundaryViolation,
)
from core.simulation import sim_store
from core.simulation.sim_store import REQUIRED_TABLES, SUPPORT_TABLES, SimStore

GROUP_KEY = ("REGULAR", "EQUITY", "USA", "1", "FASTEXPR")

def config(expression: str, universe: str = "TOP3000") -> SimulationConfig:
    """A child whose `config_hash` the dataclass computes. The universe varies because it is
    *not* a shared setting (U-5) — a TOP500/1000/2000/3000 sweep is one parent, not four."""
    return SimulationConfig(
        type="REGULAR", instrumentType="EQUITY", region="USA", universe=universe, delay=1,
        language="FASTEXPR", expression=expression, neutralization="INDUSTRY", decay=6,
        truncation=0.08, pasteurization="ON", nanHandling="OFF", visualization=False,
    )


def batch_of(*expressions: str, batch_id: str = "b1", key: str = "k1") -> Batch:
    children = tuple(config(text) for text in expressions)
    return Batch(
        batch_id=batch_id, group_key=GROUP_KEY, children=children,
        correlation_ids=tuple(f"corr-{key}-{i}" for i in range(len(children))),
        path="ARRAY" if len(children) > 1 else "SINGLE",
    )


def intent_for(batch: Batch, *, key: str = "k1", ordinal: int = 1) -> SubmissionIntent:
    return SubmissionIntent(
        idempotency_key=key, attempt_ordinal=ordinal, batch_hash=batch.batch_hash,
        hypothesis_version_id="hv-1", family_id="fam-1", reservation_id="res-1",
        correlation_ids=batch.correlation_ids, created_at="2026-08-29T10:00:00Z",
    )


def record(store: SimStore, *, key: str = "k1", ordinal: int = 1, batch_id: str = "b1",
           expressions: tuple[str, ...] = ("rank(close)", "rank(open)")):
    batch = batch_of(*expressions, batch_id=batch_id, key=key)
    intent = intent_for(batch, key=key, ordinal=ordinal)
    store.record_intent(intent=intent, batch=batch)
    return intent, batch


@pytest.fixture()
def store() -> SimStore:
    return SimStore()


@pytest.fixture()
def submitted(store: SimStore) -> SimStore:
    """A store with one batch journalled, sent, and a parent registered."""
    record(store)
    store.register_parent(
        idempotency_key="k1", attempt_ordinal=1, parent_id="P1",
        progress_url="/simulations/P1", status="WAITING", batch_id="b1",
        observed_at="2026-08-29T10:00:01Z", http_status=201,
    )
    return store

def packet_for(child_id: str = "C0", *, missing: tuple[str, ...] = (),
               schema_version: int = 1) -> EvidencePacket:
    return EvidencePacket(
        packet_id=f"pk-{child_id}-{schema_version}", child_id=child_id, parent_id="P1",
        alpha_id="A1", simulation_path=SimulationPath.REMOTE_API, quota_cost=1,
        promotion_eligible=True, config_hash="ch1", rule_bundle_hash="rb1", prereg_id="pre-1",
        record_sets=(
            RecordSetRef(name="coverage", title="Coverage",
                         availability=RecordSetAvailability.AVAILABLE),
            RecordSetRef(name="pnl", title="PnL",
                         availability=RecordSetAvailability.NOT_FETCHED),
        ),
        facts={"sharpe": 1.5}, derived={"fdr": 0.1}, pnl_window_start="2015-01-02",
        pnl_window_end="2025-01-02", sample_count=2500,
        provenance=Provenance(entity_id="hv-1", created_at="2026-08-29T10:00:00Z",
                              config_hash="ch1", rule_bundle_hash="rb1"),
        missing_evidence=missing, schema_version=schema_version,
    )


def tampered(child_id: str, **overrides) -> EvidencePacket:
    """A packet whose invariants were broken *after* construction.

    `EvidencePacket.__post_init__` refuses each of these already, so the store's own guards are
    reachable only by mutating a frozen instance. That is not a contrived case: it is the shape
    a direct INSERT or a future migration would produce, and the store is the last line.
    """
    item = packet_for(child_id)
    for name, value in overrides.items():
        object.__setattr__(item, name, value)
    return item


def child_result(index: int, *, alpha: str | None = "A1", status: str = "COMPLETE",
                 path: SimulationPath = SimulationPath.REMOTE_API,
                 quota: object = 1, eligible: bool = True) -> ChildResult:
    return ChildResult(
        child_id=f"C{index}", parent_id="P1", child_index=index,
        correlation_id=f"corr-k1-{index}", alpha_id=alpha, status=status,
        simulation_path=path, quota_cost=quota, promotion_eligible=eligible, resolved_at="t21",
    )


def screen(screen_id: str = "ls-1") -> LocalScreenResult:
    return LocalScreenResult(
        screen_id=screen_id, config_hash="ch1", hypothesis_version_id="hv-1",
        attempt_key="ak-1", metrics={"sharpe": 1.1}, ran_at="t70", sdk_version="0.1.0",
    )

# -- schema (§7, §7.1, §7.2, §40.1) -------------------------------------------


def test_schema_is_complete_and_verified_eagerly(store: SimStore) -> None:
    shape = store.describe_schema()
    assert shape["spec_tables"] == len(REQUIRED_TABLES) == 14
    assert shape["support_tables"] == len(SUPPORT_TABLES) == 2
    assert shape["spec_triggers"] == 13
    assert shape["indexes"] == 5
    assert (shape["missing_tables"], shape["missing_triggers"], shape["missing_indexes"]) == (
        [], [], [],
    )


def test_no_partial_indexes(store: SimStore) -> None:
    """B4's lesson: a `WHERE` on an index makes the planner skip it for the query that needed
    it most, and the symptom is a slow scan nobody attributes to the index."""
    assert store.partial_indexes() == ()


def test_foreign_keys_are_read_back_not_assumed(store: SimStore) -> None:
    with store.reading() as connection:
        assert int(connection.execute("PRAGMA foreign_keys").fetchone()[0]) == 1
        assert int(connection.execute("PRAGMA busy_timeout").fetchone()[0]) == 30_000


def test_file_backed_store_is_wal(tmp_path) -> None:
    """WAL matters for the single-writer/many-reader shape B7 runs in. An in-memory database
    reports `memory` and cannot answer the question, so this test needs a real file."""
    with SimStore(tmp_path / "b7.db").reading() as connection:
        assert connection.execute("PRAGMA journal_mode").fetchone()[0] == "wal"


def test_counts_cover_every_table(store: SimStore) -> None:
    counts = store.counts()
    assert set(counts) == set(REQUIRED_TABLES + SUPPORT_TABLES)
    assert all(value == 0 for name, value in counts.items() if name != "sim_schema_version")

# -- unit 1: record intent (§23.1, §23.4) -------------------------------------


def test_intent_writes_the_journal_the_batch_and_every_child(store: SimStore) -> None:
    record(store)
    assert store.journal_row("k1", 1)["state"] == "INTENT"
    assert store.journal_row("k1", 1)["resources_held"] == 1
    assert len(store.batch_children("b1")) == 2
    assert store.batch_child_for_correlation("corr-k1-0")["child_index"] == 0
    assert store.transitions("k1")[0]["to_state"] == "INTENT"
    assert store.open_attempt("k1") is not None


def test_the_same_attempt_twice_is_refused(store: SimStore) -> None:
    record(store)
    with pytest.raises(SubmissionAlreadyOpen) as failure:
        record(store, batch_id="b1-again")
    assert failure.value.reason_code == "INTENT_ALREADY_RECORDED"


def test_a_second_open_attempt_for_one_key_is_refused(store: SimStore) -> None:
    """§23.4's lock, without a partial index. Two live attempts for one idempotency key means
    two reservations for one piece of work, and the second one pays twice."""
    record(store)
    with pytest.raises(SubmissionAlreadyOpen) as failure:
        record(store, ordinal=2, batch_id="b2")
    assert failure.value.reason_code == "ATTEMPT_ALREADY_OPEN"

# -- unit 2: journal transition (§8.1, §20.1) ---------------------------------


def test_only_legal_edges_move_the_journal(store: SimStore) -> None:
    record(store)
    with pytest.raises(JournalStateError):
        store.transition_journal(
            idempotency_key="k1", attempt_ordinal=1, to_state="RESOLVED",
            reason_code="X", occurred_at="t",
        )


def test_a_missing_journal_row_is_not_a_silent_no_op(store: SimStore) -> None:
    with pytest.raises(JournalMissing):
        store.transition_journal(
            idempotency_key="nobody", attempt_ordinal=1, to_state="SENT",
            reason_code="X", occurred_at="t",
        )


def test_an_unknown_never_releases_its_reservation(store: SimStore) -> None:
    """§20.1's asymmetry, enforced before the UPDATE rather than reviewed afterwards: a
    wrongly-held reservation costs throughput, a wrongly-released one costs a duplicate alpha
    that can never be deleted."""
    record(store)
    with pytest.raises(ReservationReleaseRefused) as failure:
        store.transition_journal(
            idempotency_key="k1", attempt_ordinal=1, to_state="UNKNOWN",
            reason_code="TIMEOUT", occurred_at="t", release_resources=True,
        )
    assert failure.value.reason_code == "UNKNOWN_HOLDS_RESOURCES"


def test_an_unknown_holds_its_reservation(store: SimStore) -> None:
    record(store)
    store.transition_journal(
        idempotency_key="k1", attempt_ordinal=1, to_state="UNKNOWN",
        reason_code="HTTP_5XX", occurred_at="t", http_status=503,
    )
    row = store.journal_row("k1", 1)
    assert (row["state"], row["resources_held"]) == ("UNKNOWN", 1)


def test_the_database_refuses_a_backward_edge_too(store: SimStore) -> None:
    """The Python check and the trigger are the same rule in two places on purpose: the trigger
    is what a direct INSERT still has to get past."""
    record(store)
    store.transition_journal(
        idempotency_key="k1", attempt_ordinal=1, to_state="REJECTED",
        reason_code="HTTP_400", occurred_at="t",
    )
    with store.reading() as connection, pytest.raises(sqlite3.IntegrityError):
        connection.execute("UPDATE sim_submission_journal SET state='INTENT'")

def test_the_journals_identity_columns_are_immutable(store: SimStore) -> None:
    record(store)
    with store.reading() as connection:
        for column in ("batch_hash", "correlation_ids_json", "hypothesis_version_id"):
            with pytest.raises(sqlite3.IntegrityError):
                connection.execute(f"UPDATE sim_submission_journal SET {column}='x'")


def test_transition_rows_are_append_only(store: SimStore) -> None:
    record(store)
    with store.reading() as connection:
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("UPDATE sim_journal_transition SET to_state='FAIL'")
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("DELETE FROM sim_journal_transition")


def test_batch_rows_are_append_only(store: SimStore) -> None:
    record(store)
    with store.reading() as connection:
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("UPDATE sim_batch_child SET config_hash='x'")
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("DELETE FROM sim_batch")


# -- unit 3: parent registration and polls (§8.2, §21) ------------------------


def test_sent_and_the_parent_row_commit_together(store: SimStore) -> None:
    """A `SENT` with no parent row is unpollable — the state says work is in flight and nothing
    records where to ask about it."""
    record(store)
    assert store.register_parent(
        idempotency_key="k1", attempt_ordinal=1, parent_id="P1", progress_url="/simulations/P1",
        status="WAITING", batch_id="b1", observed_at="t1", http_status=201,
    )
    assert store.journal_row("k1", 1)["state"] == "SENT"
    assert store.parent("P1")["progress_url"] == "/simulations/P1"


def test_registering_the_same_parent_twice_is_a_replay(submitted: SimStore) -> None:
    assert submitted.register_parent(
        idempotency_key="k1", attempt_ordinal=1, parent_id="P1", progress_url="/simulations/P1",
        status="WAITING", batch_id="b1", observed_at="t2",
    ) is False

def test_a_parents_identity_is_immutable_and_the_url_freezes_once_set(submitted: SimStore) -> None:
    """S-4: the `progress_url` is the platform's string, stored verbatim and handed back. A
    rewritten one is a poll pointed somewhere the platform never named."""
    with submitted.reading() as connection:
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("UPDATE sim_parent SET parent_id='Q1' WHERE parent_id='P1'")
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("UPDATE sim_parent SET progress_url='/elsewhere'")


def test_poll_ordinals_are_a_replay_key_not_a_counter(submitted: SimStore) -> None:
    assert submitted.next_poll_ordinal("P1") == 1
    assert submitted.record_poll(
        parent_id="P1", poll_ordinal=1, observed_at="t10", status="SIMULATING", progress=0.4,
        retry_after_seconds=5,
    )
    assert submitted.record_poll(
        parent_id="P1", poll_ordinal=1, observed_at="t11", status="SIMULATING"
    ) is False
    assert submitted.next_poll_ordinal("P1") == 2


def test_a_poll_for_an_unregistered_parent_raises_rather_than_reading_as_a_replay(
    store: SimStore,
) -> None:
    """The reason `_is_duplicate` exists. A foreign-key failure caught as "already polled" would
    hide a parent that went missing — a simulation still running, still holding quota, and
    nothing watching it."""
    with pytest.raises(TransactionBoundaryViolation) as failure:
        store.record_poll(parent_id="ghost", poll_ordinal=1, observed_at="t", status="WAITING")
    assert failure.value.reason_code == "CONSTRAINT_REFUSED"


def test_last_progress_at_advances_only_when_something_moved(submitted: SimStore) -> None:
    """A parent answering `SIMULATING 40%` fifty times has not progressed. A timestamp refreshed
    on every poll makes the staleness detector report health forever."""
    submitted.record_poll(parent_id="P1", poll_ordinal=1, observed_at="t10",
                          status="SIMULATING", progress=0.4)
    first = submitted.parent("P1")["last_progress_at"]
    submitted.record_poll(parent_id="P1", poll_ordinal=2, observed_at="t12",
                          status="SIMULATING", progress=0.4)
    assert submitted.parent("P1")["last_progress_at"] == first
    submitted.record_poll(parent_id="P1", poll_ordinal=3, observed_at="t13",
                          status="SIMULATING", progress=0.9)
    assert submitted.parent("P1")["last_progress_at"] == "t13"
    assert submitted.parent("P1")["poll_count"] == 3

def test_retry_after_presence_defaults_to_what_a_value_implies(submitted: SimStore) -> None:
    """§21 emits `RETRY_AFTER_ABSENT` off this column, and a false negative there licenses a
    faster poll than the platform asked for — which is the compliance rule, not a nicety."""
    submitted.record_poll(parent_id="P1", poll_ordinal=1, observed_at="t10",
                          status="SIMULATING", retry_after_seconds=5)
    submitted.record_poll(parent_id="P1", poll_ordinal=2, observed_at="t11", status="SIMULATING")
    rows = submitted.polls("P1")
    assert (rows[0]["retry_after_present"], rows[1]["retry_after_present"]) == (1, 0)
    assert submitted.last_retry_after("P1") == 5


def test_last_retry_after_is_none_when_we_were_never_given_one(submitted: SimStore) -> None:
    submitted.record_poll(parent_id="P1", poll_ordinal=1, observed_at="t10", status="SIMULATING")
    assert submitted.last_retry_after("P1") is None


def test_poll_rows_are_append_only(submitted: SimStore) -> None:
    submitted.record_poll(parent_id="P1", poll_ordinal=1, observed_at="t10", status="SIMULATING")
    with submitted.reading() as connection:
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("UPDATE sim_parent_poll SET status='FAIL'")
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("DELETE FROM sim_parent_poll")


def test_in_flight_and_stale_are_reports_not_verdicts(submitted: SimStore) -> None:
    submitted.record_poll(parent_id="P1", poll_ordinal=1, observed_at="t10",
                          status="SIMULATING", progress=0.4)
    assert [row["parent_id"] for row in submitted.parents_in_flight()] == ["P1"]
    assert [row["parent_id"] for row in submitted.stale_parents(no_progress_since="t99")] == ["P1"]
    assert submitted.stale_parents(no_progress_since="t00") == ()


def test_a_parent_never_polled_counts_as_stale(submitted: SimStore) -> None:
    """`last_progress_at IS NULL` is the case most worth surfacing: registered and never
    successfully polled. Excluding nulls would hide it forever."""
    assert [row["parent_id"] for row in submitted.stale_parents(no_progress_since="t00")] == ["P1"]


def test_a_terminal_parent_leaves_flight_and_enters_fanout(submitted: SimStore) -> None:
    submitted.record_poll(parent_id="P1", poll_ordinal=1, observed_at="t20", status="COMPLETE",
                          progress=1.0, child_count=2, fanout_state="CHILDREN_PENDING",
                          terminal_at="t20")
    assert submitted.parents_in_flight() == ()
    assert [row["parent_id"] for row in submitted.parents_awaiting_fanout()] == ["P1"]


def test_an_unknown_fanout_state_is_refused(submitted: SimStore) -> None:
    with pytest.raises(JournalStateError) as failure:
        submitted.record_fanout_state(parent_id="P1", fanout_state="PROBABLY")
    assert failure.value.reason_code == "FANOUT_STATE_UNKNOWN"

@pytest.fixture()
def terminal(submitted: SimStore) -> SimStore:
    submitted.record_poll(parent_id="P1", poll_ordinal=1, observed_at="t20", status="COMPLETE",
                          progress=1.0, child_count=2, fanout_state="CHILDREN_PENDING",
                          terminal_at="t20")
    return submitted


# -- unit 4: child resolve (§8.3, I3) -----------------------------------------


def test_children_resolve_once_and_replay_cleanly(terminal: SimStore) -> None:
    assert terminal.resolve_child(child=child_result(0), ledger_row_key="P1")
    assert terminal.resolve_child(child=child_result(0), ledger_row_key="P1") is False
    assert terminal.child_indexes_for("P1") == (0,)


def test_a_resolved_child_must_be_in_the_attempt_ledger(terminal: SimStore) -> None:
    """An uncounted trial makes every multiple-comparison correction too generous, in the
    direction that flatters the results (I3)."""
    with pytest.raises(LedgerRequired) as failure:
        terminal.resolve_child(child=child_result(0), ledger_row_key="   ")
    assert failure.value.reason_code == "LEDGER_ROW_REQUIRED"


def test_the_fanout_resumes_at_the_lowest_gap(terminal: SimStore) -> None:
    """Sequential fetches plus a crash means resuming at the first *missing* index, not one past
    the highest — a hole left behind is a trial that ran and was never counted."""
    assert terminal.next_child_index("P1") == 0
    terminal.resolve_child(child=child_result(1), ledger_row_key="P1")
    assert terminal.next_child_index("P1") == 0
    terminal.resolve_child(child=child_result(0), ledger_row_key="P1")
    assert terminal.next_child_index("P1") is None


def test_without_a_child_count_completeness_is_never_claimed(submitted: SimStore) -> None:
    """U-13: `children[]` is trusted only on a terminal parent. With no count, the honest answer
    is "the first gap" and never "all of them are here"."""
    assert submitted.parent("P1")["child_count"] is None
    assert submitted.next_child_index("P1") == 0


def test_an_unknown_quota_cost_survives_the_round_trip(terminal: SimStore) -> None:
    """`'UNKNOWN'` is the value that must not become a number or a NULL — B5 divides by these,
    and a NULL reads as "no cost" to every SUM."""
    terminal.resolve_child(
        child=child_result(0, alpha=None, status="ERROR", quota="UNKNOWN", eligible=False),
        ledger_row_key="P1",
    )
    assert terminal.child("C0")["quota_cost"] == "UNKNOWN"
    assert terminal.child("C0")["alpha_id"] is None

def test_a_terminal_child_status_and_its_alpha_id_are_frozen(terminal: SimStore) -> None:
    """The alpha id is the one identifier that outlives everything else in this system. A
    rewritten one silently reattributes a live alpha to a different trial."""
    terminal.resolve_child(child=child_result(0), ledger_row_key="P1")
    with terminal.reading() as connection:
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("UPDATE sim_child SET status='FAIL' WHERE child_id='C0'")
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("UPDATE sim_child SET alpha_id='A9' WHERE child_id='C0'")
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("DELETE FROM sim_child WHERE child_id='C0'")


def test_a_quota_cost_of_zero_is_refused_at_the_column(terminal: SimStore) -> None:
    with terminal.reading() as connection, pytest.raises(sqlite3.IntegrityError):
        connection.execute(
            "INSERT INTO sim_child(child_id, parent_simulation_id, child_index, correlation_id,"
            " status, simulation_path, quota_cost, ledger_row_key)"
            " VALUES('CZ','P1',9,'corr-z','COMPLETE','REMOTE_API','0','P1')"
        )


def test_a_child_is_findable_by_its_correlation_id(terminal: SimStore) -> None:
    terminal.resolve_child(child=child_result(0), ledger_row_key="P1")
    assert terminal.child_for_correlation("corr-k1-0")["child_id"] == "C0"


def test_fanout_completion_is_recorded_explicitly(terminal: SimStore) -> None:
    terminal.record_fanout_state(parent_id="P1", fanout_state="CHILDREN_FETCHED")
    assert terminal.parents_awaiting_fanout() == ()


# -- unit 5: packet build (§9.7, I8) ------------------------------------------


def test_a_packet_stores_its_record_sets_and_missing_items(terminal: SimStore) -> None:
    assert terminal.store_packet(packet=packet_for("C0"), created_at="t30")
    assert terminal.store_packet(packet=packet_for("C0"), created_at="t31") is False
    assert terminal.availability_for("pk-C0-1") == {
        "coverage": "AVAILABLE", "pnl": "NOT_FETCHED",
    }
    assert terminal.missing_for("pk-C0-1") == ()
    assert bool(terminal.packet_for("C0")["packet_hash"])


def test_four_availability_states_stay_four(terminal: SimStore) -> None:
    """F-21: a fetch that failed is `UNKNOWN`, not `MISSING`. `MISSING` is a claim the platform
    made; collapsing them turns "we could not look" into "there is nothing there"."""
    terminal.store_packet(packet=packet_for("C0"), created_at="t30")
    stored = {row["set_name"]: row["availability"] for row in terminal.record_sets_for("pk-C0-1")}
    assert stored["pnl"] == "NOT_FETCHED"

def test_missing_evidence_items_become_queryable_rows(terminal: SimStore) -> None:
    terminal.store_packet(
        packet=packet_for("C1", missing=("turnover", "coverage")), created_at="t32"
    )
    assert terminal.missing_for("pk-C1-1") == ("coverage", "turnover")


def test_an_unstated_missing_evidence_is_refused(terminal: SimStore) -> None:
    """`()` asserts that nothing is missing; `None` is the absence of that assertion (§9.7), and
    a column accepting both lets the second masquerade as the first."""
    with pytest.raises(EvidenceRequired) as failure:
        terminal.store_packet(
            packet=tampered("C0", missing_evidence=None), created_at="t"
        )
    assert failure.value.reason_code == "MISSING_EVIDENCE_UNSTATED"


def test_an_unhashed_packet_is_refused(terminal: SimStore) -> None:
    with pytest.raises(EvidenceRequired) as failure:
        terminal.store_packet(packet=tampered("C0", packet_hash=""), created_at="t")
    assert failure.value.reason_code == "PACKET_HASH_MISSING"


def test_local_evidence_may_never_promote(terminal: SimStore) -> None:
    """I8, and it is the database that says no. A BrainLabs run costs no platform quota, which
    makes it feel free — the trigger is what stops "free" becoming "promotable"."""
    with pytest.raises(AuthorizationDenied) as failure:
        terminal.store_packet(
            packet=tampered(
                "C0", simulation_path=SimulationPath.BRAINLABS_LOCAL, quota_cost="UNKNOWN",
                promotion_eligible=True,
            ),
            created_at="t",
        )
    assert failure.value.reason_code == "LOCAL_EVIDENCE_REFUSED"


def test_local_evidence_carries_an_unknown_quota_cost(terminal: SimStore) -> None:
    with pytest.raises(AuthorizationDenied):
        terminal.store_packet(
            packet=tampered(
                "C0", simulation_path=SimulationPath.BRAINLABS_LOCAL, quota_cost=3,
                promotion_eligible=False,
            ),
            created_at="t",
        )


def test_a_well_formed_local_packet_is_accepted(terminal: SimStore) -> None:
    packet = tampered(
        "C0", simulation_path=SimulationPath.BRAINLABS_LOCAL, quota_cost="UNKNOWN",
        promotion_eligible=False,
    )
    assert terminal.store_packet(packet=packet, created_at="t33")
    assert terminal.packet("pk-C0-1")["promotion_eligible"] == 0

def test_packets_and_their_evidence_rows_are_immutable(terminal: SimStore) -> None:
    """§7.3 forbids recomputing a stored `packet_hash`. A deleted `ev_packet_missing` row is
    worse than an edited figure: it turns "we recorded that this was absent" into "nothing was
    absent" — the §9.7 assertion falsified rather than reported."""
    terminal.store_packet(packet=packet_for("C0", missing=("coverage",)), created_at="t30")
    with terminal.reading() as connection:
        for statement in (
            "UPDATE ev_packet SET sample_count=1",
            "DELETE FROM ev_packet",
            "UPDATE ev_record_set SET availability='MISSING'",
            "DELETE FROM ev_record_set",
            "UPDATE ev_packet_missing SET item='x'",
            "DELETE FROM ev_packet_missing",
        ):
            with pytest.raises(sqlite3.IntegrityError):
                connection.execute(statement)


def test_a_smoothed_packet_is_not_a_packet(terminal: SimStore) -> None:
    with terminal.reading() as connection, pytest.raises(sqlite3.IntegrityError):
        connection.execute(
            "INSERT INTO ev_packet(packet_id, child_id, parent_id, simulation_path, quota_cost,"
            " promotion_eligible, config_hash, rule_bundle_hash, prereg_id, facts_json,"
            " derived_json, sample_count, provenance_json, smoothing, missing_evidence_json,"
            " schema_version, packet_hash, created_at)"
            " VALUES('pkx','cx','P1','REMOTE_API','1',1,'c','r','p','{}','{}',1,'{}','EWMA',"
            "'[]',1,'h','t')"
        )


def test_a_packet_is_read_back_at_a_named_schema_version(terminal: SimStore) -> None:
    """Not "the latest". A shape change means new packets at a new version alongside the old
    ones, and a reader that silently took the newest would compare figures computed under two
    different shapes."""
    terminal.store_packet(packet=packet_for("C0"), created_at="t30")
    assert terminal.packet_for("C0", schema_version=2) is None
    assert terminal.packet_for("C0")["schema_version"] == 1

# -- unit 6: shrink (§8.4, §9.5, N-29) ----------------------------------------


def shrunk(store: SimStore, *, key: str = "k2", batch_id: str = "b2"):
    batch = batch_of("rank(volume)", batch_id=batch_id, key=key)
    return intent_for(batch, key=key), batch


def test_a_shrink_writes_its_event_and_the_new_intents_together(store: SimStore) -> None:
    """A shrink recorded without its new reservations submits at the wrong cost: the event says
    the batch became five, the journal still holds a reservation for ten."""
    record(store)
    intent, batch = shrunk(store)
    assert store.record_shrink(
        batch_id="b1", ladder_index=1, from_size=2, to_size=1, classification="RESOURCE",
        occurred_at="t41", new_intents=((intent, batch),), resource_phrase_matched=True,
        reason_code="RESOURCE_SHRINK",
    )
    assert store.journal_row("k2", 1)["state"] == "INTENT"
    assert store.batch("b2")["parent_batch_id"] == "b1"
    assert store.batch("b2")["ladder_index"] == 1
    assert len(store.shrink_events("b1")) == 1


def test_a_shrunk_batch_gets_a_new_idempotency_key(store: SimStore) -> None:
    """N-29: reusing the pre-shrink key makes the retry indistinguishable from the original. The
    key is derived from the child hashes, and the children are now different — so it changes by
    construction rather than by anyone remembering."""
    _, original = record(store)
    intent, batch = shrunk(store)
    assert intent.batch_hash != original.batch_hash
    assert intent.idempotency_key != "k1"


def test_the_same_ladder_step_twice_is_a_replay(store: SimStore) -> None:
    record(store)
    store.record_shrink(batch_id="b1", ladder_index=1, from_size=2, to_size=1,
                        classification="RESOURCE", occurred_at="t41")
    assert store.record_shrink(batch_id="b1", ladder_index=1, from_size=2, to_size=1,
                               classification="RESOURCE", occurred_at="t42") is False


def test_the_floor_records_a_reclassification_not_a_smaller_batch(store: SimStore) -> None:
    """§8.4: at size 1 the resource reading has been disproved. `to_size` is NULL, no new intents
    exist, and the new verdict is `UNKNOWN` — which holds the reservation and quarantines."""
    record(store)
    assert store.record_shrink(
        batch_id="b1", ladder_index=3, from_size=1, to_size=None, classification="RESOURCE",
        occurred_at="t43", reclassified=True, new_classification="UNKNOWN",
        reason_code="SHRINK_FLOOR_REACHED",
    )
    row = store.reclassified_shrinks()[0]
    assert (row["to_size"], row["new_classification"]) == (None, "UNKNOWN")

# -- unit 7: quarantine (§20, §23.1, §24) --------------------------------------


@pytest.fixture()
def quarantined(store: SimStore) -> SimStore:
    """One attempt whose outcome nobody knows: journalled `UNKNOWN`, quarantine open, hold kept."""
    _, batch = record(store)
    store.transition_journal(
        idempotency_key="k1", attempt_ordinal=1, to_state="UNKNOWN",
        reason_code="HTTP_5XX", occurred_at="t50", http_status=502,
    )
    store.open_quarantine(
        idempotency_key="k1", attempt_ordinal=1, batch_hash=batch.batch_hash,
        reason_code="HTTP_5XX", opened_at="t50", reservation_id="res-1",
    )
    return store


def test_an_unknown_quarantine_holds_its_resources_from_the_first_row(quarantined: SimStore) -> None:
    """`resources_held` defaults to 1 and no code path opens a quarantine with it at 0. §20.1: a
    wrongly-held reservation costs throughput, a wrongly-released one costs a duplicate alpha."""
    row = quarantined.quarantine("k1")
    assert (row["state"], row["resources_held"], row["attempt_count"]) == ("OPEN", 1, 0)
    assert [item["idempotency_key"] for item in quarantined.quarantines_holding_resources()] == ["k1"]


def test_a_second_unknown_for_one_attempt_is_the_same_unknown(quarantined: SimStore) -> None:
    assert quarantined.open_quarantine(
        idempotency_key="k1", attempt_ordinal=1, batch_hash="bh", reason_code="TIMEOUT",
        opened_at="t51",
    ) is False
    assert quarantined.quarantine("k1")["reason_code"] == "HTTP_5XX"


def test_a_quarantine_has_no_expiry(quarantined: SimStore) -> None:
    """Neither the query nor the schema mentions an expiry. A time-based sweep would be a third
    clearer besides a definitive read and a named human — the one that releases a reservation
    for a submission that did land (§20.1)."""
    with quarantined.reading() as connection:
        columns = {
            row[1] for row in connection.execute("PRAGMA table_info(sim_unknown_state)")
        }
    assert not columns & {"expires_at", "expiry", "ttl_seconds", "auto_release_at"}
    for _ in range(3):
        assert len(quarantined.open_quarantines()) == 1
        assert quarantined.quarantine("k1")["resources_held"] == 1


def test_a_read_that_concludes_nothing_is_still_recorded(quarantined: SimStore) -> None:
    """Otherwise "nobody has looked at this" and "we have looked six times and it is still
    ambiguous" are the same row."""
    assert quarantined.record_reconciliation_attempt(
        attempt_id="ra-1", idempotency_key="k1", attempted_at="t52",
        evidence_kind="PLATFORM_READ", reason_code="AMBIGUOUS", conclusive=False,
    )
    assert quarantined.record_reconciliation_attempt(
        attempt_id="ra-2", idempotency_key="k1", attempted_at="t53",
        evidence_kind="PLATFORM_READ", reason_code="AMBIGUOUS",
    )
    row = quarantined.quarantine("k1")
    assert (row["state"], row["attempt_count"], row["last_attempt_at"]) == ("OPEN", 2, "t53")
    assert [item["conclusive"] for item in quarantined.reconciliation_attempts("k1")] == [0, 0]


def test_the_same_reconciliation_attempt_twice_is_a_replay(quarantined: SimStore) -> None:
    quarantined.record_reconciliation_attempt(
        attempt_id="ra-1", idempotency_key="k1", attempted_at="t52",
        evidence_kind="PLATFORM_READ", reason_code="AMBIGUOUS",
    )
    assert quarantined.record_reconciliation_attempt(
        attempt_id="ra-1", idempotency_key="k1", attempted_at="t99",
        evidence_kind="PLATFORM_READ", reason_code="AMBIGUOUS",
    ) is False
    assert quarantined.quarantine("k1")["attempt_count"] == 1


def test_reconciliation_attempts_are_append_only(quarantined: SimStore) -> None:
    quarantined.record_reconciliation_attempt(
        attempt_id="ra-1", idempotency_key="k1", attempted_at="t52",
        evidence_kind="PLATFORM_READ", reason_code="AMBIGUOUS",
    )
    with quarantined.connect() as connection:
        with pytest.raises(sqlite3.IntegrityError, match="RECONCILIATION_APPEND_ONLY"):
            connection.execute(
                "UPDATE sim_reconciliation_attempt SET conclusive=1 WHERE attempt_id='ra-1'"
            )
        with pytest.raises(sqlite3.IntegrityError, match="RECONCILIATION_APPEND_ONLY"):
            connection.execute("DELETE FROM sim_reconciliation_attempt WHERE attempt_id='ra-1'")


def test_a_definitive_read_closes_the_quarantine_and_releases_the_hold(
    quarantined: SimStore,
) -> None:
    """One transaction: the quarantine closes, the journal reaches `RESOLVED`, the hold drops,
    the audit row lands, and `sim_journal_open` clears so the next attempt ordinal is free."""
    quarantined.resolve_quarantine(
        idempotency_key="k1", attempt_ordinal=1, state="RESOLVED_BY_READ",
        resolution_reason="platform reports the parent COMPLETE", resolved_state="RESOLVED",
        evidence_kind="PLATFORM_READ", resolved_at="t54", attempt_id="ra-9", http_status=200,
    )
    row = quarantined.quarantine("k1")
    assert (row["state"], row["resources_held"], row["resolved_state"]) == (
        "RESOLVED_BY_READ", 0, "RESOLVED",
    )
    journal = quarantined.journal_row("k1", 1)
    assert (journal["state"], journal["resources_held"]) == ("RESOLVED", 0)
    assert quarantined.open_attempt("k1") is None
    assert quarantined.reconciliation_attempts("k1")[0]["conclusive"] == 1
    assert not quarantined.quarantines_holding_resources()
    assert [item["to_state"] for item in quarantined.transitions("k1")][-1] == "RESOLVED"


def test_a_resolution_may_keep_the_hold(quarantined: SimStore) -> None:
    """`REJECTED` needs proof nothing was created; a resolution that is not sure of that keeps
    the reservation. The store does not decide — it records what the caller was willing to say."""
    quarantined.resolve_quarantine(
        idempotency_key="k1", attempt_ordinal=1, state="RESOLVED_BY_HUMAN",
        resolution_reason="operator confirmed the parent exists", resolved_state="RESOLVED",
        evidence_kind="HUMAN", resolved_at="t54", human_id="ritesh", release_resources=False,
    )
    assert quarantined.quarantine("k1")["resources_held"] == 1
    assert quarantined.journal_row("k1", 1)["resources_held"] == 1


def test_a_blank_resolution_reason_is_refused_twice(quarantined: SimStore) -> None:
    """In Python for the message, and in the database for the direct write. A tab is not a
    reason: `trim(X)` strips only spaces, so the trigger trims the whole whitespace set."""
    with pytest.raises(AuditRequired) as failure:
        quarantined.resolve_quarantine(
            idempotency_key="k1", attempt_ordinal=1, state="RESOLVED_BY_READ",
            resolution_reason="   ", resolved_state="RESOLVED", evidence_kind="PLATFORM_READ",
            resolved_at="t54",
        )
    assert failure.value.reason_code == "QUARANTINE_REASON_REQUIRED"
    with quarantined.connect() as connection:
        with pytest.raises(sqlite3.IntegrityError, match="QUARANTINE_REASON_REQUIRED"):
            connection.execute(
                "UPDATE sim_unknown_state SET state='RESOLVED_BY_READ', resolution_reason=char(9)"
                " WHERE idempotency_key='k1'"
            )
    assert quarantined.quarantine("k1")["state"] == "OPEN"


def test_a_human_resolution_names_a_human_and_not_a_machine(quarantined: SimStore) -> None:
    """Releasing held quota on a robot's signature is the failure §20 spends a section
    preventing, so `human_id='automation'` is refused in the database, not in a review comment."""
    with pytest.raises(AuditRequired) as failure:
        quarantined.resolve_quarantine(
            idempotency_key="k1", attempt_ordinal=1, state="RESOLVED_BY_HUMAN",
            resolution_reason="looked at it", resolved_state="RESOLVED", evidence_kind="HUMAN",
            resolved_at="t54",
        )
    assert failure.value.reason_code == "QUARANTINE_HUMAN_ID_REQUIRED"
    with quarantined.connect() as connection:
        with pytest.raises(sqlite3.IntegrityError, match="QUARANTINE_HUMAN_ID_REQUIRED"):
            connection.execute(
                "UPDATE sim_unknown_state SET state='RESOLVED_BY_HUMAN',"
                " resolution_reason='ok', human_id=char(9) WHERE idempotency_key='k1'"
            )
        for name in (" Bot ", "automation", "CLAUDE", "unknown"):
            with pytest.raises(sqlite3.IntegrityError, match="QUARANTINE_HUMAN_NOT_A_MACHINE"):
                connection.execute(
                    "UPDATE sim_unknown_state SET state='RESOLVED_BY_HUMAN',"
                    " resolution_reason='ok', human_id=? WHERE idempotency_key='k1'",
                    (name,),
                )
    assert quarantined.quarantine("k1")["state"] == "OPEN"


def test_a_quarantine_resolves_only_to_a_resolved_state(quarantined: SimStore) -> None:
    """`OPEN` is not a resolution, and `UNKNOWN` reaches only `RESOLVED` or `REJECTED` (§8.1) —
    so a resolution that would put the journal back into `SENT` is refused before any write."""
    for state in ("OPEN", "CLOSED"):
        with pytest.raises(JournalStateError) as failure:
            quarantined.resolve_quarantine(
                idempotency_key="k1", attempt_ordinal=1, state=state, resolution_reason="ok",
                resolved_state="RESOLVED", evidence_kind="PLATFORM_READ", resolved_at="t54",
            )
        assert failure.value.reason_code == "QUARANTINE_STATE_INVALID"
    with pytest.raises(JournalStateError):
        quarantined.resolve_quarantine(
            idempotency_key="k1", attempt_ordinal=1, state="RESOLVED_BY_READ",
            resolution_reason="ok", resolved_state="SENT", evidence_kind="PLATFORM_READ",
            resolved_at="t54",
        )
    assert quarantined.quarantine("k1")["state"] == "OPEN"
    assert quarantined.journal_row("k1", 1)["state"] == "UNKNOWN"


def test_a_second_resolution_loses_the_compare_and_swap(quarantined: SimStore) -> None:
    """The UPDATE is conditional on `state='OPEN'`, and `_guard` asserts `rowcount == 1`. Two
    reconcilers racing the same quarantine means one of them wrote nothing, which is a
    `TransactionBoundaryViolation` rather than a second release of the same reservation."""
    quarantined.resolve_quarantine(
        idempotency_key="k1", attempt_ordinal=1, state="RESOLVED_BY_READ",
        resolution_reason="platform reports COMPLETE", resolved_state="RESOLVED",
        evidence_kind="PLATFORM_READ", resolved_at="t54",
    )
    with pytest.raises(TransactionBoundaryViolation) as failure:
        quarantined.resolve_quarantine(
            idempotency_key="k1", attempt_ordinal=1, state="RESOLVED_BY_READ",
            resolution_reason="platform reports COMPLETE", resolved_state="RESOLVED",
            evidence_kind="PLATFORM_READ", resolved_at="t55",
        )
    assert failure.value.reason_code == "LOST_COMPARE_AND_SWAP"
    # NONE→INTENT, INTENT→UNKNOWN, UNKNOWN→RESOLVED. The losing resolution added nothing.
    assert len(quarantined.transitions("k1")) == 3


def test_an_unknown_never_auto_releases_on_a_missing_quarantine(store: SimStore) -> None:
    """A resolution for a key nobody quarantined is a refusal, not a no-op — the same
    "a refusal is not a replay" split, in the one place where a silent no-op releases quota."""
    record(store)
    with pytest.raises(TransactionBoundaryViolation):
        store.resolve_quarantine(
            idempotency_key="k1", attempt_ordinal=1, state="RESOLVED_BY_READ",
            resolution_reason="nothing to resolve", resolved_state="RESOLVED",
            evidence_kind="PLATFORM_READ", resolved_at="t54",
        )
    assert store.journal_row("k1", 1)["state"] == "INTENT"


# -- unit 8: local screening (§5.8, I8, U-7) -----------------------------------


def test_a_local_screen_lands_with_its_ledger_key(store: SimStore) -> None:
    """The screen row and the attempt-ledger key in one transaction: a BrainLabs run costs no
    quota and still spends statistical budget, so an unrecorded one flatters every significance
    figure computed from the survivors (U-7, I3)."""
    assert store.record_local_screen(
        result=screen(), window="2015-2025", run_ordinal=1, ledger_row_key="local:ch1:2015-2025",
    )
    row = store.local_screens(config_hash="ch1", window="2015-2025")[0]
    assert row["simulation_path"] == SimulationPath.BRAINLABS_LOCAL.value
    assert (row["quota_cost"], row["promotion_eligible"]) == ("UNKNOWN", 0)
    assert row["ledger_row_key"] == "local:ch1:2015-2025"
    assert store.local_trial_count() == 1


def test_a_local_screen_without_a_ledger_key_is_refused(store: SimStore) -> None:
    """Including a key that is only whitespace. The ledger row is the trial's only record in the
    multiple-comparison denominator; a screen without one is a look at the data nobody counted."""
    for key in ("", "   "):
        with pytest.raises(LedgerRequired) as failure:
            store.record_local_screen(
                result=screen(), window="2015-2025", run_ordinal=1, ledger_row_key=key,
            )
        assert failure.value.reason_code == "LEDGER_ROW_REQUIRED"
    assert store.local_trial_count() == 0


def test_the_same_screen_id_twice_is_a_replay(store: SimStore) -> None:
    store.record_local_screen(
        result=screen(), window="2015-2025", run_ordinal=1, ledger_row_key="l1"
    )
    assert store.record_local_screen(
        result=screen(), window="2015-2025", run_ordinal=1, ledger_row_key="l1"
    ) is False
    assert store.local_trial_count() == 1


def test_screening_the_same_alpha_again_is_a_new_trial(store: SimStore) -> None:
    """§22 lists the local screen as deliberately *not* idempotent. Deduplicating repeats would
    shrink the denominator B5 divides by, and every Deflated Sharpe downstream would improve for
    no reason other than that the work was hidden."""
    assert store.next_run_ordinal(config_hash="ch1", window="2015-2025") == 1
    store.record_local_screen(
        result=screen("ls-1"), window="2015-2025", run_ordinal=1, ledger_row_key="l1"
    )
    ordinal = store.next_run_ordinal(config_hash="ch1", window="2015-2025")
    assert ordinal == 2
    store.record_local_screen(
        result=screen("ls-2"), window="2015-2025", run_ordinal=ordinal, ledger_row_key="l2"
    )
    assert store.local_trial_count() == 2
    assert [row["run_ordinal"] for row in store.local_screens(
        config_hash="ch1", window="2015-2025")] == [1, 2]


def test_a_window_is_part_of_the_screen_identity(store: SimStore) -> None:
    """The same expression screened over a different window is a different trial, so the ordinal
    restarts per window rather than per config."""
    store.record_local_screen(
        result=screen("ls-1"), window="2015-2025", run_ordinal=1, ledger_row_key="l1"
    )
    assert store.next_run_ordinal(config_hash="ch1", window="2010-2015") == 1
    assert store.local_screens(config_hash="ch1", window="2010-2015") == ()


def test_a_promotable_local_screen_is_refused_at_the_insert(store: SimStore) -> None:
    """I8 in the database. `LocalScreenResult.promotion_eligible` is a property with no setter,
    so the only way to reach the trigger is a direct INSERT — which is exactly the caller the
    trigger exists for."""
    with store.connect() as connection:
        with pytest.raises(sqlite3.IntegrityError, match="LOCAL_EVIDENCE_NOT_PROMOTABLE"):
            connection.execute(
                "INSERT INTO sim_local_screen(screen_id, config_hash, window, run_ordinal,"
                " hypothesis_version_id, attempt_key, metrics_json, ran_at, promotion_eligible)"
                " VALUES('ls-x','ch1','w',1,'hv-1','ak','{}','t70',1)"
            )
    assert store.local_trial_count() == 0


def test_a_numeric_local_quota_cost_never_reaches_the_column(store: SimStore) -> None:
    """Two layers, and neither one stores a number. `_quota` refuses to *fabricate* a cost — a 0
    becomes `UNKNOWN`, because a stored zero makes the account's quota accounting read as free
    work that happened. The trigger then refuses the direct INSERT that skips the normaliser."""
    result = screen()
    object.__setattr__(result, "quota_cost", 0)
    store.record_local_screen(result=result, window="w", run_ordinal=1, ledger_row_key="l1")
    assert store.local_screens(config_hash="ch1", window="w")[0]["quota_cost"] == "UNKNOWN"
    with store.connect() as connection:
        with pytest.raises(sqlite3.IntegrityError, match="LOCAL_QUOTA_COST_UNKNOWN"):
            connection.execute(
                "INSERT INTO sim_local_screen(screen_id, config_hash, window, run_ordinal,"
                " hypothesis_version_id, attempt_key, metrics_json, ran_at, quota_cost)"
                " VALUES('ls-x','ch1','w',2,'hv-1','ak','{}','t70','0')"
            )
    assert store.local_trial_count() == 1


def test_a_local_trigger_abort_surfaces_as_an_authorization_denial(store: SimStore) -> None:
    """The catch in `record_local_screen` is defensive — the INSERT hardcodes `promotion_eligible`
    to 0, so nothing in the module can trip I8 today. It is asserted anyway because the failure
    mode of the alternative is a raw `sqlite3.IntegrityError` reaching a caller with an
    unscrubbed message (S-8) and no reason code."""
    failure = sqlite3.IntegrityError("LOCAL_EVIDENCE_NOT_PROMOTABLE")
    with pytest.raises(AuthorizationDenied) as raised:
        sim_store._reraise_local_refusal(failure, config_hash="ch1")
    assert raised.value.reason_code == "LOCAL_EVIDENCE_REFUSED"
    assert sim_store._reraise_local_refusal(
        sqlite3.IntegrityError("UNIQUE constraint failed: sim_local_screen.screen_id")
    ) is None


def test_local_screen_rows_are_append_only(store: SimStore) -> None:
    """A trial that ran cannot be un-run. Editing the row would let a disappointing screen leave
    the denominator, which is the same arithmetic as never recording it."""
    store.record_local_screen(
        result=screen(), window="w", run_ordinal=1, ledger_row_key="l1"
    )
    with store.connect() as connection:
        with pytest.raises(sqlite3.IntegrityError, match="LOCAL_SCREEN_APPEND_ONLY"):
            connection.execute(
                "UPDATE sim_local_screen SET metrics_json='{}' WHERE screen_id='ls-1'"
            )
        with pytest.raises(sqlite3.IntegrityError, match="LOCAL_SCREEN_APPEND_ONLY"):
            connection.execute("DELETE FROM sim_local_screen WHERE screen_id='ls-1'")
    assert store.local_trial_count() == 1


# -- the store reads nothing from a clock -------------------------------------


def test_every_timestamp_is_an_argument() -> None:
    """Not a convenience. A store that reads a clock cannot be replayed, and a reconciliation
    that cannot be replayed is one an operator has to take on trust."""
    source = inspect.getsource(sim_store)
    for clock in ("datetime.now", "time.time", "utcnow", "date.today"):
        assert clock not in source


def test_the_store_cannot_reach_the_network(store: SimStore) -> None:
    """S-1/S-3: no HTTP library is importable from here and nothing session-shaped is reachable.
    A store that could POST would make §23.2's "no HTTP inside a transaction" a convention."""
    source = inspect.getsource(sim_store)
    for library in ("import requests", "import httpx", "import urllib", "import socket",
                    "import subprocess", "aiohttp"):
        assert library not in source
    for name in ("session", "cookies", "token", "password", "api_key"):
        assert not [attr for attr in dir(store) if name in attr.lower()]