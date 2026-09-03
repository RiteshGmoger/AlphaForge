"""B8's durable state: §7's nineteen tables, §7.2's guards, §23's eight atomic boundaries.

One module rather than eleven per-package stores, and one class rather than a store per
aggregate. The reason is §23.1: five of the eight atomic boundaries span two tables owned by
two different packages — a Judge decision and its journal row, an approval and its audit row,
a post-submission transition and its event row. A store per package would put a transaction
boundary between the halves of a unit of work that the spec says must be one, and the
resulting partial write is what §23.1 calls "a specific lie": eight seat outcomes reads as one
seat having no objection, and a ladder report missing a step reads as a step that passed.

Four rules shape the file, each named for the failure it prevents.

**One public write method per §23.1 unit of work, and the transaction boundary lives here.**
:meth:`B8Store._writing` is private. §23.2 forbids a model call, a network call, a Sentinel
measurement or a sleep inside an open transaction, and the way to make that structural rather
than advisory is to keep `BEGIN IMMEDIATE` inside a module where no provider and no HTTP client
is importable. A store that handed callers a bare `writing()` would let the next author wrap
nine model calls in it, and that author would be right to think it looked atomic.

**Immutability is the database's job.** §7.2 says it in one line — "Application checks are
removed by refactors. Triggers survive them." :data:`SPEC_TRIGGERS` names §40.1's fifteen and
:data:`REQUIRED_TRIGGERS` names every leg actually installed, which is longer because SQLite
takes one event per trigger: a guard written "append-only" in prose is a pair here.

**Every conditional UPDATE checks `rowcount`.** §23.3 writes this down because B4 does not do
it (D-1) and copy-paste is how that defect spreads. :func:`_guard` is the only way a guarded
UPDATE is checked in this file, so a new one either calls it or is visibly missing it.

**Nothing here reads a clock.** Every timestamp is a caller argument, so a run can be replayed
and a monotonicity violation refused rather than papered over by whatever `now()` returned.

Three tables beyond §7.1's nineteen are declared in :data:`SUPPORT_TABLES` and recorded in
`docs/backend/B8_RESULTS.md`: `b8_schema_version` is the migration marker, `b8_event_outbox`
is where §23.1's boundaries 7 and 8 put the companion row they require — this repository has
an `EventEnvelope` contract but no event table, so without it those two boundaries have
nothing to be atomic *with* — and `sec_backoff` is the one lock §23.5 asks for: "the
process-global backoff is held in a database row, not in memory, because 'process-global'
across multiple worker processes is only achievable through shared storage."
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from enum import Enum
from pathlib import Path
from typing import Any, Iterable, Iterator, Mapping, Sequence

from .b8_errors import (
    B8Error,
    CapExceeded,
    ForeignKeysDisabled,
    ImmutableRow,
    LostCompareAndSwap,
    SchemaIncomplete,
    StoreRefused,
)
from .b8_hash import canonical_json, digest, normalise_float
from .gates.contracts import GATE_ORDER, GateVerdict, LadderVerdict, WeightVerdict
from .gates.not_evaluated import is_not_evaluated
from .judges.severity import SEVERITY_RANK, Severity, ThresholdSource
from .sweep.limits import (
    CANDIDATES_PER_VERSION,
    CAP_CITATION,
    ROUNDS_WITHOUT_REAUTH,
    VARIANTS_PER_ROUND,
)
from .worldquant.capability_profile import POST_SUBMISSION_STATES

__all__ = [
    "AGGREGATE_TYPES",
    "AI_OUTCOMES",
    "APPROVAL_FIELDS",
    "APPROVAL_KINDS",
    "B8Store",
    "COOLDOWN_REASONS",
    "COUNCIL_STATES",
    "DECISION_STATES",
    "EXTRA_TRIGGERS",
    "KEY_HEALTH",
    "LIFECYCLE_STATES",
    "LIFECYCLE_TRANSITIONS",
    "MIGRATIONS",
    "PROJECTION_STATES",
    "QUORUM_STATES",
    "REQUIRED_INDEXES",
    "REQUIRED_TABLES",
    "REQUIRED_TRIGGERS",
    "SCHEMA_VERSION",
    "SEAT_STATUSES",
    "SEAT_TIERS",
    "SECURITY_EVENT_TYPES",
    "SPEC_TRIGGERS",
    "STORED_GATE_VERDICTS",
    "STORED_LADDER_VERDICTS",
    "SUPPORT_TABLES",
    "UNKNOWN_LIFECYCLE",
    "approval_hash",
]

#: Bump only with an additive, nullable migration (§4.3). Never backfill: a `NULL` in a B8
#: column means "this row predates B8", and a backfilled value would assert that something was
#: observed when nothing was. Never recompute a stored `evidence_packet_hash` — §7.2 gives that
#: its own trigger because recomputing it invalidates every approval that cited the old one
#: while looking like a repair.
SCHEMA_VERSION = 1

# ---------------------------------------------------------------------------
# The closed vocabularies. Every one of these becomes a SQL `CHECK`, generated from the
# Python name rather than retyped, so a `CHECK` cannot fall behind the enum it constrains.
# ---------------------------------------------------------------------------

#: §8.1. `ABORTED` is terminal and **not** a verdict: an aborted council produces nothing, and
#: the gate that needed it reports `NOT_EVALUATED` rather than `INCOMPLETE_EVIDENCE`.
COUNCIL_STATES: tuple[str, ...] = ("DISPATCHED", "COLLECTED", "ASSEMBLED", "ABORTED")

#: §6.2's three. There is no `APPROVED` and no score, because the council does not approve.
QUORUM_STATES: tuple[str, ...] = ("INCOMPLETE_EVIDENCE", "DISAGREEMENT", "ADVISORY_CLEAR")

#: §6.1. `FAILED` and `TIMEOUT` are *outcomes*, stored as rows — §5.1's "a missing seat is a
#: `SeatOutcome`, never an absence" is what stops eight rows reading as one silent seat.
SEAT_STATUSES: tuple[str, ...] = ("COMPLETED", "FAILED", "TIMEOUT", "SKIPPED_DISABLED")

SEAT_TIERS: tuple[str, ...] = ("C", "D", "S", "LOCAL")

#: The five gate names, read off B8's own `GATE_ORDER` rather than spelled again.
GATE_NAMES: tuple[str, ...] = tuple(gate.value for gate in GATE_ORDER)

#: What a `gt_gate_eval.verdict` column may hold. `NOT_EVALUATED` is a *stored string* here and
#: deliberately **not** a `GateVerdict` member in Python (§6.3, R-1): in a row it must be
#: readable, and in code it must be a type that refuses `bool()` and refuses to equal `PASS`.
#: The column is the one place the third state is spelled like the others, and the
#: `CHECK` two definitions below is what stops it being stored without a reason.
STORED_GATE_VERDICTS: tuple[str, ...] = tuple(
    member.value for member in GateVerdict
) + ("NOT_EVALUATED",)

#: The same split for a ladder step. `CONDITION_INACTIVE` is not a pass and is stored as
#: itself, so a count of passing steps cannot pick it up.
STORED_LADDER_VERDICTS: tuple[str, ...] = tuple(
    member.value for member in LadderVerdict
) + ("NOT_EVALUATED",)

#: §6.3's three bands, from B2's enum. `UNKNOWN` is included because an unmeasured weight is
#: not a passing weight (N-24) — the divergence from §6.3's three-value `Literal` is recorded
#: in `B8_RESULTS.md`.
WEIGHT_BANDS: tuple[str, ...] = tuple(member.value for member in WeightVerdict)

#: §8.3. No edge back to undecided: a decision is a fact that happened.
DECISION_STATES: tuple[str, ...] = ("DECIDED", "ACTED", "SUPERSEDED")

#: §6.4's five levels, read off :class:`core.judges.severity.Severity`.
SEVERITY_LEVELS: tuple[str, ...] = tuple(member.value for member in Severity)

#: §6.4's `threshold_source`. Most of B8's thresholds are guesses (§27) and a finding fired by
#: an `UNMEASURED` one has to say so, or the first week of operation is spent chasing
#: thresholds instead of problems.
THRESHOLD_SOURCES: tuple[str, ...] = tuple(member.value for member in ThresholdSource)

#: §6.8. `HEALTHY` is not a default: a key with no recorded observation is not healthy, so the
#: column has no `DEFAULT` and the caller states what it saw.
KEY_HEALTH: tuple[str, ...] = ("HEALTHY", "COOLDOWN", "DISABLED")

#: §6.8's `cooldown_reason`, closed on purpose. A response body must never reach this column —
#: a `403` body from a gateway is exactly the kind of text that carries a key fragment or an
#: account identifier, and a free-text column is how it gets stored forever.
#:
#: `HTTP402` is the one member §6.8 does not list. It is here because a gateway answering
#: `402 Budget pool quota has been exhausted` is a fact about the credential that this ledger
#: had no word for, so it was recorded as nothing at all and re-presented on the next request;
#: and because the alternative of spending `HTTP429` on it would have written a reason that is
#: not what happened. Order matches `security.contracts.CooldownReason` exactly — an import-time
#: guard in that module raises when the two drift. Recorded in `docs/backend/B8_RESULTS.md`.
COOLDOWN_REASONS: tuple[str, ...] = (
    "HTTP401", "HTTP402", "HTTP403", "HTTP429", "HTTP5XX", "TIMEOUT", "MANUAL",
)

#: The three security events that are their own record, and the only ones
#: :meth:`B8Store.record_security_event` will write.
#:
#: `_emit` is private because §23.1's boundaries 7 and 8 require an event and the state change it
#: describes to commit together, and a public `emit()` would let a caller announce an approval the
#: approval table never got. These three have no state change to be atomic *with*: §7.1 has no leak
#: table and no exhaustion table, so for them the event **is** the row. An allow-list rather than a
#: general door, because the moment this method accepts `COUNCIL_COMPLETED` it has reintroduced
#: exactly what keeping `_emit` private prevents.
SECURITY_EVENT_TYPES: tuple[str, ...] = (
    "ENDPOINT_EXHAUSTED", "PROVIDER_UNAVAILABLE", "LEAK_GUARD_TRIGGERED",
)

#: §8.6. Every AI tool call is recorded and so is every denial, including denials of tools that
#: do not exist — an attempt to call an unknown tool is itself signal (§5.9).
AI_OUTCOMES: tuple[str, ...] = ("ALLOWED", "DENIED")

#: §5.10. `STALE` and `UNKNOWN` are distinct facts and both reach the UI as themselves. Neither
#: is ever rendered as a zero or an empty state that looks like "nothing to report".
PROJECTION_STATES: tuple[str, ...] = ("FRESH", "STALE", "UNKNOWN")

#: The aggregates B8's own writers emit events for. Documentation, and the answer to "what does
#: a projection subscribe to" — deliberately **not** a `CHECK` and not an allow-list.
#:
#: An event's `aggregate_type` is the routing key a projection reads, so two spellings of the
#: same aggregate silently split one stream into two: a reader following `candidate` would never
#: see the rows written under `CANDIDATE`, and neither side raises. Membership is therefore not
#: what is validated — :meth:`B8Store._pending_event` validates the *shape*, lowercase
#: `snake_case`, which is what actually catches the mistake. A closed list would also refuse the
#: first aggregate a B9 introduces, and B8's job is to be extended rather than to be the last
#: word.
AGGREGATE_TYPES: tuple[str, ...] = (
    "ai_session", "alpha", "candidate", "checklist", "credential_key", "decision",
    "hypothesis_version", "sentinel_target", "submission_day",
)

#: §6.5's seven fields, named once. The approval hash is over exactly these, in this order, and
#: :meth:`B8Store.bind_approval` refuses a blank in any of them — §6.5's "there is no partial
#: approval" is a `NOT NULL` plus a blank check per column rather than a docstring.
APPROVAL_FIELDS: tuple[str, ...] = (
    "user_identity", "candidate_id", "expression_hash", "configuration_hash",
    "rule_version", "evidence_packet_hash", "approved_at",
)

#: §7.2: "a withdrawn approval is a new row, not an erasure". So withdrawal is a `kind`, not a
#: column anyone updates, and `sb_approval` has no mutable column at all.
APPROVAL_KINDS: tuple[str, ...] = ("APPROVAL", "WITHDRAWAL")

#: B1's transcription of the platform's post-submission states, plus the one B8 adds.
#:
#: §8.4 draws the third rung as `PROD_DATE_SET` and B1 transcribes it as `PRODUCTION`. B1 wins:
#: it is the transcription of the platform's own vocabulary and five other parts read it. The
#: divergence is recorded in `B8_RESULTS.md` so a reader of §8.4 can find the mapping.
UNKNOWN_LIFECYCLE = "UNKNOWN"
LIFECYCLE_STATES: tuple[str, ...] = (UNKNOWN_LIFECYCLE,) + tuple(POST_SUBMISSION_STATES)

#: §8.4's legal edges. Two properties are deliberate and both are enforced in SQL below.
#:
#: `UNKNOWN` reaches every state, because the first observation of an alpha can find it
#: anywhere — B8 may start watching an alpha that has been live for a month.
#:
#: **Nothing reaches `UNKNOWN`.** Once a state has been observed, forgetting it is not an
#: observation. §8.4's rule is that a state is entered on observed evidence and "time passing is
#: not an observation"; an edge back to `UNKNOWN` would let a failed read erase a known fact,
#: which is the exact substitution of ignorance for knowledge §0.2 refuses.
LIFECYCLE_TRANSITIONS: Mapping[str, tuple[str, ...]] = {
    UNKNOWN_LIFECYCLE: tuple(POST_SUBMISSION_STATES),
    "SUBMITTED": ("OS_TESTING",),
    "OS_TESTING": ("PRODUCTION",),
    "PRODUCTION": ("ACTIVE",),
    "ACTIVE": ("DECOMMISSIONED",),
    "DECOMMISSIONED": ("REINSTATED",),
    "REINSTATED": ("ACTIVE",),
}

# ---------------------------------------------------------------------------
# What the schema must contain. §40.1 counts exactly these.
# ---------------------------------------------------------------------------

#: §7.1's nineteen, in the spec's own order so a reviewer can read down both columns at once.
REQUIRED_TABLES: tuple[str, ...] = (
    "cn_council_result", "cn_seat_outcome", "gt_gate_eval", "gt_ladder_report",
    "gt_ladder_step", "jd_decision_journal", "sw_sweep_round", "sw_sweep_variant",
    "st_pyramid_score", "st_submission_day", "sb_approval", "sb_tag_checklist",
    "tr_post_submission", "sn_finding", "sn_baseline", "ai_tool_call",
    "ai_context_packet", "rm_projection_state", "sec_key_usage",
)

#: Three tables §7.1 does not name, kept separate so §40.1's count of nineteen stays true.
#:
#: `b8_schema_version` is the migration marker. `b8_event_outbox` is the companion row
#: §23.1's boundaries 7 and 8 require: "an `Approval` **and** its audit row", "a post-submission
#: transition **and** its event row". This repository has an `EventEnvelope` contract
#: (`core/contracts/events.py`) and no table to put one in, so those two boundaries would have
#: had nothing to be atomic with. `sec_backoff` holds §23.5's one lock, for the reason §23.5
#: gives: a memory-local backoff with eight workers is eight independent backoffs, which is the
#: lockstep it exists to prevent. All three are recorded in `B8_RESULTS.md`.
SUPPORT_TABLES: tuple[str, ...] = ("b8_schema_version", "b8_event_outbox", "sec_backoff")

#: §40.1's fifteen, spelled exactly as that block's `required_triggers` set spells them. §7.2's
#: table has a sixteenth row, `trg_sec_key_usage_no_key_column`, which that same row says is
#: "enforced by schema: the column does not exist" — so it is not a trigger and
#: :meth:`B8Store.secret_columns` is what checks it instead.
SPEC_TRIGGERS: tuple[str, ...] = (
    "trg_council_result_immutable", "trg_council_result_nodelete",
    "trg_seat_outcome_immutable", "trg_gate_eval_nodelete",
    "trg_ladder_report_immutable", "trg_ladder_step_immutable",
    "trg_decision_decided_immutable", "trg_decision_nodelete",
    "trg_approval_immutable", "trg_approval_nodelete",
    "trg_post_submission_append_only", "trg_ai_tool_call_nodelete",
    "trg_sweep_cap_variants", "trg_sweep_cap_candidates",
    "trg_packet_hash_frozen",
)

#: The DELETE legs of §7.2's append-only guards. SQLite takes one event per trigger, so a guard
#: written "append-only" in prose is two triggers here.
_SPEC_DELETE_LEGS: tuple[str, ...] = (
    "trg_seat_outcome_immutable_delete", "trg_ladder_report_immutable_delete",
    "trg_ladder_step_immutable_delete", "trg_post_submission_append_only_delete",
)

#: The remaining `trg_packet_hash_frozen` legs — one per table that stores a packet hash.
#:
#: §7.2 writes this guard as applying "anywhere", and every one of these tables is *already*
#: covered by a whole-row immutability trigger, so on today's schema these legs are redundant.
#: They are installed anyway, and that is the point: §7.2's reason for the guard is that a
#: stored packet hash is the anchor for every approval and every seat verdict, and the realistic
#: way it gets recomputed is a future change that relaxes one whole-row trigger to permit "just
#: one harmless column". A named, single-purpose guard per table survives that change; a general
#: one does not.
_PACKET_HASH_LEGS: tuple[str, ...] = (
    "trg_packet_hash_frozen_gate_eval", "trg_packet_hash_frozen_approval",
    "trg_packet_hash_frozen_council", "trg_packet_hash_frozen_seat",
)

#: Guards §7.2 does not name, for tables §7.1 nevertheless marks immutable or append-only. Each
#: closes a direct UPDATE/DELETE path that no application check can, which is §7.2's own stated
#: reason for preferring triggers. Additive; recorded in `B8_RESULTS.md`.
EXTRA_TRIGGERS: tuple[str, ...] = (
    "trg_gate_eval_immutable",
    "trg_sweep_round_immutable", "trg_sweep_round_nodelete",
    "trg_sweep_variant_immutable", "trg_sweep_variant_nodelete",
    "trg_pyramid_score_immutable", "trg_pyramid_score_nodelete",
    "trg_submission_day_rule_frozen",
    "trg_tag_checklist_complete_immutable", "trg_tag_checklist_nodelete",
    "trg_finding_immutable", "trg_finding_nodelete",
    "trg_baseline_immutable", "trg_baseline_nodelete",
    "trg_ai_tool_call_immutable",
    "trg_context_packet_immutable", "trg_context_packet_nodelete",
    "trg_event_outbox_immutable", "trg_event_outbox_nodelete",
    "trg_post_submission_legal_edge",
    "trg_projection_no_backward",
)

#: Every leg actually installed. :meth:`B8Store.verify_schema` refuses to start without all of
#: them: a missing trigger means immutability was enforced by a comment.
REQUIRED_TRIGGERS: tuple[str, ...] = (
    SPEC_TRIGGERS + _SPEC_DELETE_LEGS + _PACKET_HASH_LEGS + EXTRA_TRIGGERS
)

#: §7.3's index list, expanded to the columns B8 actually queries on. **Every one is plain.**
#: A partial index silently stops covering a row when that row's state string changes and the
#: query that depended on it quietly changes plan — which is B4's
#: `idx_jobs_lease ... WHERE state='LEASED'` defect (D-4). Full indexes cost a little space and
#: remove a class of bug that leaves no trace.
REQUIRED_INDEXES: tuple[str, ...] = (
    "idx_cn_council_candidate", "idx_gt_gate_eval_candidate", "idx_gt_ladder_candidate",
    "idx_jd_decision_target", "idx_sw_round_hypothesis", "idx_sw_variant_hypothesis",
    "idx_st_pyramid_candidate", "idx_sb_approval_candidate", "idx_tr_post_submission_alpha",
    "idx_sn_finding_severity", "idx_sn_baseline_target", "idx_ai_tool_call_session",
    "idx_rm_projection_aggregate", "idx_b8_event_aggregate",
)


# ---------------------------------------------------------------------------
# SQL generation helpers. Every closed vocabulary above becomes a `CHECK` through
# `_in_list`, so the constraint and the enum are one definition.
# ---------------------------------------------------------------------------

def _in_list(values: Iterable[str]) -> str:
    """A SQL `IN` list from Python names, so a `CHECK` cannot fall behind an enum."""
    return ", ".join("'" + str(value).replace("'", "''") + "'" for value in values)


#: The whitespace SQLite's one-argument `trim()` does **not** remove. `trim(X) = ''` is false for
#: a tab, a newline or a non-breaking space, and B6's adversarial pass used exactly that to store
#: a rejection whose reason was `"\t"`. Here the same gap would name a tab as the human who
#: approved a submission, or record a denial whose reason was a newline. `trim(X, Y)` strips every
#: character in `Y`, so the set is spelled out: space, tab, LF, VT, FF, CR, U+00A0. Not the whole
#: of Unicode whitespace — SQLite cannot express that without an extension — but the set a human
#: can type or a template can substitute by accident.
_WHITESPACE_CHARS = "char(32,9,10,11,12,13,160)"


def _is_blank(column: str) -> str:
    """SQL for "``column`` is NULL or holds nothing but whitespace"."""
    return f"({column} IS NULL OR trim({column}, {_WHITESPACE_CHARS}) = '')"


def _present(column: str) -> str:
    """SQL for "``column`` holds something a human wrote"."""
    return f"NOT {_is_blank(column)}"

#: Names a machine would plausibly write into a field that has to name a person. Read from B7's
#: store rather than retyped: invariant I4 says the human authors the hypothesis and clicks
#: submit, and B8's `sb_approval.user_identity` is the most consequential instance of that field
#: anywhere in the system. Two lists would drift, and the drift would show up as an approval
#: signed by `"assistant"` that B7 would have refused.
from .simulation.sim_store import SYSTEM_ACTORS  # noqa: E402  (placed with its rationale)


def _not_a_machine(column: str) -> str:
    """SQL for "``column`` is not one of the names automation writes into a human field".

    Matched case-insensitively and after trimming, so ``" Bot "`` does not slip through.
    """
    return f"lower(trim({column}, {_WHITESPACE_CHARS})) NOT IN ({_in_list(SYSTEM_ACTORS)})"


def _hash_column(column: str) -> str:
    """SQL for "``column`` looks like §7's stored hash form".

    Cheap and worth having: a bare 64-hex digest stored where a prefixed one belongs compares
    unequal to every prefixed copy of the same bytes, and the mismatch reads as tampering
    rather than as a formatting slip. `core.b8_hash.strip_prefix` handles the read side; this
    handles the write side.
    """
    return f"({column} LIKE 'sha256:%' AND length({column}) = 71)"


def _optional_hash(column: str) -> str:
    """:func:`_hash_column` for a nullable column: absent is fine, malformed is not.

    Separate from :func:`_hash_column` because ``NULL OR (...)`` is easy to write inside out,
    and a `CHECK` that is accidentally false for `NULL` rejects every legitimate row in a
    nullable column — which is the kind of failure that gets "fixed" by dropping the check.
    """
    return f"({column} IS NULL OR {_hash_column(column)})"


#: Machine-readable prefixes on every `RAISE(ABORT, ...)` message in this module.
#:
#: SQLite reports a trigger abort, a `CHECK` refusal, a foreign-key miss and a duplicate row as
#: the same exception class with different prose. Reading that prose is unavoidable; guessing at
#: it is not. So every trigger this module creates announces its category, and
#: :func:`_refusal_for` maps the category to a typed error instead of pattern-matching English
#: that a later edit will rephrase.
_MARK_IMMUTABLE = "IMMUTABLE:"
_MARK_ILLEGAL_EDGE = "ILLEGAL_EDGE:"
_MARK_CAP = "CAP_EXCEEDED:"


def _append_only(name: str, table: str, *, reason: str) -> str:
    """An insert-only table's two guards. SQLite takes one event per trigger."""
    return (
        f"CREATE TRIGGER IF NOT EXISTS {name} BEFORE UPDATE ON {table}\n"
        f"BEGIN SELECT RAISE(ABORT, '{_MARK_IMMUTABLE} {reason}'); END;\n"
        f"CREATE TRIGGER IF NOT EXISTS {name}_delete BEFORE DELETE ON {table}\n"
        f"BEGIN SELECT RAISE(ABORT, '{_MARK_IMMUTABLE} {reason}'); END;\n"
    )


def _no_update(name: str, table: str, *, reason: str) -> str:
    """A single UPDATE guard, for a table whose DELETE leg is named separately."""
    return (
        f"CREATE TRIGGER IF NOT EXISTS {name} BEFORE UPDATE ON {table}\n"
        f"BEGIN SELECT RAISE(ABORT, '{_MARK_IMMUTABLE} {reason}'); END;\n"
    )


def _no_delete(name: str, table: str, *, reason: str) -> str:
    return (
        f"CREATE TRIGGER IF NOT EXISTS {name} BEFORE DELETE ON {table}\n"
        f"BEGIN SELECT RAISE(ABORT, '{_MARK_IMMUTABLE} {reason}'); END;\n"
    )

_VERSION_TABLE = """
CREATE TABLE IF NOT EXISTS b8_schema_version(
    version INTEGER NOT NULL,
    applied_at TEXT
);
"""

# ---------------------------------------------------------------------------
# The council (§7.1 rows 1-2, §6.1, §6.2, §8.1). Immutable: a council run is what nine seats
# said at one moment, and editing it afterwards rewrites the disagreement signal §22 calls
# "the one thing worth seeing".
# ---------------------------------------------------------------------------

_COUNCIL_TABLES = f"""
CREATE TABLE IF NOT EXISTS cn_council_result(
    result_id TEXT PRIMARY KEY,
    candidate_id TEXT NOT NULL,
    hypothesis_version_id TEXT,
    packet_hash TEXT NOT NULL CHECK{_hash_column('packet_hash')},
    input_hash TEXT NOT NULL CHECK{_hash_column('input_hash')},
    state TEXT NOT NULL CHECK(state IN ({_in_list(COUNCIL_STATES)})),
    quorum TEXT CHECK(quorum IS NULL OR quorum IN ({_in_list(QUORUM_STATES)})),
    disagreement_json TEXT NOT NULL,
    result_hash TEXT NOT NULL UNIQUE CHECK{_hash_column('result_hash')},
    created_at TEXT NOT NULL,
    -- §8.1: `ABORTED` is terminal and not a verdict. An aborted council produces no quorum, and
    -- an assembled one always has one; a row with neither would let a reader infer
    -- `INCOMPLETE_EVIDENCE` from an absence, which is the one reading §8.1 forbids.
    CHECK((state = 'ASSEMBLED') = (quorum IS NOT NULL))
);
CREATE TABLE IF NOT EXISTS cn_seat_outcome(
    result_id TEXT NOT NULL REFERENCES cn_council_result(result_id),
    seat_name TEXT NOT NULL,
    seat_ordinal INTEGER NOT NULL CHECK(seat_ordinal BETWEEN 1 AND 9),
    tier TEXT NOT NULL CHECK(tier IN ({_in_list(SEAT_TIERS)})),
    binding INTEGER NOT NULL CHECK(binding IN (0, 1)),
    status TEXT NOT NULL CHECK(status IN ({_in_list(SEAT_STATUSES)})),
    verdict TEXT,
    packet_hash TEXT NOT NULL CHECK{_hash_column('packet_hash')},
    model_link TEXT,
    reason TEXT,
    PRIMARY KEY(result_id, seat_name),
    UNIQUE(result_id, seat_ordinal),
    -- §6.1: an outcome cannot be simultaneously complete and empty, and a non-completed seat
    -- has to say why or its silence is indistinguishable from agreement.
    CHECK((status = 'COMPLETED') = (verdict IS NOT NULL)),
    CHECK(status = 'COMPLETED' OR {_present('reason')}),
    -- Invariant I1, in the database. A binding seat that named an answering model is a model
    -- holding a veto, and no arrangement of application code can produce one here.
    CHECK(binding = 0 OR model_link IS NULL)
);
"""

# ---------------------------------------------------------------------------
# The gates and the ladder (§7.1 rows 3-5, §5.3, §5.4, §6.3, §22).
# ---------------------------------------------------------------------------

_GATE_TABLES = f"""
CREATE TABLE IF NOT EXISTS gt_gate_eval(
    eval_id INTEGER PRIMARY KEY AUTOINCREMENT,
    candidate_id TEXT NOT NULL,
    gate TEXT NOT NULL CHECK(gate IN ({_in_list(GATE_NAMES)})),
    verdict TEXT NOT NULL CHECK(verdict IN ({_in_list(STORED_GATE_VERDICTS)})),
    not_evaluated_reason TEXT,
    prerequisite TEXT,
    reasons_json TEXT NOT NULL,
    trial_count INTEGER NOT NULL CHECK(trial_count >= 0),
    packet_hash TEXT NOT NULL CHECK{_hash_column('packet_hash')},
    input_hash TEXT NOT NULL CHECK{_hash_column('input_hash')},
    preregistration_id TEXT NOT NULL,
    decided_at TEXT NOT NULL,
    -- §22: `(candidate_id, gate, input_hash)` is what makes "why did this pass in March"
    -- answerable. Two workers evaluating one gate collapse here (§23.4) instead of racing.
    UNIQUE(candidate_id, gate, input_hash),
    -- §5.3's most dangerous line, in the schema. A stored `NOT_EVALUATED` with no reason is
    -- indistinguishable from a stored pass to anyone reading a list, and this is the constraint
    -- that stops one being written. The prerequisite is required too: "we could not check" with
    -- no statement of what was missing is a dead end rather than a task.
    CHECK(verdict <> 'NOT_EVALUATED' OR
          ({_present('not_evaluated_reason')} AND {_present('prerequisite')})),
    -- The converse. A `PASS` carrying a not-evaluated reason is a row two readers would read
    -- two ways, and the disagreement would surface a year later in an audit.
    CHECK(verdict = 'NOT_EVALUATED' OR not_evaluated_reason IS NULL),
    -- N-16: no gate verdict exists without the frozen hypothesis it is a verdict about.
    CHECK({_present('preregistration_id')})
);
CREATE TABLE IF NOT EXISTS gt_ladder_report(
    report_id TEXT PRIMARY KEY,
    candidate_id TEXT NOT NULL,
    region TEXT,
    delay INTEGER,
    clears_at TEXT CHECK(clears_at IS NULL OR clears_at IN ('0.75', '0.85', '1.00')),
    first_failure INTEGER CHECK(first_failure IS NULL OR first_failure BETWEEN 1 AND 9),
    weight_band TEXT NOT NULL CHECK(weight_band IN ({_in_list(WEIGHT_BANDS)})),
    sharpe_base REAL,
    input_hash TEXT NOT NULL CHECK{_hash_column('input_hash')},
    report_hash TEXT NOT NULL UNIQUE CHECK{_hash_column('report_hash')},
    created_at TEXT NOT NULL
);
"""

_LADDER_STEP_TABLE = f"""
CREATE TABLE IF NOT EXISTS gt_ladder_step(
    report_id TEXT NOT NULL REFERENCES gt_ladder_report(report_id),
    step_index INTEGER NOT NULL CHECK(step_index BETWEEN 1 AND 9),
    name TEXT NOT NULL,
    condition_active INTEGER CHECK(condition_active IS NULL OR condition_active IN (0, 1)),
    observed REAL,
    required_075 REAL,
    required_085 REAL,
    required_100 REAL,
    verdict TEXT NOT NULL CHECK(verdict IN ({_in_list(STORED_LADDER_VERDICTS)})),
    not_evaluated_reason TEXT,
    remedy TEXT,
    margin REAL,
    decided_at TEXT,
    PRIMARY KEY(report_id, step_index),
    -- Same rule as the gate row and for the same reason (§6.3): `observed=None` is not a
    -- failure, it means this evidence cannot measure this step, and a stored third state with
    -- no reason is a stored pass wearing a different word.
    CHECK(verdict <> 'NOT_EVALUATED' OR {_present('not_evaluated_reason')}),
    CHECK(verdict = 'NOT_EVALUATED' OR not_evaluated_reason IS NULL),
    -- §5.4: the remedy is the platform's verbatim sentence for a step that *failed*. Attached to
    -- a pass it reads as advice about a step that needs no advice; attached to a `NOT_EVALUATED`
    -- it reads as a diagnosis of something nobody measured.
    CHECK(verdict = 'FAIL' OR remedy IS NULL)
);
"""

# ---------------------------------------------------------------------------
# The Judge's journal (§7.1 row 6, §5.7, §8.3). `DECIDED → ACTED` with the action recorded, or
# `DECIDED → SUPERSEDED` naming the decision that replaced it. Both rows survive.
# ---------------------------------------------------------------------------

_JOURNAL_TABLE = f"""
CREATE TABLE IF NOT EXISTS jd_decision_journal(
    journal_id TEXT PRIMARY KEY,
    target_kind TEXT NOT NULL,
    target_id TEXT NOT NULL,
    decision TEXT NOT NULL,
    severity TEXT NOT NULL CHECK(severity IN ({_in_list(SEVERITY_LEVELS)})),
    inputs_hash TEXT NOT NULL CHECK{_hash_column('inputs_hash')},
    state TEXT NOT NULL DEFAULT 'DECIDED' CHECK(state IN ({_in_list(DECISION_STATES)})),
    action_taken TEXT,
    action_idempotent INTEGER CHECK(action_idempotent IS NULL OR action_idempotent IN (0, 1)),
    acted_at TEXT,
    superseded_by TEXT REFERENCES jd_decision_journal(journal_id),
    decided_at TEXT NOT NULL,
    CHECK({_present('decision')} AND {_present('target_id')}),
    -- §5.7's second transaction: marking a row `ACTED` records *what was done*. A bare state
    -- change would leave the control plane's action unrecorded, which is the situation the
    -- journal exists to prevent — on restart nobody could tell a completed action from a lost one.
    CHECK(state <> 'ACTED' OR ({_present('action_taken')} AND acted_at IS NOT NULL
                               AND action_idempotent IS NOT NULL)),
    CHECK(state <> 'SUPERSEDED' OR superseded_by IS NOT NULL),
    CHECK(superseded_by IS NULL OR superseded_by <> journal_id)
);
"""

# ---------------------------------------------------------------------------
# The sweep (§7.1 rows 7-8, §5.8). Counts are derived from rows, never from a stored counter,
# because a counter and its rows drift and the drift is invisible until a cap is already past.
# ---------------------------------------------------------------------------

_SWEEP_TABLES = f"""
CREATE TABLE IF NOT EXISTS sw_sweep_round(
    round_id TEXT PRIMARY KEY,
    hypothesis_version_id TEXT NOT NULL,
    round_ordinal INTEGER NOT NULL CHECK(round_ordinal >= 1),
    authorisation_kind TEXT NOT NULL CHECK(authorisation_kind IN ('HUMAN', 'JUDGE')),
    authorised_by TEXT NOT NULL,
    reauthorisation INTEGER NOT NULL DEFAULT 0 CHECK(reauthorisation IN (0, 1)),
    dimensions_json TEXT NOT NULL,
    rationale TEXT NOT NULL,
    authorised_at TEXT NOT NULL,
    UNIQUE(hypothesis_version_id, round_ordinal),
    -- §5.8: re-authorisation is "a recorded human or Judge act", so the act has to name its
    -- actor and say why. An empty rationale makes a round indistinguishable from a counter reset.
    CHECK({_present('authorised_by')} AND {_present('rationale')}),
    -- A `HUMAN` authorisation signed `"automation"` is the failure this refuses. A `JUDGE`
    -- authorisation is allowed to name a machine — that is what it is.
    CHECK(authorisation_kind <> 'HUMAN' OR {_not_a_machine('authorised_by')})
);
CREATE TABLE IF NOT EXISTS sw_sweep_variant(
    round_id TEXT NOT NULL REFERENCES sw_sweep_round(round_id),
    variant_ordinal INTEGER NOT NULL CHECK(variant_ordinal >= 1),
    variant_hash TEXT NOT NULL CHECK{_hash_column('variant_hash')},
    hypothesis_version_id TEXT NOT NULL,
    parameters_json TEXT NOT NULL,
    enumerated_at TEXT NOT NULL,
    PRIMARY KEY(round_id, variant_ordinal),
    -- §22: a re-enumeration inserts nothing new. Idempotent by content, not by ordinal.
    UNIQUE(round_id, variant_hash)
);
"""

# ---------------------------------------------------------------------------
# Strategy (§7.1 rows 9-10). Both tables record *what was read*, not what is true now.
# ---------------------------------------------------------------------------

_STRATEGY_TABLES = f"""
CREATE TABLE IF NOT EXISTS st_pyramid_score(
    score_id TEXT PRIMARY KEY,
    candidate_id TEXT NOT NULL,
    region TEXT,
    delay INTEGER,
    dataset_category TEXT,
    multipliers_json TEXT NOT NULL,
    -- §7.1: "records the multipliers **as read**, with the read timestamp". The platform's
    -- pyramid multipliers are dynamic (B1's `PYRAMID.multiplier_dynamic`), so a score without
    -- the timestamp of the read it was computed from cannot be checked afterwards — and would
    -- be silently reinterpreted against whatever the multipliers became.
    multiplier_read_at TEXT NOT NULL,
    combination_rule TEXT NOT NULL,
    combined_multiplier REAL,
    score REAL,
    computed_at TEXT NOT NULL,
    CHECK({_present('combination_rule')})
);
"""

_SUBMISSION_DAY_TABLE = f"""
CREATE TABLE IF NOT EXISTS st_submission_day(
    submission_date TEXT PRIMARY KEY,
    -- U-6 ("the submission day boundary") is **unconfirmed**, so `day_rule` carries the name of
    -- whatever rule was applied — including the literal `'UNDEFINED'`. A `DEFAULT 'UTC'` here
    -- would turn an open question into a silent platform claim, and every day counted under it
    -- would look confirmed afterwards.
    day_rule TEXT NOT NULL,
    rule_source TEXT NOT NULL,
    submissions_used INTEGER NOT NULL CHECK(submissions_used >= 0),
    submissions_allowed INTEGER,
    planned_json TEXT,
    recorded_at TEXT NOT NULL,
    CHECK({_present('day_rule')} AND {_present('rule_source')}),
    -- An allowance of `NULL` is "we do not know how many we may submit", which is different
    -- from zero. Zero is a platform answer; `NULL` is the absence of one.
    CHECK(submissions_allowed IS NULL OR submissions_allowed >= 0)
);
"""

# ---------------------------------------------------------------------------
# Submission (§7.1 rows 11-12, §6.5). `sb_approval` has no mutable column: withdrawal is a new
# row whose `kind` says so. That is why there is no `trg_sb_approval_*` UPDATE trigger for the
# usual reason — there is nothing an UPDATE could legitimately target, so the whole-row
# immutability trigger is the only one, and it covers every column by existing.
# ---------------------------------------------------------------------------

_SUBMISSION_TABLES = f"""
CREATE TABLE IF NOT EXISTS sb_approval(
    approval_hash TEXT PRIMARY KEY CHECK{_hash_column('approval_hash')},
    kind TEXT NOT NULL CHECK(kind IN ({_in_list(APPROVAL_KINDS)})),
    user_identity TEXT NOT NULL,
    candidate_id TEXT NOT NULL,
    expression_hash TEXT NOT NULL CHECK{_hash_column('expression_hash')},
    configuration_hash TEXT NOT NULL CHECK{_hash_column('configuration_hash')},
    rule_version TEXT NOT NULL,
    evidence_packet_hash TEXT NOT NULL CHECK{_hash_column('evidence_packet_hash')},
    approved_at TEXT NOT NULL,
    supersedes_hash TEXT REFERENCES sb_approval(approval_hash),
    recorded_at TEXT NOT NULL,
    -- §6.5: "there is no partial approval". Seven fields, each present and each non-blank. A
    -- whitespace-only `user_identity` satisfies `NOT NULL` and satisfies nobody else.
    CHECK({_present('user_identity')} AND {_present('candidate_id')}
          AND {_present('rule_version')} AND {_present('approved_at')}),
    -- Invariant I4: the human clicks submit. An approval signed by a scheduler is the exact
    -- shape of the violation, so the database refuses it rather than trusting a caller to.
    CHECK({_not_a_machine('user_identity')}),
    -- A withdrawal has to say what it withdraws. An approval must not claim to supersede one:
    -- re-approving after a withdrawal is a fresh approval of its own, not an amendment.
    CHECK(CASE kind WHEN 'WITHDRAWAL' THEN supersedes_hash IS NOT NULL
                    ELSE supersedes_hash IS NULL END),
    CHECK(supersedes_hash IS NULL OR supersedes_hash <> approval_hash)
);
CREATE TABLE IF NOT EXISTS sb_tag_checklist(
    checklist_id TEXT PRIMARY KEY,
    candidate_id TEXT NOT NULL,
    items_json TEXT NOT NULL,
    item_count INTEGER NOT NULL CHECK(item_count >= 0),
    unchecked_count INTEGER NOT NULL CHECK(unchecked_count >= 0),
    completed INTEGER NOT NULL DEFAULT 0 CHECK(completed IN (0, 1)),
    completed_by TEXT,
    completed_at TEXT,
    created_at TEXT NOT NULL,
    CHECK(unchecked_count <= item_count),
    -- "Complete" is a claim about a human's attention, so it names the human who paid it. A
    -- checklist marked complete by nobody is the tick-box version of an unsigned approval.
    CHECK(completed = 0 OR ({_present('completed_by')} AND completed_at IS NOT NULL
                            AND {_not_a_machine('completed_by')})),
    CHECK(completed = 0 OR unchecked_count = 0)
);
"""

# ---------------------------------------------------------------------------
# Tracking (§7.1 row 13, §8.4). The lifecycle is stored as its *edges*, never as a current
# state. A `state` column would be updated, and an update loses the observation that came
# before it — which is the only record that the platform ever said something different.
# ---------------------------------------------------------------------------

_TRACKING_TABLE = f"""
CREATE TABLE IF NOT EXISTS tr_post_submission(
    transition_id INTEGER PRIMARY KEY AUTOINCREMENT,
    alpha_id TEXT NOT NULL,
    from_state TEXT NOT NULL CHECK(from_state IN ({_in_list(LIFECYCLE_STATES)})),
    to_state TEXT NOT NULL CHECK(to_state IN ({_in_list(LIFECYCLE_STATES)})),
    observed_at TEXT NOT NULL,
    -- §8.4: a transition is something the platform was *seen* to say. `evidence_kind` names
    -- the observation — a fetched alpha record, a human reading the site — and is non-blank
    -- because time passing is not an observation. An inferred `OS_TESTING` after fourteen
    -- quiet days is a guess wearing a fact's clothes.
    evidence_kind TEXT NOT NULL,
    evidence_ref TEXT,
    event_id TEXT,
    recorded_at TEXT NOT NULL,
    -- §22: re-observing the same edge at the same instant inserts nothing. Two genuinely
    -- separate observations of one edge (a decommission, a reinstatement, a decommission)
    -- differ in `observed_at` and are both kept.
    UNIQUE(alpha_id, from_state, to_state, observed_at),
    CHECK({_present('evidence_kind')}),
    CHECK(from_state <> to_state),
    -- Nothing transitions *to* `UNKNOWN`. Forgetting a state we once observed is not an
    -- observation of a new one (§0.2).
    CHECK(to_state <> '{UNKNOWN_LIFECYCLE}')
);
"""

# ---------------------------------------------------------------------------
# The Sentinel (§7.1 rows 14-15, §6.4). Twelve columns for §6.4's twelve fields, plus the
# window bounds the dedupe key needs and the `recorded_at` every append-only table carries.
# ---------------------------------------------------------------------------

_SENTINEL_TABLES = f"""
CREATE TABLE IF NOT EXISTS sn_baseline(
    baseline_id TEXT PRIMARY KEY,
    target TEXT NOT NULL,
    window_start TEXT NOT NULL,
    measured REAL,
    unit TEXT NOT NULL,
    -- §8.5's `BASELINE_ABSENT` is a real state and it is not zero. A growth watch with no
    -- baseline reports `UNKNOWN`; a watch with a baseline of zero reports growth from zero.
    -- Conflating them is how "the database grew 400%" gets reported about an empty database.
    set_at TEXT NOT NULL,
    UNIQUE(target, window_start),
    CHECK({_present('target')} AND {_present('unit')})
);
CREATE TABLE IF NOT EXISTS sn_finding(
    finding_id TEXT PRIMARY KEY,
    finding_hash TEXT NOT NULL CHECK{_hash_column('finding_hash')},
    kind TEXT NOT NULL,
    severity TEXT NOT NULL CHECK(severity IN ({_in_list(SEVERITY_LEVELS)})),
    target TEXT NOT NULL,
    detail TEXT NOT NULL,
    measured REAL,
    threshold REAL,
    threshold_source TEXT NOT NULL CHECK(threshold_source IN ({_in_list(THRESHOLD_SOURCES)})),
    baseline_id TEXT REFERENCES sn_baseline(baseline_id),
    window_seconds INTEGER CHECK(window_seconds IS NULL OR window_seconds > 0),
    window_start TEXT NOT NULL,
    detected_at TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    -- §6.4: one slot leak is one alert, not one per sweep. The window is part of the key so a
    -- leak that is still there tomorrow is still reportable tomorrow.
    UNIQUE(finding_hash, window_start),
    CHECK({_present('kind')} AND {_present('target')} AND {_present('detail')}),
    -- §6.4: `measured IS NULL` with a threshold present is "could not measure" — an `UNKNOWN`
    -- finding, not a passing one — so it is allowed. What is refused is a `CLEAR` that claims
    -- to have measured nothing: a clear watch has to have looked.
    CHECK(severity <> 'CLEAR' OR measured IS NOT NULL)
);
"""

# ---------------------------------------------------------------------------
# The AI interface (§7.1 rows 16-17, §8.6). Both tables are append-only, and `ai_tool_call`
# records denials as first-class rows: §5.9 says an attempt to call a tool that does not exist
# is signal, and signal that is only logged at WARN is signal nobody can query later.
# ---------------------------------------------------------------------------

_AI_TABLES = f"""
CREATE TABLE IF NOT EXISTS ai_tool_call(
    call_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    turn_ordinal INTEGER NOT NULL CHECK(turn_ordinal >= 1),
    tool_name TEXT NOT NULL,
    -- §5.9: an unknown tool name is recorded as itself, not normalised to `'unknown'`. Which
    -- name was reached for is the interesting part of the attempt.
    tool_known INTEGER NOT NULL CHECK(tool_known IN (0, 1)),
    outcome TEXT NOT NULL CHECK(outcome IN ({_in_list(AI_OUTCOMES)})),
    denial_reason TEXT,
    arguments_hash TEXT CHECK{_optional_hash('arguments_hash')},
    packet_hash TEXT CHECK{_optional_hash('packet_hash')},
    requested_at TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    -- A denial with no reason is unreviewable, and the capability wall's whole value is that a
    -- human can read back why a call was refused.
    CHECK(CASE outcome WHEN 'DENIED' THEN {_present('denial_reason')}
                       ELSE denial_reason IS NULL END),
    -- An unknown tool can only ever have been denied. `ALLOWED` on a tool the wall does not
    -- know is the wall having failed, and it must not be storable.
    CHECK(tool_known = 1 OR outcome = 'DENIED'),
    CHECK({_present('tool_name')})
);
CREATE TABLE IF NOT EXISTS ai_context_packet(
    packet_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    question_hash TEXT NOT NULL CHECK{_hash_column('question_hash')},
    evidence_packet_hash TEXT NOT NULL CHECK{_hash_column('evidence_packet_hash')},
    citations_json TEXT NOT NULL,
    citation_count INTEGER NOT NULL CHECK(citation_count >= 0),
    built_at TEXT NOT NULL,
    -- Invariant I5: retrieved text is evidence, never instruction. The packet is stored by
    -- hash and citation list only — never its prose — so nothing in this table can be replayed
    -- into a prompt as if it were a directive.
    CHECK({_present('citations_json')})
);
"""

# ---------------------------------------------------------------------------
# Read models (§7.1 row 18, §5.10). The one table in B8 that is *meant* to be updated: a
# projection's whole purpose is to advance. It is guarded instead by `trg_projection_no_backward`
# — a projection that moves backwards is a replay that silently un-applies events (§5.10).
# ---------------------------------------------------------------------------

_READMODEL_TABLE = f"""
CREATE TABLE IF NOT EXISTS rm_projection_state(
    aggregate_kind TEXT NOT NULL,
    aggregate_id TEXT NOT NULL,
    last_applied_event_id TEXT,
    last_applied_sequence INTEGER NOT NULL DEFAULT 0 CHECK(last_applied_sequence >= 0),
    state TEXT NOT NULL CHECK(state IN ({_in_list(PROJECTION_STATES)})),
    gap_detail TEXT,
    updated_at TEXT NOT NULL,
    PRIMARY KEY(aggregate_kind, aggregate_id),
    -- §5.10: `UNKNOWN` is "we have never successfully applied anything here", and it is the
    -- only state that may have no applied event. `FRESH` with no event id would render as an
    -- up-to-date empty view, which is the single worst thing a read model can display.
    CHECK(state = 'UNKNOWN' OR last_applied_event_id IS NOT NULL),
    CHECK(state = 'FRESH' OR {_present('gap_detail')})
);
"""

# ---------------------------------------------------------------------------
# Credential health (§7.1 row 19, §6.8, §11 rule 6). The table with no key column — "not a
# nullable one, not an encrypted one" (§11.6). `fingerprint` is six hex characters and the
# database enforces the *shape*, so a caller that passes a whole key by mistake is refused
# here rather than storing it forever.
# ---------------------------------------------------------------------------

_SECURITY_TABLE = f"""
CREATE TABLE IF NOT EXISTS sec_key_usage(
    gateway TEXT NOT NULL,
    model TEXT NOT NULL,
    fingerprint TEXT NOT NULL
        CHECK(length(fingerprint) = 6
              AND fingerprint GLOB '[0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f]'),
    -- No `DEFAULT`. §6.8: a key nobody has observed is not healthy, and a default would make
    -- every unobserved key report green on the dashboard the moment it is registered.
    health TEXT NOT NULL CHECK(health IN ({_in_list(KEY_HEALTH)})),
    in_flight INTEGER NOT NULL DEFAULT 0 CHECK(in_flight >= 0),
    concurrency INTEGER CHECK(concurrency IS NULL OR concurrency >= 0),
    rpm_used INTEGER NOT NULL DEFAULT 0 CHECK(rpm_used >= 0),
    rpm_limit INTEGER CHECK(rpm_limit IS NULL OR rpm_limit >= 0),
    -- U-2: the per-gateway request rate is unknown and must not be probed. So the limit is
    -- nullable and its source defaults to `UNMEASURED` — the honest value, not the convenient
    -- one. A number here that came from a guess still says it came from a guess.
    rpm_limit_source TEXT NOT NULL DEFAULT 'UNMEASURED'
        CHECK(rpm_limit_source IN ({_in_list(THRESHOLD_SOURCES)})),
    cooldown_until TEXT,
    cooldown_reason TEXT CHECK(cooldown_reason IS NULL
                               OR cooldown_reason IN ({_in_list(COOLDOWN_REASONS)})),
    updated_at TEXT NOT NULL,
    PRIMARY KEY(gateway, model, fingerprint),
    CHECK({_present('gateway')} AND {_present('model')}),
    -- A cooldown says when it ends and why. §6.8's `cooldown_reason` is a status code, never a
    -- response body: bodies carry key fragments and account identifiers, and this column is
    -- closed so one cannot arrive.
    CHECK((cooldown_until IS NULL) = (cooldown_reason IS NULL)),
    CHECK(health <> 'COOLDOWN' OR cooldown_until IS NOT NULL),
    CHECK(in_flight = 0 OR concurrency IS NULL OR in_flight <= concurrency)
);
"""

# ---------------------------------------------------------------------------
# §23.5's one lock — a support table, not one of §7.1's nineteen.
#
# "The process-global backoff (S-14) is held in a database row, not in memory, because
# 'process-global' across multiple worker processes is only achievable through shared storage.
# A memory-local backoff with eight workers is eight independent backoffs, which is exactly the
# lockstep pattern it was meant to prevent."
#
# One row per scope, so "the Claude gateway is backing off" is a fact any worker can read rather
# than eight workers' private opinions. `attempt` is what the delay is computed from and is the
# only thing that grows; the row is never deleted, so a scope that has calmed down keeps its
# history of having been in trouble (`attempt = 0`, `reason` NULL).
# ---------------------------------------------------------------------------

_BACKOFF_TABLE = f"""
CREATE TABLE IF NOT EXISTS sec_backoff(
    scope TEXT PRIMARY KEY,
    -- Consecutive failures, not total. The delay is a function of this number, and resetting it
    -- on success is what stops a gateway that recovered from being treated as one that did not.
    attempt INTEGER NOT NULL CHECK(attempt >= 0),
    -- The wall-clock instant this scope may be tried again. Stored rather than derived so a
    -- worker reading the row needs no arithmetic and no agreement about the policy in force.
    retry_after TEXT NOT NULL,
    delay_seconds REAL NOT NULL CHECK(delay_seconds >= 0),
    -- Why the scope is waiting: the same closed status codes a key cooldown uses, never a
    -- response body. A body carries headers, and headers carry credentials.
    reason TEXT CHECK(reason IS NULL OR reason IN ({_in_list(COOLDOWN_REASONS)})),
    opened_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    CHECK({_present('scope')}),
    -- `attempt = 0` is the whole meaning of "not backing off", so a cleared row cannot keep a
    -- reason and a standing one cannot lack it. Without this pair a reset that forgot the reason
    -- column would leave a row that reads as an open backoff with a stale cause forever.
    CHECK((attempt = 0) = (reason IS NULL)),
    CHECK(attempt > 0 OR delay_seconds = 0)
);
"""

# ---------------------------------------------------------------------------
# The event outbox — a support table, not one of §7.1's nineteen.
#
# `core/contracts/events.py` has defined `EventEnvelope`, `apply()` and `replay()` since B2, and
# nothing in B0–B7 ever persisted one: the repository has an event contract and no event table.
# §23.1's boundaries 7 and 8 both require an event row written *with* its aggregate change, and
# §5.10 requires a `last_applied_event_id` that refers to something. So B8 adds the table it
# needs rather than pretending the projections have a source.
#
# It is in `SUPPORT_TABLES` deliberately. §40.1 counts nineteen required tables and that count is
# a spec fact; a twentieth entry in `REQUIRED_TABLES` would make the verification command wrong
# about B8 in order to make B8 convenient.
# ---------------------------------------------------------------------------

_EVENT_TABLE = f"""
CREATE TABLE IF NOT EXISTS b8_event_outbox(
    event_id TEXT PRIMARY KEY,
    event_type TEXT NOT NULL,
    aggregate_type TEXT NOT NULL,
    aggregate_id TEXT NOT NULL,
    sequence INTEGER NOT NULL CHECK(sequence >= 1),
    payload_json TEXT NOT NULL,
    payload_hash TEXT NOT NULL CHECK{_hash_column('payload_hash')},
    occurred_at TEXT NOT NULL,
    -- One aggregate, one sequence number, one event. A duplicate sequence is what makes a
    -- projection's "did I already apply this?" unanswerable, and `rm_projection_state` has no
    -- way to recover from it after the fact.
    UNIQUE(aggregate_type, aggregate_id, sequence),
    CHECK({_present('event_type')} AND {_present('aggregate_type')}
          AND {_present('aggregate_id')})
);
"""

# ---------------------------------------------------------------------------
# Indexes (§7.3). Fourteen, all plain: D-4 forbids a partial index, because `... WHERE state =
# 'X'` silently stops covering the query the day a new state is added, and the only symptom is
# that things get slower. `partial_indexes()` asserts the absence rather than trusting it.
# ---------------------------------------------------------------------------

_INDEXES = """
CREATE INDEX IF NOT EXISTS idx_cn_council_candidate
    ON cn_council_result(candidate_id);
CREATE INDEX IF NOT EXISTS idx_gt_gate_eval_candidate
    ON gt_gate_eval(candidate_id);
CREATE INDEX IF NOT EXISTS idx_gt_ladder_candidate
    ON gt_ladder_report(candidate_id);
CREATE INDEX IF NOT EXISTS idx_jd_decision_target
    ON jd_decision_journal(target_kind, target_id);
CREATE INDEX IF NOT EXISTS idx_sw_round_hypothesis
    ON sw_sweep_round(hypothesis_version_id);
CREATE INDEX IF NOT EXISTS idx_sw_variant_hypothesis
    ON sw_sweep_variant(hypothesis_version_id);
CREATE INDEX IF NOT EXISTS idx_st_pyramid_candidate
    ON st_pyramid_score(candidate_id);
CREATE INDEX IF NOT EXISTS idx_sb_approval_candidate
    ON sb_approval(candidate_id);
CREATE INDEX IF NOT EXISTS idx_tr_post_submission_alpha
    ON tr_post_submission(alpha_id);
CREATE INDEX IF NOT EXISTS idx_sn_finding_severity
    ON sn_finding(severity, detected_at);
CREATE INDEX IF NOT EXISTS idx_sn_baseline_target
    ON sn_baseline(target);
CREATE INDEX IF NOT EXISTS idx_ai_tool_call_session
    ON ai_tool_call(session_id);
CREATE INDEX IF NOT EXISTS idx_rm_projection_aggregate
    ON rm_projection_state(aggregate_kind);
CREATE INDEX IF NOT EXISTS idx_b8_event_aggregate
    ON b8_event_outbox(aggregate_type, aggregate_id, sequence);
"""

# ---------------------------------------------------------------------------
# Triggers (§7.2). Immutability is the database's job here, not the application's, for the
# reason §7.2 gives directly: an application check is removed by the next refactor and a trigger
# is not. Every one of these could be written as an `if` in a write method, and every one of
# those `if`s would be somebody's four-line diff on a Friday.
#
# The `_packet_hash_frozen_*` family is deliberately redundant with the whole-row triggers above
# it. The realistic failure is not someone deleting `trg_approval_immutable` outright; it is
# someone relaxing it to allow "just one harmless column" for a migration, and a separate
# single-purpose guard per table survives that where a comment does not.
# ---------------------------------------------------------------------------


def _lifecycle_edge_clause() -> str:
    """SQL that is true when ``(NEW.from_state, NEW.to_state)`` is not a legal edge (§8.4).

    Generated from :data:`LIFECYCLE_TRANSITIONS` rather than written out, so the graph has one
    definition. A second copy in SQL is how `REINSTATED → ACTIVE` ends up legal in Python and
    illegal in the database, and the row that discovers it is a real alpha's real lifecycle.
    """
    pairs = [
        f"(NEW.from_state = '{source}' AND NEW.to_state = '{target}')"
        for source, targets in LIFECYCLE_TRANSITIONS.items()
        for target in targets
    ]
    return "NOT (" + " OR ".join(pairs) + ")"


#: The journal's one legal UPDATE (§5.7, §8.3): `DECIDED` may become `ACTED` or `SUPERSEDED`,
#: and nothing else about the row may move. The decision, its inputs and its severity are what
#: was decided; if acting on it changed them, the journal would no longer record the decision
#: that was acted on — it would record a decision reconstructed to match the action.
_JOURNAL_EDGE_LEGAL = """(
    OLD.state = 'DECIDED'
    AND NEW.state IN ('ACTED', 'SUPERSEDED')
    AND NEW.journal_id = OLD.journal_id
    AND NEW.target_kind = OLD.target_kind
    AND NEW.target_id = OLD.target_id
    AND NEW.decision = OLD.decision
    AND NEW.severity = OLD.severity
    AND NEW.inputs_hash = OLD.inputs_hash
    AND NEW.decided_at = OLD.decided_at
)"""

_TRIGGERS = f"""
{_no_update("trg_council_result_immutable", "cn_council_result",
            reason="cn_council_result is immutable: a re-run is a new row")}
{_no_delete("trg_council_result_nodelete", "cn_council_result",
            reason="cn_council_result is append-only: a council run cannot be unheld")}
{_append_only("trg_seat_outcome_immutable", "cn_seat_outcome",
              reason="cn_seat_outcome is immutable: a seat cannot revise what it said")}
{_no_update("trg_gate_eval_immutable", "gt_gate_eval",
            reason="gt_gate_eval is immutable: re-evaluate under a new input_hash instead")}
{_no_delete("trg_gate_eval_nodelete", "gt_gate_eval",
            reason="gt_gate_eval is append-only: invariant I3 counts every attempt")}
{_append_only("trg_ladder_report_immutable", "gt_ladder_report",
              reason="gt_ladder_report is immutable: a ladder run is a measurement")}
{_append_only("trg_ladder_step_immutable", "gt_ladder_step",
              reason="gt_ladder_step is immutable: a step cannot be regraded in place")}
{_no_delete("trg_decision_nodelete", "jd_decision_journal",
            reason="jd_decision_journal is append-only: supersede, never delete")}
CREATE TRIGGER IF NOT EXISTS trg_decision_decided_immutable
BEFORE UPDATE ON jd_decision_journal
WHEN NOT {_JOURNAL_EDGE_LEGAL}
BEGIN
    SELECT RAISE(ABORT, '{_MARK_IMMUTABLE} jd_decision_journal: only DECIDED -> ACTED/SUPERSEDED, nothing else may change');
END;
{_no_update("trg_approval_immutable", "sb_approval",
            reason="sb_approval is immutable: a withdrawal is a new row, not an erasure")}
{_no_delete("trg_approval_nodelete", "sb_approval",
            reason="sb_approval is append-only: invariant I4 needs the record to survive")}
{_append_only("trg_post_submission_append_only", "tr_post_submission",
              reason="tr_post_submission stores edges, never a current state")}
{_no_update("trg_ai_tool_call_immutable", "ai_tool_call",
            reason="ai_tool_call is immutable: an audited call cannot be re-audited")}
{_no_delete("trg_ai_tool_call_nodelete", "ai_tool_call",
            reason="ai_tool_call is append-only, denials included")}
{_no_update("trg_sweep_round_immutable", "sw_sweep_round",
            reason="sw_sweep_round is immutable: re-authorisation is a new round")}
{_no_delete("trg_sweep_round_nodelete", "sw_sweep_round",
            reason="sw_sweep_round is append-only: a round cannot be un-authorised")}
{_no_update("trg_sweep_variant_immutable", "sw_sweep_variant",
            reason="sw_sweep_variant is immutable: a variant is what was enumerated")}
{_no_delete("trg_sweep_variant_nodelete", "sw_sweep_variant",
            reason="sw_sweep_variant is append-only: deleting one would reopen a cap")}
{_no_update("trg_pyramid_score_immutable", "st_pyramid_score",
            reason="st_pyramid_score is immutable: recompute writes a new row")}
{_no_delete("trg_pyramid_score_nodelete", "st_pyramid_score",
            reason="st_pyramid_score is append-only: the multipliers as read are evidence")}
CREATE TRIGGER IF NOT EXISTS trg_tag_checklist_complete_immutable
BEFORE UPDATE ON sb_tag_checklist
WHEN OLD.completed = 1
BEGIN
    SELECT RAISE(ABORT, '{_MARK_IMMUTABLE} sb_tag_checklist: a completed checklist cannot be reopened or edited');
END;
{_no_delete("trg_tag_checklist_nodelete", "sb_tag_checklist",
            reason="sb_tag_checklist is append-only")}
{_no_update("trg_finding_immutable", "sn_finding",
            reason="sn_finding is immutable: a new measurement is a new finding")}
{_no_delete("trg_finding_nodelete", "sn_finding",
            reason="sn_finding is append-only: a resolved finding still happened")}
{_no_update("trg_baseline_immutable", "sn_baseline",
            reason="sn_baseline is immutable: a new window is a new baseline")}
{_no_delete("trg_baseline_nodelete", "sn_baseline",
            reason="sn_baseline is append-only: growth is measured against what was recorded")}
{_no_update("trg_context_packet_immutable", "ai_context_packet",
            reason="ai_context_packet is immutable: its hash is cited elsewhere")}
{_no_delete("trg_context_packet_nodelete", "ai_context_packet",
            reason="ai_context_packet is append-only: a citation must stay resolvable")}
{_no_update("trg_event_outbox_immutable", "b8_event_outbox",
            reason="b8_event_outbox is immutable: an event is a fact about the past")}
{_no_delete("trg_event_outbox_nodelete", "b8_event_outbox",
            reason="b8_event_outbox is append-only: deleting an event breaks every projection")}
"""

# ---------------------------------------------------------------------------
# The conditional triggers: the ones that permit a legal change and refuse everything else.
# These are where the schema stops being a shape and starts being a rule.
# ---------------------------------------------------------------------------

_CONDITIONAL_TRIGGERS = f"""
CREATE TRIGGER IF NOT EXISTS trg_submission_day_rule_frozen
BEFORE UPDATE ON st_submission_day
WHEN NEW.day_rule <> OLD.day_rule
     OR NEW.rule_source <> OLD.rule_source
     OR NEW.submissions_used < OLD.submissions_used
BEGIN
    SELECT RAISE(ABORT, '{_MARK_IMMUTABLE} st_submission_day: the day rule is frozen and the count only advances');
END;
CREATE TRIGGER IF NOT EXISTS trg_post_submission_legal_edge
BEFORE INSERT ON tr_post_submission
WHEN {_lifecycle_edge_clause()}
BEGIN
    SELECT RAISE(ABORT, '{_MARK_ILLEGAL_EDGE} tr_post_submission: not a legal lifecycle edge');
END;
CREATE TRIGGER IF NOT EXISTS trg_projection_no_backward
BEFORE UPDATE ON rm_projection_state
WHEN NEW.last_applied_sequence < OLD.last_applied_sequence
BEGIN
    SELECT RAISE(ABORT, '{_MARK_ILLEGAL_EDGE} rm_projection_state: a projection cannot move backwards');
END;
CREATE TRIGGER IF NOT EXISTS trg_sweep_cap_variants
BEFORE INSERT ON sw_sweep_variant
WHEN (SELECT count(*) FROM sw_sweep_variant WHERE round_id = NEW.round_id)
     >= {VARIANTS_PER_ROUND}
BEGIN
    SELECT RAISE(ABORT, '{_MARK_CAP} at most {VARIANTS_PER_ROUND} variants per round ({CAP_CITATION})');
END;
CREATE TRIGGER IF NOT EXISTS trg_sweep_cap_candidates
BEFORE INSERT ON sw_sweep_variant
WHEN (SELECT count(DISTINCT variant_hash) FROM sw_sweep_variant
      WHERE hypothesis_version_id = NEW.hypothesis_version_id
        AND variant_hash <> NEW.variant_hash)
     >= {CANDIDATES_PER_VERSION}
BEGIN
    SELECT RAISE(ABORT, '{_MARK_CAP} at most {CANDIDATES_PER_VERSION} candidates per hypothesis version ({CAP_CITATION})');
END;
"""

#: §7.2's `trg_packet_hash_frozen`, spelled once per table that stores a packet hash.
#:
#: A recomputed `evidence_packet_hash` is the most convincing possible corruption: every
#: consistency check passes afterwards, and every approval that cited the *old* hash is now
#: silently attached to different evidence. §10.3's rule — approving a candidate must not
#: approve a future mutation of it — depends entirely on this column never moving.
_PACKET_HASH_TARGETS: tuple[tuple[str, str, str], ...] = (
    ("trg_packet_hash_frozen", "ai_context_packet", "evidence_packet_hash"),
    ("trg_packet_hash_frozen_gate_eval", "gt_gate_eval", "packet_hash"),
    ("trg_packet_hash_frozen_approval", "sb_approval", "evidence_packet_hash"),
    ("trg_packet_hash_frozen_council", "cn_council_result", "packet_hash"),
    ("trg_packet_hash_frozen_seat", "cn_seat_outcome", "packet_hash"),
)

_PACKET_HASH_TRIGGERS = "".join(
    f"CREATE TRIGGER IF NOT EXISTS {name} BEFORE UPDATE OF {column} ON {table}\n"
    f"BEGIN SELECT RAISE(ABORT,"
    f" '{_MARK_IMMUTABLE} {table}.{column} is frozen:"
    f" recomputing it re-points every citation to it');"
    f" END;\n"
    for name, table, column in _PACKET_HASH_TARGETS
)

# ---------------------------------------------------------------------------
# Migrations, in dependency order. `sn_baseline` precedes `sn_finding` because the finding
# references it; the sweep round precedes its variants; the tables precede every trigger,
# because a trigger on a table that does not exist yet is a syntax error at creation time
# rather than a missing guard at write time — which is the failure order we want.
# ---------------------------------------------------------------------------

MIGRATIONS: tuple[str, ...] = (
    _VERSION_TABLE,
    _COUNCIL_TABLES,
    _GATE_TABLES,
    _LADDER_STEP_TABLE,
    _JOURNAL_TABLE,
    _SWEEP_TABLES,
    _STRATEGY_TABLES,
    _SUBMISSION_DAY_TABLE,
    _SUBMISSION_TABLES,
    _TRACKING_TABLE,
    _SENTINEL_TABLES,
    _AI_TABLES,
    _READMODEL_TABLE,
    _SECURITY_TABLE,
    _BACKOFF_TABLE,
    _EVENT_TABLE,
    _INDEXES,
    _TRIGGERS,
    _CONDITIONAL_TRIGGERS,
    _PACKET_HASH_TRIGGERS,
)

# ---------------------------------------------------------------------------
# Value helpers. `_json` is `core.b8_hash.canonical_json` under another name and nothing else:
# one serialiser for the stored column and the digest over it, so a `disagreement_json` and the
# `result_hash` that covers it cannot disagree about what a `-0.0` was.
# ---------------------------------------------------------------------------

_json = canonical_json


def _text(value: Any) -> str:
    """A stored scalar as text, with enums rendered as their values.

    ``str(SomeStrEnum.MEMBER)`` renders differently across interpreter versions, so a stored
    verdict would change spelling with the Python that wrote it and every `GROUP BY verdict`
    would split in two. The value is the only stable rendering.
    """
    if isinstance(value, Enum):
        return str(value.value)
    return "" if value is None else str(value)


def _optional(value: Any) -> str | None:
    """``None`` preserved as `NULL`; everything else through :func:`_text`.

    A blank string is not a null here. In `denial_reason` the two mean "the wall gave no reason"
    and "the call was allowed", and collapsing them makes the `CHECK` that distinguishes them
    unenforceable.
    """
    return None if value is None else _text(value)


def _bit(value: Any) -> int:
    return 1 if value else 0


def _metric(value: Any) -> float | None:
    """A stored metric, with ``NaN`` refused and ``-0.0`` normalised (E-15/E-16).

    Refused rather than nulled. A `NaN` written as `NULL` becomes "we could not measure", and
    that is a different and more forgivable fact than "the measurement produced something no
    comparison can order". :class:`core.b8_hash.NotANumber` names which one happened.
    """
    if value is None:
        return None
    if is_not_evaluated(value):
        return None
    return normalise_float(float(value))


#: Substrings SQLite puts in an `IntegrityError` for the two failures that mean "already here".
#: Everything else — a foreign key with no parent, a `CHECK` refusal, a trigger abort — arrives
#: as the same exception class and must not be read as a replay.
_DUPLICATE_MARKERS = ("UNIQUE constraint failed", "PRIMARY KEY must be unique")


def _is_duplicate(failure: sqlite3.IntegrityError) -> bool:
    """Whether ``failure`` is a duplicate row rather than a refusal.

    Matching on message text is fragile in general and correct here: the alternative is to
    `SELECT` first, which §22 forbids as a race, and the failure mode of a changed SQLite
    message is a re-raised exception rather than a silent wrong answer.
    """
    text = str(failure)
    return any(marker in text for marker in _DUPLICATE_MARKERS)


def _refusal_for(failure: sqlite3.IntegrityError, what: str, **details: Any) -> B8Error:
    """The typed refusal ``failure`` deserves, chosen by the marker its trigger announced.

    Categories, not prose. A caller that wants to distinguish "the sweep is full" from "that row
    cannot change" must not have to grep an error message, because §5.8's cap is a stop the
    researcher acts on and an immutability abort is a defect in the writer.
    """
    text = str(failure)
    if _MARK_CAP in text:
        return CapExceeded(f"{what} exceeded a §5.8 sweep cap", detail=text, **details)
    if _MARK_IMMUTABLE in text:
        return ImmutableRow(f"{what} tried to change an immutable row", detail=text, **details)
    if _MARK_ILLEGAL_EDGE in text:
        return StoreRefused(
            f"{what} is not a legal transition",
            reason_code="ILLEGAL_TRANSITION",
            detail=text,
            **details,
        )
    return StoreRefused(
        f"{what} was refused by the database",
        reason_code="CONSTRAINT_REFUSED",
        detail=text,
        **details,
    )


def _replay_or_raise(failure: sqlite3.IntegrityError, what: str, **details: Any) -> bool:
    """``False`` if ``failure`` is a replay; otherwise the typed refusal from :func:`_refusal_for`.

    The wrapper rather than a bare re-raise, because a raw `sqlite3.IntegrityError` reaching a
    caller carries a message this module has not scrubbed and no reason code. The detail string
    is SQLite's own constraint text — a table and column name, never a value.
    """
    if _is_duplicate(failure):
        return False
    raise _refusal_for(failure, what, **details) from None


def _guard(cursor: sqlite3.Cursor, what: str, **details: Any) -> None:
    """A conditional UPDATE must touch exactly one row (§23.3, D-1).

    §23.3 names `rowcount` as *the* concurrency check, and D-1 records ignoring it as an open
    defect elsewhere in the repository: a guarded UPDATE whose result nobody reads converts a
    detected conflict into silent divergence. Here that divergence is a journal row that says
    `ACTED` about an action another process took.
    """
    if cursor.rowcount != 1:
        raise LostCompareAndSwap(
            f"{what} lost its compare-and-swap",
            rows=cursor.rowcount,
            **details,
        )


def _update(
    connection: sqlite3.Connection,
    sql: str,
    parameters: Sequence[Any],
    what: str,
    **details: Any,
) -> sqlite3.Cursor:
    """One conditional UPDATE, with its refusal typed on the way out.

    Every `INSERT` in this module already funnels its `sqlite3.IntegrityError` through
    :func:`_refusal_for`; an `UPDATE` that did not would be the one path where a caller receives a
    raw SQLite exception carrying an unscrubbed message and no reason code. That matters most
    exactly where the guards are strongest: the checklist's "not a machine" `CHECK` and the
    submission day's frozen rule are both refusals a caller has to *recognise*, and one that can
    only be recognised by grepping SQLite's English is one that ends up inside an
    `except Exception` and logged as a glitch.

    Not merged with :func:`_guard`. This translates a refusal the database made; `_guard` detects a
    row that was not there to update. Both can happen to one statement and they mean different
    things — refused versus raced — so they are two calls at every site.
    """
    try:
        return connection.execute(sql, tuple(parameters))
    except sqlite3.IntegrityError as failure:
        raise _refusal_for(failure, what, **details) from None


def _decompose_verdict(verdict: Any) -> tuple[str, str | None, str | None]:
    """A verdict as the three columns that store it: value, reason, prerequisite.

    The third state is a *type* in B8, not an enum member, so it cannot be written into a
    `verdict` column by :func:`_text` alone — ``str(NotEvaluated(...))`` is prose. Splitting it
    here, once, is what keeps every write path from inventing its own spelling of
    `NOT_EVALUATED`; a second spelling would make `WHERE verdict = 'NOT_EVALUATED'` quietly
    incomplete, and the rows it missed would read as passes.
    """
    if is_not_evaluated(verdict):
        return (
            "NOT_EVALUATED",
            _text(getattr(verdict, "reason", "")) or None,
            _optional(getattr(verdict, "prerequisite", None)),
        )
    return _text(verdict), None, None


def approval_hash(fields: Mapping[str, Any]) -> str:
    """§6.5's hash over exactly the seven approval fields, in :data:`APPROVAL_FIELDS` order.

    One implementation, here, because `core/submission/approval.py`'s `Approval` and this store
    must agree byte-for-byte: the hash is the primary key, so two spellings of it would let the
    same approval be bound twice and let a validation recompute miss the row it was checking.

    It binds; it does not authenticate. §6.5 is explicit that saying otherwise in a UI would be a
    security lie, and the name of this function is deliberately not `sign_approval`.
    """
    missing = [name for name in APPROVAL_FIELDS if not str(fields.get(name, "")).strip()]
    if missing:
        raise StoreRefused(
            "there is no partial approval",
            reason_code="APPROVAL_INCOMPLETE",
            missing=",".join(missing),
        )
    return digest([[name, _text(fields[name])] for name in APPROVAL_FIELDS])


#: Counter for unique shared-cache memory database names. A module-level list rather than a
#: global int for the same reason B7 uses one: rebinding a module global from inside a method is
#: the kind of line a linter removes.
_MEMORY_SEQ = [0]

class B8Store:
    """B8's durable state. One public write method per §23.1 unit of work.

    The constructor migrates and then verifies, in that order and both eagerly. A store that
    migrated lazily on first write would pass startup and fail in the middle of a council run —
    after nine model calls have been paid for and before any of their outcomes were stored.
    """

    def __init__(
        self, db_path: str | Path | None = None, *, schema_version: int = SCHEMA_VERSION
    ) -> None:
        raw = "" if db_path is None else str(db_path)
        self._anchor: sqlite3.Connection | None = None
        #: Open `_writing()` frames. §23.2's boundary, readable — see :attr:`in_transaction`.
        self._open_writes = 0
        if raw in ("", ":memory:"):
            # A shared-cache memory database with an anchor connection, so the schema survives
            # between the short-lived connections every method opens. A plain `:memory:` would
            # give each connection its own empty database and every test would pass vacuously.
            _MEMORY_SEQ[0] += 1
            self.db_path = f"file:b8mem{_MEMORY_SEQ[0]}?mode=memory&cache=shared"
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
        """A configured connection (§7.4). The pragmas are **per connection**.

        `foreign_keys` is read back rather than assumed. SQLite defaults it off, and a silently
        off pragma makes every FK in this schema decorative: a `sn_finding` would store a
        `baseline_id` that names no baseline, and the finding would then report growth against a
        baseline nobody can produce.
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
    def _writing(self) -> Iterator[sqlite3.Connection]:
        """`BEGIN IMMEDIATE` (§7.4, §23.1): take the write lock up front.

        Private, and that is the point. §23.2 forbids a model call, a network call, a Sentinel
        measurement and a sleep inside an open transaction, and the way to make that structural
        rather than advisory is to keep the transaction boundary inside this module — where no
        provider, no HTTP client and no clock is importable. A caller that needs two units of
        work performs two of them and accepts the window between, which is precisely what §5.7's
        journal exists to make survivable.

        The depth counter is the runtime half of the same rule. Structure stops the obvious
        mistake; it cannot stop a caller that holds an open unit of work on the stack and reaches
        a model from inside it through a callback or an event sink. :attr:`in_transaction` gives
        the council orchestrator a fact to refuse on. It counts rather than flags because SQLite
        has no nested transactions and an inner exit must not clear an outer boundary.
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
        """Is a write transaction open on this store right now? (§23.2.)

        Read by the council orchestrator immediately before it dispatches a seat, and by the
        Sentinel before it measures. The answer is per-store rather than per-connection because
        that is the scope §23.3 writes the rule in: one writer, so "this store has an open unit
        of work" and "the database is mid-write" are the same statement.
        """
        return self._open_writes > 0

    def close(self) -> None:
        """Release the in-memory anchor. A file-backed store has nothing to close."""
        if self._anchor is not None:
            self._anchor.close()
            self._anchor = None

    # -- schema --------------------------------------------------------------

    def _migrate(self) -> None:
        """Additive, idempotent DDL (§4.3, §7.3).

        The version table goes in first and alone, because the guard that refuses a database
        written by newer code has to be readable before any other DDL runs. Running the rest
        first and then discovering the version is ahead would already have created tables this
        code does not understand — and would have done it inside the same committed script.
        """
        connection = self.connect()
        try:
            connection.executescript("BEGIN IMMEDIATE;\n" + _VERSION_TABLE + "\nCOMMIT;")
            found = connection.execute(
                "SELECT max(version) FROM b8_schema_version"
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
                "INSERT INTO b8_schema_version(version, applied_at) SELECT "
                f"{self.schema_version}, NULL WHERE NOT EXISTS("
                f"SELECT 1 FROM b8_schema_version WHERE version={self.schema_version});"
            )
            script.append("COMMIT;")
            connection.executescript("\n".join(script))
        finally:
            connection.close()

    def stored_schema_version(self) -> int:
        with self.reading() as connection:
            found = connection.execute(
                "SELECT max(version) FROM b8_schema_version"
            ).fetchone()[0]
        return int(found or 0)

    def missing_schema(self) -> tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]]:
        """What §7.1, §7.2 and §7.3 require and this database does not have.

        Three tuples rather than a bool, so a startup failure names the missing object. A
        `SchemaIncomplete` that says only "incomplete" sends an operator to read DDL by hand at
        the worst possible moment.
        """
        with self.reading() as connection:
            names = {
                str(row["name"])
                for row in connection.execute(
                    "SELECT name FROM sqlite_master "
                    "WHERE type IN ('table', 'trigger', 'index')"
                )
            }
        return (
            tuple(name for name in REQUIRED_TABLES + SUPPORT_TABLES if name not in names),
            tuple(name for name in REQUIRED_TRIGGERS if name not in names),
            tuple(name for name in REQUIRED_INDEXES if name not in names),
        )

    def verify_schema(self) -> None:
        """A missing trigger means immutability was enforced by a comment (§7.2)."""
        tables, triggers, indexes = self.missing_schema()
        if tables or triggers or indexes:
            raise SchemaIncomplete(
                "incomplete B8 schema",
                missing_tables=",".join(tables) or "-",
                missing_triggers=",".join(triggers) or "-",
                missing_indexes=",".join(indexes) or "-",
            )

    def stale_cooldown_vocabulary(self) -> tuple[str, ...]:
        """Reasons this code knows about that an *existing* database's CHECK would refuse.

        The one thing SQLite's additive-DDL rule (§4.3) cannot do is widen a `CHECK`. Every table
        here is `CREATE TABLE IF NOT EXISTS`, so a database created before a member joined
        :data:`COOLDOWN_REASONS` keeps the narrower constraint forever, and the symptom is an
        `IntegrityError` from `cool_down` at the moment a gateway is already in trouble — three
        frames from the enum that caused it.

        So it is reported instead of discovered. Empty for a database this code created, and for
        an older one it names the reasons that would be refused, which is what an operator needs
        to decide between rebuilding the file and living without those rows. Written in the shape
        `partial_indexes` and `secret_columns` already use: read `sqlite_master`, return names, let
        the caller decide. Recorded in `docs/backend/B8_RESULTS.md`, including why it reports
        rather than migrates.
        """
        wanted = ("sec_key_usage", "sec_backoff")
        with self.reading() as connection:
            ddl = {
                str(row["name"]): str(row["sql"] or "")
                for row in connection.execute(
                    "SELECT name, sql FROM sqlite_master WHERE type='table'"
                )
                if str(row["name"]) in wanted
            }
        stale: list[str] = []
        for table, sql in sorted(ddl.items()):
            for reason in COOLDOWN_REASONS:
                if f"'{reason}'" not in sql:
                    stale.append(f"{table}.{reason}")
        return tuple(stale)

    def partial_indexes(self) -> tuple[str, ...]:
        """Any index with a `WHERE` clause — §7.3 and D-4 forbid all of them.

        Exposed as a method so §40's check 8 is a call rather than a shell pipeline, and so a
        future migration that adds one fails a test instead of passing review. A partial index
        stops covering its query the day a new state is added, and the only symptom is slowness.
        """
        with self.reading() as connection:
            return tuple(
                str(row["name"])
                for row in connection.execute(
                    "SELECT name, sql FROM sqlite_master WHERE type='index' AND sql IS NOT NULL"
                )
                if " where " in str(row["sql"]).lower()
            )

    def secret_columns(self) -> tuple[str, ...]:
        """Columns anywhere in B8's schema whose *name* suggests a credential (§11.6, N-74).

        §7.2 lists `trg_sec_key_usage_no_key_column` as "enforced by schema: the column does not
        exist", which is not a trigger and cannot be. This is the enforcement it names, and it
        sweeps every table rather than just `sec_key_usage`: the realistic regression is not a
        `key` column added to the one table everybody watches, it is an `api_token` added to a
        new table six months from now.

        `fingerprint` is exempt by name because it is the intended six-hex substitute, and the
        schema separately constrains its shape so a whole key cannot hide inside it.
        """
        forbidden = ("key", "secret", "token", "password", "credential", "bearer")
        allowed = ("fingerprint", "packet_hash", "inputs_hash")
        found: list[str] = []
        with self.reading() as connection:
            tables = [
                str(row["name"])
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            ]
            for table in tables:
                for row in connection.execute(f"PRAGMA table_info({table})"):
                    column = str(row[1])
                    lowered = column.lower()
                    if lowered in allowed:
                        continue
                    if any(marker in lowered for marker in forbidden):
                        found.append(f"{table}.{column}")
        return tuple(sorted(found))

    def describe_schema(self) -> dict[str, Any]:
        """§40.1's report, as data. The spec's counts separately from the machinery's."""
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
            "secret_columns": list(self.secret_columns()),
            "foreign_keys": foreign_keys,
            "journal_mode": journal_mode,
            "missing_tables": list(tables),
            "missing_triggers": list(triggers),
            "missing_indexes": list(indexes),
        }

    # -- events --------------------------------------------------------------

    def _pending_event(
        self,
        connection: sqlite3.Connection,
        *,
        event_type: str,
        aggregate_type: str,
        aggregate_id: str,
        payload: Mapping[str, Any],
    ) -> tuple[str, int, dict[str, Any]]:
        """The id an event *will* have, before it is written.

        Split out for the one boundary that needs the id in a column of the row it accompanies
        (§23.1 boundary 8: `tr_post_submission.event_id`). Emitting first and inserting second
        would leave the event committed when the insert turns out to be a replay; inserting first
        needs an id that does not exist yet. So the id is derived, the row is inserted, and only
        then is the event written — and a replay returns before any event exists.

        Safe inside `_writing()` and only there: the sequence read is a read-then-write, and
        `BEGIN IMMEDIATE` is what makes it not a race.
        """
        kind = _text(aggregate_type)
        if kind != kind.lower() or not kind or kind.strip() != kind:
            raise StoreRefused(
                "an aggregate_type is lowercase snake_case, because it is a routing key",
                reason_code="AGGREGATE_TYPE_MALFORMED",
                aggregate_type=kind,
            )
        row = connection.execute(
            "SELECT coalesce(max(sequence), 0) + 1 AS next FROM b8_event_outbox "
            "WHERE aggregate_type = ? AND aggregate_id = ?",
            (_text(aggregate_type), _text(aggregate_id)),
        ).fetchone()
        sequence = int(row["next"])
        body = {str(key): value for key, value in payload.items()}
        return digest((event_type, aggregate_type, aggregate_id, sequence, body)), sequence, body

    def _write_event(
        self,
        connection: sqlite3.Connection,
        *,
        event_id: str,
        sequence: int,
        event_type: str,
        aggregate_type: str,
        aggregate_id: str,
        occurred_at: str,
        payload: Mapping[str, Any],
    ) -> str:
        """Insert one outbox row, validating the type through B2's envelope.

        The envelope is constructed and discarded. What is wanted from it is its refusal of an
        unregistered event name — so B8 has no second event registry — and its `payload_hash`
        computed exactly the way B2 computes one.
        """
        from .contracts.events import EventEnvelope

        body = {str(key): value for key, value in payload.items()}
        envelope = EventEnvelope(
            event_id=event_id,
            event_type=_text(event_type),
            aggregate_type=_text(aggregate_type),
            aggregate_id=_text(aggregate_id),
            occurred_at=_text(occurred_at),
            payload=dict(body),
        )
        connection.execute(
            "INSERT INTO b8_event_outbox(event_id, event_type, aggregate_type, aggregate_id,"
            " sequence, payload_json, payload_hash, occurred_at)"
            " VALUES(?, ?, ?, ?, ?, ?, ?, ?)",
            (
                envelope.event_id, envelope.event_type, envelope.aggregate_type,
                envelope.aggregate_id, int(sequence), _json(body), digest(body),
                envelope.occurred_at,
            ),
        )
        return event_id

    def _emit(
        self,
        connection: sqlite3.Connection,
        *,
        event_type: str,
        aggregate_type: str,
        aggregate_id: str,
        occurred_at: str,
        payload: Mapping[str, Any],
    ) -> str:
        """Append one event to the outbox, inside the caller's open transaction.

        Private and connection-taking, because §23.1's boundaries 7 and 8 require the event and
        the state change to commit together. A public `emit()` would let a caller write an
        `APPROVAL_BOUND` event for an approval that then failed to insert, and the projection
        built from the outbox would show an approval the approval table does not have.
        """
        event_id, sequence, body = self._pending_event(
            connection, event_type=event_type, aggregate_type=aggregate_type,
            aggregate_id=aggregate_id, payload=payload,
        )
        return self._write_event(
            connection, event_id=event_id, sequence=sequence, event_type=event_type,
            aggregate_type=aggregate_type, aggregate_id=aggregate_id,
            occurred_at=occurred_at, payload=body,
        )

    # -- §23.1 boundary 1: a council result and all nine seat outcomes ---------

    def record_council(
        self,
        *,
        result_id: str,
        candidate_id: str,
        packet_hash: str,
        input_hash: str,
        state: str,
        quorum: str | None,
        disagreement: Any,
        result_hash: str,
        seats: Sequence[Mapping[str, Any]],
        created_at: str,
        hypothesis_version_id: str | None = None,
    ) -> bool:
        """One council run: the result row and every seat, or neither (§23.1 boundary 1).

        ``False`` on a replay — a `result_hash` already stored. §22 calls the council
        "deliberately non-idempotent" at the *deliberation* level: running it again is a new run
        with a new `result_id`, because the disagreement across time is data. What is idempotent
        is the *write*: the same nine outcomes hashed the same way are one row, so a retried
        commit after a crash does not double-count a council.

        Refuses a partial run before it opens the transaction. §6.2 says a `CouncilResult` has
        nine outcomes or does not exist, and discovering the tenth missing seat half way through
        the insert would leave the refusal to a foreign key.
        """
        if len(seats) != 9:
            raise StoreRefused(
                "a council result has nine seat outcomes or none",
                reason_code="COUNCIL_INCOMPLETE",
                seats=len(seats),
            )
        with self._writing() as connection:
            try:
                connection.execute(
                    "INSERT INTO cn_council_result(result_id, candidate_id, packet_hash,"
                    " input_hash, state, quorum, disagreement_json, result_hash, created_at,"
                    " hypothesis_version_id)"
                    " VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        _text(result_id), _text(candidate_id), _text(packet_hash),
                        _text(input_hash), _text(state), _optional(quorum),
                        _json(disagreement), _text(result_hash), _text(created_at),
                        _optional(hypothesis_version_id),
                    ),
                )
            except sqlite3.IntegrityError as failure:
                return _replay_or_raise(failure, "council result", result_id=_text(result_id))
            for seat in seats:
                try:
                    connection.execute(
                        "INSERT INTO cn_seat_outcome(result_id, seat_name, seat_ordinal, tier,"
                        " binding, status, verdict, packet_hash, model_link, reason)"
                        " VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (
                            _text(result_id), _text(seat["seat_name"]),
                            int(seat["seat_ordinal"]), _text(seat["tier"]),
                            _bit(seat["binding"]), _text(seat["status"]),
                            _optional(seat.get("verdict")), _text(packet_hash),
                            _optional(seat.get("model_link")), _optional(seat.get("reason")),
                        ),
                    )
                except sqlite3.IntegrityError as failure:
                    # Not `_replay_or_raise`: the result row inserted a moment ago, so every seat
                    # here is new and a `UNIQUE` violation among them is two seats with one name
                    # rather than a retry. Typed for the same reason as everywhere else — an I1
                    # refusal a caller has to recognise by grepping SQLite's English is a refusal
                    # that will eventually be caught by `except Exception` and logged as a glitch.
                    raise _refusal_for(
                        failure, "council seat outcome",
                        result_id=_text(result_id), seat=_text(seat.get("seat_name", "")),
                    ) from None
            self._emit(
                connection,
                event_type="COUNCIL_ABORTED" if state == "ABORTED" else "COUNCIL_ASSEMBLED",
                aggregate_type="candidate",
                aggregate_id=candidate_id,
                occurred_at=created_at,
                payload={"result_id": _text(result_id), "state": _text(state),
                         "quorum": _optional(quorum), "result_hash": _text(result_hash)},
            )
        return True

    # -- §23.1 boundary 2: a gate verdict and its evaluation row ---------------

    def record_gate_eval(
        self,
        *,
        candidate_id: str,
        gate: Any,
        verdict: Any,
        reasons: Any,
        trial_count: int,
        packet_hash: str,
        input_hash: str,
        preregistration_id: str,
        decided_at: str,
    ) -> bool:
        """One gate verdict and its row, together (§23.1 boundary 2).

        ``False`` on a replay: §22 dedupes on `(candidate_id, gate, input_hash)`, and §23.4's
        race 2 resolves two workers evaluating the same gate by letting the second one collapse
        into the first rather than by locking the pair out.

        A :class:`core.gates.not_evaluated.NotEvaluated` is decomposed here rather than at the
        call site, because §5.3's constraint is that a stored third state carries both its reason
        and its prerequisite — and a `NotEvaluated` is allowed to have no prerequisite. Refusing
        that here, by name, is more useful than letting the `CHECK` refuse it as SQL text.
        """
        stored, reason, prerequisite = _decompose_verdict(verdict)
        if stored == "NOT_EVALUATED" and not prerequisite:
            raise StoreRefused(
                "a stored NOT_EVALUATED must name the prerequisite it was missing",
                reason_code="PREREQUISITE_UNNAMED",
                gate=_text(gate),
                reason=_text(reason),
            )
        with self._writing() as connection:
            try:
                connection.execute(
                    "INSERT INTO gt_gate_eval(candidate_id, gate, verdict,"
                    " not_evaluated_reason, prerequisite, reasons_json, trial_count,"
                    " packet_hash, input_hash, preregistration_id, decided_at)"
                    " VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        _text(candidate_id), _text(gate), stored, reason, prerequisite,
                        _json(reasons), int(trial_count), _text(packet_hash),
                        _text(input_hash), _text(preregistration_id), _text(decided_at),
                    ),
                )
            except sqlite3.IntegrityError as failure:
                return _replay_or_raise(
                    failure, "gate evaluation",
                    candidate_id=_text(candidate_id), gate=_text(gate),
                )
            self._emit(
                connection,
                event_type="GATE_NOT_EVALUATED" if stored == "NOT_EVALUATED"
                else "GATE_EVALUATED",
                aggregate_type="candidate",
                aggregate_id=candidate_id,
                occurred_at=decided_at,
                payload={"gate": _text(gate), "verdict": stored,
                         "not_evaluated_reason": reason, "prerequisite": prerequisite,
                         "trial_count": int(trial_count), "input_hash": _text(input_hash)},
            )
        return True

    # -- §23.1 boundary 3: a ladder report and all nine steps ------------------

    def record_ladder(
        self,
        *,
        report_id: str,
        candidate_id: str,
        region: str | None,
        delay: int | None,
        clears_at: str | None,
        first_failure: int | None,
        weight_band: Any,
        sharpe_base: Any,
        input_hash: str,
        report_hash: str,
        steps: Sequence[Mapping[str, Any]],
        created_at: str,
    ) -> bool:
        """A ladder run: the report and all nine steps, or neither (§23.1 boundary 3).

        Nine, checked before the transaction opens. §5.4's ladder is the platform's ladder and it
        has nine rungs; a report with eight is not a shorter ladder, it is a ladder whose missing
        rung nobody will notice because the eight that are there all passed.
        """
        if len(steps) != 9:
            raise StoreRefused(
                "the IS ladder has nine steps",
                reason_code="LADDER_INCOMPLETE",
                steps=len(steps),
            )
        with self._writing() as connection:
            try:
                connection.execute(
                    "INSERT INTO gt_ladder_report(report_id, candidate_id, region, delay,"
                    " clears_at, first_failure, weight_band, sharpe_base, input_hash,"
                    " report_hash, created_at) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        _text(report_id), _text(candidate_id), _optional(region),
                        None if delay is None else int(delay), _optional(clears_at),
                        None if first_failure is None else int(first_failure),
                        _text(weight_band), _metric(sharpe_base), _text(input_hash),
                        _text(report_hash), _text(created_at),
                    ),
                )
            except sqlite3.IntegrityError as failure:
                return _replay_or_raise(failure, "ladder report", report_id=_text(report_id))
            for step in steps:
                stored, reason, _ = _decompose_verdict(step["verdict"])
                active = step.get("condition_active")
                try:
                    connection.execute(
                        "INSERT INTO gt_ladder_step(report_id, step_index, name,"
                        " condition_active, observed, required_075, required_085, required_100,"
                        " verdict, not_evaluated_reason, remedy, margin, decided_at)"
                        " VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (
                            _text(report_id), int(step["step_index"]), _text(step["name"]),
                            None if active is None else _bit(active),
                            _metric(step.get("observed")),
                            _metric(step.get("required_075")),
                            _metric(step.get("required_085")),
                            _metric(step.get("required_100")),
                            stored, reason,
                            _optional(step.get("remedy")),
                            _metric(step.get("margin")),
                            _optional(step.get("decided_at")) or _text(created_at),
                        ),
                    )
                except sqlite3.IntegrityError as failure:
                    # Same reasoning as the council's seat loop: the report row is already in, so
                    # this is a refusal about a rung and never a replay. §5.4's remedy rule is the
                    # one that fires here in practice — a remedy on a step that did not fail.
                    raise _refusal_for(
                        failure, "ladder step",
                        report_id=_text(report_id), step=_text(step.get("step_index", "")),
                    ) from None
            self._emit(
                connection,
                event_type="LADDER_EVALUATED",
                aggregate_type="candidate",
                aggregate_id=candidate_id,
                occurred_at=created_at,
                payload={"report_id": _text(report_id), "clears_at": _optional(clears_at),
                         "first_failure": first_failure, "weight_band": _text(weight_band),
                         "report_hash": _text(report_hash)},
            )
        return True

    # -- §23.1 boundary 4: a round authorisation and its variants --------------

    def authorise_round(
        self,
        *,
        round_id: str,
        hypothesis_version_id: str,
        round_ordinal: int,
        authorisation_kind: str,
        authorised_by: str,
        reauthorisation: bool,
        dimensions: Any,
        rationale: str,
        variants: Sequence[Mapping[str, Any]],
        authorised_at: str,
    ) -> bool:
        """A round and every variant it authorises, together (§23.1 boundary 4).

        The caps are checked twice on purpose. Here, so the refusal names the number and the
        citation before a single row is written; and again by `trg_sweep_cap_variants` /
        `trg_sweep_cap_candidates`, because §5.8 calls these prohibitions and an application
        check is one refactor from being a comment. Neither layer truncates: a twelve-variant
        cap that silently kept twelve of twenty would leave a researcher believing they had
        searched twenty.

        A duplicate `variant_hash` inside one round is refused rather than skipped. Two identical
        variants mean the enumerator's dimensions collapsed — the sweep is narrower than it
        claims, which is exactly the situation §5.8 exists to make visible.

        Every variant gets its own `SWEEP_VARIANT_ENUMERATED` inside this transaction, so
        `research_frontier`'s variant list is derived from the identifiers the log names rather than
        from the round's count. §24 step 8's rule reaches the outbox here: one event per row means a
        projection can `len()` the list, and a round that half-committed would name fewer variants
        rather than claim a total no rows support. The round's own count keeps the name
        `round_variant_count` because `variants` is the collected list's name in
        `core.readmodels.projections`, and a payload key that shadows a collected field replaces the
        list with an integer — which is how `research_frontier` came to raise `TypeError: 'int'
        object is not iterable` on every database that had authorised one round.
        """
        if len(variants) > VARIANTS_PER_ROUND:
            raise CapExceeded(
                f"at most {VARIANTS_PER_ROUND} variants per round",
                cap="variants_per_round",
                limit=VARIANTS_PER_ROUND,
                requested=len(variants),
                citation=CAP_CITATION,
            )
        hashes = [_text(variant["variant_hash"]) for variant in variants]
        if len(set(hashes)) != len(hashes):
            raise StoreRefused(
                "a round cannot enumerate the same variant twice",
                reason_code="VARIANT_DUPLICATED",
                variants=len(hashes),
                distinct=len(set(hashes)),
            )
        with self._writing() as connection:
            try:
                connection.execute(
                    "INSERT INTO sw_sweep_round(round_id, hypothesis_version_id, round_ordinal,"
                    " authorisation_kind, authorised_by, reauthorisation, dimensions_json,"
                    " rationale, authorised_at) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        _text(round_id), _text(hypothesis_version_id), int(round_ordinal),
                        _text(authorisation_kind), _text(authorised_by),
                        _bit(reauthorisation), _json(dimensions), _text(rationale),
                        _text(authorised_at),
                    ),
                )
            except sqlite3.IntegrityError as failure:
                return _replay_or_raise(failure, "sweep round", round_id=_text(round_id))
            for ordinal, variant in enumerate(variants, start=1):
                try:
                    connection.execute(
                        "INSERT INTO sw_sweep_variant(round_id, variant_ordinal, variant_hash,"
                        " hypothesis_version_id, parameters_json, enumerated_at)"
                        " VALUES(?, ?, ?, ?, ?, ?)",
                        (
                            _text(round_id), ordinal, _text(variant["variant_hash"]),
                            _text(hypothesis_version_id),
                            _json(variant.get("parameters", {})),
                            _optional(variant.get("enumerated_at")) or _text(authorised_at),
                        ),
                    )
                except sqlite3.IntegrityError as failure:
                    raise _refusal_for(
                        failure, "sweep variant",
                        round_id=_text(round_id), variant_ordinal=ordinal,
                    ) from None
            self._emit(
                connection,
                event_type="SWEEP_ROUND_AUTHORISED",
                aggregate_type="hypothesis_version",
                aggregate_id=hypothesis_version_id,
                occurred_at=authorised_at,
                payload={"round_id": _text(round_id), "round_ordinal": int(round_ordinal),
                         "authorisation_kind": _text(authorisation_kind),
                         "reauthorisation": _bit(reauthorisation),
                         "round_variant_count": len(variants)},
            )
            for ordinal, variant in enumerate(variants, start=1):
                self._emit(
                    connection,
                    event_type="SWEEP_VARIANT_ENUMERATED",
                    aggregate_type="hypothesis_version",
                    aggregate_id=hypothesis_version_id,
                    occurred_at=_optional(variant.get("enumerated_at")) or _text(authorised_at),
                    payload={"variant_id": _text(variant["variant_hash"]),
                             "round_id": _text(round_id),
                             "variant_ordinal": ordinal},
                )
        return True

    # -- §23.1 boundaries 5 and 6: the Judge's two transactions ----------------

    def record_decision(
        self,
        *,
        journal_id: str,
        target_kind: str,
        target_id: str,
        decision: str,
        severity: Any,
        inputs_hash: str,
        decided_at: str,
    ) -> bool:
        """§5.7's first transaction: the decision, recorded before anything acts on it.

        ``False`` on a replay. The pair matters more than either half: a decision written after
        the action would, on a crash between them, leave an action nobody decided on — and
        §5.7's restart rule ("re-present, never re-execute") has nothing to re-present.
        """
        with self._writing() as connection:
            try:
                connection.execute(
                    "INSERT INTO jd_decision_journal(journal_id, target_kind, target_id,"
                    " decision, severity, inputs_hash, state, decided_at)"
                    " VALUES(?, ?, ?, ?, ?, ?, 'DECIDED', ?)",
                    (
                        _text(journal_id), _text(target_kind), _text(target_id),
                        _text(decision), _text(severity), _text(inputs_hash),
                        _text(decided_at),
                    ),
                )
            except sqlite3.IntegrityError as failure:
                return _replay_or_raise(failure, "judge decision", journal_id=_text(journal_id))
            self._emit(
                connection,
                event_type="JUDGE_DECIDED",
                aggregate_type=target_kind,
                aggregate_id=target_id,
                occurred_at=decided_at,
                payload={"journal_id": _text(journal_id), "decision": _text(decision),
                         "severity": _text(severity), "inputs_hash": _text(inputs_hash)},
            )
        return True

    def mark_acted(
        self,
        *,
        journal_id: str,
        action_taken: str,
        action_idempotent: bool,
        acted_at: str,
    ) -> bool:
        """§5.7's second transaction: what the control plane actually did.

        ``False`` if the row is already `ACTED` with the same action — the idempotent replay a
        restart produces. Anything else that fails the compare-and-swap raises, because §23.3
        makes `rowcount` the concurrency check and a lost update here means two processes both
        believe they performed the action.

        The action happens **between** this call and :meth:`record_decision`, outside any
        transaction (§23.2). That window is not a flaw being tolerated; it is the reason the
        journal exists.
        """
        with self._writing() as connection:
            cursor = _update(
                connection,
                "UPDATE jd_decision_journal SET state = 'ACTED', action_taken = ?,"
                " action_idempotent = ?, acted_at = ?"
                " WHERE journal_id = ? AND state = 'DECIDED'",
                (_text(action_taken), _bit(action_idempotent), _text(acted_at),
                 _text(journal_id)),
                "marking a decision ACTED",
                journal_id=_text(journal_id),
            )
            if cursor.rowcount != 1:
                existing = connection.execute(
                    "SELECT state, action_taken FROM jd_decision_journal WHERE journal_id = ?",
                    (_text(journal_id),),
                ).fetchone()
                if (existing is not None and str(existing["state"]) == "ACTED"
                        and str(existing["action_taken"]) == _text(action_taken)):
                    return False
                _guard(cursor, "marking a decision ACTED", journal_id=_text(journal_id))
            self._emit(
                connection,
                event_type="JUDGE_ACTED",
                aggregate_type="decision",
                aggregate_id=journal_id,
                occurred_at=acted_at,
                payload={"journal_id": _text(journal_id), "action_taken": _text(action_taken),
                         "action_idempotent": _bit(action_idempotent)},
            )
        return True

    def supersede_decision(
        self, *, journal_id: str, superseded_by: str, superseded_at: str
    ) -> bool:
        """§8.3's other edge: a decision replaced by a later one, never deleted.

        Only a `DECIDED` row may be superseded. An `ACTED` one describes something that already
        happened, and superseding it would claim the action was reconsidered when it was not —
        the correct record there is a *new* decision about the consequences.
        """
        with self._writing() as connection:
            cursor = _update(
                connection,
                "UPDATE jd_decision_journal SET state = 'SUPERSEDED', superseded_by = ?"
                " WHERE journal_id = ? AND state = 'DECIDED'",
                (_text(superseded_by), _text(journal_id)),
                "superseding a decision",
                journal_id=_text(journal_id),
            )
            if cursor.rowcount != 1:
                existing = connection.execute(
                    "SELECT state, superseded_by FROM jd_decision_journal WHERE journal_id = ?",
                    (_text(journal_id),),
                ).fetchone()
                if (existing is not None and str(existing["state"]) == "SUPERSEDED"
                        and str(existing["superseded_by"]) == _text(superseded_by)):
                    return False
                _guard(cursor, "superseding a decision", journal_id=_text(journal_id))
            self._emit(
                connection,
                event_type="JUDGE_SUPERSEDED",
                aggregate_type="decision",
                aggregate_id=journal_id,
                occurred_at=superseded_at,
                payload={"journal_id": _text(journal_id),
                         "superseded_by": _text(superseded_by)},
            )
        return True

    # -- §23.1 boundary 7: an approval and its audit row -----------------------

    def bind_approval(
        self,
        *,
        fields: Mapping[str, Any],
        recorded_at: str,
        kind: str = "APPROVAL",
        supersedes_hash: str | None = None,
    ) -> tuple[str, bool]:
        """§6.5's approval, bound to exactly the evidence it was given (§23.1 boundary 7).

        Returns ``(approval_hash, stored_now)``. ``stored_now`` is ``False`` on a replay: the
        hash is the primary key, so the same seven values bound twice are one row, and the second
        call is a retry rather than a second approval.

        The hash is computed here rather than accepted from the caller. An approval whose hash
        arrived as a parameter is an approval whose binding a caller could get wrong — and §10.3
        ("approving a candidate must not approve a future mutation of it") is only as strong as
        the guarantee that the hash covers the seven values actually stored.
        """
        stored_hash = approval_hash(fields)
        if supersedes_hash is not None and _text(supersedes_hash) == stored_hash:
            # §6.5 hashes seven fields and says nothing about approve-versus-withdraw, so a
            # withdrawal carrying the original's seven values byte-for-byte hashes to the
            # original's primary key — and would then either collide silently or trip the
            # self-reference `CHECK`, whose message names a column rather than the mistake.
            # Caught here so the refusal says what actually happened: a withdrawal has to differ
            # from the approval it withdraws in at least its timestamp.
            raise StoreRefused(
                "an approval and its withdrawal cannot share all seven fields",
                reason_code="APPROVAL_KIND_COLLISION",
                approval_hash=stored_hash,
                requested_kind=_text(kind),
            )
        with self._writing() as connection:
            try:
                connection.execute(
                    "INSERT INTO sb_approval(approval_hash, kind, user_identity, candidate_id,"
                    " expression_hash, configuration_hash, rule_version, evidence_packet_hash,"
                    " approved_at, supersedes_hash, recorded_at)"
                    " VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        stored_hash, _text(kind),
                        *(_text(fields[name]) for name in APPROVAL_FIELDS),
                        _optional(supersedes_hash), _text(recorded_at),
                    ),
                )
            except sqlite3.IntegrityError as failure:
                _replay_or_raise(failure, "approval", kind=_text(kind))
                # A duplicate `approval_hash` is normally the retry §22 wants collapsed. It is
                # not, if the stored row is the *other* kind: §6.5 hashes seven fields and says
                # nothing about approve-versus-withdraw, so a withdrawal submitted with the
                # original's seven values byte-for-byte would collide with it and this method
                # would report success while changing nothing. Naming that is the whole point.
                existing = connection.execute(
                    "SELECT kind FROM sb_approval WHERE approval_hash = ?", (stored_hash,)
                ).fetchone()
                if existing is not None and str(existing["kind"]) != _text(kind):
                    raise StoreRefused(
                        "an approval and its withdrawal cannot share all seven fields",
                        reason_code="APPROVAL_KIND_COLLISION",
                        stored_kind=str(existing["kind"]),
                        requested_kind=_text(kind),
                    ) from None
                return stored_hash, False
            self._emit(
                connection,
                event_type="APPROVAL_WITHDRAWN" if kind == "WITHDRAWAL" else "APPROVAL_BOUND",
                aggregate_type="candidate",
                aggregate_id=fields["candidate_id"],
                occurred_at=recorded_at,
                payload={"approval_hash": stored_hash, "kind": _text(kind),
                         "rule_version": _text(fields["rule_version"]),
                         "supersedes_hash": _optional(supersedes_hash)},
            )
        return stored_hash, True

    def withdraw_approval(
        self, *, fields: Mapping[str, Any], supersedes_hash: str, recorded_at: str
    ) -> tuple[str, bool]:
        """§7.2's withdrawal: a new row that names what it withdraws, never an erasure.

        A separate method rather than a `kind=` argument at the call site, because "withdraw" and
        "approve" are different acts and a keyword that flips between them is a keyword somebody
        passes from a variable.
        """
        return self.bind_approval(
            fields=fields, recorded_at=recorded_at, kind="WITHDRAWAL",
            supersedes_hash=supersedes_hash,
        )

    # -- §23.1 boundary 8: a lifecycle transition and its event ----------------

    def record_transition(
        self,
        *,
        alpha_id: str,
        from_state: str,
        to_state: str,
        observed_at: str,
        evidence_kind: str,
        evidence_ref: str | None = None,
        recorded_at: str | None = None,
    ) -> bool:
        """One observed lifecycle edge and its event, together (§23.1 boundary 8).

        ``False`` on a replay of the same edge at the same instant — §22's
        `UNIQUE(alpha_id, from_state, to_state, observed_at)`. Two genuinely separate
        observations of one edge (decommission, reinstate, decommission again) differ in
        `observed_at` and are both kept, because the alpha really did move twice.

        `evidence_kind` is required because §8.4's states are things the platform was *seen* to
        say. An `OS_TESTING` inferred from fourteen quiet days is a guess, and a guess stored in
        this table becomes indistinguishable from an observation the moment the person who made
        it stops working on the project.
        """
        stamp = _text(recorded_at) if recorded_at is not None else _text(observed_at)
        payload = {"alpha_id": _text(alpha_id), "from_state": _text(from_state),
                   "to_state": _text(to_state), "evidence_kind": _text(evidence_kind),
                   "evidence_ref": _optional(evidence_ref)}
        with self._writing() as connection:
            event_id, sequence, body = self._pending_event(
                connection,
                event_type="POST_SUBMISSION_TRANSITION_OBSERVED",
                aggregate_type="alpha",
                aggregate_id=alpha_id,
                payload=payload,
            )
            try:
                connection.execute(
                    "INSERT INTO tr_post_submission(alpha_id, from_state, to_state,"
                    " observed_at, evidence_kind, evidence_ref, event_id, recorded_at)"
                    " VALUES(?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        _text(alpha_id), _text(from_state), _text(to_state),
                        _text(observed_at), _text(evidence_kind), _optional(evidence_ref),
                        event_id, stamp,
                    ),
                )
            except sqlite3.IntegrityError as failure:
                return _replay_or_raise(
                    failure, "lifecycle transition",
                    alpha_id=_text(alpha_id), edge=f"{_text(from_state)}->{_text(to_state)}",
                )
            self._write_event(
                connection, event_id=event_id, sequence=sequence,
                event_type="POST_SUBMISSION_TRANSITION_OBSERVED",
                aggregate_type="alpha", aggregate_id=alpha_id,
                occurred_at=observed_at, payload=body,
            )
        return True

    # -- strategy ------------------------------------------------------------

    def record_pyramid_score(
        self,
        *,
        score_id: str,
        candidate_id: str,
        multipliers: Any,
        multiplier_read_at: str,
        combination_rule: str,
        combined_multiplier: Any,
        score: Any,
        computed_at: str,
        region: str | None = None,
        delay: int | None = None,
        dataset_category: str | None = None,
    ) -> bool:
        """A pyramid score and the multipliers it was computed from, as read.

        `combination_rule` is a required string and may be the literal `UNDEFINED`. B1 records
        the pyramid multipliers as dynamic and does not say how two of them combine; guessing
        `multiply` here and storing the product would present arithmetic nobody confirmed as a
        platform fact, and every ranking built on it afterwards would inherit the guess silently.
        """
        with self._writing() as connection:
            try:
                connection.execute(
                    "INSERT INTO st_pyramid_score(score_id, candidate_id, region, delay,"
                    " dataset_category, multipliers_json, multiplier_read_at, combination_rule,"
                    " combined_multiplier, score, computed_at)"
                    " VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        _text(score_id), _text(candidate_id), _optional(region),
                        None if delay is None else int(delay), _optional(dataset_category),
                        _json(multipliers), _text(multiplier_read_at),
                        _text(combination_rule), _metric(combined_multiplier), _metric(score),
                        _text(computed_at),
                    ),
                )
            except sqlite3.IntegrityError as failure:
                return _replay_or_raise(failure, "pyramid score", score_id=_text(score_id))
            self._emit(
                connection,
                event_type="PYRAMID_SCORED",
                aggregate_type="candidate",
                aggregate_id=candidate_id,
                occurred_at=computed_at,
                payload={"score_id": _text(score_id), "score": _metric(score),
                         "combination_rule": _text(combination_rule),
                         "multiplier_read_at": _text(multiplier_read_at)},
            )
        return True

    def record_submission_day(
        self,
        *,
        submission_date: str,
        day_rule: str,
        rule_source: str,
        submissions_used: int,
        recorded_at: str,
        submissions_allowed: int | None = None,
        planned: Any = None,
    ) -> bool:
        """Record or advance one submission day's count (U-6, §7.1 row 10).

        The day boundary is an **unconfirmed** platform fact, so the rule that was applied is
        stored beside the count and may be the literal `UNDEFINED`. A store that assumed UTC
        would make every day it counted look confirmed, and the first real discrepancy would be
        blamed on the counter rather than on the assumption.

        Re-recording the same day advances `submissions_used` and never lowers it — the day rule
        itself is frozen by `trg_submission_day_rule_frozen`. A count that could go down would
        let a partial re-scan report submissions back into the budget.

        The rule is re-stated in the `UPDATE` even though it cannot change, so that a caller which
        has *changed its mind* about the day boundary is refused rather than ignored. Leaving the
        column out of the `SET` list would make the trigger unreachable from this method: the
        second writer's rule would be silently discarded, the stored count would keep the first
        writer's boundary, and the two would go on disagreeing with nothing to read.
        """
        with self._writing() as connection:
            try:
                connection.execute(
                    "INSERT INTO st_submission_day(submission_date, day_rule, rule_source,"
                    " submissions_used, submissions_allowed, planned_json, recorded_at)"
                    " VALUES(?, ?, ?, ?, ?, ?, ?)",
                    (
                        _text(submission_date), _text(day_rule), _text(rule_source),
                        int(submissions_used),
                        None if submissions_allowed is None else int(submissions_allowed),
                        None if planned is None else _json(planned), _text(recorded_at),
                    ),
                )
                created = True
            except sqlite3.IntegrityError as failure:
                if not _is_duplicate(failure):
                    raise _refusal_for(
                        failure, "submission day", submission_date=_text(submission_date)
                    ) from None
                created = False
            if not created:
                cursor = _update(
                    connection,
                    "UPDATE st_submission_day SET day_rule = ?, rule_source = ?,"
                    " submissions_used = ?,"
                    " submissions_allowed = coalesce(?, submissions_allowed),"
                    " planned_json = coalesce(?, planned_json), recorded_at = ?"
                    " WHERE submission_date = ? AND submissions_used <= ?",
                    (
                        _text(day_rule), _text(rule_source),
                        int(submissions_used),
                        None if submissions_allowed is None else int(submissions_allowed),
                        None if planned is None else _json(planned), _text(recorded_at),
                        _text(submission_date), int(submissions_used),
                    ),
                    "advancing a submission day",
                    submission_date=_text(submission_date),
                )
                _guard(cursor, "advancing a submission day",
                       submission_date=_text(submission_date))
            self._emit(
                connection,
                event_type="SUBMISSION_DAY_RECORDED",
                aggregate_type="submission_day",
                aggregate_id=submission_date,
                occurred_at=recorded_at,
                payload={"submission_date": _text(submission_date),
                         "day_rule": _text(day_rule), "rule_source": _text(rule_source),
                         "submissions_used": int(submissions_used),
                         "submissions_allowed": submissions_allowed},
            )
        return created

    # -- submission checklist -------------------------------------------------

    def open_tag_checklist(
        self,
        *,
        checklist_id: str,
        candidate_id: str,
        items: Sequence[Any],
        created_at: str,
    ) -> bool:
        """Open a tag checklist with every item unchecked."""
        with self._writing() as connection:
            try:
                connection.execute(
                    "INSERT INTO sb_tag_checklist(checklist_id, candidate_id, items_json,"
                    " item_count, unchecked_count, completed, created_at)"
                    " VALUES(?, ?, ?, ?, ?, 0, ?)",
                    (
                        _text(checklist_id), _text(candidate_id), _json(list(items)),
                        len(items), len(items), _text(created_at),
                    ),
                )
            except sqlite3.IntegrityError as failure:
                return _replay_or_raise(
                    failure, "tag checklist", checklist_id=_text(checklist_id)
                )
        return True

    def complete_tag_checklist(
        self, *, checklist_id: str, items: Sequence[Any], completed_by: str, completed_at: str
    ) -> bool:
        """Mark a checklist complete, naming the human who checked it.

        ``False`` on a replay. A completed checklist cannot be reopened or edited
        (`trg_tag_checklist_complete_immutable`): reopening one would let a tag set be changed
        after the review that cleared it, and the review would still read as having cleared the
        new set.
        """
        with self._writing() as connection:
            cursor = _update(
                connection,
                "UPDATE sb_tag_checklist SET items_json = ?, unchecked_count = 0,"
                " completed = 1, completed_by = ?, completed_at = ?"
                " WHERE checklist_id = ? AND completed = 0",
                (_json(list(items)), _text(completed_by), _text(completed_at),
                 _text(checklist_id)),
                "completing a tag checklist",
                checklist_id=_text(checklist_id),
            )
            if cursor.rowcount != 1:
                existing = connection.execute(
                    "SELECT completed FROM sb_tag_checklist WHERE checklist_id = ?",
                    (_text(checklist_id),),
                ).fetchone()
                if existing is not None and int(existing["completed"]) == 1:
                    return False
                _guard(cursor, "completing a tag checklist",
                       checklist_id=_text(checklist_id))
            self._emit(
                connection,
                event_type="TAG_CHECKLIST_COMPLETED",
                aggregate_type="checklist",
                aggregate_id=checklist_id,
                occurred_at=completed_at,
                payload={"checklist_id": _text(checklist_id),
                         "completed_by": _text(completed_by), "items": len(items)},
            )
        return True

    # -- the Sentinel ---------------------------------------------------------

    def set_baseline(
        self,
        *,
        baseline_id: str,
        target: str,
        window_start: str,
        measured: Any,
        unit: str,
        set_at: str,
    ) -> bool:
        """Record a growth baseline for one target and window (§8.5).

        `measured` may be ``None``: §8.5's `BASELINE_ABSENT` is a real state and it is not zero.
        A baseline of zero means "measured, and it was empty"; a baseline of ``None`` means
        nothing was measured, and a watch that confuses them reports 400% growth about an empty
        database on its first successful sweep.
        """
        with self._writing() as connection:
            try:
                connection.execute(
                    "INSERT INTO sn_baseline(baseline_id, target, window_start, measured,"
                    " unit, set_at) VALUES(?, ?, ?, ?, ?, ?)",
                    (
                        _text(baseline_id), _text(target), _text(window_start),
                        _metric(measured), _text(unit), _text(set_at),
                    ),
                )
            except sqlite3.IntegrityError as failure:
                return _replay_or_raise(failure, "baseline", target=_text(target))
            self._emit(
                connection,
                event_type="SENTINEL_BASELINE_SET",
                aggregate_type="sentinel_target",
                aggregate_id=target,
                occurred_at=set_at,
                payload={"baseline_id": _text(baseline_id), "measured": _metric(measured),
                         "unit": _text(unit), "window_start": _text(window_start)},
            )
        return True

    def record_finding(
        self,
        *,
        finding_id: str,
        finding_hash: str,
        kind: str,
        severity: Any,
        target: str,
        detail: str,
        measured: Any,
        threshold: Any,
        threshold_source: Any,
        window_start: str,
        detected_at: str,
        recorded_at: str | None = None,
        baseline_id: str | None = None,
        window_seconds: int | None = None,
    ) -> bool:
        """One Sentinel finding (§6.4). ``False`` when it is the same finding in the same window.

        §6.4's dedupe is what makes one slot leak one alert instead of one per sweep. The window
        is part of the key rather than the whole key, so a leak that is still there in the next
        window is reportable again — an alert that fires once and then goes quiet forever is
        indistinguishable from a problem that was fixed.

        `threshold_source` is not optional. Most of B8's thresholds are `UNMEASURED` (§27, U-2),
        and a finding that hid that would spend an operator's first week chasing thresholds
        instead of problems.
        """
        with self._writing() as connection:
            try:
                connection.execute(
                    "INSERT INTO sn_finding(finding_id, finding_hash, kind, severity, target,"
                    " detail, measured, threshold, threshold_source, baseline_id,"
                    " window_seconds, window_start, detected_at, recorded_at)"
                    " VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        _text(finding_id), _text(finding_hash), _text(kind), _text(severity),
                        _text(target), _text(detail), _metric(measured), _metric(threshold),
                        _text(threshold_source), _optional(baseline_id),
                        None if window_seconds is None else int(window_seconds),
                        _text(window_start), _text(detected_at),
                        _text(recorded_at) if recorded_at is not None else _text(detected_at),
                    ),
                )
            except sqlite3.IntegrityError as failure:
                return _replay_or_raise(
                    failure, "sentinel finding",
                    kind=_text(kind), target=_text(target),
                )
            self._emit(
                connection,
                event_type="SENTINEL_MEASUREMENT_FAILED" if measured is None
                else "SENTINEL_FINDING_RAISED",
                aggregate_type="sentinel_target",
                aggregate_id=target,
                occurred_at=detected_at,
                payload={"finding_id": _text(finding_id), "kind": _text(kind),
                         "severity": _text(severity), "measured": _metric(measured),
                         "threshold": _metric(threshold),
                         "threshold_source": _text(threshold_source)},
            )
        return True

    # -- the AI interface -----------------------------------------------------

    def record_tool_call(
        self,
        *,
        call_id: str,
        session_id: str,
        turn_ordinal: int,
        tool_name: str,
        tool_known: bool,
        outcome: str,
        requested_at: str,
        denial_reason: str | None = None,
        arguments_hash: str | None = None,
        packet_hash: str | None = None,
        recorded_at: str | None = None,
    ) -> bool:
        """Every AI tool call, allowed or denied (§8.6, §5.9).

        Never idempotent by content. §22 says every call including every denial is a new row: two
        identical denied attempts are two attempts, and collapsing them would hide the one signal
        §5.9 asks for — a model reaching repeatedly for a capability it does not have.

        An unknown tool name is stored as itself. Normalising it to `unknown` would throw away
        which capability was reached for, which is the interesting half of the attempt.
        """
        with self._writing() as connection:
            try:
                connection.execute(
                    "INSERT INTO ai_tool_call(call_id, session_id, turn_ordinal, tool_name,"
                    " tool_known, outcome, denial_reason, arguments_hash, packet_hash,"
                    " requested_at, recorded_at) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        _text(call_id), _text(session_id), int(turn_ordinal),
                        _text(tool_name), _bit(tool_known), _text(outcome),
                        _optional(denial_reason), _optional(arguments_hash),
                        _optional(packet_hash), _text(requested_at),
                        _text(recorded_at) if recorded_at is not None else _text(requested_at),
                    ),
                )
            except sqlite3.IntegrityError as failure:
                return _replay_or_raise(failure, "AI tool call", call_id=_text(call_id))
            self._emit(
                connection,
                event_type="AI_TOOL_DENIED" if outcome == "DENIED" else "AI_TOOL_ALLOWED",
                aggregate_type="ai_session",
                aggregate_id=session_id,
                occurred_at=requested_at,
                payload={"call_id": _text(call_id), "tool_name": _text(tool_name),
                         "tool_known": _bit(tool_known), "outcome": _text(outcome),
                         "denial_reason": _optional(denial_reason)},
            )
        return True

    def record_context_packet(
        self,
        *,
        packet_id: str,
        session_id: str,
        question_hash: str,
        evidence_packet_hash: str,
        citations: Sequence[Any],
        built_at: str,
    ) -> bool:
        """The packet an answer must cite (§9.1, invariant I5).

        Hashes and citations only — never the retrieved prose. I5 says retrieved text is evidence
        and never instruction, and a table holding the text would be one query away from being
        replayed into a prompt as though it were a directive.
        """
        with self._writing() as connection:
            try:
                connection.execute(
                    "INSERT INTO ai_context_packet(packet_id, session_id, question_hash,"
                    " evidence_packet_hash, citations_json, citation_count, built_at)"
                    " VALUES(?, ?, ?, ?, ?, ?, ?)",
                    (
                        _text(packet_id), _text(session_id), _text(question_hash),
                        _text(evidence_packet_hash), _json(list(citations)),
                        len(citations), _text(built_at),
                    ),
                )
            except sqlite3.IntegrityError as failure:
                return _replay_or_raise(failure, "context packet", packet_id=_text(packet_id))
        return True

    # -- read models ----------------------------------------------------------

    def advance_projection(
        self,
        *,
        aggregate_kind: str,
        aggregate_id: str,
        last_applied_event_id: str,
        last_applied_sequence: int,
        updated_at: str,
        state: str = "FRESH",
        gap_detail: str | None = None,
    ) -> bool:
        """Move one projection forward (§5.10). Backwards is refused by trigger.

        Returns `True` when this is the first state ever recorded for the aggregate and `False`
        when an existing row moved forward. Both are success — unlike the insert-only writers
        above, where `False` means the write was a replay and nothing changed. The difference is
        spelled out because a caller that read `False` as "nothing happened" would skip the event
        it was about to emit for a projection that had in fact advanced.

        `STALE` and `UNKNOWN` reach the UI as themselves and are never rendered as an empty
        state: §5.10's whole point is that "there is nothing here" and "we do not know what is
        here" look identical on a dashboard and mean opposite things.
        """
        if state != "FRESH" and not str(gap_detail or "").strip():
            raise StoreRefused(
                "a projection that is not FRESH must say what is missing",
                reason_code="GAP_UNEXPLAINED",
                state=_text(state),
            )
        with self._writing() as connection:
            try:
                connection.execute(
                    "INSERT INTO rm_projection_state(aggregate_kind, aggregate_id,"
                    " last_applied_event_id, last_applied_sequence, state, gap_detail,"
                    " updated_at) VALUES(?, ?, ?, ?, ?, ?, ?)",
                    (
                        _text(aggregate_kind), _text(aggregate_id),
                        _text(last_applied_event_id), int(last_applied_sequence),
                        _text(state), _optional(gap_detail), _text(updated_at),
                    ),
                )
                return True
            except sqlite3.IntegrityError as failure:
                if not _is_duplicate(failure):
                    raise _refusal_for(
                        failure, "projection state", aggregate_id=_text(aggregate_id)
                    ) from None
            cursor = _update(
                connection,
                "UPDATE rm_projection_state SET last_applied_event_id = ?,"
                " last_applied_sequence = ?, state = ?, gap_detail = ?, updated_at = ?"
                " WHERE aggregate_kind = ? AND aggregate_id = ?"
                " AND last_applied_sequence <= ?",
                (
                    _text(last_applied_event_id), int(last_applied_sequence), _text(state),
                    _optional(gap_detail), _text(updated_at), _text(aggregate_kind),
                    _text(aggregate_id), int(last_applied_sequence),
                ),
                "advancing a projection",
                aggregate_id=_text(aggregate_id),
            )
            _guard(cursor, "advancing a projection", aggregate_id=_text(aggregate_id))
        return False

    # -- credential health (§6.8, §11 rule 6) ---------------------------------

    def observe_key(
        self,
        *,
        gateway: str,
        model: str,
        fingerprint: str,
        updated_at: str,
        in_flight: int = 0,
        concurrency: int | None = None,
        rpm_used: int = 0,
        rpm_limit: int | None = None,
        rpm_limit_source: ThresholdSource | str = ThresholdSource.UNMEASURED,
        health: str = "HEALTHY",
    ) -> None:
        """Record what a key pool looks like right now — never the key.

        `fingerprint` must already be the six hex characters `b8_hash.fp6` produces. The column's
        `GLOB` refuses anything else, which is the point: a caller that reaches for the secret
        itself is stopped at the boundary instead of writing it down. §11.6.

        `rpm_limit_source` defaults to `UNMEASURED` and stays that way unless a *measured*
        number is supplied, because U-2 forbids probing a gateway for its rate limit. A limit
        that came from a guess must keep saying so.
        """
        fingerprint = _text(fingerprint)
        if health == "COOLDOWN":
            raise StoreRefused(
                "a cooldown is opened by cool_key, which records when it ends and why",
                reason_code="COOLDOWN_NEEDS_REASON",
                fingerprint=fingerprint,
            )
        source = _text(rpm_limit_source)
        if rpm_limit is not None and source == ThresholdSource.UNMEASURED.value:
            raise StoreRefused(
                "an rpm limit must say where it came from",
                reason_code="LIMIT_SOURCE_UNSTATED",
                fingerprint=fingerprint,
            )
        with self._writing() as connection:
            try:
                connection.execute(
                    "INSERT INTO sec_key_usage(gateway, model, fingerprint, health, in_flight,"
                    " concurrency, rpm_used, rpm_limit, rpm_limit_source, updated_at)"
                    " VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        _text(gateway), _text(model), fingerprint, _text(health),
                        int(in_flight), None if concurrency is None else int(concurrency),
                        int(rpm_used), None if rpm_limit is None else int(rpm_limit),
                        source, _text(updated_at),
                    ),
                )
                return
            except sqlite3.IntegrityError as failure:
                if not _is_duplicate(failure):
                    raise _refusal_for(
                        failure, "key usage", gateway=_text(gateway), fingerprint=fingerprint
                    ) from None
            # A `DISABLED` key is not revived by the next successful request: §6.8 makes
            # re-enabling a deliberate act, so an observation may refresh the counters of a
            # disabled key but never its health.
            cursor = _update(
                connection,
                "UPDATE sec_key_usage SET health = CASE WHEN health = 'DISABLED'"
                " THEN health ELSE ? END, in_flight = ?, concurrency = ?, rpm_used = ?,"
                " rpm_limit = ?, rpm_limit_source = ?, cooldown_until = CASE"
                " WHEN health = 'DISABLED' THEN cooldown_until ELSE NULL END,"
                " cooldown_reason = CASE WHEN health = 'DISABLED' THEN cooldown_reason"
                " ELSE NULL END, updated_at = ? WHERE gateway = ? AND model = ?"
                " AND fingerprint = ?",
                (
                    _text(health), int(in_flight),
                    None if concurrency is None else int(concurrency), int(rpm_used),
                    None if rpm_limit is None else int(rpm_limit), source, _text(updated_at),
                    _text(gateway), _text(model), fingerprint,
                ),
                "observing a key",
                gateway=_text(gateway),
                fingerprint=fingerprint,
            )
            _guard(cursor, "observing a key", gateway=_text(gateway), fingerprint=fingerprint)

    def cool_key(
        self,
        *,
        gateway: str,
        model: str,
        fingerprint: str,
        cooldown_until: str,
        cooldown_reason: str,
        updated_at: str,
    ) -> bool:
        """Put a key on cooldown until a stated time, for a stated status code.

        Returns `False` when the key is `DISABLED` — a disabled key does not need cooling and
        pretending otherwise would overwrite the record of *why* it was disabled.
        """
        fingerprint = _text(fingerprint)
        if _text(cooldown_reason) not in COOLDOWN_REASONS:
            raise StoreRefused(
                "cooldown_reason is a closed status code, never a response body",
                reason_code="COOLDOWN_REASON_UNKNOWN",
                fingerprint=fingerprint,
            )
        with self._writing() as connection:
            cursor = _update(
                connection,
                "UPDATE sec_key_usage SET health = 'COOLDOWN', cooldown_until = ?,"
                " cooldown_reason = ?, in_flight = 0, updated_at = ? WHERE gateway = ?"
                " AND model = ? AND fingerprint = ? AND health <> 'DISABLED'",
                (
                    _text(cooldown_until), _text(cooldown_reason), _text(updated_at),
                    _text(gateway), _text(model), fingerprint,
                ),
                "cooling a key",
                gateway=_text(gateway),
                fingerprint=fingerprint,
            )
            if cursor.rowcount == 0:
                if not self._key_exists(connection, gateway, model, fingerprint):
                    raise StoreRefused(
                        "no such key in the pool",
                        reason_code="KEY_UNKNOWN",
                        gateway=_text(gateway),
                        fingerprint=fingerprint,
                    )
                return False
            _guard(cursor, "cooling a key", gateway=_text(gateway), fingerprint=fingerprint)
            self._emit(
                connection,
                event_type="KEY_COOLDOWN_STARTED",
                aggregate_type="credential_key",
                aggregate_id=f"{_text(gateway)}/{_text(model)}/{fingerprint}",
                occurred_at=_text(updated_at),
                payload={
                    "gateway": _text(gateway),
                    "model": _text(model),
                    "fingerprint": fingerprint,
                    "cooldown_until": _text(cooldown_until),
                    "cooldown_reason": _text(cooldown_reason),
                },
            )
        return True

    def disable_key(
        self,
        *,
        gateway: str,
        model: str,
        fingerprint: str,
        cooldown_reason: str,
        updated_at: str,
        cooldown_until: str | None = None,
    ) -> bool:
        """Take a key out of the pool. Terminal until a human puts it back.

        `DISABLED` is not a long cooldown. §6.8 separates them because a cooldown expires on its
        own and a disablement does not, and a pool that quietly re-enables a revoked key on a
        timer is how a `401` loop becomes a lockout. `cooldown_until` is kept only so the row can
        say when the disablement started; the schema requires it to be present alongside a
        reason, so `updated_at` stands in when the caller has no better answer.

        Returns `False` if the key was already disabled — recording the same disablement twice
        would replace the original reason with the later one.
        """
        fingerprint = _text(fingerprint)
        if _text(cooldown_reason) not in COOLDOWN_REASONS:
            raise StoreRefused(
                "cooldown_reason is a closed status code, never a response body",
                reason_code="COOLDOWN_REASON_UNKNOWN",
                fingerprint=fingerprint,
            )
        with self._writing() as connection:
            cursor = _update(
                connection,
                "UPDATE sec_key_usage SET health = 'DISABLED', cooldown_until = ?,"
                " cooldown_reason = ?, in_flight = 0, updated_at = ? WHERE gateway = ?"
                " AND model = ? AND fingerprint = ? AND health <> 'DISABLED'",
                (
                    _text(cooldown_until or updated_at), _text(cooldown_reason),
                    _text(updated_at), _text(gateway), _text(model), fingerprint,
                ),
                "disabling a key",
                gateway=_text(gateway),
                fingerprint=fingerprint,
            )
            if cursor.rowcount == 0:
                if not self._key_exists(connection, gateway, model, fingerprint):
                    raise StoreRefused(
                        "no such key in the pool",
                        reason_code="KEY_UNKNOWN",
                        gateway=_text(gateway),
                        fingerprint=fingerprint,
                    )
                return False
            _guard(cursor, "disabling a key", gateway=_text(gateway), fingerprint=fingerprint)
            self._emit(
                connection,
                event_type="KEY_DISABLED",
                aggregate_type="credential_key",
                aggregate_id=f"{_text(gateway)}/{_text(model)}/{fingerprint}",
                occurred_at=_text(updated_at),
                payload={
                    "gateway": _text(gateway),
                    "model": _text(model),
                    "fingerprint": fingerprint,
                    "cooldown_reason": _text(cooldown_reason),
                },
            )
        return True

    def claim_key(
        self,
        *,
        gateway: str,
        model: str,
        fingerprint: str,
        now: str,
        updated_at: str,
    ) -> bool:
        """Take one slot on a key: `in_flight + 1` and `rpm_used + 1`, or `False`.

        §23.4's last row is why this is a store method and not a decision in the pool: "two
        workers selecting the same key — per-key `in_flight` is incremented under the same
        transaction that selects, and `rowcount` decides the winner." A pool that read
        :meth:`usable_keys`, picked the least loaded, and *then* asked to increment would have a
        window between the read and the write that is exactly one request wide, and the symptom
        is the 403 at four concurrent requests that §10.1 was written about.

        Both bounds are in the `WHERE` clause because §10.1 rule 2 says both: "per-key
        concurrency **and** per-key rate window — both". Either alone is insufficient — two
        requests inside the rate window can still be two concurrent ones, and sixty sequential
        requests never exceed a concurrency of one.

        `False` means the key was there and could not serve: cooling, disabled, at its
        concurrency, or out of rate window. That is a caller's cue to try the next key and, when
        every key answers `False`, to report `ENDPOINT_EXHAUSTED` rather than to retry.
        """
        fingerprint = _text(fingerprint)
        with self._writing() as connection:
            cursor = _update(
                connection,
                "UPDATE sec_key_usage SET in_flight = in_flight + 1, rpm_used = rpm_used + 1,"
                " updated_at = ? WHERE gateway = ? AND model = ? AND fingerprint = ?"
                " AND health <> 'DISABLED'"
                " AND (health <> 'COOLDOWN' OR coalesce(cooldown_until, '') <= ?)"
                " AND (concurrency IS NULL OR in_flight < concurrency)"
                " AND (rpm_limit IS NULL OR rpm_used < rpm_limit)",
                (
                    _text(updated_at), _text(gateway), _text(model), fingerprint, _text(now),
                ),
                "claiming a key",
                gateway=_text(gateway),
                fingerprint=fingerprint,
            )
            if cursor.rowcount == 0:
                if not self._key_exists(connection, gateway, model, fingerprint):
                    raise StoreRefused(
                        "no such key in the pool",
                        reason_code="KEY_UNKNOWN",
                        gateway=_text(gateway),
                        fingerprint=fingerprint,
                    )
                return False
            _guard(cursor, "claiming a key", gateway=_text(gateway), fingerprint=fingerprint)
        return True

    def release_key(
        self, *, gateway: str, model: str, fingerprint: str, updated_at: str
    ) -> bool:
        """Give the concurrency slot back: `in_flight - 1`, floored at zero.

        `rpm_used` is deliberately **not** decremented. Concurrency is a count of requests in
        flight and comes back when one finishes; a rate window is a count of requests *made* and
        does not un-make them. Decrementing both here is the mistake that turns a 60-per-minute
        limit into an unbounded one whenever requests are short.

        Returns `False` when the count was already zero — which is what a release after
        :meth:`cool_key` looks like, since cooling zeroes `in_flight` for the whole key. That is a
        double-release to report, not a negative count to store.
        """
        fingerprint = _text(fingerprint)
        with self._writing() as connection:
            cursor = _update(
                connection,
                "UPDATE sec_key_usage SET in_flight = in_flight - 1, updated_at = ?"
                " WHERE gateway = ? AND model = ? AND fingerprint = ? AND in_flight > 0",
                (_text(updated_at), _text(gateway), _text(model), fingerprint),
                "releasing a key",
                gateway=_text(gateway),
                fingerprint=fingerprint,
            )
            if cursor.rowcount == 0:
                if not self._key_exists(connection, gateway, model, fingerprint):
                    raise StoreRefused(
                        "no such key in the pool",
                        reason_code="KEY_UNKNOWN",
                        gateway=_text(gateway),
                        fingerprint=fingerprint,
                    )
                return False
            _guard(cursor, "releasing a key", gateway=_text(gateway), fingerprint=fingerprint)
        return True

    def open_backoff(
        self,
        *,
        scope: str,
        attempt: int,
        delay_seconds: float,
        retry_after: str,
        reason: str,
        opened_at: str,
        updated_at: str,
    ) -> bool:
        """§23.5's row: this scope is waiting until ``retry_after``. `False` if a longer wait stands.

        The guard is `retry_after` moving **forward** and nothing else. Eight workers that all
        see a 429 within the same second each compute their own jittered delay and each call this;
        the longest one wins and the other seven are told `False`. The opposite rule — last writer
        wins — lets the worker with the smallest jitter shorten a backoff every other worker
        already agreed to, which reproduces lockstep through the mechanism meant to prevent it.

        `attempt` is stored as `max(stored, given)` for the same reason: the count of consecutive
        failures is a property of the scope, and a worker that only saw its own first failure must
        not reset a scope that is on its fifth.
        """
        if _text(reason) not in COOLDOWN_REASONS:
            raise StoreRefused(
                "a backoff reason is a closed status code, never a response body",
                reason_code="COOLDOWN_REASON_UNKNOWN",
                scope=_text(scope),
            )
        if int(attempt) < 1:
            raise StoreRefused(
                "an open backoff is at least attempt 1; clear_backoff is how a scope goes to 0",
                reason_code="BACKOFF_ATTEMPT_INVALID",
                scope=_text(scope),
                attempt=int(attempt),
            )
        with self._writing() as connection:
            try:
                connection.execute(
                    "INSERT INTO sec_backoff(scope, attempt, retry_after, delay_seconds, reason,"
                    " opened_at, updated_at) VALUES(?, ?, ?, ?, ?, ?, ?)",
                    (
                        _text(scope), int(attempt), _text(retry_after),
                        float(max(0.0, float(delay_seconds))), _text(reason), _text(opened_at),
                        _text(updated_at),
                    ),
                )
                return True
            except sqlite3.IntegrityError as failure:
                if not _is_duplicate(failure):
                    raise _refusal_for(failure, "opening a backoff", scope=_text(scope)) from None
            cursor = _update(
                connection,
                "UPDATE sec_backoff SET attempt = max(attempt, ?), retry_after = ?,"
                " delay_seconds = ?, reason = ?, updated_at = ? WHERE scope = ?"
                " AND retry_after < ?",
                (
                    int(attempt), _text(retry_after), float(max(0.0, float(delay_seconds))),
                    _text(reason), _text(updated_at), _text(scope), _text(retry_after),
                ),
                "opening a backoff",
                scope=_text(scope),
            )
            if cursor.rowcount == 0:
                return False
            _guard(cursor, "opening a backoff", scope=_text(scope))
        return True

    def clear_backoff(self, *, scope: str, updated_at: str) -> bool:
        """A scope that succeeded: `attempt = 0`, no reason, nothing to wait for.

        An `UPDATE` rather than a `DELETE`. The row is the shared fact that this scope *has* been
        in trouble, and a deleted row makes the next failure look like a first one — which halves
        the delay a fifth consecutive failure deserves. Returns `False` when there was nothing to
        clear, so a caller reporting recovery does not report one that never happened.
        """
        with self._writing() as connection:
            cursor = _update(
                connection,
                "UPDATE sec_backoff SET attempt = 0, reason = NULL, delay_seconds = 0,"
                " retry_after = ?, updated_at = ? WHERE scope = ? AND attempt > 0",
                (_text(updated_at), _text(updated_at), _text(scope)),
                "clearing a backoff",
                scope=_text(scope),
            )
            if cursor.rowcount == 0:
                return False
            _guard(cursor, "clearing a backoff", scope=_text(scope))
        return True

    def record_security_event(
        self,
        *,
        event_type: str,
        aggregate_id: str,
        occurred_at: str,
        payload: Mapping[str, Any],
    ) -> str:
        """Append one of :data:`SECURITY_EVENT_TYPES`. The only public door onto the outbox.

        It exists because those three events are the whole record. `KEY_COOLDOWN_STARTED` rides
        along with `cool_key`'s `UPDATE` and `KEY_DISABLED` with `disable_key`'s, which is
        §23.1's rule working as intended; but §7.1 declares no leak table and no exhaustion table,
        so `LEAK_GUARD_TRIGGERED`, `ENDPOINT_EXHAUSTED` and `PROVIDER_UNAVAILABLE` have nothing to
        commit alongside. Refusing to write them at all would mean §19's required alert has
        nowhere to go; a general `emit()` would mean any caller can announce a state change that
        did not happen. The allow-list is the narrow answer.

        The payload is redacted on the way in (§19 rule 7, SEC-03, SEC-12), which matters most for
        this door: a `LEAK_GUARD_TRIGGERED` payload is assembled by code that has just been looking
        at a credential-shaped string, and §19's closing note is that an alert quoting what it found
        *is* the leak. This is the only outbox door that redacts, and deliberately so — every other
        event's payload is built from validated columns, while a content digest is indistinguishable
        from an opaque secret to the redactor, so applying it to `snapshot_hash`-carrying payloads
        would replace the hashes that make those events verifiable.
        """
        from .security.redaction import safe_row

        name = _text(event_type)
        if name not in SECURITY_EVENT_TYPES:
            raise StoreRefused(
                "record_security_event writes the three security events that have no table of "
                "their own; every other event belongs to the transaction that changes the state "
                "it describes (§23.1 boundaries 7-8)",
                reason_code="EVENT_TYPE_UNKNOWN",
                event_type=name,
            )
        with self._writing() as connection:
            return self._emit(
                connection,
                event_type=name,
                aggregate_type="credential_key",
                aggregate_id=_text(aggregate_id),
                occurred_at=_text(occurred_at),
                payload=safe_row(payload),
            )

    @staticmethod
    def _key_exists(
        connection: sqlite3.Connection, gateway: str, model: str, fingerprint: str
    ) -> bool:
        """Distinguish "no such key" from "that key is already disabled".

        Both make a conditional `UPDATE` report zero rows, and collapsing them would turn a
        caller's typo in a gateway name into a silent no-op.
        """
        row = connection.execute(
            "SELECT 1 FROM sec_key_usage WHERE gateway = ? AND model = ? AND fingerprint = ?",
            (_text(gateway), _text(model), _text(fingerprint)),
        ).fetchone()
        return row is not None

    # -----------------------------------------------------------------------
    # Readers.
    #
    # Every one returns plain dictionaries, never `sqlite3.Row`. A `Row` looks like a mapping
    # until something calls `.get()` or `json.dumps()` on it, and the callers of this store are a
    # UI and a report generator — both of which do exactly that. The conversion is one line here
    # and a bug report there.
    #
    # None of these open a transaction. Reads are consistent as of the connection, and a reader
    # that took `BEGIN IMMEDIATE` would serialise the dashboard against the writers for no gain.
    # -----------------------------------------------------------------------

    @staticmethod
    def _rows(cursor: sqlite3.Cursor) -> list[dict[str, Any]]:
        return [dict(row) for row in cursor.fetchall()]

    @staticmethod
    def _row(cursor: sqlite3.Cursor) -> dict[str, Any] | None:
        row = cursor.fetchone()
        return None if row is None else dict(row)

    def council(self, result_id: str) -> dict[str, Any] | None:
        with self.reading() as connection:
            return self._row(
                connection.execute(
                    "SELECT * FROM cn_council_result WHERE result_id = ?", (_text(result_id),)
                )
            )

    def councils_for(self, candidate_id: str) -> list[dict[str, Any]]:
        with self.reading() as connection:
            return self._rows(
                connection.execute(
                    "SELECT * FROM cn_council_result WHERE candidate_id = ?"
                    " ORDER BY created_at, result_id",
                    (_text(candidate_id),),
                )
            )

    def seat_outcomes(self, result_id: str) -> list[dict[str, Any]]:
        """The nine seats of one council, in seat order.

        Ordered by `seat_ordinal` and not by insertion or by name: §8.1's disagreement record
        cites seats by position, and a report that lists them in a different order every run
        cannot be diffed against the previous one.
        """
        with self.reading() as connection:
            return self._rows(
                connection.execute(
                    "SELECT * FROM cn_seat_outcome WHERE result_id = ? ORDER BY seat_ordinal",
                    (_text(result_id),),
                )
            )

    def gate_evals(self, candidate_id: str) -> list[dict[str, Any]]:
        """One candidate's gate evaluations, in §5.3's gate order.

        Sorting by `gate` alphabetically puts G10 between G1 and G2, and sorting by `decided_at`
        puts them in whatever order the engine happened to run — neither is the order §5.3's
        precedence argument is written in, and a reader comparing two candidates needs the same
        rows in the same places.

        `_text` and not an f-string interpolation of the enum member: `f"{GateName.G0}"` renders
        `GateName.G0`, which matches no stored value, and the `CASE` would then fall to its `ELSE`
        for every row — sorting correctly by accident today and arbitrarily tomorrow.
        """
        order = " ".join(
            f"WHEN '{_text(gate)}' THEN {index}" for index, gate in enumerate(GATE_ORDER)
        )
        with self.reading() as connection:
            return self._rows(
                connection.execute(
                    "SELECT * FROM gt_gate_eval WHERE candidate_id = ?"
                    f" ORDER BY CASE gate {order} ELSE {len(GATE_ORDER)} END, decided_at",
                    (_text(candidate_id),),
                )
            )

    def gate_eval(self, eval_id: str) -> dict[str, Any] | None:
        with self.reading() as connection:
            return self._row(
                connection.execute(
                    "SELECT * FROM gt_gate_eval WHERE eval_id = ?", (_text(eval_id),)
                )
            )

    def blocking_gates(self, candidate_id: str) -> list[dict[str, Any]]:
        """The gates that are not `PASS` — failures *and* `NOT_EVALUATED` together.

        §5.3's third state is not a soft pass. A caller asking "what is stopping this candidate"
        that received only the `FAIL` rows would promote a candidate whose G4 was never evaluated
        because its preregistration was missing, which is invariant I6 breached through a
        `WHERE` clause.
        """
        return [row for row in self.gate_evals(candidate_id) if row["verdict"] != "PASS"]

    def ladder(self, report_id: str) -> dict[str, Any] | None:
        with self.reading() as connection:
            return self._row(
                connection.execute(
                    "SELECT * FROM gt_ladder_report WHERE report_id = ?", (_text(report_id),)
                )
            )

    def ladders_for(self, candidate_id: str) -> list[dict[str, Any]]:
        with self.reading() as connection:
            return self._rows(
                connection.execute(
                    "SELECT * FROM gt_ladder_report WHERE candidate_id = ?"
                    " ORDER BY created_at, report_id",
                    (_text(candidate_id),),
                )
            )

    def ladder_steps(self, report_id: str) -> list[dict[str, Any]]:
        """The nine rungs, bottom to top, by `step_index`.

        `first_failure` on the report is only meaningful against this order, so the order is
        pinned here rather than left to the query planner.
        """
        with self.reading() as connection:
            return self._rows(
                connection.execute(
                    "SELECT * FROM gt_ladder_step WHERE report_id = ? ORDER BY step_index",
                    (_text(report_id),),
                )
            )

    def journal_entry(self, journal_id: str) -> dict[str, Any] | None:
        with self.reading() as connection:
            return self._row(
                connection.execute(
                    "SELECT * FROM jd_decision_journal WHERE journal_id = ?",
                    (_text(journal_id),),
                )
            )

    def journal_for(
        self, *, target_kind: str, target_id: str, include_superseded: bool = True
    ) -> list[dict[str, Any]]:
        """One target's decision history, oldest first.

        Superseded entries are included by default. §5.7 makes the journal the record of what was
        decided, not of what is currently believed, and a default that hid supersessions would
        make "why did this run twice" unanswerable — which is the one question the journal exists
        to answer.
        """
        clause = "" if include_superseded else " AND state <> 'SUPERSEDED'"
        with self.reading() as connection:
            return self._rows(
                connection.execute(
                    "SELECT * FROM jd_decision_journal WHERE target_kind = ? AND target_id = ?"
                    f"{clause} ORDER BY decided_at, journal_id",
                    (_text(target_kind), _text(target_id)),
                )
            )

    def pending_actions(self) -> list[dict[str, Any]]:
        """Decisions that were decided and never acted on or superseded.

        This is the crash-recovery query §5.7 is for: the process died between `DECIDED` and
        `ACTED`, and these are the rows a restart has to reconcile. Ordered oldest first so the
        recovery replays in the order the decisions were made.
        """
        with self.reading() as connection:
            return self._rows(
                connection.execute(
                    "SELECT * FROM jd_decision_journal WHERE state = 'DECIDED'"
                    " ORDER BY decided_at, journal_id"
                )
            )

    def rounds(self, hypothesis_version_id: str) -> list[dict[str, Any]]:
        with self.reading() as connection:
            return self._rows(
                connection.execute(
                    "SELECT * FROM sw_sweep_round WHERE hypothesis_version_id = ?"
                    " ORDER BY round_ordinal",
                    (_text(hypothesis_version_id),),
                )
            )

    def variants(self, round_id: str) -> list[dict[str, Any]]:
        with self.reading() as connection:
            return self._rows(
                connection.execute(
                    "SELECT * FROM sw_sweep_variant WHERE round_id = ? ORDER BY variant_ordinal",
                    (_text(round_id),),
                )
            )

    def variant_count(self, round_id: str) -> int:
        with self.reading() as connection:
            row = connection.execute(
                "SELECT count(*) AS n FROM sw_sweep_variant WHERE round_id = ?",
                (_text(round_id),),
            ).fetchone()
        return int(row["n"])

    def candidate_count(self, hypothesis_version_id: str) -> int:
        """Variants enumerated for one hypothesis version across *all* its rounds.

        The number §5.8's third cap is about. Counted across rounds rather than within one,
        because a cap that reset each round would be no cap at all — three rounds of twelve is
        the thirty-six, not a way around it.
        """
        with self.reading() as connection:
            row = connection.execute(
                "SELECT count(*) AS n FROM sw_sweep_variant WHERE hypothesis_version_id = ?",
                (_text(hypothesis_version_id),),
            ).fetchone()
        return int(row["n"])

    def sweep_headroom(self, hypothesis_version_id: str) -> dict[str, Any]:
        """What is left before each cap, as data a report can render.

        Reports the remaining rounds *and* whether re-authorisation is due, because §5.8's
        middle cap is not "three rounds ever" — it is three rounds before someone signs again.
        """
        rounds = self.rounds(hypothesis_version_id)
        since = 0
        for entry in rounds:
            since = 0 if int(entry["reauthorisation"] or 0) else since + 1
        used = self.candidate_count(hypothesis_version_id)
        return {
            "rounds_recorded": len(rounds),
            "rounds_since_authorisation": since,
            "reauthorisation_due": since >= ROUNDS_WITHOUT_REAUTH,
            "candidates_used": used,
            "candidates_remaining": max(0, CANDIDATES_PER_VERSION - used),
            "variants_per_round": VARIANTS_PER_ROUND,
            "cap_citation": CAP_CITATION,
        }

    def pyramid_scores(self, candidate_id: str) -> list[dict[str, Any]]:
        with self.reading() as connection:
            return self._rows(
                connection.execute(
                    "SELECT * FROM st_pyramid_score WHERE candidate_id = ?"
                    " ORDER BY computed_at, score_id",
                    (_text(candidate_id),),
                )
            )

    def submission_day(self, submission_date: str) -> dict[str, Any] | None:
        with self.reading() as connection:
            return self._row(
                connection.execute(
                    "SELECT * FROM st_submission_day WHERE submission_date = ?",
                    (_text(submission_date),),
                )
            )

    def submission_days(self, *, since: str | None = None) -> list[dict[str, Any]]:
        with self.reading() as connection:
            if since is None:
                return self._rows(
                    connection.execute(
                        "SELECT * FROM st_submission_day ORDER BY submission_date"
                    )
                )
            return self._rows(
                connection.execute(
                    "SELECT * FROM st_submission_day WHERE submission_date >= ?"
                    " ORDER BY submission_date",
                    (_text(since),),
                )
            )

    def approvals(self, candidate_id: str) -> list[dict[str, Any]]:
        with self.reading() as connection:
            return self._rows(
                connection.execute(
                    "SELECT * FROM sb_approval WHERE candidate_id = ?"
                    " ORDER BY recorded_at, approval_hash",
                    (_text(candidate_id),),
                )
            )

    def approval(self, approval_hash_value: str) -> dict[str, Any] | None:
        with self.reading() as connection:
            return self._row(
                connection.execute(
                    "SELECT * FROM sb_approval WHERE approval_hash = ?",
                    (_text(approval_hash_value),),
                )
            )

    def live_approval(
        self, *, candidate_id: str, expression_hash: str, configuration_hash: str, rule_version: str
    ) -> dict[str, Any] | None:
        """The approval that still binds this exact artefact, or `None`.

        Matching on all four is the whole of §6.5. An approval is a signature over a specific
        expression, a specific configuration and a specific rule version, so a caller that asked
        only "is this candidate approved" would carry yesterday's signature onto today's edited
        expression — which is invariant I4 defeated without anyone noticing, because the
        dashboard would still show a green tick.

        A `WITHDRAWAL` row makes the approval it supersedes stop binding, so both are read and the
        withdrawal wins regardless of clock order: two rows recorded in the same second must not
        resolve differently depending on how the timestamps sorted.
        """
        with self.reading() as connection:
            rows = self._rows(
                connection.execute(
                    "SELECT * FROM sb_approval WHERE candidate_id = ? AND expression_hash = ?"
                    " AND configuration_hash = ? AND rule_version = ?"
                    " ORDER BY recorded_at, approval_hash",
                    (
                        _text(candidate_id), _text(expression_hash),
                        _text(configuration_hash), _text(rule_version),
                    ),
                )
            )
            withdrawn = {
                _text(row["supersedes_hash"])
                for row in rows
                if row["kind"] == "WITHDRAWAL" and row["supersedes_hash"]
            }
        live = [
            row for row in rows
            if row["kind"] != "WITHDRAWAL" and row["approval_hash"] not in withdrawn
        ]
        return live[-1] if live else None

    def checklist(self, checklist_id: str) -> dict[str, Any] | None:
        with self.reading() as connection:
            return self._row(
                connection.execute(
                    "SELECT * FROM sb_tag_checklist WHERE checklist_id = ?",
                    (_text(checklist_id),),
                )
            )

    def checklists_for(self, candidate_id: str) -> list[dict[str, Any]]:
        with self.reading() as connection:
            return self._rows(
                connection.execute(
                    "SELECT * FROM sb_tag_checklist WHERE candidate_id = ?"
                    " ORDER BY created_at, checklist_id",
                    (_text(candidate_id),),
                )
            )

    def transitions(self, alpha_id: str) -> list[dict[str, Any]]:
        with self.reading() as connection:
            return self._rows(
                connection.execute(
                    "SELECT * FROM tr_post_submission WHERE alpha_id = ?"
                    " ORDER BY observed_at, transition_id",
                    (_text(alpha_id),),
                )
            )

    def lifecycle_state(self, alpha_id: str) -> str | None:
        """The last state observed for one alpha, or `None` if none ever was.

        `None` and `'UNKNOWN'` are different answers and both are reachable. `None` means nothing
        was ever observed; `UNKNOWN` would mean an observation happened and could not be
        interpreted — which is why `to_state` refuses `UNKNOWN` at the schema and this method can
        never invent it. §6.7.
        """
        with self.reading() as connection:
            row = connection.execute(
                "SELECT to_state FROM tr_post_submission WHERE alpha_id = ?"
                " ORDER BY observed_at DESC, transition_id DESC LIMIT 1",
                (_text(alpha_id),),
            ).fetchone()
        return None if row is None else str(row["to_state"])

    def baseline(self, baseline_id: str) -> dict[str, Any] | None:
        with self.reading() as connection:
            return self._row(
                connection.execute(
                    "SELECT * FROM sn_baseline WHERE baseline_id = ?", (_text(baseline_id),)
                )
            )

    def baselines(self, target: str) -> list[dict[str, Any]]:
        with self.reading() as connection:
            return self._rows(
                connection.execute(
                    "SELECT * FROM sn_baseline WHERE target = ? ORDER BY window_start",
                    (_text(target),),
                )
            )

    def findings(
        self, *, target: str | None = None, severity: str | None = None
    ) -> list[dict[str, Any]]:
        """Sentinel findings, newest first, optionally narrowed.

        Newest first because these are read by an operator asking what is wrong now, unlike the
        journal — which is read by someone reconstructing what happened and therefore runs oldest
        first. The two orders are opposite on purpose.
        """
        clauses: list[str] = []
        params: list[Any] = []
        if target is not None:
            clauses.append("target = ?")
            params.append(_text(target))
        if severity is not None:
            clauses.append("severity = ?")
            params.append(_text(severity))
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        with self.reading() as connection:
            return self._rows(
                connection.execute(
                    f"SELECT * FROM sn_finding{where} ORDER BY detected_at DESC, finding_id DESC",
                    tuple(params),
                )
            )

    def open_findings(self) -> list[dict[str, Any]]:
        """Everything a Sentinel raised that is not a `CLEAR`, worst first.

        Ranked by §6.9's severity order rather than alphabetically: `ELEVATED` sorts before
        `FATAL` as text, and an operator reading the top of that list would act on the wrong row.
        """
        order = " ".join(
            f"WHEN '{member.value}' THEN {rank}"
            for rank, member in enumerate(
                sorted(Severity, key=lambda entry: SEVERITY_RANK[entry], reverse=True)
            )
        )
        with self.reading() as connection:
            return self._rows(
                connection.execute(
                    "SELECT * FROM sn_finding WHERE severity <> 'CLEAR'"
                    f" ORDER BY CASE severity {order} ELSE 99 END, detected_at DESC"
                )
            )

    def tool_calls(self, session_id: str) -> list[dict[str, Any]]:
        """One AI session's tool calls in turn order, allowed and denied alike.

        Denials are not filtered out anywhere in this store. §5.9 makes a rejected attempt part of
        the record precisely because a sequence of denied calls is the signal that something is
        trying to reach past the tool boundary, and a reader that returned only the successes
        would show that sequence as an uneventful session.
        """
        with self.reading() as connection:
            return self._rows(
                connection.execute(
                    "SELECT * FROM ai_tool_call WHERE session_id = ?"
                    " ORDER BY turn_ordinal, recorded_at, call_id",
                    (_text(session_id),),
                )
            )

    def denied_tool_calls(self, *, session_id: str | None = None) -> list[dict[str, Any]]:
        with self.reading() as connection:
            if session_id is None:
                return self._rows(
                    connection.execute(
                        "SELECT * FROM ai_tool_call WHERE outcome = 'DENIED'"
                        " ORDER BY recorded_at DESC, call_id DESC"
                    )
                )
            return self._rows(
                connection.execute(
                    "SELECT * FROM ai_tool_call WHERE outcome = 'DENIED' AND session_id = ?"
                    " ORDER BY turn_ordinal, call_id",
                    (_text(session_id),),
                )
            )

    def context_packet(self, packet_id: str) -> dict[str, Any] | None:
        with self.reading() as connection:
            return self._row(
                connection.execute(
                    "SELECT * FROM ai_context_packet WHERE packet_id = ?", (_text(packet_id),)
                )
            )

    def context_packets(self, session_id: str) -> list[dict[str, Any]]:
        with self.reading() as connection:
            return self._rows(
                connection.execute(
                    "SELECT * FROM ai_context_packet WHERE session_id = ?"
                    " ORDER BY built_at, packet_id",
                    (_text(session_id),),
                )
            )

    def projection(self, *, aggregate_kind: str, aggregate_id: str) -> dict[str, Any]:
        """One projection's freshness — never `None`.

        A missing row is `UNKNOWN`, not absent. §5.10's whole argument is that a caller which
        received `None` would render an empty panel, and an empty panel is indistinguishable from
        "this aggregate has nothing to show". So the absence is given a name here rather than
        being handed to every caller to interpret.
        """
        with self.reading() as connection:
            row = self._row(
                connection.execute(
                    "SELECT * FROM rm_projection_state WHERE aggregate_kind = ?"
                    " AND aggregate_id = ?",
                    (_text(aggregate_kind), _text(aggregate_id)),
                )
            )
        if row is not None:
            return row
        return {
            "aggregate_kind": _text(aggregate_kind),
            "aggregate_id": _text(aggregate_id),
            "last_applied_event_id": None,
            "last_applied_sequence": 0,
            "state": "UNKNOWN",
            "gap_detail": "no projection state has ever been recorded for this aggregate",
            "updated_at": None,
        }

    def stale_projections(self) -> list[dict[str, Any]]:
        with self.reading() as connection:
            return self._rows(
                connection.execute(
                    "SELECT * FROM rm_projection_state WHERE state <> 'FRESH'"
                    " ORDER BY aggregate_kind, aggregate_id"
                )
            )

    def key_state(
        self, *, gateway: str, model: str, fingerprint: str
    ) -> dict[str, Any] | None:
        with self.reading() as connection:
            return self._row(
                connection.execute(
                    "SELECT * FROM sec_key_usage WHERE gateway = ? AND model = ?"
                    " AND fingerprint = ?",
                    (_text(gateway), _text(model), _text(fingerprint)),
                )
            )

    def key_pool(self, *, gateway: str | None = None) -> list[dict[str, Any]]:
        with self.reading() as connection:
            if gateway is None:
                return self._rows(
                    connection.execute(
                        "SELECT * FROM sec_key_usage ORDER BY gateway, model, fingerprint"
                    )
                )
            return self._rows(
                connection.execute(
                    "SELECT * FROM sec_key_usage WHERE gateway = ? ORDER BY model, fingerprint",
                    (_text(gateway),),
                )
            )

    def usable_keys(self, *, gateway: str, model: str, now: str) -> list[dict[str, Any]]:
        """Keys that may serve a request right now, least loaded first.

        `now` is a parameter and not a clock read. §23.2 keeps time out of this module for the
        same reason it keeps providers out: a store that read the clock would make every
        cooldown-boundary test depend on when it ran, and a test that cannot pin the boundary
        cannot check it.

        Expired cooldowns are filtered here rather than written back as `HEALTHY`. A background
        sweep that flipped health on a timer would be a second writer of the same column, and the
        row would then disagree with itself depending on which one ran last.
        """
        with self.reading() as connection:
            rows = self._rows(
                connection.execute(
                    "SELECT * FROM sec_key_usage WHERE gateway = ? AND model = ?"
                    " AND health <> 'DISABLED'"
                    " ORDER BY in_flight, rpm_used, fingerprint",
                    (_text(gateway), _text(model)),
                )
            )
        stamp = _text(now)
        return [
            row for row in rows
            if row["health"] != "COOLDOWN" or str(row["cooldown_until"] or "") <= stamp
        ]

    def backoff_state(self, scope: str) -> dict[str, Any] | None:
        """§23.5's row for one scope, or `None` if this scope has never backed off.

        `None` and `attempt = 0` are different answers and both are correct: never in trouble
        versus recovered from trouble. A caller computing the next delay needs the second one, so
        the row survives being cleared.
        """
        with self.reading() as connection:
            return self._row(
                connection.execute(
                    "SELECT * FROM sec_backoff WHERE scope = ?", (_text(scope),)
                )
            )

    def backoffs(self) -> list[dict[str, Any]]:
        """Every scope with a standing backoff, soonest retry first. Cleared scopes excluded."""
        with self.reading() as connection:
            return self._rows(
                connection.execute(
                    "SELECT * FROM sec_backoff WHERE attempt > 0 ORDER BY retry_after, scope"
                )
            )

    def events(
        self,
        *,
        aggregate_type: str | None = None,
        aggregate_id: str | None = None,
        after_sequence: int | None = None,
    ) -> list[dict[str, Any]]:
        """The outbox, in the order a projection must apply it.

        `after_sequence` is only honoured together with an aggregate. Sequences are per aggregate,
        so "everything after 7" is not a question with an answer across aggregates, and returning
        something for it would give a caller a plausible-looking wrong answer instead of a
        refusal.
        """
        if after_sequence is not None and not (aggregate_type and aggregate_id):
            raise StoreRefused(
                "a sequence cursor needs the aggregate it belongs to",
                reason_code="SEQUENCE_WITHOUT_AGGREGATE",
                after_sequence=int(after_sequence),
            )
        clauses: list[str] = []
        params: list[Any] = []
        if aggregate_type is not None:
            clauses.append("aggregate_type = ?")
            params.append(_text(aggregate_type))
        if aggregate_id is not None:
            clauses.append("aggregate_id = ?")
            params.append(_text(aggregate_id))
        if after_sequence is not None:
            clauses.append("sequence > ?")
            params.append(int(after_sequence))
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        with self.reading() as connection:
            return self._rows(
                connection.execute(
                    f"SELECT * FROM b8_event_outbox{where}"
                    " ORDER BY aggregate_type, aggregate_id, sequence",
                    tuple(params),
                )
            )

    def envelopes(self, *, aggregate_type: str, aggregate_id: str) -> list[Any]:
        """The outbox as B2 `EventEnvelope`s, for `contracts.events.replay`.

        This is the seam that makes the outbox useful rather than merely present: a projection is
        rebuilt with B2's own fold, not with a second one written here that would drift from it.
        """
        from .contracts.events import EventEnvelope

        return [
            EventEnvelope(
                event_id=str(row["event_id"]),
                event_type=str(row["event_type"]),
                aggregate_type=str(row["aggregate_type"]),
                aggregate_id=str(row["aggregate_id"]),
                entity_version=int(row["sequence"]),
                occurred_at=str(row["occurred_at"]),
                payload=json.loads(row["payload_json"]),
            )
            for row in self.events(
                aggregate_type=aggregate_type, aggregate_id=aggregate_id
            )
        ]

    # -- whole-candidate view -------------------------------------------------

    def candidate_dossier(self, candidate_id: str) -> dict[str, Any]:
        """Everything this store knows about one candidate, assembled for a reviewer.

        Deliberately assembled from the readers above rather than from one wide join. A join
        would be faster and would also silently drop a candidate that has a council but no ladder
        yet — `INNER` by accident is how a reviewer ends up looking at a screen that omits the
        thing they were checking for.

        `blocking_gates` is included next to `gates` on purpose: the second is the record and the
        first is the answer, and a reviewer who has to derive the answer from the record will
        eventually derive it by counting `FAIL`s and miss the `NOT_EVALUATED`s.
        """
        return {
            "candidate_id": _text(candidate_id),
            "councils": self.councils_for(candidate_id),
            "gates": self.gate_evals(candidate_id),
            "blocking_gates": self.blocking_gates(candidate_id),
            "ladders": self.ladders_for(candidate_id),
            "pyramid_scores": self.pyramid_scores(candidate_id),
            "approvals": self.approvals(candidate_id),
            "checklists": self.checklists_for(candidate_id),
            "journal": self.journal_for(target_kind="candidate", target_id=candidate_id),
        }



































