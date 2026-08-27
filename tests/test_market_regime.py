from datetime import date
from pathlib import Path

import pytest

from core.market_regime import MarketRegimeTagger, RegimePolicy
from data_fetcher.market_data import MarketBar, MarketDataAPI, MarketDataCache, MarketSeries


def _series(dates, closes, region="USA", provider="fixture"):
    return MarketSeries("^GSPC", "^GSPC", region, "index", "1d", "UTC", provider, "2026-08-14T00:00:00+00:00", tuple(
        MarketBar(day, value, value, value, value, value, 1.0) for day, value in zip(dates, closes)
    ))


def _dates(year, count):
    return [f"{year}-01-{index + 1:02d}" for index in range(count)]


def test_synthetic_bull_bear_high_low_and_mixed_regimes():
    policy = RegimePolicy(window_size=5, step_size=5, bull_return_threshold=0.05, bear_return_threshold=-0.05, high_volatility_threshold=0.30, low_volatility_threshold=0.12)
    tagger = MarketRegimeTagger(None, policy)
    bull = tagger.tag_series(_series(_dates(2021, 5), [100, 102, 104, 106, 108]))[0]
    bear = tagger.tag_series(_series(_dates(2021, 5), [100, 98, 96, 94, 92]))[0]
    high = tagger.tag_series(_series(_dates(2021, 5), [100, 110, 90, 112, 100]))[0]
    low = tagger.tag_series(_series(_dates(2021, 5), [100, 100.1, 100.2, 100.3, 100.4]))[0]
    assert bull.trend_regime == "bull"
    assert bear.trend_regime == "bear"
    assert high.volatility_regime == "high-volatility"
    assert low.classification == "sideways/low-volatility"


def test_window_boundaries_and_audit_evidence():
    policy = RegimePolicy(window_size=3, step_size=3, bull_return_threshold=0.01, bear_return_threshold=-0.01)
    labels = MarketRegimeTagger(None, policy).tag_series(_series(_dates(2021, 6), [100, 102, 104, 104, 102, 100]))
    assert [(item.window_start, item.window_end) for item in labels] == [
        ("2021-01-01", "2021-01-03"), ("2021-01-04", "2021-01-06")
    ]
    assert labels[0].trend_regime == "bull" and labels[1].trend_regime == "bear"
    assert labels[0].benchmark == "^GSPC"
    assert labels[0].policy["window_size"] == 3
    assert "alpha" not in labels[0].to_dict()


def test_insufficient_missing_and_policy_changes_are_explicit():
    series = _series(_dates(2021, 4), [100, 101, 102, 103])
    with pytest.raises(ValueError, match="at least 5"):
        MarketRegimeTagger(None, RegimePolicy(window_size=5)).tag_series(series)
    missing = MarketSeries("^GSPC", "^GSPC", "USA", "index", "1d", None, "fixture", "now", (
        MarketBar("2021-01-01", 100, 100, 100, 100, None, 1),
        MarketBar("2021-01-02", 101, 101, 101, 101, None, 1),
        MarketBar("2021-01-03", 102, 102, 102, 102, None, 1),
    ))
    with pytest.raises(Exception, match="adjusted_close unavailable"):
        MarketRegimeTagger(None, RegimePolicy(window_size=3)).tag_series(missing)
    conservative = MarketRegimeTagger(None, RegimePolicy(window_size=4, bull_return_threshold=0.10)).tag_series(series)[0]
    permissive = MarketRegimeTagger(None, RegimePolicy(window_size=4, bull_return_threshold=0.02)).tag_series(series)[0]
    assert conservative.trend_regime == "sideways"
    assert permissive.trend_regime == "bull"


def test_2008_and_2020_dated_paths_execute_real_classifier():
    policy = RegimePolicy(window_size=5, step_size=5, bull_return_threshold=0.05, bear_return_threshold=-0.05, high_volatility_threshold=0.30, low_volatility_threshold=0.12)
    tagger = MarketRegimeTagger(None, policy)
    crisis_2008 = tagger.tag_series(_series(
        ["2008-09-15", "2008-09-16", "2008-09-17", "2008-09-18", "2008-09-19"],
        [1200, 1150, 1100, 1120, 1050],
    ))[0]
    covid_2020 = tagger.tag_series(_series(
        ["2020-03-09", "2020-03-10", "2020-03-11", "2020-03-12", "2020-03-13"],
        [2746, 2882, 2741, 2480, 2711],
    ))[0]
    assert crisis_2008.trend_regime == "bear"
    assert crisis_2008.volatility_regime == "high-volatility"
    assert covid_2020.volatility_regime == "high-volatility"


def test_production_path_uses_canonical_market_data_api(tmp_path: Path):
    class Provider:
        name = "fake"
        def fetch(self, *, symbol, start, end, frequency):
            return _series(_dates(2021, 5), [100, 102, 104, 106, 108], provider="fake")
    api = MarketDataAPI(Provider(), MarketDataCache(tmp_path), {"USA": "^GSPC"})
    labels = MarketRegimeTagger(api, RegimePolicy(window_size=5)).tag_region(region="USA", start=date(2021, 1, 1), end=date(2021, 1, 5))
    assert labels[0].data_source == "fake"
