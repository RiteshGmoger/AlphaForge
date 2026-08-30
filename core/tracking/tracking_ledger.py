"""The only module in `core/tracking` that touches a store or a clock.

Everything else in this package is arithmetic and text over values. This is the seam, and it is a
separate file for the same reason `submission_ledger`, `gate_ledger`, `council_ledger` and
`strategy_ledger` are: a reviewer reading an import line can tell whether a caller merely built a
timeline or appended a row that can never be updated.

What it holds that the pure modules cannot:

- **`recorded_at` is the writer's clock and `observed_at` is the platform's.** Both go in the row.
  A state observed at 09:00 and recorded at 12:00 is visible as exactly that, which is what makes
  a late-recorded observation distinguishable from a late-*happening* one.
- **Replay is reported, not hidden.** `record_observation` returns `written=False` when §22's
  `UNIQUE(alpha_id, from_state, to_state, observed_at)` already had the row. Two genuinely separate
  observations of one edge differ in `observed_at` and are both kept (E-37), so a `False` here is a
  retry and reporting it as a new transition would make one observation look like two.
- **The from-state comes from the store, not from the caller.** `observe_and_record` asks
  `lifecycle_state` what was last observed and builds the edge from that. A caller that guessed its
  own from-state could write `ACTIVE -> DECOMMISSIONED` onto an alpha the store last saw as
  `SUBMITTED` — a legal-looking edge on an impossible timeline.
- **`None` from the store becomes `UNKNOWN`, and the difference stays available.**
  `B8Store.lifecycle_state` returns `None` when nothing was ever observed; `state_now` maps that to
  `LifecycleState.UNKNOWN` because that is §8.4's answer, and `ever_observed` is there for a caller
  that needs to tell "never looked" from "looked and could not interpret". Neither ever becomes
  `ACTIVE` (E-38, F-25).

There is no `set_state`, no `refresh`, and nothing here takes an HTTP client. A transition arrives
because something read the platform and said so; this module writes down what it was told, with
the evidence kind that says how.

Deliberately **not** re-exported from `core/tracking/__init__.py`, following `submission_ledger`,
`gate_ledger`, `council_ledger`, `decision_journal`, `sweep_ledger` and `strategy_ledger`.
`from core.tracking import record_observation` raises `ImportError`, and a test asserts it.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from .contracts import EvidenceKind, LifecycleState, Timeline, Transition
from .post_submission import build_timeline, observe

if TYPE_CHECKING:  # pragma: no cover - import cycle avoidance only
    from ..b8_store import B8Store

__all__ = [
    "TransitionReceipt",
    "ever_observed",
    "observe_and_record",
    "record_observation",
    "state_now",
    "timeline_for",
    "transitions_for",
]

@dataclass(frozen=True)
class TransitionReceipt:
    """What recording one observed transition did.

    ``written`` is `False` on a replay — the same edge for the same alpha at the same
    ``observed_at``, which §22 makes one row. ``transition`` is carried whole rather than as a
    handful of strings so a caller looping over receipts can read the cause and the reasons back
    without re-reading the store; E-37's four rows are four receipts, and the caller has to be able
    to say which four.
    """

    transition: Transition
    written: bool

    @property
    def alpha_id(self) -> str:
        return self.transition.alpha_id

    @property
    def edge(self) -> str:
        return self.transition.edge

    @property
    def replayed(self) -> bool:
        return not self.written

    @property
    def state(self) -> LifecycleState:
        """The state now observed — the edge's to-state, which is what the store will report."""
        return self.transition.to_state


def record_observation(
    store: "B8Store", transition: Transition, *, recorded_at: str | None = None
) -> TransitionReceipt:
    """Append one observed edge to `tr_post_submission`, with its event row (§23.1 boundary 8).

    ``recorded_at`` is the writer's clock and is optional only because the store defaults it to
    ``observed_at``. Passing it is better: the pair is what makes an observation recorded three
    hours later visible rather than merely plausible.

    The `Transition` was already validated at construction — legal edge, non-blank evidence kind —
    so what the store adds here is the append-only guarantee and §22's replay collapse, not a
    second opinion on the edge.
    """
    written = bool(
        store.record_transition(
            **transition.fields,
            recorded_at=None if recorded_at is None else str(recorded_at),
        )
    )
    return TransitionReceipt(transition=transition, written=written)


def observe_and_record(
    store: "B8Store",
    alpha_id: str,
    state: LifecycleState | str,
    *,
    observed_at: str,
    evidence_kind: str | EvidenceKind,
    evidence_ref: str | None = None,
    cause: str | None = None,
    recorded_at: str | None = None,
) -> TransitionReceipt:
    """Read what was last observed, build the edge to ``state``, and append it. One call.

    The from-state is `lifecycle_state`'s answer, not the caller's: a caller that supplied its own
    could write a legal-looking edge onto an impossible timeline. `None` from the store means
    nothing was ever observed and the edge starts at `UNKNOWN`, which is how B8 begins watching an
    alpha that has been live for a month.

    An observation of the state the alpha is already in raises `TransitionIllegal` from
    `Transition` rather than writing a self-edge. That is deliberate: re-reading `ACTIVE` and
    finding `ACTIVE` is a confirmation, and `tr_post_submission`'s rows are edges — the schema
    refuses it too (`CHECK(from_state <> to_state)`).
    """
    current = store.lifecycle_state(str(alpha_id))
    transition = observe(
        alpha_id,
        state,
        observed_at=observed_at,
        evidence_kind=evidence_kind,
        evidence_ref=evidence_ref,
        cause=cause,
        current=current,
    )
    return record_observation(store, transition, recorded_at=recorded_at)


def transitions_for(store: "B8Store", alpha_id: str) -> list[dict[str, Any]]:
    """Every stored transition row for one alpha, oldest first, exactly as stored."""
    return store.transitions(str(alpha_id))


def timeline_for(store: "B8Store", alpha_id: str) -> Timeline:
    """The stored rows as a `Timeline`, with every repeat preserved (E-37).

    `build_timeline` re-validates each row on the way through, so a row written before a transition
    table change shows up as a named gap in `Timeline.reasons` rather than as a board rendering an
    edge §8.4 does not have.
    """
    return build_timeline(str(alpha_id), transitions_for(store, alpha_id))


def state_now(store: "B8Store", alpha_id: str) -> LifecycleState:
    """The last state observed, or `UNKNOWN`. Never `ACTIVE` by default (E-38, F-25).

    `B8Store.lifecycle_state` returns `None` when nothing was ever observed, and this maps that to
    `UNKNOWN` because that is §8.4's answer for an alpha nobody has read. A caller that needs to
    tell the two apart calls `ever_observed`.
    """
    stored = store.lifecycle_state(str(alpha_id))
    return LifecycleState.UNKNOWN if stored is None else LifecycleState(stored)


def ever_observed(store: "B8Store", alpha_id: str) -> bool:
    """Has anything at all been observed about this alpha?

    Kept separate from `state_now` so "nobody has looked" stays distinguishable from a state that
    was read. Both answer `UNKNOWN`-shaped questions and they have different remedies: one is a
    fetch, the other is a platform that said something this system could not interpret.
    """
    return store.lifecycle_state(str(alpha_id)) is not None


