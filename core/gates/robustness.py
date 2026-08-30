"""B1's two robustness rules, with the absent-result trap closed (§3.1, test 146).

Two rules, transcribed by B1 with citations:

* ``RANKSHARPE_RULE`` — ``sharpe > 0 AND rank_sharpe_2y > max(0.5*sharpe, 0.15)``
* ``SUPERUNIVERSE_RULE`` — ``sharpe_next_larger_universe > 0.7 * sharpe``

§3.1's "Must not" column for this file names one failure mode: it must not treat an absent
SuperUniverse result as a pass. That is worth spelling out, because the absent case is the
*normal* case — SuperUniv is one of the platform's **optional** OS tests, so most
candidates will never have a result — and a check that passes by default on its most
common input is decorative. It reads as a green tick that means "we did not look".

So an absent result is `NOT_EVALUATED`, and the rule's text travels with the verdict so a
reader can see what would have been checked.

Pure: no clock, no network, no provider, no randomness, no model.
"""

from __future__ import annotations

import math

from ..worldquant.capability_profile import CITATIONS, RANKSHARPE_RULE, SUPERUNIVERSE_RULE
from .contracts import LadderVerdict, Metrics, RobustnessCheck, RobustnessReport
from .not_evaluated import not_evaluated

__all__ = [
    "RANKSHARPE_FLOOR",
    "RANKSHARPE_FRACTION",
    "SUPERUNIVERSE_FRACTION",
    "evaluate_robustness",
    "rank_sharpe_check",
    "superuniverse_check",
]

#: The three constants B1's rule strings contain. Named here so the arithmetic below reads
#: like the rule it implements; the rule string itself remains the citable source.
RANKSHARPE_FRACTION = 0.5
RANKSHARPE_FLOOR = 0.15
SUPERUNIVERSE_FRACTION = 0.7


def _bad(value: float | None) -> bool:
    return value is None or (isinstance(value, float) and math.isnan(value))


def rank_sharpe_check(metrics: Metrics) -> RobustnessCheck:
    """``sharpe > 0 AND rank_sharpe_2y > max(0.5*sharpe, 0.15)``.

    The floor matters at low Sharpe: without it, an alpha with Sharpe ``0.05`` would clear
    the rank test at ``0.026``, which is noise. B1 wrote the ``max`` for that reason and
    this function keeps both halves.
    """
    required = None
    if _bad(metrics.sharpe) or _bad(metrics.rank_sharpe_2y):
        return RobustnessCheck(
            name="RankSharpe",
            rule=RANKSHARPE_RULE,
            citation=str(CITATIONS.get("RANKSHARPE_RULE", "UNVERIFIED")),
            verdict=not_evaluated(
                "RankSharpe needs both the Sharpe and the two-year rank Sharpe",
                "metrics.rank_sharpe_2y",
            ),
            observed=metrics.rank_sharpe_2y,
            required=None,
        )
    assert metrics.sharpe is not None and metrics.rank_sharpe_2y is not None
    required = max(RANKSHARPE_FRACTION * metrics.sharpe, RANKSHARPE_FLOOR)
    holds = metrics.sharpe > 0.0 and metrics.rank_sharpe_2y > required
    return RobustnessCheck(
        name="RankSharpe",
        rule=RANKSHARPE_RULE,
        citation=str(CITATIONS.get("RANKSHARPE_RULE", "UNVERIFIED")),
        verdict=LadderVerdict.PASS if holds else LadderVerdict.FAIL,
        observed=metrics.rank_sharpe_2y,
        required=required,
        detail=None if holds else "rank Sharpe does not exceed the required floor",
    )


def superuniverse_check(metrics: Metrics) -> RobustnessCheck:
    """``sharpe_next_larger_universe > 0.7 * sharpe``, or `NOT_EVALUATED` (test 146)."""
    citation = str(CITATIONS.get("SUPERUNIVERSE_RULE", "UNVERIFIED"))
    if _bad(metrics.superuniverse_sharpe) or _bad(metrics.sharpe):
        return RobustnessCheck(
            name="SuperUniverse",
            rule=SUPERUNIVERSE_RULE,
            citation=citation,
            verdict=not_evaluated(
                "no SuperUniverse result — the platform runs SuperUniv as an optional test",
                "metrics.superuniverse_sharpe",
            ),
            observed=metrics.superuniverse_sharpe,
            required=None,
        )
    assert metrics.sharpe is not None and metrics.superuniverse_sharpe is not None
    required = SUPERUNIVERSE_FRACTION * metrics.sharpe
    holds = metrics.superuniverse_sharpe > required
    return RobustnessCheck(
        name="SuperUniverse",
        rule=SUPERUNIVERSE_RULE,
        citation=citation,
        verdict=LadderVerdict.PASS if holds else LadderVerdict.FAIL,
        observed=metrics.superuniverse_sharpe,
        required=required,
        detail=None if holds else "performance does not survive the next larger universe",
    )


def evaluate_robustness(metrics: Metrics) -> RobustnessReport:
    """Both checks, always both present.

    Returned together rather than as a list of "the ones we could run", so a caller cannot
    iterate over a shorter list and conclude that everything in it passed.
    """
    return RobustnessReport(
        rank_sharpe=rank_sharpe_check(metrics),
        superuniverse=superuniverse_check(metrics),
    )
