#!/usr/bin/env python3
"""
tests/test_memory_bank_intelligence_ledger.py

Acceptance tests for module 1.7 -- Dataset & Operator Intelligence
Ledger, per the roadmap brief: "100 synthetic trials with known field
usage; confirm survival rates match hand-calculation."

Deliberately does NOT reuse memory_bank.fixtures.generate_fixture --
that fixture is randomized (seeded, so reproducible, but not
hand-traceable). "Known field usage" means fully controlled, so the
expected numbers below were counted by hand from the construction and
hardcoded as the assertion targets, rather than recomputed through a
second pass of the same tallying logic the ledger itself uses (which
would risk a shared-bug false negative).

Populates a temp on-disk TrialRecordStorage directly via
storage.create_trial(), same as 1.3's own test suite -- 1.7 only needs
records that already exist, not how they got there.

Run with:
    cd generation_two
    python3 -m unittest tests.test_memory_bank_intelligence_ledger -v
"""

from __future__ import annotations

import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from typing import List, Optional

from memory_bank.intelligence_ledger import DatasetOperatorLedger
from memory_bank.query_api import MemoryBankQueryAPI
from storage.trial_record_storage import TrialRecord, TrialRecordStorage

D1, D2, D3, D4 = "fundamental6", "news12", "sentiment3", "analyst14"
O1, O2, O3 = "ts_rank", "rank", "ts_delta"
PEND_DS, PEND_OP = "only_pending_dataset", "only_pending_operator"

_BASE_DATE = datetime(2026, 1, 1, tzinfo=timezone.utc)


def _mk(i: int, datasets: List[str], operators: List[str], decision: Optional[str]) -> TrialRecord:
    return TrialRecord(
        trial_id=f"t{i:03d}",
        created_at=(_BASE_DATE + timedelta(minutes=i)).isoformat(),
        expression_text=f"expr_{i}",
        datasets_used=list(datasets),
        operators_used=list(operators),
        final_decision=decision,
    )


def _build_known_fixture() -> List[TrialRecord]:
    """
    100 trials in 10 deliberately-constructed groups of 10 (NOT
    randomized), so expected per-dataset/per-operator survival counts
    can be hand-computed. Group 7 is pending (final_decision=None) and
    must be entirely excluded from every tally below.

    Group  idx      datasets         operators        decision
    -----  -------  ---------------  ---------------  -----------
      1    000-009  [D1]             [O1]             kept
      2    010-019  [D1]             [O1]             rejected
      3    020-029  [D1, D2]         [O2]             kept
      4    030-039  [D2]             [O2]             rejected
      5    040-049  [D3]             [O1, O3]         submitted
      6    050-059  [D3]             [O3]             rejected
      7    060-069  [D4, PEND_DS]    [O2, PEND_OP]    None (pending)
      8    070-079  [D4]             [O2]             kept
      9    080-089  [D1, D3, D4]     [O1, O2, O3]     rejected
     10    090-099  []               []               kept

    Hand-computed expectations (decided trials only, i.e. excluding
    group 7's 10 pending trials -- 90 decided total):
      D1: 40 total (g1,g2,g3,g9) -> 20 survived, 20 died -> rate 0.5
      D2: 20 total (g3,g4)       -> 10 survived, 10 died -> rate 0.5
      D3: 30 total (g5,g6,g9)    -> 10 survived, 20 died -> rate 1/3
      D4: 20 total (g8,g9)       -> 10 survived, 10 died -> rate 0.5
      O1: 40 total (g1,g2,g5,g9) -> 20 survived, 20 died -> rate 0.5
      O2: 40 total (g3,g4,g8,g9) -> 20 survived, 20 died -> rate 0.5
      O3: 30 total (g5,g6,g9)    -> 10 survived, 20 died -> rate 1/3
      PEND_DS / PEND_OP appear only inside group 7 -> must be ABSENT
        from the scorecard entirely, not present with a 0/0 rate.
      Group 10 (empty datasets/operators, decided) contributes to
        trials_considered but to no per-item tally at all.
    """
    trials: List[TrialRecord] = []
    for i in range(0, 10):
        trials.append(_mk(i, [D1], [O1], "kept"))
    for i in range(10, 20):
        trials.append(_mk(i, [D1], [O1], "rejected"))
    for i in range(20, 30):
        trials.append(_mk(i, [D1, D2], [O2], "kept"))
    for i in range(30, 40):
        trials.append(_mk(i, [D2], [O2], "rejected"))
    for i in range(40, 50):
        trials.append(_mk(i, [D3], [O1, O3], "submitted"))
    for i in range(50, 60):
        trials.append(_mk(i, [D3], [O3], "rejected"))
    for i in range(60, 70):
        trials.append(_mk(i, [D4, PEND_DS], [O2, PEND_OP], None))
    for i in range(70, 80):
        trials.append(_mk(i, [D4], [O2], "kept"))
    for i in range(80, 90):
        trials.append(_mk(i, [D1, D3, D4], [O1, O2, O3], "rejected"))
    for i in range(90, 100):
        trials.append(_mk(i, [], [], "kept"))

    assert len(trials) == 100
    return trials


class TestDatasetOperatorLedger(unittest.TestCase):
    def setUp(self):
        fd, self.db_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        os.remove(self.db_path)  # let TrialRecordStorage create it fresh
        self.storage = TrialRecordStorage(self.db_path)
        for record in _build_known_fixture():
            self.storage.create_trial(record)

        self.query_api = MemoryBankQueryAPI(storage=self.storage)
        self.ledger = DatasetOperatorLedger(query_api=self.query_api)

    def tearDown(self):
        self.storage.close()
        if os.path.exists(self.db_path):
            os.remove(self.db_path)

    def test_trials_considered_and_excluded_counts(self):
        card = self.ledger.build_scorecard()
        self.assertEqual(card.trials_considered, 90)
        self.assertEqual(card.trials_excluded_pending, 10)
        self.assertTrue(card.generated_at)  # non-empty timestamp

    def test_dataset_survival_rates_match_hand_calculation(self):
        card = self.ledger.build_scorecard()
        expected = {
            "fundamental6": (40, 20, 20),
            "news12": (20, 10, 10),
            "sentiment3": (30, 10, 20),
            "analyst14": (20, 10, 10),
        }
        for name, (total, survived, died) in expected.items():
            score = card.datasets[name]
            self.assertEqual((score.total, score.survived, score.died), (total, survived, died))
            self.assertAlmostEqual(score.survival_rate, survived / total)

    def test_operator_survival_rates_match_hand_calculation(self):
        card = self.ledger.build_scorecard()
        expected = {
            "ts_rank": (40, 20, 20),
            "rank": (40, 20, 20),
            "ts_delta": (30, 10, 20),
        }
        for name, (total, survived, died) in expected.items():
            score = card.operators[name]
            self.assertEqual((score.total, score.survived, score.died), (total, survived, died))
            self.assertAlmostEqual(score.survival_rate, survived / total)

    def test_items_seen_only_in_pending_trials_are_absent_not_zero(self):
        card = self.ledger.build_scorecard()
        self.assertNotIn(PEND_DS, card.datasets)
        self.assertNotIn(PEND_OP, card.operators)

    def test_trials_with_no_datasets_or_operators_dont_error_or_pollute(self):
        # Group 10: decided, but datasets_used/operators_used are both
        # empty. Must not blow up, and must not add a stray "" key.
        card = self.ledger.build_scorecard()
        self.assertNotIn("", card.datasets)
        self.assertNotIn("", card.operators)

    def test_to_dict_matches_dataclass_values(self):
        card = self.ledger.build_scorecard()
        self.assertEqual(
            card.to_dict()["datasets"]["fundamental6"],
            {"total": 40, "survived": 20, "died": 20, "survival_rate": 0.5},
        )

    def test_include_archived_false_excludes_archived_trials(self):
        # t000 is one of group 1's "fundamental6" / "ts_rank" / kept
        # trials. Archive it and confirm it drops out of both the
        # relevant tallies and the considered count.
        self.storage.update_trial("t000", archived_at="2026-06-01T00:00:00+00:00")

        card = self.ledger.build_scorecard(include_archived=False)
        self.assertEqual(card.datasets["fundamental6"].total, 39)
        self.assertEqual(card.datasets["fundamental6"].survived, 19)
        self.assertEqual(card.operators["ts_rank"].total, 39)
        self.assertEqual(card.trials_considered, 89)

        card_with_archived = self.ledger.build_scorecard(include_archived=True)
        self.assertEqual(card_with_archived.datasets["fundamental6"].total, 40)

    def test_duplicate_item_within_one_trial_counts_once(self):
        trial_id = "dup-trial-1"
        self.storage.create_trial(
            TrialRecord(
                trial_id=trial_id,
                created_at=(_BASE_DATE + timedelta(days=1)).isoformat(),
                expression_text="rank(close) + rank(open)",
                datasets_used=["fundamental6", "fundamental6"],
                operators_used=["rank", "rank", "rank"],
                final_decision="kept",
            )
        )
        card = self.ledger.build_scorecard()
        # was 40 total for fundamental6 / 40 for rank before this trial
        self.assertEqual(card.datasets["fundamental6"].total, 41)
        self.assertEqual(card.operators["rank"].total, 41)

    def test_read_only_no_write_methods_exposed(self):
        write_like = {"add", "insert", "save", "write", "put", "update", "delete", "remove", "create"}
        public_methods = {name for name in dir(DatasetOperatorLedger) if not name.startswith("_")}
        self.assertFalse(public_methods & write_like)


if __name__ == "__main__":
    unittest.main(verbosity=2)
