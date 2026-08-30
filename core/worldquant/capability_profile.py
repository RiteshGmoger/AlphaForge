"""Versioned, citable WorldQuant platform capability facts."""

from .thresholds import *  # re-export the threshold facts from their canonical module

PROFILE_VERSION = "B1-2026-08-23"
MULTISIM_MIN_CHILDREN = 2
MULTISIM_MAX_CHILDREN = 10
MULTISIM_MAX_PARENTS = 8
MULTISIM_CHILDREN_SEQUENTIAL = True
MULTISIM_SHARED_SETTINGS = ("type", "instrumentType", "region", "delay", "language")
MULTISIM_REQUIRED_PERMISSION = "MULTI_SIMULATION"
PROJECT_MAX_PARENTS_IN_FLIGHT = 6
PROJECT_QUOTA_SAFETY_FLOOR = 0.90
SIMULATION_STATUSES = ("WAITING", "SIMULATING", "CANCELLED", "COMPLETE", "WARNING", "ERROR", "TIMEOUT", "FAIL")
TERMINAL_STATUSES = ("CANCELLED", "COMPLETE", "WARNING", "ERROR", "TIMEOUT", "FAIL")
SUCCESS_STATUSES = ("COMPLETE", "WARNING")

IS_STATUS_LADDER = (
    (1, "checkWeight", None, "Maximum weight on an instrument is greater than 10% OR Weight is too strongly concentrated or too few instruments are assigned weight."),
    (2, "CheckCorr", None, "Reduce max correlation"),
    (3, "ISLadder_0.75", None, "Improve Sharpe"),
    (4, "ISLadder_0.85", {"turnover_gt": 0.10}, "Improve Sharpe or reduce turnover"),
    (5, "ISLadder_1.00", {"turnover_gt": 0.30, "correlation_gt": 0.30}, "Improve Sharpe or reduce turnover or reduce correlation"),
    (6, "fitness", None, "Improve fitness"),
    (7, "checkDelay1Sharpe", {"delay": 0}, "Alpha better suited for Delay 1"),
    (8, "SubUniverse", None, "Improve Sharpe in SubUniverse"),
    (9, "IlliquidAfterCost", {"universe_illiquid": True}, "Improve alpha performance in top illiquid quantile"),
)
SUBUNIVERSE_FORM_A = "0.75 * sqrt(sub/universe) * alpha_sharpe"
SUBUNIVERSE_FORM_B = {
    "threshold1": "max(M, sqrt(sub/largest) * N)",
    "constants": {1: {"M": 0.065, "N": 0.15}, 0: {"M": 0.1, "N": 0.25}},
    "threshold2": "0.75 * sharpe / sqrt(orig/smaller)",
    "rule": "sub_sharpe >= min(threshold1, threshold2)",
}
SUBUNIVERSE_FIXED_RATIOS = {"ASI_MINVOL1M": 0.295, "USA_ILLIQUID_MINVOL1M": 0.41, "EUR_ILLIQUID_MINVOL1M": 0.355}
SUBUNIVERSE_CONFLICT = True
RANKSHARPE_RULE = "sharpe > 0 AND rank_sharpe_2y > max(0.5*sharpe, 0.15)"
SUPERUNIVERSE_RULE = "sharpe_next_larger_universe > 0.7 * sharpe"
OS_TESTS_MANDATORY = ("Bias", "Checkpoint", "ISSharpe", "CorrAll", "MemoryUsage", "Weight")
OS_TESTS_OPTIONAL = ("Drawdown", "NewHigh", "OSSharpe", "ProdDate", "RankSharpe", "SubUniverse", "SuperUniv")
OS_DETERMINISM_REQUIRED = True
POST_SUBMISSION_STATES = ("SUBMITTED", "OS_TESTING", "PRODUCTION", "ACTIVE", "DECOMMISSIONED", "REINSTATED")
GROUPING_FIELDS_FREE = ("country", "industry", "subindustry", "currency", "market", "sector", "exchange")
POWER_POOL = {"sharpe_min": 1.0, "max_operators": 8, "max_data_fields": 3, "operators_exclude": ("ts_backfill", "group_backfill"), "grouping_fields_free": GROUPING_FIELDS_FREE, "exempt_from": ("prod_correlation", "fitness", "is_ladder"), "requires_tag": "PowerPoolSelected", "requires_rationale_chars": 100}
ATOM = {"max_datasets": 1, "grouping_fields_free": GROUPING_FIELDS_FREE, "skips": ("is_ladder",), "inst_pnl_counts_as": "pv1"}
PYRAMID = {"dimensions": ("region", "delay", "dataset_category"), "alphas_to_complete": 3, "max_credited_per_alpha": 2, "zero_credit_above": 2, "multiplier_dynamic": True, "multiplier_combination": "sum(multipliers) - count + 1"}
TIER_ACCESS = {"Gold": {"fields": 0.50, "operators": 0.45}, "Expert": {"fields": 0.61, "operators": 0.63}, "Master": {"fields": 0.78, "operators": 0.78}, "Grandmaster": {"fields": 1.00, "operators": 1.00}}
CURRENT_TIER = "Gold"
TOKEN_EXPIRY_MAX_SECONDS = 14400
BIOMETRIC_REAUTH_HOURS = {"Gold": 4, "Expert": 6, "Master": 12, "Grandmaster": 24}
BIOMETRIC_401_HAS_LOCATION = True
BRAINLABS_SEPARATE_SESSION = True

# ---------------------------------------------------------------------------
# B7 (simulation engine) capability facts.
#
# `B7_EXPANDED.md` §13 places these in B1 rather than in B7: a number that
# decides how a batch is resized or how fast a parent is polled is a platform
# fact, and §40's verification greps refuse a bare numeric literal inside
# `core/simulation/`. Every entry below therefore also gets a `CITATIONS` row —
# an uncited constant is indistinguishable from a guess.
# ---------------------------------------------------------------------------

#: The only legal batch sizes, largest first. A shrink walks *down* this tuple
#: and never back up; a failure at the last rung is a `Reclassify`, not another
#: shrink. `10` is the multisim ceiling and `1` is the single-object POST shape.
SHRINK_LADDER = (10, 5, 2, 1)

#: Used when a response carries no parsable `Retry-After`. B7 never invents a
#: faster interval than this and emits `RETRY_AFTER_ABSENT` when it is used, so
#: the absence is visible in the event log rather than silently smoothed over.
POLL_INTERVAL_FALLBACK_SECONDS = 10

#: The floor a `Retry-After: 0` (or negative) collapses to. Honouring a literal
#: zero would mean an unthrottled poll loop against a documented rate limit.
POLL_INTERVAL_MIN_SECONDS = 1

#: A parent whose `last_progress_at` is older than this has stopped making
#: progress. This raises `STALE_POLL_DETECTED`; it does **not** conclude the
#: parent failed — an unobserved parent is UNKNOWN, never terminal.
PARENT_PROGRESS_STALE_SECONDS = 900

#: Upper bound on how long one parent is polled before the poll job hands the
#: parent to the UNKNOWN quarantine for a human to look at. Reaching it is a
#: refusal to keep guessing, not a timeout verdict on the simulation.
PARENT_POLL_MAX_SECONDS = 21600

#: `Retry-After` is mandatory on the simulation endpoints (`2.md:4870`), so an
#: absurdly large value is honoured rather than clamped: clamping would poll
#: faster than the platform asked.
RETRY_AFTER_MANDATORY = True

#: The number of platform record sets a completed child exposes. Kept here so
#: the coverage check can assert a count without hard-coding `19`.
RECORD_SET_COUNT = 19

#: The documented resource-error phrase (U-12). Matched case-insensitively and by
#: substring against *wrapped platform text*, and an unmatched message is
#: `UNKNOWN` rather than a resource error — a mis-detection here shrinks a batch
#: that had nothing wrong with its size, and the real cause goes unrecorded.
#: The classifier stores the raw classification input alongside its verdict for
#: exactly that reason.
RESOURCE_ERROR_PHRASES = ("the simulation requires more resources than are available",)

#: Bounded attempt counts for the two read paths that are allowed to give up
#: (§21). Giving up means the child or the record set becomes `UNKNOWN` — never
#: `ERROR` and never `MISSING`. Both are our choice, not the platform's, which is
#: why they are configuration rather than a documented fact.
CHILD_FETCH_MAX_ATTEMPTS = 5
RECORD_SET_FETCH_MAX_ATTEMPTS = 3

#: The coverage advice from `7.md:732`, as three numbers the coverage check can
#: compute with. The ratio is the "remove the beginning period with coverage
#: lower than 60% of your final stock count" rule; the two counts are the
#: weight-test failure shapes named in the same paragraph.
COVERAGE_MIN_RATIO_OF_FINAL = 0.60
COVERAGE_MIN_SIDE_COUNT = 10
COVERAGE_MIN_TOTAL_COUNT = 20

CITATIONS = {
    "PROFILE_VERSION": "docs/backend/B1.md:3", "MULTISIM_MIN_CHILDREN": "2.md:4826",
    "MULTISIM_MAX_CHILDREN": "2.md:4826", "MULTISIM_MAX_PARENTS": "2.md:2982",
    "MULTISIM_CHILDREN_SEQUENTIAL": "2.md:2982", "MULTISIM_SHARED_SETTINGS": "2.md:4826",
    "MULTISIM_REQUIRED_PERMISSION": "2.md:4826", "PROJECT_MAX_PARENTS_IN_FLIGHT": "docs/backend/B1.md:3.1",
    "PROJECT_QUOTA_SAFETY_FLOOR": "docs/backend/B1.md:3.1", "SIMULATION_STATUSES": "2.md:4886",
    "TERMINAL_STATUSES": "2.md:4886", "SUCCESS_STATUSES": "2.md:4886",
    "IS_STATUS_LADDER": "2.md:3308-3335", "SUBUNIVERSE_FORM_A": "2.md:3244",
    "SUBUNIVERSE_FORM_B": "2.md:3073", "SUBUNIVERSE_FIXED_RATIOS": "2.md:3073",
    "SUBUNIVERSE_CONFLICT": "2.md:3073,3244", "RANKSHARPE_RULE": "2.md:3068-3076",
    "SUPERUNIVERSE_RULE": "2.md:3068-3076", "OS_TESTS_MANDATORY": "9.md:1500",
    "OS_TESTS_OPTIONAL": "9.md:1500", "OS_DETERMINISM_REQUIRED": "9.md:1500",
    "POST_SUBMISSION_STATES": "9.md:1500", "GROUPING_FIELDS_FREE": "2.md:2787,4267",
    "POWER_POOL": "2.md:2787", "ATOM": "2.md:4267", "PYRAMID": "2.md:pyramid-rules",
    "TIER_ACCESS": "2.md:4331", "CURRENT_TIER": "6.md:account-state",
    "TOKEN_EXPIRY_MAX_SECONDS": "2.md:4674", "BIOMETRIC_REAUTH_HOURS": "2.md:4583",
    "BIOMETRIC_401_HAS_LOCATION": "2.md:4583", "BRAINLABS_SEPARATE_SESSION": "platform/brainlabs_sdk.md:session",
    "SHRINK_LADDER": "docs/backend/B7_EXPANDED.md:§6.5",
    "POLL_INTERVAL_FALLBACK_SECONDS": "docs/backend/B7_EXPANDED.md:§21",
    "POLL_INTERVAL_MIN_SECONDS": "docs/backend/B7_EXPANDED.md:§21",
    "PARENT_PROGRESS_STALE_SECONDS": "docs/backend/B7_EXPANDED.md:§25",
    "PARENT_POLL_MAX_SECONDS": "docs/backend/B7_EXPANDED.md:§25",
    "RETRY_AFTER_MANDATORY": "2.md:4870",
    "RECORD_SET_COUNT": "2.md:4940",
    "RESOURCE_ERROR_PHRASES": "2.md:3021",
    "CHILD_FETCH_MAX_ATTEMPTS": "docs/backend/B7_EXPANDED.md:§21",
    "RECORD_SET_FETCH_MAX_ATTEMPTS": "docs/backend/B7_EXPANDED.md:§21",
    "COVERAGE_MIN_RATIO_OF_FINAL": "7.md:732",
    "COVERAGE_MIN_SIDE_COUNT": "7.md:732",
    "COVERAGE_MIN_TOTAL_COUNT": "7.md:732",
}
from .thresholds import CITATIONS as _THRESHOLD_CITATIONS
CITATIONS.update(_THRESHOLD_CITATIONS)
del _THRESHOLD_CITATIONS


def citation_for(name: str) -> str:
    return CITATIONS[name]
