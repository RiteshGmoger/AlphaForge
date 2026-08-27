"""Compatibility import path for Module 2.11.

The canonical implementation lives under ``core.researcher`` with the other
agent modules; this package keeps the short roadmap import path available.
"""

from core.researcher import (
    EvidenceReference,
    Hypothesis,
    ResearcherAI,
    ResearcherConfig,
    ResearcherResult,
)

__all__ = [
    "EvidenceReference",
    "Hypothesis",
    "ResearcherAI",
    "ResearcherConfig",
    "ResearcherResult",
]
