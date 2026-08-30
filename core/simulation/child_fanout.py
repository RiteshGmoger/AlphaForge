"""§9.4's fan-out: one child at a time, one row each, and no boolean anywhere.

Impure — it reads the platform through B2's gateway seam and it writes. There is no HTTP
library in its imports (S-1); `read_simulation` is a one-method seam B2 implements.

A terminal parent's `children[]` is a list of platform simulation ids **in submission order**,
and that order is the only thing tying a result back to the hypothesis it tests. §5.2's
correlation ids live in `sim_batch_child` keyed by `(batch_id, child_index)`, so the central act
of this module is an index join: `children[i]` is the platform's answer for batch child `i`.
Everything else here protects that join.

**The join is checked before a single child is written.** If `children[]` is shorter or longer
than the batch, the index join is not merely risky, it is meaningless — and F-17 spells out the
consequence in the direction that matters: *some children may exist unattributed*. An alpha in
the account that no packet points at is the one outcome B7 cannot walk back, so a count mismatch
quarantines the attempt and raises before the loop starts. Padding it, or trusting the shorter
list, would write rows attributing one hypothesis's result to another's.

**`UNKNOWN` is a child status, and it is B7's word rather than the platform's.** F-19: a child
GET that `404`s past its retry bound is recorded `UNKNOWN`, **not** `ERROR`. The two license
opposite decisions — an `ERROR` child is a finished research result carrying a location a human
can act on, an unknown child is a question still open — and §30.5's parent ends with one of each
plus a ten-row ledger. `status_map.map_child_status` is where that ninth value is admitted, and
it is admitted nowhere else: a *platform* response carrying the string `"UNKNOWN"` is a ninth
status and still raises (F-13).

**A child GET `404` is retried; a parent poll `404` is not.** They look like the same fact and
are not. §30.3's poll `404` is on a `progress_url` the platform itself handed us, so its absence
is the platform stating nothing was created. A child id comes out of the parent's own
`children[]` array, so a `404` there is the platform contradicting itself one endpoint later —
indexing lag is the likely reading, and §21 answers "bounded retries, then `UNKNOWN`".

**A `401`/`403` is not a child outcome.** §19 rule 7: B7 never re-authenticates, and an
`AUTH_REQUIRED` becomes a hold surfaced to the operator. Writing it as an `UNKNOWN` child would
record a permanent statement about a simulation ("we could not read it") when the true statement
is about us, and it would do so for every remaining child in the batch. So the fan-out raises,
the children already fetched stay as the real rows they are, and the journal stays `SENT` — the
job is re-runnable the moment B2 fixes the session.

**The ledger row is written before the child row, never after.** §23.1 wants both in one
transaction; they live in two databases (B5's governance store and B7's), so one has to go
first. A counted trial with no child row is repaired by the resume — `attempt_key` makes B5's
write idempotent, so re-fetching child 4 does not count it twice. A child row with no ledger row
is an *uncounted trial* (I3) that the resume will never revisit, because `next_child_index`
skips a resolved index. One order is recoverable and the other is permanent, so the order is
not a preference.
"""

from __future__ import annotations

import json
from typing import Any, Callable, Mapping

from ..worldquant.capability_profile import (
    CHILD_FETCH_MAX_ATTEMPTS,
    POLL_INTERVAL_FALLBACK_SECONDS,
    POLL_INTERVAL_MIN_SECONDS,
)
from . import status_map
from .classify import AUTH_STATUSES
from .contracts import (
    UNKNOWN_QUOTA,
    CancellationToken,
    ChildResult,
    ErrorLocation,
    JobCheckpoint,
    ParentState,
    PlatformGateway,
    PlatformResponse,
    SimulationPath,
)
from .determinism import fp6
from .errors import AuthRequired, ChildCountMismatch, JournalStateError, MalformedResponse
from .sim_store import SimStore
from .submission_journal import SubmissionJournal

#: B6's event seam, unchanged: an injected callable rather than an imported bus.
EventSink = Callable[[str, Mapping[str, Any]], None]

#: B5's attempt ledger, as one call. B7 does not own the statistical budget and cannot see a
#: `family_id`, so the pipeline injects an adapter that knows both and forwards to
#: `BudgetGate.record_attempt(..., attempt_key=<ledger_row_key>)`. Narrow on purpose: a wide
#: handle would let B7 read a budget it has no business deciding from.
LedgerSink = Callable[[Mapping[str, Any]], None]

#: Body keys from a complete simulation read (`2.md:4884`). Named so a grep finds every place a
#: platform field is read rather than each one appearing as a bare string at a call site.
ALPHA_KEY = "alpha"
STATUS_KEY = "status"

NOT_FOUND = 404
SERVER_ERROR = 500

#: One child, one quota unit — `B7.md:20`, "a 10-child batch costs 10 quota units", and §30.1's
#: worked example prices all four children at 1 including the `ERROR`. Spelled here rather than
#: in B1 because it is a documented arithmetic fact about the multisim contract, not one of §1.4's
#: unverified numbers; a child whose outcome we never read is priced `UNKNOWN`, not 1.
REMOTE_CHILD_QUOTA_COST = 1

#: Reason codes for the arms that end in an `UNKNOWN` child. Each names what we asked and what
#: came back, because "unknown" without that is an unanswerable operator question. Two more are
#: derived rather than listed — `CHILD_HTTP_<n>` and `CHILD_TRANSPORT_<kind>` — since the number
#: and the transport kind are part of the answer.
UNKNOWN_REASONS: tuple[str, ...] = (
    "CHILD_404_AFTER_RETRIES",
    "CHILD_READ_FAILED",
    "CHILD_STATUS_ABSENT",
    "CHILD_STATUS_UNRECOGNISED",
)


def child_quota_cost(status: str) -> int | str:
    """One unit for anything the platform reported, `UNKNOWN` for a child we could not read.

    The `ERROR` child in §30.1 costs a unit: it ran, it consumed capacity, and it produced a
    research result. What has no defensible price is a child whose outcome we never saw — the
    simulation may have run and charged us, or the id may never have resolved. `UNKNOWN` is the
    only answer that does not put a number B5 will divide by behind a guess.
    """
    return UNKNOWN_QUOTA if status_map.is_child_unknown(status) else REMOTE_CHILD_QUOTA_COST


def promotable(status: str) -> bool:
    """Whether a child at this status may carry promotable evidence (I8).

    `COMPLETE` and `WARNING` only — the two that carry an alpha id. A `WARNING` is promotable
    *with its complaint attached*, which is the packet's job, not this predicate's; what would be
    wrong is a `WARNING` treated as a failure and quietly dropped from the search (N-23).

    An `UNKNOWN` child is false for a different reason than an `ERROR` child: not "it failed" but
    "we never learned". `ChildResult.__post_init__` refuses the combination outright, so this is
    the one place the answer is computed and the contract is the place it is enforced.
    """
    if status_map.is_child_unknown(status):
        return False
    return status_map.is_success(status)


def location_from(response: PlatformResponse) -> ErrorLocation | None:
    """The wrapped `location{property,line,start,end}`, or `None` when there was none.

    An `ErrorLocation` whose four fields are all `None` is not evidence, and storing it would
    make "does this child carry a location?" a question about emptiness rather than presence —
    which is the check §8.3's "syntax triage needs no model" claim rests on.
    """
    location = response.location
    if location is None or location.is_empty():
        return None
    return location


def location_to_dict(location: ErrorLocation | None) -> dict[str, Any]:
    """`CHILD_ERROR_LOCATED`'s payload (§10), with `None`s kept as `None`.

    `property` is platform text and arrives already wrapped at the B2 boundary (S-5), so it
    travels as-is; a zero is never substituted for a missing integer, because "column 0" and
    "the platform did not say" are different facts.
    """
    if location is None:
        return {"property": None, "line": None, "start": None, "end": None}
    return {
        "property": location.property,
        "line": location.line,
        "start": location.start,
        "end": location.end,
    }


def child_result_from_row(row: Mapping[str, Any]) -> ChildResult:
    """Rebuild a `ChildResult` from a stored `sim_child` row.

    Exists so :meth:`ChildFanout.fetch_all` can return *every* child after a resume rather than
    only the ones this call happened to fetch. F-20's crash at 6 of 10 resumes at 7, and a caller
    handed four results for a ten-child parent would build four packets and call the parent done.
    """
    quota = str(row["quota_cost"] or UNKNOWN_QUOTA)
    location_json = row["location_json"]
    location = None
    if location_json:
        decoded = json.loads(str(location_json))
        location = ErrorLocation(
            property=decoded.get("property"),
            line=decoded.get("line"),
            start=decoded.get("start"),
            end=decoded.get("end"),
        )
    return ChildResult(
        child_id=str(row["child_id"]),
        parent_id=str(row["parent_simulation_id"]),
        child_index=int(row["child_index"]),
        correlation_id=str(row["correlation_id"]),
        alpha_id=row["alpha_id"],
        status=str(row["status"]),
        simulation_path=SimulationPath(str(row["simulation_path"])),
        quota_cost=int(quota) if quota.isdigit() else UNKNOWN_QUOTA,
        promotion_eligible=bool(row["promotion_eligible"]),
        message_wrapped=row["message_wrapped"],
        location=location,
        resolved_at=row["resolved_at"],
    )


def tally(results: tuple[ChildResult, ...]) -> dict[str, int]:
    """§30.5's UI line — "6 COMPLETE / 1 WARNING / 1 ERROR / 1 TIMEOUT / 1 UNKNOWN".

    A count per status and nothing aggregated. There is deliberately no `succeeded` total here:
    every natural spelling of "did the batch work?" gets `WARNING` wrong, and a surface that
    wants one number has to choose which side `WARNING` falls on in its own code.
    """
    counts: dict[str, int] = {}
    for result in results:
        counts[result.status] = counts.get(result.status, 0) + 1
    return counts


class ChildFanout:
    """§9.4 over a `SimStore`, with B5's ledger as an injected call.

    Takes the same collaborator chain `ParentPoller` does — a gateway and a `Quarantine` — and
    derives the journal and the store from it. Three separate arguments would be three chances to
    be handed a journal over a different database than the parent rows, and the failure mode of
    that mistake is a child row written against a parent that does not exist in the same file.

    ``ledger`` is optional so the fan-out is testable with no governance database present, and
    that is the only reason. A production wiring that leaves it out produces resolved children
    whose `ledger_row_key` points at a row nobody wrote — an uncounted trial (I3) — which is why
    :meth:`fetch_all` records the omission on every child rather than failing silently once.
    """

    def __init__(
        self,
        gateway: PlatformGateway,
        quarantine: Any,
        *,
        clock: Callable[[], str],
        sleep: Callable[[int], Any] | None = None,
        on_event: EventSink | None = None,
        ledger: LedgerSink | None = None,
        max_attempts: int = CHILD_FETCH_MAX_ATTEMPTS,
        fallback_seconds: int = POLL_INTERVAL_FALLBACK_SECONDS,
    ) -> None:
        self._gateway = gateway
        self._quarantine_log = quarantine
        self._journal: SubmissionJournal = quarantine.journal
        self._store: SimStore = quarantine.store
        self._clock = clock
        self._sleep = sleep
        self._on_event = on_event
        self._ledger = ledger
        self._max_attempts = max(1, int(max_attempts))
        self._fallback_seconds = int(fallback_seconds)

    @property
    def store(self) -> SimStore:
        """The store the child rows land in, for the reads a caller is entitled to make."""
        return self._store

    @property
    def journal(self) -> SubmissionJournal:
        """The journal whose `SENT → RESOLVED` edge closes a completed fan-out."""
        return self._journal

    def _emit(self, name: str, payload: Mapping[str, Any]) -> None:
        if self._on_event is not None:
            self._on_event(name, dict(payload))

    def _pause(self, response: PlatformResponse | None) -> None:
        """Wait between child attempts, never faster than the platform asked.

        A child GET has no lap history to be monotone against — that is a parent-poll concern
        (§21's "a retry never speeds up polling" is about an interval we already observed once).
        What survives here is the floor: a `Retry-After` on a child read is still the platform
        setting the pace, and `POLL_INTERVAL_MIN_SECONDS` keeps a `0` from becoming a spin.
        """
        if self._sleep is None:
            return
        observed = None if response is None else response.retry_after_seconds
        seconds = self._fallback_seconds if observed is None else int(observed)
        self._sleep(max(seconds, POLL_INTERVAL_MIN_SECONDS))

    # -- the fan-out ---------------------------------------------------------

    def fetch_all(
        self,
        *,
        parent: ParentState,
        token: CancellationToken,
        checkpoint: JobCheckpoint,
    ) -> tuple[ChildResult, ...]:
        """§9.4: one `sim_child` row per child, resuming at the first unfetched index.

        pre: `parent.status` is terminal and `parent.children is not None` — enforced by
        `ParentState.trusted_children()` rather than by an `if` here, so U-13's rule lives in one
        place and a caller cannot reach the loop with a running parent's `children[]`.
        post: one row per child, idempotent on `(parent_simulation_id, child_index)`.

        The return value is *every* child of the parent, not only the ones this call fetched.
        F-20's crash at 6 of 10 resumes at 7, and a caller handed the four new results would build
        four packets and call the parent done.

        Cancellation stops the loop and journals nothing. The children already fetched are
        committed rows and the rest are still on the platform; §18 has no edge that turns an
        already-run simulation into a cancellation, and inventing one here would report a
        research result that exists as one that never happened.
        """
        children = parent.trusted_children()
        parent_id = parent.parent_id
        row = self._store.parent(parent_id)
        if row is None:
            raise JournalStateError(
                "no parent row to fan out from",
                reason_code="PARENT_MISSING",
                parent=str(parent_id),
            )
        mappings = self._store.batch_children(str(row["batch_id"]))
        self._require_matching_count(row=row, children=children, mappings=mappings)
        by_index = {int(mapping["child_index"]): mapping for mapping in mappings}
        batch = self._store.batch(str(row["batch_id"]))
        hypothesis = "UNKNOWN" if batch is None else str(batch["hypothesis_version_id"])

        already = set(self._store.child_indexes_for(parent_id))
        resume_at = self._store.next_child_index(parent_id, child_count=len(children))
        self._save(checkpoint, parent_id=parent_id, count=len(children), next_index=resume_at)
        if resume_at is None:
            # Every row is already here. Still finish: a crash between the last child row and the
            # journal edge leaves exactly this state, and §24 step 6 expects the re-run to close it.
            return self._finish(row=row, children=children, cancelled=False)

        for index, platform_child_id in enumerate(children):
            if index in already:
                continue
            if token.cancelled():
                self._save(checkpoint, parent_id=parent_id, count=len(children), next_index=index)
                return self._finish(row=row, children=children, cancelled=True)
            mapping = by_index[index]
            result = self.fetch_one(
                parent_id=parent_id,
                child_index=index,
                platform_child_id=str(platform_child_id),
                correlation_id=str(mapping["correlation_id"]),
                config_hash=str(mapping["config_hash"]),
                hypothesis_version_id=hypothesis,
                journal_row=row,
            )
            self._save(
                checkpoint, parent_id=parent_id, count=len(children),
                next_index=self._store.next_child_index(parent_id, child_count=len(children)),
                last_status=result.status,
            )
        return self._finish(row=row, children=children, cancelled=False)

    def _save(
        self,
        checkpoint: JobCheckpoint,
        *,
        parent_id: str,
        count: int,
        next_index: int | None,
        last_status: str | None = None,
    ) -> None:
        """Checkpoint after every child, because F-20's resume point is the whole guarantee.

        The stored `next_index` is advisory — `next_child_index` recomputes it from the rows on
        the next run, and the rows are the truth. What the checkpoint buys is an operator being
        able to see how far a stalled job got without querying, which §15's unknown view needs.
        """
        state: dict[str, Any] = {
            "kind": "FETCH_CHILDREN",
            "parent_id": str(parent_id),
            "child_count": int(count),
            "next_index": next_index,
        }
        if last_status is not None:
            state["last_status"] = last_status
        checkpoint.save(state)

    # -- one child -----------------------------------------------------------

    def fetch_one(
        self,
        *,
        parent_id: str,
        child_index: int,
        platform_child_id: str,
        correlation_id: str,
        config_hash: str,
        hypothesis_version_id: str = "UNKNOWN",
        journal_row: Mapping[str, Any] | None = None,
    ) -> ChildResult:
        """Read one child, write its ledger row and its `sim_child` row, emit its events.

        Public so a `FETCH_CHILD` job can be replayed for a single index without re-walking the
        parent, which is what makes §21's "bounded then child `UNKNOWN`" a per-child policy rather
        than a per-parent one: nine children finishing cleanly must not wait behind the tenth.

        ``platform_child_id`` becomes the `child_id`. Unlike a parent — whose id we have to derive
        because a `Location` header is unparseable under S-4 — a child's id is stated by the
        platform in the body of its own parent's read, which we are allowed to read. Two ids for a
        parent and one for a child is not an inconsistency; it is which endpoint told us.
        """
        response, reason = self._read(platform_child_id)
        status, reason = self._status_from(response, reason)
        result = self._build(
            parent_id=parent_id,
            child_index=child_index,
            platform_child_id=platform_child_id,
            correlation_id=correlation_id,
            status=status,
            response=response,
            journal_row=journal_row,
        )
        self._persist(
            result=result,
            reason_code=reason,
            config_hash=config_hash,
            hypothesis_version_id=hypothesis_version_id,
        )
        return result

    def _read(self, simulation_id: str) -> tuple[PlatformResponse | None, str]:
        """Up to `CHILD_FETCH_MAX_ATTEMPTS` reads, then give up and say so.

        Three shapes are retried and the rest are not. A transport failure, a `5xx` and a `404`
        are all "ask again": the first two are the platform being unavailable, and the third is
        the platform not yet agreeing with the `children[]` array it just handed us. Every other
        non-`2xx` is an answer about our *request* rather than about the child, so it stops
        immediately and travels as its own reason code.

        A `401`/`403` is the one that stops the whole fan-out instead of becoming a row. §19 rule
        7 makes it a hold: B7 cannot re-authenticate, every remaining child would hit the same
        wall, and each one would leave a permanent `sim_child` row saying "unreadable" about a
        simulation that in fact finished. Raising leaves the fetched children as the real rows
        they are and the journal in `SENT`, so the job re-runs once B2 has fixed the session.

        Returns a response only when the read actually answered. `None` is the input to F-19's
        `UNKNOWN`, and it never means "fine".
        """
        reason = "CHILD_READ_FAILED"
        for attempt in range(1, self._max_attempts + 1):
            response = self._gateway.read_simulation(simulation_id=simulation_id)
            status = response.http_status
            if response.transport != "OK":
                reason = f"CHILD_TRANSPORT_{response.transport}"
            elif status in AUTH_STATUSES:
                self._emit(
                    "AUTH_REQUIRED",
                    {"endpoint": "simulations", "http_status": int(status or 0)},
                )
                raise AuthRequired(
                    "the platform did not accept the session on a child read",
                    reason_code="AUTH_REQUIRED",
                    endpoint="simulations",
                    http_status=int(status or 0),
                )
            elif status == NOT_FOUND:
                reason = "CHILD_404_AFTER_RETRIES"
            elif status is not None and status >= SERVER_ERROR:
                reason = f"CHILD_HTTP_{int(status)}"
            elif status is not None and status >= 400:
                return None, f"CHILD_HTTP_{int(status)}"
            else:
                return response, "CHILD_READ"
            if attempt < self._max_attempts:
                self._pause(response)
        return None, reason

    def _status_from(
        self, response: PlatformResponse | None, reason: str
    ) -> tuple[str, str]:
        """The child's status, or B7's `UNKNOWN` and the reason it could not be read.

        `map_status` raises on a ninth status and that raise stays where it is (F-13); what
        changes here is who absorbs it. Quarantining the whole attempt would strand nine finished
        research results behind a human decision over the tenth child, so the ninth status becomes
        one `UNKNOWN` child carrying `CHILD_STATUS_UNRECOGNISED` and a `status_fp6` — permanent in
        `sim_child`, visible in the event, and promotable by nothing.
        """
        if response is None:
            return status_map.CHILD_UNKNOWN, reason
        body = response.body_shape or {}
        raw = response.platform_status or body.get(STATUS_KEY)
        if raw is None:
            return status_map.CHILD_UNKNOWN, "CHILD_STATUS_ABSENT"
        if not status_map.is_known(raw):
            return status_map.CHILD_UNKNOWN, "CHILD_STATUS_UNRECOGNISED"
        return status_map.map_status(raw), reason

    def _build(
        self,
        *,
        parent_id: str,
        child_index: int,
        platform_child_id: str,
        correlation_id: str,
        status: str,
        response: PlatformResponse | None,
        journal_row: Mapping[str, Any] | None,
    ) -> ChildResult:
        """The `ChildResult`, or a quarantine when a success arrived with no alpha id.

        F-17's alpha-less success is the one child-level failure that stops the fan-out instead of
        becoming a row. Every other bad answer describes a child we can be honest about; this one
        says an alpha may exist in the account that nothing points at, and §22's whole reason for
        recomputable correlation ids is that such an alpha must remain findable. So the attempt
        goes to quarantine and the exception propagates — the operator's queue is the right place
        for "we may have created something we cannot name".

        E-37's *duplicated* alpha id stops the fan-out for the mirror-image reason, and is checked
        here rather than at persist time so that no ledger row claims two trials produced one
        alpha. See :meth:`_refuse_duplicate_alpha`.
        """
        body = {} if response is None else (response.body_shape or {})
        alpha = body.get(ALPHA_KEY)
        if alpha is not None:
            self._refuse_duplicate_alpha(
                parent_id=parent_id,
                child_id=platform_child_id,
                alpha_id=str(alpha),
                journal_row=journal_row,
                response=response,
            )
        try:
            return ChildResult(
                child_id=platform_child_id,
                parent_id=parent_id,
                child_index=child_index,
                correlation_id=correlation_id,
                alpha_id=None if alpha is None else str(alpha),
                status=status,
                simulation_path=SimulationPath.REMOTE_API,
                quota_cost=child_quota_cost(status),
                promotion_eligible=promotable(status),
                message_wrapped=None if response is None else response.message_wrapped,
                location=None if response is None else location_from(response),
                resolved_at=self._clock(),
            )
        except MalformedResponse:
            self._quarantine(
                row=journal_row,
                reason_code="CHILD_SUCCESS_WITHOUT_ALPHA",
                response=response,
            )
            raise

    def _refuse_duplicate_alpha(
        self,
        *,
        parent_id: str,
        child_id: str,
        alpha_id: str,
        journal_row: Mapping[str, Any] | None,
        response: PlatformResponse | None,
    ) -> None:
        """E-37: one alpha belongs to one child, and a second claim is a malformed response.

        Checked against the committed `sim_child` rows rather than against a set held for the
        duration of the loop, so a fan-out that resumes at child 7 still sees what children 0-6
        claimed. An in-memory set would make the guard depend on the crash having not happened.

        Checked here — inside `_build`, before `_persist` — because the ledger row is written
        first (§23.1's child-resolve unit). A duplicate detected after that write would have
        already told B5 that two trials produced one alpha, which is the specific arithmetic
        A-7 exists to prevent.

        The attempt is quarantined and `MalformedResponse` propagates. This is deliberately not a
        database constraint: a `UNIQUE(alpha_id)` would refuse the row forever, and a child row
        that can never be written is an uncounted trial (I3) with no operator path back. A
        quarantine is a question a human can answer.
        """
        claimed = self._store.child_claiming_alpha(
            parent_id=parent_id, alpha_id=alpha_id, other_than=child_id
        )
        if claimed is None:
            return
        self._quarantine(
            row=journal_row,
            reason_code="DUPLICATE_ALPHA_ACROSS_CHILDREN",
            response=response,
        )
        raise MalformedResponse(
            "the platform named one alpha for two children of the same parent",
            parent=str(parent_id),
            child_id=str(child_id),
            claimed_by=str(claimed["child_id"]),
            alpha_fp6=fp6(alpha_id),
        )

    def _persist(
        self,
        *,
        result: ChildResult,
        reason_code: str,
        config_hash: str,
        hypothesis_version_id: str,
    ) -> None:
        """Ledger first, child row second, events last (§23.1's child-resolve unit).

        The `ledger_row_key` is the platform's own simulation id for this child — the same string
        as `child_id`. §22 forbids a fresh uuid here and the reason is arithmetic: a uuid would
        make every replay of a `FETCH_CHILD` job a new trial, and B5's multiple-comparison
        correction would grow looser every time a job retried.

        `resolve_child` returning `False` is a replay, and the events are skipped with it. The
        ledger call is *not* skipped: it is keyed by the same string, so B5 decides for itself
        whether it has seen this trial, and the one thing this method must never do is assume it
        has on B5's behalf.
        """
        if self._ledger is not None:
            self._ledger(
                {
                    "ledger_row_key": result.child_id,
                    "outcome": result.status,
                    "simulation_path": result.simulation_path.value,
                    "config_hash": config_hash,
                    "hypothesis_version_id": hypothesis_version_id,
                    "correlation_id": result.correlation_id,
                    "child_index": result.child_index,
                    "alpha_id": result.alpha_id,
                    "quota_cost": result.quota_cost,
                    "reason_code": reason_code,
                }
            )
        fresh = self._store.resolve_child(
            child=result,
            ledger_row_key=result.child_id,
            resolved_at=result.resolved_at,
        )
        if not fresh:
            return
        self._emit(
            "CHILD_RESOLVED",
            {
                "child_id": result.child_id,
                "child_index": result.child_index,
                "status": result.status,
                "alpha_id": result.alpha_id,
                "quota_cost": result.quota_cost,
                "reason_code": reason_code,
                "ledger_recorded": self._ledger is not None,
            },
        )
        if status_map.is_child_unknown(result.status):
            return
        if status_map.is_warning(result.status):
            self._emit(
                "CHILD_WARNING",
                {
                    "child_id": result.child_id,
                    "alpha_id": result.alpha_id,
                    "warning_fp6": fp6(result.message_wrapped or ""),
                },
            )
        if status_map.requires_location(result.status) and result.location is not None:
            payload = {"child_id": result.child_id}
            payload.update(location_to_dict(result.location))
            self._emit("CHILD_ERROR_LOCATED", payload)

    # -- the two guards and the closing edge ---------------------------------

    def _require_matching_count(
        self,
        *,
        row: Mapping[str, Any],
        children: tuple[str, ...],
        mappings: tuple[Mapping[str, Any], ...],
    ) -> None:
        """F-17 / F-18: the index join is refused before it can attribute anything wrongly.

        Both directions are the same failure. A short `children[]` means some child we submitted
        has no id in the answer — it may exist unattributed. A long one means the platform is
        reporting a child we did not submit, and by index that child's result would be filed under
        one of ours. Neither is recoverable by arithmetic, so nothing is written: the attempt is
        quarantined and `ChildCountMismatch` propagates.

        `E-12` is the same check from the other side — a terminal parent with `children=[]` and a
        batch of four reaches this method with `len(children) == 0`.
        """
        expected = len(mappings)
        if len(children) == expected:
            return
        self._quarantine(row=row, reason_code="CHILD_COUNT_MISMATCH", response=None)
        raise ChildCountMismatch(
            "the platform reported a different number of children than we submitted",
            reason_code="CHILD_COUNT_MISMATCH",
            parent=str(row["parent_id"]),
            reported=len(children),
            submitted=expected,
        )

    def _quarantine(
        self,
        *,
        row: Mapping[str, Any] | None,
        reason_code: str,
        response: PlatformResponse | None,
    ) -> None:
        """`SENT → UNKNOWN` plus an open quarantine, and a no-op when that already happened.

        The state is checked first because `UNKNOWN` has no self-edge and a terminal state has no
        edge at all (§8.1). A `FETCH_CHILDREN` job is re-run — that is B4's normal behaviour — so
        a second pass over a parent whose count mismatch was already recorded must add nothing
        rather than raise on an illegal transition.

        Resources stay held, which is `mark_unknown`'s only option and the right one. The parent is
        terminal and its quota is spent, but the *reservation* is what the journal tracks, and
        releasing it here would report a batch as settled while its children are unattributed.
        """
        if row is None:
            return
        key = str(row["idempotency_key"])
        attempt_ordinal = int(row["attempt_ordinal"] or 1)
        state = self._journal.state(key, attempt_ordinal)
        if state != "SENT":
            return
        batch = self._store.batch(str(row["batch_id"]))
        self._journal.mark_unknown(
            idempotency_key=key,
            attempt_ordinal=attempt_ordinal,
            batch_hash="" if batch is None else str(batch["batch_hash"]),
            reason_code=reason_code,
            occurred_at=self._clock(),
            held_units=0 if batch is None else int(batch["size"] or 0),
            http_status=None if response is None else response.http_status,
            platform_status=None if response is None else response.platform_status,
        )

    def _finish(
        self,
        *,
        row: Mapping[str, Any],
        children: tuple[str, ...],
        cancelled: bool,
    ) -> tuple[ChildResult, ...]:
        """Return every child, and take `SENT → RESOLVED` only when every child is in.

        The fan-out state moves to `CHILDREN_FETCHED` and the journal to `RESOLVED` in that order,
        for the same reason the quarantine writes its attempt row before its resolution: a crash
        between them leaves a parent marked fetched with a `SENT` journal, which the next run
        closes from the rows it can see. The other order would release the reservation while the
        parent still claimed children were outstanding.

        A partial fan-out — cancelled, or short because a child is missing from the store —
        resolves nothing and emits `CHILDREN_PENDING` with the count still outstanding. §21's
        "bounded then child `UNKNOWN`" means an unreadable child still produces a row, so a short
        result here is always cancellation or a crash, never a child we gave up on.
        """
        parent_id = str(row["parent_id"])
        results = tuple(
            child_result_from_row(stored) for stored in self._store.children_for(parent_id)
        )
        outstanding = len(children) - len(results)
        if outstanding > 0 or cancelled:
            self._emit(
                "CHILDREN_PENDING",
                {
                    "parent_id": parent_id,
                    "pending_count": max(outstanding, 0),
                    "child_count": len(children),
                },
            )
            return results
        self._store.record_fanout_state(
            parent_id=parent_id,
            fanout_state="CHILDREN_FETCHED",
            child_count=len(children),
        )
        key = str(row["idempotency_key"])
        attempt_ordinal = int(row["attempt_ordinal"] or 1)
        if self._journal.state(key, attempt_ordinal) == "SENT":
            self._journal.resolve(
                idempotency_key=key,
                attempt_ordinal=attempt_ordinal,
                reason_code="CHILDREN_FETCHED",
                occurred_at=self._clock(),
            )
            self._emit(
                "SUBMISSION_RESOLVED",
                {
                    "idempotency_key": key,
                    "reason_code": "CHILDREN_FETCHED",
                    "resolution": "CHILDREN_FETCHED",
                },
            )
        counts = tally(results)
        self._emit(
            "CHILD_FANOUT_COMPLETED",
            {
                "parent_id": parent_id,
                "child_count": len(children),
                "statuses": counts,
                "unknown_count": counts.get(status_map.CHILD_UNKNOWN, 0),
            },
        )
        return results
