"""Provider-neutral reading of the Expert-gate read model, for the two screens that show it.

A module rather than an f-string in each screen, for the reason `attention.py` is one: the two
providers spell the same reading with different keys, and a screen that picks one spelling is a
screen that works on one provider. `FixtureReadModelProvider.alpha_portfolio` returns
``distinct_submission_days`` as ``{"current": 6, "target": 20, "status": ..., "note": ...}`` and
`LiveReadModelProvider` returns ``{"count": "UNKNOWN", "days": [], "state": "UNKNOWN"}`` — no key in
common but the meaning. Reading `current` alone would raise `KeyError` on every live store, which is
the S-6 failure mode `tests/test_alphaforge_ui_live_provider.py` exists to catch, and reading it with
`.get(..., 0)` would report *zero* submission days on a store that has measured none.

Nothing here formats a value the read model did not supply. That is the whole point: both callers
previously rendered a hard-coded account figure — `-0.56`, gap `+1.06`, 6 of 20 days — on a screen
whose DTO had just told them it had measured nothing at all (F17 in
`docs/DOC_CODE_RECONCILIATION.md`).
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

#: Where a gate's or a calendar's measured count lives, by reader. `current` before `count` because
#: only the live calendar spells it `count`, and only ever as the word `UNKNOWN`.
_COUNT_FIELDS = ("current", "count")
#: Where the state word lives. The live calendar says `state`, every fixture row says `status`.
_STATUS_FIELDS = ("status", "state")

#: The banner an empty gate list earns. Not "0 / 20": a read model with no gate rows has not
#: measured a zero, and §15's rule is that the absence is what shows.
NO_GATES = "NO EXPERT GATE READ MODEL"
NO_GATES_WHY = "No Expert-gate row has been projected; quarterly progress is unmeasured here"
NO_GATES_BLOCKED = "Reading quarterly eligibility off this screen"

#: What a missing number renders as, everywhere in this module.
UNKNOWN = "UNKNOWN"


def _first(row: Mapping[str, Any], names: Sequence[str], default: str = UNKNOWN) -> Any:
    """The first of ``names`` present in ``row``, or ``default``. Absence is never a zero."""
    for name in names:
        if name in row:
            value = row[name]
            return default if value is None or value == "" else value
    return default


def gate_text(gate: Mapping[str, Any]) -> str:
    """One Expert gate as a line: name, measured value, target, state, and any recorded gap."""
    line = (f"{_first(gate, ('name',))}: {_first(gate, _COUNT_FIELDS)} / {_first(gate, ('target',))}"
            f" | {_first(gate, _STATUS_FIELDS)}")
    gap = _first(gate, ("gap",), default="")
    return f"{line} | gap {gap}" if gap else line


def gate_is_failing(gate: Mapping[str, Any]) -> bool:
    """Does this gate's own state word say it is failing, as opposed to merely unmet?

    Read off the provider's word rather than by comparing `current` against `target`, because a
    comparison here would be this layer deciding whether a gate is met — and on the live path both
    sides of it are the string `UNKNOWN`.

    `INCOMPLETE` is deliberately not failing. The fixture calls two gates `INCOMPLETE` (5 signals of
    20, 0 pyramids of 10) and one `FAILING — third independent Expert gate`, and the screen this
    replaces reserved red bold for that third one. Emphasising all three would make the distinction
    the provider drew invisible on the screen that exists to show it.
    """
    return str(_first(gate, _STATUS_FIELDS, default="")).upper().startswith("FAIL")


def submission_day_text(days: Mapping[str, Any]) -> str:
    """The distinct-submission-day calendar as a line, whichever provider filled it."""
    target = _first(days, ("target",))
    state = _first(days, _STATUS_FIELDS, default="")
    line = f"Distinct submission days: {_first(days, _COUNT_FIELDS)} / {target}"
    return f"{line} | {state}" if state and state != UNKNOWN else line


def expert_gate_line(dto: Any) -> str:
    """The Control Tower's one-line summary of the whole Expert-gate read model.

    Returns :data:`NO_GATES` and the calendar when no gate row exists, so that the dashboard states
    the absence in the panel where the numbers would be rather than leaving the panel blank.
    """
    gates = list(getattr(dto, "expert_gates", ()) or ())
    calendar = submission_day_text(getattr(dto, "distinct_submission_days", {}) or {})
    if not gates:
        return f"{NO_GATES} — {NO_GATES_WHY}\n{calendar}"
    return "\n".join([*(gate_text(gate) for gate in gates), calendar])


#: The banner an unprojected pyramid strategy earns, for the same reason as :data:`NO_GATES`.
NO_PYRAMIDS = "NO PYRAMID READ MODEL"
NO_PYRAMIDS_WHY = "No pyramid bucket has been projected; credit and multipliers are unmeasured here"


def pyramid_row_text(row: Mapping[str, Any]) -> str:
    """One pyramid bucket as a line, carrying the row's own ``evidence_source`` rather than a claim.

    The multiplier is rendered as the provider states it, including the fixture's ``0`` for a bucket
    whose rule note is that more than two dataset categories earn nothing. `part6`'s
    `pyramid_credit_multiplier` is the function that *applies* that rule; this one only reports.
    """
    return (f"{_first(row, ('bucket',))} | {_first(row, ('submitted',))} / {_first(row, ('required',))}"
            f" submitted | Multiplier {_first(row, ('multiplier',))}"
            f" | Coverage: {_first(row, ('coverage',))}"
            f" | Evidence source: {_first(row, ('evidence_source',))}")


def pyramid_lines(dto: Any) -> str:
    """The Control Tower's pyramid panel, from the read model or as a named absence."""
    rows = list(getattr(dto, "rows", ()) or ())
    if not rows:
        return f"{NO_PYRAMIDS} — {NO_PYRAMIDS_WHY}"
    rule = _first({"rule": getattr(dto, "category_rule", "")}, ("rule",))
    return "\n".join([*(pyramid_row_text(row) for row in rows), f"Category rule: {rule}"])
