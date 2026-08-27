"""The only user-facing statistical-evidence labels B5 permits."""
from enum import Enum

class EvidenceLabel(str, Enum):
    ELIGIBLE_UNDER_CONFIGURED_RULES = "Eligible under configured rules"
    STRONG_EVIDENCE = "Strong evidence"
    NEEDS_HUMAN_REVIEW = "Needs human review"
    INSUFFICIENT_EVIDENCE = "Insufficient evidence"
    BLOCKED = "Blocked"
    REJECTED = "Rejected"

def validate_label(value: str) -> EvidenceLabel:
    try:
        return EvidenceLabel(value)
    except ValueError as error:
        raise ValueError(f"unpermitted evidence label: {value}") from error
