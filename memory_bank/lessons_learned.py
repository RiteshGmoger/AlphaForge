"""
memory_bank/lessons_learned.py

Module 1.9 -- Lessons-Learned Ledger.

Responsibility (per brief): auto-extract recurring patterns ("when X
shows up, it usually fails because Y") from Trial Record history -- a
view over Memory Bank, not a separate store. Also the natural home for
whatever retrospect.py and regroup.py already do, per 0.2's findings
-- extend those instead of building pattern-extraction from zero.

Must NOT do (per brief): does not write new records -- everything here
reads via 1.3's MemoryBankQueryAPI, which itself exposes no write
methods (see its own test_query_api_exposes_no_write_methods). Does
not invent failure categories from scratch -- every category this
module ever names comes from importing memory_bank.mistake_tracker's
FailureCategory / classify_trial (1.10) directly; nothing here defines
a new category string.

-- Why a real adapter, not a pass-through -----------------------------
0.2's audit of retrospect.py/regroup.py names a specific, concrete
risk: both files duck-type over a `results: List` of dict-or-object
items via `getattr(r, 'x', r.get('x', default))`, and their field
names don't match the Trial Record contract -- they look for
`timestamp` (Trial Record has `created_at`) and `margin` (not in the
Trial Record shape at all), plus `sharpe`/`fitness`/`success`/`template`
as *top-level* attributes, when Trial Record actually nests
sharpe/fitness inside `metrics` and has no `success` or `template`
field under those names at all. Because the lookups silently default
instead of erroring, handing raw TrialRecord objects straight to
either file would not crash -- it would silently return 0.0/False for
almost everything (every `success` check reads False, so
identify_top_performers would report zero top performers no matter
how good the alphas actually were). That is exactly the "quietly
produce misleading numbers instead of failing loudly" failure 0.2
flagged, and it does NOT actually error, so no test would catch it
without independently checking the numbers.

`_to_retrospect_dict` below is the fix: a small, explicit, doc'd field
mapping from a real Trial Record to the flat dict shape
retrospect.py/regroup.py actually read. Two mapping decisions are
genuine judgment calls, not direct field renames, and are called out
at the function:
  - `success`: Trial Record has no boolean success field. Mapped as
    final_decision in ("kept", "submitted"); a still-pending trial
    (final_decision is None) is treated as not-yet-successful rather
    than failed, so pending trials are excluded from success-rate
    numerators without being counted as failures either.
  - `margin`: genuinely absent from the Trial Record contract (not
    under any name) -- left out rather than invented. retrospect.py's
    own `.get('margin', 0.0)` default handles that the same way an
    honestly-missing field should be handled, which is different from
    the corruption case above (a field that DOES exist under a
    different name silently reading as its default).

Everything downstream of the adapter calls the EXISTING
AlphaRetrospect / AlphaRegrouper classes -- no trend math, grouping
logic, or degradation detection is reimplemented here. What IS new
here is the piece 0.2 confirmed doesn't exist anywhere yet: the fetch
step (via 1.3) and the failure-category correlation (via 1.10) that
turns "here's a grouped pile of trials" into "here's why a pile of
trials died."

-- Pattern-mining logic -----------------------------------------------
`extract_failure_patterns` is the module's own new logic (retrospect.py
and regroup.py have no notion of failure categories at all, so there
was nothing to extend for this half). For each requested dimension
(operator / dataset / region / universe) and each value that dimension
takes on in the fetched trial set: count how many trials used that
value (`trial_total`), how many of THOSE were rejected (`dead_total`),
and -- via 1.10's classify_trial -- how those rejections break down by
category. If the single largest category among a value's rejections
clears both `min_support` (an absolute rejection count, so one-off
flukes can't produce a "pattern") and `min_confidence` (that category's
share of the value's rejections, so a value that fails for many
different unrelated reasons doesn't get flattened into a false "usually
fails because X"), it's surfaced as one LessonPattern with a
ready-to-read `statement`.

UNCLASSIFIED (1.10's own honest "don't know" label) is never surfaced
as a pattern's category -- "it usually fails because we don't know
why" isn't a lesson, so those rejections count toward `dead_total` but
are excluded from the category-share competition.

Upstream / Downstream (per roadmap): 1.3, 1.10, 0.2 (retrospect.py /
regroup.py findings) / Planner (2.14), Consultant Chat Mode (7.2).
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional, Sequence

try:
    from memory_bank.mistake_tracker import FailureCategory, classify_trial
except ImportError:
    from .mistake_tracker import FailureCategory, classify_trial
try:
    from memory_bank.query_api import MemoryBankQueryAPI
except ImportError:
    from .query_api import MemoryBankQueryAPI
try:
    from storage.regroup import AlphaRegrouper
except ImportError:
    from ..storage.regroup import AlphaRegrouper
try:
    from storage.retrospect import AlphaRetrospect
except ImportError:
    from ..storage.retrospect import AlphaRetrospect
try:
    from storage.trial_record_storage import TrialRecord
except ImportError:
    from ..storage.trial_record_storage import TrialRecord

DEFAULT_DIMENSIONS: tuple = ("operator", "dataset", "region", "universe")


# ---------------------------------------------------------------------------
# Adapter: real Trial Record -> the dict shape retrospect.py/regroup.py read
# ---------------------------------------------------------------------------

def _to_retrospect_dict(record: TrialRecord) -> Dict[str, Any]:
    """See module docstring, "Why a real adapter, not a pass-through."
    Every mapping below is an explicit, checked field correspondence,
    not a guess."""
    try:
        timestamp = datetime.fromisoformat(record.created_at).timestamp()
    except (TypeError, ValueError):
        # Malformed/missing created_at: fall back to epoch 0 rather than
        # raising, matching retrospect.py's own "default, don't crash"
        # posture for a missing field -- but this is a genuinely
        # unparseable value, not a normally-absent one, so it's worth
        # knowing about; callers can check for `timestamp == 0.0`.
        timestamp = 0.0

    metrics = record.metrics or {}
    return {
        "trial_id": record.trial_id,
        "template": record.expression_text,
        "timestamp": timestamp,
        "region": record.region or "UNKNOWN",
        "sharpe": metrics.get("sharpe", 0.0),
        "fitness": metrics.get("fitness", 0.0),
        "returns": metrics.get("returns", 0.0),
        "success": record.final_decision in ("kept", "submitted"),
        # 'margin' deliberately omitted -- see module docstring.
    }


# ---------------------------------------------------------------------------
# Pattern mining
# ---------------------------------------------------------------------------

_DIMENSION_EXTRACTORS = {
    "operator": lambda r: list(r.operators_used or []),
    "dataset": lambda r: list(r.datasets_used or []),
    "region": lambda r: [r.region] if r.region else [],
    "universe": lambda r: [r.universe] if r.universe else [],
}


@dataclass
class LessonPattern:
    """One surfaced pattern. `confidence` is a fraction (occurrences /
    dead_total among trials using this value) -- not to be confused
    with 1.10's FailureClassification.confidence, which is a
    qualitative high/medium/low label on a single trial's
    classification, not a rate across many."""

    dimension: str          # "operator" | "dataset" | "region" | "universe"
    value: str
    category: str            # one of memory_bank.mistake_tracker.FailureCategory's constants
    occurrences: int          # dead trials with this value classified as `category`
    dead_total: int          # dead trials with this value, any category
    trial_total: int         # all trials (kept/rejected/submitted/pending) with this value
    confidence: float        # occurrences / dead_total
    example_trial_ids: List[str] = field(default_factory=list)
    statement: str = ""


class LessonsLearnedLedger:
    """Bound to a MemoryBankQueryAPI, mirroring the constructor shape
    already used by MistakeTracker (1.10) / MemoryBankWriter (1.2) /
    MemoryBankQueryAPI (1.3) itself. `retrospect`/`regrouper` default
    to the real, existing AlphaRetrospect/AlphaRegrouper classes --
    injectable only so tests can substitute fakes without touching
    the existing files.
    """

    def __init__(
        self,
        query_api: Optional[MemoryBankQueryAPI] = None,
        retrospect: Optional[AlphaRetrospect] = None,
        regrouper: Optional[AlphaRegrouper] = None,
        db_path: str = "generation_two_memory_bank.db",
    ):
        self.query_api = query_api if query_api is not None else MemoryBankQueryAPI(db_path=db_path)
        self.retrospect = retrospect if retrospect is not None else AlphaRetrospect()
        self.regrouper = regrouper if regrouper is not None else AlphaRegrouper()

    # -- pattern extraction (the module's own new logic) -------------------

    def extract_failure_patterns(
        self,
        dimensions: Sequence[str] = DEFAULT_DIMENSIONS,
        min_support: int = 3,
        min_confidence: float = 0.5,
        **query_filters: Any,
    ) -> List[LessonPattern]:
        """The core "when X shows up, it usually fails because Y" miner.

        Args:
            dimensions: which Trial Record fields to mine. Must be a
                subset of _DIMENSION_EXTRACTORS' keys.
            min_support: minimum rejection count for a value before it's
                even considered -- guards against one-off flukes.
            min_confidence: minimum share of a value's rejections that
                must belong to its single largest category before that's
                reported as "the" reason.
            **query_filters: passed through to 1.3's query() to scope
                the trial set (e.g. region="EUR"). `final_decision` is
                popped if supplied -- this method needs the FULL
                population (kept + rejected) to compute trial_total, so
                it can't be pre-filtered to rejected-only the way
                MistakeTracker.classify_dead_trials does.

        Returns patterns sorted by (occurrences, confidence) descending
        -- the most-supported, most-consistent lessons first.
        """
        unknown_dims = set(dimensions) - set(_DIMENSION_EXTRACTORS)
        if unknown_dims:
            raise ValueError(f"unsupported dimension(s): {unknown_dims}")

        query_filters.pop("final_decision", None)  # this method owns that filter
        all_trials = self.query_api.query(**query_filters)
        dead_trials = [r for r in all_trials if r.final_decision == "rejected"]
        classification_by_id = {r.trial_id: classify_trial(r) for r in dead_trials}

        patterns: List[LessonPattern] = []
        for dim in dimensions:
            extractor = _DIMENSION_EXTRACTORS[dim]

            trial_total_by_value: Counter = Counter()
            for r in all_trials:
                for v in extractor(r):
                    trial_total_by_value[v] += 1

            dead_total_by_value: Counter = Counter()
            category_counts_by_value: Dict[str, Counter] = defaultdict(Counter)
            examples_by_value_category: Dict[str, Dict[str, List[str]]] = defaultdict(lambda: defaultdict(list))

            for r in dead_trials:
                category = classification_by_id[r.trial_id].category
                for v in extractor(r):
                    dead_total_by_value[v] += 1
                    category_counts_by_value[v][category] += 1
                    bucket = examples_by_value_category[v][category]
                    if len(bucket) < 3:
                        bucket.append(r.trial_id)

            for value, dead_total in dead_total_by_value.items():
                if dead_total < min_support:
                    continue

                # UNCLASSIFIED is an honest "don't know", never "the lesson".
                real_categories = {
                    cat: n for cat, n in category_counts_by_value[value].items()
                    if cat != FailureCategory.UNCLASSIFIED
                }
                if not real_categories:
                    continue

                best_category, best_n = max(real_categories.items(), key=lambda kv: kv[1])
                confidence = best_n / dead_total
                if confidence < min_confidence:
                    continue

                patterns.append(LessonPattern(
                    dimension=dim,
                    value=value,
                    category=best_category,
                    occurrences=best_n,
                    dead_total=dead_total,
                    trial_total=trial_total_by_value[value],
                    confidence=round(confidence, 3),
                    example_trial_ids=list(examples_by_value_category[value][best_category]),
                    statement=(
                        f"When {dim}={value} shows up, it usually fails because {best_category} "
                        f"({best_n}/{dead_total} rejections, {confidence:.0%}, "
                        f"out of {trial_total_by_value[value]} total trials using it)."
                    ),
                ))

        patterns.sort(key=lambda p: (p.occurrences, p.confidence), reverse=True)
        return patterns

    def get_ranked_lessons(
        self,
        dimensions: Sequence[str] = DEFAULT_DIMENSIONS,
        min_support: int = 3,
        min_confidence: float = 0.5,
        top_n: int = 20,
        **query_filters: Any,
    ) -> List[str]:
        """The brief's stated output shape: "ranked pattern-to-outcome
        statements." Thin convenience wrapper over
        extract_failure_patterns for callers (Planner, Consultant Chat
        Mode) that just want ready-to-display strings."""
        patterns = self.extract_failure_patterns(
            dimensions=dimensions, min_support=min_support,
            min_confidence=min_confidence, **query_filters,
        )
        return [p.statement for p in patterns[:top_n]]

    # -- thin wrappers over the EXISTING retrospect.py / regroup.py --------

    def regroup_by(self, dimension: str, **query_filters: Any) -> Dict[str, List[TrialRecord]]:
        """Delegates to the real AlphaRegrouper -- no grouping logic
        reimplemented here. Adapts in, calls the existing method,
        maps the adapted dicts back to the original TrialRecord
        objects on the way out (callers of 1.9 want Trial Records, not
        this module's internal adapter shape)."""
        query_filters.pop("final_decision", None)
        trials = self.query_api.query(**query_filters)
        adapted = [_to_retrospect_dict(r) for r in trials]
        by_trial_id = {r.trial_id: r for r in trials}

        if dimension == "region":
            grouped = self.regrouper.regroup_by_region(adapted)
        elif dimension == "sharpe_tier":
            grouped = self.regrouper.regroup_by_sharpe_tier(adapted)
        elif dimension == "operator":
            grouped = self.regrouper.regroup_by_operator(adapted)
        else:
            raise ValueError(
                f"unsupported dimension: {dimension!r} "
                f"(supported: 'region', 'sharpe_tier', 'operator')"
            )

        return {
            key: [by_trial_id[d["trial_id"]] for d in items]
            for key, items in grouped.items()
        }

    def region_health_summary(self, **query_filters: Any) -> Dict[str, Any]:
        """Delegates to the real AlphaRetrospect.analyze_region_performance
        + identify_degrading_alphas -- no trend/degradation math
        reimplemented here."""
        query_filters.pop("final_decision", None)
        trials = self.query_api.query(**query_filters)
        adapted = [_to_retrospect_dict(r) for r in trials]
        return {
            "region_performance": self.retrospect.analyze_region_performance(adapted),
            "degrading": self.retrospect.identify_degrading_alphas(adapted),
        }
