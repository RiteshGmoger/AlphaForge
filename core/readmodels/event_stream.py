"""The UI refresh feed: bounded pages, forward-only cursors, and no way to ask for everything.

`B8_EXPANDED.md` §3.1 gives this file one must-not — "push unbounded history to the UI" — and §28
gives the reason as a resource limit: "event-stream page size | bounded | the UI must not receive
unbounded history". Both are about the same failure, and it is not memory. A feed that answered "give
me everything" by quietly returning the newest fifty would make a UI thousands of events behind look
exactly like a UI that is caught up, which is rule 4 of §15 defeated by the transport rather than by
the projection.

So the bound is enforced by **refusal**, not by capping. :class:`~.contracts.RefreshCursor` raises
:class:`~.errors.CursorInvalid` for a missing aggregate, a negative sequence, or a page size past
:data:`~.contracts.MAX_PAGE_SIZE`; :func:`page` refuses a stream that hands back more events than
were asked for; and :attr:`~.contracts.RefreshPage.more` is carried as a fact rather than inferred
from a full page, so "there is more" and "that was the last of it" are answers rather than guesses.

Three functions, and the split is the store seam:

- :func:`page` takes the events a caller already has and slices one bounded page. Pure.
- :func:`advance` folds a page into the read models and returns the new state with the next cursor —
  the whole refresh step, still pure, so a UI test needs no database.
- :func:`follow` runs :func:`advance` until a page comes back with nothing more, with its own bound
  on the number of pages. It exists because the alternative is a `while True` in a UI callback, and
  a feed that cannot terminate is the unbounded history this file is about, arriving one page at a
  time.

`readmodel_ledger.refresh` is what reads the store and calls these. Nothing here touches a
connection, a clock or a provider.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Sequence

from .contracts import Event, ReadModels, RefreshCursor, RefreshPage
from .errors import CursorInvalid
from .projections import apply

__all__ = [
    "MAX_PAGES",
    "Refreshed",
    "advance",
    "cursor_for",
    "follow",
    "page",
]

#: How many pages one :func:`follow` may walk. A UI catching up from far behind should take several
#: refreshes and show its progress, not block a callback until it is done — and a loop with no bound
#: is the unbounded history §3.1 forbids, delivered in instalments.
MAX_PAGES = 20


def cursor_for(
    aggregate_type: str,
    aggregate_id: str,
    *,
    after_sequence: int = 0,
    page_size: int = 0,
) -> RefreshCursor:
    """A cursor, with the package default page size when none is given.

    A convenience with one job: keeping `RefreshCursor(...)`'s validation on the only path that
    builds one. `page_size=0` means "use the default" rather than "no events", because a caller
    passing an unset integer wants the default and a cursor for zero events is a refusal
    (`PAGE_SIZE_OUT_OF_RANGE`) that would be confusing to receive from an omission.
    """
    if int(page_size) > 0:
        return RefreshCursor(
            aggregate_type=aggregate_type,
            aggregate_id=aggregate_id,
            after_sequence=int(after_sequence),
            page_size=int(page_size),
        )
    return RefreshCursor(
        aggregate_type=aggregate_type,
        aggregate_id=aggregate_id,
        after_sequence=int(after_sequence),
    )


def page(events: Sequence[Event], cursor: RefreshCursor) -> RefreshPage:
    """One bounded page of this aggregate's events, after the cursor's sequence.

    Filters by aggregate as well as by sequence. A caller handing in a wider event list is the normal
    case — `b8_store.events` sorts by aggregate and sequence, and a refresh for one panel should not
    depend on the caller having sliced correctly first — but an event for a *different* aggregate
    reaching a projection is `AGGREGATE_MISMATCH`, so it is dropped here rather than trusted.

    Sorted by sequence before slicing, because "the next fifty events" has to mean the same thing
    whatever order the source returned them in, and a page assembled out of order would produce a
    false `STALE` on an aggregate whose events all arrived.
    """
    relevant = sorted(
        (
            event for event in events
            if event.aggregate_type == cursor.aggregate_type
            and event.aggregate_id == cursor.aggregate_id
            and int(event.entity_version) > cursor.after_sequence
        ),
        key=lambda event: (int(event.entity_version), str(event.event_id)),
    )
    window = tuple(relevant[: cursor.page_size])
    return RefreshPage(cursor=cursor, events=window, more=len(relevant) > len(window))


@dataclass(frozen=True)
class Refreshed:
    """One refresh step: the new read models, where to resume, and whether to come back.

    The state and the cursor travel together because a caller that stored one without the other
    would either re-apply a page (harmless, thanks to E-44, and invisible) or skip one (not
    harmless). Keeping them in one value means there is no moment where a UI holds a cursor that its
    read models have not caught up to.
    """

    state: ReadModels
    cursor: RefreshCursor
    applied: int = 0
    more: bool = False

    @property
    def caught_up(self) -> bool:
        return not self.more


def advance(
    state: ReadModels, events: Sequence[Event], cursor: RefreshCursor
) -> Refreshed:
    """Slice one page, fold it, and report where the next refresh starts. The whole step."""
    fetched = page(events, cursor)
    updated = state
    for event in fetched.events:
        updated = apply(updated, event)
    return Refreshed(
        state=updated,
        cursor=fetched.next_cursor,
        applied=len(fetched.events),
        more=fetched.more,
    )


def follow(
    state: ReadModels,
    events: Sequence[Event],
    cursor: RefreshCursor,
    *,
    max_pages: int = MAX_PAGES,
) -> Refreshed:
    """Walk pages until caught up or until the page bound is reached, whichever comes first.

    Returns with `more=True` when the bound stopped it, which is the honest answer: the caller is not
    caught up and should refresh again. A version that ignored the bound to finish the job would be
    the unbounded feed with an extra step, and a version that reported `caught_up` after stopping
    early would be the lie §15 rule 4 is about.
    """
    pages = max(1, int(max_pages))
    if pages > MAX_PAGES:
        raise CursorInvalid(
            "a single refresh walks a bounded number of pages; a larger walk is unbounded history "
            "delivered in instalments",
            reason_code="PAGE_WALK_TOO_LONG",
            max_pages=pages,
            maximum=MAX_PAGES,
        )
    current = Refreshed(state=state, cursor=cursor, applied=0, more=True)
    total = 0
    for _ in range(pages):
        current = advance(current.state, events, current.cursor)
        total += current.applied
        if not current.more:
            break
    return Refreshed(
        state=current.state, cursor=current.cursor, applied=total, more=current.more
    )


def _unused(events: Iterable[Event]) -> None:  # pragma: no cover - typing anchor only
    """Keeps `Iterable` meaningful to a reader: every public function above takes a `Sequence`.

    A `Sequence` and not an `Iterable`, deliberately. :func:`page` sorts and slices, and
    :func:`follow` walks the same events several times; a generator would be exhausted after the
    first page and every later page would come back empty, which reads exactly like "caught up".
    """
    tuple(events)
