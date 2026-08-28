"""The B6 durable store: thirteen ``fld_*`` tables, eleven named guards.

Two rules shape this file.

**Immutability is enforced by the database, not by discipline.** §7.2 lists eleven
triggers; a missing one means "append-only" was a comment. SQLite cannot attach one
trigger to both UPDATE and DELETE, so each guard the spec writes as
``BEFORE UPDATE/DELETE`` is installed as a pair -- ``trg_x`` on UPDATE and
``trg_x_delete`` on DELETE. :data:`REQUIRED_TRIGGERS` names the eleven guards the spec
requires, plus the one leg §7.2 does not name — ``trg_snapshot_field_immutable_insert``.
That leg exists because the §35.1 adversarial pass got a field into a shortlist through the
gap: ``fld_snapshot_field`` was guarded against UPDATE and DELETE but *not* INSERT, so a row
appended after the pin closed was read back by ``all_fields`` as part of the snapshot, and
neither ``field_count`` nor ``snapshot_hash`` was ever re-checked against the rows.
:meth:`FieldStore.verify_schema` refuses to start without any of them (§24 step 2).

**Nothing here reads a clock.** Every timestamp is supplied by the caller, so a run
can be replayed and a monotonicity violation can be rejected (F-26) instead of
being papered over by whatever ``now()`` happened to return.

Ownership (§3.1) is enforced by convention above this file: ``field_store`` is
imported only from inside ``core/fields/``, and each table has exactly one writing
module.
"""
from __future__ import annotations

import json
import re
import sqlite3
from contextlib import contextmanager
from dataclasses import asdict, is_dataclass
from enum import Enum
from pathlib import Path
from typing import Any, Iterable, Iterator, Mapping, Sequence

from .errors import ClockSkew, ForeignKeysDisabled, PreregistrationNotFrozen, SchemaIncomplete
from .snapshot import canonical_json

#: Bump only with an additive, idempotent migration (§7.4).
SCHEMA_VERSION = 1

SNAPSHOT_STATES: tuple[str, ...] = ("RUNNING", "COMPLETE", "PARTIAL", "DRIFTED", "UNAVAILABLE")
TERMINAL_SNAPSHOT_STATES: tuple[str, ...] = ("COMPLETE", "PARTIAL", "DRIFTED", "UNAVAILABLE")
RUN_STATES: tuple[str, ...] = ("RUNNING", "COMPLETE", "PARTIAL", "FAILED", "ABANDONED")
TERMINAL_RUN_STATES: tuple[str, ...] = ("COMPLETE", "PARTIAL", "FAILED", "ABANDONED")
DRAFT_STATES: tuple[str, ...] = ("DRAFT", "APPROVED", "REJECTED")

#: §18: nobody may approve a rule bundle except a human. These are the names a
#: machine would plausibly write into ``approved_by``; the trigger rejects them.
SYSTEM_ACTORS: tuple[str, ...] = (
    "automation", "system", "ai", "agent", "model", "bot", "llm", "scheduler",
    "cron", "service", "daemon", "worker", "b6", "claude", "codex", "gpt", "assistant",
)

REQUIRED_TABLES: tuple[str, ...] = (
    "fld_snapshot", "fld_snapshot_field", "fld_funnel_run", "fld_funnel_stage",
    "fld_rejection", "fld_crowding_read", "fld_paired_vector",
    "fld_category_usage_state", "fld_category_usage_transition", "fld_screen_result",
    "fld_draft_rule", "fld_provenance_finding", "fld_cache_manifest_check",
)

REQUIRED_TRIGGERS: tuple[str, ...] = (
    "trg_snapshot_immutable", "trg_snapshot_field_immutable",
    "trg_snapshot_field_immutable_insert", "trg_run_no_reopen",
    "trg_stage_append_only", "trg_rejection_append_only", "trg_rejection_reason_required",
    "trg_usage_transition_append_only", "trg_draft_rule_approval_human",
    "trg_draft_rule_no_unapprove", "trg_provenance_append_only",
    "trg_manifest_check_append_only",
)


def _in_list(values: Iterable[str]) -> str:
    return ", ".join("'" + str(value).replace("'", "''") + "'" for value in values)


#: The whitespace SQLite's one-argument ``trim()`` does **not** remove. ``trim(X)`` strips
#: spaces and nothing else, so ``trim(X) = ''`` is false for a tab, a newline or a
#: non-breaking space — and the §35.1 adversarial pass used exactly that to store a rejection
#: whose reason was ``"\t"`` and to approve a rule bundle with a tab for an approver. Both
#: rows read as populated in every UI and are blank to ``str.strip()`` in Python. ``trim(X, Y)``
#: strips every character appearing in ``Y``, so the set is spelled out: space, tab, LF, VT,
#: FF, CR and U+00A0. That is not the whole of Unicode whitespace, which SQLite cannot express
#: without an extension; it is the set a human can type or a template can substitute by
#: accident, and :func:`_text` handles the remainder on the Python side.
_WHITESPACE_CHARS = "char(32,9,10,11,12,13,160)"


def _is_blank(column: str) -> str:
    """SQL for "``column`` is NULL or holds nothing but whitespace"."""
    return f"({column} IS NULL OR trim({column}, {_WHITESPACE_CHARS}) = '')"


_TABLES = f"""
CREATE TABLE IF NOT EXISTS fld_schema_version(
    version INTEGER NOT NULL,
    applied_at TEXT
);
CREATE TABLE IF NOT EXISTS fld_snapshot(
    snapshot_id TEXT PRIMARY KEY,
    taken_at TEXT NOT NULL,
    source TEXT NOT NULL,
    scope_json TEXT NOT NULL,
    filters_json TEXT NOT NULL,
    field_count INTEGER NOT NULL DEFAULT 0,
    dataset_count INTEGER NOT NULL DEFAULT 0,
    reported_total_first_page INTEGER,
    drift_detected INTEGER NOT NULL DEFAULT 0 CHECK(drift_detected IN (0, 1)),
    request_count INTEGER NOT NULL DEFAULT 0,
    snapshot_hash TEXT UNIQUE,
    content_hash TEXT,
    profile_version TEXT NOT NULL,
    cache_manifest_hash TEXT,
    status TEXT NOT NULL CHECK(status IN ({_in_list(SNAPSHOT_STATES)})),
    partial_reason TEXT
);
CREATE TABLE IF NOT EXISTS fld_snapshot_field(
    snapshot_id TEXT NOT NULL,
    field_id TEXT NOT NULL,
    dataset TEXT,
    record_json TEXT NOT NULL,
    PRIMARY KEY(snapshot_id, field_id),
    FOREIGN KEY(snapshot_id) REFERENCES fld_snapshot(snapshot_id)
);
CREATE TABLE IF NOT EXISTS fld_funnel_run(
    run_id TEXT PRIMARY KEY,
    hypothesis_version_id TEXT NOT NULL,
    family_id TEXT,
    snapshot_id TEXT NOT NULL,
    preregistration_id TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    status TEXT NOT NULL CHECK(status IN ({_in_list(RUN_STATES)})),
    stage_count INTEGER NOT NULL DEFAULT 0,
    final_shortlist_json TEXT NOT NULL DEFAULT '[]',
    run_hash TEXT UNIQUE,
    rule_book_version TEXT NOT NULL,
    profile_version TEXT NOT NULL,
    model_name TEXT,
    model_hash TEXT,
    request_count INTEGER NOT NULL DEFAULT 0,
    partial_reason TEXT,
    determinism_hash TEXT,
    FOREIGN KEY(snapshot_id) REFERENCES fld_snapshot(snapshot_id),
    FOREIGN KEY(preregistration_id) REFERENCES gov_preregistration(preregistration_id)
);
"""

_TABLES_MORE = f"""
CREATE TABLE IF NOT EXISTS fld_funnel_stage(
    run_id TEXT NOT NULL,
    stage INTEGER NOT NULL,
    name TEXT NOT NULL,
    kind TEXT NOT NULL CHECK(kind IN ('DETERMINISTIC_API', 'DETERMINISTIC_LOCAL', 'MODEL')),
    input_count INTEGER NOT NULL,
    output_count INTEGER NOT NULL,
    duration_ms INTEGER NOT NULL DEFAULT 0,
    source TEXT NOT NULL,
    snapshot_id TEXT NOT NULL,
    request_count INTEGER NOT NULL DEFAULT 0,
    rejection_count INTEGER NOT NULL DEFAULT 0,
    deterministic_hash TEXT NOT NULL,
    PRIMARY KEY(run_id, stage),
    CHECK(output_count <= input_count),
    FOREIGN KEY(run_id) REFERENCES fld_funnel_run(run_id)
);
CREATE TABLE IF NOT EXISTS fld_rejection(
    run_id TEXT NOT NULL,
    stage INTEGER NOT NULL,
    field_id TEXT NOT NULL,
    reason_code TEXT NOT NULL CHECK(reason_code <> ''),
    citation TEXT,
    detail TEXT,
    snapshot_id TEXT NOT NULL,
    PRIMARY KEY(run_id, stage, field_id),
    FOREIGN KEY(run_id) REFERENCES fld_funnel_run(run_id)
);
CREATE TABLE IF NOT EXISTS fld_crowding_read(
    field_id TEXT NOT NULL,
    instrument_type TEXT NOT NULL,
    region TEXT NOT NULL,
    delay INTEGER NOT NULL,
    universe TEXT NOT NULL,
    snapshot_id TEXT NOT NULL,
    user_count INTEGER,
    alpha_count INTEGER,
    pyramid_multiplier REAL,
    estimator_similarity REAL,
    read_at TEXT NOT NULL,
    count_basis TEXT NOT NULL,
    is_crowded INTEGER,
    threshold_used REAL,
    PRIMARY KEY(field_id, instrument_type, region, delay, universe, snapshot_id),
    FOREIGN KEY(snapshot_id) REFERENCES fld_snapshot(snapshot_id)
);
"""

_TABLES_LAST = f"""
CREATE TABLE IF NOT EXISTS fld_paired_vector(
    value_field_id TEXT NOT NULL,
    key_field_id TEXT NOT NULL,
    snapshot_id TEXT NOT NULL,
    evidence TEXT NOT NULL,
    confidence_basis TEXT NOT NULL,
    detected_at TEXT NOT NULL,
    PRIMARY KEY(value_field_id, key_field_id, snapshot_id),
    FOREIGN KEY(snapshot_id) REFERENCES fld_snapshot(snapshot_id)
);
CREATE TABLE IF NOT EXISTS fld_category_usage_state(
    region TEXT NOT NULL,
    category TEXT NOT NULL,
    state TEXT NOT NULL CHECK(state IN ('AVAILABLE', 'AT_RISK', 'OVERUSED_DISABLED', 'UNKNOWN')),
    share_json TEXT,
    at_risk_threshold REAL,
    denominator_kind TEXT NOT NULL DEFAULT 'UNKNOWN',
    observation_key TEXT,
    updated_at TEXT NOT NULL,
    PRIMARY KEY(region, category)
);
CREATE TABLE IF NOT EXISTS fld_category_usage_transition(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    region TEXT NOT NULL,
    category TEXT NOT NULL,
    share_json TEXT NOT NULL,
    prior_state TEXT NOT NULL,
    new_state TEXT NOT NULL,
    occurred_at TEXT NOT NULL,
    FOREIGN KEY(region, category) REFERENCES fld_category_usage_state(region, category)
);
CREATE TABLE IF NOT EXISTS fld_screen_result(
    run_id TEXT PRIMARY KEY,
    result_json TEXT NOT NULL,
    model_name TEXT,
    prompt_hash TEXT,
    ungrounded_count INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    FOREIGN KEY(run_id) REFERENCES fld_funnel_run(run_id)
);
CREATE TABLE IF NOT EXISTS fld_draft_rule(
    draft_id TEXT PRIMARY KEY,
    result_json TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ({_in_list(DRAFT_STATES)})),
    approved_by TEXT,
    approved_at TEXT,
    bundle_hash TEXT UNIQUE,
    model_name TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS fld_provenance_finding(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    field_id TEXT NOT NULL,
    finding_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    FOREIGN KEY(run_id) REFERENCES fld_funnel_run(run_id)
);
CREATE TABLE IF NOT EXISTS fld_cache_manifest_check(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    path TEXT NOT NULL,
    expected_hash TEXT,
    actual_hash TEXT,
    verdict TEXT NOT NULL,
    checked_at TEXT NOT NULL
);
"""

#: A snapshot row may be written exactly twice: inserted ``RUNNING``, then closed
#: into a terminal status. Anything else -- a second edit, a changed scope, a
#: status that stays ``RUNNING`` -- is history being rewritten.
_TRIGGERS = f"""
CREATE TRIGGER IF NOT EXISTS trg_snapshot_immutable BEFORE UPDATE ON fld_snapshot
WHEN OLD.status <> 'RUNNING'
  OR NEW.status = 'RUNNING'
  OR NEW.snapshot_id <> OLD.snapshot_id
  OR NEW.taken_at <> OLD.taken_at
  OR NEW.scope_json <> OLD.scope_json
BEGIN SELECT RAISE(ABORT, 'SNAPSHOT_IMMUTABLE'); END;
CREATE TRIGGER IF NOT EXISTS trg_snapshot_immutable_delete BEFORE DELETE ON fld_snapshot
WHEN OLD.status <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'SNAPSHOT_IMMUTABLE'); END;
CREATE TRIGGER IF NOT EXISTS trg_snapshot_field_immutable BEFORE UPDATE ON fld_snapshot_field
BEGIN SELECT RAISE(ABORT, 'SNAPSHOT_FIELD_IMMUTABLE'); END;
CREATE TRIGGER IF NOT EXISTS trg_snapshot_field_immutable_delete BEFORE DELETE ON fld_snapshot_field
BEGIN SELECT RAISE(ABORT, 'SNAPSHOT_FIELD_IMMUTABLE'); END;
-- The third leg, and the one §7.2 omits. Guarding UPDATE and DELETE while leaving INSERT
-- open is not immutability: an INSERT after the pin closed adds a field to a snapshot that
-- was supposed to be frozen, and `all_fields` reads it back as if it had been fetched. The
-- §35.1 adversarial pass drove exactly that and got the smuggled id into a shortlist.
-- `complete_snapshot` writes its rows while the parent is still 'RUNNING', inside the same
-- transaction as the close, so every legitimate INSERT passes this and every later one
-- aborts. `IS NOT` rather than `<>` because a row whose parent snapshot does not exist at
-- all must be refused too, and `NULL <> 'RUNNING'` is NULL, which no trigger fires on.
CREATE TRIGGER IF NOT EXISTS trg_snapshot_field_immutable_insert BEFORE INSERT ON fld_snapshot_field
WHEN (SELECT status FROM fld_snapshot WHERE snapshot_id = NEW.snapshot_id) IS NOT 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'SNAPSHOT_FIELD_IMMUTABLE'); END;
CREATE TRIGGER IF NOT EXISTS trg_run_no_reopen BEFORE UPDATE ON fld_funnel_run
WHEN OLD.status IN ({_in_list(TERMINAL_RUN_STATES)})
  OR NEW.status = 'RUNNING'
  OR NEW.run_id <> OLD.run_id
  OR NEW.snapshot_id <> OLD.snapshot_id
  OR NEW.preregistration_id <> OLD.preregistration_id
  OR NEW.hypothesis_version_id <> OLD.hypothesis_version_id
  OR NEW.started_at <> OLD.started_at
BEGIN SELECT RAISE(ABORT, 'RUN_NO_REOPEN'); END;
CREATE TRIGGER IF NOT EXISTS trg_stage_append_only BEFORE UPDATE ON fld_funnel_stage
BEGIN SELECT RAISE(ABORT, 'STAGE_APPEND_ONLY'); END;
CREATE TRIGGER IF NOT EXISTS trg_stage_append_only_delete BEFORE DELETE ON fld_funnel_stage
BEGIN SELECT RAISE(ABORT, 'STAGE_APPEND_ONLY'); END;
CREATE TRIGGER IF NOT EXISTS trg_rejection_append_only BEFORE UPDATE ON fld_rejection
BEGIN SELECT RAISE(ABORT, 'REJECTION_APPEND_ONLY'); END;
CREATE TRIGGER IF NOT EXISTS trg_rejection_append_only_delete BEFORE DELETE ON fld_rejection
BEGIN SELECT RAISE(ABORT, 'REJECTION_APPEND_ONLY'); END;
CREATE TRIGGER IF NOT EXISTS trg_rejection_reason_required BEFORE INSERT ON fld_rejection
WHEN {_is_blank("NEW.reason_code")}
BEGIN SELECT RAISE(ABORT, 'REJECTION_REASON_REQUIRED'); END;
CREATE TRIGGER IF NOT EXISTS trg_usage_transition_append_only BEFORE UPDATE ON fld_category_usage_transition
BEGIN SELECT RAISE(ABORT, 'TRANSITION_APPEND_ONLY'); END;
CREATE TRIGGER IF NOT EXISTS trg_usage_transition_append_only_delete BEFORE DELETE ON fld_category_usage_transition
BEGIN SELECT RAISE(ABORT, 'TRANSITION_APPEND_ONLY'); END;
"""

_APPROVAL_DENIED = (
    f"{_is_blank('NEW.approved_by')}"
    f" OR lower(trim(NEW.approved_by, {_WHITESPACE_CHARS})) IN ({_in_list(SYSTEM_ACTORS)})"
    f" OR {_is_blank('NEW.approved_at')}"
    f" OR {_is_blank('NEW.bundle_hash')}"
)

#: §18: no agent, no scheduler and no config flag may approve a rule bundle. The
#: INSERT twin closes the obvious bypass -- writing a row that is born approved.
_TRIGGERS_MORE = f"""
CREATE TRIGGER IF NOT EXISTS trg_draft_rule_approval_human BEFORE UPDATE ON fld_draft_rule
WHEN NEW.status = 'APPROVED' AND ({_APPROVAL_DENIED})
BEGIN SELECT RAISE(ABORT, 'APPROVAL_REQUIRES_HUMAN'); END;
CREATE TRIGGER IF NOT EXISTS trg_draft_rule_approval_human_insert BEFORE INSERT ON fld_draft_rule
WHEN NEW.status = 'APPROVED' AND ({_APPROVAL_DENIED})
BEGIN SELECT RAISE(ABORT, 'APPROVAL_REQUIRES_HUMAN'); END;
CREATE TRIGGER IF NOT EXISTS trg_draft_rule_no_unapprove BEFORE UPDATE ON fld_draft_rule
WHEN OLD.status = 'APPROVED' AND NEW.status <> 'APPROVED'
BEGIN SELECT RAISE(ABORT, 'APPROVED_IS_TERMINAL'); END;
CREATE TRIGGER IF NOT EXISTS trg_draft_rule_no_unapprove_delete BEFORE DELETE ON fld_draft_rule
WHEN OLD.status = 'APPROVED'
BEGIN SELECT RAISE(ABORT, 'APPROVED_IS_TERMINAL'); END;
CREATE TRIGGER IF NOT EXISTS trg_provenance_append_only BEFORE UPDATE ON fld_provenance_finding
BEGIN SELECT RAISE(ABORT, 'FINDING_APPEND_ONLY'); END;
CREATE TRIGGER IF NOT EXISTS trg_provenance_append_only_delete BEFORE DELETE ON fld_provenance_finding
BEGIN SELECT RAISE(ABORT, 'FINDING_APPEND_ONLY'); END;
CREATE TRIGGER IF NOT EXISTS trg_manifest_check_append_only BEFORE UPDATE ON fld_cache_manifest_check
BEGIN SELECT RAISE(ABORT, 'MANIFEST_CHECK_APPEND_ONLY'); END;
CREATE TRIGGER IF NOT EXISTS trg_manifest_check_append_only_delete BEFORE DELETE ON fld_cache_manifest_check
BEGIN SELECT RAISE(ABORT, 'MANIFEST_CHECK_APPEND_ONLY'); END;
"""

#: §7.3. No partial indexes: a row whose state leaves the predicate would become
#: invisible, which is the defect shape B4's queue already produced.
_INDEXES = """
CREATE INDEX IF NOT EXISTS idx_fld_snapshot_field_snapshot ON fld_snapshot_field(snapshot_id);
CREATE INDEX IF NOT EXISTS idx_fld_snapshot_field_dataset ON fld_snapshot_field(dataset);
CREATE INDEX IF NOT EXISTS idx_fld_stage_run_stage ON fld_funnel_stage(run_id, stage);
CREATE INDEX IF NOT EXISTS idx_fld_rejection_run_stage ON fld_rejection(run_id, stage);
CREATE INDEX IF NOT EXISTS idx_fld_rejection_run_reason ON fld_rejection(run_id, reason_code);
CREATE INDEX IF NOT EXISTS idx_fld_crowding_field ON fld_crowding_read(field_id);
CREATE INDEX IF NOT EXISTS idx_fld_usage_state_region_category ON fld_category_usage_state(region, category);
"""

MIGRATIONS: tuple[str, ...] = (_TABLES, _TABLES_MORE, _TABLES_LAST, _TRIGGERS, _TRIGGERS_MORE, _INDEXES)

#: Columns added after the first release. SQLite has no ``ADD COLUMN IF NOT EXISTS``, so
#: these are applied through ``PRAGMA table_info`` instead of a blind ``ALTER`` — an
#: idempotent migration that a second startup must not turn into an error (§7.4).
#:
#: ``determinism_hash`` exists because §22 requires two runs with identical inputs to carry
#: **identical** ``run_hash`` values while ``run_hash`` is ``UNIQUE``. The unique column
#: keeps the first run's canonical hash; this one records the same value on every run, so
#: the identity §32 test 66 checks is readable for any pair of runs.
ADDED_COLUMNS: tuple[tuple[str, str, str], ...] = (
    ("fld_funnel_run", "determinism_hash", "TEXT"),
    ("fld_snapshot", "content_hash", "TEXT"),
)

_VERSION_TABLE = """
CREATE TABLE IF NOT EXISTS fld_schema_version(version INTEGER NOT NULL, applied_at TEXT);
"""

#: Matches one trigger definition in the DDL above, from ``CREATE`` to its terminating
#: ``END;``. Non-greedy because the bodies are single-statement and never nest an ``END``.
_TRIGGER_DDL = re.compile(
    r"CREATE\s+TRIGGER\s+IF\s+NOT\s+EXISTS\s+(\w+)\b.*?\bEND\s*;", re.IGNORECASE | re.DOTALL,
)


def _normalise_sql(text: str) -> str:
    """Collapse whitespace and drop a trailing ``;`` so two spellings of one trigger compare
    equal. SQLite stores the statement text verbatim, so a reformatted DDL would otherwise
    look like a changed guard."""
    return " ".join(str(text).split()).rstrip(";").strip().lower()


def _intended_triggers() -> dict[str, str]:
    """Every trigger this module would create, keyed by name, normalised for comparison."""
    intended: dict[str, str] = {}
    for script in (_TRIGGERS, _TRIGGERS_MORE):
        for match in _TRIGGER_DDL.finditer(script):
            intended[match.group(1)] = _normalise_sql(match.group(0))
    return intended


def _stale_triggers(connection: sqlite3.Connection) -> tuple[str, ...]:
    """Triggers whose installed body no longer matches this module's DDL.

    ``CREATE TRIGGER IF NOT EXISTS`` is a no-op against a database that already has the
    name, so *tightening a guard in code silently leaves every existing database on the old
    guard* — the same defect shape as a column added to a ``CREATE TABLE IF NOT EXISTS``,
    which is why :data:`ADDED_COLUMNS` exists. It was found the hard way: the §35.1
    adversarial pass tightened ``trg_rejection_reason_required`` to catch a tab, and nothing
    in the migration path would have delivered that to a database created a day earlier.

    The names are returned rather than dropped here so the caller can put the ``DROP``s in
    the *same* transaction as the ``CREATE``s. Dropping in a transaction of its own would
    leave a window in which the table is unguarded, and a crash inside that window would
    leave it unguarded permanently.
    """
    intended = _intended_triggers()
    try:
        rows = connection.execute(
            "SELECT name, sql FROM sqlite_master WHERE type='trigger'"
        ).fetchall()
    except sqlite3.Error:  # pragma: no cover - a database too broken to read is the DDL's problem
        return ()
    stale = [
        str(row["name"])
        for row in rows
        if str(row["name"]) in intended
        and _normalise_sql(row["sql"] or "") != intended[str(row["name"])]
    ]
    return tuple(sorted(stale))


_MEMORY_SEQ = [0]


def _as_dict(value: Any) -> dict[str, Any]:
    if is_dataclass(value) and not isinstance(value, type):
        return asdict(value)
    if isinstance(value, Mapping):
        return dict(value)
    return {key: getattr(value, key) for key in getattr(value, "__slots__", ()) or ()}


def _json(value: Any) -> str:
    """Canonical JSON so a stored row hashes the same on every machine."""
    if isinstance(value, (str, bytes)):
        return value if isinstance(value, str) else value.decode("utf-8", "replace")
    if is_dataclass(value) and not isinstance(value, type):
        value = asdict(value)
    return canonical_json(value)


def _text(value: Any) -> str:
    """``str(SomeStrEnum.MEMBER)`` renders ``'ReasonCode.LOW_COVERAGE'`` on 3.11.
    Stored codes must be the value, or every downstream ``GROUP BY reason_code``
    splits into two."""
    if isinstance(value, Enum):
        return str(value.value)
    return "" if value is None else str(value)


def _guard(cursor: sqlite3.Cursor, what: str) -> None:
    """A guarded UPDATE must touch exactly one row (§23)."""
    if cursor.rowcount != 1:
        from .errors import B6Error

        raise B6Error(f"{what} lost compare-and-swap", reason_code="LOST_COMPARE_AND_SWAP")


def _insert_stage_row(connection: sqlite3.Connection, *, run_id: str, stage: Any) -> None:
    row = _as_dict(stage)
    connection.execute(
        "INSERT INTO fld_funnel_stage(run_id, stage, name, kind, input_count, output_count,"
        " duration_ms, source, snapshot_id, request_count, rejection_count, deterministic_hash)"
        " VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            str(run_id), int(row["stage"]), str(row["name"]), _text(row["kind"]),
            int(row["input_count"]), int(row["output_count"]), int(row.get("duration_ms") or 0),
            _text(row.get("source")) or "LOCAL", str(row.get("snapshot_id") or ""),
            int(row.get("request_count") or 0), int(row.get("rejection_count") or 0),
            str(row.get("deterministic_hash") or ""),
        ),
    )


def _insert_rejection_rows(
    connection: sqlite3.Connection, *, run_id: str, rejections: Iterable[Any],
) -> int:
    written = 0
    for rejection in rejections:
        row = _as_dict(rejection)
        stage, field_id = int(row["stage"]), str(row["field_id"])
        reason = _text(row["reason_code"])
        try:
            connection.execute(
                "INSERT INTO fld_rejection(run_id, stage, field_id, reason_code, citation,"
                " detail, snapshot_id) VALUES(?,?,?,?,?,?,?)",
                (
                    str(run_id), stage, field_id, reason,
                    _text(row.get("citation")) or None, _text(row.get("detail")) or None,
                    str(row.get("snapshot_id") or ""),
                ),
            )
        except sqlite3.IntegrityError as failure:
            # Only a duplicate primary key is worth reconciling. A guard that aborted for
            # any other reason -- a blank reason code, a missing run -- must surface as
            # itself: reporting REJECTION_REASON_CONFLICT for a reason that was never
            # supplied sends a reader looking for a second, different reason that does not
            # exist. The trigger names itself in the message, so match on that.
            if "REJECTION_REASON_REQUIRED" in str(failure):
                raise
            existing = connection.execute(
                "SELECT reason_code FROM fld_rejection WHERE run_id=? AND stage=? AND field_id=?",
                (str(run_id), stage, field_id),
            ).fetchone()
            if existing is None or str(existing["reason_code"]) != reason:
                raise B6Error(
                    "conflicting rejection reasons for one field at one stage",
                    reason_code="REJECTION_REASON_CONFLICT",
                    field_id=field_id,
                    stage=str(stage),
                ) from None
            continue
        written += 1
    return written


def _insert_run_row(
    connection: sqlite3.Connection,
    *,
    run_id: str,
    hypothesis_version_id: str,
    family_id: str | None,
    snapshot_id: str,
    preregistration_id: str,
    started_at: str,
    rule_book_version: str,
    profile_version: str,
    run_hash: str | None,
    determinism_hash: str | None,
) -> bool:
    """Insert one ``RUNNING`` row, giving up ``run_hash`` if another run already holds it.

    Written as INSERT-then-catch rather than SELECT-then-INSERT: the ``UNIQUE`` index is the
    only thing that can decide the race, so asking it is cheaper and correct where a prior
    read is neither.
    """
    columns = (
        "INSERT INTO fld_funnel_run(run_id, hypothesis_version_id, family_id, snapshot_id,"
        " preregistration_id, started_at, status, run_hash, determinism_hash,"
        " rule_book_version, profile_version) VALUES(?,?,?,?,?,?, 'RUNNING', ?,?,?,?)"
    )
    head = (
        str(run_id), str(hypothesis_version_id), family_id, str(snapshot_id),
        str(preregistration_id), str(started_at),
    )
    tail = (
        (str(determinism_hash) if determinism_hash else None),
        str(rule_book_version), str(profile_version),
    )
    canonical = str(run_hash) if run_hash else None
    try:
        connection.execute(columns, head + (canonical,) + tail)
        return canonical is not None
    except sqlite3.IntegrityError as error:
        if canonical is None or "run_hash" not in str(error):
            raise
    connection.execute(columns, head + (None,) + tail)
    return False


class FieldStore:
    """Every durable B6 fact passes through here."""

    def __init__(self, db_path: str | Path, *, schema_version: int = SCHEMA_VERSION) -> None:
        raw = "" if db_path is None else str(db_path)
        self._anchor: sqlite3.Connection | None = None
        if raw in ("", ":memory:"):
            _MEMORY_SEQ[0] += 1
            self.db_path = f"file:b6mem{_MEMORY_SEQ[0]}?mode=memory&cache=shared"
            self._anchor = sqlite3.connect(self.db_path, uri=True, isolation_level=None)
        else:
            self.db_path = raw
            parent = Path(raw).expanduser().parent
            if str(parent) not in ("", "."):
                parent.mkdir(parents=True, exist_ok=True)
        self._uri = self.db_path.startswith("file:")
        self.schema_version = int(schema_version)
        self._migrate()
        self.verify_schema()

    # -- connections -------------------------------------------------------

    def connect(self) -> sqlite3.Connection:
        """A configured connection. §7: the four PRAGMAs are per-connection, and
        ``foreign_keys`` is read back because a silently-off pragma makes the link
        from a run to its frozen preregistration decorative."""
        connection = sqlite3.connect(self.db_path, timeout=30.0, isolation_level=None, uri=self._uri)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA busy_timeout=30000")
        connection.execute("PRAGMA synchronous=NORMAL")
        enabled = connection.execute("PRAGMA foreign_keys").fetchone()
        if enabled is None or int(enabled[0]) != 1:
            connection.close()
            raise ForeignKeysDisabled("foreign key enforcement unavailable")
        return connection

    @contextmanager
    def reading(self) -> Iterator[sqlite3.Connection]:
        connection = self.connect()
        try:
            yield connection
        finally:
            connection.close()

    @contextmanager
    def writing(self) -> Iterator[sqlite3.Connection]:
        """``BEGIN IMMEDIATE`` (§23): take the write lock up front rather than
        discovering the conflict half way through a multi-table write."""
        connection = self.connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            yield connection
            connection.execute("COMMIT")
        except BaseException:
            try:
                connection.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
        finally:
            connection.close()

    # -- schema ------------------------------------------------------------

    def _migrate(self) -> None:
        """Additive, idempotent DDL in one transaction (§7.4).

        The version table is created first and on its own, because the guard that
        refuses a newer database has to be readable before any other DDL runs.
        """
        connection = self.connect()
        try:
            connection.executescript("BEGIN IMMEDIATE;\n" + _VERSION_TABLE + "\nCOMMIT;")
            found = connection.execute("SELECT max(version) FROM fld_schema_version").fetchone()[0]
            stored = int(found or 0)
            if stored > self.schema_version:
                raise SchemaIncomplete(
                    f"database schema version {stored} is newer than this code ({self.schema_version})",
                    reason_code="SCHEMA_VERSION_AHEAD",
                )
            script = ["BEGIN IMMEDIATE;"]
            script.extend(
                f"DROP TRIGGER IF EXISTS {name};" for name in _stale_triggers(connection)
            )
            script.extend(MIGRATIONS)
            script.append(
                "INSERT INTO fld_schema_version(version, applied_at) SELECT "
                f"{self.schema_version}, NULL WHERE NOT EXISTS("
                f"SELECT 1 FROM fld_schema_version WHERE version={self.schema_version});"
            )
            script.append("COMMIT;")
            connection.executescript("\n".join(script))
            self._add_missing_columns(connection)
        finally:
            connection.close()

    @staticmethod
    def _add_missing_columns(connection: sqlite3.Connection) -> None:
        """Apply :data:`ADDED_COLUMNS` to a database created before they existed.

        ``CREATE TABLE IF NOT EXISTS`` leaves an older table untouched, so a column added
        to the DDL after the first release never reaches an existing database. SQLite has
        no ``ADD COLUMN IF NOT EXISTS``, and a blind ``ALTER`` fails on the second startup,
        so the current columns are read first and only the genuinely absent ones are added.
        """
        for table, column, declaration in ADDED_COLUMNS:
            try:
                present = {
                    str(row[1])
                    for row in connection.execute(f"PRAGMA table_info({table})").fetchall()
                }
            except sqlite3.Error:  # pragma: no cover - table absent, DDL above will report it
                continue
            if not present or column in present:
                continue
            connection.execute("BEGIN IMMEDIATE")
            try:
                connection.execute(f"ALTER TABLE {table} ADD COLUMN {column} {declaration}")
                connection.execute("COMMIT")
            except sqlite3.OperationalError:
                # Another process won the race and added it first; that is the wanted state.
                connection.execute("ROLLBACK")

    def stored_schema_version(self) -> int:
        with self.reading() as connection:
            found = connection.execute("SELECT max(version) FROM fld_schema_version").fetchone()[0]
        return int(found or 0)

    def missing_schema(self) -> tuple[tuple[str, ...], tuple[str, ...]]:
        with self.reading() as connection:
            names = {
                str(row["name"])
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type IN ('table', 'trigger')"
                )
            }
        return (
            tuple(name for name in REQUIRED_TABLES if name not in names),
            tuple(name for name in REQUIRED_TRIGGERS if name not in names),
        )

    def verify_schema(self) -> None:
        """§24 step 2: a missing trigger means immutability was enforced by nothing."""
        tables, triggers = self.missing_schema()
        if tables or triggers:
            raise SchemaIncomplete(
                "incomplete B6 schema", missing_tables=",".join(tables), missing_triggers=",".join(triggers)
            )

    # -- snapshots ---------------------------------------------------------

    def begin_snapshot(
        self,
        *,
        snapshot_id: str,
        taken_at: str,
        source: str,
        scope: Any,
        filters: Any,
        profile_version: str,
        cache_manifest_hash: str | None = None,
    ) -> None:
        """Open a pin as ``RUNNING`` so a crash leaves evidence rather than silence."""
        with self.writing() as connection:
            connection.execute(
                "INSERT INTO fld_snapshot(snapshot_id, taken_at, source, scope_json, filters_json,"
                " profile_version, cache_manifest_hash, status) VALUES(?,?,?,?,?,?,?, 'RUNNING')",
                (
                    str(snapshot_id), str(taken_at), str(source), _json(scope), _json(filters),
                    str(profile_version), cache_manifest_hash,
                ),
            )

    def complete_snapshot(
        self,
        *,
        snapshot_id: str,
        status: str,
        fields: Sequence[Any],
        snapshot_hash: str,
        dataset_count: int,
        reported_total_first_page: int | None,
        drift_detected: bool,
        request_count: int,
        partial_reason: str | None = None,
        source: str | None = None,
    ) -> str:
        """Close the pin and write its field rows in one transaction (§23 rule 1).

        Returns the snapshot id in force. ``UNIQUE(snapshot_hash)`` means an
        identical catalogue is already pinned; rather than storing the same content
        twice, the half-open row is discarded and the existing pin is returned. That
        reuse is conditional on the two pins agreeing about *completeness*, which it was
        not until the §35.1 adversarial pass: the first 50 rows of an 80-field catalogue
        hash exactly like a 50-field catalogue that ended honestly, so a budget-exhausted
        ``PARTIAL`` sweep collided with the earlier ``COMPLETE`` pin and was handed back its
        id — reporting ``status COMPLETE`` and ``partial_reason NULL`` for a sweep that saw
        five eighths of the fields. A pin whose content collides with a pin of a *different*
        status is therefore stored on its own, with a ``NULL`` ``snapshot_hash`` because the
        content no longer identifies it, and ``content_hash`` carrying the fingerprint so
        replay can still detect the rows changing underneath it.

        ``source`` is settable exactly here, on the one sanctioned ``RUNNING`` →
        terminal transition, because the source is not known for certain until the
        ingest finishes: a live sweep that fails over to the CSV cache must record the
        source the rows actually came from, not the one it hoped for (§4 rule 2).
        """
        if status not in TERMINAL_SNAPSHOT_STATES:
            raise ValueError(f"not a terminal snapshot status: {status}")
        digest = str(snapshot_hash) if snapshot_hash else None

        def close(stored_hash: str | None) -> None:
            with self.writing() as connection:
                for record in fields:
                    row = _as_dict(record)
                    connection.execute(
                        "INSERT INTO fld_snapshot_field(snapshot_id, field_id, dataset, record_json)"
                        " VALUES(?,?,?,?)",
                        (str(snapshot_id), str(row.get("field_id")), row.get("dataset"), _json(row)),
                    )
                cursor = connection.execute(
                    "UPDATE fld_snapshot SET status=?, snapshot_hash=?, content_hash=?, field_count=?,"
                    " dataset_count=?, reported_total_first_page=?, drift_detected=?, request_count=?,"
                    " partial_reason=?, source=COALESCE(?, source)"
                    " WHERE snapshot_id=? AND status='RUNNING'",
                    (
                        str(status), stored_hash, digest, len(fields),
                        int(dataset_count), reported_total_first_page, int(bool(drift_detected)),
                        int(request_count), partial_reason,
                        (str(source) if source else None), str(snapshot_id),
                    ),
                )
                _guard(cursor, "snapshot completion")

        try:
            close(digest)
        except sqlite3.IntegrityError:
            existing = self._pin_for_hash(digest)
            if existing is None or existing[0] == str(snapshot_id):
                raise
            if existing[1] == str(status):
                self.discard_running_snapshot(snapshot_id)
                return existing[0]
            # Same rows, different verdict about whether they are all of them. Both pins
            # are true and neither may be dropped, so this one keeps its own row and
            # gives up the identity: the content is the *other* pin's name for itself.
            close(None)
        return str(snapshot_id)


    def close_snapshot_without_fields(
        self, *, snapshot_id: str, status: str, partial_reason: str, request_count: int = 0,
        source: str | None = None,
    ) -> None:
        """``UNAVAILABLE``/``DRIFTED``: a pin that never became usable still records why."""
        if status not in TERMINAL_SNAPSHOT_STATES:
            raise ValueError(f"not a terminal snapshot status: {status}")
        with self.writing() as connection:
            cursor = connection.execute(
                "UPDATE fld_snapshot SET status=?, partial_reason=?, request_count=?,"
                " source=COALESCE(?, source)"
                " WHERE snapshot_id=? AND status='RUNNING'",
                (
                    str(status), str(partial_reason), int(request_count),
                    (str(source) if source else None), str(snapshot_id),
                ),
            )
            _guard(cursor, "snapshot closure")

    def discard_running_snapshot(self, snapshot_id: str) -> None:
        """Remove a pin that never reached a terminal status. The delete trigger
        allows this only while the row is ``RUNNING``."""
        with self.writing() as connection:
            connection.execute(
                "DELETE FROM fld_snapshot WHERE snapshot_id=? AND status='RUNNING'", (str(snapshot_id),)
            )

    def snapshot_id_for_hash(self, snapshot_hash: str) -> str | None:
        with self.reading() as connection:
            row = connection.execute(
                "SELECT snapshot_id FROM fld_snapshot WHERE snapshot_hash=?", (str(snapshot_hash),)
            ).fetchone()
        return None if row is None else str(row["snapshot_id"])

    def _pin_for_hash(self, snapshot_hash: str | None) -> tuple[str, str] | None:
        """``(snapshot_id, status)`` of the pin already holding this content, if any.

        The status is what :meth:`complete_snapshot` needs and the id alone cannot give it:
        reusing a pin is only sound when both sweeps agree the catalogue was exhausted.
        """
        if not snapshot_hash:
            return None
        with self.reading() as connection:
            row = connection.execute(
                "SELECT snapshot_id, status FROM fld_snapshot WHERE snapshot_hash=?",
                (str(snapshot_hash),),
            ).fetchone()
        return None if row is None else (str(row["snapshot_id"]), str(row["status"]))

    def snapshot_row(self, snapshot_id: str) -> dict[str, Any] | None:
        with self.reading() as connection:
            row = connection.execute(
                "SELECT * FROM fld_snapshot WHERE snapshot_id=?", (str(snapshot_id),)
            ).fetchone()
        return None if row is None else dict(row)

    def snapshot_rows(self, *, status: str | None = None) -> list[dict[str, Any]]:
        query = "SELECT * FROM fld_snapshot"
        parameters: tuple[Any, ...] = ()
        if status is not None:
            query += " WHERE status=?"
            parameters = (str(status),)
        query += " ORDER BY taken_at, snapshot_id"
        with self.reading() as connection:
            return [dict(row) for row in connection.execute(query, parameters)]

    def snapshot_fields(self, snapshot_id: str) -> list[dict[str, Any]]:
        with self.reading() as connection:
            return [
                json.loads(row["record_json"])
                for row in connection.execute(
                    "SELECT record_json FROM fld_snapshot_field WHERE snapshot_id=? ORDER BY field_id",
                    (str(snapshot_id),),
                )
            ]

    def snapshot_field(self, snapshot_id: str, field_id: str) -> dict[str, Any] | None:
        with self.reading() as connection:
            row = connection.execute(
                "SELECT record_json FROM fld_snapshot_field WHERE snapshot_id=? AND field_id=?",
                (str(snapshot_id), str(field_id)),
            ).fetchone()
        return None if row is None else json.loads(row["record_json"])

    # -- runs, stages, rejections -----------------------------------------

    def insert_run(
        self,
        *,
        run_id: str,
        hypothesis_version_id: str,
        family_id: str | None,
        snapshot_id: str,
        preregistration_id: str,
        started_at: str,
        rule_book_version: str,
        profile_version: str,
        run_hash: str | None = None,
        determinism_hash: str | None = None,
    ) -> bool:
        """Open a run. The FK on ``preregistration_id`` is the mechanism behind
        "no run without a frozen preregistration": if B5's table is not in this
        database the insert cannot succeed, and B6 says so in its own vocabulary.

        Returns whether this run holds the canonical ``run_hash``. §22 asks two runs over
        the same prereg and snapshot to agree on their deterministic hash, but ``run_hash``
        is ``UNIQUE`` — the second insert cannot repeat it. So the repeat run keeps
        ``run_hash`` NULL and both runs carry the value in ``determinism_hash``, which is
        what a determinism check should compare anyway: the unique column is an index, not
        a measurement.
        """
        try:
            with self.writing() as connection:
                return _insert_run_row(
                    connection,
                    run_id=run_id, hypothesis_version_id=hypothesis_version_id,
                    family_id=family_id, snapshot_id=snapshot_id,
                    preregistration_id=preregistration_id, started_at=started_at,
                    rule_book_version=rule_book_version, profile_version=profile_version,
                    run_hash=run_hash,
                    determinism_hash=determinism_hash if determinism_hash else run_hash,
                )
        except sqlite3.OperationalError as error:
            if "gov_preregistration" in str(error):
                raise PreregistrationNotFrozen(
                    "no preregistration table in this database", reason_code="PREREGISTRATION_NOT_FROZEN"
                ) from error
            raise

    def run_id_for_hash(self, run_hash: str) -> str | None:
        with self.reading() as connection:
            row = connection.execute(
                "SELECT run_id FROM fld_funnel_run WHERE run_hash=?", (str(run_hash),)
            ).fetchone()
        return None if row is None else str(row["run_id"])

    def determinism_hash(self, run_id: str) -> str | None:
        """The hash recorded for every run, repeat or not. §22 test 66 compares two of these."""
        with self.reading() as connection:
            row = connection.execute(
                "SELECT determinism_hash FROM fld_funnel_run WHERE run_id=?", (str(run_id),)
            ).fetchone()
        if row is None:
            return None
        found = row["determinism_hash"]
        return None if found is None else str(found)

    def run_ids_for_determinism_hash(self, determinism_hash: str) -> tuple[str, ...]:
        """Every run that reached the same deterministic answer, oldest first."""
        with self.reading() as connection:
            rows = connection.execute(
                "SELECT run_id FROM fld_funnel_run WHERE determinism_hash=?"
                " ORDER BY started_at, run_id",
                (str(determinism_hash),),
            ).fetchall()
        return tuple(str(row["run_id"]) for row in rows)

    def finish_run(
        self,
        *,
        run_id: str,
        status: str,
        finished_at: str,
        stage_count: int,
        final_shortlist: Sequence[str],
        request_count: int = 0,
        model_name: str | None = None,
        model_hash: str | None = None,
        partial_reason: str | None = None,
        run_hash: str | None = None,
        determinism_hash: str | None = None,
    ) -> None:
        """Close a run and, if it earned one, stamp its hash.

        The hashes are written **here** rather than at ``insert_run`` because E-27 requires a
        cancelled run to carry no ``run_hash``: a hash written on the way in would have to be
        deleted on the way out, and a terminal row is immutable by trigger. Writing it at
        closure means an unfinished run simply never has one.
        """
        if status not in TERMINAL_RUN_STATES:
            raise ValueError(f"not a terminal run status: {status}")
        canonical = str(run_hash) if run_hash else None
        witness = str(determinism_hash) if determinism_hash else canonical
        statement = (
            "UPDATE fld_funnel_run SET status=?, finished_at=?, stage_count=?, final_shortlist_json=?,"
            " request_count=?, model_name=?, model_hash=?, partial_reason=?,"
            " run_hash=?, determinism_hash=? WHERE run_id=? AND status='RUNNING'"
        )
        head = (
            str(status), str(finished_at), int(stage_count),
            canonical_json([str(item) for item in final_shortlist]), int(request_count),
            model_name, model_hash, partial_reason,
        )
        with self.writing() as connection:
            try:
                cursor = connection.execute(statement, head + (canonical, witness, str(run_id)))
            except sqlite3.IntegrityError as error:
                if canonical is None or "run_hash" not in str(error):
                    raise
                # An earlier identical run already holds the unique hash; §22 only requires
                # the two runs to *agree*, which ``determinism_hash`` records for both.
                cursor = connection.execute(statement, head + (None, witness, str(run_id)))
            _guard(cursor, "run closure")

    def run_row(self, run_id: str) -> dict[str, Any] | None:
        with self.reading() as connection:
            row = connection.execute(
                "SELECT * FROM fld_funnel_run WHERE run_id=?", (str(run_id),)
            ).fetchone()
        return None if row is None else dict(row)

    def run_rows(self, *, status: str | None = None) -> list[dict[str, Any]]:
        query = "SELECT * FROM fld_funnel_run"
        parameters: tuple[Any, ...] = ()
        if status is not None:
            query += " WHERE status=?"
            parameters = (str(status),)
        query += " ORDER BY started_at, run_id"
        with self.reading() as connection:
            return [dict(row) for row in connection.execute(query, parameters)]

    def insert_stage(self, *, run_id: str, stage: Any) -> None:
        with self.writing() as connection:
            _insert_stage_row(connection, run_id=run_id, stage=stage)

    def record_stage(self, *, run_id: str, stage: Any, rejections: Iterable[Any] = ()) -> int:
        """§23.1: one stage's row **and** its rejections, or neither.

        Two separate transactions would let a crash between them leave a stage claiming
        ``rejection_count=137`` with no rows to show for it — a funnel that cannot explain
        137 fields while reporting that it can. Test 120 injects that failure.
        """
        with self.writing() as connection:
            _insert_stage_row(connection, run_id=run_id, stage=stage)
            return _insert_rejection_rows(connection, run_id=run_id, rejections=rejections)

    def stage_rows(self, run_id: str) -> list[dict[str, Any]]:
        with self.reading() as connection:
            return [
                dict(row)
                for row in connection.execute(
                    "SELECT * FROM fld_funnel_stage WHERE run_id=? ORDER BY stage", (str(run_id),)
                )
            ]

    def insert_rejections(self, *, run_id: str, rejections: Iterable[Any]) -> int:
        """One row per rejected field per stage.

        §22's key is ``(run_id, field_id, stage, reason_code)`` while §7.1's PK is
        ``(run_id, stage, field_id)``; the PK is the stricter of the two and wins. The
        write is INSERT-then-catch (§22: never SELECT-then-INSERT). A duplicate whose
        ``reason_code`` matches is the idempotent replay §22 describes and is skipped;
        a duplicate carrying a *different* reason means two stages disagree about why
        one field died, which is a merge error and raises.
        """
        with self.writing() as connection:
            return _insert_rejection_rows(connection, run_id=run_id, rejections=rejections)

    def rejection_rows(self, run_id: str, *, stage: int | None = None) -> list[dict[str, Any]]:
        query = "SELECT * FROM fld_rejection WHERE run_id=?"
        parameters: list[Any] = [str(run_id)]
        if stage is not None:
            query += " AND stage=?"
            parameters.append(int(stage))
        query += " ORDER BY stage, field_id"
        with self.reading() as connection:
            return [dict(row) for row in connection.execute(query, tuple(parameters))]

    def rejection_for(self, run_id: str, field_id: str) -> dict[str, Any] | None:
        with self.reading() as connection:
            row = connection.execute(
                "SELECT * FROM fld_rejection WHERE run_id=? AND field_id=? ORDER BY stage LIMIT 1",
                (str(run_id), str(field_id)),
            ).fetchone()
        return None if row is None else dict(row)

    def rejection_counts(self, run_id: str) -> dict[str, int]:
        """The UI groups by reason; §7.3's ``(run_id, reason_code)`` index is for this."""
        with self.reading() as connection:
            return {
                str(row["reason_code"]): int(row["n"])
                for row in connection.execute(
                    "SELECT reason_code, count(*) AS n FROM fld_rejection WHERE run_id=?"
                    " GROUP BY reason_code ORDER BY reason_code",
                    (str(run_id),),
                )
            }

    # -- crowding and paired vectors ---------------------------------------

    def upsert_crowding_read(self, read: Any) -> None:
        row = _as_dict(read)
        scope = _as_dict(row.get("scope")) if row.get("scope") is not None else {}
        with self.writing() as connection:
            connection.execute(
                "INSERT INTO fld_crowding_read(field_id, instrument_type, region, delay, universe,"
                " snapshot_id, user_count, alpha_count, pyramid_multiplier, estimator_similarity,"
                " read_at, count_basis, is_crowded, threshold_used) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)"
                " ON CONFLICT(field_id, instrument_type, region, delay, universe, snapshot_id) DO UPDATE SET"
                " user_count=excluded.user_count, alpha_count=excluded.alpha_count,"
                " pyramid_multiplier=excluded.pyramid_multiplier,"
                " estimator_similarity=excluded.estimator_similarity, read_at=excluded.read_at,"
                " count_basis=excluded.count_basis, is_crowded=excluded.is_crowded,"
                " threshold_used=excluded.threshold_used",
                (
                    str(row["field_id"]), _text(scope.get("instrument_type")), _text(scope.get("region")),
                    int(scope.get("delay") or 0), _text(scope.get("universe")),
                    str(row.get("snapshot_id") or ""), row.get("user_count"), row.get("alpha_count"),
                    row.get("pyramid_multiplier"), row.get("estimator_similarity"),
                    _text(row.get("read_at")), _text(row.get("count_basis")) or "UNKNOWN",
                    (None if row.get("is_crowded") is None else int(bool(row["is_crowded"]))),
                    row.get("threshold_used"),
                ),
            )

    def crowding_rows(self, *, field_id: str | None = None, snapshot_id: str | None = None) -> list[dict[str, Any]]:
        clauses: list[str] = []
        parameters: list[Any] = []
        if field_id is not None:
            clauses.append("field_id=?")
            parameters.append(str(field_id))
        if snapshot_id is not None:
            clauses.append("snapshot_id=?")
            parameters.append(str(snapshot_id))
        query = "SELECT * FROM fld_crowding_read"
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        query += " ORDER BY field_id, region, universe"
        with self.reading() as connection:
            return [dict(row) for row in connection.execute(query, tuple(parameters))]

    def insert_paired_vectors(self, *, snapshot_id: str, pairs: Iterable[Any]) -> int:
        written = 0
        with self.writing() as connection:
            for pair in pairs:
                row = _as_dict(pair)
                connection.execute(
                    "INSERT INTO fld_paired_vector(value_field_id, key_field_id, snapshot_id, evidence,"
                    " confidence_basis, detected_at) VALUES(?,?,?,?,?,?)"
                    " ON CONFLICT(value_field_id, key_field_id, snapshot_id) DO NOTHING",
                    (
                        str(row["value_field_id"]), str(row["key_field_id"]), str(snapshot_id),
                        _text(row.get("evidence")), _text(row.get("confidence_basis")),
                        _text(row.get("detected_at")),
                    ),
                )
                written += 1
        return written

    def paired_vector_rows(self, snapshot_id: str) -> list[dict[str, Any]]:
        with self.reading() as connection:
            return [
                dict(row)
                for row in connection.execute(
                    "SELECT * FROM fld_paired_vector WHERE snapshot_id=?"
                    " ORDER BY value_field_id, key_field_id",
                    (str(snapshot_id),),
                )
            ]

    # -- category usage ----------------------------------------------------

    def usage_state_row(self, *, region: str, category: str) -> dict[str, Any] | None:
        with self.reading() as connection:
            row = connection.execute(
                "SELECT * FROM fld_category_usage_state WHERE region=? AND category=?",
                (_text(region), _text(category)),
            ).fetchone()
        return None if row is None else dict(row)

    def usage_state_rows(self, *, region: str | None = None) -> list[dict[str, Any]]:
        query = "SELECT * FROM fld_category_usage_state"
        parameters: tuple[Any, ...] = ()
        if region is not None:
            query += " WHERE region=?"
            parameters = (_text(region),)
        query += " ORDER BY region, category"
        with self.reading() as connection:
            return [dict(row) for row in connection.execute(query, parameters)]

    def apply_usage_state(
        self,
        *,
        region: str,
        category: str,
        new_state: str,
        share: Any,
        at_risk_threshold: float | None,
        denominator_kind: str,
        occurred_at: str,
        observation_key: str | None = None,
    ) -> tuple[str, bool]:
        """Write the current state and, only if the state actually changed, one
        transition row. §22: re-observing the same share must not append history.

        ``observation_key`` is §22's ``(region, category, day, share_bucket)`` key. §7.1
        sanctions no observations table, so the key is carried on the single state row
        and compared inside the same ``BEGIN IMMEDIATE`` that would write the
        transition — a compare-and-swap rather than a check-then-write.

        Returns ``(prior_state, transitioned)``. The state row and its transition
        row commit together, so history can never disagree with the present.
        """
        region_text, category_text = _text(region), _text(category)
        state_text, when = _text(new_state), _text(occurred_at)
        key_text = _text(observation_key) if observation_key is not None else None
        share_json = _json(share) if share is not None else None
        with self.writing() as connection:
            found = connection.execute(
                "SELECT state, observation_key FROM fld_category_usage_state"
                " WHERE region=? AND category=?",
                (region_text, category_text),
            ).fetchone()
            prior = "UNKNOWN" if found is None else str(found["state"])
            if found is not None and key_text is not None and found["observation_key"] == key_text:
                return prior, False
            connection.execute(
                "INSERT INTO fld_category_usage_state(region, category, state, share_json,"
                " at_risk_threshold, denominator_kind, observation_key, updated_at)"
                " VALUES(?,?,?,?,?,?,?,?)"
                " ON CONFLICT(region, category) DO UPDATE SET state=excluded.state,"
                " share_json=excluded.share_json, at_risk_threshold=excluded.at_risk_threshold,"
                " denominator_kind=excluded.denominator_kind,"
                " observation_key=excluded.observation_key, updated_at=excluded.updated_at",
                (
                    region_text, category_text, state_text, share_json,
                    at_risk_threshold, _text(denominator_kind) or "UNKNOWN", key_text, when,
                ),
            )
            if prior == state_text:
                return prior, False
            latest = connection.execute(
                "SELECT max(occurred_at) AS last FROM fld_category_usage_transition"
                " WHERE region=? AND category=?",
                (region_text, category_text),
            ).fetchone()
            previous = None if latest is None else latest["last"]
            if previous and when < str(previous):
                raise ClockSkew("usage transition precedes the previous row", reason_code="CLOCK_SKEW")
            connection.execute(
                "INSERT INTO fld_category_usage_transition(region, category, share_json, prior_state,"
                " new_state, occurred_at) VALUES(?,?,?,?,?,?)",
                (region_text, category_text, share_json or "null", prior, state_text, when),
            )
        return prior, True

    def usage_transition_rows(self, *, region: str | None = None, category: str | None = None) -> list[dict[str, Any]]:
        clauses: list[str] = []
        parameters: list[Any] = []
        if region is not None:
            clauses.append("region=?")
            parameters.append(_text(region))
        if category is not None:
            clauses.append("category=?")
            parameters.append(_text(category))
        query = "SELECT * FROM fld_category_usage_transition"
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        query += " ORDER BY id"
        with self.reading() as connection:
            return [dict(row) for row in connection.execute(query, tuple(parameters))]

    # -- model results, drafts, findings, manifest checks -------------------

    def insert_screen_result(
        self,
        *,
        run_id: str,
        result: Any,
        model_name: str | None,
        prompt_hash: str | None,
        ungrounded_count: int,
        created_at: str,
    ) -> None:
        with self.writing() as connection:
            connection.execute(
                "INSERT INTO fld_screen_result(run_id, result_json, model_name, prompt_hash,"
                " ungrounded_count, created_at) VALUES(?,?,?,?,?,?)",
                (
                    str(run_id), _json(result), model_name, prompt_hash,
                    int(ungrounded_count), _text(created_at),
                ),
            )

    def screen_result_row(self, run_id: str) -> dict[str, Any] | None:
        with self.reading() as connection:
            row = connection.execute(
                "SELECT * FROM fld_screen_result WHERE run_id=?", (str(run_id),)
            ).fetchone()
        return None if row is None else dict(row)

    def screen_result_for_prompt(self, prompt_hash: str) -> dict[str, Any] | None:
        """§22: an identical prompt makes zero extra model calls. The stored result
        of the first identical call is the answer to the second."""
        if not prompt_hash:
            return None
        with self.reading() as connection:
            row = connection.execute(
                "SELECT * FROM fld_screen_result WHERE prompt_hash=? ORDER BY created_at, run_id LIMIT 1",
                (str(prompt_hash),),
            ).fetchone()
        return None if row is None else dict(row)

    def insert_draft(
        self,
        *,
        draft_id: str,
        result: Any,
        bundle_hash: str,
        model_name: str | None,
        created_at: str,
        status: str = "DRAFT",
    ) -> None:
        with self.writing() as connection:
            connection.execute(
                "INSERT INTO fld_draft_rule(draft_id, result_json, status, bundle_hash, model_name,"
                " created_at) VALUES(?,?,?,?,?,?)",
                (str(draft_id), _json(result), _text(status), str(bundle_hash), model_name, _text(created_at)),
            )

    def approve_draft(self, *, draft_id: str, human_id: str, bundle_hash: str, approved_at: str) -> None:
        """The trigger already refuses a system actor; the ``WHERE`` clause refuses a
        stale bundle hash, and the rowcount guard refuses a lost race."""
        with self.writing() as connection:
            cursor = connection.execute(
                "UPDATE fld_draft_rule SET status='APPROVED', approved_by=?, approved_at=?"
                " WHERE draft_id=? AND bundle_hash=? AND status='DRAFT'",
                (_text(human_id), _text(approved_at), str(draft_id), str(bundle_hash)),
            )
            _guard(cursor, "draft approval")

    def reject_draft(self, *, draft_id: str, human_id: str, reason: str = "") -> None:
        """A human declines a draft. ``APPROVED`` is excluded by the ``WHERE`` clause as
        well as by ``trg_draft_rule_no_unapprove``: terminal means terminal from both
        sides, and the rowcount guard turns a lost race into a refusal."""
        del reason  # the reason belongs in the B2 audit row, not in this table
        with self.writing() as connection:
            cursor = connection.execute(
                "UPDATE fld_draft_rule SET status='REJECTED', approved_by=NULL,"
                " approved_at=NULL WHERE draft_id=? AND status='DRAFT'",
                (str(draft_id),),
            )
            _guard(cursor, "draft rejection")

    def draft_row(self, draft_id: str) -> dict[str, Any] | None:
        with self.reading() as connection:
            row = connection.execute(
                "SELECT * FROM fld_draft_rule WHERE draft_id=?", (str(draft_id),)
            ).fetchone()
        return None if row is None else dict(row)

    def draft_rows(self, *, status: str | None = None) -> list[dict[str, Any]]:
        query = "SELECT * FROM fld_draft_rule"
        parameters: tuple[Any, ...] = ()
        if status is not None:
            query += " WHERE status=?"
            parameters = (_text(status),)
        query += " ORDER BY created_at, draft_id"
        with self.reading() as connection:
            return [dict(row) for row in connection.execute(query, parameters)]

    def insert_findings(self, *, run_id: str, findings: Iterable[Any], created_at: str) -> int:
        written = 0
        with self.writing() as connection:
            for finding in findings:
                row = _as_dict(finding)
                connection.execute(
                    "INSERT INTO fld_provenance_finding(run_id, field_id, finding_json, created_at)"
                    " VALUES(?,?,?,?)",
                    (str(run_id), str(row.get("field_id")), _json(row), _text(created_at)),
                )
                written += 1
        return written

    def finding_rows(self, *, run_id: str | None = None) -> list[dict[str, Any]]:
        query = "SELECT * FROM fld_provenance_finding"
        parameters: tuple[Any, ...] = ()
        if run_id is not None:
            query += " WHERE run_id=?"
            parameters = (str(run_id),)
        query += " ORDER BY id"
        with self.reading() as connection:
            return [dict(row) for row in connection.execute(query, parameters)]

    def insert_manifest_check(
        self, *, path: str, expected_hash: str | None, actual_hash: str | None, verdict: str, checked_at: str
    ) -> None:
        """Every verification is recorded, pass or fail: an unaudited cache read is
        indistinguishable from one that was never checked."""
        with self.writing() as connection:
            connection.execute(
                "INSERT INTO fld_cache_manifest_check(path, expected_hash, actual_hash, verdict, checked_at)"
                " VALUES(?,?,?,?,?)",
                (str(path), expected_hash, actual_hash, _text(verdict), _text(checked_at)),
            )

    def manifest_check_rows(self) -> list[dict[str, Any]]:
        with self.reading() as connection:
            return [dict(row) for row in connection.execute(
                "SELECT * FROM fld_cache_manifest_check ORDER BY id"
            )]

    # -- crash reconciliation (§24) ----------------------------------------

    def reconcile(self, *, now: str) -> dict[str, Any]:
        """Steps 3, 4, 5 and 8 of the startup sequence.

        A snapshot that was interrupted has no field rows, so it becomes
        ``UNAVAILABLE`` rather than a pin nobody can trust; an interrupted run
        becomes ``FAILED``. Neither is resumed: a half-fetched catalogue is not a
        catalogue. Orphan stage rows are deliberately kept -- they are the evidence
        of how far the run got. No events are replayed.
        """
        when = _text(now)
        report: dict[str, Any] = {
            "snapshots_closed": [], "runs_failed": [], "orphan_stage_runs": [], "in_flight": [],
        }
        with self.writing() as connection:
            for row in connection.execute(
                "SELECT snapshot_id FROM fld_snapshot WHERE status='RUNNING' ORDER BY snapshot_id"
            ).fetchall():
                snapshot_id = str(row["snapshot_id"])
                cursor = connection.execute(
                    "UPDATE fld_snapshot SET status='UNAVAILABLE', partial_reason=?"
                    " WHERE snapshot_id=? AND status='RUNNING'",
                    ("CRASH_DURING_SNAPSHOT", snapshot_id),
                )
                _guard(cursor, "snapshot reconciliation")
                report["snapshots_closed"].append(snapshot_id)
            for row in connection.execute(
                "SELECT run_id FROM fld_funnel_run WHERE status='RUNNING' ORDER BY run_id"
            ).fetchall():
                run_id = str(row["run_id"])
                cursor = connection.execute(
                    "UPDATE fld_funnel_run SET status='FAILED', finished_at=?, partial_reason=?,"
                    " stage_count=(SELECT count(*) FROM fld_funnel_stage WHERE run_id=?)"
                    " WHERE run_id=? AND status='RUNNING'",
                    (when, "CRASH_DURING_RUN", run_id, run_id),
                )
                _guard(cursor, "run reconciliation")
                report["runs_failed"].append(run_id)
            report["orphan_stage_runs"] = [
                str(row["run_id"])
                for row in connection.execute(
                    "SELECT DISTINCT s.run_id AS run_id FROM fld_funnel_stage s"
                    " JOIN fld_funnel_run r ON r.run_id = s.run_id"
                    " WHERE r.status <> 'COMPLETE' ORDER BY s.run_id"
                )
            ]
        report["in_flight"] = [str(row["run_id"]) for row in self.run_rows(status="RUNNING")]
        return report

    def close(self) -> None:
        if self._anchor is not None:
            self._anchor.close()
            self._anchor = None


def record_to_dict(record: Any) -> dict[str, Any]:
    """Kept for callers that predate :func:`_as_dict`."""
    return _as_dict(record)
