"""B7's packet → B8's `Evidence`, by a declared alias table and nothing else.

This is the one genuinely missing piece the runtime layer had to build rather than call.
B8's gates take `gates.contracts.Evidence`, whose `Metrics` are the platform's IS figures.
A B7 packet carries figures in ``facts["yearly_stats"]`` under *the platform's own
undocumented column names* — `packet_builder._facts` says so, citing `B7.md:309`, and
`read_models._unverified` attaches a caveat to every packet that has the set. Nothing in
`core/` mapped one to the other; `tests/test_b8_integration.py:2711` records the gap in its
own docstring and `docs/backend/B8_RESULTS.md` calls it "the first thing to build next".

Three rules govern everything below, and each one exists to refuse a specific temptation.

**A declared alias table, never a fuzzy match.** :data:`YEARLY_STATS_ALIASES` has three
entries because three platform columns are the same quantity as a `Metrics` field under the
same name. Every other column the platform sends is reported in
:attr:`MetricsMapping.unmapped` rather than guessed at. A `difflib` match from ``returns``
to ``rank_sharpe_2y`` would be a fabricated measurement that type-checks.

**No aggregate is ever computed.** `yearly-stats` is a *per-year* table and `Metrics.sharpe`
is one number. The mean of yearly Sharpes is not the IS Sharpe — different windows,
different denominators — so a row that is not a year is the only row this module will read a
single figure from, and when the platform sends no such row every ladder metric comes back
`None`. `Metrics`'s own docstring is the authority: ``None`` is `NOT_EVALUATED`, and "a
default is a fabricated measurement wearing a type annotation".

**Absences are counted, not dropped.** :attr:`MetricsMapping.accounted` requires every
nullable `Metrics` field to appear in exactly one of ``sources`` or ``not_evaluated``. The
field list is read off the dataclass, so a field added to `Metrics` tomorrow shows up as
`NOT_IN_PACKET` instead of being silently ignored by an adapter nobody updated.

Pure: no clock, no network, no provider, no randomness, no model. :func:`trial_count_for` is
the one function that touches a store, and it only reads B5's own total.
"""

from __future__ import annotations

from dataclasses import dataclass, field, fields
from typing import Any, Mapping, Sequence

from ..contracts.dtos import RecordSetAvailability, SimulationPath
from ..gates.contracts import Evidence, Metrics

__all__ = [
    "ADAPTER_REASONS",
    "CALLER_ONLY_METRICS",
    "MEASURED_METRIC_FIELDS",
    "SOURCE_CALLER",
    "SOURCE_CONFIGURATION",
    "SOURCE_YEARLY_STATS",
    "YEARLY_STATS_ALIASES",
    "YEARLY_STATS_CAVEAT",
    "YEARLY_STATS_FACT_KEY",
    "YEAR_COLUMN",
    "AdapterContractViolation",
    "EvidenceMapping",
    "MetricsMapping",
    "evidence_from_packet",
    "metrics_from_packet",
    "trial_count_for",
]

#: The `facts` key `packet_builder._facts` writes the set under. Not the record set's own
#: name (`yearly-stats`): the packet stores it with an underscore and a reader looking for
#: the hyphenated spelling finds nothing.
YEARLY_STATS_FACT_KEY = "yearly_stats"

#: The column that identifies a row rather than measuring the alpha. Typed ``integer`` in
#: the platform's own schema, which is what makes :func:`_summary_row` possible.
YEAR_COLUMN = "year"

#: Platform column name → `Metrics` field name. **The whole mapping, declared.**
#:
#: Three entries, and the reason there are only three is worth stating: these are the only
#: columns in the platform's `yearly-stats` schema that are the same *quantity* as a
#: `Metrics` field. `core/simulation/brainlabs_screen.py:67` spells its five expected
#: metrics the same lowercase way, which is corroboration that the spelling is the
#: platform's convention rather than one fixture's choice.
#:
#: What is deliberately absent: ``longCount``/``shortCount`` do **not** become
#: ``weight_concentrated``. "Weight is concentrated in too few instruments" needs a
#: threshold on a distribution, nobody in this repository has stated one, and a comparison
#: invented here would be policy wearing an adapter's clothes.
YEARLY_STATS_ALIASES: Mapping[str, str] = {
    "sharpe": "sharpe",
    "fitness": "fitness",
    "turnover": "turnover",
}

#: `Metrics` fields no packet can supply, so the caller supplies them or they stay
#: `NOT_EVALUATED`. Each has a real source elsewhere — B8's `compute_subuniverse`, B6's
#: correlation work, the platform's own OS checks read through `read_alpha` — and none of
#: those sources is a packet, which is why naming them here is more useful than a silent
#: `None`.
CALLER_ONLY_METRICS: tuple[str, ...] = (
    "correlation",
    "max_weight",
    "weight_concentrated",
    "subuniverse_sharpe",
    "delay1_sharpe",
    "illiquid_after_cost_sharpe",
    "rank_sharpe_2y",
    "superuniverse_sharpe",
)

#: Every reason a `Metrics` field can come back unfilled. Declared as a closed set for the
#: same reason `pump.STOP_REASONS` is: "it is `NOT_EVALUATED`" is not an answer a controller
#: can act on, and the six codes below call for six different next steps.
ADAPTER_REASONS: tuple[str, ...] = (
    "NO_YEARLY_STATS",  # the packet has no yearly-stats fact at all
    "YEARLY_STATS_MALFORMED",  # the fact is not {properties, rows}
    "NO_SUMMARY_ROW",  # per-year rows only, or no `year` column to tell them apart
    "AMBIGUOUS_SUMMARY_ROW",  # more than one row is not a year, so none of them is the total
    "COLUMN_ABSENT",  # the alias's column is not in this response's schema
    "CELL_NOT_NUMERIC",  # the platform sent null, or something float() refuses
    "NOT_IN_PACKET",  # no packet field carries this metric; see CALLER_ONLY_METRICS
)

SOURCE_CALLER = "caller"
SOURCE_CONFIGURATION = "configuration"
SOURCE_YEARLY_STATS = "yearly-stats"

#: The caveat B7 already attaches to every packet carrying this set, echoed verbatim onto
#: anything read out of it. Copied from `read_models._unverified` rather than reworded: two
#: differently-phrased versions of one caveat read as two separate concerns.
YEARLY_STATS_CAVEAT = (
    "yearly-stats property names are the platform's own; their meaning is not"
    " documented (2.md:5055 lists the other sets)"
)


def _measured_fields() -> tuple[str, ...]:
    """`Metrics` fields that are measurements, read off the dataclass rather than listed.

    The test is ``default is None``, and `Metrics`'s docstring is what licenses it: every
    measurement defaults to ``None`` and means `NOT_EVALUATED` when it stays there, while
    ``universe_illiquid`` is "configuration rather than measurement" and defaults to
    ``False``. Deriving the list means a field added to the contract cannot be quietly
    skipped here — it arrives as `NOT_IN_PACKET` and shows up in a report.
    """
    return tuple(entry.name for entry in fields(Metrics) if entry.default is None)


#: The nullable `Metrics` fields, in declaration order. The accounting set.
MEASURED_METRIC_FIELDS: tuple[str, ...] = _measured_fields()

#: Every `Metrics` field, measurement or configuration. Used only to reject a `sources` key
#: that names nothing — a typo in a provenance dict is a lie about where a number came from.
_ALL_METRIC_FIELDS: frozenset[str] = frozenset(entry.name for entry in fields(Metrics))


class AdapterContractViolation(ValueError):
    """A request to this module, or a report from it, that does not add up.

    Raised against a caller's own arguments and against this module's output — never
    against the platform's data. A malformed packet is a `NOT_EVALUATED` with a reason code,
    because the platform is allowed to send whatever it likes; a `caller_metrics` key that
    names no `Metrics` field, or a mapping whose fields do not partition, is a bug on this
    side of the boundary and must not be returned as if it were a measurement.
    """


@dataclass(frozen=True, slots=True)
class MetricsMapping:
    """What was read, what was not, and why — for every field of `Metrics`.

    The point of the last three fields is that they make the *absences* legible. A bare
    `Metrics` with nine `None`s cannot tell a controller whether the platform sent nothing,
    sent a schema this adapter does not know, or was never asked; :attr:`not_evaluated` maps
    each unfilled field to one of :data:`ADAPTER_REASONS`, which are six different next
    steps rather than one shrug.

    :attr:`unmapped` is the counterpart for the other direction: columns the platform *did*
    send that no `Metrics` field claims. It is the same reporting move
    `read_models._unverified` makes about these very columns — name them and carry them,
    rather than pick the nearest-looking field.
    """

    metrics: Metrics
    #: `Metrics` field → where its value came from (``yearly-stats:<row>``, ``caller``,
    #: ``configuration``).
    sources: Mapping[str, str]
    #: `Metrics` field → the :data:`ADAPTER_REASONS` code for why it is `None`.
    not_evaluated: Mapping[str, str]
    #: Platform columns present in the response that no `Metrics` field corresponds to.
    unmapped: tuple[str, ...] = ()
    #: Fields where a caller-supplied value and a packet-derived value disagreed. Both are
    #: kept — the caller's wins, because it is the one with a stated provenance — and the
    #: disagreement is reported rather than averaged away.
    conflicts: tuple[str, ...] = ()
    #: The label of the row a figure was read from, or ``None`` when no summary row existed.
    summary_row_label: str | None = None
    #: B7's own caveat about these column names, echoed when anything was read from them.
    unverified: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        unknown_source = set(self.sources) - _ALL_METRIC_FIELDS
        if unknown_source:
            raise AdapterContractViolation(
                f"sources names fields Metrics does not have: {sorted(unknown_source)}"
            )
        measured = frozenset(MEASURED_METRIC_FIELDS)
        stray = set(self.not_evaluated) - measured
        if stray:
            raise AdapterContractViolation(
                f"not_evaluated names non-measurement fields: {sorted(stray)}"
            )
        both = set(self.sources) & set(self.not_evaluated)
        if both:
            raise AdapterContractViolation(
                f"a field is both sourced and not evaluated: {sorted(both)}"
            )
        missing = measured - set(self.sources) - set(self.not_evaluated)
        if missing:
            raise AdapterContractViolation(
                f"unaccounted Metrics fields: {sorted(missing)}"
            )
        bad_reason = {
            field: reason
            for field, reason in self.not_evaluated.items()
            if reason not in ADAPTER_REASONS
        }
        if bad_reason:
            raise AdapterContractViolation(f"undeclared reason codes: {sorted(bad_reason)}")

    @property
    def accounted(self) -> bool:
        """True when every measurement is either sourced or explained. Always true.

        `__post_init__` refuses to build an instance where it is false, so this reads as a
        tautology — and that is the point. It exists so a caller can assert the invariant
        by name in a report rather than restating the set arithmetic, exactly as
        `PumpReport.accounted` does for the queue's counters.
        """
        measured = frozenset(MEASURED_METRIC_FIELDS)
        return measured <= (set(self.sources) | set(self.not_evaluated))

    @property
    def evaluated_count(self) -> int:
        """How many measurements actually carry a figure."""
        return sum(1 for field in MEASURED_METRIC_FIELDS if field in self.sources)

    def to_dict(self) -> dict[str, Any]:
        """A JSON-safe view. No `Metrics` object, because a report is not a contract."""
        return {
            "metrics": {
                field: getattr(self.metrics, field)
                for field in (*MEASURED_METRIC_FIELDS, "universe_illiquid")
            },
            "sources": dict(sorted(self.sources.items())),
            "not_evaluated": dict(sorted(self.not_evaluated.items())),
            "unmapped": list(self.unmapped),
            "conflicts": list(self.conflicts),
            "summary_row_label": self.summary_row_label,
            "unverified": list(self.unverified),
            "evaluated_count": self.evaluated_count,
        }


# ---------------------------------------------------------------------------
# Reading the table. Every function here refuses rather than guesses.
# ---------------------------------------------------------------------------


def _is_math_year(cell: Any) -> bool:
    """Does this cell identify a *year* rather than a whole period?

    `2019`, ``"2019"`` and `2019.0` are years; ``"All"``, ``"Total"``, ``""``, ``None`` and
    ``"2019-2020"`` are not. The float round-trip matters: a platform that serialises the
    column as `2019.0` must not be read as having sent a summary row, which is what a plain
    ``int(str(cell))`` would do.

    A bool is not a year. `int(True)` is `1` and a `1` in a year column is malformed data,
    not the year 1 — Python's own bool/int conformance is the trap `quota_cost` guards
    against too.
    """
    if cell is None or isinstance(cell, bool):
        return False
    try:
        value = float(str(cell).strip())
    except (TypeError, ValueError):
        return False
    return value == value and value not in (float("inf"), float("-inf")) and value.is_integer()


def _numeric(cell: Any) -> float | None:
    """A finite float, or `None` meaning "the platform did not send a number here".

    Non-finite is refused on purpose. `float("nan")` parses, and a NaN Sharpe compares
    `False` against every threshold, so a gate fed one would report a clean pass while
    measuring nothing. `None` here becomes `CELL_NOT_NUMERIC` upstream, which is a reason a
    controller can act on.
    """
    if cell is None or isinstance(cell, bool):
        return None
    try:
        value = float(str(cell).strip())
    except (TypeError, ValueError):
        return None
    if value != value or value in (float("inf"), float("-inf")):
        return None
    return value


def _yearly_table(packet: Any) -> tuple[tuple[str, ...], tuple[tuple[Any, ...], ...]] | str:
    """The `yearly-stats` fact as (properties, rows), or an :data:`ADAPTER_REASONS` code.

    Deliberately structural: it validates the *shape* `packet_builder._facts` writes and
    nothing about the meaning of any column. A ragged row is refused because addressing by
    name is the only thing this module does with the table, and a row shorter than the
    schema makes that lookup silently return the wrong column.
    """
    facts = getattr(packet, "facts", None)
    if not isinstance(facts, Mapping) or YEARLY_STATS_FACT_KEY not in facts:
        return "NO_YEARLY_STATS"
    fact = facts[YEARLY_STATS_FACT_KEY]
    if not isinstance(fact, Mapping):
        return "YEARLY_STATS_MALFORMED"
    raw_properties = fact.get("properties")
    raw_rows = fact.get("rows")
    if not isinstance(raw_properties, (list, tuple)) or not isinstance(raw_rows, (list, tuple)):
        return "YEARLY_STATS_MALFORMED"
    if any(not isinstance(name, str) for name in raw_properties):
        return "YEARLY_STATS_MALFORMED"
    properties = tuple(str(name) for name in raw_properties)
    if not properties or len(set(properties)) != len(properties):
        return "YEARLY_STATS_MALFORMED"
    rows: list[tuple[Any, ...]] = []
    for row in raw_rows:
        if not isinstance(row, (list, tuple)) or len(row) != len(properties):
            return "YEARLY_STATS_MALFORMED"
        rows.append(tuple(row))
    return properties, tuple(rows)


def _summary_row(
    properties: tuple[str, ...], rows: tuple[tuple[Any, ...], ...]
) -> tuple[tuple[Any, ...], str] | str:
    """The one whole-period row, or an :data:`ADAPTER_REASONS` code. Never an aggregate.

    The identification is structural rather than by label, because the label is not
    documented anywhere in this repository: `year` holds years, so a row whose `year` cell
    is not a year is by construction the row that spans all of them. That is a claim about
    the column's own type, not a guess about the platform's vocabulary — it works whether
    the platform writes ``All``, ``Total``, ``ALL`` or an empty cell.

    Two such rows is :data:`AMBIGUOUS_SUMMARY_ROW <ADAPTER_REASONS>` and not a choice
    between them. Picking the first would be picking a measurement by position.
    """
    if YEAR_COLUMN not in properties:
        return "NO_SUMMARY_ROW"
    index = properties.index(YEAR_COLUMN)
    candidates = [row for row in rows if not _is_math_year(row[index])]
    if not candidates:
        return "NO_SUMMARY_ROW"
    if len(candidates) > 1:
        return "AMBIGUOUS_SUMMARY_ROW"
    row = candidates[0]
    cell = row[index]
    label = "" if cell is None else str(cell).strip()
    return row, (label or "(blank)")


# ---------------------------------------------------------------------------
# The two public conversions.
# ---------------------------------------------------------------------------


def metrics_from_packet(
    packet: Any,
    *,
    caller_metrics: Mapping[str, Any] | None = None,
    universe_illiquid: bool = False,
) -> MetricsMapping:
    """A B7 packet's `yearly-stats` fact → `Metrics`, with every absence explained.

    ``caller_metrics`` is how the eight :data:`CALLER_ONLY_METRICS` and any override arrive.
    It is not a back door: a key that names no `Metrics` field raises rather than being
    dropped, because a dropped ``{"sharp": 1.4}`` is a measurement the caller believes it
    supplied and the gate never saw. A caller value wins over a packet value — the caller is
    the one that can state where its figure came from — and the disagreement is recorded in
    :attr:`MetricsMapping.conflicts` rather than reconciled.

    ``universe_illiquid`` is configuration, not measurement (`Metrics`'s own words), so it
    has no `NOT_EVALUATED` state and is always recorded with source ``configuration``.
    """
    caller: dict[str, Any] = dict(caller_metrics or {})
    unknown = set(caller) - _ALL_METRIC_FIELDS
    if unknown:
        raise AdapterContractViolation(
            f"caller_metrics names fields Metrics does not have: {sorted(unknown)}"
        )

    values: dict[str, Any] = {}
    sources: dict[str, str] = {}
    not_evaluated: dict[str, str] = {}
    conflicts: list[str] = []
    unmapped: tuple[str, ...] = ()
    summary_label: str | None = None

    facts = getattr(packet, "facts", None)
    # The caveat keys on the set being *present*, not on a figure being read from it —
    # exactly as `read_models._unverified` does. A malformed set is the case where "these
    # names are the platform's own and undocumented" matters most: without documentation
    # there is no way to tell a broken response from a changed schema.
    has_fact = isinstance(facts, Mapping) and YEARLY_STATS_FACT_KEY in facts
    unverified = (YEARLY_STATS_CAVEAT,) if has_fact else ()

    table = _yearly_table(packet)
    if isinstance(table, str):
        table_reason: str | None = table
    else:
        properties, rows = table
        unmapped = tuple(
            sorted(
                name
                for name in properties
                if name != YEAR_COLUMN and name not in YEARLY_STATS_ALIASES
            )
        )
        found = _summary_row(properties, rows)
        if isinstance(found, str):
            table_reason = found
        else:
            table_reason = None
            row, summary_label = found
            for column, metric in YEARLY_STATS_ALIASES.items():
                if column not in properties:
                    not_evaluated[metric] = "COLUMN_ABSENT"
                    continue
                number = _numeric(row[properties.index(column)])
                if number is None:
                    not_evaluated[metric] = "CELL_NOT_NUMERIC"
                    continue
                values[metric] = number
                sources[metric] = f"{SOURCE_YEARLY_STATS}:{summary_label}"

    if table_reason is not None:
        for metric in YEARLY_STATS_ALIASES.values():
            not_evaluated[metric] = table_reason

    # Everything the packet structurally cannot carry. Recorded before the caller's values
    # are applied, so a metric the caller does supply moves out of `not_evaluated` below and
    # one it does not keeps a reason that names the real problem.
    for metric in CALLER_ONLY_METRICS:
        not_evaluated.setdefault(metric, "NOT_IN_PACKET")

    for metric, supplied in caller.items():
        if metric == "universe_illiquid":
            continue
        if supplied is None:
            continue
        if metric in values and values[metric] != supplied:
            conflicts.append(metric)
        values[metric] = supplied
        sources[metric] = SOURCE_CALLER
        not_evaluated.pop(metric, None)

    illiquid = bool(caller.get("universe_illiquid", universe_illiquid))
    sources["universe_illiquid"] = SOURCE_CONFIGURATION

    # Any measurement neither read nor supplied and not already explained — which today can
    # only be a metric added to `Metrics` after this module was written. It arrives as
    # `NOT_IN_PACKET` rather than vanishing, which is the whole reason the metric list is
    # derived from the dataclass instead of typed out here.
    for metric in MEASURED_METRIC_FIELDS:
        if metric not in sources:
            not_evaluated.setdefault(metric, "NOT_IN_PACKET")

    return MetricsMapping(
        metrics=Metrics(universe_illiquid=illiquid, **values),
        sources=dict(sources),
        not_evaluated=dict(not_evaluated),
        unmapped=unmapped,
        conflicts=tuple(sorted(conflicts)),
        summary_row_label=summary_label,
        unverified=unverified,
    )


@dataclass(frozen=True, slots=True)
class EvidenceMapping:
    """The `Evidence` a gate will see, plus everything the narrowing had to leave behind.

    `Evidence` is deliberately narrow — it is the gate's input, not a packet viewer — so
    three facts that matter to a controller have nowhere to live inside it and live here
    instead:

    :attr:`packet_coverage_state` is **B7's** coverage verdict from
    ``derived["coverage"]["state"]``, and it is carried rather than fed to
    `Evidence.coverage_unknown`. Those are two different quantities: B7's is "did the
    platform's `coverage` record set arrive and parse", B6's is "do we know how many
    instruments the field actually covers". `Evidence`'s own docstring names the field as
    B6's `COVERAGE_UNKNOWN`, so filling it from B7's would put an answer under the wrong
    question — and `_g3` turns a true value into a `NOT_EVALUATED` on *field coverage*,
    citing a check nobody ran.

    :attr:`record_set_availability` keeps `MISSING` and `NOT_FETCHED` distinct after
    `Evidence.available_record_sets` has flattened both to absence. "The platform says there
    is none" and "we never asked" call for different next steps.

    :attr:`local_only_reason` says which half of I8 fired, because
    `Evidence.local_only` is one bool and the gate's reason text only describes one of the
    two ways it becomes true.
    """

    evidence: Evidence
    metrics: MetricsMapping
    packet_coverage_state: str | None = None
    record_set_availability: Mapping[str, str] = field(default_factory=dict)
    local_only_reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "candidate_id": self.evidence.candidate_id,
            "packet_hash": self.evidence.packet_hash,
            "preregistration_id": self.evidence.preregistration_id,
            "preregistration_frozen": self.evidence.preregistration_frozen,
            "local_only": self.evidence.local_only,
            "local_only_reason": self.local_only_reason,
            "available_record_sets": list(self.evidence.available_record_sets),
            "record_set_availability": dict(sorted(dict(self.record_set_availability).items())),
            "packet_coverage_state": self.packet_coverage_state,
            "coverage_unknown": self.evidence.coverage_unknown,
            "warnings": list(self.evidence.warnings),
            "metrics": self.metrics.to_dict(),
        }


def _dedupe(items: Sequence[str]) -> tuple[str, ...]:
    """Order-preserving dedupe. A caveat repeated twice reads as two concerns."""
    seen: set[str] = set()
    kept: list[str] = []
    for item in items:
        text = str(item)
        if text and text not in seen:
            seen.add(text)
            kept.append(text)
    return tuple(kept)


def _coverage_state(packet: Any) -> str | None:
    """B7's own coverage verdict, or `None` when the packet carries no coverage block."""
    derived = getattr(packet, "derived", None)
    if not isinstance(derived, Mapping):
        return None
    block = derived.get("coverage")
    if not isinstance(block, Mapping):
        return None
    state = block.get("state")
    return None if state is None else str(state)


def evidence_from_packet(
    packet: Any,
    *,
    candidate_id: str,
    caller_metrics: Mapping[str, Any] | None = None,
    universe_illiquid: bool = False,
    preregistration_frozen: bool = False,
    region: str | None = None,
    delay: int | None = None,
    universe: str | None = None,
    hard_rule_violations: Sequence[str] = (),
    syntax_valid: bool | None = None,
    vector_reduction_present: bool | None = None,
    deflated_sharpe: float | None = None,
    probability_of_backtest_overfitting: float | None = None,
    cross_region_consistent: bool | None = None,
    fleet_correlation: float | None = None,
    crowding: float | None = None,
    coverage_unknown: bool = False,
    warnings: Sequence[str] = (),
) -> EvidenceMapping:
    """A B7 packet → the `Evidence` B8's gates take. The seam, and only the seam.

    Four fields are read off the packet and the rest are the caller's, which is not laziness
    but the boundary itself: a packet knows its own hash, its prereg id, which record sets
    arrived and whether the platform ran it. It does not know the region the sweep chose,
    whether B6 found the coverage unknown, or what B5's deflated Sharpe came to — those are
    other parts' outputs, and inventing them here is exactly the fabrication this module
    exists to refuse.

    ``preregistration_frozen`` defaults to `False` and must be passed by a caller that has
    actually checked, because `GateChain.__post_init__` raises `PreregRequired` without it.
    Defaulting it to `True` would let a chain run against an unfrozen preregistration on the
    strength of an adapter's optimism.

    Every warning the packet already carries survives into `Evidence.warnings` under a
    ``missing-evidence:`` prefix, which matters because `gate_input_hash` digests the whole
    `Evidence`: a verdict reached while three record sets were missing gets a different hash
    from the same verdict reached with all of them, so the two can never be confused later.
    """
    mapping = metrics_from_packet(
        packet,
        caller_metrics=caller_metrics,
        universe_illiquid=universe_illiquid,
    )

    refs = getattr(packet, "record_sets", ()) or ()
    availability: dict[str, str] = {}
    available: list[str] = []
    for ref in refs:
        name = str(getattr(ref, "name", "") or "")
        if not name:
            continue
        state = getattr(ref, "availability", None)
        availability[name] = getattr(state, "value", str(state))
        if state is RecordSetAvailability.AVAILABLE:
            available.append(name)

    path = getattr(packet, "simulation_path", None)
    promotable = bool(getattr(packet, "promotion_eligible", False))
    local_only_reason: str | None = None
    if path is not SimulationPath.REMOTE_API:
        local_only_reason = f"simulation_path={getattr(path, 'value', path)}"
    elif not promotable:
        # A platform-run child that B7 could not read the outcome of. `promotion_eligible`
        # is already `False` for it by `ChildResult.__post_init__`, and I8's effect is the
        # same — this evidence may not clear a submission gate — so the bool is set and the
        # real reason is recorded rather than left to the gate's BrainLabs-shaped wording.
        local_only_reason = "promotion_eligible=False"

    missing = getattr(packet, "missing_evidence", ()) or ()
    combined = [
        *(str(item) for item in warnings),
        *(f"missing-evidence:{item}" for item in sorted(str(item) for item in missing)),
        *(f"metric-conflict:{field}" for field in mapping.conflicts),
        *mapping.unverified,
    ]

    evidence = Evidence(
        candidate_id=str(candidate_id),
        packet_hash=str(getattr(packet, "packet_hash", "") or ""),
        preregistration_id=(
            str(getattr(packet, "prereg_id", "") or "") or None
        ),
        preregistration_frozen=bool(preregistration_frozen),
        metrics=mapping.metrics,
        region=region,
        delay=delay,
        universe=universe,
        available_record_sets=tuple(sorted(available)),
        hard_rule_violations=tuple(str(item) for item in hard_rule_violations),
        syntax_valid=syntax_valid,
        vector_reduction_present=vector_reduction_present,
        deflated_sharpe=deflated_sharpe,
        probability_of_backtest_overfitting=probability_of_backtest_overfitting,
        cross_region_consistent=cross_region_consistent,
        fleet_correlation=fleet_correlation,
        crowding=crowding,
        coverage_unknown=bool(coverage_unknown),
        local_only=local_only_reason is not None,
        warnings=_dedupe(combined),
    )
    return EvidenceMapping(
        evidence=evidence,
        metrics=mapping,
        packet_coverage_state=_coverage_state(packet),
        record_set_availability=dict(sorted(availability.items())),
        local_only_reason=local_only_reason,
    )


def trial_count_for(budget_gate: Any, family_id: str) -> int:
    """B5's own consumed-trial total for a family — read, never recounted.

    `evaluate_gates` takes `trial_count` because deflation and PBO both divide by the number
    of things tried (I3: "every attempt counted, including the losers"). The only honest
    source is the ledger that did the counting: `BudgetState.consumed` is
    ``SELECT COALESCE(sum(consumed),0) FROM gov_attempt_ledger WHERE family_id=?``, and
    `record_attempt` writes ``consumed = outcome != "CACHE_HIT"`` — so a cache hit is
    recorded as an attempt without inflating the denominator, which is correct, because
    re-reading a stored result is not a fresh look at the data.

    A recount here — counting packets, or candidates, or rows in some other table — would be
    a second answer to a question B5 already answers, and the two would drift apart on the
    first crash-and-resume. There is deliberately no fallback: if the store cannot be read,
    the exception propagates rather than a zero being substituted, because a zero says "we
    tried nothing", which turns the multiple-comparison correction off.
    """
    state = budget_gate.state(str(family_id))
    return int(state.consumed)
