"""Shared B5 governance test fixtures.

One helper, in one place, so the seven B5 test files cannot drift apart on what
a valid preregistration looks like.
"""
from __future__ import annotations

from typing import Any


def prereg_fields(budget: int = 10, **overrides: Any) -> dict[str, Any]:
    """Return a complete, valid set of the 13 frozen preregistration fields."""
    fields: dict[str, Any] = {
        "allowed_datasets": ["prices"],
        "allowed_fields": ["close"],
        "allowed_operators": ["rank"],
        "allowed_settings_ranges": {"decay": [0, 20]},
        "max_variants": 2,
        "max_rounds": 1,
        "stopping_rule": "fixed",
        "statistical_budget_allocated": budget,
        "testPeriod": "P5Y",
        "brainlabs_start_date": "2019-01-01",
        "brainlabs_end_date": "2024-01-01",
        "target_alpha_type": "REGULAR",
        "target_pyramid_bucket": "Fundamental",
    }
    fields.update(overrides)
    return fields


def confirmation_window() -> dict[str, str]:
    """The three fields the confirmation firewall freezes."""
    return {
        "testPeriod": "P5Y",
        "brainlabs_start_date": "2019-01-01",
        "brainlabs_end_date": "2024-01-01",
    }
