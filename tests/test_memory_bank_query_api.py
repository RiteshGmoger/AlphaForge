"""
tests/test_memory_bank_query_api.py

Acceptance tests for module 1.3 -- Memory Bank Query / Read API.

Rewritten against the REAL Module 1.1 (storage/trial_record_storage.py)
-- previously this ran against a hand-invented mock schema
(memory_bank/schemas.py + storage_interface.py + mock_store.py),
written before 1.1 had shipped. Field names (expression_text,
final_decision, datasets_used, operators_used, ...), created_at's
string-not-datetime shape, and list-not-tuple containers all follow
1.1's real schema now; see query_api.py's module docstring for the
gaps that surfaced when rewiring.

Populates a temp on-disk TrialRecordStorage directly via
storage.create_trial() -- 1.3 only needs records to already exist, not
how they got there, so this deliberately doesn't route through 1.2's
ingest API.

Run with:
    cd generation_two
    python3 -m unittest tests.test_memory_bank_query_api -v
"""

from __future__ import annotations

import os
import tempfile
import unittest
from datetime import datetime, timezone

from memory_bank.fixtures import DATASETS, OPERATORS, REGIONS, UNIVERSES, generate_fixture
from memory_bank.query_api import MemoryBankQueryAPI
from storage.trial_record_storage import TrialRecordStorage


class TestMemoryBankQueryAPI(unittest.TestCase):
    def setUp(self):
        fd, self.db_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        os.remove(self.db_path)  # let TrialRecordStorage create it fresh
        self.storage = TrialRecordStorage(self.db_path)

        self.fixture = generate_fixture(n=50, seed=1234)
        for record in self.fixture:
            self.storage.create_trial(record)

        self.api = MemoryBankQueryAPI(storage=self.storage)

    def tearDown(self):
        self.storage.close()
        if os.path.exists(self.db_path):
            os.remove(self.db_path)

    # -- sanity ------------------------------------------------------
    def test_fixture_has_fifty_records(self):
        self.assertEqual(len(self.fixture), 50)

    def test_query_with_no_filters_returns_everything_sorted(self):
        results = self.api.query()
        self.assertEqual(len(results), 50)
        created_dates = [r.created_at for r in results]
        self.assertEqual(created_dates, sorted(created_dates))

    # -- retrieve by id --------------------------------------------------
    def test_get_by_id_hit(self):
        target = self.fixture[10]
        found = self.api.get_by_id(target.trial_id)
        self.assertIsNotNone(found)
        self.assertEqual(found.trial_id, target.trial_id)

    def test_get_by_id_miss(self):
        self.assertIsNone(self.api.get_by_id("does-not-exist"))

    # -- expression --------------------------------------------------------
    def test_filter_by_expression_contains(self):
        token = self.fixture[0].operators_used[0]
        results = self.api.query(expression_contains=token)
        self.assertGreaterEqual(len(results), 1)
        for r in results:
            self.assertIn(token.lower(), r.expression_text.lower())

    def test_filter_by_expression_equals(self):
        target = self.fixture[5]
        results = self.api.query(expression_equals=target.expression_text)
        self.assertTrue(all(r.expression_text == target.expression_text for r in results))
        self.assertIn(target.trial_id, [r.trial_id for r in results])

    # -- region / universe --------------------------------------------------
    def test_filter_by_region(self):
        for region in REGIONS:
            results = self.api.query(region=region)
            self.assertTrue(all(r.region == region for r in results))

    def test_filter_by_universe(self):
        for universe in UNIVERSES:
            results = self.api.query(universe=universe)
            self.assertTrue(all(r.universe == universe for r in results))

    # -- date range ----------------------------------------------------------
    def test_filter_by_date_range(self):
        midpoint = self.fixture[25].created_at  # already an ISO string

        results = self.api.query(created_after=midpoint)
        self.assertTrue(all(r.created_at >= midpoint for r in results))

        results = self.api.query(created_before=midpoint)
        self.assertTrue(all(r.created_at <= midpoint for r in results))

    def test_date_range_also_accepts_datetime_objects(self):
        midpoint_dt = datetime.fromisoformat(self.fixture[25].created_at)
        results = self.api.query(created_after=midpoint_dt)
        self.assertTrue(all(r.created_at >= midpoint_dt.isoformat() for r in results))

    # -- decision status -----------------------------------------------------
    def test_filter_by_final_decision(self):
        for decision in ("kept", "rejected", "submitted"):
            results = self.api.query(final_decision=decision)
            self.assertTrue(all(r.final_decision == decision for r in results))

    # -- dataset / operator ----------------------------------------------------
    def test_filter_by_dataset(self):
        for dataset in DATASETS:
            results = self.api.query(dataset=dataset)
            self.assertTrue(all(dataset in r.datasets_used for r in results))

    def test_filter_by_operator(self):
        for operator in OPERATORS:
            results = self.api.query(operator=operator)
            self.assertTrue(all(operator in r.operators_used for r in results))

    # -- lineage ------------------------------------------------------------
    def test_filter_by_parent_trial_id(self):
        parented = [r for r in self.fixture if r.parent_trial_ids]
        self.assertTrue(parented, "fixture seed produced no lineage links -- adjust seed")
        parent_id = parented[0].parent_trial_ids[0]
        results = self.api.query(parent_trial_id=parent_id)
        self.assertTrue(all(parent_id in r.parent_trial_ids for r in results))
        self.assertIn(parented[0].trial_id, [r.trial_id for r in results])

    # -- combined filters -------------------------------------------------------
    def test_combined_filters(self):
        target = self.fixture[15]
        results = self.api.query(region=target.region, final_decision=target.final_decision)
        self.assertIn(target.trial_id, [r.trial_id for r in results])
        for r in results:
            self.assertEqual(r.region, target.region)
            self.assertEqual(r.final_decision, target.final_decision)

    # -- archived filtering -------------------------------------------------
    def test_include_archived_false_excludes_archived(self):
        target = self.fixture[3]
        self.storage.update_trial(
            target.trial_id, archived_at=datetime.now(timezone.utc).isoformat()
        )
        active_only = self.api.query(include_archived=False)
        self.assertNotIn(target.trial_id, [r.trial_id for r in active_only])

        everything = self.api.query(include_archived=True)
        self.assertIn(target.trial_id, [r.trial_id for r in everything])

    # -- empty-result case (explicitly required by the module spec) -------
    def test_empty_result_case(self):
        self.assertEqual(self.api.query(region="NONEXISTENT_REGION"), [])
        self.assertEqual(self.api.query(dataset="nonexistent_dataset"), [])
        self.assertEqual(self.api.query(expression_equals="not_a_real_expression()"), [])

    # -- write-safety (spec: "Must NOT do: No writes") ---------------------
    def test_query_api_exposes_no_write_methods(self):
        write_like = {"add", "insert", "save", "write", "put", "update", "delete", "remove"}
        public_methods = {name for name in dir(MemoryBankQueryAPI) if not name.startswith("_")}
        self.assertTrue(public_methods.issubset({"get_by_id", "query", "llm_usage"}))
        self.assertFalse(public_methods & write_like)


if __name__ == "__main__":
    unittest.main(verbosity=2)
