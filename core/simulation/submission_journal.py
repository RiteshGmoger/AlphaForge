"""The write-ahead journal as one object: `INTENT` before the POST, one transition after (§6.3).

Impure — it writes. It is the only thing in B7 that decides *which* edge a platform response
implies, and that decision is a resource decision rather than a severity one:

| classification | edge | reservation |
|---|---|---|
| `VALIDATION` | `REJECTED` | released — a 400 proves nothing was created |
| `RESOURCE` | stays `INTENT`, a shrink follows | held |
| `RETRYABLE` | stays `INTENT`, backoff follows | held |
| `UNKNOWN` | `UNKNOWN` + quarantine | **held** |

Two of those rows do nothing to the journal at all, and that is the point. A retryable
failure has not resolved the attempt — the same `idempotency_key` is still the live one, and
moving it to a terminal state would make the retry look like a second submission. Only a
proven outcome moves the row.

Why a class and not four functions. §9.2 gives `multisim_client.submit` a `journal` argument
whose precondition is "an `INTENT` row exists for this key and is in state `INTENT`", and its
postcondition is "exactly one journal transition". Both are properties of a *sequence* of
writes, so the sequence needs an owner that can be handed to the client and asserted against
in a test. The store underneath stays the authority; this adds the edge choice, the event, and
nothing else.

The ordering inside :meth:`mark_unknown` is deliberate and is the one place a crash window is
chosen on purpose. The journal moves first, then the quarantine opens. A crash between them
leaves a journal row that says `UNKNOWN` with `resources_held=1` and no quarantine row — which
§24 step 5 finds and re-opens. The other order would leave a quarantine for an attempt the
journal still calls `INTENT`, and an `INTENT` is a row a retry is entitled to reuse.
"""

from __future__ import annotations

from typing import Any, Callable, Mapping

from .contracts import Batch, Classification, SubmissionIntent, is_terminal_journal_state
from .errors import JournalMissing, JournalStateError
from .sim_store import SimStore

#: B6's event seam, unchanged: an injected callable, not a bus. A module that imports a bus
#: cannot be tested without one, and B7's events are the audit trail (§26) — they have to be
#: observable from a test that holds nothing but the store.
EventSink = Callable[[str, Mapping[str, Any]], None]

#: Which classifications resolve the attempt and which leave it live. Written as a mapping so
#: a sixth `Classification` added to B2 surfaces as a `KeyError` in :meth:`edge_for` rather
#: than as a silent fall-through to "leave it alone", which is the arm that holds quota forever.
_EDGE_BY_CLASSIFICATION: dict[Classification, str | None] = {
    Classification.VALIDATION: "REJECTED",
    Classification.RESOURCE: None,
    Classification.RETRYABLE: None,
    Classification.TERMINAL: None,
    Classification.UNKNOWN: "UNKNOWN",
}


def edge_for(classification: Any) -> str | None:
    """The journal edge a classification implies, or `None` when the attempt stays live.

    `None` is a real answer here, not a missing one. `RESOURCE` and `RETRYABLE` both mean "this
    attempt has not finished" — the shrink ladder and the backoff both resubmit under the *same*
    `idempotency_key`, so a terminal edge would make the retry a different submission.
    """
    key = classification if isinstance(classification, Classification) else Classification(
        str(getattr(classification, "value", classification))
    )
    return _EDGE_BY_CLASSIFICATION[key]


class SubmissionJournal:
    """§6.3's write-ahead journal over a `SimStore`.

    Holds no clock and no gateway. Every timestamp is an argument for the same reason the store
    takes them (a run has to be replayable), and there is no client here at all because §23.2
    puts the POST strictly between two transactions — a journal that could POST could do it
    inside one.
    """

    def __init__(self, store: SimStore, *, on_event: EventSink | None = None) -> None:
        self._store = store
        self._on_event = on_event

    @property
    def store(self) -> SimStore:
        """The underlying store, for the reads a caller is entitled to make directly."""
        return self._store

    def _emit(self, name: str, payload: Mapping[str, Any]) -> None:
        if self._on_event is not None:
            self._on_event(name, dict(payload))

    # -- before the POST -----------------------------------------------------

    def record_intent(
        self, *, intent: SubmissionIntent, batch: Batch, reserved_units: int
    ) -> bool:
        """Write the `INTENT` row and everything reconciliation will need. `False` on a replay.

        ``reserved_units`` is checked against the batch rather than stored, because §9.2's
        precondition is that the reservation covers exactly `len(batch.children)` units. A
        reservation for fewer units than the batch has children is an over-submission that the
        platform will happily accept and the quota ledger will under-count.
        """
        if int(reserved_units) != len(batch.children):
            raise JournalStateError(
                "the reservation does not cover the batch",
                reason_code="RESERVATION_SIZE_MISMATCH",
                reserved=int(reserved_units),
                children=len(batch.children),
            )
        existing = self._store.journal_row(intent.idempotency_key, intent.attempt_ordinal)
        if existing is not None:
            # A replay, not a refusal. `SUBMIT_BATCH` is a B4 job and B4 jobs are re-run; the
            # store would raise `SubmissionAlreadyOpen` here, which is the right answer for a
            # *new* intent and the wrong one for the second run of the same job.
            return False
        self._store.record_intent(intent=intent, batch=batch)
        self._emit(
            "SUBMISSION_INTENT_RECORDED",
            {
                "idempotency_key": intent.idempotency_key,
                "attempt_ordinal": int(intent.attempt_ordinal),
                "batch_hash": intent.batch_hash,
                "reserved_units": int(reserved_units),
                "hypothesis_version_id": intent.hypothesis_version_id,
            },
        )
        return True

    # -- after the POST ------------------------------------------------------

    def mark_sent(
        self,
        *,
        intent: SubmissionIntent,
        parent_id: str,
        progress_url: str | None,
        status: str,
        batch_id: str,
        observed_at: str,
        child_count: int,
        http_status: int | None = None,
    ) -> bool:
        """The `SENT` edge and the parent row. `False` if this parent was already registered.

        `progress_url` is passed through and never logged (S-4, §19): the event below carries the
        parent id, which is the identifier an operator can act on, and no URL at all.
        """
        fresh = self._store.register_parent(
            idempotency_key=intent.idempotency_key,
            attempt_ordinal=intent.attempt_ordinal,
            parent_id=parent_id,
            progress_url=progress_url,
            status=status,
            batch_id=batch_id,
            observed_at=observed_at,
            http_status=http_status,
        )
        if fresh:
            self._emit(
                "SUBMISSION_SENT",
                {
                    "idempotency_key": intent.idempotency_key,
                    "parent_id": parent_id,
                    "child_count": int(child_count),
                    "hypothesis_version_id": intent.hypothesis_version_id,
                },
            )
            self._emit(
                "PARENT_REGISTERED",
                {"parent_id": parent_id, "batch_id": batch_id, "status": status},
            )
        return fresh

    def mark_rejected(
        self,
        *,
        idempotency_key: str,
        attempt_ordinal: int,
        reason_code: str,
        occurred_at: str,
        field_scoped_error_count: int = 0,
        classification: Any = Classification.VALIDATION,
        http_status: int | None = None,
        platform_status: str | None = None,
    ) -> str:
        """The `REJECTED` edge. The one edge that releases the reservation.

        It releases because a 400 is *proof*: `2.md:4808` returns field-scoped errors, which the
        platform can only produce by having parsed and refused the request. Nothing was created,
        so holding the units would strand quota on work that will never exist.

        ``field_scoped_error_count`` is a count and not the errors. The errors themselves are
        platform text; they reach the operator through the wrapped, redacted path (S-5) and never
        through an event payload a dozen consumers will log (§10).

        ``classification`` defaults to `VALIDATION` because that is the only classification that
        *routes* here on its own (`edge_for`). It is settable for the one caller that closes an
        attempt honestly without a validation error having occurred: §9.6's shrink ladder, which
        retires a `RESOURCE` attempt in favour of the smaller batches it replaced it with. Labelling
        that closure `VALIDATION` would tell an operator reading the transition history that the
        platform refused the request's shape, which it did not.
        """
        label = str(getattr(classification, "value", classification))
        previous = self._store.transition_journal(
            idempotency_key=idempotency_key,
            attempt_ordinal=attempt_ordinal,
            to_state="REJECTED",
            reason_code=reason_code,
            occurred_at=occurred_at,
            classification=label,
            http_status=http_status,
            platform_status=platform_status,
            release_resources=True,
        )
        self._emit(
            "SUBMISSION_REJECTED",
            {
                "idempotency_key": idempotency_key,
                "reason_code": reason_code,
                "field_scoped_error_count": int(field_scoped_error_count),
            },
        )
        return previous

    def mark_unknown(
        self,
        *,
        idempotency_key: str,
        attempt_ordinal: int,
        batch_hash: str,
        reason_code: str,
        occurred_at: str,
        held_units: int,
        classification: Any = Classification.UNKNOWN,
        reservation_id: str | None = None,
        http_status: int | None = None,
        platform_status: str | None = None,
    ) -> str:
        """The `UNKNOWN` edge, then the quarantine. Resources stay held, by construction.

        There is no `release_resources` argument. The store refuses `release_resources=True` into
        `UNKNOWN` and this method never offers it, so the two mechanisms agree and neither one
        depends on a caller remembering §20.1's asymmetry: a wrongly-held reservation costs
        throughput, a wrongly-released one costs a duplicate alpha that can never be deleted.

        Journal first, quarantine second — see the module docstring for why that window is the
        survivable one.
        """
        label = str(getattr(classification, "value", classification))
        previous = self._store.transition_journal(
            idempotency_key=idempotency_key,
            attempt_ordinal=attempt_ordinal,
            to_state="UNKNOWN",
            reason_code=reason_code,
            occurred_at=occurred_at,
            classification=label,
            http_status=http_status,
            platform_status=platform_status,
        )
        self._emit(
            "SUBMISSION_UNKNOWN",
            {
                "idempotency_key": idempotency_key,
                "classification": label,
                "held_units": int(held_units),
            },
        )
        opened = self._store.open_quarantine(
            idempotency_key=idempotency_key,
            attempt_ordinal=attempt_ordinal,
            batch_hash=batch_hash,
            reason_code=reason_code,
            opened_at=occurred_at,
            reservation_id=reservation_id,
        )
        if opened:
            self._emit(
                "QUARANTINE_OPENED",
                {"idempotency_key": idempotency_key, "reason_code": reason_code},
            )
        return previous

    def apply(
        self,
        *,
        intent: SubmissionIntent,
        classification: Any,
        reason_code: str,
        occurred_at: str,
        held_units: int,
        http_status: int | None = None,
        platform_status: str | None = None,
    ) -> str | None:
        """Take whichever edge ``classification`` implies, or none. Returns the new state.

        The `SENT` edge is deliberately not reachable from here: it needs a `parent_id` and a
        `progress_url` that only a 2xx carries, so it has its own method with its own required
        arguments rather than an optional pair on this one.
        """
        target = edge_for(classification)
        if target is None:
            return None
        if target == "REJECTED":
            self.mark_rejected(
                idempotency_key=intent.idempotency_key,
                attempt_ordinal=intent.attempt_ordinal,
                reason_code=reason_code,
                occurred_at=occurred_at,
                http_status=http_status,
                platform_status=platform_status,
            )
            return "REJECTED"
        self.mark_unknown(
            idempotency_key=intent.idempotency_key,
            attempt_ordinal=intent.attempt_ordinal,
            batch_hash=intent.batch_hash,
            reason_code=reason_code,
            occurred_at=occurred_at,
            held_units=held_units,
            classification=classification,
            reservation_id=intent.reservation_id,
            http_status=http_status,
            platform_status=platform_status,
        )
        return "UNKNOWN"

    def resolve(
        self,
        *,
        idempotency_key: str,
        attempt_ordinal: int,
        reason_code: str,
        occurred_at: str,
        release_resources: bool = True,
    ) -> str:
        """`SENT → RESOLVED`: the parent reached a terminal status and its children were read.

        This is the only edge that releases resources on a *success*, and it is the last write
        of an attempt's life — after it, `sim_journal_open` no longer holds a row for the key, so
        a new `attempt_ordinal` may be opened by a named human (§18, §23.4).
        """
        return self._store.transition_journal(
            idempotency_key=idempotency_key,
            attempt_ordinal=attempt_ordinal,
            to_state="RESOLVED",
            reason_code=reason_code,
            occurred_at=occurred_at,
            release_resources=release_resources,
        )

    # -- reads ---------------------------------------------------------------

    def state(self, idempotency_key: str, attempt_ordinal: int) -> str:
        """The current journal state, or a `JournalMissing`.

        Raising rather than returning `None` because every caller of this is about to make a
        resource decision, and `None` compared against a state string is silently false.
        """
        row = self._store.journal_row(idempotency_key, attempt_ordinal)
        if row is None:
            raise JournalMissing(
                "no journal row for this attempt",
                reason_code="JOURNAL_ROW_MISSING",
                attempt_ordinal=int(attempt_ordinal),
            )
        return str(row["state"])

    def require_intent(self, idempotency_key: str, attempt_ordinal: int) -> None:
        """§9.2's precondition, as a check the client calls rather than a comment.

        A submit against a row already in `SENT` would POST a batch that is already in flight,
        and the platform has no way to tell us it is the same one.
        """
        current = self.state(idempotency_key, attempt_ordinal)
        if current != "INTENT":
            raise JournalStateError(
                "a submission needs an INTENT row",
                reason_code="JOURNAL_NOT_INTENT",
                state=current,
                attempt_ordinal=int(attempt_ordinal),
            )

    def open_attempts(self) -> tuple[dict[str, Any], ...]:
        """Every non-terminal attempt, from `sim_journal_open` (§23.4)."""
        return self._store.open_attempts()

    def unknown_attempts(self) -> tuple[dict[str, Any], ...]:
        """Every attempt whose outcome we do not know. §24's reconciliation input."""
        return self._store.journal_rows_in_state("UNKNOWN")

    def sent_attempts(self) -> tuple[dict[str, Any], ...]:
        """Every attempt that is in flight and provably landed."""
        return self._store.journal_rows_in_state("SENT")

    def is_settled(self, idempotency_key: str, attempt_ordinal: int) -> bool:
        """Whether the attempt reached `RESOLVED` or `REJECTED`."""
        return is_terminal_journal_state(self.state(idempotency_key, attempt_ordinal))
