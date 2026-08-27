"""Durable preregistration records with an irreversible freeze boundary."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping
from uuid import uuid4

from core.compliance.policy_gate import CompliancePolicyGate

from .contracts import B5_EVENT_TYPES, require_human_actor

FROZEN_FIELDS = (
    "allowed_datasets", "allowed_fields", "allowed_operators",
    "allowed_settings_ranges", "max_variants", "max_rounds", "stopping_rule",
    "statistical_budget_allocated", "testPeriod", "brainlabs_start_date",
    "brainlabs_end_date", "target_alpha_type", "target_pyramid_bucket",
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _human(actor: str) -> str:
    return require_human_actor(actor)


@dataclass(frozen=True)
class PreregistrationRecord:
    preregistration_id: str
    hypothesis_version_id: str
    family_id: str
    program_id: str
    fields: Mapping[str, Any]
    state: str = "DRAFT"
    frozen_at: str | None = None
    frozen_by: str | None = None
    rule_bundle_hash: str = ""
    superseded_by: str | None = None
    schema_version: int = 1

    @property
    def test_period(self) -> Any:
        return self.fields.get("testPeriod")


class PreregistrationStore:
    """SQLite-backed policy store; frozen rows are immutable at the DB layer."""

    def __init__(self, entity_store: Any = None, budget_gate: Any = None, *, db_path: str | Path | None = None):
        self.entity_store = entity_store
        self.budget_gate = budget_gate
        selected = db_path or getattr(budget_gate, "db_path", None)
        if selected is None:
            raise ValueError("PreregistrationStore requires a durable db_path or BudgetGate")
        self.db_path = str(selected)
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        connection = self._connect()
        try:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS gov_preregistration (
                    preregistration_id TEXT PRIMARY KEY,
                    family_id TEXT NOT NULL UNIQUE,
                    program_id TEXT NOT NULL,
                    hypothesis_version_id TEXT NOT NULL,
                    fields_json TEXT NOT NULL,
                    state TEXT NOT NULL CHECK(state IN ('DRAFT','FROZEN','SUPERSEDED','ABANDONED')),
                    frozen_at TEXT,
                    frozen_by TEXT,
                    rule_bundle_hash TEXT NOT NULL,
                    superseded_by TEXT,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_gov_prereg_family ON gov_preregistration(family_id);
                CREATE TRIGGER IF NOT EXISTS trg_prereg_no_delete
                    BEFORE DELETE ON gov_preregistration
                    BEGIN SELECT RAISE(ABORT, 'preregistration rows are append-only'); END;
                CREATE TRIGGER IF NOT EXISTS trg_prereg_no_update_frozen
                    BEFORE UPDATE ON gov_preregistration
                    WHEN OLD.frozen_at IS NOT NULL AND NOT (
                        NEW.state = 'SUPERSEDED' AND OLD.state = 'FROZEN' AND
                        NEW.superseded_by IS NOT NULL AND OLD.superseded_by IS NULL AND
                        NEW.preregistration_id IS OLD.preregistration_id AND
                        NEW.family_id IS OLD.family_id AND NEW.program_id IS OLD.program_id AND
                        NEW.hypothesis_version_id IS OLD.hypothesis_version_id AND
                        NEW.fields_json IS OLD.fields_json AND NEW.frozen_at IS OLD.frozen_at AND
                        NEW.frozen_by IS OLD.frozen_by AND NEW.rule_bundle_hash IS OLD.rule_bundle_hash AND
                        NEW.created_at IS OLD.created_at
                    ) AND (
                        NEW.preregistration_id IS NOT OLD.preregistration_id OR
                        NEW.family_id IS NOT OLD.family_id OR NEW.program_id IS NOT OLD.program_id OR
                        NEW.hypothesis_version_id IS NOT OLD.hypothesis_version_id OR
                        NEW.fields_json IS NOT OLD.fields_json OR NEW.state IS NOT OLD.state OR
                        NEW.frozen_at IS NOT OLD.frozen_at OR NEW.frozen_by IS NOT OLD.frozen_by OR
                        NEW.rule_bundle_hash IS NOT OLD.rule_bundle_hash OR
                        NEW.created_at IS NOT OLD.created_at OR
                        (OLD.superseded_by IS NOT NULL AND NEW.superseded_by IS NOT OLD.superseded_by)
                    )
                    BEGIN SELECT RAISE(ABORT, 'frozen preregistration'); END;
                CREATE TABLE IF NOT EXISTS gov_audit_event (
                    event_id TEXT PRIMARY KEY,
                    event_type TEXT NOT NULL,
                    family_id TEXT,
                    program_id TEXT,
                    detail TEXT,
                    created_at TEXT NOT NULL
                );
                """
            )
        finally:
            connection.close()

    def _emit(
        self,
        connection: sqlite3.Connection,
        event_type: str,
        *,
        family_id: str | None = None,
        program_id: str | None = None,
        detail: str | None = None,
    ) -> None:
        if event_type not in B5_EVENT_TYPES:
            raise ValueError(f"unknown B5 event type: {event_type}")
        connection.execute(
            "INSERT INTO gov_audit_event VALUES(?,?,?,?,?,?)",
            (uuid4().hex, event_type, family_id, program_id, detail, _now()),
        )

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.db_path, timeout=30, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA busy_timeout=30000")
        connection.execute("PRAGMA synchronous=NORMAL")
        return connection

    @staticmethod
    def _validate(fields: Mapping[str, Any]) -> None:
        missing = [name for name in FROZEN_FIELDS if name not in fields]
        if missing:
            raise ValueError(f"missing preregistration fields: {missing}")
        variants = int(fields["max_variants"])
        rounds = int(fields["max_rounds"])
        budget = int(fields["statistical_budget_allocated"])
        decision = CompliancePolicyGate().sweep_bounded(
            variants, round_number=rounds, total_for_version=variants * rounds
        )
        if not decision:
            raise ValueError(decision.reason)
        if budget <= 0:
            raise ValueError("statistical budget must be positive")
        if not str(fields["stopping_rule"]).strip():
            raise ValueError("stopping_rule is required")

    @staticmethod
    def _from_row(row: sqlite3.Row) -> PreregistrationRecord:
        return PreregistrationRecord(
            row["preregistration_id"], row["hypothesis_version_id"], row["family_id"],
            row["program_id"], json.loads(row["fields_json"]), row["state"],
            row["frozen_at"], row["frozen_by"], row["rule_bundle_hash"],
            row["superseded_by"], 1,
        )

    def create(
        self, *, hypothesis_version_id: str, family_id: str, program_id: str,
        fields: Mapping[str, Any], rule_bundle_hash: str,
    ) -> PreregistrationRecord:
        self._validate(fields)
        if not rule_bundle_hash:
            raise ValueError("rule_bundle_hash is required")
        record = PreregistrationRecord(
            uuid4().hex, hypothesis_version_id, family_id, program_id,
            dict(fields), rule_bundle_hash=rule_bundle_hash,
        )
        # The family budget is registered first so the preregistration never
        # exists without the budget that bounds it. ``register_family`` is
        # idempotent, so a retry after a failed insert is safe.
        if self.budget_gate is not None:
            self.budget_gate.register_family(
                family_id, program_id=program_id,
                trial_budget=int(fields["statistical_budget_allocated"]),
            )
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                "INSERT INTO gov_preregistration VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (record.preregistration_id, record.family_id, record.program_id,
                 record.hypothesis_version_id, json.dumps(dict(record.fields), sort_keys=True),
                 record.state, None, None, record.rule_bundle_hash, None, _now()),
            )
            self._emit(
                connection, "PreregistrationDrafted",
                family_id=family_id, program_id=program_id,
                detail=f"rule bundle {rule_bundle_hash}",
            )
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()
        return record

    def draft(self, *, program_id: str, hypothesis_version_id: str, family_id: str,
              fields: Mapping[str, Any], rule_bundle_hash: str = "draft") -> PreregistrationRecord:
        return self.create(hypothesis_version_id=hypothesis_version_id, family_id=family_id,
                           program_id=program_id, fields=fields, rule_bundle_hash=rule_bundle_hash)

    def get(self, preregistration_id: str) -> PreregistrationRecord:
        connection = self._connect()
        try:
            row = connection.execute(
                "SELECT * FROM gov_preregistration WHERE preregistration_id=?",
                (preregistration_id,),
            ).fetchone()
        finally:
            connection.close()
        if row is None:
            raise KeyError(preregistration_id)
        return self._from_row(row)

    def for_family(self, family_id: str) -> PreregistrationRecord:
        connection = self._connect()
        try:
            row = connection.execute(
                "SELECT * FROM gov_preregistration WHERE family_id=? ORDER BY created_at DESC LIMIT 1",
                (family_id,),
            ).fetchone()
        finally:
            connection.close()
        if row is None:
            raise KeyError(family_id)
        return self._from_row(row)

    def freeze(self, preregistration_id: str, *, frozen_by: str | None = None,
               actor: str | None = None, now: str | None = None) -> PreregistrationRecord:
        actor_id = _human(actor if actor is not None else frozen_by)
        current = self.get(preregistration_id)
        if current.state != "DRAFT":
            raise ValueError("only a draft preregistration can freeze")
        frozen_at = now or _now()
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            cursor = connection.execute(
                "UPDATE gov_preregistration SET state='FROZEN',frozen_at=?,frozen_by=? "
                "WHERE preregistration_id=? AND state='DRAFT'",
                (frozen_at, actor_id, preregistration_id),
            )
            if cursor.rowcount != 1:
                raise ValueError("preregistration freeze lost compare-and-swap")
            self._emit(
                connection, "PreregistrationFrozen",
                family_id=current.family_id, program_id=current.program_id,
                detail=f"frozen by {actor_id}",
            )
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()
        return self.get(preregistration_id)

    def is_frozen(self, family_id: str) -> bool:
        try:
            return self.for_family(family_id).state == "FROZEN"
        except KeyError:
            return False

    def assert_round_startable(self, preregistration_id: str) -> None:
        if self.get(preregistration_id).state != "FROZEN":
            raise ValueError("an experiment round requires a frozen preregistration")

    def fork(self, preregistration_id: str, *, changes: Mapping[str, Any],
             new_family_id: str | None = None, authorized_by: str | None = None,
             actor: str | None = None, reason: str = "preregistration fork authorized by human") -> PreregistrationRecord:
        current = self.get(preregistration_id)
        if current.state != "FROZEN":
            raise ValueError("only frozen preregistrations fork")
        if len(reason.strip()) < 20:
            raise ValueError("fork reason must be at least 20 characters")
        unknown = tuple(name for name in changes if name not in FROZEN_FIELDS)
        if unknown:
            raise ValueError(
                f"a fork may only change preregistered frozen fields; unknown: {unknown}"
            )
        changed = {name: value for name, value in changes.items()
                   if current.fields.get(name) != value}
        if not changed:
            raise ValueError("fork requires a changed frozen field")
        child_family = new_family_id or uuid4().hex
        if child_family == current.family_id:
            raise ValueError("a fork must create a new family, not reuse the old one")
        child = self.create(
            hypothesis_version_id=current.hypothesis_version_id,
            family_id=child_family, program_id=current.program_id,
            fields={**current.fields, **changed}, rule_bundle_hash=current.rule_bundle_hash,
        )
        frozen_child = self.freeze(
            child.preregistration_id,
            actor=actor or authorized_by,
        )
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                "UPDATE gov_preregistration SET state='SUPERSEDED',superseded_by=? "
                "WHERE preregistration_id=? AND superseded_by IS NULL",
                (frozen_child.preregistration_id, current.preregistration_id),
            )
            self._emit(
                connection, "PreregistrationForked",
                family_id=child_family, program_id=current.program_id,
                detail=(
                    f"forked from family {current.family_id} on "
                    f"{sorted(changed)}; reason: {reason.strip()}"
                ),
            )
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()
        return frozen_child

    def confirmation_fields(self, family_id: str) -> dict[str, Any] | None:
        """Return the frozen confirmation window for the firewall, or None.

        Only a frozen record supplies a window. A draft has nothing to protect
        yet, and treating a draft as authoritative would let the window be
        edited after results are seen.
        """
        from .confirmation_firewall import ConfirmationFirewall

        try:
            record = self.for_family(family_id)
        except KeyError:
            return None
        if record.state not in {"FROZEN", "SUPERSEDED"}:
            return None
        return {
            name: record.fields[name]
            for name in ConfirmationFirewall.FIELDS
            if name in record.fields
        }
