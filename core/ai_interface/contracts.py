"""The values `core/ai_interface` passes around, and the ones that cannot hold what they must not.

B2 owns the *catalogue* — `permissions.py`'s matrix and `tools.py`'s inert `ToolSpec` rows. This
file owns B8's wiring types: §6.6's typed query, §6.7's inert envelope, §9.5's context packet, and
the answer that a citation check either lets through or rejects.

Four families, and the rule each one makes structural:

1. :class:`TypedQuery` with :class:`Filter` and :class:`FilterOp` — §6.6 and S-10. "No free-text
   predicate, no raw SQL, no expression string, no lambda." There is no field on
   :class:`TypedQuery` a predicate string could live in, and `op` is a closed enum, so an unknown
   operator is a construction failure rather than a value something downstream interprets.
2. :class:`Evidence`, :class:`PacketDocument` and :class:`ContextPacket` — §9.5, S-1 and S-12.
   Every external string is wrapped by `core/compliance/untrusted_text.wrap` on the way in, and
   the packet knows each document's *share* of itself, because a bound nobody computes is a bound
   nobody enforces.
3. :class:`Citation` and :class:`Answer` — S-13 and F-34/F-35. An answer carries the packet hash it
   was built against and the `model_link` that produced it. §9.6: `ToolResult` names "the **actual
   answering chain link**, not the gateway — required for reproducibility".
4. :class:`Proposal` with :class:`InertEnvelope` — §6.7. `accepted` is `Literal[False]`, and the
   constructor refuses a truthy value, so an accepted envelope from the AI path cannot be built at
   all. A `bool` "would allow `True` and rely on nobody passing it."

:class:`ToolCall` is the audit row `ai_tool_call` stores, as a value. It exists because §5.9 and
S-22 want the *denials* recorded, unknown tool names included, and a denial that is only a log line
is not a row anybody can query later.

The drift guards at the bottom `raise` at import time. :class:`ToolOutcome` is generated from the
same vocabulary `ai_tool_call.outcome`'s `CHECK` is, and :class:`EvidenceKind` must cover S-1's four
external string kinds — "platform text, retrieved document, model output, prior lesson" — because a
fifth kind added to the system with no member here is a string that reaches a prompt unwrapped.

Pure: no clock, no store, no provider, no filesystem. Every timestamp is a caller argument.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any, ClassVar, Literal, Mapping

from ..b8_hash import digest, fp6
from ..b8_store import AI_OUTCOMES
from ..compliance.untrusted_text import UNTRUSTED_LABEL, wrap
from ..judges.severity import ThresholdSource
from .errors import (
    AnswerUncited,
    CapabilityDenied,
    ExecutionRefused,
    PacketDominated,
    QueryNotTyped,
    QueryUnbounded,
)

__all__ = [
    "AI_CITATION",
    "BOUNDS",
    "EXTERNAL_STRING_KINDS",
    "Answer",
    "AnswerStatus",
    "Citation",
    "ContextPacket",
    "Evidence",
    "EvidenceKind",
    "Filter",
    "FilterOp",
    "InertEnvelope",
    "PacketDocument",
    "Proposal",
    "SortDirection",
    "ToolCall",
    "ToolOutcome",
    "TypedQuery",
    "bound",
    "wrap_external",
]

AI_CITATION = "B8.md §9.1-9.6, B8_EXPANDED.md §5.9, §6.6, §6.7, S-1, S-10..S-13, S-21"

#: Every numeric bound in this package, in one table, each with its provenance. `core/security`
#: makes the argument and it holds here verbatim: "thresholds scattered across watchers are
#: thresholds nobody can review." Not one of these is measured, and the table says so rather than
#: implying authority a literal in a branch would borrow.
BOUNDS: dict[str, tuple[int, ThresholdSource, str]] = {
    "query_limit_default": (
        100,
        ThresholdSource.POLICY,
        "§6.6 wants a default from config with a hard maximum; this is the default a caller gets "
        "when it names none, and it is a screenful rather than a measurement",
    ),
    "query_limit_max": (
        1000,
        ThresholdSource.POLICY,
        "S-11's hard maximum. B2's QuerySpec already refuses above 1000, and the two must agree or "
        "the same query is legal through one door and not the other",
    ),
    "packet_chars_max": (
        60_000,
        ThresholdSource.UNMEASURED,
        "no context window has been measured from here, and U-2 forbids probing a gateway; the "
        "figure is a bound that keeps a packet reviewable by a human, not a model's real limit",
    ),
    "document_chars_max": (
        20_000,
        ThresholdSource.UNMEASURED,
        "S-12 is 'bounded per document' as well as per packet, and this is the absolute half of it: "
        "it applies at any document count, including the two-document packet the share rule cannot",
    ),
    "document_share_percent": (
        40,
        ThresholdSource.POLICY,
        "S-12: 'one retrieved document cannot dominate a packet'. Two documents can still fill it; "
        "the rule is about a single stuffed document, so the share is well above an even split",
    ),
    "documents_min_for_share": (
        3,
        ThresholdSource.POLICY,
        "three, not two, and the reason is arithmetic rather than policy: in a packet of two the "
        "larger document is always at least half of it, so a 40% share cap would refuse every "
        "two-document packet ever built. The two-document case is bounded by document_chars_max, "
        "which is the absolute half of S-12 and applies at every count",
    ),
    "response_bytes_max": (
        8_000_000,
        ThresholdSource.UNMEASURED,
        "S-21's refusal is on the decompressed size; nobody has measured a legitimate maximum, so "
        "this is chosen to be far above any real answer and far below a memory problem",
    ),
}


def bound(name: str) -> int:
    """One bound from :data:`BOUNDS`, raising for a name nobody reviewed."""
    if name not in BOUNDS:
        raise KeyError(f"no bound named {name!r}; every bound in this package lives in BOUNDS")
    return int(BOUNDS[name][0])


class ToolOutcome(str, Enum):
    """What happened to a tool call. Two members, because §5.9 admits no third.

    There is no `ERROR`: a resolver that raised is still an `ALLOWED` call that failed, and folding
    the two together would let a denial hide inside a plumbing problem.
    """

    ALLOWED = "ALLOWED"
    DENIED = "DENIED"


class AnswerStatus(str, Enum):
    """How an answer turn ended.

    `PROVIDER_UNAVAILABLE` is a status and not an exception on purpose. §9.6: "no gateway reachable
    → `PROVIDER UNAVAILABLE`, fall back to read-only deterministic queries. **A model outage must
    never break the UI**" — and an exception propagating out of the assistant loop is exactly how a
    model outage breaks a UI.

    `REJECTED_UNCITED` is a status *as well as* an error, for the same reason from the other side:
    `agent.answer` returns it so the UI can render the rejection, and `citation_validator` raises
    it so a caller that asked for the answer's text cannot receive an unchecked one by ignoring a
    field.
    """

    ANSWERED = "ANSWERED"
    REJECTED_UNCITED = "REJECTED_UNCITED"
    PROVIDER_UNAVAILABLE = "PROVIDER_UNAVAILABLE"


class FilterOp(str, Enum):
    """§6.6's closed operator set. "An unknown op raises."

    Chosen to be what a read-model question actually needs — equality, ordering, membership, a
    range, and presence. There is no `LIKE`, no `MATCH`, and no `REGEX`, because each of those
    takes a pattern, and a pattern is a small language: the moment one is accepted, "no free-text
    predicate" is true only in the sense that the predicate is short.
    """

    EQ = "EQ"
    NE = "NE"
    LT = "LT"
    LTE = "LTE"
    GT = "GT"
    GTE = "GTE"
    IN = "IN"
    BETWEEN = "BETWEEN"
    IS_NULL = "IS_NULL"
    IS_NOT_NULL = "IS_NOT_NULL"


class SortDirection(str, Enum):
    ASC = "ASC"
    DESC = "DESC"


class EvidenceKind(str, Enum):
    """S-1's four external string kinds, by name.

    "Every external string — platform text, retrieved document, model output, prior lesson — is
    `untrusted_text.wrap()`ed before it enters a prompt or a stored artifact." S-9 singles the last
    one out: "prior agent lessons enter as untrusted context. A lesson can inform; it cannot
    instruct." A lesson arriving as `DOCUMENT` would still be wrapped, but the packet would no
    longer show that the ledger is being read back into a prompt, and §17's closing line is that
    this is what makes the ledger a self-reinforcing injection channel.
    """

    PLATFORM_TEXT = "PLATFORM_TEXT"
    DOCUMENT = "DOCUMENT"
    MODEL_OUTPUT = "MODEL_OUTPUT"
    PRIOR_LESSON = "PRIOR_LESSON"


#: S-1's list in the spec's own words, so a member dropped in a refactor leaves a visible hole.
EXTERNAL_STRING_KINDS: tuple[str, ...] = (
    "platform text", "retrieved document", "model output", "prior lesson",
)


def wrap_external(text: str, *, source: str, kind: EvidenceKind | str) -> str:
    """B1's wrapper, reached through one door so no call site can forget the label.

    Every external string in this package goes through here rather than through
    `untrusted_text.wrap` directly. That is not indirection for its own sake: `wrap` takes `kind`
    as a free string, and a caller passing `kind="lesson"` produces a packet that still looks
    wrapped while losing the distinction S-9 depends on. Here `kind` is an :class:`EvidenceKind`.
    """
    name = kind.value if isinstance(kind, EvidenceKind) else str(EvidenceKind(str(kind)).value)
    return wrap(str(text), source=str(source), kind=name)


#: Substrings whose presence in a *field name* or a *value* means someone is writing a statement.
#: Deliberately not a sanitiser: nothing here strips them, because a stripped `SELECT` leaves a
#: query whose author believed it would run and a reader who cannot tell what was asked.
_STATEMENT_MARKERS: tuple[str, ...] = (
    "select ", "insert ", "update ", "delete ", "drop ", "union ", "join ", "where ",
    "--", "/*", "*/", ";", "\x00",
)
#: Field names that are not fields. A spec carrying one of these is a spec whose author expected a
#: string to be interpreted, and §6.6 has no interpreter.
_FORBIDDEN_FIELDS: tuple[str, ...] = (
    "sql", "raw_sql", "query", "code", "expression", "predicate", "lambda", "eval", "exec",
    "script", "where", "having",
)


def _statement_shaped(value: Any) -> str | None:
    """The first statement marker in ``value``, or ``None``. Applied to names *and* values."""
    text = str(value).lower()
    for marker in _STATEMENT_MARKERS:
        if marker in text:
            return marker
    return None


def _column_shaped(value: Any) -> bool:
    """Is ``value`` a column name — an ASCII SQL identifier and nothing else?

    The positive half of :func:`_statement_shaped`'s negative one, and the reason both exist: a
    marker list catches what somebody thought of, and this catches everything else. `__import__('os')`
    and `{{ 7*7 }}` contain no SQL marker and are not column names either, and while
    `ReadModelSchema.check` would refuse them a step later, S-10's rule is that no such string
    survives *construction* — a name that becomes a `TypedQuery` field is a name some future planner
    could render.

    ASCII deliberately. A unicode identifier is a legal Python name and an unlikely column, and the
    homoglyph case — a Cyrillic `а` in `observed` — is a name that reads as one thing and matches
    another, which is a review hazard rather than a feature anybody needs.
    """
    text = str(value)
    if not text or not text.isascii():
        return False
    if not (text[0].isalpha() or text[0] == "_"):
        return False
    return all(char.isalnum() or char == "_" for char in text)


@dataclass(frozen=True)
class Filter:
    """One typed predicate: a field, a closed operator, and a value of the shape that operator takes.

    The arity checks are the interesting part. `IN` without a sequence, `BETWEEN` without exactly
    two bounds, or `IS_NULL` *with* a value are all refused — not because a permissive version
    would be exploitable today, but because each one is a filter whose meaning the engine would have
    to guess, and a guessed filter is rendered back to the user (§9.2) as though it were what they
    asked for.
    """

    field: str
    op: FilterOp
    value: Any = None

    def __post_init__(self) -> None:
        name = str(self.field).strip()
        if not name or name != str(self.field):
            raise QueryNotTyped(
                "a filter names a field, without padding",
                reason_code="QUERY_FIELD_MALFORMED",
                field=str(self.field)[:60],
            )
        if name.lower() in _FORBIDDEN_FIELDS:
            raise QueryNotTyped(
                "that is not a field name, it is a language",
                reason_code="QUERY_NOT_TYPED",
                field=name,
            )
        marker = _statement_shaped(name)
        if marker is not None:
            raise QueryNotTyped(
                "a field name carrying statement punctuation is a statement",
                reason_code="QUERY_NOT_TYPED",
                field=name[:60],
                marker=marker.strip() or "nul",
            )
        if not _column_shaped(name):
            raise QueryNotTyped(
                "a filter's field is a column name: letters, digits and underscores",
                reason_code="QUERY_FIELD_NOT_IDENTIFIER",
                field=name[:60],
            )
        if not isinstance(self.op, FilterOp):
            object.__setattr__(self, "op", FilterOp(str(self.op)))
        if callable(self.value):
            raise QueryNotTyped(
                "a filter value is data; a callable is code",
                reason_code="QUERY_NOT_TYPED",
                field=name,
            )
        for candidate in self.value if isinstance(self.value, (list, tuple)) else (self.value,):
            found = _statement_shaped(candidate) if isinstance(candidate, str) else None
            if found is not None:
                raise QueryNotTyped(
                    "a filter value cannot contain a statement",
                    reason_code="QUERY_NOT_TYPED",
                    field=name,
                    marker=found.strip() or "nul",
                )
        if self.op in {FilterOp.IS_NULL, FilterOp.IS_NOT_NULL}:
            if self.value is not None:
                raise QueryNotTyped(
                    f"{self.op.value} takes no value",
                    reason_code="QUERY_FILTER_ARITY",
                    field=name,
                )
            return
        if self.op is FilterOp.IN:
            if not isinstance(self.value, (list, tuple)) or not self.value:
                raise QueryNotTyped(
                    "IN takes a non-empty sequence",
                    reason_code="QUERY_FILTER_ARITY",
                    field=name,
                )
            object.__setattr__(self, "value", tuple(self.value))
            return
        if self.op is FilterOp.BETWEEN:
            if not isinstance(self.value, (list, tuple)) or len(self.value) != 2:
                raise QueryNotTyped(
                    "BETWEEN takes exactly two bounds",
                    reason_code="QUERY_FILTER_ARITY",
                    field=name,
                )
            object.__setattr__(self, "value", tuple(self.value))
            return
        if self.value is None:
            raise QueryNotTyped(
                f"{self.op.value} needs a value",
                reason_code="QUERY_FILTER_ARITY",
                field=name,
            )

    @property
    def rendered(self) -> str:
        """The filter as a human reads it, for §9.2's "the resolved query is shown to the user"."""
        if self.op in {FilterOp.IS_NULL, FilterOp.IS_NOT_NULL}:
            return f"{self.field} {self.op.value.replace('_', ' ').lower()}"
        if self.op is FilterOp.BETWEEN:
            low, high = self.value
            return f"{self.field} between {low!r} and {high!r}"
        if self.op is FilterOp.IN:
            return f"{self.field} in ({', '.join(repr(item) for item in self.value)})"
        return f"{self.field} {self.op.value.lower()} {self.value!r}"


@dataclass(frozen=True)
class TypedQuery:
    """§6.6's spec. Five fields, and no sixth one a string could hide in.

    Named `TypedQuery` rather than `QuerySpec` because B2 already has a `QuerySpec` in
    `core/ai_interface/tools.py` — the inert catalogue's argument type, with `model`/`filters`
    as a mapping. Two classes with one name in one package is a bug waiting for a wrong import, and
    the spec's *shape* is what matters here, not its label. `query_engine.from_catalogue_spec`
    converts B2's into this one, so the two doors cannot disagree about what a query is.

    `projection` is required and cannot be `"*"`. §6.6 says "explicit fields; no `*`", and the
    reason is not tidiness: a projection of everything means a schema change silently widens what
    the assistant can see, which is invariant I7's problem the moment a column named `token` is
    added anywhere.

    `limit` is validated here rather than at execution, so S-11's "applied in the query, not after"
    has no window in which an unbounded spec exists.
    """

    entity: str
    filters: tuple[Filter, ...] = ()
    order_by: tuple[tuple[str, SortDirection], ...] = ()
    limit: int = 0
    projection: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        name = str(self.entity).strip()
        if not name:
            raise QueryNotTyped("a query names an entity", reason_code="QUERY_ENTITY_MISSING")
        object.__setattr__(self, "entity", name)
        object.__setattr__(self, "filters", tuple(self.filters))
        for item in self.filters:
            if not isinstance(item, Filter):
                raise QueryNotTyped(
                    "a filter is a typed Filter, not a string or a mapping",
                    reason_code="QUERY_NOT_TYPED",
                    got=type(item).__name__,
                )
        if not self.projection:
            raise QueryNotTyped(
                "a query lists the fields it wants",
                reason_code="QUERY_PROJECTION_MISSING",
                entity=name,
            )
        fields: list[str] = []
        for column in self.projection:
            text = str(column).strip()
            if text in {"*", ""} or text.endswith(".*"):
                raise QueryNotTyped(
                    "a projection is explicit fields; there is no '*'",
                    reason_code="QUERY_PROJECTION_WILDCARD",
                    entity=name,
                )
            marker = _statement_shaped(text)
            if marker is not None or text.lower() in _FORBIDDEN_FIELDS:
                raise QueryNotTyped(
                    "a projected field is a column name, not an expression",
                    reason_code="QUERY_NOT_TYPED",
                    entity=name,
                    field=text[:60],
                )
            if not _column_shaped(text):
                raise QueryNotTyped(
                    "a projected field is a column name: letters, digits and underscores",
                    reason_code="QUERY_FIELD_NOT_IDENTIFIER",
                    entity=name,
                    field=text[:60],
                )
            fields.append(text)
        object.__setattr__(self, "projection", tuple(fields))
        ordering: list[tuple[str, SortDirection]] = []
        for column, direction in self.order_by:
            text = str(column).strip()
            if not text or _statement_shaped(text) is not None or not _column_shaped(text):
                raise QueryNotTyped(
                    "an order-by names a column",
                    reason_code="QUERY_NOT_TYPED",
                    entity=name,
                    field=text[:60],
                )
            ordering.append((text, direction if isinstance(direction, SortDirection)
                             else SortDirection(str(direction))))
        object.__setattr__(self, "order_by", tuple(ordering))
        requested = int(self.limit) if self.limit else bound("query_limit_default")
        if requested < 1 or requested > bound("query_limit_max"):
            raise QueryUnbounded(
                f"a query's limit is between 1 and {bound('query_limit_max')}",
                reason_code="QUERY_LIMIT_UNBOUNDED",
                entity=name,
                requested=requested,
                maximum=bound("query_limit_max"),
            )
        object.__setattr__(self, "limit", requested)

    @property
    def fields(self) -> tuple[str, ...]:
        """Every column name the spec mentions, for one schema check over the whole spec."""
        return tuple(dict.fromkeys(
            list(self.projection)
            + [item.field for item in self.filters]
            + [column for column, _ in self.order_by]
        ))

    @property
    def rendered(self) -> str:
        """§9.2's "the resolved query is **shown to the user**", as one readable line.

        A query the user cannot read is a query they cannot check — and the thing they are checking
        is whether the model understood them, which no amount of typing can guarantee.
        """
        parts = [f"{', '.join(self.projection)} from {self.entity}"]
        if self.filters:
            parts.append("where " + " and ".join(item.rendered for item in self.filters))
        if self.order_by:
            parts.append("ordered by " + ", ".join(
                f"{column} {direction.value.lower()}" for column, direction in self.order_by
            ))
        parts.append(f"limit {self.limit}")
        return "select " + " ".join(parts)

    @property
    def spec_hash(self) -> str:
        return digest({
            "entity": self.entity,
            "filters": [[item.field, item.op.value, item.value] for item in self.filters],
            "order_by": [[column, direction.value] for column, direction in self.order_by],
            "limit": self.limit,
            "projection": list(self.projection),
        })


@dataclass(frozen=True)
class QueryResolution:
    """A resolved query with its rows, and the rendered spec that must reach the user with them.

    `shown_to_user` is not a flag a caller sets to `True` to make a check pass — `rendered` is
    always populated and always carried, and test 217's requirement ("present in the response
    object") is satisfied by there being no way to construct this without it. The field records
    whether the *UI* has displayed it, which is the control plane's fact to assert, not this
    module's to assume.
    """

    query: TypedQuery
    rows: tuple[Mapping[str, Any], ...] = ()
    bounded_in_query: bool = True
    shown_to_user: bool = False

    def __post_init__(self) -> None:
        object.__setattr__(self, "rows", tuple(self.rows))
        if len(self.rows) > self.query.limit:
            raise QueryUnbounded(
                "more rows came back than the limit allowed, which means the bound was applied "
                "after the fetch and S-11 says it is applied in the query",
                reason_code="QUERY_LIMIT_UNBOUNDED",
                entity=self.query.entity,
                rows=len(self.rows),
                limit=self.query.limit,
            )

    @property
    def rendered(self) -> str:
        return self.query.rendered

    @property
    def row_count(self) -> int:
        return len(self.rows)


@dataclass(frozen=True)
class Evidence:
    """One retrieved item, before it is wrapped. Deterministic retrieval's output (§9.5).

    `kind` is required and has no default. A default would be `DOCUMENT`, and a prior lesson
    arriving as a document is precisely the case S-9 exists to keep visible.
    """

    source: str
    kind: EvidenceKind
    text: str

    def __post_init__(self) -> None:
        if not str(self.source).strip():
            raise PacketDominated(
                "evidence names its source, because a citation resolves to it",
                reason_code="EVIDENCE_SOURCE_MISSING",
            )
        if not isinstance(self.kind, EvidenceKind):
            object.__setattr__(self, "kind", EvidenceKind(str(self.kind)))
        object.__setattr__(self, "source", str(self.source).strip())
        object.__setattr__(self, "text", str(self.text))

    @property
    def digest(self) -> str:
        return digest({"source": self.source, "kind": self.kind.value, "text": self.text})


@dataclass(frozen=True)
class PacketDocument:
    """One wrapped document inside a packet, with the length that makes S-12 checkable.

    `wrapped` is the fenced form, and it is what `chars` counts. Counting the raw text instead
    would let a document take a larger share of the packet than the number said, since the fence and
    the untrusted label are real characters in a real context window.

    The absolute bound is enforced here rather than in :class:`ContextPacket`, because S-12's "per
    document" half does not depend on what else is in the packet: a document over
    `document_chars_max` is a stuffed document whether it arrives alone or with nine others, and a
    packet of one is exactly where the relative share rule has nothing to say.
    """

    source: str
    kind: EvidenceKind
    wrapped: str
    content_digest: str

    def __post_init__(self) -> None:
        if UNTRUSTED_LABEL not in self.wrapped:
            raise PacketDominated(
                "every external string is wrapped before it enters a packet (S-1)",
                reason_code="EVIDENCE_NOT_WRAPPED",
                source=str(self.source)[:60],
            )
        if not isinstance(self.kind, EvidenceKind):
            object.__setattr__(self, "kind", EvidenceKind(str(self.kind)))
        ceiling = bound("document_chars_max")
        if len(self.wrapped) > ceiling:
            raise PacketDominated(
                "this document is over its own character bound, which S-12 applies per document "
                "and not only per packet",
                reason_code="DOCUMENT_TOO_LARGE",
                source=str(self.source)[:60],
                chars=len(self.wrapped),
                ceiling=ceiling,
            )

    @property
    def chars(self) -> int:
        return len(self.wrapped)


@dataclass(frozen=True)
class ContextPacket:
    """§9.5's packet: bounded, wrapped, hashed, and citable.

    Three invariants enforced at construction, so a packet that exists is a packet that obeyed
    them:

    - **Every document is wrapped** (S-1) — checked by :class:`PacketDocument`, one layer down.
    - **No document is over its own bound, and none dominates** (S-12, SEC-22) — the absolute half
      is `document_chars_max`, checked per document regardless of count; the relative half caps each
      document's share of the total once there are `documents_min_for_share` of them. That threshold
      is three rather than two because in a packet of two the larger document is always at least
      half of it, so a 40% share cap applied at two would refuse every two-document packet.
    - **The packet is hashed** — and the hash covers the wrapped bytes, the sources, the kinds and
      the question, so a packet that differs in any of those is a different packet and a citation to
      the old hash stops resolving. That is F-35's mechanism.

    `citations` is derived, never passed. A citation list a caller supplies is a citation list a
    caller can pad.
    """

    question: str
    documents: tuple[PacketDocument, ...]
    built_at: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "documents", tuple(self.documents))
        if not self.documents:
            raise AnswerUncited(
                "a packet with no evidence cannot support a cited answer, and §9.5 puts retrieval "
                "before the model precisely so this case is a refusal rather than a free answer",
                reason_code="PACKET_EMPTY",
            )
        total = sum(item.chars for item in self.documents)
        ceiling = bound("packet_chars_max")
        if total > ceiling:
            raise PacketDominated(
                "the packet is over its character bound",
                reason_code="PACKET_TOO_LARGE",
                chars=total,
                ceiling=ceiling,
            )
        if len(self.documents) >= bound("documents_min_for_share"):
            share = bound("document_share_percent")
            for item in self.documents:
                percent = (item.chars * 100) // max(1, total)
                if percent > share:
                    raise PacketDominated(
                        "one document is over its share of the packet (S-12)",
                        reason_code="PACKET_DOCUMENT_DOMINATES",
                        source=item.source[:60],
                        percent=percent,
                        allowed=share,
                    )

    @property
    def question_hash(self) -> str:
        return digest(str(self.question))

    @property
    def packet_hash(self) -> str:
        return digest({
            "question": str(self.question),
            "documents": [
                {"source": item.source, "kind": item.kind.value, "wrapped": item.wrapped}
                for item in self.documents
            ],
        })

    @property
    def chars(self) -> int:
        return sum(item.chars for item in self.documents)

    @property
    def shares(self) -> tuple[int, ...]:
        total = max(1, self.chars)
        return tuple((item.chars * 100) // total for item in self.documents)

    @property
    def citations(self) -> tuple["Citation", ...]:
        return tuple(
            Citation(
                packet_hash=self.packet_hash,
                ordinal=index,
                source=item.source,
                content_digest=item.content_digest,
            )
            for index, item in enumerate(self.documents, start=1)
        )

    def citation(self, ordinal: int) -> "Citation":
        """The citation at ``ordinal``, or :class:`CitationMismatch` from the validator's door."""
        for item in self.citations:
            if item.ordinal == int(ordinal):
                return item
        raise AnswerUncited(
            "that ordinal is not in this packet",
            reason_code="CITATION_ORDINAL_UNKNOWN",
            ordinal=int(ordinal),
            documents=len(self.documents),
        )


@dataclass(frozen=True)
class Citation:
    """A reference into one packet: the packet's hash, an ordinal, a source, a content digest.

    Four fields rather than one, because each catches a different failure. The packet hash catches
    F-35 (a citation to a packet the answer was not given). The ordinal and source catch a citation
    to a document that is not in *this* packet. The content digest catches the subtler case — the
    same source, cited after its text changed — which is what makes a citation reproducible rather
    than merely plausible.
    """

    packet_hash: str
    ordinal: int
    source: str
    content_digest: str

    def __post_init__(self) -> None:
        if int(self.ordinal) < 1:
            raise AnswerUncited(
                "a citation ordinal starts at 1",
                reason_code="CITATION_ORDINAL_MALFORMED",
                ordinal=int(self.ordinal),
            )
        object.__setattr__(self, "ordinal", int(self.ordinal))

    @property
    def line(self) -> str:
        return f"[{self.ordinal}] {self.source} ({fp6(self.content_digest)})"


@dataclass(frozen=True)
class Answer:
    """What the assistant returns. An `ANSWERED` one without a citation cannot be built.

    The three statuses are three different shapes, and the constructor enforces each:

    - `ANSWERED` needs at least one citation *and* a `model_link`. §9.6: the link that answered,
      "not the gateway that was asked" — reproducibility needs the former and the latter is routing
      noise (`FOUNDATION.md` 8.4).
    - `REJECTED_UNCITED` carries no citations and no text. An answer body kept alongside the
      rejection is an answer a UI will eventually render, and S-13's "rejected, not annotated" is
      about exactly that temptation.
    - `PROVIDER_UNAVAILABLE` carries no model link, because none answered — and may still carry a
      :class:`QueryResolution`, because §9.6's fallback is "read-only deterministic queries", and
      the whole value of that fallback is that the researcher still gets their rows.
    """

    status: AnswerStatus
    text: str = ""
    citations: tuple[Citation, ...] = ()
    packet_hash: str | None = None
    model_link: str | None = None
    resolution: QueryResolution | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.status, AnswerStatus):
            object.__setattr__(self, "status", AnswerStatus(str(self.status)))
        object.__setattr__(self, "citations", tuple(self.citations))
        if self.status is AnswerStatus.ANSWERED:
            if not self.citations:
                raise AnswerUncited(
                    "an answer cites the packet it was built from, or it is rejected (S-13, F-34)",
                    reason_code="REJECTED_UNCITED",
                    packet=str(self.packet_hash or "unstated")[:14],
                )
            if not self.model_link:
                raise AnswerUncited(
                    "an answer names the chain link that produced it, not the gateway (§9.6)",
                    reason_code="MODEL_LINK_MISSING",
                )
            if not self.packet_hash:
                raise AnswerUncited(
                    "an answer names the packet its citations resolve against",
                    reason_code="PACKET_HASH_MISSING",
                )
        elif self.citations:
            raise AnswerUncited(
                "a rejected or unavailable answer carries no citations, because it makes no claim",
                reason_code="REJECTED_UNCITED",
                status=self.status.value,
            )
        if self.status is AnswerStatus.REJECTED_UNCITED and str(self.text).strip():
            raise AnswerUncited(
                "a rejected answer keeps no body: an answer kept beside its rejection is an answer "
                "something will render (S-13 - rejected, not annotated)",
                reason_code="REJECTED_UNCITED",
            )
        if self.status is AnswerStatus.PROVIDER_UNAVAILABLE and self.model_link:
            raise AnswerUncited(
                "no link answered, so none is named",
                reason_code="MODEL_LINK_UNEXPECTED",
                model_link=str(self.model_link)[:40],
            )

    @property
    def usable(self) -> bool:
        return self.status is AnswerStatus.ANSWERED

    @property
    def line(self) -> str:
        if self.status is AnswerStatus.ANSWERED:
            return f"{self.status.value} via {self.model_link} with {len(self.citations)} citations"
        if self.status is AnswerStatus.PROVIDER_UNAVAILABLE:
            rows = self.resolution.row_count if self.resolution else 0
            return (
                f"{self.status.value}: no gateway answered; read-only deterministic queries "
                f"continue ({rows} rows) and the UI keeps rendering"
            )
        return f"{self.status.value}: the answer cited nothing in the packet"


@dataclass(frozen=True)
class InertEnvelope:
    """§6.7: `accepted` is `Literal[False]`, and the constructor refuses anything else.

    The type annotation is the documentation and the `__post_init__` check is the enforcement,
    because `Literal[False]` is erased at runtime — `InertEnvelope(command="X", accepted=True)`
    type-checks as an error and constructs fine without the check. §6.7's argument is that a `bool`
    "would allow `True` and rely on nobody passing it"; a `Literal` with no runtime check relies on
    nobody running the code without a type checker, which is a weaker version of the same hope.

    `error_code` defaults to `AWAITING_HUMAN_CONFIRMATION` — §9.3's happy path. An envelope from the
    AI path is *always* an error in the control plane's vocabulary, and that is the point: the
    control plane's accept branch is unreachable from here.
    """

    command: str
    error_code: str = "AWAITING_HUMAN_CONFIRMATION"
    accepted: Literal[False] = False

    def __post_init__(self) -> None:
        if self.accepted is not False:
            raise ExecutionRefused(
                "an envelope from the AI path cannot be accepted: §6.7 types this Literal[False] so "
                "the control plane's accept branch is unreachable from a model",
                reason_code="EXECUTION_REFUSED",
                command=str(self.command)[:60],
            )
        if not str(self.command).strip():
            raise ExecutionRefused(
                "an envelope names the command it previews",
                reason_code="COMMAND_MISSING",
            )
        if not str(self.error_code).strip():
            raise ExecutionRefused(
                "an inert envelope carries the reason it is inert",
                reason_code="ERROR_CODE_MISSING",
                command=str(self.command)[:60],
            )


@dataclass(frozen=True)
class Proposal:
    """§9.3's whole pipeline as one value: what was proposed, what it would do, and who must confirm.

    `preview` is the five things §9.3 requires a human to see — "command · target · before → after ·
    consequences · reversibility". Required, not optional: a confirmation modal missing the
    before/after is a modal that asks for consent to something unstated.

    `compliance_citation` is B1's citation when the compliance gate refused. §9.3: "run B1's
    compliance gate — refusal shows the citation". A refusal without one is unanswerable by the
    researcher, who cannot tell whether the rule is real.
    """

    envelope: InertEnvelope
    arguments_hash: str
    preview: Mapping[str, str]
    compliance_citation: str | None = None

    #: The five keys a human confirmation modal must show (§9.3).
    PREVIEW_KEYS: ClassVar[tuple[str, ...]] = (
        "command", "target", "before_after", "consequences", "reversibility",
    )

    def __post_init__(self) -> None:
        missing = tuple(key for key in self.PREVIEW_KEYS if not str(self.preview.get(key, "")).strip())
        if missing:
            raise ExecutionRefused(
                "a proposal previews command, target, before -> after, consequences and "
                "reversibility; a modal missing one asks for consent to something unstated",
                reason_code="PREVIEW_INCOMPLETE",
                command=self.envelope.command[:40],
                missing=",".join(missing),
            )
        object.__setattr__(self, "preview", dict(self.preview))

    @property
    def command(self) -> str:
        return self.envelope.command

    @property
    def accepted(self) -> Literal[False]:
        return False

    @property
    def line(self) -> str:
        return (
            f"{self.command}: {self.envelope.error_code} - the model proposed, a human confirms, "
            "the control plane executes"
        )


@dataclass(frozen=True)
class ToolCall:
    """One row of `ai_tool_call`, as a value (§8.6, §5.9, S-22).

    `tool_known=False` with `outcome=ALLOWED` is refused here as well as by the column's `CHECK`,
    and the duplication is deliberate: the database refusal fires at the `INSERT`, which is usually
    several call sites away from the router that decided it, and "the wall allowed a tool it does
    not know" is a defect worth failing next to.

    `call_id` is derived from the session, the turn and the tool rather than supplied. Two identical
    denied attempts must be two rows (§22 — "every call including every denial is a new row"), so
    the ordinal is part of the identity and a caller cannot collapse them by reusing an id.
    """

    session_id: str
    turn_ordinal: int
    tool_name: str
    tool_known: bool
    outcome: ToolOutcome
    requested_at: str
    denial_reason: str | None = None
    arguments_hash: str | None = None
    packet_hash: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.outcome, ToolOutcome):
            object.__setattr__(self, "outcome", ToolOutcome(str(self.outcome)))
        if int(self.turn_ordinal) < 1:
            raise CapabilityDenied(
                "a turn ordinal starts at 1",
                reason_code="TURN_ORDINAL_MALFORMED",
                turn=int(self.turn_ordinal),
            )
        object.__setattr__(self, "turn_ordinal", int(self.turn_ordinal))
        if not str(self.tool_name).strip():
            raise CapabilityDenied(
                "a tool call names the tool, even when nobody defined it",
                reason_code="TOOL_NAME_MISSING",
            )
        if self.outcome is ToolOutcome.DENIED and not str(self.denial_reason or "").strip():
            raise CapabilityDenied(
                "a denial carries its reason, or it is unreviewable",
                reason_code="DENIAL_REASON_MISSING",
                tool=str(self.tool_name)[:60],
            )
        if self.outcome is ToolOutcome.ALLOWED:
            if self.denial_reason:
                raise CapabilityDenied(
                    "an allowed call has no denial reason",
                    reason_code="DENIAL_REASON_UNEXPECTED",
                    tool=str(self.tool_name)[:60],
                )
            if not self.tool_known:
                raise CapabilityDenied(
                    "the wall cannot allow a tool it does not know",
                    reason_code="CAPABILITY_WALL_BREACHED",
                    tool=str(self.tool_name)[:60],
                )

    @property
    def call_id(self) -> str:
        return digest({
            "session_id": str(self.session_id),
            "turn_ordinal": self.turn_ordinal,
            "tool_name": str(self.tool_name),
            "outcome": self.outcome.value,
            "requested_at": str(self.requested_at),
        })

    @property
    def line(self) -> str:
        known = "known" if self.tool_known else "unknown"
        tail = f": {self.denial_reason}" if self.denial_reason else ""
        return f"turn {self.turn_ordinal} {self.outcome.value} {known} tool {self.tool_name}{tail}"


# ---------------------------------------------------------------------------
# Import-time drift guards. Every one of these compares this file against something outside it,
# because the failures they catch are disagreements rather than mistakes: each half is defensible on
# its own and only the pair is wrong.
# ---------------------------------------------------------------------------

if tuple(item.value for item in ToolOutcome) != tuple(AI_OUTCOMES):
    raise CapabilityDenied(
        "ToolOutcome and ai_tool_call.outcome's CHECK disagree: an outcome this enum allows and "
        "the column refuses constructs fine and fails at the INSERT, call sites away from the "
        "router that chose it",
        reason_code="CONTRACT_DRIFT",
        enum=",".join(item.value for item in ToolOutcome),
        column=",".join(AI_OUTCOMES),
    )

if len(EvidenceKind) != len(EXTERNAL_STRING_KINDS):
    raise PacketDominated(
        "EvidenceKind no longer covers S-1's four external string kinds - platform text, retrieved "
        "document, model output, prior lesson - and a kind with no member here is a string that "
        "reaches a prompt unwrapped",
        reason_code="CONTRACT_DRIFT",
        members=len(EvidenceKind),
        expected=len(EXTERNAL_STRING_KINDS),
    )

if bound("query_limit_max") < bound("query_limit_default"):
    raise QueryUnbounded(
        "the default query limit is above the hard maximum, so every default query is refused",
        reason_code="CONTRACT_DRIFT",
        default=bound("query_limit_default"),
        maximum=bound("query_limit_max"),
    )

if bound("document_share_percent") >= 100:
    raise PacketDominated(
        "a share of 100% or more is not a bound: S-12's rule is that one document cannot dominate a "
        "packet, and a cap no document can exceed enforces nothing",
        reason_code="CONTRACT_DRIFT",
        percent=bound("document_share_percent"),
    )

if 100 // bound("documents_min_for_share") > bound("document_share_percent"):
    raise PacketDominated(
        "the share rule is unsatisfiable at the count it starts applying: with N documents the "
        "largest is at least 100/N percent of the packet, so this pair refuses every packet of "
        "exactly that many documents rather than only the stuffed ones",
        reason_code="CONTRACT_DRIFT",
        documents=bound("documents_min_for_share"),
        percent=bound("document_share_percent"),
        unavoidable=100 // bound("documents_min_for_share"),
    )

if bound("document_chars_max") > bound("packet_chars_max"):
    raise PacketDominated(
        "one document may be larger than the whole packet, which makes the per-document bound "
        "unreachable and leaves S-12's absolute half enforced by the packet bound alone",
        reason_code="CONTRACT_DRIFT",
        document=bound("document_chars_max"),
        packet=bound("packet_chars_max"),
    )
