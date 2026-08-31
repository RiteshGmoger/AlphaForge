"""§9.9's `ReadModels`, and the four words a read model is allowed to say about itself.

Everything in this file exists to keep one distinction alive from the event log to the screen:
**"we measured nothing" and "we do not know" are different facts.** R-8 states the cost of losing
it — "a zero where an unknown belongs is indistinguishable from a real zero, forever" — and the
shapes below are what make the distinction survive a fold, a serialisation, a database round trip
and a render.

Four decisions hold the file together.

**Freshness is a value, never an exception.** :class:`Freshness` carries `FRESH` / `STALE` /
`UNKNOWN`, and §5.10 wants all three "reaching the UI as themselves". An exception would turn a
state into an error page, which is how a `STALE` panel becomes a blank one. The refusals in
`errors.py` are for a caller that tries to *read a number out of* a non-`FRESH` aggregate, which is
a different act — see :meth:`AggregateState.value`.

**The word list is mirrored, not imported.** :data:`FRESHNESS_STATES` repeats
`b8_store.PROJECTION_STATES` verbatim instead of importing it, because §32 case 198 requires no DB
module anywhere in `apply`'s import graph and `core.b8_store` brings `sqlite3` with it. The
duplication is a real risk, so it is paid for at the only place that can afford it: `readmodel_ledger`
imports both and asserts they are equal at import time, and a test asserts it again. Recorded in
`docs/backend/B8_RESULTS.md`.

**`Event` is B2's `EventEnvelope`.** §9.9 writes `apply(state: ReadModels, event: Event)`, and B8
defines no second event type — `core/contracts/events.py` has held the envelope, the registry and
the `payload_hash` since B2, and a B8-local `Event` would be a second registry to drift from the
first. The alias is here so the spec's signature reads literally in `projections.py`.

**An aggregate cannot be told how fresh it is.** `rm_projection_state` has
`CHECK(state = 'FRESH' OR gap_detail present)` and `advance_projection` raises `GAP_UNEXPLAINED`;
:class:`AggregateState` goes further and makes freshness a *derived* property of which sequences were
folded, with no constructor argument to set it. So "never fabricated state" (§11.2) is not a rule
somebody follows here — a `FRESH` aggregate with a gap in its sequence is not a value this file can
represent. `UNKNOWN` carries the store's own sentence, :data:`NO_EVENTS_DETAIL`, so a row synthesised
in memory and one synthesised by the store read identically.

Pure: no clock, no store, no provider, no randomness. Every timestamp is a caller argument.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from types import MappingProxyType
from typing import Any, Mapping

from ..b8_hash import digest
from ..contracts.events import ALL_EVENT_TYPES, EventEnvelope
from .errors import AggregateStale, CursorInvalid, EventOutOfOrder, ReadModelError

__all__ = [
    "DEFAULT_PAGE_SIZE",
    "FRESHNESS_STATES",
    "MAX_PAGE_SIZE",
    "MAX_REPLAY_WINDOW",
    "NO_EVENTS_DETAIL",
    "PROJECTION_EVENTS",
    "READ_MODEL_CITATION",
    "UI_UNKNOWN",
    "AggregateState",
    "Contribution",
    "Event",
    "Freshness",
    "ReadModels",
    "RefreshCursor",
    "RefreshPage",
    "contribution_of",
    "key_for",
]

#: Where the rules in this package come from, in one string, so a reviewer reading a refusal can
#: find the paragraph that asked for it.
READ_MODEL_CITATION = (
    "B8.md:§11.2 (idempotent by event_id, ordered per aggregate, never fabricated state); "
    "B8_EXPANDED.md:§5.10 (STALE and UNKNOWN reach the UI as themselves; a replay must reproduce "
    "byte-for-byte), §9.9 (apply takes no clock and no connection), §15 rule 4 (STALE renders with "
    "its last-applied event id), §24 step 7 (a replay mismatch is FATAL and blocks command "
    "enabling), §28 (the UI must not receive unbounded history); F-31, F-32, F-33; E-43, E-44; "
    "R-8, R-14"
)

#: The three words, in `rm_projection_state`'s order. Mirrors `b8_store.PROJECTION_STATES`; see the
#: module docstring for why it is a copy and `readmodel_ledger` for the guard that keeps it one.
FRESHNESS_STATES: tuple[str, ...] = ("FRESH", "STALE", "UNKNOWN")

#: `b8_store.projection`'s own sentence for an aggregate no event has ever touched. Copied so a row
#: synthesised in memory and a row synthesised by the store read identically — a reader comparing
#: the two should not have to wonder whether the difference in wording means a difference in fact.
NO_EVENTS_DETAIL = "no projection state has ever been recorded for this aggregate"

#: What a DTO's `snapshot_state` says when the aggregate behind it has no events.
#: `gui/alphaforge_ui/contracts.py`'s `GlobalState` has `STALE` but **no** `UNKNOWN` member, and
#: `snapshot_state` is typed `str` on the DTOs, so the word travels as a string rather than as an
#: enum member it cannot be. Recorded in `docs/backend/B8_RESULTS.md`; §15 rule 4 is the reason it
#: travels at all rather than being flattened to `STALE`.
UI_UNKNOWN = "UNKNOWN"

#: §28's "event-stream page size | bounded | the UI must not receive unbounded history". Two
#: numbers because the default is a policy and the maximum is a wall: a caller may ask for more
#: than fifty and may not ask for more than five hundred.
DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 500

#: §24 step 7's "bounded recent window", and R-14's reason for the bound: "a full replay at every
#: boot is an outage". Two thousand events is the window `replay_guard` verifies at startup, not a
#: limit on what `rebuild` can fold — a deliberate replay of the whole log is a maintenance
#: operation and passes its own count.
MAX_REPLAY_WINDOW = 2000

#: §9.9's `Event`. B2's envelope, aliased rather than redefined; see the module docstring.
Event = EventEnvelope

#: §10's `READ_MODEL_STALE` and `READ_MODEL_UNKNOWN`, under the names `core/contracts/events.py`
#: actually registers — `PROJECTION_STALE` and `PROJECTION_UNKNOWN`. Mapped here rather than
#: spelled at each call site so the two names appear together once, and so the drift guard below
#: fails at import if the registry ever drops one.
#:
#: §10's third row, `REPLAY_MISMATCH`, has no entry: it is registered nowhere and emitted nowhere,
#: on purpose. A replay mismatch means every projection is suspect (F-31), and appending a row to
#: the log those projections are folded from is the last thing to do while that is true. It raises
#: :class:`~.errors.ReplayMismatch` and blocks command enabling (§24 step 7) instead. Recorded in
#: `docs/backend/B8_RESULTS.md`.
PROJECTION_EVENTS: dict[str, str] = {
    "STALE": "PROJECTION_STALE",
    "UNKNOWN": "PROJECTION_UNKNOWN",
}

if any(name not in ALL_EVENT_TYPES for name in PROJECTION_EVENTS.values()):
    raise ReadModelError(
        "a projection event this package names is not in B2's registry, so it could never be "
        "written",
        reason_code="EVENT_TYPE_UNREGISTERED",
        events=",".join(sorted(PROJECTION_EVENTS.values())),
    )


class Freshness(str, Enum):
    """What a read model knows about one aggregate (§5.10, F-32, F-33).

    `str`-valued so `state.freshness` can go straight into a DTO's `snapshot_state` and a store
    column without a conversion step that could translate it into a blank.

    `STALE` and `UNKNOWN` are both "do not trust a number from here", and they are still separate
    members: `STALE` means events exist and some are missing, `UNKNOWN` means none have arrived at
    all. The remedies differ — wait for a gap to fill versus find out whether anything is producing
    events — so collapsing them would hide the only actionable part.
    """

    FRESH = "FRESH"
    STALE = "STALE"
    UNKNOWN = "UNKNOWN"

    @property
    def trustworthy(self) -> bool:
        """`True` only for `FRESH`. The one predicate callers should branch on."""
        return self is Freshness.FRESH


if tuple(item.value for item in Freshness) != FRESHNESS_STATES:
    raise ReadModelError(
        "Freshness and FRESHNESS_STATES disagree about the projection states",
        reason_code="FRESHNESS_DRIFT",
    )


def key_for(aggregate_type: str, aggregate_id: str) -> str:
    """The key one aggregate has in :attr:`ReadModels.aggregates`.

    A string rather than a `(type, id)` tuple because :attr:`ReadModels.fingerprint` hashes the
    canonical JSON of this mapping, and JSON has no tuple keys — a tuple would be stringified by
    whichever serialiser saw it first, which is exactly the kind of incidental difference that makes
    a replay comparison fail for a reason that has nothing to do with the events.
    """
    return f"{str(aggregate_type).strip()}/{str(aggregate_id).strip()}"


@dataclass(frozen=True)
class Contribution:
    """One event's contribution to an aggregate: its position, its identity, and its payload.

    The fold keeps these rather than only `(sequence, event_id)` pairs for one reason, and it is
    E-43's: an event that arrives late to fill a gap is *older* than events already folded, so merging
    its payload on arrival would let it overwrite newer values. With the contributions kept,
    :func:`~.projections.rebuild_values` can re-fold the aggregate in **sequence** order, which is what
    makes §32 case 205 ("applied per aggregate sequence") true of the values a screen shows and not
    only of the bookkeeping underneath them.

    The three payload-bearing fields are named exactly as :class:`Event`'s are — `event_type`,
    `occurred_at`, `payload` — so one merge function folds either without a conversion step that could
    disagree with itself.

    `payload` is wrapped in a `MappingProxyType`: the fold is a function of its arguments, and a caller
    holding a reference to a dict it could still mutate is the one way that stops being true.
    """

    sequence: int
    event_id: str
    event_type: str
    occurred_at: str = ""
    payload: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        position = int(self.sequence)
        if position < 1:
            raise ReadModelError(
                "a sequence counts forward from one; a lower one is not a position in an "
                "append-only log",
                reason_code="SEQUENCE_NOT_POSITIVE",
                sequence=position,
            )
        object.__setattr__(self, "sequence", position)
        object.__setattr__(self, "event_id", str(self.event_id))
        object.__setattr__(self, "event_type", str(self.event_type))
        object.__setattr__(self, "occurred_at", str(self.occurred_at))
        object.__setattr__(self, "payload", MappingProxyType(dict(self.payload)))

    def canonical(self) -> list[Any]:
        """`[sequence, event_id, event_type, occurred_at]` — the identity, without the body.

        The payload is deliberately **not** in the fingerprint material. Its whole effect is in the
        folded `values`, which :meth:`AggregateState.canonical` already carries, and hashing it twice
        would make a private key the fold drops (`_retry`) change a read model's identity.
        """
        return [self.sequence, self.event_id, self.event_type, self.occurred_at]


def contribution_of(event: Event) -> Contribution:
    """One envelope as a :class:`Contribution`. The `entity_version` → `sequence` rename, once."""
    return Contribution(
        sequence=int(event.entity_version),
        event_id=str(event.event_id),
        event_type=str(event.event_type),
        occurred_at=str(event.occurred_at),
        payload=dict(event.payload),
    )


@dataclass(frozen=True)
class AggregateState:
    """One aggregate's folded values and the contributions, in sequence order, that produced them.

    **Freshness is not a field.** There is no way to construct a `FRESH` aggregate with a gap, or a
    `STALE` one that has nothing missing, because :attr:`freshness` is computed from
    :attr:`applied` every time it is read. §11.2's "never fabricated state" is therefore a property
    of the type rather than of the code that builds it, and the failure it prevents is the one that
    actually happens: a projection that marks itself `FRESH` after handling an event it could not
    fully apply.

    `applied` is a tuple of :class:`Contribution`, ordered by sequence, which is what makes all of
    E-44 (has this event already been folded?), F-32 (which sequences are missing?), §15 rule 4 (what
    was the last applied event id?) and E-43 (re-fold in sequence order after a late arrival)
    answerable from one field. A set of ids would give the first and lose the rest; a bare count would
    give none of them.

    The sequence is `b8_event_outbox.sequence`, carried on the envelope as `entity_version`. B2's
    `replay` treats that field as an entity revision several events may share; B8's outbox assigns it
    strictly per aggregate behind a `UNIQUE(aggregate_type, aggregate_id, sequence)`, so within B8 it
    is a sequence and a gap in it is detectable. That difference is why this package folds with its
    own `apply` rather than with B2's.
    """

    aggregate_type: str
    aggregate_id: str
    applied: tuple[Contribution, ...] = ()
    values: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        kind = str(self.aggregate_type).strip()
        identifier = str(self.aggregate_id).strip()
        if not kind or not identifier:
            raise ReadModelError(
                "an aggregate state names its aggregate; a state with no aggregate is a number "
                "with nothing to attribute it to",
                reason_code="AGGREGATE_UNNAMED",
                aggregate_type=kind[:40],
            )
        if kind != kind.lower():
            raise ReadModelError(
                "an aggregate_type is lowercase snake_case, because it is a routing key",
                reason_code="AGGREGATE_TYPE_MALFORMED",
                aggregate_type=kind[:40],
            )
        seen: dict[int, Contribution] = {}
        for item in self.applied:
            found = item if isinstance(item, Contribution) else Contribution(*item)
            existing = seen.get(found.sequence)
            if existing is not None and existing.event_id != found.event_id:
                raise EventOutOfOrder(
                    "two different events claim one position in this aggregate's sequence, and "
                    "folding the second would un-apply the first",
                    reason_code="DUPLICATE_SEQUENCE",
                    aggregate_id=identifier[:60],
                    sequence=found.sequence,
                )
            seen[found.sequence] = found
        object.__setattr__(self, "aggregate_type", kind)
        object.__setattr__(self, "aggregate_id", identifier)
        object.__setattr__(self, "applied", tuple(seen[position] for position in sorted(seen)))
        object.__setattr__(self, "values", MappingProxyType(dict(self.values)))

    @property
    def key(self) -> str:
        return key_for(self.aggregate_type, self.aggregate_id)

    @property
    def event_count(self) -> int:
        return len(self.applied)

    @property
    def event_ids(self) -> tuple[str, ...]:
        return tuple(item.event_id for item in self.applied)

    @property
    def sequences(self) -> tuple[int, ...]:
        return tuple(item.sequence for item in self.applied)

    @property
    def last_applied_sequence(self) -> int:
        """The highest sequence folded in — `0` for an aggregate with no events."""
        return self.applied[-1].sequence if self.applied else 0

    @property
    def last_applied_event_id(self) -> str | None:
        """§5.10's per-aggregate `last_applied_event_id`, and §15 rule 4's `STALE` annotation.

        The event at the *highest* sequence, not the most recently handed to `apply`. A late arrival
        that fills a gap moves the aggregate to `FRESH` without moving this forward, which is
        correct: the checkpoint a restart resumes from is a position in the log, not a record of
        which order this process happened to receive things in.
        """
        return self.applied[-1].event_id if self.applied else None

    @property
    def gaps(self) -> tuple[int, ...]:
        """Sequences missing below the highest one applied (F-32).

        The complement, not a count. "Events 2 and 5 are missing" is what a human can act on;
        "3 events missing" leaves them to work out which, and a gap detail that cannot name the
        missing events is rule 4 of §15 satisfied on paper only.
        """
        if not self.applied:
            return ()
        present = set(self.sequences)
        return tuple(
            position for position in range(1, self.last_applied_sequence + 1)
            if position not in present
        )

    @property
    def freshness(self) -> Freshness:
        """`UNKNOWN` with no events, `STALE` with a gap, `FRESH` otherwise (F-32, F-33)."""
        if not self.applied:
            return Freshness.UNKNOWN
        return Freshness.STALE if self.gaps else Freshness.FRESH

    @property
    def gap_detail(self) -> str:
        """What is missing, in words a screen can render (§15 rule 4). Empty when `FRESH`."""
        if not self.applied:
            return NO_EVENTS_DETAIL
        gaps = self.gaps
        if not gaps:
            return ""
        missing = ", ".join(str(position) for position in gaps[:12])
        more = "" if len(gaps) <= 12 else f" and {len(gaps) - 12} more"
        return (
            f"sequence {missing}{more} missing below {self.last_applied_sequence}; "
            f"last applied {self.last_applied_event_id}"
        )

    def has(self, event_id: str) -> bool:
        """E-44's question: has this exact event already been folded in?"""
        return str(event_id) in self.event_ids

    def value(self, name: str, *, default: Any = None) -> Any:
        """Read one folded field, refusing when this aggregate cannot support a number (R-8).

        The refusal is the point. :attr:`freshness` reaching the UI as itself protects the *screen*;
        this protects the *caller* — the code that sums a column and gets a plausible total, which
        is the failure R-8 calls indistinguishable from a real zero forever.

        `default` applies only to a `FRESH` aggregate that has no such field, which is an absent
        measurement rather than an untrustworthy one.
        """
        if not self.freshness.trustworthy:
            raise AggregateStale(
                "this aggregate cannot supply a value, and a caller that treated the absence as "
                "zero would report a number no event supports",
                reason_code="AGGREGATE_NOT_FRESH",
                state=self.freshness.value,
                aggregate_id=self.aggregate_id[:60],
                field=str(name)[:40],
            )
        return self.values.get(str(name), default)

    def canonical(self) -> dict[str, Any]:
        """The whole state as plain JSON-able data, for the fingerprint and for a log line.

        The derived words are included even though they are recomputable. A fingerprint over the
        events alone would match for two folds that disagreed about freshness, and freshness
        disagreeing is exactly the defect F-31 wants a replay to catch.
        """
        return {
            "aggregate_type": self.aggregate_type,
            "aggregate_id": self.aggregate_id,
            "freshness": self.freshness.value,
            "last_applied_event_id": self.last_applied_event_id,
            "last_applied_sequence": self.last_applied_sequence,
            "gap_detail": self.gap_detail,
            "applied": [item.canonical() for item in self.applied],
            "values": dict(self.values),
        }

    @property
    def fingerprint(self) -> str:
        return digest(self.canonical())



@dataclass(frozen=True)
class ReadModels:
    """Every aggregate this fold knows about, keyed by :func:`key_for`.

    Immutable, and replaced rather than mutated: :meth:`with_state` returns a new container, which
    is what makes `apply` a function of its arguments and `rebuild` reproducible. A mutable
    `ReadModels` would still pass every behavioural test in this package and would make
    `replay_guard` a comparison of an object with itself.

    An aggregate absent from :attr:`aggregates` is not an error and not empty — it is `UNKNOWN`, and
    :meth:`state_for` says so by synthesising the state rather than returning `None`, following
    `b8_store.projection`. F-33 is the whole reason: a caller handed `None` renders a blank panel,
    and a blank panel reads as "nothing to report".
    """

    aggregates: Mapping[str, AggregateState] = field(default_factory=dict)

    def __post_init__(self) -> None:
        clean: dict[str, AggregateState] = {}
        for state in self.aggregates.values():
            clean[state.key] = state
        object.__setattr__(self, "aggregates", MappingProxyType(clean))

    def state_for(self, aggregate_type: str, aggregate_id: str) -> AggregateState:
        """One aggregate's state — never `None`, `UNKNOWN` when nothing has arrived (F-33)."""
        found = self.aggregates.get(key_for(aggregate_type, aggregate_id))
        if found is not None:
            return found
        return AggregateState(aggregate_type=aggregate_type, aggregate_id=aggregate_id)

    def freshness_for(self, aggregate_type: str, aggregate_id: str) -> Freshness:
        return self.state_for(aggregate_type, aggregate_id).freshness

    def with_state(self, state: AggregateState) -> "ReadModels":
        """This container plus one replaced aggregate. The only way state changes here."""
        updated = dict(self.aggregates)
        updated[state.key] = state
        return ReadModels(aggregates=updated)

    def of_kind(self, aggregate_type: str) -> tuple[AggregateState, ...]:
        wanted = str(aggregate_type).strip()
        return tuple(
            state for _, state in sorted(self.aggregates.items())
            if state.aggregate_type == wanted
        )

    def not_fresh(self) -> tuple[AggregateState, ...]:
        """Every aggregate a caller must not read a number out of, in key order.

        One accessor for `STALE` *and* `UNKNOWN`, because the caller's next action is the same for
        both — do not compute with this — while the *report* keeps them apart. Two accessors would
        invite the branch that handles one and forgets the other.
        """
        return tuple(
            state for _, state in sorted(self.aggregates.items())
            if not state.freshness.trustworthy
        )

    @property
    def event_count(self) -> int:
        return sum(state.event_count for state in self.aggregates.values())

    @property
    def snapshot_state(self) -> str:
        """The one word a DTO's `snapshot_state` carries for the whole screen (§15 rule 4).

        Worst-wins, and `STALE` beats `UNKNOWN`: an aggregate with a gap is a definite failure of
        the feed, while one with no events may simply have had nothing happen to it yet. A screen
        showing `UNKNOWN` when one of its panels has a known gap would understate the problem.

        `LIVE` rather than `FRESH` for the all-good case, because this string goes into a field
        `gui/alphaforge_ui/contracts.py`'s `GlobalState` also feeds and `LIVE` is the word that
        surface already uses.
        """
        states = {state.freshness for state in self.aggregates.values()}
        if Freshness.STALE in states:
            return Freshness.STALE.value
        if Freshness.UNKNOWN in states or not states:
            return UI_UNKNOWN
        return "LIVE"

    def canonical(self) -> dict[str, Any]:
        """Every aggregate, in key order, as plain data. The material of the fingerprint."""
        return {key: self.aggregates[key].canonical() for key in sorted(self.aggregates)}

    @property
    def fingerprint(self) -> str:
        """§5.10's byte-for-byte identity, as one hash.

        Sorted keys and B8's `digest` — so two folds of the same events agree regardless of the
        order the aggregates were first seen in, and disagree the moment any folded value differs.
        `replay_guard` compares these; `AggregateState.fingerprint` is what narrows a mismatch to
        the aggregate that caused it.
        """
        return digest(self.canonical())


@dataclass(frozen=True)
class RefreshCursor:
    """What the UI is allowed to ask the event feed for (§28, §3.1's "no unbounded history").

    Every field is refused rather than corrected. A feed that silently capped a page, or that
    quietly answered "everything" with the most recent fifty, would make a UI thousands of events
    behind look exactly like a UI that is caught up — rule 4 of §15 defeated by the transport
    instead of by the projection.

    The aggregate is mandatory, which is also what `b8_store.events` requires: `after_sequence` is
    per aggregate, so "everything after 7" across aggregates is not a question with an answer.
    """

    aggregate_type: str
    aggregate_id: str
    after_sequence: int = 0
    page_size: int = DEFAULT_PAGE_SIZE

    def __post_init__(self) -> None:
        kind = str(self.aggregate_type).strip()
        identifier = str(self.aggregate_id).strip()
        if not kind or not identifier:
            raise CursorInvalid(
                "a refresh cursor names one aggregate; a cursor without one is a request for all "
                "history, which §28 does not allow the UI to receive",
                reason_code="CURSOR_UNBOUNDED",
                aggregate_type=kind[:40],
                aggregate_id=identifier[:60],
            )
        if int(self.after_sequence) < 0:
            raise CursorInvalid(
                "a cursor points forward from a sequence it has already seen; a negative one asks "
                "for events before the beginning of the log",
                reason_code="CURSOR_BACKWARDS",
                after_sequence=int(self.after_sequence),
            )
        size = int(self.page_size)
        if size < 1 or size > MAX_PAGE_SIZE:
            raise CursorInvalid(
                "a page size is at least one event and at most the bound §28 puts on what the UI "
                "may receive in one refresh",
                reason_code="PAGE_SIZE_OUT_OF_RANGE",
                page_size=size,
                maximum=MAX_PAGE_SIZE,
            )
        object.__setattr__(self, "aggregate_type", kind)
        object.__setattr__(self, "aggregate_id", identifier)
        object.__setattr__(self, "after_sequence", int(self.after_sequence))
        object.__setattr__(self, "page_size", size)

    @property
    def key(self) -> str:
        return key_for(self.aggregate_type, self.aggregate_id)

    def advanced_to(self, sequence: int) -> "RefreshCursor":
        """The next cursor, refusing to go backwards.

        A feed that accepted a lower sequence would re-serve events the UI already applied, and
        `apply` being idempotent would make that harmless *and* invisible — the UI would sit still
        while looking like it was refreshing.
        """
        if int(sequence) < self.after_sequence:
            raise CursorInvalid(
                "a cursor only moves forward; rewinding one re-serves events the UI has already "
                "applied and hides that it is not advancing",
                reason_code="CURSOR_BACKWARDS",
                after_sequence=self.after_sequence,
                requested=int(sequence),
            )
        return RefreshCursor(
            aggregate_type=self.aggregate_type,
            aggregate_id=self.aggregate_id,
            after_sequence=int(sequence),
            page_size=self.page_size,
        )


@dataclass(frozen=True)
class RefreshPage:
    """One bounded page of events, and whether there are more.

    :attr:`more` is carried rather than inferred from `len(events) == page_size`, which is right in
    every case except the one that matters: a page that happens to end exactly at the last event.
    A UI inferring "more" from a full page polls once more and gets nothing, which is harmless; a UI
    inferring "done" from a short page that was short for another reason stops refreshing, which is
    not.
    """

    cursor: RefreshCursor
    events: tuple[Event, ...] = ()
    more: bool = False

    def __post_init__(self) -> None:
        object.__setattr__(self, "events", tuple(self.events))
        if len(self.events) > self.cursor.page_size:
            raise CursorInvalid(
                "this page carries more events than the cursor asked for, which is the bound §28 "
                "puts on a refresh being applied after the fetch instead of during it",
                reason_code="PAGE_OVER_BOUND",
                events=len(self.events),
                page_size=self.cursor.page_size,
            )

    @property
    def next_cursor(self) -> RefreshCursor:
        """Where the next refresh starts. The same cursor when this page was empty."""
        if not self.events:
            return self.cursor
        return self.cursor.advanced_to(max(int(event.entity_version) for event in self.events))

    @property
    def last_sequence(self) -> int:
        return self.next_cursor.after_sequence

