"""`B6.md` §16 tests 13–17 and `B6_EXPANDED.md` §32 tests 76–82.

The pre-simulation VECTOR gate, the turnover hazard and paired vectors. Everything here is
pure: no store, no clock, no fetcher. Where `B6.md` quotes a population count (15,321
VECTOR fields), the assertion is a *range* — N-23 forbids turning a documented catalogue
figure into an equality, because the platform is free to change it and a test that pins it
would fail for a reason that is not a defect.
"""
from __future__ import annotations

import pytest

from core.fields.catalogue import record_from_mapping
from core.fields.contracts import FieldScope
from core.fields.filters import stage3_type
from core.fields.reason_codes import ReasonCode
from core.fields.vector_validator import (
    DOCUMENTED_PAIRS,
    PAIR_CITATION,
    REDUCTION_OPERATORS,
    TURNOVER_CITATION,
    VECTOR_CITATION,
    detect_paired_vectors,
    invalid_reductions,
    orphaned_pairs,
    reduction_operators,
    requires_reduction,
    turnover_hazard,
    unreduced_vectors,
    validate_expression,
)
from core.fields.worldquant_compat import turnover_band

SCOPE = FieldScope("EQUITY", "USA", 1, "TOP3000")


def rec(field_id: str, **row):
    """One record, built the way the catalogue builds one (wrapping included)."""
    base = {"id": field_id, "description": "plain data", "dataset": "returns",
            "category": "Fundamental", "type": "MATRIX"}
    base.update(row)
    return record_from_mapping(base, scope=SCOPE, source="LIVE_API", snapshot_id="s")


def vector(field_id: str, **row):
    return rec(field_id, type="VECTOR", **row)


# --------------------------------------------------------------------------------------
# 13 · VECTOR fields are flagged, never rejected
# --------------------------------------------------------------------------------------

def test_13_vector_fields_are_flagged_requires_reduction_and_survive():
    fields = tuple(vector(f"v{i}") for i in range(40)) + tuple(rec(f"m{i}") for i in range(60))
    output = stage3_type(fields)

    flagged = [note for note in output.annotations
               if note.reason_code is ReasonCode.VECTOR_REQUIRES_REDUCTION]
    # Every VECTOR is flagged...
    assert {note.field_id for note in flagged} == {f"v{i}" for i in range(40)}
    # ...and none is rejected: a reduced vector is a legitimate input (8.md:190).
    assert len(output.survivors) == len(fields)
    assert output.rejections == ()
    # N-23: the documented 15,321 is a magnitude, asserted as a share of the population.
    assert 0.0 < len(flagged) / len(fields) < 1.0


def test_13_requires_reduction_is_type_driven_and_case_insensitive():
    assert requires_reduction(vector("v"))
    assert requires_reduction(rec("v", type="vector"))
    assert not requires_reduction(rec("m"))
    assert not requires_reduction(rec("m", type=""))


# --------------------------------------------------------------------------------------
# 14 / 76 / 77 · an unreduced VECTOR is refused before simulation
# --------------------------------------------------------------------------------------

def test_14_expression_using_a_vector_without_a_wrapper_is_refused():
    verdict = validate_expression("rank(v)", (vector("v"),))
    assert not verdict.allowed
    assert verdict.reason == ReasonCode.VECTOR_REQUIRES_REDUCTION.value


def test_76_vector_refusal_happens_in_the_validator_before_any_quota_is_touched(monkeypatch):
    """The refusal must not need B3: no slot, no session, no import of the simulator."""
    import core.fields.vector_validator as module

    forbidden = ("slot_manager", "simulator", "quota", "session", "requests", "httpx")
    source = module.__doc__ or ""
    del source
    for name in forbidden:
        assert not hasattr(module, name)

    # And the verdict is produced from the expression alone — nothing else is consulted.
    verdict = validate_expression("v + 1", (vector("v"),))
    assert not verdict.allowed


def test_77_vector_refusal_names_field_and_wrapper_and_cites_the_source():
    verdict = validate_expression("ts_mean(v, 5)", (vector("v"),))
    assert verdict.details["field_id"] == "v"
    assert verdict.details["required_wrapper"] == "vec_*"
    assert verdict.details["citation"] == VECTOR_CITATION == "8.md:190"
    assert any(op.startswith("vec_") for op in verdict.details["suggested"])


# --------------------------------------------------------------------------------------
# 15 · the reduction operators are listed
# --------------------------------------------------------------------------------------

def test_15_reduction_operators_are_listed_and_all_vec_prefixed():
    operators = reduction_operators()
    assert operators == REDUCTION_OPERATORS
    assert all(op.startswith("vec_") for op in operators)
    assert {"vec_avg", "vec_sum", "vec_count"} <= set(operators)


# --------------------------------------------------------------------------------------
# 78 / 79 · E-11 and E-10
# --------------------------------------------------------------------------------------

def test_78_matrix_field_wrapped_in_vec_is_refused():
    verdict = validate_expression("vec_avg(m)", (rec("m"),))
    assert not verdict.allowed
    assert verdict.reason == ReasonCode.INVALID_REDUCTION_ON_MATRIX.value
    assert verdict.details["field_id"] == "m"


def test_78_matrix_nested_inside_a_vec_argument_is_not_a_reduction_claim():
    """``vec_avg(if_else(m > 0, v, 0))`` reduces ``v``; it does not claim ``m`` is a vector."""
    fields = (rec("m"), vector("v"))
    verdict = validate_expression("vec_avg(if_else(m > 0, v, 0))", fields)
    assert verdict.allowed
    assert invalid_reductions("vec_avg(if_else(m > 0, v, 0))", fields) == ()


@pytest.mark.parametrize("expr", [
    "vec_avg(v)", "vec_sum(v)", "vec_median(v)", "vec_count(v)",
    "rank(vec_avg(v))", "vec_avg(v) - vec_sum(v)", "vec_avg( v , 3 )",
])
def test_79_already_wrapped_expression_is_accepted_whichever_reducer(expr):
    verdict = validate_expression(expr, (vector("v"),))
    assert verdict.allowed, expr
    assert unreduced_vectors(expr, (vector("v"),)) == ()


def test_79_one_wrapped_and_one_bare_use_is_still_a_refusal():
    assert unreduced_vectors("vec_avg(v) + v", (vector("v"),)) == ("v",)


def test_79_a_longer_id_sharing_a_prefix_is_not_the_same_field():
    assert unreduced_vectors("rank(v_extra)", (vector("v"),)) == ()


def test_unreduced_is_reported_before_invalid_reduction():
    """A fixed order, so one expression always yields one reason code."""
    fields = (vector("v"), rec("m"))
    verdict = validate_expression("v + vec_avg(m)", fields)
    assert verdict.reason == ReasonCode.VECTOR_REQUIRES_REDUCTION.value


def test_an_unbalanced_expression_is_not_refused_with_a_vector_reason():
    """Syntax is the simulator's business; a typo must not be reported as a vector fault."""
    verdict = validate_expression("vec_avg(v", (vector("v"),))
    assert verdict.allowed


# --------------------------------------------------------------------------------------
# 16 / 80 / 81 · the turnover hazard
# --------------------------------------------------------------------------------------

def test_80_turnover_missing_is_hazard_unknown_not_none():
    """F-25: absent metadata is not a measurement of zero, and not a pass either."""
    hazard = turnover_hazard(vector("v", turnover=None))
    assert hazard is not None
    assert hazard.kind == "UNKNOWN"
    assert hazard.observed is None
    assert hazard.band == turnover_band()


def test_81_documented_turnover_hazards_are_flagged_with_their_remedy():
    """The two cases `B6.md` §5.1 names, with the canonical remedies and citation."""
    documented = {
        "nws12_afterhsz_120_min": 2.00,   # raw turnover touching 200%
        "scl15_d1_sentiment": 1.30,       # turnover around 130%
    }
    for field_id, observed in documented.items():
        hazard = turnover_hazard(vector(field_id, turnover=observed))
        assert hazard is not None and hazard.kind == "HIGH", field_id
        assert hazard.observed == pytest.approx(observed)
        assert hazard.remedy == ("ts_rank", "ts_decay")
        assert hazard.citation == TURNOVER_CITATION == "8.md:196"


def test_16_low_and_high_are_distinct_kinds_and_in_band_is_no_hazard():
    low, high = turnover_band()
    assert turnover_hazard(vector("v", turnover=low / 2)).kind == "LOW"
    assert turnover_hazard(vector("v", turnover=high * 2)).kind == "HIGH"
    # E-7-style inclusivity: the band edges are not hazards.
    assert turnover_hazard(vector("v", turnover=low)) is None
    assert turnover_hazard(vector("v", turnover=high)) is None
    assert turnover_hazard(vector("v", turnover=(low + high) / 2)) is None


# --------------------------------------------------------------------------------------
# 17 / 82 · paired vectors
# --------------------------------------------------------------------------------------

def test_17_documented_pair_is_detected():
    pairs = detect_paired_vectors(
        (vector("anl14_recvalue"), vector("anl14_rec_broker")), detected_at="2026-08-26T00:00:00+00:00",
    )
    assert len(pairs) == 1
    pair = pairs[0]
    assert (pair.value_field_id, pair.key_field_id) == ("anl14_recvalue", "anl14_rec_broker")
    assert (pair.value_field_id, pair.key_field_id) in DOCUMENTED_PAIRS


def test_82_paired_vector_evidence_is_labelled():
    documented = detect_paired_vectors((vector("anl14_recvalue"), vector("anl14_rec_broker")))
    assert documented[0].evidence == "DOCUMENTED"
    assert PAIR_CITATION in documented[0].confidence_basis
    assert PAIR_CITATION == "labs.md:3179"

    inferred = detect_paired_vectors((vector("xyz9_recvalue"), vector("xyz9_rec_broker")))
    assert len(inferred) == 1
    assert inferred[0].evidence == "INFERRED_NAMING"
    assert PAIR_CITATION not in inferred[0].confidence_basis
    assert "no documentation" in inferred[0].confidence_basis


def test_82_a_pair_is_never_reported_twice_and_half_a_pair_is_not_a_pair():
    both = detect_paired_vectors((vector("anl14_recvalue"), vector("anl14_rec_broker")))
    assert len({(p.value_field_id, p.key_field_id) for p in both}) == len(both)
    assert detect_paired_vectors((vector("anl14_recvalue"),)) == ()
    # A MATRIX field never enters an inferred pair, whatever it is called.
    assert detect_paired_vectors((rec("xyz9_recvalue"), rec("xyz9_rec_broker"))) == ()


def test_detected_at_comes_from_the_caller_so_two_runs_agree():
    """§3.1: this module has no clock. An invented timestamp would break determinism."""
    stamp = "2026-08-26T12:00:00+00:00"
    first = detect_paired_vectors((vector("anl14_recvalue"), vector("anl14_rec_broker")),
                                  detected_at=stamp)
    second = detect_paired_vectors((vector("anl14_recvalue"), vector("anl14_rec_broker")),
                                   detected_at=stamp)
    assert first == second
    assert first[0].detected_at == stamp


def test_orphaned_pairs_reports_only_half_survivors():
    """E-34: a value vector without its key is unusable, not half-useful."""
    pairs = detect_paired_vectors((vector("anl14_recvalue"), vector("anl14_rec_broker")))
    assert orphaned_pairs(pairs, ["anl14_recvalue"]) == pairs
    assert orphaned_pairs(pairs, ["anl14_rec_broker"]) == pairs
    assert orphaned_pairs(pairs, ["anl14_recvalue", "anl14_rec_broker"]) == ()
    assert orphaned_pairs(pairs, []) == ()
