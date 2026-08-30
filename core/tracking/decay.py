"""§12's OS decay, compared against B5's empirical prior — or not compared at all.

§12: post-submission tracking "also tracks OS decay against the **empirical IS→OS prior from the
57 real alphas** (B5)". §32 case 197 is the whole design of this module in one line: *absent prior
→ no comparison, not a fabricated one.*

The prior is `core.governance.calibration_seed.CalibrationPrior`, parsed from real records whose
module promises "Missing platform OS/IS values remain missing; no synthetic ratio is invented".
This module holds itself to the same promise and to one more: it does not invent a *median*
either. There is no fallback ratio, no assumed decay, and no "industry typical" number.

- **Three inputs, and any one missing means no comparison.** The IS Sharpe, the OS Sharpe and the
  prior's median. `DecayComparison.comparable` is `False` and `worse_than_prior` is `None` — not
  `False` — so a caller cannot read the absence as good news.
- **A non-positive IS Sharpe is not comparable either.** An OS/IS ratio needs a denominator that
  means something; dividing by zero or by a negative Sharpe produces a number with no
  interpretation, and B5's records are of alphas that were submitted.
- **The percentile is over the prior's own values or absent.** `Distribution.values` is the 57
  alphas' ratios; when it is empty there is no percentile, because a percentile against a median
  alone is a guess about a shape nobody measured.
- **The prior's limitations travel with the number.** Fifty-seven records is a small sample and
  `calibration_seed` says so; a decay figure rendered without them invites a decision the sample
  cannot support.
- **`compare` reports and `require_comparison` raises.** Two shapes for two callers: a board
  renders the first, and code that genuinely cannot proceed gets `DecayPriorMissing` at the call
  site rather than a `None` that becomes a zero three functions later.

Pure: no clock, no store, no provider, no file I/O. The prior arrives as an argument —
`calibration_seed.parse_real_alphas` is what reads the file, and it lives in B5.
"""

from __future__ import annotations

from typing import Any, Sequence

from .contracts import DECAY_CITATION, DecayComparison
from .errors import DecayPriorMissing

__all__ = [
    "DECAY_CITATION",
    "compare",
    "observed_ratio",
    "percentile_of",
    "prior_note",
    "require_comparison",
]

def observed_ratio(is_sharpe: float | None, os_sharpe: float | None) -> float | None:
    """This alpha's OS/IS Sharpe ratio, or `None` when it has no meaning.

    `None` for a missing value on either side, and `None` for an IS Sharpe at or below zero: a
    ratio needs a denominator that means something, and `os/0` or `os/-0.4` is a number whose
    sign and size say nothing about decay. B5's records are all of alphas that were submitted, so
    the prior it produces is a prior over positive IS Sharpes.
    """
    if is_sharpe is None or os_sharpe is None:
        return None
    base = float(is_sharpe)
    if base <= 0:
        return None
    return float(os_sharpe) / base


def percentile_of(ratio: float | None, values: Sequence[float] | None) -> float | None:
    """Where ``ratio`` sits in the prior's own ratios, as a fraction in `[0, 1]`.

    `None` when there is no ratio or no values. Computed over `Distribution.values` — the actual
    57 records — rather than assumed from the median, because a percentile against a median alone
    would be an assumption about a distribution's shape that nobody measured.
    """
    if ratio is None or not values:
        return None
    ordered = [float(value) for value in values]
    below = sum(1 for value in ordered if value <= float(ratio))
    return below / float(len(ordered))


def prior_note(prior: Any = None) -> str:
    """One sentence a UI can put beside a decay figure, including when there is no prior.

    Names the record count and the source, because "the median OS/IS ratio is 0.6" and "the median
    of 57 alphas parsed from `5.md` is 0.6" invite different amounts of confidence, and only the
    second is what this system actually has.
    """
    if prior is None:
        return (
            "B5's empirical IS->OS prior is absent, so no decay comparison is available. §32 case "
            "197: an absent prior produces no comparison, not a fabricated one"
        )
    median = getattr(prior, "os_is_ratio_median", None)
    count = int(getattr(prior, "record_count", 0) or 0)
    source = str(getattr(prior, "source", "") or "(unnamed source)")
    if median is None:
        return (
            f"B5's prior was built from {count} record(s) from {source} but has no OS/IS median — "
            "the platform values those records needed were themselves missing, and "
            "calibration_seed leaves a missing value missing rather than inventing a ratio"
        )
    limits = tuple(getattr(prior, "limitations", ()) or ())
    tail = "; " + "; ".join(str(item) for item in limits[:2]) if limits else ""
    return (
        f"compared against a median OS/IS ratio of {median} over {count} real alpha(s) from "
        f"{source}{tail}"
    )


def compare(
    alpha_id: str,
    *,
    is_sharpe: float | None = None,
    os_sharpe: float | None = None,
    prior: Any = None,
) -> DecayComparison:
    """§12's decay comparison, or a `DecayComparison` that says why there is not one.

    ``prior`` is a `CalibrationPrior` from `core.governance.calibration_seed`, or `None`. It is an
    argument rather than a module-level default because reading it means reading a file, and a
    module that fell back to a hard-coded median when the file was missing would produce a number
    indistinguishable from a measured one (§32 case 197).

    Never raises. A caller that cannot continue without the comparison calls `require_comparison`.
    """
    median = None if prior is None else getattr(prior, "os_is_ratio_median", None)
    distribution = None if prior is None else getattr(prior, "ratio_distribution", None)
    values = tuple(getattr(distribution, "values", ()) or ())
    ratio = observed_ratio(is_sharpe, os_sharpe)

    reasons: list[str] = []
    comparable = ratio is not None and median is not None
    worse: bool | None = None
    percentile: float | None = None

    if prior is None:
        reasons.append(
            "B5's empirical IS->OS prior was not supplied, so there is nothing to compare this "
            "alpha against. §32 case 197: an absent prior produces no comparison, and a median "
            "invented here would have a source that does not exist"
        )
    elif median is None:
        reasons.append(
            "the prior exists but has no OS/IS median: the platform values its records needed "
            "were missing, and calibration_seed leaves a missing value missing rather than "
            "inventing a ratio"
        )
    if is_sharpe is None or os_sharpe is None:
        reasons.append(
            "a decay comparison needs both Sharpes and "
            + ("the IS Sharpe" if is_sharpe is None else "the OS Sharpe")
            + " is absent; an absent measurement is not a zero"
        )
    elif ratio is None:
        reasons.append(
            f"the IS Sharpe is {is_sharpe}, which is not a denominator a ratio can mean anything "
            "against; B5's prior is over alphas with a positive IS Sharpe"
        )

    if comparable:
        worse = float(ratio) < float(median)
        percentile = percentile_of(ratio, values)
        reasons.append(
            f"observed OS/IS ratio {ratio:.4f} against B5's median {median}: this alpha "
            + ("decayed more" if worse else "held up at least as well")
            + " than the median of the real alphas"
        )
        if percentile is None:
            reasons.append(
                "no percentile: the prior carries a median but no individual ratios, and a "
                "percentile against a median alone would assume a shape nobody measured"
            )
        else:
            reasons.append(
                f"{percentile:.0%} of the {len(values)} real ratios are at or below this one"
            )
        reasons.append(prior_note(prior))
    return DecayComparison(
        alpha_id=str(alpha_id),
        is_sharpe=None if is_sharpe is None else float(is_sharpe),
        os_sharpe=None if os_sharpe is None else float(os_sharpe),
        observed_ratio=ratio,
        prior_median=None if median is None else float(median),
        prior_source=None if prior is None else str(getattr(prior, "source", "") or "") or None,
        prior_record_count=0 if prior is None else int(getattr(prior, "record_count", 0) or 0),
        comparable=comparable,
        worse_than_prior=worse,
        percentile=percentile,
        limitations=tuple(
            str(item) for item in (getattr(prior, "limitations", ()) or ()) if prior is not None
        ),
        reasons=tuple(reasons),
        citation=DECAY_CITATION,
    )


def require_comparison(
    alpha_id: str,
    *,
    is_sharpe: float | None = None,
    os_sharpe: float | None = None,
    prior: Any = None,
) -> DecayComparison:
    """`compare`, but raising `DecayPriorMissing` instead of returning an incomparable result.

    For a caller whose next line genuinely needs the number. The refusal happens here, at the call
    site, with the missing inputs named — rather than as a `None` that survives three more
    functions and gets treated as a zero by the fourth.
    """
    comparison = compare(
        alpha_id, is_sharpe=is_sharpe, os_sharpe=os_sharpe, prior=prior
    )
    if comparison.comparable:
        return comparison
    raise DecayPriorMissing(
        f"no OS decay comparison is available for {alpha_id}: "
        + ", ".join(comparison.missing_inputs)
        + (" is" if len(comparison.missing_inputs) == 1 else " are")
        + " absent. §12 compares against B5's empirical prior from the 57 real alphas and §32 "
        "case 197 requires that an absent prior produce no comparison rather than a fabricated "
        "one; call compare() if a report of the gap is what you need",
        reason_code="DECAY_PRIOR_MISSING",
        alpha_id=str(alpha_id),
        missing=",".join(comparison.missing_inputs),
        prior_record_count=str(comparison.prior_record_count),
    )



