"""§5.6 — the sub-universe check, computed **both documented ways** and never reconciled.

B1 records something unusual about this rule: `SUBUNIVERSE_CONFLICT` is ``True``, meaning
WorldQuant's own documentation states the sub-universe requirement twice, in two forms
that do not reduce to each other. B8's job is not to decide which one the platform meant.
It is to compute both, report both, and say `AGREE` or `CONFLICT`.

Picking a form would be the worst available option, and specifically because of *which*
form would win: form B takes a ``min`` and therefore has a lower bar, so an implementation
that quietly chose the passing formula would systematically overstate readiness on exactly
the candidates near the boundary — where the answer matters. A `CONFLICT` reaching a human
is the correct outcome; it is a real disagreement in the platform's documentation, and a
researcher who knows that will ask BRAIN support rather than trust a number.

**What is derived and what is refused.** The size ratio comes from B1's transcribed table
(`SUBUNIVERSE_FIXED_RATIOS`) or from counts the caller supplies. There is no fallback
ratio: a universe with no known ratio yields `UNKNOWN` and names what was missing (E-22).
A default of ``0.5`` would produce a plausible threshold with no basis, which §0.2 rates
as worse than no threshold at all.

**One recorded reading.** Form B's ``threshold2`` is written ``0.75 * sharpe /
sqrt(orig/smaller)``. Read with "smaller" as the sub-universe, ``orig/smaller`` is the
reciprocal of the size ratio, so ``threshold2`` is algebraically identical to form A. That
reading is why form B differs from form A only by its ``max(M, …)`` floor, and it is
recorded as UNVERIFIED in `docs/backend/B8_RESULTS.md` rather than presented as settled.

**Agreement is measured on the thresholds, the conclusion on the observation.** §5.6 defines
``agreement`` as ``|a - b| <= tolerance``, so that is what the field reports — and with the
default zero tolerance it says exactly whether form B's floor was the binding term. The
step's *verdict* is a separate question: when both thresholds put the observation on the
same side, the conclusion is not in dispute and is reported; only a genuine disagreement
about the outcome becomes `NOT_EVALUATED`.

Pure: no clock, no network, no provider, no randomness, no model.
"""

from __future__ import annotations

import math
from typing import Any, Mapping

from ..worldquant.capability_profile import (
    SUBUNIVERSE_CONFLICT,
    SUBUNIVERSE_FIXED_RATIOS,
    SUBUNIVERSE_FORM_A,
    SUBUNIVERSE_FORM_B,
)
from .contracts import (
    LadderVerdict,
    Metrics,
    SubUniverseAgreement,
    SubUniverseResult,
)
from .not_evaluated import not_evaluated

__all__ = [
    "FORM_B_CONSTANTS",
    "compute_subuniverse",
    "form_a_threshold",
    "form_b_threshold",
    "known_ratio",
    "ratio_key",
]

#: ``{delay: {"M": float, "N": float}}`` from B1. Read, not retyped (U-5).
FORM_B_CONSTANTS: Mapping[int, Mapping[str, float]] = SUBUNIVERSE_FORM_B["constants"]


def ratio_key(region: str | None, universe: str | None) -> str:
    """B1's key spelling: ``"USA_ILLIQUID_MINVOL1M"``.

    The table is region-prefixed because the same sub-universe name has a different size
    ratio in a different region — which is the single most likely place for a plausible
    wrong number to enter, so the key is built in one function and nowhere else.
    """
    return f"{region or ''}_{universe or ''}".strip("_")


def known_ratio(region: str | None, universe: str | None) -> tuple[float | None, str | None]:
    """``(ratio, source)`` from B1's table, or ``(None, None)``.

    Tries the region-prefixed key first and the bare universe second. Two lookups rather
    than one because B1 transcribes three region-prefixed entries and a future entry may
    be region-independent; falling back is safe in a way that guessing is not.
    """
    key = ratio_key(region, universe)
    if key in SUBUNIVERSE_FIXED_RATIOS:
        return float(SUBUNIVERSE_FIXED_RATIOS[key]), f"SUBUNIVERSE_FIXED_RATIOS[{key!r}]"
    bare = str(universe or "")
    if bare and bare in SUBUNIVERSE_FIXED_RATIOS:
        return float(SUBUNIVERSE_FIXED_RATIOS[bare]), f"SUBUNIVERSE_FIXED_RATIOS[{bare!r}]"
    return None, None


def form_a_threshold(ratio: float | None, sharpe: float | None) -> float | None:
    """``0.75 * sqrt(sub/universe) * alpha_sharpe``, or ``None`` if either input is absent."""
    if ratio is None or sharpe is None:
        return None
    if _bad(ratio) or _bad(sharpe) or ratio <= 0.0:
        return None
    return 0.75 * math.sqrt(ratio) * sharpe


def form_b_threshold(
    ratio: float | None,
    sharpe: float | None,
    delay: int | None,
    ratio_to_largest: float | None,
) -> tuple[float | None, tuple[str, ...]]:
    """``min(max(M, sqrt(sub/largest) * N), threshold2)``, plus the names of any gaps.

    Returns the gaps rather than raising, so a caller can report *which* input was missing
    instead of reporting that something was. "We could not evaluate the sub-universe" is a
    dead end; "we do not have this region's largest-universe size" is a task.
    """
    missing: list[str] = []
    constants = FORM_B_CONSTANTS.get(int(delay)) if delay is not None else None
    if constants is None:
        missing.append("SUBUNIVERSE_FORM_B.constants[delay]")
    if ratio_to_largest is None:
        missing.append("sub/largest size ratio")
    threshold2 = form_a_threshold(ratio, sharpe)
    if threshold2 is None:
        missing.append("threshold2 inputs (size ratio, alpha Sharpe)")
    if missing:
        return None, tuple(missing)
    assert constants is not None and ratio_to_largest is not None and threshold2 is not None
    threshold1 = max(
        float(constants["M"]), math.sqrt(max(ratio_to_largest, 0.0)) * float(constants["N"])
    )
    return min(threshold1, threshold2), ()


def _bad(value: float | None) -> bool:
    """``NaN`` or ``None``. Checked before arithmetic, never after (E-15)."""
    return value is None or (isinstance(value, float) and math.isnan(value))


def compute_subuniverse(
    region: str | None,
    universe: str | None,
    delay: int | None,
    *,
    metrics: Metrics | None = None,
    sub_ratio: float | None = None,
    ratio_to_largest: float | None = None,
    universe_is_largest: bool = False,
    tolerance: float = 0.0,
) -> SubUniverseResult:
    """Both formulas and their agreement (§9.2).

    ``universe_is_largest`` is how a caller states — explicitly, on the record — that the
    simulated universe *is* the region's largest, which makes ``sub/largest`` equal to
    ``sub/universe``. It is a flag rather than an inference because "TOP3000 is probably
    the biggest one" is precisely the kind of plausible assumption that produces a
    threshold nobody can defend.
    """
    metrics = metrics or Metrics()
    ratio, source = (sub_ratio, "caller-supplied") if sub_ratio is not None else known_ratio(region, universe)
    if ratio is not None and _bad(ratio):
        ratio, source = None, None
    if ratio_to_largest is None and universe_is_largest:
        ratio_to_largest = ratio

    sharpe = None if _bad(metrics.sharpe) else metrics.sharpe
    observed = None if _bad(metrics.subuniverse_sharpe) else metrics.subuniverse_sharpe

    missing: list[str] = []
    if ratio is None:
        missing.append(f"size ratio for {ratio_key(region, universe)!r}")
    if sharpe is None:
        missing.append("metrics.sharpe")

    value_a = form_a_threshold(ratio, sharpe)
    value_b, gaps_b = form_b_threshold(ratio, sharpe, delay, ratio_to_largest)
    missing.extend(gap for gap in gaps_b if gap not in missing)
    if observed is None:
        missing.append("metrics.subuniverse_sharpe")

    if value_a is None or value_b is None or observed is None:
        return SubUniverseResult(
            region=region,
            universe=universe,
            delay=delay,
            form_a_expression=SUBUNIVERSE_FORM_A,
            form_b_expression=dict(SUBUNIVERSE_FORM_B),
            form_a_value=value_a,
            form_b_value=value_b,
            agreement=SubUniverseAgreement.UNKNOWN,
            fixed_ratio=ratio,
            ratio_source=source,
            tolerance=float(tolerance),
            missing_inputs=tuple(dict.fromkeys(missing)) or ("unspecified input",),
            documented_conflict=bool(SUBUNIVERSE_CONFLICT),
            verdict=not_evaluated(
                "sub-universe inputs incomplete", "both documented formulas computable"
            ),
        )

    passes_a = observed >= value_a
    passes_b = observed >= value_b
    # §5.6 defines `agreement` on the two *thresholds* — ``|a - b| <= tolerance`` — not on
    # the two conclusions, and that is what this field reports. Under the recorded reading
    # of ``threshold2`` the two forms coincide exactly whenever form B's ``max(M, …)`` floor
    # does not bind, so `AGREE` here means "the floor is not what decided this".
    agreement = (
        SubUniverseAgreement.AGREE
        if abs(value_a - value_b) <= float(tolerance)
        else SubUniverseAgreement.CONFLICT
    )
    if passes_a is passes_b:
        # The thresholds may differ while the *conclusion* does not. Reporting
        # `NOT_EVALUATED` for an alpha that clears both bars — or misses both — would
        # discard a fact that is not in dispute, so the conclusion stands and the conflict
        # is still recorded on the row.
        verdict: Any = LadderVerdict.PASS if passes_a else LadderVerdict.FAIL
    else:
        # A real disagreement about the outcome. `NOT_EVALUATED` and not a verdict, because
        # either answer would be B8 quietly resolving a platform ambiguity — and the one
        # that resolves in the candidate's favour is the one an implementer reaches for.
        verdict = not_evaluated(
            "the two documented sub-universe formulas disagree about the outcome",
            "a single documented sub-universe rule",
        )

    return SubUniverseResult(
        region=region,
        universe=universe,
        delay=delay,
        form_a_expression=SUBUNIVERSE_FORM_A,
        form_b_expression=dict(SUBUNIVERSE_FORM_B),
        form_a_value=value_a,
        form_b_value=value_b,
        agreement=agreement,
        fixed_ratio=ratio,
        ratio_source=source,
        tolerance=float(tolerance),
        missing_inputs=(),
        documented_conflict=bool(SUBUNIVERSE_CONFLICT),
        verdict=verdict,
    )
