"""
memory_bank/pruning_engine.py

Module 1.4 -- Memory Bank Pruning / Archiving Policy Engine.

Responsibility: periodically archive old, low-value Trial Records per
a caller-supplied retention policy, without ever changing the DSR/PBO
trial count -- archiving changes visibility/tier, not row count.

Must NOT do (per module spec): never hard-delete a record. Doesn't
invent retention values itself -- every age/decision/value threshold
lives in the RetentionPolicy the caller passes in; this module only
evaluates and applies it.

WIRED DIRECTLY TO THE REAL 1.2 (memory_bank/ingest_api.py --
MemoryBankWriter) AND 1.3 (memory_bank/query_api.py --
MemoryBankQueryAPI), not against mocked Protocol stand-ins. An earlier
draft of this module was written against `MemoryBankReader` /
`MemoryBankWriter` Protocols and a narrow `TrialRecordView` because,
in that session, 1.1-1.3 weren't visible anywhere in the repo. They
now are -- both already exist and were tested end-to-end together
earlier in this session -- so there's nothing left to mock. Two
things that draft treated as open questions turn out to already be
settled by the real modules:

1. No patch-path gap to route around. That draft assumed archived_at
   and retention_tier might need special-casing to become writable.
   They don't -- 1.1's real UPDATABLE_FIELDS
   (storage/trial_record_storage.py) already includes both, and 1.2's
   real MemoryBankWriter.log_trial(trial_id=..., payload=...) already
   accepts them as a normal patch. This module calls that directly;
   no new write path was needed.
2. No need for a narrow TrialRecordView. That draft invented one
   (trial_id/created_at/final_decision/archived_at/retention_tier
   only) specifically so value-based rules could go through an
   `extra_predicate` rather than guessing at real metric field names.
   The real TrialRecord (storage/trial_record_storage.py) already
   carries the full `metrics` dict, so `extra_predicate` below can
   just read `record.metrics` directly -- the predicate hook is kept
   anyway (see RetentionRule) since it's still the right way to let a
   caller's policy reference whatever fields it wants without this
   module hardcoding assumptions about which metric names matter.

One real gap, inherited rather than introduced here: 1.3's query()
has no server-side filtering/pushdown (see query_api.py's own module
docstring, gap #1) -- it materializes every Trial Record up front via
repeated get_trial() calls. This module's run() calls query() with no
filters to get "the full store," which is exactly what the module
spec asks for, but it means run()'s cost is O(total trials) every
call. Fine at the scale tested here; worth flagging if the store gets
very large before 1.3 grows a cheaper enumeration path.

Upstream / Downstream (per roadmap): 1.1, 1.2, 1.3 / Dashboard,
Lessons-Learned Ledger (1.9).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Sequence

try:
    from memory_bank.ingest_api import MemoryBankWriter
except ImportError:
    from .ingest_api import MemoryBankWriter
try:
    from memory_bank.query_api import MemoryBankQueryAPI
except ImportError:
    from .query_api import MemoryBankQueryAPI
try:
    from storage.trial_record_storage import TrialRecord
except ImportError:
    from ..storage.trial_record_storage import TrialRecord


def _parse_created_at(value: str) -> datetime:
    """created_at is 1.1's utcnow_iso() string. datetime.fromisoformat
    round-trips it exactly; the naive-datetime fallback below is
    defensive only, in case a record's created_at was ever written by
    something outside this codebase's own utcnow_iso()."""
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


@dataclass(frozen=True)
class RetentionRule:
    """One ordered condition in a RetentionPolicy.

    All supplied conditions are ANDed together. Leave a condition as
    None to mean "don't filter on this." The first rule in
    RetentionPolicy.rules whose conditions all hold wins -- order
    matters, put more specific/aggressive rules first.

    extra_predicate receives the real TrialRecord (full metrics,
    pnl_series, verdicts, everything 1.1 stores) so a policy can key
    off anything it needs -- e.g. `lambda r: r.metrics.get("sharpe",
    0) < 0` -- without this module needing to know which metric names
    matter.
    """

    tier: str
    min_age_days: Optional[float] = None
    final_decisions: Optional[Sequence[Optional[str]]] = None
    extra_predicate: Optional[Callable[[TrialRecord], bool]] = None

    def matches(self, record: TrialRecord, age_days: float) -> bool:
        if self.min_age_days is not None and age_days < self.min_age_days:
            return False
        if self.final_decisions is not None and record.final_decision not in self.final_decisions:
            return False
        if self.extra_predicate is not None and not self.extra_predicate(record):
            return False
        return True


@dataclass(frozen=True)
class RetentionPolicy:
    """Ordered set of RetentionRules plus the tier label a record gets
    when nothing matches. This module invents no thresholds -- every
    age/decision/value condition here is the caller's choice."""

    rules: Sequence[RetentionRule]
    active_tier: str = "active"

    def resolve_tier(self, record: TrialRecord, age_days: float) -> str:
        for rule in self.rules:
            if rule.matches(record, age_days):
                return rule.tier
        return self.active_tier


@dataclass
class PruningRunResult:
    """Summary of one PruningEngine.run() call. This is 1.4 reporting
    on its own pass -- not the kind of downstream analytics 1.3 is
    barred from doing."""

    evaluated: int
    changed: int
    tier_counts: Dict[str, int]
    changed_trial_ids: List[str] = field(default_factory=list)


class PruningEngine:
    """
    Reads every Trial Record through the real 1.3 (MemoryBankQueryAPI),
    evaluates each against a RetentionPolicy, and writes only
    archived_at / retention_tier back through the real 1.2
    (MemoryBankWriter's patch path) -- and only when a record's
    resolved tier actually changes from its current one. Never
    deletes: the trial count read back through 1.3 is identical before
    and after every run() call.

    Args:
        query_api: the real MemoryBankQueryAPI (1.3) to read through.
        writer: the real MemoryBankWriter (1.2) to write through.
            Must point at the same underlying store as query_api.
        policy: the RetentionPolicy to evaluate every trial against.
    """

    def __init__(
        self,
        query_api: MemoryBankQueryAPI,
        writer: MemoryBankWriter,
        policy: RetentionPolicy,
    ):
        self.query_api = query_api
        self.writer = writer
        self.policy = policy

    def run(self, now: Optional[datetime] = None) -> PruningRunResult:
        """Evaluate every trial and apply any tier changes.

        Idempotent: calling run() again immediately after, with the
        same `now` and the same policy, changes nothing (every record
        already matches its resolved tier).

        Resurrection is intentional, not a bug: because tier is
        recomputed from scratch on every call rather than only ever
        tightening, loosening the policy between calls (or moving
        `now` backward, e.g. in a re-run) can move a record back
        toward `policy.active_tier` -- archived_at and retention_tier
        are cleared (set to None) in that case. If a project wants
        archiving to be strictly one-way regardless of later policy
        edits, that's a single added branch here; this module doesn't
        assume that's the desired behavior on its own.
        """
        now_dt = now or datetime.now(timezone.utc)
        if now_dt.tzinfo is None:
            now_dt = now_dt.replace(tzinfo=timezone.utc)

        records = self.query_api.query()  # the full store, per module spec

        changed = 0
        changed_ids: List[str] = []
        tier_counts: Dict[str, int] = {}

        for record in records:
            age_days = (now_dt - _parse_created_at(record.created_at)).total_seconds() / 86400.0
            new_tier = self.policy.resolve_tier(record, age_days)
            current_tier = (
                record.retention_tier if record.retention_tier is not None else self.policy.active_tier
            )

            tier_counts[new_tier] = tier_counts.get(new_tier, 0) + 1

            if new_tier == current_tier:
                continue  # no-op: don't write when nothing actually changed

            payload: Dict[str, Any] = {}
            if new_tier == self.policy.active_tier:
                # resurrection: fully clear both flags
                payload["archived_at"] = None
                payload["retention_tier"] = None
            elif current_tier == self.policy.active_tier:
                # first time this record leaves the active tier
                payload["archived_at"] = now_dt.isoformat()
                payload["retention_tier"] = new_tier
            else:
                # moving between two non-active tiers (e.g. cold -> archived):
                # keep the original archived_at, only the tier label changes
                payload["retention_tier"] = new_tier

            self.writer.log_trial(payload, trial_id=record.trial_id)
            changed += 1
            changed_ids.append(record.trial_id)

        return PruningRunResult(
            evaluated=len(records),
            changed=changed,
            tier_counts=tier_counts,
            changed_trial_ids=changed_ids,
        )
