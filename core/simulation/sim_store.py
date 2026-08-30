"""The B7 durable store: fourteen `sim_*`/`ev_*` tables, and the guards under them (§7, §22, §23).

Three rules shape this file, and each one exists because the alternative has a name.

**One public write method per §23.1 unit of work.** §23.1 lists eight units and §23.2 says no
HTTP call and no model call may sit inside an open transaction. Making the *method* the
transaction boundary is what turns that from a convention into a property: none of the methods
below can reach the network, so there is no arrangement of them that puts a POST inside a
`BEGIN IMMEDIATE`. A store that exposed a bare `writing()` to callers would let the next author
wrap a submission in it, and that author would be right to think it looked atomic.

**Every uniqueness rule in §22 is a real constraint, and every write path is
`INSERT`-then-catch.** Not `SELECT`-then-`INSERT`: multiple B4 workers may run B7 jobs
concurrently (§23.3), the gap between a check and a write is a live race, and D-1 means the
queue will not tell you when two workers ran the same job. Under quota, a lost race is a
duplicate alpha that cannot be deleted.

**Every conditional UPDATE asserts `rowcount == 1`.** This is §23.1's closing rule and it is
written down because ignoring `rowcount` is the open defect it names. :func:`_guard` is the only
way a guarded UPDATE gets checked here, so a new one either calls it or is visibly missing it.

Immutability is the database's job, not the application's. §7.1 lists thirteen guards;
:data:`SPEC_TRIGGERS` names them and :data:`REQUIRED_TRIGGERS` names every leg actually
installed, which is a longer list for two reasons. SQLite cannot attach one trigger to both
UPDATE and DELETE, so a guard the spec writes as "append-only" becomes a pair — `trg_x` on
UPDATE and `trg_x_delete` on DELETE. And §7's immutability column marks five tables insert-only
that §7.1 names no trigger for; those get guards too, on §7.1's own reasoning — an
application-level check is bypassed by the next developer who writes a direct INSERT, and that
is as true of `ev_packet_missing` as it is of `ev_packet`. A deleted missing-evidence row turns
"we recorded that this was absent" into "nothing was absent", which is exactly the §9.7
assertion being falsified rather than reported.

**Nothing here reads a clock.** Every timestamp is supplied by the caller, so a run can be
replayed and a monotonicity violation can be refused rather than papered over by whatever
`now()` returned. This also keeps the module testable without freezing time.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from dataclasses import asdict, is_dataclass
from enum import Enum
from pathlib import Path
from typing import Any, Iterable, Iterator, Mapping, Sequence

from ..contracts.dtos import RecordSetAvailability, SimulationPath
from ..worldquant.capability_profile import SIMULATION_STATUSES, TERMINAL_STATUSES
from .contracts import (
    Batch,
    ChildResult,
    EvidencePacket,
    LocalScreenResult,
    ParentState,
    SubmissionIntent,
    UNKNOWN_QUOTA,
    legal_journal_transitions,
)
from .determinism import fp6
from .errors import (
    ForeignKeysDisabled,
    JournalMissing,
    JournalStateError,
    SchemaIncomplete,
    SubmissionAlreadyOpen,
    TransactionBoundaryViolation,
)

#: Bump only with an additive, nullable migration (§7.3). Never backfill a `quota_cost`, never
#: backfill a `simulation_path` to `REMOTE_API` for old rows — they are genuinely `UNKNOWN` —
#: and never recompute a stored `packet_hash`, because a recomputed hash invalidates every
#: council verdict that cited the old one.
SCHEMA_VERSION = 1

#: The journal's five states and its legal edges, taken from `contracts` rather than restated.
#: `trg_sim_journal_no_backward` is *generated* from the same map, so the trigger and
#: :func:`~core.simulation.contracts.legal_journal_transitions` cannot drift apart — which
#: matters because §8.1 says the transitions are enumerated in one function and a second
#: enumeration in SQL would be a second place to add an edge.
JOURNAL_STATES: tuple[str, ...] = tuple(legal_journal_transitions())
QUARANTINE_STATES: tuple[str, ...] = ("OPEN", "RESOLVED_BY_READ", "RESOLVED_BY_HUMAN")
FANOUT_STATES: tuple[str, ...] = ("NONE", "CHILDREN_PENDING", "CHILDREN_FETCHED")
SIMULATION_PATHS: tuple[str, ...] = tuple(member.value for member in SimulationPath)
AVAILABILITY_STATES: tuple[str, ...] = tuple(member.value for member in RecordSetAvailability)

#: §7's fourteen tables, in the spec's own order. §40.1 counts exactly these.
REQUIRED_TABLES: tuple[str, ...] = (
    "sim_submission_journal", "sim_journal_transition", "sim_batch", "sim_batch_child",
    "sim_parent", "sim_parent_poll", "sim_child", "sim_shrink_event", "sim_unknown_state",
    "sim_reconciliation_attempt", "ev_packet", "ev_record_set", "ev_packet_missing",
    "sim_local_screen",
)

#: Two more `sim_*` tables that carry no evidence. `sim_journal_open` is §23.4's
#: `attempt_ordinal` lock — a `PRIMARY KEY (idempotency_key)` row inserted on INTENT and
#: deleted on terminal resolution, which gives the "only one non-terminal attempt per key"
#: guarantee without the partial index §7.2 forbids, and makes "is this batch in flight?" a row
#: lookup rather than a state scan. `sim_schema_version` is the migration marker.
#:
#: They are listed separately because §40.1's check expects fourteen `sim_*`/`ev_*` tables while
#: §23.4 of the same document mandates a fifteenth. Naming the split here keeps both readings
#: true: :data:`REQUIRED_TABLES` is §7's fourteen, and the verification script reports the
#: machinery tables as machinery. Recorded in `B7_RESULTS.md`.
SUPPORT_TABLES: tuple[str, ...] = ("sim_journal_open", "sim_schema_version")

#: §7.1's thirteen named guards, exactly as the spec spells them. Startup refuses without any
#: of them, and this tuple is what a reviewer checks the spec against.
SPEC_TRIGGERS: tuple[str, ...] = (
    "trg_ev_packet_no_update", "trg_ev_packet_no_delete", "trg_ev_record_set_append_only",
    "trg_sim_child_terminal_immutable", "trg_sim_child_alpha_immutable",
    "trg_sim_parent_poll_append_only", "trg_sim_journal_batch_immutable",
    "trg_sim_journal_no_backward", "trg_sim_shrink_append_only",
    "trg_sim_unknown_requires_reason", "trg_sim_unknown_human_path_requires_id",
    "trg_sim_local_quota_cost_unknown", "trg_sim_local_not_promotable",
)

#: The DELETE legs of §7.1's append-only guards. SQLite takes one event per trigger, so a guard
#: written `BEFORE UPDATE OR DELETE` in prose is two triggers here.
_SPEC_DELETE_LEGS: tuple[str, ...] = (
    "trg_ev_record_set_append_only_delete", "trg_sim_parent_poll_append_only_delete",
    "trg_sim_shrink_append_only_delete",
)

#: Guards §7.1 does not name, for tables §7 nevertheless marks insert-only or immutable. Each
#: one closes a direct-INSERT/UPDATE path that an application check cannot, which is §7.1's own
#: stated reason for preferring triggers. Additive; recorded in `B7_RESULTS.md`.
EXTRA_TRIGGERS: tuple[str, ...] = (
    "trg_sim_journal_transition_append_only", "trg_sim_journal_transition_append_only_delete",
    "trg_sim_batch_append_only", "trg_sim_batch_append_only_delete",
    "trg_sim_batch_child_append_only", "trg_sim_batch_child_append_only_delete",
    "trg_sim_reconciliation_append_only", "trg_sim_reconciliation_append_only_delete",
    "trg_ev_packet_missing_append_only", "trg_ev_packet_missing_append_only_delete",
    "trg_sim_local_screen_append_only", "trg_sim_local_screen_append_only_delete",
    "trg_sim_child_no_delete", "trg_sim_parent_identity_immutable",
    "trg_sim_unknown_human_not_machine", "trg_sim_journal_no_delete",
    "trg_ev_packet_local_not_promotable", "trg_ev_packet_local_quota_unknown",
)

#: Every leg actually installed. :meth:`SimStore.verify_schema` refuses to start without all of
#: them (§24 step 2): a missing trigger means immutability was enforced by a comment.
REQUIRED_TRIGGERS: tuple[str, ...] = SPEC_TRIGGERS + _SPEC_DELETE_LEGS + EXTRA_TRIGGERS

#: §7.2's five indexes. **Full, never partial.** A partial index silently stops covering a row
#: when the row's state changes and the query that depended on it quietly changes plan — which
#: is B4's `idx_jobs_lease ... WHERE state='LEASED'` defect. Full indexes cost a little space
#: and remove a class of bug.
REQUIRED_INDEXES: tuple[str, ...] = (
    "idx_sim_child_parent", "idx_sim_parent_progress", "idx_sim_journal_state",
    "idx_ev_packet_child", "idx_sim_batch_child_correlation",
)


def _in_list(values: Iterable[str]) -> str:
    """A SQL `IN` list from Python names, so a `CHECK` cannot fall behind an enum."""
    return ", ".join("'" + str(value).replace("'", "''") + "'" for value in values)


#: The whitespace SQLite's one-argument `trim()` does **not** remove. `trim(X) = ''` is false
#: for a tab, a newline, or a non-breaking space — and B6's adversarial pass used exactly that
#: to store a rejection whose reason was `"\t"`. Here the same gap would resolve a quarantine
#: with a blank reason, or name a tab as the human who authorised a release of held resources.
#: `trim(X, Y)` strips every character in `Y`, so the set is spelled out: space, tab, LF, VT,
#: FF, CR, U+00A0. Not the whole of Unicode whitespace — SQLite cannot express that without an
#: extension — but the set a human can type or a template can substitute by accident.
_WHITESPACE_CHARS = "char(32,9,10,11,12,13,160)"


def _is_blank(column: str) -> str:
    """SQL for "``column`` is NULL or holds nothing but whitespace"."""
    return f"({column} IS NULL OR trim({column}, {_WHITESPACE_CHARS}) = '')"


#: A `quota_cost` is an integer or the literal `"UNKNOWN"` (§6). Stored as TEXT because a column
#: that can hold either has to be one type, and `"UNKNOWN"` is the value that must survive
#: verbatim: a `NULL` here would read as "no cost" to every `SUM`, which is the opposite of what
#: it means. `0` is refused outright — a simulation that ran cost something, and a zero would
#: flatter the quota accounting in the direction nobody notices.
_QUOTA_CHECK = (
    "(quota_cost = '" + UNKNOWN_QUOTA + "' OR (quota_cost GLOB '[0-9]*' AND "
    "CAST(quota_cost AS INTEGER) > 0))"
)

_VERSION_TABLE = """
CREATE TABLE IF NOT EXISTS sim_schema_version(
    version INTEGER NOT NULL,
    applied_at TEXT
);
"""

# ---------------------------------------------------------------------------
# The journal (§7 rows 1-2, §8.1, §23.4).
# ---------------------------------------------------------------------------

_JOURNAL_TABLES = f"""
CREATE TABLE IF NOT EXISTS sim_submission_journal(
    idempotency_key TEXT NOT NULL,
    attempt_ordinal INTEGER NOT NULL CHECK(attempt_ordinal >= 1),
    batch_hash TEXT NOT NULL,
    batch_id TEXT,
    hypothesis_version_id TEXT NOT NULL,
    family_id TEXT NOT NULL,
    reservation_id TEXT NOT NULL,
    correlation_ids_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'INTENT' CHECK(state IN ({_in_list(JOURNAL_STATES)})),
    progress_url TEXT,
    parent_id TEXT,
    resolved_at TEXT,
    resolution_reason TEXT,
    next_attempt_not_before TEXT,
    resources_held INTEGER NOT NULL DEFAULT 1 CHECK(resources_held IN (0, 1)),
    PRIMARY KEY(idempotency_key, attempt_ordinal)
);
CREATE TABLE IF NOT EXISTS sim_journal_transition(
    transition_id INTEGER PRIMARY KEY AUTOINCREMENT,
    idempotency_key TEXT NOT NULL,
    attempt_ordinal INTEGER NOT NULL,
    from_state TEXT NOT NULL,
    to_state TEXT NOT NULL CHECK(to_state IN ({_in_list(JOURNAL_STATES)})),
    reason_code TEXT NOT NULL,
    occurred_at TEXT NOT NULL,
    classification TEXT,
    http_status INTEGER,
    platform_status TEXT,
    FOREIGN KEY(idempotency_key, attempt_ordinal)
        REFERENCES sim_submission_journal(idempotency_key, attempt_ordinal)
);
CREATE TABLE IF NOT EXISTS sim_journal_open(
    idempotency_key TEXT PRIMARY KEY,
    attempt_ordinal INTEGER NOT NULL,
    batch_hash TEXT NOT NULL,
    opened_at TEXT NOT NULL
);
"""

# ---------------------------------------------------------------------------
# Batches and their children (§7 rows 3-4). Insert-only: a batch is what we submitted,
# and editing it after the fact would rewrite the thing the `batch_hash` attests to.
# ---------------------------------------------------------------------------

_BATCH_TABLES = f"""
CREATE TABLE IF NOT EXISTS sim_batch(
    batch_id TEXT PRIMARY KEY,
    batch_hash TEXT NOT NULL,
    group_key_json TEXT NOT NULL,
    size INTEGER NOT NULL CHECK(size >= 1),
    path TEXT NOT NULL CHECK(path IN ('ARRAY', 'SINGLE')),
    hypothesis_version_id TEXT NOT NULL,
    idempotency_key TEXT,
    attempt_ordinal INTEGER,
    parent_batch_id TEXT,
    ladder_index INTEGER,
    created_at TEXT NOT NULL
);
-- `correlation_id` is unique *within* a batch and deliberately not unique across them. A
-- resource shrink keeps each child's correlation id (`verify_partition` refuses a partition
-- that re-pairs them), so one child legitimately appears once in the batch that was refused
-- and again in the shrunk descendant that carried it. A global UNIQUE here encoded the
-- opposite invariant and made `_insert_intent` raise a raw `IntegrityError` out of the second
-- rung of the ladder; the pair below is the constraint that is actually true.
CREATE TABLE IF NOT EXISTS sim_batch_child(
    batch_id TEXT NOT NULL REFERENCES sim_batch(batch_id),
    child_index INTEGER NOT NULL CHECK(child_index >= 0),
    correlation_id TEXT NOT NULL,
    config_hash TEXT NOT NULL,
    config_json TEXT NOT NULL,
    PRIMARY KEY(batch_id, child_index),
    UNIQUE(batch_id, correlation_id)
);
"""

# ---------------------------------------------------------------------------
# Parents, polls, children (§7 rows 5-7, §8.2).
# ---------------------------------------------------------------------------

_PARENT_TABLES = f"""
CREATE TABLE IF NOT EXISTS sim_parent(
    parent_id TEXT PRIMARY KEY,
    batch_id TEXT NOT NULL REFERENCES sim_batch(batch_id),
    idempotency_key TEXT NOT NULL,
    attempt_ordinal INTEGER NOT NULL DEFAULT 1 CHECK(attempt_ordinal >= 1),
    progress_url TEXT,
    platform_parent_id TEXT,
    status TEXT NOT NULL,
    progress REAL,
    poll_count INTEGER NOT NULL DEFAULT 0 CHECK(poll_count >= 0),
    last_progress_at TEXT,
    last_retry_after INTEGER,
    child_count INTEGER,
    fanout_state TEXT NOT NULL DEFAULT 'NONE'
        CHECK(fanout_state IN ({_in_list(FANOUT_STATES)})),
    message_wrapped TEXT,
    created_at TEXT NOT NULL,
    terminal_at TEXT
);
CREATE TABLE IF NOT EXISTS sim_parent_poll(
    parent_id TEXT NOT NULL REFERENCES sim_parent(parent_id),
    poll_ordinal INTEGER NOT NULL CHECK(poll_ordinal >= 1),
    observed_at TEXT NOT NULL,
    status TEXT NOT NULL,
    progress REAL,
    retry_after_seconds INTEGER,
    retry_after_present INTEGER NOT NULL DEFAULT 0 CHECK(retry_after_present IN (0, 1)),
    http_status INTEGER,
    reason_code TEXT,
    PRIMARY KEY(parent_id, poll_ordinal)
);
CREATE TABLE IF NOT EXISTS sim_child(
    child_id TEXT PRIMARY KEY,
    parent_simulation_id TEXT NOT NULL REFERENCES sim_parent(parent_id),
    child_index INTEGER NOT NULL CHECK(child_index >= 0),
    correlation_id TEXT NOT NULL,
    alpha_id TEXT,
    status TEXT NOT NULL,
    simulation_path TEXT NOT NULL CHECK(simulation_path IN ({_in_list(SIMULATION_PATHS)})),
    quota_cost TEXT NOT NULL CHECK{_QUOTA_CHECK},
    promotion_eligible INTEGER NOT NULL DEFAULT 0 CHECK(promotion_eligible IN (0, 1)),
    message_wrapped TEXT,
    location_json TEXT,
    resolved_at TEXT,
    ledger_row_key TEXT,
    UNIQUE(parent_simulation_id, child_index)
);
"""

# ---------------------------------------------------------------------------
# Shrinks, quarantine, reconciliation (§7 rows 8-10, §8.4, §20).
# ---------------------------------------------------------------------------

_UNKNOWN_TABLES = f"""
CREATE TABLE IF NOT EXISTS sim_shrink_event(
    batch_id TEXT NOT NULL,
    ladder_index INTEGER NOT NULL CHECK(ladder_index >= 0),
    from_size INTEGER NOT NULL CHECK(from_size >= 1),
    to_size INTEGER,
    classification TEXT NOT NULL,
    new_classification TEXT,
    reclassified INTEGER NOT NULL DEFAULT 0 CHECK(reclassified IN (0, 1)),
    resource_phrase_matched INTEGER NOT NULL DEFAULT 0
        CHECK(resource_phrase_matched IN (0, 1)),
    http_status INTEGER,
    platform_status TEXT,
    reason_code TEXT,
    new_batch_ids_json TEXT,
    occurred_at TEXT NOT NULL,
    PRIMARY KEY(batch_id, ladder_index)
);
CREATE TABLE IF NOT EXISTS sim_unknown_state(
    idempotency_key TEXT PRIMARY KEY,
    attempt_ordinal INTEGER NOT NULL,
    batch_hash TEXT NOT NULL,
    reservation_id TEXT,
    opened_at TEXT NOT NULL,
    reason_code TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'OPEN' CHECK(state IN ({_in_list(QUARANTINE_STATES)})),
    attempt_count INTEGER NOT NULL DEFAULT 0 CHECK(attempt_count >= 0),
    last_attempt_at TEXT,
    resources_held INTEGER NOT NULL DEFAULT 1 CHECK(resources_held IN (0, 1)),
    resolved_at TEXT,
    resolution_reason TEXT,
    resolved_state TEXT,
    evidence_kind TEXT,
    human_id TEXT
);
CREATE TABLE IF NOT EXISTS sim_reconciliation_attempt(
    attempt_id TEXT PRIMARY KEY,
    idempotency_key TEXT NOT NULL,
    attempted_at TEXT NOT NULL,
    evidence_kind TEXT NOT NULL,
    conclusive INTEGER NOT NULL DEFAULT 0 CHECK(conclusive IN (0, 1)),
    resolution TEXT,
    resolved_state TEXT,
    reason_code TEXT NOT NULL,
    http_status INTEGER,
    platform_status TEXT,
    human_id TEXT
);
"""

# ---------------------------------------------------------------------------
# Evidence (§7 rows 11-13, §9.7). `missing_evidence_json` is NOT NULL on purpose: `()` is an
# assertion that nothing is missing and `NULL` is the absence of that assertion, and a column
# that accepts both lets the second masquerade as the first.
# ---------------------------------------------------------------------------

_EVIDENCE_TABLES = f"""
CREATE TABLE IF NOT EXISTS ev_packet(
    packet_id TEXT PRIMARY KEY,
    child_id TEXT NOT NULL,
    parent_id TEXT NOT NULL,
    alpha_id TEXT,
    simulation_path TEXT NOT NULL CHECK(simulation_path IN ({_in_list(SIMULATION_PATHS)})),
    quota_cost TEXT NOT NULL CHECK{_QUOTA_CHECK},
    promotion_eligible INTEGER NOT NULL DEFAULT 0 CHECK(promotion_eligible IN (0, 1)),
    config_hash TEXT NOT NULL,
    rule_bundle_hash TEXT NOT NULL,
    prereg_id TEXT NOT NULL,
    facts_json TEXT NOT NULL,
    derived_json TEXT NOT NULL,
    pnl_window_start TEXT,
    pnl_window_end TEXT,
    sample_count INTEGER NOT NULL CHECK(sample_count >= 0),
    provenance_json TEXT NOT NULL,
    smoothing TEXT NOT NULL DEFAULT 'NONE' CHECK(smoothing = 'NONE'),
    missing_evidence_json TEXT NOT NULL,
    schema_version INTEGER NOT NULL,
    packet_hash TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(child_id, schema_version)
);
CREATE TABLE IF NOT EXISTS ev_record_set(
    packet_id TEXT NOT NULL REFERENCES ev_packet(packet_id),
    set_name TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    availability TEXT NOT NULL CHECK(availability IN ({_in_list(AVAILABILITY_STATES)})),
    source TEXT NOT NULL DEFAULT 'UNKNOWN',
    fetched_at TEXT,
    PRIMARY KEY(packet_id, set_name)
);
CREATE TABLE IF NOT EXISTS ev_packet_missing(
    packet_id TEXT NOT NULL REFERENCES ev_packet(packet_id),
    item TEXT NOT NULL,
    PRIMARY KEY(packet_id, item)
);
"""

# ---------------------------------------------------------------------------
# Local screening (§7 row 14, I8). The two column defaults are belt; the two triggers on this
# table are braces, and §7.1 is explicit that the braces are the part that holds.
# ---------------------------------------------------------------------------

_LOCAL_TABLES = f"""
CREATE TABLE IF NOT EXISTS sim_local_screen(
    screen_id TEXT PRIMARY KEY,
    config_hash TEXT NOT NULL,
    window TEXT NOT NULL,
    run_ordinal INTEGER NOT NULL CHECK(run_ordinal >= 1),
    hypothesis_version_id TEXT NOT NULL,
    attempt_key TEXT NOT NULL,
    metrics_json TEXT NOT NULL,
    ran_at TEXT NOT NULL,
    simulation_path TEXT NOT NULL DEFAULT '{SimulationPath.BRAINLABS_LOCAL.value}',
    quota_cost TEXT NOT NULL DEFAULT '{UNKNOWN_QUOTA}',
    promotion_eligible INTEGER NOT NULL DEFAULT 0 CHECK(promotion_eligible IN (0, 1)),
    ledger_row_key TEXT,
    sdk_version TEXT,
    reason_code TEXT,
    UNIQUE(config_hash, window, run_ordinal)
);
"""

#: §7.2's five, all full. The `WHERE`-less form is the point, and §40's grep for
#: `CREATE INDEX ... WHERE` is what keeps it that way.
_INDEXES = """
CREATE INDEX IF NOT EXISTS idx_sim_child_parent ON sim_child(parent_simulation_id);
CREATE INDEX IF NOT EXISTS idx_sim_parent_progress ON sim_parent(last_progress_at);
CREATE INDEX IF NOT EXISTS idx_sim_journal_state ON sim_submission_journal(state);
CREATE INDEX IF NOT EXISTS idx_ev_packet_child ON ev_packet(child_id);
CREATE INDEX IF NOT EXISTS idx_sim_batch_child_correlation ON sim_batch_child(correlation_id);
"""

#: Names a machine would plausibly write into `human_id` when resolving a quarantine. §20 says
#: an `UNKNOWN` leaves quarantine on a definitive read or a **named human**, and releasing held
#: quota is the most consequential act in B7 — so `human_id='automation'` is refused in the
#: database rather than in a review comment. Matched case-insensitively and after trimming, so
#: `" Bot "` does not slip through.
SYSTEM_ACTORS: tuple[str, ...] = (
    "automation", "system", "auto", "ai", "agent", "model", "bot", "llm", "scheduler",
    "cron", "service", "daemon", "worker", "b7", "claude", "codex", "gpt", "assistant",
    "reconciler", "none", "n/a", "unknown",
)


def _append_only(name: str, table: str, *, reason: str) -> str:
    """An insert-only table's two guards. SQLite takes one event per trigger."""
    return (
        f"CREATE TRIGGER IF NOT EXISTS {name} BEFORE UPDATE ON {table}\n"
        f"BEGIN SELECT RAISE(ABORT, '{reason}'); END;\n"
        f"CREATE TRIGGER IF NOT EXISTS {name}_delete BEFORE DELETE ON {table}\n"
        f"BEGIN SELECT RAISE(ABORT, '{reason}'); END;\n"
    )


def _journal_edge_clause() -> str:
    """The legal journal edges as a SQL predicate, generated from `_JOURNAL_EDGES`.

    Generated rather than restated, because §8.1 says the transitions are enumerated in *one*
    function and a hand-written copy in DDL is a second place to add an edge — the one place a
    reviewer reading `contracts.py` would never look. A terminal state contributes no clause,
    so `RESOLVED → anything` and `REJECTED → anything` abort by construction rather than by a
    rule someone remembered to write.
    """
    edges: Mapping[str, Sequence[str]] = legal_journal_transitions()
    return " OR ".join(
        f"(OLD.state = '{state}' AND NEW.state IN ({_in_list(targets)}))"
        for state, targets in sorted(edges.items())
        if targets
    )


_TRIGGERS = (
    # -- the journal ---------------------------------------------------------
    f"""
CREATE TRIGGER IF NOT EXISTS trg_sim_journal_no_backward
BEFORE UPDATE ON sim_submission_journal
WHEN NEW.state <> OLD.state AND NOT ({_journal_edge_clause()})
BEGIN SELECT RAISE(ABORT, 'JOURNAL_TRANSITION_ILLEGAL'); END;
CREATE TRIGGER IF NOT EXISTS trg_sim_journal_batch_immutable
BEFORE UPDATE ON sim_submission_journal
WHEN NEW.batch_hash <> OLD.batch_hash
  OR NEW.correlation_ids_json <> OLD.correlation_ids_json
  OR NEW.idempotency_key <> OLD.idempotency_key
  OR NEW.attempt_ordinal <> OLD.attempt_ordinal
  OR NEW.created_at <> OLD.created_at
  OR NEW.hypothesis_version_id <> OLD.hypothesis_version_id
BEGIN SELECT RAISE(ABORT, 'JOURNAL_IDENTITY_IMMUTABLE'); END;
CREATE TRIGGER IF NOT EXISTS trg_sim_journal_no_delete
BEFORE DELETE ON sim_submission_journal
BEGIN SELECT RAISE(ABORT, 'JOURNAL_APPEND_ONLY'); END;
"""
    + _append_only(
        "trg_sim_journal_transition_append_only",
        "sim_journal_transition",
        reason="JOURNAL_HISTORY_APPEND_ONLY",
    )
    # -- batches -------------------------------------------------------------
    + _append_only("trg_sim_batch_append_only", "sim_batch", reason="BATCH_APPEND_ONLY")
    + _append_only(
        "trg_sim_batch_child_append_only", "sim_batch_child", reason="BATCH_CHILD_APPEND_ONLY"
    )
    # -- parents and polls ---------------------------------------------------
    + _append_only(
        "trg_sim_parent_poll_append_only", "sim_parent_poll", reason="POLL_HISTORY_APPEND_ONLY"
    )
    + """
CREATE TRIGGER IF NOT EXISTS trg_sim_parent_identity_immutable
BEFORE UPDATE ON sim_parent
WHEN NEW.parent_id <> OLD.parent_id
  OR NEW.batch_id <> OLD.batch_id
  OR NEW.idempotency_key <> OLD.idempotency_key
  OR (OLD.progress_url IS NOT NULL
      AND (NEW.progress_url IS NULL OR NEW.progress_url <> OLD.progress_url))
BEGIN SELECT RAISE(ABORT, 'PARENT_IDENTITY_IMMUTABLE'); END;
"""
    # -- children ------------------------------------------------------------
    + f"""
CREATE TRIGGER IF NOT EXISTS trg_sim_child_terminal_immutable
BEFORE UPDATE ON sim_child
WHEN OLD.status IN ({_in_list(TERMINAL_STATUSES)}) AND NEW.status <> OLD.status
BEGIN SELECT RAISE(ABORT, 'CHILD_TERMINAL_IMMUTABLE'); END;
CREATE TRIGGER IF NOT EXISTS trg_sim_child_alpha_immutable
BEFORE UPDATE ON sim_child
WHEN OLD.alpha_id IS NOT NULL
 AND (NEW.alpha_id IS NULL OR NEW.alpha_id <> OLD.alpha_id)
BEGIN SELECT RAISE(ABORT, 'CHILD_ALPHA_IMMUTABLE'); END;
CREATE TRIGGER IF NOT EXISTS trg_sim_child_no_delete
BEFORE DELETE ON sim_child
BEGIN SELECT RAISE(ABORT, 'CHILD_APPEND_ONLY'); END;
"""
    # -- shrinks -------------------------------------------------------------
    + _append_only(
        "trg_sim_shrink_append_only", "sim_shrink_event", reason="SHRINK_HISTORY_APPEND_ONLY"
    )
    # -- quarantine ----------------------------------------------------------
    + f"""
CREATE TRIGGER IF NOT EXISTS trg_sim_unknown_requires_reason
BEFORE UPDATE ON sim_unknown_state
WHEN NEW.state <> 'OPEN' AND {_is_blank('NEW.resolution_reason')}
BEGIN SELECT RAISE(ABORT, 'QUARANTINE_REASON_REQUIRED'); END;
CREATE TRIGGER IF NOT EXISTS trg_sim_unknown_human_path_requires_id
BEFORE UPDATE ON sim_unknown_state
WHEN NEW.state = 'RESOLVED_BY_HUMAN' AND {_is_blank('NEW.human_id')}
BEGIN SELECT RAISE(ABORT, 'QUARANTINE_HUMAN_ID_REQUIRED'); END;
CREATE TRIGGER IF NOT EXISTS trg_sim_unknown_human_not_machine
BEFORE UPDATE ON sim_unknown_state
WHEN NEW.state = 'RESOLVED_BY_HUMAN'
 AND lower(trim(NEW.human_id, {_WHITESPACE_CHARS})) IN ({_in_list(SYSTEM_ACTORS)})
BEGIN SELECT RAISE(ABORT, 'QUARANTINE_HUMAN_NOT_A_MACHINE'); END;
"""
    + _append_only(
        "trg_sim_reconciliation_append_only",
        "sim_reconciliation_attempt",
        reason="RECONCILIATION_APPEND_ONLY",
    )
    # -- evidence ------------------------------------------------------------
    + f"""
CREATE TRIGGER IF NOT EXISTS trg_ev_packet_no_update
BEFORE UPDATE ON ev_packet
BEGIN SELECT RAISE(ABORT, 'PACKET_IMMUTABLE'); END;
CREATE TRIGGER IF NOT EXISTS trg_ev_packet_no_delete
BEFORE DELETE ON ev_packet
BEGIN SELECT RAISE(ABORT, 'PACKET_IMMUTABLE'); END;
CREATE TRIGGER IF NOT EXISTS trg_ev_packet_local_not_promotable
BEFORE INSERT ON ev_packet
WHEN NEW.simulation_path = '{SimulationPath.BRAINLABS_LOCAL.value}'
 AND NEW.promotion_eligible <> 0
BEGIN SELECT RAISE(ABORT, 'LOCAL_EVIDENCE_NOT_PROMOTABLE'); END;
CREATE TRIGGER IF NOT EXISTS trg_ev_packet_local_quota_unknown
BEFORE INSERT ON ev_packet
WHEN NEW.simulation_path = '{SimulationPath.BRAINLABS_LOCAL.value}'
 AND NEW.quota_cost <> '{UNKNOWN_QUOTA}'
BEGIN SELECT RAISE(ABORT, 'LOCAL_QUOTA_COST_UNKNOWN'); END;
"""
    + _append_only(
        "trg_ev_record_set_append_only", "ev_record_set", reason="RECORD_SET_APPEND_ONLY"
    )
    + _append_only(
        "trg_ev_packet_missing_append_only", "ev_packet_missing", reason="MISSING_APPEND_ONLY"
    )
    # -- local screening: I8 in the database ---------------------------------
    + f"""
CREATE TRIGGER IF NOT EXISTS trg_sim_local_quota_cost_unknown
BEFORE INSERT ON sim_local_screen
WHEN NEW.quota_cost <> '{UNKNOWN_QUOTA}'
BEGIN SELECT RAISE(ABORT, 'LOCAL_QUOTA_COST_UNKNOWN'); END;
CREATE TRIGGER IF NOT EXISTS trg_sim_local_not_promotable
BEFORE INSERT ON sim_local_screen
WHEN NEW.promotion_eligible <> 0
BEGIN SELECT RAISE(ABORT, 'LOCAL_EVIDENCE_NOT_PROMOTABLE'); END;
"""
    + _append_only(
        "trg_sim_local_screen_append_only", "sim_local_screen", reason="LOCAL_SCREEN_APPEND_ONLY"
    )
)

#: The DDL, in dependency order: tables before the indexes and triggers that reference them.
#: `CREATE ... IF NOT EXISTS` throughout, because §7.3 requires the migration to be idempotent
#: and a second startup must be a no-op rather than an error.
MIGRATIONS: tuple[str, ...] = (
    _VERSION_TABLE,
    _JOURNAL_TABLES,
    _BATCH_TABLES,
    _PARENT_TABLES,
    _UNKNOWN_TABLES,
    _EVIDENCE_TABLES,
    _LOCAL_TABLES,
    _INDEXES,
    _TRIGGERS,
)


def _json(value: Any) -> str:
    """Canonical JSON so a stored row hashes the same on every machine.

    Sorted keys and no incidental whitespace: a `facts_json` that serialises differently on two
    machines makes a `packet_hash` that verifies on one and fails on the other, and the failure
    would look like tampering.
    """
    if isinstance(value, str):
        return value
    if is_dataclass(value) and not isinstance(value, type):
        value = asdict(value)
    if isinstance(value, tuple):
        value = list(value)
    return json.dumps(_plain(value), sort_keys=True, separators=(",", ":"), default=str)


def _plain(value: Any) -> Any:
    """Enums to their values, dataclasses to dicts, recursively.

    `str(SomeStrEnum.MEMBER)` renders `'RecordSetAvailability.MISSING'` on 3.11 and
    `'MISSING'` on 3.12, so a stored availability would change spelling with the interpreter and
    every `GROUP BY availability` would split in two. The value is the only stable rendering.
    """
    if isinstance(value, Enum):
        return value.value
    if is_dataclass(value) and not isinstance(value, type):
        return {key: _plain(item) for key, item in asdict(value).items()}
    if isinstance(value, Mapping):
        return {str(key): _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_plain(item) for item in value]
    return value


def _text(value: Any) -> str:
    """A stored scalar as text, with the same enum caveat as :func:`_plain`."""
    if isinstance(value, Enum):
        return str(value.value)
    return "" if value is None else str(value)


def _optional(value: Any) -> str | None:
    """`None` preserved as `NULL`. A blank string is *not* a null here: the two mean different
    things in `alpha_id` and `progress_url`, and collapsing them loses the distinction between
    "the platform reported no alpha" and "we never asked"."""
    return None if value is None else _text(value)


def _quota(value: Any) -> str:
    """A `quota_cost` as the column stores it: digits, or the literal `UNKNOWN`.

    Anything unrecognised becomes `UNKNOWN` rather than a number, because a fabricated cost is
    worse than an admitted ignorance — B5 divides by these.
    """
    if isinstance(value, bool) or value is None:
        return UNKNOWN_QUOTA
    if isinstance(value, int):
        return str(value) if value > 0 else UNKNOWN_QUOTA
    text = str(value).strip()
    return text if text.isdigit() and int(text) > 0 else UNKNOWN_QUOTA


def _bit(value: Any) -> int:
    return 1 if value else 0


#: Substrings SQLite puts in an `IntegrityError` for the two failures that mean "this row is
#: already here". Everything else — a foreign key with no parent, a `CHECK` refusal, a trigger
#: `RAISE(ABORT)` — arrives as the same exception class and must not be read as a replay.
_DUPLICATE_MARKERS = ("UNIQUE constraint failed", "PRIMARY KEY must be unique")


def _is_duplicate(failure: sqlite3.IntegrityError) -> bool:
    """Whether ``failure`` is a duplicate row rather than a refusal.

    Every `INSERT`-then-catch path in this module returns `False` on a replay (§22), and every
    one of them would also swallow a `FOREIGN KEY constraint failed` if it caught the exception
    class alone — a poll for a parent that was never registered would report as "already polled",
    and the parent that went missing would never be noticed. So the discrimination happens on the
    message, and anything unrecognised is re-raised rather than assumed harmless.

    Matching on message text is fragile in general and correct here: the alternative is to
    `SELECT` first, which §22 forbids because it is a race, and the failure mode of a changed
    SQLite message is a re-raised exception rather than a silent wrong answer.
    """
    text = str(failure)
    return any(marker in text for marker in _DUPLICATE_MARKERS)


def _replay_or_raise(failure: sqlite3.IntegrityError, what: str, **details: Any) -> bool:
    """`False` if ``failure`` is a replay; otherwise a `TransactionBoundaryViolation`.

    The wrapper rather than a bare re-raise, because a raw `sqlite3.IntegrityError` reaching a
    caller carries a message this module has not scrubbed (S-8) and no reason code. The detail
    string is SQLite's own constraint text — a table and column name, never a value.
    """
    if _is_duplicate(failure):
        return False
    raise TransactionBoundaryViolation(
        f"{what} was refused by the database",
        reason_code="CONSTRAINT_REFUSED",
        detail=str(failure),
        **details,
    ) from None


#: The prefix every I8 trigger uses in its `RAISE(ABORT, ...)` message. A trigger abort and a
#: duplicate row arrive as the same exception class, and an I8 refusal reported as "already
#: stored" would look like a successful replay — the packet would never be written and nobody
#: would notice that local evidence had tried to promote.
_LOCAL_REFUSAL_MARKER = "LOCAL_"


def _reraise_local_refusal(failure: sqlite3.IntegrityError, **details: Any) -> None:
    """Turn an I8 trigger abort into an `AuthorizationDenied`, or return.

    I8 is the invariant with no override: local evidence may never promote and its quota cost is
    never a number. §18's "nobody" rows have no config key and no feature flag, and this is what
    the absence sounds like when the database is the one enforcing it.
    """
    if _LOCAL_REFUSAL_MARKER not in str(failure):
        return
    from .errors import AuthorizationDenied

    raise AuthorizationDenied(
        "local evidence may not promote and its quota cost is not a number",
        reason_code="LOCAL_EVIDENCE_REFUSED",
        detail=str(failure),
        **details,
    ) from None


def _guard(cursor: sqlite3.Cursor, what: str, **details: Any) -> None:
    """A conditional UPDATE must touch exactly one row (§23.1).

    The rule is written down in the spec because ignoring `rowcount` is the open defect it
    names (D-1): a guarded UPDATE whose result nobody checks converts a detected conflict into
    silent divergence, and in B7 that divergence is measured in real quota.
    """
    if cursor.rowcount != 1:
        raise TransactionBoundaryViolation(
            f"{what} lost its compare-and-swap",
            reason_code="LOST_COMPARE_AND_SWAP",
            rows=cursor.rowcount,
            **details,
        )


_MEMORY_SEQ = [0]

class SimStore:
    """B7's durable state. One public write method per §23.1 unit of work.

    The constructor migrates and then verifies, in that order and both eagerly, because §24
    step 2 refuses to accept work against an incomplete schema — and a store that lazily
    migrates on first write would pass startup and fail in the middle of a submission, after
    the POST.
    """

    def __init__(self, db_path: str | Path | None = None, *, schema_version: int = SCHEMA_VERSION) -> None:
        raw = "" if db_path is None else str(db_path)
        self._anchor: sqlite3.Connection | None = None
        #: Open `_writing()` frames. §23.2's boundary, readable — see :attr:`in_transaction`.
        self._open_writes = 0
        if raw in ("", ":memory:"):
            # A shared-cache memory database with an anchor connection, so the schema survives
            # between the short-lived connections every method opens. A plain `:memory:` would
            # give each connection its own empty database.
            _MEMORY_SEQ[0] += 1
            self.db_path = f"file:b7mem{_MEMORY_SEQ[0]}?mode=memory&cache=shared"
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

    # -- connections ---------------------------------------------------------

    def connect(self) -> sqlite3.Connection:
        """A configured connection (§23.3). The pragmas are **per connection**.

        `foreign_keys` is read back rather than assumed, because SQLite defaults it off and a
        silently-off pragma makes the FK tying a child to its parent and a record-set row to its
        packet decorative — the row would insert against a packet that does not exist and the
        packet would be cited as complete.
        """
        connection = sqlite3.connect(
            self.db_path, timeout=30.0, isolation_level=None, uri=self._uri
        )
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA busy_timeout=30000")
        connection.execute("PRAGMA synchronous=NORMAL")
        enabled = connection.execute("PRAGMA foreign_keys").fetchone()
        if enabled is None or int(enabled[0]) != 1:
            connection.close()
            raise ForeignKeysDisabled(
                "foreign key enforcement unavailable", reason_code="FOREIGN_KEYS_DISABLED"
            )
        return connection

    @contextmanager
    def reading(self) -> Iterator[sqlite3.Connection]:
        connection = self.connect()
        try:
            yield connection
        finally:
            connection.close()

    @contextmanager
    def _writing(self) -> Iterator[sqlite3.Connection]:
        """`BEGIN IMMEDIATE` (§23.1): take the write lock up front rather than discovering the
        conflict half way through a multi-table write.

        Private. §23.2 forbids an HTTP or model call inside an open transaction, and the way to
        make that structural rather than advisory is to keep the transaction boundary inside
        this module, where no network client is importable. A caller that needs two units of
        work performs two of them and accepts the window between — which is exactly what the
        journal exists to make survivable.

        The depth counter is the *runtime* half of that rule. Structure stops the obvious
        mistake — a `requests` import in this file — and cannot stop the interesting one: a
        caller that holds an open unit of work on the stack and reaches a POST from inside it,
        via a callback, an event sink, or a `with store._writing()` written in a hurry. §34 will
        not accept a log line for N-09, so :meth:`in_transaction` gives `multisim_client` a fact
        to refuse on. It counts rather than flags because SQLite has no nested transactions and
        an inner exit must not clear an outer boundary.
        """
        connection = self.connect()
        self._open_writes += 1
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
            self._open_writes -= 1
            connection.close()

    @property
    def in_transaction(self) -> bool:
        """Is a write transaction open on this store right now? (§23.2, N-09.)

        Read by :func:`core.simulation.multisim_client.submit` immediately before the POST. The
        answer is per-`SimStore` rather than per-connection because that is the scope the rule is
        written in: §23.3 allows exactly one writer, so "this store has an open unit of work" and
        "the database is mid-write" are the same statement, and a caller cannot dodge the check by
        opening its own connection through the store's own API.
        """
        return self._open_writes > 0

    def close(self) -> None:
        """Release the in-memory anchor. A file-backed store has nothing to close."""
        if self._anchor is not None:
            self._anchor.close()
            self._anchor = None

    # -- schema --------------------------------------------------------------

    def _migrate(self) -> None:
        """Additive, idempotent DDL (§7.3).

        The version table goes in first and on its own, because the guard that refuses a
        database written by newer code has to be readable before any other DDL runs. Running the
        rest first and *then* discovering the version is ahead would already have created tables
        this code does not understand.
        """
        connection = self.connect()
        try:
            connection.executescript("BEGIN IMMEDIATE;\n" + _VERSION_TABLE + "\nCOMMIT;")
            found = connection.execute(
                "SELECT max(version) FROM sim_schema_version"
            ).fetchone()[0]
            stored = int(found or 0)
            if stored > self.schema_version:
                raise SchemaIncomplete(
                    "database schema is newer than this code",
                    reason_code="SCHEMA_VERSION_AHEAD",
                    stored=stored,
                    code=self.schema_version,
                )
            script = ["BEGIN IMMEDIATE;"]
            script.extend(MIGRATIONS)
            script.append(
                "INSERT INTO sim_schema_version(version, applied_at) SELECT "
                f"{self.schema_version}, NULL WHERE NOT EXISTS("
                f"SELECT 1 FROM sim_schema_version WHERE version={self.schema_version});"
            )
            script.append("COMMIT;")
            connection.executescript("\n".join(script))
        finally:
            connection.close()

    def stored_schema_version(self) -> int:
        with self.reading() as connection:
            found = connection.execute(
                "SELECT max(version) FROM sim_schema_version"
            ).fetchone()[0]
        return int(found or 0)

    def missing_schema(self) -> tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]]:
        """What §7, §7.1 and §7.2 require and this database does not have.

        Three tuples rather than a bool, so the startup failure names the missing object. A
        `SchemaIncomplete` that says only "incomplete" sends an operator to read DDL by hand.
        """
        with self.reading() as connection:
            objects = {
                (str(row["type"]), str(row["name"]))
                for row in connection.execute(
                    "SELECT type, name FROM sqlite_master "
                    "WHERE type IN ('table', 'trigger', 'index')"
                )
            }
        names = {name for _, name in objects}
        return (
            tuple(name for name in REQUIRED_TABLES + SUPPORT_TABLES if name not in names),
            tuple(name for name in REQUIRED_TRIGGERS if name not in names),
            tuple(name for name in REQUIRED_INDEXES if name not in names),
        )

    def verify_schema(self) -> None:
        """§24 step 2. A missing trigger means immutability was enforced by a comment."""
        tables, triggers, indexes = self.missing_schema()
        if tables or triggers or indexes:
            raise SchemaIncomplete(
                "incomplete B7 schema",
                reason_code="SCHEMA_INCOMPLETE",
                missing_tables=",".join(tables) or "-",
                missing_triggers=",".join(triggers) or "-",
                missing_indexes=",".join(indexes) or "-",
            )

    def partial_indexes(self) -> tuple[str, ...]:
        """Any index with a `WHERE` clause — §7.2 forbids all of them.

        Exposed as a method so §40.1's check is a call rather than a shell pipeline, and so a
        future migration that adds one fails a test instead of passing review.
        """
        with self.reading() as connection:
            return tuple(
                str(row["name"])
                for row in connection.execute(
                    "SELECT name, sql FROM sqlite_master WHERE type='index' AND sql IS NOT NULL"
                )
                if " where " in str(row["sql"]).lower()
            )

    def describe_schema(self) -> dict[str, Any]:
        """§40.1's report, as data. Counts the spec's fourteen separately from the machinery."""
        tables, triggers, indexes = self.missing_schema()
        with self.reading() as connection:
            foreign_keys = int(connection.execute("PRAGMA foreign_keys").fetchone()[0])
            journal_mode = str(connection.execute("PRAGMA journal_mode").fetchone()[0])
        return {
            "schema_version": self.stored_schema_version(),
            "spec_tables": len(REQUIRED_TABLES),
            "support_tables": len(SUPPORT_TABLES),
            "spec_triggers": len(SPEC_TRIGGERS),
            "installed_triggers": len(REQUIRED_TRIGGERS),
            "indexes": len(REQUIRED_INDEXES),
            "partial_indexes": list(self.partial_indexes()),
            "foreign_keys": foreign_keys,
            "journal_mode": journal_mode,
            "missing_tables": list(tables),
            "missing_triggers": list(triggers),
            "missing_indexes": list(indexes),
        }

    # -- §23.1 unit 1: record intent -----------------------------------------

    def record_intent(
        self,
        *,
        intent: SubmissionIntent,
        batch: Batch,
        created_at: str | None = None,
        parent_batch_id: str | None = None,
        ladder_index: int | None = None,
    ) -> None:
        """Journal `INTENT` + batch + every child + correlation ids + the reservation link.

        One transaction, because an intent without its correlation ids cannot be reconciled —
        and reconciling an unknown outcome is the entire reason the journal exists. A crash
        between the two halves would leave a row that says "we were about to submit something"
        with no way to ask the platform what.

        Nothing here contacts the platform. §23.2's pattern is txn 1 (this) → commit → POST
        outside any transaction → txn 2 (:meth:`register_parent` or
        :meth:`transition_journal`), and the window between the two is exactly where an unknown
        outcome lives.

        An `attempt_ordinal` above 1 is checked before anything is written — see
        :meth:`_require_ordinal_audit`.
        """
        with self._writing() as connection:
            self._require_ordinal_audit(
                connection,
                idempotency_key=intent.idempotency_key,
                attempt_ordinal=int(intent.attempt_ordinal),
            )
            self._insert_intent(
                connection,
                intent=intent,
                batch=batch,
                created_at=created_at or intent.created_at,
                parent_batch_id=parent_batch_id,
                ladder_index=ladder_index,
            )

    def _require_ordinal_audit(
        self, connection: sqlite3.Connection, *, idempotency_key: str, attempt_ordinal: int
    ) -> None:
        """§18 / §32 case 88: attempt 2 exists only because a named human asked for it.

        §19 is unambiguous about the one situation that produces a second attempt: after a `5xx`
        or a timeout, B7 does **not** resubmit, it quarantines, and "a resubmission requires a
        human `attempt_ordinal` increment with a stated reason". So the audit row this method
        demands is not a new kind of record — it is §5.4's `RESOLVED_BY_HUMAN` quarantine row for
        the previous attempt, which already carries a `human_id`, a `resolution_reason` and a
        timestamp, and which :meth:`resolve_quarantine` already refuses to write for a system
        actor. Requiring *that* row rather than inventing a parallel audit table keeps one story:
        the person who said "I believe attempt 1 did not land" is the person who authorised
        attempt 2, and the reason they gave is on the record next to their name.

        What counts as an *increment* is the narrow reading, and the narrowness is deliberate: an
        increment is a new attempt **past a closed one**. Three shapes pass through untouched
        because none of them is one.

        - Ordinal 1. There is nothing before it.
        - A key with no history at all. A job payload that says `attempt_ordinal: 3` for a batch
          nobody has ever submitted is a mislabelled first attempt, not a resubmission, and it is
          harmless: `determinism.idempotency_key` folds the ordinal into the key, so the row it
          opens is its own and no second POST of anything can come of it.
        - A key whose previous attempt is still **live**. §23.4's `sim_journal_open` lock is the
          operative refusal there and it is the more precise one — "one attempt at a time" is the
          answer to a caller racing itself, and it fires a few lines later in
          :meth:`_insert_intent` as `ATTEMPT_ALREADY_OPEN`. Raising `AuditRequired` first would
          replace an accurate diagnosis with a misleading one, and would tell an operator to go
          find a human when what they need is to wait.

        What is left is the case §19 legislates, and it gets two refusals, both `AuditRequired`
        (§32 case 88 asks only that a programmatic increment raise):

        - the previous attempt closed and was never quarantined — nothing ever doubted its
          outcome, so a second attempt is a duplicate submission wearing a new ordinal, which is
          I2's real risk: two parents running the same batch, both charged, one invisible. A
          quarantine resolved by a *read* lands here too, and belongs here: §19's
          `RESOLVED_BY_READ` conclusion is precisely the case where a resubmission is forbidden,
          because the read found the answer and there is nothing left to retry;
        - it was resolved by a human, but the row names no person or gives no reason. The trigger
          `trg_sim_unknown_human_path_requires_id` makes this unreachable through
          :meth:`resolve_quarantine`; it is checked anyway because this method's whole job is to
          refuse to trust that an audit trail exists without reading it.

        Runs inside the caller's transaction, before the insert, so a refusal leaves no row.
        """
        from .errors import AuditRequired

        ordinal = int(attempt_ordinal)
        if ordinal <= 1:
            return
        key = _text(idempotency_key)
        if connection.execute(
            "SELECT 1 FROM sim_journal_open WHERE idempotency_key=?", (key,)
        ).fetchone() is not None:
            return
        previous = connection.execute(
            "SELECT attempt_ordinal, state FROM sim_submission_journal"
            " WHERE idempotency_key=? AND attempt_ordinal<?"
            " ORDER BY attempt_ordinal DESC LIMIT 1",
            (key, ordinal),
        ).fetchone()
        if previous is None:
            return
        closed = int(previous["attempt_ordinal"])
        audit = connection.execute(
            "SELECT state, human_id, resolution_reason FROM sim_unknown_state"
            " WHERE idempotency_key=? AND attempt_ordinal=?",
            (key, closed),
        ).fetchone()
        if audit is None or _text(audit["state"]) != "RESOLVED_BY_HUMAN":
            raise AuditRequired(
                "a deliberate resubmission needs a human quarantine resolution on the record",
                reason_code="ATTEMPT_ORDINAL_UNAUDITED",
                attempt_ordinal=ordinal,
                idempotency_key=key,
                previous_ordinal=closed,
                previous_state=_text(previous["state"]),
                quarantine=None if audit is None else _text(audit["state"]),
            )
        if not _text(audit["human_id"]) or not _text(audit["resolution_reason"]):
            raise AuditRequired(
                "the audit row for a resubmission names neither a person nor a reason",
                reason_code="ATTEMPT_ORDINAL_AUDIT_INCOMPLETE",
                attempt_ordinal=ordinal,
                idempotency_key=key,
                previous_ordinal=closed,
            )

    def _insert_intent(
        self,
        connection: sqlite3.Connection,
        *,
        intent: SubmissionIntent,
        batch: Batch,
        created_at: str,
        parent_batch_id: str | None = None,
        ladder_index: int | None = None,
    ) -> None:
        """The body of unit 1, reusable inside unit 7's transaction.

        A shrink writes a shrink event *and* new intents atomically (§23.1), so the intent write
        cannot own its own transaction. Factoring it here rather than nesting `BEGIN IMMEDIATE`
        is the difference between one lock and an error: SQLite has no nested transactions, and
        an inner `COMMIT` would end the outer one early — committing a shrink event whose new
        batches had not been written yet.
        """
        try:
            connection.execute(
                "INSERT INTO sim_submission_journal(idempotency_key, attempt_ordinal, batch_hash,"
                " batch_id, hypothesis_version_id, family_id, reservation_id,"
                " correlation_ids_json, created_at, state, progress_url, resources_held)"
                " VALUES(?,?,?,?,?,?,?,?,?,'INTENT',NULL,1)",
                (
                    _text(intent.idempotency_key), int(intent.attempt_ordinal),
                    _text(intent.batch_hash), _text(batch.batch_id),
                    _text(intent.hypothesis_version_id), _text(intent.family_id),
                    _text(intent.reservation_id), _json(list(intent.correlation_ids)),
                    _text(created_at),
                ),
            )
        except sqlite3.IntegrityError as failure:
            if not _is_duplicate(failure):
                raise TransactionBoundaryViolation(
                    "the intent row was refused by the database",
                    reason_code="CONSTRAINT_REFUSED",
                    attempt_ordinal=int(intent.attempt_ordinal),
                    detail=str(failure),
                ) from None
            raise SubmissionAlreadyOpen(
                "this attempt is already journalled",
                reason_code="INTENT_ALREADY_RECORDED",
                attempt_ordinal=int(intent.attempt_ordinal),
                detail=str(failure),
            ) from None
        try:
            # §23.4's lock. One non-terminal attempt per key, without a partial index.
            connection.execute(
                "INSERT INTO sim_journal_open(idempotency_key, attempt_ordinal, batch_hash,"
                " opened_at) VALUES(?,?,?,?)",
                (
                    _text(intent.idempotency_key), int(intent.attempt_ordinal),
                    _text(intent.batch_hash), _text(created_at),
                ),
            )
        except sqlite3.IntegrityError as failure:
            if not _is_duplicate(failure):
                raise TransactionBoundaryViolation(
                    "the in-flight lock row was refused by the database",
                    reason_code="CONSTRAINT_REFUSED",
                    attempt_ordinal=int(intent.attempt_ordinal),
                    detail=str(failure),
                ) from None
            raise SubmissionAlreadyOpen(
                "another attempt for this key is still in flight",
                reason_code="ATTEMPT_ALREADY_OPEN",
                attempt_ordinal=int(intent.attempt_ordinal),
            ) from None
        # The two remaining inserts are wrapped because a raw `sqlite3.IntegrityError` escaping
        # here would reach a job handler as a third-party exception with a SQL fragment for a
        # message — no reason code, and §26's scrubber never sees it. `sim_batch.batch_id` is a
        # primary key, so a second attempt that reuses a batch id lands here rather than on the
        # journal's own duplicate guards, and the operator needs to be told which constraint
        # refused rather than reading `str(failure)` out of a traceback.
        try:
            connection.execute(
                "INSERT INTO sim_batch(batch_id, batch_hash, group_key_json, size, path,"
                " hypothesis_version_id, idempotency_key, attempt_ordinal, parent_batch_id,"
                " ladder_index, created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (
                    _text(batch.batch_id), _text(batch.batch_hash), _json(list(batch.group_key)),
                    int(batch.size), _text(batch.path), _text(intent.hypothesis_version_id),
                    _text(intent.idempotency_key), int(intent.attempt_ordinal),
                    _optional(parent_batch_id),
                    None if ladder_index is None else int(ladder_index),
                    _text(created_at),
                ),
            )
            for index, (child, correlation_id) in enumerate(
                zip(batch.children, batch.correlation_ids)
            ):
                connection.execute(
                    "INSERT INTO sim_batch_child(batch_id, child_index, correlation_id,"
                    " config_hash, config_json) VALUES(?,?,?,?,?)",
                    (
                        _text(batch.batch_id), index, _text(correlation_id),
                        _text(child.config_hash), _json(child),
                    ),
                )
        except sqlite3.IntegrityError as failure:
            raise TransactionBoundaryViolation(
                "the batch rows for this intent were refused by the database",
                reason_code="CONSTRAINT_REFUSED",
                attempt_ordinal=int(intent.attempt_ordinal),
                detail=str(failure),
            ) from None
        connection.execute(
            "INSERT INTO sim_journal_transition(idempotency_key, attempt_ordinal, from_state,"
            " to_state, reason_code, occurred_at) VALUES(?,?,'NONE','INTENT','INTENT_RECORDED',?)",
            (_text(intent.idempotency_key), int(intent.attempt_ordinal), _text(created_at)),
        )

    # -- §23.1 unit 2: journal transition ------------------------------------

    def transition_journal(
        self,
        *,
        idempotency_key: str,
        attempt_ordinal: int,
        to_state: str,
        reason_code: str,
        occurred_at: str,
        classification: Any = None,
        http_status: int | None = None,
        platform_status: str | None = None,
        release_resources: bool = False,
        next_attempt_not_before: str | None = None,
        resolution_reason: str | None = None,
    ) -> str:
        """Move the journal one legal edge and record the move. Returns the previous state.

        The state change, the transition row, and the hold-or-release all commit together,
        because a released reservation with an unchanged journal state double-spends: the next
        reader sees `SENT` and reserves again for work already paid for.

        Two refusals live here rather than in a caller. An illegal edge is a
        `JournalStateError` — the trigger would abort anyway, but a Python refusal names the
        edge instead of surfacing a SQL message. And releasing resources on the way *into*
        `UNKNOWN` is a `ReservationReleaseRefused`: §20.1's asymmetry says a wrongly-held
        reservation costs throughput while a wrongly-released one costs a duplicate alpha that
        can never be deleted, so `UNKNOWN` holds by construction.
        """
        target = _text(to_state)
        if release_resources and target == "UNKNOWN":
            from .errors import ReservationReleaseRefused

            raise ReservationReleaseRefused(
                "an UNKNOWN holds its reservation",
                reason_code="UNKNOWN_HOLDS_RESOURCES",
                attempt_ordinal=int(attempt_ordinal),
            )
        with self._writing() as connection:
            current = self._journal_state(connection, idempotency_key, attempt_ordinal)
            self._require_edge(current, target, attempt_ordinal=attempt_ordinal)
            cursor = connection.execute(
                "UPDATE sim_submission_journal SET state=?, resolved_at=?, resolution_reason=?,"
                " next_attempt_not_before=?, resources_held=?"
                " WHERE idempotency_key=? AND attempt_ordinal=? AND state=?",
                (
                    target,
                    _optional(occurred_at) if target in ("RESOLVED", "REJECTED") else None,
                    _optional(resolution_reason if resolution_reason is not None else reason_code)
                    if target in ("RESOLVED", "REJECTED")
                    else None,
                    _optional(next_attempt_not_before),
                    0 if release_resources else 1,
                    _text(idempotency_key), int(attempt_ordinal), current,
                ),
            )
            _guard(cursor, "journal transition", attempt_ordinal=int(attempt_ordinal))
            self._insert_transition(
                connection,
                idempotency_key=idempotency_key,
                attempt_ordinal=attempt_ordinal,
                from_state=current,
                to_state=target,
                reason_code=reason_code,
                occurred_at=occurred_at,
                classification=classification,
                http_status=http_status,
                platform_status=platform_status,
            )
            self._close_open_row(connection, idempotency_key, target)
        return current

    @staticmethod
    def _journal_state(
        connection: sqlite3.Connection, idempotency_key: str, attempt_ordinal: int
    ) -> str:
        row = connection.execute(
            "SELECT state FROM sim_submission_journal"
            " WHERE idempotency_key=? AND attempt_ordinal=?",
            (_text(idempotency_key), int(attempt_ordinal)),
        ).fetchone()
        if row is None:
            raise JournalMissing(
                "no journal row for this attempt",
                reason_code="JOURNAL_ROW_MISSING",
                attempt_ordinal=int(attempt_ordinal),
            )
        return str(row["state"])

    @staticmethod
    def _require_edge(current: str, target: str, *, attempt_ordinal: int) -> None:
        """§8.1's edges, checked in Python so the refusal names them.

        `UNKNOWN` has no timeout edge and terminal states have none at all; both fall out of
        `legal_journal_transitions` rather than being special-cased here.
        """
        if target == current:
            return
        if target not in legal_journal_transitions(current):
            raise JournalStateError(
                "illegal journal transition",
                reason_code="JOURNAL_TRANSITION_ILLEGAL",
                from_state=current,
                to_state=target,
                legal=",".join(legal_journal_transitions(current)) or "-",
                attempt_ordinal=int(attempt_ordinal),
            )

    @staticmethod
    def _insert_transition(
        connection: sqlite3.Connection,
        *,
        idempotency_key: str,
        attempt_ordinal: int,
        from_state: str,
        to_state: str,
        reason_code: str,
        occurred_at: str,
        classification: Any = None,
        http_status: int | None = None,
        platform_status: str | None = None,
    ) -> None:
        """One row of the journal's history.

        `classification`, `http_status` and `platform_status` are the *classification input*
        (U-12's second half): a verdict recorded without what it was computed from cannot be
        re-derived, and the alternative to re-deriving it is guessing.
        """
        connection.execute(
            "INSERT INTO sim_journal_transition(idempotency_key, attempt_ordinal, from_state,"
            " to_state, reason_code, occurred_at, classification, http_status, platform_status)"
            " VALUES(?,?,?,?,?,?,?,?,?)",
            (
                _text(idempotency_key), int(attempt_ordinal), _text(from_state), _text(to_state),
                _text(reason_code), _text(occurred_at), _optional(classification),
                None if http_status is None else int(http_status),
                _optional(platform_status),
            ),
        )

    @staticmethod
    def _close_open_row(connection: sqlite3.Connection, idempotency_key: str, state: str) -> None:
        """Release §23.4's lock when the attempt reaches a terminal state.

        Not guarded on `rowcount`, and this is the one place that is right: the same terminal
        state may be written twice by two workers racing a replay, and the second one finds the
        lock already gone. The journal's own state is the authority — this row only answers "is
        anything in flight for this key?", and after a terminal state the answer is no either
        way.
        """
        from .contracts import is_terminal_journal_state

        if is_terminal_journal_state(state):
            connection.execute(
                "DELETE FROM sim_journal_open WHERE idempotency_key=?", (_text(idempotency_key),)
            )

    # -- F-29 / D-3: backoff written into B7's own row ------------------------

    def defer_attempt(
        self, *, idempotency_key: str, attempt_ordinal: int, not_before: str | None
    ) -> str | None:
        """Set `next_attempt_not_before` without moving the journal. Returns the old value.

        Separate from :meth:`transition_journal` because a deferred retry is *not* a state
        change: §21 rule 5 backs a `429` or a `RESOURCE` answer off without any edge at all —
        the attempt stays `INTENT` and the same `idempotency_key` is still the live one — and
        `INTENT → INTENT` is not in §8.1's edge map, so there is no transition to hang the
        timestamp on.

        It lives here rather than in B4 because of D-3: `core/queue/**` is read-only to B7 and
        `JobStore.claim` has no not-before column, so a wait delegated to the queue would be a
        wait nobody enforces. The row is the enforcement, and a worker that re-runs the job
        early reads the row and waits again.

        Refused on a terminal state. A `REJECTED` or `RESOLVED` attempt has nothing left to
        retry, and a not-before timestamp on one would read as a scheduled resubmission of work
        the journal says is finished.
        """
        key = _text(idempotency_key)
        ordinal = int(attempt_ordinal)
        with self._writing() as connection:
            row = connection.execute(
                "SELECT state, next_attempt_not_before FROM sim_submission_journal"
                " WHERE idempotency_key=? AND attempt_ordinal=?",
                (key, ordinal),
            ).fetchone()
            if row is None:
                raise JournalStateError(
                    "no attempt to defer",
                    reason_code="JOURNAL_ROW_MISSING",
                    attempt_ordinal=ordinal,
                )
            from .contracts import is_terminal_journal_state

            if is_terminal_journal_state(_text(row["state"])):
                raise JournalStateError(
                    "a settled attempt is not deferred",
                    reason_code="ATTEMPT_ALREADY_SETTLED",
                    state=_text(row["state"]),
                    attempt_ordinal=ordinal,
                )
            previous = row["next_attempt_not_before"]
            cursor = connection.execute(
                "UPDATE sim_submission_journal SET next_attempt_not_before=?"
                " WHERE idempotency_key=? AND attempt_ordinal=?",
                (_optional(not_before), key, ordinal),
            )
            _guard(cursor, "deferred attempt", attempt_ordinal=ordinal)
        return None if previous is None else _text(previous)

    # -- §23.1 unit 2b: the SENT edge, which also registers the parent -------

    def rearm_attempt(
        self, *, idempotency_key: str, attempt_ordinal: int, reservation_id: str
    ) -> bool:
        """Clear the deferral and point an `INTENT` row at a fresh reservation. `False` if clear.

        The one write that makes §9.2's `RETRYABLE` arm honest. A `429` reaches B3 as a
        pre-acceptance failure: it released the reservation and nothing was created, so the
        attempt stays `INTENT` under the *same* `idempotency_key` (a terminal row would make the
        retry look like a second submission, `multisim_client`) — but the reservation named in the
        row is gone, and quarantine resolution releases by that id. Leaving it stale would make a
        later release aim at a reservation B3 has already closed.

        Refused unless the row is in `INTENT`. Re-arming a `SENT` row would re-reserve capacity
        for a batch that is already running.

        Returns whether anything changed, so a caller can tell a genuine re-arm from a replay.
        """
        key = _text(idempotency_key)
        ordinal = int(attempt_ordinal)
        fresh = _text(reservation_id)
        if not fresh:
            raise JournalStateError(
                "a re-armed attempt needs a reservation",
                reason_code="RESERVATION_ID_REQUIRED",
                attempt_ordinal=ordinal,
            )
        with self._writing() as connection:
            row = connection.execute(
                "SELECT state, reservation_id, next_attempt_not_before"
                " FROM sim_submission_journal WHERE idempotency_key=? AND attempt_ordinal=?",
                (key, ordinal),
            ).fetchone()
            if row is None:
                raise JournalStateError(
                    "no attempt to re-arm",
                    reason_code="JOURNAL_ROW_MISSING",
                    attempt_ordinal=ordinal,
                )
            if _text(row["state"]) != "INTENT":
                raise JournalStateError(
                    "only an INTENT row is re-armed",
                    reason_code="JOURNAL_NOT_INTENT",
                    state=_text(row["state"]),
                    attempt_ordinal=ordinal,
                )
            if _text(row["reservation_id"]) == fresh and row["next_attempt_not_before"] is None:
                return False
            cursor = connection.execute(
                "UPDATE sim_submission_journal SET reservation_id=?,"
                " next_attempt_not_before=NULL, resources_held=1"
                " WHERE idempotency_key=? AND attempt_ordinal=? AND state='INTENT'",
                (fresh, key, ordinal),
            )
            _guard(cursor, "re-armed attempt", attempt_ordinal=ordinal)
        return True

    def register_parent(
        self,
        *,
        idempotency_key: str,
        attempt_ordinal: int,
        parent_id: str,
        progress_url: str | None,
        status: str,
        batch_id: str,
        observed_at: str,
        reason_code: str = "SUBMITTED",
        http_status: int | None = None,
    ) -> bool:
        """The `SENT` transition and the parent row, together. `False` on a replay.

        These are one unit even though §23.1's table lists only "journal transition", because a
        `SENT` with no parent row is unpollable: the state says work is in flight and nothing
        records where to ask about it. A crash between two separate transactions would produce
        exactly that row, and the reconciler would have to guess.

        A `SENT` always carries a parent id. A 2xx with no `Location` is F-9 and classifies as
        `UNKNOWN`, so it never reaches this method.

        `progress_url` is stored verbatim and never parsed, edited, or logged (S-4). It is the
        platform's string; our only job is to hand it back.

        `attempt_ordinal` is stored on the parent row as well as the journal row. §18 lets a named
        human open a second attempt for the same `idempotency_key`, so "which attempt does this
        parent belong to?" has a real answer that `sim_journal_open` stops being able to give the
        moment the first attempt goes terminal. The poller journals against the parent row it is
        holding, and a derived ordinal would be a guess at exactly the point where guessing wrong
        means writing an edge on the wrong attempt.
        """
        with self._writing() as connection:
            try:
                connection.execute(
                    "INSERT INTO sim_parent(parent_id, batch_id, idempotency_key,"
                    " attempt_ordinal, progress_url, status, poll_count, created_at)"
                    " VALUES(?,?,?,?,?,?,0,?)",
                    (
                        _text(parent_id), _text(batch_id), _text(idempotency_key),
                        int(attempt_ordinal), _optional(progress_url), _text(status),
                        _text(observed_at),
                    ),
                )
            except sqlite3.IntegrityError as failure:
                # §22: `parent_id` is UNIQUE, which is what makes replaying a `SUBMIT_BATCH`
                # job safe — the second run resolves to "already sent" and moves on to polling.
                return _replay_or_raise(failure, "the parent row", parent=_text(parent_id))
            current = self._journal_state(connection, idempotency_key, attempt_ordinal)
            self._require_edge(current, "SENT", attempt_ordinal=attempt_ordinal)
            cursor = connection.execute(
                "UPDATE sim_submission_journal SET state='SENT', progress_url=?, parent_id=?"
                " WHERE idempotency_key=? AND attempt_ordinal=? AND state=?",
                (
                    _optional(progress_url), _text(parent_id), _text(idempotency_key),
                    int(attempt_ordinal), current,
                ),
            )
            _guard(cursor, "SENT transition", attempt_ordinal=int(attempt_ordinal))
            self._insert_transition(
                connection,
                idempotency_key=idempotency_key,
                attempt_ordinal=attempt_ordinal,
                from_state=current,
                to_state="SENT",
                reason_code=reason_code,
                occurred_at=observed_at,
                http_status=http_status,
                platform_status=status,
            )
        return True

    # -- §23.1 unit 3: poll observation --------------------------------------

    def record_poll(
        self,
        *,
        parent_id: str,
        poll_ordinal: int,
        observed_at: str,
        status: str,
        progress: float | None = None,
        retry_after_seconds: int | None = None,
        retry_after_present: bool | None = None,
        http_status: int | None = None,
        reason_code: str | None = None,
        child_count: int | None = None,
        fanout_state: str | None = None,
        message_wrapped: str | None = None,
        terminal_at: str | None = None,
    ) -> bool:
        """A poll row plus the parent's status, progress and `last_progress_at`. `False` on a
        replay of the same ordinal.

        One transaction because a status advanced without its poll row loses the `Retry-After`
        history §21 depends on — and §21's rule is that we never poll faster than the last
        observed value, which is unenforceable against a history that has gaps.

        `last_progress_at` advances **only when something actually moved**. A parent that
        answers `SIMULATING 40%` fifty times in a row has not progressed, and a timestamp
        refreshed on every poll would make the staleness detector report health forever. The
        `CASE` compares against the pre-update row, which is what SQLite evaluates `SET`
        expressions against.

        `retry_after_present` defaults to "whatever a value implies" rather than to `False`, so
        a caller that forgets the flag cannot silently record a header as absent — §21 emits
        `RETRY_AFTER_ABSENT` off this column and a false negative there licenses a faster poll
        than the platform asked for.
        """
        present = (
            _bit(retry_after_seconds is not None)
            if retry_after_present is None
            else _bit(retry_after_present)
        )
        with self._writing() as connection:
            try:
                connection.execute(
                    "INSERT INTO sim_parent_poll(parent_id, poll_ordinal, observed_at, status,"
                    " progress, retry_after_seconds, retry_after_present, http_status,"
                    " reason_code) VALUES(?,?,?,?,?,?,?,?,?)",
                    (
                        _text(parent_id), int(poll_ordinal), _text(observed_at), _text(status),
                        None if progress is None else float(progress),
                        None if retry_after_seconds is None else int(retry_after_seconds),
                        present,
                        None if http_status is None else int(http_status),
                        _optional(reason_code),
                    ),
                )
            except sqlite3.IntegrityError as failure:
                # A duplicate ordinal is a replay. A foreign-key failure is a poll for a parent
                # nobody registered, which must not read as one — a parent that vanished is a
                # simulation still running and still holding quota that nothing is watching.
                return _replay_or_raise(
                    failure, "the poll row", parent=_text(parent_id),
                    poll_ordinal=int(poll_ordinal),
                )
            cursor = connection.execute(
                "UPDATE sim_parent SET status=?, progress=?, poll_count=poll_count+1,"
                " last_retry_after=?,"
                " last_progress_at = CASE WHEN status <> ? OR IFNULL(progress, -1.0) <>"
                " IFNULL(?, -1.0) THEN ? ELSE last_progress_at END,"
                " child_count = CASE WHEN ? IS NULL THEN child_count ELSE ? END,"
                " fanout_state = CASE WHEN ? IS NULL THEN fanout_state ELSE ? END,"
                " message_wrapped = CASE WHEN ? IS NULL THEN message_wrapped ELSE ? END,"
                " terminal_at = CASE WHEN ? IS NULL THEN terminal_at ELSE ? END"
                " WHERE parent_id=?",
                (
                    _text(status),
                    None if progress is None else float(progress),
                    None if retry_after_seconds is None else int(retry_after_seconds),
                    _text(status),
                    None if progress is None else float(progress),
                    _text(observed_at),
                    child_count, child_count,
                    _optional(fanout_state), _optional(fanout_state),
                    _optional(message_wrapped), _optional(message_wrapped),
                    _optional(terminal_at), _optional(terminal_at),
                    _text(parent_id),
                ),
            )
            _guard(cursor, "poll observation", parent=_text(parent_id))
        return True

    def record_fanout_state(
        self, *, parent_id: str, fanout_state: str, child_count: int | None = None
    ) -> None:
        """§8.2's `CHILDREN_PENDING` → `CHILDREN_FETCHED`, which is a real state, not an error.

        Separate from :meth:`record_poll` because the fan-out advances between polls: the parent
        is already terminal, and what changes is how many of its children we have fetched.

        `child_count` stays `None` until the parent is terminal (U-13). A `children[]` array read
        from a running parent is not trustworthy, and `None` here means "we have not been told"
        while `0` would mean "terminal and empty" — two facts that license opposite decisions.
        """
        if _text(fanout_state) not in FANOUT_STATES:
            raise JournalStateError(
                "unknown fan-out state",
                reason_code="FANOUT_STATE_UNKNOWN",
                state=_text(fanout_state),
            )
        with self._writing() as connection:
            cursor = connection.execute(
                "UPDATE sim_parent SET fanout_state=?,"
                " child_count = CASE WHEN ? IS NULL THEN child_count ELSE ? END"
                " WHERE parent_id=?",
                (_text(fanout_state), child_count, child_count, _text(parent_id)),
            )
            _guard(cursor, "fan-out state", parent=_text(parent_id))

    def note_platform_parent_id(self, *, parent_id: str, platform_parent_id: str) -> bool:
        """Record the platform's own id for a parent. `False` when it was already recorded.

        Two ids exist for one parent and neither is redundant. `parent_id` is B7's handle,
        derived in `multisim_client` from `(idempotency_key, attempt_ordinal)`: it has to exist
        at `SENT` time, and at `SENT` time the only thing the platform has given us is a
        `Location` header we are forbidden to parse (S-4). `platform_parent_id` is the `"id"`
        field of a progress body (`2.md:4884`), which is the first place the platform states its
        own id in a form we are allowed to read — and it is absent from the in-progress body,
        which carries `{"progress": ...}` and nothing else.

        A *different* id arriving for the same parent is refused rather than overwritten. It
        would mean the `progress_url` we hold points at a simulation other than the one we
        think we submitted, and S-14 sends every ambiguity to the conservative branch: the
        write fails, the caller quarantines, nobody silently re-points a parent row.
        """
        value = _text(platform_parent_id)
        if not value:
            raise JournalStateError(
                "a platform parent id cannot be blank",
                reason_code="PLATFORM_PARENT_ID_REQUIRED",
                parent=_text(parent_id),
            )
        with self._writing() as connection:
            row = connection.execute(
                "SELECT platform_parent_id FROM sim_parent WHERE parent_id=?",
                (_text(parent_id),),
            ).fetchone()
            if row is None:
                raise JournalStateError(
                    "no parent row to attach a platform id to",
                    reason_code="PARENT_MISSING",
                    parent=_text(parent_id),
                )
            existing = row["platform_parent_id"]
            if existing is not None:
                if _text(existing) != value:
                    raise JournalStateError(
                        "the platform reported a different id for this parent",
                        reason_code="PLATFORM_PARENT_ID_CONFLICT",
                        parent=_text(parent_id),
                        stored_fp6=fp6(_text(existing)),
                        observed_fp6=fp6(value),
                    )
                return False
            cursor = connection.execute(
                "UPDATE sim_parent SET platform_parent_id=?"
                " WHERE parent_id=? AND platform_parent_id IS NULL",
                (value, _text(parent_id)),
            )
            _guard(cursor, "platform parent id", parent=_text(parent_id))
        return True

    # -- §23.1 unit 4: child resolve -----------------------------------------

    def resolve_child(
        self, *, child: ChildResult, ledger_row_key: str, resolved_at: str | None = None
    ) -> bool:
        """One child result plus its B5 attempt-ledger key. `False` on a replay.

        `ledger_row_key` is required, not optional. §23.1 puts the child row and the ledger row
        in one transaction because a resolved child that is not in the ledger is an uncounted
        trial (I3) — and an uncounted trial makes every multiple-comparison correction B5
        applies too generous, in the direction that flatters the results. B5 owns the ledger
        row itself; what this table stores is the key, so the two can be reconciled without
        either side inventing an id.

        The key is a platform simulation id, or `"local:" + config_hash + ":" + window` for a
        local screen — **never a fresh uuid** (§22). A uuid would make every replay a new trial.

        `UNIQUE(parent_simulation_id, child_index)` is what makes replaying a `FETCH_CHILD` job
        safe: the second fetch is a no-op rather than a duplicate research record.
        """
        key = _text(ledger_row_key).strip()
        if not key:
            from .errors import LedgerRequired

            raise LedgerRequired(
                "a resolved child needs its attempt-ledger key",
                reason_code="LEDGER_ROW_REQUIRED",
                child_index=int(child.child_index),
            )
        with self._writing() as connection:
            try:
                connection.execute(
                    "INSERT INTO sim_child(child_id, parent_simulation_id, child_index,"
                    " correlation_id, alpha_id, status, simulation_path, quota_cost,"
                    " promotion_eligible, message_wrapped, location_json, resolved_at,"
                    " ledger_row_key) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        _text(child.child_id), _text(child.parent_id), int(child.child_index),
                        _text(child.correlation_id), _optional(child.alpha_id),
                        _text(child.status), _text(child.simulation_path),
                        _quota(child.quota_cost), _bit(child.promotion_eligible),
                        _optional(child.message_wrapped),
                        None if child.location is None else _json(child.location),
                        _optional(resolved_at or child.resolved_at), key,
                    ),
                )
            except sqlite3.IntegrityError as failure:
                return _replay_or_raise(
                    failure, "the child row", parent=_text(child.parent_id),
                    child_index=int(child.child_index),
                )
        return True

    # -- §23.1 unit 5: packet build ------------------------------------------

    def store_packet(
        self,
        *,
        packet: EvidencePacket,
        created_at: str,
        record_sets: Sequence[Any] | None = None,
    ) -> bool:
        """The packet, its record-set rows and its missing-evidence rows, in one transaction.
        `False` if a packet for this `(child_id, schema_version)` already exists.

        They commit together because a packet whose record-set rows land separately can be cited
        between the two writes — and at that moment it reads as a packet with no record sets,
        which is indistinguishable from an alpha nobody fetched evidence for.

        `missing_evidence` of `None` is refused rather than stored as an empty list. `()` is an
        assertion that nothing is missing; `None` is the absence of that assertion (§9.7), and a
        packet that never made the assertion must not be read as having made it.
        """
        if packet.missing_evidence is None:
            from .errors import EvidenceRequired

            raise EvidenceRequired(
                "a packet must state its missing evidence; None is not an empty tuple",
                reason_code="MISSING_EVIDENCE_UNSTATED",
                packet_id=_text(packet.packet_id),
            )
        if not _text(packet.packet_hash).strip():
            from .errors import EvidenceRequired

            raise EvidenceRequired(
                "a packet is stored with its hash or not at all",
                reason_code="PACKET_HASH_MISSING",
                packet_id=_text(packet.packet_id),
            )
        refs = tuple(record_sets if record_sets is not None else packet.record_sets)
        with self._writing() as connection:
            try:
                connection.execute(
                    "INSERT INTO ev_packet(packet_id, child_id, parent_id, alpha_id,"
                    " simulation_path, quota_cost, promotion_eligible, config_hash,"
                    " rule_bundle_hash, prereg_id, facts_json, derived_json, pnl_window_start,"
                    " pnl_window_end, sample_count, provenance_json, smoothing,"
                    " missing_evidence_json, schema_version, packet_hash, created_at)"
                    " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        _text(packet.packet_id), _text(packet.child_id), _text(packet.parent_id),
                        _optional(packet.alpha_id), _text(packet.simulation_path),
                        _quota(packet.quota_cost), _bit(packet.promotion_eligible),
                        _text(packet.config_hash), _text(packet.rule_bundle_hash),
                        _text(packet.prereg_id), _json(packet.facts), _json(packet.derived),
                        _optional(packet.pnl_window_start), _optional(packet.pnl_window_end),
                        int(packet.sample_count), _json(packet.provenance),
                        _text(packet.smoothing), _json(list(packet.missing_evidence)),
                        int(packet.schema_version), _text(packet.packet_hash), _text(created_at),
                    ),
                )
            except sqlite3.IntegrityError as failure:
                _reraise_local_refusal(failure, packet_id=_text(packet.packet_id))
                return _replay_or_raise(
                    failure, "the packet row", packet_id=_text(packet.packet_id)
                )
            for ref in refs:
                connection.execute(
                    "INSERT INTO ev_record_set(packet_id, set_name, title, availability, source,"
                    " fetched_at) VALUES(?,?,?,?,?,?)",
                    (
                        _text(packet.packet_id), _text(getattr(ref, "name", ref)),
                        _text(getattr(ref, "title", "")),
                        _text(getattr(ref, "availability", RecordSetAvailability.UNKNOWN)),
                        _text(getattr(ref, "source", "UNKNOWN")) or "UNKNOWN",
                        _optional(getattr(ref, "fetched_at", None)),
                    ),
                )
            for item in packet.missing_evidence:
                connection.execute(
                    "INSERT INTO ev_packet_missing(packet_id, item) VALUES(?,?)",
                    (_text(packet.packet_id), _text(item)),
                )
        return True

    # -- §23.1 unit 6: shrink ------------------------------------------------

    def record_shrink(
        self,
        *,
        batch_id: str,
        ladder_index: int,
        from_size: int,
        to_size: int | None,
        classification: Any,
        occurred_at: str,
        new_intents: Sequence[tuple[SubmissionIntent, Batch]] = (),
        reclassified: bool = False,
        new_classification: Any = None,
        reason_code: str | None = None,
        http_status: int | None = None,
        platform_status: str | None = None,
        resource_phrase_matched: bool = False,
    ) -> bool:
        """The shrink event, the new batches and their new journal `INTENT`s, together.
        `False` if this `(batch_id, ladder_index)` was already recorded.

        One transaction because a shrink recorded without its new reservations submits at the
        wrong cost: the event says the batch became five, the journal still holds a reservation
        for ten, and the next submission pays twice.

        Each new batch arrives with its own `idempotency_key`, and it differs from the
        pre-shrink one *by construction* rather than by anyone remembering — the key is derived
        from the child hashes (`determinism.idempotency_key`) and the children are now different.
        Reusing the old key would make the retry indistinguishable from the original (N-29).

        A floor reclassification passes `to_size=None` and `new_intents=()`: at the floor there
        is nothing left to divide, the resource reading has been disproved, and the new verdict
        is `UNKNOWN` — which holds the reservation and quarantines for a human rather than
        shrinking a batch whose size was never the problem.
        """
        with self._writing() as connection:
            try:
                connection.execute(
                    "INSERT INTO sim_shrink_event(batch_id, ladder_index, from_size, to_size,"
                    " classification, new_classification, reclassified, resource_phrase_matched,"
                    " http_status, platform_status, reason_code, new_batch_ids_json, occurred_at)"
                    " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        _text(batch_id), int(ladder_index), int(from_size),
                        None if to_size is None else int(to_size),
                        _text(classification), _optional(new_classification),
                        _bit(reclassified), _bit(resource_phrase_matched),
                        None if http_status is None else int(http_status),
                        _optional(platform_status), _optional(reason_code),
                        _json([batch.batch_id for _, batch in new_intents]),
                        _text(occurred_at),
                    ),
                )
            except sqlite3.IntegrityError as failure:
                return _replay_or_raise(
                    failure, "the shrink event", batch=_text(batch_id),
                    ladder_index=int(ladder_index),
                )
            for intent, batch in new_intents:
                self._insert_intent(
                    connection,
                    intent=intent,
                    batch=batch,
                    created_at=intent.created_at or occurred_at,
                    parent_batch_id=_text(batch_id),
                    ladder_index=int(ladder_index),
                )
        return True

    # -- §23.1 unit 7: quarantine --------------------------------------------

    def open_quarantine(
        self,
        *,
        idempotency_key: str,
        attempt_ordinal: int,
        batch_hash: str,
        reason_code: str,
        opened_at: str,
        reservation_id: str | None = None,
    ) -> bool:
        """Quarantine an attempt whose outcome is unknown. `False` if one is already open.

        `resources_held` defaults to 1 and there is no code path that opens a quarantine with it
        at 0. §20 is explicit: on a 5xx, a timeout or a crash we hold, journal `UNKNOWN`, and
        quarantine. There is **no auto-expiry** — nothing leaves this table on a timer, because
        the passage of time is not evidence about whether a simulation was created.
        """
        with self._writing() as connection:
            try:
                connection.execute(
                    "INSERT INTO sim_unknown_state(idempotency_key, attempt_ordinal, batch_hash,"
                    " reservation_id, opened_at, reason_code, state, resources_held)"
                    " VALUES(?,?,?,?,?,?,'OPEN',1)",
                    (
                        _text(idempotency_key), int(attempt_ordinal), _text(batch_hash),
                        _optional(reservation_id), _text(opened_at), _text(reason_code),
                    ),
                )
            except sqlite3.IntegrityError as failure:
                # §22: one open quarantine per key. A second `UNKNOWN` for the same attempt is
                # the same unknown, not a new one.
                return _replay_or_raise(
                    failure, "the quarantine row", attempt_ordinal=int(attempt_ordinal)
                )
        return True

    def record_reconciliation_attempt(
        self,
        *,
        attempt_id: str,
        idempotency_key: str,
        attempted_at: str,
        evidence_kind: str,
        reason_code: str,
        conclusive: bool = False,
        resolution: str | None = None,
        resolved_state: str | None = None,
        http_status: int | None = None,
        platform_status: str | None = None,
        human_id: str | None = None,
    ) -> bool:
        """Append one reconciliation read. `False` on a replay of the same `attempt_id`.

        Its own transaction, deliberately: a read is not a resolution. Recording the attempt
        even when it concludes nothing is what makes an unresolved quarantine auditable — the
        row shows the platform was asked, when, and what it said, so "nobody has looked at this"
        and "we have looked six times and it is still ambiguous" stay distinguishable.

        The counter bump is guarded on `rowcount` like every other conditional UPDATE here (§23.1,
        §36 item 7), and it is the one UPDATE in this store whose WHERE clause has no matching
        foreign key to fall back on: `sim_reconciliation_attempt.idempotency_key` is a plain
        column, so an attempt against a key nobody quarantined inserts cleanly and the bump would
        touch nothing. Unguarded, that combination writes an attempt row whose `attempt_count`
        never moves — and §26's escalation reads exactly that counter, so the quarantine would sit
        at zero attempts forever while the rows piled up beside it. Guarded, the whole transaction
        rolls back and the caller hears `LOST_COMPARE_AND_SWAP`. `UnknownStateEngine.record`
        already refuses this case with `QUARANTINE_MISSING` before it gets here; this is the same
        refusal for a caller that reaches the store directly.
        """
        with self._writing() as connection:
            try:
                connection.execute(
                    "INSERT INTO sim_reconciliation_attempt(attempt_id, idempotency_key,"
                    " attempted_at, evidence_kind, conclusive, resolution, resolved_state,"
                    " reason_code, http_status, platform_status, human_id)"
                    " VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        _text(attempt_id), _text(idempotency_key), _text(attempted_at),
                        _text(evidence_kind), _bit(conclusive), _optional(resolution),
                        _optional(resolved_state), _text(reason_code),
                        None if http_status is None else int(http_status),
                        _optional(platform_status), _optional(human_id),
                    ),
                )
            except sqlite3.IntegrityError as failure:
                return _replay_or_raise(failure, "the reconciliation attempt")
            cursor = connection.execute(
                "UPDATE sim_unknown_state SET attempt_count=attempt_count+1, last_attempt_at=?"
                " WHERE idempotency_key=?",
                (_text(attempted_at), _text(idempotency_key)),
            )
            _guard(cursor, "reconciliation attempt count", key_fp6=fp6(_text(idempotency_key)))
        return True

    def resolve_quarantine(
        self,
        *,
        idempotency_key: str,
        attempt_ordinal: int,
        state: str,
        resolution_reason: str,
        resolved_state: str,
        evidence_kind: str,
        resolved_at: str,
        human_id: str | None = None,
        attempt_id: str | None = None,
        release_resources: bool = True,
        http_status: int | None = None,
        platform_status: str | None = None,
    ) -> None:
        """Close a quarantine, move the journal, release the hold, and write the audit — one
        transaction.

        Releasing resources outside this transaction is exactly the double-spend path §23.1
        warns about: a release that commits without the journal move leaves a row that still
        reads as in flight, and the next reservation pays for work already paid for.

        Two things this method will not do. It will not resolve to a state §8.1 has no edge to
        (`UNKNOWN` reaches only `RESOLVED` or `REJECTED`, and `REJECTED` needs proof that nothing
        was created). And it will not accept `RESOLVED_BY_HUMAN` without a `human_id` — the
        triggers refuse it too, including a `human_id` that is only whitespace or that names a
        machine, because releasing held quota on a robot's signature is the failure §20 spends a
        section preventing.

        The journal move is skipped when the journal is *already* in the resolved state. That is
        §24 step 6's repair — a crash after the journal moved and before the quarantine closed —
        and it is a repair rather than a transition: `_require_edge` allows the self-edge so the
        repair can proceed, but writing a `REJECTED → REJECTED` row would put a move in the
        history that never happened.
        """
        target = _text(state)
        if target not in QUARANTINE_STATES or target == "OPEN":
            raise JournalStateError(
                "a quarantine resolves to a resolved state",
                reason_code="QUARANTINE_STATE_INVALID",
                state=target,
            )
        reason = _text(resolution_reason).strip()
        if not reason:
            from .errors import AuditRequired

            raise AuditRequired(
                "a quarantine resolution states its reason",
                reason_code="QUARANTINE_REASON_REQUIRED",
                attempt_ordinal=int(attempt_ordinal),
            )
        actor = _text(human_id).strip()
        if target == "RESOLVED_BY_HUMAN" and not actor:
            from .errors import AuditRequired

            raise AuditRequired(
                "a human resolution names the human",
                reason_code="QUARANTINE_HUMAN_ID_REQUIRED",
                attempt_ordinal=int(attempt_ordinal),
            )
        if target == "RESOLVED_BY_HUMAN" and actor.lower() in SYSTEM_ACTORS:
            from .errors import AuditRequired

            raise AuditRequired(
                "a human resolution cannot name a machine actor",
                reason_code="QUARANTINE_HUMAN_NOT_A_MACHINE",
                attempt_ordinal=int(attempt_ordinal),
            )
        with self._writing() as connection:
            cursor = connection.execute(
                "UPDATE sim_unknown_state SET state=?, resolution_reason=?, resolved_state=?,"
                " evidence_kind=?, human_id=?, resolved_at=?, resources_held=?"
                " WHERE idempotency_key=? AND state='OPEN'",
                (
                    target, reason, _text(resolved_state), _text(evidence_kind),
                    _optional(human_id), _text(resolved_at), 0 if release_resources else 1,
                    _text(idempotency_key),
                ),
            )
            _guard(cursor, "quarantine resolution", attempt_ordinal=int(attempt_ordinal))
            current = self._journal_state(connection, idempotency_key, attempt_ordinal)
            self._require_edge(current, _text(resolved_state), attempt_ordinal=attempt_ordinal)
            if current != _text(resolved_state):
                journal = connection.execute(
                    "UPDATE sim_submission_journal SET state=?, resolved_at=?,"
                    " resolution_reason=?, resources_held=?"
                    " WHERE idempotency_key=? AND attempt_ordinal=? AND state=?",
                    (
                        _text(resolved_state), _text(resolved_at), reason,
                        0 if release_resources else 1, _text(idempotency_key),
                        int(attempt_ordinal), current,
                    ),
                )
                _guard(journal, "quarantine journal move", attempt_ordinal=int(attempt_ordinal))
                self._insert_transition(
                    connection,
                    idempotency_key=idempotency_key,
                    attempt_ordinal=attempt_ordinal,
                    from_state=current,
                    to_state=_text(resolved_state),
                    reason_code=reason,
                    occurred_at=resolved_at,
                    classification=evidence_kind,
                    http_status=http_status,
                    platform_status=platform_status,
                )
            if attempt_id:
                connection.execute(
                    "INSERT OR IGNORE INTO sim_reconciliation_attempt(attempt_id,"
                    " idempotency_key, attempted_at, evidence_kind, conclusive, resolution,"
                    " resolved_state, reason_code, http_status, platform_status, human_id)"
                    " VALUES(?,?,?,?,1,?,?,?,?,?,?)",
                    (
                        _text(attempt_id), _text(idempotency_key), _text(resolved_at),
                        _text(evidence_kind), target, _text(resolved_state), reason,
                        None if http_status is None else int(http_status),
                        _optional(platform_status), _optional(human_id),
                    ),
                )
            self._close_open_row(connection, idempotency_key, _text(resolved_state))

    # -- §23.1 unit 8: local screen ------------------------------------------

    def record_local_screen(
        self,
        *,
        result: LocalScreenResult,
        window: str,
        run_ordinal: int,
        ledger_row_key: str,
    ) -> bool:
        """A local screening run plus its ledger key. `False` if this run was already recorded.

        The free-compute trap closes here or nowhere. A BrainLabs run costs no platform quota,
        which makes it feel free — and it is not: it is a look at the data, so it consumes
        statistical budget exactly like a remote trial (U-7, I3). §23.1 puts the screen row and
        the ledger row in one transaction for that reason.

        `quota_cost` is `'UNKNOWN'` and `promotion_eligible` is 0, both trigger-enforced on
        INSERT. Not 0 for the cost: a local run's platform cost is genuinely unknown, and a
        stored zero would make the account's quota accounting read as free work that happened.

        A re-run is a **new trial by design** — `(config_hash, window, run_ordinal)` is unique
        and the ordinal increments, so screening the same alpha twice counts twice.
        """
        key = _text(ledger_row_key).strip()
        if not key:
            from .errors import LedgerRequired

            raise LedgerRequired(
                "a local screen needs its attempt-ledger key",
                reason_code="LEDGER_ROW_REQUIRED",
                config_fp6=fp6(_text(result.config_hash)),
            )
        with self._writing() as connection:
            try:
                connection.execute(
                    "INSERT INTO sim_local_screen(screen_id, config_hash, window, run_ordinal,"
                    " hypothesis_version_id, attempt_key, metrics_json, ran_at, simulation_path,"
                    " quota_cost, promotion_eligible, ledger_row_key, sdk_version, reason_code)"
                    " VALUES(?,?,?,?,?,?,?,?,?,?,0,?,?,?)",
                    (
                        _text(result.screen_id), _text(result.config_hash), _text(window),
                        int(run_ordinal), _text(result.hypothesis_version_id),
                        _text(result.attempt_key), _json(result.metrics), _text(result.ran_at),
                        _text(result.simulation_path), _quota(result.quota_cost), key,
                        _optional(result.sdk_version), _optional(result.reason_code),
                    ),
                )
            except sqlite3.IntegrityError as failure:
                _reraise_local_refusal(failure, config_fp6=fp6(_text(result.config_hash)))
                return _replay_or_raise(
                    failure, "the local screen row", run_ordinal=int(run_ordinal)
                )
        return True

    # -- reads ---------------------------------------------------------------
    #
    # Every read returns plain dicts rather than `sqlite3.Row` objects. A `Row` keeps its
    # connection's column description alive and indexes by position as well as name, and the
    # positional half is the door the by-name discipline is trying to close.

    @staticmethod
    def _rows(cursor: sqlite3.Cursor) -> tuple[dict[str, Any], ...]:
        return tuple(dict(row) for row in cursor.fetchall())

    @staticmethod
    def _row(cursor: sqlite3.Cursor) -> dict[str, Any] | None:
        found = cursor.fetchone()
        return None if found is None else dict(found)

    def journal_row(self, idempotency_key: str, attempt_ordinal: int) -> dict[str, Any] | None:
        with self.reading() as connection:
            return self._row(
                connection.execute(
                    "SELECT * FROM sim_submission_journal"
                    " WHERE idempotency_key=? AND attempt_ordinal=?",
                    (_text(idempotency_key), int(attempt_ordinal)),
                )
            )

    def journal_rows_in_state(self, *states: str) -> tuple[dict[str, Any], ...]:
        """Journal rows in any of ``states`` — the query `idx_sim_journal_state` covers.

        Full index, not partial: the state of these rows is the column that changes, and a
        partial index on one state would stop covering a row at the exact moment it moved.
        """
        if not states:
            return ()
        placeholders = ",".join("?" for _ in states)
        with self.reading() as connection:
            return self._rows(
                connection.execute(
                    f"SELECT * FROM sim_submission_journal WHERE state IN ({placeholders})"
                    " ORDER BY created_at, attempt_ordinal",
                    tuple(_text(state) for state in states),
                )
            )

    def open_attempt(self, idempotency_key: str) -> dict[str, Any] | None:
        """§23.4's row lookup: is anything in flight for this key?

        A lookup rather than a state scan, which is the second reason `sim_journal_open` exists.
        """
        with self.reading() as connection:
            return self._row(
                connection.execute(
                    "SELECT * FROM sim_journal_open WHERE idempotency_key=?",
                    (_text(idempotency_key),),
                )
            )

    def open_attempts(self) -> tuple[dict[str, Any], ...]:
        """Every non-terminal attempt. §24 starts here: B7 resumes, it does not restart."""
        with self.reading() as connection:
            return self._rows(
                connection.execute("SELECT * FROM sim_journal_open ORDER BY opened_at")
            )

    def transitions(self, idempotency_key: str) -> tuple[dict[str, Any], ...]:
        with self.reading() as connection:
            return self._rows(
                connection.execute(
                    "SELECT * FROM sim_journal_transition WHERE idempotency_key=?"
                    " ORDER BY transition_id",
                    (_text(idempotency_key),),
                )
            )

    def batch(self, batch_id: str) -> dict[str, Any] | None:
        with self.reading() as connection:
            return self._row(
                connection.execute(
                    "SELECT * FROM sim_batch WHERE batch_id=?", (_text(batch_id),)
                )
            )

    def batch_children(self, batch_id: str) -> tuple[dict[str, Any], ...]:
        with self.reading() as connection:
            return self._rows(
                connection.execute(
                    "SELECT * FROM sim_batch_child WHERE batch_id=? ORDER BY child_index",
                    (_text(batch_id),),
                )
            )

    def batch_child_for_correlation(self, correlation_id: str) -> dict[str, Any] | None:
        """The child a correlation id belongs to — the query `idx_sim_batch_child_correlation`
        covers, and the one reconciliation runs: the id is recomputable from
        `(hypothesis_version_id, config_hash, child_index)`, so an unknown outcome can be traced
        back to the child that caused it without trusting anything the platform echoed.

        A shrunk child appears under every batch id it was submitted under, so the id can match
        several rows. The last one written wins: that is the deepest rung of the ladder, the
        batch whose POST actually created the child. `config_hash` and `config_json` are
        identical across all of them — the shrink moves a child between batches, it never
        rewrites one — so the choice only decides which `batch_id` a caller reads back, and
        `ORDER BY rowid DESC` makes that choice the same on every machine instead of leaving it
        to the query planner.
        """
        with self.reading() as connection:
            return self._row(
                connection.execute(
                    "SELECT * FROM sim_batch_child WHERE correlation_id=?"
                    " ORDER BY rowid DESC LIMIT 1",
                    (_text(correlation_id),),
                )
            )

    def sampled_batches(self, *, limit: int) -> tuple[dict[str, Any], ...]:
        """The most recent ``limit`` batches, for §24 step 11's determinism spot-check.

        Newest first, because a hash function that moved moved *recently* — the rows written
        just before the boot are the ones whose recomputation can still distinguish "the code
        changed" from "this row was always like that". A sample rather than a sweep because
        startup blocks on it and a determinism fault is systematic.
        """
        with self.reading() as connection:
            return self._rows(
                connection.execute(
                    "SELECT * FROM sim_batch ORDER BY created_at DESC, batch_id DESC LIMIT ?",
                    (max(0, int(limit)),),
                )
            )

    def sampled_packets(self, *, limit: int) -> tuple[dict[str, Any], ...]:
        """The most recent ``limit`` evidence packets, for the other half of step 11."""
        with self.reading() as connection:
            return self._rows(
                connection.execute(
                    "SELECT * FROM ev_packet ORDER BY created_at DESC, packet_id DESC LIMIT ?",
                    (max(0, int(limit)),),
                )
            )

    def parent(self, parent_id: str) -> dict[str, Any] | None:
        with self.reading() as connection:
            return self._row(
                connection.execute(
                    "SELECT * FROM sim_parent WHERE parent_id=?", (_text(parent_id),)
                )
            )

    def parents_in_flight(self) -> tuple[dict[str, Any], ...]:
        """Parents the platform has not finished with.

        The bound on how many of these may exist at once is the platform's, not ours: 6 of 8
        (§23.3). Nothing here enforces that — this method reports, and the caller that submits
        is the one that must count.
        """
        placeholders = ",".join("?" for _ in TERMINAL_STATUSES)
        with self.reading() as connection:
            return self._rows(
                connection.execute(
                    f"SELECT * FROM sim_parent WHERE status NOT IN ({placeholders})"
                    " ORDER BY created_at",
                    tuple(TERMINAL_STATUSES),
                )
            )

    def stale_parents(self, *, no_progress_since: str) -> tuple[dict[str, Any], ...]:
        """In-flight parents whose `last_progress_at` is older than ``no_progress_since``.

        The comparison is a string comparison, which is correct for ISO-8601 timestamps in a
        single zone and is the reason B7 stores them that way. Staleness is *reported*, never
        acted on automatically: a parent that has not moved is not a parent that failed, and
        deciding it did is how a running simulation gets abandoned while it still holds quota.

        `last_progress_at IS NULL` counts as stale — a parent registered and never successfully
        polled is exactly the case worth surfacing, and excluding nulls would hide it forever.
        """
        placeholders = ",".join("?" for _ in TERMINAL_STATUSES)
        with self.reading() as connection:
            return self._rows(
                connection.execute(
                    f"SELECT * FROM sim_parent WHERE status NOT IN ({placeholders})"
                    " AND (last_progress_at IS NULL OR last_progress_at < ?)"
                    " ORDER BY last_progress_at",
                    tuple(TERMINAL_STATUSES) + (_text(no_progress_since),),
                )
            )

    def parents_awaiting_fanout(self) -> tuple[dict[str, Any], ...]:
        """Terminal parents whose children are not all fetched (§8.2's `CHILDREN_PENDING`).

        A real state, not an error. §24 resumes here after a crash, and the child fetch resumes
        at :meth:`next_child_index` rather than starting over — which is the whole reason the
        fetches are sequential.
        """
        placeholders = ",".join("?" for _ in TERMINAL_STATUSES)
        with self.reading() as connection:
            return self._rows(
                connection.execute(
                    f"SELECT * FROM sim_parent WHERE status IN ({placeholders})"
                    " AND fanout_state <> 'CHILDREN_FETCHED' ORDER BY terminal_at",
                    tuple(TERMINAL_STATUSES),
                )
            )

    def polls(self, parent_id: str) -> tuple[dict[str, Any], ...]:
        with self.reading() as connection:
            return self._rows(
                connection.execute(
                    "SELECT * FROM sim_parent_poll WHERE parent_id=? ORDER BY poll_ordinal",
                    (_text(parent_id),),
                )
            )

    def next_poll_ordinal(self, parent_id: str) -> int:
        """One past the highest recorded ordinal.

        Read outside any transaction, so two workers can compute the same number. That is
        handled where §22 says it must be: the `(parent_id, poll_ordinal)` primary key makes the
        loser's INSERT fail and :meth:`record_poll` return `False`. A `SELECT`-then-`INSERT`
        guard here would look safer and be a race.
        """
        with self.reading() as connection:
            found = connection.execute(
                "SELECT max(poll_ordinal) FROM sim_parent_poll WHERE parent_id=?",
                (_text(parent_id),),
            ).fetchone()[0]
        return int(found or 0) + 1

    def last_retry_after(self, parent_id: str) -> int | None:
        """The most recent `Retry-After` the platform gave for this parent.

        §21's floor: never poll faster than the last observed value (`2.md:4870`). `None` means
        we have never been given one, which is the caller's cue to use the configured fallback
        and emit `RETRY_AFTER_ABSENT` — not a cue to poll immediately.
        """
        with self.reading() as connection:
            found = connection.execute(
                "SELECT retry_after_seconds FROM sim_parent_poll WHERE parent_id=?"
                " AND retry_after_seconds IS NOT NULL ORDER BY poll_ordinal DESC LIMIT 1",
                (_text(parent_id),),
            ).fetchone()
        return None if found is None else int(found[0])

    def children_for(self, parent_id: str) -> tuple[dict[str, Any], ...]:
        with self.reading() as connection:
            return self._rows(
                connection.execute(
                    "SELECT * FROM sim_child WHERE parent_simulation_id=? ORDER BY child_index",
                    (_text(parent_id),),
                )
            )

    def child(self, child_id: str) -> dict[str, Any] | None:
        with self.reading() as connection:
            return self._row(
                connection.execute(
                    "SELECT * FROM sim_child WHERE child_id=?", (_text(child_id),)
                )
            )

    def child_indexes_for(self, parent_id: str) -> tuple[int, ...]:
        """Which child indexes are already resolved, in order."""
        return tuple(int(row["child_index"]) for row in self.children_for(parent_id))

    def next_child_index(self, parent_id: str, *, child_count: int | None = None) -> int | None:
        """The lowest unresolved child index, or `None` when the fan-out is complete.

        The *lowest gap* rather than "one past the highest", because the fetch is sequential and
        a crash between child 3 and child 4 must resume at 4 — but a crash that somehow left a
        hole at 1 must go back and fill it. Resuming past a gap would leave a child permanently
        unresolved while the parent read as fetched, which is a trial that ran and was never
        counted (I3).

        ``child_count`` comes from the terminal parent's `children[]` length; without it the
        answer is derived from what is stored, which can only ever say "no gaps below the
        highest" and never "all of them are here".
        """
        present = set(self.child_indexes_for(parent_id))
        if child_count is None:
            row = self.parent(parent_id)
            child_count = None if row is None or row["child_count"] is None else int(row["child_count"])
        if child_count is None:
            # No trustworthy count. §8.2 only trusts `children[]` on a terminal parent (U-13), so
            # the honest answer is the first gap in what we hold and nothing about completeness.
            index = 0
            while index in present:
                index += 1
            return index
        for index in range(int(child_count)):
            if index not in present:
                return index
        return None

    def child_claiming_alpha(
        self, *, parent_id: str, alpha_id: str, other_than: str = ""
    ) -> dict[str, Any] | None:
        """The sibling child that already claims ``alpha_id``, or `None` (E-37).

        A read rather than a `UNIQUE(alpha_id)` index, deliberately. A uniqueness constraint here
        would make the second row *unwritable*, and an unwritable child row is an uncounted trial
        (I3) that no operator can repair — the opposite of what E-37 asks for, which is a
        quarantine a human resolves. So the duplicate is detected before anything is written and
        the attempt goes to the quarantine board with both child ids named.

        Scoped to one parent because that is the scope of the claim E-37 is about: `children[]` is
        one response, and two entries in it naming one alpha is that response contradicting
        itself. Across parents the same id is a different question — the platform is entitled to
        answer an identical re-simulation with an alpha it already minted — and refusing it here
        would strand a legitimate result.

        ``other_than`` excludes a child id from the search so a replayed `FETCH_CHILD` does not
        find its own committed row and call itself a duplicate.
        """
        with self.reading() as connection:
            return self._row(
                connection.execute(
                    "SELECT * FROM sim_child WHERE parent_simulation_id=? AND alpha_id=?"
                    " AND child_id<>? ORDER BY child_index LIMIT 1",
                    (_text(parent_id), _text(alpha_id), _text(other_than)),
                )
            )

    def child_for_correlation(self, correlation_id: str) -> dict[str, Any] | None:
        with self.reading() as connection:
            return self._row(
                connection.execute(
                    "SELECT * FROM sim_child WHERE correlation_id=?", (_text(correlation_id),)
                )
            )

    def children_without_packets(self, *, schema_version: int | None = None) -> tuple[dict[str, Any], ...]:
        """§24 step 9's work list: resolved children that have no evidence packet yet.

        Filtered to children that carry an `alpha_id`, because the job this list feeds is
        `FETCH_RECORD_SETS` and §9.7's `fetch(*, alpha_id, ...)` has no input without one. A
        child that failed has no record sets to fetch and never will, so enqueueing one would
        create a job whose only possible ending is a refusal. Its outcome is already in the
        attempt ledger, which is where a failure belongs.

        A `LEFT JOIN` rather than a `NOT IN` so the covering index on `ev_packet(child_id)` is
        usable, and scoped to one `schema_version` for the reason :meth:`packet_for` is: a
        packet built under a different shape does not satisfy this version's requirement.
        """
        version = int(self.schema_version if schema_version is None else schema_version)
        with self.reading() as connection:
            return self._rows(
                connection.execute(
                    "SELECT child.* FROM sim_child AS child"
                    " LEFT JOIN ev_packet AS packet"
                    " ON packet.child_id = child.child_id AND packet.schema_version = ?"
                    " WHERE packet.packet_id IS NULL"
                    " AND child.alpha_id IS NOT NULL AND trim(child.alpha_id) <> ''"
                    " ORDER BY child.parent_simulation_id, child.child_index",
                    (version,),
                )
            )

    def packet_for(self, child_id: str, *, schema_version: int | None = None) -> dict[str, Any] | None:
        """The packet for a child at a schema version (§22's `(child_id, schema_version)`).

        Defaults to this store's version rather than "the latest": §7.3 forbids rewriting a
        stored `packet_hash`, so a shape change means new packets at a new version alongside the
        old ones, and a reader that silently took the newest would compare figures computed under
        two different shapes.
        """
        version = int(self.schema_version if schema_version is None else schema_version)
        with self.reading() as connection:
            return self._row(
                connection.execute(
                    "SELECT * FROM ev_packet WHERE child_id=? AND schema_version=?",
                    (_text(child_id), version),
                )
            )

    def packet(self, packet_id: str) -> dict[str, Any] | None:
        with self.reading() as connection:
            return self._row(
                connection.execute(
                    "SELECT * FROM ev_packet WHERE packet_id=?", (_text(packet_id),)
                )
            )

    def record_sets_for(self, packet_id: str) -> tuple[dict[str, Any], ...]:
        """The packet's record-set rows: name plus availability, never a body.

        Four states stay four states here (F-21). A caller that wants to know whether coverage
        was measurable reads the availability; there is nothing to mistake for data.
        """
        with self.reading() as connection:
            return self._rows(
                connection.execute(
                    "SELECT * FROM ev_record_set WHERE packet_id=? ORDER BY set_name",
                    (_text(packet_id),),
                )
            )

    def availability_for(self, packet_id: str) -> dict[str, str]:
        """`{set_name: availability}` for the packet, for the fast §9.7 check.

        A set with no row is absent from the mapping rather than defaulted to `NOT_FETCHED`: the
        caller decides what an unrecorded set means, and a default here would be this module
        making that decision invisibly for every caller at once.
        """
        return {str(row["set_name"]): str(row["availability"]) for row in self.record_sets_for(packet_id)}

    def missing_for(self, packet_id: str) -> tuple[str, ...]:
        """The packet's `missing_evidence` items as stored rows.

        An empty tuple here is ambiguous between "nothing missing" and "no rows written", which
        is why `ev_packet.missing_evidence_json` is `NOT NULL` and carries the assertion. These
        rows are the queryable projection of it, not the authority.
        """
        with self.reading() as connection:
            return tuple(
                str(row["item"])
                for row in self._rows(
                    connection.execute(
                        "SELECT item FROM ev_packet_missing WHERE packet_id=? ORDER BY item",
                        (_text(packet_id),),
                    )
                )
            )

    def quarantine(self, idempotency_key: str) -> dict[str, Any] | None:
        with self.reading() as connection:
            return self._row(
                connection.execute(
                    "SELECT * FROM sim_unknown_state WHERE idempotency_key=?",
                    (_text(idempotency_key),),
                )
            )

    def open_quarantines(self) -> tuple[dict[str, Any], ...]:
        """Every unresolved UNKNOWN, oldest first.

        There is no expiry in this query and none in the schema. §20's rule is that an UNKNOWN is
        cleared by a definitive platform read or by a named human, and a time-based sweep would
        be a third clearer — the one that releases a reservation for a submission that did in
        fact land, producing a duplicate alpha that can never be deleted (§20.1).
        """
        with self.reading() as connection:
            return self._rows(
                connection.execute(
                    "SELECT * FROM sim_unknown_state WHERE state='OPEN' ORDER BY opened_at"
                )
            )

    def quarantines_holding_resources(self) -> tuple[dict[str, Any], ...]:
        """Quarantines still holding a reservation — what an operator needs to see to know what
        the held quota is actually costing."""
        with self.reading() as connection:
            return self._rows(
                connection.execute(
                    "SELECT * FROM sim_unknown_state WHERE resources_held=1 ORDER BY opened_at"
                )
            )

    def reconciliation_attempts(self, idempotency_key: str) -> tuple[dict[str, Any], ...]:
        """Every attempt to resolve one UNKNOWN, in order.

        Kept in full rather than collapsed to a counter, because §24's twelve steps are auditable
        only if each inconclusive attempt left a row: "we looked four times and never got a
        definitive answer" is a different fact from "we never looked", and the second one is what
        a bare `attempt_count` of 0 cannot distinguish from a lost update.
        """
        with self.reading() as connection:
            return self._rows(
                connection.execute(
                    "SELECT * FROM sim_reconciliation_attempt WHERE idempotency_key=?"
                    " ORDER BY attempt_id",
                    (_text(idempotency_key),),
                )
            )

    def shrink_events(self, batch_id: str) -> tuple[dict[str, Any], ...]:
        """One batch's descent down the ladder, in ladder order.

        Ascending `ladder_index` is descending size — the ladder is written largest-first — so
        this reads as 10 → 5 → 2 → 1, which is the order an operator reconstructing a resource
        failure wants it in.
        """
        with self.reading() as connection:
            return self._rows(
                connection.execute(
                    "SELECT * FROM sim_shrink_event WHERE batch_id=? ORDER BY ladder_index",
                    (_text(batch_id),),
                )
            )

    def reclassified_shrinks(self) -> tuple[dict[str, Any], ...]:
        """Shrinks that hit the floor (§8.4's `Reclassify`).

        A size-1 batch the platform still called a resource problem. Reported separately because
        it is a finding about our classifier rather than about the platform, and the reclassified
        rows are the evidence for whichever `RESOURCE` phrase match turned out to be wrong.
        """
        with self.reading() as connection:
            return self._rows(
                connection.execute(
                    "SELECT * FROM sim_shrink_event WHERE reclassified=1 ORDER BY occurred_at"
                )
            )

    def local_screens(self, *, config_hash: str, window: str) -> tuple[dict[str, Any], ...]:
        with self.reading() as connection:
            return self._rows(
                connection.execute(
                    "SELECT * FROM sim_local_screen WHERE config_hash=? AND window=?"
                    " ORDER BY run_ordinal",
                    (_text(config_hash), _text(window)),
                )
            )

    def next_run_ordinal(self, *, config_hash: str, window: str) -> int:
        """One past the highest recorded run for this `(config_hash, window)`.

        A local screen is deliberately **not** idempotent (§22): each run is a trial and consumes
        statistical budget (U-7, I3), so a repeat gets a new ordinal instead of being deduplicated
        into the first one. Deduplicating them would make the multiple-comparison denominator too
        small, which flatters every significance figure computed from it.
        """
        with self.reading() as connection:
            found = connection.execute(
                "SELECT max(run_ordinal) FROM sim_local_screen WHERE config_hash=? AND window=?",
                (_text(config_hash), _text(window)),
            ).fetchone()[0]
        return int(found or 0) + 1

    def local_trial_count(self) -> int:
        """Every local screen ever run. The number B5's correction has to include."""
        with self.reading() as connection:
            return int(
                connection.execute("SELECT count(*) FROM sim_local_screen").fetchone()[0]
            )

    def journal_rows_for_hypothesis(
        self, hypothesis_version_id: str
    ) -> tuple[dict[str, Any], ...]:
        """Every attempt ever made for one hypothesis version, oldest first.

        The read model's unit of "campaign" is the hypothesis version, because that is the
        identity the journal, the batch table and B5's budget all agree on -- a `batch_id`
        changes when the packer shrinks a batch, and a `parent_id` does not exist until the
        POST lands, so neither can name a campaign that has not been submitted yet.
        """
        with self.reading() as connection:
            return self._rows(
                connection.execute(
                    "SELECT * FROM sim_submission_journal WHERE hypothesis_version_id=?"
                    " ORDER BY created_at, attempt_ordinal",
                    (_text(hypothesis_version_id),),
                )
            )

    def batches_for_hypothesis(
        self, hypothesis_version_id: str
    ) -> tuple[dict[str, Any], ...]:
        """Every batch packed for one hypothesis version, including unsubmitted ones."""
        with self.reading() as connection:
            return self._rows(
                connection.execute(
                    "SELECT * FROM sim_batch WHERE hypothesis_version_id=?"
                    " ORDER BY created_at, batch_id",
                    (_text(hypothesis_version_id),),
                )
            )

    def parents_for_batch(self, batch_id: str) -> tuple[dict[str, Any], ...]:
        with self.reading() as connection:
            return self._rows(
                connection.execute(
                    "SELECT * FROM sim_parent WHERE batch_id=? ORDER BY created_at",
                    (_text(batch_id),),
                )
            )

    def local_screens_for_hypothesis(
        self, hypothesis_version_id: str
    ) -> tuple[dict[str, Any], ...]:
        """Every local screening run for one hypothesis version, oldest first.

        Read by the campaign read model so a hypothesis screened locally and never submitted is
        still a campaign with trials in it. A campaign assembled from `sim_batch` alone would
        report zero looks at the data for exactly the work §7 row 14 exists to make countable.
        """
        with self.reading() as connection:
            return self._rows(
                connection.execute(
                    "SELECT * FROM sim_local_screen WHERE hypothesis_version_id=?"
                    " ORDER BY ran_at, run_ordinal",
                    (_text(hypothesis_version_id),),
                )
            )

    def counts(self) -> dict[str, int]:
        """Row counts per table, for `doctor`-style output and the §40.1 check.

        Built from `REQUIRED_TABLES + SUPPORT_TABLES` rather than from `sqlite_master`, so a table
        this module believes in but never created shows up as a `SchemaIncomplete` from
        :meth:`verify_schema` instead of as a silently absent key here.
        """
        counts: dict[str, int] = {}
        with self.reading() as connection:
            for table in REQUIRED_TABLES + SUPPORT_TABLES:
                counts[table] = int(
                    connection.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                )
        return counts









