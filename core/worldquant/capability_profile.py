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
}
from .thresholds import CITATIONS as _THRESHOLD_CITATIONS
CITATIONS.update(_THRESHOLD_CITATIONS)
del _THRESHOLD_CITATIONS


def citation_for(name: str) -> str:
    return CITATIONS[name]
