"""
tests/test_research_notebook.py

Test-before-integration for Module 1.8 (Research Notebook / Daily
Journal Generator), per the roadmap brief: "generate from a synthetic
10-trial session; confirm every trial appears once, no duplicates or
omissions."

Run with:
    cd generation_two
    python3 -m unittest tests.test_research_notebook -v
"""

from __future__ import annotations

import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

from memory_bank.fixtures import generate_fixture
from memory_bank.query_api import MemoryBankQueryAPI
from memory_bank.research_notebook import (
    generate_journal_for_trial_ids,
    generate_session_journal,
    render_journal_entry,
)
from storage.trial_record_storage import TrialRecord, TrialRecordStorage, new_trial_id, utcnow_iso


class TestRenderJournalEntry(unittest.TestCase):
    """Core acceptance test: the spec's literal "10-trial session, every
    trial appears once, no duplicates or omissions" requirement, tested
    directly against the pure renderer -- no database involved."""

    def setUp(self) -> None:
        self.fixture = generate_fixture(n=10, seed=99)

    def test_every_trial_appears_exactly_once(self) -> None:
        # Keyed off the <!-- trial_id: ... --> marker, not a raw
        # substring count -- a trial_id can legitimately also show up
        # in another trial's "Derived from" lineage line (fixtures.py
        # links ~20% of records to an earlier one as parent), which
        # would make a raw count() falsely report a "duplicate" for a
        # trial that has exactly one real entry plus one lineage
        # mention elsewhere.
        journal = render_journal_entry(self.fixture)
        for record in self.fixture:
            marker = f"<!-- trial_id: {record.trial_id} -->"
            self.assertEqual(
                journal.count(marker),
                1,
                f"trial_id {record.trial_id} did not appear exactly once as its own entry",
            )

    def test_every_expression_text_appears(self) -> None:
        journal = render_journal_entry(self.fixture)
        for record in self.fixture:
            self.assertIn(record.expression_text, journal)

    def test_trial_count_matches_input(self) -> None:
        journal = render_journal_entry(self.fixture)
        self.assertIn("**Trials this session:** 10", journal)

    def test_output_is_nonempty_markdown_string(self) -> None:
        journal = render_journal_entry(self.fixture)
        self.assertIsInstance(journal, str)
        self.assertTrue(journal.startswith("# Research Journal"))

    def test_empty_session_does_not_raise(self) -> None:
        journal = render_journal_entry([])
        self.assertIn("No trials recorded this session", journal)

    def test_custom_session_label_is_used(self) -> None:
        journal = render_journal_entry(self.fixture, session_label="Evening mining run")
        self.assertIn("Evening mining run", journal)

    def test_default_session_label_derived_from_earliest_trial(self) -> None:
        journal = render_journal_entry(self.fixture)
        earliest = min(self.fixture, key=lambda r: r.created_at)
        self.assertIn(earliest.created_at[:10], journal)


class TestRenderJournalEntryEdgeCases(unittest.TestCase):
    """Records shaped like 1.1's own edge-case tests (rule-rejected with
    no verdicts, pending with final_decision=None, bare-minimum fields)
    -- confirms the renderer doesn't assume verdicts/metrics are always
    present."""

    def test_rule_rejected_trial_with_no_verdicts_or_metrics(self) -> None:
        record = TrialRecord(
            trial_id=new_trial_id(),
            created_at=utcnow_iso(),
            expression_text="ts_rank(close, 20) / 0",
            datasets_used=["price_volume"],
            operators_used=["ts_rank", "divide"],
            region="USA",
            universe="TOP3000",
            metrics={},
            pnl_series={},
            final_decision="rejected",
        )
        journal = render_journal_entry([record])
        self.assertEqual(journal.count(f"<!-- trial_id: {record.trial_id} -->"), 1)
        self.assertIn("rule violation", journal.lower())

    def test_pending_trial_renders_without_error(self) -> None:
        record = TrialRecord(
            trial_id=new_trial_id(),
            created_at=utcnow_iso(),
            expression_text="rank(close)",
            final_decision=None,
        )
        journal = render_journal_entry([record])
        self.assertEqual(journal.count(f"<!-- trial_id: {record.trial_id} -->"), 1)
        self.assertIn("Pending", journal)

    def test_bare_minimum_record_does_not_crash(self) -> None:
        record = TrialRecord(
            trial_id=new_trial_id(),
            created_at=utcnow_iso(),
            expression_text="x",
        )
        journal = render_journal_entry([record])
        self.assertIn("x", journal)

    def test_defender_verdict_missing_dsr_and_pbo_does_not_crash(self) -> None:
        # matches memory_bank/fixtures.py's simpler defender_verdict shape
        # ({"probability_of_real": ..., "reasoning": ...}, no dsr/pbo/cscv_folds)
        record = TrialRecord(
            trial_id=new_trial_id(),
            created_at=utcnow_iso(),
            expression_text="rank(close)",
            critic_verdict={"verdict": "pass", "reasoning": "ok"},
            defender_verdict={"probability_of_real": 0.5, "reasoning": "synthetic defender note"},
            final_decision="kept",
        )
        journal = render_journal_entry([record])
        self.assertIn("probability-of-real 0.5", journal)


class TestGenerateSessionJournalViaQueryAPI(unittest.TestCase):
    """Integration test for the actual "via 1.3" path: a real
    TrialRecordStorage + MemoryBankQueryAPI, not a mock."""

    def setUp(self) -> None:
        fd, self.db_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        os.remove(self.db_path)
        self.storage = TrialRecordStorage(self.db_path)
        self.api = MemoryBankQueryAPI(storage=self.storage)

    def tearDown(self) -> None:
        self.storage.close()
        if os.path.exists(self.db_path):
            os.remove(self.db_path)

    def test_session_window_pulls_only_trials_in_range(self) -> None:
        base = datetime(2026, 3, 1, tzinfo=timezone.utc)
        in_session = []
        for i in range(10):
            record = TrialRecord(
                trial_id=new_trial_id(),
                created_at=(base + timedelta(hours=i)).isoformat(),
                expression_text=f"rank(close, {i})",
                final_decision="kept" if i % 2 == 0 else "rejected",
            )
            self.storage.create_trial(record)
            in_session.append(record)

        # A trial well outside the window -- must NOT show up.
        outside = TrialRecord(
            trial_id=new_trial_id(),
            created_at=(base + timedelta(days=5)).isoformat(),
            expression_text="rank(volume, 99)",
            final_decision="kept",
        )
        self.storage.create_trial(outside)

        journal = generate_session_journal(
            self.api,
            session_start=base,
            session_end=base + timedelta(hours=10),
        )

        for record in in_session:
            self.assertEqual(journal.count(f"<!-- trial_id: {record.trial_id} -->"), 1)
        self.assertNotIn(outside.trial_id, journal)

    def test_generate_journal_for_explicit_trial_ids(self) -> None:
        fixture = generate_fixture(n=10, seed=7)
        for record in fixture:
            self.storage.create_trial(record)

        chosen = fixture[:5]
        journal = generate_journal_for_trial_ids(self.api, [r.trial_id for r in chosen])

        for record in chosen:
            self.assertEqual(journal.count(f"<!-- trial_id: {record.trial_id} -->"), 1)
        for record in fixture[5:]:
            self.assertNotIn(record.trial_id, journal)

    def test_unknown_trial_id_is_skipped_not_raised(self) -> None:
        journal = generate_journal_for_trial_ids(self.api, ["does-not-exist"])
        self.assertIn("No trials recorded this session", journal)


if __name__ == "__main__":
    unittest.main(verbosity=2)
