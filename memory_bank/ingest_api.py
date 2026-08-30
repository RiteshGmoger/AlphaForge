"""
memory_bank/ingest_api.py

Module 1.2 -- Memory Bank Write / Ingest API.

One narrow "log a trial" API that every stage of the loop calls to
append to the Trial Record store, winners and losers alike. Solves:
without a single enforced write path, someone eventually skips logging
a loser and quietly breaks DSR/PBO.

THIS VERSION is wired to the REAL Module 1.1
(storage/trial_record_storage.py -- TrialRecordStorage / TrialRecord),
not a mock. memory_bank/mock_trial_store.py has been removed from this
package, per its own docstring's instruction ("scaffolding... should
be deleted then, not merged into 1.1") now that a real store exists.

Rewiring against the real schema surfaced four places where the
original design (built against the mock, before 1.1 existed) doesn't
hold against what 1.1 actually shipped. None of these were fixed by
changing storage/trial_record_storage.py -- that file is untouched.
Flagged here for a human decision, and handled as conservatively as
possible (raise with a clear message) in the meantime:

1. No `extra` catch-all. The mock had one so no field was ever
   silently dropped. Real 1.1's TrialRecord is a fixed dataclass with
   no such slot. A payload key outside TRIAL_RECORD_FIELDS now raises
   UnknownTrialFieldError instead of being silently discarded or
   misfiled -- "never drop a write" extended to "never drop a field."
2. Write-once vs. updatable fields. Per 1.1's own docstring,
   critic_verdict, defender_verdict, explainer_verdict, leakage_verdict, final_decision, metrics,
   pnl_series, archived_at, retention_tier, tracking_status can change after create_trial().
   Everything else (expression_text, datasets_used, operators_used,
   region, universe, hypothesis_text, pnl_series, parent_trial_ids) is
   write-once. The original design assumed any field could be filled
   in later via patch. Attempting to patch a write-once field now
   raises FieldNotPatchableError naming exactly which field(s).
3. pnl_series is {date_iso: pnl}, not a bare list. The old mock
   accepted a plain list. A list now raises a clear ValueError at
   create time instead of failing deep inside 1.1's storage engine
   with an unrelated AttributeError.
4. Agent verdict reasoning lives inside each verdict dictionary, including
   critic_verdict, defender_verdict, explainer_verdict, and leakage_verdict.
   verdict dict itself (e.g. {"verdict": "pass", "reasoning": "..."}),
   not in separate *_reasoning fields -- the mock had those as
   top-level fields; 1.1 doesn't, so they're now unknown fields (see
   #1) rather than silently merged in on the caller's behalf.

Upstream/Downstream (per roadmap): sits above decision_recorder.py /
audit_logger.py -- doesn't replace them -- feeds 1.1's store; called by
Critic (2.1), Defender (2.2 + sub-checks), Rule Engine (1.6), Planner
(2.14), Research Notebook (1.8).
"""

from __future__ import annotations

import logging
import sqlite3
from pathlib import Path
from typing import Any, Dict, Optional

try:
    from storage.trial_record_storage import (
        LLMUsageEvent, TrialRecord, TrialRecordStorage, new_trial_id, utcnow_iso,
    )
except ImportError:
    from ..storage.trial_record_storage import (
        LLMUsageEvent, TrialRecord, TrialRecordStorage, new_trial_id, utcnow_iso,
    )

logger = logging.getLogger(__name__)

# Every field on 1.1's real TrialRecord dataclass -- the actual Trial
# Record contract, not a re-derived guess.
TRIAL_RECORD_FIELDS = tuple(TrialRecord.__dataclass_fields__.keys())

# Fields updatable after create_trial(), read directly off 1.1's own
# TrialRecordStorage rather than re-typed here, so the two can't drift
# silently if 1.1's updatable set ever changes. (Reaching into a
# leading-underscore attribute across the module boundary is a minor
# smell -- worth 1.1 exposing this as public if the coupling is meant
# to be permanent.)
UPDATABLE_FIELDS = TrialRecordStorage._UPDATABLE_FIELDS

_NEVER_IN_PATCH = ("trial_id", "created_at")


class TrialNotFoundError(KeyError):
    """Raised when log_trial(trial_id=...) doesn't match an existing
    record. Subclasses KeyError so `except KeyError` still works."""


class UnknownTrialFieldError(ValueError):
    """Raised when a payload key isn't part of 1.1's real Trial Record
    contract. 1.1 has no catch-all field, so it can't be preserved
    silently -- see module docstring, gap #1."""


class FieldNotPatchableError(ValueError):
    """Raised when log_trial(trial_id=...) tries to change a field that
    1.1 only allows setting at create_trial() time. See module
    docstring, gap #2."""


class MemoryBankWriter:
    """
    Binds one TrialRecordStorage so callers don't have to pass a store
    at every call site. Construct one (or use the module-level
    `log_trial` convenience function, which lazily makes a default
    one) and call `log_trial` from any pipeline stage.

    Args:
        storage: TrialRecordStorage to write through. If not given, a
            fresh one is opened at db_path.
        db_path: Only used when `storage` isn't given.
    """

    def __init__(
        self,
        storage: Optional[TrialRecordStorage] = None,
        db_path: "str | Path" = "generation_two_memory_bank.db",
    ):
        self.storage = storage if storage is not None else TrialRecordStorage(db_path)

    def log_trial(self, payload: Dict[str, Any], trial_id: Optional[str] = None) -> str:
        """
        Append a trial write.

        Args:
            payload: a populated/partial Trial Record payload, using
                1.1's real field names (expression_text, datasets_used,
                operators_used, region, universe, hypothesis_text,
                metrics, pnl_series, critic_verdict, defender_verdict,
                explainer_verdict, leakage_verdict,
                prompt_config_version, final_decision, parent_trial_ids,
                archived_at, retention_tier, tracking_status,
                simulation_path, quota_cost, parent_simulation_id,
                child_index). A key outside that set
                raises UnknownTrialFieldError.

                The last four are B7's multisim provenance (B7.md §12 rows 5-6)
                and are all optional and nullable: a single-simulation trial, and
                every trial written before B7, leaves all four None. They are
                accepted here rather than only at create time because the legacy
                flow writes the Trial Record at screening -- before the POST --
                so none of the four is knowable yet at creation.
            trial_id:
                - None: create a new record. A fresh trial_id is
                  generated (unless payload already carries one under
                  the "trial_id" key) and returned.
                - given: patch the existing record. Only
                  critic_verdict, defender_verdict, explainer_verdict,
                  leakage_verdict, final_decision,
                  metrics, pnl_series, archived_at, retention_tier,
                  tracking_status, simulation_path, quota_cost,
                  parent_simulation_id and child_index can be changed
                  this way -- everything else is write-once in 1.1
                  (see module docstring, gap #2) and raises
                  FieldNotPatchableError. Raises TrialNotFoundError if
                  trial_id doesn't exist.

        Returns:
            The trial_id (new or existing). Never returns without a
            successful write; failures raise instead of returning a
            sentinel.
        """
        self._reject_unknown_fields(payload)
        if trial_id is None:
            return self._create(payload)
        return self._patch(trial_id, payload)

    def log_llm_usage(self, event: LLMUsageEvent) -> str:
        return self.storage.record_llm_usage(event)

    def _create(self, payload: Dict[str, Any]) -> str:
        known = dict(payload)
        trial_id = known.pop("trial_id", None) or new_trial_id()
        created_at = known.pop("created_at", None) or utcnow_iso()

        # 1.1's expression_text has no default -- it must be a str at
        # construction. Defaulting to "" rather than rejecting the
        # payload keeps 1.2's "never reject an incomplete payload"
        # promise; flagged as worth confirming against 1.1's intent.
        known.setdefault("expression_text", "")

        if "pnl_series" in known and not isinstance(known["pnl_series"], dict):
            raise ValueError(
                "pnl_series must be a {date_iso: pnl} dict to match 1.1's "
                f"real schema (got {type(known['pnl_series']).__name__}). "
                "The old mock accepted a plain list; the real store keys "
                "PnL by date."
            )

        record = TrialRecord(trial_id=trial_id, created_at=created_at, **known)
        try:
            self.storage.create_trial(record)
        except sqlite3.IntegrityError as e:
            raise ValueError(f"trial_id collision: {trial_id!r} already exists") from e
        logger.debug(f"Logged new trial {trial_id}")
        return trial_id

    def _patch(self, trial_id: str, payload: Dict[str, Any]) -> str:
        if self.storage.get_trial(trial_id) is None:
            raise TrialNotFoundError(
                f"log_trial(trial_id={trial_id!r}) but no such trial exists "
                "yet. Pass trial_id=None to create a new record, or double "
                "check the id you're patching."
            )

        changes = {k: v for k, v in payload.items() if k not in _NEVER_IN_PATCH}
        not_patchable = sorted(set(changes) - set(UPDATABLE_FIELDS))
        if not_patchable:
            raise FieldNotPatchableError(
                f"log_trial(trial_id={trial_id!r}, ...) tried to change "
                f"{not_patchable}, but 1.1 only allows updating "
                f"{sorted(UPDATABLE_FIELDS)} after creation -- everything "
                "else is write-once at create_trial() time. See module "
                "docstring, gap #2."
            )
        if not changes:
            return trial_id

        self.storage.update_trial(trial_id, **changes)
        logger.debug(f"Patched trial {trial_id}: {sorted(changes)}")
        return trial_id

    def _reject_unknown_fields(self, payload: Dict[str, Any]) -> None:
        unknown = set(payload) - set(TRIAL_RECORD_FIELDS)
        if unknown:
            raise UnknownTrialFieldError(
                "log_trial payload has field(s) outside 1.1's real Trial "
                f"Record contract: {sorted(unknown)}. Known fields: "
                f"{sorted(TRIAL_RECORD_FIELDS)}. If you're using the old "
                "mock's field names -- expression, datasets, operators, "
                "hypothesis, critic_reasoning, defender_reasoning -- switch "
                "to expression_text, datasets_used, operators_used, "
                "hypothesis_text; reasoning goes inside the "
                "corresponding verdict dict itself."
            )


_default_writer: Optional[MemoryBankWriter] = None


def _get_default_writer() -> MemoryBankWriter:
    global _default_writer
    if _default_writer is None:
        _default_writer = MemoryBankWriter()
    return _default_writer


def log_trial(payload: Dict[str, Any], trial_id: Optional[str] = None) -> str:
    """Module-level convenience wrapper around
    MemoryBankWriter().log_trial -- see that method's docstring for
    full behavior. Uses a lazily-created default writer/store; build
    your own MemoryBankWriter(storage=...) instead if you need a
    specific store (e.g. a per-test temp database)."""
    return _get_default_writer().log_trial(payload, trial_id)
