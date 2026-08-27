"""B5 section 13 tests 6-9: the confirmation window is frozen, both routes."""
import pytest

from core.governance import (
    ConfirmationFirewall,
    ConfirmationViolation,
    ExperimentStatistician,
)
from core.governance.errors import ConfirmationVaried

from .b5_fixtures import confirmation_window


def test_test_period_cannot_be_varied_by_a_sweep():
    """13.6 -- the remote route to a shortened in-sample period."""
    firewall = ConfirmationFirewall()
    frozen = confirmation_window()
    assert firewall.check(frozen, dict(frozen)).intact is True
    verdict = firewall.check(frozen, {**frozen, "testPeriod": "P1Y"})
    assert isinstance(verdict, ConfirmationViolation)
    assert verdict.intact is False
    assert verdict.changed_fields == ("testPeriod",)
    assert "immutable" in verdict.reason
    # A sweep cannot even declare the axis, let alone vary it.
    assert "testPeriod" in ConfirmationFirewall.forbidden_sweep_axes()
    with pytest.raises(ConfirmationVaried):
        ConfirmationFirewall.assert_sweep_axes_allowed(["decay", "testPeriod"])
    ConfirmationFirewall.assert_sweep_axes_allowed(["decay", "truncation"])


def test_brainlabs_dates_cannot_be_varied_either():
    """13.7 -- the local route exists only because BrainLabs takes a date range."""
    firewall = ConfirmationFirewall()
    frozen = confirmation_window()
    start = firewall.check(frozen, {**frozen, "brainlabs_start_date": "2021-01-01"})
    assert start.intact is False and start.changed_fields == ("brainlabs_start_date",)
    end = firewall.check(frozen, {**frozen, "brainlabs_end_date": "2023-01-01"})
    assert end.intact is False and end.changed_fields == ("brainlabs_end_date",)
    both = firewall.check(
        frozen,
        {
            "testPeriod": "P5Y",
            "brainlabs_start_date": "2021-01-01",
            "brainlabs_end_date": "2023-01-01",
        },
    )
    assert set(both.changed_fields) == {"brainlabs_start_date", "brainlabs_end_date"}
    for axis in ("brainlabs_start_date", "brainlabs_end_date"):
        assert axis in ConfirmationFirewall.forbidden_sweep_axes()
        with pytest.raises(ConfirmationVaried):
            ConfirmationFirewall.assert_sweep_axes_allowed([axis])


def test_a_change_is_refused_inside_the_current_family():
    """13.8 -- ``enforce`` raises rather than returning a verdict nobody reads."""
    firewall = ConfirmationFirewall()
    frozen = confirmation_window()
    firewall.enforce(frozen, dict(frozen))
    with pytest.raises(ConfirmationVaried) as error:
        firewall.enforce(frozen, {**frozen, "testPeriod": "P2Y"})
    assert "testPeriod" in str(error.value)


def test_an_unregistered_window_is_a_violation_not_a_free_pass():
    """Omitting a field from the preregistration must not unfreeze it."""
    firewall = ConfirmationFirewall()
    partial = {"testPeriod": "P5Y"}
    verdict = firewall.check(partial, {**partial, "brainlabs_start_date": "2019-01-01"})
    assert verdict.intact is False
    assert verdict.unregistered_fields == ("brainlabs_start_date",)
    assert "cannot be set later" in verdict.reason
    # A field neither preregistered nor proposed is simply not in play.
    assert firewall.check(partial, dict(partial)).intact is True


def test_a_missing_proposed_value_is_a_variation_not_a_match():
    """Dropping the window from the request must not read as agreement."""
    firewall = ConfirmationFirewall()
    frozen = confirmation_window()
    verdict = firewall.check(frozen, {})
    assert verdict.intact is False
    assert set(verdict.changed_fields) == set(ConfirmationFirewall.FIELDS)


def test_confirmation_intact_false_propagates_to_the_verdict(tmp_path):
    """13.9 -- the firewall is only real if the interpretability verdict obeys it."""
    from core.governance import AttemptLedger, BudgetGate

    gate = BudgetGate(tmp_path / "g.db", program_trial_budget=1000)
    gate.register_family("f", program_id="p", trial_budget=100)
    for index in range(40):
        gate.record_attempt(
            "f", outcome="SUBMITTED", simulation_path="REMOTE_API",
            config_hash=str(index),
        )
    ledger = AttemptLedger(tmp_path / "g.db")
    statistician = ExperimentStatistician(ledger, gate)
    healthy = statistician.evaluate(
        "f", pnl_observation_count=1500, confirmation_intact=True
    )
    assert healthy.interpretable is True
    varied = statistician.evaluate(
        "f", pnl_observation_count=1500, confirmation_intact=False
    )
    assert varied.interpretable is False
    assert varied.confirmation_intact is False
    assert any("confirmation" in reason.lower() for reason in varied.reasons)
    assert varied.label in {"Needs human review", "Insufficient evidence", "Blocked"}
