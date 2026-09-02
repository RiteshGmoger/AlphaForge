"""The packet→`Evidence` adapter: it maps what is declared and refuses the rest.

This module is mostly one assertion said many ways: **an absent measurement stays absent.**
The adapter sits at the only seam in the system where a plausible-looking number could be
manufactured out of a table that nearly fits, and `Metrics`'s own docstring names the failure
— "a default is a fabricated measurement wearing a type annotation". So the tests are
weighted towards the refusals: what happens when the column is missing, when the cell is
null, when the row is a year rather than a total, when two rows are candidates, when the
caller and the platform disagree.

Two of them are worth reading before the rest, because they are the ones that would catch a
future well-meaning "improvement":

- :func:`test_the_real_platform_fixture_yields_nothing_because_its_rows_are_years` runs the
  adapter over `tests/fixtures/record_sets_sample.json` — the platform's actual response —
  and asserts that **no ladder metric is filled**. That fixture has per-year rows only, and
  the honest reading of a per-year table is that it does not contain an IS figure.
- :func:`test_no_aggregate_is_ever_computed_from_the_per_year_rows` asserts that the mean,
  median, sum, min, max, first and last of those yearly Sharpes appear nowhere in the
  result. Each of those is a one-line change that would make the test above go green while
  reporting a number the platform never sent.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from core.contracts.dtos import RecordSetAvailability, SimulationPath, WeightVerdict
from core.evidence import packet_schema
from core.gates.contracts import Evidence, GateVerdict, Metrics
from core.gates.engine import evaluate_gates, gate_input_hash
from core.gates.errors import PreregRequired
from core.gates.not_evaluated import NotEvaluated
from core.runtime import metrics_adapter
from core.runtime.metrics_adapter import (
    ADAPTER_REASONS,
    CALLER_ONLY_METRICS,
    MEASURED_METRIC_FIELDS,
    YEARLY_STATS_ALIASES,
    YEARLY_STATS_CAVEAT,
    AdapterContractViolation,
    EvidenceMapping,
    MetricsMapping,
    evidence_from_packet,
    metrics_from_packet,
    trial_count_for,
)

from tests.fixtures import b8_packets

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "record_sets_sample.json"
LADDER_FIELDS = ("sharpe", "fitness", "turnover")


def _platform_table():
    """The real `yearly-stats` response, decoded by B7's own decoder.

    Going through `packet_schema.decode` rather than hand-copying the column names is the
    point: if the platform's fixture changes shape, this test module changes with it instead
    of asserting against a stale copy of it.
    """
    payload = json.loads(FIXTURE.read_text())["sets"]["yearly-stats"]["body"]
    return packet_schema.decode(payload, expected_name="yearly-stats")


def _fact(properties, rows):
    """The `facts["yearly_stats"]` shape `packet_builder._facts` writes: lists, not tuples."""
    return {"properties": list(properties), "rows": [list(row) for row in rows]}


def _packet(fact=None, **kwargs):
    """A real `EvidencePacket` carrying ``fact`` as its yearly-stats block.

    A real one, from B8's own fixture module, rather than a stand-in with the right
    attribute names — the type enforces the I8 relation between `simulation_path` and
    `promotion_eligible`, and a mock would let this module's tests drift away from it.
    """
    facts = {"child_status": "COMPLETE"}
    if fact is not None:
        facts["yearly_stats"] = fact
    kwargs.setdefault("refs", b8_packets.refs_with())
    return b8_packets.packet(packet_id="packet-adapter", facts=facts, **kwargs)


def _platform_packet(extra_rows=(), **kwargs):
    table = _platform_table()
    rows = [list(row) for row in table.rows] + [list(row) for row in extra_rows]
    return _packet(_fact(table.properties, rows), **kwargs)


#: A whole-period row for the platform's eleven columns. `sharpe` and `fitness` are the last
#: two and `turnover` is the sixth; the values differ from every yearly row on purpose, so a
#: test that reads one cannot be satisfied by accidentally reading the other.
SUMMARY_VALUES = ["All", 244000.0, 20000000.0, 1490, 1480, 0.325, 0.122, -0.111, 0.0018, 1.87, 1.02]
SUMMARY_SHARPE = 1.87
SUMMARY_FITNESS = 1.02
SUMMARY_TURNOVER = 0.325


# ---------------------------------------------------------------------------
# The declared table, and the fact that it is declared.
# ---------------------------------------------------------------------------


def test_the_alias_table_is_three_entries_and_every_one_names_a_real_metrics_field():
    """A fuzzy match is the failure mode this table exists to prevent.

    `difflib.get_close_matches("returns", METRIC_FIELDS)` returns `rank_sharpe_2y` at a
    respectable ratio. That would be a fabricated measurement that type-checks, passes
    review, and changes a gate verdict — so the mapping is a literal, and this test pins its
    size so a later "helpful" addition has to be argued for rather than slipped in.
    """
    assert len(YEARLY_STATS_ALIASES) == 3
    assert set(YEARLY_STATS_ALIASES) == {"sharpe", "fitness", "turnover"}
    for column, field in YEARLY_STATS_ALIASES.items():
        assert field in MEASURED_METRIC_FIELDS
        assert column == field, "an alias that renames is a claim; these three do not rename"


def test_the_measured_field_list_is_read_off_the_dataclass_not_typed_out():
    """The mechanism that makes a future `Metrics` field visible instead of forgotten."""
    from dataclasses import fields

    expected = tuple(entry.name for entry in fields(Metrics) if entry.default is None)
    assert MEASURED_METRIC_FIELDS == expected
    assert len(MEASURED_METRIC_FIELDS) == 11
    # Configuration, not measurement — `Metrics` says so, and it defaults to `False`, so it
    # has no `NOT_EVALUATED` state and must not be in the accounting set.
    assert "universe_illiquid" not in MEASURED_METRIC_FIELDS


def test_every_measured_field_is_either_aliased_or_declared_caller_only():
    """No measurement is unaccounted for at rest, which is what makes the partition provable."""
    covered = set(YEARLY_STATS_ALIASES.values()) | set(CALLER_ONLY_METRICS)
    assert covered == set(MEASURED_METRIC_FIELDS)
    assert not set(YEARLY_STATS_ALIASES.values()) & set(CALLER_ONLY_METRICS)


def test_long_and_short_count_do_not_become_weight_concentrated():
    """The one derivation a reader will be tempted by, and why it is absent.

    The platform sends `longCount` and `shortCount`. `Metrics.weight_concentrated` asks
    whether weight is concentrated in too few instruments. Turning two counts into that bool
    needs a threshold, no document in this repository states one, and a threshold invented in
    an adapter is policy wearing an adapter's clothes — so the columns are reported as
    unmapped and the field stays `NOT_EVALUATED`.
    """
    assert "longCount" not in YEARLY_STATS_ALIASES
    assert "shortCount" not in YEARLY_STATS_ALIASES
    assert "weight_concentrated" in CALLER_ONLY_METRICS

    mapping = metrics_from_packet(_platform_packet([SUMMARY_VALUES]))
    assert mapping.metrics.weight_concentrated is None
    assert mapping.not_evaluated["weight_concentrated"] == "NOT_IN_PACKET"
    assert {"longCount", "shortCount"} <= set(mapping.unmapped)


def test_every_reason_code_the_adapter_can_emit_is_declared():
    """`ADAPTER_REASONS` is closed for the same reason `STOP_REASONS` is.

    "It is `NOT_EVALUATED`" is not something a controller can act on. `NO_YEARLY_STATS` means
    fetch the record set; `NO_SUMMARY_ROW` means the figures have to come from somewhere else
    entirely; `CELL_NOT_NUMERIC` means the platform sent a null and retrying might help.
    Seven codes, seven next steps.
    """
    assert len(set(ADAPTER_REASONS)) == len(ADAPTER_REASONS) == 7
    assert all(code == code.upper() for code in ADAPTER_REASONS)


# ---------------------------------------------------------------------------
# The refusals. Most of this module.
# ---------------------------------------------------------------------------


def test_the_real_platform_fixture_yields_nothing_because_its_rows_are_years():
    """The decisive test, run against the platform's actual response.

    `tests/fixtures/record_sets_sample.json` is the real `yearly-stats` body, and it has two
    rows: 2019 and 2020. `Metrics.sharpe` is *one* number covering the whole in-sample
    period. There is no whole-period row in that response, so the honest result is that the
    ladder metrics are `NOT_EVALUATED` with the reason `NO_SUMMARY_ROW` — and the seven
    non-metric columns are named rather than reached for.

    This is the test that will be uncomfortable later, because it says the adapter's happy
    path does not fire on the one real response in the repository. That discomfort is the
    finding: either the platform sends a whole-period row this fixture omits, or the IS
    figures have to come from `read_alpha`'s `is` block. Both are answers a human supplies.
    Filling the gap with an average would erase the question.
    """
    mapping = metrics_from_packet(_platform_packet())

    assert mapping.metrics == Metrics()  # every field at its `NOT_EVALUATED` default
    assert {field: mapping.not_evaluated[field] for field in LADDER_FIELDS} == {
        "sharpe": "NO_SUMMARY_ROW",
        "fitness": "NO_SUMMARY_ROW",
        "turnover": "NO_SUMMARY_ROW",
    }
    assert mapping.summary_row_label is None
    assert mapping.evaluated_count == 0
    assert mapping.accounted is True
    assert mapping.unmapped == (
        "bookSize", "drawdown", "longCount", "margin", "pnl", "returns", "shortCount",
    )


def test_no_aggregate_is_ever_computed_from_the_per_year_rows():
    """Seven one-line "fixes" that would each report a number the platform never sent.

    The mean of yearly Sharpes is not the IS Sharpe: different windows, different
    denominators, and a Sharpe is not linear in its inputs. Nor is the last year's figure,
    which is a Sharpe over one year wearing the label of a Sharpe over five. This test names
    all seven candidates explicitly so that a change producing any of them fails here with a
    message that says which one it produced.
    """
    table = _platform_table()
    sharpes = [row[table.properties.index("sharpe")] for row in table.rows]
    assert sharpes == [1.42, 0.91]  # the fixture, pinned

    forbidden = {
        "mean": sum(sharpes) / len(sharpes),
        "sum": sum(sharpes),
        "min": min(sharpes),
        "max": max(sharpes),
        "first": sharpes[0],
        "last": sharpes[-1],
        "median": sorted(sharpes)[len(sharpes) // 2],
    }
    mapping = metrics_from_packet(_platform_packet())
    for name, value in forbidden.items():
        assert mapping.metrics.sharpe != value, f"the adapter computed the {name} of the yearly rows"
    assert mapping.metrics.sharpe is None


def test_a_packet_with_no_yearly_stats_fact_says_so_rather_than_guessing():
    mapping = metrics_from_packet(_packet())
    assert {field: mapping.not_evaluated[field] for field in LADDER_FIELDS} == {
        "sharpe": "NO_YEARLY_STATS",
        "fitness": "NO_YEARLY_STATS",
        "turnover": "NO_YEARLY_STATS",
    }
    # No set, so no caveat about the set's column names either.
    assert mapping.unverified == ()
    assert mapping.unmapped == ()
    assert mapping.accounted is True


@pytest.mark.parametrize(
    "fact",
    [
        pytest.param("not-a-mapping", id="fact-is-a-string"),
        pytest.param({"rows": []}, id="no-properties"),
        pytest.param({"properties": ["year"]}, id="no-rows"),
        pytest.param({"properties": [], "rows": []}, id="empty-schema"),
        pytest.param({"properties": [{"name": "year"}], "rows": []}, id="properties-are-objects"),
        pytest.param({"properties": ["year", "year"], "rows": []}, id="duplicate-column"),
        pytest.param({"properties": ["year", "sharpe"], "rows": [["All"]]}, id="ragged-row"),
        pytest.param({"properties": ["year", "sharpe"], "rows": ["All"]}, id="row-is-a-string"),
    ],
)
def test_a_malformed_fact_is_a_reason_code_and_never_an_exception(fact):
    """The platform is allowed to send anything; the adapter is not allowed to crash on it.

    A raise here would take down whatever was draining the queue. A reason code lets the
    controller record the packet as unreadable and carry on with the next one — and
    `YEARLY_STATS_MALFORMED` is distinguishable from `NO_YEARLY_STATS`, because "the response
    changed shape" and "we never fetched it" call for different work.

    ``properties-are-objects`` is in this list because it is the plausible mistake: the
    platform's own schema *does* send property objects with `name`/`title`/`type`, and
    `packet_schema.decode` flattens them to names before the packet stores them. A future
    caller that skips the decoder and stores the raw schema gets a refusal, not a silent
    misread of column zero.
    """
    mapping = metrics_from_packet(_packet(fact))
    for field in LADDER_FIELDS:
        assert mapping.not_evaluated[field] == "YEARLY_STATS_MALFORMED"
    assert mapping.metrics.sharpe is None
    # The set is present, so B7's caveat about its column names still applies.
    assert mapping.unverified == (YEARLY_STATS_CAVEAT,)


def test_an_empty_row_list_is_no_summary_row_not_a_malformed_response():
    """A schema with no records is a well-formed empty answer, and those differ."""
    mapping = metrics_from_packet(_packet(_fact(["year", "sharpe"], [])))
    assert mapping.not_evaluated["sharpe"] == "NO_SUMMARY_ROW"


def test_a_table_without_a_year_column_cannot_identify_a_whole_period_row():
    """Without `year` there is nothing to distinguish a total from a slice.

    Reading the single row of a one-row table would be tempting and wrong: nothing says that
    row spans the whole period. The next step is the same as for a per-year-only table —
    get the figures elsewhere — so it shares the reason code.
    """
    mapping = metrics_from_packet(_packet(_fact(["sharpe", "fitness"], [[1.9, 1.1]])))
    assert mapping.not_evaluated["sharpe"] == "NO_SUMMARY_ROW"
    assert mapping.metrics.sharpe is None


# ---------------------------------------------------------------------------
# Identifying the whole-period row structurally, not by label.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "cell, label",
    [
        pytest.param("All", "All", id="All"),
        pytest.param("Total", "Total", id="Total"),
        pytest.param("ALL", "ALL", id="ALL-shouting"),
        pytest.param("2019-2020", "2019-2020", id="a-range"),
        pytest.param("", "(blank)", id="empty-string"),
        pytest.param(None, "(blank)", id="null"),
        pytest.param("  ", "(blank)", id="whitespace"),
    ],
)
def test_a_whole_period_row_is_found_by_its_year_cell_not_by_a_guessed_label(cell, label):
    """The reason this works without knowing the platform's vocabulary.

    `year` is typed `integer` in the platform's own schema and holds years. A row whose
    `year` cell is *not* a year is therefore, by construction, the row that spans all of
    them — whatever word the platform chose to put there. A label allow-list would have to
    guess between `All`, `ALL`, `Total`, `TOTAL` and a blank, and would silently miss the
    sixth spelling.
    """
    row = list(SUMMARY_VALUES)
    row[0] = cell
    mapping = metrics_from_packet(_platform_packet([row]))

    assert mapping.summary_row_label == label
    assert mapping.metrics.sharpe == SUMMARY_SHARPE
    assert mapping.metrics.fitness == SUMMARY_FITNESS
    assert mapping.metrics.turnover == SUMMARY_TURNOVER
    assert mapping.sources["sharpe"] == f"yearly-stats:{label}"
    assert mapping.evaluated_count == 3


@pytest.mark.parametrize(
    "cell", [2019, "2019", 2019.0, " 2021 ", "-1"], ids=["int", "str", "float", "padded", "negative"]
)
def test_a_year_in_any_serialisation_is_still_a_year(cell):
    """`2019.0` is the trap.

    A plain `int(str(cell))` raises on `"2019.0"`, so a platform that serialises the column
    as a double would have every one of its per-year rows misread as a whole-period row — and
    with several of them, `AMBIGUOUS_SUMMARY_ROW` would hide it. The float round-trip is what
    makes the identification robust to serialisation rather than to one encoder's habits.
    """
    row = list(SUMMARY_VALUES)
    row[0] = cell
    mapping = metrics_from_packet(_packet(_fact(_platform_table().properties, [row])))
    assert mapping.not_evaluated["sharpe"] == "NO_SUMMARY_ROW"
    assert mapping.summary_row_label is None


def test_a_bool_in_the_year_column_is_not_the_year_one():
    """`int(True) == 1`, and a `1` in a year column is malformed data, not the year 1.

    Python's bool/int conformance is the same trap `ChildResult.quota_cost` guards against.
    Here the consequence of getting it wrong is mild — the row is treated as a summary — but
    it is treated as a summary *for the right reason*, which is that `True` is not a year.
    """
    row = list(SUMMARY_VALUES)
    row[0] = True
    mapping = metrics_from_packet(_platform_packet([row]))
    assert mapping.summary_row_label == "True"
    assert mapping.metrics.sharpe == SUMMARY_SHARPE


def test_two_non_year_rows_are_ambiguous_and_neither_is_chosen():
    """Picking the first would be picking a measurement by position.

    If a response somehow carries both an `All` and a `Total` row, this adapter does not know
    which the platform means and says so. `AMBIGUOUS_SUMMARY_ROW` is a distinct code because
    the next step is distinct: a human reads the response.
    """
    first = list(SUMMARY_VALUES)
    second = list(SUMMARY_VALUES)
    second[0] = "Total"
    second[9] = 99.0
    mapping = metrics_from_packet(_platform_packet([first, second]))

    for field in LADDER_FIELDS:
        assert mapping.not_evaluated[field] == "AMBIGUOUS_SUMMARY_ROW"
    assert mapping.metrics.sharpe is None
    assert mapping.summary_row_label is None


# ---------------------------------------------------------------------------
# Reading one cell.
# ---------------------------------------------------------------------------


def test_an_absent_column_and_an_unreadable_cell_have_different_reasons():
    """"The platform stopped sending this" is not "the platform sent a null"."""
    mapping = metrics_from_packet(
        _packet(_fact(["year", "sharpe", "fitness"], [["All", None, 1.02]]))
    )
    assert mapping.not_evaluated["sharpe"] == "CELL_NOT_NUMERIC"
    assert mapping.not_evaluated["turnover"] == "COLUMN_ABSENT"
    assert mapping.metrics.fitness == 1.02  # the readable neighbour is still read
    assert mapping.sources["fitness"] == "yearly-stats:All"


@pytest.mark.parametrize(
    "cell",
    [None, "", "  ", "n/a", "1,234", "NULL", "1.9e", [], {}, ["1.9"]],
    ids=[
        "null", "empty", "spaces", "n/a", "thousands-separator", "NULL-word",
        "truncated-exponent", "list", "dict", "list-of-one-number",
    ],
)
def test_a_cell_that_is_not_a_number_is_not_made_into_one(cell):
    """No locale parsing, no coercion, no unwrapping, no zero.

    ``"1,234"`` is the interesting one: a thousands separator is a plausible thing for a
    platform to emit and a plausible thing for a reader to strip. Stripping it is a guess
    about the locale, and a wrong guess turns 1.234 into 1234. ``["1.9"]`` is the other —
    a single-element list is *almost* a number, and unwrapping it is the kind of tolerance
    that works until the list has two elements.
    """
    mapping = metrics_from_packet(_packet(_fact(["year", "sharpe"], [["All", cell]])))
    assert mapping.metrics.sharpe is None
    assert mapping.not_evaluated["sharpe"] == "CELL_NOT_NUMERIC"


@pytest.mark.parametrize("cell", [float("nan"), float("inf"), float("-inf"), "nan", "Infinity"])
def test_a_non_finite_cell_is_refused_because_nan_passes_every_threshold(cell):
    """The subtlest failure this adapter can prevent.

    `float("nan")` parses cleanly, so a naive reader stores it. Then every comparison against
    it is `False`: `nan < 0.5` is `False` and `nan > 0.5` is `False`, so a gate looking for a
    minimum reports no violation and a gate looking for a maximum reports no violation. The
    chain reads green while measuring nothing — the exact failure the repository's
    third-state machinery exists to make impossible.
    """
    mapping = metrics_from_packet(_packet(_fact(["year", "sharpe"], [["All", cell]])))
    assert mapping.metrics.sharpe is None
    assert mapping.not_evaluated["sharpe"] == "CELL_NOT_NUMERIC"


def test_a_boolean_cell_is_not_a_measurement():
    """`float(True)` is `1.0`, and a Sharpe of exactly 1.0 from a `True` is a fabrication."""
    mapping = metrics_from_packet(_packet(_fact(["year", "sharpe"], [["All", True]])))
    assert mapping.metrics.sharpe is None
    assert mapping.not_evaluated["sharpe"] == "CELL_NOT_NUMERIC"


def test_an_integer_cell_becomes_a_float_because_metrics_says_float():
    mapping = metrics_from_packet(_packet(_fact(["year", "sharpe"], [["All", 2]])))
    assert mapping.metrics.sharpe == 2.0
    assert isinstance(mapping.metrics.sharpe, float)


def test_the_adapter_does_not_read_a_fact_key_no_real_packet_carries():
    """`complete_packet()` puts a bare `facts["sharpe"]` in; `packet_builder` never does.

    Reading it would make the adapter fit the fixture rather than the platform.
    `packet_builder._facts` writes `child_status`, `row_counts`, `platform_message`, the
    correlation-basis block, `yearly_stats` and `coverage_final_count` — no top-level metric —
    and `packet_builder.py:358` already warns that `extra_facts` is the one route by which a
    caller can put anything it likes in there. A caller with an IS Sharpe passes it through
    ``caller_metrics``, where it arrives with the provenance ``caller`` instead of borrowing
    the platform's.
    """
    packet = b8_packets.complete_packet()
    assert packet.facts["sharpe"] == 2.41  # the fixture really does carry it

    mapping = metrics_from_packet(packet)
    assert mapping.metrics.sharpe is None
    assert mapping.not_evaluated["sharpe"] == "NO_YEARLY_STATS"
    assert "sharpe" not in mapping.sources


# ---------------------------------------------------------------------------
# What the caller supplies, and what happens when it disagrees.
# ---------------------------------------------------------------------------


def test_the_eight_caller_only_metrics_say_not_in_packet_rather_than_nothing():
    """A named absence is actionable; a bare `None` is not.

    Each of these eight has a real source somewhere — B8's `compute_subuniverse`, B6's
    correlation work, the platform's own OS checks read through `read_alpha` — and none of
    those sources is a packet. `NOT_IN_PACKET` is the code that says "stop waiting for the
    packet to grow this field".
    """
    mapping = metrics_from_packet(_platform_packet([SUMMARY_VALUES]))
    for field in CALLER_ONLY_METRICS:
        assert mapping.not_evaluated[field] == "NOT_IN_PACKET"
        assert getattr(mapping.metrics, field) is None


def test_a_caller_metric_fills_a_field_and_records_where_it_came_from():
    mapping = metrics_from_packet(
        _platform_packet([SUMMARY_VALUES]),
        caller_metrics={"correlation": 0.31, "weight_concentrated": False, "max_weight": 0.08},
    )
    assert mapping.metrics.correlation == 0.31
    assert mapping.metrics.weight_concentrated is False
    assert mapping.metrics.max_weight == 0.08
    assert mapping.sources["correlation"] == "caller"
    assert "correlation" not in mapping.not_evaluated
    # And the packet's own three are still the packet's, with the row they came from named.
    assert mapping.sources["sharpe"] == "yearly-stats:All"
    assert mapping.evaluated_count == 6


def test_a_caller_metric_of_false_is_a_measurement_not_an_absence():
    """`weight_concentrated=False` is "we measured, and it is not concentrated".

    A truthiness test in the merge would drop it and report `NOT_EVALUATED`, which is a
    different claim — and the one a gate would treat as an unrun check rather than a pass.
    """
    mapping = metrics_from_packet(_packet(), caller_metrics={"weight_concentrated": False})
    assert mapping.metrics.weight_concentrated is False
    assert mapping.sources["weight_concentrated"] == "caller"
    assert "weight_concentrated" not in mapping.not_evaluated


def test_a_caller_metric_of_zero_is_a_measurement_not_an_absence():
    mapping = metrics_from_packet(_packet(), caller_metrics={"correlation": 0.0})
    assert mapping.metrics.correlation == 0.0
    assert mapping.sources["correlation"] == "caller"


def test_a_caller_metric_of_none_leaves_the_field_not_evaluated():
    """Passing `None` explicitly is "I have nothing", which is what the field already says."""
    mapping = metrics_from_packet(_packet(), caller_metrics={"correlation": None})
    assert mapping.metrics.correlation is None
    assert mapping.not_evaluated["correlation"] == "NOT_IN_PACKET"
    assert "correlation" not in mapping.sources


def test_a_caller_key_that_names_no_metrics_field_raises_rather_than_being_dropped():
    """A dropped key is a measurement the caller believes it supplied and the gate never saw.

    Silently ignoring ``{"sharp": 1.4}`` is the worst of the three options: the caller reads
    its own code and sees a Sharpe being passed, the gate reads `NOT_EVALUATED`, and nothing
    anywhere records the disagreement.
    """
    with pytest.raises(AdapterContractViolation, match="sharp"):
        metrics_from_packet(_packet(), caller_metrics={"sharp": 1.4})


def test_disagreement_between_the_caller_and_the_platform_is_recorded_never_averaged():
    """Both figures exist, the caller's wins, and the conflict is on the record.

    Averaging them would produce a number neither source reported. Preferring the packet
    silently would discard a figure the caller can attribute. So: the caller's value is used,
    because it is the one with a stated provenance, and the field is named in `conflicts` so a
    council or a human can see that two sources disagreed about the same quantity.
    """
    mapping = metrics_from_packet(
        _platform_packet([SUMMARY_VALUES]), caller_metrics={"sharpe": 1.90}
    )
    assert mapping.metrics.sharpe == 1.90
    assert mapping.sources["sharpe"] == "caller"
    assert mapping.conflicts == ("sharpe",)
    average = (1.90 + SUMMARY_SHARPE) / 2
    assert mapping.metrics.sharpe != average


def test_agreement_is_not_a_conflict():
    mapping = metrics_from_packet(
        _platform_packet([SUMMARY_VALUES]), caller_metrics={"sharpe": SUMMARY_SHARPE}
    )
    assert mapping.conflicts == ()
    assert mapping.sources["sharpe"] == "caller"


def test_universe_illiquid_is_configuration_and_has_no_not_evaluated_state():
    """`Metrics` calls it "configuration rather than measurement", so it is always sourced."""
    mapping = metrics_from_packet(_packet(), universe_illiquid=True)
    assert mapping.metrics.universe_illiquid is True
    assert mapping.sources["universe_illiquid"] == "configuration"
    assert "universe_illiquid" not in mapping.not_evaluated

    via_caller = metrics_from_packet(_packet(), caller_metrics={"universe_illiquid": True})
    assert via_caller.metrics.universe_illiquid is True
    assert via_caller.sources["universe_illiquid"] == "configuration"


# ---------------------------------------------------------------------------
# The accounting invariant, and the mechanism that keeps it true tomorrow.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "kwargs, match",
    [
        pytest.param({"sources": {}, "not_evaluated": {}}, "unaccounted", id="nothing-accounted"),
        pytest.param(
            {"sources": {"sharpe": "caller"}, "not_evaluated": {"sharpe": "NOT_IN_PACKET"}},
            "both sourced and not evaluated",
            id="double-counted",
        ),
        pytest.param(
            {"sources": {"sharp": "caller"}, "not_evaluated": {}},
            "does not have",
            id="source-names-nothing",
        ),
        pytest.param(
            {"sources": {}, "not_evaluated": {"universe_illiquid": "NOT_IN_PACKET"}},
            "non-measurement",
            id="configuration-cannot-be-unevaluated",
        ),
        pytest.param(
            {"sources": {}, "not_evaluated": {field: "BECAUSE" for field in MEASURED_METRIC_FIELDS}},
            "undeclared reason",
            id="invented-reason-code",
        ),
    ],
)
def test_a_mapping_that_does_not_add_up_cannot_be_constructed(kwargs, match):
    """The invariant is enforced at construction, not asserted by a reviewer.

    A report whose fields do not partition has silently lost an observation, which is the
    failure the repository's gates exist to catch: a miscounting reporter reads green while
    measuring nothing. `PumpReport.accounted` makes the same guarantee about the queue's
    counters, and for the same reason.
    """
    with pytest.raises(AdapterContractViolation, match=match):
        MetricsMapping(metrics=Metrics(), **kwargs)


def test_the_accounting_holds_on_every_path_through_the_adapter():
    """One assertion, run over each distinct outcome the adapter can produce."""
    table = _platform_table()
    cases = {
        "no-fact": _packet(),
        "malformed": _packet({"properties": "nope"}),
        "per-year-only": _platform_packet(),
        "ambiguous": _platform_packet([SUMMARY_VALUES, [*SUMMARY_VALUES[:1], *SUMMARY_VALUES[1:]]]),
        "summary": _platform_packet([SUMMARY_VALUES]),
        "column-absent": _packet(_fact(["year", "sharpe"], [["All", 1.9]])),
        "cell-null": _packet(_fact(table.properties, [["All", *([None] * 10)]])),
    }
    for name, packet in cases.items():
        mapping = metrics_from_packet(packet, caller_metrics={"correlation": 0.2})
        assert mapping.accounted is True, name
        measured = set(MEASURED_METRIC_FIELDS)
        assert measured == (set(mapping.sources) & measured) | set(mapping.not_evaluated), name
        for field in MEASURED_METRIC_FIELDS:
            filled = getattr(mapping.metrics, field) is not None
            assert filled == (field in mapping.sources), f"{name}:{field}"


def test_a_field_added_to_metrics_tomorrow_arrives_as_not_in_packet(monkeypatch):
    """The reason the field list is derived from the dataclass instead of typed out.

    Simulating the future by widening the derived list: a twelfth measurement nobody taught
    this adapter about must show up in a report as `NOT_IN_PACKET`, not vanish. The
    alternative — a hand-written list — fails silently, because the new field simply is not in
    it and nothing anywhere notices.
    """
    future = (*MEASURED_METRIC_FIELDS, "sortino")
    monkeypatch.setattr(metrics_adapter, "MEASURED_METRIC_FIELDS", future)
    monkeypatch.setattr(
        metrics_adapter, "_ALL_METRIC_FIELDS", metrics_adapter._ALL_METRIC_FIELDS | {"sortino"}
    )
    mapping = metrics_from_packet(_platform_packet([SUMMARY_VALUES]))
    assert mapping.not_evaluated["sortino"] == "NOT_IN_PACKET"
    assert mapping.accounted is True


def test_the_report_serialises_to_json_because_it_ends_up_in_one():
    mapping = metrics_from_packet(
        _platform_packet([SUMMARY_VALUES]), caller_metrics={"sharpe": 1.9, "correlation": 0.3}
    )
    payload = mapping.to_dict()
    assert set(payload) == {
        "metrics", "sources", "not_evaluated", "unmapped", "conflicts",
        "summary_row_label", "unverified", "evaluated_count",
    }
    round_tripped = json.loads(json.dumps(payload))
    assert round_tripped["conflicts"] == ["sharpe"]
    assert round_tripped["metrics"]["superuniverse_sharpe"] is None
    assert round_tripped["sources"] == dict(sorted(payload["sources"].items()))


def test_the_adapter_reaches_nothing_it_is_not_given():
    """Pure by inspection: no clock, no network, no provider, no randomness, no model.

    An adapter that read a clock would make `gate_input_hash` unstable across runs; one that
    reached the network would make a gate evaluation depend on whether the platform was up
    when the verdict was rendered rather than when the evidence was collected.
    `trial_count_for` is the single exception and takes its store as an argument.
    """
    import ast

    source = Path(metrics_adapter.__file__).read_text()
    absolute: set[str] = set()
    relative: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            absolute.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            target = node.module or ""
            (relative if node.level else absolute).add(target)
    assert absolute == {"__future__", "dataclasses", "typing"}, absolute
    # The only things it reaches inside the package are two contract modules — types, not
    # behaviour. No store, no gateway, no `model_chain`, no `provider_config`.
    assert relative == {"contracts.dtos", "gates.contracts"}, relative


# ---------------------------------------------------------------------------
# `Evidence`: four fields off the packet, the rest from the caller who knows them.
# ---------------------------------------------------------------------------


def test_evidence_reads_the_four_things_the_packet_actually_knows():
    """Its own hash, its prereg id, which record sets arrived, and whether the platform ran it.

    Not the region, not the universe, not B5's deflated Sharpe — those are other parts'
    outputs. An adapter that filled them from a default would be answering questions nobody
    asked it, in a field a gate then treats as measured.
    """
    packet = b8_packets.complete_packet()
    mapped = evidence_from_packet(packet, candidate_id="CAND-1", preregistration_frozen=True)

    assert isinstance(mapped, EvidenceMapping)
    assert mapped.evidence.candidate_id == "CAND-1"
    assert mapped.evidence.packet_hash == packet.packet_hash
    assert mapped.evidence.preregistration_id == b8_packets.PREREG_ID
    assert mapped.evidence.local_only is False  # REMOTE_API and promotion_eligible
    assert mapped.local_only_reason is None
    assert len(mapped.evidence.available_record_sets) == len(packet.record_sets)

    # Everything the packet cannot know stays unset rather than defaulted.
    assert mapped.evidence.region is None
    assert mapped.evidence.delay is None
    assert mapped.evidence.universe is None
    assert mapped.evidence.deflated_sharpe is None
    assert mapped.evidence.probability_of_backtest_overfitting is None
    assert mapped.evidence.syntax_valid is None
    assert mapped.evidence.hard_rule_violations == ()


def test_only_available_record_sets_are_claimed_as_available():
    """`partial_packet` has `MISSING`, `NOT_FETCHED` and `UNKNOWN` refs, and none is available."""
    packet = b8_packets.partial_packet()
    mapped = evidence_from_packet(packet, candidate_id="CAND-2", preregistration_frozen=True)

    claimed = set(mapped.evidence.available_record_sets)
    for ref in packet.record_sets:
        available = ref.availability is RecordSetAvailability.AVAILABLE
        assert (ref.name in claimed) is available, ref.name
    assert "coverage" not in claimed  # the platform said MISSING


def test_the_mapping_keeps_missing_and_not_fetched_apart_after_evidence_flattens_them():
    """F-21 survives the narrowing.

    `Evidence.available_record_sets` is a list of what arrived, so both "the platform says
    there is none" and "we never asked" become absence inside it. Those two call for different
    next steps — one is a finding, the other is a fetch — so the distinction is kept on the
    mapping beside the evidence rather than lost at the seam.
    """
    mapped = evidence_from_packet(
        b8_packets.partial_packet(), candidate_id="CAND-3", preregistration_frozen=True
    )
    availability = mapped.record_set_availability
    assert availability["coverage"] == "MISSING"
    assert availability["average-size-by-sector"] == "NOT_FETCHED"
    assert availability["sharpe-by-sector"] == "UNKNOWN"
    assert set(availability) == {ref.name for ref in b8_packets.partial_packet().record_sets}


def test_i8_a_local_packet_is_marked_local_only_and_the_reason_is_recorded():
    """BrainLabs evidence may never promote, and `_g4` is the gate that would promote it."""
    packet = b8_packets.local_only_packet()
    assert packet.simulation_path is SimulationPath.BRAINLABS_LOCAL

    mapped = evidence_from_packet(packet, candidate_id="CAND-4", preregistration_frozen=True)
    assert mapped.evidence.local_only is True
    assert mapped.local_only_reason == "simulation_path=BRAINLABS_LOCAL"


def test_a_platform_run_whose_outcome_was_never_read_is_also_refused_and_says_why():
    """The second way `local_only` becomes true, which the gate's wording does not cover.

    `partial_packet` is `REMOTE_API` with `promotion_eligible=False` — a platform run B7 could
    not confirm. The effect is I8's: this evidence may not clear a submission gate. But the
    gate's reason text says "local (BrainLabs) evidence", which would be the wrong story, so
    the real reason is recorded on the mapping.
    """
    packet = b8_packets.partial_packet()
    assert packet.simulation_path is SimulationPath.REMOTE_API
    assert packet.promotion_eligible is False

    mapped = evidence_from_packet(packet, candidate_id="CAND-5", preregistration_frozen=True)
    assert mapped.evidence.local_only is True
    assert mapped.local_only_reason == "promotion_eligible=False"


def test_b7s_coverage_verdict_is_carried_and_never_becomes_b6s_coverage_unknown():
    """Two different questions, and `Evidence` has a field for only one of them.

    B7's `derived["coverage"]["state"]` answers "did the platform's `coverage` record set
    arrive and parse". `Evidence.coverage_unknown` is documented as B6's `COVERAGE_UNKNOWN` —
    "do we know how many instruments the field covers" — and `_g3` turns a true value into a
    `NOT_EVALUATED` citing *field coverage*. Filling one from the other would file an answer
    under the wrong question and cite a check nobody ran.
    """
    packet = b8_packets.partial_packet()
    assert packet.derived["coverage"]["state"] == "COVERAGE_UNKNOWN"

    mapped = evidence_from_packet(packet, candidate_id="CAND-6", preregistration_frozen=True)
    assert mapped.packet_coverage_state == "COVERAGE_UNKNOWN"
    assert mapped.evidence.coverage_unknown is False  # B6 has not spoken

    told = evidence_from_packet(
        packet, candidate_id="CAND-6", preregistration_frozen=True, coverage_unknown=True
    )
    assert told.evidence.coverage_unknown is True


def test_a_packet_with_no_coverage_block_reports_none_not_a_verdict():
    mapped = evidence_from_packet(
        _packet(), candidate_id="CAND-7", preregistration_frozen=True
    )
    assert mapped.packet_coverage_state is None


# ---------------------------------------------------------------------------
# Warnings, and the hash they end up inside.
# ---------------------------------------------------------------------------


def test_the_packets_own_missing_evidence_survives_into_the_gates_warnings():
    """Prefixed, so a reader can tell B7's finding from the caller's own note."""
    packet = b8_packets.all_missing_packet()
    mapped = evidence_from_packet(
        packet, candidate_id="CAND-8", preregistration_frozen=True, warnings=("caller-note",)
    )
    warnings = mapped.evidence.warnings
    assert warnings[0] == "caller-note"  # the caller's own, first and unprefixed
    for item in packet.missing_evidence:
        assert f"missing-evidence:{item}" in warnings


def test_a_metric_conflict_is_a_warning_the_gate_hash_can_see():
    mapped = evidence_from_packet(
        _platform_packet([SUMMARY_VALUES]),
        candidate_id="CAND-9",
        preregistration_frozen=True,
        caller_metrics={"sharpe": 1.90},
    )
    assert "metric-conflict:sharpe" in mapped.evidence.warnings
    assert YEARLY_STATS_CAVEAT in mapped.evidence.warnings


def test_a_repeated_caveat_is_recorded_once():
    """Two identical warnings read as two separate concerns."""
    mapped = evidence_from_packet(
        _platform_packet([SUMMARY_VALUES]),
        candidate_id="CAND-10",
        preregistration_frozen=True,
        warnings=(YEARLY_STATS_CAVEAT, YEARLY_STATS_CAVEAT, ""),
    )
    assert mapped.evidence.warnings.count(YEARLY_STATS_CAVEAT) == 1
    assert "" not in mapped.evidence.warnings


def test_evidence_collected_with_gaps_hashes_differently_from_evidence_without_them():
    """Why the warnings matter beyond being read.

    `gate_input_hash` digests the whole `Evidence`, so a verdict reached while three record
    sets were missing gets a different hash from the same verdict reached with all of them.
    Two identical `PASS`es that cited different evidence can therefore never be confused for
    each other later — which is the property that makes a stored verdict auditable at all.
    """
    complete = evidence_from_packet(
        b8_packets.complete_packet(), candidate_id="SAME", preregistration_frozen=True
    )
    gappy = evidence_from_packet(
        b8_packets.all_missing_packet(), candidate_id="SAME", preregistration_frozen=True
    )
    assert complete.evidence.metrics == gappy.evidence.metrics  # both measured nothing
    assert gate_input_hash(complete.evidence, 4) != gate_input_hash(gappy.evidence, 4)


def test_the_same_packet_maps_to_the_same_hash_every_time():
    """Determinism, which is what makes the adapter safe to sit under a recorded verdict."""
    packet = _platform_packet([SUMMARY_VALUES])
    hashes = {
        gate_input_hash(
            evidence_from_packet(
                packet, candidate_id="C", preregistration_frozen=True,
                caller_metrics={"correlation": 0.2},
            ).evidence,
            7,
        )
        for _ in range(3)
    }
    assert len(hashes) == 1


# ---------------------------------------------------------------------------
# The seam, proved end to end: a real packet reaching a real ladder verdict.
# ---------------------------------------------------------------------------


def test_the_chain_refuses_to_run_without_a_frozen_preregistration():
    """`preregistration_frozen` defaults to `False`, and that default is load-bearing.

    Defaulting it to `True` would let a chain run against an unfrozen preregistration on the
    strength of an adapter's optimism. N-16 is explicit that this is not a `NOT_EVALUATED`:
    with no frozen preregistration there is no recorded hypothesis for a verdict to be about.
    """
    mapped = evidence_from_packet(b8_packets.complete_packet(), candidate_id="CAND-11")
    assert mapped.evidence.preregistration_frozen is False
    with pytest.raises(PreregRequired):
        evaluate_gates("CAND-11", mapped.evidence, 4)


def test_a_real_packet_reaches_a_real_ladder_verdict_through_the_adapter():
    """The gap `B8_RESULTS.md` called "the first thing to build next", closed.

    Before this module, the only thing connecting a B7 packet to a B8 ladder evaluation was a
    hand-built `Evidence` in a fixture. This test starts from an `EvidencePacket` — B7's own
    type, hashing its own facts — and ends at `G4` with a grade, having passed through nothing
    but `evidence_from_packet`.

    The three ladder metrics come from the packet's whole-period row and the seven others from
    the caller, each with its provenance recorded, and the assertion that matters is the last
    one: every figure the ladder used is attributable to a named source.
    """
    packet = _platform_packet([SUMMARY_VALUES])
    mapped = evidence_from_packet(
        packet,
        candidate_id="CAND-12",
        preregistration_frozen=True,
        region="USA",
        delay=1,
        universe="TOP3000",
        syntax_valid=True,
        vector_reduction_present=True,
        deflated_sharpe=1.42,
        probability_of_backtest_overfitting=0.2,
        cross_region_consistent=True,
        fleet_correlation=0.31,
        crowding=0.1,
        caller_metrics={
            "max_weight": 0.05,
            "correlation": 0.28,
            "weight_concentrated": False,
            "subuniverse_sharpe": 1.3,
            "delay1_sharpe": 1.6,
            "rank_sharpe_2y": 1.1,
            "superuniverse_sharpe": 1.5,
        },
    )
    result = evaluate_gates("CAND-12", mapped.evidence, trial_count=4)

    assert [item.verdict for item in result.evaluations] == [GateVerdict.PASS] * 5
    assert result.blocked_at is None
    assert result.ladder.clears_at == "0.85"
    assert result.ladder.first_failure is None
    assert result.ladder.weight_band is WeightVerdict.PASS
    assert result.input_hash.startswith("sha256:")

    # And the figures it decided on are the packet's, not defaults that happened to clear.
    assert mapped.metrics.metrics.sharpe == SUMMARY_SHARPE
    assert mapped.metrics.sources["sharpe"] == "yearly-stats:All"
    assert mapped.metrics.not_evaluated == {"illiquid_after_cost_sharpe": "NOT_IN_PACKET"}


def test_the_same_adapter_output_yields_not_evaluated_when_the_packet_has_no_summary_row():
    """The other half of the proof: the chain runs, and honestly reports it measured nothing.

    Same call, same caller inputs, the real fixture's per-year-only rows — and `G1` comes back
    `NOT_EVALUATED` naming `metrics.sharpe` as the prerequisite. A `PASS` here would be the
    failure this whole module is built to prevent, and a crash would be almost as bad: the
    chain has to be able to say "I could not evaluate this" as a verdict.
    """
    mapped = evidence_from_packet(
        _platform_packet(),
        candidate_id="CAND-13",
        preregistration_frozen=True,
        syntax_valid=True,
        vector_reduction_present=True,
        caller_metrics={"max_weight": 0.05, "correlation": 0.28},
    )
    result = evaluate_gates("CAND-13", mapped.evidence, trial_count=4)

    verdicts = {item.gate.value: item.verdict for item in result.evaluations}
    assert verdicts["G0"] is GateVerdict.PASS
    assert isinstance(verdicts["G1"], NotEvaluated)
    assert verdicts["G1"].prerequisite == "metrics.sharpe"
    assert result.ladder.clears_at is None


def test_the_evidence_mapping_serialises_for_the_result_report():
    mapped = evidence_from_packet(
        _platform_packet([SUMMARY_VALUES]),
        candidate_id="CAND-14",
        preregistration_frozen=True,
        caller_metrics={"correlation": 0.2},
    )
    payload = json.loads(json.dumps(mapped.to_dict()))
    assert payload["candidate_id"] == "CAND-14"
    assert payload["local_only"] is False
    assert payload["metrics"]["summary_row_label"] == "All"
    assert "pnl" in payload["metrics"]["unmapped"]


# ---------------------------------------------------------------------------
# The trial count: B5's own number, read.
# ---------------------------------------------------------------------------


def _budget_gate(tmp_path):
    """A real `BudgetGate` with one registered family, because an unregistered one raises.

    `record_attempt` looks the family's program up and `KeyError`s when there is none — B5
    refusing to count an attempt against a budget nobody allocated. Registering it here keeps
    these tests measuring the adapter's read rather than B5's registration rules.
    """
    from core.governance.budget_reservation import BudgetGate

    gate = BudgetGate(tmp_path / "gov.db", program_trial_budget=50)
    gate.register_family("FAM-1", program_id="PROG-1", trial_budget=20)
    return gate


def test_the_trial_count_is_b5s_consumed_total_and_not_a_recount(tmp_path):
    """I3: every attempt counted, including the losers — by the ledger that counted them.

    `evaluate_gates` divides by this number twice, in the deflated Sharpe and in PBO. A
    recount here — counting packets, or candidates, or rows in some other table — would be a
    second answer to a question B5 already answers, and the two would drift apart on the first
    crash-and-resume.
    """
    gate = _budget_gate(tmp_path)
    assert trial_count_for(gate, "FAM-1") == 0

    for index in range(3):
        gate.record_attempt(
            "FAM-1",
            outcome="COMPLETE",
            simulation_path="REMOTE_API",
            config_hash=f"cfg-{index}",
        )
    assert trial_count_for(gate, "FAM-1") == 3
    assert trial_count_for(gate, "FAM-1") == gate.state("FAM-1").consumed


def test_an_unregistered_family_raises_rather_than_answering_zero(tmp_path):
    """B5 refuses the question, and the adapter passes the refusal on.

    `BudgetGate.state` raises `KeyError` for a family nobody allocated a budget to, and that
    is the right answer: "how many trials has this family used" is unanswerable, not zero. A
    `0` would be the most permissive denominator available at exactly the moment the system
    could not identify the family — so there is no `except KeyError: return 0` here.
    """
    gate = _budget_gate(tmp_path)
    with pytest.raises(KeyError):
        trial_count_for(gate, "FAM-UNREGISTERED")


def test_a_cache_hit_is_recorded_without_inflating_the_denominator(tmp_path):
    """`record_attempt` writes ``consumed = outcome != "CACHE_HIT"``, and that is correct.

    Re-reading a stored result is not a fresh look at the data, so it must not tighten the
    multiple-comparison correction. It is still *recorded* as an attempt — I3 counts it — which
    is why the ledger and the denominator are two different reads of the same table.
    """
    gate = _budget_gate(tmp_path)
    gate.record_attempt("FAM-1", outcome="COMPLETE", simulation_path="REMOTE_API")
    gate.record_attempt("FAM-1", outcome="CACHE_HIT", simulation_path="REMOTE_API")
    assert trial_count_for(gate, "FAM-1") == 1


def test_a_replayed_attempt_key_does_not_consume_a_second_trial(tmp_path):
    """The crash-resume path, which is why the count is read rather than recomputed.

    A controller killed after `record_attempt` and restarted replays the same `attempt_key`.
    B5 returns the original row. If the adapter recounted attempts from anywhere else, the
    replay would show up as a second trial and every deflated Sharpe after it would be wrong.
    """
    gate = _budget_gate(tmp_path)
    for _ in range(4):
        gate.record_attempt(
            "FAM-1",
            outcome="COMPLETE",
            simulation_path="REMOTE_API",
            attempt_key="the-same-attempt",
        )
    assert trial_count_for(gate, "FAM-1") == 1


def test_an_unreadable_ledger_raises_rather_than_reporting_no_trials(tmp_path):
    """A zero here says "we tried nothing", which turns the correction off entirely.

    That is the one substitution this function must never make: a swallowed exception would
    hand `evaluate_gates` the most permissive denominator available at exactly the moment the
    system had lost track of what it had tried.
    """
    class Broken:
        def state(self, family_id):
            raise RuntimeError("the ledger is unreachable")

    with pytest.raises(RuntimeError):
        trial_count_for(Broken(), "FAM-1")
