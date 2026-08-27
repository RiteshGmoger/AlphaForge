"""
memory_bank/genealogy.py

Module 1.12 -- Alpha Genealogy / Family Tree Tracker

Tracks lineage for mutated/combined alphas: given a trial_id, walk its
ancestors (what it was derived from) or descendants (what was derived
from it), any number of generations, in either direction.

Solves: without lineage you can't tell if a "new" idea is a rehash of
a dead branch.

Must NOT do (per brief): doesn't perform mutation/combination itself.
parent_trial_ids are set by whatever creates a trial (1.1's
create_trial, typically called via 1.2), not by this module -- this
one only reads and traverses what's already stored, via 1.3. Read-only;
see test_tracker_exposes_no_write_methods.

Confirmed before building (brief: "confirm schema carries a parent-id
field first"): storage/trial_record_storage.py's TrialRecord has
parent_trial_ids: list[str], persisted via the trial_lineage table.
Present -- nothing to flag on that point.

Built on 1.3 (MemoryBankQueryAPI), not directly on 1.1, per
Inputs/Outputs ("Trial Records via 1.3") and to match how every other
downstream module is meant to read Trial Record data.

Two asymmetries, both inherited from 1.1/1.3, not introduced here:
  - ancestors() can return "stub" nodes (in_store=False): 1.1
    deliberately allows a parent_trial_id with no matching row ("a
    parent may predate this store or live outside it" -- its own
    comment on trial_lineage). descendants() can't hit this the same
    way -- a "child" is only in the result because 1.3's query()
    found an actual stored row naming this trial as a parent.
  - descendants() is only as fast as 1.3's query(parent_trial_id=...),
    which does a full table scan per call (see query_api.py's
    _iter_all_trials). A traversal issues one such query per
    generation, so a deep/wide tree costs O(depth) full scans. Fine
    at current scale; worth a dedicated lineage index in 1.1/1.3 if
    this becomes a hot path for 4.2 (Crowding Estimator) or 3.5
    (Alpha Retirement Policy).

Traversal is breadth-first with a visited-set: a node reachable by two
paths (normal in combination lineages -- see the "diamond" case in
the tests, where two children share a grandparent) is reported once,
at its shortest distance; an accidental cycle can't infinite-loop.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional

try:
    from storage.trial_record_storage import TrialRecord
except ImportError:
    from ..storage.trial_record_storage import TrialRecord

from .query_api import MemoryBankQueryAPI


class TrialNotFoundError(KeyError):
    """Raised when ancestors()/descendants()/family_tree() is called
    with a trial_id that doesn't exist at all -- distinct from "exists
    but has no ancestors/descendants", which returns []. Subclasses
    KeyError so `except KeyError` still works."""


@dataclass
class LineageNode:
    """One node in a lineage traversal result.

    trial_id / distance / in_store are always populated. `record` is
    the full 1.1 TrialRecord when in_store is True, and None when this
    id was only ever seen as a parent reference with no matching row
    (see module docstring).
    """
    trial_id: str
    distance: int  # hops from the queried trial_id (always >= 1)
    in_store: bool
    record: Optional[TrialRecord] = None


class AlphaGenealogyTracker:
    """Read-only lineage traversal on top of 1.3.

    Args:
        query_api: MemoryBankQueryAPI to read through. If not given, a
            fresh one is opened at db_path -- mirrors 1.2's and 1.3's
            own constructor shape, so all three can point at the same
            store the same way.
        db_path: only used when `query_api` isn't given.
    """

    def __init__(
        self,
        query_api: Optional[MemoryBankQueryAPI] = None,
        db_path: str = "generation_two_memory_bank.db",
    ):
        self.query_api = query_api if query_api is not None else MemoryBankQueryAPI(db_path=db_path)

    def ancestors(self, trial_id: str, max_depth: Optional[int] = None) -> List[LineageNode]:
        """Walk parent_trial_ids upward: immediate parents first, then
        grandparents, etc. [] if trial_id has parents-less roots.
        Raises TrialNotFoundError if trial_id itself doesn't exist.

        max_depth: stop after this many generations up. None = no limit.
        """
        if self.query_api.get_by_id(trial_id) is None:
            raise TrialNotFoundError(f"no such trial_id: {trial_id!r}")

        result: List[LineageNode] = []
        visited = {trial_id}
        frontier = [trial_id]
        distance = 0

        while frontier and (max_depth is None or distance < max_depth):
            distance += 1
            next_frontier: List[str] = []
            for tid in frontier:
                current = self.query_api.get_by_id(tid)
                if current is None:
                    continue  # a stub has no record to expand further
                for parent_id in current.parent_trial_ids:
                    if parent_id in visited:
                        continue
                    visited.add(parent_id)
                    parent_record = self.query_api.get_by_id(parent_id)
                    if parent_record is None:
                        result.append(LineageNode(parent_id, distance, in_store=False))
                        continue
                    result.append(LineageNode(parent_id, distance, in_store=True, record=parent_record))
                    next_frontier.append(parent_id)
            frontier = next_frontier

        return result

    def descendants(self, trial_id: str, max_depth: Optional[int] = None) -> List[LineageNode]:
        """Walk children downward: immediate children first, then
        grandchildren, etc. [] if trial_id is a leaf. Raises
        TrialNotFoundError if trial_id itself doesn't exist.

        max_depth: stop after this many generations down. None = no limit.
        """
        if self.query_api.get_by_id(trial_id) is None:
            raise TrialNotFoundError(f"no such trial_id: {trial_id!r}")

        result: List[LineageNode] = []
        visited = {trial_id}
        frontier = [trial_id]
        distance = 0

        while frontier and (max_depth is None or distance < max_depth):
            distance += 1
            next_frontier: List[str] = []
            for tid in frontier:
                for child in self.query_api.query(parent_trial_id=tid):
                    if child.trial_id in visited:
                        continue
                    visited.add(child.trial_id)
                    result.append(LineageNode(child.trial_id, distance, in_store=True, record=child))
                    next_frontier.append(child.trial_id)
            frontier = next_frontier

        return result

    def family_tree(
        self,
        trial_id: str,
        ancestor_depth: Optional[int] = None,
        descendant_depth: Optional[int] = None,
    ) -> dict:
        """Convenience: both directions from one call.

        Returns {"root": trial_id, "ancestors": [...], "descendants": [...]},
        each ordered by increasing distance from trial_id.
        """
        return {
            "root": trial_id,
            "ancestors": self.ancestors(trial_id, max_depth=ancestor_depth),
            "descendants": self.descendants(trial_id, max_depth=descendant_depth),
        }
