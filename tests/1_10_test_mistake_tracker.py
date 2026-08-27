"""
tests/test_mistake_tracker.py

Test-before-integration for Module 1.10 (Mistake Tracker / Failure
Taxonomy), per the roadmap brief: "label 20 synthetic dead trials with
known causes; confirm match."

Builds its own small, private fixture set (the _dead_trial helper
below) rather than reusing memory_bank/fixtures.py -- that generator
produces randomized verdicts for testing 1.3's *filtering*, with no
notion of a "known cause" to assert against, so it isn't fit for
purpose here. Same reasoning 1.2's own test file gives for building
its own 50-trial fixture instead of reusing 1.3's. Per the roadmap's
own review, a single shared synthetic-trial fixture generator is the
long-term answer instead of one per module -- until that exists, this
one is 1.10's own.

Run with:
    cd generation_two
    python3 -m unittest tests.test_mistake_tracker -v
"""

from __future__ import annotations

import os
import tempfile
import unittest

from memory_bank.mistake_tracker import (
    FailureCategory,
    MistakeTracker,
    classify_trial,
    get_taxonomy,
)
from memory_bank.query_api import MemoryBankQueryAPI
from storage.trial_record_storage import TrialRecord, TrialRecordStorage, new_trial_id, utcnow_iso


def _dead_trial(*, critic_verdict=None, defender_verdict=None, metrics=None,
                 expression_text: str = "rank(close)") -> TrialRecord:
    """A rejected Trial Record with only the fields classification
    actually looks at populated -- everything else left at 1.1's
    defaults."""
    return TrialRecord(
        trial_id=new_trial_id(),
        created_at=utcnow_iso(),
        expression_text=expression_text,
        metrics=metrics or {},
        critic_verdict=critic_verdict,
        defender_verdict=defender_verdict,
        final_decision="rejected",
    )


class TestMistakeTrackerKnownCauses(unittest.TestCase):
    """The required acceptance gate: 20 synthetic dead trials with
    known causes, confirm classify_trial recovers each one."""

    def test_twenty_known_cause_trials_all_match(self):
        cases: list[tuple[TrialRecord, str]] = []

        # -- 5 rule_violation: structurally rejected, no verdicts at all,
        # exactly the pattern 1.1's own test_rule_rejected_round_trips_
        # with_no_verdicts exercises.
        cases += [(_dead_trial(), FailureCategory.RULE_VIOLATION) for _ in range(5)]

        # -- 5 overfit (mix of PBO-driven, keyword-driven, and both)
        cases += [
            (_dead_trial(defender_verdict={
                "pbo": 0.61, "reasoning": "High PBO; likely overfit to the sample window.",
            }), FailureCategory.OVERFIT),
            (_dead_trial(defender_verdict={
                "pbo": 0.7, "reasoning": "Curve-fit to a narrow historical regime.",
            }), FailureCategory.OVERFIT),
            (_dead_trial(critic_verdict={
                "verdict": "warn", "reasoning": "In-sample performance doesn't generalize out of sample.",
            }), FailureCategory.OVERFIT),
            (_dead_trial(defender_verdict={
                "pbo": 0.55, "reasoning": "Spurious pattern that fails CSCV robustness checks.",
            }), FailureCategory.OVERFIT),
            (_dead_trial(defender_verdict={
                "pbo": 0.9, "reasoning": "Classic backtest overfitting -- PBO far above threshold.",
            }), FailureCategory.OVERFIT),
        ]

        # -- 5 low_turnover (mix of keyword-only and keyword+metric)
        cases += [
            (_dead_trial(critic_verdict={
                "verdict": "fail", "reasoning": "Turnover too low to be cost-effective after fees.",
            }), FailureCategory.LOW_TURNOVER),
            (_dead_trial(critic_verdict={
                "verdict": "fail", "reasoning": "Alpha barely trades -- insufficient turnover for the strategy book.",
            }), FailureCategory.LOW_TURNOVER),
            (_dead_trial(
                defender_verdict={"reasoning": "Minimal turnover relative to peers in this bucket.", "pbo": 0.1},
                metrics={"turnover": 0.02},
            ), FailureCategory.LOW_TURNOVER),
            (_dead_trial(critic_verdict={
                "verdict": "fail", "reasoning": "Turnover below the desk's minimum threshold for submission.",
            }), FailureCategory.LOW_TURNOVER),
            (_dead_trial(
                metrics={"turnover": 0.01},
                critic_verdict={"verdict": "fail", "reasoning": "Signal decays too slowly, turnover threshold not met."},
            ), FailureCategory.LOW_TURNOVER),
        ]

        # -- 5 correlation
        cases += [
            (_dead_trial(defender_verdict={
                "reasoning": "Highly correlated with existing fleet alphas in the same region.", "pbo": 0.15,
            }), FailureCategory.CORRELATION),
            (_dead_trial(defender_verdict={
                "reasoning": "Correlation to prod alphas above the crowding limit.", "pbo": 0.2,
            }), FailureCategory.CORRELATION),
            (_dead_trial(critic_verdict={
                "verdict": "fail", "reasoning": "Too similar to an already-submitted alpha in this dataset.",
            }), FailureCategory.CORRELATION),
            (_dead_trial(defender_verdict={
                "reasoning": "Redundant with alpha cluster #7 -- crowded strategy space.", "pbo": 0.25,
            }), FailureCategory.CORRELATION),
            (_dead_trial(defender_verdict={
                "reasoning": "Duplicate of an existing fleet member after operator normalization.", "pbo": 0.1,
            }), FailureCategory.CORRELATION),
        ]

        self.assertEqual(len(cases), 20, "fixture drifted from the required 20")

        mismatches = []
        for record, expected in cases:
            result = classify_trial(record)
            if result.category != expected:
                mismatches.append((record.trial_id, expected, result.category, result.scores))

        self.assertEqual(mismatches, [], f"mismatches: {mismatches}")


class TestMistakeTrackerEdgeCases(unittest.TestCase):
    """Beyond the required 20: the catch-all, non-rejected trials, and
    the Envelope-shape fallback."""

    def test_unclassified_when_verdict_present_but_nothing_matches(self):
        record = _dead_trial(critic_verdict={"verdict": "fail", "reasoning": "Failed a generic quality gate."})
        result = classify_trial(record)
        self.assertEqual(result.category, FailureCategory.UNCLASSIFIED)
        self.assertEqual(result.scores, {FailureCategory.OVERFIT: 0, FailureCategory.CORRELATION: 0, FailureCategory.LOW_TURNOVER: 0})

    def test_non_rejected_trial_returns_unclassified_not_a_guess(self):
        kept = TrialRecord(
            trial_id=new_trial_id(), created_at=utcnow_iso(), expression_text="rank(close)",
            final_decision="kept",
        )
        result = classify_trial(kept)
        self.assertEqual(result.category, FailureCategory.UNCLASSIFIED)
        self.assertEqual(result.scores, {})

    def test_verdict_payload_nested_shape_is_still_detected(self):
        # Simulates a future Agent Verdict Envelope where the
        # agent-specific payload nests under "verdict_payload" instead
        # of sitting flat -- see module docstring's schema-shape note.
        record = _dead_trial(defender_verdict={
            "agent_name": "defender", "agent_version": "0.1",
            "verdict_payload": {"pbo": 0.8, "reasoning": "Overfit to noise in the training window."},
        })
        result = classify_trial(record)
        self.assertEqual(result.category, FailureCategory.OVERFIT)
        self.assertGreaterEqual(result.scores[FailureCategory.OVERFIT], 2)

    def test_get_taxonomy_covers_all_categories_and_is_a_defensive_copy(self):
        taxonomy = get_taxonomy()
        self.assertEqual(set(taxonomy.keys()), {
            FailureCategory.RULE_VIOLATION, FailureCategory.OVERFIT,
            FailureCategory.LOW_TURNOVER, FailureCategory.CORRELATION,
            FailureCategory.UNCLASSIFIED,
        })
        taxonomy[FailureCategory.OVERFIT]["description"] = "tampered"
        self.assertNotEqual(get_taxonomy()[FailureCategory.OVERFIT]["description"], "tampered")


class TestMistakeTrackerEndToEnd(unittest.TestCase):
    """Wires classify_dead_trials() to a real on-disk TrialRecordStorage
    + MemoryBankQueryAPI, the same way 1.3's own test populates storage
    directly via storage.create_trial() rather than routing through
    1.2's ingest API."""

    def setUp(self):
        fd, self.db_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        os.remove(self.db_path)  # let TrialRecordStorage create it fresh
        self.storage = TrialRecordStorage(self.db_path)
        self.query_api = MemoryBankQueryAPI(storage=self.storage)
        self.tracker = MistakeTracker(query_api=self.query_api)

        self.kept = TrialRecord(
            trial_id=new_trial_id(), created_at=utcnow_iso(), expression_text="rank(open)",
            critic_verdict={"verdict": "pass", "reasoning": "Looks healthy."},
            defender_verdict={"pbo": 0.08, "reasoning": "Low PBO, survives CSCV."},
            final_decision="kept",
        )
        self.rule_rejected = _dead_trial()
        self.overfit = _dead_trial(defender_verdict={"pbo": 0.75, "reasoning": "Overfit to the sample window."})
        self.correlated = _dead_trial(defender_verdict={"reasoning": "Too correlated with the existing fleet.", "pbo": 0.1})

        for record in (self.kept, self.rule_rejected, self.overfit, self.correlated):
            self.storage.create_trial(record)

    def tearDown(self):
        self.storage.close()
        if os.path.exists(self.db_path):
            os.remove(self.db_path)

    def test_only_rejected_trials_are_classified(self):
        results = self.tracker.classify_dead_trials()
        ids = {r.trial_id for r in results}
        self.assertEqual(len(results), 3)
        self.assertNotIn(self.kept.trial_id, ids)
        self.assertIn(self.rule_rejected.trial_id, ids)
        self.assertIn(self.overfit.trial_id, ids)
        self.assertIn(self.correlated.trial_id, ids)

    def test_categories_match_expectations_end_to_end(self):
        by_id = {r.trial_id: r.category for r in self.tracker.classify_dead_trials()}
        self.assertEqual(by_id[self.rule_rejected.trial_id], FailureCategory.RULE_VIOLATION)
        self.assertEqual(by_id[self.overfit.trial_id], FailureCategory.OVERFIT)
        self.assertEqual(by_id[self.correlated.trial_id], FailureCategory.CORRELATION)

    def test_summarize_counts_match(self):
        counts = self.tracker.summarize(self.tracker.classify_dead_trials())
        self.assertEqual(counts[FailureCategory.RULE_VIOLATION], 1)
        self.assertEqual(counts[FailureCategory.OVERFIT], 1)
        self.assertEqual(counts[FailureCategory.CORRELATION], 1)
        self.assertEqual(counts[FailureCategory.LOW_TURNOVER], 0)
        self.assertEqual(counts[FailureCategory.UNCLASSIFIED], 0)

    def test_classify_dead_trials_ignores_caller_supplied_final_decision(self):
        # Passing final_decision explicitly shouldn't raise (duplicate
        # kwarg) or change the result -- this method owns that filter.
        results = self.tracker.classify_dead_trials(final_decision="kept")
        self.assertEqual(len(results), 3)  # still the 3 actually-rejected trials, not 1


if __name__ == "__main__":
    unittest.main(verbosity=2)
