"""Deterministic simulation and submission quota models."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date, datetime
from threading import RLock
from typing import Mapping
from uuid import uuid4

from .rate_limit import RateLimitSnapshot, parse

# ---- simulation quota semantics (B1.md §4.1) ----
# The limit itself is NEVER a constant here; it is read from the response headers.
QUOTA_SOURCE = "X-Ratelimit-* response headers"
MEASURED_LIMIT = 5000            # [ACCOUNT] 2026-08-22, per-account, may change
COUNTS_EVERY_CHILD = True        # operations/quota.md:18 — a 10-child multisim costs 10
COUNTS_DUPLICATES = True
COUNTS_ONLY_SUCCESSFUL = True    # → release a reservation on pre-acceptance failure
QUOTA_RESET = "EST midnight, per x-ratelimit-reset seconds"
LOCAL_PIPELINE_COST = "UNKNOWN"  # measured 0 HTTP requests, but the cache was warm

QUOTA_CITATIONS = {
    "QUOTA_SOURCE": "operations/quota.md:3", "MEASURED_LIMIT": "6.md:account-state",
    "COUNTS_EVERY_CHILD": "operations/quota.md:18", "COUNTS_DUPLICATES": "operations/quota.md:18",
    "COUNTS_ONLY_SUCCESSFUL": "operations/quota.md:18", "QUOTA_RESET": "operations/quota.md:29",
    "LOCAL_PIPELINE_COST": "docs/PROBE_RESULTS.md:Q1",
}

BUCKETS = {
    "alphas_per_day": 4,
    "superalphas_per_day": 1,
    "pure_power_pool_per_day": 1,
    "pure_power_pool_per_month": 10,
}
HYBRID_EXEMPT = ("POWER_POOL+ATOM", "POWER_POOL+REGULAR", "POWER_POOL+ATOM+REGULAR")
PURE_PP_CAPS_APPLY_AFTER_MONTHS = 3
ACCOUNT_IS_PRE_THREE_MONTH = True
QUARTERLY_DISTINCT_DAYS_REQUIRED = 20


@dataclass
class Reservation:
    reservation_id: str
    cost: int
    accepted: bool = False
    released: bool = False
    allowed: bool = True   # mirrors Refusal.allowed so callers can branch on one attribute

    def __bool__(self) -> bool:
        return True


@dataclass(frozen=True)
class Refusal:
    reason: str
    requested: int
    remaining: int | None
    allowed: bool = False

    def __bool__(self) -> bool:
        return False


class SimulationQuotaModel:
    """Header-authoritative quota with conservative local reservations.

    Pass ``store`` to bind the model to a live :class:`RateLimitStore`. Without it the
    model only learns from explicit ``observe_headers()`` calls, which means nothing
    that captures headers elsewhere in the process can ever reach it — and quota then
    stays permanently UNKNOWN. B3 replaces this with the Quartermaster capacity ledger.
    """

    def __init__(self, store: "RateLimitStore | None" = None) -> None:
        self._snapshot: RateLimitSnapshot | None = None
        self._reservations: dict[str, Reservation] = {}
        self._accepted_since_observation = 0
        self._lock = RLock()
        self._store = store
        self._store_seen: RateLimitSnapshot | None = None

    def _sync_from_store(self) -> None:
        """Adopt any observation the bound store captured elsewhere in the process."""
        if self._store is None:
            return
        latest = self._store.latest
        if latest is not None and latest is not self._store_seen:
            self._store_seen = latest
            self._observe(latest)

    @property
    def latest_snapshot(self) -> RateLimitSnapshot | None:
        with self._lock:
            self._sync_from_store()
            return self._snapshot

    def reserve(self, cost: int) -> Reservation | Refusal:
        if isinstance(cost, bool) or not isinstance(cost, int) or cost <= 0:
            raise ValueError("cost must be a positive integer")
        with self._lock:
            remaining = self.remaining()
            if remaining is not None and cost > remaining:
                return Refusal("insufficient observed simulation quota", cost, remaining)
            reservation = Reservation(uuid4().hex, cost)
            self._reservations[reservation.reservation_id] = reservation
            return reservation

    def mark_accepted(self, reservation: Reservation) -> None:
        """Mark the reservation consumed after WorldQuant returns HTTP 201."""
        with self._lock:
            current = self._reservations.pop(reservation.reservation_id, None)
            if current is None or current.released or current.accepted:
                return
            current.accepted = reservation.accepted = True
            self._accepted_since_observation += current.cost

    accept = mark_accepted

    def release(self, reservation: Reservation) -> bool:
        """Release only a request that WorldQuant never accepted."""
        with self._lock:
            current = self._reservations.get(reservation.reservation_id)
            if current is None or current.accepted or reservation.accepted:
                return False
            self._reservations.pop(reservation.reservation_id, None)
            current.released = reservation.released = True
            return True

    def observe_headers(self, headers: Mapping[str, object] | RateLimitSnapshot) -> RateLimitSnapshot | None:
        observed = headers if isinstance(headers, RateLimitSnapshot) else parse(headers)
        if observed is None:
            return None
        with self._lock:
            return self._observe(observed)

    def _observe(self, observed: RateLimitSnapshot) -> RateLimitSnapshot:
        # The latest observation wins, but a PARTIAL observation must not erase a
        # known value. A response carrying only X-Ratelimit-Reset would otherwise
        # push limit/remaining back to None and make quota "unknown" again.
        previous = self._snapshot
        snapshot = observed
        if previous is not None:
            snapshot = replace(
                observed,
                limit=observed.limit if observed.limit is not None else previous.limit,
                remaining=observed.remaining if observed.remaining is not None else previous.remaining,
                reset_seconds=observed.reset_seconds if observed.reset_seconds is not None else previous.reset_seconds,
            )
        self._snapshot = snapshot
        # Only a freshly-served `remaining` supersedes locally-accepted costs. If the
        # server did not restate it, those costs are still unaccounted for.
        if observed.remaining is not None:
            self._accepted_since_observation = 0
        return snapshot

    def remaining(self) -> int | None:
        with self._lock:
            self._sync_from_store()
            if self._snapshot is None or self._snapshot.remaining is None:
                return None
            pending = sum(item.cost for item in self._reservations.values() if not item.released)
            return max(0, self._snapshot.remaining - self._accepted_since_observation - pending)

    def limit(self) -> int | None:
        with self._lock:
            self._sync_from_store()
            return self._snapshot.limit if self._snapshot is not None else None


SimulationQuota = SimulationQuotaModel


class SubmissionQuotaModel:
    """Tracks the four independent submission buckets without making submissions."""

    def __init__(self, *, pure_caps_apply: bool = not ACCOUNT_IS_PRE_THREE_MONTH) -> None:
        self.pure_caps_apply = pure_caps_apply
        self._daily: dict[str, dict[str, int]] = {}
        self._monthly: dict[str, dict[str, int]] = {}
        self._distinct_days: set[str] = set()

    @staticmethod
    def _day(value: date | datetime | str | None) -> str:
        if value is None:
            return date.today().isoformat()
        if isinstance(value, datetime):
            return value.date().isoformat()
        if isinstance(value, date):
            return value.isoformat()
        return str(value)[:10]

    def buckets_for(self, classification: str) -> tuple[str, ...]:
        kind = classification.upper().replace(" ", "_")
        buckets = ["alphas_per_day"]
        if kind in {"SUPERALPHA", "SUPER_ALPHA"}:
            buckets.append("superalphas_per_day")
        if kind in {"PURE_POWER_POOL", "POWER_POOL"} and self.pure_caps_apply:
            buckets.extend(("pure_power_pool_per_day", "pure_power_pool_per_month"))
        return tuple(buckets)

    def can_consume(self, classification: str, *, when: date | datetime | str | None = None) -> bool:
        day = self._day(when)
        month = day[:7]
        for bucket in self.buckets_for(classification):
            usage = self._monthly if bucket.endswith("month") else self._daily
            key = month if bucket.endswith("month") else day
            if usage.get(key, {}).get(bucket, 0) >= BUCKETS[bucket]:
                return False
        return True

    def consume(self, classification: str, *, when: date | datetime | str | None = None) -> bool:
        if not self.can_consume(classification, when=when):
            return False
        day = self._day(when)
        month = day[:7]
        for bucket in self.buckets_for(classification):
            usage = self._monthly if bucket.endswith("month") else self._daily
            key = month if bucket.endswith("month") else day
            usage.setdefault(key, {})[bucket] = usage.setdefault(key, {}).get(bucket, 0) + 1
        self._distinct_days.add(day)
        return True

    record = consume

    def usage(self, bucket: str, *, when: date | datetime | str | None = None) -> int:
        day = self._day(when)
        source = self._monthly if bucket.endswith("month") else self._daily
        key = day[:7] if bucket.endswith("month") else day
        return source.get(key, {}).get(bucket, 0)

    @property
    def distinct_submission_days(self) -> int:
        return len(self._distinct_days)
