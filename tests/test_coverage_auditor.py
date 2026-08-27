"""`B6.md` §16 tests 18–20 and `B6_EXPANDED.md` §32 tests 72–74 — the coverage gate.

Two quantities share the word "coverage" and this file keeps them apart: a **fraction** of
the universe (stage 4's gate) and a per-period **instrument count** (`7.md:732`'s
<60%-of-final-stock-count rule). The documented population figure (6,004 fields below 0.5)
is asserted as a proportion, never as an equality — N-23.

Note what is *not* asserted anywhere below: a default threshold. Stage 4 takes its
threshold from a frozen B5 preregistration or applies no gate at all, so a test that
supplied 0.5 as "the" coverage bar would be inventing the very number §9.2 forbids.
"""
from __future__ import annotations

import pytest

from core.fields.catalogue import record_from_mapping
from core.fields.contracts import FieldScope
from core.fields.coverage_auditor import (
    CITATION,
    COVERAGE_REMEDIES,
    INITIAL_PERIOD_FRACTION,
    below_threshold,
    coverage_verdict,
    initial_period_advice,
    remedies,
)
from core.fields.filters import stage4_coverage
from core.fields.reason_codes import ReasonCode

SCOPE = FieldScope("EQUITY", "USA", 1, "TOP3000")


def rec(field_id: str, coverage=0.9, **row):
    base = {"id": field_id, "description": "plain data", "dataset": "returns",
            "category": "Fundamental", "type": "MATRIX", "coverage": coverage}
    base.update(row)
    return record_from_mapping(base, scope=SCOPE, source="LIVE_API", snapshot_id="s")


# --------------------------------------------------------------------------------------
# 18 · fields under the threshold are flagged LOW_COVERAGE
# --------------------------------------------------------------------------------------

def test_18_fields_below_the_threshold_are_rejected_as_low_coverage():
    low = tuple(rec(f"low{i}", coverage=0.2) for i in range(7))
    high = tuple(rec(f"high{i}", coverage=0.8) for i in range(93))
    output = stage4_coverage(low + high, threshold=0.5)

    assert {reject.field_id for reject in output.rejections} == {f"low{i}" for i in range(7)}
    assert {reject.reason_code for reject in output.rejections} == {ReasonCode.LOW_COVERAGE}
    assert all(reject.stage == 4 for reject in output.rejections)
    assert len(output.survivors) == 93
    # N-23: the documented 6,004 is a magnitude, asserted as a proportion.
    assert 0.0 < len(output.rejections) / (len(low) + len(high)) < 1.0


def test_18_below_threshold_lists_the_same_ids_in_input_order():
    fields = (rec("a", coverage=0.1), rec("b", coverage=0.9), rec("c", coverage=0.4))
    assert below_threshold(fields, threshold=0.5) == ("a", "c")
    assert below_threshold(fields, threshold=None) == ()


def test_18_zero_coverage_is_a_measurement_not_an_unknown():
    """E-8: the platform said zero. That is low coverage, not missing metadata."""
    verdict = coverage_verdict(rec("z", coverage=0.0), 0.5)
    assert not verdict.allowed
    assert verdict.reason == ReasonCode.LOW_COVERAGE.value
    output = stage4_coverage((rec("z", coverage=0.0),), threshold=0.5)
    assert [reject.reason_code for reject in output.rejections] == [ReasonCode.LOW_COVERAGE]
    assert output.annotations == ()


# --------------------------------------------------------------------------------------
# 19 · the <60%-of-final-stock-count rule computes advice
# --------------------------------------------------------------------------------------

def test_19_leading_thin_periods_are_advised_away():
    advice = initial_period_advice([400, 500, 1500, 1800, 1800], final_count=2000)
    assert advice.remove_initial_period is True
    assert advice.drop_periods == 2
    assert advice.cutoff_count == int(2000 * INITIAL_PERIOD_FRACTION) == 1200
    assert advice.basis == "STOCK_COUNT"
    assert advice.citation == CITATION == "7.md:732"
    assert "1200 of 2000" in advice.reason


def test_19_a_fully_covered_series_needs_no_truncation():
    advice = initial_period_advice([1900, 1950, 2000], final_count=2000)
    assert advice.remove_initial_period is False
    assert advice.drop_periods == 0
    assert "at least 1200" in advice.reason


def test_19_a_dip_in_the_middle_is_not_grounds_for_truncating_the_start():
    """The rule is about the beginning of the simulation, so only leading periods count."""
    advice = initial_period_advice([1900, 300, 1950], final_count=2000)
    assert advice.drop_periods == 0
    assert advice.remove_initial_period is False


def test_19_the_rule_is_a_count_rule_and_refuses_fractions():
    with pytest.raises(ValueError, match="counts, not coverage fractions"):
        initial_period_advice([0.42, 0.61, 0.98], final_count=2000)


def test_19_impossible_inputs_are_refused_rather_than_computed():
    with pytest.raises(ValueError):
        initial_period_advice([100], final_count=-1)
    with pytest.raises(ValueError):
        initial_period_advice([-5, 100], final_count=2000)


def test_19_the_sixty_percent_is_a_quotation_not_a_tunable():
    assert INITIAL_PERIOD_FRACTION == 0.60
    with pytest.raises(TypeError):
        initial_period_advice([100], final_count=2000, fraction=0.4)  # type: ignore[call-arg]


# --------------------------------------------------------------------------------------
# 20 · remedies are listed, and are tie-breaker-free
# --------------------------------------------------------------------------------------

def test_20_remedies_are_listed_in_the_documented_order():
    assert remedies() == COVERAGE_REMEDIES
    assert remedies()[:2] == ("ts_backfill", "group_backfill")


def test_20_a_low_coverage_verdict_carries_its_remedies():
    verdict = coverage_verdict(rec("low", coverage=0.1), 0.5)
    assert verdict.details["remedies"] == COVERAGE_REMEDIES
    assert verdict.details["coverage"] == pytest.approx(0.1)
    assert verdict.details["threshold"] == pytest.approx(0.5)
    assert verdict.details["citation"] == CITATION


def test_20_the_backfills_are_the_ones_that_cost_no_tie_breaker():
    """`2.md:3484` names them, and they do not count toward the operator tie-breaker."""
    assert "ts_backfill" in remedies() and "group_backfill" in remedies()


# --------------------------------------------------------------------------------------
# 72 / 73 / 74 · unknown is not low, no threshold means no gate, the boundary is inclusive
# --------------------------------------------------------------------------------------

def test_72_coverage_unknown_is_a_distinct_code_and_the_field_survives():
    unknown = rec("u", coverage=None)
    output = stage4_coverage((unknown,), threshold=0.5)
    assert output.survivors == (unknown,)
    assert output.rejections == ()
    assert [note.reason_code for note in output.annotations] == [ReasonCode.COVERAGE_UNKNOWN]
    assert ReasonCode.COVERAGE_UNKNOWN is not ReasonCode.LOW_COVERAGE

    verdict = coverage_verdict(unknown, 0.5)
    assert verdict.allowed
    assert verdict.reason == ReasonCode.COVERAGE_UNKNOWN.value
    assert "no coverage" in verdict.details["detail"]


def test_73_a_none_threshold_rejects_nobody_and_never_substitutes_a_default():
    fields = (rec("a", coverage=0.01), rec("b", coverage=None), rec("c", coverage=0.99))
    output = stage4_coverage(fields, threshold=None)
    assert output.survivors == fields
    assert output.rejections == ()
    assert len(output.annotations) == 3
    assert {note.reason_code for note in output.annotations} == {ReasonCode.COVERAGE_UNKNOWN}
    # No number is in the answer: the annotation says the gate was not applied, and
    # naming no figure is what stops 0.5 becoming folklore.
    assert all(not any(char.isdigit() for char in note.detail) for note in output.annotations)
    assert coverage_verdict(rec("a", coverage=0.01), None).allowed


def test_74_coverage_equal_to_the_threshold_passes():
    """E-7: the boundary is inclusive, and the same on both surfaces."""
    field = rec("edge", coverage=0.5)
    assert stage4_coverage((field,), threshold=0.5).survivors == (field,)
    assert coverage_verdict(field, 0.5).allowed
    assert below_threshold((field,), threshold=0.5) == ()
    # One float step below fails.
    just_under = rec("under", coverage=0.4999999)
    assert stage4_coverage((just_under,), threshold=0.5).rejections[0].field_id == "under"


def test_stage_four_is_pure_and_repeatable():
    """§32/64 in miniature: the same input twice, including the deterministic hash."""
    fields = (rec("a", coverage=0.1), rec("b", coverage=None), rec("c", coverage=0.9))
    first = stage4_coverage(fields, threshold=0.5)
    second = stage4_coverage(fields, threshold=0.5)
    assert first == second
    assert first.deterministic_hash == second.deterministic_hash
    # A different threshold is a different answer, and says so in the hash.
    assert stage4_coverage(fields, threshold=0.05).deterministic_hash != first.deterministic_hash


def test_survivors_and_rejections_partition_the_input():
    """§32/69 for this stage: nothing vanishes, nothing is counted twice."""
    fields = tuple(rec(f"f{i}", coverage=(i / 10)) for i in range(10))
    output = stage4_coverage(fields, threshold=0.5)
    survivors = {field.field_id for field in output.survivors}
    rejected = {reject.field_id for reject in output.rejections}
    assert survivors | rejected == {field.field_id for field in fields}
    assert survivors & rejected == set()
