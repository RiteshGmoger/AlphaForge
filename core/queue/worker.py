"""B4 queue worker loop: claim → checkpoint → complete/fail/cancel."""

from __future__ import annotations

from typing import Any

from .cancellation import Cancelled, CancellationToken
from .checkpoint import JobCheckpoint
from .job_kinds import handler_for
from .job_store import JobStore
from .scheduler import WeightedRoundRobinScheduler


class QueueWorker:
    def __init__(
        self,
        store: JobStore,
        *,
        worker_id: str,
        scheduler: WeightedRoundRobinScheduler | None = None,
        lease_ttl_seconds: int = 120,
        quartermaster: Any | None = None,
    ) -> None:
        self.store = store
        self.worker_id = worker_id
        self.scheduler = scheduler or WeightedRoundRobinScheduler()
        self.lease_ttl_seconds = lease_ttl_seconds
        self.quartermaster = quartermaster

    def run_once(self) -> dict[str, Any] | None:
        job = self.store.claim(
            worker_id=self.worker_id,
            scheduler=self.scheduler,
            lease_ttl_seconds=self.lease_ttl_seconds,
        )
        if job is None:
            return None
        job_id = str(job["job_id"])
        kind = str(job["kind"])
        checkpoint = JobCheckpoint(self.store, job_id, self.worker_id)
        token = CancellationToken(self.store, job_id)
        try:
            token.check()
            handler = handler_for(kind, quartermaster=self.quartermaster)
            payload = job.get("payload_json")
            if isinstance(payload, str):
                import json

                payload = json.loads(payload)
            result = handler(payload or {}, checkpoint, token)
            token.check()
            self.store.complete(job_id=job_id, worker_id=self.worker_id, result=result or {})
            return self.store.get(job_id)
        except Cancelled as exc:
            self.store.request_cancel(job_id)
            self.store.cancel_if_requested(job_id=job_id, worker_id=self.worker_id)
            row = self.store.get(job_id)
            row["last_error"] = str(exc)
            return row
        except Exception as exc:  # noqa: BLE001 - worker must isolate handler failures
            self.store.fail(job_id=job_id, worker_id=self.worker_id, error=type(exc).__name__)
            return self.store.get(job_id)
