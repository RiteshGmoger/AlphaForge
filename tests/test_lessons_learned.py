"""
tests/test_lessons_learned.py

Test-before-integration for Module 1.9 (Lessons-Learned Ledger), per
the roadmap brief: "plant one deliberate recurring pattern in
synthetic data; confirm the ledger surfaces it."

Builds its own small, private fixture set (the _trial helper below)
with known causes to assert against, the same reasoning 1.10's own
test file gives for not reusing memory_bank/fixtures.py's randomized
generator. Populates a temp on-disk TrialRecordStorage directly via
storage.create_trial() -- 1.9 only needs records to already exist, the
same pattern 1.3's and 1.10's own test files use.

Run with:
    cd generation_two
    python3 -m unittest tests.test_lessons_learned -v
"""

from __future__ import annotations

import os
import tempfile
import unittest

from memory_bank.lessons_learned import (
    LessonsLearnedLedger,
    LessonPattern,
    _to_retrospect_dict,
)
from memory_bank.mistake_tracker import TAXONOMY, FailureCategory
from memory_bank.query_api import MemoryBankQueryAPI
from storage.trial_record_storage import TrialRecord, TrialRecordStorage, new_trial_id, utcnow_iso


def _trial(*, final_decision=None, operators_used=None, datasets_used=None,
           region=None, universe=None, metrics=None, critic_verdict=None,
           defender_verdict=None, expression_text="rank(close)") -> TrialRecord:
    return TrialRecord(
        trial_id=new_trial_id(),
        created_at=utcnow_iso(),
        expression_text=expression_text,
        operators_used=operators_used or [],
        datasets_used=datasets_used or [],
        region=region,
        universe=universe,
        metrics=metrics or {},
        critic_verdict=critic_verdict,
        defender_verdict=defender_verdict,
        final_decision=final_decision,
    )


class TestAdapter(unittest.TestCase):
    """Unit tests for _to_retrospect_dict -- the piece that fixes the
    exact silent-corruption risk 0.2 flagged (naive pass-through
    reading every metric/success as its default)."""

    def test_kept_trial_maps_to_success_true(self):
        record = _trial(final_decision="kept", metrics={"sharpe": 1.8, "fitness": 1.2})
        adapted = _to_retrospect_dict(record)
        self.assertTrue(adapted["success"])
        self.assertEqual(adapted["sharpe"], 1.8)
        self.assertEqual(adapted["fitness"], 1.2)

    def test_submitted_trial_also_maps_to_success_true(self):
        record = _trial(final_decision="submitted")
        self.assertTrue(_to_retrospect_dict(record)["success"])

    def test_rejected_trial_maps_to_success_false(self):
        record = _trial(final_decision="rejected")
        self.assertFalse(_to_retrospect_dict(record)["success"])

    def test_pending_trial_maps_to_success_false_not_a_crash(self):
        record = _trial(final_decision=None)
        self.assertFalse(_to_retrospect_dict(record)["success"])

    def test_template_maps_from_expression_text(self):
        record = _trial(expression_text="ts_rank(analyst14, 20)")
        self.assertEqual(_to_retrospect_dict(record)["template"], "ts_rank(analyst14, 20)")

    def test_timestamp_is_epoch_float_not_iso_string(self):
        record = _trial()
        timestamp = _to_retrospect_dict(record)["timestamp"]
        self.assertIsInstance(timestamp, float)
        self.assertGreater(timestamp, 0.0)

    def test_missing_metrics_default_to_zero_not_crash(self):
        record = _trial(metrics={})
        adapted = _to_retrospect_dict(record)
        self.assertEqual(adapted["sharpe"], 0.0)
        self.assertEqual(adapted["fitness"], 0.0)
        self.assertEqual(adapted["returns"], 0.0)

    def test_margin_is_absent_not_fabricated(self):
        adapted = _to_retrospect_dict(_trial())
        self.assertNotIn("margin", adapted)


class TestExtractFailurePatterns(unittest.TestCase):
    """The required acceptance gate: plant one deliberate recurring
    pattern, confirm the ledger surfaces it."""

    def setUp(self):
        fd, self.db_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        os.remove(self.db_path)
        self.storage = TrialRecordStorage(self.db_path)
        self.query_api = MemoryBankQueryAPI(storage=self.storage)
        self.ledger = LessonsLearnedLedger(query_api=self.query_api)

    def tearDown(self):
        self.storage.close()
        if os.path.exists(self.db_path):
            os.remove(self.db_path)

    def _seed(self, records):
        for r in records:
            self.storage.create_trial(r)

    def test_planted_recurring_overfit_pattern_is_surfaced(self):
        # -- the deliberate recurring pattern: 6 of 8 ts_rank rejections
        # are overfit-shaped (high PBO + overfit keywords), 2 are an
        # unrelated cause. 1.10's real classify_trial (not a mock) does
        # the categorization here.
        overfit_rejections = [
            _trial(
                final_decision="rejected",
                operators_used=["ts_rank"],
                defender_verdict={"pbo": 0.7 + 0.02 * i, "reasoning": "Overfit to the sample window; curve-fit to noise."},
            )
            for i in range(6)
        ]
        other_rejections = [
            _trial(
                final_decision="rejected",
                operators_used=["ts_rank"],
                critic_verdict={"verdict": "fail", "reasoning": "Turnover too low to be cost-effective."},
            )
            for _ in range(2)
        ]
        # noise: unrelated operator, shouldn't pollute the ts_rank pattern
        noise = [
            _trial(final_decision="rejected", operators_used=["decay_linear"],
                   critic_verdict={"verdict": "fail", "reasoning": "Redundant with existing fleet alpha."})
            for _ in range(2)
        ]
        # a couple of healthy ts_rank trials, so trial_total > dead_total
        kept = [
            _trial(final_decision="kept", operators_used=["ts_rank"], metrics={"sharpe": 1.6})
            for _ in range(3)
        ]

        self._seed(overfit_rejections + other_rejections + noise + kept)

        patterns = self.ledger.extract_failure_patterns(dimensions=("operator",))
        ts_rank_patterns = [p for p in patterns if p.value == "ts_rank"]

        self.assertEqual(len(ts_rank_patterns), 1, "expected exactly one surfaced pattern for ts_rank")
        pattern = ts_rank_patterns[0]

        self.assertIsInstance(pattern, LessonPattern)
        self.assertEqual(pattern.dimension, "operator")
        self.assertEqual(pattern.category, FailureCategory.OVERFIT)
        self.assertEqual(pattern.occurrences, 6)
        self.assertEqual(pattern.dead_total, 8)
        self.assertEqual(pattern.trial_total, 11)  # 6 overfit + 2 other rejections + 3 kept, all using ts_rank
        self.assertAlmostEqual(pattern.confidence, 6 / 8)
        self.assertIn("ts_rank", pattern.statement)
        self.assertIn(FailureCategory.OVERFIT, pattern.statement)
        self.assertEqual(len(pattern.example_trial_ids), 3)  # capped example list

    def test_pattern_below_min_support_is_not_surfaced(self):
        # Only 2 rejections total for this operator -- below the
        # default min_support of 3, even though both are overfit.
        flukes = [
            _trial(final_decision="rejected", operators_used=["rare_op"],
                   defender_verdict={"pbo": 0.9, "reasoning": "Overfit to noise."})
            for _ in range(2)
        ]
        self._seed(flukes)
        patterns = self.ledger.extract_failure_patterns(dimensions=("operator",))
        self.assertEqual([p for p in patterns if p.value == "rare_op"], [])

    def test_pattern_below_min_confidence_is_not_surfaced(self):
        # 4 rejections for the same operator, split 2/2 across two
        # causes -- no single cause reaches the default 0.5 confidence
        # (well, exactly 0.5 -- push it to 2 vs 3 with a 3rd overfit
        # case removed to land strictly below 0.5 for a cleaner check).
        mixed = (
            [_trial(final_decision="rejected", operators_used=["split_op"],
                    defender_verdict={"pbo": 0.9, "reasoning": "Overfit to noise."})
             for _ in range(2)]
            + [_trial(final_decision="rejected", operators_used=["split_op"],
                      critic_verdict={"verdict": "fail", "reasoning": "Too correlated with the fleet."})
               for _ in range(3)]
        )
        self._seed(mixed)
        patterns = self.ledger.extract_failure_patterns(
            dimensions=("operator",), min_support=3, min_confidence=0.6,
        )
        # correlation is 3/5 = 0.6 -- exactly at the threshold, should pass;
        # overfit is 2/5 = 0.4 -- below threshold, should not appear as a
        # *separate* pattern (only the single largest category per value
        # is ever reported).
        split_patterns = [p for p in patterns if p.value == "split_op"]
        self.assertEqual(len(split_patterns), 1)
        self.assertEqual(split_patterns[0].category, FailureCategory.CORRELATION)

    def test_unclassified_rejections_never_become_a_pattern(self):
        # Rejections with a verdict that matches no known keyword/PBO
        # signal -- 1.10 correctly returns UNCLASSIFIED for these, and
        # 1.9 must not report "usually fails because unclassified".
        vague = [
            _trial(final_decision="rejected", operators_used=["vague_op"],
                   critic_verdict={"verdict": "fail", "reasoning": "Failed a generic quality gate."})
            for _ in range(4)
        ]
        self._seed(vague)
        patterns = self.ledger.extract_failure_patterns(dimensions=("operator",), min_support=3)
        self.assertEqual([p for p in patterns if p.value == "vague_op"], [])

    def test_no_category_ever_fabricated_beyond_the_real_taxonomy(self):
        overfit_rejections = [
            _trial(final_decision="rejected", operators_used=["ts_rank"],
                   defender_verdict={"pbo": 0.8, "reasoning": "Overfit to the sample window."})
            for _ in range(4)
        ]
        self._seed(overfit_rejections)
        patterns = self.ledger.extract_failure_patterns(dimensions=("operator",))
        for p in patterns:
            self.assertIn(p.category, TAXONOMY)
            self.assertNotEqual(p.category, FailureCategory.UNCLASSIFIED)

    def test_multiple_dimensions_all_mined_independently(self):
        rejections = [
            _trial(final_decision="rejected", operators_used=["ts_rank"], region="EUR",
                   defender_verdict={"pbo": 0.85, "reasoning": "Overfit, curve-fit to noise."})
            for _ in range(3)
        ]
        self._seed(rejections)
        patterns = self.ledger.extract_failure_patterns(dimensions=("operator", "region"))
        dims_seen = {p.dimension for p in patterns}
        self.assertEqual(dims_seen, {"operator", "region"})

    def test_empty_history_returns_empty_list_not_an_error(self):
        self.assertEqual(self.ledger.extract_failure_patterns(), [])

    def test_get_ranked_lessons_returns_ranked_statement_strings(self):
        big_pattern = [
            _trial(final_decision="rejected", operators_used=["ts_rank"],
                   defender_verdict={"pbo": 0.9, "reasoning": "Overfit to the training window."})
            for _ in range(6)
        ]
        small_pattern = [
            _trial(final_decision="rejected", operators_used=["rank"],
                   critic_verdict={"verdict": "fail", "reasoning": "Redundant with the existing fleet."})
            for _ in range(3)
        ]
        self._seed(big_pattern + small_pattern)
        lessons = self.ledger.get_ranked_lessons()
        self.assertTrue(all(isinstance(s, str) for s in lessons))
        self.assertGreaterEqual(len(lessons), 2)
        # the higher-support pattern (6 occurrences) should rank first
        self.assertIn("ts_rank", lessons[0])

    def test_query_filters_scope_the_mined_population(self):
        usa = [
            _trial(final_decision="rejected", operators_used=["ts_rank"], region="USA",
                   defender_verdict={"pbo": 0.9, "reasoning": "Overfit to noise."})
            for _ in range(4)
        ]
        eur = [
            _trial(final_decision="rejected", operators_used=["ts_rank"], region="EUR",
                   critic_verdict={"verdict": "fail", "reasoning": "Turnover too low."})
            for _ in range(4)
        ]
        self._seed(usa + eur)
        usa_only = self.ledger.extract_failure_patterns(dimensions=("operator",), region="USA")
        self.assertEqual(len(usa_only), 1)
        self.assertEqual(usa_only[0].category, FailureCategory.OVERFIT)
        self.assertEqual(usa_only[0].dead_total, 4)


class TestRegroupByWrapper(unittest.TestCase):
    """Confirms regroup_by genuinely delegates to the real AlphaRegrouper
    rather than reimplementing grouping, and returns real TrialRecord
    objects (not the internal adapter dicts) back to the caller."""

    def setUp(self):
        fd, self.db_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        os.remove(self.db_path)
        self.storage = TrialRecordStorage(self.db_path)
        self.query_api = MemoryBankQueryAPI(storage=self.storage)
        self.ledger = LessonsLearnedLedger(query_api=self.query_api)

        self.usa_trial = _trial(final_decision="kept", region="USA")
        self.eur_trial = _trial(final_decision="kept", region="EUR")
        self.storage.create_trial(self.usa_trial)
        self.storage.create_trial(self.eur_trial)

    def tearDown(self):
        self.storage.close()
        if os.path.exists(self.db_path):
            os.remove(self.db_path)

    def test_regroup_by_region_returns_real_trial_records(self):
        grouped = self.ledger.regroup_by("region")
        self.assertIn("USA", grouped)
        self.assertIn("EUR", grouped)
        self.assertIsInstance(grouped["USA"][0], TrialRecord)
        self.assertEqual(grouped["USA"][0].trial_id, self.usa_trial.trial_id)

    def test_unsupported_dimension_raises(self):
        with self.assertRaises(ValueError):
            self.ledger.regroup_by("not_a_real_dimension")


class TestRegionHealthSummaryWrapper(unittest.TestCase):
    """Confirms the adapter fix actually matters end-to-end: without it,
    every trial would read success=False and success_rate would be 0.0
    for a region full of kept trials."""

    def setUp(self):
        fd, self.db_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        os.remove(self.db_path)
        self.storage = TrialRecordStorage(self.db_path)
        self.query_api = MemoryBankQueryAPI(storage=self.storage)
        self.ledger = LessonsLearnedLedger(query_api=self.query_api)

        for _ in range(5):
            self.storage.create_trial(
                _trial(final_decision="kept", region="USA", metrics={"sharpe": 1.7})
            )

    def tearDown(self):
        self.storage.close()
        if os.path.exists(self.db_path):
            os.remove(self.db_path)

    def test_success_rate_reflects_real_kept_trials_not_a_silent_zero(self):
        summary = self.ledger.region_health_summary()
        usa = summary["region_performance"]["USA"]
        self.assertEqual(usa["success_rate"], 1.0)
        self.assertAlmostEqual(usa["avg_sharpe"], 1.7)


class TestWriteSafety(unittest.TestCase):
    """Spec: 'Must NOT do: Doesn't write new records.' Mirrors 1.3's own
    test_query_api_exposes_no_write_methods convention."""

    def test_ledger_exposes_no_write_like_methods(self):
        write_like = {"add", "insert", "save", "write", "put", "update", "delete", "remove", "create"}
        public_methods = {name for name in dir(LessonsLearnedLedger) if not name.startswith("_")}
        self.assertFalse(public_methods & write_like)


if __name__ == "__main__":
    unittest.main(verbosity=2)
