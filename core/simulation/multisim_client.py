"""The POST, which this module does not perform (§9.2, I2).

Impure — it journals. It does not open a socket, and there is no HTTP library in its imports
(S-1). The Quartermaster is the only egress in the system, so what this module actually is: the
piece that puts a journal `INTENT` on one side of B3's `submit` and exactly one journal
transition on the other.

The whole value is in that sandwich. §23.2 forbids an HTTP call inside an open transaction, so
the sequence is three steps with a commit between each::

    txn 1   INTENT + batch + children + correlation ids     (already committed by the caller)
    ----    POST, outside any transaction, through B3
    txn 2   exactly one journal transition

A crash in the middle leaves the `INTENT` row, and an `INTENT` row is the entire reason the
crash is survivable: it says "a POST may have happened for this key", which is enough to
quarantine instead of guessing (§3.3).

**Translating B3's answer into a journal edge.** B3 returns a `SubmissionResult` whose `state`
is B3's own vocabulary, not B7's. The mapping is deliberately not a dict — each arm needs a
sentence, because each is a resource decision:

| B3 state | edge | why |
|---|---|---|
| `SUBMITTED` + `progress_url` | `SENT` | a `201` with a `Location` is proof it landed |
| `FAILED` / `PRE_ACCEPTANCE_FAILURE` | `REJECTED` | a `4xx`; B3 already released, nothing was created |
| `UNKNOWN_EXTERNAL_STATE` | `UNKNOWN` | timeout, `5xx`, or a `2xx` with no `Location` (F-9) |
| `SUBMITTING` | `UNKNOWN` | B3 died between the state change and the response |
| anything else | `UNKNOWN` | S-14: an unrecognised answer takes the conservative branch |

There is no arm that leaves the journal untouched on a definitive answer, and no arm that
releases a reservation without proof. A `429` or a `401` never reaches those rows at all: B3
turns the first into a backoff and raises on the second, and both classify `RETRYABLE`, which
means the attempt stays `INTENT` and the same `idempotency_key` is still the live one.

**`parent_id` is ours, not the platform's.** At `SENT` time the only thing the platform has
given us is a `Location` header, and S-4 forbids parsing one. So the parent row is keyed by
:func:`parent_handle`, derived from `(idempotency_key, attempt_ordinal)` — recomputable, which
is what lets reconciliation find the row again after a crash. The platform states its own id in
the body of a progress read (`2.md:4884`), and `SimStore.note_platform_parent_id` records it
there. Two ids, both real, neither guessed.

**S-3, as a runtime check.** The handle this module accepts is a `Protocol` with one method.
:func:`refuse_session_shaped` walks the object it was actually handed and refuses anything with
a session-shaped attribute, because a `Protocol` is a type-checker's opinion and the wide
`Quartermaster` — which does hold a session — satisfies it structurally.
"""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable

from ..evidence.redaction import FENCE_OPEN
from ..worldquant.capability_profile import MULTISIM_MAX_CHILDREN
from .classify import classify
from .contracts import Batch, Classification, PlatformResponse, SubmissionIntent, Wrapped
from .determinism import digest
from .errors import MultisimSizeError, QuartermasterBypass, TransactionBoundaryViolation
from .submission_journal import SubmissionJournal

#: Attribute names that mean the credential boundary has leaked (S-3, §19 rule 1). Checked
#: against the handle at call time rather than trusted from the type annotation.
SESSION_SHAPED: tuple[str, ...] = (
    "session", "cookies", "cookiejar", "auth", "token", "password", "api_key", "apikey",
    "credential", "credentials", "headers", "bearer",
)

#: B3 states that prove the POST landed. `RECONCILED` is included because B3's own reconciler
#: reaches it only by *reading* the platform — it is not an assumption B7 is making.
_LANDED: tuple[str, ...] = ("SUBMITTED", "RECONCILED")

#: B3 states that prove nothing was created. `FAILED` is B3's pre-acceptance release path: it
#: got a `4xx`, released the reservation itself, and recorded the failure.
_NOTHING_CREATED: tuple[str, ...] = ("FAILED",)


def parent_handle(*, idempotency_key: str, attempt_ordinal: int) -> str:
    """B7's own recomputable id for a parent simulation.

    Derived, not random, and derived from the two things that identify the attempt rather than
    from anything the platform said. After a crash, reconciliation recomputes this and finds
    the parent row; a `uuid4()` would leave the row unreachable from the journal.

    Prefixed so an operator reading a log line can tell at a glance that the id is ours and
    will not appear in the platform's UI — the platform's own id is `platform_parent_id`.
    """
    material = digest(
        {"idempotency_key": str(idempotency_key), "attempt_ordinal": int(attempt_ordinal)}
    )
    return f"b7p-{material[:24]}"


@runtime_checkable
class SubmissionHandle(Protocol):
    """The narrowest possible view of B3: one method, no session (S-3).

    Declared here rather than imported from B3 so that B7 has no import path to the wide
    `Quartermaster` at all. §40's grep for a B3 import inside `core/simulation/` is what makes
    that structural rather than stylistic.
    """

    def submit(self, reservation: Any) -> Any:  # pragma: no cover - structural
        ...


def refuse_session_shaped(handle: Any) -> None:
    """Raise `QuartermasterBypass` if the handle exposes anything session-shaped (SEC-03).

    A structural `Protocol` cannot express "and nothing else", and the object most likely to be
    passed here by mistake is the real `Quartermaster`, which has a `.session` attribute and
    satisfies :class:`SubmissionHandle` perfectly. So the check is a runtime one, and it looks
    at public attributes only: a private `_client` on a narrowing adapter is that adapter's
    business, and forbidding it would make it impossible to write one.
    """
    leaked = sorted(
        name
        for name in dir(handle)
        if not name.startswith("_")
        and any(part in name.lower() for part in SESSION_SHAPED)
    )
    if leaked:
        raise QuartermasterBypass(
            "the submission handle exposes credential-shaped state",
            reason_code="SUBMISSION_HANDLE_TOO_WIDE",
            attributes=",".join(leaked),
            handle=type(handle).__name__,
        )


def response_from_result(result: Any) -> PlatformResponse:
    """B3's `SubmissionResult` reduced to the eight facts `classify` reads (S-8).

    Nothing that could carry a body, a header or a URL survives this function. `error_code` is
    B3's own short code (`"NETWORK_UNKNOWN"`, `"PRE_ACCEPTANCE_FAILURE"`), not platform prose, so
    it travels as `reason_code` and stops there.

    ``error_detail`` is the one field that may hold platform prose, and it is admitted only when
    it arrives already fenced by B1's wrapper — which is what `Quartermaster.platform_message`
    does on the credentialed side of the boundary. That single string is the whole input to the
    shrink ladder: `RESOURCE_ERROR_PHRASES` matches on a message, the message exists only in a
    rejection body, and B7 never holds a body. An unfenced `error_detail` is B3's own diagnostic
    (an exception class name) and travels as `reason_code` instead, because promoting it to
    `message_wrapped` would be B7 asserting a scrub it did not perform (S-5, S-7).

    ``transport`` is reconstructed rather than reported: B3 signals "we never got a status" by
    returning `NETWORK_UNKNOWN` with `status_code=None`, and a `None` status compared against a
    number is exactly the mistake `PlatformResponse.transport` exists to prevent.
    """
    status = getattr(result, "status_code", None)
    error_code = str(getattr(result, "error_code", "") or "")
    detail = str(getattr(result, "error_detail", "") or "")
    fenced = detail if detail.startswith(FENCE_OPEN) else ""
    transport = "OK"
    if status is None:
        transport = "TIMEOUT" if error_code == "NETWORK_UNKNOWN" else "CRASH"
    return PlatformResponse(
        http_status=int(status) if status is not None else None,
        platform_status=str(getattr(result, "state", "") or "") or None,
        transport=transport,  # type: ignore[arg-type]
        message_wrapped=Wrapped(fenced) if fenced else None,
        reason_code=error_code or (detail if detail and not fenced else None) or None,
    )


def _edge_reason(result: Any, fallback: str) -> str:
    """The reason code for the journal row: B3's, or ours when B3 gave none."""
    return str(getattr(result, "error_code", "") or "") or fallback


def submit(
    *,
    batch: Batch,
    reservation: Any,
    journal: SubmissionJournal,
    quartermaster: Any,
    intent: SubmissionIntent,
    observed_at: str,
) -> Any:
    """§9.2: POST a batch through B3 and take exactly one journal edge for the answer.

    pre: an `INTENT` row exists for this key and is in state `INTENT`; the reservation covers
    exactly `len(batch.children)` units. post: exactly one journal transition, or none when the
    classification says the attempt is still live (`RESOURCE`, `RETRYABLE`). raises: never for a
    platform error — every platform outcome is classified, journalled and returned.

    ``intent`` is an argument rather than a lookup because the caller already holds it: it wrote
    the `INTENT` row in txn 1, and re-reading it here would be a second source of truth for
    `correlation_ids` and `reservation_id`.

    The size assertion runs before anything else and is not defensive. §29 prohibits probing the
    documented maximum, and the account-termination risk (U-1) makes an 11-child POST the one
    mistake in B7 that cannot be walked back — so the check sits in front of the call that would
    make it, not only in `Batch.__post_init__` where a `dataclasses.replace` could route around
    it.

    The transaction check is N-09, and it is the same kind of check for the same kind of reason.
    §23.2's pattern is txn 1 → **commit** → POST → txn 2, and the whole recoverability argument
    rests on it: a POST inside an open transaction holds SQLite's write lock for the duration of a
    network call, and if the process dies mid-flight the rollback erases the `INTENT` row that was
    the only record that a submission might have landed. That is an untraceable submission, which
    is what the journal exists to make impossible. §34 requires a refusal rather than a log line,
    so it raises.
    """
    if batch.size > MULTISIM_MAX_CHILDREN:
        raise MultisimSizeError(
            "a batch above the documented maximum is never submitted",
            size=batch.size,
            maximum=MULTISIM_MAX_CHILDREN,
        )
    refuse_session_shaped(quartermaster)
    if getattr(journal.store, "in_transaction", False):
        raise TransactionBoundaryViolation(
            "a submission is never posted from inside an open transaction",
            reason_code="HTTP_INSIDE_TRANSACTION",
            attempt_ordinal=int(intent.attempt_ordinal),
        )
    journal.require_intent(intent.idempotency_key, intent.attempt_ordinal)
    reserved = int(getattr(reservation, "child_count", 0) or 0)
    if reserved != batch.size:
        raise MultisimSizeError(
            "the reservation does not cover the batch",
            reason_code="RESERVATION_SIZE_MISMATCH",
            size=batch.size,
            reserved=reserved,
        )

    result = quartermaster.submit(reservation)
    return _journal_result(
        batch=batch,
        intent=intent,
        journal=journal,
        result=result,
        observed_at=observed_at,
    )


def _journal_result(
    *,
    batch: Batch,
    intent: SubmissionIntent,
    journal: SubmissionJournal,
    result: Any,
    observed_at: str,
) -> Any:
    """txn 2: one edge, chosen from B3's state and the classification of its response.

    Split from :func:`submit` so a test can drive every arm with a hand-built result and no
    gateway at all — which is also the only way to exercise the `SUBMITTING` arm, since it
    exists for a crash that cannot be provoked from a test double's return value.
    """
    state = str(getattr(result, "state", "") or "")
    progress_url = getattr(result, "progress_url", None)
    response = response_from_result(result)
    classification = classify(response)

    if state in _LANDED and progress_url:
        journal.mark_sent(
            intent=intent,
            parent_id=parent_handle(
                idempotency_key=intent.idempotency_key,
                attempt_ordinal=intent.attempt_ordinal,
            ),
            progress_url=str(progress_url),
            status="WAITING",
            batch_id=batch.batch_id,
            observed_at=observed_at,
            child_count=batch.size,
            http_status=response.http_status,
        )
        return result

    if state in _NOTHING_CREATED and classification is Classification.VALIDATION:
        # Both halves matter. B3 says it released the reservation, and the classifier says the
        # platform's own status was a definitive negative. Either one alone is not proof: B3
        # reaching `FAILED` on a `429` would be a released reservation with the batch still
        # perfectly submittable, and a `400` that B3 has not released yet is not ours to
        # release from here.
        journal.mark_rejected(
            idempotency_key=intent.idempotency_key,
            attempt_ordinal=intent.attempt_ordinal,
            reason_code=_edge_reason(result, "PRE_ACCEPTANCE_FAILURE"),
            occurred_at=observed_at,
            http_status=response.http_status,
            platform_status=state or None,
        )
        return result

    if classification in (Classification.RESOURCE, Classification.RETRYABLE):
        # No edge at all, and that is the postcondition rather than a gap in it. The shrink
        # ladder and the backoff both resubmit under this same `idempotency_key`, so a terminal
        # row here would make the retry look like a second submission. The reservation stays
        # held; §20.1 prefers held throughput to a duplicate alpha.
        #
        # Nothing is emitted either. The event that belongs to this outcome is `RESOURCE_SHRINK`
        # or the backoff's own, and only the caller knows which of the two it is about to do.
        return result

    journal.mark_unknown(
        idempotency_key=intent.idempotency_key,
        attempt_ordinal=intent.attempt_ordinal,
        batch_hash=intent.batch_hash,
        reason_code=_edge_reason(result, "UNKNOWN_EXTERNAL_STATE"),
        occurred_at=observed_at,
        held_units=batch.size,
        classification=Classification.UNKNOWN,
        reservation_id=intent.reservation_id,
        http_status=response.http_status,
        platform_status=state or None,
    )
    return result
