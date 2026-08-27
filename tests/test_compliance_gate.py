from core.compliance.policy_gate import (
    ALLOWED, DOCUMENTED, OBSERVED_WORKING, REFUSED, WARNING, CompliancePolicyGate,
)


def test_human_authorship_rationale_and_submission_boundary():
    gate = CompliancePolicyGate()
    assert gate.human_authored_hypothesis(None, authored_by="agent").status == REFUSED
    assert gate.human_authored_hypothesis("human-1").status == ALLOWED
    assert gate.economic_rationale_required("because", human_reviewed=False).status == REFUSED
    assert gate.submission_is_human().status == REFUSED


def test_sweep_and_frozen_period_constraints():
    gate = CompliancePolicyGate()
    assert gate.sweep_bounded(13).status == REFUSED
    assert gate.sweep_bounded(12, round_number=3, total_for_version=36).status == ALLOWED
    assert gate.test_period_frozen({"testPeriod": "P5Y"}, {"testPeriod": "P4Y"}).status == REFUSED
    assert gate.test_period_frozen({"start_date": "2020-01-01"}, {"start_date": "2020-02-01"}).status == REFUSED
    assert gate.test_period_frozen({"end_date": "2024-01-01"}, {"end_date": "2024-01-01"}).status == ALLOWED


def test_canonical_lookback_and_noise_constraints():
    gate = CompliancePolicyGate()
    assert gate.canonical_parameters(37).status == WARNING
    assert gate.canonical_parameters(60).status == ALLOWED
    assert gate.no_noise_for_correlation("add random noise term").status == REFUSED


def test_documented_endpoints_limit_probing_and_pyramid_warning():
    gate = CompliancePolicyGate()
    assert gate.documented_endpoints_only("GET", "https://api.worldquantbrain.com/simulations/abc").status == ALLOWED
    assert gate.documented_endpoints_only("POST", "https://api.worldquantbrain.com/alphas/a/submit").status == REFUSED
    assert gate.no_limit_probing("probe the maximum batch limit").status == REFUSED
    decision = gate.dataset_category_count(["fundamental", "analyst", "news"])
    assert decision.status == WARNING and "zero pyramid credit" in decision.reason


def test_limit_probing_needs_both_a_limit_subject_and_an_empirical_method():
    gate = CompliancePolicyGate()
    refused = (
        "probe the maximum batch limit", "discover the rate limit", "test max children",
        "find the platform limit by trial", "determine the daily quota empirically",
        "keep increasing batch size until rejected",
        "how many children are allowed? just try more until it fails",
    )
    allowed = (
        "probe dataset coverage for the funnel", "discover new alpha ideas",
        "measure alpha sharpe", "probe field metadata", "screen 2000 candidates locally",
    )
    for purpose in refused:
        assert gate.no_limit_probing(purpose).status == REFUSED, purpose
    for purpose in allowed:
        assert gate.no_limit_probing(purpose).status == ALLOWED, purpose


def test_endpoint_tiers_separate_documented_from_observed_working():
    gate = CompliancePolicyGate()
    host = "https://api.worldquantbrain.com"
    documented = gate.documented_endpoints_only("GET", f"{host}/alphas/a/recordsets/pnl")
    assert documented.status == ALLOWED and documented.details["tier"] == DOCUMENTED
    # api_surface.md:96 — working but absent from the reference table; B6.md:579 needs it.
    for method, path in (("GET", "/data-fields"), ("GET", "/data-sets"), ("GET", "/operators"),
                         ("POST", "/authentication/persona")):
        decision = gate.documented_endpoints_only(method, f"{host}{path}")
        assert decision.status == ALLOWED and decision.details["tier"] == OBSERVED_WORKING, path
    assert gate.documented_endpoints_only("POST", f"{host}/data-fields").status == REFUSED
    assert gate.documented_endpoints_only("GET", f"{host}/users/me").status == REFUSED
    assert gate.documented_endpoints_only("GET", "https://evil.example.com/data-fields").status == REFUSED
