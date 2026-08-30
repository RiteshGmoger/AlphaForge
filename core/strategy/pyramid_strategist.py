"""§7.2: the Pyramid Strategist as a **sort key**, over multipliers read fresh every time.

`labs.md` plus one `[ACCOUNT]` measurement established that `pyramidMultiplier` is an attribute
of every data field and that it is live. That single fact is what turns this module from the
subsystem `B8.md` rejected — "a subsystem consulting a drifting transcribed table" — into a
function that ranks buckets from numbers somebody just read.

So the design is mostly about what is *not* here:

- **No multiplier table.** There is no module-level mapping of field to multiplier, no
  `lru_cache`, no `cached_property`, and no instance attribute holding a previous read.
  `read_multipliers` calls its reader once per field per call. U-8: they change daily, and a
  table cached for an afternoon ranks the afternoon's work against the morning's platform.
- **No `1.0` anywhere.** F-20 and U-8 both name it: an unavailable multiplier is `None`, and
  `None` propagates to `BucketScore.score`. A default of `1.0` would rank an unread field as
  exactly average, which is a measurement nobody took.
- **No arithmetic of our own for combining multipliers.** B1 §3.8 states the rule —
  `sum(multipliers) - count + 1` — and this module implements that string and records it
  beside every score. `st_pyramid_score.combination_rule` is `NOT NULL` for the same reason.

What the score *is*, term by term, is §7.2's five lines. Three of them are policy rather than
platform facts, and all three are named constants in `contracts.py` so a reader can tell which
is which: `URGENCY_RULE`, `SUBMITTED_PENALTY_RULE`, `TIEBREAK_RULE`. The platform supplies the
multiplier arithmetic, the three-alpha completion count, the two-pyramid credit limit and the
zero-credit-above-two rule; how urgency is shaped from a count is ours, and is marked as ours.

Two functions where §9.5 publishes one, and the reason:

`score_bucket` is §9.5's signature exactly, returning `BucketScore | None`. `assess_bucket`
returns a `BucketScore` **always**, whose `score` may be `None`. E-30 needs the second: when
every multiplier is unavailable the Strategist "returns no ranking rather than an arbitrary
one", and a ranking that reported nothing at all could not say *which* buckets it failed to
score. `rank_buckets` therefore works over assessments and keeps the unscored ones in a tuple
of their own — never last in the order, because last means worst and nobody measured that.

Pure: no clock, no store, no provider, no randomness. A reader is passed in; timestamps arrive
on the reads themselves, which is the only place they are knowable.
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping, Sequence

from .contracts import (
    ALPHAS_TO_COMPLETE,
    CATEGORY_ZERO_CREDIT_ABOVE,
    MULTIPLIER_COMBINATION_RULE,
    PYRAMID_CITATION,
    SUBMITTED_PENALTY_RULE,
    TIEBREAK_RULE,
    URGENCY_RULE,
    BucketScore,
    Credit,
    MultiplierRead,
    PyramidBucket,
    Ranking,
    ScoreTerms,
)
from .errors import MultiplierReadUnrecorded

__all__ = [
    "assess_bucket",
    "combine_multipliers",
    "completion_urgency",
    "concentration_risk",
    "credit_for",
    "pyramid_bucket",
    "rank_buckets",
    "read_multipliers",
    "score_bucket",
    "submitted_penalty",
]


def pyramid_bucket(
    region: str, delay: int, dataset_category: str | None, *, classification: str = "REGULAR"
) -> PyramidBucket:
    """§7.2's bucket, plus the classification U-10 makes part of the identity."""
    return PyramidBucket(
        region=str(region),
        delay=int(delay),
        dataset_category=None if dataset_category is None else str(dataset_category),
        classification=str(classification),
    )


def read_multipliers(
    field_ids: Sequence[str], *, reader: Any, scope: Any, snapshot_id: str
) -> tuple[MultiplierRead, ...]:
    """One read per field, per call. **Nothing is cached** (U-8, §3.1's must-not).

    ``reader`` is duck-typed rather than imported. B6's `CrowdingReader.crowding` is the
    intended argument and returns a `CrowdingRead` carrying both `pyramid_multiplier` and
    `read_at`; taking it structurally keeps this module importable with the field package —
    and its `requests` dependency — out of `sys.modules`.

    The read timestamp comes off the *read*, never from a clock here. That is not tidiness:
    the moment a multiplier's freshness is knowable is the moment it is fetched, and a
    timestamp taken afterwards would date the score rather than the input.
    """
    call = getattr(reader, "crowding", None)
    if call is None:
        call = reader
    collected: list[MultiplierRead] = []
    for field_id in field_ids:
        read = call(str(field_id), scope=scope, snapshot_id=str(snapshot_id))
        collected.append(
            MultiplierRead(
                field_id=str(getattr(read, "field_id", field_id)),
                multiplier=getattr(read, "pyramid_multiplier", None),
                read_at=str(getattr(read, "read_at", "")),
                category=getattr(read, "category", None),
                dataset=getattr(read, "dataset", None),
                scope=str(getattr(read, "scope", "") or ""),
            )
        )
    return tuple(collected)


def combine_multipliers(reads: Iterable[MultiplierRead]) -> float | None:
    """B1 §3.8's rule, implemented as written: ``sum(multipliers) - count + 1``.

    `None` for an empty set of reads, and `None` if **any** read is `None`. Both are the same
    refusal in two shapes: with no multipliers the formula yields `0 - 0 + 1 = 1.0`, which is
    the fabricated average F-20 forbids, and with one unknown among four the sum is a number
    computed from three fields being presented as a number about four.
    """
    values: list[float] = []
    for read in reads:
        if read.multiplier is None:
            return None
        values.append(float(read.multiplier))
    if not values:
        return None
    return sum(values) - len(values) + 1


def completion_urgency(already_submitted: int) -> float:
    """`URGENCY_RULE`: closer to three is more urgent; a complete pyramid is not urgent at all.

    §7.2's line is "2-of-3 beats 0-of-3", so urgency rises with what is already in the bucket
    rather than falling — the third alpha completes a pyramid and the first only starts one.
    Zero once complete, because past three alphas the bucket earns nothing more and any
    positive urgency would keep sending work to a finished pyramid.
    """
    submitted = max(0, int(already_submitted))
    if submitted >= ALPHAS_TO_COMPLETE:
        return 0.0
    return (submitted + 1) / float(ALPHAS_TO_COMPLETE)


def submitted_penalty(already_submitted: int) -> float:
    """`SUBMITTED_PENALTY_RULE`: §7.2's "diminishing past 3", as the amount subtracted."""
    return float(max(0, int(already_submitted) - ALPHAS_TO_COMPLETE))


def concentration_risk(fleet_datasets: Mapping[str, int] | None) -> float | None:
    """`8.md:200`'s risk: the largest dataset's share of the fleet, or `None` if unmeasured.

    A decommissioned dataset takes every alpha built on it, so the quantity that matters is
    how much of the fleet one dataset carries. `None` for an empty or absent mapping — a fleet
    nobody counted has unknown concentration, and `0.0` would claim it was perfectly spread.
    """
    if not fleet_datasets:
        return None
    counts = [int(value) for value in fleet_datasets.values() if int(value) > 0]
    total = sum(counts)
    if total <= 0:
        return None
    return max(counts) / float(total)


def credit_for(categories: Sequence[str | None]) -> tuple[Credit, tuple[str, ...]]:
    """U-7's credit rule over a candidate's dataset categories, and the reason for it.

    Three outcomes, and the third is the one worth naming: a category the platform never
    reported makes the count itself unknown, so credit is `UNKNOWN` rather than `EARNED`.
    Treating a missing category as "not a third category" would let the one candidate shape
    §7.4 exists to avoid through on a missing string.
    """
    if any(item is None or not str(item).strip() for item in categories):
        return (
            Credit.UNKNOWN,
            (
                "at least one field reports no dataset category, so the category count cannot "
                f"be compared against the limit of {CATEGORY_ZERO_CREDIT_ABOVE} ({PYRAMID_CITATION})",
            ),
        )
    distinct = sorted({str(item).strip() for item in categories})
    if not distinct:
        return (
            Credit.UNKNOWN,
            ("no dataset categories were supplied, so pyramid credit cannot be determined",),
        )
    if len(distinct) > CATEGORY_ZERO_CREDIT_ABOVE:
        return (
            Credit.FORFEITED,
            (
                f"{len(distinct)} dataset categories ({', '.join(distinct)}) exceeds "
                f"{CATEGORY_ZERO_CREDIT_ABOVE}; the platform earns **zero** pyramid credit, "
                f"not reduced credit ({PYRAMID_CITATION})",
            ),
        )
    return (Credit.EARNED, ())


def _require_read_times(reads: Sequence[MultiplierRead]) -> None:
    """Every read carries when it happened, or the score is refused before it is computed."""
    missing = [read.field_id for read in reads if not str(read.read_at).strip()]
    if not missing:
        return
    raise MultiplierReadUnrecorded(
        "a pyramid score records the multipliers as read, with the read timestamp (§7.1); "
        "these reads carry none: " + ", ".join(missing),
        reason_code="MULTIPLIER_READ_UNRECORDED",
        fields=", ".join(missing),
        citation=PYRAMID_CITATION,
    )


def assess_bucket(
    field_ids: Sequence[str],
    region: str,
    delay: int,
    *,
    reads: Sequence[MultiplierRead],
    already_submitted: int,
    candidate_id: str = "",
    dataset_category: str | None = None,
    classification: str = "REGULAR",
    inverse_difficulty: float | None = None,
    fleet_datasets: Mapping[str, int] | None = None,
) -> BucketScore:
    """§7.2's score, always returning a `BucketScore` — whose `score` may be `None`.

    ``already_submitted`` is keyword-only and has **no default**. A default of zero would
    claim nothing has been submitted into this bucket, which is a measurement and the one that
    matters most: it drives both the urgency term and the penalty term, and a wrong zero sends
    work to a pyramid that is already complete.

    ``inverse_difficulty`` absent is D-7's case. The term is left **out of the product** and
    named in `ScoreTerms.absent`, never multiplied in as `1.0` — and `rank_buckets` then only
    compares this score against others missing the same term.
    """
    _require_read_times(reads)
    bucket = pyramid_bucket(region, delay, dataset_category, classification=classification)
    combined = combine_multipliers(reads)
    urgency = completion_urgency(already_submitted)
    penalty = submitted_penalty(already_submitted)
    concentration = concentration_risk(fleet_datasets)
    credit, credit_reasons = credit_for(tuple(read.category for read in reads))

    absent: list[str] = []
    reasons: list[str] = list(credit_reasons)
    if inverse_difficulty is None:
        absent.append("inverse_difficulty")
        reasons.append(
            "inverse_difficulty is absent, not 1.0: D-7 leaves the term out until enough "
            "history exists, and this score is comparable only with others missing it"
        )
    if concentration is None:
        absent.append("dataset_concentration_risk")
        reasons.append(
            "dataset_concentration_risk is absent: no fleet dataset counts were supplied, and "
            f"0.0 would claim a perfectly spread fleet ({PYRAMID_CITATION})"
        )
    if combined is None:
        reasons.append(
            "at least one field's live pyramidMultiplier was unavailable; the bucket is "
            "unscored rather than scored at 1.0 (F-20)"
        )

    terms = ScoreTerms(
        pyramid_multiplier=combined,
        completion_urgency=urgency,
        already_submitted_in_bucket=penalty,
        inverse_difficulty=inverse_difficulty,
        dataset_concentration_risk=concentration,
        absent=tuple(absent),
    )
    score = _score_from(terms, combined, credit)
    return BucketScore(
        bucket=bucket,
        candidate_id=str(candidate_id),
        field_ids=tuple(str(item) for item in field_ids),
        reads=tuple(reads),
        terms=terms,
        score=score,
        credit=credit,
        combination_rule=MULTIPLIER_COMBINATION_RULE,
        urgency_rule=URGENCY_RULE,
        penalty_rule=SUBMITTED_PENALTY_RULE,
        reasons=tuple(reasons),
    )


def _score_from(terms: ScoreTerms, combined: float | None, credit: Credit) -> float | None:
    """§7.2's expression, with absent terms omitted rather than neutralised.

    `FORFEITED` short-circuits to exactly `0.0`, and `UNKNOWN` to `None`. The pair is the
    whole reason `credit` is a separate field: zero credit is what the platform pays for more
    than two categories, and an unknown category count is a question — a single number could
    only be one of the two, and the ranking treats them oppositely.
    """
    if credit is Credit.UNKNOWN:
        return None
    if credit is Credit.FORFEITED:
        return 0.0
    if combined is None:
        return None
    product = float(combined) * float(terms.completion_urgency)
    if terms.inverse_difficulty is not None:
        product *= float(terms.inverse_difficulty)
    subtracted = float(terms.already_submitted_in_bucket)
    if terms.dataset_concentration_risk is not None:
        subtracted += float(terms.dataset_concentration_risk)
    return product - subtracted


def score_bucket(
    field_ids: Sequence[str], region: str, delay: int, **options: Any
) -> BucketScore | None:
    """§9.5's published signature: three positionals in, `BucketScore | None` out.

    `None` when the bucket could not be scored — an unavailable multiplier (F-20) or an
    unknown dataset category. Callers that need to *report* which bucket went unscored use
    `assess_bucket`, which never discards the reasons; this spelling exists because §9.5
    publishes it and a second implementation of the same scoring would be one too many.
    """
    assessment = assess_bucket(field_ids, region, delay, **options)
    return assessment if assessment.score is not None else None


def _sort_key(assessment: BucketScore) -> tuple[Any, ...]:
    """`TIEBREAK_RULE`, as a total order over things that are all present on the score.

    Every component is a value from the score itself, so the order does not depend on the
    order the assessments arrived in (E-31). Negated score for descending, then the bucket's
    four parts ascending — a stable, recorded rule rather than whatever `dict` iteration gave.
    """
    return (
        -float(assessment.score if assessment.score is not None else 0.0),
        str(assessment.bucket.region),
        int(assessment.bucket.delay),
        str(assessment.bucket.dataset_category or ""),
        str(assessment.bucket.classification),
        str(assessment.candidate_id),
    )


def rank_buckets(assessments: Iterable[BucketScore]) -> Ranking:
    """The sort key applied, with the unscored buckets kept out of the order (E-30).

    Refuses to order two scores built from different term sets (`ScoreNotComparable`). The
    alternative is a ranking whose winner is whichever bucket had the least information, since
    a missing subtracted term makes a score larger and a missing multiplied term makes it
    smaller — and neither direction is a fact about the bucket.

    Returns an empty order with a reason when nothing could be scored, which is E-30's "no
    ranking rather than an arbitrary one" — and the unscored buckets are still returned, so the
    caller can say which ones and why.
    """
    collected = tuple(assessments)
    scored = [item for item in collected if item.score is not None]
    unscored = tuple(item for item in collected if item.score is None)
    if not scored:
        return Ranking(
            ordered=(),
            unscored=unscored,
            tiebreak_rule=TIEBREAK_RULE,
            reasons=(
                f"none of {len(collected)} buckets could be scored; no ranking is produced "
                "rather than an arbitrary one (E-30)",
            ),
        )
    first = scored[0]
    for other in scored[1:]:
        first.require_comparable(other)
    reasons: list[str] = []
    if unscored:
        reasons.append(
            f"{len(unscored)} of {len(collected)} buckets are unscored and are not ranked "
            "last; last would mean worst, which nothing measured"
        )
    if first.absent_terms:
        reasons.append(
            "this ranking omits " + ", ".join(first.absent_terms)
            + "; it is comparable only with rankings omitting the same terms"
        )
    return Ranking(
        ordered=tuple(sorted(scored, key=_sort_key)),
        unscored=unscored,
        tiebreak_rule=TIEBREAK_RULE,
        reasons=tuple(reasons),
    )
