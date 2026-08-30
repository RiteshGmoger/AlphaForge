"""The packet's shape as data, and the platform's tabular encoding (§3.2, §9.7).

Two things live here, and the reason they share a module is that both are *shape* rather
than behaviour, and both have to be readable by the pure evidence modules.

**The packet's field list.** `EvidencePacket` is a frozen dataclass in
`core.simulation.contracts`, which makes it a type; this module makes it a *table* —
which field is hashed, which is required, which is storage metadata. §32 asserts the two
agree via :func:`verify_agrees_with_contract`, so adding a field to the dataclass without
deciding whether the hash covers it is a test failure rather than a silent hash change.
That decision is the one that matters: a field added to the hash invalidates every stored
packet, and a field left out of it can be edited without the hash noticing.

**The platform's record-set encoding.** `2.md:5077` describes every tabular response as
`{"schema": {"name", "title", "properties": [...]}, "records": [[...], ...]}` — a column
list plus positional rows. :func:`decode` turns that into a
:class:`RecordSetTable` whose columns are addressed **by name**. Reading a record set by
column position works today and breaks silently the day the platform reorders two columns,
and "silently" here means a date column read as an instrument count.

The decoder lives in this pure module rather than in `record_sets.py` because
`coverage_check` and `correlation_basis` both need it and both are pure (§3.2's purity
rule); `record_sets.py` holds the gateway call and cannot be imported by a pure module.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Mapping, Sequence

from ..simulation.contracts import PACKET_HASHED_FIELDS
from ..simulation.errors import MalformedResponse, PacketFieldMissing, ResponseTooLarge

#: Bumped when the packet's field set or hash material changes. §7.3 forbids recomputing a
#: stored `packet_hash`, so the migration path for a shape change is a new version number
#: and new packets — never a rewrite of the old ones.
PACKET_SCHEMA_VERSION = 1

#: Ingest bounds (S-9). Refusals, never truncations: a record set cut short at row 5000
#: would produce a coverage ratio and a sample count that are both quietly wrong, and a
#: wrong number that looks usable is worse than a refusal. The row bound is generous
#: against a real daily series — twenty years of trading days is roughly 5000 rows — and
#: the column bound covers `coverage-by-industry`, the widest set the platform documents.
MAX_RECORD_SET_ROWS = 20_000
MAX_RECORD_SET_COLUMNS = 512
MAX_PROPERTY_NAME_CHARS = 128


@dataclass(frozen=True)
class PacketField:
    """One row of the packet's shape table.

    ``hashed`` is the field that matters at review time. ``required`` means "has no safe
    default": a packet without it is refused at construction rather than stored with a
    placeholder, because a placeholder in an evidence packet is a fabricated fact.
    """

    name: str
    hashed: bool
    required: bool
    note: str = ""


#: Every `EvidencePacket` field, in declaration order. The four unhashed entries are
#: storage metadata: `packet_id` is our row key, `provenance` records who built the packet
#: and when, `schema_version` says how to read it, and `packet_hash` cannot cover itself.
#: Everything a council would cite is hashed.
PACKET_FIELDS: tuple[PacketField, ...] = (
    PacketField("packet_id", False, True, "our row key, not evidence"),
    PacketField("child_id", True, True, ""),
    PacketField("parent_id", True, True, ""),
    PacketField("alpha_id", True, False, "None on a failed child; absence is a fact"),
    PacketField("simulation_path", True, True, "REMOTE_API vs BRAINLABS_LOCAL decides promotion"),
    PacketField("quota_cost", True, True, 'int or the literal "UNKNOWN"; never 0 for local'),
    PacketField("promotion_eligible", True, True, "hashed so it cannot be flipped after review"),
    PacketField("config_hash", True, True, ""),
    PacketField("rule_bundle_hash", True, True, ""),
    PacketField("prereg_id", True, True, ""),
    PacketField("record_sets", True, True, "name + availability only; four states stay distinct"),
    PacketField("facts", True, True, "platform-reported figures"),
    PacketField("derived", True, True, "figures we computed from the facts"),
    PacketField("pnl_window_start", True, False, ""),
    PacketField("pnl_window_end", True, False, ""),
    PacketField("sample_count", True, True, "the multiple-comparison denominator"),
    PacketField("provenance", False, True, "who built it and when; not a claim about the alpha"),
    PacketField("smoothing", True, True, 'the literal "NONE"'),
    PacketField("missing_evidence", True, True, "() is an assertion, None is refused"),
    PacketField("schema_version", False, True, "how to read the row"),
    PacketField("packet_hash", False, False, "cannot cover itself"),
)

FIELD_NAMES: tuple[str, ...] = tuple(field.name for field in PACKET_FIELDS)


def hashed_field_names() -> tuple[str, ...]:
    """The hashed fields, in declaration order."""
    return tuple(field.name for field in PACKET_FIELDS if field.hashed)


def required_field_names() -> tuple[str, ...]:
    """The fields with no safe default."""
    return tuple(field.name for field in PACKET_FIELDS if field.required)


def field_for(name: str) -> PacketField:
    """One row by name; a `PacketFieldMissing` for a name the schema does not have."""
    for field in PACKET_FIELDS:
        if field.name == name:
            return field
    raise PacketFieldMissing("no such packet field", field=str(name))


def verify_agrees_with_contract() -> None:
    """Assert this table and `contracts.PACKET_HASHED_FIELDS` describe the same hash.

    Two lists of field names will drift, so one of them has to be checked against the
    other. The check is a function rather than an import-time assertion because an
    exception at import time takes the whole package down and tells a reader nothing about
    which list is wrong; §32 calls this and gets both sets in the failure.
    """
    mine = set(hashed_field_names())
    theirs = set(PACKET_HASHED_FIELDS)
    if mine != theirs:
        raise PacketFieldMissing(
            "the packet schema and the hash material disagree",
            only_in_schema=",".join(sorted(mine - theirs)) or "-",
            only_in_hash=",".join(sorted(theirs - mine)) or "-",
        )
    if len(hashed_field_names()) != len(PACKET_HASHED_FIELDS):
        raise PacketFieldMissing("the hash material lists a field twice")


def describe() -> dict[str, Any]:
    """The schema as a plain mapping, for a `PACKET_BUILT` event or an operator dump."""
    return {
        "schema_version": PACKET_SCHEMA_VERSION,
        "field_count": len(PACKET_FIELDS),
        "hashed": list(hashed_field_names()),
        "unhashed": [field.name for field in PACKET_FIELDS if not field.hashed],
    }


# ---------------------------------------------------------------------------
# The platform's tabular record-set encoding (`2.md:5077`).
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RecordSetTable:
    """A decoded record set: named columns, positional rows, nothing interpreted.

    Deliberately dumb. It does not know that `coverage` has an `instruments` column or that
    `daily-pnl` has a `pnl` one — the modules that need those ask for them by name and get a
    refusal if they are absent. A decoder that filled in a missing column with zeros would
    turn "the platform did not report this" into "the platform reported none", and those two
    facts support completely different decisions (F-21).
    """

    name: str
    title: str
    properties: tuple[str, ...]
    types: tuple[str, ...]
    rows: tuple[tuple[Any, ...], ...]

    @property
    def row_count(self) -> int:
        return len(self.rows)

    def has_column(self, name: str) -> bool:
        return str(name) in self.properties

    def column(self, name: str) -> tuple[Any, ...]:
        """One column by name, or a `MalformedResponse` naming what was actually present.

        The refusal lists the property names rather than the values: names are the
        platform's own schema labels and are safe to log, values are data.
        """
        try:
            index = self.properties.index(str(name))
        except ValueError:
            raise MalformedResponse(
                "record set has no such column",
                record_set=self.name,
                wanted=str(name),
                present=",".join(self.properties),
            ) from None
        return tuple(row[index] for row in self.rows)

    def first_column(self, *names: str) -> tuple[Any, ...]:
        """The first of ``names`` the table actually has — for a property the docs spell
        loosely (`instruments` vs `instrument`, `pnl` vs `dailyPnl`)."""
        for candidate in names:
            if self.has_column(candidate):
                return self.column(candidate)
        raise MalformedResponse(
            "record set has none of the expected columns",
            record_set=self.name,
            wanted=",".join(str(item) for item in names),
            present=",".join(self.properties),
        )

    def as_mappings(self) -> tuple[dict[str, Any], ...]:
        """Rows as `{property: value}`, for a caller that wants to read them by name."""
        return tuple(dict(zip(self.properties, row)) for row in self.rows)


def decode(payload: Mapping[str, Any], *, expected_name: str | None = None) -> RecordSetTable:
    """Decode `{schema, records}` into a :class:`RecordSetTable` (`2.md:5077`).

    Every refusal here is a `MalformedResponse` or a `ResponseTooLarge`, never a partial
    accept (S-9). The size checks run **before** the rows are walked, because a bound
    enforced after parsing is not a bound.

    ``expected_name`` is checked when given: a `coverage` request that came back labelled
    `turnover` is a mix-up somewhere upstream, and computing a coverage ratio from a
    turnover series would produce a plausible-looking number from the wrong data.
    """
    if not isinstance(payload, Mapping):
        raise MalformedResponse("a record set is an object", kind=type(payload).__name__)
    schema = payload.get("schema")
    if not isinstance(schema, Mapping):
        raise MalformedResponse("record set has no schema")
    raw_properties = schema.get("properties")
    if not isinstance(raw_properties, Sequence) or isinstance(raw_properties, (str, bytes)):
        raise MalformedResponse("record set schema has no properties list")
    if len(raw_properties) > MAX_RECORD_SET_COLUMNS:
        raise ResponseTooLarge(
            "record set has too many columns",
            columns=len(raw_properties),
            limit=MAX_RECORD_SET_COLUMNS,
        )

    names: list[str] = []
    types: list[str] = []
    for entry in raw_properties:
        if not isinstance(entry, Mapping):
            raise MalformedResponse("a record set property is an object")
        label = str(entry.get("name", ""))
        if not label:
            raise MalformedResponse("a record set property has no name")
        if len(label) > MAX_PROPERTY_NAME_CHARS:
            raise ResponseTooLarge("record set property name too long", chars=len(label))
        names.append(label)
        types.append(str(entry.get("type", "")))
    if len(set(names)) != len(names):
        # Addressing by name is the whole point of the decoder; a duplicate name makes
        # `column()` return whichever came first, which is exactly the silent mix-up the
        # by-name lookup exists to prevent.
        raise MalformedResponse("record set has two columns with the same name")

    name = str(schema.get("name", "")) or str(payload.get("name", ""))
    if expected_name is not None and name != str(expected_name):
        raise MalformedResponse(
            "record set is not the one that was asked for",
            wanted=str(expected_name),
            got=name or "-",
        )
    return RecordSetTable(
        name=name,
        title=str(schema.get("title", "")),
        properties=tuple(names),
        types=tuple(types),
        rows=_decode_rows(payload.get("records"), width=len(names), record_set=name),
    )


def _decode_rows(
    records: Any, *, width: int, record_set: str
) -> tuple[tuple[Any, ...], ...]:
    """Positional rows, each exactly as wide as the schema says.

    A short row is refused rather than padded and a long row rather than trimmed. Padding
    would invent a value the platform never sent; trimming would drop one it did, and in a
    tabular set the dropped column is whichever happens to be last.
    """
    if records is None:
        # A record set with a schema and no `records` key: not an empty set, an incomplete
        # response. An empty *list* is a legitimate empty set and is accepted below.
        raise MalformedResponse("record set has no records key", record_set=record_set)
    if not isinstance(records, Sequence) or isinstance(records, (str, bytes)):
        raise MalformedResponse("record set records is not a list", record_set=record_set)
    if len(records) > MAX_RECORD_SET_ROWS:
        raise ResponseTooLarge(
            "record set has too many rows",
            record_set=record_set,
            rows=len(records),
            limit=MAX_RECORD_SET_ROWS,
        )
    rows: list[tuple[Any, ...]] = []
    for position, row in enumerate(records):
        if not isinstance(row, Sequence) or isinstance(row, (str, bytes)):
            raise MalformedResponse(
                "a record set row is not a list", record_set=record_set, row=position
            )
        if len(row) != width:
            raise MalformedResponse(
                "a record set row does not match the schema width",
                record_set=record_set,
                row=position,
                width=len(row),
                expected=width,
            )
        rows.append(tuple(row))
    return tuple(rows)


def numeric_column(table: RecordSetTable, *names: str) -> tuple[float | None, str]:
    """A numeric column plus the property name it came from, `None` for unparsable cells.

    `None` rather than `0.0`, and this is the whole reason the helper exists: a `null` in a
    coverage column means the platform did not report that day, while a `0` means it
    reported none, and collapsing the two produces a coverage ratio that reads as a
    catastrophe or a pass depending on which way the collapse went.
    """
    for candidate in names:
        if table.has_column(candidate):
            return tuple(_as_float(value) for value in table.column(candidate)), candidate
    raise MalformedResponse(
        "record set has none of the expected numeric columns",
        record_set=table.name,
        wanted=",".join(str(item) for item in names),
        present=",".join(table.properties),
    )


def _as_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def date_column(table: RecordSetTable, *names: str) -> tuple[tuple[str, ...], str]:
    """A date column as strings, plus the property name it came from."""
    for candidate in names:
        if table.has_column(candidate):
            return tuple(str(value) for value in table.column(candidate)), candidate
    raise MalformedResponse(
        "record set has no date column",
        record_set=table.name,
        wanted=",".join(str(item) for item in names),
        present=",".join(table.properties),
    )


def iter_field_names(fields: Iterable[PacketField]) -> tuple[str, ...]:
    """Names out of a field subset, so a caller can filter without reaching into the rows."""
    return tuple(field.name for field in fields)


