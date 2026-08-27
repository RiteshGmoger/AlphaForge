"""
memory_bank/mistake_tracker.py

Module 1.10 -- Mistake Tracker / Failure Taxonomy.

Responsibility (per brief): categorize why alphas die (overfit, low
turnover, correlation, rule violation) from existing Critic/Defender
verdicts already on the Trial Record -- turns free-text rejection
reasoning into a queryable taxonomy.

Must NOT do (per brief): does not re-run any statistical test. Every
signal this module uses is something a prior stage already computed
and stored (PBO, a verdict's reasoning text, an existing metrics
value) -- nothing here recomputes Sharpe, DSR, PBO, or anything else
from pnl_series.

Reads via 1.3 only (memory_bank/query_api.py). Does not write
anything back to the Trial Record store -- if a human wants
classifications persisted, that's a decision for 1.2's write path,
not something this module does silently. storage/trial_record_storage.py
and memory_bank/query_api.py are untouched.

-- Schema-shape note (why "Agent Verdict Envelope shape finalized" is
   listed as a pre-requisite) ----------------------------------------
1.1's *shipped* schema stores critic_verdict / defender_verdict as
loosely-typed dicts, and 1.1's own tests populate them with a
simplified shape: {"verdict": ..., "reasoning": ...} for Critic,
{"probability_of_real": ..., "dsr": ..., "pbo": ..., "cscv_folds": ...,
"reasoning": ...} for Defender. Shared Contracts' Agent Verdict
Envelope is a richer, generic wrapper (agent_name, agent_version,
target trial_id, an agent-specific verdict payload, confidence/score,
reasoning text, model/prompt used, timestamp) that Track 2 agents are
meant to produce once they exist -- and Shared Contracts is prose, not
code, so there's no fixed key name yet for where the agent-specific
payload nests inside that wrapper.

Since it isn't known today whether a real critic_verdict/defender_verdict
will end up looking like 1.1's flat example shape, or like a full
Envelope with the actual signals nested under something like
"verdict_payload", this module reads defensively: it checks the flat
top-level location first, then falls back to a guessed
"verdict_payload" sub-key. That name is a guess at a reasonable
rendering of Shared Contracts' prose, not a confirmed field name --
flagged for a human to confirm or correct once 2.1/2.2 and the real
Envelope implementation exist. If neither location has a field, the
corresponding signal just doesn't fire; it never raises.

-- Known limitation --------------------------------------------------
Category detection beyond rule_violation is a transparent, rule-based
keyword/threshold classifier over already-written reasoning text plus
one structured numeric field (PBO -- the one number Shared Contracts
names as a Defender sub-field with unambiguous "overfit-shaped"
meaning). It is not NLP and has no notion of negation or of a
reasoning string reflecting more than one real cause -- "Correlation
checks passed but PBO was too high" would score on both the
correlation and overfit keyword sets. The scoring below is built so
the strongest signal wins that kind of case, but it will get some real
reasoning text wrong. Every classification carries its scores and
matched reasoning so a human (or 1.9) can audit and override rather
than trust a bare label blindly.

-- Separate, out-of-scope flag ----------------------------------------
The memory_bank/__init__.py this module was built alongside does not
export MemoryBankQueryAPI -- its actual content is unrelated (a Rule
Book / Constitution Engine docstring referencing modules 1.5/1.6). Not
this module's file to fix, so it's untouched; this module imports
directly from memory_bank.query_api instead of relying on the package
__init__, the same pattern 1.2 already uses for its own storage import.

Upstream / Downstream (per roadmap): 1.3, Agent Verdict Envelope shape
/ 1.9 (Lessons-Learned Ledger), Cost/ROI Dashboard (5.1).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

from memory_bank.query_api import MemoryBankQueryAPI
from storage.trial_record_storage import TrialRecord

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Taxonomy
# ---------------------------------------------------------------------------

class FailureCategory:
    """Category labels this module can assign. Plain string constants,
    matching 1.1's own convention for controlled vocabularies (see
    VALID_FINAL_DECISIONS) rather than an Enum, so a label round-trips
    through JSON with zero ceremony."""

    RULE_VIOLATION = "rule_violation"
    OVERFIT = "overfit"
    LOW_TURNOVER = "low_turnover"
    CORRELATION = "correlation"
    UNCLASSIFIED = "unclassified"


# The four named in the brief, plus the catch-all. Adding a 5th real
# cause later means: add the constant above, add its keyword tuple and
# scoring function below, add one line to _SCORERS, add one row here --
# nothing else in the module needs to change shape.
TAXONOMY: Dict[str, Dict[str, str]] = {
    FailureCategory.RULE_VIOLATION: {
        "description": (
            "Rejected by the Rule Engine before Critic/Defender ever ran. "
            "Structural, not a judgment call -- both verdicts are absent."
        ),
        "signal": "final_decision == 'rejected' and critic_verdict is None and defender_verdict is None",
    },
    FailureCategory.OVERFIT: {
        "description": (
            "Looks real in-sample but the evidence (high PBO, and/or "
            "reasoning describing curve-fitting) suggests it won't hold up."
        ),
        "signal": "defender_verdict pbo above threshold, and/or overfit-shaped keywords in reasoning",
    },
    FailureCategory.LOW_TURNOVER: {
        "description": "Rejected for trading too little to be interesting or cost-effective.",
        "signal": "turnover-shaped keywords in reasoning, and/or a low metrics['turnover'] value",
    },
    FailureCategory.CORRELATION: {
        "description": "Too similar to / correlated with existing fleet or production alphas.",
        "signal": "correlation/crowding-shaped keywords in critic or defender reasoning",
    },
    FailureCategory.UNCLASSIFIED: {
        "description": (
            "Rejected, has at least one verdict on record, but nothing here "
            "matched any of the above -- an honest 'don't know' rather than "
            "a forced guess."
        ),
        "signal": "no category scored above zero",
    },
}


def get_taxonomy() -> Dict[str, Dict[str, str]]:
    """The '+ taxonomy' half of this module's output -- category name to
    a human-readable description and the signal it's keyed on. Returns
    a defensive copy so callers can't mutate the module's own table."""
    return {name: dict(entry) for name, entry in TAXONOMY.items()}


# ---------------------------------------------------------------------------
# Tunable thresholds -- placeholders, not calibrated against real data
# ---------------------------------------------------------------------------

# 1.1's own test fixture pairs pbo=0.61 with "likely overfit" reasoning
# and pbo=0.09 with a kept/healthy trial -- 0.5 sits between those as a
# starting cut. Revisit once there's a real distribution to fit against.
OVERFIT_PBO_THRESHOLD = 0.5

# No grounding for this one anywhere this module was built against --
# WorldQuant turnover conventions aren't established in what's
# available. Kept deliberately as a weak, secondary signal (see
# _score_low_turnover below); flagged for a human to set from real data.
LOW_TURNOVER_METRIC_THRESHOLD = 0.05

_OVERFIT_KEYWORDS: Tuple[str, ...] = (
    "overfit", "over-fit", "over fit", "curve-fit", "curve fit",
    "curve fitting", "in-sample", "doesn't generalize",
    "does not generalize", "spurious", "backtest overfitting",
)
_LOW_TURNOVER_KEYWORDS: Tuple[str, ...] = (
    "low turnover", "turnover too low", "insufficient turnover",
    "turnover below", "minimal turnover", "turnover threshold",
    "barely trades", "too little turnover",
)
_CORRELATION_KEYWORDS: Tuple[str, ...] = (
    "correlat",  # catches correlation / correlated / decorrelated
    "crowded", "crowding", "redundant with", "too similar to",
    "duplicate of", "fleet",
)


# ---------------------------------------------------------------------------
# Shape-tolerant field access -- see module docstring's schema-shape note
# ---------------------------------------------------------------------------

def _payload(verdict: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """The agent-specific sub-dict, if this verdict turns out to be a
    full Agent Verdict Envelope rather than 1.1's flat example shape.
    "verdict_payload" is a guessed key name -- see module docstring."""
    if not verdict:
        return {}
    payload = verdict.get("verdict_payload")
    return payload if isinstance(payload, dict) else {}


def _reasoning_text(verdict: Optional[Dict[str, Any]]) -> str:
    """Reasoning text, checking both the flat location 1.1's tests use
    and a nested verdict_payload, whichever is populated."""
    if not verdict:
        return ""
    parts = [
        str(verdict.get("reasoning") or ""),
        str(_payload(verdict).get("reasoning") or ""),
    ]
    return " ".join(p for p in parts if p).strip()


def _numeric_field(verdict: Optional[Dict[str, Any]], name: str) -> Optional[float]:
    """A named numeric field (e.g. 'pbo'), checked flat first, then
    inside verdict_payload."""
    if not verdict:
        return None
    for source in (verdict, _payload(verdict)):
        value = source.get(name)
        if isinstance(value, (int, float)):
            return float(value)
    return None


def _count_keyword_hits(text: str, keywords: Tuple[str, ...]) -> int:
    lowered = text.lower()
    return sum(1 for kw in keywords if kw in lowered)


# ---------------------------------------------------------------------------
# Per-category scoring
# ---------------------------------------------------------------------------

def _is_rule_violation(record: TrialRecord) -> bool:
    return (
        record.final_decision == "rejected"
        and record.critic_verdict is None
        and record.defender_verdict is None
    )


def _score_overfit(record: TrialRecord, combined_reasoning: str) -> int:
    score = 0
    pbo = _numeric_field(record.defender_verdict, "pbo")
    if pbo is not None and pbo >= OVERFIT_PBO_THRESHOLD:
        score += 2
    score += _count_keyword_hits(combined_reasoning, _OVERFIT_KEYWORDS)
    return score


def _score_low_turnover(record: TrialRecord, combined_reasoning: str) -> int:
    score = _count_keyword_hits(combined_reasoning, _LOW_TURNOVER_KEYWORDS)
    turnover = record.metrics.get("turnover") if record.metrics else None
    if isinstance(turnover, (int, float)) and turnover <= LOW_TURNOVER_METRIC_THRESHOLD:
        score += 1  # weak/secondary signal -- see threshold comment above
    return score


def _score_correlation(record: TrialRecord, combined_reasoning: str) -> int:
    return _count_keyword_hits(combined_reasoning, _CORRELATION_KEYWORDS)


# Order matters only for tie-breaks among non-zero, equal scores (see
# classify_trial: strict '>' means the first category listed here wins
# a tie). Overfit first because it's the one category with a
# structured (PBO) signal behind it, not just keywords.
_SCORERS: Tuple[Tuple[str, Any], ...] = (
    (FailureCategory.OVERFIT, _score_overfit),
    (FailureCategory.CORRELATION, _score_correlation),
    (FailureCategory.LOW_TURNOVER, _score_low_turnover),
)


# ---------------------------------------------------------------------------
# Output shape
# ---------------------------------------------------------------------------

@dataclass
class FailureClassification:
    """One trial's classification result. `category` is the single
    required output the brief asks for; everything else exists so the
    label is auditable rather than a bare guess."""

    trial_id: str
    category: str
    confidence: str  # "high" | "medium" | "low" -- see classify_trial()
    scores: Dict[str, int]
    matched_reasoning: str


def classify_trial(record: TrialRecord) -> FailureClassification:
    """Classify a single Trial Record. Pure function -- no I/O, no
    re-computation of anything from pnl_series, and only one weak,
    clearly-flagged read of an existing metrics value (turnover).

    Non-rejected trials return UNCLASSIFIED with empty scores rather
    than raising, so callers can run this over a mixed batch without
    pre-filtering -- though classify_dead_trials() below does that
    filtering for you via 1.3.
    """
    if record.final_decision != "rejected":
        return FailureClassification(
            trial_id=record.trial_id,
            category=FailureCategory.UNCLASSIFIED,
            confidence="low",
            scores={},
            matched_reasoning="",
        )

    if _is_rule_violation(record):
        return FailureClassification(
            trial_id=record.trial_id,
            category=FailureCategory.RULE_VIOLATION,
            confidence="high",  # structural fact, not a judgment call
            scores={FailureCategory.RULE_VIOLATION: 1},
            matched_reasoning="",
        )

    combined_reasoning = " ".join(
        t for t in (_reasoning_text(record.critic_verdict), _reasoning_text(record.defender_verdict)) if t
    )

    scores = {name: scorer(record, combined_reasoning) for name, scorer in _SCORERS}

    best_category = FailureCategory.UNCLASSIFIED
    best_score = 0
    for name, _ in _SCORERS:
        if scores[name] > best_score:
            best_score = scores[name]
            best_category = name

    confidence = "high" if best_score >= 2 else ("medium" if best_score == 1 else "low")
    return FailureClassification(
        trial_id=record.trial_id,
        category=best_category,
        confidence=confidence,
        scores=scores,
        matched_reasoning=combined_reasoning,
    )


class MistakeTracker:
    """Bound to a MemoryBankQueryAPI so callers don't have to pass one
    at every call site -- mirrors MemoryBankWriter (1.2) and
    MemoryBankQueryAPI (1.3)'s own constructor shape.
    """

    def __init__(
        self,
        query_api: Optional[MemoryBankQueryAPI] = None,
        db_path: str = "generation_two_memory_bank.db",
    ):
        self.query_api = query_api if query_api is not None else MemoryBankQueryAPI(db_path=db_path)

    def classify_dead_trials(self, **query_filters: Any) -> List[FailureClassification]:
        """Fetch rejected trials via 1.3 (final_decision='rejected',
        plus any extra 1.3 query filters passed through -- e.g.
        region="USA") and classify each. Read-only: nothing is written
        back to the store."""
        query_filters.pop("final_decision", None)  # this method owns that filter
        records = self.query_api.query(final_decision="rejected", **query_filters)
        return [classify_trial(r) for r in records]

    def summarize(self, classifications: List[FailureClassification]) -> Dict[str, int]:
        """Count of trials per category -- the minimal 'queryable' cut
        the brief's Solves line asks for. Richer aggregation (by
        region, over time, etc.) is 1.9's job, not this module's."""
        counts: Dict[str, int] = {name: 0 for name in TAXONOMY}
        for c in classifications:
            counts[c.category] = counts.get(c.category, 0) + 1
        return counts

    @staticmethod
    def get_taxonomy() -> Dict[str, Dict[str, str]]:
        return get_taxonomy()
