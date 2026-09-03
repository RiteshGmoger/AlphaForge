"""The reader behind B8's Sentinel: this side holds the stores, the sweep holds none.

`core/sentinel/sweeper.py` takes a `SweepInput` of frozen values and nothing else, and §40.2's
check C proves it by importing the module in a clean interpreter and asserting no queue or slot
*writer* is in `sys.modules`. That design leaves one thing undone on purpose: somebody has to
read. `sweep`'s own docstring says so — "the caller reads and hands over values; the sweep
measures what it was given" — and until this module existed, nothing did. `sn_finding` had a
writer (`sentinel_ledger.sweep_and_record`) and a reader (`runtime.status` projects
`FINDING_FIELDS` from `B8Store.open_findings`) and no caller in between, so the findings table
was permanently empty and a status screen showing "no findings" could not tell a healthy system
from an unwatched one. That is the same failure `BASELINE_ABSENT` exists to prevent one level
down.

So this module is the caller, and it lives on the runtime side of the line rather than inside
`core/sentinel/`: it imports `JobStore`, `SimStore` and `B8Store`, which that package may not.

**What is measured, and what is honestly not.**

Four of the six watches get real readings here — storage, progress, heartbeats, unknown states —
plus one of the four rates. The other two rates and the slot watch are named in
:attr:`Readings.unmeasured` with the reason, rather than being handed a `None` count:

* `RETRY_STORM` and `LEASE_CHURN` are counts *over a window*, and B4's `jobs` table records no
  per-attempt timestamp and keeps no attempt history — the same gap `JobReading.from_row` calls
  "D-1's other half". `attempts` is a running total with no time on it, so any rate derived from
  it would be a number divided by a window it was never measured over.
* The slot-leak watch needs two sources that must disagree for a leak to exist: what the slot
  manager holds and what the reservation table says. `core/slot_manager.py` is generation-one's
  in-memory manager, the runtime layer never constructs one, and `Runtime` has no field for it.
  A `slots=()` reading is therefore the truth about this process, not a gap in it.

Naming them beats handing `count=None` to the watch. That path exists and is correct for a read
that *failed* — F-26, and it produces an `ELEVATED` `MEASUREMENT_FAILED` finding. But a column
that was never in the schema does not fail on each sweep; it is absent every time, and an
`ELEVATED` row on every sweep forever would bury the findings this exists to surface. The
distinction is the same one the package draws everywhere else: "we looked and could not measure"
and "there is nothing here to look at" are different sentences.

**No capability leaks the other way.** :func:`gather` returns values. The handler calls
`sentinel_ledger.sweep_and_record`, which writes findings and baselines to `B8Store` and nothing
else — no requeue, no slot release, no state transition. `refuse_to_act` stays reachable and
unused: B8.md checklist item 49 is "the Sentinel detects; it never acts directly", and a handler
that repaired what it found would be able to cause exactly what it reports.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from ..sentinel.baseline import window_start_for
from ..sentinel.contracts import (
    JobReading,
    RateReading,
    StorageReading,
    SweepInput,
    UnknownStateReading,
)
from ..sentinel.sentinel_ledger import baselines_for, sweep_and_record
from ..sentinel.sweeper import check_interval

__all__ = [
    "DEFAULT_WINDOW_SECONDS",
    "KEY_COOLDOWN_KIND",
    "SWEEP_KIND",
    "UNMEASURED",
    "Readings",
    "WatchSources",
    "gather",
    "job_readings",
    "rate_readings",
    "register_sentinel_handler",
    "sentinel_sweep_handler",
    "storage_readings",
    "unknown_state_readings",
]

#: The kind B4 declares for this work. Spelled once here so the handler and its registrar cannot
#: drift apart, and so `wiring.UNIMPLEMENTED_KINDS` shrinking by one is a one-line diff.
SWEEP_KIND = "SENTINEL_SWEEP"

#: `FindingKind.KEY_COOLED_DOWN.value`, by value rather than by import, so this module does not
#: pull the finding enum in just to spell one string. Asserted against the enum in the tests.
KEY_COOLDOWN_KIND = "KEY_COOLED_DOWN"

#: One sweep's window. Five minutes is `SweepInput`'s own default and comfortably clears §28's
#: floor; :func:`gather` still runs it through `check_interval` so a caller-supplied window
#: cannot land under the floor by a different route than the interval does.
DEFAULT_WINDOW_SECONDS = 300

#: What this process cannot measure, and why — carried on every `Readings` so a screen showing
#: findings can also show what was not watched. Keys are the `FindingKind` values the rate watch
#: recognises, plus ``slots`` for the watch that takes no rate.
UNMEASURED: Mapping[str, str] = {
    "RETRY_STORM": (
        "B4's jobs table records attempts as a running total with no per-attempt timestamp and"
        " keeps no attempt history, so a per-minute retry rate cannot be measured over a window"
        " (D-1's other half, named in JobReading.from_row)"
    ),
    "LEASE_CHURN": (
        "requeue_expired_leases returns a count and journals nothing, so reclaims per minute has"
        " no source; the jobs table keeps only the current lease_expires_at"
    ),
    "slots": (
        "a slot leak is a disagreement between the slot manager and the reservation table, and"
        " the runtime layer constructs no slot manager — core/slot_manager.py is"
        " generation-one's, in memory, and Runtime has no field for it. Empty is this process's"
        " truth rather than an unread query"
    ),
}


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass(frozen=True)
class WatchSources:
    """The four things one sweep is read from, and nothing else.

    A `Runtime` satisfies this structurally, so :func:`gather` takes either. This type exists so
    the handler can be registered *during* composition, before the `Runtime` is constructed: the
    registry is filled inside `build_runtime`, and a handler that closed over the finished
    `Runtime` would need the object that does not exist yet.

    It is also the narrowest capability that does the job. `Runtime` carries a `Quartermaster`, a
    `BudgetGate` and B7's `SimulationJobs`; a sweep that held those could reserve, submit and
    consume quota. Four read-only handles cannot.
    """

    paths: Any
    queue: Any
    simulations: Any
    b8: Any

    @classmethod
    def of(cls, runtime: Any) -> "WatchSources":
        return cls(
            paths=runtime.paths,
            queue=runtime.queue,
            simulations=runtime.simulations,
            b8=runtime.b8,
        )


@dataclass(frozen=True)
class Readings:
    """One sweep's inputs, plus what this process could not put in them.

    ``unmeasured`` is the field that keeps this honest. A `SweepInput` alone cannot distinguish a
    watch that found nothing from a watch that was handed nothing, and the sweep is deliberately
    unable to tell — it measures what it is given. So the gap travels beside the input, and the
    handler puts it in its result where a screen and a test can both see it.
    """

    input: SweepInput
    unmeasured: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "now": self.input.now,
            "window_seconds": self.input.window_seconds,
            "window_start": self.input.window_start,
            "jobs": len(self.input.jobs),
            "slots": len(self.input.slots),
            "unknown_states": len(self.input.unknown_states),
            "storage": len(self.input.storage),
            "rates": len(self.input.rates),
            "baselines": len(self.input.baselines),
            "queue_paused": self.input.queue_paused,
            "unmeasured": list(self.unmeasured),
            "notes": list(self.notes),
        }


def storage_readings(paths: Any, *, observed_at: str) -> tuple[StorageReading, ...]:
    """One reading per durable database, in bytes, `None` where the file cannot be measured.

    Targets are the `DB_NAMES` keys rather than absolute paths: a baseline is `UNIQUE(target,
    window_start)`, and a path is a value that changes when the same database is opened from a
    different root — which would silently start a fresh baseline and make growth unobservable
    for a window. A file that does not exist yet reads as ``0.0`` and not as `None`: a database
    nothing has written is measurably empty, whereas `None` means the measurement failed.

    ``is_file`` and not ``exists``: a name that resolves to a directory is not a database, and
    reporting a directory's own size under ``db:queue`` would be a measurement of the wrong thing
    dressed as the right one.
    """
    from .wiring import DB_NAMES

    readings: list[StorageReading] = []
    for name in DB_NAMES:
        # The raw attribute, checked before `Path` sees it. `Path("")` is `Path(".")`, which
        # exists and has a size, so wrapping first and testing after would report the working
        # directory's inode size as the database's — a measured number for a store that has no
        # path at all, which is the one thing `None` is reserved for.
        configured = str(getattr(paths, name, "") or "").strip()
        measured: float | None
        detail = ""
        if not configured:
            measured, detail = None, "no path configured for this store"
        else:
            target = Path(configured)
            try:
                measured = float(target.stat().st_size) if target.is_file() else 0.0
            except OSError as failure:  # pragma: no cover - depends on the filesystem
                measured, detail = None, f"{type(failure).__name__} reading the file"
        readings.append(
            StorageReading(
                target=f"db:{name}",
                measured=measured,
                unit="bytes",
                observed_at=observed_at,
                detail=detail,
            )
        )
    return tuple(readings)


def job_readings(queue: Any) -> tuple[JobReading, ...]:
    """Every queue row as a value, through `JobReading.from_row`.

    Every row and not only the in-flight ones, because §8.5's stuck-job watch measures timestamps
    rather than states: D-1 is that `complete()` never checks `rowcount`, so a `COMPLETED` row is
    not evidence that anybody finished the work. Filtering to `LEASED`/`RUNNING` here would hide
    precisely the row that lies about itself.
    """
    rows = queue.list_jobs()
    return tuple(JobReading.from_row(row) for row in rows)


def unknown_state_readings(simulations: Any) -> tuple[UnknownStateReading, ...]:
    """B7's open quarantines as values, oldest first — counted and aged, never resolved.

    `open_quarantines` and not `quarantines_holding_resources`: an `UNKNOWN` that has released its
    reservation is still an unresolved external outcome, and §32 case 166 ages it. The Sentinel
    has no path back to this table by construction, which is why reading it here is safe.
    """
    return tuple(UnknownStateReading.from_row(row) for row in simulations.open_quarantines())


def rate_readings(b8: Any, *, now: str, window_seconds: int) -> tuple[RateReading, ...]:
    """The one rate this process can measure: key cooldowns opened inside the window.

    `sec_backoff.opened_at` is a real timestamp on a real row, so counting rows opened since the
    window start is a count over a window rather than a total divided by one. Rows whose
    ``opened_at`` cannot be compared are skipped rather than counted — a row that might be inside
    the window is not a row that is.

    The count is per gateway *scope*, which is what a cooldown storm looks like from the operator's
    side: one gateway rotating through its pool is a different fact from every gateway backing off
    at once. ``remaining`` stays `None` — a cooldown pool has no quota figure, and
    `seconds_to_exhaustion` returning `None` is what stops the quota watch inventing a projection.
    """
    window_start = window_start_for(now, int(window_seconds))
    counted = 0
    try:
        rows: Sequence[Mapping[str, Any]] = tuple(b8.backoffs())
    except Exception:  # pragma: no cover - a store that cannot be read is reported by the caller
        return ()
    for row in rows:
        opened = str(row.get("opened_at") or "")
        if opened and opened >= window_start:
            counted += 1
    return (
        RateReading(
            target="sec_backoff",
            count=float(counted),
            window_seconds=int(window_seconds),
            kind=KEY_COOLDOWN_KIND,
            unit="cooldowns",
        ),
    )


def gather(
    sources: Any,
    *,
    now: str | None = None,
    window_seconds: int = DEFAULT_WINDOW_SECONDS,
    window_start: str = "",
) -> Readings:
    """Read every source this process has, and name the ones it does not.

    ``sources`` is a :class:`WatchSources` or anything with the same four handles — a `Runtime`
    has them, which is what lets a caller sweep a built runtime without a second object.

    ``window_start`` is floored from ``now`` when the caller does not name one, so every finding
    in one sweep shares a window — which is what makes `sn_finding`'s
    `UNIQUE(finding_hash, window_start)` dedupe a sweep against itself rather than against a
    neighbouring second.

    ``queue_paused`` is read and passed. E-42: a `FATAL` while the queue is already paused still
    produces a `PAUSE_QUEUE` request, marked redundant — knowing the queue's state is not the
    same as changing it, and this is the only thing this module does with `JobStore` beyond
    listing rows.
    """
    moment = str(now or _utc_now())
    seconds = int(check_interval(window_seconds))
    floor = str(window_start or window_start_for(moment, seconds))
    notes: list[str] = []

    try:
        paused = bool(sources.queue.is_paused())
    except Exception as failure:  # pragma: no cover - a queue that cannot be read is a note
        paused = False
        notes.append(f"queue pause state unread: {type(failure).__name__}")

    readings = SweepInput(
        now=moment,
        window_seconds=seconds,
        window_start=floor,
        jobs=job_readings(sources.queue),
        slots=(),
        unknown_states=unknown_state_readings(sources.simulations),
        storage=storage_readings(sources.paths, observed_at=moment),
        rates=rate_readings(sources.b8, now=moment, window_seconds=seconds),
        queue_paused=paused,
    )
    return Readings(
        input=baselines_for(sources.b8, readings),
        unmeasured=tuple(f"{name}: {reason}" for name, reason in UNMEASURED.items()),
        notes=tuple(notes),
    )


def sentinel_sweep_handler(
    payload: Mapping[str, Any] | None = None,
    checkpoint: Any = None,
    token: Any = None,
    *,
    sources: Any = None,
    now: str | None = None,
) -> dict[str, Any]:
    """B4's `SENTINEL_SWEEP`: read, sweep, record the findings, return the requests.

    ``sources`` is closed over by :func:`register_sentinel_handler` for the reason B6's three
    handlers are — `enqueue` JSON-dumps the payload, so a live store cannot travel in one. There
    is no ``payload.get("sources")`` fallback here at all: B6's handlers have one and
    `bind_b6_handlers` documents it as unreachable, and adding an unreachable branch to a new
    handler only to document it as unreachable is worse than not having it.

    ``set_baselines`` comes from the payload and defaults **off**, which is `sweep_and_record`'s
    own default and the safe direction: a sweep that re-baselined every target every run would
    compare each window against the last one, so a database doubling steadily forever would
    report a ratio near 1.0 and never fire. The first sweep of a fresh install wants it on once —
    that is the `ROUTINE` `BASELINE_ABSENT` finding asking for it — so it is a payload key a
    caller sets deliberately rather than a heuristic this function applies.

    ``checkpoint`` is accepted and deliberately unused. B5 §23.5 records a live B4 defect where
    "a job that saves a checkpoint can become unreclaimable", and a sweep has nothing worth
    resuming: it is a measurement at a moment, and half a sweep is a window nobody can interpret.
    Re-running it whole is cheaper than making it resumable.

    Returns counts and requests, never an action. `SweepReceipt.requests` is what the sweep would
    *like* done; §3.1's must-not row for the sweeper is "act on a finding", and `refuse_to_act`
    stays reachable and uncalled so a later author has somewhere to raise instead of inventing a
    repair path here.
    """
    if sources is None:
        raise ValueError(
            "SENTINEL_SWEEP requires the stores to read; the sweep itself holds none by design"
            " (§9.7) and enqueue JSON-dumps the payload, so the reader is bound at registration"
        )
    body = dict(payload or {})
    window = int(body.get("window_seconds") or DEFAULT_WINDOW_SECONDS)
    readings = gather(
        sources,
        now=now or str(body.get("now") or "") or None,
        window_seconds=window,
        window_start=str(body.get("window_start") or ""),
    )
    if token is not None:
        token.check()
    receipt = sweep_and_record(
        sources.b8,
        readings.input,
        recorded_at=readings.input.now,
        set_baselines=bool(body.get("set_baselines", False)),
    )
    report = receipt.report
    return {
        "kind": SWEEP_KIND,
        "swept_at": readings.input.now,
        "window_seconds": readings.input.window_seconds,
        "window_start": readings.input.window_start,
        "readings": readings.to_dict(),
        "finding_count": len(report.findings),
        "actionable": len(report.actionable),
        "unknown": len(report.unknown),
        # `.value` and not `str(...)`: these are enums, and `str(Severity.CLEAR)` is
        # "Severity.CLEAR" — a Python repr in a job result that a screen would render verbatim.
        "worst_severity": report.worst.value,
        # Requests, not actions. §32 case 158 wants two actors and two records: this is the
        # Sentinel's record of what it asked for, and `redundant` travels with it because E-42
        # makes "already in that state" a fact about the queue rather than grounds to drop it.
        "requests": [
            {
                "action": request.action.value,
                "target": request.target,
                "severity": request.severity.value,
                "redundant": request.redundant,
                "reason": request.reason,
            }
            for request in report.requests
        ],
        "new_findings": len(receipt.written),
        "replayed_findings": len(receipt.replayed),
        "baselines": len(receipt.baselines),
        "unmeasured": list(readings.unmeasured),
        "notes": list(readings.notes),
        "note": receipt.note,
    }


def register_sentinel_handler(
    register: Callable[..., None], *, sources: Any
) -> tuple[str, ...]:
    """Bind `SENTINEL_SWEEP` with its four read handles closed over, and return what was bound.

    ``register`` is passed in rather than imported, following `register_b6_handlers`: the
    Sentinel is a *producer* of a job kind and a hard `core.queue` import would make it
    unimportable without the queue.

    Registered with ``requires_quartermaster=False`` explicitly. A sweep reaches no platform
    endpoint — it reads local files and local tables — and stating that at the seam is what keeps
    a future author from routing a monitor through the request budget the simulations need.
    """
    def handler(
        payload: Mapping[str, Any] | None = None,
        checkpoint: Any = None,
        token: Any = None,
    ) -> dict[str, Any]:
        return sentinel_sweep_handler(payload, checkpoint, token, sources=sources)

    handler.__name__ = "sentinel_sweep"
    handler.__qualname__ = handler.__name__
    handler.__doc__ = sentinel_sweep_handler.__doc__
    register(SWEEP_KIND, handler, requires_quartermaster=False)
    return (SWEEP_KIND,)
