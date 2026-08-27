"""Focused acceptance tests for Module 2.11 Researcher AI."""

from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from core.researcher import ResearcherAI, ResearcherConfig
from memory_bank.intelligence_ledger import DatasetOperatorLedger
from memory_bank.lessons_learned import LessonsLearnedLedger
from memory_bank.query_api import MemoryBankQueryAPI
from storage.trial_record_storage import TrialRecord, TrialRecordStorage


class TestResearcherAI(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tempdir.name) / "researcher.db"
        self.storage = TrialRecordStorage(self.db_path)
        self.query = MemoryBankQueryAPI(storage=self.storage)
        self.dataset_ledger = DatasetOperatorLedger(query_api=self.query)
        self.lessons_ledger = LessonsLearnedLedger(query_api=self.query)
        base = datetime(2026, 1, 1, tzinfo=timezone.utc)

        for i in range(4):
            self._create(i, "kept", base, critic=None, defender=None)
        for i in range(4, 6):
            self._create(
                i,
                "rejected",
                base,
                critic={"reasoning": "correlated with the stable fleet"},
                defender={"reasoning": "correlation and crowding concern"},
            )

        self.researcher = ResearcherAI(
            self.dataset_ledger,
            self.lessons_ledger,
            config=ResearcherConfig(
                min_item_observations=2,
                min_survival_rate=0.5,
                min_failure_support=2,
                min_failure_confidence=0.5,
                max_hypotheses=5,
            ),
        )

    def tearDown(self) -> None:
        self.storage.close()
        self.tempdir.cleanup()

    def _create(self, i, decision, base, *, critic, defender) -> None:
        self.storage.create_trial(
            TrialRecord(
                trial_id=f"trial-{i}",
                created_at=(base + timedelta(minutes=i)).isoformat(),
                expression_text="ts_rank(fundamental6, 20)",
                datasets_used=["fundamental6"],
                operators_used=["ts_rank"],
                region="USA",
                universe="TOP3000",
                critic_verdict=critic,
                defender_verdict=defender,
                final_decision=decision,
            )
        )

    def test_real_ledger_evidence_is_preserved(self) -> None:
        result = self.researcher.research(timestamp="2026-08-18T00:00:00+00:00")
        self.assertEqual(result.status, "PROPOSED")
        self.assertGreater(len(result.hypotheses), 0)
        for hypothesis in result.hypotheses:
            self.assertTrue(hypothesis.supporting_evidence)
            for evidence in hypothesis.supporting_evidence:
                self.assertIn(evidence.source, {"1.7", "1.9"})
            self.assertTrue(set(hypothesis.datasets) <= {"fundamental6"})
            self.assertTrue(set(hypothesis.operators) <= {"ts_rank"})

    def test_contradictory_evidence_is_not_discarded(self) -> None:
        hypotheses = self.researcher.propose_hypotheses(timestamp="2026-08-18T00:00:00+00:00")
        self.assertTrue(any(h.contradictory_evidence for h in hypotheses))
        contradiction_ids = {
            e.evidence_id for h in hypotheses for e in h.contradictory_evidence
        }
        self.assertTrue(any("rejections" in evidence_id for evidence_id in contradiction_ids))

    def test_failure_derived_proposal_uses_real_19_pattern(self) -> None:
        hypotheses = self.researcher.propose_avoiding_failures(
            region="USA", timestamp="2026-08-18T00:00:00+00:00"
        )
        self.assertTrue(hypotheses)
        self.assertTrue(all(h.lineage_type == "DERIVED_FROM_FAILURE" for h in hypotheses))
        self.assertTrue(any(e.source == "1.9" for e in hypotheses[0].supporting_evidence))
        self.assertEqual(hypotheses[0].region, "USA")

    def test_empty_ledgers_return_explicit_no_hypothesis(self) -> None:
        empty_dir = tempfile.TemporaryDirectory()
        empty_storage = TrialRecordStorage(Path(empty_dir.name) / "empty.db")
        try:
            query = MemoryBankQueryAPI(storage=empty_storage)
            researcher = ResearcherAI(
                DatasetOperatorLedger(query_api=query),
                LessonsLearnedLedger(query_api=query),
                config=ResearcherConfig(min_failure_support=1),
            )
            result = researcher.research(timestamp="2026-08-18T00:00:00+00:00")
            self.assertEqual(result.status, "NO_HYPOTHESIS")
            self.assertEqual(result.hypotheses, ())
        finally:
            empty_storage.close()
            empty_dir.cleanup()

    def test_deterministic_for_same_snapshot_and_timestamp(self) -> None:
        timestamp = "2026-08-18T00:00:00+00:00"
        first = self.researcher.research(timestamp=timestamp).to_dict()
        second = self.researcher.research(timestamp=timestamp).to_dict()
        self.assertEqual(first, second)

    def test_generator_boundary_contains_hypothesis_not_expression(self) -> None:
        hypothesis = self.researcher.propose_hypotheses(
            timestamp="2026-08-18T00:00:00+00:00"
        )[0]
        prompt = hypothesis.to_generator_prompt()
        self.assertIn("fundamental6", prompt)
        self.assertNotIn("ts_rank(", prompt)
        self.assertTrue(hypothesis.expected_relationship)

    def test_dependency_failure_is_insufficient_not_hallucinated(self) -> None:
        class BrokenDatasetLedger:
            def build_scorecard(self):
                raise RuntimeError("ledger offline")

        class BrokenLessonsLedger:
            def extract_failure_patterns(self, **kwargs):
                raise RuntimeError("lessons offline")

        result = ResearcherAI(BrokenDatasetLedger(), BrokenLessonsLedger()).research(
            timestamp="2026-08-18T00:00:00+00:00"
        )
        self.assertEqual(result.status, "NO_HYPOTHESIS")
        self.assertTrue(any("unavailable" in item for item in result.limitations))


if __name__ == "__main__":
    unittest.main()
