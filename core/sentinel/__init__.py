"""B8's Sentinel: eight watches, fourteen thresholds in one reviewable table, and no way to act.

Import order is shallow-to-deep: `errors` depends on nothing in B8, `thresholds` on the severity
enum, `contracts` on both, `baseline` on `contracts`, the three watches on `baseline`, and `sweeper`
on all of them. Nothing re-exported here imports a store, a clock, an HTTP client or a provider.

What this package does:

- `sweep(SweepInput)` runs every watch over one window and returns findings. It takes frozen
  readings because §9.7 says the sweep "holds no write capability to the queue, the slot manager, or
  any entity table", and holding no capability is achieved by holding no object.
- `report(findings, ...)` dedupes by `finding_hash` (E-41: a finding that fires every sweep for a
  week is "one alert with a count and a first-seen"), reduces worst-wins, and builds
  `ControlPlaneRequest` values it does not dispatch.
- `threshold_for(name)` is the only route to a number. §3.1: "every threshold in one place,
  versioned, with each one marked measured or `[UNMEASURED]`. Thresholds scattered across watchers
  are thresholds nobody can review." `measured_thresholds()` is empty today and the emptiness is the
  honest state of §36.14.

**The one sentence this package exists to hold** is `B8.md` checklist item 49: "**The Sentinel
detects; it never acts directly.**" It is enforced three ways at once. The type system: `sweep` is
handed values, so there is no object to call. The import graph: no module here imports
`core.b8_store`, `core.queue`, `core.slot_manager`, `core.simulation.sim_store` or
`core.quartermaster`, which is what §40.2's check C asserts by looking at `sys.modules`. And named
refusals: `refuse_to_free_a_slot`, `refuse_to_requeue_a_job`, `refuse_to_expire_an_unknown_state`,
`refuse_to_delete`, `refuse_to_free_space`, `refuse_to_route_around_the_judge`,
`refuse_to_pause_the_queue`, `refuse_to_escalate` and `refuse_to_act` are functions whose entire
bodies raise `SentinelWouldAct`, because "there is no such function" is invisible to a reader adding
a repair path under time pressure and a function explaining why there is no such function is not.

`sentinel_ledger` is the only module here that writes, and it is deliberately **not** re-exported,
following `tracking_ledger`, `submission_ledger`, `gate_ledger`, `council_ledger`,
`decision_journal`, `sweep_ledger` and `strategy_ledger`. `from core.sentinel import record_finding`
raises `ImportError` on purpose: a caller that records a finding imports
`core.sentinel.sentinel_ledger` and says so in its import line, where a reviewer can see it — and a
test that imports this package to prove the Sentinel reaches no writer stays true.
"""

from __future__ import annotations

from .baseline import (
    absent_finding,
    baseline_note,
    growth_delta,
    growth_ratio,
    latest_baseline,
    require_baseline,
    set_baseline,
    window_start_for,
)
from .contracts import (
    BASELINE_CITATION,
    FINDING_CITATION,
    KIND_SEVERITY,
    SENTINEL_CITATION,
    SEVERITY_LEVELS,
    THRESHOLD_SOURCES,
    Baseline,
    ControlPlaneRequest,
    FindingGroup,
    FindingKind,
    JobReading,
    RateReading,
    RequestAction,
    SentinelFinding,
    SentinelReport,
    SlotReading,
    StorageReading,
    SweepInput,
    UnknownStateReading,
    severity_of,
)
from .errors import (
    BaselineAbsent,
    FindingMalformed,
    SentinelError,
    SentinelWouldAct,
    SweepIntervalTooSmall,
    ThresholdUnknown,
    UnitMismatch,
)
from .liveness import (
    liveness_note,
    refuse_to_expire_an_unknown_state,
    refuse_to_free_a_slot,
    refuse_to_requeue_a_job,
    watch_heartbeats,
    watch_liveness,
    watch_progress,
    watch_rates,
    watch_slots,
    watch_unknown_states,
)
from .report import (
    ESCALATION_LEVELS,
    dedupe,
    log_lines,
    never_suppress,
    refuse_to_escalate,
    refuse_to_pause_the_queue,
    refuse_to_route_around_the_judge,
    report,
    requests_for,
    suppressible,
    to_signals,
    worst_severity,
)
from .storage_watch import (
    ceiling_note,
    refuse_to_delete,
    refuse_to_free_space,
    storage_note,
    watch_storage,
)
from .sweeper import (
    SWEEP_INTERVAL_FLOOR_SECONDS,
    check_interval,
    refuse_to_act,
    sweep,
    sweep_and_report,
    sweep_note,
    watches,
)
from .thresholds import (
    THRESHOLD_CITATION,
    THRESHOLD_VERSION,
    THRESHOLDS,
    UNMEASURED_MARKER,
    Threshold,
    kind_of,
    measured_thresholds,
    threshold_for,
    thresholds_note,
    unmeasured_thresholds,
    value_of,
)

__all__ = [
    "BASELINE_CITATION",
    "ESCALATION_LEVELS",
    "FINDING_CITATION",
    "KIND_SEVERITY",
    "SENTINEL_CITATION",
    "SEVERITY_LEVELS",
    "SWEEP_INTERVAL_FLOOR_SECONDS",
    "THRESHOLDS",
    "THRESHOLD_CITATION",
    "THRESHOLD_SOURCES",
    "THRESHOLD_VERSION",
    "UNMEASURED_MARKER",
    "Baseline",
    "BaselineAbsent",
    "ControlPlaneRequest",
    "FindingGroup",
    "FindingKind",
    "FindingMalformed",
    "JobReading",
    "RateReading",
    "RequestAction",
    "SentinelError",
    "SentinelFinding",
    "SentinelReport",
    "SentinelWouldAct",
    "SlotReading",
    "StorageReading",
    "SweepInput",
    "SweepIntervalTooSmall",
    "Threshold",
    "ThresholdUnknown",
    "UnitMismatch",
    "UnknownStateReading",
    "absent_finding",
    "baseline_note",
    "ceiling_note",
    "check_interval",
    "dedupe",
    "growth_delta",
    "growth_ratio",
    "kind_of",
    "latest_baseline",
    "liveness_note",
    "log_lines",
    "measured_thresholds",
    "never_suppress",
    "refuse_to_act",
    "refuse_to_delete",
    "refuse_to_escalate",
    "refuse_to_expire_an_unknown_state",
    "refuse_to_free_a_slot",
    "refuse_to_free_space",
    "refuse_to_pause_the_queue",
    "refuse_to_requeue_a_job",
    "refuse_to_route_around_the_judge",
    "report",
    "requests_for",
    "require_baseline",
    "set_baseline",
    "severity_of",
    "storage_note",
    "suppressible",
    "sweep",
    "sweep_and_report",
    "sweep_note",
    "threshold_for",
    "thresholds_note",
    "to_signals",
    "unmeasured_thresholds",
    "value_of",
    "watch_heartbeats",
    "watch_liveness",
    "watch_progress",
    "watch_rates",
    "watch_slots",
    "watch_storage",
    "watch_unknown_states",
    "watches",
    "window_start_for",
    "worst_severity",
]
