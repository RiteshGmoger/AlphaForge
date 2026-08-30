"""Polling, where the interval is never ours (§5.5, §9.3, §21).

Impure — it reads the platform through B2's gateway seam and it writes. It contains no HTTP
library (S-1); `PlatformGateway` is a `Protocol` the caller satisfies, and every response
arrives already reduced to a `PlatformResponse`.

Three rules produce every line here.

**The interval belongs to the platform.** `2.md:4870` makes `Retry-After` mandatory, and §21
rule 3 makes polling faster than it the "overburden" prohibition. So the interval is
`max(observed, last observed, floor)` and never a function of `progress`: a parent at 95% is
not a licence to poll every second. When the header is absent the fallback is used *and*
`RETRY_AFTER_ABSENT` is emitted — an absent header is not a zero.

**Cancellation is checked twice per lap, in the two places that matter.** After the response
and before the sleep. Checking only before the sleep means a cancel lands one full interval
late; checking only after the response means a cancel during a 15-second sleep is noticed only
after the next GET. And §18 is explicit that a cancelled parent does **not** become
`CANCELLED` — it has already been POSTed, so what we know about it is unchanged by our wanting
to stop. E-29 says what it *does* become: the attempt is journalled `UNKNOWN` and quarantined,
because the simulation is still running at WorldQuant and we have just stopped watching it. The
parent's own `status` keeps whatever the platform last said, and the returned `ParentState` is
that same last observation — a state, not a verdict.

**Running out of patience is an unknown, not a failure.** §21 bounds total poll duration; past
the bound the parent is journalled `UNKNOWN` and quarantined, with `PARENT_POLL_ABANDONED`
emitted for the operator. The alternative — calling it `FAIL` — would release quota against a
simulation that is very likely still running, and the platform would then produce an alpha
nobody is watching for. A cancellation is the same fact arriving by a different route, so it
takes the same edge with its own reason code.

The one eager conclusion is §30.3's: a `404` on a `progress_url` **the platform gave us** is the
platform saying nothing exists, and that releases the reservation. `classify.classify_poll_404`
owns the distinction, and the poller supplies `progress_url_held` from the stored row rather
than from a variable — a url we constructed would make the same `404` mean something else
entirely, which is why S-4 exists.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Mapping

from ..worldquant.capability_profile import (
    PARENT_POLL_MAX_SECONDS,
    POLL_INTERVAL_FALLBACK_SECONDS,
    POLL_INTERVAL_MIN_SECONDS,
)
from . import status_map
from .classify import classify_poll_404
from .contracts import (
    CancellationToken,
    Classification,
    JobCheckpoint,
    ParentState,
    PlatformGateway,
    PlatformResponse,
    ReconciliationOutcome,
    is_terminal_journal_state,
)
from .errors import JournalStateError, RetryAfterViolation, UnknownStatus
from .sim_store import SimStore
from .submission_journal import SubmissionJournal
from .unknown_state import Quarantine

EventSink = Callable[[str, Mapping[str, Any]], None]

#: Resolutions that end the loop. Four of them are conclusions and two are dead ends, and the
#: distinction lives in the journal rather than here: `TERMINAL` and `PROVEN_NEGATIVE` are facts
#: about the simulation, `STATUS_UNKNOWN` and `UNKNOWN` have already been quarantined, and
#: `PARENT_MISSING`/`NO_PROGRESS_URL` mean there was never anything here to poll.
_LOOP_ENDS: frozenset[str] = frozenset(
    {"TERMINAL", "PROVEN_NEGATIVE", "STATUS_UNKNOWN", "UNKNOWN", "PARENT_MISSING",
     "NO_PROGRESS_URL"}
)

#: Body keys the progress read is documented to carry (`2.md:4884`). Read by name, never by
#: position, and every one of them optional — the in-progress body is `{"progress": ...}` alone.
STATUS_KEY = "status"
PROGRESS_KEY = "progress"
CHILDREN_KEY = "children"
PLATFORM_ID_KEY = "id"

#: The HTTP status that means "there is no such simulation". Named because F-10 turns on it and
#: on nothing else — a `410` is not this case and would take the `UNKNOWN` arm.
NOT_FOUND = 404


@dataclass(frozen=True)
class PollOutcome:
    """What one lap of the loop concluded, and what the caller should do about it.

    Returned from :meth:`ParentPoller.poll_once` so the loop's control flow is data rather than
    a stack of booleans. ``state`` is `None` only when the response carried no usable status at
    all — a `404`, a transport failure, or a ninth platform status — and in every one of those
    cases ``resolution`` says which edge was taken.
    """

    state: ParentState | None
    resolution: str
    sleep_seconds: int = 0
    retry_after_present: bool = False


def next_interval(
    *,
    observed: int | None,
    last_observed: int | None,
    fallback: int = POLL_INTERVAL_FALLBACK_SECONDS,
    floor: int = POLL_INTERVAL_MIN_SECONDS,
) -> int:
    """The next sleep, in seconds. Never below the last value the platform asked for.

    Pure, and separated out because it is the one calculation in this module that a reviewer
    will want to read on its own: §21 rule 3 says a retry never speeds up polling, and the only
    way to keep that true across a run is a monotone floor rather than a per-response choice.

    ``observed`` absent means the header was absent, and the fallback stands in for it — but the
    fallback never *lowers* the interval, because a platform that once asked for 60 seconds has
    not withdrawn the request by omitting the header.
    """
    candidates = [int(fallback if observed is None else observed), int(floor)]
    if last_observed is not None:
        candidates.append(int(last_observed))
    return max(candidates)


def enforce_interval(
    *,
    seconds: int,
    last_observed: int | None,
    floor: int = POLL_INTERVAL_MIN_SECONDS,
) -> int:
    """The interval, or `RetryAfterViolation` if it is faster than the platform asked for (N-19).

    :func:`next_interval` computes a legal interval; this refuses an illegal one. The pair is
    deliberate. A computation that clamps is only as good as the last person who remembered to
    route through it, and §34 will not take a log line for a negative: the assertion for "poll
    faster than `Retry-After`" has to be a `pytest.raises`, so there has to be a raise.

    In a correct run this never fires — the loop's interval comes from :func:`next_interval`,
    which is monotone in `last_observed` by construction. That is the point. It sits at the last
    instruction before :attr:`ParentPoller._sleep`, so a future arm that computes its own sleep,
    a checkpoint that resumes with a stale floor, or a hand-built `PollOutcome` cannot reach the
    platform faster than `2.md:4870` permits without this refusing first. §21 rule 3 is a
    compliance obligation and F-12 says a *later, smaller* header does not relax it, which is why
    the floor is the last value observed and not the current one.
    """
    asked = int(seconds)
    required = max(int(floor), 0 if last_observed is None else int(last_observed))
    if asked < required:
        raise RetryAfterViolation(
            "a poll may not be faster than the platform asked for",
            requested_seconds=asked,
            required_seconds=required,
            last_retry_after=None if last_observed is None else int(last_observed),
        )
    return asked


def children_from(response: PlatformResponse, *, terminal: bool) -> tuple[str, ...] | None:
    """`children[]`, but only from a terminal parent (U-13).

    `None` for a non-terminal parent even when the body carried a list, and the two are
    genuinely different answers: `None` means "not trustworthy yet", `()` means "terminal and
    genuinely empty". `2.md:4836` says the list is available *when the parent is complete* and
    says nothing about partial population, so §1.4's conservative branch treats anything else
    as absent.
    """
    if not terminal:
        return None
    raw = (response.body_shape or {}).get(CHILDREN_KEY)
    if raw is None:
        return None
    if isinstance(raw, (str, bytes)) or not isinstance(raw, (list, tuple)):
        return None
    return tuple(str(item) for item in raw)


class ParentPoller:
    """§9.3's poller: one `sim_parent_poll` row per GET, one checkpoint per lap.

    The clock and the sleep are both injected. The clock because every timestamp in B7 is an
    argument (a run has to be replayable), and the sleep because a test that has to wait six
    hours to exercise the abandonment path will not be written.

    The store, the journal and the quarantine arrive as *one* argument. A `Quarantine` already
    holds the journal and a `SubmissionJournal` already holds the store, so taking three would be
    taking three chances to be handed a journal over a different database than the parent rows —
    and every write in this module reads a `sim_parent` row and then journals against it.
    """

    def __init__(
        self,
        gateway: PlatformGateway,
        quarantine: Quarantine,
        *,
        clock: Callable[[], str],
        sleep: Callable[[int], None],
        on_event: EventSink | None = None,
        max_total_seconds: int = PARENT_POLL_MAX_SECONDS,
        fallback_seconds: int = POLL_INTERVAL_FALLBACK_SECONDS,
    ) -> None:
        self._gateway = gateway
        self._quarantine_log = quarantine
        self._journal: SubmissionJournal = quarantine.journal
        self._store: SimStore = quarantine.store
        self._clock = clock
        self._sleep = sleep
        self._on_event = on_event
        self._max_total_seconds = int(max_total_seconds)
        self._fallback_seconds = int(fallback_seconds)

    @property
    def store(self) -> SimStore:
        """The store the parent rows live in, for the reads a caller is entitled to make."""
        return self._store

    def _emit(self, name: str, payload: Mapping[str, Any]) -> None:
        if self._on_event is not None:
            self._on_event(name, dict(payload))

    # -- one lap -------------------------------------------------------------

    def poll_once(self, *, parent_id: str) -> PollOutcome:
        """One GET, one `sim_parent_poll` row, and the edge the response implies.

        Every arm writes a poll row *before* it decides anything, including the arms that end
        the loop. §26 makes the poll history the audit trail for "why did we stop asking", and a
        `404` that ended a poll without leaving a row is a decision with no evidence behind it.
        """
        row = self._store.parent(parent_id)
        if row is None:
            return PollOutcome(state=None, resolution="PARENT_MISSING")
        progress_url = row["progress_url"]
        observed_at = self._clock()
        ordinal = self._store.next_poll_ordinal(parent_id)
        if not progress_url:
            # No url means no way to ask, and no way to ask is not an outcome — F-9 already
            # journalled this attempt `UNKNOWN` at submission time, so there is nothing to add.
            return PollOutcome(state=None, resolution="NO_PROGRESS_URL")
        response = self._gateway.read_progress(progress_url=str(progress_url))
        retry_after = response.retry_after_seconds
        present = retry_after is not None

        if response.http_status == NOT_FOUND:
            return self._handle_not_found(
                row=row,
                parent_id=parent_id,
                ordinal=ordinal,
                observed_at=observed_at,
                response=response,
            )

        if response.transport != "OK" or response.http_status is None:
            self._store.record_poll(
                parent_id=parent_id,
                poll_ordinal=ordinal,
                observed_at=observed_at,
                status=str(row["status"]),
                retry_after_seconds=retry_after,
                retry_after_present=present,
                reason_code=f"TRANSPORT_{response.transport}",
            )
            # A failed read tells us nothing about the simulation, so nothing about the parent
            # changes and the loop simply waits. §21 lets a poll GET retry indefinitely; it is
            # the *total duration* that is bounded, not the number of failures.
            return PollOutcome(
                state=None,
                resolution="READ_FAILED",
                sleep_seconds=self._interval(parent_id, retry_after),
                retry_after_present=present,
            )

        state = self._state_from(parent_id=parent_id, row=row, response=response)
        if state is None:
            self._store.record_poll(
                parent_id=parent_id,
                poll_ordinal=ordinal,
                observed_at=observed_at,
                status=str(row["status"]),
                retry_after_seconds=retry_after,
                retry_after_present=present,
                http_status=response.http_status,
                reason_code="STATUS_UNKNOWN",
            )
            self._quarantine(parent_id=parent_id, row=row, reason_code="STATUS_UNKNOWN",
                             occurred_at=observed_at, response=response)
            return PollOutcome(state=None, resolution="STATUS_UNKNOWN")

        terminal = state.terminal
        children = state.children
        self._store.record_poll(
            parent_id=parent_id,
            poll_ordinal=ordinal,
            observed_at=observed_at,
            status=state.status,
            progress=state.progress,
            retry_after_seconds=retry_after,
            retry_after_present=present,
            http_status=response.http_status,
            child_count=None if children is None else len(children),
            fanout_state="CHILDREN_PENDING" if terminal else None,
            message_wrapped=None if state.message_wrapped is None else str(state.message_wrapped),
            terminal_at=observed_at if terminal else None,
        )
        self._note_platform_id(parent_id=parent_id, response=response)
        self._emit(
            "PARENT_POLLED",
            {
                "parent_id": parent_id,
                "status": state.status,
                "poll_ordinal": ordinal,
                "retry_after_present": present,
            },
        )
        if not present:
            self._emit(
                "RETRY_AFTER_ABSENT",
                {"parent_id": parent_id, "poll_ordinal": ordinal,
                 "fallback_seconds": self._fallback_seconds},
            )
        if terminal:
            self._emit(
                "PARENT_TERMINAL",
                {"parent_id": parent_id, "status": state.status,
                 "child_count": None if children is None else len(children)},
            )
            self._emit(
                "CHILDREN_PENDING",
                {"parent_id": parent_id,
                 "child_count": None if children is None else len(children)},
            )
            return PollOutcome(state=state, resolution="TERMINAL",
                               retry_after_present=present)
        return PollOutcome(
            state=state,
            resolution="PENDING",
            sleep_seconds=self._interval(parent_id, retry_after),
            retry_after_present=present,
        )

    # -- the pieces one lap is made of ---------------------------------------

    def _interval(self, parent_id: str, observed: int | None) -> int:
        """The next sleep, with the stored history as the floor.

        The floor is read from the poll rows rather than carried in a variable, so a resumed job
        inherits it. A checkpoint that lost the last `Retry-After` would otherwise resume at the
        fallback and poll faster than the platform asked — the exact violation §21 rule 3 names.
        """
        return next_interval(
            observed=observed,
            last_observed=self._store.last_retry_after(parent_id),
            fallback=self._fallback_seconds,
        )

    def _state_from(
        self, *, parent_id: str, row: Mapping[str, Any], response: PlatformResponse
    ) -> ParentState | None:
        """A `ParentState`, or `None` for a status B7 does not recognise (F-13).

        `map_status` raises on a ninth status and `ParentState.__post_init__` calls it, so the
        `UnknownStatus` is caught here and turned into a `None` the caller quarantines. The raise
        stays where it is: a pure function that silently mapped news to `FAIL` would make the
        ninth status invisible, and the whole point of F-13 is that a human reads it.

        A body with no `status` at all is the in-progress shape (`{"progress": ...}`), which is
        not news — it is the platform's documented way of saying "still going". The stored status
        stands in for it.
        """
        body = response.body_shape or {}
        raw = response.platform_status or body.get(STATUS_KEY) or row["status"]
        try:
            mapped = status_map.map_status(str(raw))
        except UnknownStatus:
            return None
        progress = body.get(PROGRESS_KEY)
        try:
            progress_value = None if progress is None else float(progress)
        except (TypeError, ValueError):
            progress_value = None
        return ParentState(
            parent_id=parent_id,
            progress_url=row["progress_url"],
            status=mapped,
            progress=progress_value,
            children=children_from(response, terminal=status_map.is_terminal(mapped)),
            retry_after_seconds=response.retry_after_seconds,
            last_progress_at=row["last_progress_at"],
            poll_count=int(row["poll_count"] or 0) + 1,
            message_wrapped=response.message_wrapped,
            location=response.location,
        )

    def _handle_not_found(
        self,
        *,
        row: Mapping[str, Any],
        parent_id: str,
        ordinal: int,
        observed_at: str,
        response: PlatformResponse,
    ) -> PollOutcome:
        """F-10 / §30.3: a `404` on a url the platform gave us proves nothing was created.

        `progress_url_held` is the stored column, not a local. That is the whole basis of the
        conclusion: the platform handed us this string, so a `404` against it is the platform
        contradicting itself about a simulation it named — which is evidence. A url we had built
        ourselves would make the same `404` mean "we asked the wrong question", and releasing
        quota on that reading is how a duplicate gets submitted. In this module `held` is always
        true — `poll_once` returns `NO_PROGRESS_URL` before reaching here otherwise — so the
        second branch is the one a caller reaches by polling a parent whose url was never stored.

        **Two edges, not one.** F-10 says "release, journal `REJECTED`", and the row this method
        starts from is `SENT`, which §8.1 gives no `REJECTED` edge. That is not a conflict to pick
        a side in: §8.1 spells out `UNKNOWN ──definitive read──► REJECTED (if proven nothing was
        created)`, and a `404` on a held `progress_url` *is* that definitive read. So the attempt
        goes `SENT → UNKNOWN` and then `UNKNOWN → REJECTED` in the same call, through the same
        `Quarantine` any other read-based resolution goes through. The end state and the released
        reservation are exactly what F-10 asks for, the state machine is untouched, and the
        transition history says the true thing: we stopped knowing, then a read told us.

        F-10's anti-pattern is "quarantine forever". The quarantine opened here is closed before
        the method returns, with `evidence_kind="PROGRESS_READ"` naming what closed it.
        """
        held = bool(row["progress_url"])
        verdict = classify_poll_404(progress_url_held=held)
        self._store.record_poll(
            parent_id=parent_id,
            poll_ordinal=ordinal,
            observed_at=observed_at,
            status=str(row["status"]),
            http_status=NOT_FOUND,
            reason_code="PROGRESS_404" if held else "LOOKUP_404",
        )
        key = str(row["idempotency_key"])
        attempt_ordinal = self._attempt_ordinal(row)
        if is_terminal_journal_state(self._journal.state(key, attempt_ordinal)):
            # A re-run of the poll job against an attempt that already concluded. The poll row
            # above is still written — a second `404` is a second observation — but there is no
            # edge left to take, and B4 jobs are re-run.
            return PollOutcome(state=None, resolution="PROVEN_NEGATIVE")
        reason_code = "PROGRESS_404_ON_HELD_URL" if held else "LOOKUP_404"
        self._quarantine(
            parent_id=parent_id,
            row=row,
            reason_code=reason_code,
            occurred_at=observed_at,
            response=response,
        )
        if verdict is not Classification.VALIDATION:
            return PollOutcome(state=None, resolution="UNKNOWN")
        self._resolve_by_read(
            idempotency_key=key,
            reason_code=reason_code,
            observed_at=observed_at,
            resolved_state="REJECTED",
        )
        return PollOutcome(state=None, resolution="PROVEN_NEGATIVE")

    def _resolve_by_read(
        self,
        *,
        idempotency_key: str,
        reason_code: str,
        observed_at: str,
        resolved_state: str,
    ) -> None:
        """Close a quarantine this module opened, on the strength of the read that opened it.

        §25's `PROGRESS_READ` is defined as a read of a `progress_url` we already hold, and it
        names the `404` case explicitly. Routing through :meth:`Quarantine.record` rather than
        calling `mark_rejected` directly is what leaves the attempt row behind: an operator
        reading the history sees the observation and the conclusion, not a state that changed
        twice for no stated reason.
        """
        self._quarantine_log.record(
            ReconciliationOutcome(
                idempotency_key=idempotency_key,
                attempt_id="",
                conclusive=True,
                resolution="RESOLVED_BY_READ",
                evidence_kind="PROGRESS_READ",
                resolved_state=resolved_state,  # type: ignore[arg-type]
                reason_code=reason_code,
                observed_at=observed_at,
            )
        )

    def _attempt_ordinal(self, row: Mapping[str, Any]) -> int:
        """The attempt this parent belongs to, from the parent row itself.

        Read rather than derived. `sim_journal_open` holds the *live* attempt for a key and drops
        the row on terminal resolution, so deriving the ordinal from it would return a default for
        precisely the replayed poll that most needs the right answer — and §18 allows a second
        attempt under the same key, so the default could name the wrong one.
        """
        return int(row["attempt_ordinal"] or 1)

    def _quarantine(
        self,
        *,
        parent_id: str,
        row: Mapping[str, Any],
        reason_code: str,
        occurred_at: str,
        response: PlatformResponse,
    ) -> None:
        """Journal `UNKNOWN` and open the quarantine, holding the reservation.

        Reached from four places — a ninth status, a `404`, an abandoned poll, and a cancellation
        after the POST — and all four are the same fact: the parent exists as far as we know and
        its outcome is not something we can state. §20.1's asymmetry decides the rest.

        The state is checked first because a poll job is re-run. An attempt already in `UNKNOWN`
        has already said this, and `UNKNOWN` has no self-edge; an attempt already `REJECTED` or
        `RESOLVED` is settled, and §8.1 lets nothing leave those. In both cases the poll row is
        the record of the second observation and the journal is left alone. The missing-quarantine
        window that `UNKNOWN` can be in is §24 step 5's repair, not this module's.
        """
        key = str(row["idempotency_key"])
        attempt_ordinal = self._attempt_ordinal(row)
        state = self._journal.state(key, attempt_ordinal)
        if state == "UNKNOWN" or is_terminal_journal_state(state):
            return
        batch_id = str(row["batch_id"])
        batch = self._store.batch(batch_id)
        self._journal.mark_unknown(
            idempotency_key=key,
            attempt_ordinal=attempt_ordinal,
            batch_hash="" if batch is None else str(batch["batch_hash"]),
            reason_code=reason_code,
            occurred_at=occurred_at,
            held_units=0 if batch is None else int(batch["size"] or 0),
            http_status=response.http_status,
            platform_status=response.platform_status,
        )

    def _note_platform_id(self, *, parent_id: str, response: PlatformResponse) -> None:
        """Record the platform's own id the first time a body states it (`2.md:4884`).

        Silent when the body has no `id`, which is the in-progress case and the common one. A
        conflicting id is *not* silent — `note_platform_parent_id` raises, and that raise is the
        S-14 branch: a `progress_url` that answers about a different simulation than the one we
        submitted is an ambiguity nobody should paper over.
        """
        platform_id = (response.body_shape or {}).get(PLATFORM_ID_KEY)
        if platform_id is None or not str(platform_id).strip():
            return
        self._store.note_platform_parent_id(
            parent_id=parent_id, platform_parent_id=str(platform_id)
        )

    # -- the loop ------------------------------------------------------------

    def poll(
        self,
        *,
        parent_id: str,
        token: CancellationToken,
        checkpoint: JobCheckpoint,
    ) -> ParentState:
        """§9.3: poll until the parent is terminal, cancelled, proven absent, or abandoned.

        post: one `sim_parent_poll` row per GET; `last_progress_at` advanced only when something
        moved; a checkpoint saved after **every** poll, before the sleep. The checkpoint is saved
        before the sleep and not after, because the sleep is where a worker is killed — a
        checkpoint written after it would lose the lap that had already happened.

        Returns the last `ParentState` it managed to observe. That is a state and not a verdict:
        an abandoned or cancelled poll returns the last thing the platform said while the journal
        says `UNKNOWN`, and the two together are the honest description. A caller that wants the
        outcome reads the journal.
        """
        resumed = dict(checkpoint.resume() or {})
        elapsed = int(resumed.get("elapsed_seconds") or 0)
        last_state: ParentState | None = None
        while True:
            outcome = self.poll_once(parent_id=parent_id)
            if outcome.state is not None:
                last_state = outcome.state
            checkpoint.save(
                {
                    "parent_id": parent_id,
                    "progress_url": None if last_state is None else last_state.progress_url,
                    "poll_count": 0 if last_state is None else last_state.poll_count,
                    "last_retry_after": self._store.last_retry_after(parent_id),
                    "last_status": None if last_state is None else last_state.status,
                    "elapsed_seconds": elapsed,
                    "resolution": outcome.resolution,
                }
            )
            if outcome.resolution in _LOOP_ENDS:
                break
            # After the response, before the sleep — both checks, §9.3. The parent has been
            # POSTed, so §18 refuses to call it `CANCELLED`; E-29 says what it is instead.
            if token.cancelled():
                self._stop_for_cancellation(parent_id=parent_id, elapsed=elapsed)
                break
            sleep_seconds = enforce_interval(
                seconds=max(int(outcome.sleep_seconds), POLL_INTERVAL_MIN_SECONDS),
                last_observed=self._store.last_retry_after(parent_id),
            )
            if elapsed + sleep_seconds > self._max_total_seconds:
                self._abandon(parent_id=parent_id, elapsed=elapsed)
                break
            self._sleep(sleep_seconds)
            elapsed += sleep_seconds
            if token.cancelled():
                self._stop_for_cancellation(parent_id=parent_id, elapsed=elapsed)
                break
        if last_state is not None:
            return last_state
        row = self._store.parent(parent_id)
        if row is None:
            raise JournalStateError(
                "no parent row to poll",
                reason_code="PARENT_MISSING",
                parent=str(parent_id),
            )
        # Nothing was ever observed — every read failed, or the status was news. The stored row
        # is what we know, and it is returned rather than fabricated: the journal already says
        # `UNKNOWN` for the cases that got here.
        return ParentState(
            parent_id=parent_id,
            progress_url=row["progress_url"],
            status=str(row["status"]),
            progress=row["progress"],
            last_progress_at=row["last_progress_at"],
            poll_count=int(row["poll_count"] or 0),
        )

    def _abandon(self, *, parent_id: str, elapsed: int) -> None:
        """§21's bound reached: `UNKNOWN` and quarantined, never `FAIL`.

        Calling it a failure would release the reservation against a simulation that is probably
        still running, and the platform would then produce an alpha nobody is polling for — a
        duplicate in waiting. So the units stay held and a human gets an event.
        """
        row = self._store.parent(parent_id)
        if row is None:
            return
        self._emit(
            "PARENT_POLL_ABANDONED",
            {"parent_id": parent_id, "reason_code": "POLL_BUDGET_EXHAUSTED",
             "elapsed_seconds": int(elapsed), "budget_seconds": self._max_total_seconds},
        )
        self._quarantine(
            parent_id=parent_id,
            row=row,
            reason_code="POLL_BUDGET_EXHAUSTED",
            occurred_at=self._clock(),
            response=PlatformResponse(transport="OK"),
        )

    def _stop_for_cancellation(self, *, parent_id: str, elapsed: int) -> None:
        """E-29 / §32 case 166: a cancellation after the POST is an `UNKNOWN`, never a `CANCELLED`.

        The two words are about different subjects and that is the whole distinction. *We* have
        stopped asking — that is the cancellation, and it is ours. The *simulation* is still
        running at WorldQuant, holding real compute against real quota, and it will finish and
        produce alphas whether or not anyone reads them. Writing `CANCELLED` into the journal
        would be a claim about the platform's state that no read supports (§18), and it is
        terminal, so it would release the reservation and let the next campaign spend the same
        units on work that is still in flight.

        So it takes the same edge as :meth:`_abandon`, which is the same fact reached by running
        out of patience rather than by being asked to stop: `UNKNOWN`, quarantined, units held,
        and a human decides. The parent's own `status` column is left at whatever the platform
        last said, because that observation is still true.

        `_quarantine` is a no-op on an attempt that is already `UNKNOWN` or already settled, which
        is what makes the two check positions in :meth:`poll` safe to reach in one lap.
        """
        row = self._store.parent(parent_id)
        if row is None:
            return
        self._emit(
            "PARENT_POLL_ABANDONED",
            {"parent_id": parent_id, "reason_code": "CANCEL_REQUESTED",
             "elapsed_seconds": int(elapsed)},
        )
        self._quarantine(
            parent_id=parent_id,
            row=row,
            reason_code="CANCEL_REQUESTED",
            occurred_at=self._clock(),
            response=PlatformResponse(transport="OK"),
        )
