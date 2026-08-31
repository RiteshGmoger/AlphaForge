"""§3.2's row: "an event stream with a deliberate gap, for staleness tests".

Every read-model test needs the same three streams, and building them inline is how two tests end up
disagreeing about what "a gap" means. So they are built here, once, from B2's real `EventEnvelope` —
not from a local stand-in — because `apply` folds `entity_version` as `b8_event_outbox.sequence` and a
fixture that invented its own event shape would test a fold nothing writes.

Three streams and one builder:

- :func:`event` — one envelope with a deterministic `event_id`. No clock and no `uuid4`: an id derived
  from the aggregate and the sequence is what makes :func:`~core.readmodels.replay_guard.replay`
  comparable between two runs of the same test, and what lets a test name the exact event a `STALE`
  row should be pointing at.
- :func:`clean_stream` — sequences 1, 2, 3 on two aggregates, all present. `FRESH`.
- :func:`gapped_stream` — the deliberate gap: the same two aggregates, one of them missing sequence 2.
  That aggregate is `STALE` and the other must stay `FRESH` (F-32, I-24), which is the assertion the
  fixture exists for.
- :func:`shuffled_stream` — the clean stream delivered 3, 1, 2. E-43's out-of-order arrival, which
  must fold to the *same* read models as :func:`clean_stream` because the fold orders by the
  aggregate's own sequence rather than by arrival.

The event types are real B8 registry names, so a payload key like `submission_day` lands in the same
collected list the production fold builds (`projections.COLLECTED`). A fixture using an invented type
would fold to a bag of raw payload keys and would pass while proving nothing about the tables.
"""

from __future__ import annotations

from typing import Any, Mapping

from core.contracts.events import EventEnvelope

__all__ = [
    "ALPHA_ID",
    "DAY_ID",
    "GAP_SEQUENCE",
    "clean_stream",
    "event",
    "gapped_stream",
    "shuffled_stream",
]

#: The two aggregates every stream below touches. Two *kinds*, not two ids of one kind, because
#: F-32's claim is that a gap marks "that aggregate" and leaves others alone — and a bug that marked a
#: whole kind `STALE` would pass a fixture where both aggregates were `submission_day`.
DAY_ID = "2026-08-01"
ALPHA_ID = "alpha-fixture-001"

#: Which sequence :func:`gapped_stream` leaves out. Named so a test can assert `missing_sequences ==
#: [GAP_SEQUENCE]` instead of repeating the number and drifting from the fixture.
GAP_SEQUENCE = 2


def event(
    aggregate_type: str,
    aggregate_id: str,
    sequence: int,
    *,
    event_type: str = "SUBMISSION_DAY_RECORDED",
    payload: Mapping[str, Any] | None = None,
) -> EventEnvelope:
    """One envelope, with a deterministic id and no clock.

    `event_id` is `f"{aggregate_type}/{aggregate_id}#{sequence}"` — readable in a failure message and
    stable across runs. `occurred_at` is passed explicitly because `EventEnvelope` defaults it to
    `datetime.now`, and a fixture carrying the current time would make the fold's `last_occurred_at`
    differ between two rebuilds and turn §5.10's byte-for-byte property into a flaky test.
    """
    return EventEnvelope(
        event_id=f"{aggregate_type}/{aggregate_id}#{int(sequence)}",
        event_type=event_type,
        aggregate_type=aggregate_type,
        aggregate_id=aggregate_id,
        entity_version=int(sequence),
        occurred_at=f"2026-08-0{min(9, int(sequence))}T00:00:00+00:00",
        payload=dict(payload or {"sequence": int(sequence)}),
    )


def _day(sequence: int) -> EventEnvelope:
    return event(
        "submission_day", DAY_ID, sequence,
        payload={"submission_day": DAY_ID, "day_rule": "ONE_PER_DAY", "submissions_used": sequence},
    )


def _alpha(sequence: int) -> EventEnvelope:
    return event(
        "alpha", ALPHA_ID, sequence,
        event_type="POST_SUBMISSION_TRANSITION_OBSERVED",
        payload={"to_state": ("SUBMITTED", "OS_TESTING", "PRODUCTION")[sequence - 1]},
    )


def clean_stream() -> tuple[EventEnvelope, ...]:
    """Sequences 1–3 on both aggregates, in the order `b8_store.events` returns them.

    Grouped by aggregate and ascending within each group, which is what `ORDER BY aggregate_type,
    aggregate_id, sequence` produces. A test asserting `FRESH` should be asserting it against the
    order the real store hands over, not against a sorted-by-sequence interleave nothing emits.
    """
    return (_alpha(1), _alpha(2), _alpha(3), _day(1), _day(2), _day(3))


def gapped_stream() -> tuple[EventEnvelope, ...]:
    """The same stream with `alpha` sequence :data:`GAP_SEQUENCE` withheld (F-32, I-24, E-43).

    The gap is in the middle rather than at the end on purpose: a missing *last* event is invisible to
    a fold — there is nothing above it to reveal the hole — so a fixture that dropped sequence 3 would
    describe a `FRESH` aggregate and quietly stop testing staleness at all.
    """
    return tuple(
        found for found in clean_stream()
        if not (found.aggregate_type == "alpha" and found.entity_version == GAP_SEQUENCE)
    )


def shuffled_stream() -> tuple[EventEnvelope, ...]:
    """:func:`clean_stream`'s events delivered out of order (E-43, case 205).

    Folds to the same read models as the clean stream — same fingerprint, same
    `last_applied_event_id` — because ordering is a property of the aggregate's sequence rather than
    of when this process happened to receive something.
    """
    return (_alpha(3), _day(2), _alpha(1), _day(3), _alpha(2), _day(1))
