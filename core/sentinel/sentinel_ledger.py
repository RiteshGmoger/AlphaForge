"""The only module in `core/sentinel` that touches a store. Nothing here measures anything.

Everything else in this package is arithmetic and text over frozen readings. This is the seam, and
it is a separate file for a stronger reason than the precedent: §40.2's check C imports
`core.sentinel.sweeper` and asserts that no queue or slot **writer** module is reachable. That check
is only meaningful if the sweep genuinely cannot reach one, so the dependency runs one way — this
module imports `sweeper`, and `sweeper` has no idea this module exists.

The direction matters more than the file split. `sweep(SweepInput)` is handed values; there is no
object on it to call. `sweep_and_record(store, readings)` has a store, and the only two things it
does with it are `record_finding` and `set_baseline` — both `INSERT`s into `sn_finding` and
`sn_baseline`, the Sentinel's own two tables. It writes no job row, frees no slot, and touches no
entity table, which is the difference between "the monitor records what it saw" and the thing
checklist item 49 forbids.

What this module holds that the pure modules cannot:

- **`recorded_at` is the writer's clock and `detected_at` is the sweep's.** Both go in the row. A
  finding detected at 09:00 and recorded at 12:00 is visible as exactly that, which is what makes a
  late-recorded finding distinguishable from a late-*happening* one.
- **Replay is reported, not hidden.** `record_finding` returns `written=False` when §6.4's
  `UNIQUE(finding_hash, window_start)` already had the row. That `False` is E-41's dedupe working:
  the same leak on the fortieth sweep of one window is one row, and reporting it as new would make
  one problem forty alerts. The next window's identical leak is a fresh row, and it should be.
- **`finding_id` is derived, not generated.** `digest({finding_hash, window_start})` — the same pair
  the unique constraint is on — so a retried write computes the same primary key rather than a new
  one that collides on the constraint and looks like an integrity failure.
- **Nothing here decides anything.** `record_report` writes the findings and returns the requests
  untouched. `ControlPlaneRequest` values are handed back to the caller; §3.1's must-not row for
  `report.py` is "route around the Judge to the control plane" and adding a dispatch here would be
  the same violation one file over.

There is no `pause_queue`, no `free_slot`, no `resolve`, and nothing here takes an HTTP client or a
queue. Deliberately **not** re-exported from `core/sentinel/__init__.py`, following
`tracking_ledger`, `submission_ledger`, `gate_ledger`, `council_ledger`, `decision_journal`,
`sweep_ledger` and `strategy_ledger`. `from core.sentinel import record_finding` raises
`ImportError`, and a test asserts it — both because a reviewer should see a writer in an import
line, and because a test proving the Sentinel reaches no writer has to stay true.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from ..b8_hash import digest
from ..judges.severity import Severity
from .baseline import set_baseline, window_start_for
from .contracts import (
    Baseline,
    ControlPlaneRequest,
    SentinelFinding,
    SentinelReport,
    SweepInput,
)
from .sweeper import sweep_and_report

if TYPE_CHECKING:  # pragma: no cover - import cycle avoidance only
    from ..b8_store import B8Store

__all__ = [
    "BaselineReceipt",
    "FindingReceipt",
    "SweepReceipt",
    "baselines_for",
    "finding_id_for",
    "findings_for",
    "open_findings",
    "record_baseline",
    "record_finding",
    "record_referenced_baselines",
    "record_report",
    "stored_baselines",
    "sweep_and_record",
]


def finding_id_for(finding: SentinelFinding) -> str:
    """`sn_finding`'s primary key, derived from the pair its unique constraint is on.

    Derived rather than random so a retried write lands on the same row. A fresh uuid would satisfy
    the primary key and violate `UNIQUE(finding_hash, window_start)`, which the store reports as a
    replay — correct, but it would leave an id that never existed in the caller's receipt.
    """
    return digest({"finding_hash": finding.finding_hash, "window_start": finding.window_start})


@dataclass(frozen=True)
class FindingReceipt:
    """What recording one finding did.

    ``written`` is `False` on a replay: the same finding in the same window, which §6.4 makes one
    row. That is E-41 working rather than a failure, so it is a field on a receipt and not an
    exception. The finding travels whole so a caller looping over receipts can read the severity and
    the reasons back without re-reading the store.
    """

    finding: SentinelFinding
    finding_id: str
    written: bool

    @property
    def finding_hash(self) -> str:
        return self.finding.finding_hash

    @property
    def replayed(self) -> bool:
        """Was this finding already recorded for this window? E-41's count, one sweep at a time."""
        return not self.written

    @property
    def severity(self) -> Severity:
        return Severity(self.finding.severity)

    @property
    def line(self) -> str:
        tail = " (already recorded in this window; E-41's dedupe)" if self.replayed else ""
        return f"{self.finding.log_line}{tail}"


@dataclass(frozen=True)
class BaselineReceipt:
    """What recording one baseline did. ``written`` is `False` for a second baseline in one window.

    `sn_baseline`'s `UNIQUE(target, window_start)` is what collapses that second write, and the
    collapse is right: two measurements of one target inside one window are one window's baseline,
    and letting the later one win would move the comparison point under a growth watch mid-window.
    """

    baseline: Baseline
    written: bool

    @property
    def baseline_id(self) -> str:
        return self.baseline.baseline_id

    @property
    def absent(self) -> bool:
        """Was this a baseline of nothing? §8.5's `BASELINE_ABSENT`, and it is not a zero."""
        return self.baseline.absent

    @property
    def replayed(self) -> bool:
        return not self.written


@dataclass(frozen=True)
class SweepReceipt:
    """One sweep: what it found, what was new, and what it is asking for.

    ``requests`` is carried unchanged from the report. Nothing in this module honours one — §32 case
    158 wants two actors and two records, and this is the first record. A caller that pauses the
    queue writes its own row naming itself.
    """

    report: SentinelReport
    receipts: tuple[FindingReceipt, ...] = ()
    baselines: tuple[BaselineReceipt, ...] = ()

    @property
    def requests(self) -> tuple[ControlPlaneRequest, ...]:
        return self.report.requests

    @property
    def worst(self) -> Severity:
        return Severity(self.report.worst)

    @property
    def written(self) -> tuple[FindingReceipt, ...]:
        """The findings that were new in this window — what an alert layer has not seen yet."""
        return tuple(receipt for receipt in self.receipts if receipt.written)

    @property
    def replayed(self) -> tuple[FindingReceipt, ...]:
        """The findings that were already recorded. E-41: a count, not a second alert."""
        return tuple(receipt for receipt in self.receipts if receipt.replayed)

    @property
    def note(self) -> str:
        return (
            f"sweep at {self.report.swept_at} over a {self.report.window_seconds}s window starting "
            f"{self.report.window_start}: {len(self.receipts)} findings, {len(self.written)} new, "
            f"{len(self.replayed)} already recorded in this window (E-41), worst "
            f"{self.worst.value}, {len(self.requests)} requests for the control plane to consider"
        )


def record_finding(
    store: "B8Store", finding: SentinelFinding, *, recorded_at: str | None = None
) -> FindingReceipt:
    """`INSERT` one finding into `sn_finding`, with its event row (§23.1).

    ``recorded_at`` is the writer's clock and is optional only because the store defaults it to
    ``detected_at``. Passing it is better: the pair is what makes a finding recorded three hours
    after it was detected visible rather than merely plausible.

    The `SentinelFinding` was already validated at construction — a `threshold_source` §6.4
    recognises, a `CLEAR` that actually measured something — so what the store adds is the
    append-only guarantee and §6.4's per-window dedupe, not a second opinion on the finding.
    """
    finding_id = finding_id_for(finding)
    written = bool(
        store.record_finding(
            finding_id=finding_id,
            **finding.fields,
            recorded_at=None if recorded_at is None else str(recorded_at),
        )
    )
    return FindingReceipt(finding=finding, finding_id=finding_id, written=written)


def record_baseline(
    store: "B8Store", baseline: Baseline
) -> BaselineReceipt:
    """`INSERT` one baseline into `sn_baseline`. A `None` measurement is recorded as `None`.

    §8.5's `BASELINE_ABSENT` is a real state, and the store's own column comment is the argument:
    "a watch with a baseline of zero reports growth from zero. Conflating them is how 'the database
    grew 400%' gets reported about an empty database." So a baseline that measured nothing is written
    with `measured=NULL` rather than being skipped — the row is what tells the next sweep that
    somebody tried.
    """
    written = bool(store.set_baseline(**baseline.fields))
    return BaselineReceipt(baseline=baseline, written=written)


def record_report(
    store: "B8Store", report: SentinelReport, *, recorded_at: str | None = None
) -> SweepReceipt:
    """Record every finding in a report and hand the requests back untouched.

    One row per **group**, not per finding: the report has already collapsed forty sweeps of one
    leak into one group by `finding_hash` (E-41), and `sn_finding`'s `UNIQUE(finding_hash,
    window_start)` would collapse them again anyway. Writing the group's latest finding means the
    stored `measured` is the most recent one, which is the number an operator wants.

    The requests are returned, never honoured. §3.1's must-not row for `report.py` is "route around
    the Judge to the control plane"; a dispatch here would be that violation one file over, and this
    module is the one place in the package that would have the connection to do it.
    """
    receipts = tuple(
        record_finding(store, group.finding, recorded_at=recorded_at) for group in report.groups
    )
    return SweepReceipt(report=report, receipts=receipts)


def record_referenced_baselines(
    store: "B8Store", readings: SweepInput
) -> tuple[BaselineReceipt, ...]:
    """Write every baseline this sweep compared against, so the findings can point at them.

    `sn_finding.baseline_id` is `REFERENCES sn_baseline(baseline_id)`, and a growth finding carries
    the id of the baseline it divided by. A caller that measured a baseline in this process and handed
    it to the sweep as a value has a finding whose provenance is a foreign key to a row that does not
    exist — SQLite refuses the insert, and refusing it is right: a finding saying "grew 5x against
    baseline b" is unreadable when nobody can look up b.

    So this is idempotent bookkeeping rather than a decision. It is separate from
    ``set_baselines``, which is about measuring a *new* baseline out of this sweep's own readings —
    that one moves the comparison point and is the caller's call. This one only stores the number the
    caller already compared against. A baseline already in `sn_baseline` comes back ``written=False``.
    """
    return tuple(record_baseline(store, baseline) for baseline in readings.baselines)


def sweep_and_record(
    store: "B8Store",
    readings: SweepInput,
    *,
    recorded_at: str | None = None,
    set_baselines: bool = False,
) -> SweepReceipt:
    """The whole cycle: sweep the readings, record the findings, return the requests.

    ``set_baselines`` is off by default and that is the safe direction. A sweep that re-baselined
    every target on every run would make growth unobservable: each window would compare against the
    last window's measurement, so a database doubling steadily forever would report a ratio near 1.0
    and never fire. §3.1 is explicit that growth is measured "against a baseline, over a window", so
    setting one is a decision a caller makes — typically on the first sweep, when E-39's `ROUTINE`
    findings say there is nothing to compare against yet.

    When it is on, one baseline per storage reading that actually measured something, for this
    sweep's window. A reading that measured nothing is skipped rather than written as absent: the
    caller asked for baselines to be *set*, and a row of `NULL` would satisfy
    `UNIQUE(target, window_start)` and block the real measurement for the rest of the window.

    Whatever ``set_baselines`` says, the baselines the sweep *compared against* are written first —
    see `record_referenced_baselines` for why that is a foreign key and not a policy.
    """
    referenced = record_referenced_baselines(store, readings)
    report = sweep_and_report(readings)
    receipt = record_report(store, report, recorded_at=recorded_at)
    written: list[BaselineReceipt] = list(referenced)
    if not set_baselines:
        return SweepReceipt(
            report=receipt.report, receipts=receipt.receipts, baselines=tuple(written)
        )

    window = readings.window_start or window_start_for(readings.now, readings.window_seconds)
    for reading in readings.storage:
        if not reading.measurable:
            continue
        written.append(
            record_baseline(
                store,
                set_baseline(
                    reading.target,
                    readings.window_seconds,
                    measured=reading.measured,
                    unit=reading.unit,
                    now=window,
                ),
            )
        )
    return SweepReceipt(
        report=receipt.report, receipts=receipt.receipts, baselines=tuple(written)
    )


def stored_baselines(store: "B8Store", target: str) -> tuple[Baseline, ...]:
    """Every stored baseline for one target as `Baseline` values, oldest window first.

    Re-validated through `Baseline.from_row` on the way out, so a row written before a schema change
    surfaces as a value this package understands or not at all — rather than as a growth ratio
    computed from a column that no longer means what the watch thinks it means.
    """
    return tuple(Baseline.from_row(row) for row in store.baselines(str(target)))


def baselines_for(store: "B8Store", readings: SweepInput) -> SweepInput:
    """``readings`` with every stored baseline for its storage targets attached.

    Here rather than in `sweeper` because reading `sn_baseline` needs a store, and the sweep must
    not have one. The `SweepInput` that comes back is the one to sweep: a caller that skipped this
    step would get E-39's `BASELINE_ABSENT` findings on a system that has baselines, which reads as
    a first run forever.
    """
    collected: list[Baseline] = []
    for reading in readings.storage:
        collected.extend(stored_baselines(store, reading.target))
    return SweepInput(
        now=readings.now,
        window_seconds=readings.window_seconds,
        window_start=readings.window_start,
        jobs=readings.jobs,
        slots=readings.slots,
        unknown_states=readings.unknown_states,
        storage=readings.storage,
        rates=readings.rates,
        baselines=tuple(readings.baselines) + tuple(collected),
        queue_paused=readings.queue_paused,
    )


def findings_for(
    store: "B8Store", *, target: str | None = None, severity: str | None = None
) -> list[dict[str, Any]]:
    """Stored findings, newest first, exactly as stored. Rows rather than values on purpose.

    A finding read back is a historical record: it carries the threshold that fired it and the table
    version implied by that number, and re-validating it through `SentinelFinding` would silently
    re-settle its severity against today's `KIND_SEVERITY`. §3.1 versions the threshold table so an
    old finding stays readable against the table it was fired by; handing back the row is what keeps
    that true.
    """
    return store.findings(target=target, severity=severity)


def open_findings(store: "B8Store") -> list[dict[str, Any]]:
    """Everything raised that is not a `CLEAR`, worst first — §6.9's rank, not alphabetical.

    The store does the ordering because it has the `CASE` expression for §6.9's ranks; sorting here
    would be a second definition of "worst", and `ELEVATED` sorts before `FATAL` as text.
    """
    return store.open_findings()
