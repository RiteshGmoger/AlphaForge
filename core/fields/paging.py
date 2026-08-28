"""Offset paging with drift detection and a hard request cap (F-06, F-07).

87k fields at ``limit=50`` is ~1,740 requests, which §19 names as B6's single largest
compliance exposure. Three properties are therefore structural here rather than
advisory:

* **The budget is an object, not a number.** Every request — including every retry
  (§21 rule 1) — spends one unit of a :class:`RequestBudget`. Exhaustion ends the
  sweep as ``PARTIAL``; it never continues.
* **Two totals are never merged.** The total reported by page 1 is pinned. A later
  page reporting a different total ends the sweep as ``DRIFTED`` **with no rows**,
  because a catalogue assembled across a drift silently duplicates and omits fields
  and nothing downstream can detect it (F-04).
* **No retry loosens anything** (§21 rule 3). A retry re-issues the identical
  ``(offset, limit)`` or does not happen. ``limit`` is never raised above the
  documented 50 (``labs.md:202``); raising it to go faster is limit probing.

``Retry-After`` is not parsed here. B2 owns the wait (E-25), and a 429 is only
re-issued when the caller's transport states that it honoured the wait.
"""
from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from .errors import (
    Cancelled,
    CatalogueUnavailable,
    MalformedResponse,
    PagingInconsistent,
    RequestBudgetExhausted,
)
from .reason_codes import ReasonCode
from .snapshot import content_hash, fp6

#: ``labs.md:202``. A page size above this is not "faster", it is undocumented.
PLATFORM_MAX_LIMIT = 50
DEFAULT_LIMIT = 50

#: Caps applied to every untrusted row, from the API and from the CSV cache alike
#: (§5.3 rule 4). A field id is an identifier, not a document.
MAX_FIELD_ID_CHARS = 128
MAX_TEXT_CHARS = 8192
MAX_ROWS_PER_RESPONSE = PLATFORM_MAX_LIMIT

#: §28's "single record size" cap. One catalogue row is metadata plus one description;
#: anything an order of magnitude past that is not a field record, and sizing the refusal
#: at the row level means an oversized row is refused even when every individual string
#: inside it is under its own cap.
MAX_RECORD_BYTES = 65536

_FIELD_ID = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9_.\-]*\Z")
_ROW_KEYS: tuple[str, ...] = ("results", "data", "items", "fields")
_TOTAL_KEYS: tuple[str, ...] = ("count", "total", "total_count", "totalCount")
_ID_KEYS: tuple[str, ...] = ("id", "field_id", "fieldId")


class TransportFailure(Exception):
    """What a transport adapter raises so paging can classify it (§21).

    ``retry_after_honoured`` exists because B6 must never re-issue a 429 on its own
    schedule. The adapter that owns B2's ``CoordinatedBackoff`` sets it to ``True``
    after the wait; paging refuses to retry a 429 that says anything else.
    """

    def __init__(
        self,
        detail: str = "",
        *,
        status_code: int | None = None,
        transient: bool = False,
        retry_after_honoured: bool = False,
    ) -> None:
        super().__init__(detail)
        self.status_code = None if status_code is None else int(status_code)
        self.transient = bool(transient)
        self.retry_after_honoured = bool(retry_after_honoured)

    @property
    def is_rate_limit(self) -> bool:
        return self.status_code == 429

    @property
    def is_auth(self) -> bool:
        return self.status_code in (401, 403)

    @property
    def is_retryable(self) -> bool:
        """5xx and connection-level faults only. Every other 4xx will not succeed."""
        if self.is_rate_limit:
            return self.retry_after_honoured
        if self.status_code is None:
            return self.transient
        return 500 <= self.status_code < 600


@dataclass(slots=True)
class RequestBudget:
    """The hard per-run request cap of §5.2. Mutable by design: it is a meter."""

    max_requests: int
    max_page_retries: int = 2
    used: int = 0

    def __post_init__(self) -> None:
        if int(self.max_requests) < 1:
            raise ValueError("a request budget below 1 cannot fetch page 1")
        if int(self.max_page_retries) < 0:
            raise ValueError("max_page_retries cannot be negative")
        self.max_requests = int(self.max_requests)
        self.max_page_retries = int(self.max_page_retries)
        self.used = int(self.used)

    @property
    def remaining(self) -> int:
        return max(0, self.max_requests - self.used)

    @property
    def exhausted(self) -> bool:
        return self.remaining <= 0

    def spend(self, units: int = 1) -> int:
        """Charge the meter *before* the request, retries included (§21 rule 1)."""
        if self.remaining < int(units):
            raise RequestBudgetExhausted(
                "catalogue request budget exhausted",
                reason_code=ReasonCode.REQUEST_BUDGET_EXHAUSTED.value,
                used=str(self.used),
                max_requests=str(self.max_requests),
            )
        self.used += int(units)
        return self.used


@dataclass(frozen=True, slots=True)
class PageReceipt:
    """§22's ``(snapshot_id, offset)`` page-ingest key.

    §7.1 sanctions no page table, so the receipt lives for the length of one sweep.
    That is sufficient because a snapshot is never resumed (§24 step 3): re-ingesting
    an offset can only happen inside the sweep that is running, and there the
    comparison is exact — identical ``content_hash`` is a no-op, a different one is
    ``PAGING_INCONSISTENT``.
    """

    snapshot_id: str
    offset: int
    row_count: int
    total_reported: int | None
    content_hash: str


@dataclass(frozen=True, slots=True)
class PagingOutcome:
    rows: tuple[Mapping[str, Any], ...]
    receipts: tuple[PageReceipt, ...]
    status: Literal["COMPLETE", "PARTIAL", "DRIFTED"]
    reported_total_first_page: int | None
    drift_detected: bool
    requests_used: int
    partial_reason: str | None = None
    reason_code: str | None = None
    total_now: int | None = None
    drift_offset: int | None = None


def validate_field_id(value: Any) -> str:
    """Charset and length gate for every untrusted id, API or CSV (E-12, E-13, S-7).

    A field id is data, never code and never a path component: ``/``, ``..`` and a
    null byte are refused here so no later caller has to remember to.
    """
    text = "" if value is None else str(value)
    if not text or len(text) > MAX_FIELD_ID_CHARS or not _FIELD_ID.match(text):
        raise MalformedResponse(
            "field id rejected by charset or length cap",
            reason_code=ReasonCode.MALFORMED_RESPONSE.value,
            field_id_fp6=_fp6(text),
        )
    return text


def _fp6(value: str) -> str:
    """Fingerprint, never the value: a refusal message is an audit channel (§10)."""
    return fp6(value)


def _rows_of(response: Any) -> Sequence[Any]:
    if isinstance(response, Mapping):
        for key in _ROW_KEYS:
            if key in response:
                found = response[key]
                return () if found is None else found
        raise MalformedResponse(
            "catalogue page carries no recognised row container",
            reason_code=ReasonCode.MALFORMED_RESPONSE.value,
        )
    if isinstance(response, (list, tuple)):
        return response
    raise MalformedResponse(
        "catalogue page is neither a mapping nor a sequence",
        reason_code=ReasonCode.MALFORMED_RESPONSE.value,
    )


def _total_of(response: Any) -> int:
    """E-3: a page without a reported total makes drift detection impossible, so it
    is refused rather than paged over hopefully."""
    if isinstance(response, Mapping):
        for key in _TOTAL_KEYS:
            if response.get(key) is not None:
                try:
                    total = int(response[key])
                except (TypeError, ValueError):
                    raise MalformedResponse(
                        "catalogue total is not an integer",
                        reason_code=ReasonCode.MALFORMED_RESPONSE.value,
                    ) from None
                if total < 0:
                    raise MalformedResponse(
                        "catalogue total is negative",
                        reason_code=ReasonCode.MALFORMED_RESPONSE.value,
                    )
                return total
    raise PagingInconsistent(
        "catalogue page omitted the reported total",
        reason_code=ReasonCode.PAGING_INCONSISTENT.value,
    )


def _row_id(row: Any) -> str:
    if not isinstance(row, Mapping):
        raise MalformedResponse(
            "catalogue row is not a mapping",
            reason_code=ReasonCode.MALFORMED_RESPONSE.value,
        )
    for key in _ID_KEYS:
        if row.get(key) is not None:
            return validate_field_id(row[key])
    raise MalformedResponse(
        "catalogue row carries no field id",
        reason_code=ReasonCode.MALFORMED_RESPONSE.value,
    )


def _page_hash(rows: Sequence[Any], total: int) -> str:
    """Content identity of one page, for the §22 receipt comparison."""
    return content_hash({"total": total, "rows": [dict(row) for row in rows]})


def _request_page(
    fetch: Callable[..., Any],
    *,
    offset: int,
    limit: int,
    filters: Mapping[str, Any],
    budget: RequestBudget,
) -> Any:
    """Issue one page, retrying only what §21 permits.

    Every attempt spends budget first, so a flaky session cannot multiply the real
    request count past the worst case. The parameters are identical on every attempt.
    """
    attempts = 0
    while True:
        budget.spend(1)
        try:
            return fetch(offset=offset, limit=limit, **dict(filters))
        except TransportFailure as failure:
            if failure.is_auth:
                raise CatalogueUnavailable(
                    "catalogue refused the request",
                    reason_code=ReasonCode.AUTH_REQUIRED.value,
                ) from None
            if not failure.is_retryable:
                reason = (
                    ReasonCode.RATE_LIMITED.value
                    if failure.is_rate_limit
                    else ReasonCode.CATALOGUE_UNAVAILABLE.value
                )
                raise CatalogueUnavailable(
                    "catalogue request failed and will not succeed on retry",
                    reason_code=reason,
                    status=str(failure.status_code),
                ) from None
            attempts += 1
            if attempts > budget.max_page_retries:
                raise


def validate_text(
    value: Any, *, cap: int = MAX_TEXT_CHARS, refuse: bool = False, what: str = "text",
) -> str:
    """Length cap for untrusted prose, with the breach behaviour named by the caller.

    ``refuse=True`` implements S-9 and §28's "single description length" row: a description
    over its cap is a ``MALFORMED_RESPONSE``, **never** a truncation. The reason is not
    tidiness. A clipped description still hashes into the snapshot, so a silently shortened
    row produces a snapshot hash nobody can reconstruct from the platform's own answer, and
    a replay that disagrees cannot tell "the catalogue changed" from "we clipped it".

    The default stays truncating, and deliberately so: §28 caps the *description* and the
    *record*, not the short metadata labels (``type``, ``category``, dataset names) that the
    other call sites pass. Refusing an entire snapshot because one category label ran long
    would invent a refusal the contract does not ask for, and those fields are identifiers
    whose meaning does not live in their tail.

    ``what`` names the field in the raised reason. It is a constant supplied by our own call
    site, never platform text, so it cannot smuggle untrusted content into a message §19
    rule 3 keeps clean.
    """
    text = "" if value is None else str(value)
    if len(text) > int(cap):
        if refuse:
            raise MalformedResponse(
                f"{what} exceeds the configured character cap",
                reason_code=ReasonCode.MALFORMED_RESPONSE.value,
                cap=str(int(cap)),
                length=str(len(text)),
            )
        return text[:cap]
    return text


def validate_record_size(row: Mapping[str, Any], *, cap: int = MAX_RECORD_BYTES) -> None:
    """§28's "single record size" refusal, applied before any field of the row is read.

    Checked first because the per-field caps cannot see the whole: a row carrying two
    hundred short keys is under every individual cap and still not a field record. The
    length is measured on a deterministic serialisation of the row rather than on
    ``len(str(row))``, so the number does not depend on dict ordering.
    """
    encoded = repr(sorted((str(key), str(value)) for key, value in dict(row).items()))
    size = len(encoded.encode("utf-8"))
    if size > int(cap):
        raise MalformedResponse(
            "catalogue row exceeds the configured byte cap",
            reason_code=ReasonCode.MALFORMED_RESPONSE.value,
            cap=str(int(cap)),
            size=str(size),
        )


def fetch_pages(
    fetch: Callable[..., Any],
    *,
    snapshot_id: str,
    budget: RequestBudget,
    filters: Mapping[str, Any] | None = None,
    limit: int = DEFAULT_LIMIT,
    on_event: Callable[[str, Mapping[str, Any]], None] | None = None,
    cancelled: Callable[[], bool] | None = None,
) -> PagingOutcome:
    """Sweep the catalogue sequentially and report *how* the sweep ended.

    Sequential by construction (§23.3): offset paging cannot be parallelised without
    interleaving reads against a possibly-changing total.
    """
    if not 1 <= int(limit) <= PLATFORM_MAX_LIMIT:
        raise ValueError(f"limit must be between 1 and {PLATFORM_MAX_LIMIT}")
    limit = int(limit)
    query = dict(filters or {})
    rows: list[Mapping[str, Any]] = []
    receipts: dict[int, PageReceipt] = {}
    seen: set[str] = set()
    first_total: int | None = None
    offset = 0

    def emit(name: str, payload: Mapping[str, Any]) -> None:
        if on_event is not None:
            on_event(name, dict(payload))

    def ended(
        status: Literal["COMPLETE", "PARTIAL", "DRIFTED"],
        *,
        keep_rows: bool = True,
        reason_code: str | None = None,
        partial_reason: str | None = None,
        total_now: int | None = None,
        drift_offset: int | None = None,
    ) -> PagingOutcome:
        return PagingOutcome(
            rows=tuple(rows) if keep_rows else (),
            receipts=tuple(receipts[key] for key in sorted(receipts)),
            status=status,
            reported_total_first_page=first_total,
            drift_detected=status == "DRIFTED",
            requests_used=budget.used,
            partial_reason=partial_reason,
            reason_code=reason_code,
            total_now=total_now,
            drift_offset=drift_offset,
        )

    while True:
        if cancelled is not None and cancelled():
            raise Cancelled("catalogue sweep cancelled", reason_code=ReasonCode.CANCELLED.value)
        try:
            response = _request_page(
                fetch, offset=offset, limit=limit, filters=query, budget=budget
            )
        except RequestBudgetExhausted:
            return ended(
                "PARTIAL",
                reason_code=ReasonCode.REQUEST_BUDGET_EXHAUSTED.value,
                partial_reason="request budget exhausted before the catalogue ended",
            )
        except TransportFailure:
            return ended(
                "PARTIAL",
                reason_code=ReasonCode.CATALOGUE_UNAVAILABLE.value,
                partial_reason="page fetch failed after the configured retries",
            )

        total = _total_of(response)
        page = tuple(_rows_of(response) or ())
        if len(page) > limit:
            raise MalformedResponse(
                "catalogue page returned more rows than requested",
                reason_code=ReasonCode.MALFORMED_RESPONSE.value,
                offset=str(offset),
            )
        ids = [_row_id(row) for row in page]
        if len(set(ids)) != len(ids):
            raise PagingInconsistent(
                "duplicate field id inside one page",
                reason_code=ReasonCode.PAGING_INCONSISTENT.value,
                offset=str(offset),
            )
        if total == 0 and page:
            raise PagingInconsistent(
                "catalogue reported zero fields and returned rows",
                reason_code=ReasonCode.PAGING_INCONSISTENT.value,
                offset=str(offset),
            )

        if first_total is None:
            first_total = total
        elif total != first_total:
            emit("CATALOGUE_SNAPSHOT_DRIFTED", {
                "snapshot_id": snapshot_id, "total_first": first_total,
                "total_now": total, "offset": offset,
            })
            return ended(
                "DRIFTED",
                keep_rows=False,
                reason_code=ReasonCode.DRIFT_DETECTED.value,
                partial_reason="reported total changed mid-sweep",
                total_now=total,
                drift_offset=offset,
            )

        receipt = PageReceipt(
            snapshot_id=str(snapshot_id),
            offset=offset,
            row_count=len(page),
            total_reported=total,
            content_hash=_page_hash(page, total),
        )
        prior = receipts.get(offset)
        if prior is not None:
            if prior.content_hash != receipt.content_hash:
                raise PagingInconsistent(
                    "the same offset returned different bytes within one sweep",
                    reason_code=ReasonCode.PAGING_INCONSISTENT.value,
                    offset=str(offset),
                )
        else:
            overlap = seen.intersection(ids)
            if overlap:
                raise PagingInconsistent(
                    "field id repeated across pages",
                    reason_code=ReasonCode.PAGING_INCONSISTENT.value,
                    offset=str(offset),
                    count=str(len(overlap)),
                )
            seen.update(ids)
            rows.extend(page)
            receipts[offset] = receipt

        emit("CATALOGUE_PAGE_FETCHED", {
            "snapshot_id": snapshot_id, "offset": offset,
            "rows": len(page), "total_reported": total,
        })

        # E-2: only a short or empty page ends the sweep. An exactly-``limit`` page
        # always costs one more confirming request, because "the total says we are
        # done" is the assumption offset paging cannot make.
        if len(page) < limit:
            return ended("COMPLETE")
        offset += limit


__all__ = [
    "DEFAULT_LIMIT", "MAX_FIELD_ID_CHARS", "MAX_RECORD_BYTES", "MAX_TEXT_CHARS",
    "PLATFORM_MAX_LIMIT", "PageReceipt", "PagingOutcome", "RequestBudget",
    "TransportFailure", "fetch_pages", "validate_field_id", "validate_record_size",
    "validate_text",
]


