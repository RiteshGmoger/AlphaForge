"""Atomic SQLite storage for slots and reservation lifecycle."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from .schema import migrate


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class ReservationStore:
    def __init__(self, db_path: str | Path, *, max_parents: int = 8) -> None:
        self.db_path = str(db_path)
        self.max_parents = max_parents
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        connection = self._connect()
        migrate(connection, max_parents=max_parents)
        connection.close()

    def _connect(self) -> sqlite3.Connection:
        """One connection per operation, in WAL so a reader cannot stall a reservation.

        B3 §3.2 mandates the write lock (`BEGIN IMMEDIATE`, taken in `transaction`) and
        is silent on the journal mode; B4.md:218 states the house reason for WAL, and
        every store that owns its own file sets it. This file needs it more than any of
        them, because its owners were never designed together: B3's slots and
        `qm_attempt_ledger` live here, B5 opens the same file as a *second* connection to
        import those rows (`AttemptLedger._quartermaster_rows`,
        `BudgetGate._sync_quartermaster_attempts`), and the pre-B0 miner layer and the GUI
        both default to `generation_two_backtests.db` as well. The governance database is
        shared too, but by three B5 stores built to one design that set the same pragmas.

        The blocking that costs runs reader -> writer, which is the direction it is easy
        to state backwards. A rollback-journal writer does not block a reader — its
        changed pages are still in its own cache — but it cannot COMMIT while a reader
        holds SHARED. So a B5 import stalls a B3 reservation commit, and because these
        connections carry `busy_timeout=30000` the symptom is a submission path that
        waits up to thirty seconds and only then errors. WAL blocks in neither direction;
        `tests/test_quartermaster_journal_mode.py` measures both.

        WAL is a property of the file, not of the connection, so this is a one-time
        conversion and a no-op afterwards. It also cannot fail closed: if the exclusive
        moment the conversion needs is unavailable, SQLite returns the existing mode and
        the store keeps working exactly as it did before.
        """
        connection = sqlite3.connect(self.db_path, timeout=30, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout=30000")
        connection.execute("PRAGMA journal_mode=WAL")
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

    def universe_parent_count(self, connection: sqlite3.Connection, universe: str) -> int:
        """Parents already claimed for one universe (B3 §3.1 `universe_allows`)."""
        return int(connection.execute(
            "SELECT count(*) FROM qm_slots WHERE state IN ('RESERVED','ACTIVE') AND universe=?",
            (universe,),
        ).fetchone()[0])

    def idle_slots(self, connection: sqlite3.Connection, *, universe: str,
                   universe_cap: int | None = None) -> list[int]:
        """Idle slot ids, truncated to the headroom this universe's cap still allows.

        `universe_cap is None` means the platform's per-universe concurrency limit is
        UNKNOWN (B3 §8, MINVOL1M). We never guess a number, so only the project parent
        ceiling constrains the caller in that case.
        """
        rows = connection.execute(
            "SELECT slot_id FROM qm_slots WHERE state='IDLE' ORDER BY slot_id"
        ).fetchall()
        idle = [int(row["slot_id"]) for row in rows]
        if universe_cap is None:
            return idle
        headroom = max(0, int(universe_cap) - self.universe_parent_count(connection, universe))
        return idle[:headroom]

    def active_parent_count(self, connection: sqlite3.Connection) -> int:
        return int(connection.execute("SELECT count(*) FROM qm_slots WHERE state IN ('RESERVED','ACTIVE')").fetchone()[0])

    def insert_reservation(self, connection: sqlite3.Connection, *, key: str, state: str, cost: int,
                           parents: int, child_count: int, region: str, delay: int,
                           universe: str, language: str, request_digest: str,
                           payload_json: str, hypothesis_version_id: str,
                           family_id: str, slots: list[int]) -> None:
        connection.execute(
            """INSERT INTO qm_reservations
            (key,state,cost,parents,child_count,region,delay,universe,language,created_at,
             request_digest,payload_json,hypothesis_version_id,family_id)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (key, state, cost, parents, child_count, region, delay, universe, language,
             now_iso(), request_digest, payload_json, hypothesis_version_id, family_id),
        )
        for slot_id in slots:
            cursor = connection.execute(
                "UPDATE qm_slots SET state='RESERVED', reservation_key=?, universe=?, region=?, delay=?, claimed_at=? WHERE slot_id=? AND state='IDLE'",
                (key, universe, region, delay, now_iso(), slot_id),
            )
            if cursor.rowcount != 1:
                raise RuntimeError(f"failed to claim slot {slot_id} for reservation {key}")

    def row(self, key: str) -> sqlite3.Row | None:
        connection = self._connect()
        try:
            return connection.execute("SELECT * FROM qm_reservations WHERE key=?", (key,)).fetchone()
        finally:
            connection.close()

    def update(self, key: str, **values: Any) -> None:
        if not values:
            return
        columns = ", ".join(f"{name}=?" for name in values)
        connection = self._connect()
        try:
            connection.execute(f"UPDATE qm_reservations SET {columns} WHERE key=?", (*values.values(), key))
            connection.commit()
        finally:
            connection.close()

    def release_resources(self, connection: sqlite3.Connection, key: str) -> None:
        connection.execute("UPDATE qm_slots SET state='IDLE', reservation_key=NULL, universe=NULL, region=NULL, delay=NULL WHERE reservation_key=?", (key,))

    def release_resources_for(self, key: str) -> None:
        with self.transaction() as connection:
            self.release_resources(connection, key)

    def rows_nonterminal(self) -> list[sqlite3.Row]:
        """Rows that still hold resources.

        QUARANTINED is included on purpose: it is terminal only for automation, and it
        keeps its slot until a human resolves it, so every reconcile pass must keep
        surfacing it (B3 §6).
        """
        connection = self._connect()
        try:
            return connection.execute("SELECT * FROM qm_reservations WHERE state NOT IN ('FAILED','RECONCILED','RELEASED') ORDER BY created_at").fetchall()
        finally:
            connection.close()
