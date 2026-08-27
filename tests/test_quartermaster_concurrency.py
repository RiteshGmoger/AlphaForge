from core.quartermaster import UNIVERSE_CONCURRENCY, UniverseLimits


def test_resource_constrained_universe_caps_are_unknown_not_guessed():
    assert UNIVERSE_CONCURRENCY["MINVOL1M"] is None
    assert UNIVERSE_CONCURRENCY["ILLIQUID_MINVOL1M"] is None


def test_resource_errors_only_narrow_observed_cap():
    limits = UniverseLimits(global_parent_cap=6)
    assert limits.cap_for("TOP3000") == 6
    assert limits.observe_resource_error("MINVOL1M", active=3) == 3
    assert limits.observe_resource_error("MINVOL1M", active=5) == 3
