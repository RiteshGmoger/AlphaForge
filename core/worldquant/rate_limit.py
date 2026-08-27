"""Parse and retain authoritative WorldQuant rate-limit observations."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from threading import RLock
from typing import Mapping

logger = logging.getLogger(__name__)
SOURCE = "x-ratelimit-* response header"


@dataclass(frozen=True)
class RateLimitSnapshot:
    limit: int | None
    remaining: int | None
    reset_seconds: int | None
    observed_at: str
    source: str = SOURCE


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


def parse(headers: Mapping[str, object], *, observed_at: datetime | None = None) -> RateLimitSnapshot | None:
    """Parse an observation; absent rate-limit headers produce no snapshot."""
    raw = tuple(_header(headers, name) for name in (
        "X-Ratelimit-Limit", "X-Ratelimit-Remaining", "X-Ratelimit-Reset",
    ))
    if all(value is None for value in raw):
        return None
    when = observed_at or datetime.now(timezone.utc)
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    snapshot = RateLimitSnapshot(
        limit=_optional_nonnegative_int(raw[0]),
        remaining=_optional_nonnegative_int(raw[1]),
        reset_seconds=_optional_nonnegative_int(raw[2]),
        observed_at=when.astimezone(timezone.utc).isoformat(),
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
