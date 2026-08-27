"""Module 4.1: deterministic market-window regime labels."""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from datetime import date
from typing import Optional

try:
    from data_fetcher.market_data import MarketDataAPI, MarketSeries
except ImportError:
    from ..data_fetcher.market_data import MarketDataAPI, MarketSeries


@dataclass(frozen=True)
class RegimePolicy:
    window_size: int = 21
    step_size: int = 21
    bull_return_threshold: float = 0.05
    bear_return_threshold: float = -0.05
    high_volatility_threshold: float = 0.30
    low_volatility_threshold: float = 0.12
    annualization_factor: int = 252
    price_basis: str = "adjusted_close"

    def __post_init__(self) -> None:
        if self.window_size < 3 or self.step_size < 1:
            raise ValueError("window_size must be >=3 and step_size >=1")
        if self.bear_return_threshold >= self.bull_return_threshold:
            raise ValueError("bear threshold must be below bull threshold")
        if self.low_volatility_threshold >= self.high_volatility_threshold:
            raise ValueError("low volatility threshold must be below high threshold")


@dataclass(frozen=True)
class RegimeLabel:
    benchmark: str
    region: str
    window_start: str
    window_end: str
    observation_count: int
    cumulative_return: float
    annualized_volatility: float
    trend_regime: str
    volatility_regime: str
    classification: str
    data_source: str
    retrieved_at: str
    frequency: str
    policy: dict

    def to_dict(self) -> dict:
        return asdict(self)


class MarketRegimeTagger:
    """Labels benchmark windows only; never accepts or evaluates alpha data."""

    def __init__(self, market_data: MarketDataAPI, policy: Optional[RegimePolicy] = None) -> None:
        self.market_data = market_data
        self.policy = policy or RegimePolicy()

    def tag_region(self, *, region: str, start: date, end: date, frequency: str = "1d", refresh: bool = False) -> tuple[RegimeLabel, ...]:
        series = self.market_data.get_benchmark(region=region, start=start, end=end, frequency=frequency, refresh=refresh)
        return self.tag_series(series)

    def tag_series(self, series: MarketSeries) -> tuple[RegimeLabel, ...]:
        prices = series.prices(self.policy.price_basis)
        if len(prices) < self.policy.window_size:
            raise ValueError(f"at least {self.policy.window_size} observations are required")
        labels = []
        for start_index in range(0, len(prices) - self.policy.window_size + 1, self.policy.step_size):
            window = prices[start_index:start_index + self.policy.window_size]
            values = [value for _, value in window]
            if any(not math.isfinite(value) or value <= 0 for value in values):
                raise ValueError("window contains missing, non-finite, or non-positive prices")
            daily_returns = [values[index] / values[index - 1] - 1.0 for index in range(1, len(values))]
            cumulative_return = values[-1] / values[0] - 1.0
            mean_return = sum(daily_returns) / len(daily_returns)
            variance = sum((value - mean_return) ** 2 for value in daily_returns) / (len(daily_returns) - 1)
            volatility = math.sqrt(variance * self.policy.annualization_factor)
            trend = (
                "bull" if cumulative_return >= self.policy.bull_return_threshold
                else "bear" if cumulative_return <= self.policy.bear_return_threshold
                else "sideways"
            )
            vol_regime = (
                "high-volatility" if volatility >= self.policy.high_volatility_threshold
                else "low-volatility" if volatility <= self.policy.low_volatility_threshold
                else "normal-volatility"
            )
            labels.append(RegimeLabel(
                benchmark=series.benchmark, region=series.region,
                window_start=window[0][0], window_end=window[-1][0],
                observation_count=len(window), cumulative_return=cumulative_return,
                annualized_volatility=volatility, trend_regime=trend,
                volatility_regime=vol_regime, classification=f"{trend}/{vol_regime}",
                data_source=series.provider, retrieved_at=series.retrieved_at,
                frequency=series.frequency, policy=asdict(self.policy),
            ))
        return tuple(labels)
