"""Deterministic submission-bucket accounting; no submission side effects."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Iterable

from ..worldquant.quota_model import (
    ACCOUNT_IS_PRE_THREE_MONTH,
    BUCKETS,
    HYBRID_EXEMPT,
    PURE_PP_CAPS_APPLY_AFTER_MONTHS,
    QUARTERLY_DISTINCT_DAYS_REQUIRED,
)


CLASSIFICATIONS = (
    "PURE_POWER_POOL", "POWER_POOL+ATOM", "POWER_POOL+REGULAR",
    "POWER_POOL+ATOM+REGULAR", "ATOM", "REGULAR",
)


def normalize_classification(value: str) -> str:
    normalized = str(value).upper().replace(" ", "_")
    if normalized not in CLASSIFICATIONS:
        raise ValueError(f"unknown submission classification: {value}")
    return normalized


def buckets_consumed(classification: str, *, pure_caps_apply: bool = not ACCOUNT_IS_PRE_THREE_MONTH) -> tuple[str, ...]:
    kind = normalize_classification(classification)
    buckets = ["alphas_per_day"]
    if kind == "PURE_POWER_POOL" and pure_caps_apply:
        buckets.extend(("pure_power_pool_per_day", "pure_power_pool_per_month"))
    return tuple(buckets)


@dataclass(frozen=True)
class BucketVerdict:
    allowed: bool
    classification: str
    buckets: tuple[str, ...]
    reason: str = ""
    details: dict[str, int | str] | None = None

    def __bool__(self) -> bool:
        return self.allowed


class SubmissionBuckets:
    def __init__(self, *, pure_caps_apply: bool = not ACCOUNT_IS_PRE_THREE_MONTH) -> None:
        self.pure_caps_apply = pure_caps_apply
        self._daily: dict[str, dict[str, int]] = {}
        self._monthly: dict[str, dict[str, int]] = {}
        self._distinct_days: set[str] = set()

    @staticmethod
    def _day(when: date | datetime | str | None = None) -> str:
        if when is None:
            return date.today().isoformat()
        if isinstance(when, datetime):
            return when.date().isoformat()
        if isinstance(when, date):
            return when.isoformat()
        return str(when)[:10]

    def usage(self, bucket: str, *, when: date | datetime | str | None = None) -> int:
        day = self._day(when)
        source = self._monthly if bucket.endswith("month") else self._daily
        key = day[:7] if bucket.endswith("month") else day
        return source.get(key, {}).get(bucket, 0)

    def can_submit(self, classification: str, *, when: date | datetime | str | None = None) -> BucketVerdict:
        kind = normalize_classification(classification)
        buckets = buckets_consumed(kind, pure_caps_apply=self.pure_caps_apply)
        for bucket in buckets:
            if self.usage(bucket, when=when) >= BUCKETS[bucket]:
                return BucketVerdict(False, kind, buckets, f"{bucket} exhausted", {bucket: self.usage(bucket, when=when)})
        return BucketVerdict(True, kind, buckets)

    def record(self, classification: str, *, when: date | datetime | str | None = None) -> BucketVerdict:
        verdict = self.can_submit(classification, when=when)
        if not verdict:
            return verdict
        day = self._day(when)
        month = day[:7]
        for bucket in verdict.buckets:
            source = self._monthly if bucket.endswith("month") else self._daily
            key = month if bucket.endswith("month") else day
            source.setdefault(key, {})[bucket] = source.setdefault(key, {}).get(bucket, 0) + 1
        self._distinct_days.add(day)
        return verdict

    @property
    def distinct_submission_days(self) -> int:
        return len(self._distinct_days)

    def days_required(self) -> int:
        return QUARTERLY_DISTINCT_DAYS_REQUIRED
