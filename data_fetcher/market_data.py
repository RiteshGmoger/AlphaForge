"""Canonical historical market-data access for AlphaForge."""
from __future__ import annotations

import csv
import json
import math
import time
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Optional, Protocol


class MarketDataError(RuntimeError):
    pass


@dataclass(frozen=True)
class MarketBar:
    date: str
    open: Optional[float]
    high: Optional[float]
    low: Optional[float]
    close: float
    adjusted_close: Optional[float]
    volume: Optional[float]


@dataclass(frozen=True)
class MarketSeries:
    symbol: str
    benchmark: str
    region: str
    asset_type: str
    frequency: str
    timezone: Optional[str]
    provider: str
    retrieved_at: str
    bars: tuple[MarketBar, ...]
    integrity_warnings: tuple[str, ...] = ()

    def prices(self, basis: str = "adjusted_close") -> tuple[tuple[str, float], ...]:
        if basis not in {"adjusted_close", "close"}:
            raise ValueError("basis must be adjusted_close or close")
        result = []
        for bar in self.bars:
            value = bar.adjusted_close if basis == "adjusted_close" else bar.close
            if value is None:
                raise MarketDataError(f"{basis} unavailable on {bar.date}")
            result.append((bar.date, value))
        return tuple(result)

    def returns(self, *, method: str = "simple", basis: str = "adjusted_close") -> tuple[tuple[str, float], ...]:
        prices = self.prices(basis)
        if method not in {"simple", "log"}:
            raise ValueError("method must be simple or log")
        output = []
        for index in range(1, len(prices)):
            previous, current = prices[index - 1][1], prices[index][1]
            if previous <= 0 or current <= 0:
                raise MarketDataError("returns require positive prices")
            value = current / previous - 1.0 if method == "simple" else math.log(current / previous)
            output.append((prices[index][0], value))
        return tuple(output)


class MarketDataProvider(Protocol):
    name: str

    def fetch(self, *, symbol: str, start: date, end: date, frequency: str) -> MarketSeries: ...


class YFinanceProvider:
    """Replaceable Yahoo Finance adapter for personal/research usage."""
    name = "yfinance"

    def __init__(self, *, retries: int = 3, backoff_seconds: float = 0.5) -> None:
        self.retries = retries
        self.backoff_seconds = backoff_seconds

    def fetch(self, *, symbol: str, start: date, end: date, frequency: str) -> MarketSeries:
        if end < start:
            raise ValueError("end must not precede start")
        try:
            import yfinance as yf
        except ImportError as exc:
            raise MarketDataError("yfinance is not installed") from exc
        last_error = None
        for attempt in range(self.retries):
            try:
                frame = yf.download(
                    symbol, start=start.isoformat(), end=(end + timedelta(days=1)).isoformat(),
                    interval=frequency, auto_adjust=False, progress=False, threads=False,
                    timeout=20,
                )
                if frame is None or frame.empty:
                    raise MarketDataError(f"empty provider response for {symbol}")
                if getattr(frame.columns, "nlevels", 1) > 1:
                    frame.columns = frame.columns.get_level_values(0)
                bars = []
                for timestamp, row in frame.iterrows():
                    def optional(column):
                        value = row.get(column)
                        return None if value is None or not math.isfinite(float(value)) else float(value)
                    close = optional("Close")
                    if close is None:
                        raise MarketDataError("provider response missing Close")
                    bars.append(MarketBar(
                        date=timestamp.date().isoformat(), open=optional("Open"), high=optional("High"),
                        low=optional("Low"), close=close, adjusted_close=optional("Adj Close"),
                        volume=optional("Volume"),
                    ))
                return MarketSeries(symbol, symbol, "", "index", frequency, str(getattr(frame.index, "tz", None) or "") or None, self.name, datetime.now(timezone.utc).isoformat(), tuple(bars))
            except Exception as exc:
                last_error = exc
                if attempt + 1 < self.retries:
                    time.sleep(self.backoff_seconds * (2 ** attempt))
        raise MarketDataError(f"provider fetch failed for {symbol}: {last_error}") from last_error


DEFAULT_BENCHMARKS = {
    "USA": "^GSPC", "IND": "^NSEI", "EUR": "^STOXX", "GLB": "ACWI",
    "ASI": "^N225", "CHN": "000001.SS",
}


class MarketDataCache:
    """CSV bars plus JSON manifest; separate from Trial Record persistence."""
    _FIELDS = ("date", "open", "high", "low", "close", "adjusted_close", "volume")

    def __init__(self, root: str | Path = "market_data_cache") -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def _paths(self, symbol: str, frequency: str) -> tuple[Path, Path]:
        safe = "".join(character if character.isalnum() else "_" for character in symbol)
        return self.root / f"{safe}_{frequency}.csv", self.root / f"{safe}_{frequency}.json"

    def save(self, series: MarketSeries) -> None:
        data_path, manifest_path = self._paths(series.symbol, series.frequency)
        temp_data, temp_manifest = data_path.with_suffix(".csv.tmp"), manifest_path.with_suffix(".json.tmp")
        with temp_data.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=self._FIELDS)
            writer.writeheader()
            for bar in series.bars:
                writer.writerow(asdict(bar))
        manifest = {key: value for key, value in asdict(series).items() if key != "bars"}
        manifest["row_count"] = len(series.bars)
        temp_manifest.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        temp_data.replace(data_path)
        temp_manifest.replace(manifest_path)

    def load(self, symbol: str, frequency: str) -> Optional[MarketSeries]:
        data_path, manifest_path = self._paths(symbol, frequency)
        if not data_path.exists() or not manifest_path.exists():
            return None
        try:
            metadata = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError) as exc:
            raise MarketDataError(f"invalid cache manifest for {symbol}") from exc
        bars = []
        try:
            with data_path.open(newline="", encoding="utf-8") as handle:
                reader = csv.DictReader(handle)
                if tuple(reader.fieldnames or ()) != self._FIELDS:
                    raise MarketDataError("cache columns do not match canonical schema")
                for row in reader:
                    def number(name: str) -> Optional[float]:
                        return None if row[name] == "" else float(row[name])

                    bars.append(MarketBar(
                        row["date"], number("open"), number("high"), number("low"),
                        float(row["close"]), number("adjusted_close"), number("volume"),
                    ))
        except (KeyError, TypeError, ValueError, OSError) as exc:
            raise MarketDataError(f"invalid cached market data for {symbol}") from exc
        if metadata.get("row_count") != len(bars):
            raise MarketDataError("cache manifest row count mismatch")
        return MarketSeries(symbol, metadata["benchmark"], metadata["region"], metadata["asset_type"], metadata["frequency"], metadata.get("timezone"), metadata["provider"], metadata["retrieved_at"], tuple(bars), tuple(metadata.get("integrity_warnings", ())))


class MarketDataAPI:
    """Canonical provider-independent market history API."""

    def __init__(self, provider: MarketDataProvider, cache: Optional[MarketDataCache] = None, benchmarks: Optional[dict[str, str]] = None) -> None:
        self.provider = provider
        self.cache = cache or MarketDataCache()
        self.benchmarks = dict(DEFAULT_BENCHMARKS if benchmarks is None else benchmarks)

    def get_benchmark(self, *, region: str, start: date, end: date, frequency: str = "1d", refresh: bool = False) -> MarketSeries:
        if region not in self.benchmarks:
            raise ValueError(f"no benchmark configured for region {region}")
        return self.get_history(symbol=self.benchmarks[region], benchmark=self.benchmarks[region], region=region, start=start, end=end, frequency=frequency, refresh=refresh)

    def get_history(self, *, symbol: str, benchmark: str, region: str, start: date, end: date, frequency: str = "1d", refresh: bool = False) -> MarketSeries:
        if end < start:
            raise ValueError("end must not precede start")
        cached = self.cache.load(symbol, frequency)
        if cached and not refresh and cached.bars and cached.bars[0].date <= start.isoformat() and cached.bars[-1].date >= end.isoformat():
            return self._slice(cached, start, end)
        if refresh or not cached or not cached.bars:
            ranges = ((start, end),)
        else:
            cached_start = date.fromisoformat(cached.bars[0].date)
            cached_end = date.fromisoformat(cached.bars[-1].date)
            ranges = tuple(
                candidate
                for candidate in (
                    (start, min(end, cached_start - timedelta(days=1))),
                    (max(start, cached_end + timedelta(days=1)), end),
                )
                if candidate[0] <= candidate[1]
            )

        fetched_parts = [
            self._normalize(
                self.provider.fetch(
                    symbol=symbol, start=range_start, end=range_end, frequency=frequency
                ),
                benchmark,
                region,
            )
            for range_start, range_end in ranges
        ]
        if not fetched_parts:
            return self._slice(cached, start, end)
        latest = fetched_parts[-1]
        combined_bars = (() if refresh or not cached else cached.bars) + tuple(
            bar for part in fetched_parts for bar in part.bars
        )
        normalized = self._normalize(
            MarketSeries(
                symbol, benchmark, region, latest.asset_type, frequency, latest.timezone,
                latest.provider, latest.retrieved_at, combined_bars,
            ),
            benchmark,
            region,
        )
        self.cache.save(normalized)
        return self._slice(normalized, start, end)

    @staticmethod
    def _normalize(series: MarketSeries, benchmark: str, region: str) -> MarketSeries:
        if not series.symbol or not benchmark or not region or not series.provider or not series.frequency:
            raise MarketDataError("market series metadata is incomplete")
        warnings = list(series.integrity_warnings)
        input_dates = [bar.date for bar in series.bars]
        parsed_dates = []
        for raw_date in input_dates:
            try:
                parsed_dates.append(date.fromisoformat(raw_date))
            except (TypeError, ValueError) as exc:
                raise MarketDataError(f"invalid market date: {raw_date!r}") from exc
        if len(set(input_dates)) != len(input_dates):
            warnings.append("duplicate dates normalized using the last observation")
        if parsed_dates != sorted(parsed_dates):
            warnings.append("observations sorted by date during normalization")
        by_date = {bar.date: bar for bar in series.bars}
        bars = tuple(by_date[key] for key in sorted(by_date))
        if not bars:
            raise MarketDataError("market series is empty")
        for bar in bars:
            values = [value for value in (bar.open, bar.high, bar.low, bar.close, bar.adjusted_close) if value is not None]
            if any(not math.isfinite(value) or value <= 0 for value in values):
                raise MarketDataError(f"invalid price on {bar.date}")
            if bar.volume is not None and (not math.isfinite(bar.volume) or bar.volume < 0):
                raise MarketDataError(f"invalid volume on {bar.date}")
            if bar.high is not None and bar.low is not None and bar.high < bar.low:
                raise MarketDataError(f"high below low on {bar.date}")
            if bar.high is not None and bar.high < max(value for value in (bar.open, bar.close) if value is not None):
                raise MarketDataError(f"high inconsistent on {bar.date}")
            if bar.low is not None and bar.low > min(value for value in (bar.open, bar.close) if value is not None):
                raise MarketDataError(f"low inconsistent on {bar.date}")
        for previous, current in zip(bars, bars[1:]):
            gap = (date.fromisoformat(current.date) - date.fromisoformat(previous.date)).days
            if series.frequency == "1d" and gap > 5:
                warnings.append(f"calendar gap {gap} days ending {current.date}")
        return MarketSeries(
            series.symbol, benchmark, region, series.asset_type, series.frequency,
            series.timezone, series.provider, series.retrieved_at, bars,
            tuple(dict.fromkeys(warnings)),
        )

    @staticmethod
    def _slice(series: MarketSeries, start: date, end: date) -> MarketSeries:
        bars = tuple(bar for bar in series.bars if start.isoformat() <= bar.date <= end.isoformat())
        if not bars:
            raise MarketDataError("no cached/fetched observations in requested range")
        return MarketSeries(series.symbol, series.benchmark, series.region, series.asset_type, series.frequency, series.timezone, series.provider, series.retrieved_at, bars, series.integrity_warnings)
