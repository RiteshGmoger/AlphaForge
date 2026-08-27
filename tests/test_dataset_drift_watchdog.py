import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

from data_fetcher import DataFieldFetcher
from data_fetcher.dataset_drift_watchdog import DatasetDriftWatchdog


NOW = datetime(2026, 8, 15, tzinfo=timezone.utc)


def field(
    field_id: str,
    *,
    dataset: str = "ds1",
    field_type: str = "MATRIX",
    region: str = "USA",
    universe: str = "TOP3000",
    description: str = "field",
) -> dict:
    return {
        "id": field_id,
        "description": description,
        "dataset": {"id": dataset, "name": dataset},
        "category": {"id": "fundamental", "name": "Fundamental"},
        "subcategory": {"id": "company", "name": "Company"},
        "region": region,
        "delay": 1,
        "universe": universe,
        "type": field_type,
        "dateCoverage": 1.0,
        "coverage": 0.8,
        "userCount": 10,
        "alphaCount": 20,
        "themes": [],
    }


class StaticFetcher:
    def __init__(self, live=None, error=None):
        self.live, self.error, self.calls = live, error, []

    def fetch_data_fields(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return self.live


def cache(tmp_path: Path, fields: list[dict], name: str = "data_fields_cache_USA_1_TOP3000.json") -> Path:
    path = tmp_path / name
    path.write_text(json.dumps(fields), encoding="utf-8")
    return path


def types(report) -> list[str]:
    return [finding.drift_type for finding in report.findings]


def test_no_drift_ignores_order_and_volatile_usage_counts(tmp_path: Path):
    cached = [field("b"), field("a")]
    live = [field("a"), field("b")]
    live[0]["userCount"] = 999
    live[0]["alphaCount"] = 888
    report = DatasetDriftWatchdog(StaticFetcher(live), cache_dir=tmp_path).inspect_cache(cache(tmp_path, cached), now=NOW)
    assert report.findings == ()
    assert report.live_metadata_available and report.cache_valid


def test_field_added_removed_and_type_changed_are_structured(tmp_path: Path):
    cached = [field("same"), field("removed")]
    live = [field("same", field_type="STRING"), field("added")]
    report = DatasetDriftWatchdog(StaticFetcher(live), cache_dir=tmp_path).inspect_cache(cache(tmp_path, cached), now=NOW)
    assert types(report) == ["FIELD_ADDED", "FIELD_REMOVED", "FIELD_TYPE_CHANGED"]
    changed = report.findings[-1]
    assert (changed.field, changed.cached_value, changed.live_value) == ("same", "MATRIX", "STRING")
    assert report.has_structural_drift


def test_dataset_added_and_removed_are_detected(tmp_path: Path):
    report = DatasetDriftWatchdog(
        StaticFetcher([field("new", dataset="new_ds")]), cache_dir=tmp_path
    ).inspect_cache(cache(tmp_path, [field("old", dataset="old_ds")]), now=NOW)
    assert types(report) == ["DATASET_ADDED", "DATASET_REMOVED", "FIELD_ADDED", "FIELD_REMOVED"]


def test_region_and_universe_coverage_changes_are_distinct(tmp_path: Path):
    live = [field("x", region="EUR", universe="TOP2500")]
    report = DatasetDriftWatchdog(StaticFetcher(live), cache_dir=tmp_path).inspect_cache(cache(tmp_path, [field("x")]), now=NOW)
    assert types(report) == ["REGION_COVERAGE_CHANGED", "UNIVERSE_COVERAGE_CHANGED"]


def test_staleness_is_separate_and_configurable(tmp_path: Path):
    path = cache(tmp_path, [field("x")])
    old = (NOW - timedelta(days=8)).timestamp()
    os.utime(path, (old, old))
    report = DatasetDriftWatchdog(
        StaticFetcher([field("x")]), cache_dir=tmp_path, stale_after=timedelta(days=7)
    ).inspect_cache(path, now=NOW)
    assert types(report) == ["CACHE_STALE"]
    assert report.is_stale and not report.has_structural_drift


def test_live_failure_and_empty_response_are_not_schema_drift(tmp_path: Path):
    path = cache(tmp_path, [field("x")])
    failed = DatasetDriftWatchdog(StaticFetcher(error=TimeoutError("down")), cache_dir=tmp_path).inspect_cache(path, now=NOW)
    empty = DatasetDriftWatchdog(StaticFetcher([]), cache_dir=tmp_path).inspect_cache(path, now=NOW)
    for report in (failed, empty):
        assert not report.live_metadata_available
        assert not report.has_structural_drift
        assert report.issues[0].startswith("live metadata unavailable")


def test_partial_real_fetch_response_is_not_schema_drift(tmp_path: Path):
    path = cache(tmp_path, [field("x")])
    fetcher = StaticFetcher([field("different")])
    fetcher.last_fetch_complete = False
    report = DatasetDriftWatchdog(fetcher, cache_dir=tmp_path).inspect_cache(path, now=NOW)
    assert not report.live_metadata_available
    assert not report.has_structural_drift
    assert "incomplete" in report.issues[0]


def test_malformed_cache_and_live_response_are_explicit(tmp_path: Path):
    broken = tmp_path / "data_fields_cache_USA_1_TOP3000.json"
    broken.write_text("{bad", encoding="utf-8")
    invalid_cache = DatasetDriftWatchdog(StaticFetcher([field("x")]), cache_dir=tmp_path).inspect_cache(broken, now=NOW)
    assert not invalid_cache.cache_valid and not invalid_cache.findings
    valid = cache(tmp_path, [field("x")])
    invalid_live = DatasetDriftWatchdog(StaticFetcher({"results": []}), cache_dir=tmp_path).inspect_cache(valid, now=NOW)
    assert invalid_live.cache_valid and not invalid_live.live_metadata_available
    assert not invalid_live.has_structural_drift


def test_discovers_actual_filename_shape_without_hardcoded_region_list(tmp_path: Path):
    cache(tmp_path, [field("x", region="ASI", universe="MINVOL1M")], "data_fields_cache_ASI_1_MINVOL1M.json")
    cache(tmp_path, [field("y", region="CHN", universe="TOP2000U")], "data_fields_cache_CHN_1_TOP2000U.json")
    watchdog = DatasetDriftWatchdog(StaticFetcher([field("z")]), cache_dir=tmp_path)
    assert [path.name for path in watchdog.discover_caches()] == [
        "data_fields_cache_ASI_1_MINVOL1M.json",
        "data_fields_cache_CHN_1_TOP2000U.json",
    ]


class Response:
    status_code = 200
    text = ""

    def __init__(self, payload):
        self.payload = payload

    def json(self):
        return self.payload


class Session:
    def __init__(self, live_field):
        self.live_field = live_field
        self.calls = []

    def get(self, url, params):
        self.calls.append((url, dict(params)))
        if url.endswith("/data-sets"):
            return Response({"results": [{"id": "ds1"}]})
        return Response({"results": [self.live_field] if params["page"] == 1 else []})


def test_real_data_field_fetcher_path_is_read_only_and_flags_mock_schema_change(tmp_path: Path):
    path = cache(tmp_path, [field("alpha", field_type="MATRIX")])
    before = path.read_bytes()
    session = Session(field("alpha", field_type="STRING"))
    real_fetcher = DataFieldFetcher(session=session, cache_dir=str(tmp_path))
    report = DatasetDriftWatchdog(real_fetcher, cache_dir=tmp_path).inspect_cache(path, now=NOW)
    assert types(report) == ["FIELD_TYPE_CHANGED"]
    assert path.read_bytes() == before
    assert real_fetcher.data_fields == {}
    assert any(url.endswith("/data-sets") for url, _ in session.calls)
    assert any(url.endswith("/data-fields") for url, _ in session.calls)
    assert report.to_dict()["findings"][0]["drift_type"] == "FIELD_TYPE_CHANGED"
