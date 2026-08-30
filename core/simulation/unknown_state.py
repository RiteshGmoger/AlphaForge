"""The quarantine: two ways out, and no timer (§5.4, §8.5, §25).

Impure — it writes. Everything here exists to make one sentence true: *holding is cheap, a
duplicate alpha is forever*. §20.1 states the asymmetry and §25 states the consequence, and
this module is where the consequence is spent.

The state machine has no third exit::

    OPEN → (reconciliation attempt)* → RESOLVED_BY_READ
                                     → RESOLVED_BY_HUMAN

There is no auto-clearing state, no assumed-failure state, and no elapsed-time argument
anywhere in this file. §40.2 greps this module for the words that would name one, so the grep
comes back empty — and the grep is the point rather than the guard: an unknown that ages into
"probably fine" is how a duplicate alpha enters the system, and it enters permanently because
the platform has no delete.

What this module adds over :class:`~core.simulation.sim_store.SimStore`, which already has
`open_quarantine`, `record_reconciliation_attempt` and `resolve_quarantine`:

**Every attempt is recorded, including the ones that concluded nothing.** :meth:`record` takes
a `ReconciliationOutcome` and writes a row whether or not it was conclusive, then resolves
*only* when the outcome says so. The store would let a caller resolve without ever writing an
attempt; §8.5 requires the history of "we looked and could not tell" to be visible, because
that history is what an operator reads before making the human decision.

**A deterministic `attempt_id`.** Two runs of §24's startup reconciliation that read the same
thing must write the same row, or a restart loop inflates `attempt_count` without learning
anything. The id comes from `(idempotency_key, attempt_ordinal, evidence_kind, observed_at)`
through B7's one `sha256`, so a genuinely new observation at a new timestamp is a new row and
a replay of the same observation is a replay.

**The resubmission block, as a callable.** §5.4's "no equivalent batch may be resubmitted"
is enforced by the `idempotency_key` in the schema, but a caller that wants to know *before*
it packs a batch has to ask something. :meth:`blocks` is that question, and it answers from
the quarantine table rather than from a cache.

The evidence kinds are §25's three and no more. `PROGRESS_READ` is a read of a
`progress_url` we already hold — including the `404` that proves nothing was created
(§30.3). `ALPHA_LOOKUP` is a scoped lookup by a pre-computed correlation id. `HUMAN` is a
named person. `NONE` is what an inconclusive attempt carries, and it is the one kind that
cannot resolve anything: `ReconciliationOutcome.__post_init__` already refuses it, and
:meth:`record` never tries.
"""

from __future__ import annotations

from typing import Any, Callable, Mapping

from .contracts import ReconciliationOutcome
from .determinism import digest
from .errors import AuditRequired, EvidenceRequired, JournalStateError
from .sim_store import SimStore
from .submission_journal import SubmissionJournal

#: B6's event seam, unchanged: an injected callable rather than an imported bus.
EventSink = Callable[[str, Mapping[str, Any]], None]

#: §25's three ways to know something, plus the absence of one. A fourth kind would be a
#: fourth way to resolve a quarantine, which §25 does not have.
EVIDENCE_KINDS: tuple[str, ...] = ("PROGRESS_READ", "ALPHA_LOOKUP", "HUMAN", "NONE")

#: The two resolutions, and the reason there is no third. Kept as a tuple so a future
#: `RESOLVED_BY_TIMEOUT` cannot be added by a caller passing a string.
RESOLUTIONS: tuple[str, ...] = ("RESOLVED_BY_READ", "RESOLVED_BY_HUMAN")

#: Which journal state a resolution is allowed to land in. `RESOLVED` means "we know what
#: exists"; `REJECTED` means "we know nothing was created". Both are knowledge. `SENT` is not
#: a resolution — a quarantine that goes back to `SENT` is still a quarantine.
RESOLVABLE_JOURNAL_STATES: tuple[str, ...] = ("RESOLVED", "REJECTED")


def attempt_id_for(
    *,
    idempotency_key: str,
    attempt_ordinal: int,
    evidence_kind: str,
    observed_at: str,
) -> str:
    """The deterministic id for one reconciliation attempt.

    Derived rather than random for the same reason a correlation id is (§5.2): §24 runs at
    every startup, and a crash loop that writes a fresh random row per boot buries the two
    attempts that actually observed something under fifty that observed nothing.

    ``observed_at`` is part of the material, so reading the same `progress_url` at a later
    timestamp *is* a new attempt. That is correct — it is a new observation of a state that
    may have changed.
    """
    return digest(
        {
            "idempotency_key": str(idempotency_key),
            "attempt_ordinal": int(attempt_ordinal),
            "evidence_kind": str(evidence_kind),
            "observed_at": str(observed_at),
        }
    )[:32]


class Quarantine:
    """§5.4's quarantine over a `SimStore`, with the journal for the resolving edge.

    Holds no clock and no gateway. The reads happen in `reconciler.py`, which owns the
    `PlatformGateway`; this object only records what a read concluded. Splitting them is what
    lets a test drive every branch of the resolution logic with no platform at all.
    """

    def __init__(
        self, journal: SubmissionJournal, *, on_event: EventSink | None = None
    ) -> None:
        self._journal = journal
        self._store: SimStore = journal.store
        self._on_event = on_event

    @property
    def journal(self) -> SubmissionJournal:
        """The journal this quarantine resolves through."""
        return self._journal

    @property
    def store(self) -> SimStore:
        """The underlying store, for the reads a caller is entitled to make directly."""
        return self._store

    def _emit(self, name: str, payload: Mapping[str, Any]) -> None:
        if self._on_event is not None:
            self._on_event(name, dict(payload))

    # -- opening -------------------------------------------------------------

    def open(
        self,
        *,
        idempotency_key: str,
        attempt_ordinal: int,
        batch_hash: str,
        reason_code: str,
        opened_at: str,
        reservation_id: str | None = None,
    ) -> bool:
        """Open a quarantine for an already-`UNKNOWN` attempt. `False` on a replay.

        The journal state is checked first, because a quarantine over an `INTENT` row is worse
        than no quarantine at all: a retry is entitled to reuse an `INTENT`, so the quarantine
        would sit next to a live attempt and describe nothing.

        Normal flow never calls this — `SubmissionJournal.mark_unknown` does both writes in
        the right order. This is §24 step 5's repair path, for the crash window that module
        chose on purpose: a journal row that says `UNKNOWN` with no quarantine beside it.
        """
        state = self._journal.state(idempotency_key, attempt_ordinal)
        if state != "UNKNOWN":
            raise JournalStateError(
                "a quarantine belongs to an UNKNOWN attempt",
                reason_code="QUARANTINE_STATE_MISMATCH",
                state=state,
                attempt_ordinal=int(attempt_ordinal),
            )
        opened = self._store.open_quarantine(
            idempotency_key=idempotency_key,
            attempt_ordinal=attempt_ordinal,
            batch_hash=batch_hash,
            reason_code=reason_code,
            opened_at=opened_at,
            reservation_id=reservation_id,
        )
        if opened:
            self._emit(
                "QUARANTINE_OPENED",
                {"idempotency_key": idempotency_key, "reason_code": reason_code},
            )
        return opened

    # -- attempting ----------------------------------------------------------

    def record(self, outcome: ReconciliationOutcome) -> bool:
        """Write the attempt row, and resolve only if the outcome says to. `False` on a replay.

        The order is attempt-then-resolution and it is not interchangeable. A crash between
        them leaves an attempt row that says what we read and a quarantine still `OPEN` —
        which §24 re-reads, reaching the same conclusion from the same evidence. The other
        order would leave a resolved quarantine whose justification was never written down,
        and §26 requires the audit row for every quarantine resolution.

        An inconclusive outcome is a full stop here: the row lands, `attempt_count` rises, and
        the hold is untouched. §9.10's "never releases quota on an inconclusive read" is that
        absence of an else-branch.
        """
        if outcome.evidence_kind not in EVIDENCE_KINDS:
            raise EvidenceRequired(
                "unrecognised evidence kind",
                reason_code="EVIDENCE_KIND_UNKNOWN",
                evidence_kind=str(outcome.evidence_kind),
            )
        row = self._store.quarantine(outcome.idempotency_key)
        if row is None:
            raise JournalStateError(
                "no open quarantine for this attempt",
                reason_code="QUARANTINE_MISSING",
                idempotency_key=str(outcome.idempotency_key),
            )
        attempt_ordinal = int(row["attempt_ordinal"])
        observed_at = str(outcome.observed_at or "")
        if not observed_at.strip():
            raise EvidenceRequired(
                "a reconciliation attempt is an observation and needs its timestamp",
                reason_code="RECONCILIATION_TIME_REQUIRED",
                idempotency_key=str(outcome.idempotency_key),
            )
        attempt_id = outcome.attempt_id or attempt_id_for(
            idempotency_key=outcome.idempotency_key,
            attempt_ordinal=attempt_ordinal,
            evidence_kind=outcome.evidence_kind,
            observed_at=observed_at,
        )
        fresh = self._store.record_reconciliation_attempt(
            attempt_id=attempt_id,
            idempotency_key=outcome.idempotency_key,
            attempted_at=observed_at,
            evidence_kind=outcome.evidence_kind,
            reason_code=outcome.reason_code,
            conclusive=bool(outcome.conclusive),
            resolution=outcome.resolution if outcome.conclusive else None,
            resolved_state=outcome.resolved_state if outcome.conclusive else None,
            human_id=outcome.human_id,
        )
        if fresh:
            self._emit(
                "RECONCILIATION_ATTEMPTED",
                {
                    "idempotency_key": outcome.idempotency_key,
                    "attempt_id": attempt_id,
                    "evidence_kind": outcome.evidence_kind,
                    "conclusive": bool(outcome.conclusive),
                    "reason_code": outcome.reason_code,
                },
            )
        if not outcome.conclusive:
            return fresh
        # The resolution runs even on a replay, and that is the crash-recovery path rather than
        # an oversight: the window this method chose leaves the attempt row written and the
        # quarantine `OPEN`, so the re-run has to be allowed past the replay check to finish
        # the job. `resolve_quarantine`'s compare-and-swap is what makes the second pass safe.
        self._resolve(
            outcome=outcome,
            attempt_id=attempt_id,
            attempt_ordinal=attempt_ordinal,
            observed_at=observed_at,
        )
        return fresh

    def _resolve(
        self,
        *,
        outcome: ReconciliationOutcome,
        attempt_id: str,
        attempt_ordinal: int,
        observed_at: str,
    ) -> None:
        """The resolving write: one transaction, then the events.

        `SimStore.resolve_quarantine` moves the journal, closes the quarantine row, releases the
        hold and writes the audit row together, so this method does **not** call `mark_rejected`
        or `resolve` first. Doing both would take the edge twice — the second one a self-edge the
        store permits for repair — and leave a `REJECTED → REJECTED` row claiming a move that
        never happened. One atomic write also removes the window the two-call version had to
        reason about: there is no state where the journal has moved and the quarantine has not.

        The replay check is the openness of the quarantine row, and it is checked before the write
        rather than caught after: `resolve_quarantine`'s `WHERE state='OPEN'` compare-and-swap
        raises `LOST_COMPARE_AND_SWAP` on a closed row, and a replay is not a lost race.
        """
        if outcome.resolution not in RESOLUTIONS:
            raise EvidenceRequired(
                "a quarantine resolves by read or by human, and by nothing else",
                reason_code="QUARANTINE_RESOLUTION_INVALID",
                resolution=str(outcome.resolution),
            )
        resolved_state = str(outcome.resolved_state or "")
        if resolved_state not in RESOLVABLE_JOURNAL_STATES:
            raise JournalStateError(
                "a resolution names what exists or names that nothing does",
                reason_code="QUARANTINE_RESOLVED_STATE_INVALID",
                resolved_state=resolved_state or "-",
            )
        if outcome.resolution == "RESOLVED_BY_HUMAN" and not str(outcome.human_id or "").strip():
            raise AuditRequired(
                "a human resolution names a human",
                reason_code="QUARANTINE_HUMAN_ID_REQUIRED",
                idempotency_key=str(outcome.idempotency_key),
            )
        row = self._store.quarantine(outcome.idempotency_key)
        if row is not None and str(row["state"]) != "OPEN":
            return
        # §25: releasing is only safe once we know. `REJECTED` means nothing was created and the
        # units are free; `RESOLVED` means the children exist and were read, so the reservation
        # has done its job. Both release — the hold exists for *not knowing*.
        self._store.resolve_quarantine(
            idempotency_key=outcome.idempotency_key,
            attempt_ordinal=attempt_ordinal,
            state=outcome.resolution,
            resolution_reason=outcome.reason_code,
            resolved_state=resolved_state,
            evidence_kind=outcome.evidence_kind,
            resolved_at=observed_at,
            human_id=outcome.human_id,
            attempt_id=attempt_id,
            release_resources=True,
        )
        if resolved_state == "REJECTED":
            self._emit(
                "SUBMISSION_REJECTED",
                {
                    "idempotency_key": outcome.idempotency_key,
                    "reason_code": outcome.reason_code,
                    "field_scoped_error_count": 0,
                },
            )
        else:
            self._emit(
                "SUBMISSION_RESOLVED",
                {
                    "idempotency_key": outcome.idempotency_key,
                    "reason_code": outcome.reason_code,
                    "resolution": outcome.resolution,
                },
            )
        self._emit(
            "QUARANTINE_RESOLVED",
            {
                "idempotency_key": outcome.idempotency_key,
                "resolution": outcome.resolution,
                "resolved_state": resolved_state,
                "evidence_kind": outcome.evidence_kind,
                "human_id": outcome.human_id,
            },
        )

    def resolve_by_human(
        self,
        *,
        idempotency_key: str,
        human_id: str,
        reason_code: str,
        resolved_state: str,
        decided_at: str,
    ) -> ReconciliationOutcome:
        """§5.4's second exit: a named person decides, and the decision is an audit row.

        Routed through :meth:`record` rather than writing directly, so a human decision leaves
        the same attempt row a read would. An operator reading the history should see the
        decision in the same list as the reads that could not close it — that list is the
        justification for the decision.
        """
        outcome = ReconciliationOutcome(
            idempotency_key=idempotency_key,
            attempt_id="",
            conclusive=True,
            resolution="RESOLVED_BY_HUMAN",
            evidence_kind="HUMAN",
            resolved_state=resolved_state,  # type: ignore[arg-type]
            reason_code=reason_code,
            human_id=human_id,
            observed_at=decided_at,
        )
        self.record(outcome)
        return outcome

    # -- reads ---------------------------------------------------------------

    def blocks(self, idempotency_key: str) -> bool:
        """Whether an open quarantine forbids resubmitting this batch (§5.4).

        Asked before packing rather than discovered at the INSERT, because a caller that finds
        out from an `IntegrityError` has already spent a reservation.
        """
        row = self._store.quarantine(idempotency_key)
        return row is not None and str(row["state"]) == "OPEN"

    def open_quarantines(self) -> tuple[dict[str, Any], ...]:
        """Every unresolved quarantine — the operator's queue and §24's work list."""
        return self._store.open_quarantines()

    def holding_resources(self) -> tuple[dict[str, Any], ...]:
        """Every quarantine still holding quota, for §27's held-units figure."""
        return self._store.quarantines_holding_resources()

    def attempts(self, idempotency_key: str) -> tuple[dict[str, Any], ...]:
        """The append-only attempt history, oldest first (§8.5)."""
        return self._store.reconciliation_attempts(idempotency_key)

    def describe(self, idempotency_key: str) -> dict[str, Any]:
        """The UI's unknown view (§15): the quarantine, its attempts, and what it is holding.

        No verdict field and no "probably" — the mapping says what is known and lists what was
        tried. A UI that wants to show a guess has to invent it itself, which is exactly the
        friction §25 asks for.
        """
        row = self._store.quarantine(idempotency_key)
        if row is None:
            return {
                "idempotency_key": idempotency_key,
                "quarantined": False,
                "attempts": (),
            }
        attempts = self.attempts(idempotency_key)
        return {
            "idempotency_key": idempotency_key,
            "quarantined": True,
            "state": str(row["state"]),
            "reason_code": row["reason_code"],
            "opened_at": row["opened_at"],
            "attempt_count": int(row["attempt_count"] or 0),
            "last_attempt_at": row["last_attempt_at"],
            "resources_held": bool(row["resources_held"]),
            "resolved_state": row["resolved_state"],
            "resolution_reason": row["resolution_reason"],
            "human_id": row["human_id"],
            "evidence_kind": row["evidence_kind"],
            "attempts": tuple(
                {
                    "attempt_id": attempt["attempt_id"],
                    "attempted_at": attempt["attempted_at"],
                    "evidence_kind": attempt["evidence_kind"],
                    "conclusive": bool(attempt["conclusive"]),
                    "reason_code": attempt["reason_code"],
                }
                for attempt in attempts
            ),
        }
