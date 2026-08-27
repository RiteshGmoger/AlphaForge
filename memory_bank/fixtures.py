"""
memory_bank/fixtures.py

Synthetic 50-trial fixture for testing module 1.3, built directly
against the REAL Module 1.1 schema (storage/trial_record_storage.py).

Rewritten -- the old version here built TrialRecord objects against a
hand-invented mock schema (a frozen dataclass, tuples for
lists, `expression`/`decision` field names, datetime objects for
created_at) that doesn't match what 1.1 actually shipped. Field names,
container types (list, not tuple), and created_at's string-not-datetime
shape all follow 1.1's real TrialRecord dataclass now.

Per the roadmap's own review, a single shared synthetic-trial fixture
generator (covering known-good / known-duplicate / known-overfit /
known-leakage / known-regime-dependent cases) is the long-term answer
instead of one generator per module. Until that exists, this one is
1.3's own -- it is NOT the same fixture 1.2's test file uses (that one
also generates its own 50 trials, independently seeded, against the
same real schema but not the same records). Point both at the shared
generator once it exists.
"""

from __future__ import annotations

import random
from datetime import datetime, timedelta, timezone
from typing import List, Optional

try:
    from storage.trial_record_storage import TrialRecord, new_trial_id
except ImportError:
    from ..storage.trial_record_storage import TrialRecord, new_trial_id

REGIONS = ("USA", "EUR", "ASI", "GLB", "IND")
UNIVERSES = ("TOP3000", "TOP1000", "TOP500", "TOP2500")
DATASETS = ("analyst14", "ai_equity_alpha", "fundamental6", "news12", "sentiment3")
OPERATORS = ("ts_rank", "rank", "ts_delta", "decay_linear", "group_neutralize")
FINAL_DECISIONS: tuple[Optional[str], ...] = ("kept", "rejected", "submitted", None)


def generate_fixture(n: int = 50, seed: int = 1234) -> List[TrialRecord]:
    """Deterministic (seeded) set of `n` synthetic TrialRecords, with a
    spread of regions/universes/datasets/operators/decisions and a few
    parent-lineage links, so every filter 1.3's query() supports has
    something real to match against."""
    rng = random.Random(seed)
    base_date = datetime(2026, 1, 1, tzinfo=timezone.utc)
    records: List[TrialRecord] = []

    for i in range(n):
        created_at = (
            base_date
            + timedelta(days=rng.randint(0, 200), seconds=rng.randint(0, 86399))
        ).isoformat()
        datasets = rng.sample(DATASETS, rng.randint(1, 2))
        operators = rng.sample(OPERATORS, rng.randint(1, 3))

        parent_ids: List[str] = []
        if records and rng.random() < 0.2:
            parent_ids = [rng.choice(records).trial_id]

        final_decision = rng.choice(FINAL_DECISIONS)
        critic_verdict = None
        defender_verdict = None
        if final_decision is not None:
            critic_verdict = {
                "verdict": rng.choice(["pass", "fail", "warn"]),
                "reasoning": "synthetic critic note",
            }
            if rng.random() < 0.7:
                defender_verdict = {
                    "probability_of_real": round(rng.uniform(0.0, 1.0), 3),
                    "reasoning": "synthetic defender note",
                }

        record = TrialRecord(
            trial_id=new_trial_id(),
            created_at=created_at,
            expression_text=f"{operators[0]}({datasets[0]}, {rng.randint(5, 60)})",
            datasets_used=datasets,
            operators_used=operators,
            region=rng.choice(REGIONS),
            universe=rng.choice(UNIVERSES),
            hypothesis_text=f"synthetic hypothesis #{i}",
            metrics={
                "sharpe": round(rng.uniform(-1.0, 3.0), 3),
                "fitness": round(rng.uniform(-1.0, 2.0), 3),
                "turnover": round(rng.uniform(0.0, 1.0), 3),
            },
            pnl_series={
                (base_date + timedelta(days=d)).strftime("%Y-%m-%d"): round(rng.uniform(-1, 1), 4)
                for d in range(5)
            },
            critic_verdict=critic_verdict,
            defender_verdict=defender_verdict,
            prompt_config_version=f"prompt-v{rng.randint(1, 3)}",
            final_decision=final_decision,
            parent_trial_ids=parent_ids,
            archived_at=None,
            retention_tier=None,
        )
        records.append(record)

    return records
