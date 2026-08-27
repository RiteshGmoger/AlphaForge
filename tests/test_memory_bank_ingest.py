#!/usr/bin/env python3
"""
Memory Bank Ingest API Tests
Acceptance gate for Module 1.2 (memory_bank/ingest_api.py), per the
roadmap brief: "push ~50 mixed pass/fail synthetic trials through with
no dropped writes; confirm each is independently retrievable by
trial_id."

Rewritten against the REAL Module 1.1 (storage/trial_record_storage.py)
-- previously this ran against memory_bank/mock_trial_store.py, before
1.1 had shipped. Field names, pnl_series shape, and patch behavior all
follow 1.1's real schema now; see ingest_api.py's module docstring for
the specific gaps that surfaced when rewiring.
"""

import os
import sys
import tempfile
import unittest

current_dir = os.path.dirname(os.path.abspath(__file__))
parent_dir = os.path.dirname(current_dir)
sys.path.insert(0, parent_dir)

from memory_bank.ingest_api import (
    FieldNotPatchableError,
    MemoryBankWriter,
    TrialNotFoundError,
    UnknownTrialFieldError,
)
from storage.trial_record_storage import TrialRecordStorage


def _synthetic_trial(i: int) -> dict:
    passed = i % 2 == 0  # deterministic ~50/50 mixed pass/fail
    return {
        "expression_text": f"ts_rank(close, {i})",
        "datasets_used": ["fundamental6"],
        "operators_used": ["ts_rank"],
        "region": ["USA", "EUR", "GLB", "IND"][i % 4],
        "universe": "TOP3000",
        "hypothesis_text": f"synthetic hypothesis #{i}",
        "metrics": {"sharpe": 1.5 if passed else -0.3, "turnover": 0.1},
        "pnl_series": {f"2026-01-{(j % 28) + 1:02d}": 0.001 * j for j in range(10)},
        "final_decision": "kept" if passed else "rejected",
    }


class TestMemoryBankIngestAcceptance(unittest.TestCase):
    def setUp(self):
        fd, self.db_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        os.remove(self.db_path)  # let TrialRecordStorage create it fresh
        self.storage = TrialRecordStorage(self.db_path)
        self.writer = MemoryBankWriter(storage=self.storage)

    def tearDown(self):
        self.storage.close()
        if os.path.exists(self.db_path):
            os.remove(self.db_path)

    def test_fifty_mixed_trials_no_dropped_writes(self):
        written = []
        for i in range(50):
            payload = _synthetic_trial(i)
            trial_id = self.writer.log_trial(payload)
            written.append((trial_id, payload))

        # No dropped writes: every trial_id unique...
        self.assertEqual(len({tid for tid, _ in written}), 50)
        # ...and every one independently retrievable, with the fields
        # that were actually sent coming back unchanged.
        for trial_id, payload in written:
            stored = self.storage.get_trial(trial_id)
            self.assertIsNotNone(stored)
            for key, value in payload.items():
                self.assertEqual(getattr(stored, key), value)
            # Pruning's reserved flags exist from day one.
            self.assertIsNone(stored.archived_at)
            self.assertIsNone(stored.retention_tier)

    def test_partial_create_then_patch_merges_without_clobbering(self):
        trial_id = self.writer.log_trial({"hypothesis_text": "h1"})
        self.writer.log_trial({"metrics": {"sharpe": 2.1}}, trial_id=trial_id)
        stored = self.storage.get_trial(trial_id)
        self.assertEqual(stored.hypothesis_text, "h1")       # untouched by patch
        self.assertEqual(stored.metrics, {"sharpe": 2.1})
        self.assertEqual(stored.expression_text, "")         # defaulted, not rejected

    def test_patch_on_unknown_trial_id_raises_instead_of_creating(self):
        with self.assertRaises(TrialNotFoundError):
            self.writer.log_trial({"hypothesis_text": "x"}, trial_id="does-not-exist")

    def test_unknown_field_raises_instead_of_silently_dropping(self):
        with self.assertRaises(UnknownTrialFieldError):
            self.writer.log_trial({"not_a_contract_field": 123})

    def test_old_mock_field_names_are_now_unknown_fields(self):
        # expression/datasets/operators/hypothesis (the mock's names)
        # aren't 1.1's real field names -- confirms callers get a loud,
        # actionable error instead of the payload silently going nowhere.
        with self.assertRaises(UnknownTrialFieldError):
            self.writer.log_trial({"expression": "rank(close)"})

    def test_patching_write_once_field_raises(self):
        trial_id = self.writer.log_trial({"expression_text": "rank(close)"})
        with self.assertRaises(FieldNotPatchableError):
            self.writer.log_trial({"expression_text": "rank(open)"}, trial_id=trial_id)
        # untouched by the rejected attempt
        self.assertEqual(self.storage.get_trial(trial_id).expression_text, "rank(close)")

    def test_pnl_series_must_be_a_dict_not_a_list(self):
        with self.assertRaises(ValueError):
            self.writer.log_trial({
                "expression_text": "rank(close)",
                "pnl_series": [0.1, 0.2, 0.3],
            })

    def test_critic_verdict_reasoning_lives_inside_the_verdict_dict(self):
        trial_id = self.writer.log_trial({
            "expression_text": "rank(close)",
            "critic_verdict": {"verdict": "pass", "reasoning": "looks fine"},
        })
        stored = self.storage.get_trial(trial_id)
        self.assertEqual(stored.critic_verdict, {"verdict": "pass", "reasoning": "looks fine"})

    def test_duplicate_trial_id_on_create_raises(self):
        trial_id = self.writer.log_trial({"trial_id": "fixed-id-1", "expression_text": "rank(close)"})
        with self.assertRaises(ValueError):
            self.writer.log_trial({"trial_id": "fixed-id-1", "expression_text": "rank(open)"})


if __name__ == "__main__":
    unittest.main(verbosity=2)
