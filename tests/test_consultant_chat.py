"""Focused acceptance tests for Module 7.2 Consultant Chat Mode."""

from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from core.consultant import ConsultantChat, ConsultantConfig
from memory_bank.lessons_learned import LessonsLearnedLedger
from memory_bank.query_api import MemoryBankQueryAPI
from storage.trial_record_storage import TrialRecord, TrialRecordStorage


class FakeModel:
    provider = "fake"
    model = "consultant-test"

    def __init__(self, response):
        self.response = response
        self.calls = []

    def complete(self, **kwargs):
        self.calls.append(kwargs)
        return self.response


class TestConsultantChat(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.storage = TrialRecordStorage(Path(self.tempdir.name) / "consultant.db")
        self.query = MemoryBankQueryAPI(storage=self.storage)
        base = datetime(2026, 7, 1, tzinfo=timezone.utc)
        self._add("eur-old", base + timedelta(days=9), "EUR", "rejected", "retired")
        self._add("eur-old-2", base + timedelta(days=19), "EUR", "rejected", "retired")
        self._add("eur-kept", base + timedelta(days=24), "EUR", "kept", "active")
        self._add("usa-kept", base + timedelta(days=14), "USA", "kept", "active")

    def tearDown(self):
        self.storage.close()
        self.tempdir.cleanup()

    def _add(self, trial_id, created_at, region, decision, tracking_status):
        self.storage.create_trial(
            TrialRecord(
                trial_id=trial_id,
                created_at=created_at.isoformat(),
                expression_text="ts_rank(momentum6, 20)",
                datasets_used=["momentum6"],
                operators_used=["ts_rank"],
                region=region,
                universe="TOP3000",
                final_decision=decision,
                tracking_status=tracking_status,
                defender_verdict={"reasoning": "correlation and crowding concern"}
                if decision == "rejected" else None,
            )
        )

    def _chat(self, response, **config):
        return ConsultantChat(
            self.query,
            LessonsLearnedLedger(query_api=self.query),
            model=FakeModel(response),
            config=ConsultantConfig(lesson_min_support=2, **config),
        )

    def test_known_answer_cites_real_trial_and_lesson(self):
        model = FakeModel(json.dumps({
            "answer": "The EUR momentum family was repeatedly rejected with correlation evidence.",
            "citations": ["trial:eur-old", "lesson:operator:ts_rank"],
            "uncertainty": [],
        }))
        chat = ConsultantChat(
            self.query,
            LessonsLearnedLedger(query_api=self.query),
            model=model,
            config=ConsultantConfig(lesson_min_support=2),
        )
        result = chat.ask(
            "Why did we retire momentum in EUR last month?",
            now=datetime(2026, 8, 19, tzinfo=timezone.utc),
        )
        self.assertEqual(result.status, "ANSWERED")
        self.assertIn("trial:eur-old", result.citations)
        self.assertIn("lesson:operator:ts_rank", result.citations)

    def test_region_and_date_scope_are_retrieval_filters(self):
        model = FakeModel(json.dumps({
            "answer": "USA history is available.",
            "citations": ["trial:usa-kept"],
            "uncertainty": [],
        }))
        chat = ConsultantChat(self.query, LessonsLearnedLedger(query_api=self.query), model=model)
        result = chat.ask(
            "What happened to momentum in USA last month?",
            now=datetime(2026, 8, 19, tzinfo=timezone.utc),
        )
        self.assertEqual(result.status, "ANSWERED")
        self.assertEqual(result.scope.region, "USA")
        self.assertIn("2026-07-01", result.scope.created_after)
        self.assertIn("2026-07-31", result.scope.created_before)
        self.assertTrue(all(item.trial_id == "usa-kept" for item in result.evidence if item.trial_id))

    def test_retirement_scope_excludes_active_trials(self):
        model = FakeModel(json.dumps({
            "answer": "Retired records were found.",
            "citations": ["trial:eur-old"],
            "uncertainty": ["Retirement reason is based on stored verdict evidence."],
        }))
        chat = ConsultantChat(self.query, LessonsLearnedLedger(query_api=self.query), model=model)
        result = chat.ask("Why was the EUR family retired last month?", now=datetime(2026, 8, 19, tzinfo=timezone.utc))
        ids = {item.trial_id for item in result.evidence if item.trial_id}
        self.assertEqual(ids, {"eur-old", "eur-old-2"})

    def test_no_evidence_is_not_sent_to_model(self):
        model = FakeModel(json.dumps({"answer": "bad", "citations": ["unknown"], "uncertainty": []}))
        chat = ConsultantChat(
            self.query,
            LessonsLearnedLedger(query_api=self.query),
            model=model,
            config=ConsultantConfig(lesson_min_support=2),
        )
        result = chat.ask("What happened to quantum_arbitrage?")
        self.assertEqual(result.status, "NO_EVIDENCE")
        self.assertFalse(model.calls)

    def test_retrieval_failure_is_distinguished(self):
        class BrokenQuery:
            def query(self, **kwargs):
                raise RuntimeError("database unavailable")

        model = FakeModel("{}"); chat = ConsultantChat(BrokenQuery(), LessonsLearnedLedger(query_api=self.query), model=model)
        result = chat.ask("Why did EUR fail?")
        self.assertEqual(result.status, "RETRIEVAL_ERROR")
        self.assertIn("database unavailable", result.error)

    def test_unknown_model_citation_is_rejected(self):
        model = FakeModel(json.dumps({"answer": "invented", "citations": ["trial:hallucinated"], "uncertainty": []}))
        chat = self._chat(model.response)
        result = chat.ask("Why did EUR fail?")
        self.assertEqual(result.status, "INVALID_GROUNDED_RESPONSE")
        self.assertEqual(result.answer, "")

    def test_read_only_and_deterministic(self):
        response = json.dumps({"answer": "Evidence exists.", "citations": ["trial:eur-old"], "uncertainty": []})
        chat = self._chat(response)
        before = [record.to_dict() if hasattr(record, "to_dict") else record.__dict__.copy() for record in self.query.query()]
        first = chat.ask("Why did EUR fail?", now=datetime(2026, 8, 19, tzinfo=timezone.utc))
        second = chat.ask("Why did EUR fail?", now=datetime(2026, 8, 19, tzinfo=timezone.utc))
        after = [record.to_dict() if hasattr(record, "to_dict") else record.__dict__.copy() for record in self.query.query()]
        self.assertEqual(first.to_dict(), second.to_dict())
        self.assertEqual(before, after)

    def test_context_is_bounded(self):
        for i in range(30):
            self._add(f"extra-{i}", datetime(2026, 7, 1, tzinfo=timezone.utc) + timedelta(minutes=i), "EUR", "kept", "active")
        model = FakeModel(json.dumps({"answer": "bounded", "citations": ["trial:extra-0"], "uncertainty": []}))
        chat = ConsultantChat(
            self.query,
            LessonsLearnedLedger(query_api=self.query),
            model=model,
            config=ConsultantConfig(max_records=3, max_lessons=1, max_context_chars=1000, lesson_min_support=2),
        )
        result = chat.ask("Why did momentum fail in EUR?")
        self.assertEqual(result.status, "ANSWERED")
        self.assertLessEqual(len(model.calls[0]["user_prompt"]), 1600)
        self.assertLessEqual(sum(item.source == "1.3 Trial Record" for item in result.evidence), 3)


if __name__ == "__main__":
    unittest.main()
