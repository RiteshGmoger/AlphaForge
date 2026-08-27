"""SQLite schema for the B3 Quartermaster."""

from __future__ import annotations

import sqlite3


SCHEMA_VERSION = 2


def migrate(connection: sqlite3.Connection, *, max_parents: int = 8) -> None:
    connection.executescript(
        """
        PRAGMA foreign_keys = ON;
        CREATE TABLE IF NOT EXISTS qm_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS qm_slots (
            slot_id INTEGER PRIMARY KEY,
            state TEXT NOT NULL CHECK (state IN ('IDLE','RESERVED','ACTIVE','DRAINING')),
            reservation_key TEXT, universe TEXT, region TEXT, delay INTEGER,
            claimed_at TEXT, heartbeat_at TEXT
        );
        CREATE TABLE IF NOT EXISTS qm_reservations (
            key TEXT PRIMARY KEY,
            state TEXT NOT NULL CHECK (state IN ('RESERVED','SUBMITTING','SUBMITTED','FAILED','UNKNOWN_EXTERNAL_STATE','RECONCILED','QUARANTINED','RELEASED')),
            cost INTEGER NOT NULL, parents INTEGER NOT NULL, child_count INTEGER NOT NULL,
            region TEXT, delay INTEGER, universe TEXT, language TEXT,
            progress_url TEXT, parent_simulation_id TEXT, created_at TEXT NOT NULL,
            submitted_at TEXT, resolved_at TEXT, error_code TEXT, error_detail TEXT,
            request_digest TEXT NOT NULL, payload_json TEXT NOT NULL,
            hypothesis_version_id TEXT NOT NULL DEFAULT 'UNKNOWN',
            family_id TEXT NOT NULL DEFAULT 'UNKNOWN'
        );
        CREATE TABLE IF NOT EXISTS qm_simulation_hash_cache (
            alpha_hashed TEXT PRIMARY KEY, alpha_id TEXT, simulation_id TEXT,
            date_created TEXT NOT NULL, reservation_key TEXT, pending INTEGER NOT NULL DEFAULT 0,
            child_index INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS qm_rate_limit_observations (
            observed_at TEXT PRIMARY KEY, limit_value INTEGER, remaining INTEGER,
            reset_seconds INTEGER, source TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS qm_submission_ledger (
            submission_id TEXT PRIMARY KEY, alpha_id TEXT NOT NULL, submitted_on_date TEXT NOT NULL,
            classification TEXT NOT NULL, consumed_buckets TEXT NOT NULL,
            human_approver TEXT NOT NULL, approval_hash TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS qm_attempt_ledger (
            attempt_id TEXT PRIMARY KEY, reservation_key TEXT, hypothesis_version_id TEXT,
            family_id TEXT, outcome TEXT NOT NULL, quota_cost INTEGER NOT NULL,
            simulation_path TEXT NOT NULL, recorded_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_qm_res_state ON qm_reservations(state);
        CREATE INDEX IF NOT EXISTS idx_qm_slots_state ON qm_slots(state);
        CREATE INDEX IF NOT EXISTS idx_qm_sub_date ON qm_submission_ledger(submitted_on_date);
        CREATE INDEX IF NOT EXISTS idx_qm_attempt_fam ON qm_attempt_ledger(family_id);
        """
    )
    reservation_columns = {
        row[1] for row in connection.execute("PRAGMA table_info(qm_reservations)").fetchall()
    }
    if "hypothesis_version_id" not in reservation_columns:
        connection.execute(
            "ALTER TABLE qm_reservations ADD COLUMN hypothesis_version_id TEXT NOT NULL DEFAULT 'UNKNOWN'"
        )
    if "family_id" not in reservation_columns:
        connection.execute(
            "ALTER TABLE qm_reservations ADD COLUMN family_id TEXT NOT NULL DEFAULT 'UNKNOWN'"
        )
    cache_columns = {
        row[1] for row in connection.execute("PRAGMA table_info(qm_simulation_hash_cache)").fetchall()
    }
    if "child_index" not in cache_columns:
        connection.execute(
            "ALTER TABLE qm_simulation_hash_cache ADD COLUMN child_index INTEGER NOT NULL DEFAULT 0"
        )
    row = connection.execute("SELECT value FROM qm_meta WHERE key='schema_version'").fetchone()
    if row is None:
        connection.execute("INSERT INTO qm_meta(key,value) VALUES('schema_version',?)", (str(SCHEMA_VERSION),))
    else:
        connection.execute(
            "UPDATE qm_meta SET value=? WHERE key='schema_version'",
            (str(SCHEMA_VERSION),),
        )
    for slot_id in range(max_parents):
        connection.execute("INSERT OR IGNORE INTO qm_slots(slot_id,state) VALUES(?, 'IDLE')", (slot_id,))
    connection.commit()
