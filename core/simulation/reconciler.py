"""Reconciliation: the only thing a crash is allowed to cause is a read (§9.10, §24).

Impure — it reads the platform through the gateway seam and it writes. No HTTP library
(S-1), no URL construction (S-4): the one url this module touches is the `progress_url` the
platform gave us, read straight out of the journal row and handed back unparsed.

Two entry points, one rule.

:meth:`Reconciler.reconcile` is §9.10: for every `UNKNOWN` intent, attempt a definitive read
and write a `sim_reconciliation_attempt` row whatever the read concluded. It never resubmits,
never releases quota on an inconclusive read, and never resolves a quarantine by assumption.
The absence of those three is not a set of guards to find — there is no POST seam on this
object, `release` is reachable only through `Quarantine.record` with `conclusive=True`, and
the only ``resolved_state`` this module ever passes comes from something the platform said.

:meth:`Reconciler.startup_reconcile` is §24's twelve steps in order, before B7 accepts new
work. **B7 resumes; it does not restart.** B6's opposite stance is right for B6 — its work is
CPU that is cheap to redo — and wrong here, where the work is quota that cannot be recovered.

The rule underneath all of it: *a crash never causes a POST.* Every recovery path in this
file leads to a read (poll, fetch, reconcile) or to a quarantine. Step 3 is where that costs
something: an `INTENT` row is a batch we may or may not have sent, and the tempting move —
"no parent row, so the POST never landed, so send it" — is the one that creates a duplicate
alpha in an account where correlation is a scoring input and deletion does not exist. So an
`INTENT` becomes an `UNKNOWN` and a human decides.

**The definitive-read ladder**, in the order this module tries it, and the reason there is no
fifth rung:

1. A `progress_url` on the journal row → :meth:`PlatformGateway.read_progress`. Only a row
   that passed through `SENT` has one, which is exactly §30.3's "we do hold a `progress_url`
   from a partial 201 read". A `404` here is the one eager conclusion in B7 (F-10): the
   platform contradicting itself about a simulation it named.
2. A `platform_parent_id` on the parent row → :meth:`PlatformGateway.read_simulation`.
   `GET /simulations/<id>` is documented (`2.md:4858`), and the id is the platform's own,
   never one we built.
3. A stored child with an `alpha_id` → :meth:`PlatformGateway.read_alpha`. `GET /alphas/<id>`
   is documented (`2.md:4912`). This is the `ALPHA_LOOKUP` kind, and it reaches the case
   where children were written before the crash and the journal was left behind.
4. Nothing held → inconclusive, and the quarantine stays open for a human.

§30.2 sketches a fifth rung: "look up alphas by the 6 recomputed correlation ids" for an
attempt that never got a parent id. That needs an alpha *search* — a way to ask the platform
"which alphas match these settings?" — and the only alpha read in the documentation is
`GET /alphas/<alpha id>` by id (`2.md:4903-4912`). §29 permits documented endpoints only, and
§1.4's rule for an unresolved capability is that the code path refuses rather than guesses. So
rung 4 records `NO_DEFINITIVE_READ_AVAILABLE` and holds. That is a real functional gap, not a
shortcut: an attempt whose POST outcome was never observed and which left no id behind can
only be closed by a named human, and `B7_RESULTS.md` records it as an open contract question
rather than a defect to paper over.

Reading an in-flight simulation *is* a conclusion. If the platform answers about it at all,
the submission landed, and §8.1's `UNKNOWN ──definitive read──► RESOLVED` is the edge for
that. It resolves to `RESOLVED` while the parent is still `SIMULATING`, exactly as §30.2's
second reconcile does, and polling continues from the parent row — the hold existed for *not
knowing*, and we now know.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Mapping

from ..worldquant.capability_profile import PARENT_PROGRESS_STALE_SECONDS
from . import status_map
from .classify import AUTH_STATUSES, classify_poll_404
from .contracts import (
    PACKET_HASHED_FIELDS,
    UNKNOWN_QUOTA,
    Classification,
    PlatformGateway,
    PlatformResponse,
    ReconciliationOutcome,
    is_terminal_journal_state,
)
from .determinism import batch_hash as recompute_batch_hash
from .determinism import digest, fp6, matches
from .errors import (
    AuthRequired,
    ForeignKeysDisabled,
    JournalMissing,
    JournalStateError,
    SimulationError,
)
from .sim_store import SimStore
from .submission_journal import SubmissionJournal
from .unknown_state import Quarantine

#: B6's event seam, unchanged.
EventSink = Callable[[str, Mapping[str, Any]], None]

#: The job seam. `(kind, payload)` and nothing else: B7 must not import B4's `JobStore`, both
#: because §23.2 forbids widening this module's write surface and because a `JobStore` handed
#: in here would bring `quartermaster=` with it — a submission path into a module whose whole
#: purpose is that a crash cannot cause one. `jobs.py` supplies the adapter.
EnqueueSink = Callable[[str, Mapping[str, Any]], None]

#: The B3 release seam for §24 step 10. Narrow for the same reason: releasing a reservation is
#: B3's write, and B7's part is to say which one and why.
ReleaseSink = Callable[[str, str], None]

#: Documented body keys (`2.md:4884`). Read by name, never by position.
STATUS_KEY = "status"
PROGRESS_KEY = "progress"
PLATFORM_ID_KEY = "id"

#: The status F-10 turns on, and on nothing else. A `410` is not this case.
NOT_FOUND = 404

#: How many stored artefacts step 11 rehashes. A sample rather than a sweep because startup
#: blocks on it and a determinism violation is a systematic fault: if the hash function moved,
#: the first few rows say so as clearly as all of them.
DETERMINISM_SAMPLE = 5

#: Reason codes this module writes. Named because §26 makes them the operator's vocabulary and
#: a typo in a string literal is a reason code that never appears in a search.
INTENT_UNRESOLVED = "CRASH_INTENT_UNRESOLVED"
NO_READ_AVAILABLE = "NO_DEFINITIVE_READ_AVAILABLE"
READ_FAILED = "RECONCILE_READ_FAILED"
QUARANTINE_MISSING_REPAIRED = "QUARANTINE_REOPENED_AFTER_CRASH"
STALE_HOLD_RELEASED = "HOLD_NOT_NEEDED_JOURNAL_TERMINAL"

#: Rung 1's two conclusions. The `404` is F-10 — the platform denying a url it issued — and it
#: is the only negative conclusion in this module.
PROGRESS_404 = "PROGRESS_404_ON_HELD_URL"
PROGRESS_CONFIRMS = "PROGRESS_READ_CONFIRMS_SUBMISSION"

#: Rung 2 and rung 3's positive conclusions, and their deliberately *non*-conclusions. A `404`
#: from `GET /simulations/<id>` or `GET /alphas/<id>` is not the same fact as a `404` on a held
#: `progress_url`: those ids may be un-addressable that way, or scoped to something we are not
#: asking as, and §30.3 grants the eager reading to the held url alone. S-14 takes the
#: conservative branch and the quarantine stays open.
SIMULATION_CONFIRMS = "SIMULATION_READ_CONFIRMS_SUBMISSION"
SIMULATION_404_OPEN = "SIMULATION_404_NOT_DEFINITIVE"
ALPHA_CONFIRMS = "ALPHA_READ_CONFIRMS_SUBMISSION"
ALPHA_404_OPEN = "ALPHA_404_NOT_DEFINITIVE"

#: §19 rule 7: an expired session is B2's problem. It becomes a hold and a surfaced event, and
#: the attempt row says the read never happened rather than saying the platform said nothing.
AUTH_HOLD = "RECONCILE_AUTH_REQUIRED"


def stale_before(now: str, *, seconds: int) -> str:
    """The timestamp ``seconds`` before ``now``, for §24 step 7's comparison.

    A string in, a string out, because `sim_parent.last_progress_at` is compared as text and a
    helper that returned a `datetime` would invite a caller to compare the two kinds. ISO-8601
    in one zone sorts lexicographically, which is why B7 stores timestamps that way.

    A `now` this cannot parse returns itself unchanged. That makes the staleness sweep find
    nothing rather than find everything: a malformed clock reading is not evidence that every
    parent is stranded, and re-polling every parent in the database on the strength of one is
    a self-inflicted load spike.
    """
    text = str(now)
    try:
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return text
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    shifted = moment - timedelta(seconds=int(seconds))
    rendered = shifted.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    return rendered


@dataclass(frozen=True)
class StartupReport:
    """What §24's twelve steps found and did, as data rather than as log lines.

    Every field is a count or a tuple of ids, so a test can assert the sweep did the work and
    an operator can read the boot without grepping. `refusals` is the field that matters at a
    review: it names the things this module declined to fix automatically, and an empty tuple
    is an assertion that there were none.
    """

    foreign_keys_on: bool = False
    schema_verified: bool = False
    intents_quarantined: tuple[str, ...] = ()
    sent_requeued: tuple[str, ...] = ()
    unknown_enqueued: tuple[str, ...] = ()
    quarantines_repaired: tuple[str, ...] = ()
    parents_requeued: tuple[str, ...] = ()
    stale_parents: tuple[str, ...] = ()
    children_requeued: tuple[str, ...] = ()
    packets_requeued: tuple[str, ...] = ()
    reservations_released: tuple[str, ...] = ()
    determinism_checked: int = 0
    determinism_violations: tuple[str, ...] = ()
    refusals: tuple[tuple[str, str], ...] = ()
    events_replayed: int = 0
    enqueued: tuple[tuple[str, str], ...] = field(default_factory=tuple)

    @property
    def clean(self) -> bool:
        """Whether startup found nothing that needs a human.

        `determinism_violations` and `refusals` are the two that do. A quarantined `INTENT` is
        *also* a human decision, but it is a recorded one on a work list, which is the designed
        outcome of step 3 rather than a surprise.
        """
        return not self.determinism_violations and not self.refusals


class Reconciler:
    """§9.10's reconciler and §24's startup sweep over one store.

    Takes the gateway and a `Quarantine`, for the reason :class:`ParentPoller` does: a
    `Quarantine` already holds the journal and the journal already holds the store, so one
    argument removes the chance of being handed a journal over a different database than the
    parent rows this module reads.

    The clock is injected because every timestamp in B7 is an argument — a reconciliation run
    has to be replayable, and `attempt_id_for` folds `observed_at` into the row id.

    `enqueue` and `release` are optional and independently so. A `Reconciler` with neither is
    a read-and-record object a test can drive with no queue and no B3 at all; the steps that
    would have used them report their work list instead of silently doing nothing.
    """

    def __init__(
        self,
        gateway: PlatformGateway,
        quarantine: Quarantine,
        *,
        clock: Callable[[], str],
        on_event: EventSink | None = None,
        enqueue: EnqueueSink | None = None,
        release: ReleaseSink | None = None,
        stale_after_seconds: int = PARENT_PROGRESS_STALE_SECONDS,
        determinism_sample: int = DETERMINISM_SAMPLE,
    ) -> None:
        self._gateway = gateway
        self._quarantine = quarantine
        self._journal: SubmissionJournal = quarantine.journal
        self._store: SimStore = quarantine.store
        self._clock = clock
        self._on_event = on_event
        self._enqueue = enqueue
        self._release = release
        self._stale_after_seconds = int(stale_after_seconds)
        self._determinism_sample = int(determinism_sample)

    @property
    def store(self) -> SimStore:
        """The store being reconciled, for the reads a caller is entitled to make."""
        return self._store

    @property
    def journal(self) -> SubmissionJournal:
        """The journal this reconciler resolves through."""
        return self._journal

    @property
    def quarantine(self) -> Quarantine:
        """The quarantine this reconciler records through.

        Exposed for the same reason as :attr:`store` and :attr:`journal`: §15's unknown view is
        `Quarantine.describe`, and a caller holding a reconciler should read that rather than
        build a second `Quarantine` over the same store and hope the two agree.
        """
        return self._quarantine

    def _emit(self, name: str, payload: Mapping[str, Any]) -> None:
        if self._on_event is not None:
            self._on_event(name, dict(payload))

    def _queue(self, kind: str, payload: Mapping[str, Any]) -> bool:
        """Hand a job to the queue, or report that there is nowhere to hand it.

        Returns whether it was enqueued, and the caller records the id either way: §24's steps
        are a work list first and an action second, and a startup that could not reach the
        queue should still be able to say what it would have done.
        """
        if self._enqueue is None:
            return False
        self._enqueue(kind, dict(payload))
        return True

    # -- §9.10: one UNKNOWN at a time ----------------------------------------

    def reconcile(
        self, *, journal: SubmissionJournal | None = None, now: str | None = None
    ) -> tuple[ReconciliationOutcome, ...]:
        """§9.10: attempt a definitive read for every `UNKNOWN` attempt, in age order.

        ``journal`` is §9.10's documented argument and is accepted for that reason, but it must
        be the journal this reconciler was built over. A caller that could pass a *different*
        journal would be sweeping one database's `UNKNOWN` rows while resolving another's, and
        the resolution would land on whichever attempt happened to share an `idempotency_key` —
        so a mismatch is a refusal rather than a silent choice of one.

        One row's failure does not end the sweep. Every attempt writes its own row in its own
        transaction, so the honest behaviour when the third of nine reads dies is eight recorded
        observations and one refusal, not one recorded observation and a lost sweep.
        """
        source = self._journal if journal is None else journal
        if source is not self._journal:
            raise JournalStateError(
                "reconcile over a different journal than the quarantine holds",
                reason_code="JOURNAL_IDENTITY_MISMATCH",
            )
        outcomes: list[ReconciliationOutcome] = []
        for row in source.unknown_attempts():
            outcomes.append(
                self.reconcile_one(
                    idempotency_key=str(row["idempotency_key"]),
                    attempt_ordinal=int(row["attempt_ordinal"] or 1),
                    now=now,
                )
            )
        return tuple(outcomes)

    def reconcile_one(
        self,
        *,
        idempotency_key: str,
        attempt_ordinal: int | None = None,
        now: str | None = None,
    ) -> ReconciliationOutcome:
        """One definitive-read attempt for one attempt. The `RECONCILE` job's body.

        Records the outcome through :meth:`Quarantine.record` whatever it concluded — that call
        is what writes the `sim_reconciliation_attempt` row §9.10 requires, and routing the
        inconclusive arms through it too is why an unresolved quarantine can say *how many times*
        it was looked at.

        An attempt that is no longer `UNKNOWN` returns an inconclusive outcome and writes
        nothing. `RECONCILE` is a B4 job and B4 jobs are re-run; a second run against an attempt
        a first run resolved has nothing to observe, and an attempt row against a closed
        quarantine would inflate `attempt_count` with a read that never happened.
        """
        observed_at = str(now or self._clock())
        row = self._journal_row(idempotency_key, attempt_ordinal)
        state = str(row["state"])
        if state != "UNKNOWN":
            return ReconciliationOutcome(
                idempotency_key=idempotency_key,
                attempt_id="",
                reason_code="JOURNAL_NOT_UNKNOWN",
                observed_at=observed_at,
            )
        self._ensure_quarantine(row=row, observed_at=observed_at)
        outcome = self._read_ladder(row=row, observed_at=observed_at)
        self._quarantine.record(outcome)
        if outcome.conclusive and outcome.resolved_state == "RESOLVED":
            self._resume_after_resolution(row=row)
        return outcome

    def _journal_row(
        self, idempotency_key: str, attempt_ordinal: int | None
    ) -> Mapping[str, Any]:
        """The journal row, by ordinal or by whichever one is live.

        ``attempt_ordinal=None`` is resolved by *reading*, never by defaulting to `1`: §18 allows
        a second attempt under the same key, and a default would name the first one — resolving
        the wrong ordinal releases a reservation that belongs to a live attempt.

        Two reads, in order of specificity. The quarantine is asked first because it names the
        attempt this reconcile is *for*; `sim_journal_open` is asked second because it names the
        one still in flight. Both are facts on disk. When neither exists there is nothing to
        reconcile and no honest way to pick, so the call refuses.
        """
        ordinal = attempt_ordinal
        if ordinal is None:
            quarantined = self._store.quarantine(idempotency_key)
            if quarantined is None:
                quarantined = self._store.open_attempt(idempotency_key)
            if quarantined is None:
                raise JournalMissing(
                    "no quarantine and no open attempt to take the ordinal from",
                    reason_code="ATTEMPT_ORDINAL_UNRESOLVED",
                    idempotency_key=str(idempotency_key),
                )
            ordinal = int(quarantined["attempt_ordinal"] or 1)
        row = self._store.journal_row(idempotency_key, int(ordinal))
        if row is None:
            raise JournalMissing(
                "no journal row for this attempt",
                reason_code="JOURNAL_ROW_MISSING",
                attempt_ordinal=int(ordinal),
            )
        return row

    def _ensure_quarantine(self, *, row: Mapping[str, Any], observed_at: str) -> bool:
        """§24 step 5's repair: an `UNKNOWN` journal row with no quarantine beside it.

        That window is chosen on purpose in `submission_journal.mark_unknown` — the journal moves
        first, the quarantine opens second — so a crash between them is a state this method has
        to expect rather than a corruption to refuse. `Quarantine.open` re-checks that the
        journal really says `UNKNOWN`, so the repair cannot invent a quarantine for a live
        `INTENT`.
        """
        key = str(row["idempotency_key"])
        if self._store.quarantine(key) is not None:
            return False
        return self._quarantine.open(
            idempotency_key=key,
            attempt_ordinal=int(row["attempt_ordinal"] or 1),
            batch_hash=str(row["batch_hash"] or ""),
            reason_code=QUARANTINE_MISSING_REPAIRED,
            opened_at=observed_at,
            reservation_id=row["reservation_id"],
        )

    # -- the definitive-read ladder -------------------------------------------

    def _read_ladder(
        self, *, row: Mapping[str, Any], observed_at: str
    ) -> ReconciliationOutcome:
        """Try the four rungs in order and return the first one that reached a conclusion.

        Order is by strength of evidence, not by convenience. A held `progress_url` is the only
        thing whose *absence* of an answer proves anything (F-10), so it goes first; the platform's
        own parent id is next because `GET /simulations/<id>` answers about the whole batch; a
        stored `alpha_id` is last because it proves the batch landed without saying anything about
        the siblings — which is enough, since what an `UNKNOWN` needs is "did the POST land".

        A rung whose evidence is not held is skipped, not attempted with an empty string. Handing
        the gateway `simulation_id=""` would be B7 building a question out of nothing, and the
        `404` it earned would be indistinguishable from the platform denying a real id.
        """
        key = str(row["idempotency_key"])
        progress_url = row["progress_url"]
        if progress_url:
            return self._progress_arm(
                key=key, progress_url=str(progress_url), observed_at=observed_at
            )
        parent = self._parent_row(row)
        platform_parent_id = None if parent is None else parent["platform_parent_id"]
        if platform_parent_id:
            return self._simulation_arm(
                key=key,
                simulation_id=str(platform_parent_id),
                observed_at=observed_at,
            )
        alpha_id = self._stored_alpha_id(parent)
        if alpha_id:
            return self._alpha_arm(key=key, alpha_id=alpha_id, observed_at=observed_at)
        return self._inconclusive(
            key=key, reason_code=NO_READ_AVAILABLE, observed_at=observed_at
        )

    def _parent_row(self, row: Mapping[str, Any]) -> Mapping[str, Any] | None:
        """The parent this attempt registered, if it got that far.

        Taken from the journal row's `parent_id` rather than searched for by `idempotency_key`:
        the journal is where the link was written, and a search would happily return a parent
        belonging to a different `attempt_ordinal` under the same key.
        """
        parent_id = row["parent_id"]
        if not parent_id:
            return None
        return self._store.parent(str(parent_id))

    def _stored_alpha_id(self, parent: Mapping[str, Any] | None) -> str | None:
        """The first `alpha_id` any child of this parent already carries.

        One is enough — this rung asks whether the submission landed, and an alpha id is a thing
        only the platform can have produced. Which child it came from does not matter, so the
        first is taken rather than all of them being read.
        """
        if parent is None:
            return None
        for child in self._store.children_for(str(parent["parent_id"])):
            alpha_id = child["alpha_id"]
            if alpha_id:
                return str(alpha_id)
        return None

    def _read(
        self, call: Callable[[], PlatformResponse], *, key: str, endpoint: str
    ) -> tuple[PlatformResponse | None, str]:
        """Make one gateway call and reduce every failure to a reason code.

        Returns `(response, reason_code)` with exactly one of them meaningful. The `try` covers
        the gateway call and nothing else — a `SimulationError` raised by this module's own
        writes must reach the caller, because a database that will not accept an attempt row is
        not an inconclusive read, it is a broken run.

        `endpoint` is the endpoint *name* (§19 rule 6), never a url, and it is the only thing
        about the request that reaches an event.
        """
        try:
            response = call()
        except AuthRequired:
            self._emit("AUTH_REQUIRED", {"idempotency_key": key, "endpoint": endpoint})
            return None, AUTH_HOLD
        except SimulationError:
            return None, READ_FAILED
        if response.http_status in AUTH_STATUSES:
            self._emit("AUTH_REQUIRED", {"idempotency_key": key, "endpoint": endpoint})
            return None, AUTH_HOLD
        return response, ""

    def _answered(self, response: PlatformResponse) -> bool:
        """Whether this response is the platform *answering* about the thing we asked about.

        A `2xx` with the transport intact, and nothing else. A `500` is the platform failing to
        answer, a timeout is nobody answering, and neither is evidence that a simulation exists —
        so both fall through to an inconclusive attempt and the hold stays. §25: `None` never
        means fine, and a status we did not check is a `None` in disguise.
        """
        if response.transport != "OK":
            return False
        status = response.http_status
        return status is not None and 200 <= int(status) < 300

    def _progress_arm(
        self, *, key: str, progress_url: str, observed_at: str
    ) -> ReconciliationOutcome:
        """Rung 1: read the `progress_url` the platform gave us.

        The url is handed back exactly as stored — never parsed, never rebuilt, never logged
        (S-4, §19 rule 6). A `404` is F-10's one eager conclusion, routed through
        `classify_poll_404` so that the *reason* it is definitive lives in one place: we hold this
        url because the platform issued it, so the platform denying it is a statement.

        Any `2xx` is the opposite conclusion and just as definitive. §8.1's
        `UNKNOWN ──definitive read──► RESOLVED` does not require the simulation to be finished —
        an answer about an in-flight simulation still proves the POST landed, which is the only
        thing the quarantine was ever about.
        """
        response, failure = self._read(
            lambda: self._gateway.read_progress(progress_url=progress_url),
            key=key,
            endpoint="simulations",
        )
        if response is None:
            return self._inconclusive(
                key=key, reason_code=failure, observed_at=observed_at
            )
        if response.http_status == NOT_FOUND:
            verdict = classify_poll_404(progress_url_held=True)
            if verdict is Classification.VALIDATION:
                return self._conclusive(
                    key=key,
                    resolved_state="REJECTED",
                    evidence_kind="PROGRESS_READ",
                    reason_code=PROGRESS_404,
                    observed_at=observed_at,
                )
            return self._inconclusive(
                key=key, reason_code=PROGRESS_404, observed_at=observed_at
            )
        if not self._answered(response):
            return self._inconclusive(
                key=key, reason_code=READ_FAILED, observed_at=observed_at
            )
        return self._conclusive(
            key=key,
            resolved_state="RESOLVED",
            evidence_kind="PROGRESS_READ",
            reason_code=PROGRESS_CONFIRMS,
            observed_at=observed_at,
        )

    def _simulation_arm(
        self, *, key: str, simulation_id: str, observed_at: str
    ) -> ReconciliationOutcome:
        """Rung 2: `GET /simulations/<id>` on the platform's own parent id (`2.md:4858`).

        The id came out of a response body, so asking about it is not URL construction — the
        gateway owns the endpoint and this module owns only the identifier (S-4).

        A `404` here is **not** rung 1's `404`. That distinction is the S-14 branch: §30.3 grants
        the eager negative to a url the platform handed us, and a bare id may be un-addressable
        for reasons that are not "it does not exist". Reading it as a proven negative would
        release quota on a guess, and §20.1 prices that in duplicate alphas.
        """
        response, failure = self._read(
            lambda: self._gateway.read_simulation(simulation_id=simulation_id),
            key=key,
            endpoint="simulations",
        )
        if response is None:
            return self._inconclusive(
                key=key, reason_code=failure, observed_at=observed_at
            )
        if response.http_status == NOT_FOUND:
            return self._inconclusive(
                key=key, reason_code=SIMULATION_404_OPEN, observed_at=observed_at
            )
        if not self._answered(response):
            return self._inconclusive(
                key=key, reason_code=READ_FAILED, observed_at=observed_at
            )
        return self._conclusive(
            key=key,
            resolved_state="RESOLVED",
            evidence_kind="PROGRESS_READ",
            reason_code=SIMULATION_CONFIRMS,
            observed_at=observed_at,
        )

    def _alpha_arm(
        self, *, key: str, alpha_id: str, observed_at: str
    ) -> ReconciliationOutcome:
        """Rung 3: `GET /alphas/<id>` on an alpha id a child row already holds (`2.md:4912`).

        This is §25's `ALPHA_LOOKUP`, and it reaches the case where the fan-out wrote children
        before the crash and the journal was left behind. The alpha id is the platform's own —
        B7 has no way to invent one — so an answer about it proves the submission landed.

        A `404` is inconclusive for the same reason §25 makes a child that `404`s `UNKNOWN` rather
        than `ERROR`: an alpha we cannot read is an alpha we cannot read.
        """
        response, failure = self._read(
            lambda: self._gateway.read_alpha(alpha_id=alpha_id),
            key=key,
            endpoint="alphas",
        )
        if response is None:
            return self._inconclusive(
                key=key, reason_code=failure, observed_at=observed_at
            )
        if response.http_status == NOT_FOUND:
            return self._inconclusive(
                key=key, reason_code=ALPHA_404_OPEN, observed_at=observed_at
            )
        if not self._answered(response):
            return self._inconclusive(
                key=key, reason_code=READ_FAILED, observed_at=observed_at
            )
        return self._conclusive(
            key=key,
            resolved_state="RESOLVED",
            evidence_kind="ALPHA_LOOKUP",
            reason_code=ALPHA_CONFIRMS,
            observed_at=observed_at,
        )

    def _conclusive(
        self,
        *,
        key: str,
        resolved_state: str,
        evidence_kind: str,
        reason_code: str,
        observed_at: str,
    ) -> ReconciliationOutcome:
        """A read that concluded. `RESOLVED_BY_READ` is the only resolution this module writes.

        `RESOLVED_BY_HUMAN` lives on :meth:`Quarantine.resolve_by_human` and is unreachable from
        here — §18's "resolve a quarantine → human, named" is enforced by this module having no
        way to name one, not by a check it could be talked out of.
        """
        return ReconciliationOutcome(
            idempotency_key=key,
            attempt_id="",
            conclusive=True,
            resolution="RESOLVED_BY_READ",
            evidence_kind=evidence_kind,  # type: ignore[arg-type]
            resolved_state=resolved_state,  # type: ignore[arg-type]
            reason_code=reason_code,
            observed_at=observed_at,
        )

    def _inconclusive(
        self, *, key: str, reason_code: str, observed_at: str
    ) -> ReconciliationOutcome:
        """A read that did not conclude, which is still an observation worth a row.

        `evidence_kind="NONE"` with `resolution="OPEN"` is the legal inconclusive shape, and
        `Quarantine.record` writes the row and stops. That row is what makes an unresolved
        quarantine able to say how many times it was looked at and what happened each time —
        §9.10's "every attempt writes a `sim_reconciliation_attempt` row" applies to the attempts
        that failed most of all.
        """
        return ReconciliationOutcome(
            idempotency_key=key,
            attempt_id="",
            reason_code=reason_code or READ_FAILED,
            observed_at=observed_at,
        )

    # -- §30.2's "polling / fan-out proceeds normally" -------------------------

    def _resume_after_resolution(self, *, row: Mapping[str, Any]) -> str | None:
        """Put the resolved attempt back on the work list, and return the job kind queued.

        §30.2's second reconcile ends "journal `RESOLVED`, parent registered, polling/fan-out
        proceeds normally". The parent is *already* registered on every arm that can conclude
        positively — a `progress_url` is written only by `register_parent`, rung 2 reads the parent
        row itself, and rung 3's children are foreign-keyed to one — so "proceeds normally" means
        enqueueing the next read, never re-registering and never re-POSTing. There is no
        `register_parent` call in this module and there is no `SUBMIT_BATCH` enqueue either; the
        case with no parent row at all is rung 4, which does not conclude.

        Which job depends on where the parent got to, because resuming the wrong one is how a
        terminal parent gets polled forever while its children are never fetched:

        * non-terminal parent → `POLL_PARENT`, carrying the checkpoint (§24 step 6) so the
          resumed poll honours the last `Retry-After` rather than restarting the interval.
        * terminal parent with a child index still missing → `FETCH_CHILD` from the first gap
          (§24 step 8), which is also what makes a partially fanned-out crash finish rather than
          redo.
        * terminal parent with every child stored → nothing, and that is the whole job done.

        No payload carries a url (S-4, §19 rule 5): `ParentPoller` re-reads `progress_url` from
        the parent row it is given the id of.
        """
        parent_id = row["parent_id"]
        if not parent_id:
            return None
        parent = self._store.parent(str(parent_id))
        if parent is None:
            return None
        key = str(row["idempotency_key"])
        ordinal = int(row["attempt_ordinal"] or 1)
        status = str(parent["status"] or "")
        if not status or not status_map.is_terminal(status_map.map_status(status)):
            self._queue(
                "POLL_PARENT",
                {
                    "parent_id": str(parent_id),
                    "idempotency_key": key,
                    "attempt_ordinal": ordinal,
                    "poll_count": int(parent["poll_count"] or 0),
                    "last_retry_after": parent["last_retry_after"],
                },
            )
            return "POLL_PARENT"
        missing = self._store.next_child_index(str(parent_id))
        if missing is None:
            return None
        self._queue(
            "FETCH_CHILD",
            {
                "parent_id": str(parent_id),
                "child_index": int(missing),
                "idempotency_key": key,
                "attempt_ordinal": ordinal,
            },
        )
        return "FETCH_CHILD"

    # -- §24: the twelve startup steps, in order ------------------------------

    def startup_reconcile(self, *, now: str | None = None) -> StartupReport:
        """§24's twelve steps, before B7 accepts new work. Returns what was found and done.

        In order, and the order is the contract: the journal is reconciled before the parents,
        because a parent whose journal row is a crashed `INTENT` must not be polled as if the
        submission were known to have landed; the parents are reconciled before the children,
        because a child index only means something once the parent's `child_count` is read; and
        the reservations are reconciled last, because releasing one is only safe once every
        journal row above has reached the state it is entitled to.

        Steps 1 and 2 **refuse** rather than report. A store without foreign keys or without its
        triggers cannot be swept — every guarantee the rest of the sweep leans on is enforced down
        there — so the honest failure is a boot that stops, not a report with two false fields.

        Every other step is a work list first and an action second. With no `enqueue` the steps
        still populate the report, which is what lets a test assert the sweep found the right rows
        without a queue in the picture, and what lets an operator run the sweep to see the damage
        before deciding to act on it.

        Nothing here POSTs, and there is no code path from this method to one. Step 12 is
        "do not replay events" and `events_replayed` is `0` by construction: the only events this
        method emits are `STALE_POLL_DETECTED` and `DETERMINISM_VIOLATION`, both statements about
        *now*, and the submission events all belong to the journal calls it makes.
        """
        observed_at = str(now or self._clock())
        described = self._store.describe_schema()
        if not int(described.get("foreign_keys") or 0):
            raise ForeignKeysDisabled(
                "startup refuses a store with foreign keys off",
                reason_code="FOREIGN_KEYS_DISABLED",
            )
        self._store.verify_schema()
        refusals: list[tuple[str, str]] = []
        enqueued: list[tuple[str, str]] = []
        intents = self._step_intents(observed_at=observed_at, refusals=refusals)
        sent = self._step_sent(enqueued=enqueued, refusals=refusals)
        unknown, repaired = self._step_unknown(
            observed_at=observed_at, enqueued=enqueued, refusals=refusals
        )
        parents = self._step_parents(enqueued=enqueued)
        stale = self._step_stale(observed_at=observed_at, enqueued=enqueued)
        children = self._step_children(enqueued=enqueued)
        packets = self._step_record_sets(enqueued=enqueued)
        released, held = self._step_reservations(
            observed_at=observed_at, refusals=refusals
        )
        checked, violations = self._step_determinism(
            observed_at=observed_at, refusals=refusals
        )
        return StartupReport(
            foreign_keys_on=True,
            schema_verified=True,
            intents_quarantined=intents,
            sent_requeued=sent,
            unknown_enqueued=unknown,
            quarantines_repaired=repaired,
            parents_requeued=parents,
            stale_parents=stale,
            children_requeued=children,
            packets_requeued=packets,
            reservations_released=released,
            determinism_checked=checked,
            determinism_violations=violations,
            refusals=tuple(refusals + list(held)),
            events_replayed=0,
            enqueued=tuple(enqueued),
        )

    def _step_intents(
        self, *, observed_at: str, refusals: list[tuple[str, str]]
    ) -> tuple[str, ...]:
        """Step 3: an `INTENT` row is a batch we may or may not have sent.

        The tempting move is the fatal one. "There is no parent row, so the POST never landed, so
        send it" is wrong in exactly the case that matters: the crash between `send` and the `201`
        read leaves precisely this row, and the simulation may be running right now. Re-sending it
        creates a second alpha in an account where correlation is a scoring input and deletion does
        not exist. So the row becomes `UNKNOWN`, the reservation stays held, and a human decides.

        Nothing is enqueued here on purpose. Step 5 reads `UNKNOWN` rows back out of the database
        after this step has written them, so every row quarantined here gets its `RECONCILE` job
        from there — one enqueue site for one state, rather than two that can disagree.
        """
        quarantined: list[str] = []
        for row in self._store.journal_rows_in_state("INTENT"):
            key = str(row["idempotency_key"])
            batch_id = row["batch_id"]
            batch = None if not batch_id else self._store.batch(str(batch_id))
            try:
                self._journal.mark_unknown(
                    idempotency_key=key,
                    attempt_ordinal=int(row["attempt_ordinal"] or 1),
                    batch_hash=str(row["batch_hash"] or ""),
                    reason_code=INTENT_UNRESOLVED,
                    occurred_at=observed_at,
                    held_units=0 if batch is None else int(batch["size"] or 0),
                    reservation_id=row["reservation_id"],
                )
            except SimulationError as error:
                refusals.append((key, str(error.reason_code or "INTENT_QUARANTINE_REFUSED")))
                continue
            quarantined.append(key)
        return tuple(quarantined)

    def _step_sent(
        self, *, enqueued: list[tuple[str, str]], refusals: list[tuple[str, str]]
    ) -> tuple[str, ...]:
        """Step 4: a `SENT` row is a submission the platform acknowledged. Poll it, never send it.

        `POLL_PARENT` and only `POLL_PARENT`. A `SENT` row already has a parent row beside it —
        `register_parent` is the one write that takes the `INTENT → SENT` edge and it writes both
        — so the resumed work is a read, and the checkpoint travels with it (step 6's requirement,
        applied here because these are the same parents seen from the journal side).

        A `SENT` row with no `parent_id` is not reachable through B7's own writes, so it is
        surfaced rather than guessed at: with no parent id there is nothing to poll, and the one
        thing that must not happen is treating "I cannot poll it" as "I should send it again".
        """
        requeued: list[str] = []
        for row in self._store.journal_rows_in_state("SENT"):
            key = str(row["idempotency_key"])
            parent_id = row["parent_id"]
            if not parent_id:
                refusals.append((key, "SENT_WITHOUT_PARENT_ROW"))
                continue
            parent = self._store.parent(str(parent_id))
            self._queue(
                "POLL_PARENT",
                {
                    "parent_id": str(parent_id),
                    "idempotency_key": key,
                    "attempt_ordinal": int(row["attempt_ordinal"] or 1),
                    "poll_count": 0 if parent is None else int(parent["poll_count"] or 0),
                    "last_retry_after": None if parent is None else parent["last_retry_after"],
                },
            )
            enqueued.append(("POLL_PARENT", str(parent_id)))
            requeued.append(key)
        return tuple(requeued)

    def _step_unknown(
        self,
        *,
        observed_at: str,
        enqueued: list[tuple[str, str]],
        refusals: list[tuple[str, str]],
    ) -> tuple[tuple[str, ...], tuple[str, ...]]:
        """Step 5: every `UNKNOWN` row gets a `RECONCILE` job, and a missing quarantine gets one.

        The repair is the half of this step that is easy to miss. `mark_unknown` moves the journal
        first and opens the quarantine second — a deliberate choice, because the survivable window
        is the one where the row says `UNKNOWN` and the hold is still recorded on the journal row.
        A crash inside that window leaves an `UNKNOWN` with no `sim_unknown_state`, and
        `Quarantine.record` refuses to write an attempt row for a quarantine that does not exist.
        So the repair runs before the enqueue, and the reconcile job it feeds finds a quarantine
        waiting for it.

        Enqueueing rather than reconciling inline is what keeps startup bounded. §24 runs before
        B7 accepts new work, and a hundred `UNKNOWN` rows would otherwise mean a hundred platform
        reads inside boot; as jobs they are subject to B4's ordering, leases and retry budget like
        any other work.
        """
        enqueued_keys: list[str] = []
        repaired: list[str] = []
        for row in self._store.journal_rows_in_state("UNKNOWN"):
            key = str(row["idempotency_key"])
            try:
                if self._ensure_quarantine(row=row, observed_at=observed_at):
                    repaired.append(key)
            except SimulationError as error:
                refusals.append((key, str(error.reason_code or "QUARANTINE_REPAIR_REFUSED")))
                continue
            self._queue(
                "RECONCILE",
                {
                    "idempotency_key": key,
                    "attempt_ordinal": int(row["attempt_ordinal"] or 1),
                },
            )
            enqueued.append(("RECONCILE", key))
            enqueued_keys.append(key)
        return tuple(enqueued_keys), tuple(repaired)

    def _step_parents(self, *, enqueued: list[tuple[str, str]]) -> tuple[str, ...]:
        """Step 6: resume polling every non-terminal parent *from its checkpoint*.

        The checkpoint is the point of the step. `poll_count` and `last_retry_after` are B7's own
        columns, written by `record_poll`, and carrying them into the resumed job is what stops a
        restart from becoming a faster poll than the platform asked for — §18 lists "shorten a poll
        interval below the last `Retry-After`" under *nobody, ever*, and a crash is not an
        exception to it.

        The `progress_url` is deliberately absent from the payload (S-4, §19 rule 5). The poller
        re-reads it from the parent row; a url in a job payload is a url in a queue table, a log
        line and an error message.

        Parents step 4 already queued from the journal side are skipped. The two steps overlap by
        construction — a `SENT` journal row and a non-terminal parent are usually the same
        submission seen twice — and one poll job per parent is what the platform's rate limit is
        counted in, so the overlap is resolved here rather than left for B4 to absorb.
        """
        already = {
            identifier for kind, identifier in enqueued if kind == "POLL_PARENT"
        }
        requeued: list[str] = []
        for parent in self._store.parents_in_flight():
            parent_id = str(parent["parent_id"])
            if parent_id in already:
                continue
            self._queue(
                "POLL_PARENT",
                {
                    "parent_id": parent_id,
                    "idempotency_key": parent["idempotency_key"],
                    "attempt_ordinal": int(parent["attempt_ordinal"] or 1),
                    "poll_count": int(parent["poll_count"] or 0),
                    "last_retry_after": parent["last_retry_after"],
                },
            )
            enqueued.append(("POLL_PARENT", parent_id))
            requeued.append(parent_id)
        return tuple(requeued)

    def _step_stale(
        self, *, observed_at: str, enqueued: list[tuple[str, str]]
    ) -> tuple[str, ...]:
        """Step 7 / D-2: parents whose `last_progress_at` has stopped moving.

        B7's own detection, not B4's lease expiry, and the difference is what is being detected. A
        lease expiring says a *worker* stopped; `last_progress_at` standing still says the
        *platform* stopped telling us anything. The second one survives a healthy worker polling a
        parent that will never move again, which is the case a lease can never see.

        The consequence is a fresh poll and an event — never a failure and never a release. §25 is
        explicit: a parent that has not moved is not a parent that failed, and there is no timer
        that turns one into the other. `PARENT_POLL_MAX_SECONDS` is the poller's own bound and it
        ends in `UNKNOWN`, which is a hold; this step just makes sure somebody is still looking.

        Already-queued parents are skipped for the enqueue but still reported: an operator needs
        the stale list whole, and step 6 queued the poll for its own reason, not for this one.
        """
        cutoff = stale_before(observed_at, seconds=self._stale_after_seconds)
        already = {
            identifier for kind, identifier in enqueued if kind == "POLL_PARENT"
        }
        stale: list[str] = []
        for parent in self._store.stale_parents(no_progress_since=cutoff):
            parent_id = str(parent["parent_id"])
            stale.append(parent_id)
            self._emit(
                "STALE_POLL_DETECTED",
                {
                    "parent_id": parent_id,
                    "poll_count": int(parent["poll_count"] or 0),
                    "last_progress_at": parent["last_progress_at"],
                    "stale_after_seconds": self._stale_after_seconds,
                },
            )
            if parent_id in already:
                continue
            self._queue(
                "POLL_PARENT",
                {
                    "parent_id": parent_id,
                    "idempotency_key": parent["idempotency_key"],
                    "attempt_ordinal": int(parent["attempt_ordinal"] or 1),
                    "poll_count": int(parent["poll_count"] or 0),
                    "last_retry_after": parent["last_retry_after"],
                },
            )
            enqueued.append(("POLL_PARENT", parent_id))
        return tuple(stale)

    def _step_children(self, *, enqueued: list[tuple[str, str]]) -> tuple[str, ...]:
        """Step 8: terminal parents with children still unfetched, resumed at the first gap.

        `next_child_index` returns the first missing index rather than a count, so a crash halfway
        through a ten-child fan-out re-fetches from child 4 and not from child 0. That matters
        beyond politeness: the children are fetched sequentially because the platform serves them
        that way, and restarting the sequence spends nine reads to learn nothing.

        A parent whose every child is stored but whose `fanout_state` still says otherwise yields
        `None` here and is skipped — the fan-out's own completion write is the thing that closes
        it, and this step does not overwrite state, it only re-queues work.
        """
        requeued: list[str] = []
        for parent in self._store.parents_awaiting_fanout():
            parent_id = str(parent["parent_id"])
            index = self._store.next_child_index(parent_id)
            if index is None:
                continue
            self._queue(
                "FETCH_CHILD",
                {
                    "parent_id": parent_id,
                    "child_index": int(index),
                    "idempotency_key": parent["idempotency_key"],
                    "attempt_ordinal": int(parent["attempt_ordinal"] or 1),
                },
            )
            enqueued.append(("FETCH_CHILD", parent_id))
            requeued.append(parent_id)
        return tuple(requeued)

    def _step_record_sets(self, *, enqueued: list[tuple[str, str]]) -> tuple[str, ...]:
        """Step 9: resolved children with no evidence packet get their record sets re-fetched.

        "A child with a packet is skipped" is the store's `LEFT JOIN`, scoped to one
        `schema_version` — a packet built under a different packet shape does not satisfy this
        version's requirement, and treating it as if it did would leave a child permanently
        without the evidence the current schema asks for.

        The list is already filtered to children carrying an `alpha_id`, because `FETCH_RECORD_SETS`
        has no input without one. A failed child has no record sets to fetch and never will; its
        outcome is in the attempt ledger, which is where a failure belongs.
        """
        requeued: list[str] = []
        for child in self._store.children_without_packets():
            child_id = str(child["child_id"])
            self._queue(
                "FETCH_RECORD_SETS",
                {
                    "child_id": child_id,
                    "alpha_id": child["alpha_id"],
                    "parent_id": child["parent_simulation_id"],
                },
            )
            enqueued.append(("FETCH_RECORD_SETS", child_id))
            requeued.append(child_id)
        return tuple(requeued)

    def _step_reservations(
        self, *, observed_at: str, refusals: list[tuple[str, str]]
    ) -> tuple[tuple[str, ...], tuple[tuple[str, str], ...]]:
        """Step 10: the only automatic reservation release in B7, and why it is allowed to be.

        The condition is a *proven* terminal journal state. `RESOLVED` means the children were read
        and `REJECTED` means nothing was created; either way the reservation has finished its job,
        and the release acts on something the platform said rather than on elapsed time. That is
        the whole distinction §20.1 draws: there is no timer here, and a row that is merely old is
        not a row this step touches.

        The audit row is the journal transition itself. `to_state` is the state the row is already
        in, which `SimStore._require_edge` permits as a self-edge for exactly this kind of repair,
        and `release_resources=True` is what clears `resources_held` — so the release, the flag and
        the record of why are one write. The B3 release happens *first*: if it fails we still hold,
        and holding is the cheap mistake.

        With no `release` seam injected the hold is **reported**, never quietly cleared. B3 owns
        the reservation and B7 clearing its own flag while B3 still counts the units would make the
        two ledgers disagree — and a disagreement about quota resolves in favour of a duplicate
        submission. Every reported hold is a refusal, so the boot is not `clean` until a human or
        a wired-up B3 has dealt with it.
        """
        released: list[str] = []
        held: list[tuple[str, str]] = []
        for row in self._store.journal_rows_in_state("RESOLVED", "REJECTED"):
            if not int(row["resources_held"] or 0):
                continue
            key = str(row["idempotency_key"])
            reservation_id = row["reservation_id"]
            if not reservation_id:
                held.append((key, "TERMINAL_HOLD_WITHOUT_RESERVATION_ID"))
                continue
            if self._release is None:
                held.append((key, STALE_HOLD_RELEASED))
                continue
            try:
                self._release(str(reservation_id), STALE_HOLD_RELEASED)
            except Exception as failure:  # noqa: BLE001 - B3's failure is not B7's crash
                reason = str(getattr(failure, "reason_code", "") or "RESERVATION_RELEASE_FAILED")
                refusals.append((key, reason))
                continue
            self._store.transition_journal(
                idempotency_key=key,
                attempt_ordinal=int(row["attempt_ordinal"] or 1),
                to_state=str(row["state"]),
                reason_code=STALE_HOLD_RELEASED,
                occurred_at=observed_at,
                release_resources=True,
            )
            released.append(key)
        return tuple(released), tuple(held)

    def _step_determinism(
        self, *, observed_at: str, refusals: list[tuple[str, str]]
    ) -> tuple[int, tuple[str, ...]]:
        """Step 11: rehash a sample of stored artefacts and **never** rewrite a stored hash.

        The stored value is the one every citation cited. If the recomputation disagrees, the fact
        worth keeping is the disagreement — overwriting the column would silently retro-fit history
        to whatever the code does today, which is the one outcome that makes a `packet_hash`
        worthless as a citation (F-26).

        Batches and packets fail differently, so they are handled differently. A `batch_hash` is
        recomputed from `sim_batch_child.config_hash` through the same order-independent
        `batch_hash` the packer used, so a mismatch is unambiguous and the attempt can be
        quarantined — and it is, when the attempt is still live. A `packet_hash` is recomputed from
        the stored columns because there is no packet decoder, and that round trip has two known
        lossy edges: `quota_cost` is normalised to `UNKNOWN` on the way in for any non-positive
        int, and `ev_record_set` reads back ordered by `set_name`. So a packet mismatch is
        **reported** — event, `determinism_violations`, a refusal — and never raised: the honest
        claim is "these two hashes differ", not "this packet is corrupt". `packet_builder` emits
        record sets sorted by name so the second edge cannot bite; that invariant is what this
        check leans on.
        """
        checked = 0
        violations: list[str] = []
        for batch in self._store.sampled_batches(limit=self._determinism_sample):
            checked += 1
            batch_id = str(batch["batch_id"])
            stored = str(batch["batch_hash"] or "")
            recomputed = recompute_batch_hash(
                [str(child["config_hash"]) for child in self._store.batch_children(batch_id)]
            )
            if matches(stored, recomputed):
                continue
            violations.append(batch_id)
            self._report_violation(
                artefact="sim_batch",
                identifier=batch_id,
                stored=stored,
                recomputed=recomputed,
                refusals=refusals,
            )
            self._quarantine_artefact(batch=batch, observed_at=observed_at, refusals=refusals)
        for packet in self._store.sampled_packets(limit=self._determinism_sample):
            checked += 1
            packet_id = str(packet["packet_id"])
            stored = str(packet["packet_hash"] or "")
            recomputed = digest(self._packet_material(packet))
            if matches(stored, recomputed):
                continue
            violations.append(packet_id)
            self._report_violation(
                artefact="ev_packet",
                identifier=packet_id,
                stored=stored,
                recomputed=recomputed,
                refusals=refusals,
            )
        return checked, tuple(violations)

    def _report_violation(
        self,
        *,
        artefact: str,
        identifier: str,
        stored: str,
        recomputed: str,
        refusals: list[tuple[str, str]],
    ) -> None:
        """Emit `DETERMINISM_VIOLATION` with fingerprints, not hashes (I7, §26).

        `fp6` of each side is enough to tell two runs apart in a log and to match an event to a
        row, and it keeps the full stored hash — which is the citation an operator may be about to
        look up — out of an event payload.
        """
        self._emit(
            "DETERMINISM_VIOLATION",
            {
                "artefact": artefact,
                "identifier": identifier,
                "stored_fp6": fp6(stored),
                "recomputed_fp6": fp6(recomputed),
            },
        )
        refusals.append((identifier, "DETERMINISM_VIOLATION"))

    def _quarantine_artefact(
        self,
        *,
        batch: Mapping[str, Any],
        observed_at: str,
        refusals: list[tuple[str, str]],
    ) -> None:
        """Quarantine the attempt a mismatched batch belongs to, when there is still one to hold.

        §24 step 11 says "quarantine the artefact", and the only quarantine B7 has is keyed by
        `idempotency_key` — which is the right key here, because a `batch_hash` that no longer
        recomputes means the batch this attempt submitted is not the batch we think it submitted,
        and that is precisely an unknown outcome.

        A batch whose attempt already reached a terminal state is left alone. There is no edge out
        of `RESOLVED` or `REJECTED` and inventing one to record a hashing problem would rewrite a
        settled history; the event and the refusal carry the finding instead.
        """
        key = batch["idempotency_key"]
        if not key:
            return
        ordinal = int(batch["attempt_ordinal"] or 1)
        state = self._journal.state(str(key), ordinal)
        if state == "UNKNOWN" or is_terminal_journal_state(state):
            return
        try:
            self._journal.mark_unknown(
                idempotency_key=str(key),
                attempt_ordinal=ordinal,
                batch_hash=str(batch["batch_hash"] or ""),
                reason_code="DETERMINISM_VIOLATION",
                occurred_at=observed_at,
                held_units=int(batch["size"] or 0),
            )
        except SimulationError as error:
            refusals.append((str(key), str(error.reason_code or "DETERMINISM_QUARANTINE_REFUSED")))

    def _packet_material(self, packet: Mapping[str, Any]) -> dict[str, Any]:
        """Rebuild :meth:`EvidencePacket.hash_material` from the stored row.

        Field by field against `PACKET_HASHED_FIELDS` rather than by looping the row, because the
        hash covers seventeen named fields and the row has twenty-one columns — `provenance_json`,
        `schema_version`, `packet_hash` and `created_at` are storage metadata and were deliberately
        left out of the hash (§6.6). A loop over the row would quietly pull them in and every
        recomputation would then disagree with every stored value.

        The type coercions are the part that matters. `promotion_eligible` is stored as `0`/`1` and
        must come back as a `bool`: `canonical` checks `bool` before `int`, so `True` and `1` hash
        differently. `quota_cost` comes back as an int when the column holds digits and as the
        literal `"UNKNOWN"` otherwise, mirroring the `int | Literal["UNKNOWN"]` the packet carries.
        `missing_evidence` round-trips through a list because `canonical` renders a tuple as one.
        """
        material: dict[str, Any] = {}
        for name in PACKET_HASHED_FIELDS:
            if name == "parent_id":
                material[name] = str(packet["parent_id"] or "")
            elif name == "quota_cost":
                material[name] = self._quota_material(packet["quota_cost"])
            elif name == "promotion_eligible":
                material[name] = bool(packet["promotion_eligible"])
            elif name == "record_sets":
                material[name] = [
                    {
                        "name": str(row["set_name"]),
                        "availability": str(row["availability"]),
                    }
                    for row in self._store.record_sets_for(str(packet["packet_id"]))
                ]
            elif name in ("facts", "derived"):
                material[name] = self._json_material(packet[f"{name}_json"], {})
            elif name == "missing_evidence":
                material[name] = self._json_material(packet["missing_evidence_json"], [])
            elif name == "sample_count":
                material[name] = int(packet["sample_count"] or 0)
            elif name in ("alpha_id", "pnl_window_start", "pnl_window_end"):
                value = packet[name]
                material[name] = None if value is None else str(value)
            else:
                material[name] = str(packet[name] or "")
        return material

    @staticmethod
    def _quota_material(value: Any) -> Any:
        """A stored `quota_cost` back as the packet held it: an int, or the literal string.

        The column is text so that `UNKNOWN` and a number can share it without a sentinel number
        (§9.4 — `0` would read as "free"). Digits become an int; anything else stays the word.
        """
        text = str(value or "").strip()
        return int(text) if text.isdigit() else text or UNKNOWN_QUOTA

    @staticmethod
    def _json_material(raw: Any, fallback: Any) -> Any:
        """A stored JSON column back as data, with a malformed column falling back rather than
        raising: step 11 reports mismatches, and a column that will not parse *is* a mismatch —
        turning it into an exception would abort the whole boot over one unreadable row."""
        if raw is None or raw == "":
            return fallback
        try:
            return json.loads(str(raw))
        except (TypeError, ValueError):
            return fallback
