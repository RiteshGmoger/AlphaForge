"""B4 lease utilities over the durable queue store."""

from __future__ import annotations

from datetime import datetime

from .job_store import JobStore


class LeaseManager:
    def __init__(self, store: JobStore, *, lease_ttl_seconds: int = 120) -> None:
        if lease_ttl_seconds <= 0:
            raise ValueError("lease_ttl_seconds must be positive")
        self.store = store
        self.lease_ttl_seconds = lease_ttl_seconds

    def heartbeat(self, *, job_id: str, worker_id: str, now: datetime | None = None) -> bool:
        return self.store.heartbeat(
            job_id=job_id,
            worker_id=worker_id,
            lease_ttl_seconds=self.lease_ttl_seconds,
            now=now,
        )

    def reclaim_expired(self, *, now: datetime | None = None) -> int:
        return self.store.requeue_expired_leases(now=now)

