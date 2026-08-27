"""`B6.md` §16 tests 29–33, `B6_EXPANDED.md` §32 tests 89–92, I-12, N-25 and N-26.

Dataset Usage Management is the one piece of B6 that holds *state*: whether a category is
throttled depends on where its share has been, not only on where it is now. The asymmetry
is the feature — disable above 0.30, re-enable only below 0.15 — because a category that
oscillates across a single line would turn the funnel's output into a coin flip.

`7.md:779-806` documents the cap for Fundamental only. §3.1 forbids modelling the others,
so a 90% news share disables nothing here, and that is asserted rather than assumed.
"""
from __future__ import annotations

import pytest

from core.fields import dataset_usage_monitor as dum
from core.fields.catalogue import record_from_mapping
from core.fields.contracts import FieldScope, Share
from core.fields.dataset_usage_monitor import (
    CITATION,
    DISABLE_ABOVE,
    REENABLE_BELOW,
    DatasetUsageMonitor,
    disabled_from_states,
    is_capped,
    next_state,
    observation_key,
    share_of,
)
from core.fields.field_store import FieldStore
from core.fields.filters import stage1_availability
from core.fields.reason_codes import ReasonCode

SCOPE = FieldScope("EQUITY", "USA", 1, "TOP3000")


def share(value, *, region="USA", category="fundamental", num=10,
          kind="SUBMITTED_ALPHAS", at="2026-08-26T00:00:00+00:00"):
    return Share(value=value, numerator=num, denominator_kind=kind, region=region,
                 category=category, computed_at=at)


@pytest.fixture
def monitor(tmp_path):
    store = FieldStore(tmp_path / "usage.db")
    events: list[tuple[str, dict]] = []
    mon = DatasetUsageMonitor(store, at_risk_threshold=0.20,
                              clock=lambda: "2026-08-26T00:00:00+00:00",
                              on_event=lambda name, payload: events.append((name, payload)))
    mon.recorded_events = events  # type: ignore[attr-defined]
    yield mon
    store.close()


# --------------------------------------------------------------------------------------
# 29 · the per-region category share is computed
# --------------------------------------------------------------------------------------

def test_29_share_is_computed_from_counts_and_keeps_its_denominator(monitor):
    state = monitor.observe_counts(region="USA", category="fundamental",
                                   numerator=25, denominator=100,
                                   denominator_kind="SUBMITTED_ALPHAS")
    assert state.share.value == pytest.approx(0.25)
    assert state.share.numerator == 25
    assert state.share.denominator_kind == "SUBMITTED_ALPHAS"
    stored = monitor.category_share(region="USA", category="fundamental")
    assert stored.value == pytest.approx(0.25)
    assert stored.denominator_kind == "SUBMITTED_ALPHAS"


def test_29_regions_are_independent(monitor):
    monitor.observe(region="USA", category="fundamental", share=share(0.10))
    monitor.observe(region="EUR", category="fundamental",
                    share=share(0.40, region="EUR"))
    assert monitor.disabled_categories(region="USA") == frozenset()
    assert monitor.disabled_categories(region="EUR") == frozenset({"fundamental"})


def test_29_a_zero_denominator_is_a_zero_share_not_a_crash():
    value = share_of(0, 0, region="USA", category="fundamental",
                     denominator_kind="SUBMITTED_ALPHAS", computed_at="T")
    assert value.value == 0.0


def test_29_an_unobserved_category_is_unknown_not_available(monitor):
    """Never observed is not the same as observed and fine."""
    assert monitor.state(region="USA", category="fundamental").state == "UNKNOWN"
    assert monitor.category_share(region="USA", category="fundamental") is None


# --------------------------------------------------------------------------------------
# 30 / 31 · AT_RISK warns before 30%; disabled above 30%; re-enable only below 15%
# --------------------------------------------------------------------------------------

def test_30_at_risk_warns_before_the_cap(monitor):
    state = monitor.observe(region="USA", category="fundamental", share=share(0.25))
    assert state.state == "AT_RISK"
    assert state.share.value < DISABLE_ABOVE
    assert monitor.disabled_categories(region="USA") == frozenset()


def test_31_thresholds_are_the_quotations_not_policy_choices():
    assert (DISABLE_ABOVE, REENABLE_BELOW) == (0.30, 0.15)
    assert CITATION == "7.md:779-806"


def test_31_above_thirty_disables_and_only_below_fifteen_re_enables(monitor):
    assert monitor.observe(region="USA", category="fundamental",
                           share=share(0.31)).state == "OVERUSED_DISABLED"
    assert monitor.observe(region="USA", category="fundamental",
                           share=share(0.20)).state == "OVERUSED_DISABLED"
    assert monitor.observe(region="USA", category="fundamental",
                           share=share(0.14)).state == "AVAILABLE"


@pytest.mark.parametrize("at_risk", [0.30, 0.31, 0.5, -0.01, 1.5])
def test_31_an_at_risk_threshold_at_or_above_the_cap_is_refused(tmp_path, at_risk):
    """A warning line that is not below the disable line warns about nothing."""
    store = FieldStore(tmp_path / "bad.db")
    try:
        with pytest.raises(ValueError):
            DatasetUsageMonitor(store, at_risk_threshold=at_risk)
    finally:
        store.close()


# --------------------------------------------------------------------------------------
# 89 / 90 · the asymmetry, and E-9's two exact boundaries
# --------------------------------------------------------------------------------------

def test_89_hysteresis_thresholds_are_asymmetric():
    assert next_state("AVAILABLE", 0.31, at_risk_threshold=0.20) == "OVERUSED_DISABLED"
    assert next_state("OVERUSED_DISABLED", 0.19, at_risk_threshold=0.20) == "OVERUSED_DISABLED"
    assert next_state("OVERUSED_DISABLED", 0.13, at_risk_threshold=0.20) == "AVAILABLE"


def test_90_hysteresis_boundaries_are_exclusive():
    """E-9: "above 0.30" and "below 0.15" mean strictly, on both ends."""
    assert next_state("AVAILABLE", 0.30, at_risk_threshold=0.20) == "AT_RISK"
    assert next_state("AVAILABLE", 0.3001, at_risk_threshold=0.20) == "OVERUSED_DISABLED"
    assert next_state("OVERUSED_DISABLED", 0.15, at_risk_threshold=0.20) == "OVERUSED_DISABLED"
    assert next_state("OVERUSED_DISABLED", 0.1499, at_risk_threshold=0.20) == "AVAILABLE"


def test_90_the_at_risk_boundary_is_strict_too():
    assert next_state("AVAILABLE", 0.20, at_risk_threshold=0.20) == "AVAILABLE"
    assert next_state("AVAILABLE", 0.21, at_risk_threshold=0.20) == "AT_RISK"
    # No warning line configured means no warning state is invented.
    assert next_state("AVAILABLE", 0.29, at_risk_threshold=None) == "AVAILABLE"


def test_89_a_share_that_oscillates_across_one_line_does_not_oscillate_the_state(monitor):
    monitor.observe(region="USA", category="fundamental", share=share(0.31))
    for value in (0.29, 0.31, 0.28, 0.16, 0.29):
        assert monitor.observe(region="USA", category="fundamental",
                               share=share(value)).state == "OVERUSED_DISABLED"


# --------------------------------------------------------------------------------------
# I-12 · the full hysteresis path, with transition rows and events
# --------------------------------------------------------------------------------------

def test_i12_full_hysteresis_path_records_transitions_and_events(monitor):
    path = [(0.10, "AVAILABLE"), (0.25, "AT_RISK"), (0.30, "AT_RISK"),
            (0.31, "OVERUSED_DISABLED"), (0.19, "OVERUSED_DISABLED"),
            (0.13, "AVAILABLE")]
    for value, expected in path:
        assert monitor.observe(region="USA", category="fundamental",
                               share=share(value)).state == expected, value

    history = [(row["prior_state"], row["new_state"])
               for row in monitor.transitions(region="USA")]
    assert history == [("UNKNOWN", "AVAILABLE"), ("AVAILABLE", "AT_RISK"),
                       ("AT_RISK", "OVERUSED_DISABLED"), ("OVERUSED_DISABLED", "AVAILABLE")]

    changes = [payload for name, payload in monitor.recorded_events
               if name == "CATEGORY_USAGE_STATE_CHANGED"]
    assert len(changes) == len(history)
    assert changes[-1]["prior_state"] == "OVERUSED_DISABLED"
    assert changes[-1]["new_state"] == "AVAILABLE"
    assert all("region" in payload and "category" in payload for payload in changes)


def test_i12_history_is_change_only(monitor):
    """§22: re-observing the same state writes no history, even at a different share."""
    monitor.observe(region="USA", category="fundamental", share=share(0.10))
    before = len(monitor.transitions(region="USA"))
    monitor.observe(region="USA", category="fundamental", share=share(0.10))
    monitor.observe(region="USA", category="fundamental", share=share(0.11))
    assert len(monitor.transitions(region="USA")) == before
    # The share still moved; only the *state* history is change-only.
    assert monitor.category_share(region="USA", category="fundamental").value == pytest.approx(0.11)


def test_i12_the_idempotency_key_buckets_float_noise_and_the_time_of_day():
    first = observation_key(region="USA", category="fundamental",
                            day="2026-08-26T09:00:00Z", share_value=0.2500001)
    second = observation_key(region="USA", category="fundamental",
                             day="2026-08-26T18:00:00Z", share_value=0.25)
    assert first == second
    third = observation_key(region="USA", category="fundamental",
                            day="2026-08-27T00:00:00Z", share_value=0.25)
    assert first != third


# --------------------------------------------------------------------------------------
# 32 · the recovery path is stated, and never invents a duration
# --------------------------------------------------------------------------------------

def test_32_recovery_advice_names_both_thresholds_and_the_steps(monitor):
    monitor.observe(region="USA", category="fundamental", share=share(0.40))
    advice = monitor.recovery_path(region="USA", category="fundamental")
    assert (advice.disable_above, advice.reenable_below) == (0.30, 0.15)
    assert advice.state == "OVERUSED_DISABLED"
    assert advice.current_share == pytest.approx(0.40)
    assert len(advice.steps) == 3
    assert advice.citation == CITATION
    # F-24-shaped: how long recovery takes depends on other people's submissions.
    assert advice.recovery_days is None


def test_32_no_steps_are_offered_when_nothing_is_disabled(monitor):
    monitor.observe(region="USA", category="fundamental", share=share(0.10))
    advice = monitor.recovery_path(region="USA", category="fundamental")
    assert advice.steps == ()
    assert advice.state == "AVAILABLE"


def test_32_an_unobserved_category_has_an_unknown_recovery_path(monitor):
    advice = monitor.recovery_path(region="ZZZ", category="fundamental")
    assert advice.state == "UNKNOWN"
    assert advice.current_share is None


# --------------------------------------------------------------------------------------
# 33 · non-Fundamental categories are [OPEN], not modelled
# --------------------------------------------------------------------------------------

def test_33_only_fundamental_is_capped():
    assert is_capped("Fundamental") and is_capped("fundamental")
    assert not is_capped("news") and not is_capped("") and not is_capped("Analyst")


def test_33_a_ninety_percent_non_fundamental_share_disables_nothing(monitor):
    state = monitor.observe(region="USA", category="news",
                            share=share(0.90, category="news"))
    assert state.state == "UNKNOWN"
    assert monitor.disabled_categories(region="USA") == frozenset()


def test_33_an_uncapped_category_is_recorded_so_the_gap_is_visible(monitor):
    """Unknown must be *reported*, not silently dropped — someone has to see the [OPEN]."""
    monitor.observe(region="USA", category="news", share=share(0.90, category="news"))
    assert monitor.category_share(region="USA", category="news").value == pytest.approx(0.90)


# --------------------------------------------------------------------------------------
# 91 · every share row records its denominator
# --------------------------------------------------------------------------------------

def test_91_share_stores_denominator_kind(monitor):
    monitor.observe(region="USA", category="fundamental",
                    share=share(0.10, kind="ALPHAS_IN_REGION"))
    assert monitor.category_share(region="USA",
                                  category="fundamental").denominator_kind == "ALPHAS_IN_REGION"
    for state in monitor.states():
        if state.share is not None:
            assert state.share.denominator_kind


# --------------------------------------------------------------------------------------
# 92 · F-23 — a disabled category is removed at stage 1
# --------------------------------------------------------------------------------------

def rec(field_id, category):
    return record_from_mapping(
        {"id": field_id, "description": "d", "dataset": "ds", "category": category,
         "type": "MATRIX"},
        scope=SCOPE, source="LIVE_API", snapshot_id="s")


def test_92_a_disabled_category_never_reaches_stage_two(monitor):
    monitor.observe(region="USA", category="fundamental", share=share(0.40))
    disabled = monitor.disabled_categories(region="USA")
    fields = (rec("f", "fundamental"), rec("n", "news"))
    output = stage1_availability(fields, scope=SCOPE, disabled_categories=disabled)

    assert [field.field_id for field in output.survivors] == ["n"]
    assert [reject.reason_code for reject in output.rejections] == [
        ReasonCode.CATEGORY_DISABLED_IN_REGION]
    assert output.rejections[0].stage == 1


def test_92_a_multi_category_field_cannot_walk_past_the_kill_switch(monitor):
    monitor.observe(region="USA", category="fundamental", share=share(0.40))
    output = stage1_availability((rec("both", "fundamental,news"),), scope=SCOPE,
                                disabled_categories=monitor.disabled_categories(region="USA"))
    assert output.survivors == ()
    assert output.rejections[0].reason_code is ReasonCode.CATEGORY_DISABLED_IN_REGION


def test_92_the_kill_switch_reason_is_distinct_from_coverage_and_tier():
    assert ReasonCode.CATEGORY_DISABLED_IN_REGION not in (
        ReasonCode.LOW_COVERAGE, ReasonCode.NOT_AVAILABLE_AT_TIER,
        ReasonCode.UNAVAILABLE_IN_SCOPE)


# --------------------------------------------------------------------------------------
# N-25 / N-26 · a category cannot be re-enabled by hand, nor overridden by config
# --------------------------------------------------------------------------------------

def test_n25_there_is_no_api_to_re_enable_a_disabled_category(monitor):
    monitor.observe(region="USA", category="fundamental", share=share(0.40))
    for name in dir(monitor):
        assert "enable" not in name.lower() or name in {"reenable_below"}
    assert not hasattr(monitor, "set_state")
    assert not hasattr(monitor, "force_state")
    # The only way back is a share below the re-enable line.
    assert monitor.disabled_categories(region="USA") == frozenset({"fundamental"})


def test_n25_editing_the_row_directly_is_detected_rather_than_trusted(monitor):
    """The audit reports; it does not repair. §24 step 7."""
    monitor.observe(region="USA", category="fundamental", share=share(0.40))
    assert monitor.audit() == ()
    with monitor.store.writing() as connection:
        connection.execute("UPDATE fld_category_usage_state SET state='AVAILABLE'"
                           " WHERE region='USA' AND category='fundamental'")
    findings = monitor.audit()
    assert len(findings) == 1
    assert findings[0]["check"] == "STATE_INCONSISTENT_WITH_SHARE"
    # Reported, not silently corrected: the row still says what someone made it say.
    assert monitor.state(region="USA", category="fundamental").state == "AVAILABLE"


def test_n25_a_modelled_non_fundamental_cap_is_also_detected(monitor):
    monitor.observe(region="USA", category="news", share=share(0.90, category="news"))
    with monitor.store.writing() as connection:
        connection.execute("UPDATE fld_category_usage_state SET state='OVERUSED_DISABLED'"
                           " WHERE region='USA' AND category='news'")
    assert any(finding["check"] == "NON_FUNDAMENTAL_CAP_MODELLED"
               for finding in monitor.audit())


def test_n26_no_configuration_key_overrides_a_category_state(tmp_path):
    """The constructor takes a warning line and a clock. It takes no state, and no switch."""
    import inspect

    store = FieldStore(tmp_path / "config.db")
    try:
        parameters = set(inspect.signature(DatasetUsageMonitor.__init__).parameters)
        assert parameters == {"self", "store", "at_risk_threshold", "clock", "on_event"}
        for forbidden in ("force", "override", "unsafe", "allow", "skip", "state"):
            assert not any(forbidden in name for name in parameters)
    finally:
        store.close()


def test_disabled_from_states_is_pure(monitor):
    monitor.observe(region="USA", category="fundamental", share=share(0.40))
    states = monitor.states()
    assert disabled_from_states(states, region="USA") == frozenset({"fundamental"})
    assert disabled_from_states(states, region="EUR") == frozenset()
    assert isinstance(monitor.disabled_everywhere(), tuple)


def test_the_monitor_module_holds_no_state_of_its_own():
    """Every stateful answer comes from the store, so two monitors cannot disagree."""
    assert not hasattr(dum, "_STATES")
    assert not hasattr(dum, "_CACHE")
