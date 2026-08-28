"""The catalogue: 87k fields behind a pinned, hashed, replayable snapshot (F-01).

Two sources and one rule about them (§4). The live API is primary because server-side
filtering means B6 never handles 87k rows locally; the CSV cache is the fallback; and if
neither is usable the answer is ``UNAVAILABLE``. **The 240-row JSON cache in
``constants/`` is never presented as the catalogue** — that substitution is the exact bug
B0's G-checks exist to catch.

After ``snapshot()`` returns, the funnel touches no network at all. ``page()`` and
``field()`` read the stored pin, which is what makes stages 2, 3 and 6 pure and the whole
run replayable (§9.1).

Requests are **metered, never unmetered** (§3.1). Read-only ``/data-fields`` GETs ride
:class:`MeteredReadTransport`, which passes them through the Quartermaster's own HTTP
path and feeds the response headers to its rate-limit ledger — while never touching a
reservation, so a catalogue read cannot consume simulation quota. B6_EXPANDED §1.4 row 1
records that whether read-only GETs *must* pass through the Quartermaster is unresolved
by platform documentation; this is the conservative reading of it.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Callable, Mapping, Sequence
from uuid import uuid4

from core.compliance.untrusted_text import wrap
from core.worldquant.capability_profile import PROFILE_VERSION

from .cache_integrity import CsvCache
from .contracts import (
    CatalogueSnapshot,
    DataFieldDetails,
    DataFieldRecord,
    DatasetSummary,
    FieldScope,
    ThemeRef,
    WrappedText,
)
from .errors import (
    B6Error,
    CacheIntegrityFailure,
    Cancelled,
    CatalogueUnavailable,
    FieldNotInSnapshot,
    RequestBudgetExhausted,
    ScopeRequired,
    SnapshotTampered,
)
from .field_store import FieldStore
from .paging import (
    DEFAULT_LIMIT,
    PLATFORM_MAX_LIMIT,
    RequestBudget,
    TransportFailure,
    fetch_pages,
    validate_field_id,
    validate_record_size,
    validate_text,
)
from .reason_codes import ReasonCode
from .snapshot import snapshot_hash

DATA_FIELDS_URL = "https://api.worldquantbrain.com/data-fields"

#: Descriptions are prose from an untrusted source, so they are capped before wrapping.
MAX_DESCRIPTION_CHARS = 4000


class MeteredReadTransport:
    """A read-only ``GET`` façade over the Quartermaster (conservative routing).

    What it does: sends the GET through the Quartermaster's authenticated transport and
    hands the response headers to its rate-limit ledger, so a catalogue sweep is visible
    to the same capacity accounting as everything else.

    What it deliberately does **not** do: reserve, submit, or record an attempt. Reading
    metadata is not a simulation, and a read that decremented simulation quota would make
    the funnel compete with the thing it exists to feed.
    """

    def __init__(self, quartermaster: Any) -> None:
        self._quartermaster = quartermaster
        self.request_count = 0

    def get(self, url: str, *, params: Mapping[str, Any] | None = None) -> Any:
        self.request_count += 1
        response = self._quartermaster._http_request("GET", str(url), params=dict(params or {}))
        headers = getattr(response, "headers", None)
        if headers:
            try:
                self._quartermaster.observe_headers(headers)
            except Exception:  # a ledger write must never fail a read
                pass
        status = int(getattr(response, "status_code", 200) or 200)
        if status != 200:
            # B6 never parses ``Retry-After`` (E-25). A 429 is reported unhonoured, so
            # paging refuses to re-issue it until a transport that owns B2's backoff
            # says the wait happened.
            raise TransportFailure(
                "data-fields GET failed",
                status_code=status,
                transient=status >= 500,
                retry_after_honoured=False,
            )
        return response


def _identifier(value: Any) -> str | None:
    """A platform field can be a string or a ``{"id": ..., "name": ...}`` object."""
    if value is None:
        return None
    if isinstance(value, Mapping):
        found = value.get("id") or value.get("name")
        return None if found in (None, "") else validate_text(found, cap=128)
    text = validate_text(value, cap=128).strip()
    return text or None


def _number(value: Any) -> float | None:
    """``None`` stays ``None``. §6.2: there is no default for a metadata field."""
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _count(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _themes(value: Any) -> tuple[ThemeRef, ...]:
    rows: list[ThemeRef] = []
    for item in value or ():
        if isinstance(item, Mapping):
            rows.append(ThemeRef(
                str(_identifier(item.get("id")) or ""),
                validate_text(item.get("name"), cap=256),
                _number(item.get("multiplier")),
            ))
        else:
            name = validate_text(item, cap=256)
            if name:
                rows.append(ThemeRef(name, name, None))
    return tuple(rows)


def _reported_scope(row: Mapping[str, Any], requested: FieldScope) -> FieldScope:
    """Keep the scope the platform reported, not the one we asked for.

    E-32 depends on this: a field whose ``delay`` differs from the scope's is rejected
    as ``UNAVAILABLE_IN_SCOPE``, and that comparison is only possible if the reported
    value survived ingestion uncoerced.
    """
    delay = _count(row.get("delay"))
    return FieldScope(
        instrument_type=str(_identifier(row.get("instrumentType")) or requested.instrument_type),
        region=str(_identifier(row.get("region")) or requested.region),
        delay=requested.delay if delay is None else delay,
        universe=str(_identifier(row.get("universe")) or requested.universe),
    )


def record_from_mapping(
    row: Mapping[str, Any], *, scope: FieldScope, source: str, snapshot_id: str = "",
) -> DataFieldRecord:
    """Turn one untrusted platform row into a record, wrapping its prose at the door.

    Wrapping happens **here**, at ingest, and not later at the prompt: a description that
    reaches a record raw can reach a model raw through some path nobody audited.

    The two size refusals of §28 are also applied here, in that order — record first, then
    description — because the row-level cap is the only one that can see a row whose bulk is
    spread across many individually-legal fields.
    """
    validate_record_size(row)
    field_id = validate_field_id(row.get("id") or row.get("field_id") or row.get("fieldId"))
    description = validate_text(
        row.get("description") if row.get("description") not in (None, "") else row.get("name"),
        cap=MAX_DESCRIPTION_CHARS,
        refuse=True,
        what="field description",
    )
    wrapped = WrappedText(wrap(description, source="worldquant-data-fields", kind="field-description"))
    dataset = _identifier(row.get("dataset")) or _identifier(row.get("dataSet")) or ""
    return DataFieldRecord(
        field_id=field_id,
        description_wrapped=wrapped,
        type=(validate_text(row.get("type"), cap=32).upper() or "UNKNOWN"),
        dataset=str(dataset),
        category=_identifier(row.get("category")),
        subcategory=_identifier(row.get("subcategory")),
        coverage=_number(row.get("coverage")),
        turnover=_number(row.get("turnover")),
        user_count=_count(row.get("userCount") if row.get("userCount") is not None else row.get("user_count")),
        alpha_count=_count(row.get("alphaCount") if row.get("alphaCount") is not None else row.get("alpha_count")),
        pyramid_multiplier=_number(
            row.get("pyramidMultiplier") if row.get("pyramidMultiplier") is not None
            else row.get("pyramid_multiplier")
        ),
        themes=_themes(row.get("themes")),
        scope=_reported_scope(row, scope),
        source=str(source),
        snapshot_id=str(snapshot_id),
        available_tiers=tuple(
            validate_text(item, cap=64) for item in (row.get("available_tiers") or ())
        ),
    )


#: Filters ``/data-fields`` accepts. An unrecognised key is refused rather than dropped:
#: a snapshot whose ``filters_applied`` claims a narrowing the request never made is
#: worse than no snapshot, because every count downstream is then wrong by an unknown
#: amount.
PAGE_FILTER_KEYS: tuple[str, ...] = ("category", "subcategory", "data_set", "search", "order")

#: How many per-dataset CSV files one fallback snapshot may open. §4 rule 2 forbids
#: loading all 286; a fallback that needs more datasets than this is ``PARTIAL`` and says
#: so, rather than quietly reading the whole cache.
MAX_CACHE_DATASETS = 16


def _scope_payload(scope: FieldScope) -> dict[str, Any]:
    """The scope as it rides an event: four values, no credentials, no URL (§10)."""
    return {
        "instrument_type": scope.instrument_type, "region": scope.region,
        "delay": scope.delay, "universe": scope.universe,
    }


def _require_scope(scope: Any) -> FieldScope:
    """All four components, always (§9.4's reasoning applies to the catalogue too)."""
    if not isinstance(scope, FieldScope):
        raise ScopeRequired("a full FieldScope is required", reason_code="SCOPE_REQUIRED")
    missing = [
        name for name, value in (
            ("instrument_type", scope.instrument_type), ("region", scope.region),
            ("universe", scope.universe),
        ) if not str(value or "").strip()
    ]
    if scope.delay is None:
        missing.append("delay")
    if missing:
        raise ScopeRequired(
            "scope is incomplete", reason_code="SCOPE_REQUIRED", missing=",".join(missing)
        )
    return scope


class FieldCatalogue:
    """§9.1's six methods, and the boundary between "network" and "pinned".

    ``snapshot()`` is the only method that can reach the platform. Everything else reads
    the row ``snapshot()`` wrote, which is what lets the funnel claim purity for stages 2,
    3 and 6 and lets ``replay()`` mean anything.

    The two sources are tried in the order §4 fixes: live API, then the manifest-gated CSV
    cache, then ``UNAVAILABLE``. One exception, from §11: an ``AUTH_REQUIRED`` live failure
    does **not** fall through to the cache. §11 says to abort the snapshot as
    ``UNAVAILABLE`` on an auth failure, and a snapshot that quietly succeeded from a
    different source would hide the fact that the session needs attention.
    """

    def __init__(
        self,
        store: FieldStore,
        *,
        fetcher: Any | None = None,
        transport: Any | None = None,
        cache: CsvCache | None = None,
        clock: Callable[[], str] | None = None,
        on_event: Callable[[str, Mapping[str, Any]], None] | None = None,
        profile_version: str = PROFILE_VERSION,
        max_cache_datasets: int = MAX_CACHE_DATASETS,
    ) -> None:
        self._store = store
        self._fetcher = fetcher
        self._transport = transport
        self._cache = cache
        self._clock = clock
        self._on_event = on_event
        self._profile_version = str(profile_version)
        self._max_cache_datasets = int(max_cache_datasets)

    # -- plumbing ----------------------------------------------------------

    def _now(self) -> str:
        """A clock is injected. ``catalogue.py`` is not pure, but it is still testable,
        and a stored ``taken_at`` that moves between runs breaks replay comparisons."""
        if self._clock is not None:
            return str(self._clock())
        return datetime.now(timezone.utc).isoformat(timespec="seconds")

    def _emit(self, name: str, payload: Mapping[str, Any]) -> None:
        if self._on_event is not None:
            self._on_event(name, dict(payload))

    @staticmethod
    def _clean_filters(filters: Mapping[str, Any] | None) -> dict[str, Any]:
        query: dict[str, Any] = {}
        for key, value in dict(filters or {}).items():
            name = str(key)
            if name not in PAGE_FILTER_KEYS:
                raise ValueError(f"unsupported data-fields filter: {name}")
            if value not in (None, ""):
                query[name] = value
        return query

    def _live_fetch(self, *, scope: FieldScope) -> Callable[..., Any]:
        """Bind one page call. ``fetch_pages`` owns offset, limit, retries, the budget and
        the filters, and passes the filters back in as keywords."""
        fetcher = self._fetcher

        def fetch(*, offset: int, limit: int, **rest: Any) -> Any:
            return fetcher.page_data_fields(
                region=scope.region,
                delay=scope.delay,
                universe=scope.universe,
                instrument_type=scope.instrument_type,
                offset=offset,
                limit=limit,
                transport=self._transport,
                **dict(rest),
            )

        return fetch

    # -- §9.1 snapshot -----------------------------------------------------

    def snapshot(
        self,
        *,
        scope: FieldScope,
        filters: Mapping[str, Any] | None = None,
        request_budget: int = 200,
        prefer: str = "LIVE_API",
        allow_partial: bool = True,
        limit: int = DEFAULT_LIMIT,
        cancelled: Callable[[], bool] | None = None,
        correlation_id: str | None = None,
    ) -> CatalogueSnapshot:
        """Pin the catalogue once, terminally, with evidence either way.

        Whatever happens — completion, drift, budget exhaustion, an unusable source — a
        ``fld_snapshot`` row reaches a terminal status before this returns or raises. A
        half-open ``RUNNING`` row surviving a failure is what §24 step 3 has to clean up,
        so the only way one exists is a crash.
        """
        scope = _require_scope(scope)
        if int(request_budget) < 1:
            raise ValueError("request_budget must be at least 1")
        if not 1 <= int(limit) <= PLATFORM_MAX_LIMIT:
            # Checked here as well as in ``fetch_pages`` so that a caller's mistake raises
            # *before* the pin is opened: everything inside the try below is turned into a
            # typed, scrubbed refusal, and a ``ValueError`` about an argument is not a
            # catalogue failure and must not be dressed up as one.
            raise ValueError(f"limit must be between 1 and {PLATFORM_MAX_LIMIT}")

        query = self._clean_filters(filters)
        snapshot_id = uuid4().hex
        budget = RequestBudget(max_requests=int(request_budget))
        correlation = str(correlation_id or snapshot_id)
        prefer = str(prefer or "LIVE_API").upper()
        source = "CSV_CACHE" if prefer == "CSV_CACHE" else "LIVE_API"
        taken_at = self._now()
        manifest_digest = self._cache.manifest_digest if self._cache is not None else None

        self._store.begin_snapshot(
            snapshot_id=snapshot_id,
            taken_at=taken_at,
            source=source,
            scope=scope,
            filters=query,
            profile_version=self._profile_version,
            cache_manifest_hash=manifest_digest,
        )
        self._emit("CATALOGUE_SNAPSHOT_STARTED", {
            "snapshot_id": snapshot_id,
            "scope": _scope_payload(scope),
            "budget_max_requests": budget.max_requests,
            "correlation_id": correlation,
        })

        refusal: B6Error | None = None
        try:
            if source == "LIVE_API":
                return self._snapshot_live(
                    snapshot_id=snapshot_id, scope=scope, query=query, budget=budget,
                    limit=limit, allow_partial=allow_partial, cancelled=cancelled,
                    correlation=correlation, taken_at=taken_at,
                )
            return self._snapshot_cache(
                snapshot_id=snapshot_id, scope=scope, query=query, budget=budget,
                allow_partial=allow_partial, correlation=correlation, taken_at=taken_at,
            )
        except Cancelled:
            # §11: a cancelled snapshot is UNAVAILABLE, never silently COMPLETE.
            self._fail_if_open(
                snapshot_id, ReasonCode.CANCELLED.value, "cancelled between pages",
                budget.used, correlation,
            )
            raise
        except (CacheIntegrityFailure, CatalogueUnavailable) as failure:
            # These two are normally raised by a path that has already closed the pin, which
            # is why they were re-raised untouched. "Normally" was not "always": a per-dataset
            # CSV file that failed verification part-way through the ingest raised straight
            # through this clause and left the row ``RUNNING`` for ever — a fake crash for §24
            # step 3 to find, and worse, ``RUNNING`` is the one status under which the triggers
            # allow a ``fld_snapshot_field`` INSERT, so a stale one is a writable snapshot
            # sitting in the database. Found by the §35.1 adversarial pass (attempt 6).
            self._fail_if_open(
                snapshot_id, failure.reason_code, str(failure) or "catalogue ingest refused",
                budget.used, correlation,
            )
            raise
        except B6Error as failure:
            # Every other B6 refusal keeps its own type and reason code — a caller that
            # catches ``PagingInconsistent`` must still get one — but the pin is closed with
            # the reason that actually stopped it rather than a generic one.
            self._fail_if_open(
                snapshot_id, failure.reason_code, str(failure) or "catalogue ingest refused",
                budget.used, correlation,
            )
            raise
        except Exception as failure:
            self._fail_if_open(
                snapshot_id, ReasonCode.CATALOGUE_UNAVAILABLE.value,
                "catalogue ingest failed", budget.used, correlation,
            )
            # §19 rule 3, SEC-05/07/18: a transport's own exception is not a B6 refusal and
            # has never been scrubbed. The §35.1 adversarial pass raised
            # ``RuntimeError("GET https://…?token=… Cookie: …")`` from a fetcher and read the
            # session token straight out of the exception that escaped ``snapshot()`` — the
            # event channel and the ``fld_snapshot`` row were clean, and the exception was
            # not. It is replaced by a typed refusal.
            #
            # None of the original text is carried, not even scrubbed. ``scrub`` removes what
            # it can *name* — a URL, a cookie, a ``token=`` — and the same probe showed it
            # leaving ``body: {'user':'ratan', …`` behind, because no regex can tell which
            # fragments of an arbitrary string are response body. §19 rule 3 forbids the body,
            # so the only honest message is B6's own. The failure's *type* is kept as a detail
            # because that is the part a maintainer needs and the part that carries nothing.
            refusal = CatalogueUnavailable(
                "the catalogue transport failed",
                reason_code=ReasonCode.CATALOGUE_UNAVAILABLE.value,
                failure_type=type(failure).__name__,
            )
        # Raised *outside* the handler on purpose. ``raise … from None`` sets
        # ``__suppress_context__``, which is enough for anything that renders a traceback, but
        # it leaves ``__context__`` itself pointing at the original exception — so a caller
        # that walks the chain by attribute could still read the unscrubbed message out of it.
        # Here no exception is being handled, so the chain is empty rather than merely hidden.
        raise refusal

    def _fail_if_open(
        self, snapshot_id: str, reason_code: str, detail: str, requests_used: int,
        correlation: str,
    ) -> None:
        """:meth:`_fail`, but only for a pin nobody has closed yet.

        The guard is what makes it safe to put a close on every exit from :meth:`snapshot`:
        a path that already closed the pin honestly must not have a second, vaguer reason
        written over it, nor a second ``CATALOGUE_SNAPSHOT_UNAVAILABLE`` emitted for one
        snapshot.
        """
        row = self._store.snapshot_row(str(snapshot_id))
        if row is None or str(row.get("status") or "") != "RUNNING":
            return
        self._fail(snapshot_id, reason_code, detail, requests_used, correlation)

    def _fail(
        self, snapshot_id: str, reason_code: str, detail: str, requests_used: int,
        correlation: str,
    ) -> None:
        """Close a pin that never became usable, then say so on the event channel."""
        try:
            self._store.close_snapshot_without_fields(
                snapshot_id=snapshot_id, status="UNAVAILABLE",
                partial_reason=detail, request_count=int(requests_used),
            )
        except Exception:
            pass  # §24 step 3 reconciles a row this could not close
        self._emit("CATALOGUE_SNAPSHOT_UNAVAILABLE", {
            "snapshot_id": snapshot_id, "reason_code": reason_code,
            "requests_used": int(requests_used), "correlation_id": correlation,
        })

    # -- live ingest -------------------------------------------------------

    def _snapshot_live(
        self, *, snapshot_id: str, scope: FieldScope, query: Mapping[str, Any],
        budget: RequestBudget, limit: int, allow_partial: bool,
        cancelled: Callable[[], bool] | None, correlation: str, taken_at: str,
    ) -> CatalogueSnapshot:
        """Page the platform, and fall back to the cache only where §11 permits it."""
        if self._fetcher is None:
            return self._fallback_or_fail(
                snapshot_id=snapshot_id, scope=scope, query=query, budget=budget,
                allow_partial=allow_partial, correlation=correlation, taken_at=taken_at,
                reason_code=ReasonCode.CATALOGUE_UNAVAILABLE.value,
                detail="no live catalogue transport is configured",
            )
        try:
            outcome = fetch_pages(
                self._live_fetch(scope=scope),
                snapshot_id=snapshot_id,
                budget=budget,
                filters=query,
                limit=limit,
                on_event=self._on_event,
                cancelled=cancelled,
            )
        except CatalogueUnavailable as failure:
            if failure.reason_code == ReasonCode.AUTH_REQUIRED.value:
                # §11: abort as UNAVAILABLE. Never re-authenticate from inside B6, and
                # never let a different source make an expired session look healthy.
                self._fail(
                    snapshot_id, ReasonCode.AUTH_REQUIRED.value,
                    "the platform refused the catalogue request", budget.used, correlation,
                )
                raise
            return self._fallback_or_fail(
                snapshot_id=snapshot_id, scope=scope, query=query, budget=budget,
                allow_partial=allow_partial, correlation=correlation, taken_at=taken_at,
                reason_code=failure.reason_code, detail=str(failure),
            )

        if outcome.status == "PARTIAL" and not outcome.rows:
            # §4 rule 2, on the path that does not raise. ``fetch_pages`` reports a page
            # that never arrived as ``PARTIAL`` rather than raising, so a persistently
            # failing 5xx used to end here as a ``PARTIAL`` pin of *zero* rows whose
            # ``source()`` still claimed ``LIVE_API`` — the cache that could have answered
            # was never opened, and the ordering §4 fixes was skipped in the one case it
            # exists for. A sweep that pinned no row at all did not partially succeed: the
            # live API did not answer, so the next source is the cache and then
            # ``UNAVAILABLE``. A sweep that *did* pin rows stays ``PARTIAL`` — mixing two
            # sources into one pin is not a fallback, and a snapshot has one ``source``.
            return self._fallback_or_fail(
                snapshot_id=snapshot_id, scope=scope, query=query, budget=budget,
                allow_partial=allow_partial, correlation=correlation, taken_at=taken_at,
                reason_code=outcome.reason_code or ReasonCode.CATALOGUE_UNAVAILABLE.value,
                detail=outcome.partial_reason or "the live catalogue returned no page",
            )

        if outcome.status == "DRIFTED":
            self._store.close_snapshot_without_fields(
                snapshot_id=snapshot_id, status="DRIFTED",
                partial_reason=outcome.partial_reason or "reported total changed mid-sweep",
                request_count=outcome.requests_used,
            )
            if not allow_partial:
                raise CatalogueUnavailable(
                    "catalogue drifted mid-sweep", reason_code=ReasonCode.DRIFT_DETECTED.value,
                )
            return self._stored(snapshot_id)

        records = tuple(
            record_from_mapping(row, scope=scope, source="LIVE_API", snapshot_id=snapshot_id)
            for row in outcome.rows
        )
        return self._finish(
            snapshot_id=snapshot_id, records=records, status=outcome.status,
            reported_total_first_page=outcome.reported_total_first_page,
            drift_detected=outcome.drift_detected, request_count=outcome.requests_used,
            partial_reason=outcome.partial_reason, correlation=correlation,
            allow_partial=allow_partial, reason_code=outcome.reason_code,
        )

    def _fallback_or_fail(
        self, *, snapshot_id: str, scope: FieldScope, query: Mapping[str, Any],
        budget: RequestBudget, allow_partial: bool, correlation: str, taken_at: str,
        reason_code: str, detail: str,
    ) -> CatalogueSnapshot:
        """§4 rule 3: the cache, or ``UNAVAILABLE``. Never the 240-row JSON cache."""
        if self._cache is None or not self._cache.available:
            self._fail(snapshot_id, reason_code, detail, budget.used, correlation)
            raise CatalogueUnavailable(
                "neither the live catalogue nor the CSV cache is usable",
                reason_code=ReasonCode.CATALOGUE_UNAVAILABLE.value,
            )
        return self._snapshot_cache(
            snapshot_id=snapshot_id, scope=scope, query=query, budget=budget,
            allow_partial=allow_partial, correlation=correlation, taken_at=taken_at,
        )

    # -- cache ingest ------------------------------------------------------

    def _snapshot_cache(
        self, *, snapshot_id: str, scope: FieldScope, query: Mapping[str, Any],
        budget: RequestBudget, allow_partial: bool, correlation: str, taken_at: str,
    ) -> CatalogueSnapshot:
        """Build a pin from the manifest-gated cache, opening as few files as possible.

        The rollup comes from ``_index.csv`` alone. Per-dataset files are opened only for
        the datasets this snapshot actually needs, and never more than
        ``max_cache_datasets`` of them: §4 rule 2 forbids loading all 286, so a fallback
        that would have to is ``PARTIAL`` and names the cap in its reason.
        """
        cache = self._cache
        if cache is None or not cache.available:
            self._fail(
                snapshot_id, ReasonCode.CACHE_UNAVAILABLE.value,
                "the CSV cache has no manifest", budget.used, correlation,
            )
            raise CatalogueUnavailable(
                "the CSV cache is unavailable", reason_code=ReasonCode.CACHE_UNAVAILABLE.value,
            )
        try:
            rollup = cache.dataset_rollup(now=taken_at)
        except CacheIntegrityFailure as failure:
            self._fail(
                snapshot_id, failure.reason_code, "the cache index failed verification",
                budget.used, correlation,
            )
            raise

        wanted = self._cache_datasets(rollup, query)
        capped = wanted[: self._max_cache_datasets]
        partial_reason: str | None = None
        if len(capped) < len(wanted):
            partial_reason = (
                f"cache fallback read {len(capped)} of {len(wanted)} datasets"
                f" (cap {self._max_cache_datasets})"
            )

        records: list[DataFieldRecord] = []
        for dataset in capped:
            for row in cache.dataset_fields(dataset, now=taken_at):
                records.append(record_from_mapping(
                    row, scope=scope, source="CSV_CACHE", snapshot_id=snapshot_id,
                ))
        return self._finish(
            snapshot_id=snapshot_id, records=tuple(records),
            status="PARTIAL" if partial_reason else "COMPLETE",
            reported_total_first_page=None, drift_detected=False,
            request_count=budget.used, partial_reason=partial_reason,
            correlation=correlation, allow_partial=allow_partial,
            reason_code=None, source="CSV_CACHE",
            dataset_count=len(rollup) or len(capped),
        )

    @staticmethod
    def _cache_datasets(
        rollup: Sequence[DatasetSummary], query: Mapping[str, Any],
    ) -> tuple[str, ...]:
        """Narrow the rollup by whatever the caller filtered on, in a stable order."""
        wanted = str(query.get("data_set") or "").strip()
        category = str(query.get("category") or "").strip()
        subcategory = str(query.get("subcategory") or "").strip()
        names: list[str] = []
        for summary in rollup:
            if wanted and summary.dataset != wanted:
                continue
            if category and (summary.category or "") != category:
                continue
            if subcategory and (summary.subcategory or "") != subcategory:
                continue
            names.append(summary.dataset)
        return tuple(sorted(names))

    # -- terminal write ----------------------------------------------------

    def _finish(
        self, *, snapshot_id: str, records: Sequence[DataFieldRecord], status: str,
        reported_total_first_page: int | None, drift_detected: bool, request_count: int,
        partial_reason: str | None, correlation: str, allow_partial: bool,
        reason_code: str | None, source: str | None = None,
        dataset_count: int | None = None,
    ) -> CatalogueSnapshot:
        """One transaction: the field rows and the terminal status (§23.1 row 2).

        ``complete_snapshot`` may return a *different* id — an identical catalogue is
        already pinned, and storing the same content twice would make "which snapshot did
        this run use" ambiguous for no gain. The returned snapshot is therefore read back
        from whichever id is in force, never assembled from local variables.
        """
        digest = snapshot_hash(records)
        datasets = (
            dataset_count if dataset_count is not None
            else len({record.dataset for record in records})
        )
        effective = self._store.complete_snapshot(
            snapshot_id=snapshot_id,
            status=status,
            fields=list(records),
            snapshot_hash=digest,
            dataset_count=int(datasets),
            reported_total_first_page=reported_total_first_page,
            drift_detected=bool(drift_detected),
            request_count=int(request_count),
            partial_reason=partial_reason,
            source=source,
        )
        if status == "PARTIAL":
            self._emit("CATALOGUE_SNAPSHOT_UNAVAILABLE", {
                "snapshot_id": effective,
                "reason_code": reason_code or ReasonCode.CATALOGUE_UNAVAILABLE.value,
                "requests_used": int(request_count), "correlation_id": correlation,
            })
        else:
            self._emit("CATALOGUE_SNAPSHOT_COMPLETED", {
                "snapshot_id": effective, "field_count": len(records),
                "snapshot_hash": digest, "requests_used": int(request_count),
                "correlation_id": correlation,
            })
        if status == "PARTIAL" and not allow_partial:
            raise RequestBudgetExhausted(
                partial_reason or "catalogue sweep ended early",
                reason_code=reason_code or ReasonCode.REQUEST_BUDGET_EXHAUSTED.value,
                snapshot_id=effective,
            )
        return self._stored(effective)

    def _stored(self, snapshot_id: str) -> CatalogueSnapshot:
        row = self._store.snapshot_row(snapshot_id)
        if row is None:
            raise CatalogueUnavailable(
                "snapshot row is missing", reason_code=ReasonCode.CATALOGUE_UNAVAILABLE.value,
            )
        return snapshot_from_row(row)

    # -- §9.1 reads (no network) -------------------------------------------

    def page(
        self, *, snapshot_id: str, offset: int = 0, limit: int = DEFAULT_LIMIT,
    ) -> tuple[DataFieldRecord, ...]:
        """Read the **stored** snapshot. This method cannot reach the network.

        ``limit`` is capped at the platform's 50 even here, so a caller that pages the
        pin and a caller that paged the API see the same window sizes and the funnel's
        counts are comparable between a live run and a replay.
        """
        if int(offset) < 0:
            raise ValueError("offset cannot be negative")
        if not 1 <= int(limit) <= PLATFORM_MAX_LIMIT:
            raise ValueError(f"limit must be between 1 and {PLATFORM_MAX_LIMIT}")
        rows = self._store.snapshot_fields(str(snapshot_id))
        window = rows[int(offset): int(offset) + int(limit)]
        return tuple(record_from_row(row) for row in window)

    def all_fields(self, snapshot_id: str) -> tuple[DataFieldRecord, ...]:
        """Every pinned row, in ``field_id`` order. Deterministic input for stage 1.

        The row count is checked against the ``field_count`` that closing the snapshot
        recorded, because this is the read the §35.1 adversarial pass rode in on: a field
        appended to ``fld_snapshot_field`` after the pin closed was returned here as though
        it had been fetched, and it reached a shortlist. ``trg_snapshot_field_immutable_insert``
        now refuses that write, so this check is the second layer — it catches a pin that was
        edited by a route the triggers do not see at all (a copied database file, a schema
        restored without its triggers, ``PRAGMA writable_schema``).

        Costing one extra ``SELECT`` per call is deliberate: the alternative is rehashing
        every record to compare against ``snapshot_hash``, which is the same detection at
        87k-row expense. A count disagreement is sufficient, because the *content* of an
        existing row cannot change (``trg_snapshot_field_immutable``) — only its presence.
        """
        key = str(snapshot_id)
        rows = self._store.snapshot_fields(key)
        row = self._store.snapshot_row(key)
        if row is not None and row.get("field_count") is not None:
            recorded = int(row["field_count"])
            if recorded != len(rows):
                raise SnapshotTampered(
                    "the pinned snapshot holds a different number of rows than it recorded",
                    reason_code=ReasonCode.SNAPSHOT_TAMPERED.value,
                    snapshot_id=key,
                    recorded=str(recorded),
                    found=str(len(rows)),
                )
        return tuple(record_from_row(item) for item in rows)

    def field(self, field_id: str, *, snapshot_id: str) -> DataFieldRecord:
        """E-33's neighbour: a field nobody pinned is not a field B6 will reason about."""
        row = self._store.snapshot_field(str(snapshot_id), validate_field_id(field_id))
        if row is None:
            raise FieldNotInSnapshot(
                "field is not in the pinned snapshot",
                reason_code=ReasonCode.FIELD_NOT_IN_SNAPSHOT.value,
                field_id=str(field_id), snapshot_id=str(snapshot_id),
            )
        return record_from_row(row)

    def details(
        self, field_id: str, *, scope: FieldScope, snapshot_id: str | None = None,
    ) -> DataFieldDetails:
        """The per-field detail view §9.1 names, from the pin where one exists.

        ``detail_available=False`` is a real answer: the platform does not expose a
        detail document for every field, and a caller that cannot tell "no detail" from
        "empty detail" will read silence as evidence.
        """
        scope = _require_scope(scope)
        wanted = validate_field_id(field_id)
        record: DataFieldRecord | None = None
        if snapshot_id:
            row = self._store.snapshot_field(str(snapshot_id), wanted)
            if row is not None:
                record = record_from_row(row)
        if record is None and self._fetcher is not None:
            payload = self._fetcher.field_details(
                wanted, region=scope.region, delay=scope.delay, universe=scope.universe,
                instrument_type=scope.instrument_type, transport=self._transport,
            )
            if isinstance(payload, Mapping) and payload:
                record = record_from_mapping(
                    payload, scope=scope, source="LIVE_API", snapshot_id=str(snapshot_id or ""),
                )
        if record is None:
            raise FieldNotInSnapshot(
                "no detail is available for this field",
                reason_code=ReasonCode.FIELD_NOT_IN_SNAPSHOT.value,
                field_id=wanted,
            )
        return details_from_record(record, scope=scope)

    def dataset_rollup(self, *, snapshot_id: str) -> tuple[DatasetSummary, ...]:
        """Counts per dataset, from the pin if it has rows and from ``_index.csv`` if not.

        Rolling up the pin is preferred because it costs no file access at all, which
        keeps the funnel's post-snapshot purity intact. The ``_index.csv`` path exists for
        the case §4 rule 2 describes — a rollup wanted without opening 286 files.
        """
        rows = self._store.snapshot_fields(str(snapshot_id))
        if rows:
            grouped: dict[str, list[dict[str, Any]]] = {}
            for row in rows:
                grouped.setdefault(str(row.get("dataset") or ""), []).append(row)
            source = self.source(str(snapshot_id))
            summaries = []
            for dataset, members in sorted(grouped.items()):
                coverages = [
                    float(item["coverage"]) for item in members
                    if item.get("coverage") is not None
                ]
                first = members[0]
                summaries.append(DatasetSummary(
                    dataset=dataset,
                    field_count=len(members),
                    category=first.get("category"),
                    subcategory=first.get("subcategory"),
                    coverage=(sum(coverages) / len(coverages)) if coverages else None,
                    source=source,
                    snapshot_id=str(snapshot_id),
                ))
            return tuple(summaries)
        if self._cache is not None and self._cache.available:
            return self._cache.dataset_rollup(now=self._now())
        return ()

    def source(self, snapshot_id: str) -> str:
        """``LIVE_API`` | ``CSV_CACHE`` | ``UNAVAILABLE``, and never a guess.

        A snapshot that never reached a usable state reports ``UNAVAILABLE`` whatever
        source it was attempting, because "we tried the live API" is not the same claim as
        "these rows came from the live API".
        """
        row = self._store.snapshot_row(str(snapshot_id))
        if row is None or str(row.get("status")) == "UNAVAILABLE":
            return "UNAVAILABLE"
        found = str(row.get("source") or "")
        return found if found in ("LIVE_API", "CSV_CACHE") else "UNAVAILABLE"

    def snapshot_record(self, snapshot_id: str) -> CatalogueSnapshot:
        """The stored pin as a contract object, for callers that hold only an id."""
        return self._stored(str(snapshot_id))


def record_from_row(row: Mapping[str, Any]) -> DataFieldRecord:
    """Rebuild a record from its stored JSON.

    The description is **not** re-wrapped: it was wrapped at ingest and the envelope is
    part of the stored bytes, so re-wrapping would nest two envelopes and change the
    text a model sees between a live run and a replay.
    """
    scope_row = row.get("scope") or {}
    scope = FieldScope(
        instrument_type=str(scope_row.get("instrument_type") or ""),
        region=str(scope_row.get("region") or ""),
        delay=int(scope_row.get("delay") or 0),
        universe=str(scope_row.get("universe") or ""),
    )
    wrapped_row = row.get("description_wrapped") or {}
    if isinstance(wrapped_row, Mapping):
        wrapped = WrappedText(
            str(wrapped_row.get("text") or ""),
            str(wrapped_row.get("label") or "UNTRUSTED_PLATFORM_TEXT"),
        )
    else:
        wrapped = WrappedText(str(wrapped_row))
    return DataFieldRecord(
        field_id=str(row.get("field_id") or ""),
        description_wrapped=wrapped,
        type=str(row.get("type") or "UNKNOWN"),
        dataset=str(row.get("dataset") or ""),
        category=row.get("category"),
        subcategory=row.get("subcategory"),
        coverage=_number(row.get("coverage")),
        turnover=_number(row.get("turnover")),
        user_count=_count(row.get("user_count")),
        alpha_count=_count(row.get("alpha_count")),
        pyramid_multiplier=_number(row.get("pyramid_multiplier")),
        themes=tuple(
            ThemeRef(str(item.get("id") or ""), str(item.get("name") or ""), _number(item.get("multiplier")))
            if isinstance(item, Mapping) else ThemeRef(str(item), str(item), None)
            for item in (row.get("themes") or ())
        ),
        scope=scope,
        source=str(row.get("source") or ""),
        snapshot_id=str(row.get("snapshot_id") or ""),
        available_tiers=tuple(str(item) for item in (row.get("available_tiers") or ())),
    )


def snapshot_from_row(row: Mapping[str, Any]) -> CatalogueSnapshot:
    """The ``fld_snapshot`` row as §6.1's contract object."""
    scope_row = json.loads(row.get("scope_json") or "{}")
    filters_row = json.loads(row.get("filters_json") or "{}")
    status = str(row.get("status") or "UNAVAILABLE")
    source = str(row.get("source") or "UNAVAILABLE")
    return CatalogueSnapshot(
        snapshot_id=str(row.get("snapshot_id") or ""),
        taken_at=str(row.get("taken_at") or ""),
        source="UNAVAILABLE" if status == "UNAVAILABLE" else source,  # type: ignore[arg-type]
        scope=FieldScope(
            instrument_type=str(scope_row.get("instrument_type") or ""),
            region=str(scope_row.get("region") or ""),
            delay=int(scope_row.get("delay") or 0),
            universe=str(scope_row.get("universe") or ""),
        ),
        filters_applied=dict(filters_row or {}),
        field_count=int(row.get("field_count") or 0),
        dataset_count=int(row.get("dataset_count") or 0),
        reported_total_first_page=(
            None if row.get("reported_total_first_page") is None
            else int(row["reported_total_first_page"])
        ),
        drift_detected=bool(row.get("drift_detected")),
        request_count=int(row.get("request_count") or 0),
        snapshot_hash=(row.get("snapshot_hash") or None),
        content_hash=(row.get("content_hash") or None),
        profile_version=str(row.get("profile_version") or ""),
        cache_manifest_hash=(row.get("cache_manifest_hash") or None),
        status=status,  # type: ignore[arg-type]
        partial_reason=(row.get("partial_reason") or None),
    )


def details_from_record(record: DataFieldRecord, *, scope: FieldScope) -> DataFieldDetails:
    """§6.2's detail view. Every optional number stays ``None`` when absent."""
    return DataFieldDetails(
        field_id=record.field_id,
        scope=scope,
        description_wrapped=record.description_wrapped,
        type=record.type,
        dataset=record.dataset,
        category=record.category,
        subcategory=record.subcategory,
        coverage=record.coverage,
        turnover=record.turnover,
        user_count=record.user_count,
        alpha_count=record.alpha_count,
        pyramid_multiplier=record.pyramid_multiplier,
        themes=record.themes,
        source=record.source,
        snapshot_id=record.snapshot_id,
        detail_available=True,
    )


__all__ = [
    "DATA_FIELDS_URL", "MAX_CACHE_DATASETS", "MAX_DESCRIPTION_CHARS", "PAGE_FILTER_KEYS",
    "FieldCatalogue", "MeteredReadTransport", "details_from_record", "record_from_mapping",
    "record_from_row", "snapshot_from_row",
]












