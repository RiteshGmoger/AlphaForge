"""§4/§5.4 — the IS-status ladder as **gap analysis**, not as a pass/fail stamp.

Three properties make this module different from every other check in the system, and
each one is a place where the obvious implementation is wrong:

**It is graded.** A candidate does not pass or fail the ladder; it clears ``0.75``,
``0.85`` or ``1.00``. `clears_at` is the highest grade every applicable step satisfied,
and ``None`` — cleared nothing — is a different fact from ``"0.75"`` (E-18/E-19).

**It is conditionally gated.** Four of B1's nine steps carry conditions. A step whose
condition is inactive gets `CONDITION_INACTIVE`, which is *not* `PASS` (§5.4). The
distinction is not pedantic: a delay-0 alpha with 8% turnover never activates step 4, and
if a later revision pushes turnover to 12% the step activates for the first time. A
report that had recorded `PASS` would make that look like a regression from a previously
verified state that was never verified.

**It is ordered, and failure masks.** The platform stops at the first failure, so steps
after it have no observation to report. They are `NOT_EVALUATED` — the third state exists
for exactly this shape of masking, and calling them `PASS` would claim nine verified
properties from one measurement.

The graded requirements are **derived**, not transcribed: ``SHARPE_MIN[delay]`` from B0
times each of ``IS_LADDER_GRADES``. There is no base Sharpe written in this file, because
a number written here is a number that no longer has a citation.

Pure: no clock, no network, no provider, no randomness, no model.
"""

from __future__ import annotations

import math
from typing import Any, Mapping

from ..worldquant.capability_profile import IS_STATUS_LADDER
from ..worldquant.thresholds import IS_LADDER_GRADES
from .contracts import (
    Evidence,
    LadderReport,
    LadderStep,
    LadderVerdict,
    Metrics,
    SubUniverseResult,
    band_for,
    grade_label,
    ladder_condition,
    ladder_name,
    ladder_remedy,
)
from .not_evaluated import NotEvaluated, not_evaluated
from .subuniverse import compute_subuniverse

__all__ = [
    "CONDITION_READERS",
    "STEP_OBSERVATIONS",
    "condition_active",
    "evaluate_ladder",
    "graded_requirements",
]

#: Which metric each step observes, by B1's step index. Steps 1 and 2 are not Sharpe
#: comparisons at all, which is why the table maps to a *field name* rather than to a
#: comparison — the arithmetic differs per step and lives in `_evaluate_step`.
STEP_OBSERVATIONS: Mapping[int, str] = {
    1: "max_weight",
    2: "correlation",
    3: "sharpe",
    4: "sharpe",
    5: "sharpe",
    6: "fitness",
    7: "delay1_sharpe",
    8: "subuniverse_sharpe",
    9: "illiquid_after_cost_sharpe",
}

#: B1 spells its graded steps ``ISLadder_0.75``, ``ISLadder_0.85``, ``ISLadder_1.00``, so
#: the grade each step is measured at is *in the table* and is read from there. Writing
#: ``{3: 0.75, 4: 0.85, 5: 1.00}`` by hand would put a platform number in this file, and
#: `test_no_sharpe_literal_in_the_ladder_module` exists to make that impossible.
_GRADED_PREFIX = "ISLadder_"

STEP_GRADES: Mapping[int, float] = {
    int(index): float(str(name)[len(_GRADED_PREFIX):])
    for index, name, _condition, _remedy in IS_STATUS_LADDER
    if str(name).startswith(_GRADED_PREFIX)
}

#: The three grades, ascending, from B0. Indexed positionally below so §6.3's
#: ``required_075``/``required_085``/``required_100`` fields are filled without three
#: literals that could each drift from the tuple they are meant to mirror.
_GRADES: tuple[float, ...] = tuple(sorted(float(grade) for grade in IS_LADDER_GRADES))


def graded_requirements(delay: int | None, base: float | None) -> dict[float, float | None]:
    """``{grade: base × grade}`` for B0's three grades.

    ``base`` is ``SHARPE_MIN[delay]``. When it is ``None`` — an unknown delay — every
    requirement is ``None`` and every graded step is `NOT_EVALUATED`. A requirement of
    ``0.0`` would be a threshold every alpha clears, which is the failure mode this
    function's ``None`` return exists to avoid.
    """
    if base is None:
        return {float(grade): None for grade in IS_LADDER_GRADES}
    return {float(grade): float(base) * float(grade) for grade in IS_LADDER_GRADES}


def condition_active(
    condition: Mapping[str, Any] | None,
    metrics: Metrics,
    delay: int | None,
) -> bool | None:
    """Is B1's condition satisfied right now? ``None`` when the step is unconditional.

    Every threshold comparison is strictly ``>``, because B1 spells the keys ``turnover_gt``
    and ``correlation_gt``. E-10 through E-12 pin the consequence: turnover exactly
    ``0.10``, turnover exactly ``0.30`` and correlation exactly ``0.30`` do **not**
    activate their steps. A ``>=`` here would silently apply a stricter grade to a
    boundary alpha and report a failure the platform would not have raised.

    A condition whose input is unmeasurable returns ``False`` rather than raising: the
    step is then `CONDITION_INACTIVE` on a stated absence, and a *comparison* against
    ``None`` is what E-15 refuses.
    """
    if not condition:
        return None
    for key, expected in condition.items():
        if key == "turnover_gt":
            if metrics.turnover is None or _nan(metrics.turnover):
                return False
            if not metrics.turnover > float(expected):
                return False
        elif key == "correlation_gt":
            if metrics.correlation is None or _nan(metrics.correlation):
                return False
            if not metrics.correlation > float(expected):
                return False
        elif key == "delay":
            if delay is None or int(delay) != int(expected):
                return False
        elif key == "universe_illiquid":
            if bool(metrics.universe_illiquid) is not bool(expected):
                return False
        else:  # pragma: no cover - a new B1 condition key must be handled explicitly
            raise KeyError(f"unhandled ladder condition key: {key!r}")
    return True


#: The condition keys this module knows how to read. Exported so a test can assert that
#: B1's table introduces no key the ladder would silently ignore — an unhandled key
#: raising `KeyError` above is the loud version of the same guarantee.
CONDITION_READERS: tuple[str, ...] = ("turnover_gt", "correlation_gt", "delay", "universe_illiquid")


def _nan(value: float | None) -> bool:
    """``True`` for ``NaN``. Called *before* every comparison, never after (E-15)."""
    return value is not None and isinstance(value, float) and math.isnan(value)


def _observation(metrics: Metrics, index: int) -> float | None:
    value = getattr(metrics, STEP_OBSERVATIONS[index], None)
    return None if _nan(value) else value


def _clears(observed: float | None, required: float | None) -> bool | None:
    """``observed >= required``, or ``None`` when either side is unmeasurable.

    ``>=`` here and ``>`` in `condition_active` is not an inconsistency: a requirement is
    met *at* its threshold, while a condition activates *beyond* one. B1 writes the
    conditions with ``_gt`` suffixes and writes the ladder rows as minimums.
    """
    if observed is None or required is None or _nan(observed) or _nan(required):
        return None
    return observed >= required


def _evaluate_step(
    index: int,
    metrics: Metrics,
    delay: int | None,
    requirements: Mapping[float, float | None],
    subuniverse: SubUniverseResult | None,
) -> LadderStep:
    """One step, decided on its own terms. Masking is applied by the caller."""
    name = ladder_name(index)
    condition = ladder_condition(index)
    active = condition_active(condition, metrics, delay)
    observed = _observation(metrics, index)
    required = {grade: requirements.get(grade) for grade in _GRADES}

    def build(
        verdict: LadderVerdict | NotEvaluated,
        *,
        margin: float | None = None,
        decided_at: str | None = None,
    ) -> LadderStep:
        return LadderStep(
            index=index,
            name=name,
            condition_active=active,
            observed=observed,
            required_075=required[_GRADES[0]],
            required_085=required[_GRADES[1]],
            required_100=required[_GRADES[2]],
            verdict=verdict,
            # A remedy accompanies a failure only. Attaching B1's sentence to a pass
            # would put "Improve Sharpe" on a report that cleared 1.0×, and a researcher
            # reading that would be right to distrust everything else on the page.
            remedy=ladder_remedy(index) if verdict is LadderVerdict.FAIL else None,
            margin=margin,
            decided_at=decided_at,
            condition=condition,
        )

    if active is False:
        # Bypassed, not satisfied (§5.4). The observation is still reported, because
        # "turnover 8%, so step 4 never applied" is more useful than a blank row.
        return build(LadderVerdict.CONDITION_INACTIVE)

    if index == 1:
        # Step 1 is the weight band, and it is the one step whose failure is not a Sharpe
        # comparison. §4.2's three bands come from B2's `weight_verdict`; `WARN_OS` is a
        # pass *for IS status* and a mandatory-OS-test warning, so it is not a FAIL here.
        # The band travels on the report where `part6.py` must render it distinctly.
        band = band_for(metrics.max_weight)
        if metrics.max_weight is None:
            return build(not_evaluated("max weight not measured", "metrics.max_weight"))
        if band.name == "FAIL_IS" or metrics.weight_concentrated is True:
            return build(LadderVerdict.FAIL)
        return build(LadderVerdict.PASS)

    if index == 2:
        # Max correlation against the account's own alphas, against B0's `SELF_CORR_MAX`.
        from ..worldquant.thresholds import SELF_CORR_MAX

        if metrics.correlation is None:
            return build(not_evaluated("correlation not measured", "metrics.correlation"))
        return build(
            LadderVerdict.FAIL if metrics.correlation > SELF_CORR_MAX else LadderVerdict.PASS,
            margin=SELF_CORR_MAX - metrics.correlation,
        )

    if index in STEP_GRADES:
        grade = STEP_GRADES[index]
        threshold = required[grade]
        if observed is None:
            return build(not_evaluated("Sharpe not measured", "metrics.sharpe"))
        if threshold is None:
            return build(not_evaluated("no Sharpe minimum for this delay", "SHARPE_MIN[delay]"))
        clears = _clears(observed, threshold)
        return build(
            LadderVerdict.PASS if clears else LadderVerdict.FAIL,
            margin=observed - threshold,
            decided_at=grade_label(grade),
        )

    if index == 6:
        minimum = metrics.fitness_minimum(delay) if delay is not None else None
        if observed is None:
            return build(not_evaluated("fitness not measured", "metrics.fitness"))
        if minimum is None:
            return build(not_evaluated("no fitness minimum for this delay", "FITNESS_MIN[delay]"))
        return build(
            LadderVerdict.PASS if observed >= minimum else LadderVerdict.FAIL,
            margin=observed - minimum,
        )

    if index == 7:
        # `checkDelay1Sharpe`: the platform's complaint is that the alpha does *better*
        # at delay 1, which is a suitability finding rather than a quality one. Failing
        # requires both figures; one of them missing is not evidence either way.
        if metrics.sharpe is None or observed is None:
            return build(
                not_evaluated("delay-1 comparison needs both Sharpes", "metrics.delay1_sharpe")
            )
        return build(
            LadderVerdict.FAIL if observed > metrics.sharpe else LadderVerdict.PASS,
            margin=metrics.sharpe - observed,
        )

    if index == 8:
        # Sub-universe. The verdict comes from `subuniverse.py`, which returns *both*
        # documented formulas and their agreement. A `CONFLICT` is `NOT_EVALUATED` here:
        # B1 records that the platform's own documentation disagrees with itself
        # (`SUBUNIVERSE_CONFLICT`), and picking the formula that produces a pass would be
        # B8 resolving a platform ambiguity in the candidate's favour.
        if subuniverse is None:
            return build(not_evaluated("sub-universe not computed", "subuniverse"))
        if subuniverse.verdict is None:
            return build(not_evaluated("sub-universe verdict absent", "subuniverse.verdict"))
        return build(subuniverse.verdict)

    if index == 9:
        if observed is None:
            return build(
                not_evaluated(
                    "illiquid after-cost Sharpe not measured",
                    "metrics.illiquid_after_cost_sharpe",
                )
            )
        return build(
            LadderVerdict.FAIL if observed <= 0.0 else LadderVerdict.PASS,
            margin=observed,
        )

    raise AssertionError(f"unreachable ladder step {index}")  # pragma: no cover


def evaluate_ladder(
    metrics: Metrics,
    region: str | None,
    delay: int | None,
    *,
    candidate_id: str = "",
    universe: str | None = None,
    subuniverse: SubUniverseResult | None = None,
) -> LadderReport:
    """B1's nine steps, in platform order, with masking and a grade (§9.2).

    ``region`` is recorded but does not vary the thresholds: B0's `SHARPE_MIN` has a delay
    dimension and no region dimension, and inventing one would be exactly the fabrication
    §0.2 forbids. Recorded as an UNVERIFIED reading in `B8_RESULTS.md` rather than
    silently assumed to be complete.
    """
    requirements = graded_requirements(delay, metrics.sharpe_minimum(delay) if delay is not None else None)
    if subuniverse is None and universe is not None:
        subuniverse = compute_subuniverse(region, universe, delay, metrics=metrics)

    steps: list[LadderStep] = []
    first_failure: int | None = None
    for index in range(1, 10):
        if first_failure is not None:
            # Masked. The platform stopped, so there is no observation to report and no
            # verdict to give — the whole reason the third state exists (§5.4).
            steps.append(
                LadderStep(
                    index=index,
                    name=ladder_name(index),
                    condition_active=None,
                    observed=None,
                    required_075=requirements.get(_GRADES[0]),
                    required_085=requirements.get(_GRADES[1]),
                    required_100=requirements.get(_GRADES[2]),
                    verdict=not_evaluated(
                        "masked by an earlier failure", f"step {first_failure} passes"
                    ),
                    remedy=None,
                    condition=ladder_condition(index),
                )
            )
            continue
        step = _evaluate_step(index, metrics, delay, requirements, subuniverse)
        steps.append(step)
        if step.evaluated and step.verdict is LadderVerdict.FAIL:
            first_failure = index

    return LadderReport(
        candidate_id=str(candidate_id),
        region=region,
        delay=delay,
        steps=tuple(steps),
        clears_at=_clears_at(steps),
        first_failure=first_failure,
        weight_band=band_for(metrics.max_weight),
        sharpe_base=metrics.sharpe_minimum(delay) if delay is not None else None,
    )


def _clears_at(steps: list[LadderStep]) -> str | None:
    """The highest grade whose graded step passed, walking ``1.00 → 0.75``.

    Only the three ISLadder steps are graded, so this reads them and nothing else. A step
    that is `NOT_EVALUATED` does not clear its grade — a grade nobody measured is a grade
    nobody cleared — and a `CONDITION_INACTIVE` graded step does not clear it either,
    which keeps a low-turnover alpha from claiming ``1.00`` on a step it never activated.
    """
    by_index = {step.index: step for step in steps}
    for index in sorted(STEP_GRADES, key=lambda key: STEP_GRADES[key], reverse=True):
        step = by_index.get(index)
        if step is None:
            continue
        if step.evaluated and step.verdict is LadderVerdict.PASS:
            return grade_label(STEP_GRADES[index])
    return None
