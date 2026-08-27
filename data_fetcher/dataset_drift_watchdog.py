"""Read-only WorldQuant data-field cache drift detection (Module 4.4)."""
from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable, Optional

from .data_field_fetcher import DataFieldFetcher

_CACHE_NAME = re.compile(r"^data_fields_cache_(?P<region>[A-Za-z0-9]+)_(?P<delay>\d+)_(?P<universe>.+)\.json$")
_FIELD_PROPERTIES = ("type", "description", "region", "universe", "delay", "coverage", "dateCoverage", "category", "subcategory", "dataset")


@dataclass(frozen=True)
class DriftFinding:
    drift_type: str
    severity: str
    region: str
    universe: str
    delay: int
    dataset: Optional[str]
    field: Optional[str]
    property_name: Optional[str]
    cached_value: Any
    live_value: Any
    detected_at: str
    explanation: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class DriftReport:
    cache_path: str
    region: Optional[str]
    universe: Optional[str]
    delay: Optional[int]
    checked_at: str
    cache_age_seconds: Optional[float]
    stale_after_seconds: float
    findings: tuple[DriftFinding, ...]
    issues: tuple[str, ...]
    live_metadata_available: bool
    cache_valid: bool

    @property
    def has_structural_drift(self) -> bool:
        return any(finding.drift_type != "CACHE_STALE" for finding in self.findings)

    @property
    def is_stale(self) -> bool:
        return any(finding.drift_type == "CACHE_STALE" for finding in self.findings)

    def to_dict(self) -> dict[str, Any]:
        result = asdict(self)
        result["has_structural_drift"] = self.has_structural_drift
        result["is_stale"] = self.is_stale
        return result


class DatasetDriftWatchdog:
    """Compare existing field caches with live metadata without refreshing them."""

    def __init__(self, fetcher: DataFieldFetcher, *, cache_dir: str | Path = "constants", stale_after: timedelta = timedelta(days=7)) -> None:
        if stale_after.total_seconds() <= 0:
            raise ValueError("stale_after must be positive")
        self.fetcher = fetcher
        self.cache_dir = Path(cache_dir)
        self.stale_after = stale_after

    def discover_caches(self) -> tuple[Path, ...]:
        return tuple(sorted(self.cache_dir.glob("data_fields_cache_*.json")))

    def inspect_all(self, *, now: Optional[datetime] = None) -> tuple[DriftReport, ...]:
        checked_at = _utc(now)
        return tuple(self.inspect_cache(path, now=checked_at) for path in self.discover_caches())

    def inspect_cache(self, cache_path: str | Path, *, now: Optional[datetime] = None) -> DriftReport:
        path = Path(cache_path)
        checked_at = _utc(now)
        match = _CACHE_NAME.match(path.name)
        if not match:
            return self._invalid_report(path, checked_at, "invalid cache filename")
        region, universe, delay = match.group("region").upper(), match.group("universe"), int(match.group("delay"))
        try:
            cached = _validate_fields(json.loads(path.read_text(encoding="utf-8")), "cache")
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            return self._invalid_report(path, checked_at, f"invalid cache: {exc}", region, universe, delay)
        age_seconds = max(0.0, checked_at.timestamp() - path.stat().st_mtime)
        findings: list[DriftFinding] = []
        if age_seconds > self.stale_after.total_seconds():
            findings.append(self._finding("CACHE_STALE", "warning", region, universe, delay, None, None, None, age_seconds, self.stale_after.total_seconds(), checked_at, "cache age exceeds the configured freshness threshold"))
        try:
            live_raw = self.fetcher.fetch_data_fields(region=region, delay=delay, universe=universe, force_refresh=True, write_cache=False)
            if getattr(self.fetcher, "last_fetch_complete", True) is False:
                raise ValueError("live response is incomplete; structural comparison is unsafe")
            live = _validate_fields(live_raw, "live response")
            if not live:
                raise ValueError("live response is empty; removal cannot be distinguished from provider failure")
        except Exception as exc:
            return DriftReport(str(path), region, universe, delay, checked_at.isoformat(), age_seconds, self.stale_after.total_seconds(), tuple(findings), (f"live metadata unavailable: {type(exc).__name__}: {exc}",), False, True)
        findings.extend(self._compare(cached, live, region, universe, delay, checked_at))
        return DriftReport(str(path), region, universe, delay, checked_at.isoformat(), age_seconds, self.stale_after.total_seconds(), tuple(findings), (), True, True)

    def _compare(self, cached: list[dict[str, Any]], live: list[dict[str, Any]], region: str, universe: str, delay: int, now: datetime) -> list[DriftFinding]:
        findings: list[DriftFinding] = []
        old_fields, new_fields = {field["id"]: field for field in cached}, {field["id"]: field for field in live}
        old_datasets, new_datasets = _dataset_ids(cached), _dataset_ids(live)
        for dataset in sorted(new_datasets - old_datasets):
            findings.append(self._finding("DATASET_ADDED", "info", region, universe, delay, dataset, None, None, None, dataset, now, "dataset appears in live metadata but not the cache"))
        for dataset in sorted(old_datasets - new_datasets):
            findings.append(self._finding("DATASET_REMOVED", "critical", region, universe, delay, dataset, None, None, dataset, None, now, "cached dataset is absent from live metadata"))
        for field_id in sorted(new_fields.keys() - old_fields.keys()):
            findings.append(self._finding("FIELD_ADDED", "info", region, universe, delay, _dataset_id(new_fields[field_id]), field_id, None, None, field_id, now, "field appears in live metadata but not the cache"))
        for field_id in sorted(old_fields.keys() - new_fields.keys()):
            findings.append(self._finding("FIELD_REMOVED", "critical", region, universe, delay, _dataset_id(old_fields[field_id]), field_id, None, field_id, None, now, "cached field is absent from live metadata"))
        for field_id in sorted(old_fields.keys() & new_fields.keys()):
            old, new = old_fields[field_id], new_fields[field_id]
            for property_name in _FIELD_PROPERTIES:
                old_value, new_value = _canonical(old.get(property_name)), _canonical(new.get(property_name))
                if old_value == new_value:
                    continue
                drift_type = {"type": "FIELD_TYPE_CHANGED", "region": "REGION_COVERAGE_CHANGED", "universe": "UNIVERSE_COVERAGE_CHANGED"}.get(property_name, "METADATA_CHANGED")
                findings.append(self._finding(drift_type, "critical" if drift_type == "FIELD_TYPE_CHANGED" else "warning", region, universe, delay, _dataset_id(new) or _dataset_id(old), field_id, property_name, old_value, new_value, now, f"field property {property_name!r} changed"))
        return findings

    @staticmethod
    def _finding(drift_type: str, severity: str, region: str, universe: str, delay: int, dataset: Optional[str], field: Optional[str], property_name: Optional[str], cached_value: Any, live_value: Any, now: datetime, explanation: str) -> DriftFinding:
        return DriftFinding(drift_type, severity, region, universe, delay, dataset, field, property_name, cached_value, live_value, now.isoformat(), explanation)

    def _invalid_report(self, path: Path, now: datetime, issue: str, region: Optional[str] = None, universe: Optional[str] = None, delay: Optional[int] = None) -> DriftReport:
        return DriftReport(str(path), region, universe, delay, now.isoformat(), None, self.stale_after.total_seconds(), (), (issue,), False, False)


def _validate_fields(value: Any, source: str) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        raise ValueError(f"{source} must be a JSON/list array")
    seen: set[str] = set()
    result: list[dict[str, Any]] = []
    for index, field in enumerate(value):
        if not isinstance(field, dict):
            raise ValueError(f"{source} item {index} must be an object")
        field_id = field.get("id")
        if not isinstance(field_id, str) or not field_id.strip():
            raise ValueError(f"{source} item {index} has no valid field id")
        if field_id in seen:
            raise ValueError(f"{source} contains duplicate field id {field_id!r}")
        seen.add(field_id)
        result.append(field)
    return result


def _dataset_id(field: dict[str, Any]) -> Optional[str]:
    dataset = field.get("dataset")
    return dataset.get("id") if isinstance(dataset, dict) and isinstance(dataset.get("id"), str) else None


def _dataset_ids(fields: Iterable[dict[str, Any]]) -> set[str]:
    return {identifier for field in fields if (identifier := _dataset_id(field)) is not None}


def _canonical(value: Any) -> Any:
    if isinstance(value, dict):
        return tuple((key, _canonical(item)) for key, item in sorted(value.items()))
    if isinstance(value, list):
        return tuple(sorted((_canonical(item) for item in value), key=repr))
    return value


def _utc(value: Optional[datetime]) -> datetime:
    result = value or datetime.now(timezone.utc)
    if result.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    return result.astimezone(timezone.utc)
