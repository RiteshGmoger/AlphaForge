"""B4 checkpoint protocol helpers for resumable jobs."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

from .job_store import JobStore


class Checkpoint(Protocol):
    def step(self) -> int: ...

    def save(self, step: int, partial: dict[str, Any]) -> None: ...

    def resume(self) -> tuple[int, dict[str, Any]]: ...


@dataclass
class JobCheckpoint:
    store: JobStore
    job_id: str
    worker_id: str

    def step(self) -> int:
        current, _ = self.resume()
        return current

    def save(self, step: int, partial: dict[str, Any]) -> None:
        self.store.save_checkpoint(
            job_id=self.job_id,
            step=step,
            data=partial,
            state="RUNNING",
            worker_id=self.worker_id,
        )

    def resume(self) -> tuple[int, dict[str, Any]]:
        return self.store.resume_checkpoint(self.job_id)

