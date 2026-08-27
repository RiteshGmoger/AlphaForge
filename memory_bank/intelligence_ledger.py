"""
memory_bank/intelligence_ledger.py

Module 1.7 -- Dataset & Operator Intelligence Ledger.

Responsibility: a running scorecard of which datasets/operators appear
in surviving vs. dying alphas, built from Trial Record history. Turns
the static field/operator caches in constants/ and data_fetcher/ into
something that learns from actual outcomes.

Read-only intelligence: this module tallies and reports; it never
generates alphas, suggests expressions, or writes anything back to the
Trial Record store. It reads exclusively through 1.3
(memory_bank/query_api.py) -- never imports storage/trial_record_storage.py
directly. "Independent build: Yes, once 1.3 exists" in the roadmap
means exactly that: this module's only real dependency is
MemoryBankQueryAPI's public surface, not 1.1's internals.

Four scope/design decisions made here, flagged rather than guessed
past silently:

1. "Fields" (brief) vs. datasets_used (real schema). The brief's
   Inputs/Outputs line says "fields used"; the title says "Dataset &
   Operator." The real Trial Record (1.1) only persists dataset-level
   granularity in datasets_used (e.g. "fundamental6") -- there's no
   column for the individual data-field IDs (e.g. "close", "volume")
   a trial's expression_text actually references. This ledger tracks
   exactly what 1.1 persists and 1.3 exposes: datasets_used and
   operators_used. True field-level granularity would mean parsing
   expression_text against a known field vocabulary -- a fuzzier,
   separate extraction problem, out of scope here.
2. data_fetcher/ is named as an upstream in the roadmap, but the
   Inputs -> Outputs line scopes actual inputs to "Trial Records via
   1.3" only, and this module has no dependency on data_fetcher/'s
   source. So a dataset or operator name that's a typo, or long
   deprecated in data_fetcher's real catalog, still gets tallied here
   exactly as it appears in Trial Records -- nothing here validates
   against what datasets/operators actually exist. Flagged in case the
   real intent was to cross-check against data_fetcher's catalog
   rather than just tally raw strings out of the Trial Record.
3. Survived vs. died. final_decision == "kept" or "submitted" both
   count as survived (both mean the alpha cleared vetting; the brief
   asks for a binary survive/die split, not a three-way one).
   final_decision == "rejected" counts as died. final_decision is None
   (pending, no decision yet) is excluded from both the numerator and
   denominator -- a trial with no completed outcome isn't yet evidence
   for or against anything. A dataset/operator that has so far only
   ever appeared in still-pending trials simply doesn't appear in the
   scorecard yet, rather than showing up with a misleading 0/0 rate.
4. A trial that lists the same dataset (or operator) twice in its own
   datasets_used/operators_used is counted once for that trial, not
   twice -- the tally is "how many decided trials this item appeared
   in," and a duplicate within one trial's own list is a data-quality
   quirk, not two trials.

Upstream / Downstream (per roadmap): data_fetcher/ (metadata -- not
actually touched, see note 2 above), 1.3 / Planner (2.14),
Region/Universe Advisor (4.3).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, Optional

from .query_api import MemoryBankQueryAPI

# Both terminal outcomes that count as "survived." Kept separately
# from an implicit "everything else is died" so the definition is
# visible in one place -- see module docstring, gap #3.
SURVIVED_DECISIONS = frozenset({"kept", "submitted"})
DIED_DECISIONS = frozenset({"rejected"})


@dataclass
class ItemScore:
    """Survival stats for one dataset id or operator name, tallied
    only over trials with a completed final_decision."""

    name: str
    total: int = 0
    survived: int = 0
    died: int = 0

    @property
    def survival_rate(self) -> Optional[float]:
        """survived / total, or None if total is 0. In practice an
        ItemScore only exists in a Scorecard once it has at least one
        decided appearance (see build_scorecard), so total == 0 isn't
        reachable through normal use -- this is a guard, not a
        documented possibility."""
        if self.total == 0:
            return None
        return self.survived / self.total

    def _record(self, survived: bool) -> None:
        """Internal -- called once per decided trial this item
        appeared in. Not part of the read-only public surface."""
        self.total += 1
        if survived:
            self.survived += 1
        else:
            self.died += 1

    def to_dict(self) -> Dict[str, Any]:
        return {
            "total": self.total,
            "survived": self.survived,
            "died": self.died,
            "survival_rate": self.survival_rate,
        }


@dataclass
class ScopeScore:
    """Survival statistics for one region/universe scope."""

    region: str
    universe: str
    total: int = 0
    survived: int = 0
    died: int = 0

    @property
    def survival_rate(self) -> Optional[float]:
        if self.total == 0:
            return None
        return self.survived / self.total

    def _record(self, survived: bool) -> None:
        self.total += 1
        if survived:
            self.survived += 1
        else:
            self.died += 1

    def to_dict(self) -> Dict[str, Any]:
        return {
            "region": self.region,
            "universe": self.universe,
            "total": self.total,
            "survived": self.survived,
            "died": self.died,
            "survival_rate": self.survival_rate,
        }


@dataclass
class Scorecard:
    """One snapshot of the ledger. Each call to build_scorecard()
    returns a fresh one; nothing in this module mutates a Scorecard
    after returning it, though the object itself isn't frozen."""

    generated_at: str
    trials_considered: int          # decided trials the tallies are built from
    trials_excluded_pending: int    # trials skipped -- final_decision is None
    datasets: Dict[str, ItemScore] = field(default_factory=dict)
    operators: Dict[str, ItemScore] = field(default_factory=dict)
    scopes: Dict[str, ScopeScore] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        """Plain-dict form for downstream consumers (e.g. embedding
        into a Planner prompt) that don't want to import this module's
        dataclasses."""
        return {
            "generated_at": self.generated_at,
            "trials_considered": self.trials_considered,
            "trials_excluded_pending": self.trials_excluded_pending,
            "datasets": {name: s.to_dict() for name, s in self.datasets.items()},
            "operators": {name: s.to_dict() for name, s in self.operators.items()},
            "scopes": {name: s.to_dict() for name, s in self.scopes.items()},
        }


class DatasetOperatorLedger:
    """Read-only scorecard builder over 1.3's query API.

    Args:
        query_api: MemoryBankQueryAPI (1.3) to read through. If not
            given, a fresh one is opened at db_path -- mirrors 1.2's
            and 1.3's own constructor shape so all three can point at
            the same store with the same call pattern.
        db_path: Only used when `query_api` isn't given. Passed
            straight through to MemoryBankQueryAPI's own constructor --
            this module never opens a TrialRecordStorage itself.
    """

    def __init__(
        self,
        query_api: Optional[MemoryBankQueryAPI] = None,
        db_path: str = "generation_two_memory_bank.db",
    ):
        self.query_api = query_api if query_api is not None else MemoryBankQueryAPI(db_path=db_path)

    def build_scorecard(self, include_archived: bool = True) -> Scorecard:
        """Pull every Trial Record via 1.3 and tally dataset/operator
        survival over the ones with a completed final_decision.

        Args:
            include_archived: passed straight through to 1.3's
                query(include_archived=...). Archived trials still
                count as completed history by default -- archiving is
                about the active research pool, not about erasing what
                already happened.
        """
        datasets: Dict[str, ItemScore] = {}
        operators: Dict[str, ItemScore] = {}
        scopes: Dict[str, ScopeScore] = {}
        considered = 0
        excluded_pending = 0

        for record in self.query_api.query(include_archived=include_archived):
            if record.final_decision is None:
                excluded_pending += 1
                continue
            considered += 1

            # final_decision is validated to one of "kept" / "rejected"
            # / "submitted" by 1.1 at write time, so "not survived"
            # here is equivalent to "rejected" (DIED_DECISIONS) in
            # every reachable case.
            survived = record.final_decision in SURVIVED_DECISIONS

            if record.region and record.universe:
                scope_key = f"{record.region}/{record.universe}"
                scopes.setdefault(
                    scope_key,
                    ScopeScore(region=record.region, universe=record.universe),
                )._record(survived)

            for name in set(record.datasets_used):  # dedupe -- see docstring, gap #4
                datasets.setdefault(name, ItemScore(name=name))._record(survived)
            for name in set(record.operators_used):
                operators.setdefault(name, ItemScore(name=name))._record(survived)

        return Scorecard(
            generated_at=datetime.now(timezone.utc).isoformat(),
            trials_considered=considered,
            trials_excluded_pending=excluded_pending,
            datasets=datasets,
            operators=operators,
            scopes=scopes,
        )
