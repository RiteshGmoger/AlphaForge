"""The one module in this package that may hold a `B8Store`. Everything above it stays pure.

`core/readmodels/` has a hard rule from §32 case 198 — `apply` imports no DB module — and this file
is where the rule is paid for rather than avoided. It is the only module here that imports
`core.b8_store`, it is **not re-exported** from `__init__.py` (the house pattern every stage follows:
`sentinel_ledger`, `gate_ledger`, `council_ledger`, `sweep_ledger`, `ai_ledger`), and everything it
does is: read rows, hand them to a pure function, write rows back.

Four jobs, and each one is a numbered step of §24's startup sequence:

- :func:`rebuild_from_store` reads `b8_event_outbox` and folds it — **step 6**, "rebuild
  `rm_projection_state` per aggregate".
- :func:`record_projections` writes each folded aggregate back through `advance_projection`, using
  `staleness.projection_row` so the in-memory word and the stored word cannot differ.
- :func:`verify_startup` is **step 7**: `replay_guard` over a bounded window, `FATAL` on a mismatch,
  and no command enabling. It raises. There is no flag to ignore.
- :func:`provider_for` builds the :class:`~.provider.RealReadModelProvider` — wiring in the five
  delegates that other parts own (§11.1, "integration is substitution") and the handful of table
  reads a pure fold cannot do, which is **step 8**: "re-derive every sweep count from rows. Never
  trust a stored counter."

**The drift guard.** `contracts.FRESHNESS_STATES` is a deliberate copy of
`b8_store.PROJECTION_STATES`, because importing the store into `contracts.py` would put `sqlite3` in
`apply`'s import graph. A copy is a real risk, so it is checked here — at import time, in the one
module that can see both — and again in `tests/test_b8_readmodels.py`. Recorded in
`docs/backend/B8_RESULTS.md`.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any, Callable, Iterable, Mapping

from ..b8_store import PROJECTION_STATES
from .contracts import (
    FRESHNESS_STATES, MAX_REPLAY_WINDOW, UI_UNKNOWN, Event, ReadModels, RefreshCursor,
)
from .errors import ReadModelError
from .event_stream import MAX_PAGES, Refreshed, advance, follow
from .projections import rebuild
from .provider import ProviderSnapshot, RealReadModelProvider, assert_contract
from .replay_guard import ReplayVerdict, replay, require_enabled
from .staleness import projection_row, quarantine

if TYPE_CHECKING:  # pragma: no cover - import-time typing only
    from ..b8_store import B8Store

__all__ = [
    "DELEGATE_SOURCES",
    "catch_up",
    "envelope_from_row",
    "events_from",
    "provider_for",
    "readmodel_snapshot",
    "rebuild_from_store",
    "record_projections",
    "refresh",
    "startup",
    "verify_startup",
]

if tuple(PROJECTION_STATES) != tuple(FRESHNESS_STATES):  # pragma: no cover - import-time guard
    raise ReadModelError(
        "the projection states this package mirrors have drifted from the store's, so an in-memory "
        "freshness word could be written into a column that refuses it",
        reason_code="PROJECTION_STATES_DRIFT",
        store=",".join(PROJECTION_STATES),
        readmodels=",".join(FRESHNESS_STATES),
    )

#: Where each delegated DTO comes from, as prose a reader can act on. Used in the refusal
#: :class:`~.provider.ProviderSnapshot.delegate` raises, so "nobody wired the Quartermaster" names the
#: module that owns one instead of leaving the next person to grep for it.
DELEGATE_SOURCES: Mapping[str, str] = {
    "control_tower": "core/entities/store.py:EntityStore.control_tower_dto",
    "workspace": "core/entities/store.py:EntityStore.workspace_dto",
    "simulation_campaign": "core/simulation/read_models.py:SimulationReadModels.simulation_campaign",
    "quartermaster": "core/quartermaster/quartermaster.py:Quartermaster.quartermaster_dto",
    "evidence_packet": "core/simulation/read_models.py:SimulationReadModels.evidence_packet",
}


def envelope_from_row(row: Mapping[str, Any]) -> Event:
    """One `b8_event_outbox` row as an :class:`~.contracts.Event`.

    `sequence` becomes `entity_version`. That is the mapping the whole package rests on and it is
    worth being explicit about: B2's envelope calls the field an *entity revision* several events may
    share, while B8's outbox holds it under `UNIQUE(aggregate_type, aggregate_id, sequence)`, so
    inside B8 it is a per-aggregate sequence and a hole in it is detectable. `AggregateState` is
    documented against the same fact.

    `payload_hash` is carried across rather than recomputed. It was hashed at write time from the
    payload as written; recomputing it here would make a stored hash and a folded hash agree by
    construction, which is exactly the disagreement a corrupt row should show.
    """
    payload = row.get("payload_json")
    decoded = json.loads(payload) if isinstance(payload, str) and payload else {}
    return Event(
        event_id=str(row["event_id"]),
        event_type=str(row["event_type"]),
        aggregate_type=str(row["aggregate_type"]),
        aggregate_id=str(row["aggregate_id"]),
        entity_version=int(row["sequence"]),
        occurred_at=str(row.get("occurred_at") or ""),
        payload=dict(decoded) if isinstance(decoded, Mapping) else {"value": decoded},
        payload_hash=str(row.get("payload_hash") or ""),
    )


def events_from(rows: Iterable[Mapping[str, Any]]) -> tuple[Event, ...]:
    """A row iterable as envelopes, in the order given — `b8_store.events`' order, preserved.

    Not sorted. The store already returns `ORDER BY aggregate_type, aggregate_id, sequence`, and
    re-sorting here would hide an out-of-order stream from `rebuild`, which is the one thing E-43
    needs to be visible through the real path.
    """
    return tuple(envelope_from_row(row) for row in rows)


def rebuild_from_store(
    store: "B8Store",
    *,
    aggregate_type: str | None = None,
    aggregate_id: str | None = None,
    limit: int | None = None,
) -> ReadModels:
    """§24 step 6: fold the outbox into `ReadModels`.

    `limit` takes the most recent events only, for a caller that wants a bounded fold. It is `None` by
    default because step 6 rebuilds *per aggregate* from the whole log — R-14's "a full replay at every
    boot is an outage" is about step 7's verification pass, not about the rebuild, and a bounded
    rebuild would produce `STALE` for every aggregate whose early events fell outside the bound.
    """
    rows = store.events(aggregate_type=aggregate_type, aggregate_id=aggregate_id)
    events = events_from(rows)
    if limit is not None:
        events = events[-max(1, int(limit)):]
    return rebuild(events)


def refresh(store: "B8Store", state: ReadModels, cursor: RefreshCursor) -> Refreshed:
    """One bounded refresh: read this aggregate's events after the cursor, fold one page.

    The `after_sequence` goes to the *store*, not just to :func:`~.event_stream.page`. Filtering in
    memory would work and would read the whole aggregate's history off disk to do it, which is §28's
    bound satisfied for the UI and ignored for the database.
    """
    rows = store.events(
        aggregate_type=cursor.aggregate_type,
        aggregate_id=cursor.aggregate_id,
        after_sequence=cursor.after_sequence,
    )
    return advance(state, events_from(rows), cursor)


def catch_up(
    store: "B8Store",
    state: ReadModels,
    cursor: RefreshCursor,
    *,
    max_pages: int = MAX_PAGES,
) -> Refreshed:
    """Walk up to `max_pages` pages in one call, then report honestly whether more remain.

    One read, several pages. The events after the cursor are fetched once and paged in memory,
    because re-querying per page would turn a bounded catch-up into `max_pages` round trips for data
    the first query already returned.
    """
    rows = store.events(
        aggregate_type=cursor.aggregate_type,
        aggregate_id=cursor.aggregate_id,
        after_sequence=cursor.after_sequence,
    )
    return follow(state, events_from(rows), cursor, max_pages=max_pages)


def record_projections(
    store: "B8Store", state: ReadModels, *, updated_at: str
) -> tuple[str, ...]:
    """Write every folded aggregate back to `rm_projection_state`. §24 step 6's second half.

    `updated_at` is a caller argument. This module has a store and still has no clock — the timestamp
    belongs to whatever ran the startup sequence, and a ledger that stamped its own would make two
    identical rebuilds write two different rows.

    Returns the keys written, in order, so a startup log line can say how many aggregates it
    reconciled rather than only that it finished.
    """
    written: list[str] = []
    for key in sorted(state.aggregates):
        found = state.aggregates[key]
        store.advance_projection(updated_at=str(updated_at), **projection_row(found))
        written.append(key)
    return tuple(written)


def verify_startup(
    store: "B8Store", *, limit: int = MAX_REPLAY_WINDOW, enforce: bool = True
) -> ReplayVerdict:
    """§24 step 7: replay a bounded recent window and refuse to enable commands on a mismatch.

    `enforce=True` is the step as written — :func:`~.replay_guard.require_enabled` raises
    :class:`~.errors.ReplayMismatch`, which is `FATAL` and "not a retry candidate" (§21). `False` is
    for a caller that wants the verdict to *report* (a health screen, a test), and it is a keyword so
    that turning the guard off is visible at the call site rather than being the default a hurried
    startup path falls into.
    """
    events = events_from(store.events())
    verdict = replay(events, limit=limit)
    return require_enabled(verdict) if enforce else verdict


def _table_reads(
    store: "B8Store", *, candidate_id: str | None
) -> dict[str, tuple[Mapping[str, Any], ...]]:
    """The row reads §24 step 8 asks for, for the one candidate a board is showing.

    Only what a screen needs, and only when it names a candidate. A snapshot that pre-read every
    candidate's seats and rungs would be the unbounded history §3.1 forbids, arriving through the
    provider instead of through the feed.

    A key present with an empty tuple means "read, and there are none". A key *absent* means "nobody
    read this", and :meth:`~.provider.ProviderSnapshot.table` keeps those two apart — which is why
    this returns `{}` rather than empty tuples when no candidate was named.
    """
    if not candidate_id:
        return {}
    seats: list[Mapping[str, Any]] = []
    for council in store.councils_for(candidate_id):
        seats.extend(store.seat_outcomes(str(council["result_id"])))
    rungs: list[Mapping[str, Any]] = []
    for report in store.ladders_for(candidate_id):
        rungs.extend(store.ladder_steps(str(report["report_id"])))
    return {
        "council_seats": tuple(seats),
        "ladder_checks": tuple(rungs),
        "gate_evals": tuple(store.gate_evals(candidate_id)),
    }


def readmodel_snapshot(
    store: "B8Store",
    *,
    delegates: Mapping[str, Callable[..., Any]] | None = None,
    candidate_id: str | None = None,
    updated_at: str = UI_UNKNOWN,
    config_hash: str = UI_UNKNOWN,
    rule_bundle_hash: str = UI_UNKNOWN,
    state: ReadModels | None = None,
) -> ProviderSnapshot:
    """One immutable snapshot: the fold, the delegates, and the rows for one candidate.

    `state` lets a caller that already folded (a UI holding read models across refreshes) build a
    snapshot without re-reading the log. Passing it is the normal path after startup; omitting it
    rebuilds, which is correct but is a full fold.
    """
    folded = state if state is not None else rebuild_from_store(store)
    return ProviderSnapshot(
        state=folded,
        delegates=dict(delegates or {}),
        tables=_table_reads(store, candidate_id=candidate_id),
        last_updated=str(updated_at),
        config_hash=str(config_hash),
        rule_bundle_hash=str(rule_bundle_hash),
    )


def provider_for(
    store: "B8Store",
    *,
    delegates: Mapping[str, Callable[..., Any]] | None = None,
    candidate_id: str | None = None,
    updated_at: str = UI_UNKNOWN,
    config_hash: str = UI_UNKNOWN,
    rule_bundle_hash: str = UI_UNKNOWN,
    state: ReadModels | None = None,
    check: bool = False,
) -> RealReadModelProvider:
    """The real provider, wired to this store.

    `check=False` by default even though :func:`~.provider.assert_contract` exists and is cheap,
    because it *calls all eighteen methods* — including the five delegated ones, which is a refusal
    when a caller only wired the two a particular screen needs. Startup passes `check=True`; a
    single-panel refresh does not.
    """
    provider = RealReadModelProvider(
        readmodel_snapshot(
            store,
            delegates=delegates,
            candidate_id=candidate_id,
            updated_at=updated_at,
            config_hash=config_hash,
            rule_bundle_hash=rule_bundle_hash,
            state=state,
        )
    )
    return assert_contract(provider) if check else provider


def startup(
    store: "B8Store",
    *,
    updated_at: str,
    limit: int = MAX_REPLAY_WINDOW,
    enforce: bool = True,
) -> dict[str, Any]:
    """§24 steps 6, 7 and 8 in the order the spec puts them. Commands stay off until this returns.

    Step 6 folds the log and writes `rm_projection_state`; step 7 replays a bounded window and raises
    on a mismatch; step 8's rule — counts come from rows, never from a stored counter — is a property
    of what the fold produces rather than a step to run, so what is returned here is the evidence for
    it: `quarantine`, which names every aggregate a number may not be read out of.

    The order matters and is the spec's. Verifying before recording would leave `rm_projection_state`
    describing a fold nobody checked; recording after a `FATAL` mismatch would persist rows derived
    from an `apply` that is not a function of its arguments. So: fold, record, verify, and let the
    verification raise before `commands_enabled` is read.

    Returns a dict rather than a dataclass because this is what a startup log line and a health panel
    both need, and both of them serialise it.
    """
    state = rebuild_from_store(store)
    written = record_projections(store, state, updated_at=updated_at)
    verdict = verify_startup(store, limit=limit, enforce=enforce)
    return {
        "aggregates": len(written),
        "events_applied": state.event_count,
        "snapshot_state": state.snapshot_state,
        "fingerprint": state.fingerprint,
        "replay": verdict.details(),
        "commands_enabled": verdict.commands_enabled,
        "quarantine": quarantine(state),
    }
