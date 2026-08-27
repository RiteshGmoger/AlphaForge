"""
memory_bank/query_api.py

Module 1.3 -- Memory Bank Query / Read API.

Responsibility: search/filter/retrieve Trial Records by expression,
region, date range, decision status, dataset/operator, lineage, etc.,
so every downstream module (Tracks 2-7) can read Trial Record data
without touching 1.1's storage internals.

Must NOT do (per module spec): no writes, no aggregation/analytics
beyond filtering -- consumers do their own math after fetching. See
the write-safety test in tests/test_memory_bank_query_api.py, which
asserts this class exposes no write-like public methods.

THIS VERSION is wired to the REAL Module 1.1
(storage/trial_record_storage.py -- TrialRecordStorage / TrialRecord),
not the hand-invented mock schema (memory_bank/schemas.py +
storage_interface.py + mock_store.py) this module was originally built
against before 1.1 existed. Those three files have been removed from
this package -- see __init__.py.

Rewiring against the real schema surfaced two gaps. Neither was fixed
by changing storage/trial_record_storage.py (that file is untouched);
both are handled here as conservatively as possible and flagged for a
human decision:

1. Trial enumeration is provided by 1.1's public
   list_trial_ids() method; 1.3 does not read SQLite directly.
2. created_at is a plain ISO-8601 string on the real record, not a
   datetime object (the old mock used datetime). created_after /
   created_before below accept either a datetime or a string; a
   datetime is normalized via .isoformat(). The comparison itself is
   lexical string comparison, which is only safe because every writer
   in this codebase produces the same uniform UTC-offset ISO format
   (see 1.1's utcnow_iso()) -- flagged in case that assumption is ever
   broken by a future writer using a different clock/format.

Field-name note: this module's query() parameters are named to match
what they filter on in the REAL schema -- expression_text (not
expression), datasets_used/operators_used (not datasets/operators),
final_decision (not decision). Anything calling the old mock-era
parameter names (decision=, dataset list membership against tuples,
etc.) will need updating; there was no way to preserve both without
silently filtering on the wrong field.

Upstream / Downstream (per roadmap): sits on top of 1.1; read by
nearly every module in Tracks 2-7.
"""

from __future__ import annotations

from datetime import datetime
from typing import List, Optional, Union

try:
    from storage.trial_record_storage import LLMUsageEvent, TrialRecord, TrialRecordStorage
except ImportError:
    from ..storage.trial_record_storage import LLMUsageEvent, TrialRecord, TrialRecordStorage

_DateLike = Union[str, datetime]


def _normalize_dt(value: Optional[_DateLike]) -> Optional[str]:
    """Turn a datetime into 1.1's ISO-string created_at shape; pass a
    string straight through. See module docstring, gap #2."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.isoformat()
    return value


def _all_trial_ids_ordered(storage: TrialRecordStorage) -> List[str]:
    """Enumerate through 1.1's public read surface."""
    return storage.list_trial_ids()


def _iter_all_trials(storage: TrialRecordStorage):
    for trial_id in _all_trial_ids_ordered(storage):
        record = storage.get_trial(trial_id)
        if record is not None:
            yield record


class MemoryBankQueryAPI:
    """Read-only query surface over 1.1's real TrialRecordStorage.

    Args:
        storage: TrialRecordStorage to read through. If not given, a
            fresh one is opened at db_path -- mirrors
            MemoryBankWriter's constructor shape from 1.2 so the two
            can point at the same store with the same call pattern.
        db_path: Only used when `storage` isn't given.
    """

    def __init__(
        self,
        storage: Optional[TrialRecordStorage] = None,
        db_path: "str" = "generation_two_memory_bank.db",
    ):
        self.storage = storage if storage is not None else TrialRecordStorage(db_path)

    def get_by_id(self, trial_id: str) -> Optional[TrialRecord]:
        """Direct lookup -- delegates straight to 1.1's own get_trial(),
        no need to scan the whole set for this one."""
        return self.storage.get_trial(trial_id)

    def llm_usage(self) -> list[LLMUsageEvent]:
        """Read durable LLM usage events through the 1.3 boundary."""
        return self.storage.list_llm_usage()

    def query(
        self,
        *,
        expression_contains: Optional[str] = None,
        expression_equals: Optional[str] = None,
        region: Optional[str] = None,
        universe: Optional[str] = None,
        created_after: Optional[_DateLike] = None,
        created_before: Optional[_DateLike] = None,
        final_decision: Optional[str] = None,
        dataset: Optional[str] = None,
        operator: Optional[str] = None,
        parent_trial_id: Optional[str] = None,
        hypothesis_version_id: Optional[str] = None,
        tracking_status: Optional[str] = None,
        include_archived: bool = True,
    ) -> List[TrialRecord]:
        """
        Return every Trial Record matching ALL supplied filters (AND
        semantics). Omitted filters are not applied. Results are
        sorted by created_at ascending as a plain presentation
        convenience -- this is ordering, not aggregation/analytics.

        Args:
            expression_contains: case-insensitive substring match
                against expression_text.
            expression_equals: exact match against expression_text.
            region: exact match, e.g. "USA".
            universe: exact match, e.g. "TOP3000".
            created_after / created_before: inclusive bounds on
                created_at. Accepts a datetime or an ISO-8601 string
                (see module docstring, gap #2).
            final_decision: exact match -- "kept" | "rejected" |
                "submitted" (or None, for still-pending trials, though
                filtering specifically for None isn't distinguishable
                from "no filter" here -- pass no filter and inspect
                final_decision on the results if pending trials matter).
            dataset: matched by membership in datasets_used.
            operator: matched by membership in operators_used.
            parent_trial_id: matched by membership in
                parent_trial_ids (lineage).
            tracking_status: exact active-tracking state, ``active`` or
                ``retired``. Retirement does not imply archival/deletion.
            include_archived: when False, excludes records where
                archived_at is set.
        """
        after = _normalize_dt(created_after)
        before = _normalize_dt(created_before)

        results: List[TrialRecord] = []
        for record in _iter_all_trials(self.storage):
            if (
                expression_contains is not None
                and expression_contains.lower() not in record.expression_text.lower()
            ):
                continue
            if expression_equals is not None and record.expression_text != expression_equals:
                continue
            if region is not None and record.region != region:
                continue
            if universe is not None and record.universe != universe:
                continue
            if after is not None and record.created_at < after:
                continue
            if before is not None and record.created_at > before:
                continue
            if final_decision is not None and record.final_decision != final_decision:
                continue
            if dataset is not None and dataset not in record.datasets_used:
                continue
            if operator is not None and operator not in record.operators_used:
                continue
            if parent_trial_id is not None and parent_trial_id not in record.parent_trial_ids:
                continue
            if hypothesis_version_id is not None and record.hypothesis_version_id != hypothesis_version_id:
                continue
            if tracking_status is not None and record.tracking_status != tracking_status:
                continue
            if not include_archived and record.archived_at is not None:
                continue

            results.append(record)

        results.sort(key=lambda r: r.created_at)
        return results
