"""
storage/trial_record_storage.py

Module 1.1 -- Trial Record Schema & Storage Engine

Owns the durable schema and low-level storage engine for the Trial
Record shared contract: table definitions, indices, and migrations.

Explicitly out of scope for this module (see Global Guardrails / brief):
  - No write/query convenience API. That's modules 1.2 (write API) and
    1.3 (query API) -- they should be built on top of TrialRecordStorage,
    not by re-implementing its SQL.
  - No pruning logic. archived_at / retention_tier exist as columns so
    the pruning engine (1.4) has somewhere to write later, but nothing
    here reads or acts on them yet.
  - Does not import or modify backtest_storage.py. That module is raw
    backtest storage; this one sits above it. This assistant did not
    have backtest_storage.py's source available, only its presence in
    the repo tree -- see the integration notes returned alongside this
    module for what to double check.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

VALID_FINAL_DECISIONS = ("kept", "rejected", "submitted")
VALID_TRACKING_STATUSES = ("active", "retired")


def new_trial_id() -> str:
    """Generate a new globally-unique trial_id."""
    return uuid.uuid4().hex


def utcnow_iso() -> str:
    """Current UTC time as an ISO-8601 string, for created_at / applied_at."""
    return datetime.now(timezone.utc).isoformat()


@dataclass
class TrialRecord:
    """In-memory shape of one Trial Record.

    Field-for-field mirror of the "Trial Record" entry in Shared
    Contracts. Do not add, remove, or rename fields here without first
    updating the Shared Contracts prose -- this dataclass IS that
    contract for Python callers, so drift between the two is exactly
    the kind of integration bug Shared Contracts exists to prevent.

    Two fields in the prose spec ("dataset(s)/operators used" and
    "region/universe") are each split into two concrete fields below.
    That's a translation choice, not a contract change -- see the
    module's review notes.
    """

    trial_id: str
    created_at: str
    expression_text: str
    datasets_used: list[str] = field(default_factory=list)
    operators_used: list[str] = field(default_factory=list)
    region: str | None = None
    universe: str | None = None
    hypothesis_text: str | None = None
    metrics: dict[str, Any] = field(default_factory=dict)
    pnl_series: dict[str, float] = field(default_factory=dict)  # {date_iso: pnl}
    critic_verdict: dict[str, Any] | None = None      # {"verdict": ..., "reasoning": ...}
    defender_verdict: dict[str, Any] | None = None    # {"verdict": ..., "reasoning": ...}
    explainer_verdict: dict[str, Any] | None = None   # advisory AgentVerdictEnvelope
    leakage_verdict: dict[str, Any] | None = None     # advisory AgentVerdictEnvelope
    skeptic_verdict: dict[str, Any] | None = None     # advisory AgentVerdictEnvelope
    judge_verdict: dict[str, Any] | None = None       # 2.15 arbitration result
    prompt_config_version: str | None = None
    final_decision: str | None = None  # "kept" | "rejected" | "submitted" | None (pending)
    parent_trial_ids: list[str] = field(default_factory=list)
    archived_at: str | None = None
    retention_tier: str | None = None
    tracking_status: str = "active"
    hypothesis_version_id: str | None = None

    def __post_init__(self) -> None:
        if self.final_decision is not None and self.final_decision not in VALID_FINAL_DECISIONS:
            raise ValueError(
                f"final_decision must be one of {VALID_FINAL_DECISIONS} or None "
                f"(pending), got {self.final_decision!r}"
            )
        if self.tracking_status not in VALID_TRACKING_STATUSES:
            raise ValueError(
                f"tracking_status must be one of {VALID_TRACKING_STATUSES}, "
                f"got {self.tracking_status!r}"
            )


@dataclass(frozen=True)
class LLMUsageEvent:
    event_id: str
    trial_id: str | None
    role: str | None
    provider: str | None
    model: str | None
    tier: str | None
    prompt_tokens: int | None
    completion_tokens: int | None
    total_tokens: int | None
    monetary_cost: float | None
    timestamp: str
    request_id: str | None = None
    #: "success" when the provider answered, "failure" when it raised. Failure
    #: rows carry no token counts, so cost aggregation is unaffected; they exist
    #: so provider reliability and fallback frequency are answerable.
    status: str = "success"
    latency_ms: int | None = None
    error_type: str | None = None
    #: Provider that failed first, set on the event that finally answered.
    fallback_from: str | None = None


# ---------------------------------------------------------------------------
# Schema + migrations
#
# Each migration is (version, description, [statements]). Ordered,
# tracked in schema_migrations, applied at most once. Add new entries
# by appending a new tuple -- never edit one that has already shipped.
# ---------------------------------------------------------------------------

_MIGRATIONS: list[tuple[int, str, list[str]]] = [
    (
        1,
        "create trial_records, trial_pnl_series, trial_lineage + indices",
        [
            """
            CREATE TABLE IF NOT EXISTS trial_records (
                trial_id               TEXT PRIMARY KEY,
                created_at              TEXT NOT NULL,
                expression_text         TEXT NOT NULL,
                datasets_used           TEXT NOT NULL DEFAULT '[]',
                operators_used          TEXT NOT NULL DEFAULT '[]',
                region                  TEXT,
                universe                TEXT,
                hypothesis_text         TEXT,
                metrics                 TEXT NOT NULL DEFAULT '{}',
                critic_verdict          TEXT,
                defender_verdict        TEXT,
                prompt_config_version   TEXT,
                final_decision          TEXT,
                archived_at             TEXT,
                retention_tier          TEXT,
                CHECK (final_decision IN ('kept', 'rejected', 'submitted') OR final_decision IS NULL)
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS trial_pnl_series (
                trial_id    TEXT NOT NULL REFERENCES trial_records(trial_id),
                trade_date  TEXT NOT NULL,
                pnl         REAL NOT NULL,
                PRIMARY KEY (trial_id, trade_date)
            )
            """,
            # parent_trial_id has no FK constraint deliberately -- a parent may
            # predate this store or live outside it. child_trial_id does, since
            # it must be a trial actively being created here.
            """
            CREATE TABLE IF NOT EXISTS trial_lineage (
                child_trial_id   TEXT NOT NULL REFERENCES trial_records(trial_id),
                parent_trial_id  TEXT NOT NULL,
                PRIMARY KEY (child_trial_id, parent_trial_id)
            )
            """,
            "CREATE INDEX IF NOT EXISTS idx_trial_created_at ON trial_records(created_at)",
            "CREATE INDEX IF NOT EXISTS idx_trial_final_decision ON trial_records(final_decision)",
            "CREATE INDEX IF NOT EXISTS idx_trial_archived_at ON trial_records(archived_at)",
            "CREATE INDEX IF NOT EXISTS idx_pnl_trial_id ON trial_pnl_series(trial_id)",
            "CREATE INDEX IF NOT EXISTS idx_lineage_child ON trial_lineage(child_trial_id)",
            "CREATE INDEX IF NOT EXISTS idx_lineage_parent ON trial_lineage(parent_trial_id)",
        ],
    ),
    (
        2,
        "add explainer verdict for Module 2.9",
        ["ALTER TABLE trial_records ADD COLUMN explainer_verdict TEXT"],
    ),
    (
        3,
        "add leakage verdict for Module 2.10",
        ["ALTER TABLE trial_records ADD COLUMN leakage_verdict TEXT"],
    ),
    (
        4,
        "add durable LLM usage events for Module 5.1",
        [
            """
            CREATE TABLE IF NOT EXISTS llm_usage_events (
                event_id          TEXT PRIMARY KEY,
                trial_id          TEXT,
                role              TEXT,
                provider          TEXT,
                model             TEXT,
                tier              TEXT,
                prompt_tokens     INTEGER,
                completion_tokens INTEGER,
                total_tokens      INTEGER,
                monetary_cost     REAL,
                timestamp         TEXT NOT NULL,
                request_id        TEXT
            )
            """,
            "CREATE INDEX IF NOT EXISTS idx_usage_trial_id ON llm_usage_events(trial_id)",
            "CREATE INDEX IF NOT EXISTS idx_usage_timestamp ON llm_usage_events(timestamp)",
        ],
    ),
    (5, "add skeptic verdict for Module 2.13", ["ALTER TABLE trial_records ADD COLUMN skeptic_verdict TEXT"]),
    (
        6,
        "add reversible active-tracking status for Module 3.5",
        [
            "ALTER TABLE trial_records ADD COLUMN tracking_status TEXT NOT NULL DEFAULT 'active' "
            "CHECK (tracking_status IN ('active', 'retired'))",
        ],
    ),
    (7, "add Judge verdict for Module 2.15", ["ALTER TABLE trial_records ADD COLUMN judge_verdict TEXT"]),
    (
        8,
        "add provider observability columns to LLM usage events",
        [
            "ALTER TABLE llm_usage_events ADD COLUMN status TEXT NOT NULL DEFAULT 'success'",
            "ALTER TABLE llm_usage_events ADD COLUMN latency_ms INTEGER",
            "ALTER TABLE llm_usage_events ADD COLUMN error_type TEXT",
            "ALTER TABLE llm_usage_events ADD COLUMN fallback_from TEXT",
            "CREATE INDEX IF NOT EXISTS idx_usage_provider_status "
            "ON llm_usage_events(provider, status)",
        ],
    ),    (
        9,
        "link trial records to immutable hypothesis versions",
        [
            "ALTER TABLE trial_records ADD COLUMN hypothesis_version_id TEXT",
            "CREATE INDEX IF NOT EXISTS idx_trial_hyp_version ON trial_records(hypothesis_version_id)",
        ],
    ),

]


class TrialRecordStorage:
    """Durable storage engine for Trial Records.

    Owns schema creation, migrations, and a minimal internal CRUD layer
    (create / get / update). Deliberately not a rich API -- modules 1.2
    and 1.3 own the write and query convenience layers on top of this.
    """

    def __init__(self, db_path: str | Path):
        self.db_path = str(db_path)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(
            self.db_path, timeout=30.0, check_same_thread=False
        )
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON;")
        self._conn.execute("PRAGMA journal_mode = WAL;")
        self.migrate()

    # -- migrations ----------------------------------------------------

    def migrate(self) -> None:
        """Apply any migrations not yet recorded in schema_migrations.
        Safe to call every time the storage engine starts up."""
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS schema_migrations (
                version     INTEGER PRIMARY KEY,
                description TEXT NOT NULL,
                applied_at  TEXT NOT NULL
            )
            """
        )
        applied = {
            row["version"]
            for row in self._conn.execute("SELECT version FROM schema_migrations")
        }
        for version, description, statements in _MIGRATIONS:
            if version in applied:
                continue
            with self._conn:
                for stmt in statements:
                    self._conn.execute(stmt)
                self._conn.execute(
                    "INSERT INTO schema_migrations (version, description, applied_at) "
                    "VALUES (?, ?, ?)",
                    (version, description, utcnow_iso()),
                )

    # -- CRUD ------------------------------------------------------------

    def create_trial(self, record: TrialRecord) -> str:
        """Insert a complete Trial Record -- including its PnL series and
        parent lineage -- in a single transaction. Returns trial_id."""
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO trial_records (
                    trial_id, created_at, expression_text, datasets_used,
                    operators_used, region, universe, hypothesis_text,
                    metrics, critic_verdict, defender_verdict, explainer_verdict,
                    leakage_verdict, skeptic_verdict, judge_verdict,
                    prompt_config_version, final_decision, archived_at,
                    retention_tier, tracking_status, hypothesis_version_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record.trial_id,
                    record.created_at,
                    record.expression_text,
                    json.dumps(record.datasets_used),
                    json.dumps(record.operators_used),
                    record.region,
                    record.universe,
                    record.hypothesis_text,
                    json.dumps(record.metrics),
                    json.dumps(record.critic_verdict) if record.critic_verdict is not None else None,
                    json.dumps(record.defender_verdict) if record.defender_verdict is not None else None,
                    json.dumps(record.explainer_verdict) if record.explainer_verdict is not None else None,
                    json.dumps(record.leakage_verdict) if record.leakage_verdict is not None else None,
                    json.dumps(record.skeptic_verdict) if record.skeptic_verdict is not None else None,
                    json.dumps(record.judge_verdict) if record.judge_verdict is not None else None,
                    record.prompt_config_version,
                    record.final_decision,
                    record.archived_at,
                    record.retention_tier,
                    record.tracking_status,
                    record.hypothesis_version_id,
                ),
            )
            if record.pnl_series:
                self._conn.executemany(
                    "INSERT INTO trial_pnl_series (trial_id, trade_date, pnl) VALUES (?, ?, ?)",
                    [(record.trial_id, d, v) for d, v in record.pnl_series.items()],
                )
            if record.parent_trial_ids:
                self._conn.executemany(
                    "INSERT INTO trial_lineage (child_trial_id, parent_trial_id) VALUES (?, ?)",
                    [(record.trial_id, p) for p in record.parent_trial_ids],
                )
        return record.trial_id

    def list_trial_ids(self) -> list[str]:
        """Return all trial IDs in creation order for the read/query layer."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT trial_id FROM trial_records ORDER BY created_at, trial_id"
            ).fetchall()
            return [row["trial_id"] for row in rows]

    def record_llm_usage(self, event: LLMUsageEvent) -> str:
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT OR IGNORE INTO llm_usage_events (
                    event_id, trial_id, role, provider, model, tier,
                    prompt_tokens, completion_tokens, total_tokens,
                    monetary_cost, timestamp, request_id,
                    status, latency_ms, error_type, fallback_from
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event.event_id, event.trial_id, event.role, event.provider,
                    event.model, event.tier, event.prompt_tokens,
                    event.completion_tokens, event.total_tokens,
                    event.monetary_cost, event.timestamp, event.request_id,
                    event.status, event.latency_ms, event.error_type,
                    event.fallback_from,
                ),
            )
        return event.event_id

    def list_llm_usage(self) -> list[LLMUsageEvent]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM llm_usage_events ORDER BY timestamp, event_id"
            ).fetchall()
        return [
            LLMUsageEvent(
                event_id=row["event_id"], trial_id=row["trial_id"],
                role=row["role"], provider=row["provider"], model=row["model"],
                tier=row["tier"], prompt_tokens=row["prompt_tokens"],
                completion_tokens=row["completion_tokens"],
                total_tokens=row["total_tokens"],
                monetary_cost=row["monetary_cost"],
                timestamp=row["timestamp"], request_id=row["request_id"],
                status=row["status"], latency_ms=row["latency_ms"],
                error_type=row["error_type"], fallback_from=row["fallback_from"],
            )
            for row in rows
        ]

    def get_trial(self, trial_id: str) -> TrialRecord | None:
        """Fetch one Trial Record by id, including PnL and lineage."""
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM trial_records WHERE trial_id = ?", (trial_id,)
            ).fetchone()
            if row is None:
                return None

            pnl_rows = self._conn.execute(
                "SELECT trade_date, pnl FROM trial_pnl_series "
                "WHERE trial_id = ? ORDER BY trade_date",
                (trial_id,),
            ).fetchall()
            lineage_rows = self._conn.execute(
                "SELECT parent_trial_id FROM trial_lineage WHERE child_trial_id = ?",
                (trial_id,),
            ).fetchall()

            return TrialRecord(
                trial_id=row["trial_id"],
                created_at=row["created_at"],
                expression_text=row["expression_text"],
                datasets_used=json.loads(row["datasets_used"]),
                operators_used=json.loads(row["operators_used"]),
                region=row["region"],
                universe=row["universe"],
                hypothesis_text=row["hypothesis_text"],
                metrics=json.loads(row["metrics"]),
                pnl_series={r["trade_date"]: r["pnl"] for r in pnl_rows},
                critic_verdict=json.loads(row["critic_verdict"]) if row["critic_verdict"] else None,
                defender_verdict=json.loads(row["defender_verdict"]) if row["defender_verdict"] else None,
                explainer_verdict=json.loads(row["explainer_verdict"]) if row["explainer_verdict"] else None,
                leakage_verdict=json.loads(row["leakage_verdict"]) if row["leakage_verdict"] else None,
                skeptic_verdict=json.loads(row["skeptic_verdict"]) if row["skeptic_verdict"] else None,
                judge_verdict=json.loads(row["judge_verdict"]) if row["judge_verdict"] else None,
                prompt_config_version=row["prompt_config_version"],
                final_decision=row["final_decision"],
                parent_trial_ids=[r["parent_trial_id"] for r in lineage_rows],
                archived_at=row["archived_at"],
                retention_tier=row["retention_tier"],
                tracking_status=row["tracking_status"],
                hypothesis_version_id=row["hypothesis_version_id"] if "hypothesis_version_id" in row.keys() else None,
            )

    _UPDATABLE_FIELDS = (
        "critic_verdict",
        "defender_verdict",
        "explainer_verdict",
        "leakage_verdict",
        "skeptic_verdict",
        "judge_verdict",
        "final_decision",
        "metrics",
        "pnl_series",
        "archived_at",
        "retention_tier",
        "tracking_status",
    )
    _JSON_FIELDS = {"critic_verdict", "defender_verdict", "explainer_verdict", "leakage_verdict", "skeptic_verdict", "judge_verdict", "metrics"}

    def update_trial(self, trial_id: str, **fields: Any) -> None:
        """Update a bounded set of mutable fields on an existing trial
        (verdicts, final_decision, metrics, post-simulation PnL,
        archive/retention flags).

        trial_id, created_at, expression_text, datasets/operators used,
        region/universe, hypothesis_text, and lineage are write-once at
        create_trial() time. pnl_series is the one deliberate exception:
        the pre-simulation Critic needs a durable Trial Record before the
        Simulator can produce daily PnL, so 1.2 may enrich that child table
        after simulation.
        """
        unknown = set(fields) - set(self._UPDATABLE_FIELDS)
        if unknown:
            raise ValueError(f"update_trial cannot set field(s): {sorted(unknown)}")
        if not fields:
            return
        if "final_decision" in fields:
            fd = fields["final_decision"]
            if fd is not None and fd not in VALID_FINAL_DECISIONS:
                raise ValueError(
                    f"final_decision must be one of {VALID_FINAL_DECISIONS} or None, got {fd!r}"
                )
        if "tracking_status" in fields and fields["tracking_status"] not in VALID_TRACKING_STATUSES:
            raise ValueError(
                f"tracking_status must be one of {VALID_TRACKING_STATUSES}, "
                f"got {fields['tracking_status']!r}"
            )

        pnl_series = fields.pop("pnl_series", None) if "pnl_series" in fields else None
        if pnl_series is not None:
            if not isinstance(pnl_series, dict):
                raise ValueError("pnl_series must be a {date_iso: pnl} dict")
            for trade_date, pnl in pnl_series.items():
                if not isinstance(trade_date, str) or not trade_date:
                    raise ValueError("pnl_series dates must be non-empty strings")
                if isinstance(pnl, bool) or not isinstance(pnl, (int, float)):
                    raise ValueError("pnl_series values must be numeric")

        with self._lock, self._conn:
            exists = self._conn.execute(
                "SELECT 1 FROM trial_records WHERE trial_id = ?", (trial_id,)
            ).fetchone()
            if exists is None:
                raise KeyError(f"no trial_record with trial_id={trial_id!r}")
            if fields:
                set_clause = ", ".join(f"{name} = ?" for name in fields)
                values = [
                    json.dumps(v) if (name in self._JSON_FIELDS and v is not None) else v
                    for name, v in fields.items()
                ]
                self._conn.execute(
                    f"UPDATE trial_records SET {set_clause} WHERE trial_id = ?",
                    (*values, trial_id),
                )
            if pnl_series is not None:
                self._conn.execute(
                    "DELETE FROM trial_pnl_series WHERE trial_id = ?", (trial_id,)
                )
                if pnl_series:
                    self._conn.executemany(
                        "INSERT INTO trial_pnl_series (trial_id, trade_date, pnl) "
                        "VALUES (?, ?, ?)",
                        [(trial_id, date, float(value)) for date, value in pnl_series.items()],
                    )

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def __enter__(self) -> "TrialRecordStorage":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()
