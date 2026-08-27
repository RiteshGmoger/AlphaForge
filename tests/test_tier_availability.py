"""`B6.md` §16 tests 21–23 — Genius-tier availability, and what a tier drop costs.

`2.md:4331` says Gold sees about half the catalogue. That figure is about a *population*,
and §3.1 forbids this module from spending it on any individual field: a field with no tier
data survives as `UNKNOWN`. Every assertion below is written so that a change to the
published share would not break it (N-23).
"""
from __future__ import annotations

import pytest

from core.fields.catalogue import record_from_mapping
from core.fields.contracts import FieldScope
from core.fields.filters import stage2_tier
from core.fields.reason_codes import ReasonCode
from core.fields.tier_availability import (
    AVAILABLE,
    CITATION,
    DROP_CITATION,
    UNAVAILABLE,
    UNKNOWN,
    availability,
    available_at_tier,
    declared_tiers,
    is_downgrade,
    normalise_tier,
    rejection_reason,
    resimulation_verdict,
    tier_drop_impact,
    tier_marginal_ids,
    tier_rank,
    unknown_count,
    unknown_ids,
)
from core.fields.worldquant_compat import tier_field_share, tier_order

SCOPE = FieldScope("EQUITY", "USA", 1, "TOP3000")


def rec(field_id: str, tiers=None, **row):
    base = {"id": field_id, "description": "plain data", "dataset": "returns",
            "category": "Fundamental", "type": "MATRIX"}
    if tiers is not None:
        base["available_tiers"] = tuple(tiers)
    base.update(row)
    return record_from_mapping(base, scope=SCOPE, source="LIVE_API", snapshot_id="s")


# --------------------------------------------------------------------------------------
# 21 · the Gold ≈ 50% figure is applied as a population measure, never as a per-field rule
# --------------------------------------------------------------------------------------

def test_21_published_tier_share_exists_and_is_a_population_figure():
    share = tier_field_share("Gold")
    assert share is not None and 0.0 < share < 1.0
    assert tier_field_share("NotATier") is None
    assert CITATION == "2.md:4331"


def test_21_half_the_catalogue_is_not_deleted_on_the_strength_of_the_figure():
    """A field nobody has tier data for survives; the 50% is never spent on it."""
    fields = tuple(rec(f"f{i}") for i in range(100))
    output = stage2_tier(fields, tier="Gold")
    assert len(output.survivors) == 100
    assert output.rejections == ()
    assert len(output.annotations) == 100
    assert unknown_count(fields) == 100
    assert unknown_ids(fields) == tuple(f"f{i}" for i in range(100))


def test_21_a_tier_list_is_honoured_when_it_exists():
    fields = (rec("in", ["Gold", "Master"]), rec("out", ["Master"]), rec("unknown"))
    output = stage2_tier(fields, tier="Gold")
    assert {field.field_id for field in output.survivors} == {"in", "unknown"}
    assert [reject.field_id for reject in output.rejections] == ["out"]
    assert [note.field_id for note in output.annotations] == ["unknown"]


def test_21_availability_is_tri_state_and_cannot_be_collapsed_by_accident():
    assert availability(rec("a", ["Gold"]), "Gold") == AVAILABLE
    assert availability(rec("a", ["Master"]), "Gold") == UNAVAILABLE
    assert availability(rec("a"), "Gold") == UNKNOWN
    # available_at_tier's None is the whole point: it is not False.
    assert available_at_tier(rec("a"), "Gold") is None
    assert available_at_tier(rec("a", ["Gold"]), "Gold") is True
    assert available_at_tier(rec("a", ["Master"]), "Gold") is False


def test_21_an_explicit_empty_tier_list_is_an_answer_not_a_gap():
    """"We asked and the answer was none" differs from "nobody asked"."""
    field = rec("a", ["Gold"])
    assert availability(field, "Gold", {"a": []}) == UNKNOWN
    assert declared_tiers(field, {"a": []}) == ()
    assert declared_tiers(field, {}) == ("GOLD",)


def test_21_tier_names_are_normalised_not_validated_against_a_closed_list():
    assert normalise_tier("  gold ") == "GOLD"
    assert availability(rec("a", ["gold"]), "GOLD") == AVAILABLE
    # An unrecognised tier still gets an honest answer rather than an exception.
    assert availability(rec("a", ["Platinum"]), "Gold") == UNAVAILABLE


# --------------------------------------------------------------------------------------
# 22 · NOT_AVAILABLE_AT_TIER is a distinct reason
# --------------------------------------------------------------------------------------

def test_22_not_available_at_tier_is_its_own_reason_code():
    reason = rejection_reason()
    assert reason is ReasonCode.NOT_AVAILABLE_AT_TIER
    assert reason.value == "NOT_AVAILABLE_AT_TIER"
    # Distinct from every coverage or type failure, not a synonym for one of them.
    for other in (ReasonCode.LOW_COVERAGE, ReasonCode.COVERAGE_UNKNOWN,
                  ReasonCode.VECTOR_REQUIRES_REDUCTION):
        assert reason is not other and reason.value != other.value


def test_22_stage_two_writes_only_that_reason():
    fields = (rec("out", ["Master"]), rec("also_out", ["Expert"]))
    output = stage2_tier(fields, tier="Gold")
    assert {reject.reason_code for reject in output.rejections} == {
        ReasonCode.NOT_AVAILABLE_AT_TIER}
    assert all(reject.stage == 2 for reject in output.rejections)
    assert all("Gold" in reject.detail for reject in output.rejections)


# --------------------------------------------------------------------------------------
# 23 · a tier drop blocks re-simulation, and is surfaced (`2.md:4339`)
# --------------------------------------------------------------------------------------

def test_23_tier_order_comes_from_b1_and_ranks_by_published_access():
    order = tier_order()
    assert len(order) >= 2
    shares = [tier_field_share(name) for name in order]
    assert shares == sorted(shares)
    assert tier_rank(order[0]) == 0
    assert tier_rank(order[-1]) == len(order) - 1
    assert tier_rank("NotATier") is None


def test_23_is_downgrade_is_tri_state():
    order = tier_order()
    low, high = order[0], order[-1]
    assert is_downgrade(high, low) is True
    assert is_downgrade(low, high) is False
    assert is_downgrade(low, low) is False
    # An unlisted tier is not evidence of a downgrade in either direction.
    assert is_downgrade("Platinum", low) is None
    assert is_downgrade(low, "Platinum") is None


def test_23_a_drop_blocks_resimulation_of_an_alpha_that_used_a_lost_field():
    fields = (rec("keeps", ["Gold", "Master"]), rec("lost", ["Master"]))
    impact = tier_drop_impact(fields, from_tier="Master", to_tier="Gold")
    assert impact.blocked_field_ids == ("lost",)
    assert impact.blocks_resimulation is True
    assert impact.citation == DROP_CITATION == "2.md:4339"

    verdict = resimulation_verdict(fields, from_tier="Master", to_tier="Gold")
    assert not verdict.allowed
    assert verdict.reason == ReasonCode.NOT_AVAILABLE_AT_TIER.value
    assert verdict.details["blocked_field_ids"] == ("lost",)
    assert verdict.details["field_id"] == "lost"
    assert verdict.details["from_tier"] == "MASTER"
    assert verdict.details["to_tier"] == "GOLD"


def test_23_a_field_that_was_already_unavailable_is_not_blamed_on_the_drop():
    fields = (rec("never_had_it", ["Grandmaster"]),)
    impact = tier_drop_impact(fields, from_tier="Expert", to_tier="Gold")
    assert impact.blocked_field_ids == ()
    assert impact.blocks_resimulation is False
    assert resimulation_verdict(fields, from_tier="Expert", to_tier="Gold").allowed


def test_23_an_unknown_dependency_is_surfaced_but_never_enforced():
    fields = (rec("no_tier_data"), rec("lost", ["Master"]))
    impact = tier_drop_impact(fields, from_tier="Master", to_tier="Gold")
    assert impact.unknown_field_ids == ("no_tier_data",)
    assert impact.blocked_field_ids == ("lost",)

    unknown_only = tier_drop_impact((rec("no_tier_data"),),
                                    from_tier="Master", to_tier="Gold")
    assert unknown_only.blocks_resimulation is False
    verdict = resimulation_verdict((rec("no_tier_data"),),
                                   from_tier="Master", to_tier="Gold")
    assert verdict.allowed
    assert verdict.details["unknown_field_ids"] == ("no_tier_data",)


def test_23_an_upgrade_blocks_nothing():
    fields = (rec("gained", ["Master"]),)
    assert tier_drop_impact(fields, from_tier="Gold", to_tier="Master").blocked_field_ids == ()


def test_23_tier_marginal_fields_are_surfaced_for_a_candidate():
    order = tier_order()
    lowest, second = order[0], order[1]
    marginal = rec("marginal", [second])
    safe = rec("safe", [lowest, second])
    ids = tier_marginal_ids((marginal, safe), tier=second)
    assert ids == ("marginal",)
    # No rank, no guess.
    assert tier_marginal_ids((marginal,), tier="Platinum") == ()


@pytest.mark.parametrize("kwargs", [
    {"from_tier": "Master"},
    {"to_tier": "Gold"},
    {},
])
def test_23_a_drop_query_cannot_omit_either_tier(kwargs):
    """Both ends are required: "unavailable now" is meaningless without "available before"."""
    with pytest.raises(TypeError):
        tier_drop_impact((rec("a", ["Master"]),), **kwargs)
