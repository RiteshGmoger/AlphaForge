"""§9.7's sweep: every watch, one window, no write capability, and a floor on how often it runs.

§3.1's row. Must: "run every watch, collect findings." Must not: "**act on a finding**." §9.7 adds
the sentence the whole package is built around — the sweep "holds no write capability to the queue,
the slot manager, or any entity table" — and §40.2's check C is the test: import
`core.sentinel.sweeper` and assert no queue or slot **writer** module is in `sys.modules`.

That check cannot be satisfied by care. `core/queue/job_store.py` and `core/slot_manager.py` each
mix readers and writers in one class, so importing either at all fails it. So the mechanism is the
argument type: `sweep` takes a `SweepInput` of frozen readings, and no module in this package
imports `core.b8_store`, `core.queue`, `core.slot_manager`, `core.simulation.sim_store` or
`core.quartermaster`. The caller reads and hands over values; the sweep measures what it was given.
`sentinel_ledger.py` is the one module that touches a store, it imports this one, and this one has
no way to reach it.

**The floor, and why it is enforced rather than documented.** §28: the sweep interval is
"configurable, with a floor", because "a sweep that runs continuously is itself a load problem". §27
marks a sweep `[UNMEASURED]` and calls it "the most likely source of surprise" — it touches the
filesystem and every table. A configurable interval with no floor is one config edit away from the
monitor being the outage it exists to detect, so `check_interval` raises.

**What a sweep is, in order.** Storage growth first — it is the watch with a baseline, and E-39's
`ROUTINE` on a first run is the finding an operator will see before any other — then the five
liveness watches in the order §8 lists them. The order is stable so two sweeps over identical
readings produce identical reports, which is what lets a caller diff one against the next.

Pure: no clock, no store, no provider, no filesystem, no randomness. `now` arrives on the
`SweepInput` and every threshold arrives from `thresholds.py`.
"""

from __future__ import annotations

from .baseline import window_start_for
from .contracts import SentinelFinding, SentinelReport, SweepInput
from .errors import SentinelWouldAct, SweepIntervalTooSmall
from .liveness import (
    watch_heartbeats,
    watch_progress,
    watch_rates,
    watch_slots,
    watch_unknown_states,
)
from .report import report
from .storage_watch import watch_storage
from .thresholds import THRESHOLD_VERSION, thresholds_note, threshold_for

__all__ = [
    "SWEEP_INTERVAL_FLOOR",
    "SWEEP_INTERVAL_FLOOR_SECONDS",
    "check_interval",
    "refuse_to_act",
    "sweep",
    "sweep_and_report",
    "sweep_note",
    "watches",
]

#: §28's floor, by name. The number lives in `thresholds.py` like every other bound.
SWEEP_INTERVAL_FLOOR = "sweep_interval_floor_seconds"

#: The number itself, read once at import so a caller can show it without a lookup. `POLICY`: this
#: is B8's own rule about its own load, not a measurement of anything.
SWEEP_INTERVAL_FLOOR_SECONDS: float = float(threshold_for(SWEEP_INTERVAL_FLOOR).value or 60.0)


def check_interval(seconds: float) -> float:
    """``seconds`` if it clears §28's floor; `SweepIntervalTooSmall` otherwise.

    Returns the interval rather than `None` so a caller can write
    ``interval = check_interval(configured)`` and have no path that uses an unchecked value.

    A non-positive interval is refused by the same error and not by a different one: "run
    continuously" and "run every zero seconds" are the same request, and §27's note that a sweep is
    "the most likely source of surprise" applies to both.
    """
    try:
        interval = float(seconds)
    except (TypeError, ValueError):
        raise SweepIntervalTooSmall(
            f"{seconds!r} is not a sweep interval; §28 makes the interval configurable with a "
            f"floor of {SWEEP_INTERVAL_FLOOR_SECONDS:g}s, and an unreadable value is not a "
            "configuration, it is a missing one",
            reason_code="SWEEP_INTERVAL_TOO_SMALL",
            requested=str(seconds),
            floor=f"{SWEEP_INTERVAL_FLOOR_SECONDS:g}",
        ) from None
    if interval < SWEEP_INTERVAL_FLOOR_SECONDS:
        raise SweepIntervalTooSmall(
            f"a sweep every {interval:g}s is below §28's floor of "
            f"{SWEEP_INTERVAL_FLOOR_SECONDS:g}s. §28: 'a sweep that runs continuously is itself a "
            "load problem', and §27 marks a sweep [UNMEASURED] and 'the most likely source of "
            "surprise' because it touches the filesystem and every table. The floor is POLICY, so "
            "it is not a number to tune — a monitor that causes the load it reports has no way to "
            "tell you it is doing that",
            reason_code="SWEEP_INTERVAL_TOO_SMALL",
            requested=f"{interval:g}",
            floor=f"{SWEEP_INTERVAL_FLOOR_SECONDS:g}",
        )
    return interval


def sweep(readings: SweepInput) -> tuple[SentinelFinding, ...]:
    """§9.7's `sweep`: every watch over one window, findings in a stable order.

    Takes one `SweepInput` — the whole point. §9.7 gives the sweep "no write capability to the
    queue, the slot manager, or any entity table", and holding no capability is achieved by holding
    no object: every argument here is a frozen value the caller measured. A `JobStore` parameter
    would be one `requeue_expired_leases` call away from acting however carefully this function was
    written, which is why §40.2's check C looks at `sys.modules` rather than at the source.

    Returns findings and nothing else. `sweep_and_report` groups them; `report.report` decides the
    worst level and what to ask for; `sentinel_ledger.sweep_and_record` is the only thing that
    writes. Each of those is a separate function so the read-only part of the sweep can be run,
    tested and shown on a board without the writing part existing anywhere near it.
    """
    window = readings.window_start or window_start_for(readings.now, readings.window_seconds)
    common = {
        "now": readings.now,
        "window_seconds": readings.window_seconds,
        "window_start": window,
    }
    return (
        watch_storage(readings.storage, readings.baselines, **common)
        + watch_progress(readings.jobs, **common)
        + watch_heartbeats(readings.jobs, **common)
        + watch_slots(readings.slots, **common)
        + watch_rates(readings.rates, **common)
        + watch_unknown_states(readings.unknown_states, **common)
    )


def sweep_and_report(readings: SweepInput) -> SentinelReport:
    """`sweep`, then `report.report`. One value out, nothing dispatched.

    ``queue_paused`` travels from the input into the report, which is E-42: a `FATAL` while the
    queue is already paused still produces a `PAUSE_QUEUE` request, marked redundant. Knowing the
    queue's state is not the same as changing it, and this is the seam where that distinction is
    visible — the flag comes in as a reading and leaves as a fact on a request.
    """
    findings = sweep(readings)
    return report(
        findings,
        now=readings.now,
        window_start=readings.window_start,
        window_seconds=readings.window_seconds,
        queue_paused=readings.queue_paused,
    )


def watches() -> tuple[dict[str, object], ...]:
    """Every watch this sweep runs, its bounds, and the thing §3.1 says it must not do.

    Exists so a review screen can show the watch list without importing six modules, and so a
    watch added later without a must-not row is visible as a gap. The `must_not` strings are the
    ones in §3.1's table rather than paraphrases, because a paraphrase is where a rule starts
    drifting.
    """
    return (
        {
            "watch": "storage",
            "function": "storage_watch.watch_storage",
            "bounds": (
                "growth_ratio_per_window",
                "shrink_ratio_per_window",
                "row_growth_per_window",
                "storage_bytes_ceiling",
            ),
            "must": "growth against a baseline, over a window",
            "must_not": "delete anything",
            "refusals": ("refuse_to_delete", "refuse_to_free_space"),
        },
        {
            "watch": "progress",
            "function": "liveness.watch_progress",
            "bounds": ("stale_progress_seconds",),
            "must": "progress, leases, slots, rates",
            "must_not": "free a slot or requeue a job",
            "refusals": ("refuse_to_requeue_a_job",),
        },
        {
            "watch": "heartbeats",
            "function": "liveness.watch_heartbeats",
            "bounds": ("stale_heartbeat_seconds",),
            "must": "progress, leases, slots, rates",
            "must_not": "free a slot or requeue a job",
            "refusals": ("refuse_to_requeue_a_job",),
        },
        {
            "watch": "slots",
            "function": "liveness.watch_slots",
            "bounds": ("leaked_slots",),
            "must": "progress, leases, slots, rates",
            "must_not": "free a slot or requeue a job",
            "refusals": ("refuse_to_free_a_slot",),
        },
        {
            "watch": "rates",
            "function": "liveness.watch_rates",
            "bounds": (
                "retry_attempts_per_minute",
                "lease_reclaims_per_minute",
                "key_cooldowns_per_hour",
                "quota_exhaustion_seconds",
            ),
            "must": "progress, leases, slots, rates",
            "must_not": "free a slot or requeue a job",
            "refusals": (),
        },
        {
            "watch": "unknown_states",
            "function": "liveness.watch_unknown_states",
            "bounds": ("unknown_state_age_seconds", "unknown_state_count"),
            "must": "count and age of unknown external states (D-5)",
            "must_not": "expire one (N-52)",
            "refusals": ("refuse_to_expire_an_unknown_state",),
        },
        {
            "watch": "report",
            "function": "report.report",
            "bounds": (),
            "must": "dedupe by hash, worst-wins severity",
            "must_not": "route around the Judge to the control plane",
            "refusals": (
                "refuse_to_route_around_the_judge",
                "refuse_to_pause_the_queue",
                "refuse_to_escalate",
            ),
        },
        {
            "watch": "sweeper",
            "function": "sweeper.sweep",
            "bounds": ("sweep_interval_floor_seconds",),
            "must": "run every watch, collect findings",
            "must_not": "act on a finding",
            "refusals": ("refuse_to_act",),
        },
    )


def sweep_note() -> str:
    """One paragraph a review screen can show above the findings: what ran, and on what numbers."""
    return (
        f"{len(watches())} watches, one window, no write capability: sweep() takes frozen readings "
        "because §9.7 gives it none, and §40.2's check C asserts no queue or slot writer module "
        f"is importable from here. Sweeps no more often than every {SWEEP_INTERVAL_FLOOR_SECONDS:g}"
        f"s (§28's floor, POLICY). Thresholds from table {THRESHOLD_VERSION}. " + thresholds_note()
    )


def refuse_to_act(action: str, *, target: str = "", reason: str = "") -> None:
    """§3.1's must-not row for this file, and checklist item 49 in one function.

    The catch-all. `storage_watch`, `liveness` and `report` each refuse the specific thing they
    would be tempted into; this one refuses the general case, so a new watch added later has
    somewhere to raise before its author invents a repair path. §32 case 157 is this function.
    """
    raise SentinelWouldAct(
        f"the Sentinel will not {action}"
        + (f" on {target}" if target else "")
        + ": B8.md checklist item 49 is one sentence — 'The Sentinel detects; it never acts "
        "directly' — and §3.1's must-not row for sweeper.py is 'act on a finding'. A monitor that "
        "acts can cause what it reports, and the report would look identical either way. Collect "
        "the finding, hand it to the Judge, and let the control plane decide"
        + (f" (asked because: {reason})" if reason else ""),
        reason_code="SENTINEL_WOULD_ACT",
        action=str(action),
        target=str(target),
    )
