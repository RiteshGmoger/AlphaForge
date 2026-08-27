"""
tests/test_memory_bank_genealogy.py

Acceptance test for Module 1.12 (memory_bank/genealogy.py), per the
roadmap brief: "build a synthetic 3-generation lineage; confirm the
tree reconstructs in both directions."

Lineage built for this test (mutation = one parent, combination = two+):

    Gen 0 (roots):    A         B
                       \\       / \\
    Gen 1:              C       D
                       /  \\    /
    Gen 2:            E     F

    C = mutation of A
    D = combination of A + B
    E = mutation of C
    F = combination of C + D, plus one dangling "predates the store"
        parent id, to exercise the in_store=False stub-node path 1.1
        deliberately allows (see genealogy.py's module docstring).

Run with:
    cd generation_two
    python3 -m unittest tests.test_memory_bank_genealogy -v
"""

from __future__ import annotations

import os
import tempfile
import unittest

from memory_bank.fixtures import generate_fixture
from memory_bank.genealogy import AlphaGenealogyTracker, TrialNotFoundError
from memory_bank.query_api import MemoryBankQueryAPI
from storage.trial_record_storage import TrialRecord, TrialRecordStorage, new_trial_id, utcnow_iso


class TestAlphaGenealogyTracker(unittest.TestCase):
    def setUp(self):
        fd, self.db_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        os.remove(self.db_path)  # let TrialRecordStorage create it fresh
        self.storage = TrialRecordStorage(self.db_path)
        self.api = MemoryBankQueryAPI(storage=self.storage)
        self.tracker = AlphaGenealogyTracker(query_api=self.api)

        self.dangling_parent_id = "predates-the-store-" + new_trial_id()

        self.a = self._make("alpha_A", parents=[])
        self.b = self._make("alpha_B", parents=[])
        self.c = self._make("alpha_C_mut_of_A", parents=[self.a.trial_id])
        self.d = self._make("alpha_D_combo_AB", parents=[self.a.trial_id, self.b.trial_id])
        self.e = self._make("alpha_E_mut_of_C", parents=[self.c.trial_id])
        self.f = self._make(
            "alpha_F_combo_CD",
            parents=[self.c.trial_id, self.d.trial_id, self.dangling_parent_id],
        )

    def tearDown(self):
        self.storage.close()
        if os.path.exists(self.db_path):
            os.remove(self.db_path)

    def _make(self, expr: str, parents: list) -> TrialRecord:
        record = TrialRecord(
            trial_id=new_trial_id(),
            created_at=utcnow_iso(),
            expression_text=expr,
            parent_trial_ids=parents,
        )
        self.storage.create_trial(record)
        return record

    @staticmethod
    def _by_id_distance(nodes) -> dict:
        return {n.trial_id: n.distance for n in nodes}

    # -- required acceptance gate: 3-generation lineage, both directions --

    def test_descendants_reconstruct_downward(self):
        self.assertEqual(
            self._by_id_distance(self.tracker.descendants(self.a.trial_id)),
            {self.c.trial_id: 1, self.d.trial_id: 1, self.e.trial_id: 2, self.f.trial_id: 2},
        )
        self.assertEqual(
            self._by_id_distance(self.tracker.descendants(self.b.trial_id)),
            {self.d.trial_id: 1, self.f.trial_id: 2},
        )
        self.assertEqual(
            self._by_id_distance(self.tracker.descendants(self.c.trial_id)),
            {self.e.trial_id: 1, self.f.trial_id: 1},
        )
        self.assertEqual(self.tracker.descendants(self.f.trial_id), [])  # leaf

    def test_ancestors_reconstruct_upward(self):
        anc_f = self.tracker.ancestors(self.f.trial_id)
        in_store = self._by_id_distance([n for n in anc_f if n.in_store])
        self.assertEqual(
            in_store,
            {self.c.trial_id: 1, self.d.trial_id: 1, self.a.trial_id: 2, self.b.trial_id: 2},
        )
        # the dangling third parent isn't silently dropped -- it's a stub
        stubs = [n for n in anc_f if not n.in_store]
        self.assertEqual([n.trial_id for n in stubs], [self.dangling_parent_id])
        self.assertEqual(stubs[0].distance, 1)
        self.assertIsNone(stubs[0].record)

        self.assertEqual(
            self._by_id_distance(self.tracker.ancestors(self.e.trial_id)),
            {self.c.trial_id: 1, self.a.trial_id: 2},
        )
        self.assertEqual(self.tracker.ancestors(self.a.trial_id), [])  # root

    def test_directions_agree_with_each_other(self):
        # Every descendant of A should, from its own vantage point,
        # list A among its ancestors -- both traversals describing the
        # same underlying graph.
        for node in self.tracker.descendants(self.a.trial_id):
            up = {n.trial_id for n in self.tracker.ancestors(node.trial_id)}
            self.assertIn(self.a.trial_id, up)

    def test_max_depth_limits_generations(self):
        one_gen = self.tracker.descendants(self.a.trial_id, max_depth=1)
        self.assertEqual({n.trial_id for n in one_gen}, {self.c.trial_id, self.d.trial_id})

    def test_family_tree_combines_both_directions(self):
        tree = self.tracker.family_tree(self.c.trial_id)
        self.assertEqual(tree["root"], self.c.trial_id)
        self.assertEqual({n.trial_id for n in tree["ancestors"]}, {self.a.trial_id})
        self.assertEqual({n.trial_id for n in tree["descendants"]}, {self.e.trial_id, self.f.trial_id})

    def test_unknown_trial_id_raises_not_found(self):
        with self.assertRaises(TrialNotFoundError):
            self.tracker.ancestors("does-not-exist")
        with self.assertRaises(TrialNotFoundError):
            self.tracker.descendants("does-not-exist")

    # -- read-only, per the module's "Must NOT do" --

    def test_tracker_exposes_no_write_methods(self):
        write_like = {"add", "insert", "save", "write", "put", "update", "delete", "remove", "create"}
        public_methods = {name for name in dir(AlphaGenealogyTracker) if not name.startswith("_")}
        self.assertFalse(public_methods & write_like)

    # -- sanity pass against the shared 1.3 fixture, reusing existing --
    # -- test infra instead of inventing a second synthetic generator --
    # -- (per the roadmap's own recommendation on shared fixtures)    --

    def test_does_not_crash_on_shared_fixture_and_lineage_resolves(self):
        fixture = generate_fixture(n=50, seed=1234)
        for record in fixture:
            self.storage.create_trial(record)

        parented = [r for r in fixture if r.parent_trial_ids]
        self.assertTrue(parented, "fixture seed produced no lineage -- adjust seed")
        for record in parented:
            # every parent link in the fixture points at another fixture
            # record, so this should always resolve in-store at distance 1
            anc = self.tracker.ancestors(record.trial_id, max_depth=1)
            anc_ids = {n.trial_id for n in anc}
            self.assertTrue(set(record.parent_trial_ids).issubset(anc_ids))
            for node in anc:
                self.assertTrue(node.in_store)
                self.assertEqual(node.distance, 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
