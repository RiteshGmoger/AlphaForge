"""
tests/test_prompt_memory.py

Test-before-integration for Module 1.11 (Prompt Memory), per the
roadmap brief: "synthetic trials tagged with 3 prompt versions of
known differing win rates; confirm ranking matches."

Wired to the REAL Modules 1.1 and 1.3 (storage.trial_record_storage,
memory_bank.query_api) -- writes fixture trials directly via
storage.create_trial(), the same pattern
tests/test_memory_bank_query_api.py uses, since this module only needs
records to exist with a prompt_config_version + final_decision, not
how they got there.

Run with:
    cd generation_two
    python3 -m unittest tests.test_prompt_memory -v
"""

from __future__ import annotations

import os
import tempfile
import unittest

from memory_bank.prompt_memory import PromptMemory, _wilson_lower_bound
from memory_bank.query_api import MemoryBankQueryAPI
from storage.trial_record_storage import (
    TrialRecord,
    TrialRecordStorage,
    new_trial_id,
    utcnow_iso,
)


def _make_trial(prompt_config_version, final_decision, sharpe=1.0, region="USA", **overrides) -> TrialRecord:
    fields = dict(
        trial_id=new_trial_id(),
        created_at=utcnow_iso(),
        expression_text="rank(close)",
        region=region,
        metrics={"sharpe": sharpe},
        prompt_config_version=prompt_config_version,
        final_decision=final_decision,
    )
    fields.update(overrides)
    return TrialRecord(**fields)


class TestPromptMemory(unittest.TestCase):
    def setUp(self) -> None:
        fd, self.db_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        os.remove(self.db_path)  # let TrialRecordStorage create it fresh
        self.storage = TrialRecordStorage(self.db_path)
        self.query_api = MemoryBankQueryAPI(storage=self.storage)
        self.memory = PromptMemory(query_api=self.query_api)

    def tearDown(self) -> None:
        self.storage.close()
        if os.path.exists(self.db_path):
            os.remove(self.db_path)

    def _seed(self, version, wins, losses, pending=0, sharpe=1.0) -> None:
        for _ in range(wins):
            self.storage.create_trial(_make_trial(version, "kept", sharpe=sharpe))
        for _ in range(losses):
            self.storage.create_trial(_make_trial(version, "rejected", sharpe=-0.2))
        for _ in range(pending):
            self.storage.create_trial(_make_trial(version, None))

    # -- the module's own required scenario ------------------------------

    def test_three_prompt_versions_known_differing_win_rates_rank_correctly(self):
        self._seed("prompt-best", wins=18, losses=2)   # 90%
        self._seed("prompt-mid", wins=10, losses=10)    # 50%
        self._seed("prompt-worst", wins=2, losses=18)   # 10%

        ranked = self.memory.rank_prompts()
        self.assertEqual(
            [s.prompt_config_version for s in ranked],
            ["prompt-best", "prompt-mid", "prompt-worst"],
        )
        by_version = {s.prompt_config_version: s for s in ranked}
        self.assertAlmostEqual(by_version["prompt-best"].win_rate, 0.9)
        self.assertAlmostEqual(by_version["prompt-mid"].win_rate, 0.5)
        self.assertAlmostEqual(by_version["prompt-worst"].win_rate, 0.1)

    # -- Wilson-vs-raw-rate: the reason for decision #1 -------------------

    def test_small_lucky_sample_does_not_outrank_large_consistent_one(self):
        self._seed("lucky-one-shot", wins=1, losses=0)          # 100% raw, n=1
        self._seed("proven-track-record", wins=40, losses=10)   # 80% raw, n=50

        ranked = self.memory.rank_prompts()
        self.assertEqual(ranked[0].prompt_config_version, "proven-track-record")
        by_version = {s.prompt_config_version: s for s in ranked}
        # raw win_rate is still reported honestly even though it's not the sort key
        self.assertAlmostEqual(by_version["lucky-one-shot"].win_rate, 1.0)

    # -- pending trials -----------------------------------------------------

    def test_pending_trials_counted_separately_not_as_wins_or_losses(self):
        self._seed("has-pending", wins=3, losses=1, pending=6)
        stats = self.memory.rank_prompts()[0]
        self.assertEqual(stats.wins, 3)
        self.assertEqual(stats.losses, 1)
        self.assertEqual(stats.pending, 6)
        self.assertEqual(stats.total, 10)
        self.assertAlmostEqual(stats.win_rate, 0.75)

    def test_version_with_only_pending_trials_sorts_last_with_none_win_rate(self):
        self._seed("has-history", wins=5, losses=1)
        self._seed("brand-new", wins=0, losses=0, pending=4)

        ranked = self.memory.rank_prompts()
        self.assertEqual([s.prompt_config_version for s in ranked], ["has-history", "brand-new"])
        self.assertIsNone(ranked[1].win_rate)
        self.assertIsNone(ranked[1].wilson_lower_bound)

    # -- untagged trials ------------------------------------------------------

    def test_untagged_trials_excluded_from_ranking_but_counted_separately(self):
        self._seed("tagged", wins=2, losses=1)
        self.storage.create_trial(_make_trial(None, "kept"))
        self.storage.create_trial(_make_trial(None, "rejected"))

        ranked = self.memory.rank_prompts()
        self.assertEqual([s.prompt_config_version for s in ranked], ["tagged"])
        self.assertEqual(self.memory.untagged_trial_count(), 2)

    # -- min_samples ----------------------------------------------------------

    def test_min_samples_drops_thin_versions(self):
        self._seed("well-sampled", wins=8, losses=2)
        self._seed("barely-sampled", wins=1, losses=0)

        ranked = self.memory.rank_prompts(min_samples=5)
        self.assertEqual([s.prompt_config_version for s in ranked], ["well-sampled"])

    # -- best_prompt_config_version ---------------------------------------------

    def test_best_prompt_config_version(self):
        self._seed("prompt-best", wins=18, losses=2)
        self._seed("prompt-worst", wins=2, losses=18)
        self.assertEqual(self.memory.best_prompt_config_version(), "prompt-best")

    def test_best_prompt_config_version_none_when_nothing_qualifies(self):
        self._seed("only-pending", wins=0, losses=0, pending=5)
        self.assertIsNone(self.memory.best_prompt_config_version(min_samples=1))

    # -- filter pass-through to the real 1.3 -------------------------------------

    def test_query_filters_pass_through_to_1_3(self):
        self._seed("usa-prompt", wins=5, losses=0, sharpe=1.0)  # region defaults to USA
        for _ in range(5):
            self.storage.create_trial(_make_trial("eur-prompt", "kept", region="EUR"))

        usa_only = self.memory.rank_prompts(region="USA")
        self.assertEqual([s.prompt_config_version for s in usa_only], ["usa-prompt"])

    def test_final_decision_filter_is_blocked(self):
        with self.assertRaises(ValueError):
            self.memory.rank_prompts(final_decision="kept")

    # -- avg_sharpe_of_wins ------------------------------------------------------

    def test_avg_sharpe_of_wins_computed_from_winners_only(self):
        self.storage.create_trial(_make_trial("v1", "kept", sharpe=2.0))
        self.storage.create_trial(_make_trial("v1", "kept", sharpe=4.0))
        self.storage.create_trial(_make_trial("v1", "rejected", sharpe=-5.0))  # excluded: not a win

        stats = self.memory.rank_prompts()[0]
        self.assertAlmostEqual(stats.avg_sharpe_of_wins, 3.0)

    # -- empty store --------------------------------------------------------------

    def test_empty_store_returns_empty_ranking(self):
        self.assertEqual(self.memory.rank_prompts(), [])
        self.assertIsNone(self.memory.best_prompt_config_version())
        self.assertEqual(self.memory.untagged_trial_count(), 0)

    # -- the Wilson helper itself, directly ----------------------------------------

    def test_wilson_lower_bound_is_conservative_and_bounded(self):
        lb_small = _wilson_lower_bound(1, 1)    # 100% raw, n=1
        lb_large = _wilson_lower_bound(40, 50)  # 80% raw, n=50
        self.assertLess(lb_small, 1.0)
        self.assertGreater(lb_large, lb_small)
        self.assertGreaterEqual(lb_large, 0.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
