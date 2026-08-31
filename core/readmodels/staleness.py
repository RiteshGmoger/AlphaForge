"""§9.9's `staleness`, and the row a screen renders instead of a blank one.

```python
def staleness(aggregate_id: str) -> Literal["FRESH","STALE","UNKNOWN"]
```

The spec's signature takes an id and reaches for state; this one takes the state first
(`staleness(models, aggregate_id)`), because §5.10 puts `apply` and everything derived from it under
"no connection" and a function that fetched its own state would need one. The return type is the
spec's literal exactly — the three words, as strings, so they can go into
`rm_projection_state.state`, into a DTO's `snapshot_state` and into a log line without a conversion
step that could turn one of them into a blank.

What this module is *for* is the second half of §5.10, which is a rendering rule as much as a data
rule: "`STALE` and `UNKNOWN` are distinct and both reach the UI as themselves. Neither is rendered as
a number, a zero, or an empty state that looks like 'nothing to report'." So:

- :func:`staleness` answers the question in one word.
- :func:`ui_row` answers it in the shape §15 rule 4 asks for — the word, the reason, and **the
  last-applied event id for `STALE`**, which is the thing that makes a staleness report actionable
  rather than merely alarming.
- :func:`require_fresh` is the refusal side. A caller that wants a *number* gets an aggregate or an
  exception, never a default, because R-8's cost is paid by the code that adds up a column and gets a
  plausible total.
- :func:`projection_row` builds exactly the keyword arguments `b8_store.advance_projection` takes, so
  the in-memory state and the stored row cannot describe the same aggregate differently. It is pure —
  the ledger passes the result to the store; this module never sees one.

`aggregate_type` is optional on the lookups, because §9.9's signature has only an id. When it is
omitted every kind is searched and the **worst** answer wins: `STALE` over `UNKNOWN` over `FRESH`. An
id that names a `STALE` aggregate under one kind and a `FRESH` one under another is a caller being
imprecise, and answering `FRESH` to an imprecise question is how a gap gets rendered as a clean
screen.

Pure: no clock, no store, no provider, no randomness.
"""

from __future__ import annotations

from typing import Any, Literal

from .contracts import (
    PROJECTION_EVENTS, UI_UNKNOWN, AggregateState, Freshness, ReadModels,
)
from .errors import AggregateStale

__all__ = [
    "FreshnessWord",
    "matches_for",
    "projection_event_for",
    "projection_row",
    "quarantine",
    "require_fresh",
    "staleness",
    "ui_row",
    "worst_of",
]

#: §9.9's literal return type, spelled once.
FreshnessWord = Literal["FRESH", "STALE", "UNKNOWN"]

#: Worst-first, for :func:`worst_of`. `STALE` outranks `UNKNOWN` because a gap is a known failure of
#: the feed while "no events yet" may simply be an aggregate nothing has happened to — and a screen
#: that reported the milder of the two would understate a feed that is actually broken.
_SEVERITY: tuple[Freshness, ...] = (Freshness.STALE, Freshness.UNKNOWN, Freshness.FRESH)


def matches_for(
    state: ReadModels, aggregate_id: str, *, aggregate_type: str = ""
) -> tuple[AggregateState, ...]:
    """Every aggregate carrying this id, in key order. Empty when none does.

    Empty is not an error: an aggregate with no events is `UNKNOWN` (F-33), and the callers below
    turn the empty tuple into that word rather than into a `KeyError` a UI would have to catch.
    """
    wanted = str(aggregate_id).strip()
    kind = str(aggregate_type).strip()
    return tuple(
        found for _, found in sorted(state.aggregates.items())
        if found.aggregate_id == wanted and (not kind or found.aggregate_type == kind)
    )


def worst_of(states: tuple[AggregateState, ...]) -> Freshness:
    """The least trustworthy freshness among these aggregates; `UNKNOWN` for none at all."""
    present = {found.freshness for found in states}
    for level in _SEVERITY:
        if level in present:
            return level
    return Freshness.UNKNOWN


def staleness(
    state: ReadModels, aggregate_id: str, *, aggregate_type: str = ""
) -> FreshnessWord:
    """§9.9's three words, for one aggregate id. Never `None`, never an empty string."""
    word: Any = worst_of(matches_for(state, aggregate_id, aggregate_type=aggregate_type)).value
    return word


def require_fresh(
    state: ReadModels, aggregate_type: str, aggregate_id: str
) -> AggregateState:
    """The aggregate, or :class:`~.errors.AggregateStale` — the door for a caller wanting a number.

    Deliberately not a `bool` and not an `Optional`. A predicate invites `if fresh(...)` with an
    `else` that supplies a zero, and R-8's whole point is that the zero is indistinguishable from a
    real measurement once it has been rendered. An exception has no `else` branch to fill in.
    """
    found = state.state_for(aggregate_type, aggregate_id)
    if not found.freshness.trustworthy:
        raise AggregateStale(
            "this read model cannot supply a number yet, and rendering a zero here would be "
            "indistinguishable from a measured zero forever",
            reason_code="AGGREGATE_NOT_FRESH",
            state=found.freshness.value,
            aggregate_id=found.aggregate_id[:60],
            detail=found.gap_detail[:120],
        )
    return found


def ui_row(state: ReadModels, aggregate_type: str, aggregate_id: str) -> dict[str, Any]:
    """§15 rule 4's row: the word, the reason, and the last-applied event id for `STALE`.

    Every key is always present and no value is ever `None` or `""` — `last_applied_event_id` reads
    `"UNKNOWN"` rather than empty for an aggregate that has never applied one. "An empty table with
    no marker reads as 'nothing to report', which is a lie", and an empty *cell* is the same lie one
    level down.

    `count` is the number of events applied, which is a fact about the fold rather than a
    measurement, so it is safe on a non-`FRESH` aggregate where a folded value would not be. It is
    also the field that makes "this panel is behind" legible: `12 of 15 events applied` is a sentence
    a researcher can act on.
    """
    found = state.state_for(aggregate_type, aggregate_id)
    return {
        "aggregate_type": found.aggregate_type,
        "aggregate_id": found.aggregate_id,
        "state": found.freshness.value,
        "detail": found.gap_detail or "every event in this aggregate's sequence has been applied",
        "last_applied_event_id": found.last_applied_event_id or UI_UNKNOWN,
        "last_applied_sequence": found.last_applied_sequence,
        "missing_sequences": list(found.gaps),
        "events_applied": found.event_count,
        "renders_as": found.freshness.value,
    }


def projection_row(found: AggregateState) -> dict[str, Any]:
    """The keyword arguments `b8_store.advance_projection` takes, for one aggregate.

    Built here rather than in the ledger so the mapping from a folded state to a stored row is pure
    and testable without a database. `aggregate_kind` is the store's column name for what this
    package calls `aggregate_type`; the rename happens once, here, rather than at every call site.

    `gap_detail` is `None` for `FRESH` and a sentence otherwise, which is exactly what the table's
    `CHECK(state = 'FRESH' OR gap_detail present)` requires — so a state this package considers
    valid is a row the store will accept, and `GAP_UNEXPLAINED` becomes unreachable through this
    path rather than merely unlikely.
    """
    return {
        "aggregate_kind": found.aggregate_type,
        "aggregate_id": found.aggregate_id,
        "last_applied_event_id": found.last_applied_event_id or "",
        "last_applied_sequence": found.last_applied_sequence,
        "state": found.freshness.value,
        "gap_detail": found.gap_detail or None,
    }


def projection_event_for(found: AggregateState) -> str | None:
    """§10's `READ_MODEL_STALE` / `READ_MODEL_UNKNOWN`, under their registered names; `None` if fresh.

    One place to ask, so a future control-plane door that emits these does not have to know that the
    registry spells them `PROJECTION_*`. There is no door today — §23.1 keeps `_emit` private so an
    event and the state change it describes commit together, and a projection's state change is
    `advance_projection`'s row.
    """
    return PROJECTION_EVENTS.get(found.freshness.value)


def quarantine(state: ReadModels) -> dict[str, Any]:
    """§15 rule 14's visible `UNKNOWN` quarantine — a count and the aggregates in it.

    A count *and* the list. B7's R-2 is mitigated by somebody looking at this daily, and a bare
    number is not something a person can act on; the ids are what turns "3 unknown" into "these
    three". No age: an aggregate with no events has no timestamp to be old, and inventing one from
    the current time would be the clock this package does not have.
    """
    stale = tuple(found for found in state.not_fresh() if found.freshness is Freshness.STALE)
    unknown = tuple(found for found in state.not_fresh() if found.freshness is Freshness.UNKNOWN)
    return {
        "stale_count": len(stale),
        "unknown_count": len(unknown),
        "stale": [found.key for found in stale],
        "unknown": [found.key for found in unknown],
        "snapshot_state": state.snapshot_state,
    }
