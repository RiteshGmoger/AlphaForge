"""The CSV cache is untrusted input, and this file is what makes that structural (F-05).

``~/Downloads/datasets/`` is outside the repository, outside version control and
user-writable, so §5.3's handling is not negotiable:

1. A **checked-in** manifest maps each expected file to a SHA-256.
2. A file absent from the manifest is never opened. A file whose hash differs is never
   opened; the refusal names the file and raises ``CacheIntegrityFailure``.
3. Manifest updates are a human action with an audit row — **never** automatic on a
   mismatch. There is no code path in B6 that writes a manifest, which is why this
   module opens every file in binary/text *read* mode only (SEC-06).
4. Ids and prose from a CSV are validated exactly as API values are, by calling the
   same validators paging uses.
5. The 286 per-dataset files are never all opened. The rollup comes from ``_index.csv``
   and a dataset's file is opened only once that dataset survives stage 1 (test 4).

If the manifest itself is missing the cache is ``UNAVAILABLE`` — not "trusted by
default". A poisoned CSV that nobody vouched for is the whole failure mode.
"""
from __future__ import annotations

import csv
import io
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping

from .contracts import DatasetSummary
from .errors import CacheIntegrityFailure
from .paging import MAX_TEXT_CHARS, validate_field_id, validate_text
from .reason_codes import ReasonCode
from .snapshot import bytes_hash, content_hash, fp6

#: Where a human puts the vouched-for hashes. Absent ⇒ the cache is unavailable.
DEFAULT_MANIFEST_PATH = Path("constants/csv_cache_manifest.json")
DEFAULT_CACHE_ROOT = Path.home() / "Downloads" / "datasets"
INDEX_FILENAME = "_index.csv"

#: A CSV row is a record, not a document. Same reasoning as ``paging.MAX_TEXT_CHARS``.
MAX_CSV_BYTES = 64 * 1024 * 1024

VERDICT_OK = "OK"
VERDICT_MISMATCH = "MISMATCH"
VERDICT_MISSING = "MISSING"
VERDICT_UNMANIFESTED = "UNMANIFESTED"


@dataclass(frozen=True, slots=True)
class CacheCheck:
    """One verification, as it is written to ``fld_cache_manifest_check``.

    Fingerprints, not hashes, ride the event channel (§10): ``CACHE_MANIFEST_MISMATCH``
    carries ``expected_fp6``/``actual_fp6``.
    """

    path: str
    verdict: str
    expected_fp6: str | None
    actual_fp6: str | None
    checked_at: str
    schema_version: int = 1

    @property
    def readable(self) -> bool:
        return self.verdict == VERDICT_OK


def manifest_hash(manifest: Mapping[str, Any]) -> str:
    """Identity of the vouched-for set, stored on the snapshot it was read under."""
    return content_hash(_entries(manifest))


def _entries(manifest: Mapping[str, Any]) -> dict[str, str]:
    """Accept either ``{"files": {path: {"sha256": ...}}}`` or ``{path: sha256}``."""
    raw = manifest.get("files", manifest) if isinstance(manifest, Mapping) else {}
    entries: dict[str, str] = {}
    for key, value in dict(raw).items():
        if isinstance(value, Mapping):
            digest = value.get("sha256") or value.get("hash") or ""
        else:
            digest = value
        entries[str(key)] = str(digest or "").lower()
    return entries


class CsvCache:
    """A read-only, manifest-gated view of the per-dataset CSV cache.

    ``files_opened`` is a counter rather than a debug aid: test 4 asserts that a full
    funnel run never opens all 286 dataset files, and the only honest way to assert
    that is to count.
    """

    def __init__(
        self,
        root: str | Path = DEFAULT_CACHE_ROOT,
        *,
        manifest_path: str | Path = DEFAULT_MANIFEST_PATH,
        store: Any | None = None,
        on_event: Callable[[str, Mapping[str, Any]], None] | None = None,
    ) -> None:
        self.root = Path(root).expanduser()
        self.manifest_path = Path(manifest_path).expanduser()
        self._store = store
        self._on_event = on_event
        self._manifest: dict[str, str] | None = None
        self._manifest_hash: str | None = None
        self._unreadable: set[str] = set()
        self._index_rows: tuple[dict[str, str], ...] | None = None
        self.files_opened = 0
        if self.manifest_path.is_file():
            try:
                loaded = json.loads(self.manifest_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                self._manifest = None
            else:
                self._manifest = _entries(loaded)
                self._manifest_hash = manifest_hash(loaded)

    # -- status ------------------------------------------------------------

    @property
    def available(self) -> bool:
        """A cache with no manifest is unavailable, never trusted by default."""
        return self._manifest is not None

    @property
    def manifest_digest(self) -> str | None:
        return self._manifest_hash

    @property
    def unreadable(self) -> frozenset[str]:
        """Files marked unreadable for this process lifetime (§24 step 6)."""
        return frozenset(self._unreadable)

    def source(self) -> str:
        return "CSV_CACHE" if self.available else "UNAVAILABLE"

    def manifested_paths(self) -> tuple[str, ...]:
        return tuple(sorted(self._manifest or {}))

    # -- verification ------------------------------------------------------

    def _record(self, check: CacheCheck, *, expected: str | None, actual: str | None) -> None:
        if self._store is not None:
            self._store.insert_manifest_check(
                path=check.path, expected_hash=expected, actual_hash=actual,
                verdict=check.verdict, checked_at=check.checked_at,
            )
        if check.verdict == VERDICT_MISMATCH and self._on_event is not None:
            self._on_event("CACHE_MANIFEST_MISMATCH", {
                "path": check.path,
                "expected_fp6": check.expected_fp6,
                "actual_fp6": check.actual_fp6,
            })

    def check(self, relative_path: str, *, now: str) -> CacheCheck:
        """Verify one file and record the verification, pass or fail.

        Never raises for a bad file: it returns the verdict and marks the file
        unreadable. ``open_text`` is the caller that refuses. Startup (§24 step 6) needs
        to check every file without the first mismatch aborting the sweep.
        """
        name = self._safe_relative(relative_path)
        target = self.root / name
        if self._manifest is None:
            check = CacheCheck(name, VERDICT_UNMANIFESTED, None, None, str(now))
            self._unreadable.add(name)
            self._record(check, expected=None, actual=None)
            return check
        expected = self._manifest.get(name)
        if expected is None:
            check = CacheCheck(name, VERDICT_UNMANIFESTED, None, None, str(now))
            self._unreadable.add(name)
            self._record(check, expected=None, actual=None)
            return check
        if not target.is_file():
            # E-23: a manifest entry with no file is that file's problem, not a
            # startup failure.
            check = CacheCheck(name, VERDICT_MISSING, fp6(expected), None, str(now))
            self._unreadable.add(name)
            self._record(check, expected=expected, actual=None)
            return check
        actual = bytes_hash(target.read_bytes())
        verdict = VERDICT_OK if actual == expected else VERDICT_MISMATCH
        check = CacheCheck(name, verdict, fp6(expected), fp6(actual), str(now))
        if verdict == VERDICT_OK:
            self._unreadable.discard(name)
        else:
            self._unreadable.add(name)
        self._record(check, expected=expected, actual=actual)
        return check

    def verify_all(self, *, now: str) -> tuple[CacheCheck, ...]:
        """§24 step 6. Verifies only *manifested* paths: an unmanifested file on disk
        is not read, so there is nothing to verify about it (E-24)."""
        if self._manifest is None:
            return ()
        return tuple(self.check(name, now=now) for name in self.manifested_paths())

    def _safe_relative(self, relative_path: str) -> str:
        """A manifest key is a name inside the cache root, never a path escape (S-7)."""
        name = str(relative_path).strip().replace("\\", "/").lstrip("/")
        if not name or ".." in Path(name).parts or "\x00" in name:
            raise CacheIntegrityFailure(
                "cache path rejected",
                reason_code=ReasonCode.CACHE_UNAVAILABLE.value,
            )
        return name

    # -- reads -------------------------------------------------------------

    def open_text(self, relative_path: str, *, now: str) -> str:
        """The only way this module reads a file, and it verifies first.

        A file that failed verification stays refused for the process lifetime; §21's
        last row says a cache read is not retried after a mismatch, because the file is
        not trusted again until a human updates the manifest.
        """
        name = self._safe_relative(relative_path)
        if self._manifest is None:
            raise CacheIntegrityFailure(
                "cache manifest is absent, so the cache is unavailable",
                reason_code=ReasonCode.CACHE_UNAVAILABLE.value,
            )
        if name in self._unreadable:
            raise CacheIntegrityFailure(
                "cache file was refused earlier in this process",
                reason_code=ReasonCode.CACHE_UNAVAILABLE.value,
                path=name,
            )
        check = self.check(name, now=now)
        if not check.readable:
            raise CacheIntegrityFailure(
                f"cache file refused: {check.verdict}",
                reason_code=ReasonCode.CACHE_UNAVAILABLE.value,
                path=name,
                expected_fp6=check.expected_fp6,
                actual_fp6=check.actual_fp6,
            )
        target = self.root / name
        if target.stat().st_size > MAX_CSV_BYTES:
            raise CacheIntegrityFailure(
                "cache file exceeds the size cap",
                reason_code=ReasonCode.CACHE_UNAVAILABLE.value,
                path=name,
            )
        self.files_opened += 1
        return target.read_text(encoding="utf-8", errors="replace")

    def dataset_rollup(self, *, now: str) -> tuple[DatasetSummary, ...]:
        """One file — ``_index.csv`` — describes all 286 datasets (§4 rule 2).

        This is the whole reason the cache is usable at all: a rollup costs one verified
        read, while enumerating the cache costs 286 and hands 87k untrusted rows to a
        process that only needed counts.
        """
        summaries: list[DatasetSummary] = []
        for row in self._index(now=now):
            dataset = validate_text(row.get("dataset_id") or row.get("dataset") or "", cap=128).strip()
            if not dataset:
                continue
            summaries.append(DatasetSummary(
                dataset=dataset,
                field_count=_as_int(row.get("field_count")) or 0,
                category=validate_text(row.get("category"), cap=128) or None,
                subcategory=validate_text(row.get("subcategory"), cap=128) or None,
                coverage=_as_float(row.get("coverage")),
                source="CSV_CACHE",
            ))
        return tuple(sorted(summaries, key=lambda item: item.dataset))

    def _index(self, *, now: str) -> tuple[dict[str, str], ...]:
        """``_index.csv``, verified once and then held. Re-verifying it per dataset
        would make the rollup cost grow with the number of datasets opened."""
        if self._index_rows is None:
            text = self.open_text(INDEX_FILENAME, now=now)
            self._index_rows = tuple(dict(row) for row in csv.DictReader(io.StringIO(text)))
        return self._index_rows

    def dataset_file(self, dataset: str, *, now: str) -> str | None:
        """The file name ``_index.csv`` gives for one dataset, or ``None``."""
        wanted = str(dataset)
        for row in self._index(now=now):
            if str(row.get("dataset_id") or row.get("dataset") or "") == wanted:
                name = validate_text(row.get("file"), cap=256).strip()
                return name or None
        return None

    def dataset_fields(self, dataset: str, *, now: str, file_name: str | None = None) -> tuple[dict[str, Any], ...]:
        """Open exactly one dataset's file, and only when the caller has a reason to.

        Ids and prose are validated here with the same functions the API path uses
        (§5.3 rule 4), so a poisoned CSV cannot inject a field id shaped like a path or
        a description the size of a prompt.
        """
        name = file_name or self.dataset_file(dataset, now=now)
        if not name:
            return ()
        text = self.open_text(name, now=now)
        rows: list[dict[str, Any]] = []
        for row in csv.DictReader(io.StringIO(text)):
            raw_id = row.get("field_id") or row.get("id")
            if raw_id in (None, ""):
                continue
            rows.append({
                "id": validate_field_id(raw_id),
                "description": validate_text(row.get("field_name") or row.get("description"), cap=MAX_TEXT_CHARS),
                "type": validate_text(row.get("type"), cap=32).upper() or "UNKNOWN",
                "dataset": str(dataset),
                "category": validate_text(row.get("category"), cap=128) or None,
                "subcategory": validate_text(row.get("subcategory"), cap=128) or None,
                "coverage": _as_float(row.get("coverage")),
                "turnover": _as_float(row.get("turnover")),
                "userCount": _as_int(row.get("user_count") or row.get("userCount")),
                "alphaCount": _as_int(row.get("alpha_count") or row.get("alphaCount")),
                "pyramidMultiplier": _as_float(row.get("pyramid_multiplier") or row.get("pyramidMultiplier")),
            })
        return tuple(rows)


def _as_int(value: Any) -> int | None:
    """``None`` means the cache did not say. It never means zero."""
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def _as_float(value: Any) -> float | None:
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return None


__all__ = [
    "CacheCheck", "CsvCache", "DEFAULT_CACHE_ROOT", "DEFAULT_MANIFEST_PATH",
    "INDEX_FILENAME", "VERDICT_MISMATCH", "VERDICT_MISSING", "VERDICT_OK",
    "VERDICT_UNMANIFESTED", "manifest_hash",
]





