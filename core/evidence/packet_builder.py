"""Turning a resolved child plus its record sets into one immutable packet (§9.3, §9.7).

Pure. No gateway, no store, no clock of its own — the timestamp is passed in, because a
function that reads the wall clock cannot be rebuilt from its inputs, and §24 step 11's whole
job is rebuilding a stored packet's hash from its inputs and comparing.

**`missing_evidence` is computed, always, and an empty tuple is an assertion.** §9.7's fourth
refusal. A packet that omits what it lacks is indistinguishable from a complete one, and it is
inside the hash (§5.7), so the omission is permanent and citable. Every one of the nineteen
names that did not come back `AVAILABLE` is listed, whether the reason was `MISSING`,
`NOT_FETCHED` or `UNKNOWN`; the *reason* survives on the ref beside it.

**The correlation basis is refused at construction.** `daily-pnl` is the only series that may
become `facts["daily_pnl"]`, and `correlation_basis.series_from_table` refuses a table named
`pnl` before it looks at a value (`2.md:3077`). Offering the cumulative set here raises rather
than producing a packet that a downstream correlation would happily consume.

**Facts are what the platform said; derived is what we concluded.** The split is not
cosmetic. `yearly-stats` goes in verbatim, row by row, because `B7.md:309` says it supplies
IS-ladder inputs *directly* and any reshaping here would be a derivation wearing a fact's
label. The coverage verdict goes in `derived`, because the <60% rule is ours.

**Record sets are emitted sorted by name.** `SimStore.record_sets_for` reads them back
`ORDER BY set_name`, and §24 step 11 rehashes from that read. A packet built in the platform's
listing order would report a `DETERMINISM_VIOLATION` on every boot — not a wrong hash, just a
different one, which for an artefact whose whole value is that it never changes is the same
thing.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Mapping, Sequence

from ..contracts.dtos import Provenance, RecordSetAvailability, RecordSetRef
from ..simulation.contracts import (
    ChildResult,
    CoverageVerdict,
    DailyPnLSeries,
    EvidencePacket,
    SimulationPath,
)
from ..simulation.determinism import digest
from ..simulation.errors import CorrelationBasisError, PacketFieldMissing
from . import correlation_basis, coverage_check
from .packet_schema import PACKET_SCHEMA_VERSION, RecordSetTable, date_column
from .record_sets import (
    COVERAGE,
    CUMULATIVE_PNL,
    DAILY_PNL,
    DECISION_SETS,
    RECORD_SET_NAMES,
    YEARLY_STATS,
    known,
    title_for,
)

#: B6's event seam.
EventSink = Callable[[str, Mapping[str, Any]], None]

#: The only smoothing a packet may carry. Not a default with alternatives — the platform's own
#: figures are unsmoothed and a smoothed packet is a different claim about the same alpha
#: (§9.3), so the field exists to be asserted rather than chosen.
NO_SMOOTHING = "NONE"

#: Reason codes for the refusals and for the events.
PACKET_BUILT = "PACKET_BUILT"
PATH_MISSING = "PACKET_SIMULATION_PATH_MISSING"
SMOOTHING_REFUSED = "PACKET_SMOOTHING_REFUSED"
EVIDENCE_UNCOMPUTED = "PACKET_MISSING_EVIDENCE_UNCOMPUTED"
UNKNOWN_SET = "PACKET_UNKNOWN_RECORD_SET"
CUMULATIVE_OFFERED = "PACKET_CUMULATIVE_BASIS_OFFERED"
NO_ALPHA = "PACKET_CHILD_HAS_NO_ALPHA_ID"

#: `missing_evidence` entries that are not record-set names. Prefixed so a reader can tell a
#: set we did not get from a conclusion we could not reach.
MISSING_CORRELATION = "basis:daily-pnl"
MISSING_WINDOW = "window:pnl"

#: Where a packet's PnL window came from, recorded in `derived` because the two sources are
#: not equally good and a reader is entitled to know which one answered.
WINDOW_FROM_DAILY = "daily-pnl"
WINDOW_FROM_CUMULATIVE = "pnl-dates-only"
WINDOW_FROM_COVERAGE = "coverage-dates-only"
WINDOW_NONE = "none"


class _Unset:
    """The sentinel that lets `missing_evidence=None` be a refusal rather than a default.

    §9.7: "an empty tuple must be an assertion that nothing is missing, not an unset field."
    Without a sentinel, `missing_evidence=None` and "the caller did not mention it" are the
    same call, and the refusal has nothing to fire on.
    """

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return "<unset>"


UNSET = _Unset()


@dataclass(frozen=True)
class PacketBuild:
    """The packet, plus the two conclusions worth emitting as their own events.

    Returned instead of just the packet because `COVERAGE_VERDICT` and
    `CORRELATION_BASIS_REFUSED` are separate registered events (§10) and a caller that only
    had the packet would have to re-derive them from `derived` to emit them. The packet stays
    the artefact; this is the paperwork around it.
    """

    packet: EvidencePacket
    coverage: CoverageVerdict
    series: DailyPnLSeries | None = None
    window_source: str = WINDOW_NONE

    @property
    def missing_evidence(self) -> tuple[str, ...]:
        return self.packet.missing_evidence or ()

    @property
    def complete(self) -> bool:
        """Nothing missing. Rare, and the packet says so rather than the caller assuming it."""
        return not self.missing_evidence

    def as_event(self) -> dict[str, Any]:
        """A `PACKET_BUILT` payload. Ids, counts and hashes-by-prefix — no series, no platform
        prose, no URL (§19 rules 5 and 6)."""
        packet = self.packet
        return {
            "packet_id": packet.packet_id,
            "child_id": packet.child_id,
            "parent_id": packet.parent_id,
            "alpha_id": packet.alpha_id,
            "simulation_path": packet.simulation_path.value,
            "quota_cost": packet.quota_cost,
            "promotion_eligible": packet.promotion_eligible,
            "schema_version": packet.schema_version,
            "packet_fp6": packet.packet_hash[:6],
            "sample_count": packet.sample_count,
            "window_source": self.window_source,
            "record_sets": len(packet.record_sets),
            "available_sets": sum(
                1
                for ref in packet.record_sets
                if ref.availability is RecordSetAvailability.AVAILABLE
            ),
            "missing_evidence": len(self.missing_evidence),
            "coverage_state": self.coverage.state,
            "coverage_reason": self.coverage.reason_code,
        }


def packet_id_for(*, child_id: str, config_hash: str, schema_version: int) -> str:
    """A deterministic packet id.

    Derived, not random, for the reason every id in B7 is derived: a `FETCH_RECORD_SETS` job
    that retries after a crash rebuilds the *same* packet, `ev_packet`'s
    `UNIQUE(child_id, schema_version)` recognises it, and the store reports a replay. A uuid
    would turn one retry into two packets about one child and leave a council choosing between
    them.

    ``schema_version`` is in the material because E-26's remedy for a record set that arrives
    late is a **new** packet at a new schema version, never an edit — so the two must differ.
    """
    return digest(
        {
            "child_id": str(child_id),
            "config_hash": str(config_hash),
            "schema_version": int(schema_version),
        }
    )[:32]


def refs_for(record_sets: Sequence[RecordSetRef]) -> tuple[RecordSetRef, ...]:
    """All nineteen refs, sorted by name, gaps filled as `NOT_FETCHED`.

    Filling rather than refusing, because §9.1's "incomplete, not empty" only means something
    if the incompleteness is enumerated: a packet holding four refs does not say the other
    fifteen were not fetched, it says nothing about them at all. A name outside
    :data:`RECORD_SET_NAMES` *is* refused — fabricating a set is the forbidden act here, and a
    typo'd name would otherwise be hashed into an immutable artefact.
    """
    supplied: dict[str, RecordSetRef] = {}
    for ref in record_sets:
        name = str(ref.name)
        if not known(name):
            raise PacketFieldMissing(
                "a record set the platform does not document cannot enter a packet",
                reason_code=UNKNOWN_SET,
                record_set=name,
            )
        supplied[name] = ref
    filled = [
        supplied.get(
            name,
            RecordSetRef(
                name=name,
                title=title_for(name),
                availability=RecordSetAvailability.NOT_FETCHED,
                source="recordsets",
                fetched_at=None,
            ),
        )
        for name in RECORD_SET_NAMES
    ]
    return tuple(sorted(filled, key=lambda ref: ref.name))


def assemble(
    *,
    child: ChildResult,
    record_sets: Sequence[RecordSetRef],
    prereg_id: str,
    rule_bundle_hash: str,
    config_hash: str,
    tables: Mapping[str, RecordSetTable] | None = None,
    created_at: str | None = None,
    schema_version: int = PACKET_SCHEMA_VERSION,
    smoothing: str = NO_SMOOTHING,
    extra_facts: Mapping[str, Any] | None = None,
    extra_derived: Mapping[str, Any] | None = None,
    missing_evidence: Sequence[str] | None | _Unset = UNSET,
) -> PacketBuild:
    """§9.7's `build`, plus the coverage verdict and the series it computed on the way.

    Four keywords are additive to §9.7's signature and each one has to be:

    * ``config_hash`` — a :class:`ChildResult` carries a `correlation_id`, not a config hash,
      and the packet field is mandatory. The alternative is a store lookup, which would end
      `build`'s purity and with it §24 step 11's ability to rebuild a hash.
    * ``tables`` — a `RecordSetRef` is a name and an availability. The coverage ratio and the
      PnL series are in the rows, and a builder with no rows can only produce a packet with
      no facts.
    * ``created_at`` — provenance needs a timestamp and reading a clock here would make the
      same inputs hash differently on every call.
    * ``schema_version`` — E-26's late-arriving record set becomes a new packet at a new
      version, so the caller chooses it.

    Recorded in `B7_RESULTS.md`. ``smoothing`` is a parameter only so that passing anything
    other than `"NONE"` is a refusal with a reason code rather than an impossible state, and
    ``missing_evidence`` only so that an explicit `None` is a refusal too: it is always
    computed here, and anything a caller supplies is **added** to that computation, never
    substituted for it.
    """
    if smoothing != NO_SMOOTHING:
        raise PacketFieldMissing(
            "a packet carries unsmoothed platform figures only",
            reason_code=SMOOTHING_REFUSED,
            smoothing=str(smoothing),
        )
    if missing_evidence is None:
        raise PacketFieldMissing(
            "missing_evidence is computed, not left unset; an empty tuple is an assertion",
            reason_code=EVIDENCE_UNCOMPUTED,
            child_id=child.child_id,
        )
    if not isinstance(child.simulation_path, SimulationPath) or (
        child.simulation_path is SimulationPath.UNKNOWN
    ):
        # §9.3 lists `simulation_path` first among a packet's contents for a reason: a figure
        # whose origin is unknown cannot be compared with one that came from the platform, and
        # I8's promotion gate has nothing to check.
        raise PacketFieldMissing(
            "a packet without a simulation path cannot be built",
            reason_code=PATH_MISSING,
            child_id=child.child_id,
        )

    refs = refs_for(record_sets)
    supplied = dict(tables or {})
    available = {ref.name for ref in refs if ref.availability is RecordSetAvailability.AVAILABLE}
    usable = {name: table for name, table in supplied.items() if name in available}

    series = _series(child=child, tables=usable)
    window_start, window_end, window_source = _window(series=series, tables=usable)
    coverage = _coverage(refs=refs, tables=usable)

    facts = _facts(child=child, series=series, tables=usable)
    if extra_facts:
        facts.update(dict(extra_facts))
    derived = _derived(
        coverage=coverage, series=series, refs=refs, window_source=window_source
    )
    if extra_derived:
        derived.update(dict(extra_derived))
    _refuse_wrong_basis(facts)

    missing = _missing_evidence(
        child=child, refs=refs, coverage=coverage, series=series, source=window_source
    )
    if isinstance(missing_evidence, Sequence) and not isinstance(missing_evidence, (str, bytes)):
        missing = tuple(sorted(set(missing) | {str(item) for item in missing_evidence}))
    sample_count = 0 if series is None else series.sample_count

    packet = EvidencePacket(
        packet_id=packet_id_for(
            child_id=child.child_id, config_hash=config_hash, schema_version=schema_version
        ),
        child_id=child.child_id,
        parent_id=child.parent_id,
        alpha_id=child.alpha_id or "",
        simulation_path=child.simulation_path,
        quota_cost=child.quota_cost,
        promotion_eligible=bool(child.promotion_eligible),
        config_hash=str(config_hash),
        rule_bundle_hash=str(rule_bundle_hash),
        prereg_id=str(prereg_id),
        record_sets=refs,
        facts=facts,
        derived=derived,
        pnl_window_start=window_start,
        pnl_window_end=window_end,
        sample_count=int(sample_count),
        provenance=Provenance(
            entity_id=child.child_id,
            parent_id=child.parent_id,
            version=int(schema_version),
            created_at=str(created_at or child.resolved_at or ""),
            config_hash=str(config_hash),
            rule_bundle_hash=str(rule_bundle_hash),
            status=str(child.status),
        ),
        smoothing=NO_SMOOTHING,
        missing_evidence=missing,
        schema_version=int(schema_version),
    )
    return PacketBuild(
        packet=packet, coverage=coverage, series=series, window_source=window_source
    )


def build(
    *,
    child: ChildResult,
    record_sets: Sequence[RecordSetRef],
    prereg_id: str,
    rule_bundle_hash: str,
    **extra: Any,
) -> EvidencePacket:
    """§9.7's signature exactly, returning the packet alone."""
    return assemble(
        child=child,
        record_sets=record_sets,
        prereg_id=prereg_id,
        rule_bundle_hash=rule_bundle_hash,
        **extra,
    ).packet


# -- the pieces, each pure and each answerable on its own ---------------------


def _refuse_wrong_basis(facts: Mapping[str, Any]) -> None:
    """A `correlation_basis` in `facts` that is not `daily-pnl` is refused here.

    :func:`_series` cannot be fooled — it reads the table's own name — but ``extra_facts`` is
    an open door, and §9.2's rule is refusal *at construction*. A packet whose basis says
    `pnl` would let a downstream correlation compute a number on the cumulative series and
    label it correctly, which is the failure `2.md:3077` describes.
    """
    offered = facts.get(correlation_basis.BASIS_FACT_KEY)
    if offered is None:
        return
    if not correlation_basis.is_daily_basis(offered):
        raise CorrelationBasisError(
            "a packet may not declare a correlation basis other than daily-pnl",
            reason_code=CUMULATIVE_OFFERED,
            basis=str(offered),
            cumulative_offered=correlation_basis.looks_cumulative(offered),
        )


def _series(
    *, child: ChildResult, tables: Mapping[str, RecordSetTable]
) -> DailyPnLSeries | None:
    """The correlation input, or `None` when `daily-pnl` was not among the fetched sets.

    `None` here does **not** mean "fine" (§25) — it becomes a `basis:daily-pnl` entry in
    `missing_evidence`, so the packet states that it cannot support a correlation figure
    rather than leaving a caller to discover it.
    """
    table = tables.get(DAILY_PNL)
    if table is None:
        return None
    return correlation_basis.series_from_table(table, alpha_id=child.alpha_id or "")


def _window(
    *, series: DailyPnLSeries | None, tables: Mapping[str, RecordSetTable]
) -> tuple[str | None, str | None, str]:
    """The exact PnL window (§9.3), and which set supplied it.

    The daily series is the right answer. The two fallbacks take **dates only** from the
    cumulative `pnl` set or from `coverage`: a date column is not a series, so reading one
    breaks no rule, and a window is what makes `sample_count` interpretable. The source is
    recorded because a window from `coverage` is the alpha's coverage window, which is the
    same span in every case we have seen and is not guaranteed to be.
    """
    if series is not None:
        return series.window_start, series.window_end, WINDOW_FROM_DAILY
    for name, source in ((CUMULATIVE_PNL, WINDOW_FROM_CUMULATIVE), (COVERAGE, WINDOW_FROM_COVERAGE)):
        table = tables.get(name)
        if table is None:
            continue
        try:
            dates, _ = date_column(table, *correlation_basis.DATE_COLUMNS)
        except Exception:  # noqa: BLE001 - a set without a date column simply cannot answer
            continue
        if dates:
            return dates[0], dates[-1], source
    return None, None, WINDOW_NONE


def _coverage(
    *, refs: Sequence[RecordSetRef], tables: Mapping[str, RecordSetTable]
) -> CoverageVerdict:
    """§9.9's verdict, with the denominator taken from the set's own last measured row.

    `final_count_from` returning `None` is passed through as `0`, which `evaluate` turns into
    `FINAL_COUNT_ZERO`/`UNKNOWN`. Substituting a plausible universe size here would produce a
    ratio that looks measured.
    """
    ref = _ref(refs, COVERAGE)
    table = tables.get(COVERAGE)
    final = coverage_check.final_count_from(table) if table is not None else None
    return coverage_check.evaluate(
        coverage_set=ref, final_count=int(final or 0), table=table
    )


def _facts(
    *,
    child: ChildResult,
    series: DailyPnLSeries | None,
    tables: Mapping[str, RecordSetTable],
) -> dict[str, Any]:
    """What the platform said, transcribed.

    `yearly-stats` goes in as rows keyed by the platform's own property names, because
    `B7.md:309` says it supplies IS-ladder inputs *directly* and its columns are not documented
    (`2.md:5055` lists the other sets and not this one). Renaming a column here would be a
    guess recorded as a fact, and the packet is immutable.

    `row_counts` is every available set's length. It is the cheap answer to "what was this
    packet actually built on" without carrying nineteen tables inside a hash.

    `platform_message` is §32 case 113: a `WARNING` child's complaint has to survive *in full*
    to the packet, because "succeeded, with this reservation attached" is a different research
    fact from "succeeded", and the packet is the only durable place a human reads it. The
    **event** deliberately carries only `warning_fp6` (`child_fanout`) — a log line is not
    allowed to hold raw platform text (§26), while hashed evidence is. The value is
    :data:`~core.simulation.contracts.Wrapped`: already scrubbed and fenced by B1, so it is
    evidence and not instruction (I5). Absent when the platform said nothing, rather than
    present-and-empty, so "no message" and "an empty message" hash differently.
    """
    facts: dict[str, Any] = {
        "child_status": str(child.status),
        "row_counts": {name: table.row_count for name, table in sorted(tables.items())},
    }
    if child.message_wrapped is not None:
        facts["platform_message"] = str(child.message_wrapped)
    if series is not None:
        facts.update(correlation_basis.facts_for(series))
    yearly = tables.get(YEARLY_STATS)
    if yearly is not None:
        facts["yearly_stats"] = {
            "properties": list(yearly.properties),
            "rows": [list(row) for row in yearly.rows],
        }
    coverage_table = tables.get(COVERAGE)
    if coverage_table is not None:
        facts["coverage_final_count"] = coverage_check.final_count_from(coverage_table)
    return facts


def _derived(
    *,
    coverage: CoverageVerdict,
    series: DailyPnLSeries | None,
    refs: Sequence[RecordSetRef],
    window_source: str,
) -> dict[str, Any]:
    """What we concluded. The coverage rule is ours, so its verdict lives here, not in facts."""
    unavailable = {
        ref.name for ref in refs if ref.availability is not RecordSetAvailability.AVAILABLE
    }
    return {
        "coverage": {
            "state": coverage.state,
            "observed_ratio": coverage.observed_ratio,
            "threshold": coverage.threshold,
            "final_count": coverage.final_count,
            "reason_code": coverage.reason_code,
        },
        "correlation_ready": series is not None,
        "window_source": window_source,
        "decision_sets_missing": [name for name in DECISION_SETS if name in unavailable],
        "availability": {ref.name: ref.availability.value for ref in refs},
    }


def _missing_evidence(
    *,
    child: ChildResult,
    refs: Sequence[RecordSetRef],
    coverage: CoverageVerdict,
    series: DailyPnLSeries | None,
    source: str,
) -> tuple[str, ...]:
    """Everything this packet does not carry, sorted and de-duplicated.

    All three non-`AVAILABLE` states are listed. They mean different things about *why* — and
    the ref beside the entry still says which — but they mean the same thing about the packet:
    the evidence is not in it. A `FAIL`ing coverage adds nothing, because a measured failure is
    evidence (`coverage_check.verdict_for_missing_evidence`).

    An empty tuple returned from here is §9.7's assertion that nothing is missing. It is
    reachable only when all nineteen sets came back `AVAILABLE`, the coverage measured, and a
    daily series exists — which is why E-21's all-missing packet still builds and still hashes.
    """
    entries = {
        ref.name for ref in refs if ref.availability is not RecordSetAvailability.AVAILABLE
    }
    entries.update(coverage_check.verdict_for_missing_evidence(coverage))
    if series is None:
        entries.add(MISSING_CORRELATION)
    if source == WINDOW_NONE:
        entries.add(MISSING_WINDOW)
    if not child.alpha_id:
        # An `UNKNOWN` child, or a terminal failure that produced no alpha. There is nothing to
        # fetch record sets for, and the packet has to say that rather than look like an alpha
        # whose nineteen sets all happened to be absent.
        entries.add(NO_ALPHA)
    return tuple(sorted(entries))


def _ref(refs: Sequence[RecordSetRef], name: str) -> RecordSetRef:
    """The ref for one name. :func:`refs_for` guarantees it exists, so a miss is a bug here
    rather than an absent set, and an `UNKNOWN` placeholder says so."""
    for ref in refs:
        if ref.name == name:
            return ref
    return RecordSetRef(
        name=name,
        title=title_for(name),
        availability=RecordSetAvailability.UNKNOWN,
        source="recordsets",
        fetched_at=None,
    )


class PacketBuilder:
    """:func:`assemble` with the three registered events wired (§10).

    The only impure thing about this class is `_emit`. `clock` supplies `created_at` so the
    pure function never reads one, and a test passing a fixed clock gets a stable packet hash —
    which is the property §24 step 11 depends on.
    """

    def __init__(
        self,
        *,
        clock: Callable[[], str],
        on_event: EventSink | None = None,
        schema_version: int = PACKET_SCHEMA_VERSION,
    ) -> None:
        self._clock = clock
        self._on_event = on_event
        self._schema_version = int(schema_version)

    def build(
        self,
        *,
        child: ChildResult,
        record_sets: Sequence[RecordSetRef],
        prereg_id: str,
        rule_bundle_hash: str,
        config_hash: str,
        tables: Mapping[str, RecordSetTable] | None = None,
        schema_version: int | None = None,
        **extra: Any,
    ) -> PacketBuild:
        """Build, emit, return. A refusal emits `CORRELATION_BASIS_REFUSED` and re-raises.

        The refusal is emitted rather than swallowed because a cumulative series reaching the
        builder means something upstream mixed up two record sets, and that is a defect an
        operator needs to see even though the packet is correctly not built.
        """
        try:
            built = assemble(
                child=child,
                record_sets=record_sets,
                prereg_id=prereg_id,
                rule_bundle_hash=rule_bundle_hash,
                config_hash=config_hash,
                tables=tables,
                created_at=str(self._clock()),
                schema_version=(
                    self._schema_version if schema_version is None else int(schema_version)
                ),
                **extra,
            )
        except CorrelationBasisError as failure:
            self._emit(
                "CORRELATION_BASIS_REFUSED",
                correlation_basis.describe_refusal(
                    packet_id=str(child.child_id),
                    offered_basis=failure.details.get("basis")
                    or failure.details.get("record_set")
                    or "-",
                ),
            )
            raise
        self._emit(PACKET_BUILT, built.as_event())
        self._emit(
            "COVERAGE_VERDICT",
            coverage_check.describe(alpha_id=child.alpha_id, verdict=built.coverage),
        )
        return built

    def _emit(self, name: str, payload: Mapping[str, Any]) -> None:
        if self._on_event is not None:
            self._on_event(name, dict(payload))


def describe(built: PacketBuild) -> dict[str, Any]:
    """A build as a plain mapping for an operator dump. No series, no rows."""
    return {
        **built.as_event(),
        "missing": list(built.missing_evidence),
        "complete": built.complete,
    }
