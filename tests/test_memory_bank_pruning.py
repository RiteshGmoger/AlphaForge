"""
tests/test_memory_bank_pruning.py

Acceptance tests for module 1.4 -- Memory Bank Pruning / Archiving
Policy Engine.

Run against the REAL 1.1 (storage/trial_record_storage.py), 1.2
(memory_bank/ingest_api.py), and 1.3 (memory_bank/query_api.py) --
not mocks. The module spec's own acceptance gate is: run against a
synthetic aged dataset; confirm DSR trial-count queries return
identical totals before and after archiving. That's
test_trial_count_invariant_before_and_after_archiving below; the rest
cover the behavior needed to trust that invariant isn't holding
vacuously (idempotency, no-op writes, resurrection, value-based
rules).

Run with:
    cd generation_two
    python3 -m unittest tests.test_memory_bank_pruning -v
"""

from __future__ import annotations

import os
import random
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

from memory_bank.ingest_api import MemoryBankWriter
from memory_bank.pruning_engine import PruningEngine, RetentionPolicy, RetentionRule
from memory_bank.query_api import MemoryBankQueryAPI
from storage.trial_record_storage import TrialRecord, TrialRecordStorage, new_trial_id

NOW = datetime(2026, 8, 7, tzinfo=timezone.utc)
FINAL_DECISIONS = ("kept", "rejected", "submitted", None)


def _synthetic_aged_dataset(n: int = 150, seed: int = 99) -> list[TrialRecord]:
    """n trials spread over 0-400 days old, with a mix of final
    decisions (including still-pending / None), so every RetentionRule
    condition in the tests below has something real to match."""
    rng = random.Random(seed)
    records = []
    for i in range(n):
        age_days = rng.uniform(0, 400)
        created_at = (NOW - timedelta(days=age_days)).isoformat()
        records.append(
            TrialRecord(
                trial_id=new_trial_id(),
                created_at=created_at,
                expression_text=f"ts_rank(close, {i})",
                metrics={"sharpe": round(rng.uniform(-1.5, 2.5), 3)},
                final_decision=rng.choice(FINAL_DECISIONS),
            )
        )
    return records


class TestPruningEngine(unittest.TestCase):
    def setUp(self):
        fd, self.db_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        os.remove(self.db_path)
        self.storage = TrialRecordStorage(self.db_path)
        self.writer = MemoryBankWriter(storage=self.storage)
        self.query_api = MemoryBankQueryAPI(storage=self.storage)

        self.dataset = _synthetic_aged_dataset(n=150)
        for record in self.dataset:
            self.storage.create_trial(record)

        self.policy = RetentionPolicy(
            rules=[
                RetentionRule(tier="archived", min_age_days=180),
                RetentionRule(tier="cold", min_age_days=30, final_decisions=["rejected"]),
            ],
            active_tier="active",
        )
        self.engine = PruningEngine(self.query_api, self.writer, self.policy)

    def tearDown(self):
        self.storage.close()
        if os.path.exists(self.db_path):
            os.remove(self.db_path)

    # -- the module's own acceptance gate --------------------------------
    def test_trial_count_invariant_before_and_after_archiving(self):
        before = len(self.query_api.query())
        self.assertEqual(before, 150)

        result = self.engine.run(now=NOW)
        self.assertGreater(result.changed, 0)  # not a vacuous pass

        after = len(self.query_api.query())
        self.assertEqual(after, before)

    # -- correctness of the tiering itself --------------------------------
    def test_rules_applied_correctly_per_record(self):
        self.engine.run(now=NOW)

        for original in self.dataset:
            age_days = (NOW - datetime.fromisoformat(original.created_at)).total_seconds() / 86400.0
            stored = self.query_api.get_by_id(original.trial_id)

            if age_days >= 180:
                self.assertEqual(stored.retention_tier, "archived")
                self.assertIsNotNone(stored.archived_at)
            elif age_days >= 30 and original.final_decision == "rejected":
                self.assertEqual(stored.retention_tier, "cold")
                self.assertIsNotNone(stored.archived_at)
            else:
                self.assertIsNone(stored.retention_tier)
                self.assertIsNone(stored.archived_at)

    def test_archived_records_stay_independently_retrievable(self):
        self.engine.run(now=NOW)
        archived_ids = [r.trial_id for r in self.dataset
                         if (NOW - datetime.fromisoformat(r.created_at)).days >= 180]
        self.assertTrue(archived_ids)
        for trial_id in archived_ids:
            self.assertIsNotNone(self.query_api.get_by_id(trial_id))

    # -- no wasted writes --------------------------------------------------
    def test_only_writes_when_tier_actually_changes(self):
        write_calls = {"n": 0}
        original_update = self.storage.update_trial

        def counting_update(trial_id, **fields):
            write_calls["n"] += 1
            return original_update(trial_id, **fields)

        self.storage.update_trial = counting_update
        result = self.engine.run(now=NOW)
        self.assertEqual(write_calls["n"], result.changed)
        self.assertLess(result.changed, result.evaluated)  # some records stay active untouched

    def test_idempotent_second_run_changes_nothing(self):
        self.engine.run(now=NOW)
        second = self.engine.run(now=NOW)
        self.assertEqual(second.changed, 0)
        self.assertEqual(second.evaluated, 150)

    # -- moving between two non-active tiers preserves archived_at -----------
    def test_moving_between_non_active_tiers_preserves_original_archived_at(self):
        # A record that's "cold" today (30-180 days, rejected) should
        # keep its original archived_at once it later crosses into
        # "archived" (>=180 days) -- only the tier label should change.
        target = TrialRecord(
            trial_id=new_trial_id(),
            created_at=(NOW - timedelta(days=60)).isoformat(),
            expression_text="rank(volume)",
            final_decision="rejected",
        )
        self.storage.create_trial(target)

        self.engine.run(now=NOW)
        first_pass = self.query_api.get_by_id(target.trial_id)
        self.assertEqual(first_pass.retention_tier, "cold")
        first_archived_at = first_pass.archived_at
        self.assertIsNotNone(first_archived_at)

        later = NOW + timedelta(days=200)  # now 260 days old -> crosses into "archived"
        self.engine.run(now=later)
        second_pass = self.query_api.get_by_id(target.trial_id)
        self.assertEqual(second_pass.retention_tier, "archived")
        self.assertEqual(second_pass.archived_at, first_archived_at)  # unchanged

    # -- resurrection is a real, tested design choice ------------------------
    def test_policy_change_can_resurrect_a_trial(self):
        self.engine.run(now=NOW)
        archived = next(
            r for r in self.dataset
            if (NOW - datetime.fromisoformat(r.created_at)).days >= 180
        )
        self.assertEqual(self.query_api.get_by_id(archived.trial_id).retention_tier, "archived")

        looser_policy = RetentionPolicy(
            rules=[RetentionRule(tier="archived", min_age_days=999)],
            active_tier="active",
        )
        looser_engine = PruningEngine(self.query_api, self.writer, looser_policy)
        looser_engine.run(now=NOW)

        resurrected = self.query_api.get_by_id(archived.trial_id)
        self.assertIsNone(resurrected.retention_tier)
        self.assertIsNone(resurrected.archived_at)

    # -- value-based rules, using the real full TrialRecord -------------------
    def test_extra_predicate_can_use_real_metrics_field(self):
        low_sharpe_policy = RetentionPolicy(
            rules=[
                RetentionRule(
                    tier="low_quality",
                    extra_predicate=lambda r: r.metrics.get("sharpe", 0) < 0,
                ),
            ],
            active_tier="active",
        )
        engine = PruningEngine(self.query_api, self.writer, low_sharpe_policy)
        result = engine.run(now=NOW)

        for original in self.dataset:
            stored = self.query_api.get_by_id(original.trial_id)
            if original.metrics.get("sharpe", 0) < 0:
                self.assertEqual(stored.retention_tier, "low_quality")
            else:
                self.assertIsNone(stored.retention_tier)
        self.assertGreater(result.changed, 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
