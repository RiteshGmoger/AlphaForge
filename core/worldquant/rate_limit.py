"""Parse and retain authoritative WorldQuant rate-limit observations."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from threading import RLock
from typing import Mapping

logger = logging.getLogger(__name__)
SOURCE = "x-ratelimit-* response header"
RETRY_AFTER_SOURCE = "retry-after response header"

#: How a `Retry-After` observation was obtained. `ABSENT` and `UNPARSEABLE` are
#: kept apart on purpose: the first says the platform did not answer, the second
#: says it answered something this parser does not understand. Both make B7 fall
#: back to a configured interval, but only the second is a contract surprise
#: worth a human's attention.
RETRY_AFTER_KINDS = ("SECONDS", "HTTP_DATE", "ABSENT", "UNPARSEABLE")

#: A `Retry-After` value longer than this is still honoured — `2.md:4870` makes
#: the header mandatory, so clamping it would mean polling faster than asked.
#: The bound only decides when the observation is *logged* as extraordinary.
RETRY_AFTER_NOTABLE_SECONDS = 3600

_RAW_LOG_LIMIT = 32


@dataclass(frozen=True)
class RateLimitSnapshot:
    limit: int | None
    remaining: int | None
    reset_seconds: int | None
    observed_at: str
    source: str = SOURCE
    #: Populated when the same response also carried a parsable `Retry-After`.
    #: A response with *only* `Retry-After` still yields no snapshot (see
    #: `parse`); B7 reads such a response through `retry_after` directly.
    retry_after_seconds: int | None = None


@dataclass(frozen=True)
class RetryAfterObservation:
    """What the platform said about when to come back, and how it said it.

    ``seconds`` is reported exactly as parsed, including a negative delta from a
    date already in the past. Collapsing that to a floor is a *polling* policy
    decision and belongs to the caller; this module only reports the fact.
    """

    seconds: int | None
    kind: str
    observed_at: str
    raw: str | None = None
    source: str = RETRY_AFTER_SOURCE

    def __post_init__(self) -> None:
        if self.kind not in RETRY_AFTER_KINDS:
            raise ValueError(f"unknown retry-after kind: {self.kind}")
        if self.kind in ("ABSENT", "UNPARSEABLE") and self.seconds is not None:
            raise ValueError("an unusable retry-after cannot carry a value")
        if self.kind in ("SECONDS", "HTTP_DATE") and self.seconds is None:
            raise ValueError("a usable retry-after must carry a value")

    @property
    def usable(self) -> bool:
        return self.seconds is not None


def _header(headers: Mapping[str, object], name: str) -> object | None:
    lowered = {str(key).lower(): value for key, value in headers.items()}
    return lowered.get(name.lower())


def _optional_nonnegative_int(value: object | None) -> int | None:
    if value is None or value == "":
        return None
    try:
        parsed = int(str(value).strip())
    except (TypeError, ValueError):
        return None
    return parsed if parsed >= 0 else None


def _now_utc(value: datetime | None) -> datetime:
    when = value or datetime.now(timezone.utc)
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return when.astimezone(timezone.utc)


def retry_after(headers: Mapping[str, object], *, observed_at: datetime | None = None) -> RetryAfterObservation:
    """Parse `Retry-After` in both documented forms; never raise, never guess.

    RFC 7231 allows either a delta in seconds or an HTTP-date, and both appear in
    the wild, so both are accepted. Anything else — an empty string, a word, a
    float, a malformed date — is ``UNPARSEABLE`` rather than an exception: a
    poller that crashes on a strange header is worse than one that falls back to
    its configured interval and says so.

    This is the single `Retry-After` parser in the system. B7 stores what it
    returns and never inspects a header itself (`B7_EXPANDED.md` §13).
    """
    when = _now_utc(observed_at)
    raw = _header(headers, "Retry-After")
    if raw is None:
        return RetryAfterObservation(seconds=None, kind="ABSENT", observed_at=when.isoformat())
    text = str(raw).strip()
    if not text:
        return RetryAfterObservation(seconds=None, kind="ABSENT", observed_at=when.isoformat())
    truncated = text[:_RAW_LOG_LIMIT]
    try:
        seconds = int(text)
    except (TypeError, ValueError):
        seconds = None
    if seconds is not None:
        _log_retry_after(seconds, "SECONDS")
        return RetryAfterObservation(seconds=seconds, kind="SECONDS", observed_at=when.isoformat(), raw=truncated)
    try:
        deadline = parsedate_to_datetime(text)
    except (TypeError, ValueError):
        deadline = None
    if deadline is None:
        logger.warning("unparseable Retry-After header shape: %r", truncated)
        return RetryAfterObservation(seconds=None, kind="UNPARSEABLE", observed_at=when.isoformat(), raw=truncated)
    if deadline.tzinfo is None:
        deadline = deadline.replace(tzinfo=timezone.utc)
    delta = int((deadline.astimezone(timezone.utc) - when).total_seconds())
    _log_retry_after(delta, "HTTP_DATE")
    return RetryAfterObservation(seconds=delta, kind="HTTP_DATE", observed_at=when.isoformat(), raw=truncated)


def _log_retry_after(seconds: int, kind: str) -> None:
    if seconds > RETRY_AFTER_NOTABLE_SECONDS:
        logger.warning("Retry-After asks for an unusually long wait: %ss (%s)", seconds, kind)
    else:
        logger.info("Retry-After observed: %ss (%s)", seconds, kind)


def retry_after_seconds(headers: Mapping[str, object], *, observed_at: datetime | None = None) -> int | None:
    """Convenience form: the parsed delta, or ``None`` when unusable."""
    return retry_after(headers, observed_at=observed_at).seconds


def parse(headers: Mapping[str, object], *, observed_at: datetime | None = None) -> RateLimitSnapshot | None:
    """Parse an observation; absent rate-limit headers produce no snapshot."""
    raw = tuple(_header(headers, name) for name in (
        "X-Ratelimit-Limit", "X-Ratelimit-Remaining", "X-Ratelimit-Reset",
    ))
    if all(value is None for value in raw):
        return None
    when = _now_utc(observed_at)
    snapshot = RateLimitSnapshot(
        limit=_optional_nonnegative_int(raw[0]),
        remaining=_optional_nonnegative_int(raw[1]),
        reset_seconds=_optional_nonnegative_int(raw[2]),
        observed_at=when.isoformat(),
        retry_after_seconds=retry_after(headers, observed_at=when).seconds,
    )
    logger.info("WorldQuant rate limit observed: limit=%s remaining=%s reset=%s",
                snapshot.limit, snapshot.remaining, snapshot.reset_seconds)
    return snapshot


def staleness_seconds(snapshot: RateLimitSnapshot, now: datetime | None = None) -> int:
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    observed = datetime.fromisoformat(snapshot.observed_at)
    if observed.tzinfo is None:
        observed = observed.replace(tzinfo=timezone.utc)
    return max(0, int((current - observed).total_seconds()))


def is_stale(snapshot: RateLimitSnapshot, now: datetime | None = None, threshold: int = 300) -> bool:
    if threshold < 0:
        raise ValueError("threshold must be non-negative")
    return staleness_seconds(snapshot, now) > threshold


class RateLimitStore:
    """Thread-safe in-process history; the latest real observation wins."""

    def __init__(self) -> None:
        self._history: list[RateLimitSnapshot] = []
        self._lock = RLock()

    def capture(self, headers: Mapping[str, object], *, observed_at: datetime | None = None) -> RateLimitSnapshot | None:
        snapshot = parse(headers, observed_at=observed_at)
        if snapshot is not None:
            with self._lock:
                self._history.append(snapshot)
        return snapshot

    @property
    def latest(self) -> RateLimitSnapshot | None:
        with self._lock:
            return self._history[-1] if self._history else None

    @property
    def history(self) -> tuple[RateLimitSnapshot, ...]:
        with self._lock:
            return tuple(self._history)


GLOBAL_RATE_LIMIT_STORE = RateLimitStore()
