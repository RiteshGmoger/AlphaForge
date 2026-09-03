"""What is live, what is waiting, and which candidate a board is about.

Two questions the GUI seam could not answer, both of which have to be answered *outside* Tk or
they cannot be tested:

**Which candidate?** `gui/main_window.py` called `provider_for(...)` with no `candidate_id`, and
B2's `submission_board` signature defaults to the fixture identifier `candidate-fixture-001`. So
a live store rendered a board labelled with a candidate it has never seen —
`LiveReadModelProvider.candidate_id` exists precisely to stop that, and had no caller passing it.
:func:`latest_candidate_id` answers it from the fold.

**Is anything wrong?** A provider that fails to compose returns an empty one, and an empty read
model is indistinguishable on screen from a store with nothing in it yet. :class:`RuntimeStatus`
keeps those apart: `composition_error` is a *crash*, `candidates == 0` is an *empty store*, and a
screen showing both can say which happened.

Nothing here computes, decides or fixes anything. Every field is a row somebody else wrote, or a
count of them. The only judgement is ordering.

**Credentials.** `sec_key_usage` cannot hold key material — the column is a six-character
fingerprint under a `GLOB` check, and `cooldown_reason` is a closed status-code set specifically
so a response body cannot arrive there. This module still projects named columns rather than
passing rows through, because an allow-list keeps that true when a column is added later; a
`dict(row)` would carry whatever the new column holds straight to a screen (PHASE 12).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Mapping, Sequence

if TYPE_CHECKING:  # pragma: no cover - imported for types only
    from core.b8_store import B8Store
    from core.readmodels.contracts import ReadModels

__all__ = [
    "BACKOFF_FIELDS",
    "FINDING_FIELDS",
    "KEY_FIELDS",
    "PENDING_FIELDS",
    "PROJECTION_FIELDS",
    "RuntimeStatus",
    "candidate_choices",
    "latest_candidate_id",
    "runtime_status",
]

#: The columns a status screen may see, per table. Explicit because "everything the row has" is
#: how a credential reaches a DTO the day somebody widens a table.
KEY_FIELDS: tuple[str, ...] = (
    "gateway", "model", "fingerprint", "health", "in_flight", "concurrency",
    "rpm_used", "rpm_limit", "rpm_limit_source", "cooldown_until", "cooldown_reason", "updated_at",
)
BACKOFF_FIELDS: tuple[str, ...] = (
    "scope", "attempt", "retry_after", "delay_seconds", "reason", "opened_at", "updated_at",
)
FINDING_FIELDS: tuple[str, ...] = (
    "finding_id", "kind", "severity", "target", "detail", "measured", "threshold",
    "threshold_source", "detected_at",
)
PENDING_FIELDS: tuple[str, ...] = (
    "journal_id", "target_kind", "target_id", "decision", "severity", "state", "decided_at",
)
PROJECTION_FIELDS: tuple[str, ...] = (
    "aggregate_kind", "aggregate_id", "state", "last_applied_event_id",
    "last_applied_sequence", "gap_detail", "updated_at",
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _project(
    rows: Sequence[Mapping[str, Any]], fields: tuple[str, ...]
) -> tuple[Mapping[str, Any], ...]:
    """`rows` narrowed to `fields`, missing keys omitted rather than filled.

    Omitted, not defaulted: a screen that receives `{"severity": None}` renders a severity of
    nothing, while a screen that receives no key at all can say `UNKNOWN`. B8 makes that
    distinction everywhere and this is not the place to lose it.
    """
    return tuple(
        {name: row[name] for name in fields if name in row}
        for row in rows
    )


def candidate_choices(state: "ReadModels") -> tuple[tuple[str, str], ...]:
    """Every candidate the fold knows, newest first, as `(candidate_id, last_occurred_at)`.

    The timestamp is the largest `occurred_at` across the aggregate's applied contributions — an
    instant B8 wrote on an outbox row, not a clock read here. Ordering on it rather than on
    `last_applied_sequence` is deliberate: the outbox numbers sequences *per aggregate* behind
    `UNIQUE(aggregate_type, aggregate_id, sequence)`, so candidate A's sequence 3 and candidate
    B's sequence 3 are not comparable and sorting by them would name a "latest" candidate at
    random.

    Ties break on `candidate_id` descending so the answer is stable for two candidates written in
    the same instant, which the fixtures do.
    """
    ranked: list[tuple[str, str]] = []
    for found in state.of_kind("candidate"):
        stamps = [str(item.occurred_at) for item in found.applied if str(item.occurred_at)]
        ranked.append((str(found.aggregate_id), max(stamps) if stamps else ""))
    ranked.sort(key=lambda pair: (pair[1], pair[0]), reverse=True)
    return tuple(ranked)


def latest_candidate_id(state: "ReadModels") -> str:
    """The most recently touched candidate, or `""` when the fold has none.

    `""` and not a placeholder. Every caller has to handle "no candidate yet" anyway — it is the
    state of a store before the first run — and a placeholder id would be looked up, found
    missing, and reported as an empty candidate instead of as no candidate.

    Freshness is deliberately **not** a filter. Preferring a `FRESH` candidate would hand a screen
    an older one while the current candidate sat `STALE` and unmentioned, which is worse than
    showing the current one with its freshness attached — and the provider already carries that
    word to the UI.
    """
    ranked = candidate_choices(state)
    return ranked[0][0] if ranked else ""


@dataclass(frozen=True)
class RuntimeStatus:
    """One read-only view of a live installation: counts, waiting work, and open findings.

    Assembled by :func:`runtime_status` from stores that are already open. It holds no connection,
    so it can cross a thread boundary — which is the whole reason it exists as a value: sqlite
    connections are thread-affine and a Tk callback must not touch the one a worker opened.
    """

    observed_at: str
    candidate_id: str = ""
    candidates: tuple[tuple[str, str], ...] = ()
    programs: int = 0
    active_hypotheses: int = 0
    hypothesis_states: Mapping[str, int] = field(default_factory=dict)
    pending_actions: tuple[Mapping[str, Any], ...] = ()
    open_findings: tuple[Mapping[str, Any], ...] = ()
    stale_projections: tuple[Mapping[str, Any], ...] = ()
    backoffs: tuple[Mapping[str, Any], ...] = ()
    keys: tuple[Mapping[str, Any], ...] = ()
    not_fresh: tuple[str, ...] = ()
    unhandled_job_kinds: tuple[str, ...] = ()
    open_human_items: tuple[str, ...] = ()
    not_composed: str = ""
    composition_error: str = ""
    read_errors: tuple[str, ...] = ()

    @property
    def usable_keys(self) -> int:
        """Keys not cooling and not disabled. A count, not a verdict on any one key."""
        return sum(1 for row in self.keys if str(row.get("health") or "") == "HEALTHY")

    @property
    def cooling_keys(self) -> int:
        return sum(1 for row in self.keys if str(row.get("health") or "") == "COOLDOWN")

    @property
    def blocked(self) -> bool:
        """True when something is stopping work *now*: a crash, a failed read, or a backoff.

        Open findings and pending actions are excluded on purpose. Both are real and both belong
        on the screen, but neither prevents the next round from starting, and a health word that
        goes red for a `LOW` finding is a health word an operator learns to ignore.

        :attr:`not_composed` is excluded too, and that is the distinction the field exists for: a
        demo with no runtime behind it is not a broken installation.
        """
        return bool(self.composition_error or self.read_errors or self.backoffs)

    @property
    def headline(self) -> str:
        """One line, and it never says "healthy" — it says what it counted."""
        if self.composition_error:
            return f"COMPOSITION FAILED — {self.composition_error}"
        if self.not_composed:
            return f"NO RUNTIME — {self.not_composed}"
        if self.read_errors:
            return f"{len(self.read_errors)} READ(S) FAILED — {self.read_errors[0]}"
        parts = [
            f"{self.programs} program(s)",
            f"{self.active_hypotheses} active hypothesis(es)",
            f"{len(self.candidates)} candidate(s)",
            f"{self.usable_keys} key(s) ready",
        ]
        if self.cooling_keys:
            parts.append(f"{self.cooling_keys} cooling")
        if self.backoffs:
            parts.append(f"{len(self.backoffs)} gateway backoff(s)")
        if self.stale_projections:
            parts.append(f"{len(self.stale_projections)} stale projection(s)")
        return " · ".join(parts)

    def to_dict(self) -> dict[str, Any]:
        return {
            "observed_at": self.observed_at,
            "candidate_id": self.candidate_id,
            "candidates": [list(pair) for pair in self.candidates],
            "programs": self.programs,
            "active_hypotheses": self.active_hypotheses,
            "hypothesis_states": dict(self.hypothesis_states),
            "pending_actions": [dict(row) for row in self.pending_actions],
            "open_findings": [dict(row) for row in self.open_findings],
            "stale_projections": [dict(row) for row in self.stale_projections],
            "backoffs": [dict(row) for row in self.backoffs],
            "keys": [dict(row) for row in self.keys],
            "not_fresh": list(self.not_fresh),
            "unhandled_job_kinds": list(self.unhandled_job_kinds),
            "open_human_items": list(self.open_human_items),
            "not_composed": self.not_composed,
            "composition_error": self.composition_error,
            "read_errors": list(self.read_errors),
            "usable_keys": self.usable_keys,
            "cooling_keys": self.cooling_keys,
            "blocked": self.blocked,
            "headline": self.headline,
        }


def _guarded(
    label: str, read: Any, errors: list[str], *, default: Any
) -> Any:
    """Call `read()`, and turn a failure into a named entry in `errors` rather than a blank panel.

    One failing read must not cost the other seven. That is not defensiveness for its own sake:
    the reads come from three different databases, and a status screen whose only failure mode is
    "empty" is the exact confusion this module exists to remove — so the failure is *carried*, with
    the name of the read that produced it.
    """
    try:
        return read()
    except Exception as failure:  # noqa: BLE001 - the failure is reported, not swallowed
        errors.append(f"{label}: {type(failure).__name__}: {failure}"[:200])
        return default


def runtime_status(
    *,
    runtime: Any | None = None,
    b8: "B8Store | None" = None,
    entities: Any | None = None,
    state: "ReadModels | None" = None,
    candidate_id: str | None = None,
    unhandled_job_kinds: Sequence[str] = (),
    open_human_items: Sequence[str] = (),
    not_composed: str = "",
    composition_error: str = "",
    now: str = "",
) -> RuntimeStatus:
    """One :class:`RuntimeStatus` from whatever is available, and no exception of its own.

    `runtime` is a convenience: a :class:`~core.runtime.wiring.Runtime` supplies `b8` and
    `entities`, and either may still be passed explicitly to read a store the runtime does not
    hold. Everything is optional because the caller that needs this most is the one whose
    composition just failed and has only a `composition_error` to show.

    `not_composed` and `composition_error` are two different sentences and neither is the other's
    synonym: the first is "no runtime was built here" (fixture mode, a status call before boot),
    the second is "one was attempted and it raised". Only the second is a fault.

    `state` should be passed when the caller already folded — `provider_for(state=…)` takes the
    same object. Omitting it re-reads the whole outbox, which is correct but is a full fold, and
    doing that twice per refresh is how a status panel becomes the slowest thing on screen.
    """
    errors: list[str] = []
    store = b8 if b8 is not None else getattr(runtime, "b8", None)
    entity_store = entities if entities is not None else getattr(runtime, "entities", None)
    observed = now or _utc_now()

    folded = state
    if folded is None and store is not None:
        from core.readmodels.readmodel_ledger import rebuild_from_store

        folded = _guarded("fold", lambda: rebuild_from_store(store), errors, default=None)

    candidates: tuple[tuple[str, str], ...] = ()
    not_fresh: tuple[str, ...] = ()
    if folded is not None:
        candidates = _guarded("candidates", lambda: candidate_choices(folded), errors, default=())
        not_fresh = _guarded(
            "not_fresh",
            lambda: tuple(found.key for found in folded.not_fresh()),
            errors,
            default=(),
        )

    named = str(candidate_id) if candidate_id is not None else (
        candidates[0][0] if candidates else ""
    )

    rows: dict[str, tuple[Mapping[str, Any], ...]] = {}
    if store is not None:
        for label, read, fields in (
            ("pending_actions", store.pending_actions, PENDING_FIELDS),
            ("open_findings", store.open_findings, FINDING_FIELDS),
            ("stale_projections", store.stale_projections, PROJECTION_FIELDS),
            ("backoffs", store.backoffs, BACKOFF_FIELDS),
            ("keys", store.key_pool, KEY_FIELDS),
        ):
            rows[label] = _guarded(
                label,
                lambda read=read, fields=fields: _project(read(), fields),
                errors,
                default=(),
            )

    programs = 0
    active = 0
    states: dict[str, int] = {}
    if entity_store is not None:
        tower = _guarded("control_tower", entity_store.control_tower_dto, errors, default=None)
        if tower is not None:
            programs = len(getattr(tower, "programs", ()) or ())
            hypotheses = list(getattr(tower, "active_hypotheses", ()) or ())
            active = len(hypotheses)
            for item in hypotheses:
                word = str((item or {}).get("status") or "UNKNOWN")
                states[word] = states.get(word, 0) + 1

    return RuntimeStatus(
        observed_at=observed,
        candidate_id=named,
        candidates=candidates,
        programs=programs,
        active_hypotheses=active,
        hypothesis_states=dict(sorted(states.items())),
        pending_actions=rows.get("pending_actions", ()),
        open_findings=rows.get("open_findings", ()),
        stale_projections=rows.get("stale_projections", ()),
        backoffs=rows.get("backoffs", ()),
        keys=rows.get("keys", ()),
        not_fresh=not_fresh,
        unhandled_job_kinds=tuple(str(kind) for kind in unhandled_job_kinds),
        open_human_items=tuple(str(item) for item in open_human_items),
        not_composed=str(not_composed),
        composition_error=str(composition_error),
        read_errors=tuple(errors),
    )
