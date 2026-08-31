"""B8's read models: the fold, the three words, the guard, the feed, and the real provider.

`B8.md`'s file list gives this package four rows and one job — turn `b8_event_outbox` into what a
screen shows, without ever inventing a number on the way. §9.9's three signatures are the whole
public surface:

```python
def apply(state: ReadModels, event: Event) -> ReadModels    # pure
def rebuild(events: tuple[Event, ...]) -> ReadModels
def staleness(aggregate_id: str) -> Literal["FRESH","STALE","UNKNOWN"]
```

Six modules, and the split is the purity line:

- `errors.py` — the refusals. `STALE` and `UNKNOWN` are *not* among them; they are values.
- `contracts.py` — `ReadModels`, `AggregateState`, `Freshness`, the cursor and the page. Freshness is
  derived from which sequences were folded, so a `FRESH` aggregate with a gap is unrepresentable.
- `projections.py` — §9.9's `apply` and `rebuild`. No clock, no store, no randomness; §32 case 198
  asserts it structurally rather than trusting it.
- `staleness.py` — §9.9's third signature, plus the row §15 rule 4 renders and the refusal a caller
  wanting a *number* out of a non-`FRESH` aggregate gets instead.
- `replay_guard.py` — §24 step 7. A differing replay is `FATAL` and blocks command enabling.
- `event_stream.py` — the bounded refresh feed. §28: the UI must not receive unbounded history.
- `provider.py` — the real `ReadModelProvider`, eighteen DTOs from one immutable snapshot.

`readmodel_ledger.py` is deliberately **not** re-exported. It is the only module here that imports
`core.b8_store`, and keeping it off this namespace is what makes "did something impure creep into the
fold?" answerable by reading one import line instead of a call graph — the same pattern
`sentinel_ledger`, `gate_ledger`, `council_ledger`, `sweep_ledger` and `ai_ledger` follow. Import it
by its full path when you need a store: `from core.readmodels.readmodel_ledger import startup`.
"""

from __future__ import annotations

from .contracts import (
    DEFAULT_PAGE_SIZE, FRESHNESS_STATES, MAX_PAGE_SIZE, MAX_REPLAY_WINDOW, NO_EVENTS_DETAIL,
    PROJECTION_EVENTS, READ_MODEL_CITATION, UI_UNKNOWN, AggregateState, Contribution, Event,
    Freshness, ReadModels, RefreshCursor, RefreshPage, contribution_of, key_for,
)
from .errors import (
    AggregateStale, CursorInvalid, EventOutOfOrder, FabricatedNumber, ProjectionImpure,
    ProviderContractBroken, ReadModelError, ReplayMismatch,
)
from .event_stream import MAX_PAGES, Refreshed, advance, cursor_for, follow, page
from .projections import (
    COLLECTED, PRIVATE_PREFIX, RESERVED_FIELDS, SETTLED, apply, apply_to, count_of, rebuild,
    rebuild_values, values_after,
)
from .provider import (
    AGGREGATE_FOR_DTO, COMPLIANCE_RULES, DELEGATED_METHODS, FOLD_FACTS, HUMAN_BOUNDARY,
    PROTOCOL_METHODS, PROTOCOL_RETURNS, ProviderSnapshot, RealReadModelProvider,
    assert_contract, refuse_fabricated, row_for, rows_of_kind,
)
from .replay_guard import (
    MISMATCH_SEVERITY, ReplayVerdict, bounded_window, differing, fingerprint, replay,
    require_enabled, verify,
)
from .staleness import (
    FreshnessWord, matches_for, projection_event_for, projection_row, quarantine, require_fresh,
    staleness, ui_row, worst_of,
)

__all__ = [
    "AGGREGATE_FOR_DTO",
    "COLLECTED",
    "COMPLIANCE_RULES",
    "DEFAULT_PAGE_SIZE",
    "DELEGATED_METHODS",
    "FOLD_FACTS",
    "FRESHNESS_STATES",
    "HUMAN_BOUNDARY",
    "MAX_PAGES",
    "MAX_PAGE_SIZE",
    "MAX_REPLAY_WINDOW",
    "MISMATCH_SEVERITY",
    "NO_EVENTS_DETAIL",
    "PRIVATE_PREFIX",
    "PROJECTION_EVENTS",
    "PROTOCOL_METHODS",
    "PROTOCOL_RETURNS",
    "READ_MODEL_CITATION",
    "RESERVED_FIELDS",
    "SETTLED",
    "UI_UNKNOWN",
    "AggregateStale",
    "AggregateState",
    "Contribution",
    "CursorInvalid",
    "Event",
    "EventOutOfOrder",
    "FabricatedNumber",
    "Freshness",
    "FreshnessWord",
    "ProjectionImpure",
    "ProviderContractBroken",
    "ProviderSnapshot",
    "ReadModelError",
    "ReadModels",
    "RealReadModelProvider",
    "RefreshCursor",
    "RefreshPage",
    "Refreshed",
    "ReplayMismatch",
    "ReplayVerdict",
    "advance",
    "apply",
    "apply_to",
    "assert_contract",
    "bounded_window",
    "contribution_of",
    "count_of",
    "cursor_for",
    "differing",
    "fingerprint",
    "follow",
    "key_for",
    "matches_for",
    "page",
    "projection_event_for",
    "projection_row",
    "quarantine",
    "rebuild",
    "rebuild_values",
    "refuse_fabricated",
    "replay",
    "require_enabled",
    "require_fresh",
    "row_for",
    "rows_of_kind",
    "staleness",
    "ui_row",
    "values_after",
    "verify",
    "worst_of",
]
