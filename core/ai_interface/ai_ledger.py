"""The only module in `core/ai_interface` that touches a store, and the only one that runs a query.

Everything else in this package is a decision over values: `query_engine` renders a plan, `agent`
sequences a turn, `citation_validator` judges an answer. This is the seam, and the split is doing
two jobs at once.

The first is the house rule — one file per stage holds the store, so a reviewer sees a writer in an
import line. The second is specific to B8's assistant, and stronger: §6.6's typed query has to be
validated against *the columns that exist*, which means reading `PRAGMA table_info`, which means a
database. Keeping that read here is what lets `query_engine.plan` be a pure function of a spec and a
:class:`~.query_engine.ReadModelSchema` — and a pure planner is a planner a test can hand a
deliberately wrong schema to, which is how E-49's refusal gets exercised without a fixture database
per case.

What this module holds that the pure modules cannot:

- **:func:`schema_for` reads the schema instead of remembering it.** Over
  :data:`~.query_engine.READABLE_ENTITIES` only, so a table added to `b8_store.py` is not readable by
  the assistant until somebody adds it to the allow-list (S-6, SEC-15). `describe_schema()` carries
  table names and no columns, so the pragma is the only source — and reading it per call rather than
  caching means a migration cannot leave a stale schema behind that accepts a renamed column.
- **:func:`resolve_query` executes the plan, with the bound inside the statement.** S-11's "applied in
  the query, not after" is literal here: the `LIMIT ?` is in the SQL and its parameter is the spec's
  limit, and :attr:`~.query_engine.QueryPlan.bounded` is asserted before the statement is handed to
  SQLite. Fetching wide and slicing in Python would pass every test about row counts and none about
  what the database was asked for.
- **:func:`record_tool_call` writes the row the router already built.** `Routing` carries the decision
  *and* the row (S-22), so this function derives nothing except `call_id` — which
  :class:`~.contracts.ToolCall` derives itself. A denial and an allowance take the same path; there is
  no branch here that could write one and skip the other, because §5.9's "every denial is audited,
  including denials of tools that do not exist" is a property of the path, not of a caller's
  diligence.
- **:func:`record_context_packet` stores hashes and citations.** Through
  `context_builder.serialise`, which refuses a row carrying prose (I5) or a fabricated confidence
  number (SEC-24) — so the check runs against the dictionary that is about to become an `INSERT`
  rather than against an intention upstream of it.
- **:func:`audit_override` is the SEC-20 door.** It checks §18's table through
  `authorization.require_audited` and then requires that the audit reference resolve to a row that
  exists. The pure check catches an override with no reference; this one catches an override with a
  reference to nothing, which is the same failure with one more step of plausibility.

There is no provider here, no HTTP client, no `os.environ`, and no clock: every timestamp is a caller
argument, following `sentinel_ledger` and the six ledgers before it. Deliberately **not** re-exported
from `core/ai_interface/__init__.py` — `from core.ai_interface import resolve_query` raises
`ImportError`, and a test asserts it, so a reader who sees the assistant reach a database sees the
module name that says so.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Sequence

from ..b8_hash import digest
from .authorization import Override, require_audited, require_authorized
from .citation_validator import Verdict
from .context_builder import serialise
from .contracts import ContextPacket, QueryResolution, TypedQuery
from .errors import OverrideNotAudited, QueryUnbounded
from .query_engine import READABLE_ENTITIES, ReadModelSchema, plan, resolve
from .tool_router import Routing

if TYPE_CHECKING:  # pragma: no cover - import cycle avoidance only
    from ..b8_store import B8Store

__all__ = [
    "AUDIT_TABLES",
    "CallReceipt",
    "OverrideReceipt",
    "PacketReceipt",
    "answer_rejected",
    "audit_override",
    "denied_calls",
    "packet_id_for",
    "record_context_packet",
    "record_tool_call",
    "record_turn",
    "refuse_unauthorized",
    "resolve_query",
    "schema_for",
]

#: Where an audit reference may point. §18's audited rows are authorised in different places, and
#: none of them is a table this package owns: a sweep round is B5's, a Judge decision is B3's, and a
#: policy change is recorded as an outbox event. Listed as a mapping from the audit table to its
#: primary key column, so :func:`audit_override` can check the reference resolves without growing a
#: query per table.
AUDIT_TABLES: dict[str, str] = {
    "sw_sweep_round": "round_id",
    "jd_decision_journal": "journal_id",
    "b8_event_outbox": "event_id",
}


@dataclass(frozen=True)
class CallReceipt:
    """What `ai_tool_call` recorded: the id, and whether this write was the first.

    `written=False` is a replay, and it is worth reporting rather than hiding — but it should be rare
    here for a reason worth stating: §22 makes every call a new row, so the only way to collide on
    `call_id` is to record the *same* routing twice, which means a retry loop above this function
    rather than a repeated attempt by the model.
    """

    call_id: str
    tool: str
    allowed: bool
    written: bool


@dataclass(frozen=True)
class PacketReceipt:
    """What `ai_context_packet` recorded. `packet_id` is derived, so a retry is idempotent."""

    packet_id: str
    packet_hash: str
    citations: int
    written: bool


@dataclass(frozen=True)
class OverrideReceipt:
    """A checked override and the audit row it resolved to (SEC-20)."""

    override: Override
    audit_table: str
    audit_ref: str

    @property
    def line(self) -> str:
        return f"{self.override.line} in {self.audit_table}"


def schema_for(store: "B8Store", *, entities: Sequence[str] = ()) -> ReadModelSchema:
    """The read models' columns, from `PRAGMA table_info`, over the allow-list only.

    ``entities`` narrows further and can never widen: every name is intersected with
    :data:`~.query_engine.READABLE_ENTITIES` before the pragma runs, so a caller passing
    `sec_key_usage` gets a schema without it rather than a credential table it can project from
    (SEC-15). The allow-list is the wall; this argument is a convenience for a test that wants a
    two-table schema.

    A table in the allow-list that the database does not have is skipped rather than raised on. The
    honest reading of a missing table at this level is a migration that has not run yet, and
    `ReadModelSchema.columns_for` already refuses a query against an entity the schema lacks — with a
    message about *this* database rather than about a pragma that returned nothing.
    """
    wanted = tuple(READABLE_ENTITIES) if not entities else tuple(
        name for name in entities if str(name).strip() in READABLE_ENTITIES
    )
    found: dict[str, tuple[str, ...]] = {}
    with store.reading() as connection:
        for name in wanted:
            rows = connection.execute(f'PRAGMA table_info("{name}")').fetchall()
            columns = tuple(str(dict(row)["name"]) for row in rows)
            if columns:
                found[name] = columns
    return ReadModelSchema(entities=found)


def resolve_query(
    store: "B8Store",
    query: TypedQuery,
    *,
    schema: ReadModelSchema | None = None,
    shown_to_user: bool = False,
) -> QueryResolution:
    """§9.8's `resolve_query(spec) -> QueryResult`, executed with the bound in the statement (S-11).

    The schema is read from the live database unless one is passed. Passing one is for a caller that
    resolves several queries in a turn and does not want a pragma per query; the default is the safe
    one, because a stale schema is how a renamed column stops being refused.

    :attr:`~.query_engine.QueryPlan.bounded` is checked here, immediately before `execute`, even
    though `plan` always renders a `LIMIT ?`. The check costs nothing and it is placed at the last
    point where the statement could still be something else — a caller that constructed a
    `QueryPlan` by hand, a future planner branch that returns early. S-11 is one of the two rules
    that would fail silently: an unbounded query returns *more* rows, which looks like a working
    feature.
    """
    resolved = schema if schema is not None else schema_for(store)
    prepared = plan(query, resolved)
    if not prepared.bounded:
        raise QueryUnbounded(
            "this statement does not carry its own limit, and S-11 applies the bound in the query "
            "rather than after the fetch - a query bounded afterwards has already read the rows",
            reason_code="QUERY_LIMIT_UNBOUNDED",
            entity=query.entity,
            limit=int(query.limit),
        )
    with store.reading() as connection:
        cursor = connection.execute(prepared.sql, prepared.parameters)
        rows = [dict(row) for row in cursor.fetchall()]
    return resolve(query, rows, shown_to_user=shown_to_user)


def record_tool_call(
    store: "B8Store",
    routing: Routing,
    *,
    recorded_at: str = "",
) -> CallReceipt:
    """Write `routing`'s row — allowed or denied, known tool or not (§5.9, §8.6, S-22, SEC-21).

    One code path for both outcomes. The alternative shape, a caller that writes on the allowed
    branch and a `record_denial` for the other, is how SEC-21's "every denial audited **including
    unknown tools**" becomes true for the denials somebody remembered.

    ``recorded_at`` defaults to the call's `requested_at`. The two are different facts — when the
    model reached, and when the row landed — and a store that had to invent one would invent the
    interesting one; defaulting to equality says "not separately observed" rather than claiming a
    write time nobody measured.
    """
    call = routing.call
    written = store.record_tool_call(
        call_id=call.call_id,
        session_id=call.session_id,
        turn_ordinal=call.turn_ordinal,
        tool_name=call.tool_name,
        tool_known=call.tool_known,
        outcome=call.outcome.value,
        requested_at=call.requested_at,
        denial_reason=call.denial_reason,
        arguments_hash=call.arguments_hash,
        packet_hash=call.packet_hash,
        recorded_at=str(recorded_at) or call.requested_at,
    )
    return CallReceipt(
        call_id=call.call_id,
        tool=call.tool_name,
        allowed=routing.allowed,
        written=bool(written),
    )


def packet_id_for(packet: ContextPacket, *, session_id: str) -> str:
    """`ai_context_packet`'s primary key, derived from the session and the packet hash.

    Derived rather than generated, following `sentinel_ledger.finding_id_for`: a retried write
    computes the same key and reports a replay, where a fresh uuid would insert a second row for one
    packet and make `citation_count` sum to twice the evidence.

    The session is part of the material because the same question asked in two sessions builds the
    same packet, and those are two turns to audit rather than one packet shared between them.
    """
    return digest({"session": str(session_id), "packet": packet.packet_hash})


def record_context_packet(
    store: "B8Store",
    packet: ContextPacket,
    *,
    session_id: str,
) -> PacketReceipt:
    """Store the packet as hashes and citations, never as prose (§9.1, I5, SEC-08, SEC-24).

    The row comes from `context_builder.serialise`, which refuses prose keys and fabricated numbers
    against its own output. This function then passes only the four columns the table has, and the
    surplus keys `serialise` returns — the per-document char counts and shares — are deliberately
    dropped rather than stored: they are useful to a log line and would be a second, unversioned
    description of the packet if they had columns.
    """
    row = serialise(packet, session_id=session_id)
    packet_id = packet_id_for(packet, session_id=session_id)
    written = store.record_context_packet(
        packet_id=packet_id,
        session_id=str(session_id),
        question_hash=str(row["question_hash"]),
        evidence_packet_hash=str(row["evidence_packet_hash"]),
        citations=list(row["citations"]),
        built_at=str(row["built_at"]),
    )
    return PacketReceipt(
        packet_id=packet_id,
        packet_hash=packet.packet_hash,
        citations=int(row["citation_count"]),
        written=bool(written),
    )


def record_turn(
    store: "B8Store",
    verdict: Verdict,
    packet: ContextPacket | None,
    *,
    session_id: str,
) -> PacketReceipt | None:
    """Write what one turn produced: the packet if there was one, and nothing else.

    `agent.answer` returns `(verdict, packet)` precisely so this function exists — the packet has to
    be stored whether the answer was accepted, rejected as uncited, or degraded to
    `PROVIDER_UNAVAILABLE`, because the evidence that was gathered is the reproducible part of every
    one of those outcomes.

    The *answer* is not stored, and that is not an omission. §7.1 declares no answer table: the row
    is the packet plus the `ai_tool_call` trail, and a stored answer body would be a model's prose
    outliving the turn — §26.3's "a model's raw prompt" rule pointed the other way. The rejection
    reaches the outbox as `AI_ANSWER_REJECTED_UNCITED` when the control plane emits it alongside the
    state it changes.
    """
    if packet is None:
        return None
    return record_context_packet(store, packet, session_id=session_id)


def answer_rejected(verdict: Verdict, packet: ContextPacket | None) -> dict[str, Any]:
    """§26.2's `ai.rejected` line, as fields rather than a formatted string.

    The packet hash and the reason code, and no answer text. A log line quoting the rejected answer
    is the annotation S-13 refused, arriving through the logger instead of through the UI — and the
    two distinguishable reason codes (`REJECTED_UNCITED`, `CITATION_PACKET_MISMATCH`) are what make
    the line worth reading without it.
    """
    return {
        "event": "ai.rejected",
        "reason_code": str(verdict.reason_code or "REJECTED_UNCITED"),
        "packet_hash": packet.packet_hash if packet is not None else None,
        "citations": len(packet.documents) if packet is not None else 0,
        "detail": str(verdict.detail)[:120],
    }


def denied_calls(store: "B8Store", *, session_id: str | None = None) -> list[dict[str, Any]]:
    """Every denied call, for the reviewer §5.9 wrote the audit for.

    A thin pass-through, and named here anyway: "which capabilities has the assistant reached for
    and been refused" is the question this table exists to answer, and a reader looking for it in
    `core/ai_interface` should find a function rather than have to know the store's method name.
    """
    return store.denied_tool_calls(session_id=session_id)


def audit_override(
    store: "B8Store",
    action: str,
    *,
    actor: str,
    audit_table: str,
    audit_ref: str,
    reason: str = "",
) -> OverrideReceipt:
    """SEC-20's door: an override, its audit row, and a check that the row exists.

    Three refusals, and the third is the one only a store can make. `authorization.require_audited`
    catches an override of a nobody row and an override with no reference; what it cannot catch is a
    reference that resolves to nothing — a plausible-looking `round_id` that was never written, which
    is what an override recorded *before* its audit row looks like from here.

    ``audit_table`` is checked against :data:`AUDIT_TABLES` rather than interpolated from the
    caller's string. The lookup is what makes the `f`-string below safe, and the reason it is a
    lookup rather than a validation is S-10's argument in miniature: a name that came out of a
    constant cannot be a statement.
    """
    override = require_audited(action, actor=actor, audit_ref=audit_ref, reason=reason)
    table = str(audit_table).strip()
    key = AUDIT_TABLES.get(table)
    if key is None:
        raise OverrideNotAudited(
            "an audit reference points at one of B8's audit trails, and that is not one of them",
            reason_code="AUDIT_TABLE_UNKNOWN",
            table=table[:40],
            tables=",".join(sorted(AUDIT_TABLES))[:120],
        )
    try:
        with store.reading() as connection:
            found = connection.execute(
                f'SELECT 1 FROM "{table}" WHERE "{key}" = ?', (override.audit_ref,)
            ).fetchone()
    except sqlite3.Error:
        found = None
    if found is None:
        raise OverrideNotAudited(
            "the audit row this override names is not there, so the override is recorded and the "
            "reason it was permitted is not",
            reason_code="AUDIT_ROW_MISSING",
            action=override.action[:60],
            actor=override.actor[:40],
            table=table[:40],
        )
    return OverrideReceipt(override=override, audit_table=table, audit_ref=override.audit_ref)


def refuse_unauthorized(action: str, *, caller: str = "") -> str:
    """§18's table, applied — re-exported under the name a caller looking for a gate would reach for.

    Delegates to `authorization.require_authorized` and adds nothing. It is here because this is the
    module a caller with a store in hand is already importing, and the failure it prevents is the
    caller who does not find an authorisation check in the ledger and writes an `if` instead.
    """
    return require_authorized(action, caller=caller)
