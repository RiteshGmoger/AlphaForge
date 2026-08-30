"""The §32 cases and §34 refusals that had no home, plus the two map guards (§36 item 1).

Every other B7 test file is organised around a *module*. This one is organised around the
**bar**: §36.1 asks for "every test in B7.md §14 (1–60) … plus tests 61–168 here, plus
I-01…I-22, P-1…P-6, N-01…N-52, SEC-01…SEC-24, A-1…A-10", and a claim like that is only
checkable if some file can be pointed at and read. So this file holds two kinds of test.

**The rows that were enforced in code and asserted nowhere.** §34 is explicit about the shape:
"the assertion is `pytest.raises` or an equality against a refusal/`UNKNOWN` value — never a log
line, because a log line can be silently removed and the test still passes." A guard with no
`pytest.raises` behind it is a guard that can be deleted in a refactor and never missed, and
several of the ones below were exactly that until this file existed.

**The map guards.** `docs/backend/B7_SPEC_CASE_MAP.md` and
`docs/backend/B7_EXPANDED_COVERAGE_MAP.md` are parsed here, so a citation that names a test
function which does not exist fails the suite rather than reassuring a reviewer. This follows
B6's accepted pattern (`tests/test_b6_*`), and for the same reason: the map is the only artefact
that answers "is B7 done", and an unparsed map answers it wrongly the moment a test is renamed.

Nothing here re-tests what another file already covers. Where an existing test carries a case,
the map cites *that* test and this file stays out of it.
"""

from __future__ import annotations

import ast
import inspect
import pathlib
import re
import sqlite3
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest

from core.evidence import packet_builder
from core.simulation import classify as classify_module
from core.simulation import jobs as J
from core.simulation import multisim_client, parent_poller, sdk_gate, status_map
from core.simulation.brainlabs_screen import screen_id_for
from core.simulation.contracts import (
    Classification, PlatformResponse, ReconciliationOutcome, Wrapped,
)
from core.simulation.errors import (
    AuditRequired, EvidenceRequired, RetryAfterViolation, TransactionBoundaryViolation,
)
from core.simulation.parent_poller import enforce_interval
from core.simulation.sim_store import MIGRATIONS, SCHEMA_VERSION, SimStore
from core.simulation.submission_journal import SubmissionJournal
from core.simulation.unknown_state import Quarantine
from core.worldquant.capability_profile import POLL_INTERVAL_MIN_SECONDS

from .b7_support import (
    Checkpoint, Clock, Events, Gateway, PROGRESS_URL, ReadGateway, Sleeps, T0, Token, at,
    batch_of, config, intent_for, opened, progress, reservation_for, result, sent,
)
from .test_packet_builder import BUNDLE, CONFIG, child as packet_child, rich
from .test_parent_poller import poller
from .test_simulation_jobs import (
    PREREG, Handle, build, read_rig, settings_for, simulation,
)

REPO = pathlib.Path(__file__).resolve().parents[1]
DOCS = REPO / "docs" / "backend"
CASE_MAP = DOCS / "B7_SPEC_CASE_MAP.md"
COVERAGE_MAP = DOCS / "B7_EXPANDED_COVERAGE_MAP.md"


# =============================================================================
# §7.1 / N-13: the journal is append-only against DELETE as well as UPDATE
# =============================================================================


def test_a_journal_row_cannot_be_deleted() -> None:
    """N-13, the half the `UPDATE` trigger did not cover.

    An append-only table defended only against `UPDATE` is not append-only: `DELETE` then
    `INSERT` rewrites history and leaves a journal whose transition rows are internally
    consistent and wrong. That is the one failure §7.1 exists to make impossible, because every
    other B7 guarantee — reconciliation, the `attempt_ordinal` lock, "no untraceable
    submission" — is an argument about what the journal says happened.

    Asserted at the database rather than at the method boundary on purpose. No B7 method issues
    this statement, so a method-level guard would be a guard on a caller that does not exist;
    the trigger stops the `sqlite3` connection a repair script would use.
    """
    store, journal, batch, intent = opened("rank(close)")
    with store.connect() as connection:
        with pytest.raises(sqlite3.IntegrityError, match="JOURNAL_APPEND_ONLY"):
            connection.execute(
                "DELETE FROM sim_submission_journal WHERE idempotency_key='k1'"
            )
        with pytest.raises(sqlite3.IntegrityError, match="JOURNAL_APPEND_ONLY"):
            connection.execute("DELETE FROM sim_submission_journal")
    assert journal.state("k1", 1) == "INTENT", "the refusal left the row exactly as it was"
    assert store.counts()["sim_submission_journal"] == 1


def test_no_b7_module_deletes_from_the_journal() -> None:
    """The other side of the same rule: the trigger is a backstop, not the policy.

    A module that issued the `DELETE` would fail its own tests loudly, but it would also mean
    somebody had decided a journal row could be removed — so the grep is over the whole package
    and it is part of the refusal, not documentation of it.
    """
    offenders = [
        path.relative_to(REPO).as_posix()
        for path in sorted((REPO / "core").rglob("*.py"))
        if "DELETE FROM sim_submission_journal" in path.read_text(encoding="utf-8")
    ]
    assert offenders == []


# =============================================================================
# §23.2 / N-09: no POST from inside an open transaction
# =============================================================================


def test_a_post_from_inside_an_open_transaction_is_refused() -> None:
    """N-09 as a refusal instead of a convention.

    §23.2's whole recoverability argument is txn 1 → **commit** → POST → txn 2. A POST issued
    with a write transaction still open holds SQLite's write lock across a network call, and if
    the process dies mid-flight the rollback erases the `INTENT` row — the only record that a
    submission might have landed. That is an untraceable submission, which is the thing the
    journal exists to prevent, so §34 wants a `pytest.raises` here and not a docstring.

    The transaction is opened through the store's own private `_writing()` frame because that is
    the only way to *be* in the state under test: the boundary is private precisely so no caller
    can reach it, and a test that could construct the violation through a public method would be
    reporting a different bug.
    """
    store, journal, batch, intent = opened("rank(close)")
    gateway = Gateway()
    with store._writing():
        assert store.in_transaction is True
        with pytest.raises(TransactionBoundaryViolation) as raised:
            multisim_client.submit(
                batch=batch,
                reservation=reservation_for(batch),
                journal=journal,
                quartermaster=gateway,
                intent=intent,
                observed_at=at(5),
            )
    assert raised.value.reason_code == "HTTP_INSIDE_TRANSACTION"
    assert gateway.calls == [], "the refusal came before the call, not after it"
    assert journal.state("k1", 1) == "INTENT"


def test_the_same_submission_is_accepted_once_the_transaction_has_closed() -> None:
    """The positive half, so the guard cannot be satisfied by refusing everything.

    Same store, same batch, same reservation, same gateway — the only thing that changed is that
    the write frame closed. `in_transaction` counts frames rather than flagging them, because
    SQLite has no nested transactions and an inner exit must not clear an outer boundary.
    """
    store, journal, batch, intent = opened("rank(close)")
    gateway = Gateway()
    with store._writing():
        pass
    assert store.in_transaction is False
    multisim_client.submit(
        batch=batch,
        reservation=reservation_for(batch),
        journal=journal,
        quartermaster=gateway,
        intent=intent,
        observed_at=at(5),
    )
    assert len(gateway.calls) == 1
    assert journal.state("k1", 1) == "SENT"


def test_a_failed_write_still_closes_the_boundary() -> None:
    """A raise inside the frame must not leave `in_transaction` stuck true.

    If it did, the guard above would turn into a permanent refusal of every later submission in
    the process — a correctness check that becomes an outage after the first failed write is
    worse than no check, so the decrement is in a `finally` and this is the assertion for it.
    """
    store = SimStore()
    with pytest.raises(RuntimeError):
        with store._writing():
            raise RuntimeError("the write failed halfway through")
    assert store.in_transaction is False


# =============================================================================
# §21 / N-19: polling faster than the platform asked for
# =============================================================================


def test_polling_faster_than_the_platform_asked_for_is_refused() -> None:
    """N-19. `next_interval` *computes* a legal interval; `enforce_interval` *refuses* an illegal
    one, and the two are separate functions because they answer different questions.

    §21 rule 3 makes polling faster than `Retry-After` the "overburden" prohibition — the one
    B7 rule whose violation the platform can see from the outside and act on. A computation that
    silently floors a bad number is indistinguishable from one that never received a bad number,
    so in a correct run this never fires. That is the point: the day somebody adds a "poll faster
    when progress is high" branch, this is what stops it.
    """
    with pytest.raises(RetryAfterViolation) as raised:
        enforce_interval(seconds=5, last_observed=60)
    assert raised.value.details["requested_seconds"] == "5"
    assert raised.value.details["required_seconds"] == "60"
    assert raised.value.details["last_retry_after"] == "60"

    with pytest.raises(RetryAfterViolation):
        enforce_interval(seconds=0, last_observed=None)


def test_a_legal_interval_passes_the_same_guard_unchanged() -> None:
    """The interval is returned as asked, never rounded. A guard that adjusted its input would
    hide the very mistake it exists to surface, and a caller reading the return value would
    believe it had asked for what it got."""
    assert enforce_interval(seconds=60, last_observed=60) == 60
    assert enforce_interval(seconds=900, last_observed=60) == 900, "slower is always legal"
    assert enforce_interval(seconds=POLL_INTERVAL_MIN_SECONDS, last_observed=None) == (
        POLL_INTERVAL_MIN_SECONDS
    )


def test_the_poll_loop_sleeps_through_the_guard() -> None:
    """Wired, not merely present. §34's objection to a log line applies to an unreachable
    refusal too: a guard nothing calls is a guard that passes its own unit test forever."""
    source = pathlib.Path(parent_poller.__file__).read_text(encoding="utf-8")
    tree = ast.parse(source)
    loop = next(
        node for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef) and node.name == "poll"
    )
    called = {
        node.func.id for node in ast.walk(loop)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
    }
    assert "enforce_interval" in called

    engine, store, _, parent_id, _, sleeps, _ = poller(
        progress("SIMULATING", retry_after=45),
        progress("COMPLETE", retry_after=45, children=["c1"]),
    )
    engine.poll(parent_id=parent_id, token=Token(), checkpoint=Checkpoint())
    assert sleeps.seen == [45], "the sleep is the platform's number, through the guard"


# =============================================================================
# §32 case 113: a WARNING's text reaches the packet; the event keeps a fingerprint
# =============================================================================

#: Already fenced and scrubbed by B1's wrapper, which is the only form B7 ever holds (I5, S-5).
WARNING_TEXT = Wrapped("[PLATFORM]low turnover on 3 of 3000 instruments[/PLATFORM]")


def warning_child() -> Any:
    """`test_packet_builder`'s child, plus the complaint. Through `replace` so `ChildResult`'s
    own validation re-runs on the result rather than being bypassed by a hand-built instance."""
    return replace(packet_child(status="WARNING"), message_wrapped=WARNING_TEXT)


def test_a_warnings_full_text_reaches_the_packet() -> None:
    """§32 case 113, first half. A `WARNING` is a terminal success *with a complaint*, and the
    complaint is the only place the platform says what it disliked.

    It goes in `facts`, which is hashed material (`packet_schema`), so a council reading the
    packet later reads the same sentence the platform wrote and can tell that it did. Dropping it
    would leave `WARNING` and `COMPLETE` indistinguishable inside the evidence — which is §32
    case 112's failure arriving one layer down.

    Admitting it is safe for exactly one reason: the string is a `Wrapped`, already scrubbed and
    fenced on the credentialed side of the boundary. B7 is not performing a scrub here and is not
    claiming to; it is carrying one that already happened.
    """
    refs, tables = rich()
    built = packet_builder.assemble(
        child=warning_child(),
        record_sets=refs,
        prereg_id="prereg-0001",
        rule_bundle_hash=BUNDLE,
        config_hash=CONFIG,
        tables=tables,
        created_at=at(20),
    )
    assert built.packet.facts["platform_message"] == str(WARNING_TEXT)


def test_a_child_the_platform_said_nothing_about_carries_no_message_key_at_all() -> None:
    """Absent, not empty — and the two hash differently, which is the whole reason it matters.

    `""` would be B7 asserting that the platform sent an empty complaint. It did not send one.
    A packet whose facts cannot distinguish "said nothing" from "said nothing of substance" is a
    packet that has invented a platform statement, and the hash makes the invention permanent.
    """
    refs, tables = rich()
    fields: dict[str, Any] = {
        "record_sets": refs, "prereg_id": "prereg-0001", "rule_bundle_hash": BUNDLE,
        "config_hash": CONFIG, "tables": tables, "created_at": at(20),
    }
    silent = packet_builder.assemble(child=packet_child(status="COMPLETE"), **fields).packet
    spoken = packet_builder.assemble(
        child=warning_child(), **fields
    ).packet
    assert "platform_message" not in silent.facts
    assert silent.packet_hash != spoken.packet_hash


def fanout_rig(
    *,
    children: tuple[str, ...],
    simulations: dict[str, PlatformResponse],
    expressions: tuple[str, ...],
    alphas: dict[str, str] | None = None,
) -> tuple[Any, str]:
    """A rig whose parent is `COMPLETE` with these children, each answering as scripted.

    `read_rig` builds its child answers from `(alpha, status)` pairs, which is the right shape for
    most tests and cannot express a body carrying a *message* or a body with no `status` key at
    all. Both are needed below — one is case 113's event half, the other is how an `UNKNOWN`
    child is produced — so this builds the gateway directly and keeps the rest identical.
    """
    from core.simulation.multisim_client import parent_handle

    gateway = ReadGateway(
        progress("COMPLETE", children=list(children)),
        simulations=simulations,
        alphas={
            alpha: PlatformResponse(http_status=200, body_shape={"id": alpha})
            for alpha in (alphas or {}).values()
        },
    )
    rig = build(gateway=gateway, submit=("SENT",), provenance=PREREG.get)
    rig.jobs.submit_batch(
        {"hypothesis_version_id": "hv-1", "family_id": "fam-1",
         "configs": settings_for(*expressions)}
    )
    parent_id = parent_handle(
        idempotency_key=rig.key_for(*expressions), attempt_ordinal=1
    )
    rig.queue.clear()
    return rig, parent_id


def test_the_warning_event_carries_a_fingerprint_and_never_the_text() -> None:
    """§32 case 113, second half — and the reason the first half is not a leak.

    The packet is stored evidence behind B7's own boundary; an *event* goes to a log, a console
    and whatever the operator has wired up, which is a surface §19 rule 1 does not let platform
    prose reach. So the same sentence takes two different routes: whole into the hash, six
    characters of fingerprint into the event, and the fingerprint is enough to tell two different
    complaints apart across a thousand children without reproducing either.
    """
    rig, parent_id = fanout_rig(
        children=("c1",),
        expressions=("close",),
        alphas={"c1": "aAAA111"},
        simulations={
            "c1": PlatformResponse(
                http_status=200,
                platform_status="WARNING",
                body_shape={"status": "WARNING", "alpha": "aAAA111"},
                message_wrapped=WARNING_TEXT,
            )
        },
    )
    out = rig.jobs.fetch_child({"parent_id": parent_id})
    assert out["tally"] == {"WARNING": 1}

    payload = rig.events.payload("CHILD_WARNING")
    assert set(payload) == {"child_id", "alpha_id", "warning_fp6"}
    assert len(payload["warning_fp6"]) == 6
    seen = "\n".join(f"{name}:{value}" for name, event in rig.events.seen
                     for value in event.values())
    assert "low turnover" not in seen, "no event reproduces what the platform said"


# =============================================================================
# §32 cases 165-166 / E-28, E-29: the two sides of the POST
# =============================================================================


def test_a_cancellation_between_the_intent_and_the_post_rejects_and_releases() -> None:
    """§32 case 165 / E-28. The one cancellation window that has to write something.

    `Token(after=1)` is the window, spelled in reads rather than in prose: read 1 is
    `submit_batch`'s check before the reservation and answers "not cancelled", read 2 is
    `_submit_one`'s check between the committed `INTENT` and the POST and answers "cancelled".
    So the `INTENT` row exists, the reservation is held, and nothing has been sent.

    `REJECTED` is the honest edge for the same reason a `400` is: **nothing was created**. That
    makes the reservation ours to hand back rather than the platform's to charge for, and it is
    what separates this from E-29 one line later, where the POST did happen and the answer is
    `UNKNOWN`. Leaving the row at `INTENT` instead would be indistinguishable from a crash and
    would hold the capacity until a human read it.
    """
    rig = build()
    out = rig.jobs.submit_batch(
        {"hypothesis_version_id": "hv-1", "family_id": "fam-1", "configs": settings_for("close")},
        None,
        Token(after=1),
    )
    assert rig.handle.submitted == [], "E-28: no POST"
    assert out["sent"] == 0
    assert out["reason_code"] == J.CANCELLED, "the job reports why it stopped"

    arm = out["batches"][0]
    assert arm["state"] == "REJECTED"
    assert arm["reason_code"] == J.CANCELLED_BEFORE_SEND == "cancelled_before_send"
    assert arm["released"] is True

    key = rig.key_for("close")
    assert rig.journal.state(key, 1) == "REJECTED"
    assert [
        (str(row["from_state"]), str(row["to_state"])) for row in rig.store.transitions(key)
    ] == [("NONE", "INTENT"), ("INTENT", "REJECTED")]
    assert int(rig.row(key)["resources_held"]) == 0
    assert rig.handle.released == [("res-1", "cancelled_before_send")]
    assert rig.store.quarantine(key) is None, "nothing was created, so nothing is in doubt"


def test_a_release_that_fails_leaves_the_cancelled_attempt_recoverable() -> None:
    """E-28's failure arm, and the reason the release comes *before* the journal move.

    `mark_rejected` sets `resources_held=0`. If the journal moved first and the release then
    failed, the row would claim the capacity had been returned when B3 still held it — a lie no
    later read can detect, because the only evidence either way is the row. Releasing first fails
    in the other direction: the row stays `INTENT`, which is a state §24 already knows how to
    finish, and the next run of the job re-arms and re-reads the token.
    """

    class Stubborn(Handle):
        """The scripted handle, with the one method that talks back to B3 broken."""

        def release(self, key: str, *, reason: str) -> None:
            raise RuntimeError("B3 is unreachable")

    rig = build(handle=Stubborn())
    out = rig.jobs.submit_batch(
        {"hypothesis_version_id": "hv-1", "family_id": "fam-1", "configs": settings_for("close")},
        None,
        Token(after=1),
    )
    arm = out["batches"][0]
    assert arm["state"] == "INTENT"
    assert arm["reason_code"] == "RESERVATION_RELEASE_FAILED"
    assert arm.get("released") is not True
    assert rig.handle.submitted == [], "still no POST"

    key = rig.key_for("close")
    assert rig.journal.state(key, 1) == "INTENT", "recoverable, not settled on a guess"
    assert int(rig.row(key)["resources_held"]) == 1


# =============================================================================
# §18 / §19 / §32 case 88: a second attempt is a human decision, on the record
# =============================================================================


def _unknown_first_attempt() -> tuple[SimStore, SubmissionJournal, Any, Any]:
    """One attempt that reached `UNKNOWN` — the state §19's resubmission story is about.

    §19 does not offer a choice after a `5xx` or a timeout: B7 quarantines rather than resubmitting,
    and the resubmission only becomes conceivable once a human has closed that quarantine. Building
    the precondition through `mark_unknown` rather than by writing the row means the quarantine is
    opened the way production opens it, so the audit row the tests below argue about is the real one.
    """
    store, journal, batch, intent = opened("rank(close)")
    journal.mark_unknown(
        idempotency_key="k1",
        attempt_ordinal=1,
        batch_hash=batch.batch_hash,
        reason_code="TIMEOUT",
        occurred_at=at(20),
        held_units=batch.size,
        reservation_id="res-1",
    )
    assert journal.state("k1", 1) == "UNKNOWN"
    return store, journal, batch, intent


def test_a_programmatic_attempt_ordinal_increment_is_refused() -> None:
    """§32 case 88. The refusal that makes §19's "a human decides" more than advice.

    The predecessor here is a `400`: attempt 1 closed at `REJECTED`, nothing was created, nobody
    ever doubted the outcome, and no quarantine was opened because there was nothing to reconcile.
    A retry loop that read "closed, nothing created, so try again" and bumped the ordinal would be
    the most natural code in the world to write, and it is exactly I2's disaster — two parents
    running one batch, both charged against quota, one invisible to the ledger. Nothing in the
    schema stops it: the ordinal is part of the key, so attempt 2 opens its own row and looks
    pristine. That is why the refusal has to be a check, and why §34 wants it asserted with
    `pytest.raises` rather than trusted to a comment above the loop.

    `quarantine=None` in the details is the diagnosis, not decoration: it tells the operator that
    what is missing is not a retry budget but a person's name against a stated reason.
    """
    store, journal, batch, intent = opened("rank(close)")
    journal.mark_rejected(
        idempotency_key="k1",
        attempt_ordinal=1,
        reason_code="VALIDATION_FAILED",
        occurred_at=at(20),
        field_scoped_error_count=1,
        http_status=400,
    )
    assert journal.state("k1", 1) == "REJECTED"
    assert store.quarantine("k1") is None

    with pytest.raises(AuditRequired) as raised:
        journal.record_intent(
            intent=intent_for(batch, ordinal=2),
            batch=batch_of("rank(close)", batch_id="b2"),
            reserved_units=batch.size,
        )
    assert raised.value.reason_code == "ATTEMPT_ORDINAL_UNAUDITED"
    assert raised.value.details["previous_ordinal"] == "1"
    assert raised.value.details["previous_state"] == "REJECTED"
    assert raised.value.details["quarantine"] == "", "no quarantine was ever opened"
    assert store.journal_row("k1", 2) is None, "the refusal wrote nothing"
    assert store.counts()["sim_submission_journal"] == 1


def test_an_attempt_ordinal_increment_past_a_read_resolution_is_refused_too() -> None:
    """The same refusal where the resolution was conclusive but not human — §19's other half.

    `RESOLVED_BY_READ` is the *best* outcome a quarantine has: B7 asked the platform and the
    platform answered. It is also the one outcome that forbids a resubmission outright, because
    the read settled what happened and there is nothing left in doubt. Resubmitting past it would
    duplicate work that is known to exist, so the audit check treats a read resolution exactly
    like no resolution at all rather than accepting it as evidence of authorisation.
    """
    store, journal, batch, intent = _unknown_first_attempt()
    store.resolve_quarantine(
        idempotency_key="k1",
        attempt_ordinal=1,
        state="RESOLVED_BY_READ",
        resolution_reason="the platform returned the parent; it landed",
        resolved_state="RESOLVED",
        evidence_kind="PARENT_READ",
        resolved_at=at(30),
    )
    assert journal.state("k1", 1) == "RESOLVED"

    with pytest.raises(AuditRequired) as raised:
        journal.record_intent(
            intent=intent_for(batch, ordinal=2),
            batch=batch_of("rank(close)", batch_id="b2"),
            reserved_units=batch.size,
        )
    assert raised.value.reason_code == "ATTEMPT_ORDINAL_UNAUDITED"
    assert raised.value.details["quarantine"] == "RESOLVED_BY_READ"


def test_an_audited_attempt_ordinal_increment_is_allowed() -> None:
    """The positive half, so case 88's guard cannot be satisfied by refusing every ordinal.

    Note what the audit row *is*: §5.4's `RESOLVED_BY_HUMAN` quarantine row for attempt 1, which
    already carries the person, the reason and the time. No parallel audit table appears, and that
    is the point — the human who said "I do not believe attempt 1 landed" is the same human who
    authorised attempt 2, and their reason sits next to their name in one row instead of two.

    `resolved_state="REJECTED"` is what makes the resubmission coherent rather than merely
    permitted: the human's claim is that nothing was created, and a second attempt only makes
    sense if that claim is on the record.
    """
    store, journal, batch, intent = _unknown_first_attempt()
    store.resolve_quarantine(
        idempotency_key="k1",
        attempt_ordinal=1,
        state="RESOLVED_BY_HUMAN",
        resolution_reason="checked the platform by hand; attempt 1 never landed",
        resolved_state="REJECTED",
        evidence_kind="HUMAN",
        human_id="ritesh",
        resolved_at=at(30),
    )
    assert journal.state("k1", 1) == "REJECTED"

    journal.record_intent(
        intent=intent_for(batch, ordinal=2),
        batch=batch_of("rank(close)", batch_id="b2"),
        reserved_units=batch.size,
    )
    assert journal.state("k1", 2) == "INTENT"
    audit = store.quarantine("k1")
    assert (audit["human_id"], audit["state"]) == ("ritesh", "RESOLVED_BY_HUMAN")


def test_a_first_attempt_labelled_three_needs_no_audit() -> None:
    """The narrow reading of "increment", asserted so a later tightening cannot smuggle in a
    false refusal.

    A payload that says `attempt_ordinal: 3` for a key nobody has ever submitted is a mislabelled
    *first* attempt, not a resubmission — there is no earlier attempt for a human to have doubted.
    Refusing it would send an operator hunting for a human decision about an event that never
    happened, and it is harmless besides: `determinism.idempotency_key` folds the ordinal into the
    key, so the row it opens belongs to nothing else.
    """
    store = SimStore()
    journal = SubmissionJournal(store)
    batch = batch_of("rank(close)")
    journal.record_intent(
        intent=intent_for(batch, key="fresh", ordinal=3),
        batch=batch,
        reserved_units=batch.size,
    )
    assert journal.state("fresh", 3) == "INTENT"


def test_a_second_attempt_while_the_first_is_still_live_is_refused_as_a_lock() -> None:
    """§23.4 beats §18 to it, and the reason the ordering matters is diagnostic honesty.

    Both predecessors here are *live* rather than closed, and for each of them
    `ATTEMPT_ALREADY_OPEN` is the true statement while `AuditRequired` would be a misleading one:
    it would send an operator to find a human about a decision nobody needs to make, when what
    they need is to wait or to finish the attempt in front of them.

    The `UNKNOWN` row is the one worth spelling out, because it is the state §19's resubmission
    story is *about* and it is deliberately not an exception to the lock. An unquarantined
    resubmission past an unknown outcome is the double-submit §23.4 exists to make impossible, so
    the ordinal cannot advance until the quarantine closes — which is precisely when
    :func:`test_an_audited_attempt_ordinal_increment_is_allowed` becomes reachable.
    """
    store, journal, batch, intent = opened("rank(close)")
    with pytest.raises(Exception) as raised:
        journal.record_intent(
            intent=intent_for(batch, ordinal=2),
            batch=batch_of("rank(close)", batch_id="b2"),
            reserved_units=batch.size,
        )
    assert not isinstance(raised.value, AuditRequired)
    assert getattr(raised.value, "reason_code", None) == "ATTEMPT_ALREADY_OPEN"

    unknown_store, unknown_journal, unknown_batch, _ = _unknown_first_attempt()
    with pytest.raises(Exception) as second:
        unknown_journal.record_intent(
            intent=intent_for(unknown_batch, ordinal=2),
            batch=batch_of("rank(close)", batch_id="b2"),
            reserved_units=unknown_batch.size,
        )
    assert getattr(second.value, "reason_code", None) == "ATTEMPT_ALREADY_OPEN"
    assert unknown_store.quarantine("k1")["state"] == "OPEN", "still a human's to close"


# =============================================================================
# §21 / §32 cases 102, 104, 105: three ways to disbelieve the platform
# =============================================================================


def test_a_long_retry_after_is_honoured_and_never_clamped() -> None:
    """§32 case 102 / E-15. The asymmetry in §21 is deliberate and only half of it is obvious.

    §21 floors the interval, so it is easy to read the rule as "keep the interval sane" and add a
    ceiling by symmetry. A ceiling would be the one change that turns a cooperative client into an
    abusive one: an hour-long `Retry-After` is how a platform under load sheds it, and a client
    that clamped it to five minutes would poll twelve times inside the window the platform asked to
    be left alone — during the exact incident where that costs most. The floor protects the
    platform from us; there is nothing a ceiling would protect.

    Asserted through the loop as well as the arithmetic, because a clamp added later would most
    naturally be added at the sleep rather than in `next_interval`.
    """
    assert parent_poller.next_interval(observed=3600, last_observed=None) == 3600
    assert parent_poller.next_interval(observed=86_400, last_observed=60) == 86_400

    engine, store, _, parent_id, _, sleeps, _ = poller(
        progress("SIMULATING", retry_after=3600),
        progress("COMPLETE", retry_after=3600, children=["c1", "c2"]),
        max_total_seconds=100_000,
    )
    engine.poll(parent_id=parent_id, token=Token(), checkpoint=Checkpoint())
    assert sleeps.seen == [3600], "the sleep was not shortened either"
    assert store.last_retry_after(parent_id) == 3600


def test_a_parent_at_full_progress_but_still_simulating_keeps_being_polled() -> None:
    """§32 case 104 / E-10. `progress: 1.0` is not a terminal status and is not treated as one.

    The temptation is a one-line shortcut — the parent says it is finished, so stop polling and
    read the children. It is wrong twice over. `progress` is a float the platform computes for a
    progress bar; `status` is the field §8 gives edges to, and only `status` decides. Reading
    children off a `SIMULATING` parent gets `None` or a half-populated list (U-13), which would be
    recorded as a child-count mismatch and quarantine a parent that was merely still running.

    The `resolution` is the assertion that matters: `PENDING` from a `1.0` response is what makes
    the shortcut absent rather than merely unused.
    """
    engine, store, journal, parent_id, gateway, _, _ = poller(
        progress("SIMULATING", retry_after=30, progress_value=1.0),
        progress("COMPLETE", retry_after=30, progress_value=1.0, children=["c1", "c2"]),
    )
    first = engine.poll_once(parent_id=parent_id)
    assert first.resolution == "PENDING", "E-10: only `status` is terminal, never `progress`"
    assert first.state is not None and first.state.status == "SIMULATING"
    assert journal.state("k1", 1) == "SENT", "no edge was taken on a progress number"
    assert store.parent(parent_id)["child_count"] is None, "no children were read"

    second = engine.poll_once(parent_id=parent_id)
    assert second.resolution == "TERMINAL", "the status is what ended it"
    assert len(gateway.progress_reads) == 2


def test_a_status_that_goes_backwards_is_recorded_rather_than_refused() -> None:
    """§32 case 105 / E-11. `SIMULATING → WAITING` is a platform fact, not a protocol error.

    A queueing platform may requeue: a simulation that started can be pushed back to `WAITING` by
    a scheduler, and B7 has no standing to call that impossible. The alternative — a monotonicity
    check over §8's statuses — would quarantine healthy parents during exactly the load conditions
    that cause requeueing, and there is no read that could tell the operator anything except "the
    platform said something our state machine disliked".

    So both observations are kept, in order, and neither is a refusal. What B7 *does* refuse is a
    status it has never heard of (F-13) and a terminal status that moves
    (`trg_sim_child_terminal_immutable`); a regression between two non-terminal statuses is
    neither.
    """
    engine, store, journal, parent_id, _, _, events = poller(
        progress("SIMULATING", retry_after=30),
        progress("WAITING", retry_after=30),
        progress("SIMULATING", retry_after=30),
    )
    for _ in range(3):
        engine.poll_once(parent_id=parent_id)

    assert [str(row["status"]) for row in store.polls(parent_id)] == [
        "SIMULATING", "WAITING", "SIMULATING",
    ]
    assert store.parent(parent_id)["status"] == "SIMULATING", "the latest read wins"
    assert journal.state("k1", 1) == "SENT"
    assert store.quarantine("k1") is None, "a requeue is not an unknown outcome"
    assert "PARENT_STATUS_REGRESSED" not in events.names(), (
        "§34: there is no refusal here, so there is no event pretending there was one"
    )


# =============================================================================
# §32 case 90: the classifier is a function of its argument and nothing else
# =============================================================================


def test_the_classifier_is_pure() -> None:
    """§32 case 90. Purity is the property the whole error story rests on.

    Every retry decision, every shrink and every quarantine in B7 is downstream of `classify`, so
    if the same response could classify two ways the incident report would be unreproducible: an
    operator replaying a `503` from the journal would get an answer the run did not get, and no
    amount of stored evidence would settle which was right. That is also why I1 lives here — a
    classifier that consulted anything outside its argument is a classifier a model could be added
    to.

    Three separate claims, because "pure" fails in three different ways.

    * **Determinism.** The same response, many times, and across a fresh module state.
    * **No I/O and no clock.** Asserted structurally, over the module's own imports, rather than by
      monkeypatching `socket` — an AST walk catches the import a mock would only catch if the call
      happened to be reached on the path the test drove.
    * **No hidden state.** The module holds no mutable module-level binding for a call to mutate,
      so classification 1000 cannot differ from classification 1.
    """
    responses = (
        PlatformResponse(http_status=201, transport="OK", body_shape={"status": "COMPLETE"}),
        PlatformResponse(http_status=400, transport="OK", body_shape={"detail": "bad expression"}),
        PlatformResponse(http_status=503, transport="OK"),
        PlatformResponse(transport="TIMEOUT"),
        PlatformResponse(http_status=429, transport="OK"),
        PlatformResponse(
            http_status=400, transport="OK",
            body_shape={"detail": "SIMULATION_LIMIT_EXCEEDED: too many concurrent"},
        ),
    )
    for response in responses:
        answers = {classify_module.classify(response) for _ in range(50)}
        assert len(answers) == 1, f"{response!r} classified {len(answers)} ways"

    forbidden = {
        "socket", "http", "requests", "urllib", "urllib3", "httpx", "sqlite3",
        "time", "datetime", "random", "os", "subprocess", "threading",
    }
    tree = ast.parse(pathlib.Path(classify_module.__file__).read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            imported.add(node.module.split(".")[0])
    assert imported & forbidden == set(), "the classifier reached outside its argument"

    mutable = [
        name for name, value in vars(classify_module).items()
        if not name.startswith("__")
        and isinstance(value, (list, dict, set, bytearray))
    ]
    assert mutable == [], f"module-level mutable state a call could accumulate in: {mutable}"


def test_the_classifier_default_is_unknown_and_never_retryable() -> None:
    """§32 case 89, the row case 90 is meaningless without.

    A pure function that returned `RETRYABLE` for anything it did not recognise would be perfectly
    deterministic and catastrophic: an unrecognised response is one B7 cannot reason about, and
    retrying it is a second submission of work that may already exist. `UNKNOWN` costs a human a
    quarantine to close; `RETRYABLE` costs a duplicate alpha that cannot be deleted, which is the
    asymmetry §20.1 states and this default encodes.
    """
    fabricated = PlatformResponse(http_status=418, transport="OK", body_shape={"tea": True})
    assert classify_module.classify(fabricated) is Classification.UNKNOWN
    assert classify_module.classify(PlatformResponse(http_status=599)) is Classification.UNKNOWN


# =============================================================================
# §23.3 / I-14, I-15: two workers, one database, and a UNIQUE constraint
# =============================================================================


def test_two_workers_racing_one_batch_produce_exactly_one_post() -> None:
    """I-14. The race §23.3 says must be impossible, staged the way §23.3 says to stage it.

    There are no threads here and that is the design, not a shortcut. §23.3 puts no threads in B7
    and requires every cross-worker interaction to be mediated by a `UNIQUE` constraint — which
    means the interesting event is not an interleaving but a *constraint firing*, and a constraint
    fires identically whether the two callers are two threads, two processes or two sequential
    calls. A threaded version of this test would assert the same thing with a sleep in it and a
    flake budget.

    Two `SimulationJobs` over one `SimStore` is what "two workers" means once the threads are gone:
    separate journals, separate event sinks, separate queues, one database. Worker B loses on
    §23.4's `sim_journal_open` lock and — this is the half that matters — loses it *before* the
    POST, so the platform is never told about the batch twice.
    """
    first = build()
    second = build(store=first.store)
    payload = {
        "hypothesis_version_id": "hv-1", "family_id": "fam-1", "configs": settings_for("close"),
    }

    won = first.jobs.submit_batch(dict(payload), None, Token())
    assert won["sent"] == 1
    assert len(first.handle.submitted) == 1

    lost = second.jobs.submit_batch(dict(payload), None, Token())
    assert second.handle.submitted == [], "I-14: the second worker never reached the platform"
    assert lost["sent"] == 0

    key = first.key_for("close")
    assert first.store.counts()["sim_parent"] == 1, "one batch, one parent, two workers"
    assert first.journal.state(key, 1) == "SENT"
    assert [
        (str(row["from_state"]), str(row["to_state"])) for row in first.store.transitions(key)
    ] == [("NONE", "INTENT"), ("INTENT", "SENT")]


def test_two_workers_racing_one_child_fetch_write_one_child_row() -> None:
    """I-15. The same argument one layer down, where the constraint is `UNIQUE(parent, index)`.

    A fan-out is the place a duplicate is most tempting to tolerate: the second write looks
    harmless because the values are the same. It is not harmless — §30's ledger counts child rows,
    so a second row is a second *trial* against a family's budget for work that ran once, and I3's
    "every attempt counted" turns into "some attempts counted twice". The constraint makes the
    replay a no-op instead of an accumulation, which is also what makes the fan-out safe to resume
    (case 122/123) rather than merely safe to run.
    """
    rig, parent_id = read_rig()
    rig.jobs.poll_parent({"parent_id": parent_id})
    # The second worker shares the database and the platform, and nothing else: its own journal,
    # its own event sink, its own queue. That is what makes the constraint the only thing between
    # them.
    other = build(store=rig.store, gateway=rig.gateway, provenance=PREREG.get)

    rig.jobs.fetch_child({"parent_id": parent_id, "child_index": 0})
    before = rig.store.counts()

    assert before["sim_child"] == 2, "the first worker fanned the parent out in full"

    other.jobs.fetch_child({"parent_id": parent_id, "child_index": 0})
    after = rig.store.counts()
    for table in ("sim_child", "ev_packet", "ev_record_set", "ev_packet_missing"):
        assert after[table] == before[table], (
            f"I-15: the losing worker added a row to {table}"
        )
    assert list(other.ledger) == [], (
        "and the losing worker made no claim against the family's budget either -- I3 counts "
        "trials, and a replay is not a trial"
    )


# =============================================================================
# §14 tests 58–60 / I-21: the regression rows
# =============================================================================


def test_the_migration_is_additive_and_runs_twice_over_a_populated_database(
    tmp_path: pathlib.Path,
) -> None:
    """§14 test 58 / I-21. The one B7 change that touches a database somebody else already owns.

    Three separate claims, because "additive" is the sort of word a migration can satisfy in
    letter and break in fact.

    * **Nothing is dropped or rewritten.** Asserted over the `MIGRATIONS` text rather than by
      observing the outcome: an `ALTER TABLE ... DROP COLUMN` that happened to touch no table this
      test populated would pass an outcome check and destroy a production column.
    * **Foreign rows survive.** A table B7 has never heard of, with its data, still readable after.
    * **Running it again changes nothing.** Every statement is `IF NOT EXISTS`, so the second open
      of the same file is a no-op — which is what makes a half-finished migration recoverable by
      re-running rather than by hand.

    Asserted against a real file, not `:memory:`. An in-memory database is created empty every
    time, so the pre-existing-schema half of this test would be vacuous there.
    """
    database = tmp_path / "existing.db"
    with sqlite3.connect(database) as setup:
        setup.execute("CREATE TABLE legacy_notes(id INTEGER PRIMARY KEY, note TEXT)")
        setup.execute("INSERT INTO legacy_notes(id, note) VALUES(1, 'written before B7')")
        setup.commit()

    for statement in MIGRATIONS:
        upper = statement.upper()
        assert "DROP TABLE" not in upper and "DROP COLUMN" not in upper
        assert "ALTER TABLE" not in upper, "an additive migration adds tables, it does not edit"
        assert "DELETE FROM" not in upper

    store = SimStore(str(database))
    assert store.missing_schema() == ((), (), ()), "the schema installed in full"
    assert store.stored_schema_version() == SCHEMA_VERSION

    store, journal, batch, intent = None, None, None, None  # noqa: F841 - drop the handle
    reopened = SimStore(str(database))
    assert reopened.missing_schema() == ((), (), ())
    assert reopened.stored_schema_version() == SCHEMA_VERSION
    with reopened.reading() as connection:
        assert connection.execute("SELECT note FROM legacy_notes WHERE id=1").fetchone()[0] == (
            "written before B7"
        )
        assert connection.execute(
            "SELECT count(*) FROM sim_schema_version"
        ).fetchone()[0] == 1, "the second open recorded no second version row"


def test_a_database_written_by_a_newer_version_is_refused_rather_than_migrated(
    tmp_path: pathlib.Path,
) -> None:
    """I-21's other direction, which is the one that loses data if it is left out.

    A rollback puts an old binary in front of a new file. Downgrade migrations do not exist here
    and could not be written honestly — the old code has no idea what the new schema promised — so
    the only safe answer is to refuse to open it. Opening it would run this version's `INSERT`s
    against next version's constraints and write rows that neither version can read.
    """
    database = tmp_path / "from_the_future.db"
    SimStore(str(database))
    with sqlite3.connect(database) as tamper:
        tamper.execute(
            "UPDATE sim_schema_version SET version=?", (SCHEMA_VERSION + 5,)
        )
        tamper.commit()

    with pytest.raises(Exception) as raised:
        SimStore(str(database))
    assert getattr(raised.value, "reason_code", None) == "SCHEMA_VERSION_AHEAD"


def test_the_simulator_testers_public_signatures_still_work() -> None:
    """§14 test 59. B7 did not touch B1's simulator, and this is how that stays true.

    `simulator_tester` is what the GUI and the older mining paths call, so a B7 refactor that
    "tidied" one of these signatures would break callers that have nothing to do with B7 and no
    test of their own near this change. Checked by name and by parameter, through
    `inspect.signature`, because a keyword rename is the failure mode a smoke test misses: calling
    `submit_simulation(settings)` positionally passes whatever the parameter is now called.
    """
    from core import simulator_tester

    expected = {
        "submit_multisim": ("self", "templates", "region", "settings"),
        "submit_simulation": ("self", "template", "region", "settings"),
        "monitor_simulation": ("self", "progress_url", "template", "region", "settings"),
        "simulate_template_concurrent": ("self", "template", "region", "settings"),
        "simulate_batch": ("self", "templates", "region", "settings"),
        "wait_for_results": ("self", "futures", "timeout"),
    }
    for name, leading in expected.items():
        method = getattr(simulator_tester.SimulatorTester, name, None)
        assert callable(method), f"§14 test 59: `SimulatorTester.{name}` disappeared"
        parameters = tuple(inspect.signature(method).parameters)
        assert parameters[: len(leading)] == leading, (
            f"`{name}` renamed or reordered a parameter existing callers pass"
        )
    for name in ("SimulationSettings", "SimulationResult", "StatusReading"):
        assert hasattr(simulator_tester, name), f"§14 test 59: `{name}` disappeared"


def test_the_suite_is_at_least_the_size_the_spec_asked_for() -> None:
    """§14 test 60: "full suite ≥585 plus the new tests", as a floor that cannot rot.

    A count is a weak assertion and it is here for exactly one reason: it is the only thing that
    notices a *deletion*. Every other test in B7 asserts that some behaviour is present; none of
    them fires when a file is removed from the suite, and a coverage map is no help because the map
    is edited in the same change. A floor is crude and it fails loudly on the one edit nobody
    reviews.

    Counted by parsing `def test_...` out of the source rather than by asking pytest, because
    asking pytest from inside a pytest run means either recursion or a subprocess, and a subprocess
    that fails for an environment reason would read as a suite that shrank.
    """
    functions = 0
    for path in sorted((REPO / "tests").rglob("test_*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        functions += sum(
            1 for node in ast.walk(tree)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name.startswith("test_")
        )
    assert functions >= 585, f"§14 test 60: the suite defines {functions} tests, floor is 585"


# =============================================================================
# §19 / N-15, N-16: an unknown outcome is closed by evidence or not at all
# =============================================================================


def test_a_quarantine_cannot_be_resolved_without_evidence() -> None:
    """N-16, at the two boundaries that can each be reached without the other.

    `ReconciliationOutcome` is the DTO a reconciler builds before it writes anything, and
    `Quarantine.record` is the write. Checking only the write would let a caller assemble a
    conclusive-looking outcome, log it, show it in the UI and never store it — and the operator
    would read "resolved" off a screen fed by an object the database never accepted. Checking only
    the DTO would let a repair script bypass it entirely.

    `evidence_kind="NONE"` is the shape that matters rather than an empty string, because "NONE" is
    what a caller writes when they have concluded something without reading anything: a timeout that
    "must have failed", a `5xx` that "obviously did not land". §19's answer is that a conclusion is
    a read or it is a human, and this is where that becomes unrepresentable rather than discouraged.
    """
    with pytest.raises(EvidenceRequired) as raised:
        ReconciliationOutcome(
            idempotency_key="k1",
            attempt_id="ra-1",
            conclusive=True,
            resolution="RESOLVED_BY_READ",
            evidence_kind="NONE",
            resolved_state="RESOLVED",
            reason_code="assumed",
            observed_at=at(30),
        )
    assert "evidence" in str(raised.value).lower()

    inconclusive = ReconciliationOutcome(
        idempotency_key="k1",
        attempt_id="ra-2",
        resolution="OPEN",
        evidence_kind="NONE",
        reason_code="the read failed; nothing was learned",
        observed_at=at(30),
    )
    assert inconclusive.resolution == "OPEN", (
        "an inconclusive attempt is exactly the case with no evidence, and it stays open"
    )

    # The write side, reached without the DTO's help: an evidence kind the store has never heard
    # of, and a conclusion with no time on it. Both are `EvidenceRequired` because both are a
    # resolution nobody can re-derive later.
    store, journal, batch, intent = _unknown_first_attempt()
    quarantine = Quarantine(journal)
    with pytest.raises(EvidenceRequired) as unknown_kind:
        quarantine.record(
            ReconciliationOutcome(
                idempotency_key="k1",
                attempt_id="ra-3",
                evidence_kind="VIBES",  # type: ignore[arg-type]
                observed_at=at(40),
            )
        )
    assert unknown_kind.value.reason_code == "EVIDENCE_KIND_UNKNOWN"

    with pytest.raises(EvidenceRequired) as no_time:
        quarantine.record(
            ReconciliationOutcome(
                idempotency_key="k1",
                attempt_id="ra-4",
                evidence_kind="PROGRESS_READ",
                observed_at=None,
            )
        )
    assert no_time.value.reason_code == "RECONCILIATION_TIME_REQUIRED"
    assert store.quarantine("k1")["state"] == "OPEN", "neither refusal moved the row"
    assert store.counts()["sim_reconciliation_attempt"] == 0


def test_nothing_expires_a_quarantine_on_a_clock() -> None:
    """N-15. The absence asserted as an absence, because that is the only way it survives.

    An auto-expiry would be the most reasonable-looking feature request in B7: quarantines
    accumulate, they block ordinals, and "resolve anything older than seven days" clears the board.
    It also releases held quota on the strength of a clock, which is a conclusion about the platform
    that no read supports — and it does it silently, at scale, to exactly the rows nobody looked at.

    Grepped rather than driven, because there is no call to make: the assertion is that no scheduler,
    no `expires_at` column and no TTL exists to be called. The column list is checked too, since a
    column would be the first half of the feature and would pass a grep for the second half.
    """
    store = SimStore()
    with store.reading() as connection:
        columns = {
            str(row["name"])
            for row in connection.execute("PRAGMA table_info(sim_unknown_state)")
        }
    assert not {"expires_at", "ttl_seconds", "auto_resolve_at", "stale_after"} & columns

    forbidden = re.compile(
        r"auto[_ ]?(expire|resolve)|expire[sd]?_at|expires_after|"
        r"quarantine.{0,20}expir|unknown.{0,20}\bttl\b",
        re.IGNORECASE,
    )
    offenders = [
        path.relative_to(REPO).as_posix()
        for path in sorted((REPO / "core" / "simulation").rglob("*.py"))
        if forbidden.search(path.read_text(encoding="utf-8"))
    ]
    assert offenders == [], f"something in B7 can age a quarantine out: {offenders}"


def test_the_reconciler_cannot_resolve_an_unknown_by_resubmitting_it() -> None:
    """N-17. The reconciler has no submit capability, which is stronger than not using one.

    "Reconciliation never resubmits" is a rule about the worst moment in B7: the outcome is unknown,
    so the platform may be mid-run, and a resubmission doubles a charge nobody can see yet. A rule
    enforced by discipline fails the first time somebody adds a "retry" branch to a reconciler that
    happens to hold a gateway. So the object graph is the enforcement — the reconciler is
    constructed with the read side and a release sink, and there is no `submit` on either.
    """
    from core.simulation import reconciler as reconciler_module

    source = pathlib.Path(reconciler_module.__file__).read_text(encoding="utf-8")
    tree = ast.parse(source)
    called = {
        node.func.attr for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
    }
    assert "submit" not in called, "the reconciler called something's `submit`"
    assert not {"post", "record_intent", "mark_sent"} & called
    assert "multisim_client" not in source, "nor did it import the one module that can POST"


# =============================================================================
# §22 / N-33, N-34: the two ways to make a number look better than it is
# =============================================================================


def test_no_function_anywhere_in_b7_adds_noise_to_a_vector() -> None:
    """N-33 (`2.md:3492`). Another absence, and the one with the most innocent-looking motive.

    Jittering a PnL series is a real statistical technique with real uses, and it is also the single
    cheapest way to make two correlated alphas look independent enough to submit. There is no
    version of it that belongs in B7: every number in an evidence packet is either what the platform
    returned or a stated derivation of it, and a perturbation is neither. The `sha256`-hashed packet
    would faithfully record the perturbed vector, which is worse than no record at all — it makes
    the fabrication reproducible and therefore credible.

    Scoped to B7's own two packages. A `numpy` import elsewhere in the repo is somebody else's
    business; a `random` reachable from the evidence path is not.
    """
    forbidden = re.compile(
        r"\b(add_noise|jitter|perturb|dither|randomi[sz]e|with_noise|noise_scale)\b"
        r"|np\.random|numpy\.random|\brandom\.(gauss|normal|uniform|random)\b",
        re.IGNORECASE,
    )
    offenders: list[str] = []
    for package in ("simulation", "evidence"):
        for path in sorted((REPO / "core" / package).rglob("*.py")):
            text = path.read_text(encoding="utf-8")
            for number, line in enumerate(text.splitlines(), start=1):
                if forbidden.search(line) and not line.lstrip().startswith("#"):
                    offenders.append(f"{path.relative_to(REPO).as_posix()}:{number}")
    assert offenders == [], f"a perturbation is reachable from the evidence path: {offenders}"


def test_a_shorter_is_window_is_a_different_run_and_never_a_silent_substitution() -> None:
    """N-34 (`2.md:3494`). The window is not a parameter B7 gets to choose, and the id proves it.

    Shortening the IS window is the local-screening equivalent of adding noise: same motive, and it
    leaves even less trace, because the metrics are all *correct* for the window they were computed
    over. The defence is that `screen_id_for` folds the window into the identity of the run, so a
    second window is a second row with its own ordinal rather than a better answer to the same
    question — and a reader comparing two screens can see they are not comparable.

    Both halves are asserted. The id must *change* with the window (or a substitution would be
    invisible), and it must be *stable* for a repeated window (or the id would say two identical
    runs were different and the guarantee would be vacuous).
    """
    full = screen_id_for(config_hash="ch1", window="2015-01-01:2025-01-01", run_ordinal=1)
    short = screen_id_for(config_hash="ch1", window="2020-01-01:2025-01-01", run_ordinal=1)
    assert full != short, "N-34: the window is part of what identifies the run"
    assert full == screen_id_for(
        config_hash="ch1", window="2015-01-01:2025-01-01", run_ordinal=1
    )
    assert screen_id_for(
        config_hash="ch1", window="2015-01-01:2025-01-01", run_ordinal=2
    ) not in {full, short}, "a re-run is a new trial (§22), not an overwrite"


# --------------------------------------------------------------------------------------------
# R-5: the B5 ledger seam, end to end through the real `BudgetGate`
#
# Every other test of the ledger seam in this suite hands `SimulationJobs` a list's `append` and
# asserts on the rows B7 wrote. That checks B7's half. It cannot check the half that matters for
# I3 -- that the narrow row B7 writes is one B5 can actually *count*, that the outcome words B7
# uses land in B5's `LOSER_OUTCOMES`, and that `ledger_row_key` is enough for B5 to tell a replay
# from a trial. The adapter that joins the two halves is
# `research_pipeline.budget_ledger_sink`, and it had no test at all: B7's tests stop at the row,
# B5's tests start at `record_attempt`, and the adapter between them was the seam nobody drove.
#
# So these tests run a real fan-out into a real `BudgetGate` on disk and read the result back
# through `AttemptLedger`, which is the object B5's own multiple-comparison correction reads.
# --------------------------------------------------------------------------------------------


def _budget_gate(tmp_path: pathlib.Path, *, budget: int = 20) -> Any:
    """A real on-disk `BudgetGate` with one program and one family, both funded."""
    from core.governance import BudgetGate

    gate = BudgetGate(str(tmp_path / "governance.db"), program_trial_budget=budget)
    gate.register_program("prog-1", trial_budget=budget)
    gate.register_family("fam-1", program_id="prog-1", trial_budget=budget)
    return gate


def _ledger_sink(gate: Any, *, family: str | None = "fam-1", required: bool = True) -> Any:
    """`budget_ledger_sink` called on the three attributes it actually reads.

    A `SimpleNamespace` rather than a real `ResearchPipeline`, because constructing one drags in
    a storage stack, a memory bank and a credential path — none of which this seam touches. The
    method is called unbound so the substitution is explicit: if `budget_ledger_sink` ever starts
    reading a fourth attribute, this raises `AttributeError` instead of silently passing.
    """
    from core.research_pipeline import ResearchPipeline

    pipeline = SimpleNamespace(
        budget_gate=gate, budget_family_id=family, governance_required=required
    )
    return ResearchPipeline.budget_ledger_sink(pipeline)


def _ledger_rig(sink: Any, *, statuses: dict[str, str], alphas: dict[str, str | None]) -> Any:
    """`read_rig`'s parent, but with a ledger sink wired in place of the recording list."""
    gateway = ReadGateway(
        progress("COMPLETE", children=list(statuses)),
        simulations={
            child: simulation(alphas.get(child), status) for child, status in statuses.items()
        },
        alphas={
            str(alpha): PlatformResponse(http_status=200, body_shape={"id": str(alpha)})
            for alpha in alphas.values()
            if alpha
        },
    )
    rig = build(gateway=gateway, submit=("SENT",), provenance=PREREG.get, ledger=sink)
    rig.jobs.submit_batch(
        {"hypothesis_version_id": "hv-1", "family_id": "fam-1",
         "configs": settings_for("close", "open")}
    )
    parent_id = multisim_client.parent_handle(
        idempotency_key=rig.key_for("close", "open"), attempt_ordinal=1
    )
    return rig, parent_id


def test_every_child_including_the_loser_reaches_b5_as_its_own_trial(
    tmp_path: pathlib.Path,
) -> None:
    """R-5/I3: two children, one of which failed, are two trials in B5's ledger.

    The loser is the whole point. A search that submits ten configurations, keeps the one that
    worked and tells the statistician about that one has a multiple-comparison correction
    computed over n=1 for an n=10 search, and every p-value downstream of it is wrong by a factor
    nobody can see. So this asserts on `count(...).losers`, not merely on the total: the count has
    to know that one of the two was a failure, which means the word B7 wrote (`ERROR`, the
    platform's own) has to be in B5's `LOSER_OUTCOMES` rather than being silently classified as a
    survivor.

    `by_path` is asserted for the same reason in the other direction: B7's `REMOTE_API` has to
    classify as remote. `classify_path` returns `"unclassified"` for a word it does not know,
    which is deliberately visible rather than fatal — so an unrecognised path would count, and
    only this assertion would notice.
    """
    from core.governance import AttemptLedger

    gate = _budget_gate(tmp_path)
    rows: list[dict[str, Any]] = []
    record = _ledger_sink(gate)

    def sink(row: Any) -> Any:
        rows.append(dict(row))
        return record(row)

    rig, parent_id = _ledger_rig(
        sink,
        statuses={"c1": "COMPLETE", "c2": "ERROR"},
        alphas={"c1": "aAAA111", "c2": None},
    )
    rig.jobs.poll_parent({"parent_id": parent_id})
    rig.jobs.fetch_child({"parent_id": parent_id, "child_index": 0})

    assert [row["outcome"] for row in rows] == ["COMPLETE", "ERROR"], (
        "B7 wrote the platform's own words, one row per child"
    )
    assert [row["ledger_row_key"] for row in rows] == ["c1", "c2"]

    ledger = AttemptLedger(gate.db_path)
    counted = ledger.count("fam-1")
    assert int(counted) == 2, "I3: the failed child is a trial of the family, not a non-event"
    assert counted.losers == 1, "and B5 knows which one of the two failed"
    assert counted.remote == 2 and counted.unclassified == 0
    assert ledger.by_path("fam-1") == {"REMOTE_API": 2}
    assert [attempt.outcome for attempt in ledger.losers("fam-1")] == ["ERROR"]
    assert {attempt.attempt_key for attempt in ledger.attempts("fam-1")} == {
        "REMOTE_API:c1", "REMOTE_API:c2",
    }, "the key B5 dedupes on is the platform's simulation id, path-qualified — never a uuid"


def test_a_replayed_fetch_does_not_buy_a_second_trial(tmp_path: pathlib.Path) -> None:
    """R-5/§22: re-running the same `FETCH_CHILD` job leaves B5's count where it was.

    `ChildFanout._record_resolution` calls the sink on a replay *on purpose* — its docstring says
    the one thing it must never do is decide on B5's behalf that B5 has already seen a trial. That
    makes this test the other half of that decision: if B7 always calls and B5 does not dedupe,
    every crash-retry loosens the correction, which is the exact failure §22 forbids.

    The dedupe key is `f"{simulation_path}:{ledger_row_key}"`, so the assertion is on the
    *budget* rather than on the row list: `spent` not moving is what proves the second call
    returned the first row instead of reserving another unit.
    """
    from core.governance import AttemptLedger

    gate = _budget_gate(tmp_path)
    rig, parent_id = _ledger_rig(
        _ledger_sink(gate),
        statuses={"c1": "COMPLETE", "c2": "WARNING"},
        alphas={"c1": "aAAA111", "c2": "aBBB222"},
    )
    rig.jobs.poll_parent({"parent_id": parent_id})
    rig.jobs.fetch_child({"parent_id": parent_id, "child_index": 0})
    first = int(AttemptLedger(gate.db_path).count("fam-1"))
    assert first == 2

    rig.jobs.fetch_child({"parent_id": parent_id, "child_index": 0})
    rig.jobs.fetch_child({"parent_id": parent_id, "child_index": 1})
    assert int(AttemptLedger(gate.db_path).count("fam-1")) == first, (
        "§22: a replay is the same trial, however many times the job runs"
    )
    assert gate.state("fam-1").consumed == first, "and it bought no second unit of budget"


def test_a_ledger_row_without_a_key_is_refused_rather_than_counted(
    tmp_path: pathlib.Path,
) -> None:
    """R-5/§34: no `ledger_row_key` → `ValueError`, and B5's count is untouched.

    This is the branch that makes the previous test's guarantee non-vacuous. If a keyless row were
    accepted and counted, every retry of it would be a fresh trial, so the adapter refuses. §34
    wants that asserted as a raise and not as a log line, because a warning-and-continue here is
    indistinguishable from correct behaviour until somebody audits the arithmetic months later.
    """
    from core.governance import AttemptLedger

    gate = _budget_gate(tmp_path)
    record = _ledger_sink(gate)
    with pytest.raises(ValueError, match="ledger_row_key"):
        record({"outcome": "COMPLETE", "simulation_path": "REMOTE_API"})
    with pytest.raises(ValueError, match="ledger_row_key"):
        record({"ledger_row_key": "   ", "outcome": "COMPLETE"})
    assert int(AttemptLedger(gate.db_path).count("fam-1")) == 0


def test_governance_required_with_no_gate_refuses_to_hand_b7_a_null_sink(
    tmp_path: pathlib.Path,
) -> None:
    """R-5/I3: `governance_required` and no gate is a refusal, not a `None` sink.

    `SimulationJobs(ledger=None)` is legal wiring — B7's own default, tested in
    `test_simulation_jobs.py` — and it screens and fans out without counting anything. That is
    correct for a run nobody claimed was governed, and catastrophic for a run somebody did: it
    would produce alphas with no statistical trace at all. The adapter is the only object that
    knows which of the two it is looking at, so the refusal has to live here.

    Both directions are asserted. Without `governance_required` the same missing gate returns
    `None`, so a caller can pass the result straight into `SimulationJobs(ledger=...)` — and if
    that stopped being true, B7's ungoverned path would start raising instead of running.
    """
    from core.governance.errors import GovernanceNotConfigured

    with pytest.raises(GovernanceNotConfigured):
        _ledger_sink(None, required=True)
    gate = _budget_gate(tmp_path)
    with pytest.raises(GovernanceNotConfigured):
        _ledger_sink(gate, family=None, required=True)

    assert _ledger_sink(None, required=False) is None
    assert _ledger_sink(gate, family=None, required=False) is None
    assert callable(_ledger_sink(gate, required=False))


# --------------------------------------------------------------------------------------------
# I-19 / N-51 and I-20: the two "mid-campaign" interference cases
#
# Both are about a campaign that is *already in flight* when the ground moves under it. Neither
# is a refusal, which is why neither had a test: nothing raises, so nothing was obviously missing.
# What they assert is that B7 attributes and continues correctly, and both failure modes are
# silent — an in-flight child credited to a preregistration written after it was submitted, or a
# quota refusal that also strands parents already on the platform.
# --------------------------------------------------------------------------------------------


def _prereg_fields(budget: int = 20) -> dict[str, Any]:
    """B6's thirteen frozen fields. Only `max_variants` is varied by the fork below."""
    return {
        "allowed_datasets": ["prices"], "allowed_fields": ["close", "open", "high", "low"],
        "allowed_operators": ["rank"], "allowed_settings_ranges": {"decay": [0, 20]},
        "max_variants": 2, "max_rounds": 1, "stopping_rule": "fixed",
        "statistical_budget_allocated": budget, "testPeriod": "P5Y",
        "brainlabs_start_date": "2019-01-01", "brainlabs_end_date": "2024-01-01",
        "target_alpha_type": "REGULAR", "target_pyramid_bucket": "Fundamental",
    }


def _packet_prereg(store: SimStore, child_id: str) -> str:
    with store.reading() as connection:
        row = connection.execute(
            "SELECT prereg_id FROM ev_packet WHERE child_id=?", (child_id,)
        ).fetchone()
    assert row is not None, f"no packet was built for {child_id}"
    return str(row["prereg_id"])


def _drain_record_sets(rig: Any) -> list[str]:
    """Run every `FETCH_RECORD_SETS` job the fan-out queued, and clear the queue.

    `fetch_child` resolves children and *queues* the packet work rather than doing it, so a test
    that stops at `fetch_child` has no packet to assert on. Driving the queue by hand is closer to
    what B4 does than calling `fetch_record_sets` with an invented `child_id` would be.
    """
    payloads = rig.queued(J.FETCH_RECORD_SETS)
    rig.queue.clear()
    for payload in payloads:
        rig.jobs.fetch_record_sets(payload)
    return [str(payload["child_id"]) for payload in payloads]


def test_a_preregistration_forked_mid_campaign_does_not_rewrite_work_in_flight(
    tmp_path: pathlib.Path,
) -> None:
    """I-19/N-51 against a real `PreregistrationStore.fork`, not a stubbed lookup.

    The failure this rules out is the one that makes a preregistration worthless. A campaign is
    submitted under a hypothesis; halfway through, a human forks the preregistration — legitimately,
    with a reason and an actor — and the fork widens `max_variants`. If B7 resolved provenance by
    asking "what is this family's current preregistration?" at *packet-build* time, the children
    already on the platform would come back citing the fork, and the record would say they were
    predicted under a rule they were not. Nobody would ever see it: the packet is well-formed,
    hashed, and internally consistent.

    Two mechanisms hold it, and both are exercised here rather than assumed. B6 refuses to let a
    fork reuse the family id, so the original family's lookup keeps answering with the original
    record. B7 resolves the family from the *journal row* under the parent's key — written at
    intent time and never updated — so an in-flight parent asks about the family it was submitted
    for, whatever the newest preregistration is.

    The lookup is `research_pipeline.simulation_provenance`, called on the one attribute it reads,
    so this drives the real B6→B7 adapter as well: a `KeyError` becomes `None`, and `None` is what
    B7 reads as `PROVENANCE_UNAVAILABLE`.
    """
    from core.governance import BudgetGate, PreregistrationStore
    from core.research_pipeline import ResearchPipeline

    gate = BudgetGate(str(tmp_path / "governance.db"), program_trial_budget=60)
    prereg = PreregistrationStore(None, gate)
    original = prereg.create(
        hypothesis_version_id="hv-1", family_id="fam-1", program_id="prog-1",
        fields=_prereg_fields(), rule_bundle_hash="rb-1",
    )
    prereg.freeze(original.preregistration_id, frozen_by="human:ritesh")
    lookup = ResearchPipeline.simulation_provenance(
        SimpleNamespace(preregistrations=prereg)
    )
    assert lookup is not None and lookup("nobody") is None, (
        "an unknown family is absent provenance, not a KeyError escaping into B7"
    )

    gateway = ReadGateway(
        progress("COMPLETE", children=["c1", "c2"]),
        simulations={
            "c1": simulation("aAAA111"), "c2": simulation("aBBB222"),
            "c3": simulation("aCCC333"), "c4": simulation("aDDD444"),
        },
        alphas={
            alpha: PlatformResponse(http_status=200, body_shape={"id": alpha})
            for alpha in ("aAAA111", "aBBB222", "aCCC333", "aDDD444")
        },
    )
    rig = build(gateway=gateway, submit=("SENT",), provenance=lookup, ledger=None)
    rig.jobs.submit_batch(
        {"hypothesis_version_id": "hv-1", "family_id": "fam-1",
         "configs": settings_for("close", "open")}
    )
    in_flight = multisim_client.parent_handle(
        idempotency_key=rig.key_for("close", "open"), attempt_ordinal=1
    )

    # The human forks, mid-campaign, while that parent is still on the platform.
    fork = prereg.fork(
        original.preregistration_id,
        changes={"max_variants": 4},
        new_family_id="fam-2",
        actor="human:ritesh",
        reason="widened the variant cap after the first round came back thin",
    )
    assert fork.preregistration_id != original.preregistration_id
    assert fork.family_id == "fam-2", "B6 refuses to let a fork reuse the family"
    assert lookup("fam-1").preregistration_id == original.preregistration_id, (
        "N-51: the original family still resolves to the record it was frozen under"
    )

    # The in-flight parent finishes. Its packets must cite the original, not the fork.
    rig.jobs.poll_parent({"parent_id": in_flight})
    rig.jobs.fetch_child({"parent_id": in_flight, "child_index": 0})
    assert _drain_record_sets(rig) == ["c1", "c2"]
    for child in ("c1", "c2"):
        assert _packet_prereg(rig.store, child) == original.preregistration_id, (
            "I-19: a child submitted before the fork was not predicted under the fork"
        )

    # A batch submitted after the fork, under the fork's family, cites the fork.
    rig.jobs.submit_batch(
        {"hypothesis_version_id": "hv-1", "family_id": "fam-2",
         "configs": settings_for("high", "low")}
    )
    forked_parent = multisim_client.parent_handle(
        idempotency_key=rig.key_for("high", "low"), attempt_ordinal=1
    )
    # The platform is now answering about the *second* parent. Swapped rather than scripted as a
    # second response, because a poll loop reads the same url repeatedly and how many reads it
    # takes to reach terminal is `parent_poller`'s business, not this test's.
    rig.gateway.responses = [progress("COMPLETE", children=["c3", "c4"])]
    rig.jobs.poll_parent({"parent_id": forked_parent})
    rig.jobs.fetch_child({"parent_id": forked_parent, "child_index": 0})
    assert _drain_record_sets(rig) == ["c3", "c4"]
    for child in ("c3", "c4"):
        assert _packet_prereg(rig.store, child) == fork.preregistration_id, (
            "I-19: and new work does use the fork -- otherwise the fork would be inert"
        )


def test_quota_exhausted_mid_campaign_stops_submissions_and_strands_nothing(
    tmp_path: pathlib.Path,
) -> None:
    """I-20: the Quartermaster stops selling, and everything already bought still lands.

    The refusal itself is covered (`test_simulation_jobs.py` asserts `RESERVATION_REFUSED` and no
    POST). This is the half that is easy to get wrong and impossible to notice: a worker that
    treats "no capacity" as a campaign-level stop also stops polling, and every parent already on
    the platform becomes a paid-for simulation whose result is never collected — quota spent, no
    evidence, and by I3 a trial that happened and was never counted.

    So the assertions are in two halves. Nothing new reaches the platform: one `submit` call ever,
    one parent row, no journal row for the refused batch. And the campaign already in flight walks
    all the way to packets: both children resolve, both packets exist, and the ledger records both
    trials — the refused batch contributes nothing to the count because it never happened.
    """
    from core.governance import AttemptLedger

    gate = _budget_gate(tmp_path)
    rows: list[dict[str, Any]] = []
    record = _ledger_sink(gate)

    def sink(row: Any) -> Any:
        rows.append(dict(row))
        return record(row)

    gateway = ReadGateway(
        progress("COMPLETE", children=["c1", "c2"]),
        simulations={"c1": simulation("aAAA111"), "c2": simulation("aBBB222")},
        alphas={
            alpha: PlatformResponse(http_status=200, body_shape={"id": alpha})
            for alpha in ("aAAA111", "aBBB222")
        },
    )
    rig = build(
        gateway=gateway, reserve=("OK", "REFUSE"), submit=("SENT",),
        provenance=PREREG.get, ledger=sink,
    )
    rig.jobs.submit_batch(
        {"hypothesis_version_id": "hv-1", "family_id": "fam-1",
         "configs": settings_for("close", "open")}
    )
    in_flight = multisim_client.parent_handle(
        idempotency_key=rig.key_for("close", "open"), attempt_ordinal=1
    )

    refused = rig.jobs.submit_batch(
        {"hypothesis_version_id": "hv-1", "family_id": "fam-1",
         "configs": settings_for("high", "low")}
    )
    arm = refused["batches"][0]
    assert arm["reason_code"] == J.RESERVATION_REFUSED and arm["sent"] is False
    assert arm["refusal_code"] == "NO_CAPACITY"
    assert rig.handle.submitted == ["res-1"], "I-20: exactly one POST, the one made before the wall"
    assert rig.store.counts()["sim_parent"] == 1
    assert rig.store.journal_row(rig.key_for("high", "low"), 1) is None, (
        "a batch that was never reserved has no attempt to journal"
    )

    # And the parent already in flight is polled and fetched to completion regardless.
    walked = rig.jobs.poll_parent({"parent_id": in_flight})
    assert walked["terminal"] is True
    rig.jobs.fetch_child({"parent_id": in_flight, "child_index": 0})
    assert _drain_record_sets(rig) == ["c1", "c2"]
    counts = rig.store.counts()
    assert counts["sim_child"] == 2 and counts["ev_packet"] == 2, (
        "I-20: quota exhaustion does not strand paid-for work"
    )
    assert [row["ledger_row_key"] for row in rows] == ["c1", "c2"]
    assert int(AttemptLedger(gate.db_path).count("fam-1")) == 2, (
        "two trials happened and two were counted; the refused batch was not a trial"
    )










# =============================================================================
# §36 item 1: the map guards
# =============================================================================


_CASE_ROW = re.compile(r"^\|\s*(\d{1,3})\s*\|(.*)$", re.MULTILINE)
_NODE_ID = re.compile(r"`tests/([A-Za-z0-9_]+)\.py::(test_[A-Za-z0-9_]+)`")

_THIS_FILE = "tests/test_b7_spec_cases.py"


def _defined_functions(module: str, cache: dict[str, set[str] | None]) -> set[str] | None:
    """The names really defined in `tests/<module>.py`, or None if the file is gone.

    Resolved from the AST, not from a substring search, because a citation is supposed to
    prove a *function* exists. A text search finds the name in a docstring, in a comment, in
    another test's `getattr`, and in the map's own prose, so it would call a renamed test
    covered and hand a reviewer a green document over a missing test.
    """
    if module not in cache:
        path = REPO / "tests" / f"{module}.py"
        if not path.is_file():
            cache[module] = None
        else:
            cache[module] = {
                node.name
                for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            }
    return cache[module]


def test_every_spec_case_has_a_named_home() -> None:
    """§36.1's first clause is a claim about 168 numbered cases. This is what checks it.

    "Tests 1–60 pass unchanged, plus tests 61–168" cannot be verified by running the suite:
    nothing in the suite knows which node id answers case 97. The mapping lives in
    `docs/backend/B7_SPEC_CASE_MAP.md`, and a document is exactly where such a claim rots —
    B6's coverage map was found citing seven node ids that no longer existed, every one of
    them reading as evidence. So the map is parsed here: every case in 1–168 appears, none
    that does not exist is claimed, every row names at least one test, and every node id
    resolves to a function that is really defined.

    A case that is genuinely uncovered has to leave its row empty and will fail this test.
    That is the intended outcome. A red test is worth more than a green document.

    The regex is `\\d{1,3}` and not B6's `\\d{2,3}`: §14's cases start at 1, and the narrower
    pattern silently drops rows 1–9, which is a gap that reports itself as a pass.
    """
    assert CASE_MAP.is_file(), f"the spec case map is missing: {CASE_MAP}"
    text = CASE_MAP.read_text(encoding="utf-8")

    rows = {int(number): body for number, body in _CASE_ROW.findall(text)}
    expected = set(range(1, 169))
    assert not expected - set(rows), f"cases with no row in the map: {sorted(expected - set(rows))}"
    assert not set(rows) - expected, (
        f"the map claims cases that do not exist: {sorted(set(rows) - expected)}"
    )

    cache: dict[str, set[str] | None] = {}
    missing: list[str] = []
    empty: list[int] = []
    for number in sorted(expected):
        citations = _NODE_ID.findall(rows[number])
        if not citations:
            empty.append(number)
            continue
        for module, function in citations:
            defined = _defined_functions(module, cache)
            if defined is None:
                missing.append(f"tests/{module}.py (file absent, cited for case {number})")
            elif function not in defined:
                missing.append(f"case {number}: tests/{module}.py::{function}")
    assert empty == [], f"cases whose row names no test: {empty}"
    assert missing == [], "the map cites node ids that do not exist: " + "; ".join(missing)

    # The closing paragraph states four counts. A tally maintained by hand beside a
    # machine-readable table drifts, so they are recomputed from the table rather than pinned
    # here — this stays a consistency check and not a second place to update.
    stated = {
        label: int(value)
        for label, value in re.findall(
            r"\*\*(pre-covered|newly cited|new-only|divergences):\s*(\d+)\*\*", text
        )
    }
    assert set(stated) == {"pre-covered", "newly cited", "new-only", "divergences"}, (
        f"the map's closing counts are not all stated: {sorted(stated)}"
    )
    computed = {
        "pre-covered": sum(1 for body in rows.values() if _THIS_FILE not in body),
        "newly cited": sum(1 for body in rows.values() if _THIS_FILE in body),
        "new-only": sum(
            1 for body in rows.values() if _THIS_FILE in body and body.count("tests/") == 1
        ),
        "divergences": sum(1 for body in rows.values() if "divergence" in body),
    }
    assert computed == stated, f"the map's prose disagrees with its table: {computed} vs {stated}"
    assert computed["pre-covered"] + computed["newly cited"] == len(expected), (
        "every case is either pre-covered or newly cited, and none is both"
    )
