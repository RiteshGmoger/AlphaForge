"""§3.2's row: "one candidate per ladder step, including the 8–10% weight band and the exact
conditional-gate boundaries".

Nine candidates, each of which fails **exactly one** of B1's nine steps, plus the boundary cases the
ladder's two kinds of comparison make delicate.

The one-failure-each shape is deliberate and it is not tidiness. `evaluate_ladder` *masks*: the
platform stops at the first failure, so every step after it is `NOT_EVALUATED` rather than passing.
A fixture that failed two steps would therefore only ever exercise the earlier one, and a bug in
step 8's arithmetic would be invisible behind a step 3 that was never meant to fail. So
:func:`failing_metrics` starts from a candidate that clears all nine and moves exactly one number.

**The boundaries are the point of the second half.** The ladder uses two different comparisons and
the difference is one character:

- a *requirement* is met **at** its threshold (`observed >= required`), and
- a *condition* activates **beyond** one (`turnover > 0.10`), because B1 spells the keys
  `turnover_gt` and `correlation_gt`.

So turnover exactly `0.10`, turnover exactly `0.30` and correlation exactly `0.30` do **not** activate
their steps — E-10, E-11 and E-12 — and :data:`CONDITION_BOUNDARIES` pins each of them at the value
itself rather than near it. A `>=` slipped into `condition_active` would apply a stricter grade to a
boundary alpha and report a failure the platform never raised.

The weight band is the third comparison and has three outcomes, not two: `PASS` below 8%, `WARN_OS`
in the 8–10% band (a pass *for IS status* and a mandatory-OS-test warning), and `FAIL_IS` at 10% and
above. :data:`WEIGHT_BAND_CASES` walks all four edges, and every value is derived from B0's two
limits rather than typed, so a fixture cannot disagree with the thresholds it is testing.

**Nothing here is a `Metrics` literal for a platform number.** The Sharpe and fitness figures are
computed from `SHARPE_MIN`, `FITNESS_MIN`, `SELF_CORR_MAX` and `IS_LADDER_GRADES`, which is what
keeps this file correct when a threshold changes and what makes "the fixture agrees with B0" a
property rather than a coincidence.
"""

from __future__ import annotations

from typing import Any

from core.gates.contracts import Evidence, LadderReport, Metrics, SubUniverseResult
from core.gates.is_ladder import evaluate_ladder
from core.gates.subuniverse import compute_subuniverse
from core.worldquant.thresholds import (
    FITNESS_MIN, IS_LADDER_GRADES, SELF_CORR_MAX, SHARPE_MIN, WEIGHT_LIMIT_IS_SUBMISSION,
    WEIGHT_LIMIT_OS_MANDATORY,
)

__all__ = [
    "BASE_DELAY",
    "BASE_REGION",
    "BASE_UNIVERSE",
    "CONDITION_BOUNDARIES",
    "FAILING_STEPS",
    "REQUIRED_SHARPE",
    "WEIGHT_BAND_CASES",
    "evidence_for",
    "failing_metrics",
    "passing_metrics",
    "report_for",
    "subuniverse_for",
]

#: Delay 0, and that choice decides three of the nine steps. Step 7's condition is `{"delay": 0}`, so
#: at delay 1 it is `CONDITION_INACTIVE` and there is no candidate that can fail it. Delay 0 also
#: means the strict thresholds — `SHARPE_MIN[0]` and `FITNESS_MIN[0]` — which is the harder side to
#: get right.
BASE_DELAY = 0

#: A region/universe pair with a documented sub-universe ratio, so step 8 has something to compute
#: from. Without one, `compute_subuniverse` returns no verdict and step 8 is `NOT_EVALUATED` — a
#: correct answer that makes the step untestable.
BASE_REGION = "USA"
BASE_UNIVERSE = "ILLIQUID_MINVOL1M"

_SHARPE_BASE = float(SHARPE_MIN[BASE_DELAY])
_FITNESS_BASE = float(FITNESS_MIN[BASE_DELAY])
_GRADES = tuple(sorted(float(grade) for grade in IS_LADDER_GRADES))

#: `{grade: required Sharpe}` at this delay — `2.0 × 0.75`, `2.0 × 0.85`, `2.0 × 1.00`. The same
#: arithmetic `graded_requirements` does, repeated here rather than imported because a fixture that
#: called the function under test would agree with it even when it was wrong.
REQUIRED_SHARPE: dict[float, float] = {
    grade: _SHARPE_BASE * grade for grade in _GRADES
}

#: Half a percentage point, used to step just over or just under a threshold. Small enough that no
#: case lands on a neighbouring boundary, large enough to survive float representation.
_NUDGE = 0.005


def passing_metrics(**overrides: Any) -> Metrics:
    """A candidate that clears all nine steps at delay 0, with every condition **active**.

    Every conditional step is switched on deliberately: turnover is above `0.30` so steps 4 and 5
    both apply, correlation is above `0.30` so step 5's second clause applies, and the universe is
    illiquid so step 9 applies. A base candidate that left them inactive would make
    :func:`failing_metrics` produce `CONDITION_INACTIVE` where it means to produce `FAIL`, and the
    difference is §5.4's whole point — bypassing a condition is not satisfying it.
    """
    base = Metrics(
        sharpe=REQUIRED_SHARPE[_GRADES[-1]] + 0.5,
        fitness=_FITNESS_BASE + 0.2,
        turnover=0.35,
        correlation=0.35,
        max_weight=WEIGHT_LIMIT_OS_MANDATORY - _NUDGE,
        weight_concentrated=False,
        subuniverse_sharpe=REQUIRED_SHARPE[_GRADES[-1]],
        delay1_sharpe=REQUIRED_SHARPE[_GRADES[-1]] - 0.5,
        illiquid_after_cost_sharpe=0.5,
        rank_sharpe_2y=REQUIRED_SHARPE[_GRADES[-1]],
        superuniverse_sharpe=REQUIRED_SHARPE[_GRADES[-1]],
        universe_illiquid=True,
    )
    return _with(base, **overrides)


def _with(base: Metrics, **overrides: Any) -> Metrics:
    """`dataclasses.replace` without importing it for one call, and refusing an unknown field.

    A typo'd override silently doing nothing is how a fixture ends up asserting the base case nine
    times over.
    """
    fields = {name: getattr(base, name) for name in base.__dataclass_fields__}
    for name, value in overrides.items():
        if name not in fields:
            raise KeyError(f"Metrics has no field {name!r}")
        fields[name] = value
    return Metrics(**fields)


#: `{step: the one field to move, and what to move it to}`. Each entry fails that step and only that
#: step, given :func:`passing_metrics` as the starting point.
#:
#: Step 1 moves the weight to the `FAIL_IS` band rather than setting `weight_concentrated`, because
#: the band is the half of step 1 that has a number in it; the concentration half is covered by
#: `WEIGHT_BAND_CASES`'s companion assertion. Steps 3, 4 and 5 all move `sharpe`, to a value that
#: sits *between* two graded requirements — which is what makes them three different failures rather
#: than one failure discovered three times.
FAILING_STEPS: dict[int, dict[str, Any]] = {
    1: {"max_weight": WEIGHT_LIMIT_IS_SUBMISSION},
    2: {"correlation": SELF_CORR_MAX + _NUDGE},
    3: {"sharpe": REQUIRED_SHARPE[_GRADES[0]] - _NUDGE},
    4: {"sharpe": REQUIRED_SHARPE[_GRADES[0]] + _NUDGE},
    5: {"sharpe": REQUIRED_SHARPE[_GRADES[1]] + _NUDGE},
    6: {"fitness": _FITNESS_BASE - _NUDGE},
    7: {"delay1_sharpe": REQUIRED_SHARPE[_GRADES[-1]] + 1.0},
    8: {"subuniverse_sharpe": 0.0},
    9: {"illiquid_after_cost_sharpe": 0.0},
}


def failing_metrics(step: int) -> Metrics:
    """The candidate that fails B1 step ``step`` and nothing before it."""
    try:
        return passing_metrics(**FAILING_STEPS[int(step)])
    except KeyError as exc:
        raise KeyError(f"no fixture for ladder step {step!r}") from exc


#: §4.2's three bands, walked at all four edges: `(label, max_weight, expected band name)`.
#:
#: Every value comes from B0's two limits. `WARN_OS` occupies the 8–10% band and is a **pass** for IS
#: status — step 1 does not fail on it — while being a mandatory-OS-test warning that has to reach the
#: screen as itself. The two boundary rows are the ones a single comparison gets wrong: exactly 8% is
#: already `WARN_OS` (the limits are minimums, so `>=`), and exactly 10% is already `FAIL_IS`.
WEIGHT_BAND_CASES: tuple[tuple[str, float, str], ...] = (
    ("below the OS band", WEIGHT_LIMIT_OS_MANDATORY - _NUDGE, "PASS"),
    ("exactly at 8%", WEIGHT_LIMIT_OS_MANDATORY, "WARN_OS"),
    ("inside the 8-10% band", WEIGHT_LIMIT_IS_SUBMISSION - _NUDGE, "WARN_OS"),
    ("exactly at 10%", WEIGHT_LIMIT_IS_SUBMISSION, "FAIL_IS"),
)

#: The exact conditional boundaries, as
#: `(label, step, metric overrides, delay, expected condition_active)`.
#:
#: B1 writes `{"turnover_gt": 0.10}` and `{"turnover_gt": 0.30, "correlation_gt": 0.30}`, so each
#: threshold is tested *at* the value and one nudge above it. E-10, E-11 and E-12 are the three rows
#: that must read `False`: an alpha whose turnover is exactly 10% has not crossed anything, and
#: applying the 0.85 grade to it would report a failure the platform would not have raised.
#:
#: Step 5's two clauses are `AND`ed, so the pair of single-clause rows below matter as much as the
#: both-clauses row: a condition mapping evaluated with `any()` instead of `all()` passes the
#: both-active case and fails exactly these two.
#:
#: Step 7's condition is an equality on delay, not a threshold, and step 9's is a boolean — included
#: because "inactive" has to be distinguishable from "failed" for those two as well (E-17).
#:
#: The second element is the *step index*, not the condition itself: resolve it with
#: `ladder_condition(step)` before calling `condition_active`, which takes the mapping. Holding the
#: index means a row cannot drift from `IS_STATUS_LADDER` — if B0 rewrites step 5's clauses, these
#: rows follow.
CONDITION_BOUNDARIES: tuple[tuple[str, int, dict[str, Any], int, bool | None], ...] = (
    ("turnover exactly 0.10 (E-10)", 4, {"turnover": 0.10}, 0, False),
    ("turnover just over 0.10", 4, {"turnover": 0.10 + _NUDGE}, 0, True),
    ("turnover exactly 0.30 (E-11)", 5, {"turnover": 0.30, "correlation": 0.35}, 0, False),
    ("correlation exactly 0.30 (E-12)", 5, {"turnover": 0.35, "correlation": 0.30}, 0, False),
    ("only turnover over 0.30", 5, {"turnover": 0.35, "correlation": 0.25}, 0, False),
    ("only correlation over 0.30", 5, {"turnover": 0.20, "correlation": 0.35}, 0, False),
    ("both clauses over", 5, {"turnover": 0.35, "correlation": 0.35}, 0, True),
    ("delay 0 activates step 7", 7, {}, 0, True),
    ("delay 1 does not", 7, {}, 1, False),
    ("illiquid universe activates step 9", 9, {"universe_illiquid": True}, 0, True),
    ("a liquid universe does not", 9, {"universe_illiquid": False}, 0, False),
    ("step 3 is unconditional", 3, {}, 0, None),
)


def evidence_for(
    step: int | None = None,
    *,
    candidate_id: str = "candidate-ladder-fixture",
    packet_hash: str = "sha256:" + "ad" * 32,
    **overrides: Any,
) -> Evidence:
    """The gate chain's `Evidence` around one of these candidates.

    ``step`` is the ladder step to fail, or ``None`` for the candidate that clears all nine. The
    record sets are listed as available because a gate whose record set is missing is
    `NOT_EVALUATED` and would mask the ladder verdict this fixture exists to produce (§32 case 122).

    ``preregistration_frozen`` is `True` and ``prereg_id`` is set, because G0 refuses an unregistered
    candidate before any ladder step runs. A fixture that omitted it would test the preregistration
    gate nine times and the ladder never.

    ``vector_reduction_present`` is `True` for the same reason and it is the easier one to get wrong:
    `False` does not mean "no VECTOR field here", it means *a VECTOR field is used without a reduction
    operator*, which is a hard G0 failure. `None` — "nobody checked" — is `NOT_EVALUATED`, which masks
    just as thoroughly. Only `True` lets the chain reach G3, where the ladder actually is.
    """
    fields: dict[str, Any] = {
        "candidate_id": str(candidate_id),
        "packet_hash": str(packet_hash),
        "preregistration_id": "prereg-fixture-001",
        "preregistration_frozen": True,
        "metrics": passing_metrics() if step is None else failing_metrics(int(step)),
        "region": BASE_REGION,
        "delay": BASE_DELAY,
        "universe": BASE_UNIVERSE,
        "available_record_sets": ("daily-pnl", "yearly-stats", "coverage", "sharpe-by-capitalization"),
        "syntax_valid": True,
        "vector_reduction_present": True,
    }
    fields.update(overrides)
    return Evidence(**fields)


def subuniverse_for(metrics: Metrics | None = None) -> SubUniverseResult:
    """Step 8's input, with the one fact `evaluate_ladder` cannot infer supplied explicitly.

    `compute_subuniverse` needs `sub/largest` as well as `sub/universe`, and `evaluate_ladder` calls
    it without one — so left to itself, step 8 is `NOT_EVALUATED` for *every* candidate. That is the
    correct answer and not a bug: `universe_is_largest` is a flag rather than an inference precisely
    because "TOP3000 is probably the biggest one" is the kind of plausible assumption that produces a
    threshold nobody can defend.

    This fixture states it on the record, which is what makes step 8 reachable at all. Any test that
    wants a step 8 verdict has to pass the result through `evaluate_ladder(..., subuniverse=...)`;
    :func:`report_for` does that.
    """
    return compute_subuniverse(
        BASE_REGION,
        BASE_UNIVERSE,
        BASE_DELAY,
        metrics=metrics if metrics is not None else passing_metrics(),
        universe_is_largest=True,
    )


def report_for(step: int | None = None) -> LadderReport:
    """The full nine-step report for one of these candidates, sub-universe included.

    ``step=None`` is the candidate that clears all nine and reports `clears_at == "1.00"`. Anything
    else fails exactly that step and masks the ones after it, which is the shape §5.4 describes: the
    platform stopped, so there is no observation to report and no verdict to give.
    """
    metrics = passing_metrics() if step is None else failing_metrics(int(step))
    return evaluate_ladder(
        metrics,
        BASE_REGION,
        BASE_DELAY,
        candidate_id="candidate-ladder-fixture",
        universe=BASE_UNIVERSE,
        subuniverse=subuniverse_for(metrics),
    )
