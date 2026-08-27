"""B4 cooperative cancellation primitives for queue workers."""

from __future__ import annotations

from dataclasses import dataclass

from .job_store import JobStore


class Cancelled(RuntimeError):
    """Raised at safe boundaries when cooperative cancellation is requested."""


@dataclass
class CancellationToken:
    store: JobStore
    job_id: str

    def requested(self) -> bool:
        row = self.store.get(self.job_id)
        return bool(row.get("cancel_requested"))

    def check(self) -> None:
        if self.requested():
            raise Cancelled(f"job {self.job_id} cancellation requested")

