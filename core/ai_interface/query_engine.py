"""§9.2's capability worth having: a typed query over read models, and the SQL nobody wrote by hand.

"Show me every candidate that failed ladder step 4 with turnover between 10% and 30%" becomes a
:class:`~.contracts.TypedQuery` — "not generated code. Not SQL. A typed spec against a known
schema" — and this module turns that spec into a parameterised statement. The distinction that makes
it safe is narrow but total: **every fragment of the statement comes from an enum member or a column
name that the live schema confirmed**, and every value goes in as a parameter. There is no path from
a model's string to the statement text.

Four things happen here, in this order, and the order is the design:

1. :func:`plan` asks :class:`ReadModelSchema` for the entity's columns. An entity outside
   :data:`READABLE_ENTITIES` is refused before its columns are even looked up — S-6's shape: "by
   allow-list of readable paths, not by deny-list of secret ones". A table added to B8 tomorrow is
   not queryable until somebody adds it here on purpose, which is SEC-15 exactly ("adding a new
   secret-shaped file does not become readable").
2. Every column the spec mentions — projected, filtered, ordered — is checked against that entity's
   real columns, and the refusal lists the valid ones (E-49). §6.6: "field names are validated
   against the read-model schema, not against a string list that drifts", which is why the schema is
   an argument built from `PRAGMA table_info` rather than a constant in this file.
3. The `LIMIT` goes into the statement (S-11: "the bound is applied in the query, not after"). It is
   a parameter, and :class:`~.contracts.QueryResolution` re-checks the row count on the way back —
   two halves of the same rule, because a bound in the SQL is worthless if a later `fetchall` over a
   different cursor is what actually reaches the user.
4. :attr:`QueryPlan.rendered` carries the spec back in the form §9.2 requires to be shown to the
   user. Rendered from the *spec*, not from the SQL: a researcher checking whether the assistant
   understood them should not have to read SQL to do it.

`from_catalogue_spec` converts B2's `tools.QuerySpec` — the inert catalogue's mapping-shaped
argument — into B8's typed one, so `query_read_models` arriving through B2's `ToolSurface` and a spec
built directly here cannot disagree about what is legal.

Pure: no store, no connection, no clock. The schema and the rows are both caller arguments, which is
what lets a test drive a malformed spec against a real schema without a database.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Mapping, Sequence

from .contracts import (
    Filter,
    FilterOp,
    QueryResolution,
    SortDirection,
    TypedQuery,
)
from .errors import QueryNotTyped, UnknownQueryField

__all__ = [
    "MODEL_ENTITIES",
    "OPERATOR_SQL",
    "READABLE_ENTITIES",
    "QueryPlan",
    "ReadModelSchema",
    "from_catalogue_spec",
    "plan",
    "refuse_raw_sql",
    "resolve",
]

#: The entities the assistant may query, by name. An allow-list, and short on purpose: these are
#: the tables a researcher asks questions about. Everything else in B8's schema — the outbox, the
#: projection state, the credential usage rows — is reachable by the control plane and not by a
#: question, and S-6 puts the burden the right way round: a new table is unreadable until somebody
#: decides otherwise.
#:
#: `sec_key_usage` is *deliberately* absent even though it holds no key. Its rows are per-key health,
#: and a question that can enumerate which credentials exist and when each was last throttled is a
#: question that maps the credential pool. §19's boundary is about keys; this is about not answering
#: reconnaissance for free.
READABLE_ENTITIES: frozenset[str] = frozenset({
    "cn_council_result", "cn_seat_outcome", "gt_gate_eval", "gt_ladder_report", "gt_ladder_step",
    "jd_decision_journal", "sw_sweep_round", "sw_sweep_variant", "st_pyramid_score",
    "st_submission_day", "sb_approval", "sb_tag_checklist", "tr_post_submission", "sn_baseline",
    "sn_finding", "ai_context_packet", "ai_tool_call",
})

#: B2's read-model names to B8's tables, for the specs that arrive through `query_read_models`.
#: Explicit and short, because B2's `QUERYABLE_MODELS` is a list of *screen* names — B2's DTOs are
#: shaped for a panel, and most of them are assembled from several tables rather than being one.
#: A name with no entry is refused rather than guessed at: a mapping invented at call time is how
#: "councils" would come to mean whichever table sorted first.
MODEL_ENTITIES: dict[str, str] = {
    "councils": "cn_council_result",
    "model_reviews": "cn_seat_outcome",
    "gate_decisions": "gt_gate_eval",
}

#: `FilterOp` to SQL, with the parameter arity each one needs. The only place an operator becomes
#: text, and it is a lookup rather than a format string, so an operator with no entry raises instead
#: of producing a statement with a hole in it.
OPERATOR_SQL: dict[FilterOp, tuple[str, int]] = {
    FilterOp.EQ: ("= ?", 1),
    FilterOp.NE: ("!= ?", 1),
    FilterOp.LT: ("< ?", 1),
    FilterOp.LTE: ("<= ?", 1),
    FilterOp.GT: ("> ?", 1),
    FilterOp.GTE: (">= ?", 1),
    FilterOp.IN: ("IN", -1),
    FilterOp.BETWEEN: ("BETWEEN ? AND ?", 2),
    FilterOp.IS_NULL: ("IS NULL", 0),
    FilterOp.IS_NOT_NULL: ("IS NOT NULL", 0),
}


@dataclass(frozen=True)
class ReadModelSchema:
    """What the read models actually have, as an argument rather than a constant.

    Built from the live database by `ai_ledger.schema_for`, so the validation E-49 performs is
    against the columns that exist rather than against a list somebody remembered to update. §6.6 is
    explicit about the difference, and the failure it prevents is the quiet one: a renamed column
    that a stale allow-list still accepts produces `no such column` from SQLite, three layers below
    the model that asked.
    """

    entities: Mapping[str, tuple[str, ...]]

    def __post_init__(self) -> None:
        object.__setattr__(self, "entities", {
            str(name): tuple(str(column) for column in columns)
            for name, columns in self.entities.items()
        })

    @property
    def readable(self) -> tuple[str, ...]:
        return tuple(sorted(set(self.entities) & READABLE_ENTITIES))

    def columns_for(self, entity: str) -> tuple[str, ...]:
        """The columns of ``entity``, refusing anything outside the allow-list (S-6, SEC-15)."""
        name = str(entity)
        if name not in READABLE_ENTITIES:
            raise UnknownQueryField(
                "that entity is not readable: the assistant queries an allow-list, so a table "
                "nobody added here is not queryable (S-6, SEC-15)",
                reason_code="QUERY_ENTITY_UNKNOWN",
                entity=name[:60],
                readable=",".join(self.readable)[:160],
            )
        if name not in self.entities:
            raise UnknownQueryField(
                "that entity is readable in policy but absent from this schema, which is a "
                "migration that has not run rather than a question that cannot be asked",
                reason_code="QUERY_ENTITY_ABSENT",
                entity=name[:60],
            )
        return self.entities[name]

    def check(self, query: TypedQuery) -> tuple[str, ...]:
        """Every field the query mentions, confirmed. Raises listing the valid names (E-49)."""
        columns = self.columns_for(query.entity)
        unknown = tuple(name for name in query.fields if name not in columns)
        if unknown:
            raise UnknownQueryField(
                "no such field on that entity",
                reason_code="QUERY_FIELD_UNKNOWN",
                entity=query.entity[:40],
                unknown=",".join(unknown)[:80],
                valid=",".join(columns)[:160],
            )
        return columns


@dataclass(frozen=True)
class QueryPlan:
    """A parameterised statement, its parameters, and the spec in the form the user is shown.

    The three travel together because §9.2 requires the last one to reach the researcher, and a plan
    that carried only `sql` would make `rendered` something a caller reconstructs — which is the one
    way the line shown to the user could stop describing the query that ran.

    `bounded` is derived, not set: it asks whether the statement itself contains the `LIMIT`, which
    is S-11's actual claim. A plan for which it is `False` cannot be produced by :func:`plan`; the
    property exists so a test can assert the positive rather than trusting a comment.
    """

    query: TypedQuery
    sql: str
    parameters: tuple[Any, ...]

    @property
    def bounded(self) -> bool:
        return "LIMIT ?" in self.sql and self.parameters[-1:] == (self.query.limit,)

    @property
    def rendered(self) -> str:
        return self.query.rendered

    @property
    def spec_hash(self) -> str:
        return self.query.spec_hash


def _quote(column: str) -> str:
    """A validated column name as an identifier.

    Reached only after :meth:`ReadModelSchema.check`, so the name came out of `PRAGMA table_info`
    rather than out of the spec. The quoting is for columns that collide with SQL keywords, not for
    safety — the safety is that this function is never called on an unvalidated string.
    """
    return f'"{column}"'


def _where(filters: Iterable[Filter]) -> tuple[str, tuple[Any, ...]]:
    """The `WHERE` clause and its parameters, with every value a placeholder.

    An operator missing from :data:`OPERATOR_SQL` raises rather than rendering. `FilterOp` is a
    closed enum and the table covers all ten members, so this is the branch that fires the day
    somebody adds an eleventh and forgets this file — which is better than a statement with a hole.
    """
    clauses: list[str] = []
    parameters: list[Any] = []
    for item in filters:
        if item.op not in OPERATOR_SQL:
            raise QueryNotTyped(
                "that operator has no SQL form, so it is not an operator this engine has",
                reason_code="QUERY_OPERATOR_UNKNOWN",
                field=item.field[:40],
                op=str(item.op)[:20],
            )
        fragment, arity = OPERATOR_SQL[item.op]
        if item.op is FilterOp.IN:
            values = tuple(item.value)
            placeholders = ", ".join("?" for _ in values)
            clauses.append(f"{_quote(item.field)} IN ({placeholders})")
            parameters.extend(values)
            continue
        clauses.append(f"{_quote(item.field)} {fragment}")
        if arity == 2:
            parameters.extend(item.value)
        elif arity == 1:
            parameters.append(item.value)
    return (" AND ".join(clauses), tuple(parameters))


def plan(query: TypedQuery, schema: ReadModelSchema) -> QueryPlan:
    """``query`` as a parameterised statement, or a refusal naming the fields that exist.

    Every fragment of the returned SQL comes from one of three places: a literal in this function,
    an entry in :data:`OPERATOR_SQL` keyed by an enum member, or a column name the schema confirmed.
    The spec's values appear only in :attr:`QueryPlan.parameters`. That is the whole of S-10's "no
    SQL string, no code, no free-text predicate reaches the database" — not a sanitiser, but the
    absence of a path.

    The `LIMIT` is in the statement and its bound is a parameter (S-11). It is checked again on the
    way back by :class:`~.contracts.QueryResolution`, because a statement that says `LIMIT ?` proves
    nothing about the cursor a caller actually read.
    """
    schema.check(query)
    columns = ", ".join(_quote(name) for name in query.projection)
    statement = f"SELECT {columns} FROM {_quote(query.entity)}"
    clause, parameters = _where(query.filters)
    if clause:
        statement += f" WHERE {clause}"
    if query.order_by:
        statement += " ORDER BY " + ", ".join(
            f"{_quote(column)} {direction.value}" for column, direction in query.order_by
        )
    statement += " LIMIT ?"
    return QueryPlan(query=query, sql=statement, parameters=parameters + (query.limit,))


def resolve(
    query: TypedQuery,
    rows: Sequence[Mapping[str, Any]],
    *,
    shown_to_user: bool = False,
) -> QueryResolution:
    """The rows as a resolution, with the two checks that survive the fetch.

    First, no row may carry a column the projection did not ask for. A wider row means whatever ran
    was not :func:`plan`'s statement — a `SELECT *` somewhere, or a resolver returning its own DTO —
    and §6.6's "explicit fields; no `*`" is a claim about what reaches the model, not about what the
    statement said. Second, the row count against the limit, which is
    :class:`~.contracts.QueryResolution`'s own `__post_init__` (S-11's second half).
    """
    allowed = set(query.projection)
    for row in rows:
        extra = tuple(sorted(str(key) for key in row if str(key) not in allowed))
        if extra:
            raise UnknownQueryField(
                "a row came back wider than the projection, so the statement that ran was not the "
                "one that was planned (§6.6: explicit fields, no '*')",
                reason_code="QUERY_ROW_WIDER_THAN_PROJECTION",
                entity=query.entity[:40],
                extra=",".join(extra)[:120],
            )
    return QueryResolution(
        query=query,
        rows=tuple(dict(row) for row in rows),
        bounded_in_query=True,
        shown_to_user=bool(shown_to_user),
    )


def from_catalogue_spec(spec: Any) -> TypedQuery:
    """B2's `tools.QuerySpec` as B8's :class:`~.contracts.TypedQuery`.

    One direction only. B2's spec is the argument shape of an inert catalogue entry — `model` is a
    screen name, `filters` is a mapping, and equality is the only predicate a mapping can express —
    so this widens nothing: every filter becomes `EQ`, or `IN` when the value is already a sequence,
    which is the only reading of `{"ladder_step": [3, 4]}` that is not a guess.

    `sort` entries may carry a leading `-` for descending, which is the convention B2's own callers
    use. Anything else about the spec that this cannot express is a spec that should have been built
    here in the first place.
    """
    model = str(getattr(spec, "model", "")).strip().lower()
    entity = MODEL_ENTITIES.get(model, model)
    if entity not in READABLE_ENTITIES:
        raise UnknownQueryField(
            "that read model has no queryable table behind it: B2's catalogue names screens, and a "
            "screen assembled from several tables is not one entity to filter",
            reason_code="QUERY_ENTITY_UNMAPPED",
            model=model[:60],
            mapped=",".join(sorted(MODEL_ENTITIES))[:120],
        )
    filters: list[Filter] = []
    for name, value in dict(getattr(spec, "filters", {}) or {}).items():
        if isinstance(value, (list, tuple)):
            filters.append(Filter(field=str(name), op=FilterOp.IN, value=tuple(value)))
        elif value is None:
            filters.append(Filter(field=str(name), op=FilterOp.IS_NULL))
        else:
            filters.append(Filter(field=str(name), op=FilterOp.EQ, value=value))
    order_by = tuple(
        (str(column)[1:], SortDirection.DESC) if str(column).startswith("-")
        else (str(column), SortDirection.ASC)
        for column in getattr(spec, "sort", ()) or ()
    )
    return TypedQuery(
        entity=entity,
        filters=tuple(filters),
        order_by=order_by,
        limit=int(getattr(spec, "limit", 0) or 0),
        projection=tuple(str(name) for name in getattr(spec, "fields", ()) or ()),
    )


def refuse_raw_sql(text: str, *, reason: str = "") -> None:
    """The refusal under the name a "just let it write the query" shortcut would reach for (S-10).

    There is no branch that would accept a statement, so this is not a filter — it is the answer to
    the reader who has a legitimately awkward question and a working `SELECT` in their hand. §6.6:
    "not generated code. Not SQL. A typed spec against a known schema." The awkward question is
    worth an operator writing the read model; it is not worth the path.

    Short, because `B8Error` truncates at `MAX_TEXT_CHARS` and ``reason`` is appended last.
    """
    raise QueryNotTyped(
        "this engine takes a typed spec, not a statement: §6.6 is 'not generated code, not SQL', "
        "and a query the model composed is a predicate nobody validated"
        + (f" (asked because: {reason})" if reason else ""),
        reason_code="QUERY_NOT_TYPED",
        length=len(str(text)),
    )
