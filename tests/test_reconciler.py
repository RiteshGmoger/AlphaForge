"""§9.10 and §24: the only thing a crash is allowed to cause is a read.

Almost every test in this file is an assertion about something that did **not** happen, because
that is what reconciliation is: the recovery paths that would be convenient are the ones that
duplicate an alpha in an account where deletion does not exist.

- A crashed `INTENT` becomes `UNKNOWN` and a human decides. It is never re-sent, and the proof
  is structural as well as behavioural — there is no POST seam on a `Reconciler` at all, and
  `test_no_recovery_path_leads_to_a_submission` greps for the job kind that would be one.
- An inconclusive read still writes its row, and still holds. §9.10's "never releases quota on
  an inconclusive read" is asserted as `resources_held` unchanged rather than as an absent call.
- The four-rung ladder concludes *only* on evidence the platform produced, and the two `404`s
  that look alike are kept apart: a `404` on a url the platform issued is F-10's one eager
  negative, and a `404` on a bare id is S-14's conservative branch and holds.

The gateway is `b7_support.ReadGateway`, which has no session and refuses a `progress_url` it
was never given — so a module that built a url fails here rather than in production. The clock
starts at 100 seconds so that a read is always *after* the crash it is recovering from, which is
what makes the ordering assertions readable.
"""

from __future__ import annotations

import ast
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from core.evidence.packet_builder import RecordSetAvailability, RecordSetRef
from core.simulation import reconciler as reconciler_module
from core.simulation.contracts import (
    ChildResult, EvidencePacket, PlatformResponse, Provenance, SimulationPath,
)
from core.simulation.determinism import fp6
from core.simulation.errors import (
    AuthRequired, ForeignKeysDisabled, JournalMissing, JournalStateError, MalformedResponse,
    SchemaIncomplete,
)
from core.simulation.reconciler import (
    ALPHA_404_OPEN, ALPHA_CONFIRMS, AUTH_HOLD, DETERMINISM_SAMPLE, INTENT_UNRESOLVED,
    NO_READ_AVAILABLE, PROGRESS_404, PROGRESS_CONFIRMS, QUARANTINE_MISSING_REPAIRED,
    READ_FAILED, SIMULATION_404_OPEN, SIMULATION_CONFIRMS, STALE_HOLD_RELEASED, Reconciler,
    StartupReport, stale_before,
)
from core.simulation.sim_store import SimStore
from core.simulation.submission_journal import SubmissionJournal
from core.simulation.unknown_state import Quarantine
from core.worldquant.capability_profile import PARENT_PROGRESS_STALE_SECONDS

from .b7_support import (
    PROGRESS_URL, Clock, Events, ReadGateway, T0, at, batch_of, intent_for, opened, progress,
    sent,
)

PLATFORM_PARENT = "PLATFORM-PARENT-1"


class Jobs:
    """B4's queue as a list. The `(kind, payload)` seam and nothing wider (§23.2).

    Deliberately not a `JobStore`: one handed in here would bring `quartermaster=` with it, and
    a submission path into the module whose whole purpose is that a crash cannot cause one is
    the thing these tests exist to rule out.
    """

    def __init__(self) -> None:
        self.seen: list[tuple[str, dict[str, Any]]] = []

    def __call__(self, kind: str, payload: Any) -> None:
        self.seen.append((str(kind), dict(payload)))

    def kinds(self) -> list[str]:
        return [kind for kind, _ in self.seen]

    def payload(self, kind: str) -> dict[str, Any]:
        for seen, payload in self.seen:
            if seen == kind:
                return payload
        raise AssertionError(f"no {kind} job in {self.kinds()}")

    def count(self, kind: str) -> int:
        return sum(1 for seen, _ in self.seen if seen == kind)


class Release:
    """B3's release seam, recording. `failure` makes B3 refuse, which must not crash the boot."""

    def __init__(self, failure: Exception | None = None) -> None:
        self.seen: list[tuple[str, str]] = []
        self.failure = failure

    def __call__(self, reservation_id: str, reason_code: str) -> None:
        self.seen.append((str(reservation_id), str(reason_code)))
        if self.failure is not None:
            raise self.failure


class Raises(ReadGateway):
    """A gateway whose reads raise rather than answer, for `_read`'s two `except` arms."""

    def __init__(self, failure: Exception) -> None:
        super().__init__()
        self.failure = failure

    def read_progress(self, *, progress_url: str) -> PlatformResponse:
        self.progress_reads.append(progress_url)
        raise self.failure

    def read_simulation(self, *, simulation_id: str) -> PlatformResponse:
        self.simulation_reads.append(simulation_id)
        raise self.failure


def unknown(
    *,
    progress_url: str | None = PROGRESS_URL,
    expressions: tuple[str, ...] = ("rank(close)", "rank(open)"),
    events: Events | None = None,
    reason: str = "POST_5XX_OUTCOME_UNKNOWN",
) -> tuple[Any, SubmissionJournal, Any, Any, str, Events]:
    """A `SENT` attempt driven to `UNKNOWN`: the exact state §9.10 is called for.

    `mark_unknown` rather than a hand-written row, so the quarantine, the hold and the journal
    row are in the relationship the real 5xx path leaves them in — including `resources_held`,
    which is the column every "never releases on an inconclusive read" assertion reads.
    """
    events = events if events is not None else Events()
    store, journal, batch, intent, parent_id = sent(
        *expressions, events=events, progress_url=progress_url
    )
    journal.mark_unknown(
        idempotency_key=intent.idempotency_key,
        attempt_ordinal=intent.attempt_ordinal,
        batch_hash=batch.batch_hash,
        reason_code=reason,
        occurred_at=at(5),
        held_units=batch.size,
        reservation_id=intent.reservation_id,
    )
    return store, journal, batch, intent, parent_id, events


def orphan(*, events: Events | None = None) -> tuple[Any, SubmissionJournal, Any, Any, Events]:
    """An `UNKNOWN` that never reached `SENT` — no parent row, no url, nothing to read.

    F-7's crash between the intent and the POST. This is rung 4's only input, and the reason
    rung 4 exists rather than being an assertion that it cannot happen.
    """
    events = events if events is not None else Events()
    store, journal, batch, intent = opened("rank(close)", "rank(open)", events=events)
    journal.mark_unknown(
        idempotency_key=intent.idempotency_key,
        attempt_ordinal=intent.attempt_ordinal,
        batch_hash=batch.batch_hash,
        reason_code="CRASH_BEFORE_POST_RESPONSE",
        occurred_at=at(5),
        held_units=batch.size,
        reservation_id=intent.reservation_id,
    )
    return store, journal, batch, intent, events


def reconciler(
    journal: SubmissionJournal,
    *responses: PlatformResponse,
    simulations: dict[str, PlatformResponse] | None = None,
    alphas: dict[str, PlatformResponse] | None = None,
    events: Events | None = None,
    jobs: Any = ...,
    release: Any = None,
    stale_after_seconds: int = PARENT_PROGRESS_STALE_SECONDS,
    determinism_sample: int = DETERMINISM_SAMPLE,
    gateway: Any = None,
) -> tuple[Reconciler, Any, Any, Events]:
    """A `Reconciler` over `journal`'s own store, with both optional seams under test control.

    `jobs=None` is a reconciler with nowhere to hand work — the shape §24 supports so an
    operator can see the damage before acting on it — and `release=None` is the same for B3.
    Both defaults are wired, because a test that forgot them would assert an absence that the
    code never had the chance to produce.
    """
    events = events if events is not None else Events()
    queue = Jobs() if jobs is ... else jobs
    if gateway is None:
        gateway = ReadGateway(
            *responses, simulations=simulations or {}, alphas=alphas or {}
        )
    engine = Reconciler(
        gateway,
        Quarantine(journal, on_event=events),
        clock=Clock(start=100),
        on_event=events,
        enqueue=queue,
        release=release,
        stale_after_seconds=stale_after_seconds,
        determinism_sample=determinism_sample,
    )
    return engine, gateway, queue, events


def store_child(
    store: Any,
    parent_id: str,
    index: int,
    *,
    alpha: str | None = "ALPHA-0",
    status: str = "COMPLETE",
) -> None:
    """One resolved child row, for the rungs and steps that read children off the parent."""
    store.resolve_child(
        child=ChildResult(
            child_id=f"SIM-CHILD-{index}",
            parent_id=parent_id,
            child_index=index,
            correlation_id=f"corr-k1-{index}",
            alpha_id=alpha,
            status=status,
            simulation_path=SimulationPath.REMOTE_API,
            quota_cost=1,
            promotion_eligible=alpha is not None,
        ),
        ledger_row_key=f"SIM-CHILD-{index}",
        resolved_at=at(20),
    )


def terminal(store: Any, parent_id: str, *, child_count: int, status: str = "COMPLETE") -> None:
    """Drive a parent to a terminal status with a stated `child_count` (U-13's precondition)."""
    store.record_poll(
        parent_id=parent_id,
        poll_ordinal=store.next_poll_ordinal(parent_id),
        observed_at=at(10),
        status=status,
        retry_after_seconds=15,
        child_count=child_count,
        fanout_state="CHILDREN_PENDING",
        terminal_at=at(10),
    )


def another(
    store: Any, journal: SubmissionJournal, *, key: str, created_at: str = T0
) -> Any:
    """A second attempt in the *same* store, so a sweep has more than one row to sweep.

    `sent` and `opened` each build their own `SimStore`; §9.10's "in age order, one failure does
    not end the sweep" needs two rows in one database, and this is the only way to write that.
    """
    batch = batch_of("rank(volume)", batch_id=f"b-{key}", key=key)
    intent = intent_for(batch, key=key, created_at=created_at)
    journal.record_intent(intent=intent, batch=batch, reserved_units=batch.size)
    journal.mark_unknown(
        idempotency_key=key,
        attempt_ordinal=1,
        batch_hash=batch.batch_hash,
        reason_code="CRASH_BEFORE_POST_RESPONSE",
        occurred_at=at(6),
        held_units=batch.size,
        reservation_id=intent.reservation_id,
    )
    return batch


SOURCE = Path(reconciler_module.__file__).read_text(encoding="utf-8")
TREE = ast.parse(SOURCE)


def names_in_source() -> set[str]:
    """Every identifier and *code* string the module uses, prose excluded.

    The greps in this file have to read code rather than documentation: this module explains at
    length why B4's lease expiry is not the same thing as a stale parent, so a plain
    `"expiry" not in source` check would fail on the paragraph that argues against expiry. A
    docstring is any string that stands alone as a statement, which is also how a stray
    triple-quoted note gets excluded.
    """
    prose = {
        id(node.value)
        for node in ast.walk(TREE)
        if isinstance(node, ast.Expr)
        and isinstance(node.value, ast.Constant)
        and isinstance(node.value.value, str)
    }
    found: set[str] = set()
    for node in ast.walk(TREE):
        if isinstance(node, ast.Name):
            found.add(node.id)
        elif isinstance(node, ast.Attribute):
            found.add(node.attr)
        elif isinstance(node, ast.arg):
            found.add(node.arg)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            found.add(node.name)
        elif isinstance(node, ast.keyword) and node.arg:
            found.add(node.arg)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            if id(node) not in prose:
                found.add(node.value)
    return found


CODE_NAMES = names_in_source()


# -- rung 1: the url the platform issued -------------------------------------


def test_a_progress_read_that_answers_resolves_the_quarantine() -> None:
    """§8.1's `UNKNOWN --definitive read--> RESOLVED`. The evidence is `PROGRESS_READ` and the
    resolution is `RESOLVED_BY_READ`, which is the only resolution a machine may write."""
    store, journal, batch, intent, parent_id, events = unknown()
    engine, gateway, jobs, events = reconciler(journal, progress("SIMULATING"), events=events)

    outcome = engine.reconcile_one(idempotency_key="k1", attempt_ordinal=1)

    assert outcome.conclusive is True
    assert outcome.resolved_state == "RESOLVED"
    assert outcome.evidence_kind == "PROGRESS_READ"
    assert outcome.resolution == "RESOLVED_BY_READ"
    assert outcome.reason_code == PROGRESS_CONFIRMS
    assert journal.state("k1", 1) == "RESOLVED"
    assert gateway.progress_reads == [PROGRESS_URL], "the stored url, handed back verbatim (S-4)"


def test_an_in_flight_simulation_is_still_a_definitive_answer() -> None:
    """The quarantine asks "did the POST land", not "did the simulation finish". A `WAITING` body
    proves the parent exists, so holding the reservation until it completes would keep quota
    locked for the length of a simulation for no further evidence."""
    store, journal, batch, intent, parent_id, events = unknown()
    engine, _, jobs, _ = reconciler(journal, progress("WAITING", progress_value=0.0))

    outcome = engine.reconcile_one(idempotency_key="k1", attempt_ordinal=1)

    assert outcome.conclusive and outcome.resolved_state == "RESOLVED"
    assert jobs.kinds() == ["POLL_PARENT"], "and it goes back on the poll list, not the post list"


def test_a_404_on_a_held_progress_url_is_the_one_eager_negative() -> None:
    """§32 case 85, F-10, §30.3. We hold this url because the platform issued it, so the platform
    denying it is a statement about our submission rather than a gap in our knowledge. The verdict
    comes from `classify_poll_404(progress_url_held=True)` so the *reason* lives in one place."""
    store, journal, batch, intent, parent_id, events = unknown()
    engine, _, jobs, _ = reconciler(journal, progress(http_status=404, retry_after=None))

    outcome = engine.reconcile_one(idempotency_key="k1", attempt_ordinal=1)

    assert outcome.conclusive is True
    assert outcome.resolved_state == "REJECTED"
    assert outcome.reason_code == PROGRESS_404
    assert outcome.evidence_kind == "PROGRESS_READ"
    assert journal.state("k1", 1) == "REJECTED"


# -- rung 1: what is not an answer -------------------------------------------


@pytest.mark.parametrize(
    "response",
    [
        progress(http_status=500),
        progress(http_status=503, retry_after=30),
        progress("WAITING", transport="TIMEOUT"),
        progress("WAITING", transport="CONNECTION"),
        progress("WAITING", http_status=None),
    ],
    ids=["500", "503", "timeout", "connection", "no-status"],
)
def test_a_read_that_is_not_an_answer_leaves_the_quarantine_open(
    response: PlatformResponse,
) -> None:
    """§25: `None` never means fine. A `500` is the platform failing to answer and a timeout is
    nobody answering; neither says a simulation exists, so neither may close the quarantine.
    The `http_status=None` row is the one that would slip through an `!= 404` test."""
    store, journal, batch, intent, parent_id, events = unknown()
    engine, _, jobs, _ = reconciler(journal, response)

    outcome = engine.reconcile_one(idempotency_key="k1", attempt_ordinal=1)

    assert outcome.conclusive is False
    assert outcome.resolved_state is None
    assert outcome.evidence_kind == "NONE"
    assert outcome.resolution == "OPEN"
    assert outcome.reason_code == READ_FAILED
    assert journal.state("k1", 1) == "UNKNOWN"
    assert jobs.kinds() == [], "an unresolved attempt is not resumed"


def test_an_inconclusive_read_never_releases_the_hold() -> None:
    """§9.10, §32 case 84. Asserted as the column rather than as an absent call: the hold is a
    row, and a release that happened through some other path would still show up here. §20.1
    prices a wrong release in duplicate alphas in an account with no delete."""
    store, journal, batch, intent, parent_id, events = unknown()
    engine, _, _, _ = reconciler(journal, progress(http_status=500))

    before = engine.quarantine.describe("k1")
    engine.reconcile_one(idempotency_key="k1", attempt_ordinal=1)
    after = engine.quarantine.describe("k1")

    assert before["resources_held"] is True and after["resources_held"] is True
    assert after["state"] == "OPEN"
    assert store.journal_row("k1", 1)["resources_held"] == 1
    assert engine.quarantine.holding_resources(), "and it is still on §27's held-units list"


# -- rung 1: the two holds that are about us, not about the simulation --------


@pytest.mark.parametrize("status", [401, 403])
def test_an_auth_status_holds_and_names_the_endpoint_but_never_the_url(status: int) -> None:
    """§19 rules 6 and 7. A `401` is the platform asking who we are, which says nothing about the
    simulation — so it holds. The event carries the endpoint *name*: a url in a log line is the
    one that ends up in a screenshot, and B7 is forbidden to re-authenticate either way."""
    store, journal, batch, intent, parent_id, events = unknown()
    engine, _, jobs, events = reconciler(journal, progress(http_status=status), events=events)

    outcome = engine.reconcile_one(idempotency_key="k1", attempt_ordinal=1)

    assert outcome.conclusive is False and outcome.reason_code == AUTH_HOLD
    payload = events.payload("AUTH_REQUIRED")
    assert payload == {"idempotency_key": "k1", "endpoint": "simulations"}
    assert PROGRESS_URL not in repr(events.seen)
    assert journal.state("k1", 1) == "UNKNOWN"
    assert jobs.kinds() == []


def test_an_auth_refusal_raised_by_the_gateway_is_the_same_hold() -> None:
    """The same conclusion whether B2 refused before the request or the platform refused after
    it: `AuthRequired` is a refusal about our session, and reconciliation is not entitled to
    read it as evidence about the batch."""
    store, journal, batch, intent, parent_id, events = unknown()
    engine, gateway, _, events = reconciler(
        journal, events=events, gateway=Raises(AuthRequired(reason_code="AUTH_REQUIRED"))
    )

    outcome = engine.reconcile_one(idempotency_key="k1", attempt_ordinal=1)

    assert outcome.reason_code == AUTH_HOLD and outcome.conclusive is False
    assert events.count("AUTH_REQUIRED") == 1
    assert gateway.progress_reads == [PROGRESS_URL]


def test_a_gateway_that_raises_a_b7_error_is_an_inconclusive_read_not_a_crash() -> None:
    """A boot that died on the first unreadable simulation would leave the other nine `UNKNOWN`
    rows unlooked-at. The read failed; the row records that it failed and the sweep continues."""
    store, journal, batch, intent, parent_id, events = unknown()
    engine, _, _, _ = reconciler(journal, gateway=Raises(MalformedResponse("bad shape")))

    outcome = engine.reconcile_one(idempotency_key="k1", attempt_ordinal=1)

    assert outcome.reason_code == READ_FAILED and outcome.conclusive is False
    assert journal.state("k1", 1) == "UNKNOWN"


# -- rung 2: the platform's own parent id ------------------------------------


def test_the_platform_parent_id_is_read_when_no_url_was_stored() -> None:
    """Rung 2, `2.md:4858`. The id came out of a response body, so asking about it is not url
    construction — the gateway owns the endpoint and B7 owns only the identifier (S-4)."""
    store, journal, batch, intent, parent_id, events = unknown(progress_url=None)
    store.note_platform_parent_id(parent_id=parent_id, platform_parent_id=PLATFORM_PARENT)
    engine, gateway, jobs, _ = reconciler(
        journal, simulations={PLATFORM_PARENT: progress("COMPLETE")}
    )

    outcome = engine.reconcile_one(idempotency_key="k1", attempt_ordinal=1)

    assert outcome.conclusive is True and outcome.resolved_state == "RESOLVED"
    assert outcome.reason_code == SIMULATION_CONFIRMS
    assert outcome.evidence_kind == "PROGRESS_READ"
    assert gateway.simulation_reads == [PLATFORM_PARENT]
    assert gateway.progress_reads == [], "rung 1 had nothing to read and was skipped, not guessed"


def test_a_404_on_a_bare_simulation_id_holds_instead_of_concluding() -> None:
    """The S-14 branch, and the one asymmetry in this module worth stating twice: §30.3 grants the
    eager negative to a url *the platform handed us*, and a bare id may be un-addressable for
    reasons that are not "it does not exist". Reading it as proof would release quota on a guess."""
    store, journal, batch, intent, parent_id, events = unknown(progress_url=None)
    store.note_platform_parent_id(parent_id=parent_id, platform_parent_id=PLATFORM_PARENT)
    engine, gateway, jobs, _ = reconciler(journal, simulations={})

    outcome = engine.reconcile_one(idempotency_key="k1", attempt_ordinal=1)

    assert outcome.conclusive is False
    assert outcome.reason_code == SIMULATION_404_OPEN
    assert outcome.reason_code != PROGRESS_404, "the two 404s must not collapse into one branch"
    assert journal.state("k1", 1) == "UNKNOWN"
    assert engine.quarantine.describe("k1")["resources_held"] is True


def test_a_5xx_on_the_simulation_rung_does_not_fall_through_to_the_alpha_rung() -> None:
    """The ladder returns the first rung that *reached* a conclusion, and a rung that failed to
    answer has still been tried. Falling through would ask the platform three questions about one
    crash and take the most convenient answer of the three."""
    store, journal, batch, intent, parent_id, events = unknown(progress_url=None)
    store.note_platform_parent_id(parent_id=parent_id, platform_parent_id=PLATFORM_PARENT)
    store_child(store, parent_id, 0, alpha="ALPHA-7")
    engine, gateway, _, _ = reconciler(
        journal,
        simulations={PLATFORM_PARENT: progress(http_status=500)},
        alphas={"ALPHA-7": progress("COMPLETE")},
    )

    outcome = engine.reconcile_one(idempotency_key="k1", attempt_ordinal=1)

    assert outcome.reason_code == READ_FAILED and outcome.conclusive is False
    assert gateway.alpha_reads == []


# -- rungs 3 and 4: a stored alpha, and nothing at all ------------------------


def test_a_stored_alpha_id_is_the_third_rung_and_its_evidence_kind_says_so() -> None:
    """§25's `ALPHA_LOOKUP`, reaching the case where the fan-out wrote children before the crash
    and the journal was left behind. B7 cannot invent an alpha id, so an answer about one proves
    the submission landed — and the evidence kind has to record *which* question was answered."""
    store, journal, batch, intent, parent_id, events = unknown(progress_url=None)
    store_child(store, parent_id, 0, alpha="ALPHA-7")
    engine, gateway, jobs, _ = reconciler(journal, alphas={"ALPHA-7": progress("COMPLETE")})

    outcome = engine.reconcile_one(idempotency_key="k1", attempt_ordinal=1)

    assert outcome.conclusive is True and outcome.resolved_state == "RESOLVED"
    assert outcome.evidence_kind == "ALPHA_LOOKUP"
    assert outcome.reason_code == ALPHA_CONFIRMS
    assert gateway.alpha_reads == ["ALPHA-7"]
    assert gateway.simulation_reads == [], "no platform parent id was held, so none was invented"


def test_a_404_on_an_alpha_holds_for_the_same_reason_a_child_404_does() -> None:
    """§25 makes a child that `404`s `UNKNOWN` rather than `ERROR`. An alpha we cannot read is an
    alpha we cannot read, and this rung's whole claim is what the platform *produced*."""
    store, journal, batch, intent, parent_id, events = unknown(progress_url=None)
    store_child(store, parent_id, 0, alpha="ALPHA-7")
    engine, _, _, _ = reconciler(journal, alphas={})

    outcome = engine.reconcile_one(idempotency_key="k1", attempt_ordinal=1)

    assert outcome.conclusive is False and outcome.reason_code == ALPHA_404_OPEN
    assert journal.state("k1", 1) == "UNKNOWN"


def test_a_child_row_without_an_alpha_id_is_not_a_rung() -> None:
    """`children_for` returns the row whether or not the platform named an alpha, and the first
    `alpha_id` is what rung 3 needs. A blank one handed to the gateway would be B7 asking a
    question out of nothing, and the `404` it earned would look like a real denial."""
    store, journal, batch, intent, parent_id, events = unknown(progress_url=None)
    store_child(store, parent_id, 0, alpha=None, status="ERROR")
    engine, gateway, _, _ = reconciler(journal)

    outcome = engine.reconcile_one(idempotency_key="k1", attempt_ordinal=1)

    assert outcome.reason_code == NO_READ_AVAILABLE
    assert gateway.alpha_reads == []


def test_a_crash_before_the_post_response_has_nothing_to_read_and_says_so() -> None:
    """F-7, rung 4. An `INTENT` that never became `SENT` holds no url, no parent row and no child,
    so there is no honest question to ask. `NO_DEFINITIVE_READ_AVAILABLE` is a named state a human
    can act on; the alternative — assuming the POST never landed — is §20.1's duplicate."""
    store, journal, batch, intent, events = orphan()
    engine, gateway, jobs, _ = reconciler(journal)

    outcome = engine.reconcile_one(idempotency_key="k1", attempt_ordinal=1)

    assert outcome.conclusive is False
    assert outcome.reason_code == NO_READ_AVAILABLE
    assert (gateway.progress_reads, gateway.simulation_reads, gateway.alpha_reads) == ([], [], [])
    assert journal.state("k1", 1) == "UNKNOWN"
    assert jobs.kinds() == []


def test_the_fourth_rung_still_writes_an_attempt_row() -> None:
    """§9.10's "every attempt writes a `sim_reconciliation_attempt` row" applies hardest to the
    attempt that read nothing: the row is how an operator learns the ladder was walked and came
    back empty, rather than that reconciliation never ran."""
    store, journal, batch, intent, events = orphan()
    engine, _, _, _ = reconciler(journal)

    engine.reconcile_one(idempotency_key="k1", attempt_ordinal=1)
    described = engine.quarantine.describe("k1")

    assert described["attempt_count"] == 1
    assert [attempt["reason_code"] for attempt in described["attempts"]] == [NO_READ_AVAILABLE]
    assert described["attempts"][0]["evidence_kind"] == "NONE"
    assert described["attempts"][0]["conclusive"] is False


def test_repeated_inconclusive_reads_accumulate_rows_rather_than_overwriting_one() -> None:
    """§8.5's append-only history, and the operator question it answers: "how many times has this
    been looked at, and did the answer ever change?" A single mutable row could not say."""
    store, journal, batch, intent, parent_id, events = unknown()
    engine, _, _, _ = reconciler(
        journal, progress(http_status=500), progress(http_status=503), progress(http_status=500)
    )

    for _ in range(3):
        engine.reconcile_one(idempotency_key="k1", attempt_ordinal=1)
    described = engine.quarantine.describe("k1")

    assert described["attempt_count"] == 3
    assert len(described["attempts"]) == 3
    assert len({attempt["attempt_id"] for attempt in described["attempts"]}) == 3
    assert described["state"] == "OPEN"


# -- which attempt is being reconciled ---------------------------------------


def test_an_attempt_that_is_no_longer_unknown_is_observed_rather_than_re_read() -> None:
    """`RECONCILE` is a B4 job and B4 jobs are re-run. A second run against an attempt the first
    run resolved has nothing to observe, and an attempt row against a closed quarantine would
    inflate `attempt_count` with a read that never happened."""
    store, journal, batch, intent, parent_id, events = unknown()
    engine, gateway, _, _ = reconciler(journal, progress("COMPLETE"))
    engine.reconcile_one(idempotency_key="k1", attempt_ordinal=1)

    again = engine.reconcile_one(idempotency_key="k1", attempt_ordinal=1)

    assert again.reason_code == "JOURNAL_NOT_UNKNOWN"
    assert again.conclusive is False and again.attempt_id == ""
    assert engine.quarantine.describe("k1")["attempt_count"] == 1
    assert len(gateway.progress_reads) == 1, "and the platform was not asked a second time"


def test_a_sent_attempt_is_not_reconcilable_at_all() -> None:
    """Reconciliation is for attempts whose outcome we do not know. A `SENT` row's outcome is
    known — it landed — and treating it as reconcilable would let a read close a live parent."""
    store, journal, batch, intent, parent_id = sent("rank(close)")
    engine, gateway, _, _ = reconciler(journal, progress("COMPLETE"))

    outcome = engine.reconcile_one(idempotency_key="k1", attempt_ordinal=1)

    assert outcome.reason_code == "JOURNAL_NOT_UNKNOWN"
    assert gateway.progress_reads == []
    assert store.quarantine("k1") is None, "and no quarantine was invented for a live attempt"


def test_the_ordinal_is_resolved_by_reading_rather_than_defaulting_to_one() -> None:
    """§18 allows a second attempt under the same key, so `attempt_ordinal=None` may not mean `1`:
    resolving the wrong ordinal releases a reservation that belongs to a different attempt. The
    quarantine is asked first because it names the attempt this reconcile is *for*."""
    store, journal, batch, intent, parent_id = sent("rank(close)", ordinal=2)
    journal.mark_unknown(
        idempotency_key="k1", attempt_ordinal=2, batch_hash=batch.batch_hash,
        reason_code="POST_5XX_OUTCOME_UNKNOWN", occurred_at=at(5), held_units=batch.size,
        reservation_id=intent.reservation_id,
    )
    engine, _, _, _ = reconciler(journal, progress("COMPLETE"))

    outcome = engine.reconcile_one(idempotency_key="k1")

    assert outcome.conclusive is True
    assert journal.state("k1", 2) == "RESOLVED"


def test_an_unresolvable_ordinal_refuses_rather_than_picking_one() -> None:
    """S-14. No quarantine and no open attempt means there is nothing to reconcile and no honest
    way to choose an ordinal, so the call refuses instead of writing against a guess."""
    store, journal, batch, intent, parent_id, events = unknown()
    engine, _, _, _ = reconciler(journal, progress("COMPLETE"))

    with pytest.raises(JournalMissing) as caught:
        engine.reconcile_one(idempotency_key="never-existed")
    assert caught.value.reason_code == "ATTEMPT_ORDINAL_UNRESOLVED"


def test_a_named_ordinal_with_no_row_refuses_and_names_the_ordinal() -> None:
    """A different failure from the one above and worth its own reason code: the caller was
    specific and the row is not there, which is a bug in the caller or a lost write, not an
    ambiguity. S-8: the exception carries the ordinal and no candidate text."""
    store, journal, batch, intent, parent_id, events = unknown()
    engine, _, _, _ = reconciler(journal, progress("COMPLETE"))

    with pytest.raises(JournalMissing) as caught:
        engine.reconcile_one(idempotency_key="k1", attempt_ordinal=9)
    assert caught.value.reason_code == "JOURNAL_ROW_MISSING"
    assert caught.value.details["attempt_ordinal"] == "9"
    assert "rank(" not in repr(caught.value)


def test_a_sweep_over_someone_elses_journal_is_a_refusal() -> None:
    """§9.10 documents the `journal` argument, so it is accepted — but a caller that could pass a
    *different* journal would sweep one database's `UNKNOWN` rows while resolving another's, and
    the resolution would land on whichever attempt happened to share an `idempotency_key`."""
    store, journal, batch, intent, parent_id, events = unknown()
    other_store, other_journal, _, _, _, _ = unknown()
    engine, _, _, _ = reconciler(journal, progress("COMPLETE"))

    with pytest.raises(JournalStateError) as caught:
        engine.reconcile(journal=other_journal)
    assert caught.value.reason_code == "JOURNAL_IDENTITY_MISMATCH"
    assert other_journal.state("k1", 1) == "UNKNOWN", "and nothing was written to either one"
    assert journal.state("k1", 1) == "UNKNOWN"


def test_the_documented_journal_argument_is_accepted_when_it_is_the_right_one() -> None:
    """The refusal above must not make §9.10's own signature unusable: handing back the journal
    the reconciler already holds is the documented call and behaves identically to omitting it."""
    store, journal, batch, intent, parent_id, events = unknown()
    engine, _, _, _ = reconciler(journal, progress("COMPLETE"))

    outcomes = engine.reconcile(journal=journal)

    assert [outcome.conclusive for outcome in outcomes] == [True]


# -- the sweep ---------------------------------------------------------------


def test_the_sweep_visits_every_unknown_in_age_order() -> None:
    """§9.10. Age order because the oldest hold is the one that has been costing quota longest,
    and because a sweep whose order depends on `rowid` reorders itself when a row is repaired."""
    store, journal, batch, intent, parent_id, events = unknown()
    another(store, journal, key="older", created_at="2026-08-29T09:59:00Z")
    another(store, journal, key="newer", created_at="2026-08-29T10:30:00Z")
    engine, _, _, _ = reconciler(journal, progress("COMPLETE"))

    outcomes = engine.reconcile()

    assert [outcome.idempotency_key for outcome in outcomes] == ["older", "k1", "newer"]


def test_one_dead_read_does_not_end_the_sweep() -> None:
    """The honest behaviour when the third of nine reads dies is eight recorded observations and
    one refusal — not one observation and a lost sweep. Each attempt is its own transaction, so
    the row for the dead read exists too, saying what happened."""
    store, journal, batch, intent, parent_id, events = unknown()
    another(store, journal, key="k2", created_at="2026-08-29T10:30:00Z")
    engine, _, _, _ = reconciler(
        journal, gateway=Raises(MalformedResponse("the platform said something impossible"))
    )

    outcomes = engine.reconcile()

    assert [outcome.reason_code for outcome in outcomes] == [READ_FAILED, NO_READ_AVAILABLE]
    assert engine.quarantine.describe("k1")["attempt_count"] == 1
    assert engine.quarantine.describe("k2")["attempt_count"] == 1
    assert {row["idempotency_key"] for row in journal.unknown_attempts()} == {"k1", "k2"}


def test_a_sweep_with_nothing_unknown_reads_nothing() -> None:
    """The steady state. A boot with a clean journal must not touch the platform at all — a read
    per boot per row would turn a restart loop into a rate-limit incident (§21)."""
    store, journal, batch, intent, parent_id = sent("rank(close)")
    engine, gateway, jobs, _ = reconciler(journal, progress("COMPLETE"))

    assert engine.reconcile() == ()
    assert gateway.progress_reads == [] and jobs.kinds() == []


# -- §32 case 81: nothing expires --------------------------------------------


def test_no_amount_of_time_makes_a_quarantine_close_itself() -> None:
    """§32 case 81. The two things that may close a quarantine are a definitive read and a named
    human; age is neither. An expiry would mean the longest-unresolved holds — the ones nobody
    understood — are exactly the ones that get released and resubmitted unattended."""
    store, journal, batch, intent, parent_id, events = unknown()
    engine, _, _, events = reconciler(journal, progress(http_status=500), events=events)

    for moment in ("2026-08-29T11:00:00Z", "2026-09-29T10:00:00Z", "2027-08-29T10:00:00Z"):
        engine.reconcile_one(idempotency_key="k1", attempt_ordinal=1, now=moment)
    described = engine.quarantine.describe("k1")

    assert described["state"] == "OPEN"
    assert described["attempt_count"] == 3
    assert described["resources_held"] is True
    assert described["resolved_state"] is None and described["human_id"] is None
    assert "QUARANTINE_RESOLVED" not in events.names()
    assert journal.state("k1", 1) == "UNKNOWN"


def test_the_module_has_no_expiry_vocabulary_at_all() -> None:
    """The structural half of case 81. A `ttl` or a `max_age` in this module would be one edit
    away from an auto-release, so the safer state is for the concept never to have a name here.

    Read off the parsed tree rather than the text, because the prose *does* discuss expiry — at
    length, to say that B4's lease expiry is a different signal from a stale parent."""
    for forbidden in ("expir", "ttl", "max_age", "auto_resolve", "auto_release", "timeout_at"):
        offenders = sorted(name for name in CODE_NAMES if forbidden in name.lower())
        assert offenders == [], f"{forbidden}: {offenders}"


def test_a_replay_at_the_same_instant_is_one_row_and_not_two() -> None:
    """`attempt_id` is a digest over the attempt and its timestamp, so a re-delivered `RECONCILE`
    job replaying the same observation is idempotent — while a genuinely later read is a new row.
    Without this, a queue that redelivers would make `attempt_count` a measure of queue noise."""
    store, journal, batch, intent, parent_id, events = unknown()
    engine, _, _, _ = reconciler(journal, progress(http_status=500))

    engine.reconcile_one(idempotency_key="k1", attempt_ordinal=1, now=at(200))
    engine.reconcile_one(idempotency_key="k1", attempt_ordinal=1, now=at(200))
    same = engine.quarantine.describe("k1")
    engine.reconcile_one(idempotency_key="k1", attempt_ordinal=1, now=at(300))
    later = engine.quarantine.describe("k1")

    assert same["attempt_count"] == 1 and len(same["attempts"]) == 1
    assert later["attempt_count"] == 2 and len(later["attempts"]) == 2


# -- §24 step 5's repair: an UNKNOWN row with no quarantine beside it ---------


def crash_window(
    events: Events | None = None,
) -> tuple[Any, SubmissionJournal, Any, Any, str, Events]:
    """A journal row that says `UNKNOWN` with no quarantine row beside it.

    Produced by moving the journal directly, because that is exactly what a crash between
    `mark_unknown`'s two writes leaves behind — the journal moves first and the quarantine opens
    second, and the window is chosen on purpose so the survivor is the *cautious* half.
    """
    events = events if events is not None else Events()
    store, journal, batch, intent, parent_id = sent(
        "rank(close)", "rank(open)", events=events
    )
    store.transition_journal(
        idempotency_key="k1",
        attempt_ordinal=1,
        to_state="UNKNOWN",
        reason_code="POST_5XX_OUTCOME_UNKNOWN",
        occurred_at=at(5),
    )
    return store, journal, batch, intent, parent_id, events


def test_an_unknown_row_without_a_quarantine_gets_one_before_it_is_read() -> None:
    """§24 step 5. The repair has to happen first: `Quarantine.record` refuses to write an attempt
    row against a quarantine that does not exist, so a reconcile that skipped this would lose the
    observation it just made."""
    store, journal, batch, intent, parent_id, events = crash_window()
    assert store.quarantine("k1") is None
    engine, _, _, events = reconciler(journal, progress("COMPLETE"), events=events)

    outcome = engine.reconcile_one(idempotency_key="k1", attempt_ordinal=1)

    assert events.payload("QUARANTINE_OPENED")["reason_code"] == QUARANTINE_MISSING_REPAIRED
    assert outcome.conclusive is True and journal.state("k1", 1) == "RESOLVED"
    assert engine.quarantine.describe("k1")["attempt_count"] == 1


def test_the_repair_keeps_the_reservation_the_journal_row_was_holding() -> None:
    """A repaired quarantine that forgot the `reservation_id` would leave a hold nothing could
    release — §24 step 10 releases by id, and a blank one is the `TERMINAL_HOLD_WITHOUT_
    RESERVATION_ID` refusal for the rest of the account's life."""
    store, journal, batch, intent, parent_id, events = crash_window()
    engine, _, _, _ = reconciler(journal, progress(http_status=500))

    engine.reconcile_one(idempotency_key="k1", attempt_ordinal=1)

    assert store.quarantine("k1")["reservation_id"] == intent.reservation_id
    assert engine.quarantine.describe("k1")["resources_held"] is True


def test_an_existing_quarantine_is_not_reopened_under_a_new_reason() -> None:
    """The repair is for the missing case only. Rewriting a real quarantine's `reason_code` would
    erase why it was opened — which is the one field a human reads first."""
    store, journal, batch, intent, parent_id, events = unknown(reason="POST_5XX_OUTCOME_UNKNOWN")
    engine, _, _, events = reconciler(journal, progress(http_status=500), events=events)

    engine.reconcile_one(idempotency_key="k1", attempt_ordinal=1)

    assert engine.quarantine.describe("k1")["reason_code"] == "POST_5XX_OUTCOME_UNKNOWN"
    assert events.count("QUARANTINE_OPENED") == 1, "the one mark_unknown wrote, and no repair"


def test_an_intent_row_is_never_quarantined_by_a_reconcile() -> None:
    """The repair could otherwise invent a quarantine for an attempt that is still being packed,
    which would block a submission that had not yet been made. The state check comes first, and
    `Quarantine.open` re-checks the journal for the same reason."""
    store, journal, batch, intent = opened("rank(close)")
    engine, gateway, _, _ = reconciler(journal, progress("COMPLETE"))

    outcome = engine.reconcile_one(idempotency_key="k1", attempt_ordinal=1)

    assert outcome.reason_code == "JOURNAL_NOT_UNKNOWN"
    assert store.quarantine("k1") is None
    assert gateway.progress_reads == []


# -- §30.2: what a resolved attempt is put back on ----------------------------


def test_a_resolved_non_terminal_parent_goes_back_on_the_poll_list() -> None:
    """§30.2 ends "journal `RESOLVED`, parent registered, polling proceeds normally". The parent is
    already registered on every arm that can conclude positively, so "normally" means the next
    read — and the payload carries the checkpoint so the resumed poll honours the last
    `Retry-After` instead of restarting the interval (§24 step 6)."""
    store, journal, batch, intent, parent_id, events = unknown()
    engine, _, jobs, _ = reconciler(journal, progress("SIMULATING", retry_after=20))

    engine.reconcile_one(idempotency_key="k1", attempt_ordinal=1)

    assert jobs.kinds() == ["POLL_PARENT"]
    payload = jobs.payload("POLL_PARENT")
    assert payload["parent_id"] == parent_id
    assert payload["idempotency_key"] == "k1" and payload["attempt_ordinal"] == 1
    assert payload["poll_count"] == 0 and payload["last_retry_after"] is None
    assert "progress_url" not in payload, "S-4, §19 rule 5: no payload carries a url"


def test_a_resolved_terminal_parent_resumes_at_the_first_missing_child() -> None:
    """§24 step 8. The first *gap*, not the count: a crash halfway through a fan-out leaves
    children 0 and 2 stored, and resuming at 3 would leave child 1 unfetched for ever while
    resuming at 0 would re-read work already done."""
    store, journal, batch, intent, parent_id, events = unknown()
    terminal(store, parent_id, child_count=2)
    store_child(store, parent_id, 0, alpha=None, status="ERROR")
    engine, _, jobs, _ = reconciler(journal, progress("COMPLETE"))

    engine.reconcile_one(idempotency_key="k1", attempt_ordinal=1)

    assert jobs.kinds() == ["FETCH_CHILD"]
    payload = jobs.payload("FETCH_CHILD")
    assert payload == {
        "parent_id": parent_id, "child_index": 1, "idempotency_key": "k1", "attempt_ordinal": 1,
    }


def test_a_resolved_parent_with_every_child_stored_is_simply_done() -> None:
    """The third arm, and the reason the other two are not an `if`/`else`: a finished parent that
    got queued for one more `FETCH_CHILD` would ask the platform for a child index that does not
    exist, and §25 reads a `404` on a child as `UNKNOWN` — a quarantine manufactured by recovery."""
    store, journal, batch, intent, parent_id, events = unknown()
    terminal(store, parent_id, child_count=2)
    store_child(store, parent_id, 0)
    store_child(store, parent_id, 1)
    engine, _, jobs, _ = reconciler(journal, progress("COMPLETE"))

    outcome = engine.reconcile_one(idempotency_key="k1", attempt_ordinal=1)

    assert outcome.conclusive is True and journal.state("k1", 1) == "RESOLVED"
    assert jobs.kinds() == []


def test_a_rejected_resolution_is_not_resumed() -> None:
    """The `404`-on-a-held-url conclusion is that the submission is *not* there. Enqueueing a poll
    for it would spend a read per boot on a parent the platform has already denied, and F-10's
    whole point is that this is the one case we are allowed to be sure about."""
    store, journal, batch, intent, parent_id, events = unknown()
    engine, _, jobs, _ = reconciler(journal, progress(http_status=404, retry_after=None))

    outcome = engine.reconcile_one(idempotency_key="k1", attempt_ordinal=1)

    assert outcome.resolved_state == "REJECTED"
    assert jobs.kinds() == []


# -- §32 cases 86 and 160, N-17: no recovery path submits ---------------------


def test_no_recovery_path_leads_to_a_submission() -> None:
    """§32 case 86. Every reachable outcome of every rung, over every parent shape, and not one of
    them enqueues a submission. Written as a sweep rather than as one case because the danger is a
    *new* branch: an arm added later that decided a lost POST should simply be retried."""
    for response in (
        progress("COMPLETE"), progress("WAITING"), progress(http_status=404, retry_after=None),
        progress(http_status=500), progress(http_status=401), progress("X", transport="TIMEOUT"),
    ):
        store, journal, batch, intent, parent_id, events = unknown()
        engine, _, jobs, _ = reconciler(journal, response)
        engine.reconcile_one(idempotency_key="k1", attempt_ordinal=1)
        assert "SUBMIT_BATCH" not in jobs.kinds(), response

    store, journal, batch, intent, events = orphan()
    engine, _, jobs, _ = reconciler(journal)
    engine.reconcile()
    assert jobs.kinds() == []


def test_the_module_names_no_submission_job_and_no_post_seam() -> None:
    """N-17's structural half: "the reconciler has no POST capability at all". Behavioural tests
    can only cover the branches that exist, and the failure mode being ruled out is a branch that
    does not exist yet — so the check is over the parsed module, where `SUBMIT_BATCH` never
    appears as a string and no attribute named `submit` is ever reached for."""
    assert "SUBMIT_BATCH" not in CODE_NAMES
    for forbidden in ("submit", "post", "quartermaster", "reserve", "multisim_client"):
        offenders = sorted(name for name in CODE_NAMES if forbidden in name.lower())
        assert offenders == [], f"{forbidden}: {offenders}"


def test_the_only_job_kinds_this_module_can_enqueue_are_reads() -> None:
    """The positive form of the same claim, so that a reader does not have to trust a blocklist:
    read the first argument of every `_queue` call out of the tree, and those four are the whole
    vocabulary. Every one of them is a `GET` on the other side of B4."""
    kinds = {
        node.args[0].value
        for node in ast.walk(TREE)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "_queue"
        and node.args
        and isinstance(node.args[0], ast.Constant)
    }
    assert kinds == {"POLL_PARENT", "FETCH_CHILD", "FETCH_RECORD_SETS", "RECONCILE"}


# -- §24 steps 1 and 2: the two refusals --------------------------------------


def test_a_store_with_foreign_keys_off_refuses_to_boot(monkeypatch: Any) -> None:
    """§24 step 1, F-35. Every guarantee the rest of the sweep leans on is a foreign key or a
    trigger, so a store without them cannot be swept — and a report with `foreign_keys_on=False`
    would be a boot that continued while saying it had not."""
    store, journal, batch, intent, parent_id, events = unknown()
    engine, _, jobs, _ = reconciler(journal, progress("COMPLETE"))
    monkeypatch.setattr(store, "describe_schema", lambda: {"foreign_keys": 0})

    with pytest.raises(ForeignKeysDisabled) as caught:
        engine.startup_reconcile()
    assert caught.value.reason_code == "FOREIGN_KEYS_DISABLED"
    assert jobs.kinds() == [], "and nothing was queued on the way out"


def test_an_incomplete_schema_refuses_before_any_row_is_touched(monkeypatch: Any) -> None:
    """§24 step 2. The order matters as much as the check: a sweep that quarantined three `INTENT`
    rows and *then* discovered a missing trigger has already written under rules it cannot
    guarantee."""
    store, journal, batch, intent = opened("rank(close)")
    engine, _, jobs, _ = reconciler(journal)
    monkeypatch.setattr(
        store, "verify_schema", lambda: (_ for _ in ()).throw(
            SchemaIncomplete("missing", reason_code="SCHEMA_INCOMPLETE")
        )
    )

    with pytest.raises(SchemaIncomplete):
        engine.startup_reconcile()
    assert journal.state("k1", 1) == "INTENT", "step 3 never ran"
    assert jobs.kinds() == []


# -- §24 steps 3 and 5: the crashed intent, and its one enqueue site ----------


def test_a_crashed_intent_becomes_unknown_and_is_never_sent() -> None:
    """§32 case 158, F-7. "There is no parent row, so the POST never landed, so send it" is wrong
    in exactly the case that produces this row: the simulation may be running right now. The row
    becomes `UNKNOWN`, the reservation stays held, and a human decides."""
    store, journal, batch, intent = opened("rank(close)", "rank(open)")
    engine, gateway, jobs, _ = reconciler(journal)

    report = engine.startup_reconcile()

    assert report.intents_quarantined == ("k1",)
    assert journal.state("k1", 1) == "UNKNOWN"
    assert engine.quarantine.describe("k1")["reason_code"] == INTENT_UNRESOLVED
    assert store.journal_row("k1", 1)["resources_held"] == 1
    assert "SUBMIT_BATCH" not in jobs.kinds()
    assert gateway.progress_reads == [], "startup enqueues reads, it does not make them"


def test_step_three_enqueues_nothing_and_step_five_enqueues_for_it() -> None:
    """One enqueue site for one state. Two steps that both queued `RECONCILE` could disagree about
    which rows they covered, and the row quarantined a moment ago is exactly the one a second
    writer would miss — so step 3 writes, step 5 reads the database back, and only step 5 queues."""
    store, journal, batch, intent = opened("rank(close)")
    engine, _, jobs, _ = reconciler(journal)

    report = engine.startup_reconcile()

    assert report.intents_quarantined == ("k1",)
    assert report.unknown_enqueued == ("k1",), "step 5 found the row step 3 had just written"
    assert jobs.kinds() == ["RECONCILE"]
    assert jobs.payload("RECONCILE") == {"idempotency_key": "k1", "attempt_ordinal": 1}
    assert report.enqueued == (("RECONCILE", "k1"),)


def test_an_intent_row_that_cannot_be_quarantined_is_a_refusal_not_a_crash(
    monkeypatch: Any,
) -> None:
    """One bad row must not stop the boot. §24 is a sweep over every crashed row, and the honest
    outcome when the third of nine will not move is eight quarantines and one named refusal."""
    store, journal, batch, intent = opened("rank(close)")
    another_batch = batch_of("rank(volume)", batch_id="b2", key="k2")
    journal.record_intent(
        intent=intent_for(another_batch, key="k2", created_at="2026-08-29T10:30:00Z"),
        batch=another_batch,
        reserved_units=another_batch.size,
    )
    real = journal.mark_unknown

    def refuse(*args: Any, **fields: Any) -> Any:
        if fields.get("idempotency_key") == "k1":
            raise JournalStateError("no", reason_code="JOURNAL_STATE_MISMATCH")
        return real(*args, **fields)

    monkeypatch.setattr(journal, "mark_unknown", refuse)
    engine, _, jobs, _ = reconciler(journal)

    report = engine.startup_reconcile()

    assert report.intents_quarantined == ("k2",)
    assert ("k1", "JOURNAL_STATE_MISMATCH") in report.refusals
    assert report.clean is False, "a refusal is not a clean boot"
    assert journal.state("k1", 1) == "INTENT" and journal.state("k2", 1) == "UNKNOWN"


# -- §24 steps 4, 6 and 7: the parents, counted once --------------------------


def test_a_sent_row_is_polled_and_not_resent() -> None:
    """§32 case 159. A `SENT` row is a submission the platform acknowledged; the resumed work is a
    read. The payload carries the checkpoint because §18 lists "shorten a poll interval below the
    last `Retry-After`" under *nobody, ever*, and a crash is not an exception to it."""
    store, journal, batch, intent, parent_id = sent("rank(close)", "rank(open)")
    store.record_poll(
        parent_id=parent_id, poll_ordinal=1, observed_at=at(30), status="SIMULATING",
        retry_after_seconds=25, progress=0.5,
    )
    engine, _, jobs, _ = reconciler(journal)

    report = engine.startup_reconcile()

    assert report.sent_requeued == ("k1",)
    assert jobs.count("POLL_PARENT") == 1
    payload = jobs.payload("POLL_PARENT")
    assert payload["parent_id"] == parent_id and payload["poll_count"] == 1
    assert payload["last_retry_after"] == 25
    assert "SUBMIT_BATCH" not in jobs.kinds()


def test_the_journal_side_and_the_parent_side_do_not_queue_the_same_parent_twice() -> None:
    """Steps 4 and 6 overlap by construction — a `SENT` journal row and a non-terminal parent are
    usually the same submission seen twice — and one poll job per parent is what the platform's
    rate limit is counted in, so the overlap is resolved here rather than left for B4."""
    store, journal, batch, intent, parent_id = sent("rank(close)")
    engine, _, jobs, _ = reconciler(journal)

    report = engine.startup_reconcile()

    assert report.sent_requeued == ("k1",)
    assert report.parents_requeued == (), "step 6 saw it was already queued"
    assert jobs.count("POLL_PARENT") == 1
    assert [identifier for kind, identifier in report.enqueued if kind == "POLL_PARENT"] == [
        parent_id
    ]


def test_a_parent_with_no_journal_row_of_its_own_is_still_resumed() -> None:
    """Why step 6 exists at all rather than being step 4's `else`: the parent table is B7's own
    record of what is in flight, and a journal row that reached a terminal state while its parent
    kept simulating would otherwise leave a live parent nobody polls."""
    store, journal, batch, intent, parent_id, events = unknown()
    engine, _, jobs, _ = reconciler(journal)

    report = engine.startup_reconcile()

    assert report.sent_requeued == (), "the journal row is UNKNOWN, not SENT"
    assert report.parents_requeued == (parent_id,)
    assert set(jobs.kinds()) == {"RECONCILE", "POLL_PARENT"}


def test_a_sent_row_with_no_parent_row_is_surfaced_rather_than_guessed_at() -> None:
    """Not reachable through B7's own writes — `register_parent` writes both halves in one
    transaction — so it is reported. With no parent id there is nothing to poll, and the one thing
    that must not happen is reading "I cannot poll it" as "I should send it again".

    Written by SQL because there is no API for it, which is the point being made."""
    store, journal, batch, intent, parent_id = sent("rank(close)")
    with store.reading() as connection:
        connection.execute(
            "UPDATE sim_submission_journal SET parent_id=NULL WHERE idempotency_key=?", ("k1",)
        )
        connection.commit()
    engine, _, jobs, _ = reconciler(journal)

    report = engine.startup_reconcile()

    assert ("k1", "SENT_WITHOUT_PARENT_ROW") in report.refusals
    assert report.sent_requeued == ()
    assert report.clean is False
    assert "SUBMIT_BATCH" not in jobs.kinds()


# -- §24 step 7 / D-2: stale is a fresh look, never a failure -----------------


def test_a_parent_that_has_stopped_moving_is_looked_at_again_never_failed() -> None:
    """§32 case 161, D-2, §25. A parent that has not moved is not a parent that failed, and there
    is no timer that turns one into the other. The consequence is a poll and an event."""
    store, journal, batch, intent, parent_id = sent("rank(close)")
    store.record_poll(
        parent_id=parent_id, poll_ordinal=1, observed_at="2026-08-29T09:00:00Z",
        status="SIMULATING", retry_after_seconds=15, progress=0.25,
    )
    engine, _, jobs, events = reconciler(journal)

    report = engine.startup_reconcile(now="2026-08-29T10:00:00Z")

    assert report.stale_parents == (parent_id,)
    assert report.reservations_released == ()
    payload = events.payload("STALE_POLL_DETECTED")
    assert payload["parent_id"] == parent_id
    assert payload["stale_after_seconds"] == PARENT_PROGRESS_STALE_SECONDS
    assert payload["poll_count"] == 1
    assert journal.state("k1", 1) == "SENT", "no state moved because of a clock"


def test_staleness_is_detected_from_the_row_and_not_from_the_queue() -> None:
    """§32 case 162. B4's lease expiry says a *worker* stopped; `last_progress_at` standing still
    says the *platform* stopped telling us anything — which survives a healthy worker polling a
    parent that will never move again, the case a lease can never see. So a parent already queued
    is still reported stale, and a reconciler with no queue at all still detects it."""
    store, journal, batch, intent, parent_id = sent("rank(close)")
    store.record_poll(
        parent_id=parent_id, poll_ordinal=1, observed_at="2026-08-29T09:00:00Z",
        status="SIMULATING", retry_after_seconds=15, progress=0.25,
    )
    engine, _, jobs, _ = reconciler(journal)
    queueless, _, _, quiet = reconciler(journal, jobs=None)

    queued = engine.startup_reconcile(now="2026-08-29T10:00:00Z")
    reported = queueless.startup_reconcile(now="2026-08-29T10:00:00Z")

    assert queued.stale_parents == (parent_id,)
    assert jobs.count("POLL_PARENT") == 1, "reported once, polled once"
    assert reported.stale_parents == (parent_id,)
    assert "STALE_POLL_DETECTED" in quiet.names()


def test_a_parent_that_has_never_reported_progress_counts_as_stale() -> None:
    """A `NULL` `last_progress_at` is the crash-right-after-submit case: the parent was registered
    and never polled once. Treating `NULL` as "not stale yet" would make the parents nobody has
    ever looked at the only ones this step cannot see."""
    store, journal, batch, intent, parent_id = sent("rank(close)")
    engine, _, _, _ = reconciler(journal)

    report = engine.startup_reconcile()

    assert report.stale_parents == (parent_id,)
    assert store.parent(parent_id)["last_progress_at"] is None


def test_a_parent_still_reporting_progress_is_not_stale() -> None:
    """The other half, and the one that keeps the event meaningful: an event emitted for every
    parent on every boot is an event an operator learns to ignore."""
    store, journal, batch, intent, parent_id = sent("rank(close)")
    store.record_poll(
        parent_id=parent_id, poll_ordinal=1, observed_at="2026-08-29T09:59:00Z",
        status="SIMULATING", retry_after_seconds=15, progress=0.5,
    )
    engine, _, jobs, events = reconciler(journal)

    report = engine.startup_reconcile(now="2026-08-29T10:00:00Z")

    assert report.stale_parents == ()
    assert "STALE_POLL_DETECTED" not in events.names()


# -- stale_before: string in, string out --------------------------------------


@pytest.mark.parametrize(
    "now,seconds,expected",
    [
        ("2026-08-29T10:00:00Z", 900, "2026-08-29T09:45:00Z"),
        ("2026-08-29T10:00:00Z", 0, "2026-08-29T10:00:00Z"),
        ("2026-08-29T00:05:00Z", 900, "2026-08-28T23:50:00Z"),
        ("2026-01-01T00:00:00Z", 900, "2025-12-31T23:45:00Z"),
        ("2026-08-29", 900, "2026-08-28T23:45:00Z"),
    ],
    ids=["quarter-hour", "zero", "across-midnight", "across-a-year", "date-only"],
)
def test_the_stale_cutoff_shifts_back_by_the_window(
    now: str, seconds: int, expected: str
) -> None:
    """The comparison is a string comparison in SQL, so the shift has to produce the same format it
    was given — including the `Z`. A cutoff of `2026-08-29 09:45:00` (no `T`, no `Z`) sorts below
    every real row and would report every parent as stale.

    A date-only input is a real instant (midnight) rather than a broken clock, so it is shifted and
    normalised rather than handed back."""
    assert stale_before(now, seconds=seconds) == expected


@pytest.mark.parametrize("broken", ["", "yesterday", "10:00:00", "2026-13-40T99:99:99Z"])
def test_an_unparseable_now_finds_nothing_rather_than_everything(broken: str) -> None:
    """The safe direction for a broken clock. Returning the input unchanged means the cutoff is
    whatever nonsense was passed in and `last_progress_at >= cutoff` matches nothing useful; the
    alternative — a default like the epoch — would declare every parent in the account stale and
    re-poll all of them at once, which is §21's rate-limit incident."""
    assert stale_before(broken, seconds=900) == broken


def test_the_stale_window_is_the_profiles_and_is_configurable_per_reconciler() -> None:
    """U-15: 900 seconds is a capability fact and lives with the profile. The constructor argument
    exists so an operator can widen it during a platform incident without editing the profile that
    B5's accounting also reads."""
    store, journal, batch, intent, parent_id = sent("rank(close)")
    store.record_poll(
        parent_id=parent_id, poll_ordinal=1, observed_at="2026-08-29T09:50:00Z",
        status="SIMULATING", retry_after_seconds=15, progress=0.25,
    )
    default, _, _, _ = reconciler(journal)
    widened, _, _, _ = reconciler(journal, stale_after_seconds=7200)

    assert default.startup_reconcile(now="2026-08-29T10:00:00Z").stale_parents == ()
    assert widened.startup_reconcile(now="2026-08-29T10:00:00Z").stale_parents == ()
    tightened, _, _, _ = reconciler(journal, stale_after_seconds=60)
    assert tightened.startup_reconcile(now="2026-08-29T10:00:00Z").stale_parents == (parent_id,)


def packet(
    child_id: str,
    parent_id: str,
    *,
    alpha_id: str | None = "ALPHA-0",
    quota_cost: Any = 1,
    config_hash: str = "ch1",
    missing: tuple[str, ...] = (),
) -> EvidencePacket:
    """A real packet, so step 11's *passing* half is exercised honestly.

    `EvidencePacket` computes its own `packet_hash`, and the recomputation in step 11 rebuilds the
    hash material field by field out of SQL rows. Handing it a hand-written hash would test the
    comparison and nothing else; handing it a real one tests every coercion between a Python
    dataclass and five database tables.
    """
    return EvidencePacket(
        packet_id=f"pk-{child_id}",
        child_id=child_id,
        parent_id=parent_id,
        alpha_id=alpha_id,
        simulation_path=SimulationPath.REMOTE_API,
        quota_cost=quota_cost,
        promotion_eligible=alpha_id is not None,
        config_hash=config_hash,
        rule_bundle_hash="rb1",
        prereg_id="pre-1",
        record_sets=(
            RecordSetRef(
                name="coverage", title="Coverage",
                availability=RecordSetAvailability.NOT_FETCHED,
            ),
            RecordSetRef(
                name="pnl", title="PnL", availability=RecordSetAvailability.AVAILABLE
            ),
        ),
        facts={"sharpe": 1.5, "fitness": 1.1},
        derived={"fdr": 0.1},
        pnl_window_start="2015-01-02",
        pnl_window_end="2025-01-02",
        sample_count=2500,
        provenance=Provenance(
            entity_id="hv-1", created_at=T0, config_hash=config_hash, rule_bundle_hash="rb1"
        ),
        missing_evidence=missing,
    )


# -- §24 step 8: the fan-out resumes at the gap -------------------------------


def test_a_half_fetched_fanout_resumes_at_the_first_missing_child() -> None:
    """§24 step 8. The children are fetched sequentially because the platform serves them that way,
    so restarting the sequence spends nine reads to learn nothing — and skipping to the count leaves
    the gap unfetched for ever."""
    store, journal, batch, intent, parent_id = sent("rank(close)", "rank(open)", "rank(high)")
    terminal(store, parent_id, child_count=3)
    store_child(store, parent_id, 0)
    store_child(store, parent_id, 2)
    engine, _, jobs, _ = reconciler(journal)

    report = engine.startup_reconcile()

    assert report.children_requeued == (parent_id,)
    assert jobs.payload("FETCH_CHILD")["child_index"] == 1
    assert jobs.count("FETCH_CHILD") == 1, "one job; the fan-out walks on from there itself"


def test_a_parent_whose_children_are_all_stored_is_left_for_the_fanout_to_close() -> None:
    """`next_child_index` returns `None` and the step skips rather than writing. The fan-out's own
    completion write is what closes `fanout_state`; a startup that closed it would mark a parent
    fetched on the strength of a row count instead of the platform's own `children[]`."""
    store, journal, batch, intent, parent_id = sent("rank(close)", "rank(open)")
    terminal(store, parent_id, child_count=2)
    store_child(store, parent_id, 0)
    store_child(store, parent_id, 1)
    engine, _, jobs, _ = reconciler(journal)

    report = engine.startup_reconcile()

    assert report.children_requeued == ()
    assert jobs.count("FETCH_CHILD") == 0
    assert store.parent(parent_id)["fanout_state"] == "CHILDREN_PENDING", "still not closed by us"


def test_a_non_terminal_parent_is_not_fanned_out_yet() -> None:
    """U-13: a `children[]` array read from a running parent is not trustworthy, so the fan-out
    starts only once the parent is terminal. Step 6 polls it; step 8 leaves it alone."""
    store, journal, batch, intent, parent_id = sent("rank(close)", "rank(open)")
    engine, _, jobs, _ = reconciler(journal)

    report = engine.startup_reconcile()

    assert report.children_requeued == ()
    assert jobs.count("FETCH_CHILD") == 0
    assert jobs.count("POLL_PARENT") == 1


# -- §24 step 9: children with no evidence packet ------------------------------


def test_a_resolved_child_with_no_packet_gets_its_record_sets_refetched() -> None:
    """§24 step 9. The payload is the three identifiers `fetch(*, alpha_id, child_id, parent_id)`
    needs and nothing else — no url, and no alpha *expression*, which a record-set fetch has no
    use for (S-5)."""
    store, journal, batch, intent, parent_id = sent("rank(close)", "rank(open)")
    terminal(store, parent_id, child_count=2)
    store_child(store, parent_id, 0, alpha="ALPHA-A")
    store_child(store, parent_id, 1, alpha="ALPHA-B")
    engine, _, jobs, _ = reconciler(journal)

    report = engine.startup_reconcile()

    assert report.packets_requeued == ("SIM-CHILD-0", "SIM-CHILD-1")
    assert jobs.count("FETCH_RECORD_SETS") == 2
    assert jobs.payload("FETCH_RECORD_SETS") == {
        "child_id": "SIM-CHILD-0", "alpha_id": "ALPHA-A", "parent_id": parent_id,
    }


def test_a_child_that_already_has_a_packet_is_skipped() -> None:
    """The `LEFT JOIN`, and the reason step 9 is cheap enough to run on every boot: a store with a
    thousand finished children queues nothing."""
    store, journal, batch, intent, parent_id = sent("rank(close)", "rank(open)")
    terminal(store, parent_id, child_count=2)
    store_child(store, parent_id, 0, alpha="ALPHA-A")
    store_child(store, parent_id, 1, alpha="ALPHA-B")
    store.store_packet(
        packet=packet("SIM-CHILD-0", parent_id, alpha_id="ALPHA-A"), created_at=at(30)
    )
    engine, _, jobs, _ = reconciler(journal)

    report = engine.startup_reconcile()

    assert report.packets_requeued == ("SIM-CHILD-1",)
    assert jobs.count("FETCH_RECORD_SETS") == 1


def test_a_failed_child_with_no_alpha_id_is_not_queued_for_record_sets() -> None:
    """A child that failed has no record sets to fetch and never will, so the job would have no
    input and its only possible ending is a refusal. Its outcome is already in the attempt
    ledger, which is where a failure belongs."""
    store, journal, batch, intent, parent_id = sent("rank(close)", "rank(open)")
    terminal(store, parent_id, child_count=2)
    store_child(store, parent_id, 0, alpha=None, status="ERROR")
    store_child(store, parent_id, 1, alpha="ALPHA-B")
    engine, _, jobs, _ = reconciler(journal)

    report = engine.startup_reconcile()

    assert report.packets_requeued == ("SIM-CHILD-1",)


def terminal_hold(
    *, reservation_id: str = "res-1", key: str = "k1"
) -> tuple[Any, SubmissionJournal, Any, str]:
    """A terminal journal row that is still holding quota — §24 step 10's only input.

    Reached through `resolve(release_resources=False)` rather than by writing the row, because the
    state being recovered from is precisely a crash between the platform's terminal answer and
    B3's release: the journal moved and the reservation did not.
    """
    from core.simulation.multisim_client import parent_handle

    store, journal, batch, intent = opened("rank(close)", "rank(open)", key=key)
    with store.reading() as connection:
        connection.execute(
            "UPDATE sim_submission_journal SET reservation_id=? WHERE idempotency_key=?",
            (reservation_id, key),
        )
        connection.commit()
    parent_id = parent_handle(idempotency_key=key, attempt_ordinal=1)
    journal.mark_sent(
        intent=intent, parent_id=parent_id, progress_url=PROGRESS_URL, status="WAITING",
        batch_id=batch.batch_id, observed_at=T0, child_count=batch.size, http_status=201,
    )
    terminal(store, parent_id, child_count=batch.size)
    journal.resolve(
        idempotency_key=key, attempt_ordinal=1, reason_code="PARENT_TERMINAL",
        occurred_at=at(40), release_resources=False,
    )
    return store, journal, batch, parent_id


# -- §24 step 10: the only automatic release in B7 -----------------------------


def test_a_terminal_row_still_holding_quota_is_released_through_b3() -> None:
    """§32 case 163. The release is allowed here because the journal already says the attempt
    reached a state it is entitled to — the *proof* came from the platform, and this step only
    finishes a release a crash interrupted. Nothing about a timer or a guess enters into it."""
    store, journal, batch, parent_id = terminal_hold()
    release = Release()
    engine, _, _, _ = reconciler(journal, release=release)

    report = engine.startup_reconcile()

    assert report.reservations_released == ("k1",)
    assert release.seen == [("res-1", STALE_HOLD_RELEASED)]
    assert store.journal_row("k1", 1)["resources_held"] == 0
    assert journal.state("k1", 1) == "RESOLVED", "a self-edge, not a new state"
    assert report.clean is True


def test_b3_is_called_before_the_journal_row_is_marked_released() -> None:
    """The ordering that matters, asserted through the failure: if the journal were written first
    and B3 then refused, the row would say the units are free while the reservation was still
    live — and the next reader would reserve on top of a hold that never went away."""
    store, journal, batch, parent_id = terminal_hold()
    release = Release(failure=JournalStateError("b3 said no", reason_code="RELEASE_REFUSED"))
    engine, _, _, _ = reconciler(journal, release=release)

    report = engine.startup_reconcile()

    assert release.seen == [("res-1", STALE_HOLD_RELEASED)]
    assert ("k1", "RELEASE_REFUSED") in report.refusals
    assert report.reservations_released == ()
    assert store.journal_row("k1", 1)["resources_held"] == 1, "still held, honestly"
    assert report.clean is False


def test_a_hold_with_no_reservation_id_is_reported_rather_than_guessed_at() -> None:
    """There is no id to release, so there is nothing to do and something to say. Inventing one is
    unavailable and clearing the flag would tell B5's accounting the units are free while B3 still
    counts them — the disagreement §27's held-units figure exists to surface."""
    store, journal, batch, parent_id = terminal_hold(reservation_id="")
    release = Release()
    engine, _, _, _ = reconciler(journal, release=release)

    report = engine.startup_reconcile()

    assert ("k1", "TERMINAL_HOLD_WITHOUT_RESERVATION_ID") in report.refusals
    assert release.seen == []
    assert store.journal_row("k1", 1)["resources_held"] == 1


def test_a_reconciler_with_no_release_seam_reports_the_hold_and_keeps_it() -> None:
    """§24 supports being run to *see* the damage: with no B3 to call, the step still names every
    hold it would have released. A version that cleared the flag anyway would make a report-only
    boot the most destructive way to run the sweep."""
    store, journal, batch, parent_id = terminal_hold()
    engine, _, _, _ = reconciler(journal, release=None)

    report = engine.startup_reconcile()

    assert ("k1", STALE_HOLD_RELEASED) in report.refusals
    assert report.reservations_released == ()
    assert store.journal_row("k1", 1)["resources_held"] == 1


def test_a_row_that_is_not_terminal_is_never_released_however_old() -> None:
    """§32 case 163's other half: "released only on proven terminal". An `UNKNOWN` row is the
    definition of unproven, and `transition_journal` refuses the release on the way into `UNKNOWN`
    for the same reason — §20.1's asymmetry, priced in duplicate alphas."""
    store, journal, batch, intent, parent_id, events = unknown()
    release = Release()
    engine, _, _, _ = reconciler(journal, release=release)

    report = engine.startup_reconcile(now="2027-08-29T10:00:00Z")

    assert report.reservations_released == ()
    assert release.seen == []
    assert store.journal_row("k1", 1)["resources_held"] == 1
    assert engine.quarantine.holding_resources(), "still on the held-units list, a year later"


# -- §24 step 11: rehash, report, and never rewrite ----------------------------


def with_hash(store: Any, reader: str, column: str, value: str) -> Any:
    """The real sample with one hash replaced, for the mismatch arms.

    `sim_batch` is append-only and `ev_packet` is immutable by trigger — deliberately, so that a
    stored citation cannot be edited by SQL — which means the only way to reach the mismatch
    branch is to hand the step a row that disagrees. Everything downstream of that row is real:
    the recomputation, the comparison, the event, the refusal and the quarantine.
    """
    rows = tuple({**row, column: value} for row in getattr(store, reader)(limit=100))
    return lambda *, limit: rows[: int(limit)]


def hashed_world() -> tuple[Any, SubmissionJournal, Any, str]:
    """One stored batch and one stored packet, both hashed by the code that owns the hash."""
    store, journal, batch, intent, parent_id = sent("rank(close)", "rank(open)")
    terminal(store, parent_id, child_count=2)
    store_child(store, parent_id, 0, alpha="ALPHA-A")
    store.store_packet(
        packet=packet("SIM-CHILD-0", parent_id, alpha_id="ALPHA-A"), created_at=at(30)
    )
    return store, journal, batch, parent_id


def test_a_real_batch_and_a_real_packet_both_recompute_to_their_stored_hashes() -> None:
    """The honest half of step 11, and the one that keeps the rest of it meaningful. The packet
    round trip goes through five tables and coerces `promotion_eligible` back to a `bool`, the
    record sets back to `(name, availability)` pairs and the JSON blobs back to mappings — so a
    pass here is a real statement that the stored citation is reproducible from the store."""
    store, journal, batch, parent_id = hashed_world()
    engine, _, _, events = reconciler(journal)

    report = engine.startup_reconcile()

    assert report.determinism_checked == 2
    assert report.determinism_violations == ()
    assert "DETERMINISM_VIOLATION" not in events.names()
    assert report.clean is True


def test_a_batch_hash_that_no_longer_recomputes_is_reported_and_left_alone(
    monkeypatch: Any,
) -> None:
    """§32 case 157, F-26. The stored value is the one every citation cited, so the fact worth
    keeping is the disagreement — overwriting the column would retro-fit history to whatever the
    code does today, which is the one outcome that makes a hash worthless as a citation."""
    store, journal, batch, parent_id = hashed_world()
    engine, _, _, events = reconciler(journal)
    monkeypatch.setattr(
        store, "sampled_batches", with_hash(store, "sampled_batches", "batch_hash", "0" * 64)
    )

    report = engine.startup_reconcile()

    assert report.determinism_violations == (batch.batch_id,)
    assert ("b1", "DETERMINISM_VIOLATION") in report.refusals
    assert report.clean is False
    assert store.batch("b1")["batch_hash"] == batch.batch_hash, "the stored hash is untouched"


def test_a_mismatched_batch_quarantines_the_attempt_that_submitted_it() -> None:
    """§24 step 11's "quarantine the artefact", mapped onto the only quarantine B7 has. A
    `batch_hash` that no longer recomputes means the batch this attempt submitted is not the batch
    we think it submitted — which is precisely an unknown outcome, and a held reservation."""
    store, journal, batch, parent_id = hashed_world()
    engine, _, jobs, events = reconciler(journal)
    engine_store = engine.store
    engine_store.sampled_batches = with_hash(  # type: ignore[method-assign]
        store, "sampled_batches", "batch_hash", "0" * 64
    )

    report = engine.startup_reconcile()

    assert journal.state("k1", 1) == "UNKNOWN"
    assert engine.quarantine.describe("k1")["reason_code"] == "DETERMINISM_VIOLATION"
    assert report.determinism_violations == ("b1",)


def test_a_settled_attempt_is_not_reopened_to_record_a_hashing_problem(
    monkeypatch: Any,
) -> None:
    """There is no edge out of `RESOLVED`, and inventing one would rewrite a settled history. The
    event and the refusal carry the finding instead — which is the whole point of reporting rather
    than repairing."""
    store, journal, batch, parent_id = terminal_hold()
    engine, _, _, events = reconciler(journal, release=Release())
    monkeypatch.setattr(
        store, "sampled_batches", with_hash(store, "sampled_batches", "batch_hash", "0" * 64)
    )

    report = engine.startup_reconcile()

    assert journal.state("k1", 1) == "RESOLVED"
    assert report.determinism_violations == ("b1",)
    assert events.count("DETERMINISM_VIOLATION") == 1


def test_the_violation_event_carries_fingerprints_and_not_hashes(monkeypatch: Any) -> None:
    """I7, §26. Six characters are enough to tell two runs apart in a log and to match an event to
    a row, and the full stored hash — the citation an operator may be about to look up — stays out
    of the event stream."""
    store, journal, batch, parent_id = hashed_world()
    engine, _, _, events = reconciler(journal)
    monkeypatch.setattr(
        store, "sampled_batches", with_hash(store, "sampled_batches", "batch_hash", "0" * 64)
    )

    engine.startup_reconcile()

    payload = events.payload("DETERMINISM_VIOLATION")
    assert payload["artefact"] == "sim_batch" and payload["identifier"] == "b1"
    assert payload["stored_fp6"] == fp6("0" * 64)
    assert payload["recomputed_fp6"] == fp6(batch.batch_hash)
    assert batch.batch_hash not in repr(payload) and "0" * 64 not in repr(payload)


def test_a_packet_hash_that_no_longer_recomputes_is_reported_and_never_raised(
    monkeypatch: Any,
) -> None:
    """The recomputation reassembles the hash material out of five tables, and that round trip has
    two documented lossy edges. So the honest claim is "these two hashes differ", not "this packet
    is corrupt" — the boot reports it and keeps going."""
    store, journal, batch, parent_id = hashed_world()
    engine, _, _, events = reconciler(journal)
    monkeypatch.setattr(
        store, "sampled_packets", with_hash(store, "sampled_packets", "packet_hash", "f" * 64)
    )

    report = engine.startup_reconcile()

    assert report.determinism_violations == ("pk-SIM-CHILD-0",)
    assert events.payload("DETERMINISM_VIOLATION")["artefact"] == "ev_packet"
    assert ("pk-SIM-CHILD-0", "DETERMINISM_VIOLATION") in report.refusals
    assert report.clean is False


def test_a_packet_violation_does_not_reopen_the_attempt_that_produced_it() -> None:
    """Unlike a batch mismatch, a packet mismatch says nothing about whether the submission
    happened. §5 owns the packet; the journal row is not evidence either way, so it is left alone
    and the finding travels as a refusal."""
    store, journal, batch, parent_id = hashed_world()
    engine, _, jobs, _ = reconciler(journal)
    store.sampled_packets = with_hash(  # type: ignore[method-assign]
        store, "sampled_packets", "packet_hash", "f" * 64
    )

    report = engine.startup_reconcile()

    assert journal.state("k1", 1) == "SENT"
    assert engine.quarantine.describe("k1")["quarantined"] is False
    assert report.determinism_violations == ("pk-SIM-CHILD-0",)


def test_record_sets_stored_out_of_name_order_are_the_documented_lossy_edge() -> None:
    """`ev_record_set` reads back ordered by `set_name`, so a packet whose refs were *not* sorted
    cannot recompute — and this is why `packet_builder` emits them sorted. Written down as a test
    because the alternative is discovering it as a mystery violation on a real boot."""
    store, journal, batch, intent, parent_id = sent("rank(close)", "rank(open)")
    terminal(store, parent_id, child_count=2)
    store_child(store, parent_id, 0, alpha="ALPHA-A")
    unsorted = packet("SIM-CHILD-0", parent_id, alpha_id="ALPHA-A")
    unsorted = replace(
        unsorted, record_sets=tuple(reversed(unsorted.record_sets)), packet_hash=""
    )
    store.store_packet(packet=unsorted, created_at=at(30))
    engine, _, _, _ = reconciler(journal)

    report = engine.startup_reconcile()

    assert report.determinism_violations == ("pk-SIM-CHILD-0",)
    assert tuple(ref.name for ref in packet("SIM-CHILD-0", parent_id).record_sets) == (
        "coverage", "pnl",
    )


def test_the_sample_size_bounds_the_work_rather_than_the_table() -> None:
    """§24 step 11 is a *sample*: a boot with ten thousand packets must not read ten thousand
    packets. The bound is passed through to both readers, so a small sample sees a small number."""
    store, journal, batch, parent_id = hashed_world()
    seen: list[int] = []
    real = store.sampled_packets

    def counted(*, limit: int) -> Any:
        seen.append(int(limit))
        return real(limit=limit)

    store.sampled_packets = counted  # type: ignore[method-assign]
    engine, _, _, _ = reconciler(journal, determinism_sample=3)

    report = engine.startup_reconcile()

    assert seen == [3]
    assert report.determinism_checked == 2


# -- §24 step 12: there is no event replay ------------------------------------


def test_the_boot_replays_no_events_because_state_is_read_from_tables() -> None:
    """§24 step 12. Every earlier step queries a table; none of them walks an event log. So
    `events_replayed` is zero by construction rather than by policy, and the field exists to say
    so out loud in the report an operator reads."""
    store, journal, batch, intent, parent_id, events = unknown()
    engine, _, _, _ = reconciler(journal, progress(status="COMPLETE"))

    report = engine.startup_reconcile()

    assert report.events_replayed == 0


def test_the_module_has_no_replay_vocabulary_either() -> None:
    """The companion to the zero: a module that grew a `replay_events` helper would still report
    zero from a step that no longer did nothing. This test fails when the *capability* appears,
    which is a year before the number would."""
    allowed = {"events_replayed"}
    for word in ("replay", "rehydrate", "event_log", "read_events", "apply_event"):
        offenders = {name for name in CODE_NAMES if word in name.lower()} - allowed
        assert not offenders, (word, offenders)


# -- the shape of the report itself -------------------------------------------


def test_a_boot_with_nothing_outstanding_is_clean_and_silent() -> None:
    """The common case, and the one worth pinning: an empty store produces a report whose every
    work list is an empty tuple, with no refusals and nothing enqueued. A boot that queued work out
    of an empty store would be queueing work out of nothing."""
    store = SimStore()
    journal = SubmissionJournal(store)
    engine, gateway, jobs, events = reconciler(journal)

    report = engine.startup_reconcile()

    assert report.clean is True
    assert report.foreign_keys_on and report.schema_verified
    assert report.enqueued == ()
    assert jobs.seen == []
    assert report.refusals == ()
    assert (report.intents_quarantined, report.sent_requeued, report.unknown_enqueued) == ((), (), ())


def test_a_report_only_boot_still_names_every_piece_of_outstanding_work() -> None:
    """`enqueue=None` is the shape §24 supports for looking before acting: an operator wants the
    work list without the work starting. `enqueued` is filled either way — it is the report's
    record of what *would* run — so the preview and the wired boot must name the same work in the
    same order, or the preview is not a preview of anything."""
    store, journal, batch, intent, parent_id, events = unknown()
    previewing, _, _, _ = reconciler(journal, progress(status="WAITING"), jobs=None)

    preview = previewing.startup_reconcile()

    assert preview.unknown_enqueued == ("k1",)
    assert preview.enqueued == (("RECONCILE", "k1"), ("POLL_PARENT", parent_id))
    store2, journal2, _, _, _, _ = unknown()
    wired, _, jobs, _ = reconciler(journal2, progress(status="WAITING"))
    live = wired.startup_reconcile()
    assert live.unknown_enqueued == preview.unknown_enqueued
    assert live.enqueued == preview.enqueued
    assert jobs.kinds() == ["RECONCILE", "POLL_PARENT"]


def test_the_counters_and_the_enqueued_list_agree_across_every_step() -> None:
    """`enqueued` is what an operator scans; the per-step lists are what a dashboard graphs. A boot
    in which they disagreed would make one of the two a lie, and there is no way to tell which."""
    store, journal, batch, intent, parent_id = sent("rank(close)", "rank(open)")
    terminal(store, parent_id, child_count=2)
    engine, _, jobs, _ = reconciler(journal)

    report = engine.startup_reconcile()

    assert report.sent_requeued == ("k1",)
    assert report.children_requeued == (parent_id,)
    assert report.enqueued == (("POLL_PARENT", parent_id), ("FETCH_CHILD", parent_id))
    assert [kind for kind, _ in report.enqueued] == jobs.kinds()


def test_the_boot_never_touches_the_platform_at_all() -> None:
    """§32 case 160's read-side twin. Every one of the twelve steps is a table query and an
    enqueue; the gateway is held for the *sweep*. A boot that read the platform would turn a
    restart into a burst of traffic proportional to the outstanding work."""
    store, journal, batch, intent, parent_id, events = unknown()
    terminal(store, parent_id, child_count=2)
    store_child(store, parent_id, 0, alpha="ALPHA-A")
    engine, gateway, jobs, _ = reconciler(journal, progress(status="COMPLETE"))

    engine.startup_reconcile()

    assert gateway.progress_reads == []
    assert gateway.simulation_reads == [] and gateway.alpha_reads == []
    assert gateway.record_set_reads == [] and gateway.index_reads == []


# -- §32 case 164: the backoff a restart resumes from lives in B7's own rows ---


def test_a_resumed_poll_carries_the_backoff_the_platform_last_asked_for() -> None:
    """§32 case 164. `Retry-After` is mandatory (U-2) and a restart is not an excuse to forget it:
    the parent row keeps `poll_count` and `last_retry_after`, and the resumed job carries both, so
    the poller continues the backoff instead of restarting the ramp at zero."""
    store, journal, batch, intent, parent_id = sent("rank(close)", "rank(open)")
    store.record_poll(
        parent_id=parent_id, poll_ordinal=1, status="WAITING", observed_at=at(20),
        retry_after_seconds=45, http_status=200, progress=0.4,
    )
    engine, _, jobs, _ = reconciler(journal)

    engine.startup_reconcile()

    payload = jobs.payload("POLL_PARENT")
    assert payload["last_retry_after"] == 45
    assert payload["poll_count"] == store.parent(parent_id)["poll_count"]


def test_the_resumed_poll_payload_carries_no_url_of_any_kind() -> None:
    """S-4. The poller re-reads `progress_url` from the row it owns; a job payload carrying the url
    would put a platform endpoint into B4's queue table, where it would be logged, retried and
    eventually printed. `parent_id` is the whole handle."""
    store, journal, batch, intent, parent_id = sent("rank(close)", "rank(open)")
    engine, _, jobs, _ = reconciler(journal)

    engine.startup_reconcile()

    payload = jobs.payload("POLL_PARENT")
    assert payload["parent_id"] == parent_id
    assert PROGRESS_URL not in repr(payload)
    assert not any("url" in key.lower() for key in payload)


# -- the security rules, read off the module and off the whole transcript ------


def test_no_http_library_is_named_anywhere_in_the_module() -> None:
    """S-1. The reconciler holds a gateway and calls four read methods on it. A module that could
    reach the network directly would make every "B7 never submits" test in this file an argument
    about intent rather than a statement about capability."""
    for library in ("requests", "httpx", "urllib", "aiohttp", "http.client", "socket", "urlopen"):
        assert library not in SOURCE, library
    for node in ast.walk(TREE):
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = [node.module or ""]
        else:
            continue
        for name in names:
            root = name.split(".")[0]
            assert root not in {"requests", "httpx", "urllib", "aiohttp", "socket", "ssl"}, name


def test_no_credential_vocabulary_appears_in_the_module() -> None:
    """S-2 and §19 rule 3. Nothing in B7 authenticates, so nothing in B7 needs a word for a
    secret. The gateway arrives already authenticated and B7 never asks how."""
    for word in (
        "password", "passwd", "token", "secret", "api_key", "apikey", "credential",
        "authorization", "cookie", "biometric", ".env", "brain_", "os.environ", "getenv",
    ):
        assert word not in SOURCE.lower(), word


def test_the_module_never_builds_or_parses_a_url() -> None:
    """S-4. `progress_url` is a string the platform gave us, stored verbatim and handed back
    verbatim. A join, a template or a parse would be B7 deciding what the platform's addresses look
    like — which is exactly the assumption that breaks silently when the platform changes."""
    for tool in ("urljoin", "urlparse", "quote", "unquote", "urlencode", "https://", "http://"):
        assert tool not in SOURCE, tool
    for node in ast.walk(TREE):
        if isinstance(node, ast.JoinedStr):
            rendered = "".join(
                part.value for part in node.values
                if isinstance(part, ast.Constant) and isinstance(part.value, str)
            )
            assert "//" not in rendered and "/simulations" not in rendered, rendered


def test_not_one_event_or_job_in_a_full_run_carries_the_progress_url() -> None:
    """§19 rule 6, asserted over the whole transcript rather than one payload at a time. The url is
    read once, from the row that owns it, and never travels: a boot and a sweep that touch every
    step must leave no copy of it in an event, a refusal or a queued job."""
    store, journal, batch, intent, parent_id, events = unknown()
    terminal(store, parent_id, child_count=2)
    store_child(store, parent_id, 0, alpha="ALPHA-A")
    engine, gateway, jobs, _ = reconciler(
        journal, progress(status="COMPLETE"), events=events, release=Release()
    )

    report = engine.startup_reconcile()
    outcomes = engine.reconcile()

    assert gateway.progress_reads == [PROGRESS_URL]
    transcript = repr(events.seen) + repr(jobs.seen) + repr(report) + repr(outcomes)
    assert PROGRESS_URL not in transcript
    assert "worldquantbrain" not in transcript and "http" not in transcript


# APPEND-MARKER
