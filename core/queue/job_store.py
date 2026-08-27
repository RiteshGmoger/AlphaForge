"""Durable B4 job queue with leases, checkpoints, and cooperative cancellation."""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
from typing import Any, Iterator
from uuid import uuid4

from .job_kinds import ensure_enqueuable

JOB_STATES = (
    "QUEUED",
    "LEASED",
    "RUNNING",
    "COMPLETED",
    "FAILED",
    "DEAD_LETTER",
    "CANCELLED",
    "PAUSED",
)


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _to_iso(value: datetime | None) -> str:
    if value is None:
        return now_iso()
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat()


def _json_dump(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"))

def _reject_credential_like_payload(value: Any, path: str = "payload") -> None:
    secret_keys = {"password", "passwd", "token", "access_token", "refresh_token", "api_key", "apikey", "client_secret", "secret", "authorization", "cookie"}
    if isinstance(value, dict):
        for key, item in value.items():
            if str(key).lower() in secret_keys or any(part in str(key).lower() for part in ("password", "token", "secret", "api_key", "authorization")):
                raise ValueError(f"credential-like key is forbidden in job payload: {path}.{key}")
            _reject_credential_like_payload(item, f"{path}.{key}")
    elif isinstance(value, (list, tuple)):
        for i, item in enumerate(value): _reject_credential_like_payload(item, f"{path}[{i}]")


class JobStore:
    """Single-writer queue state with `BEGIN IMMEDIATE` claim semantics."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = str(db_path)
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        connection = self._connect()
        try:
            self._migrate(connection)
        finally:
            connection.close()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.db_path, timeout=30, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout=30000")
        return connection

    def _migrate(self, connection: sqlite3.Connection) -> None:
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA synchronous=NORMAL")
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS jobs (
                job_id            TEXT PRIMARY KEY,
                kind              TEXT NOT NULL,
                payload_json      TEXT NOT NULL,
                payload_hash      TEXT NOT NULL,
                state             TEXT NOT NULL CHECK (state IN ('QUEUED','LEASED','RUNNING','COMPLETED','FAILED','DEAD_LETTER','CANCELLED','PAUSED')),
                priority          INTEGER NOT NULL DEFAULT 0,
                attempts          INTEGER NOT NULL DEFAULT 0,
                max_attempts      INTEGER NOT NULL DEFAULT 3,
                program_id        TEXT,
                hypothesis_version_id TEXT,
                family_id         TEXT,
                checkpoint_step   INTEGER NOT NULL DEFAULT 0,
                checkpoint_data   TEXT,
                result_json       TEXT,
                created_at        TEXT NOT NULL,
                leased_by         TEXT,
                lease_expires_at  TEXT,
                heartbeat_at      TEXT,
                last_error        TEXT,
                cancel_requested  INTEGER NOT NULL DEFAULT 0
            );
            CREATE INDEX IF NOT EXISTS idx_jobs_claimable ON jobs(state, priority, created_at);
            CREATE INDEX IF NOT EXISTS idx_jobs_lease ON jobs(lease_expires_at) WHERE state='LEASED';
            CREATE INDEX IF NOT EXISTS idx_jobs_hyp ON jobs(hypothesis_version_id);
            CREATE TABLE IF NOT EXISTS queue_meta (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            INSERT OR IGNORE INTO queue_meta(key,value) VALUES('paused','0');
            """
        )
        self._ensure_column(connection, "jobs", "program_id", "TEXT")
        self._ensure_column(connection, "jobs", "family_id", "TEXT")
        connection.execute("CREATE INDEX IF NOT EXISTS idx_jobs_program ON jobs(program_id)")
        connection.execute("CREATE INDEX IF NOT EXISTS idx_jobs_family ON jobs(family_id)")
        connection.commit()

    @staticmethod
    def _ensure_column(connection: sqlite3.Connection, table: str, name: str, definition: str) -> None:
        columns = {str(row[1]) for row in connection.execute(f"PRAGMA table_info({table})")}
        if name not in columns:
            connection.execute(f"ALTER TABLE {table} ADD COLUMN {name} {definition}")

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

    def is_paused(self) -> bool:
        connection = self._connect()
        try:
            row = connection.execute("SELECT value FROM queue_meta WHERE key='paused'").fetchone()
            return bool(row and row["value"] == "1")
        finally:
            connection.close()

    def set_paused(self, paused: bool) -> None:
        with self.transaction() as connection:
            connection.execute(
                "UPDATE queue_meta SET value=? WHERE key='paused'",
                ("1" if paused else "0",),
            )

    def enqueue(
        self,
        *,
        kind: str,
        payload: dict[str, Any],
        hypothesis_version_id: str | None,
        program_id: str | None = None,
        family_id: str | None = None,
        quartermaster: Any | None = None,
        priority: int = 0,
        max_attempts: int = 3,
    ) -> str:
        if max_attempts <= 0:
            raise ValueError("max_attempts must be positive")
        ensure_enqueuable(kind, quartermaster=quartermaster)
        _reject_credential_like_payload(payload)
        payload_json = _json_dump(payload)
        payload_hash = sha256(payload_json.encode("utf-8")).hexdigest()
        job_id = uuid4().hex
        with self.transaction() as connection:
            connection.execute(
                """INSERT INTO jobs (
                job_id,kind,payload_json,payload_hash,state,priority,max_attempts,
                program_id,hypothesis_version_id,family_id,created_at
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    job_id,
                    kind,
                    payload_json,
                    payload_hash,
                    "QUEUED",
                    int(priority),
                    int(max_attempts),
                    program_id,
                    hypothesis_version_id,
                    family_id,
                    now_iso(),
                ),
            )
        return job_id

    def _requeue_expired_locked(self, connection: sqlite3.Connection, *, now: str) -> int:
        cursor = connection.execute(
            """UPDATE jobs
            SET state='QUEUED', leased_by=NULL, lease_expires_at=NULL, heartbeat_at=NULL
            WHERE state IN ('LEASED','RUNNING') AND lease_expires_at IS NOT NULL AND lease_expires_at <= ?""",
            (now,),
        )
        return int(cursor.rowcount)

    def requeue_expired_leases(self, *, now: datetime | None = None) -> int:
        with self.transaction() as connection:
            return self._requeue_expired_locked(connection, now=_to_iso(now))

    def _dead_letter_exhausted_locked(self, connection: sqlite3.Connection) -> int:
        cursor = connection.execute(
            """UPDATE jobs
            SET state='DEAD_LETTER', leased_by=NULL, lease_expires_at=NULL, heartbeat_at=NULL,
                last_error=COALESCE(last_error,'max attempts exhausted')
            WHERE state='QUEUED' AND attempts >= max_attempts"""
        )
        return int(cursor.rowcount)

    def claim(
        self,
        *,
        worker_id: str,
        scheduler,
        lease_ttl_seconds: int = 120,
        now: datetime | None = None,
    ) -> dict[str, Any] | None:
        if lease_ttl_seconds <= 0:
            raise ValueError("lease_ttl_seconds must be positive")
        now_value = _to_iso(now)
        expires_value = _to_iso((now or datetime.now(timezone.utc)) + timedelta(seconds=lease_ttl_seconds))
        with self.transaction() as connection:
            paused_row = connection.execute("SELECT value FROM queue_meta WHERE key='paused'").fetchone()
            if paused_row is not None and paused_row["value"] == "1":
                return None
            self._requeue_expired_locked(connection, now=now_value)
            self._dead_letter_exhausted_locked(connection)
            rows = connection.execute(
                """SELECT * FROM jobs
                WHERE state='QUEUED' AND cancel_requested=0 AND attempts < max_attempts"""
            ).fetchall()
            if not rows:
                return None
            ordered = scheduler.order([dict(row) for row in rows])
            if not ordered:
                return None
            candidate_id = str(ordered[0]["job_id"])
            cursor = connection.execute(
                """UPDATE jobs
                SET state='LEASED', leased_by=?, lease_expires_at=?, heartbeat_at=?, attempts=attempts+1
                WHERE job_id=? AND state='QUEUED' AND cancel_requested=0 AND attempts < max_attempts""",
                (worker_id, expires_value, now_value, candidate_id),
            )
            if cursor.rowcount != 1:
                return None
            row = connection.execute("SELECT * FROM jobs WHERE job_id=?", (candidate_id,)).fetchone()
            return dict(row) if row is not None else None

    def heartbeat(
        self,
        *,
        job_id: str,
        worker_id: str,
        lease_ttl_seconds: int = 120,
        now: datetime | None = None,
    ) -> bool:
        if lease_ttl_seconds <= 0:
            raise ValueError("lease_ttl_seconds must be positive")
        current = now or datetime.now(timezone.utc)
        now_value = _to_iso(current)
        expires_value = _to_iso(current + timedelta(seconds=lease_ttl_seconds))
        with self.transaction() as connection:
            cursor = connection.execute(
                """UPDATE jobs
                SET heartbeat_at=?, lease_expires_at=?
                WHERE job_id=? AND state IN ('LEASED','RUNNING') AND leased_by=?""",
                (now_value, expires_value, job_id, worker_id),
            )
            return cursor.rowcount == 1

    def request_cancel(self, job_id: str) -> None:
        with self.transaction() as connection:
            connection.execute(
                """UPDATE jobs
                SET cancel_requested=1,
                    state=CASE WHEN state='QUEUED' THEN 'CANCELLED' ELSE state END,
                    leased_by=CASE WHEN state='QUEUED' THEN NULL ELSE leased_by END,
                    lease_expires_at=CASE WHEN state='QUEUED' THEN NULL ELSE lease_expires_at END,
                    heartbeat_at=CASE WHEN state='QUEUED' THEN NULL ELSE heartbeat_at END
                WHERE job_id=?""",
                (job_id,),
            )

    def cancel_if_requested(self, *, job_id: str, worker_id: str | None = None) -> bool:
        with self.transaction() as connection:
            params: list[Any] = [job_id]
            predicate = "job_id=? AND cancel_requested=1"
            if worker_id is not None:
                predicate += " AND (leased_by=? OR leased_by IS NULL)"
                params.append(worker_id)
            cursor = connection.execute(
                f"""UPDATE jobs
                SET state='CANCELLED', leased_by=NULL, lease_expires_at=NULL, heartbeat_at=NULL
                WHERE {predicate} AND state IN ('QUEUED','LEASED','RUNNING')""",
                tuple(params),
            )
            return cursor.rowcount == 1

    def pause_job(self, job_id: str) -> bool:
        with self.transaction() as connection:
            cursor = connection.execute(
                """UPDATE jobs SET state='PAUSED', leased_by=NULL, lease_expires_at=NULL, heartbeat_at=NULL
                WHERE job_id=? AND state='QUEUED'""", (job_id,)
            )
            return cursor.rowcount == 1

    def resume_job(self, job_id: str) -> bool:
        with self.transaction() as connection:
            cursor = connection.execute(
                "UPDATE jobs SET state='QUEUED' WHERE job_id=? AND state='PAUSED' AND cancel_requested=0",
                (job_id,),
            )
            return cursor.rowcount == 1

    def cancel_hypothesis(self, hypothesis_version_id: str, *, quartermaster=None) -> int:
        """Cancel only unsubmitted work and release its held B3 reservations."""
        monitoring = ("POLL_PARENT", "FETCH_CHILD", "FETCH_RECORD_SETS")
        reservation_keys: list[str] = []
        with self.transaction() as connection:
            rows = connection.execute(
                """SELECT kind,payload_json FROM jobs
                WHERE hypothesis_version_id=? AND state IN ('QUEUED','PAUSED')
                AND kind NOT IN (?,?,?)""",
                (hypothesis_version_id, *monitoring),
            ).fetchall()
            for row in rows:
                if row["kind"] == "SUBMIT_BATCH" and quartermaster is not None:
                    try:
                        payload = json.loads(row["payload_json"])
                        key = payload.get("reservation_key")
                        if key:
                            reservation_keys.append(str(key))
                    except (TypeError, ValueError, json.JSONDecodeError):
                        pass
            cursor = connection.execute(
                """UPDATE jobs SET cancel_requested=1,state='CANCELLED',leased_by=NULL,lease_expires_at=NULL,heartbeat_at=NULL
                WHERE hypothesis_version_id=? AND state IN ('QUEUED','PAUSED')
                  AND kind NOT IN (?,?,?)""",
                (hypothesis_version_id, *monitoring),
            )
            cancelled = int(cursor.rowcount)
        if quartermaster is not None:
            for key in reservation_keys:
                quartermaster.release(key, reason="hypothesis cancelled before submission")
        return cancelled

    def save_checkpoint(
        self,
        *,
        job_id: str,
        step: int,
        data: dict[str, Any],
        state: str | None = None,
        worker_id: str | None = None,
    ) -> None:
        if step < 0:
            raise ValueError("step must be non-negative")
        checkpoint_json = _json_dump(data)
        with self.transaction() as connection:
            if state is None:
                if worker_id is None:
                    raise ValueError("worker_id is required to save a checkpoint")
                cursor = connection.execute(
                    """UPDATE jobs SET checkpoint_step=?, checkpoint_data=?
                    WHERE job_id=? AND state IN ('LEASED','RUNNING') AND leased_by=?""",
                    (step, checkpoint_json, job_id, worker_id),
                )
            else:
                if worker_id is None:
                    raise ValueError("worker_id is required to save a checkpoint")
                cursor = connection.execute(
                    """UPDATE jobs
                    SET checkpoint_step=?, checkpoint_data=?, state=?
                    WHERE job_id=? AND state IN ('LEASED','RUNNING') AND leased_by=?""",
                    (step, checkpoint_json, state, job_id, worker_id),
                )
            if cursor.rowcount != 1:
                raise RuntimeError("checkpoint update lost lease ownership")

    def resume_checkpoint(self, job_id: str) -> tuple[int, dict[str, Any]]:
        connection = self._connect()
        try:
            row = connection.execute(
                "SELECT checkpoint_step, checkpoint_data FROM jobs WHERE job_id=?",
                (job_id,),
            ).fetchone()
            if row is None:
                raise KeyError(job_id)
            data = row["checkpoint_data"]
            return int(row["checkpoint_step"]), (json.loads(data) if data else {})
        finally:
            connection.close()

    def complete(self, *, job_id: str, worker_id: str, result: dict[str, Any] | None = None) -> None:
        with self.transaction() as connection:
            cursor = connection.execute(
                """UPDATE jobs
                SET state='COMPLETED', result_json=?, leased_by=NULL, lease_expires_at=NULL, heartbeat_at=NULL
                WHERE job_id=? AND state IN ('LEASED','RUNNING') AND leased_by=?""",
                (_json_dump(result or {}), job_id, worker_id),
            )
            if cursor.rowcount != 1:
                raise RuntimeError("completion lost lease ownership")

    def fail(self, *, job_id: str, worker_id: str, error: str) -> str:
        with self.transaction() as connection:
            row = connection.execute(
                "SELECT attempts,max_attempts FROM jobs WHERE job_id=?",
                (job_id,),
            ).fetchone()
            if row is None:
                raise KeyError(job_id)
            terminal_state = "DEAD_LETTER" if int(row["attempts"]) >= int(row["max_attempts"]) else "QUEUED"
            cursor = connection.execute(
                """UPDATE jobs
                SET state=?, last_error=?, leased_by=NULL, lease_expires_at=NULL, heartbeat_at=NULL
                WHERE job_id=? AND leased_by=?""",
                (terminal_state, str(error), job_id, worker_id),
            )
            if cursor.rowcount != 1:
                raise RuntimeError("failure update lost lease ownership")
            return terminal_state

    def get(self, job_id: str) -> dict[str, Any]:
        connection = self._connect()
        try:
            row = connection.execute("SELECT * FROM jobs WHERE job_id=?", (job_id,)).fetchone()
            if row is None:
                raise KeyError(job_id)
            return dict(row)
        finally:
            connection.close()

    def list_jobs(self, *, state: str | None = None) -> list[dict[str, Any]]:
        connection = self._connect()
        try:
            if state is None:
                rows = connection.execute("SELECT * FROM jobs ORDER BY created_at, job_id").fetchall()
            else:
                rows = connection.execute(
                    "SELECT * FROM jobs WHERE state=? ORDER BY created_at, job_id",
                    (state,),
                ).fetchall()
            return [dict(row) for row in rows]
        finally:
            connection.close()
