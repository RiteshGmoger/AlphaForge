import inspect

from core.worldquant import capability_profile as profile


def test_every_exported_fact_has_a_citation():
    public_facts = {
        name for name, value in vars(profile).items()
        if name.isupper() and name != "CITATIONS" and not inspect.ismodule(value)
    }
    assert public_facts <= set(profile.CITATIONS)
    assert all(":" in profile.CITATIONS[name] or ".md" in profile.CITATIONS[name] for name in public_facts)


def test_multisim_bounds_shared_settings_and_project_margin():
    assert (profile.MULTISIM_MIN_CHILDREN, profile.MULTISIM_MAX_CHILDREN) == (2, 10)
    assert profile.MULTISIM_MAX_PARENTS == 8
    assert profile.PROJECT_MAX_PARENTS_IN_FLIGHT == 6
    assert "universe" not in profile.MULTISIM_SHARED_SETTINGS


def test_weight_limits_and_ladder_are_exact():
    assert profile.WEIGHT_LIMIT_IS_SUBMISSION == 0.10
    assert profile.WEIGHT_LIMIT_OS_MANDATORY == 0.08
    assert tuple(step[0] for step in profile.IS_STATUS_LADDER) == tuple(range(1, 10))
    assert profile.IS_STATUS_LADDER[0][3].startswith("Maximum weight on an instrument")
    assert profile.IS_STATUS_LADDER[4][3] == "Improve Sharpe or reduce turnover or reduce correlation"
    assert profile.IS_LADDER_GRADES == (0.75, 0.85, 1.00)


def test_conflicts_os_warning_and_tier_are_preserved():
    assert profile.SUBUNIVERSE_FORM_A and profile.SUBUNIVERSE_FORM_B
    assert profile.SUBUNIVERSE_CONFLICT is True
    assert len(profile.OS_TESTS_MANDATORY) == 6
    assert profile.OS_DETERMINISM_REQUIRED is True
    assert "WARNING" in profile.SUCCESS_STATUSES
    assert profile.TIER_ACCESS["Gold"]["fields"] == 0.50


def test_alpha_types_pyramid_and_session_facts():
    assert profile.POWER_POOL["max_data_fields"] == 3
    assert profile.ATOM["max_datasets"] == 1
    assert profile.PYRAMID["zero_credit_above"] == 2
    assert profile.TOKEN_EXPIRY_MAX_SECONDS == 14400
    assert profile.BRAINLABS_SEPARATE_SESSION is True
