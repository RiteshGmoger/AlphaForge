"""Bounded queue pump: many `run_once()` steps, and a recorded reason it stopped.

`QueueWorker` (B4) deliberately exposes exactly one step. That is the right shape for the
part — a daemon inside B4 would have made "the queue turns" untestable — but it means
nothing in this repository ever drains a queue, because no caller supplies the loop.

This is that loop, and it is a `for` over `range(max_steps)` rather than a `while True`.
An unbounded pump is the one construct the orchestration layer may not contain: it turns a
budget refusal into a spin, and a handler that fails on every attempt into a hot loop that
burns quota through `max_attempts` in milliseconds. Every exit is one of `STOP_REASONS` and
appears in the report, so "it stopped" is always answerable with *why*.

The pump never inspects a payload and never touches a handler. It counts what the store
says happened, which is the only account of a run that survives the process.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Callable

from ..queue.job_store import JobStore
from ..queue.worker import QueueWorker

__all__ = [
    "COUNTED_STATES",
    "STOP_REASONS",
    "PumpReport",
    "pump",
]

#: Every way the pump can come back. A reason is mandatory: a bare step count cannot
#: distinguish "the queue is empty" from "the deadline cut the run in half", and those two
#: call for opposite responses from the controller above.
STOP_REASONS: tuple[str, ...] = (
    "IDLE",  # the queue had nothing left to claim
    "MAX_STEPS",  # the step bound was reached with work still queued
    "DEADLINE",  # the wall-clock budget ran out
    "CANCELLED",  # the caller's cancellation predicate went true
    "PAUSED",  # B4's global queue pause is on
)

#: The states a returned row can carry, and what each one means for the step that produced it.
#: `JobStore.fail` writes `QUEUED` when attempts remain and `DEAD_LETTER` when they do not, so
#: a requeued row is a *failed attempt* — counting only the terminal states would leave the
#: retries out of the account entirely and make `steps` disagree with the outcome totals.
COUNTED_STATES: tuple[str, ...] = (
    "COMPLETED",
    "QUEUED",  # this attempt failed; B4 requeued it because attempts remain
    "FAILED",
    "DEAD_LETTER",
    "CANCELLED",
)


@dataclass(frozen=True)
class PumpReport:
    """What one pump run did, in terms the controller can act on.

    `kinds` is ordered and may repeat: the sequence of work is evidence, and collapsing it
    to a set would hide a handler that claimed the same kind forty times because it kept
    re-enqueuing itself.

    The outcome counters sum to `steps` — see :attr:`accounted`. That invariant is the whole
    value of the report: a step that ran and landed in no bucket is a step nobody can explain,
    and this layer exists to make the run explainable.
    """

    steps: int = 0
    completed: int = 0
    retried: int = 0
    failed: int = 0
    dead_lettered: int = 0
    cancelled: int = 0
    unaccounted: int = 0
    kinds: tuple[str, ...] = ()
    requeued_leases: int = 0
    stopped_because: str = "IDLE"
    elapsed_seconds: float = 0.0

    @property
    def accounted(self) -> bool:
        """Every step landed in exactly one bucket."""
        return self.steps == (
            self.completed
            + self.retried
            + self.failed
            + self.dead_lettered
            + self.cancelled
            + self.unaccounted
        )

    @property
    def clean(self) -> bool:
        """True when every step that ran finished successfully on its first attempt.

        A retry counts against `clean`: the work eventually succeeded, but something failed
        to make it necessary, and a caller deciding whether to trust a run needs to know.

        Deliberately not `__bool__`: an empty pump is a perfectly good outcome and
        `if report:` would read as failure. B8's `NOT_EVALUATED` makes the same choice for
        the same reason — a tri-state squeezed into a truth value loses the third state.
        """
        return (
            self.retried == 0
            and self.failed == 0
            and self.dead_lettered == 0
            and self.cancelled == 0
            and self.unaccounted == 0
        )

    @property
    def drained(self) -> bool:
        """True when the pump stopped because there was no work left, not because a bound hit."""
        return self.stopped_because == "IDLE"

    def to_dict(self) -> dict[str, Any]:
        return {
            "steps": self.steps,
            "completed": self.completed,
            "retried": self.retried,
            "failed": self.failed,
            "dead_lettered": self.dead_lettered,
            "cancelled": self.cancelled,
            "unaccounted": self.unaccounted,
            "kinds": list(self.kinds),
            "requeued_leases": self.requeued_leases,
            "stopped_because": self.stopped_because,
            "elapsed_seconds": round(self.elapsed_seconds, 6),
        }


@dataclass
class _Tally:
    """Mutable accumulator, so the loop body stays a statement and not a rebuild."""

    steps: int = 0
    completed: int = 0
    retried: int = 0
    failed: int = 0
    dead_lettered: int = 0
    cancelled: int = 0
    unaccounted: int = 0
    kinds: list[str] = field(default_factory=list)

    def record(self, row: dict[str, Any]) -> None:
        self.steps += 1
        self.kinds.append(str(row.get("kind") or "UNKNOWN"))
        state = str(row.get("state") or "")
        if state == "COMPLETED":
            self.completed += 1
        elif state in ("QUEUED", "LEASED", "RUNNING"):
            # `fail` released the lease and requeued it; a row still leased means the
            # handler returned without the store agreeing, which is worth a bucket of
            # its own rather than a silent zero.
            self.retried += 1 if state == "QUEUED" else 0
            self.unaccounted += 0 if state == "QUEUED" else 1
        elif state == "FAILED":
            self.failed += 1
        elif state == "DEAD_LETTER":
            self.dead_lettered += 1
        elif state == "CANCELLED":
            self.cancelled += 1
        else:
            self.unaccounted += 1



def pump(
    worker: QueueWorker,
    *,
    max_steps: int,
    deadline_seconds: float | None = None,
    stop_when_idle: bool = True,
    cancelled: Callable[[], bool] | None = None,
    reclaim: bool = True,
    monotonic: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
    idle_sleep_seconds: float = 0.05,
) -> PumpReport:
    """Drain up to `max_steps` jobs, then say why it stopped.

    ``max_steps`` is required and must be positive. There is no "unbounded" value, not even
    a documented one, because the only caller that wants unbounded is a caller that has not
    decided what should happen when the work never ends.

    ``deadline_seconds`` is measured against ``monotonic`` and checked *before* each claim,
    so an overrun is bounded by one job's duration rather than by the deadline itself. A
    wall clock would be the wrong instrument: it moves under NTP, and B8's determinism rule
    (I6) exists because a clock branch reaching a decision is a reproducibility failure.

    ``stop_when_idle=False`` keeps the pump alive across a temporarily empty queue — which
    is what a run needs while a handler is still enqueuing its successors — and sleeps
    ``idle_sleep_seconds`` between empty claims so an empty queue is not a busy wait.

    ``reclaim`` runs `JobStore.requeue_expired_leases()` once at entry, not per step. That
    single call is the recovery path for a worker killed mid-job: its lease has expired, the
    row is still `LEASED`, and nothing else in the system will ever return it to `QUEUED`.
    Once at entry is where a restart needs it; per step it would be a write per iteration
    buying nothing, since this pump is the only thing leasing.

    A handler that raises is *not* re-raised. `QueueWorker.run_once` already isolates it
    into `JobStore.fail`, which records the exception type and not its message — the message
    is where a credential would end up (I7). The pump counts the failure and continues,
    because one bad job must not end a run that has other work to do; `PumpReport.clean` is
    how the caller finds out.
    """
    if isinstance(max_steps, bool) or int(max_steps) <= 0:
        raise ValueError("max_steps must be a positive integer")
    if deadline_seconds is not None and float(deadline_seconds) <= 0:
        raise ValueError("deadline_seconds must be positive when given")
    if float(idle_sleep_seconds) < 0:
        raise ValueError("idle_sleep_seconds cannot be negative")

    store: JobStore = worker.store
    started = monotonic()
    requeued = store.requeue_expired_leases() if reclaim else 0
    tally = _Tally()
    reason = "MAX_STEPS"

    def out_of_time() -> bool:
        return deadline_seconds is not None and (monotonic() - started) >= float(deadline_seconds)

    for _ in range(int(max_steps)):
        if cancelled is not None and cancelled():
            reason = "CANCELLED"
            break
        if store.is_paused():
            reason = "PAUSED"
            break
        if out_of_time():
            reason = "DEADLINE"
            break
        row = worker.run_once()
        if row is None:
            if stop_when_idle:
                reason = "IDLE"
                break
            if out_of_time():
                reason = "DEADLINE"
                break
            if idle_sleep_seconds:
                sleep(float(idle_sleep_seconds))
            continue
        tally.record(row)
    else:
        reason = "MAX_STEPS"

    return PumpReport(
        steps=tally.steps,
        completed=tally.completed,
        retried=tally.retried,
        failed=tally.failed,
        dead_lettered=tally.dead_lettered,
        cancelled=tally.cancelled,
        unaccounted=tally.unaccounted,
        kinds=tuple(tally.kinds),
        requeued_leases=int(requeued),
        stopped_because=reason,
        elapsed_seconds=monotonic() - started,
    )
