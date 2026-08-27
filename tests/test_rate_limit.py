from datetime import datetime, timedelta, timezone

from core.worldquant.rate_limit import RateLimitStore, is_stale, parse, staleness_seconds

NOW = datetime(2026, 8, 23, tzinfo=timezone.utc)


def test_real_header_triple_parses_case_insensitively():
    snapshot = parse({"x-ratelimit-limit": "5000", "X-Ratelimit-Remaining": "4999", "X-Ratelimit-Reset": "36652"}, observed_at=NOW)
    assert (snapshot.limit, snapshot.remaining, snapshot.reset_seconds) == (5000, 4999, 36652)
    assert snapshot.observed_at.endswith("+00:00")


def test_staleness_and_latest_observation():
    store = RateLimitStore()
    first = store.capture({"X-Ratelimit-Remaining": "9"}, observed_at=NOW)
    second = store.capture({"X-Ratelimit-Remaining": "8"}, observed_at=NOW + timedelta(seconds=1))
    assert store.latest == second and store.history == (first, second)
    assert staleness_seconds(first, NOW + timedelta(seconds=301)) == 301
    assert is_stale(first, NOW + timedelta(seconds=301), threshold=300)


def test_missing_headers_never_synthesise_a_snapshot():
    assert parse({"Content-Type": "application/json"}, observed_at=NOW) is None
