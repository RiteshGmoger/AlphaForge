"""§9.9's `apply` and `rebuild`: the fold, and the four things it refuses to invent.

```python
def apply(state: ReadModels, event: Event) -> ReadModels    # pure
def rebuild(events: tuple[Event, ...]) -> ReadModels
```

Pure means what §5.10 says it means — "no clock, no network, no randomness" — and it is checked
structurally rather than trusted: `core.b8_store` is not in this module's import graph, no `datetime`
is imported at all, and §32 case 198 asserts both. The reason is F-31's: a projection that reads a
clock produces a read model that differs on every rebuild, and that presents as a `REPLAY_MISMATCH`
— the same symptom as a corrupted event log, discovered much later and much harder.

Four rules make the fold honest, and each one is a shape rather than a discipline.

**A duplicate event changes nothing.** E-44. `apply` checks `event_id` against the aggregate's own
applied list and returns *the same object* when it is already there, so a re-delivered event cannot
double a value or extend a list. Idempotency lives here rather than at the caller, because the caller
that most needs it is a restart, and a restart is exactly when nobody is checking.

**No projection keeps a counter.** §24 step 8: "re-derive every sweep count from rows. **Never trust
a stored counter** — a counter is exactly what a crash corrupts." So :data:`COLLECTED` grows a list
of the identifiers the events named, and a count is `len()` of that list at read time. The list is
evidence; a counter is a claim. An incremented integer also cannot survive the fold being interrupted
halfway, and it is the one field a duplicate event would corrupt invisibly if the check above ever
regressed.

**An event that settles a word writes the word.** :data:`SETTLED` maps `GATE_NOT_EVALUATED` to
`NOT_EVALUATED`, `LIFECYCLE_STATE_UNKNOWN` to `UNKNOWN`, `APPROVAL_WITHDRAWN` to `WITHDRAWN` and so
on, because a payload merge alone would leave the *previous* word in place — a withdrawn approval
still reading `BOUND`, a gate that could not be evaluated still reading `PASS`. §15 rules 2 and 3 are
about rendering those words; this is about their being there to render.

**A gap is not the fold's problem to fix.** E-43: an event whose sequence leaves a hole is applied,
and the aggregate becomes `STALE` because :attr:`~.contracts.AggregateState.freshness` is derived
from which sequences are present. Nothing here waits, buffers, or refuses — a projection that
buffered out-of-order events would be holding state no restart could reconstruct, and a projection
that refused them would lose the newest data to protect a number nobody should be reading anyway.
The later event that fills the hole moves the aggregate back to `FRESH` with no special case, because
there is no special case: the gap was never recorded, only computed. What the late arrival *does* get
is :func:`rebuild_values` — the aggregate's values re-folded in sequence order, so an older event
cannot overwrite a newer one just by being delivered second.
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping

from .contracts import AggregateState, Contribution, Event, ReadModels, contribution_of
from .errors import ProjectionImpure

__all__ = [
    "COLLECTED",
    "COLLECTED_FIELDS",
    "PRIVATE_PREFIX",
    "RESERVED_FIELDS",
    "SETTLED",
    "apply",
    "apply_to",
    "count_of",
    "rebuild",
    "rebuild_values",
    "values_after",
]

#: Payload keys the fold drops. B2's generic `apply` uses the same convention, and the reason to
#: keep it is that an event carrying transport detail (`_retry`, `_cursor`) should not have that
#: detail become a read-model field a screen can bind to by accident.
PRIVATE_PREFIX = "_"

#: Fields the fold writes itself, so a payload cannot overwrite them. An event payload claiming its
#: own `last_event_type` would make the fold's account of what it did depend on what it was folding.
RESERVED_FIELDS: tuple[str, ...] = ("last_event_type", "last_occurred_at")

#: Events that settle a word regardless of what else is in the payload.
#:
#: Every entry exists because a plain merge would leave a *stale positive* in place: the previous
#: value keeps reading `PASS`, `BOUND` or `LIVE` after an event whose whole content is that it does
#: not. Mapped as `event_type -> (field, word)`.
#:
#: `GATE_NOT_EVALUATED` and `LIFECYCLE_STATE_UNKNOWN` are the two §15 names this table directly
#: supports (rule 2: "`NOT_EVALUATED` never renders as a dash, a blank, or a grey pass"; rule 14: the
#: `UNKNOWN` quarantine is visible). The approval trio is §13's: an approval that was withdrawn,
#: invalidated or superseded is not an approval, and a submission board that still showed the
#: binding would be showing a human's consent to something that changed after they gave it.
SETTLED: dict[str, tuple[str, str]] = {
    "GATE_NOT_EVALUATED": ("gate_state", "NOT_EVALUATED"),
    "LIFECYCLE_STATE_UNKNOWN": ("lifecycle_state", "UNKNOWN"),
    "APPROVAL_BOUND": ("approval_state", "BOUND"),
    "APPROVAL_WITHDRAWN": ("approval_state", "WITHDRAWN"),
    "APPROVAL_INVALIDATED": ("approval_state", "INVALIDATED"),
    "JUDGE_SUPERSEDED": ("decision_state", "SUPERSEDED"),
    "COUNCIL_ABORTED": ("council_state", "ABORTED"),
    "QUORUM_INCOMPLETE_EVIDENCE": ("quorum_state", "INCOMPLETE_EVIDENCE"),
    "QUORUM_DISAGREEMENT": ("quorum_state", "DISAGREEMENT"),
    "QUORUM_ADVISORY_CLEAR": ("quorum_state", "ADVISORY_CLEAR"),
    "SWEEP_CAP_REACHED": ("sweep_state", "CAP_REACHED"),
    "PROVIDER_UNAVAILABLE": ("provider_state", "UNAVAILABLE"),
    "ENDPOINT_EXHAUSTED": ("provider_state", "EXHAUSTED"),
    "KEY_DISABLED": ("key_state", "DISABLED"),
}

#: Events that add to a list instead of incrementing a number, as
#: `event_type -> (field, payload key naming the thing)`.
#:
#: §24 step 8's rule, applied: `len(state.values["seats_failed"])` is derived from the identifiers
#: that failed, so it cannot disagree with them. A `seats_failed: int` can, and a crash mid-fold is
#: precisely when it would. The payload key is what the list holds; an event missing that key
#: contributes `"UNKNOWN"` rather than being dropped, because a failure whose subject was not
#: recorded is still a failure and dropping it would make the list read cleaner than the log.
COLLECTED: dict[str, tuple[str, str]] = {
    "SEAT_FAILED": ("seats_failed", "seat"),
    "SWEEP_VARIANT_ENUMERATED": ("variants", "variant_id"),
    "SWEEP_ROUND_AUTHORISED": ("rounds", "round_id"),
    "SENTINEL_FINDING_RAISED": ("findings", "finding_hash"),
    "SENTINEL_MEASUREMENT_FAILED": ("measurement_failures", "target"),
    "SUBMISSION_DAY_RECORDED": ("submission_days", "submission_day"),
    "AI_TOOL_DENIED": ("denied_tools", "tool_name"),
    "POST_SUBMISSION_TRANSITION_OBSERVED": ("transitions", "to_state"),
}

#: The field names :data:`COLLECTED` owns. A payload key of the same name is dropped by the merge.
#:
#: This exists because a payload once carried it and won. `SWEEP_ROUND_AUTHORISED` is required by §27
#: to report "variant count", and it did so under the key `variants` — the name this table uses for
#: the *list of variant identifiers*. The merge runs before the append, so the read model's `variants`
#: became the integer `12`, and `research_frontier`'s `list(found.value("variants", ...))` raised
#: `TypeError: 'int' object is not iterable` on any database that had run one sweep round. A screen
#: that crashes is the good outcome of that collision; the bad one is a payload carrying
#: `seats_failed: 3` or `denied_tools: 0`, where the fold would have gone on serving a stored counter
#: that §24 step 8 exists to forbid, and nothing would have raised.
#:
#: Same reasoning as :data:`RESERVED_FIELDS` and as the ordering that lets :data:`SETTLED` write last:
#: where the event's *identity* and the event's *body* disagree about a field, identity wins, because
#: identity was validated against B2's registry and the body was not.
COLLECTED_FIELDS: frozenset[str] = frozenset(field for field, _ in COLLECTED.values())


def count_of(state: AggregateState, field: str) -> int:
    """`len()` of a collected list, as the only way this package produces a count.

    Named so a caller has somewhere to reach that is not `+= 1`. Goes through
    :meth:`~.contracts.AggregateState.value`, so counting out of a `STALE` aggregate raises
    :class:`~.errors.AggregateStale` rather than returning a plausible total (R-8).
    """
    collected = state.value(field, default=())
    return len(tuple(collected))


def values_after(
    current: Mapping[str, Any], event: Event | Contribution
) -> dict[str, Any]:
    """The folded values one event produces from the previous ones. Pure, and total.

    Order matters and is deliberate: the payload merges first, then :data:`COLLECTED` appends, then
    :data:`SETTLED` writes its word last. A payload that carried its own `approval_state` therefore
    cannot outvote the event type that settles it — the event's *identity* is more reliable than its
    body, because the identity was validated against B2's registry and the body was not.

    The merge drops three groups of keys for that same reason: :data:`PRIVATE_PREFIX` transport
    detail, :data:`RESERVED_FIELDS` the fold's own bookkeeping, and :data:`COLLECTED_FIELDS` the
    names :data:`COLLECTED` owns. The third is not symmetry for its own sake — `SWEEP_ROUND_AUTHORISED`
    really does carry a `variant count` (§27 requires it), and under the name `variants` that integer
    replaced the list of variant identifiers the same table collects.

    Takes an :class:`~.contracts.Event` or a :class:`~.contracts.Contribution`. The two share the three
    field names this function reads, which is what lets :func:`rebuild_values` re-fold a stored
    aggregate without a second merge rule that could disagree with this one.
    """
    values = dict(current)
    for key, value in event.payload.items():
        name = str(key)
        if name.startswith(PRIVATE_PREFIX) or name in RESERVED_FIELDS:
            continue
        if name in COLLECTED_FIELDS:
            continue
        values[name] = value
    collected = COLLECTED.get(event.event_type)
    if collected is not None:
        field, payload_key = collected
        existing = tuple(values.get(field) or ())
        named = event.payload.get(payload_key)
        values[field] = (*existing, "UNKNOWN" if named is None else named)
    settled = SETTLED.get(event.event_type)
    if settled is not None:
        field, word = settled
        values[field] = word
    values["last_event_type"] = event.event_type
    values["last_occurred_at"] = event.occurred_at
    return values


def rebuild_values(applied: Iterable[Contribution]) -> dict[str, Any]:
    """Re-fold one aggregate's values from its contributions, in **sequence** order.

    The correction E-43 needs. An event that arrives late to fill a gap is older than events already
    folded, so merging it on arrival would let its payload overwrite newer values and would append its
    identifier to the end of a collected list — a lifecycle timeline in the order a network delivered
    things rather than the order they happened. Folding from the contributions instead makes the values
    a function of the *log*, which is what §32 case 205's name claims and what makes two folds of the
    same events agree however they arrived.

    Called only when an out-of-order event arrives; :func:`apply_to`'s fast path is an incremental
    merge, because the ordinary case is an event at the end of the sequence and re-folding an
    aggregate's whole history on every append would make a catch-up quadratic.
    """
    values: dict[str, Any] = {}
    for item in sorted(applied, key=lambda found: found.sequence):
        values = values_after(values, item)
    return values


def apply_to(current: AggregateState, event: Event) -> AggregateState:
    """Fold one event into one aggregate. The whole of `apply`, without the container.

    Split out because the aggregate is the unit every §5.10 rule is stated over — idempotent by
    `event_id` *here*, ordered by *this* aggregate's sequence, `STALE` marks *that* aggregate — and a
    function that took the container would have to be trusted not to touch the others.

    Two paths, one result. An event at the end of the sequence merges incrementally; an event that
    lands *behind* something already folded triggers :func:`rebuild_values`, so a gap-filler cannot
    overwrite the newer values it arrived after.
    """
    if current.aggregate_type != event.aggregate_type or current.aggregate_id != event.aggregate_id:
        raise ProjectionImpure(
            "this event belongs to a different aggregate, and folding it here would attribute a "
            "number to something that never produced it",
            reason_code="AGGREGATE_MISMATCH",
            expected=f"{current.aggregate_type}/{current.aggregate_id}"[:80],
            found=f"{event.aggregate_type}/{event.aggregate_id}"[:80],
        )
    if current.has(event.event_id):
        return current
    arriving = contribution_of(event)
    applied = (*current.applied, arriving)
    if arriving.sequence > current.last_applied_sequence:
        values: Mapping[str, Any] = values_after(current.values, arriving)
    else:
        values = rebuild_values(applied)
    return AggregateState(
        aggregate_type=current.aggregate_type,
        aggregate_id=current.aggregate_id,
        applied=applied,
        values=values,
    )


def apply(state: ReadModels, event: Event) -> ReadModels:
    """§9.9's `apply(state, event) -> state`. Pure, idempotent by `event_id`, one aggregate touched.

    Returns the *same* `ReadModels` for an event already applied. Identity rather than an equal copy,
    so a caller can tell "nothing happened" from "something happened that produced the same values"
    with `is` — which is what makes a refresh loop able to skip work it has already done without
    keeping a second record of what it has seen.
    """
    current = state.state_for(event.aggregate_type, event.aggregate_id)
    if current.has(event.event_id):
        return state
    return state.with_state(apply_to(current, event))


def rebuild(events: Iterable[Event], *, initial: ReadModels | None = None) -> ReadModels:
    """§9.9's `rebuild(events) -> ReadModels`. A replay from zero, in the order given.

    Order is the caller's, not this function's. Sorting here would hide the one thing a replay is
    for: `b8_store.events` already returns `ORDER BY aggregate_type, aggregate_id, sequence`, and a
    fold that re-sorted defensively would produce a `FRESH` read model from an out-of-order stream
    and so make E-43 untestable through the real path.

    `initial` exists for §24 step 7's bounded window — a replay of the recent tail on top of a state
    the checkpoint already accounts for. The default is an empty `ReadModels`, which is what
    "from zero" means.
    """
    state = initial if initial is not None else ReadModels()
    for event in events:
        state = apply(state, event)
    return state
