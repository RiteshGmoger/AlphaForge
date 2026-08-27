from core.worldquant.quota_model import (
    BUCKETS, COUNTS_EVERY_CHILD, COUNTS_ONLY_SUCCESSFUL, HYBRID_EXEMPT,
    LOCAL_PIPELINE_COST, QUARTERLY_DISTINCT_DAYS_REQUIRED, QUOTA_CITATIONS,
    Refusal, Reservation, SimulationQuotaModel, SubmissionQuotaModel,
)
from core.worldquant.rate_limit import RateLimitStore

HEADERS = {"X-Ratelimit-Limit": "5000", "X-Ratelimit-Remaining": "4999", "X-Ratelimit-Reset": "36652"}


def test_reserve_cost_is_batch_length_and_preacceptance_release_restores_it():
    quota = SimulationQuotaModel()
    quota.observe_headers(HEADERS)
    reservation = quota.reserve(10)
    assert reservation.cost == 10
    assert quota.remaining() == 4989
    assert quota.release(reservation) is True
    assert quota.remaining() == 4999


def test_release_after_201_does_not_restore_consumed_quota():
    quota = SimulationQuotaModel()
    quota.observe_headers(HEADERS)
    reservation = quota.reserve(2)
    quota.mark_accepted(reservation)
    assert quota.remaining() == 4997
    assert quota.release(reservation) is False
    assert quota.remaining() == 4997


def test_header_observation_overrides_local_estimate_and_unknown_is_none():
    quota = SimulationQuotaModel()
    assert quota.remaining() is None
    reservation = quota.reserve(4)
    quota.mark_accepted(reservation)
    assert quota.remaining() is None
    quota.observe_headers(HEADERS)
    assert quota.remaining() == 4999
    assert quota.reserve(5000).__class__ is Refusal


def test_submission_buckets_are_independent_and_hybrids_are_exempt():
    quota = SubmissionQuotaModel(pure_caps_apply=True)
    assert set(BUCKETS) == {"alphas_per_day", "superalphas_per_day", "pure_power_pool_per_day", "pure_power_pool_per_month"}
    assert quota.consume("SUPERALPHA", when="2026-08-23")
    assert quota.usage("superalphas_per_day", when="2026-08-23") == 1
    assert quota.usage("alphas_per_day", when="2026-08-23") == 1
    assert quota.consume("PURE_POWER_POOL", when="2026-08-23")
    assert quota.usage("pure_power_pool_per_day", when="2026-08-23") == 1
    for hybrid in HYBRID_EXEMPT:
        fresh = SubmissionQuotaModel(pure_caps_apply=True)
        assert fresh.consume(hybrid, when="2026-08-23")
        assert fresh.usage("pure_power_pool_per_day", when="2026-08-23") == 0


def test_quarterly_distinct_days_is_calendar_based():
    quota = SubmissionQuotaModel()
    assert QUARTERLY_DISTINCT_DAYS_REQUIRED == 20
    quota.consume("REGULAR", when="2026-08-22")
    quota.consume("REGULAR", when="2026-08-22")
    quota.consume("REGULAR", when="2026-08-23")
    assert quota.distinct_submission_days == 2


def test_partial_header_observation_never_erases_a_known_value():
    quota = SimulationQuotaModel()
    quota.observe_headers(HEADERS)
    # A response carrying only the reset seconds must not push quota back to UNKNOWN.
    quota.observe_headers({"X-Ratelimit-Reset": "36000"})
    assert (quota.limit(), quota.remaining()) == (5000, 4999)
    assert quota.latest_snapshot.reset_seconds == 36000


def test_partial_observation_preserves_locally_accepted_costs():
    quota = SimulationQuotaModel()
    quota.observe_headers(HEADERS)
    quota.mark_accepted(quota.reserve(3))
    assert quota.remaining() == 4996
    # No fresh `remaining` was served, so the three accepted costs still stand.
    quota.observe_headers({"X-Ratelimit-Reset": "36000"})
    assert quota.remaining() == 4996
    # A fresh `remaining` is authoritative and supersedes the local tally.
    quota.observe_headers({"X-Ratelimit-Remaining": "4000"})
    assert quota.remaining() == 4000


def test_reserve_result_exposes_allowed_on_both_branches():
    quota = SimulationQuotaModel()
    quota.observe_headers(HEADERS)
    granted = quota.reserve(1)
    assert isinstance(granted, Reservation) and granted.allowed is True and bool(granted)
    refused = quota.reserve(5000)
    assert isinstance(refused, Refusal) and refused.allowed is False and not refused


def test_model_bound_to_a_store_adopts_observations_captured_elsewhere():
    store = RateLimitStore()
    quota = SimulationQuotaModel(store=store)
    assert quota.remaining() is None
    store.capture(HEADERS)          # captured by a response handler, not by this model
    assert quota.remaining() == 4999
    assert quota.limit() == 5000


def test_quota_semantics_are_present_and_cited():
    assert COUNTS_EVERY_CHILD is True
    assert COUNTS_ONLY_SUCCESSFUL is True
    assert LOCAL_PIPELINE_COST == "UNKNOWN"
    assert all(QUOTA_CITATIONS[name] for name in QUOTA_CITATIONS)
