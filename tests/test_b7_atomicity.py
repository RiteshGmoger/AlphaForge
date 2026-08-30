"""§23.1's write units, asserted the only way atomicity can be: by breaking one mid-write.

Every other B7 test file asserts what a *completed* write leaves behind. That is not what
§23.1 promises. It promises that a write which does not complete leaves nothing — and the
only evidence for that claim is a failure injected between two statements of the same
transaction, followed by a count of what survived.

The injection is a proxy connection rather than a monkeypatched store method (`Tripwire`
below). A patched method would test the patch: the statements it skipped were never issued,
so a store that had quietly given each table its own transaction would still look atomic.
The proxy lets every statement run for real and interrupts the sequence at a named table,
which is what a crashed process does.

Four units are covered here, and each names the *specific* corruption a non-atomic version
would produce:

**Unit 1, the intent** (§32 case 74). A journal row without its correlation ids cannot be
reconciled — the row says "we were about to submit something" and nothing can ask the
platform what. That is an attempt B5 must count and can never resolve.

**Unit 3, the poll** (§32 case 108). A status advanced without its poll row loses the
`Retry-After` history §21 polls against, and §21's rule — never faster than the last value
the platform asked for — is unenforceable against a history with gaps.

**Unit 4, the child** (§32 case 126). The ledger row is written *before* the child row, on
purpose (§23.1, I3): a child row whose `ledger_row_key` points at a row nobody wrote is an
uncounted trial, and an uncounted trial makes every correction B5 applies too generous.

**Unit 5, the packet.** A packet whose record-set rows land in a second transaction can be
cited in the window between them, and in that window it reads as a packet with no record
sets — indistinguishable from an alpha nobody fetched evidence for.
"""

from __future__ import annotations

import sqlite3
from typing import Any

import pytest

from core.contracts.dtos import (
    Provenance, RecordSetAvailability, RecordSetRef, SimulationPath,
)
from core.simulation.contracts import (
    Batch, ChildResult, EvidencePacket, SimulationConfig, SubmissionIntent,
)
from core.simulation.sim_store import SimStore

GROUP_KEY = ("REGULAR", "EQUITY", "USA", "1", "FASTEXPR")
WRITES = ("INSERT", "UPDATE", "DELETE")


class Interrupted(RuntimeError):
    """What a crash looks like from inside a transaction: not a `sqlite3` error at all.

    Deliberately not an `IntegrityError`. The store catches those and turns several of them
    into replays, so injecting one would test the replay path instead of the rollback.
    """


class Tripwire:
    """A connection that raises the first time a write touches ``table``, then behaves.

    Disarming after one shot is what lets the same store answer `counts()` afterwards — the
    assertion needs a working reader on the far side of the failure, and a proxy that kept
    firing would take the reader down too.

    `ROLLBACK` is never intercepted, because the rollback is the behaviour under test.
    """

    def __init__(self, connection: sqlite3.Connection, table: str) -> None:
        self._connection = connection
        self._table = table
        self.fired = False
        self.seen: list[str] = []

    def execute(self, statement: str, *arguments: Any) -> Any:
        head = statement.lstrip().split(None, 1)[0].upper() if statement.strip() else ""
        if head in WRITES and self._table in statement and not self.fired:
            self.fired = True
            self.seen.append(statement)
            raise Interrupted(f"the process stopped before {self._table} was written")
        return self._connection.execute(statement, *arguments)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._connection, name)


class TripStore(SimStore):
    """A store whose next transaction is interrupted at a named table.

    `arm` is set after construction so the schema migration — which is itself a scripted
    transaction — runs untouched. Arming before `__init__` would fail the store at boot and
    prove nothing about the write units.
    """

    def __init__(self, *arguments: Any, **keywords: Any) -> None:
        self.arm: str | None = None
        self.wires: list[Tripwire] = []
        super().__init__(*arguments, **keywords)

    def connect(self) -> sqlite3.Connection:
        connection = super().connect()
        if not self.arm:
            return connection
        wire = Tripwire(connection, self.arm)
        self.wires.append(wire)
        return wire  # type: ignore[return-value]

    def fired(self) -> bool:
        return any(wire.fired for wire in self.wires)


# -- the fixtures the four units need -----------------------------------------


def config(expression: str) -> SimulationConfig:
    return SimulationConfig(
        type="REGULAR", instrumentType="EQUITY", region="USA", universe="TOP3000", delay=1,
        language="FASTEXPR", expression=expression, neutralization="INDUSTRY", decay=6,
        truncation=0.08, pasteurization="ON", nanHandling="OFF", visualization=False,
    )


def batch_of(*expressions: str) -> Batch:
    children = tuple(config(text) for text in expressions)
    return Batch(
        batch_id="b1", group_key=GROUP_KEY, children=children,
        correlation_ids=tuple(f"corr-k1-{index}" for index in range(len(children))),
        path="ARRAY" if len(children) > 1 else "SINGLE",
    )


def intent_for(batch: Batch) -> SubmissionIntent:
    return SubmissionIntent(
        idempotency_key="k1", attempt_ordinal=1, batch_hash=batch.batch_hash,
        hypothesis_version_id="hv-1", family_id="fam-1", reservation_id="res-1",
        correlation_ids=batch.correlation_ids, created_at="2026-08-29T10:00:00Z",
    )


def packet_for(child_id: str) -> EvidencePacket:
    return EvidencePacket(
        packet_id=f"pk-{child_id}-1", child_id=child_id, parent_id="P1", alpha_id="A1",
        simulation_path=SimulationPath.REMOTE_API, quota_cost=1, promotion_eligible=True,
        config_hash="ch1", rule_bundle_hash="rb1", prereg_id="pre-1",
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
        missing_evidence=("turnover",), schema_version=1,
    )


def journalled(store: SimStore) -> Batch:
    batch = batch_of("rank(close)", "rank(open)")
    store.record_intent(intent=intent_for(batch), batch=batch)
    return batch


def sent(store: SimStore) -> None:
    journalled(store)
    store.register_parent(
        idempotency_key="k1", attempt_ordinal=1, parent_id="P1",
        progress_url="/simulations/P1", status="WAITING", batch_id="b1",
        observed_at="2026-08-29T10:00:01Z", http_status=201,
    )


def empty_of(store: SimStore, *tables: str) -> None:
    counts = store.counts()
    assert [counts[table] for table in tables] == [0 for _ in tables], counts


# =============================================================================
# §23.1 unit 1 — the intent (§32 case 74)
# =============================================================================


def test_intent_transaction_is_atomic() -> None:
    """Case 74. An injected failure leaves **no** batch, child, or mapping rows.

    The trip is set on `sim_batch_child`, which is the last table the unit writes and the one
    that carries the correlation ids. That ordering is what makes the test meaningful: three
    tables have already been written by the time the failure lands, so anything that survives
    is a real half-written intent rather than an untouched database.
    """
    store = TripStore()
    store.arm = "sim_batch_child"
    batch = batch_of("rank(close)", "rank(open)")

    with pytest.raises(Interrupted):
        store.record_intent(intent=intent_for(batch), batch=batch)

    assert store.fired(), "the injection never ran, so nothing was proved"
    store.arm = None
    empty_of(
        store, "sim_submission_journal", "sim_journal_transition", "sim_batch",
        "sim_batch_child",
    )
    assert store.journal_row("k1", 1) is None
    assert store.batch_children("b1") == ()
    # And the key is genuinely free afterwards: a rollback that left the §23.4 lock row behind
    # would refuse every future attempt for this key with `ATTEMPT_ALREADY_OPEN`.
    store.record_intent(intent=intent_for(batch), batch=batch)
    assert store.counts()["sim_batch_child"] == 2
    store.close()


def test_the_intent_lock_row_does_not_survive_a_rollback() -> None:
    """The same unit interrupted one table earlier, because §23.4's lock is the dangerous half.

    `sim_journal_open` is what enforces "one non-terminal attempt per key" without a partial
    index. A lock row that outlived its journal row would be unreachable by every code path —
    nothing to transition, nothing to reconcile — and the key would be permanently unusable.
    """
    store = TripStore()
    store.arm = "sim_batch"
    batch = batch_of("rank(close)")

    with pytest.raises(Interrupted):
        store.record_intent(intent=intent_for(batch), batch=batch)

    assert store.fired()
    store.arm = None
    assert store.open_attempt("k1") is None
    empty_of(store, "sim_journal_open", "sim_submission_journal")
    store.close()


# =============================================================================
# §23.1 unit 3 — the poll (§32 case 108)
# =============================================================================


def test_poll_observation_and_status_are_one_transaction() -> None:
    """Case 108. An injected failure leaves neither the poll row nor the advanced status.

    Trips on the `sim_parent` UPDATE, which runs *after* the poll insert — so the poll row
    exists inside the transaction and must not exist outside it. The parent's own columns are
    asserted too, because "the row is unchanged" is the half a rollback could get wrong in the
    other direction: an UPDATE that committed while its insert rolled back would leave a
    `poll_count` of 1 with no poll to account for it.
    """
    store = TripStore()
    sent(store)
    before = store.parent("P1")
    store.arm = "sim_parent "

    with pytest.raises(Interrupted):
        store.record_poll(
            parent_id="P1", poll_ordinal=1, observed_at="2026-08-29T10:00:30Z",
            status="SIMULATING", progress=0.4, retry_after_seconds=15,
        )

    assert store.fired()
    store.arm = None
    assert store.polls("P1") == ()
    empty_of(store, "sim_parent_poll")
    after = store.parent("P1")
    assert (after["status"], after["poll_count"]) == (before["status"], before["poll_count"])
    assert after["progress"] is None
    assert store.next_poll_ordinal("P1") == 1
    assert store.last_retry_after("P1") is None
    store.close()


def test_a_replayed_ordinal_after_a_rollback_is_a_fresh_write_and_not_a_replay() -> None:
    """The point of the rollback: ordinal 1 is still *available*, not spent.

    A poll row that survived its transaction would make the retry return `False` — the store's
    word for "already recorded" — and the poller would move on believing the observation was
    durable. This is the assertion that distinguishes a rollback from a swallowed error.
    """
    store = TripStore()
    sent(store)
    store.arm = "sim_parent "
    with pytest.raises(Interrupted):
        store.record_poll(
            parent_id="P1", poll_ordinal=1, observed_at="2026-08-29T10:00:30Z",
            status="SIMULATING",
        )
    store.arm = None

    assert store.record_poll(
        parent_id="P1", poll_ordinal=1, observed_at="2026-08-29T10:00:31Z",
        status="SIMULATING", progress=0.4, retry_after_seconds=15,
    ) is True
    assert len(store.polls("P1")) == 1
    assert store.last_retry_after("P1") == 15
    store.close()


# =============================================================================
# §23.1 unit 4 — the child and its ledger key (§32 case 126)
# =============================================================================


def child_result(index: int) -> ChildResult:
    return ChildResult(
        child_id=f"C{index}", parent_id="P1", child_index=index,
        correlation_id=f"corr-k1-{index}", alpha_id="A1", status="COMPLETE",
        simulation_path=SimulationPath.REMOTE_API, quota_cost=1, promotion_eligible=True,
        resolved_at="2026-08-29T10:01:00Z",
    )


def test_child_resolve_and_ledger_are_one_transaction() -> None:
    """Case 126, in the shape this codebase actually implements it.

    B5 owns the attempt ledger, so the two halves cannot share a SQLite transaction. What
    replaces it is stronger in one direction and needs asserting in three parts:

    * `resolve_child` refuses a blank or absent key before it opens a transaction, so no child
      row can be written without one through any path B7 has;
    * the child insert is a single statement, so there is no window *inside* the unit;
    * the fan-out calls the ledger **before** the child row (asserted in the next test), so a
      ledger that raises leaves no child row behind — a counted trial with no child row is
      recoverable, an uncounted one is not.

    Worth naming what is *not* here: `sim_child.ledger_row_key` is nullable at the column, so a
    direct INSERT can still write a child without a key. §7.1's trigger list is closed and does
    not include one for this, so the guarantee is the method boundary rather than the database —
    the one invariant in this store that is not the database's job. Recorded in
    `docs/backend/B7_RESULTS.md`.
    """
    from core.simulation.errors import LedgerRequired

    store = SimStore()
    sent(store)
    for absent in ("", "   ", "\t"):
        with pytest.raises(LedgerRequired) as refusal:
            store.resolve_child(child=child_result(0), ledger_row_key=absent)
        assert refusal.value.reason_code == "LEDGER_ROW_REQUIRED"
    empty_of(store, "sim_child")

    assert store.resolve_child(child=child_result(0), ledger_row_key="SIM-1") is True
    assert store.child("C0")["ledger_row_key"] == "SIM-1"
    store.close()


def test_a_ledger_that_raises_leaves_no_child_row_behind() -> None:
    """The ordering half of case 126, driven through `ChildFanout` rather than the store.

    §23.1 wants both rows or neither; the ledger is out of process, so the fan-out buys the same
    guarantee by writing it first. If that order is ever reversed this test fails and the symptom
    in production would be silent: a `sim_child` row citing a ledger key B5 has never heard of,
    which is exactly what I3 forbids.

    Built through `test_child_fanout.world` so the parent rows, the journal and the scripted
    platform are the ones the fan-out's own tests use — a hand-rolled terminal parent here could
    differ from theirs in a way that made the ordering unreachable.
    """
    from tests import test_child_fanout as fanout_support

    def refusing_ledger(row: Any) -> None:
        raise Interrupted("B5's ledger is unavailable")

    engine, parent, store, journal, gateway, _ = fanout_support.world(
        *fanout_support.completes(2), ledger=refusing_ledger
    )
    with pytest.raises(Interrupted):
        fanout_support.run(engine, parent)

    empty_of(store, "sim_child")
    assert len(gateway.simulation_reads) == 1, "the first child's read is all that should happen"
    assert journal.state("k1", 1) == "SENT", "a failed fan-out does not resolve the submission"
    store.close()


# =============================================================================
# §23.1 unit 5 — the packet and its record sets
# =============================================================================


def test_packet_and_its_record_sets_are_one_transaction() -> None:
    """A packet is never citable without the evidence rows it claims to rest on.

    Trips on `ev_record_set`, so the packet row is written and its evidence is not. The
    surviving state a non-atomic store would leave is not a crash but a *readable* packet whose
    availability map is empty — and B6's council reads that as nineteen sets nobody fetched
    rather than as a write that failed.
    """
    store = TripStore()
    sent(store)
    store.resolve_child(child=child_result(0), ledger_row_key="SIM-1")
    store.arm = "ev_record_set"

    with pytest.raises(Interrupted):
        store.store_packet(packet=packet_for("C0"), created_at="2026-08-29T10:02:00Z")

    assert store.fired()
    store.arm = None
    empty_of(store, "ev_packet", "ev_record_set", "ev_packet_missing")
    assert store.packet_for("C0") is None
    # Rebuilt cleanly afterwards, which is what makes the packet id derived rather than drawn:
    # the retry produces the same id and the same rows.
    assert store.store_packet(
        packet=packet_for("C0"), created_at="2026-08-29T10:02:01Z"
    ) is True
    assert store.availability_for("pk-C0-1")["coverage"] == "AVAILABLE"
    assert store.missing_for("pk-C0-1") == ("turnover",)
    store.close()


def test_the_missing_evidence_rows_commit_with_the_packet_too() -> None:
    """The third table of unit 5, and the one whose absence is a *falsified* assertion.

    `ev_packet_missing` is written last. A packet that committed without it does not read as
    incomplete — it reads as a packet asserting that nothing is missing (§9.7), which is the
    one thing an evidence packet must never say by accident.
    """
    store = TripStore()
    sent(store)
    store.resolve_child(child=child_result(0), ledger_row_key="SIM-1")
    store.arm = "ev_packet_missing"

    with pytest.raises(Interrupted):
        store.store_packet(packet=packet_for("C0"), created_at="2026-08-29T10:02:00Z")

    assert store.fired()
    store.arm = None
    empty_of(store, "ev_packet", "ev_record_set", "ev_packet_missing")
    store.close()
