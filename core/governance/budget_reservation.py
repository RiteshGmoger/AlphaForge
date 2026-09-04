"""Binding family and program statistical-budget reservations for B5."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Mapping, Sequence
from uuid import uuid4

from .reason_codes import RefusalReason, Remedy


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class _Exhausted(Exception):
    """Internal signal: budget was refused inside a write transaction.

    It exists so the transaction can roll back cleanly and the refusal event can
    then be written on its own transaction, rather than being rolled back with
    the attempt it was recording.
    """

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class Refusal:
    reason: str
    family_id: str
    requested: int
    family_remaining: int
    program_remaining: int
    reason_code: str = "BUDGET_EXHAUSTED"
    remedy: str = "REQUEST_REAUTHORISATION"
    at: str = ""

    @property
    def allowed(self) -> bool:
        return False

    def __bool__(self) -> bool:
        return False


@dataclass(frozen=True)
class Reservation:
    reservation_id: str
    family_id: str
    program_id: str
    trials: int
    state: str = "RESERVED"
    path: str = "UNKNOWN"
    expires_at: str | None = None
    idempotency_key: str | None = None
    budget_snapshot: Mapping[str, Any] | None = None

    @property
    def trials_reserved(self) -> int:
        return self.trials

    @property
    def allowed(self) -> bool:
        return True

    def __bool__(self) -> bool:
        return True


@dataclass(frozen=True)
class BudgetState:
    family_id: str
    allocated: int
    reserved: int
    consumed: int
    remaining: int
    status: str
    reauthorizations: int = 0
    quarter: str | None = None
    alpha: float | None = None
    alpha_citation: str | None = None
    as_of: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @property
    def reserved_open(self) -> int:
        return self.reserved

    @property
    def available(self) -> int:
        return self.remaining

    @property
    def exhausted(self) -> bool:
        return self.status in {"exhausted", "over_budget"}


@dataclass(frozen=True)
class ProgramBudgetState:
    program_id: str
    allocated: int
    reserved: int
    consumed: int
    remaining: int
    status: str
    quarter: str | None = None
    program_alpha: float | None = None
    as_of: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @property
    def exhausted(self) -> bool:
        return self.status in {"exhausted", "over_budget"}


class BudgetGate:
    """Durable, atomic gate over family and program trial counts.

    Inputs are family identities and requested attempt counts. Outputs are an
    explicit reservation or refusal. This proves only that the configured search
    budget is available; it does not prove alpha quality or calibrated FWER.
    """

    def __init__(
        self,
        db_path: str | Path,
        *,
        program_trial_budget: int = 100,
        quartermaster_db_path: str | Path | None = None,
    ) -> None:
        if isinstance(program_trial_budget, bool) or program_trial_budget <= 0:
            raise ValueError("program_trial_budget must be positive")
        self.db_path = str(db_path)
        self.default_program_trial_budget = int(program_trial_budget)
        self.quartermaster_db_path = (
            str(quartermaster_db_path) if quartermaster_db_path is not None else None
        )
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        connection = self._connect()
        try:
            self._migrate(connection)
        finally:
            connection.close()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.db_path, timeout=30, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA synchronous=NORMAL")
        connection.execute("PRAGMA busy_timeout=30000")
        return connection

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def _migrate(self, connection: sqlite3.Connection) -> None:
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS gov_budget_program (
                program_id TEXT PRIMARY KEY,
                allocated INTEGER NOT NULL CHECK(allocated > 0),
                created_at TEXT NOT NULL,
                provisional INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS gov_budget_allocation (
                family_id TEXT PRIMARY KEY,
                program_id TEXT NOT NULL,
                allocated INTEGER NOT NULL CHECK(allocated > 0),
                reauthorizations INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                FOREIGN KEY(program_id) REFERENCES gov_budget_program(program_id)
            );
            CREATE TABLE IF NOT EXISTS gov_budget_reservation (
                reservation_id TEXT PRIMARY KEY,
                family_id TEXT NOT NULL,
                program_id TEXT NOT NULL,
                trials INTEGER NOT NULL CHECK(trials > 0),
                remaining INTEGER NOT NULL CHECK(remaining >= 0),
                state TEXT NOT NULL CHECK(state IN ('RESERVED','CONSUMED','RELEASED','EXPIRED')),
                reference_id TEXT,
                path TEXT NOT NULL DEFAULT 'UNKNOWN',
                expires_at TEXT,
                idempotency_key TEXT,
                release_reason TEXT,
                created_at TEXT NOT NULL,
                FOREIGN KEY(family_id) REFERENCES gov_budget_allocation(family_id)
            );
            CREATE TABLE IF NOT EXISTS gov_attempt_ledger (
                attempt_id TEXT PRIMARY KEY,
                reservation_id TEXT,
                family_id TEXT NOT NULL,
                program_id TEXT NOT NULL,
                outcome TEXT NOT NULL,
                simulation_path TEXT NOT NULL,
                config_hash TEXT,
                reason TEXT,
                consumed INTEGER NOT NULL CHECK(consumed IN (0,1)),
                created_at TEXT NOT NULL,
                attempt_key TEXT,
                UNIQUE(family_id, attempt_key),
                FOREIGN KEY(family_id) REFERENCES gov_budget_allocation(family_id)
            );
            CREATE TABLE IF NOT EXISTS gov_audit_event (
                event_id TEXT PRIMARY KEY,
                event_type TEXT NOT NULL,
                family_id TEXT,
                program_id TEXT,
                detail TEXT,
                created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_gov_audit_family
                ON gov_audit_event(family_id);
            CREATE TRIGGER IF NOT EXISTS trg_gov_audit_append_only
                BEFORE UPDATE ON gov_audit_event
                BEGIN SELECT RAISE(ABORT, 'audit events are append-only'); END;
            CREATE TRIGGER IF NOT EXISTS trg_gov_audit_no_delete
                BEFORE DELETE ON gov_audit_event
                BEGIN SELECT RAISE(ABORT, 'audit events are append-only'); END;
            CREATE TABLE IF NOT EXISTS gov_reauthorisation (
                reauthorization_id TEXT PRIMARY KEY,
                family_id TEXT NOT NULL,
                additional_trials INTEGER NOT NULL CHECK(additional_trials > 0),
                approver TEXT NOT NULL,
                reason TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY(family_id) REFERENCES gov_budget_allocation(family_id)
            );
            CREATE INDEX IF NOT EXISTS idx_governance_attempt_family
                ON gov_attempt_ledger(family_id);
            CREATE INDEX IF NOT EXISTS idx_governance_reservation_reference
                ON gov_budget_reservation(reference_id);
            CREATE TRIGGER IF NOT EXISTS trg_gov_reauthorisation_append_only
                BEFORE UPDATE ON gov_reauthorisation
                BEGIN SELECT RAISE(ABORT, 'reauthorisation rows are append-only'); END;
            CREATE TRIGGER IF NOT EXISTS trg_gov_reauthorisation_no_delete
                BEFORE DELETE ON gov_reauthorisation
                BEGIN SELECT RAISE(ABORT, 'reauthorisation rows are append-only'); END;
            """
        )
        reservation_columns = {
            row[1]
            for row in connection.execute(
                "PRAGMA table_info(gov_budget_reservation)"
            )
        }
        if "remaining" not in reservation_columns:
            connection.execute(
                "ALTER TABLE gov_budget_reservation "
                "ADD COLUMN remaining INTEGER NOT NULL DEFAULT 0"
            )
            connection.execute(
                "UPDATE gov_budget_reservation SET remaining=trials "
                "WHERE state='RESERVED'"
            )
        if "reference_id" not in reservation_columns:
            connection.execute(
                "ALTER TABLE gov_budget_reservation ADD COLUMN reference_id TEXT"
            )
        for name, ddl in (("path", "TEXT NOT NULL DEFAULT 'UNKNOWN'"),
                          ("expires_at", "TEXT"), ("idempotency_key", "TEXT"),
                          ("release_reason", "TEXT")):
            if name not in reservation_columns:
                connection.execute(f"ALTER TABLE gov_budget_reservation ADD COLUMN {name} {ddl}")
        connection.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_gov_reservation_idempotency "
            "ON gov_budget_reservation(idempotency_key)"
        )
        program_columns = {
            row[1] for row in connection.execute("PRAGMA table_info(gov_budget_program)")
        }
        if "provisional" not in program_columns:
            connection.execute(
                "ALTER TABLE gov_budget_program "
                "ADD COLUMN provisional INTEGER NOT NULL DEFAULT 0"
            )
        self._migrate_attempt_ledger(connection)
        self._install_attempt_triggers(connection)
        connection.commit()

    @staticmethod
    def _install_attempt_triggers(connection: sqlite3.Connection) -> None:
        """Make the attempt ledger append-only at the database layer.

        Installed after ``_migrate_attempt_ledger`` on purpose: that migration
        drops and renames the table, and SQLite drops a table's triggers with it.
        An attempt row that can be edited or deleted is not a count of the search,
        so I3 is enforced here rather than trusted to callers.
        """
        connection.executescript(
            """
            CREATE TRIGGER IF NOT EXISTS trg_gov_attempt_append_only
                BEFORE UPDATE ON gov_attempt_ledger
                BEGIN SELECT RAISE(ABORT, 'attempt rows are append-only'); END;
            CREATE TRIGGER IF NOT EXISTS trg_gov_attempt_no_delete
                BEFORE DELETE ON gov_attempt_ledger
                BEGIN SELECT RAISE(ABORT, 'attempt rows are append-only'); END;
            """
        )

    @staticmethod
    def _migrate_attempt_ledger(connection: sqlite3.Connection) -> None:
        """Replace the old config-hash UNIQUE with explicit retry idempotency.

        The original ``UNIQUE(family_id, config_hash, outcome, simulation_path)``
        made a genuine re-run of an already-tried configuration statistically
        free, because the second attempt matched an existing row and returned it
        instead of consuming budget. Only a cache hit is "the same trial
        retrieved"; a real repeat is a real trial. Crash-retry safety now comes
        from a caller-supplied ``attempt_key`` instead of an implicit collision.
        """
        columns = {
            row[1] for row in connection.execute("PRAGMA table_info(gov_attempt_ledger)")
        }
        if not columns or "attempt_key" in columns:
            return
        connection.execute("PRAGMA foreign_keys=OFF")
        try:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                """CREATE TABLE gov_attempt_ledger_migrated (
                    attempt_id TEXT PRIMARY KEY,
                    reservation_id TEXT,
                    family_id TEXT NOT NULL,
                    program_id TEXT NOT NULL,
                    outcome TEXT NOT NULL,
                    simulation_path TEXT NOT NULL,
                    config_hash TEXT,
                    reason TEXT,
                    consumed INTEGER NOT NULL CHECK(consumed IN (0,1)),
                    created_at TEXT NOT NULL,
                    attempt_key TEXT,
                    UNIQUE(family_id, attempt_key),
                    FOREIGN KEY(family_id) REFERENCES gov_budget_allocation(family_id)
                )"""
            )
            connection.execute(
                """INSERT INTO gov_attempt_ledger_migrated(
                    attempt_id,reservation_id,family_id,program_id,outcome,
                    simulation_path,config_hash,reason,consumed,created_at,attempt_key
                ) SELECT attempt_id,reservation_id,family_id,program_id,outcome,
                    simulation_path,config_hash,reason,consumed,created_at,NULL
                  FROM gov_attempt_ledger"""
            )
            connection.execute("DROP TABLE gov_attempt_ledger")
            connection.execute(
                "ALTER TABLE gov_attempt_ledger_migrated RENAME TO gov_attempt_ledger"
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_governance_attempt_family "
                "ON gov_attempt_ledger(family_id)"
            )
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.execute("PRAGMA foreign_keys=ON")

    def _emit_standalone(
        self,
        event_type: str,
        *,
        family_id: str | None = None,
        program_id: str | None = None,
        detail: str | None = None,
    ) -> None:
        """Append an event on its own transaction.

        Refusal events raised from inside a write transaction would otherwise be
        rolled back with the attempt that provoked them, so the one moment a
        reviewer most needs a record would be the one moment none exists. This
        must only be called after the surrounding transaction has ended.
        """
        with self.transaction() as connection:
            self._emit(
                connection,
                event_type,
                family_id=family_id,
                program_id=program_id,
                detail=detail,
            )

    def _emit(
        self,
        connection: sqlite3.Connection,
        event_type: str,
        *,
        family_id: str | None = None,
        program_id: str | None = None,
        detail: str | None = None,
    ) -> None:
        """Append one B5 governance event, name-checked against the vocabulary."""
        from .contracts import B5_EVENT_TYPES

        if event_type not in B5_EVENT_TYPES:
            raise ValueError(f"unknown B5 event type: {event_type}")
        connection.execute(
            "INSERT INTO gov_audit_event VALUES(?,?,?,?,?,?)",
            (uuid4().hex, event_type, family_id, program_id, detail, now_iso()),
        )

    def events(
        self, *, family_id: str | None = None, event_type: str | None = None
    ) -> list[dict[str, Any]]:
        """Read the append-only governance event stream."""
        clauses, parameters = [], []
        if family_id is not None:
            clauses.append("family_id=?")
            parameters.append(family_id)
        if event_type is not None:
            clauses.append("event_type=?")
            parameters.append(event_type)
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        connection = self._connect()
        try:
            return [
                dict(row)
                for row in connection.execute(
                    "SELECT * FROM gov_audit_event"
                    f"{where} ORDER BY created_at,event_id",
                    tuple(parameters),
                ).fetchall()
            ]
        finally:
            connection.close()

    def register_program(
        self,
        program_id: str,
        *,
        trial_budget: int | None = None,
        provisional: bool = False,
    ) -> ProgramBudgetState:
        """Register a program-wide FWER budget.

        A program auto-created as a side effect of ``register_family`` is
        *provisional*: it carries the gate's default budget only because a
        family needed a parent. The first explicit ``register_program`` may
        still set the real number. Once explicitly registered, the budget is
        immutable and only ``reauthorize`` semantics may raise a family's share.
        """
        budget = (
            self.default_program_trial_budget
            if trial_budget is None
            else int(trial_budget)
        )
        if not program_id or budget <= 0:
            raise ValueError("program_id and positive trial budget are required")
        with self.transaction() as connection:
            row = connection.execute(
                "SELECT allocated,provisional FROM gov_budget_program WHERE program_id=?",
                (program_id,),
            ).fetchone()
            if row is None:
                connection.execute(
                    "INSERT INTO gov_budget_program VALUES(?,?,?,?)",
                    (program_id, budget, now_iso(), int(bool(provisional))),
                )
                self._emit(
                    connection,
                    "BudgetAllocated",
                    program_id=program_id,
                    detail=f"program budget {budget}"
                    + (" (provisional)" if provisional else ""),
                )
            elif trial_budget is None:
                pass
            elif int(row["allocated"]) == budget:
                if int(row["provisional"]):
                    connection.execute(
                        "UPDATE gov_budget_program SET provisional=0 WHERE program_id=?",
                        (program_id,),
                    )
            elif int(row["provisional"]):
                consumed = int(
                    connection.execute(
                        "SELECT COALESCE(sum(consumed),0) FROM gov_attempt_ledger "
                        "WHERE program_id=?",
                        (program_id,),
                    ).fetchone()[0]
                )
                reserved = int(
                    connection.execute(
                        "SELECT COALESCE(sum(remaining),0) FROM gov_budget_reservation "
                        "WHERE program_id=? AND state='RESERVED'",
                        (program_id,),
                    ).fetchone()[0]
                )
                if budget < consumed + reserved:
                    raise ValueError(
                        "explicit program budget is below capacity already committed"
                    )
                connection.execute(
                    "UPDATE gov_budget_program SET allocated=?,provisional=0 "
                    "WHERE program_id=?",
                    (budget, program_id),
                )
                self._emit(
                    connection,
                    "BudgetAllocated",
                    program_id=program_id,
                    detail=f"provisional program budget replaced with {budget}",
                )
            else:
                raise ValueError(
                    "program budget is immutable after registration; "
                    "create a new program or explicit policy version"
                )
        return self.program_state(program_id)

    def register_family(
        self, family_id: str, *, program_id: str, trial_budget: int
    ) -> BudgetState:
        if (
            not family_id
            or not program_id
            or isinstance(trial_budget, bool)
            or trial_budget <= 0
        ):
            raise ValueError(
                "family_id, program_id, and positive trial budget are required"
            )
        self.register_program(program_id, provisional=True)
        with self.transaction() as connection:
            row = connection.execute(
                "SELECT program_id,allocated FROM gov_budget_allocation WHERE family_id=?",
                (family_id,),
            ).fetchone()
            if row is None:
                connection.execute(
                    "INSERT INTO gov_budget_allocation VALUES(?,?,?,?,?)",
                    (family_id, program_id, int(trial_budget), 0, now_iso()),
                )
                self._emit(
                    connection,
                    "BudgetAllocated",
                    family_id=family_id,
                    program_id=program_id,
                    detail=f"family budget {int(trial_budget)}",
                )
            elif row["program_id"] != program_id or int(row["allocated"]) != int(
                trial_budget
            ):
                raise ValueError("family ownership and initial budget are immutable")
        return self.state(family_id)

    def reauthorize(
        self,
        family_id: str,
        *,
        additional_trials: int,
        approver: str,
        reason: str,
    ) -> BudgetState:
        """Raise a family's limit on a recorded human authorisation.

        ``REAUTHORISE_FAMILY_BUDGET`` is a human-only command: an automation that
        can top up its own budget has no budget. The approver is therefore
        validated, not merely required to be non-blank.
        """
        from .contracts import require_human_actor

        if additional_trials <= 0 or len(reason.strip()) < 20:
            raise ValueError(
                "reauthorization requires positive trials, a human approver, and a 20-character reason"
            )
        approver = require_human_actor(approver)
        with self.transaction() as connection:
            cursor = connection.execute(
                "UPDATE gov_budget_allocation "
                "SET allocated=allocated+?,reauthorizations=reauthorizations+1 "
                "WHERE family_id=?",
                (additional_trials, family_id),
            )
            if cursor.rowcount != 1:
                raise KeyError(family_id)
            connection.execute(
                "INSERT INTO gov_reauthorisation VALUES(?,?,?,?,?,?)",
                (
                    uuid4().hex,
                    family_id,
                    additional_trials,
                    approver,
                    reason,
                    now_iso(),
                ),
            )
            self._emit(
                connection,
                "BudgetReauthorised",
                family_id=family_id,
                detail=f"+{additional_trials} approved by {approver}",
            )
        return self.state(family_id)

    def _sync_quartermaster_attempts(
        self, connection: sqlite3.Connection, family_id: str, program_id: str
    ) -> None:
        """Import B3 remote attempts for this family so both halves are counted.

        The Quartermaster tables may live in the governance database or in a
        separate file. Both are supported: when the paths resolve to the same
        file the rows are read through the open transaction, because opening a
        second write-blocked connection to the same file would deadlock.
        """
        if not self.quartermaster_db_path:
            return
        path = Path(self.quartermaster_db_path)
        same_file = path.exists() and path.resolve() == Path(self.db_path).resolve()
        if not path.exists():
            return
        if same_file:
            source: sqlite3.Connection | None = None
            reader = connection
        else:
            source = sqlite3.connect(str(path), timeout=30)
            source.row_factory = sqlite3.Row
            reader = source
        try:
            table = reader.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' "
                "AND name='qm_attempt_ledger'"
            ).fetchone()
            if table is None:
                return
            rows = reader.execute(
                "SELECT * FROM qm_attempt_ledger WHERE family_id=?",
                (family_id,),
            ).fetchall()
        finally:
            if source is not None:
                source.close()
        for row in rows:
            connection.execute(
                """INSERT OR IGNORE INTO gov_attempt_ledger(
                    attempt_id,reservation_id,family_id,program_id,outcome,
                    simulation_path,config_hash,reason,consumed,created_at,attempt_key
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    f"b3:{row['attempt_id']}",
                    None,
                    family_id,
                    program_id,
                    row["outcome"],
                    row["simulation_path"],
                    None,
                    "imported from B3 qm_attempt_ledger",
                    1,
                    row["recorded_at"],
                    f"b3:{row['attempt_id']}",
                ),
            )

    @staticmethod
    def _usage(
        connection: sqlite3.Connection, family_id: str, program_id: str
    ) -> tuple[int, int]:
        family_reserved = int(
            connection.execute(
                "SELECT COALESCE(sum(remaining),0) FROM gov_budget_reservation "
                "WHERE family_id=? AND state='RESERVED'",
                (family_id,),
            ).fetchone()[0]
        )
        family_consumed = int(
            connection.execute(
                "SELECT COALESCE(sum(consumed),0) FROM gov_attempt_ledger "
                "WHERE family_id=?",
                (family_id,),
            ).fetchone()[0]
        )
        program_reserved = int(
            connection.execute(
                "SELECT COALESCE(sum(remaining),0) FROM gov_budget_reservation "
                "WHERE program_id=? AND state='RESERVED'",
                (program_id,),
            ).fetchone()[0]
        )
        program_consumed = int(
            connection.execute(
                "SELECT COALESCE(sum(consumed),0) FROM gov_attempt_ledger "
                "WHERE program_id=?",
                (program_id,),
            ).fetchone()[0]
        )
        return family_reserved + family_consumed, program_reserved + program_consumed

    def _reserve_locked(
        self,
        connection: sqlite3.Connection,
        family_id: str,
        trials: int,
        *,
        reference_id: str | None = None,
        path: str = "UNKNOWN",
        idempotency_key: str | None = None,
        expires_at: str | None = None,
    ) -> Reservation | Refusal:
        family = connection.execute(
            "SELECT * FROM gov_budget_allocation WHERE family_id=?", (family_id,)
        ).fetchone()
        if family is None:
            raise KeyError(family_id)
        program = connection.execute(
            "SELECT * FROM gov_budget_program WHERE program_id=?",
            (family["program_id"],),
        ).fetchone()
        self._sync_quartermaster_attempts(
            connection, family_id, family["program_id"]
        )
        family_used, program_used = self._usage(
            connection, family_id, family["program_id"]
        )
        family_remaining = int(family["allocated"]) - family_used
        program_remaining = int(program["allocated"]) - program_used
        if trials > family_remaining or trials > program_remaining:
            program_bound = trials > program_remaining
            # §8.3's remedy column, which used to be a class default sent for every cause. The
            # three answers are genuinely different and two of them were wrong: re-authorising the
            # family cannot clear a *program* ceiling — in that case the family still has every
            # trial it was given — and a negative remainder means the ledger and the allocation
            # disagree, where granting more budget would stack trials on an arithmetic error.
            corrupt = family_remaining < 0 or program_remaining < 0
            if corrupt:
                reason_code = RefusalReason.BUDGET_STATE_CORRUPT
                remedy = Remedy.NONE
            elif program_bound:
                reason_code = RefusalReason.PROGRAM_BUDGET_EXHAUSTED
                remedy = Remedy.REQUEST_REAUTHORISATION
            else:
                reason_code = RefusalReason.BUDGET_EXHAUSTED
                remedy = Remedy.REQUEST_REAUTHORISATION
            self._emit(
                connection,
                "BudgetStateCorrupt"
                if corrupt
                else "ProgramBudgetExhausted"
                if program_bound
                else "BudgetRefused",
                family_id=family_id,
                program_id=family["program_id"],
                detail=(
                    f"requested {trials}; family remaining {max(0, family_remaining)}; "
                    f"program remaining {max(0, program_remaining)}"
                ),
            )
            return Refusal(
                "statistical budget exhausted",
                family_id,
                trials,
                max(0, family_remaining),
                max(0, program_remaining),
                reason_code=reason_code.value,
                remedy=remedy.value,
                at=now_iso(),
            )
        reservation_id = uuid4().hex
        connection.execute(
            """INSERT INTO gov_budget_reservation(
                reservation_id,family_id,program_id,trials,remaining,state,
                reference_id,path,expires_at,idempotency_key,release_reason,created_at
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                reservation_id,
                family_id,
                family["program_id"],
                trials,
                trials,
                "RESERVED",
                reference_id,
                path,
                expires_at,
                idempotency_key,
                None,
                now_iso(),
            ),
        )
        return Reservation(
            reservation_id, family_id, family["program_id"], trials,
            path=path, expires_at=expires_at, idempotency_key=idempotency_key,
        )

    def reserve(
        self, family_id: str, trials: int, *, reference_id: str | None = None,
        path: str = "UNKNOWN", idempotency_key: str | None = None,
        expires_at: str | None = None, now: str | None = None,
    ) -> Reservation | Refusal:
        if isinstance(trials, bool) or trials <= 0:
            raise ValueError("trials must be positive")
        with self.transaction() as connection:
            if idempotency_key:
                existing = connection.execute(
                    "SELECT * FROM gov_budget_reservation WHERE idempotency_key=?",
                    (idempotency_key,),
                ).fetchone()
                if existing is not None:
                    return Reservation(existing["reservation_id"], existing["family_id"], existing["program_id"], existing["trials"], existing["state"], existing["path"], existing["expires_at"], existing["idempotency_key"])
            return self._reserve_locked(
                connection, family_id, trials, reference_id=reference_id,
                path=path, idempotency_key=idempotency_key, expires_at=expires_at,
            )

    def bind_reference(self, reservation_id: str, reference_id: str) -> None:
        if not reference_id.strip():
            raise ValueError("reference_id is required")
        with self.transaction() as connection:
            cursor = connection.execute(
                "UPDATE gov_budget_reservation SET reference_id=? "
                "WHERE reservation_id=? AND state='RESERVED'",
                (reference_id, reservation_id),
            )
            if cursor.rowcount != 1:
                raise KeyError(reservation_id)

    def reservation_for_reference(self, reference_id: str) -> Reservation | None:
        connection = self._connect()
        try:
            row = connection.execute(
                "SELECT * FROM gov_budget_reservation "
                "WHERE reference_id=? AND state='RESERVED' "
                "ORDER BY created_at DESC LIMIT 1",
                (reference_id,),
            ).fetchone()
            if row is None:
                return None
            return Reservation(
                row["reservation_id"],
                row["family_id"],
                row["program_id"],
                row["trials"],
                row["state"],
            )
        finally:
            connection.close()

    @staticmethod
    def _attempt_from_row(row: sqlite3.Row):
        from .attempt_ledger import Attempt

        return Attempt(
            row["attempt_id"],
            row["family_id"],
            row["program_id"],
            row["outcome"],
            row["simulation_path"],
            row["config_hash"],
            row["reason"],
            bool(row["consumed"]),
            row["created_at"],
            "gov_attempt_ledger",
            row["attempt_key"] if "attempt_key" in row.keys() else None,
        )

    def consume(
        self,
        reservation: Reservation,
        *,
        outcome: str,
        simulation_path: str,
        config_hash: str | None = None,
        reason: str | None = None,
        attempt_key: str | None = None,
    ):
        return self.record_attempt(
            reservation.family_id,
            outcome=outcome,
            simulation_path=simulation_path,
            config_hash=config_hash,
            reason=reason,
            reservation_id=reservation.reservation_id,
            attempt_key=attempt_key,
        )

    def record_attempt(
        self,
        family_id: str,
        *,
        outcome: str,
        simulation_path: str,
        config_hash: str | None = None,
        reason: str | None = None,
        reservation_id: str | None = None,
        attempt_key: str | None = None,
    ):
        """Append one attempt and consume budget unless it is a cache hit.

        ``attempt_key`` is the caller's crash-retry identity. When supplied, a
        replay of the same key returns the original row instead of consuming a
        second trial. Without a key every call is a new trial, because a genuine
        re-run of an already-tried configuration is a real trial of the search
        even when the expression is byte-identical.
        """
        from .errors import BudgetExhausted

        consumed = outcome != "CACHE_HIT"
        try:
            return self._record_attempt_locked(
                family_id, outcome=outcome, simulation_path=simulation_path,
                config_hash=config_hash, reason=reason,
                reservation_id=reservation_id, attempt_key=attempt_key,
                consumed=consumed,
            )
        except _Exhausted as exhausted:
            # Emitted outside the failed transaction: the refusal event is the
            # one record a reviewer needs, and rolling it back with the attempt
            # would erase exactly that.
            self._emit_standalone(
                "BudgetExhausted", family_id=family_id, detail=exhausted.reason
            )
            raise BudgetExhausted(exhausted.reason) from None

    def _record_attempt_locked(
        self,
        family_id: str,
        *,
        outcome: str,
        simulation_path: str,
        config_hash: str | None,
        reason: str | None,
        reservation_id: str | None,
        attempt_key: str | None,
        consumed: bool,
    ):
        with self.transaction() as connection:
            family = connection.execute(
                "SELECT program_id FROM gov_budget_allocation WHERE family_id=?",
                (family_id,),
            ).fetchone()
            if family is None:
                raise KeyError(family_id)
            existing = self._existing_attempt(
                connection,
                family_id,
                attempt_key=attempt_key,
                outcome=outcome,
                simulation_path=simulation_path,
                config_hash=config_hash,
            )
            if existing is not None:
                return self._attempt_from_row(existing)
            if consumed and reservation_id is None:
                reserved = self._reserve_locked(connection, family_id, 1)
                if not reserved:
                    raise _Exhausted(
                        f"statistical budget refused attempt: {reserved.reason}"
                    )
                reservation_id = reserved.reservation_id
            if consumed:
                reservation = connection.execute(
                    """SELECT remaining,state,release_reason FROM gov_budget_reservation
                    WHERE reservation_id=? AND family_id=?""",
                    (reservation_id, family_id),
                ).fetchone()
                if reservation is not None and reservation["state"] in {"RELEASED", "EXPIRED"} and reservation["release_reason"] == "expired":
                    replacement = self._reserve_locked(connection, family_id, 1)
                    if not replacement:
                        raise _Exhausted("late completed attempt cannot reacquire statistical budget")
                    reservation_id = replacement.reservation_id
                    reservation = connection.execute(
                        "SELECT remaining,state,release_reason FROM gov_budget_reservation WHERE reservation_id=?",
                        (reservation_id,),
                    ).fetchone()
                if reservation is None or reservation["state"] != "RESERVED" or int(reservation["remaining"]) <= 0:
                    raise ValueError("attempt requires a live matching reservation")
            attempt_id = uuid4().hex
            connection.execute(
                "INSERT INTO gov_attempt_ledger VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (
                    attempt_id,
                    reservation_id if consumed else None,
                    family_id,
                    family["program_id"],
                    outcome,
                    simulation_path,
                    config_hash,
                    reason,
                    int(consumed),
                    now_iso(),
                    attempt_key,
                ),
            )
            if consumed:
                connection.execute(
                    """UPDATE gov_budget_reservation
                    SET remaining=remaining-1,
                        state=CASE WHEN remaining<=1 THEN 'CONSUMED'
                                   ELSE 'RESERVED' END
                    WHERE reservation_id=?""",
                    (reservation_id,),
                )
                self._emit(
                    connection,
                    "BudgetConsumed",
                    family_id=family_id,
                    program_id=family["program_id"],
                    detail=f"{outcome} via {simulation_path}",
                )
            row = connection.execute(
                "SELECT * FROM gov_attempt_ledger WHERE attempt_id=?",
                (attempt_id,),
            ).fetchone()
            return self._attempt_from_row(row)

    @staticmethod
    def _existing_attempt(
        connection: sqlite3.Connection,
        family_id: str,
        *,
        attempt_key: str | None,
        outcome: str,
        simulation_path: str,
        config_hash: str | None,
    ) -> sqlite3.Row | None:
        """Return the row this call replays, or None when it is a new trial."""
        if attempt_key is not None:
            return connection.execute(
                "SELECT * FROM gov_attempt_ledger WHERE family_id=? AND attempt_key=?",
                (family_id, attempt_key),
            ).fetchone()
        if outcome == "CACHE_HIT" and config_hash is not None:
            return connection.execute(
                """SELECT * FROM gov_attempt_ledger
                WHERE family_id=? AND config_hash=? AND outcome='CACHE_HIT'
                AND simulation_path=?""",
                (family_id, config_hash, simulation_path),
            ).fetchone()
        return None

    def record_attempts(
        self, family_id: str, attempts: Sequence[Mapping[str, Any]]
    ) -> int:
        """Append a deterministic batch with one atomic capacity reservation."""
        from .errors import BudgetExhausted

        if not attempts:
            return 0
        try:
            return self._record_attempts_locked(family_id, attempts)
        except _Exhausted as exhausted:
            self._emit_standalone(
                "BudgetExhausted", family_id=family_id, detail=exhausted.reason
            )
            raise BudgetExhausted(exhausted.reason) from None

    def _record_attempts_locked(
        self, family_id: str, attempts: Sequence[Mapping[str, Any]]
    ) -> int:
        with self.transaction() as connection:
            family = connection.execute(
                "SELECT program_id FROM gov_budget_allocation WHERE family_id=?",
                (family_id,),
            ).fetchone()
            if family is None:
                raise KeyError(family_id)
            pending: list[Mapping[str, Any]] = []
            seen: set[str] = set()
            for item in attempts:
                key = item.get("attempt_key")
                if key is not None:
                    if key in seen:
                        continue
                    seen.add(str(key))
                if self._existing_attempt(
                    connection,
                    family_id,
                    attempt_key=key,
                    outcome=str(item["outcome"]),
                    simulation_path=str(item["simulation_path"]),
                    config_hash=item.get("config_hash"),
                ) is not None:
                    continue
                pending.append(item)
            consumed_count = sum(
                str(item["outcome"]) != "CACHE_HIT" for item in pending
            )
            reservation_id = None
            if consumed_count:
                reserved = self._reserve_locked(
                    connection, family_id, consumed_count
                )
                if not reserved:
                    raise _Exhausted(
                        "statistical budget refused attempt batch: "
                        f"{reserved.reason}"
                    )
                reservation_id = reserved.reservation_id
            for item in pending:
                consumed = str(item["outcome"]) != "CACHE_HIT"
                connection.execute(
                    "INSERT INTO gov_attempt_ledger VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        uuid4().hex,
                        reservation_id if consumed else None,
                        family_id,
                        family["program_id"],
                        str(item["outcome"]),
                        str(item["simulation_path"]),
                        item.get("config_hash"),
                        item.get("reason"),
                        int(consumed),
                        now_iso(),
                        item.get("attempt_key"),
                    ),
                )
            if reservation_id:
                connection.execute(
                "UPDATE gov_budget_reservation "
                    "SET remaining=0,state='CONSUMED' WHERE reservation_id=?",
                    (reservation_id,),
                )
                self._emit(
                    connection,
                    "BudgetConsumed",
                    family_id=family_id,
                    program_id=family["program_id"],
                    detail=f"deterministic batch consumed {consumed_count} trials",
                )
            return len(pending)

    def release(self, reservation_id: str, *, reason: str) -> None:
        if not reason.strip():
            raise ValueError("release reason is required")
        with self.transaction() as connection:
            row = connection.execute(
                "SELECT family_id,program_id FROM gov_budget_reservation "
                "WHERE reservation_id=?",
                (reservation_id,),
            ).fetchone()
            cursor = connection.execute(
                """UPDATE gov_budget_reservation
                SET remaining=0,state='RELEASED',release_reason=?
                WHERE reservation_id=? AND state='RESERVED'""",
                (reason, reservation_id),
            )
            if cursor.rowcount != 1:
                raise KeyError(reservation_id)
            self._emit(
                connection,
                "BudgetReservationExpired",
                family_id=row["family_id"] if row else None,
                program_id=row["program_id"] if row else None,
                detail=f"released: {reason}",
            )

    def sweep_expired(self, *, now: str | None = None) -> int:
        """Return unconsumed reservation capacity after its lease expires."""
        stamp = now or now_iso()
        with self.transaction() as connection:
            expiring = connection.execute(
                """SELECT reservation_id,family_id,program_id
                   FROM gov_budget_reservation
                   WHERE state='RESERVED' AND expires_at IS NOT NULL
                   AND expires_at<=?""",
                (stamp,),
            ).fetchall()
            cursor = connection.execute(
                """UPDATE gov_budget_reservation SET remaining=0,state='EXPIRED',
                   release_reason='expired'
                   WHERE state='RESERVED' AND expires_at IS NOT NULL AND expires_at<=?""",
                (stamp,),
            )
            for row in expiring:
                self._emit(
                    connection,
                    "BudgetReservationExpired",
                    family_id=row["family_id"],
                    program_id=row["program_id"],
                    detail=f"lease expired at {stamp}",
                )
            return int(cursor.rowcount)

    def state(self, family_id: str) -> BudgetState:
        with self.transaction() as connection:
            family = connection.execute(
                "SELECT * FROM gov_budget_allocation WHERE family_id=?", (family_id,)
            ).fetchone()
            if family is None:
                raise KeyError(family_id)
            self._sync_quartermaster_attempts(
                connection, family_id, family["program_id"]
            )
            reserved = int(
                connection.execute(
                    "SELECT COALESCE(sum(remaining),0) "
                    "FROM gov_budget_reservation "
                    "WHERE family_id=? AND state='RESERVED'",
                    (family_id,),
                ).fetchone()[0]
            )
            consumed = int(
                connection.execute(
                    "SELECT COALESCE(sum(consumed),0) FROM gov_attempt_ledger "
                    "WHERE family_id=?",
                    (family_id,),
                ).fetchone()[0]
            )
            raw_remaining = int(family["allocated"]) - reserved - consumed
            status = (
                "over_budget"
                if raw_remaining < 0
                else "exhausted"
                if raw_remaining == 0
                else "within_budget"
            )
            return BudgetState(
                family_id,
                int(family["allocated"]),
                reserved,
                consumed,
                max(0, raw_remaining),
                status,
                int(family["reauthorizations"]),
                as_of=now_iso(),
            )

    def program_state(self, program_id: str) -> ProgramBudgetState:
        connection = self._connect()
        try:
            program = connection.execute(
                "SELECT * FROM gov_budget_program WHERE program_id=?",
                (program_id,),
            ).fetchone()
            if program is None:
                raise KeyError(program_id)
            reserved = int(
                connection.execute(
                    "SELECT COALESCE(sum(remaining),0) "
                    "FROM gov_budget_reservation "
                    "WHERE program_id=? AND state='RESERVED'",
                    (program_id,),
                ).fetchone()[0]
            )
            consumed = int(
                connection.execute(
                    "SELECT COALESCE(sum(consumed),0) FROM gov_attempt_ledger "
                    "WHERE program_id=?",
                    (program_id,),
                ).fetchone()[0]
            )
            raw_remaining = int(program["allocated"]) - reserved - consumed
            status = (
                "over_budget"
                if raw_remaining < 0
                else "exhausted"
                if raw_remaining == 0
                else "within_budget"
            )
            return ProgramBudgetState(
                program_id,
                int(program["allocated"]),
                reserved,
                consumed,
                max(0, raw_remaining),
                status,
                as_of=now_iso(),
            )
        finally:
            connection.close()
