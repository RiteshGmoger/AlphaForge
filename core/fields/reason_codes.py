"""Every B6 refusal reason as an enum member, with its rule citation.

A free-text reason cannot be grouped, tested, or replayed, so B6 has none: the
funnel writes enum members, the schema for model output enumerates them, and a
grep test (§40) asserts no ``reason_code="..."`` literal exists in the scouts.
"""
from __future__ import annotations

from enum import Enum


class ReasonCode(str, Enum):
    # --- scope, tier, type ------------------------------------------------
    NOT_IN_SCOPE = "NOT_IN_SCOPE"
    UNAVAILABLE_IN_SCOPE = "UNAVAILABLE_IN_SCOPE"
    NOT_AVAILABLE_AT_TIER = "NOT_AVAILABLE_AT_TIER"
    VECTOR_REQUIRES_REDUCTION = "VECTOR_REQUIRES_REDUCTION"
    VECTOR_UNREDUCIBLE = "VECTOR_UNREDUCIBLE"
    INVALID_REDUCTION_ON_MATRIX = "INVALID_REDUCTION_ON_MATRIX"
    # --- coverage ---------------------------------------------------------
    LOW_COVERAGE = "LOW_COVERAGE"
    #: Deliberately distinct from ``LOW_COVERAGE``: "we measured 0.31" and "the
    #: platform did not tell us" are different facts (§6.4, §25).
    COVERAGE_UNKNOWN = "COVERAGE_UNKNOWN"
    # --- pyramid / category ----------------------------------------------
    WRONG_PYRAMID_CATEGORY = "WRONG_PYRAMID_CATEGORY"
    #: The code stage 5 writes for the >2-category zero-credit cliff (test 75).
    TOO_MANY_CATEGORIES = "TOO_MANY_CATEGORIES"
    #: Retained from §6.4's minimum list as the synonym for the same cliff.
    CATEGORY_COUNT_EXCEEDED = "CATEGORY_COUNT_EXCEEDED"
    CATEGORY_DISABLED_IN_REGION = "CATEGORY_DISABLED_IN_REGION"
    CATEGORY_UNKNOWN = "CATEGORY_UNKNOWN"
    # --- retrieval and semantics -----------------------------------------
    RANK_BELOW_CUTOFF = "RANK_BELOW_CUTOFF"
    SEMANTIC_NOT_RELEVANT = "SEMANTIC_NOT_RELEVANT"
    NOT_RELEVANT_TO_HYPOTHESIS = "NOT_RELEVANT_TO_HYPOTHESIS"
    SEMANTIC_CONFLICTS_HYPOTHESIS = "SEMANTIC_CONFLICTS_HYPOTHESIS"
    MODEL_RETURNED_DUPLICATES = "MODEL_RETURNED_DUPLICATES"
    UNGROUNDED = "UNGROUNDED"
    # --- hazards and metadata --------------------------------------------
    TURNOVER_HAZARD = "TURNOVER_HAZARD"
    DECOMMISSIONING_RISK = "DECOMMISSIONING_RISK"
    METADATA_MISSING = "METADATA_MISSING"
    # --- transport / snapshot outcomes -----------------------------------
    MALFORMED_RESPONSE = "MALFORMED_RESPONSE"
    PAGING_INCONSISTENT = "PAGING_INCONSISTENT"
    REQUEST_BUDGET_EXHAUSTED = "REQUEST_BUDGET_EXHAUSTED"
    DRIFT_DETECTED = "DRIFT_DETECTED"
    AUTH_REQUIRED = "AUTH_REQUIRED"
    RATE_LIMITED = "RATE_LIMITED"
    CANCELLED = "CANCELLED"
    CATALOGUE_UNAVAILABLE = "CATALOGUE_UNAVAILABLE"
    CACHE_UNAVAILABLE = "CACHE_UNAVAILABLE"
    FIELD_NOT_IN_SNAPSHOT = "FIELD_NOT_IN_SNAPSHOT"
    #: §24 step 3/4: a crash produces a terminal, honest, non-resumable state.
    CRASH_DURING_SNAPSHOT = "CRASH_DURING_SNAPSHOT"
    CRASH_DURING_RUN = "CRASH_DURING_RUN"
    DETERMINISM_VIOLATION = "DETERMINISM_VIOLATION"
    #: A pinned snapshot's rows no longer match what closing it recorded. Distinct from
    #: ``DETERMINISM_VIOLATION``, which is a *replay* disagreeing with a recorded run: this
    #: one says the pin itself was edited underneath, so no replay of it means anything.
    #: Added after the §35.1 adversarial pass smuggled a field into a closed snapshot.
    SNAPSHOT_TAMPERED = "SNAPSHOT_TAMPERED"
    #: A run was started with thresholds that are not the frozen preregistration's. §9.2
    #: allows no threshold to originate in B6, and ``PREREGISTRATION_NOT_FROZEN`` does not
    #: cover this: the record was frozen, the numbers just came from the caller.
    THRESHOLDS_NOT_PREREGISTERED = "THRESHOLDS_NOT_PREREGISTERED"

    @property
    def citation(self) -> str:
        return _CITATIONS.get(self.value, "B6.md")


_CITATIONS: dict[str, str] = {
    "VECTOR_REQUIRES_REDUCTION": "8.md:190",
    "VECTOR_UNREDUCIBLE": "8.md:190",
    "INVALID_REDUCTION_ON_MATRIX": "8.md:190",
    "TURNOVER_HAZARD": "8.md:196",
    "CATEGORY_DISABLED_IN_REGION": "7.md:779-806",
    "LOW_COVERAGE": "7.md:732",
    "COVERAGE_UNKNOWN": "7.md:732",
    "TOO_MANY_CATEGORIES": "B6.md:3-stage-5",
    "CATEGORY_COUNT_EXCEEDED": "B6.md:3-stage-5",
    "NOT_AVAILABLE_AT_TIER": "2.md:4331",
    "DECOMMISSIONING_RISK": "8.md:200",
}

#: Reason codes a model is permitted to return for a stage-7 rejection. The model
#: cannot invent a reason, and it cannot borrow a transport reason either.
MODEL_REJECTION_REASONS: tuple[str, ...] = (
    ReasonCode.SEMANTIC_NOT_RELEVANT.value,
    ReasonCode.NOT_RELEVANT_TO_HYPOTHESIS.value,
    ReasonCode.SEMANTIC_CONFLICTS_HYPOTHESIS.value,
    ReasonCode.METADATA_MISSING.value,
    ReasonCode.TURNOVER_HAZARD.value,
    ReasonCode.DECOMMISSIONING_RISK.value,
)

__all__ = ["ReasonCode", "MODEL_REJECTION_REASONS"]
