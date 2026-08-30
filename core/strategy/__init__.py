"""B8 §7.2-§7.4: what to build next, on which day, and who is allowed to have the idea.

Three questions the rest of B8 cannot answer for itself. The sweep knows how to enumerate
variants but not which bucket is worth enumerating into; the Quartermaster knows the daily quota
but not that a quarter needs twenty *distinct days*; the judges score an alpha that exists but
nothing decides which family to design.

The through-line is that all three answers are **derived, recorded, and refusable**:

- `pyramid_strategist` is a sort key over multipliers read fresh on every call. There is no
  multiplier table anywhere in this package — no module-level mapping, no `lru_cache`, no
  `cached_property`, no instance attribute holding a previous read — because U-8 records the
  multipliers as changing daily, and a table cached for an afternoon ranks the afternoon's work
  against the morning's platform. An unavailable multiplier makes the score `None`, never `1.0`
  (F-20): `1.0` would rank an unread field as exactly average, which is a measurement nobody took.
- `submission_day_planner` refuses to count distinct days without an explicit timezone rule
  (U-6, E-32). Both halves of §7.3's requirement are unconfirmed — the twenty, and what a
  distinct day *is* — and 23:59 against 00:01 is one day or two depending on which. The literal
  `UNDEFINED` rule exists so a row can record what was applied; counting toward the twenty under
  it raises.
- `template_factory` takes a **human** brief and validates a proposed expression. §9.5 publishes
  no signature through which a model originates the idea (I4), and §3.1 forbids emitting a
  model's expression unchecked — so the factory checks authorship, dataset-category count, Power
  Pool's caps counted **including repeats** (U-9), canonical lookbacks and B6's VECTOR rules,
  and authors nothing.

Every platform number here is read rather than retyped (U-16): `PYRAMID`, `POWER_POOL` and `ATOM`
from B1's `capability_profile`, the day and alpha quotas from `quota_model`, the canonical
lookbacks from `core.sweep.enumerator`, `SYSTEM_ACTORS` from B7's `sim_store`, `GROUPING_FIELDS_FREE`
from B1. There is no second copy of any of them to fall out of date.

`strategy_ledger` is **not** re-exported — the same omission `core/council` makes about
`council_ledger`, `core/judges` about `decision_journal` and `core/sweep` about `sweep_ledger`.
It is the only module here that touches a store or a clock, and a caller that writes an
append-only score names it in its own import line where a reviewer sees it.

Everything below is pure: no clock, no store, no provider, no randomness, no file I/O. §3.2's
"importable with the model chain poisoned out of `sys.modules`" holds for the whole surface, and
a test asserts each clause of that sentence rather than trusting it.
"""

from __future__ import annotations

from .contracts import (
    ALPHAS_PER_DAY,
    ALPHAS_TO_COMPLETE,
    ATOM_MAX_DATASETS,
    CATEGORY_ZERO_CREDIT_ABOVE,
    DAY_RULE_UNDEFINED,
    EST_MIDNIGHT,
    MULTIPLIER_COMBINATION_RULE,
    POWER_POOL_MAX_FIELDS,
    POWER_POOL_MAX_OPERATORS,
    POWER_POOL_OPERATORS_EXCLUDED,
    PYRAMID_CITATION,
    PYRAMID_DIMENSIONS,
    PYRAMIDS_CREDITED,
    QUARTERLY_DISTINCT_DAYS,
    SUBMITTED_PENALTY_RULE,
    TIEBREAK_RULE,
    URGENCY_RULE,
    UTC_MIDNIGHT,
    BucketScore,
    Credit,
    DateWindow,
    DayPlan,
    DayRule,
    DistinctDays,
    FamilySpec,
    HumanBrief,
    MultiplierRead,
    PowerPoolReport,
    PyramidBucket,
    Ranking,
    ScoreTerms,
    SubmissionDay,
)
from .errors import (
    DatasetCategoriesExceeded,
    DayRuleUndefined,
    FamilyBriefNotHuman,
    FamilyExpressionRefused,
    LookbackNotCanonical,
    MultiplierReadUnrecorded,
    PowerPoolIneligible,
    ScoreNotComparable,
    StrategyError,
    SubmissionTimestampAmbiguous,
)
from .pyramid_strategist import (
    assess_bucket,
    combine_multipliers,
    completion_urgency,
    concentration_risk,
    credit_for,
    pyramid_bucket,
    rank_buckets,
    read_multipliers,
    score_bucket,
    submitted_penalty,
)
from .submission_day_planner import (
    LEDGER_DATE_KEYS,
    calendar_days,
    count_distinct_submission_days,
    day_of,
    days_from_dates,
    ledger_dates,
    plan_days,
    require_rule,
)
from .template_factory import (
    CANONICAL_LOOKBACKS,
    FACTORY_CITATION,
    count_operators,
    counted_fields,
    design_family,
    few_shot_examples,
    human_brief,
    power_pool_report,
    require_categories,
    require_dimensions,
    require_human,
    require_lookbacks,
    require_power_pool,
    validate_proposal,
)

__all__ = [
    "ALPHAS_PER_DAY",
    "ALPHAS_TO_COMPLETE",
    "ATOM_MAX_DATASETS",
    "CANONICAL_LOOKBACKS",
    "CATEGORY_ZERO_CREDIT_ABOVE",
    "DAY_RULE_UNDEFINED",
    "EST_MIDNIGHT",
    "FACTORY_CITATION",
    "LEDGER_DATE_KEYS",
    "MULTIPLIER_COMBINATION_RULE",
    "POWER_POOL_MAX_FIELDS",
    "POWER_POOL_MAX_OPERATORS",
    "POWER_POOL_OPERATORS_EXCLUDED",
    "PYRAMIDS_CREDITED",
    "PYRAMID_CITATION",
    "PYRAMID_DIMENSIONS",
    "QUARTERLY_DISTINCT_DAYS",
    "SUBMITTED_PENALTY_RULE",
    "TIEBREAK_RULE",
    "URGENCY_RULE",
    "UTC_MIDNIGHT",
    "BucketScore",
    "Credit",
    "DatasetCategoriesExceeded",
    "DateWindow",
    "DayPlan",
    "DayRule",
    "DayRuleUndefined",
    "DistinctDays",
    "FamilyBriefNotHuman",
    "FamilyExpressionRefused",
    "FamilySpec",
    "HumanBrief",
    "LookbackNotCanonical",
    "MultiplierRead",
    "MultiplierReadUnrecorded",
    "PowerPoolIneligible",
    "PowerPoolReport",
    "PyramidBucket",
    "Ranking",
    "ScoreNotComparable",
    "ScoreTerms",
    "StrategyError",
    "SubmissionDay",
    "SubmissionTimestampAmbiguous",
    "assess_bucket",
    "calendar_days",
    "combine_multipliers",
    "completion_urgency",
    "concentration_risk",
    "count_distinct_submission_days",
    "count_operators",
    "counted_fields",
    "credit_for",
    "day_of",
    "days_from_dates",
    "design_family",
    "few_shot_examples",
    "human_brief",
    "ledger_dates",
    "plan_days",
    "power_pool_report",
    "pyramid_bucket",
    "rank_buckets",
    "read_multipliers",
    "require_categories",
    "require_dimensions",
    "require_human",
    "require_lookbacks",
    "require_power_pool",
    "require_rule",
    "score_bucket",
    "submitted_penalty",
    "validate_proposal",
]
