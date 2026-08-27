from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from data_fetcher.market_data import (
    MarketBar, MarketDataAPI, MarketDataCache, MarketDataError, MarketSeries,
)


def _series(symbol, dates, closes, provider="fake"):
    bars = tuple(
        MarketBar(day, value, value * 1.01, value * 0.99, value, value, 1000.0)
        for day, value in zip(dates, closes)
    )
    return MarketSeries(symbol, symbol, "USA", "index", "1d", "UTC", provider, datetime.now(timezone.utc).isoformat(), bars)


class RecordingProvider:
    name = "recording"
    def __init__(self, series, fail=False):
        self.series, self.fail, self.calls = series, fail, []
    def fetch(self, *, symbol, start, end, frequency):
        self.calls.append((symbol, start, end, frequency))
        if self.fail:
            raise MarketDataError("network down")
        return self.series


def test_provider_normalization_cache_round_trip_and_deterministic_readback(tmp_path: Path):
    raw = _series("X", ["2020-01-03", "2020-01-01", "2020-01-02", "2020-01-02"], [103, 100, 101, 102])
    provider = RecordingProvider(raw)
    api = MarketDataAPI(provider, MarketDataCache(tmp_path), {"USA": "X"})
    first = api.get_benchmark(region="USA", start=date(2020, 1, 1), end=date(2020, 1, 3))
    assert [bar.date for bar in first.bars] == ["2020-01-01", "2020-01-02", "2020-01-03"]
    assert [bar.close for bar in first.bars] == [100, 102, 103]
    second = api.get_benchmark(region="USA", start=date(2020, 1, 1), end=date(2020, 1, 3))
    assert second == first
    assert len(provider.calls) == 1
    manifest = next(tmp_path.glob("*.json")).read_text()
    assert '"provider": "fake"' in manifest and '"row_count": 3' in manifest


def test_incremental_refresh_merges_without_duplicates(tmp_path: Path):
    first = RecordingProvider(_series("X", ["2020-01-01", "2020-01-02"], [100, 101]))
    api = MarketDataAPI(first, MarketDataCache(tmp_path), {"USA": "X"})
    api.get_benchmark(region="USA", start=date(2020, 1, 1), end=date(2020, 1, 2))
    second = RecordingProvider(_series("X", ["2020-01-02", "2020-01-03"], [102, 103]))
    api.provider = second
    result = api.get_benchmark(region="USA", start=date(2020, 1, 1), end=date(2020, 1, 3))
    assert second.calls == [("X", date(2020, 1, 3), date(2020, 1, 3), "1d")]
    assert [(bar.date, bar.close) for bar in result.bars] == [
        ("2020-01-01", 100), ("2020-01-02", 102), ("2020-01-03", 103)
    ]


def test_returns_and_price_basis_are_explicit():
    series = _series("X", ["2020-01-01", "2020-01-02", "2020-01-03"], [100, 110, 99])
    returns = series.returns()
    assert [item[0] for item in returns] == ["2020-01-02", "2020-01-03"]
    assert [item[1] for item in returns] == pytest.approx([0.1, -0.1])
    assert series.returns(method="log")[0][1] == pytest.approx(0.09531018)


def test_integrity_errors_do_not_overwrite_valid_cache(tmp_path: Path):
    cache = MarketDataCache(tmp_path)
    valid = _series("X", ["2020-01-01", "2020-01-02"], [100, 101])
    api = MarketDataAPI(RecordingProvider(valid), cache, {"USA": "X"})
    api.get_benchmark(region="USA", start=date(2020, 1, 1), end=date(2020, 1, 2))
    broken = MarketSeries("X", "X", "USA", "index", "1d", "UTC", "bad", valid.retrieved_at, (
        MarketBar("2020-01-03", 100, 90, 80, 100, 100, 1),
    ))
    api.provider = RecordingProvider(broken)
    with pytest.raises(MarketDataError, match="high inconsistent"):
        api.get_benchmark(region="USA", start=date(2020, 1, 1), end=date(2020, 1, 3), refresh=True)
    assert cache.load("X", "1d") == valid


def test_provider_failure_and_missing_required_data_are_explicit(tmp_path: Path):
    api = MarketDataAPI(RecordingProvider(None, fail=True), MarketDataCache(tmp_path), {"USA": "X"})
    with pytest.raises(MarketDataError, match="network down"):
        api.get_benchmark(region="USA", start=date(2020, 1, 1), end=date(2020, 1, 2))
    invalid = MarketSeries("X", "X", "USA", "index", "1d", None, "fake", "now", (
        MarketBar("2020-01-01", None, None, None, float("nan"), None, None),
    ))
    with pytest.raises(MarketDataError):
        MarketDataAPI(RecordingProvider(invalid), MarketDataCache(tmp_path / "bad"), {"USA": "X"}).get_benchmark(region="USA", start=date(2020, 1, 1), end=date(2020, 1, 1))


def test_gap_detection_is_auditable(tmp_path: Path):
    raw = _series("X", ["2020-01-01", "2020-01-10"], [100, 101])
    result = MarketDataAPI(RecordingProvider(raw), MarketDataCache(tmp_path), {"USA": "X"}).get_benchmark(region="USA", start=date(2020, 1, 1), end=date(2020, 1, 10))
    assert result.integrity_warnings == ("calendar gap 9 days ending 2020-01-10",)


def test_malformed_dates_are_rejected_before_cache_commit(tmp_path: Path):
    raw = _series("X", ["not-a-date"], [100])
    api = MarketDataAPI(RecordingProvider(raw), MarketDataCache(tmp_path), {"USA": "X"})
    with pytest.raises(MarketDataError, match="invalid market date"):
        api.get_benchmark(region="USA", start=date(2020, 1, 1), end=date(2020, 1, 2))
    assert not list(tmp_path.iterdir())
