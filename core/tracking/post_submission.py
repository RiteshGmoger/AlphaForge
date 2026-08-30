"""§8.4's six states as appended edges, and the one thing this module must never do.

§3.1's must-not row is `core/tracking/post_submission.py` | the 6 states | **fabricate a state
from an absent observation**. Everything here is arranged so that fabrication has nowhere to
happen:

- **`observe` builds an edge and refuses one it cannot justify.** The from-state is what was last
  *observed* — passed in, or `UNKNOWN` when nothing was — and the to-state comes with the
  `evidence_kind` that saw it. There is no `set_state`, no `assume_active`, and no function that
  takes a duration.
- **`state_of` reads the last row and nothing else.** An empty history is `UNKNOWN`, not
  `SUBMITTED`, and a stale history is still whatever was last seen. §8.4: "An alpha whose status
  has not been read is `UNKNOWN`, not 'presumably `ACTIVE`'. Time passing is not an observation."
- **`staleness_note` is text, not a verdict.** It is the one place elapsed time is mentioned, and
  what it produces is a sentence telling a human to go and look — never a state. That is the
  whole of E-38: a read that has not happened is not an observation with a low confidence.
- **A timeline is never de-duplicated.** E-37's alpha decommissioned, reinstated, decommissioned
  and reinstated again is four rows in `Timeline.transitions`, in order, and the second
  decommissioning is not folded onto the first. `Timeline.state` is a property over those rows,
  so there is no stored state that could disagree with them.
- **§12's concentration argument is B8's own words over B5/B7's number.** B8.md §12 says the
  lifecycle "is a direct argument against dataset concentration" and points at the Pyramid
  Strategist; `concentration_argument` therefore calls `core.strategy.pyramid_strategist`'s
  `concentration_risk` rather than computing a second share, and says nothing at all when the
  fleet was never counted.

Pure: no clock, no store, no provider, no randomness, no file I/O. Every timestamp arrives as an
argument; `tracking_ledger` is the module that reads rows and writes them.
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping, Sequence

from ..b8_store import LIFECYCLE_TRANSITIONS
from .contracts import (
    DECOMMISSION_CAUSES,
    LIFECYCLE_CITATION,
    EvidenceKind,
    LifecycleState,
    Timeline,
    Transition,
)

__all__ = [
    "build_timeline",
    "concentration_argument",
    "decommission_note",
    "is_legal",
    "legal_transitions",
    "observe",
    "remaining_path",
    "staleness_note",
    "state_of",
]

def legal_transitions(state: LifecycleState | str) -> tuple[LifecycleState, ...]:
    """Which states ``state`` can reach, from the store's own `LIFECYCLE_TRANSITIONS`.

    Read rather than re-tabulated: `tr_post_submission`'s `CHECK`s are generated from that same
    mapping, so an edge this function calls legal is never one the database refuses. `UNKNOWN`
    reaches all six, because the first observation of an alpha can find it anywhere.
    """
    name = LifecycleState(state).value
    return tuple(LifecycleState(target) for target in LIFECYCLE_TRANSITIONS.get(name, ()))


def is_legal(from_state: LifecycleState | str, to_state: LifecycleState | str) -> bool:
    """`True` when §8.4 has that edge. `False` for an edge to `UNKNOWN` and for a self-edge."""
    target = LifecycleState(to_state)
    if target is LifecycleState.UNKNOWN:
        return False
    return target in legal_transitions(from_state)


def remaining_path(state: LifecycleState | str) -> tuple[LifecycleState, ...]:
    """§8.4's forward path from ``state``, stopping at the `ACTIVE` ↔ `DECOMMISSIONED` cycle.

    A board uses this to say what has not happened yet. It stops rather than looping because
    `REINSTATED → ACTIVE → DECOMMISSIONED` can repeat indefinitely and a list that claimed to
    enumerate an alpha's future would be a prediction, not a path.
    """
    seen: list[LifecycleState] = []
    current = LifecycleState(state)
    while True:
        onward = legal_transitions(current)
        if len(onward) != 1 or onward[0] in seen or onward[0] is current:
            break
        current = onward[0]
        seen.append(current)
    return tuple(seen)


def state_of(rows: Iterable[Transition | Mapping[str, Any]]) -> LifecycleState:
    """The last state observed, or `UNKNOWN` when nothing was (F-25, E-38).

    Rows may be `Transition` values or the store's own dicts, in observation order — which is
    what `B8Store.transitions` returns. An empty sequence is `UNKNOWN` and that is an *answer*:
    §8.4 says an alpha whose status has not been read is `UNKNOWN`, not "presumably `ACTIVE`".
    """
    last: LifecycleState = LifecycleState.UNKNOWN
    for row in rows:
        if isinstance(row, Transition):
            last = row.to_state
        else:
            value = str(row.get("to_state", "") or "").strip()
            if value:
                last = LifecycleState(value)
    return last


def observe(
    alpha_id: str,
    state: LifecycleState | str,
    *,
    observed_at: str,
    evidence_kind: str | EvidenceKind,
    evidence_ref: str | None = None,
    cause: str | None = None,
    current: LifecycleState | str | None = None,
) -> Transition:
    """One observation of a platform state, as the edge that reaching it implies.

    ``current`` is the state last observed for this alpha; `None` means nothing ever was, and the
    edge starts from `UNKNOWN`. It is an argument rather than a lookup because this module does
    not read a store — `tracking_ledger.observe_and_record` is the function that asks the store
    what the last state was and then calls this.

    ``evidence_kind`` is required and non-blank. §8.4 enters a state on observed evidence, so a
    transition with nothing naming the observation is refused here and by `tr_post_submission`'s
    `CHECK` — `TransitionUnobserved` either way, and the message names the alpha.

    The edge itself is validated by `Transition`, so an illegal one never becomes a value. That
    includes the case worth stating: an alpha last seen `SUBMITTED` and now read as `ACTIVE` is
    refused rather than recorded, because two observations were missed and inventing them would
    be inventing the timeline this table exists to preserve.
    """
    return Transition(
        alpha_id=str(alpha_id),
        from_state=LifecycleState(current) if current is not None else LifecycleState.UNKNOWN,
        to_state=LifecycleState(state),
        observed_at=str(observed_at),
        evidence_kind=(
            evidence_kind.value if isinstance(evidence_kind, EvidenceKind) else str(evidence_kind)
        ),
        evidence_ref=evidence_ref,
        cause=cause,
        reasons=(
            f"observed as {LifecycleState(state).value} at {observed_at} via {evidence_kind}; "
            "§8.4 enters a state on observed evidence and this row is that observation, appended "
            "rather than updating a state field",
        ),
    )


def build_timeline(
    alpha_id: str, rows: Sequence[Transition | Mapping[str, Any]] = ()
) -> Timeline:
    """A `Timeline` from the store's rows, oldest first, with every repeat kept.

    E-37: an alpha decommissioned, reinstated, decommissioned and reinstated again is four
    entries here, in order. Nothing is collapsed and nothing is de-duplicated, because "this
    happened twice" is the fact §12's argument against dataset concentration rests on.

    Rows that cannot be read as a transition are skipped and named in `reasons` rather than
    dropped silently — a row the store has and this function could not parse is a gap in the
    timeline, and a timeline with a silent gap is worse than one that says where it is.
    """
    steps: list[Transition] = []
    reasons: list[str] = []
    for index, row in enumerate(rows):
        if isinstance(row, Transition):
            steps.append(row)
            continue
        try:
            steps.append(_transition_from_row(row))
        except Exception as failure:  # noqa: BLE001 - the reason is reported, not swallowed
            reasons.append(
                f"row {index} could not be read as a §8.4 transition ({failure}); it is named "
                "here rather than dropped, because a timeline with a silent gap reads as complete"
            )
    if not steps:
        reasons.append(
            f"nothing has been observed about {alpha_id}, so its state is UNKNOWN rather than a "
            "plausible ACTIVE; §8.4: time passing is not an observation"
        )
    else:
        reasons.append(
            f"{len(steps)} observed transition(s), oldest first, none collapsed; a repeated "
            "decommission/reinstate is kept as separate rows because it happened separately "
            "(E-37)"
        )
    return Timeline(
        alpha_id=str(alpha_id),
        transitions=tuple(steps),
        reasons=tuple(reasons),
        citation=LIFECYCLE_CITATION,
    )


def staleness_note(
    alpha_id: str, *, last_observed_at: str | None = None, as_of: str | None = None
) -> str:
    """The sentence a UI shows when a state was read a long time ago. Never a state.

    This is the only function in the package that mentions elapsed time, and it deliberately does
    not compute a duration or compare one against a threshold. It states both timestamps and says
    what follows from them, which is *nothing about the alpha* — only that a read is due. E-38:
    time is not an observation, so an hours-since figure here would be the first step toward a
    state derived from it.
    """
    if last_observed_at is None:
        return (
            f"nothing has ever been observed about {alpha_id}; its state is UNKNOWN, which is an "
            "answer and not a low-confidence ACTIVE (§8.4, F-25)"
        )
    tail = f" and it is now {as_of}" if as_of else ""
    return (
        f"{alpha_id} was last observed at {last_observed_at}{tail}. However long that is, the "
        "state has not changed as far as this system knows, because time passing is not an "
        "observation (§8.4, E-38); read the platform to find out"
    )


def decommission_note(cause: str | None = None) -> str:
    """§12's causes, and what an unstated one means. One sentence for a board.

    The three causes are quoted from §12: "dataset removed · prolonged OS underperformance ·
    WorldQuant discretion". `None` produces a sentence saying the cause was not stated rather
    than picking the discretionary one, because "we do not know why" and "WorldQuant exercised
    discretion" are different facts and only one of them is a platform judgement.
    """
    if cause is None:
        return (
            "decommissioned with no cause stated by the platform. §12 records three causes ("
            + ", ".join(DECOMMISSION_CAUSES)
            + ") and this observation matched none of them; an unstated cause is not the "
            "discretionary one. Reinstatement remains possible if the reason was a dataset"
        )
    name = str(cause).strip().upper()
    if name == "DATASET_REMOVED":
        return (
            "decommissioned because the dataset was removed. §12: reinstatement is possible if "
            "the dataset returns, and every other alpha built on that dataset is exposed to the "
            "same single event"
        )
    if name == "PROLONGED_OS_UNDERPERFORMANCE":
        return (
            "decommissioned for prolonged OS underperformance (§12). This is the cause the "
            "empirical IS->OS prior speaks to: see decay.compare, which reports no comparison "
            "rather than a fabricated one when B5's prior is absent"
        )
    return (
        "decommissioned at WorldQuant's discretion (§12). No local evidence explains it and none "
        "should be presented as if it did"
    )


def concentration_argument(
    fleet_datasets: Mapping[str, int] | None = None, *, alphas_to_complete: int | None = None
) -> str | None:
    """§12's "direct argument against dataset concentration", or `None` when nothing was counted.

    The share itself is `core.strategy.pyramid_strategist.concentration_risk` — B8 does not
    compute a second one. That function returns `None` for an empty or absent mapping because "a
    fleet nobody counted has unknown concentration", and this returns `None` in the same case: a
    warning built on an uncounted fleet would be a number-free alarm that trains a reader to
    ignore the ones that mean something.

    ``alphas_to_complete`` defaults to B1's `PYRAMID["alphas_to_complete"]`, so §12's "three
    alphas in one pyramid" sentence cannot keep saying three after the platform moves it.
    """
    from ..strategy.pyramid_strategist import concentration_risk
    from ..worldquant.capability_profile import PYRAMID

    share = concentration_risk(fleet_datasets)
    if share is None:
        return None
    needed = int(
        alphas_to_complete if alphas_to_complete is not None else PYRAMID["alphas_to_complete"]
    )
    return (
        f"the largest single dataset carries {share:.0%} of the counted fleet. §12: {needed} "
        f"alphas in one pyramid on one dataset is one decommissioning event from losing the "
        f"pyramid, and 'dataset removed' is the first of §12's three decommissioning causes — "
        "which is why the Pyramid Strategist scores concentration risk rather than this module"
    )


def _transition_from_row(row: Mapping[str, Any]) -> Transition:
    """One stored `tr_post_submission` row as a `Transition`, validated on the way through.

    Validated rather than trusted: a row written before a transition table change would still be
    in the database, and reading it back into a value that refuses illegal edges is how that shows
    up as a named gap in `build_timeline` instead of a board rendering an edge §8.4 does not have.

    `cause` is not a column, so it comes back `None`. The value carries it for a caller that has
    it; the store has nowhere to put it and this function does not invent one.
    """
    return Transition(
        alpha_id=str(row.get("alpha_id", "")),
        from_state=LifecycleState(str(row.get("from_state", ""))),
        to_state=LifecycleState(str(row.get("to_state", ""))),
        observed_at=str(row.get("observed_at", "")),
        evidence_kind=str(row.get("evidence_kind", "")),
        evidence_ref=(
            None if row.get("evidence_ref") is None else str(row.get("evidence_ref"))
        ),
        reasons=(
            f"read from tr_post_submission row {row.get('transition_id', '?')}, recorded at "
            f"{row.get('recorded_at', '?')}",
        ),
    )




