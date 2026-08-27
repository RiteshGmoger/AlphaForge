from core.quartermaster import SubmissionBuckets, buckets_consumed


def test_hybrids_do_not_consume_pure_power_pool_buckets():
    assert buckets_consumed("POWER_POOL+ATOM", pure_caps_apply=True) == ("alphas_per_day",)
    assert "pure_power_pool_per_day" in buckets_consumed("PURE_POWER_POOL", pure_caps_apply=True)


def test_platform_example_and_pre_three_month_limit():
    buckets = SubmissionBuckets(pure_caps_apply=False)
    assert buckets.record("PURE_POWER_POOL", when="2026-08-01")
    assert buckets.record("POWER_POOL+ATOM", when="2026-08-01")
    assert buckets.record("REGULAR", when="2026-08-01")
    assert buckets.record("ATOM", when="2026-08-01")
    assert not buckets.record("REGULAR", when="2026-08-01")


def test_distinct_submission_days_are_calendar_days():
    buckets = SubmissionBuckets()
    buckets.record("REGULAR", when="2026-07-01")
    buckets.record("REGULAR", when="2026-07-01")
    buckets.record("REGULAR", when="2026-07-02")
    assert buckets.distinct_submission_days == 2
