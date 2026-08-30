"""§8's liveness watches: progress, heartbeats, slots, rates, and B7's unknown states.

§3.1's row for this file. Must: "progress, leases, slots, rates." Must not: "**free a slot or
requeue a job**." Both halves are load-bearing, and the second one is the harder discipline: this
module computes the exact number a repair would need — which slot, which job, how long — and then
files a finding. `refuse_to_free_a_slot`, `refuse_to_requeue_a_job` and
`refuse_to_expire_an_unknown_state` are the three functions that exist only to say why.

The five watches, and the specific known failure each one exists for:

- **`watch_progress` — D-1.** "`complete()` never checked rowcount", so a worker whose lease
  expired can mark a job `COMPLETED` that nobody is doing. A watch that trusted `state` would
  read that job as finished. So staleness here is decided from `progress_at` and never from
  `state`: the one question `state` is used for is whether a *finished* job left downstream rows
  behind, and a `COMPLETED` job with `downstream_written=False` is D-1 happening.
- **`watch_heartbeats` — D-2.** "A checkpoint write does not extend the lease", so a long stage
  can lose its lease while looking healthy from the outside. Checked independently of
  `lease_expires_at`, because both can look fine while nothing advances.
- **`watch_slots` — the `FATAL` one.** `B8.md` §8 names a slot leak as a thing that "can pause the
  queue". One finding per leaked slot rather than one count, so an operator gets the slot id and
  `sn_finding`'s `UNIQUE(finding_hash, window_start)` dedupes each slot on its own.
  `SlotReading.leaked` is three-valued and a `None` becomes `MEASUREMENT_FAILED`, never a leak:
  "the reservation side was not read" and "this slot is leaked" are different sentences.
- **`watch_rates`** — retry storms, lease churn, key cooldowns and quota burn, all four out of
  `RateReading` so nothing in this module divides by a window it did not receive. U-2 is why none
  of these bounds is derived from the platform's own limit: that number is unknown and must never
  be probed for.
- **`watch_unknown_states` — D-5.** B7 leaves `UNKNOWN` external states with no auto-expiry *by
  design*, which makes them a human queue. Age and count are the only signals separating "still
  resolving" from "stranded". N-52: nothing here expires one, and the refusal is a function.

A clean watch emits one `WATCH_CLEAR` for the watch rather than one per job. §6.5 wants a clean
sweep to say so; it does not want four hundred rows saying so.

Pure: no clock, no store, no queue, no slot manager. Every timestamp and every count arrives as a
value, which is §32 case 155's mechanism rather than its promise.
"""

from __future__ import annotations

from ..judges.severity import Severity
from .baseline import window_start_for
from .contracts import (
    FindingKind,
    JobReading,
    RateReading,
    SentinelFinding,
    SlotReading,
    SweepInput,
    UnknownStateReading,
)
from .errors import SentinelWouldAct
from .thresholds import Threshold, threshold_for

__all__ = [
    "KEY_COOLDOWNS",
    "LEASE_CHURN",
    "QUOTA_EXHAUSTION",
    "RETRY_ATTEMPTS",
    "SLOT_LEAK",
    "STALE_HEARTBEAT",
    "STALE_PROGRESS",
    "UNKNOWN_STATE_AGE",
    "UNKNOWN_STATE_COUNT",
    "liveness_note",
    "refuse_to_expire_an_unknown_state",
    "refuse_to_free_a_slot",
    "refuse_to_requeue_a_job",
    "watch_heartbeats",
    "watch_liveness",
    "watch_progress",
    "watch_rates",
    "watch_slots",
    "watch_unknown_states",
]

#: Bound names, looked up in `thresholds.py`. §3.1: no watch carries a numeric literal of its own.
STALE_PROGRESS = "stale_progress_seconds"
STALE_HEARTBEAT = "stale_heartbeat_seconds"
SLOT_LEAK = "leaked_slots"
RETRY_ATTEMPTS = "retry_attempts_per_minute"
LEASE_CHURN = "lease_reclaims_per_minute"
UNKNOWN_STATE_AGE = "unknown_state_age_seconds"
UNKNOWN_STATE_COUNT = "unknown_state_count"
QUOTA_EXHAUSTION = "quota_exhaustion_seconds"
KEY_COOLDOWNS = "key_cooldowns_per_hour"

_NO_COMPARISON = object()


def _finding(
    kind: FindingKind,
    target: str,
    *,
    detail: str,
    bound: Threshold,
    measured: float | None,
    now: str,
    window_seconds: int,
    window_start: str,
    reasons: tuple[str, ...],
    severity: Severity | None = None,
    threshold: object = _NO_COMPARISON,
) -> SentinelFinding:
    """One finding carrying the bound's source and table version (§6.4)."""
    figure = bound.value if threshold is _NO_COMPARISON else threshold
    return SentinelFinding(
        kind=kind,
        target=str(target),
        detail=detail,
        detected_at=now,
        threshold_source=bound.source,
        severity=severity,
        measured=measured,
        threshold=figure,  # type: ignore[arg-type]
        window_seconds=window_seconds,
        window_start=window_start,
        reasons=reasons + (bound.note,),
    )


def _clear(
    target: str,
    *,
    bound: Threshold,
    measured: float,
    detail: str,
    now: str,
    window_seconds: int,
    window_start: str,
) -> SentinelFinding:
    """One `WATCH_CLEAR` for a whole watch. ``measured`` is how many things it looked at."""
    return _finding(
        FindingKind.WATCH_CLEAR,
        target,
        detail=detail,
        bound=bound,
        measured=measured,
        now=now,
        window_seconds=window_seconds,
        window_start=window_start,
        reasons=(
            "§6.5: a clean watch says so. An empty report and a sweeper that never ran look "
            "identical, and F-26 makes that distinction the point of the Sentinel",
        ),
        severity=Severity.CLEAR,
    )


def watch_progress(
    jobs: tuple[JobReading, ...],
    *,
    now: str,
    window_seconds: int,
    window_start: str | None = None,
) -> tuple[SentinelFinding, ...]:
    """D-1's watch: a job whose progress timestamp stopped moving, whatever its state says.

    Never branches on `state` to decide staleness. That is the whole design: D-1 records that
    `complete()` never checked rowcount, so a worker that lost its lease can mark a job
    `COMPLETED` while nothing is doing it, and a watch that believed `state` would read the
    failure as a success.

    `state` is consulted for exactly one question — did a *finished* job leave downstream rows? A
    terminal job with `downstream_written=True` is done and is not watched. A terminal job with
    `downstream_written=False` is reported, because that is D-1 in the data. A terminal job whose
    downstream side was not read at all becomes `MEASUREMENT_FAILED`, not silence.
    """
    window = window_start or window_start_for(now, window_seconds)
    bound = threshold_for(STALE_PROGRESS)
    found: list[SentinelFinding] = []
    looked = 0

    for job in jobs:
        if job.terminal and job.downstream_written is True:
            continue
        if job.terminal and job.downstream_written is None:
            found.append(
                _finding(
                    FindingKind.MEASUREMENT_FAILED,
                    job.job_id,
                    detail=(
                        f"job {job.job_id} is {job.state or 'terminal'} and whether anything was "
                        "written downstream was not read, so D-1's failure — a lease lost, then "
                        "COMPLETED written by a worker nobody was waiting for — cannot be ruled in "
                        "or out"
                    ),
                    bound=bound,
                    measured=None,
                    now=now,
                    window_seconds=window_seconds,
                    window_start=window,
                    reasons=(
                        "D-1: complete() never checked rowcount, so state alone cannot tell a "
                        "finished job from an abandoned one",
                    ),
                )
            )
            continue

        looked += 1
        age = job.progress_age(now)
        if age is None:
            found.append(
                _finding(
                    FindingKind.MEASUREMENT_FAILED,
                    job.job_id,
                    detail=(
                        f"job {job.job_id} has no readable progress timestamp, so its staleness "
                        "is unknown rather than zero"
                    ),
                    bound=bound,
                    measured=None,
                    now=now,
                    window_seconds=window_seconds,
                    window_start=window,
                    reasons=(
                        "a missing timestamp read as an age of zero would report every "
                        "unreadable job as healthy, which is the most dangerous default a "
                        "liveness watch can have",
                    ),
                )
            )
            continue
        if bound.quantified and age > float(bound.value):
            reasons = [
                "D-1: measured on the progress timestamp and never on state, because a worker "
                "that lost its lease can mark a job COMPLETED that nobody is doing",
                "§3.1's must-not row for this watch is 'free a slot or requeue a job'; "
                "refuse_to_requeue_a_job is the function that says why",
            ]
            if job.terminal:
                reasons.append(
                    f"this job's state is {job.state} and nothing was written downstream, which "
                    "is D-1 in the data rather than a stalled worker"
                )
            remaining = job.lease_remaining(now)
            if remaining is not None and remaining < 0:
                reasons.append(
                    f"its lease expired {abs(remaining):g}s ago, so whatever is holding it is not "
                    "entitled to it"
                )
            found.append(
                _finding(
                    FindingKind.PROGRESS_STALLED,
                    job.job_id,
                    detail=(
                        f"job {job.job_id} has not reported progress for {age:g}s "
                        f"(state={job.state or 'unknown'}, attempts={job.attempts})"
                    ),
                    bound=bound,
                    measured=age,
                    now=now,
                    window_seconds=window_seconds,
                    window_start=window,
                    reasons=tuple(reasons),
                )
            )

    if not found and looked:
        found.append(
            _clear(
                "queue.progress",
                bound=bound,
                measured=float(looked),
                detail=(
                    f"{looked} in-flight jobs, every one of them reporting progress inside "
                    f"{bound.value:g}s"
                ),
                now=now,
                window_seconds=window_seconds,
                window_start=window,
            )
        )
    return tuple(found)


def watch_heartbeats(
    jobs: tuple[JobReading, ...],
    *,
    now: str,
    window_seconds: int,
    window_start: str | None = None,
) -> tuple[SentinelFinding, ...]:
    """D-2's watch: a job with a checkpoint, a stale heartbeat, and every appearance of health.

    Only jobs that have checkpointed are watched here, because that is what makes D-2 specific:
    "a checkpoint write does not extend the lease", so the stage that is *most* likely to lose its
    lease is the long one that has been diligently saving its place. A job with no checkpoint that
    stopped heartbeating is `watch_progress`'s finding, not this one.

    Independent of `lease_expires_at` by design — the bound is compared against the heartbeat
    alone. The lease remainder travels in `reasons` when it is known, because "stranded and the
    lease is already gone" and "stranded while still holding the lease" want different first
    moves from an operator, and neither is a different finding.
    """
    window = window_start or window_start_for(now, window_seconds)
    bound = threshold_for(STALE_HEARTBEAT)
    found: list[SentinelFinding] = []
    looked = 0

    for job in jobs:
        if job.terminal or job.checkpoint_step <= 0:
            continue
        looked += 1
        age = job.heartbeat_age(now)
        if age is None:
            found.append(
                _finding(
                    FindingKind.MEASUREMENT_FAILED,
                    job.job_id,
                    detail=(
                        f"job {job.job_id} is checkpointed at step {job.checkpoint_step} and its "
                        "heartbeat is unreadable, so whether it is stranded is unknown"
                    ),
                    bound=bound,
                    measured=None,
                    now=now,
                    window_seconds=window_seconds,
                    window_start=window,
                    reasons=(
                        "D-2: a checkpoint write does not extend the lease, so a checkpointed job "
                        "with no readable heartbeat is the case this watch exists for",
                    ),
                )
            )
            continue
        if bound.quantified and age > float(bound.value):
            reasons = [
                "D-2: a checkpoint write does not extend the lease, so a long stage can lose its "
                "lease while looking healthy from the outside",
                "checked independently of lease_expires_at because both can look fine while "
                "nothing advances",
            ]
            remaining = job.lease_remaining(now)
            if remaining is None:
                reasons.append("its lease expiry was not readable, so only the heartbeat was used")
            elif remaining < 0:
                reasons.append(
                    f"its lease expired {abs(remaining):g}s ago: the checkpoint is real work that "
                    "no longer has a claim on the slot it is using"
                )
            else:
                reasons.append(
                    f"its lease still has {remaining:g}s to run, which is exactly D-2's shape — "
                    "healthy lease, silent worker"
                )
            found.append(
                _finding(
                    FindingKind.STRANDED_CHECKPOINT,
                    job.job_id,
                    detail=(
                        f"job {job.job_id} checkpointed at step {job.checkpoint_step} has not "
                        f"sent a heartbeat for {age:g}s"
                    ),
                    bound=bound,
                    measured=age,
                    now=now,
                    window_seconds=window_seconds,
                    window_start=window,
                    reasons=tuple(reasons),
                )
            )

    if not found and looked:
        found.append(
            _clear(
                "queue.heartbeats",
                bound=bound,
                measured=float(looked),
                detail=f"{looked} checkpointed jobs, all heartbeating inside {bound.value:g}s",
                now=now,
                window_seconds=window_seconds,
                window_start=window,
            )
        )
    return tuple(found)


def watch_slots(
    slots: tuple[SlotReading, ...],
    *,
    now: str,
    window_seconds: int,
    window_start: str | None = None,
) -> tuple[SentinelFinding, ...]:
    """The `FATAL` watch: a slot held with no live reservation behind it.

    `leaked_slots` is `POLICY` at exactly zero and is not tunable — "a leak budget above zero is a
    capacity loss nobody would ever notice". So one finding per leaked slot, `measured=1`, and the
    per-slot target is what lets `sn_finding` dedupe each slot separately across windows.

    `SlotReading.leaked` returning `None` becomes `MEASUREMENT_FAILED` rather than a leak. The
    reservation side not having been read is a gap in the sweep's inputs, and reporting it as a
    leak would produce a `FATAL` — which `B8.md` §8 says "can pause the queue" — from a missing
    query.
    """
    window = window_start or window_start_for(now, window_seconds)
    bound = threshold_for(SLOT_LEAK)
    found: list[SentinelFinding] = []
    looked = 0

    for slot in slots:
        if not slot.held:
            continue
        looked += 1
        leaked = slot.leaked
        if leaked is None:
            found.append(
                _finding(
                    FindingKind.MEASUREMENT_FAILED,
                    slot.slot_id,
                    detail=(
                        f"slot {slot.slot_id} is held ({slot.status}) and whether a live "
                        "reservation stands behind it was not read"
                    ),
                    bound=bound,
                    measured=None,
                    now=now,
                    window_seconds=window_seconds,
                    window_start=window,
                    reasons=(
                        "'the reservation side was not read' and 'this slot is leaked' are "
                        "different sentences, and the second one is a FATAL that can pause the "
                        "queue (B8.md §8)",
                    ),
                )
            )
            continue
        if leaked:
            age = slot.held_age(now)
            reasons = [
                "POLICY and exact: one slot held with no live reservation is one leak. A leak "
                "budget above zero is a capacity loss nobody would ever notice",
                "§3.1's must-not row for this watch is 'free a slot or requeue a job'. The slot "
                "id is in this finding precisely so that a human or the control plane can act on "
                "it; refuse_to_free_a_slot is why the Sentinel does not",
            ]
            if age is not None:
                reasons.append(f"held for {age:g}s")
            found.append(
                _finding(
                    FindingKind.SLOT_LEAK,
                    slot.slot_id,
                    detail=(
                        f"slot {slot.slot_id} is {slot.status} with no live reservation"
                        + (f" (key {slot.reservation_key})" if slot.reservation_key else "")
                    ),
                    bound=bound,
                    measured=1.0,
                    now=now,
                    window_seconds=window_seconds,
                    window_start=window,
                    reasons=tuple(reasons),
                    severity=Severity.FATAL,
                )
            )

    if not found and looked:
        found.append(
            _clear(
                "slots",
                bound=bound,
                measured=float(looked),
                detail=f"{looked} held slots, every one with a live reservation behind it",
                now=now,
                window_seconds=window_seconds,
                window_start=window,
            )
        )
    return tuple(found)


#: Which bound each `RateReading.kind` is compared against, and how the rate is expressed. The
#: fourth entry is inverted — a projected exhaustion *below* the bound is the finding — and that
#: asymmetry lives in `watch_rates` rather than in a fifth column nobody would read.
_RATE_BOUNDS: dict[str, tuple[str, str, FindingKind]] = {
    FindingKind.RETRY_STORM.value: (RETRY_ATTEMPTS, "per_minute", FindingKind.RETRY_STORM),
    FindingKind.LEASE_CHURN.value: (LEASE_CHURN, "per_minute", FindingKind.LEASE_CHURN),
    FindingKind.KEY_COOLED_DOWN.value: (KEY_COOLDOWNS, "per_hour", FindingKind.KEY_COOLED_DOWN),
    FindingKind.QUOTA_BURN.value: (
        QUOTA_EXHAUSTION,
        "seconds_to_exhaustion",
        FindingKind.QUOTA_BURN,
    ),
}


def watch_rates(
    rates: tuple[RateReading, ...],
    *,
    now: str,
    window_seconds: int,
    window_start: str | None = None,
) -> tuple[SentinelFinding, ...]:
    """Retry storms, lease churn, key cooldowns and quota burn, from counts over windows.

    Every rate is computed by `RateReading` from a count and a window the caller measured, so this
    watch never divides by a window it invented. None of the four bounds is derived from the
    platform's own limit: U-2 records that the per-gateway request rate is unknown and "must never
    be probed for", so a threshold here is a local guess and says so.

    Quota burn is the inverted one — a projected exhaustion *below* the bound is the finding — and
    `seconds_to_exhaustion` is `None` rather than infinity when the rate is zero or the remaining
    quota is unknown, which becomes `MEASUREMENT_FAILED` rather than a comfortable large number.
    """
    window = window_start or window_start_for(now, window_seconds)
    found: list[SentinelFinding] = []
    looked = 0
    default_bound = threshold_for(RETRY_ATTEMPTS)

    for reading in rates:
        key = str(reading.kind).strip().upper()
        if key not in _RATE_BOUNDS:
            continue
        name, expression, kind = _RATE_BOUNDS[key]
        bound = threshold_for(name)
        looked += 1
        measured = getattr(reading, expression)
        inverted = expression == "seconds_to_exhaustion"

        if measured is None:
            found.append(
                _finding(
                    FindingKind.MEASUREMENT_FAILED,
                    reading.target,
                    detail=(
                        f"{kind.value} for {reading.target} could not be computed"
                        + (
                            ": the burn rate is zero or the remaining quota is unknown, and a "
                            "projection of 'never' is not a measurement"
                            if inverted
                            else ": the count was not read"
                        )
                    ),
                    bound=bound,
                    measured=None,
                    now=now,
                    window_seconds=reading.window_seconds,
                    window_start=window,
                    reasons=(
                        "F-26: a watch that could not measure is not a watch that found nothing",
                    ),
                )
            )
            continue

        if not bound.quantified:
            continue
        breached = measured < float(bound.value) if inverted else measured > float(bound.value)
        if not breached:
            continue

        if inverted:
            detail = (
                f"{reading.target} is projected to exhaust its quota in {measured:g}s at the "
                f"current rate of {reading.per_hour or 0:g} {reading.unit}/hour"
            )
            reasons = (
                "a projection, reported as one: the burn rate is measured locally and the "
                "platform's own quota is not something B8 reads",
                "U-2: the per-gateway rate is unknown and must never be probed for, so this "
                "bound is a local guess rather than a derived limit",
            )
        else:
            per = "minute" if expression == "per_minute" else "hour"
            detail = (
                f"{reading.target} is at {measured:g} {reading.unit}/{per} over a "
                f"{reading.window_seconds}s window"
            )
            reasons = (
                "measured over the window the caller counted, never over a window this watch "
                "invented",
                "U-2: not derived from the platform's rate limit, which is unknown and must "
                "never be probed for",
            )
        found.append(
            _finding(
                kind,
                reading.target,
                detail=detail,
                bound=bound,
                measured=measured,
                now=now,
                window_seconds=reading.window_seconds,
                window_start=window,
                reasons=reasons,
            )
        )

    if not found and looked:
        found.append(
            _clear(
                "rates",
                bound=default_bound,
                measured=float(looked),
                detail=f"{looked} rate readings, all inside their bounds",
                now=now,
                window_seconds=window_seconds,
                window_start=window,
            )
        )
    return tuple(found)


def watch_unknown_states(
    states: tuple[UnknownStateReading, ...],
    *,
    now: str,
    window_seconds: int,
    window_start: str | None = None,
) -> tuple[SentinelFinding, ...]:
    """D-5's watch: B7's `UNKNOWN` external states, by age and by count. Nothing here expires one.

    B7 leaves an `UNKNOWN` external state open with no auto-expiry by design — the platform's
    answer is unknown, so guessing is how a duplicate submission happens. D-5 records the cost:
    that makes them a human queue, and a human queue with nobody watching it is a queue that grows.
    Age separates "still resolving" from "stranded"; count is a separate finding because a backlog
    of young quarantines still holds quota.

    N-52, and it is the whole reason this is a watch rather than a reaper: nothing in the Sentinel
    expires an unknown state. `refuse_to_expire_an_unknown_state` is the function that says so.
    """
    window = window_start or window_start_for(now, window_seconds)
    age_bound = threshold_for(UNKNOWN_STATE_AGE)
    count_bound = threshold_for(UNKNOWN_STATE_COUNT)
    found: list[SentinelFinding] = []

    for state in states:
        age = state.age(now)
        if age is None:
            found.append(
                _finding(
                    FindingKind.MEASUREMENT_FAILED,
                    state.idempotency_key,
                    detail=(
                        f"unknown state {state.idempotency_key} has no readable opened_at, so its "
                        "age — the only signal separating 'still resolving' from 'stranded' — is "
                        "unknown"
                    ),
                    bound=age_bound,
                    measured=None,
                    now=now,
                    window_seconds=window_seconds,
                    window_start=window,
                    reasons=("D-5: age is the only signal this watch has, and it was not there",),
                )
            )
            continue
        if age_bound.quantified and age > float(age_bound.value):
            why = state.reason_code or "no reason code"
            found.append(
                _finding(
                    FindingKind.UNKNOWN_STATE_AGED,
                    state.idempotency_key,
                    detail=(
                        f"unknown state {state.idempotency_key} ({why}) has been open for "
                        f"{age:g}s"
                        + (" holding resources" if state.resources_held else "")
                    ),
                    bound=age_bound,
                    measured=age,
                    now=now,
                    window_seconds=window_seconds,
                    window_start=window,
                    reasons=(
                        "D-5: B7 leaves UNKNOWN external states with no auto-expiry by design, "
                        "which makes them a human queue rather than a bug",
                        "N-52: nothing in the Sentinel expires one. This finding is the queue "
                        "becoming visible, not a cleanup being scheduled",
                    ),
                )
            )

    count = float(len(states))
    if count_bound.quantified and count > float(count_bound.value):
        found.append(
            _finding(
                FindingKind.UNKNOWN_STATE_BACKLOG,
                "quarantine",
                detail=(
                    f"{int(count)} unknown external states are open, "
                    f"{sum(1 for s in states if s.resources_held)} of them holding resources"
                ),
                bound=count_bound,
                measured=count,
                now=now,
                window_seconds=window_seconds,
                window_start=window,
                reasons=(
                    "a backlog holding quota is a cost even when every individual quarantine is "
                    "young, which is why count is watched separately from age",
                    "N-52: reported, never resolved. Only a human closes one of these",
                ),
            )
        )

    if not found and states:
        found.append(
            _clear(
                "quarantine",
                bound=count_bound,
                measured=count,
                detail=(
                    f"{int(count)} unknown external states open, all younger than "
                    f"{age_bound.value:g}s and under the backlog bound"
                ),
                now=now,
                window_seconds=window_seconds,
                window_start=window,
            )
        )
    return tuple(found)


def watch_liveness(readings: SweepInput) -> tuple[SentinelFinding, ...]:
    """All five liveness watches over one `SweepInput`, in the order §8 lists them.

    Takes the whole input rather than five argument lists so that a watch added later cannot be
    left out of the sweep by a caller who did not know about it. `sweeper.sweep` calls this one
    function; the individual watches stay public because a board that wants only the slot watch
    should not have to run the other four.
    """
    return (
        watch_progress(
            readings.jobs,
            now=readings.now,
            window_seconds=readings.window_seconds,
            window_start=readings.window_start,
        )
        + watch_heartbeats(
            readings.jobs,
            now=readings.now,
            window_seconds=readings.window_seconds,
            window_start=readings.window_start,
        )
        + watch_slots(
            readings.slots,
            now=readings.now,
            window_seconds=readings.window_seconds,
            window_start=readings.window_start,
        )
        + watch_rates(
            readings.rates,
            now=readings.now,
            window_seconds=readings.window_seconds,
            window_start=readings.window_start,
        )
        + watch_unknown_states(
            readings.unknown_states,
            now=readings.now,
            window_seconds=readings.window_seconds,
            window_start=readings.window_start,
        )
    )


def liveness_note(findings: tuple[SentinelFinding, ...]) -> str:
    """One paragraph for a board: what the five watches saw, and what none of them touched."""
    counted = {}
    for finding in findings:
        counted[finding.kind] = counted.get(finding.kind, 0) + 1
    parts = ", ".join(f"{kind}={count}" for kind, count in sorted(counted.items())) or "nothing"
    return (
        f"liveness watches: {parts}. No slot was freed, no job was requeued and no unknown state "
        "was expired — §3.1's must-not row for this file, checklist item 49, and N-52. Every one "
        "of these findings names the thing a repair would need, and a human or the control plane "
        "is what performs it"
    )


def refuse_to_free_a_slot(slot_id: str, *, reason: str = "") -> None:
    """§3.1's must-not row, as a function. The sweep knows the slot id; that is the temptation.

    §30.6's worked example ends with the Sentinel filing a finding and the *Judge* routing it, and
    checklist item 49 is one sentence: "the Sentinel detects; it never acts directly." A monitor
    that frees slots can free one that is legitimately held — the reservation table was read a
    second ago, not now — and the failure it causes looks exactly like the leak it reports.
    """
    raise SentinelWouldAct(
        f"the Sentinel will not free slot {slot_id}: checklist item 49 says the Sentinel detects "
        "and never acts directly, and §3.1's must-not row for liveness.py is 'free a slot or "
        "requeue a job'. The finding carries the slot id so the control plane can act on it; a "
        "monitor that frees a slot can free one that is legitimately held and cause the leak it "
        "would then report"
        + (f" (asked because: {reason})" if reason else ""),
        reason_code="SENTINEL_WOULD_ACT",
        action="free_slot",
        target=str(slot_id),
    )


def refuse_to_requeue_a_job(job_id: str, *, reason: str = "") -> None:
    """The other half of the same row, and the more dangerous one.

    D-1 is the reason. A job whose progress stopped may still be running with an expired lease;
    requeueing it is how one unit of work becomes two, and B7's whole idempotency apparatus exists
    because two of the same submission is not recoverable. So the stall is reported and the
    decision belongs to the queue's own owner.
    """
    raise SentinelWouldAct(
        f"the Sentinel will not requeue job {job_id}: a job whose progress stopped may still be "
        "running with an expired lease, and requeueing it is how one unit of work becomes two. "
        "D-1 is exactly that failure and B7's idempotency keys exist because a duplicate "
        "submission is not recoverable. The finding goes to the Judge; the queue's owner decides"
        + (f" (asked because: {reason})" if reason else ""),
        reason_code="SENTINEL_WOULD_ACT",
        action="requeue_job",
        target=str(job_id),
    )


def refuse_to_expire_an_unknown_state(idempotency_key: str, *, reason: str = "") -> None:
    """N-52 and D-5, as a function. The absence of a timer in B7 is a decision, not an oversight.

    B7 leaves an `UNKNOWN` external state open because the platform's answer is genuinely unknown,
    and a timer that closed one would be a guess about whether a submission landed. The Sentinel
    watching the age of these does not make the Sentinel the timer.
    """
    raise SentinelWouldAct(
        f"the Sentinel will not expire unknown state {idempotency_key}: B7 leaves these open with "
        "no auto-expiry by design (D-5) because the platform's answer is genuinely unknown, and "
        "N-52 says nothing here expires one. A timer closing an unknown state is a guess about "
        "whether a submission landed, which is the one guess B7's idempotency keys exist to avoid"
        + (f" (asked because: {reason})" if reason else ""),
        reason_code="SENTINEL_WOULD_ACT",
        action="expire_unknown_state",
        target=str(idempotency_key),
    )
