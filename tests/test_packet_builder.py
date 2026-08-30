"""`core/evidence/packet_builder.py` — one child plus its record sets becomes one frozen fact.

Two properties carry most of this file.

**The hash is a function of the inputs.** §24 step 11 boots, reads a stored packet back out of
`ev_packet`, rebuilds it from the same inputs and compares. If anything in the builder reads a
clock, a store or a random source, that comparison reports a `DETERMINISM_VIOLATION` on a packet
that is perfectly fine — so a large part of what follows is building the same packet twice and
asserting the hashes match, including through the store round-trip's two documented lossy edges.

**`missing_evidence` is computed and never supplied.** It is inside the hash (§5.7), so a packet
that under-reports what it lacks under-reports it permanently, and a council citing that packet
has no way to tell. `missing_evidence=None` is a refusal rather than a default, and anything a
caller passes is *added* to the computation rather than substituted for it.

The third theme is smaller and sharper: `daily-pnl` is the only correlation basis, the cumulative
`pnl` set decodes identically, and the refusal is at construction (§9.2, `2.md:3077`).

§14 tests 47-52, §32 cases 142-150, F-21, F-22, I-13, S-9, U-14.
"""

from __future__ import annotations

import ast
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from core.contracts.dtos import CORRELATION_BASIS_PREFIX, RecordSetAvailability, RecordSetRef
from core.evidence import correlation_basis, coverage_check
from core.evidence import packet_builder as builder_module
from core.evidence.packet_builder import (
    CUMULATIVE_OFFERED, EVIDENCE_UNCOMPUTED, MISSING_CORRELATION, MISSING_WINDOW, NO_ALPHA,
    NO_SMOOTHING, PACKET_BUILT, PATH_MISSING, SMOOTHING_REFUSED, UNKNOWN_SET, WINDOW_FROM_COVERAGE,
    WINDOW_FROM_CUMULATIVE, WINDOW_FROM_DAILY, WINDOW_NONE, PacketBuild, PacketBuilder, assemble,
    build, describe, packet_id_for, refs_for,
)
from core.evidence.packet_schema import PACKET_SCHEMA_VERSION, decode
from core.evidence.record_sets import (
    COVERAGE, CUMULATIVE_PNL, DAILY_PNL, RECORD_SET_NAMES, SHARPE_BY_CAP, YEARLY_STATS, title_for,
)
from core.simulation.contracts import ChildResult, EvidencePacket, SimulationPath
from core.simulation.errors import CorrelationBasisError, MalformedResponse, PacketFieldMissing
from core.simulation.sim_store import SimStore

from .b7_support import Clock, Events, at

SOURCE = Path(builder_module.__file__).read_text(encoding="utf-8")
TREE = ast.parse(SOURCE)

#: Every identifier the module uses. The purity and security tests below read this rather than the
#: file text, because this module's docstrings argue at length about clocks, randomness and stores
#: precisely in order to explain why the code touches none of them.
CODE_NAMES: set[str] = {
    node.id for node in ast.walk(TREE) if isinstance(node, ast.Name)
} | {
    node.attr for node in ast.walk(TREE) if isinstance(node, ast.Attribute)
} | {
    node.arg for node in ast.walk(TREE) if isinstance(node, ast.arg)
} | {
    node.arg for node in ast.walk(TREE) if isinstance(node, ast.keyword) and node.arg
} | {
    node.name for node in ast.walk(TREE)
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
} | {
    part for node in ast.walk(TREE) if isinstance(node, ast.alias)
    for part in node.name.split(".")
}

PREREG = "prereg-0001"
BUNDLE = "b" * 64
CONFIG = "c" * 64


# -- builders -----------------------------------------------------------------


def child(
    *,
    alpha_id: str | None = "ALPHA-0001",
    status: str = "COMPLETE",
    path: SimulationPath = SimulationPath.REMOTE_API,
    quota_cost: Any = 1,
    promotion_eligible: bool = True,
    child_id: str = "b7c-0001",
) -> ChildResult:
    return ChildResult(
        child_id=child_id,
        parent_id="b7p-0001",
        child_index=0,
        correlation_id="corr-k1-0",
        alpha_id=alpha_id,
        status=status,
        simulation_path=path,
        quota_cost=quota_cost,
        promotion_eligible=promotion_eligible,
        resolved_at=at(10),
    )


def ref(
    name: str,
    availability: RecordSetAvailability = RecordSetAvailability.AVAILABLE,
    *,
    fetched_at: str | None = None,
) -> RecordSetRef:
    return RecordSetRef(
        name=name,
        title=title_for(name),
        availability=availability,
        source="recordsets",
        fetched_at=fetched_at if fetched_at is not None else at(12),
    )


def table(name: str, *rows: tuple[Any, ...], value: str = "value", kind: str = "double") -> Any:
    """A decoded record set, built through `packet_schema.decode` rather than by hand.

    Through the decoder on purpose: a `RecordSetTable` assembled directly could hold a shape the
    platform's own bodies cannot produce, and then the builder would be tested against a table
    only this file can make.
    """
    return decode(
        {
            "schema": {
                "name": name,
                "properties": [
                    {"name": "date", "type": "date"},
                    {"name": value, "type": kind},
                ],
            },
            "records": [list(row) for row in rows],
        },
        expected_name=name,
    )


def daily(*values: float, start_day: int = 2) -> Any:
    rows = [
        (f"2019-01-{start_day + index:02d}", value) for index, value in enumerate(values)
    ]
    return table(DAILY_PNL, *rows, value="pnl")


def coverage_table(*counts: int, start_day: int = 2) -> Any:
    rows = [
        (f"2019-01-{start_day + index:02d}", count) for index, count in enumerate(counts)
    ]
    return table(COVERAGE, *rows, value="instruments", kind="integer")


def yearly() -> Any:
    return decode(
        {
            "schema": {
                "name": YEARLY_STATS,
                "properties": [
                    {"name": "year", "type": "integer"},
                    {"name": "sharpe", "type": "double"},
                    {"name": "fitness", "type": "double"},
                ],
            },
            "records": [[2019, 1.42, 1.18], [2020, 0.91, 0.63]],
        },
        expected_name=YEARLY_STATS,
    )


def rich() -> tuple[list[RecordSetRef], dict[str, Any]]:
    """The three decision sets that can be answered, available and decoded."""
    refs = [ref(DAILY_PNL), ref(COVERAGE), ref(YEARLY_STATS)]
    tables = {
        DAILY_PNL: daily(100.0, 110.0, 120.0),
        COVERAGE: coverage_table(2800, 2900, 2950),
        YEARLY_STATS: yearly(),
    }
    return refs, tables


def built(**overrides: Any) -> PacketBuild:
    refs, tables = rich()
    fields: dict[str, Any] = {
        "child": child(),
        "record_sets": refs,
        "prereg_id": PREREG,
        "rule_bundle_hash": BUNDLE,
        "config_hash": CONFIG,
        "tables": tables,
        "created_at": at(20),
    }
    fields.update(overrides)
    return assemble(**fields)


# -- refs_for: all nineteen, always, sorted -----------------------------------


def test_a_packet_always_carries_nineteen_refs_however_few_were_fetched() -> None:
    """§9.1 — "incomplete, not empty". Four refs do not say the other fifteen were not fetched;
    they say nothing at all about them, and a reader cannot tell a gap from an omission."""
    refs = refs_for([ref(DAILY_PNL)])

    assert len(refs) == len(RECORD_SET_NAMES)
    assert {item.name for item in refs} == set(RECORD_SET_NAMES)


def test_the_filled_refs_are_not_fetched_rather_than_missing() -> None:
    """F-21 reaches the filler too. A ref invented here has no platform statement behind it, so
    the only honest availability is `NOT_FETCHED`."""
    filled = {item.name: item for item in refs_for([ref(DAILY_PNL)])}

    assert filled[COVERAGE].availability is RecordSetAvailability.NOT_FETCHED
    assert filled[COVERAGE].fetched_at is None
    assert filled[COVERAGE].title == "Coverage of Universe"
    assert filled[DAILY_PNL].availability is RecordSetAvailability.AVAILABLE


def test_the_refs_come_back_sorted_by_name_because_the_store_reads_them_that_way() -> None:
    """The one invariant here with a database on the other end of it: `record_sets_for` reads
    `ORDER BY set_name` and §24 step 11 rehashes from that read. A packet built in the platform's
    listing order hashes differently from the same packet read back — not wrongly, just
    differently, which for an artefact whose value is that it never changes is the same thing."""
    names = [item.name for item in refs_for([ref(COVERAGE), ref(DAILY_PNL)])]

    assert names == sorted(names)
    assert names != list(RECORD_SET_NAMES)


def test_a_set_the_platform_does_not_document_cannot_enter_a_packet() -> None:
    """The forbidden act for this module. A typo'd name would be hashed into an immutable
    artefact and would read, forever, as a set the platform has and we did not fetch."""
    with pytest.raises(PacketFieldMissing) as failure:
        refs_for([ref(DAILY_PNL), RecordSetRef(
            name="covrage",
            title="Coverage",
            availability=RecordSetAvailability.AVAILABLE,
            source="recordsets",
            fetched_at=at(12),
        )])

    assert failure.value.reason_code == UNKNOWN_SET
    assert failure.value.details["record_set"] == "covrage"


def test_a_supplied_ref_wins_over_the_filler() -> None:
    supplied = ref(COVERAGE, RecordSetAvailability.MISSING, fetched_at=at(13))

    filled = {item.name: item for item in refs_for([supplied])}

    assert filled[COVERAGE] is supplied


# -- the deterministic id -----------------------------------------------------


def test_the_packet_id_is_derived_so_a_retried_job_rebuilds_the_same_packet() -> None:
    """A `FETCH_RECORD_SETS` job that crashed after building and before storing runs again.
    With a uuid that is two packets about one child and a council choosing between them; with a
    derived id, `UNIQUE(child_id, schema_version)` recognises the second as a replay."""
    first = packet_id_for(child_id="b7c-0001", config_hash=CONFIG, schema_version=1)
    again = packet_id_for(child_id="b7c-0001", config_hash=CONFIG, schema_version=1)

    assert first == again and len(first) == 32


def test_a_new_schema_version_is_a_new_packet_and_not_an_edit() -> None:
    """E-26's remedy for a record set that arrives late. The id has to differ or the store's
    uniqueness constraint turns the new packet into a replay of the old one and the late set is
    silently dropped."""
    assert packet_id_for(child_id="b7c-0001", config_hash=CONFIG, schema_version=1) != (
        packet_id_for(child_id="b7c-0001", config_hash=CONFIG, schema_version=2)
    )


def test_two_children_of_one_config_get_different_ids() -> None:
    assert packet_id_for(child_id="b7c-0001", config_hash=CONFIG, schema_version=1) != (
        packet_id_for(child_id="b7c-0002", config_hash=CONFIG, schema_version=1)
    )


def test_the_same_child_under_a_different_config_gets_a_different_id() -> None:
    """Two simulations of the same expression on different universes are different evidence, and
    a child id alone would collide them if a caller ever reused one."""
    assert packet_id_for(child_id="b7c-0001", config_hash=CONFIG, schema_version=1) != (
        packet_id_for(child_id="b7c-0001", config_hash="d" * 64, schema_version=1)
    )


# -- the four refusals --------------------------------------------------------


def test_missing_evidence_left_none_is_a_refusal_and_not_a_default() -> None:
    """§9.7's fourth refusal, and the reason `UNSET` exists: without a sentinel,
    `missing_evidence=None` and "the caller did not mention it" are the same call, and there is
    nothing for the refusal to fire on."""
    with pytest.raises(PacketFieldMissing) as failure:
        built(missing_evidence=None)

    assert failure.value.reason_code == EVIDENCE_UNCOMPUTED
    assert failure.value.details["child_id"] == "b7c-0001"


def test_not_mentioning_missing_evidence_is_fine_because_it_is_computed() -> None:
    packet = built().packet

    assert packet.missing_evidence
    assert MISSING_CORRELATION not in packet.missing_evidence


def test_a_smoothed_packet_is_refused_rather_than_recorded() -> None:
    """§9.3. The platform's figures are unsmoothed; a smoothed packet is a different claim about
    the same alpha, and the parameter exists only so that claim is a refusal with a reason code
    instead of an impossible state nobody checks."""
    with pytest.raises(PacketFieldMissing) as failure:
        built(smoothing="EWMA")

    assert failure.value.reason_code == SMOOTHING_REFUSED
    assert failure.value.details["smoothing"] == "EWMA"


def test_the_only_smoothing_a_packet_can_carry_is_none() -> None:
    assert built().packet.smoothing == NO_SMOOTHING == "NONE"


def test_a_child_with_an_unknown_simulation_path_cannot_produce_a_packet() -> None:
    """§9.3 lists `simulation_path` first among a packet's contents. A figure whose origin is
    unknown cannot be compared with one that came from the platform, and I8's promotion gate has
    nothing left to check."""
    with pytest.raises(PacketFieldMissing) as failure:
        built(child=child(path=SimulationPath.UNKNOWN, promotion_eligible=False))

    assert failure.value.reason_code == PATH_MISSING


def test_a_locally_screened_child_still_builds_a_packet() -> None:
    """`BRAINLABS_LOCAL` is a known path, just not a promotable one. Refusing it would leave the
    local screen's own results with nowhere to live, and §12 row 7's local-screen rows would have
    no evidence artefact behind them.

    A local screen produces no `alpha_id` — there is no alpha on the platform — so the status has
    to be one that does not carry one. F-17 makes a *successful* child without an alpha a
    `MalformedResponse`, which is the right rule and is why this case is a `FAIL`."""
    packet = built(
        child=child(
            path=SimulationPath.BRAINLABS_LOCAL,
            promotion_eligible=False,
            alpha_id=None,
            status="FAIL",
        ),
    ).packet

    assert packet.simulation_path is SimulationPath.BRAINLABS_LOCAL
    assert packet.promotion_eligible is False
    assert NO_ALPHA in packet.missing_evidence


# -- the correlation basis ----------------------------------------------------


def test_the_daily_series_becomes_the_packets_correlation_input() -> None:
    packet = built().packet

    assert packet.facts[correlation_basis.BASIS_FACT_KEY] == DAILY_PNL
    assert packet.sample_count == 3
    assert packet.derived["correlation_ready"] is True
    round_tripped = correlation_basis.correlation_input(packet)
    assert round_tripped.values == (100.0, 110.0, 120.0)


def test_the_cumulative_set_is_refused_as_a_basis_before_a_value_is_read() -> None:
    """`2.md:3077`. The `pnl` set decodes identically to `daily-pnl` — same `date`, same `pnl` —
    so the mix-up is one string wide and produces a correlation number in a believable range.
    The only place it is still visible is the set's own name, which is why the refusal is here."""
    refs = [ref(DAILY_PNL), ref(COVERAGE)]
    tables = {DAILY_PNL: table(CUMULATIVE_PNL, ("2019-01-02", 1.0), value="pnl")}

    with pytest.raises(CorrelationBasisError) as failure:
        built(record_sets=refs, tables=tables)

    assert failure.value.details["cumulative_offered"] == "True"


def test_a_basis_smuggled_in_through_extra_facts_is_refused_too() -> None:
    """`_series` cannot be fooled — it reads the table's name — but `extra_facts` is an open
    door, and §9.2's rule is refusal at construction rather than validation downstream."""
    with pytest.raises(CorrelationBasisError) as failure:
        built(extra_facts={correlation_basis.BASIS_FACT_KEY: "pnl"})

    assert failure.value.reason_code == CUMULATIVE_OFFERED
    assert failure.value.details["basis"] == "pnl"
    assert failure.value.details["cumulative_offered"] == "True"


def test_a_basis_nobody_recognises_is_refused_without_being_called_cumulative() -> None:
    """Two different mistakes with two different fixes: the wrong record set, or a packet built
    before the series was fetched. The event has to say which.

    Note the string. `SimulationError.details` is `dict[str, str]` — every value goes through
    `scrub` on the way in — so a boolean detail arrives as `"False"`. That is the price of §19's
    last rule, that a details mapping is always safe to paste into a bug report.
    """
    with pytest.raises(CorrelationBasisError) as failure:
        built(extra_facts={correlation_basis.BASIS_FACT_KEY: "sharpe"})

    assert failure.value.details["cumulative_offered"] == "False"
    assert isinstance(failure.value.details["basis"], str)


def test_the_longer_ui_label_for_the_daily_basis_is_accepted() -> None:
    """B2 stores `"daily-pnl (not cumulative PnL)"`, which contains the word "cumulative" and is
    nonetheless the correct basis. A blocklist would reject it; the prefix test does not."""
    label = f"{CORRELATION_BASIS_PREFIX} (not cumulative PnL)"

    packet = built(extra_facts={correlation_basis.BASIS_FACT_KEY: label}).packet

    assert packet.facts[correlation_basis.BASIS_FACT_KEY] == label


def test_a_packet_with_no_daily_set_says_so_instead_of_carrying_no_basis() -> None:
    """§25 — `None` never means fine. Without the series the packet cannot support a correlation
    figure, and `basis:daily-pnl` in `missing_evidence` is that statement."""
    packet = built(
        record_sets=[ref(COVERAGE)], tables={COVERAGE: coverage_table(2900, 2950)}
    ).packet

    assert MISSING_CORRELATION in packet.missing_evidence
    assert packet.derived["correlation_ready"] is False
    assert packet.sample_count == 0
    assert correlation_basis.BASIS_FACT_KEY not in packet.facts


def test_a_daily_set_marked_available_but_not_decoded_is_not_a_basis_either() -> None:
    """An availability is a claim about the platform; a table is the data. A ref without its rows
    cannot produce a series, and pretending otherwise would put `correlation_ready: True` on a
    packet with nothing to correlate."""
    packet = built(record_sets=[ref(DAILY_PNL)], tables={}).packet

    assert packet.derived["correlation_ready"] is False
    assert MISSING_CORRELATION in packet.missing_evidence


def test_a_table_supplied_for_a_set_the_refs_call_unavailable_is_ignored() -> None:
    """A stale table for a set the platform has since reported `MISSING` must not become the
    packet's evidence. The availability decides whether we are entitled to the number."""
    packet = built(
        record_sets=[ref(DAILY_PNL, RecordSetAvailability.MISSING)],
        tables={DAILY_PNL: daily(100.0, 110.0)},
    ).packet

    assert packet.derived["correlation_ready"] is False
    assert packet.facts["row_counts"] == {}


# -- the PnL window ------------------------------------------------------------


def test_the_window_comes_from_the_daily_series_when_there_is_one() -> None:
    build_result = built()

    assert build_result.window_source == WINDOW_FROM_DAILY
    assert build_result.packet.pnl_window_start == "2019-01-02"
    assert build_result.packet.pnl_window_end == "2019-01-04"


def test_the_cumulative_sets_dates_are_a_legitimate_fallback_window() -> None:
    """Dates only. A date column is not a series, so reading one breaks no rule, and a window is
    what makes `sample_count` interpretable at all."""
    build_result = built(
        record_sets=[ref(CUMULATIVE_PNL)],
        tables={CUMULATIVE_PNL: table(CUMULATIVE_PNL, ("2019-01-02", 1.0), ("2019-01-09", 3.0),
                                     value="pnl")},
    )

    assert build_result.window_source == WINDOW_FROM_CUMULATIVE
    assert (build_result.packet.pnl_window_start, build_result.packet.pnl_window_end) == (
        "2019-01-02", "2019-01-09"
    )
    assert correlation_basis.BASIS_FACT_KEY not in build_result.packet.facts


def test_coverage_is_the_last_resort_and_the_source_is_recorded() -> None:
    """Recorded because a window from `coverage` is the alpha's *coverage* window, which has been
    the same span in every case we have seen and is not guaranteed to be."""
    build_result = built(
        record_sets=[ref(COVERAGE)], tables={COVERAGE: coverage_table(2800, 2950)}
    )

    assert build_result.window_source == WINDOW_FROM_COVERAGE
    assert build_result.packet.derived["window_source"] == WINDOW_FROM_COVERAGE


def test_a_packet_with_no_window_at_all_says_so() -> None:
    packet = built(record_sets=[ref(SHARPE_BY_CAP)], tables={}).packet

    assert packet.pnl_window_start is None and packet.pnl_window_end is None
    assert MISSING_WINDOW in packet.missing_evidence
    assert packet.derived["window_source"] == WINDOW_NONE


def test_a_fallback_set_with_no_date_column_is_skipped_rather_than_fatal() -> None:
    """A set that cannot answer the window question simply does not answer it. Raising here would
    lose an entire packet over an optional field."""
    build_result = built(
        record_sets=[ref(CUMULATIVE_PNL), ref(COVERAGE)],
        tables={
            CUMULATIVE_PNL: table(CUMULATIVE_PNL, (1, 2.0), value="pnl", kind="double"),
            COVERAGE: coverage_table(2900, 2950),
        },
    )

    assert build_result.window_source in {WINDOW_FROM_CUMULATIVE, WINDOW_FROM_COVERAGE}
    assert build_result.packet.pnl_window_start is not None


# -- coverage (§9.9, F-22) ----------------------------------------------------


def test_a_healthy_coverage_series_passes_and_the_verdict_is_in_derived() -> None:
    """The rule is ours, not the platform's, which is what puts it in `derived` rather than in
    `facts`."""
    build_result = built()

    assert build_result.coverage.state == "PASS"
    assert build_result.packet.derived["coverage"]["reason_code"] == coverage_check.REASON_OK
    assert build_result.packet.derived["coverage"]["final_count"] == 2950
    assert "coverage" not in build_result.packet.facts


def test_a_thin_beginning_fails_and_names_the_remedy() -> None:
    """`7.md:732`'s own advice: 1420 against a final 2950 is 48%, the beginning period is thin,
    and trimming it is what the platform's guidance says to do."""
    build_result = built(
        record_sets=[ref(COVERAGE), ref(DAILY_PNL)],
        tables={COVERAGE: coverage_table(1420, 2100, 2780, 2910, 2950), DAILY_PNL: daily(1.0)},
    )

    assert build_result.coverage.state == "FAIL"
    assert build_result.coverage.reason_code == coverage_check.REASON_LEADING_THIN


def test_a_failing_coverage_is_evidence_and_not_missing_evidence() -> None:
    """A measured failure is a finding. Filing it under `missing_evidence` would let a bad
    coverage hide in the same bucket as an unfetched one, which is the bucket a promotion gate
    treats as "come back later"."""
    build_result = built(
        record_sets=[ref(COVERAGE), ref(DAILY_PNL)],
        tables={COVERAGE: coverage_table(1420, 2900, 2950), DAILY_PNL: daily(1.0)},
    )

    assert build_result.coverage.state == "FAIL"
    assert COVERAGE not in build_result.packet.missing_evidence


def test_an_unmeasured_coverage_is_unknown_and_is_missing_evidence() -> None:
    """F-22. "We could not measure it" and "we measured it and it is fine" are different facts
    and only the second supports a promotion, so the packet has to carry the difference."""
    build_result = built(
        record_sets=[ref(COVERAGE, RecordSetAvailability.UNKNOWN), ref(DAILY_PNL)],
        tables={DAILY_PNL: daily(1.0)},
    )

    assert build_result.coverage.state == "UNKNOWN"
    assert build_result.coverage.observed_ratio is None
    assert COVERAGE in build_result.packet.missing_evidence


def test_a_coverage_set_the_platform_says_it_lacks_is_unknown_with_its_own_reason() -> None:
    """`MISSING` and `UNKNOWN` both give an `UNKNOWN` verdict, and the reason code keeps them
    apart — one is triaged by asking the platform again, the other by fixing our read."""
    build_result = built(
        record_sets=[ref(COVERAGE, RecordSetAvailability.MISSING)], tables={}
    )

    assert build_result.coverage.reason_code == coverage_check.REASON_SET_MISSING


def test_an_empty_coverage_set_is_unknown_rather_than_a_coverage_of_zero() -> None:
    build_result = built(record_sets=[ref(COVERAGE)], tables={COVERAGE: coverage_table()})

    assert build_result.coverage.state == "UNKNOWN"
    assert build_result.coverage.reason_code == coverage_check.REASON_NO_ROWS


def test_a_coverage_series_that_ends_at_zero_divides_by_nothing_and_says_so() -> None:
    """E-22. A ratio with no denominator is not a small number, it is no number — and it is
    certainly not a `ZeroDivisionError` in the middle of building an artefact."""
    build_result = built(
        record_sets=[ref(COVERAGE)], tables={COVERAGE: coverage_table(100, 0)}
    )

    assert build_result.coverage.state == "UNKNOWN"
    assert build_result.coverage.reason_code == coverage_check.REASON_FINAL_COUNT_ZERO


def test_the_final_count_is_the_last_measured_row_and_it_lands_in_facts() -> None:
    """"Final" has two plausible readings — the last row or the largest — and a check whose
    denominator depends on the caller is not a check. The number goes into `facts` because the
    platform measured it; the verdict computed from it goes into `derived`."""
    build_result = built(
        record_sets=[ref(COVERAGE)], tables={COVERAGE: coverage_table(2950, 2900, 2100)}
    )

    assert build_result.packet.facts["coverage_final_count"] == 2100
    assert build_result.coverage.final_count == 2100


# -- facts and derived --------------------------------------------------------


def test_yearly_stats_goes_in_verbatim_because_its_columns_are_undocumented() -> None:
    """`B7.md:309` says this set supplies IS-ladder inputs *directly*, and `2.md:5055` documents
    the other sets' columns and not this one. Renaming a column here would be a guess recorded
    as a fact inside an immutable artefact."""
    packet = built().packet

    stats = packet.facts["yearly_stats"]
    assert stats["properties"] == ["year", "sharpe", "fitness"]
    assert stats["rows"] == [[2019, 1.42, 1.18], [2020, 0.91, 0.63]]


def test_row_counts_answer_what_the_packet_was_built_on_without_carrying_the_rows() -> None:
    packet = built().packet

    assert packet.facts["row_counts"] == {COVERAGE: 3, DAILY_PNL: 3, YEARLY_STATS: 2}
    assert "records" not in str(packet.facts["row_counts"])


def test_the_childs_platform_status_is_a_fact_not_a_conclusion() -> None:
    packet = built(child=child(status="COMPLETE")).packet

    assert packet.facts["child_status"] == "COMPLETE"


def test_derived_carries_the_full_availability_map_for_all_nineteen() -> None:
    """A council reading a packet needs to know which sets were absent and why without holding
    the refs, and `missing_evidence` deliberately flattens the three states into one list."""
    packet = built().packet

    availability = packet.derived["availability"]
    assert set(availability) == set(RECORD_SET_NAMES)
    assert availability[DAILY_PNL] == "AVAILABLE"
    assert availability[SHARPE_BY_CAP] == "NOT_FETCHED"


def test_derived_names_which_decision_sets_are_missing_in_the_documented_order() -> None:
    """Order taken from `DECISION_SETS` rather than sorted, so the list reads the same way in
    every packet and a diff between two packets is about content."""
    packet = built().packet

    assert packet.derived["decision_sets_missing"] == [SHARPE_BY_CAP]


def test_extra_facts_and_extra_derived_are_additive() -> None:
    packet = built(
        extra_facts={"platform_sharpe": 1.42}, extra_derived={"is_ladder_rung": 3}
    ).packet

    assert packet.facts["platform_sharpe"] == 1.42
    assert packet.derived["is_ladder_rung"] == 3
    assert packet.facts["child_status"] == "COMPLETE"  # not replaced


# -- missing_evidence ---------------------------------------------------------


def test_every_set_that_is_not_available_is_listed_whatever_the_reason() -> None:
    """All three non-available states mean the same thing about the packet — the evidence is not
    in it — and the ref beside the entry still says which. Splitting them here would make a
    caller check three lists to answer one question."""
    packet = built(
        record_sets=[
            ref(DAILY_PNL),
            ref(COVERAGE, RecordSetAvailability.MISSING),
            ref(YEARLY_STATS, RecordSetAvailability.UNKNOWN),
        ],
        tables={DAILY_PNL: daily(1.0, 2.0)},
    ).packet

    assert COVERAGE in packet.missing_evidence
    assert YEARLY_STATS in packet.missing_evidence
    assert DAILY_PNL not in packet.missing_evidence
    assert SHARPE_BY_CAP in packet.missing_evidence  # never fetched


def test_missing_evidence_is_sorted_and_deduplicated() -> None:
    packet = built(missing_evidence=[COVERAGE, COVERAGE, "reviewer:not-yet-read"]).packet

    assert list(packet.missing_evidence) == sorted(set(packet.missing_evidence))


def test_a_caller_supplied_entry_is_added_and_never_substituted() -> None:
    """The one thing a caller may do to `missing_evidence`. Substitution would let a caller
    assert completeness the builder did not compute — inside the hash, permanently."""
    computed = built().packet.missing_evidence

    packet = built(missing_evidence=["reviewer:not-yet-read"]).packet

    assert set(computed) < set(packet.missing_evidence)
    assert "reviewer:not-yet-read" in packet.missing_evidence


def test_an_empty_supplied_list_asserts_nothing_and_removes_nothing() -> None:
    assert built(missing_evidence=[]).packet.missing_evidence == built().packet.missing_evidence


def test_a_child_with_no_alpha_id_says_that_rather_than_looking_like_nineteen_absences() -> None:
    """E-21. An `UNKNOWN` child has nothing to fetch record sets *for*, which is a different fact
    from an alpha whose nineteen sets all happened to be absent — and only the first one means
    "do not go looking"."""
    packet = built(
        child=child(alpha_id=None, status="UNKNOWN", promotion_eligible=False),
        record_sets=[],
        tables={},
    ).packet

    assert NO_ALPHA in packet.missing_evidence
    assert set(packet.missing_evidence) == set(RECORD_SET_NAMES) | {
        NO_ALPHA, MISSING_CORRELATION, MISSING_WINDOW
    }


def test_the_all_missing_packet_still_builds_and_still_hashes() -> None:
    """The degraded arm has to produce an artefact. A child that resolved and produced no
    evidence is a fact about the run, and one worth keeping."""
    packet = built(
        child=child(alpha_id=None, status="UNKNOWN", promotion_eligible=False),
        record_sets=[],
        tables={},
    ).packet

    assert packet.packet_hash and len(packet.packet_hash) == 64
    assert packet.sample_count == 0


def test_an_empty_missing_evidence_is_reachable_and_is_an_assertion() -> None:
    """§9.7's point. If nothing could ever produce an empty tuple, the "empty means complete"
    rule would be untestable and every reader would learn to ignore it."""
    refs = [ref(name) for name in RECORD_SET_NAMES]
    tables = {DAILY_PNL: daily(1.0, 2.0, 3.0), COVERAGE: coverage_table(2900, 2950)}

    packet = built(record_sets=refs, tables=tables).packet

    assert packet.missing_evidence == ()


# -- determinism (§24 step 11) ------------------------------------------------


def test_the_same_inputs_produce_the_same_hash_twice() -> None:
    """The property the whole boot check rests on. A clock read anywhere inside `assemble` would
    break this, and the failure would present as a violation on a healthy packet."""
    assert built().packet.packet_hash == built().packet.packet_hash


def test_the_timestamp_is_deliberately_outside_the_hash() -> None:
    """`PACKET_HASHED_FIELDS` names seventeen fields and `provenance` is not one of them, which is
    the fact that makes §24 step 11 possible at all: `ev_packet` stores `provenance_json`,
    `created_at`, `schema_version` and `packet_hash` as storage metadata, and the boot rebuilds
    the hash from the other seventeen. If `created_at` were hashed, a rebuild would need the
    original wall-clock reading to agree with itself and the check would be vacuous.

    Read the other way round: the hash covers the *claim about the alpha*, not the paperwork about
    when we wrote it down. Two builds of the same evidence are the same evidence."""
    early = built(created_at=at(20)).packet
    late = built(created_at=at(21)).packet

    assert early.packet_hash == late.packet_hash
    assert early.provenance.created_at != late.provenance.created_at
    assert "provenance" not in early.hash_material()
    assert "created_at" not in early.hash_material()


def test_every_claim_a_packet_makes_is_inside_the_hash() -> None:
    """The other half of the same argument, and the more important one: nothing that a council
    would cite may sit outside the material. `facts`, `derived`, `missing_evidence`, the window
    and the sample count are all in — so a packet cannot be made to say something new without the
    hash changing."""
    material = built().packet.hash_material()

    for field in (
        "child_id", "alpha_id", "simulation_path", "quota_cost", "promotion_eligible",
        "config_hash", "rule_bundle_hash", "prereg_id", "record_sets", "facts", "derived",
        "pnl_window_start", "pnl_window_end", "sample_count", "smoothing", "missing_evidence",
    ):
        assert field in material, field


def test_the_record_set_order_the_builder_emits_is_the_order_the_store_reads_back() -> None:
    """The lossy edge, closed. `record_sets_for` reads `ORDER BY set_name`; the builder sorts by
    name; so the nineteen rows come back in the order they were hashed in. Without the sort, §24
    step 11 would report a `DETERMINISM_VIOLATION` on every packet on every boot — not a wrong
    hash, just a different one, which for an artefact whose value is that it never changes is the
    same thing."""
    store = SimStore()
    packet = built().packet

    store.store_packet(packet=packet, created_at=at(30))

    read_back = [str(row["set_name"]) for row in store.record_sets_for(packet.packet_id)]
    assert read_back == [item.name for item in packet.record_sets]
    assert len(read_back) == len(RECORD_SET_NAMES)


def test_the_availability_of_every_set_survives_the_round_trip_too() -> None:
    """Both halves of a ref are in the hash material — the name and the availability — so a store
    that normalised the four states down to two would produce a violation the builder cannot be
    blamed for."""
    store = SimStore()
    packet = built().packet

    store.store_packet(packet=packet, created_at=at(30))

    assert store.availability_for(packet.packet_id) == {
        item.name: item.availability.value for item in packet.record_sets
    }


def test_a_reordered_record_set_tuple_is_a_different_packet() -> None:
    """Which is why the sort is not cosmetic: the order is inside the hash, so the builder and
    the store's read have to agree on one order or a boot cannot tell a corrupted packet from a
    differently-ordered one."""
    packet = built().packet
    shuffled = replace(packet, record_sets=tuple(reversed(packet.record_sets)), packet_hash="")

    assert shuffled.packet_hash != packet.packet_hash


def test_the_schema_version_is_not_in_the_hash_material_but_is_in_the_id() -> None:
    """Recorded in `B7_RESULTS.md`. The version describes the *shape* of the artefact rather than
    the claim it makes, so two packets whose contents are identical hash alike — and the id keeps
    them distinct rows, which is what E-26 needs."""
    first = built(schema_version=PACKET_SCHEMA_VERSION).packet
    second = built(schema_version=PACKET_SCHEMA_VERSION + 1).packet

    assert first.packet_id != second.packet_id
    assert first.packet_hash == second.packet_hash


# -- the PacketBuild wrapper --------------------------------------------------


def test_the_build_reports_completeness_off_the_packet_rather_than_its_own_flag() -> None:
    """U-14. One writer for "is this complete": the packet's own list. A separate boolean would
    eventually disagree with it, and the boolean is the one a caller would read."""
    assert built().complete is False
    refs = [ref(name) for name in RECORD_SET_NAMES]
    tables = {DAILY_PNL: daily(1.0, 2.0), COVERAGE: coverage_table(2900, 2950)}
    assert built(record_sets=refs, tables=tables).complete is True


def test_the_event_payload_carries_ids_counts_and_a_hash_prefix() -> None:
    """§19 rules 5 and 6: no series, no platform prose, no URL. Six characters of hash is enough
    to correlate a log line with a stored packet and not enough to reconstruct anything."""
    build_result = built()

    payload = build_result.as_event()
    assert payload["packet_id"] == build_result.packet.packet_id
    assert payload["packet_fp6"] == build_result.packet.packet_hash[:6]
    assert payload["record_sets"] == len(RECORD_SET_NAMES)
    assert payload["available_sets"] == 3
    assert payload["missing_evidence"] == len(build_result.missing_evidence)
    assert payload["coverage_state"] == "PASS"
    assert payload["simulation_path"] == "REMOTE_API"


def test_the_event_payload_carries_no_series_and_no_rows() -> None:
    payload = str(built().as_event())

    assert "2019-01-02" not in payload
    assert "110.0" not in payload


def test_describe_is_the_event_plus_the_names_of_what_is_missing() -> None:
    dump = describe(built())

    assert dump["complete"] is False
    assert SHARPE_BY_CAP in dump["missing"]
    assert dump["packet_id"]


def test_the_quota_cost_travels_as_the_word_when_the_platform_did_not_report_it() -> None:
    """`"UNKNOWN"`, not zero. Zero is a claim that the run was free, and there is no such claim
    available to us — the platform's cost accounting is not something B7 can derive."""
    packet = built(child=child(quota_cost="UNKNOWN")).packet

    assert packet.quota_cost == "UNKNOWN"
    assert built(child=child(quota_cost="UNKNOWN")).as_event()["quota_cost"] == "UNKNOWN"


# -- the class and its events -------------------------------------------------


def test_the_class_emits_the_packet_and_the_coverage_verdict() -> None:
    events = Events()
    engine = PacketBuilder(clock=Clock(start=20), on_event=events)
    refs, tables = rich()

    engine.build(
        child=child(), record_sets=refs, prereg_id=PREREG, rule_bundle_hash=BUNDLE,
        config_hash=CONFIG, tables=tables,
    )

    assert events.names() == [PACKET_BUILT, "COVERAGE_VERDICT"]
    assert events.payload("COVERAGE_VERDICT")["verdict"] == "PASS"
    assert events.payload("COVERAGE_VERDICT")["alpha_id"] == "ALPHA-0001"


def test_the_class_takes_its_created_at_from_the_clock_it_was_given() -> None:
    """So the pure function never reads one, and a test with a fixed clock gets a stable hash —
    which is exactly what §24 step 11 depends on."""
    engine = PacketBuilder(clock=lambda: at(20))
    refs, tables = rich()

    first = engine.build(
        child=child(), record_sets=refs, prereg_id=PREREG, rule_bundle_hash=BUNDLE,
        config_hash=CONFIG, tables=tables,
    ).packet

    assert first.packet_hash == built(created_at=at(20)).packet.packet_hash


def test_a_refused_basis_emits_the_refusal_and_re_raises() -> None:
    """Emitted rather than swallowed: a cumulative series reaching the builder means something
    upstream mixed up two record sets, and that is a defect an operator needs to see even though
    the packet is correctly not built."""
    events = Events()
    engine = PacketBuilder(clock=Clock(start=20), on_event=events)

    with pytest.raises(CorrelationBasisError):
        engine.build(
            child=child(), record_sets=[ref(DAILY_PNL)], prereg_id=PREREG,
            rule_bundle_hash=BUNDLE, config_hash=CONFIG,
            tables={DAILY_PNL: table(CUMULATIVE_PNL, ("2019-01-02", 1.0), value="pnl")},
        )

    payload = events.payload("CORRELATION_BASIS_REFUSED")
    assert payload["offered_basis"] == CUMULATIVE_PNL
    assert payload["cumulative_offered"] is True
    assert payload["required_prefix"] == CORRELATION_BASIS_PREFIX
    assert PACKET_BUILT not in events.names()


def test_a_builder_with_no_event_sink_still_builds() -> None:
    engine = PacketBuilder(clock=Clock(start=20))
    refs, tables = rich()

    assert engine.build(
        child=child(), record_sets=refs, prereg_id=PREREG, rule_bundle_hash=BUNDLE,
        config_hash=CONFIG, tables=tables,
    ).packet.packet_hash


def test_the_class_lets_a_caller_override_the_schema_version_per_packet() -> None:
    """E-26 again: the late record set arrives at a new version while the builder's default
    stays where it was."""
    engine = PacketBuilder(clock=Clock(start=20), schema_version=PACKET_SCHEMA_VERSION)
    refs, tables = rich()

    later = engine.build(
        child=child(), record_sets=refs, prereg_id=PREREG, rule_bundle_hash=BUNDLE,
        config_hash=CONFIG, tables=tables, schema_version=PACKET_SCHEMA_VERSION + 1,
    ).packet

    assert later.schema_version == PACKET_SCHEMA_VERSION + 1


def test_the_function_form_returns_the_packet_alone() -> None:
    """§9.7's signature exactly, for a caller that does not need the paperwork."""
    refs, tables = rich()

    packet = build(
        child=child(), record_sets=refs, prereg_id=PREREG, rule_bundle_hash=BUNDLE,
        config_hash=CONFIG, tables=tables, created_at=at(20),
    )

    assert isinstance(packet, EvidencePacket)
    assert packet.packet_hash == built().packet.packet_hash


# -- purity and security ------------------------------------------------------


def test_the_module_reads_no_clock_no_store_and_no_random_source() -> None:
    """The purity §24 step 11 depends on. A `time.time()` here would make every boot report a
    violation on every packet, and the violation would be the builder's fault rather than the
    data's.

    The check reads the identifiers rather than the file text: the docstring argues in prose that
    the id is "derived, not random", and that sentence is the reason the code contains neither.
    """
    for word in ("time", "datetime", "utcnow", "random", "uuid", "sqlite3", "SimStore", "connect"):
        offenders = {name for name in CODE_NAMES if word in name.lower()}
        assert not offenders, (word, offenders)


def test_the_module_names_no_http_library_and_builds_no_url() -> None:
    """S-1 and S-4. A builder that could fetch a set it was not given would make `NOT_FETCHED`
    unreliable — and would do it inside a function whose output is hashed."""
    banned = {"requests", "httpx", "urllib", "aiohttp", "http", "socket"}
    for node in ast.walk(TREE):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name.split(".")[0] not in banned, alias.name
        if isinstance(node, ast.ImportFrom) and node.module:
            assert node.module.split(".")[0] not in banned, node.module
    assert "https://" not in SOURCE and "http://" not in SOURCE


def test_the_module_names_no_credential() -> None:
    for word in ("password", "secret", "api_key", "authorization", "getenv", "environ"):
        offenders = {name for name in CODE_NAMES if word in name.lower()}
        assert not offenders, (word, offenders)


def test_the_builder_never_reaches_for_a_gateway() -> None:
    """The signature has no seam for one, and this asserts nothing grew one. A builder that could
    read is a builder whose output depends on when it ran, and its output is a hash.

    `NOT_FETCHED` and `fetched_at` are exempt from the `fetch` check for the obvious reason:
    naming when a set was fetched, and saying that it was not, is the whole job."""
    allowed = {"NOT_FETCHED", "RecordSetAvailability", "fetched_at"}
    for word in ("gateway", "session", "fetch", "read_record_set", "submit", "post", "token"):
        offenders = {name for name in CODE_NAMES if word in name.lower()} - allowed
        assert not offenders, (word, offenders)


def test_a_packet_cannot_be_edited_after_it_is_built() -> None:
    """Immutability is the artefact's whole value. E-26's remedy for new information is a new
    packet at a new schema version, never an edit to this one."""
    packet = built().packet

    with pytest.raises(Exception):
        packet.facts = {}  # type: ignore[misc]


def test_a_packet_whose_material_changed_without_its_hash_is_refused() -> None:
    """`EvidencePacket.__post_init__` recomputes. That is what makes the stored hash a check
    rather than a label, and it is the mechanism §24 step 11 rides on."""
    packet = built().packet

    with pytest.raises(Exception):
        replace(packet, facts={"child_status": "ERROR"})


# -- one honest failure mode --------------------------------------------------


def test_a_daily_series_with_a_null_value_is_refused_rather_than_zeroed() -> None:
    """A missing PnL day is not a zero-PnL day. Zeros substituted for gaps lower the measured
    volatility and therefore raise the Sharpe — a packet that flatters the alpha by arithmetic."""
    with pytest.raises(MalformedResponse):
        built(
            record_sets=[ref(DAILY_PNL)],
            tables={DAILY_PNL: table(DAILY_PNL, ("2019-01-02", None), value="pnl")},
        )
