"""The runtime layer: the caller B0–B8 never had.

Every part from B0 to B8 is built, specified and tested, and none of them runs anything on
its own. B4 declares eighteen job kinds and exposes a worker with a single `run_once()`;
B6 and B7 write handlers for nine of them behind registrar functions with no runtime
caller; B8's council takes nine injected seat workers and nothing injects them. The result
is a system that passes 4,237 tests and cannot be started.

This package is the wiring, and it is deliberately thin. It owns ordering, lifecycle and
composition — nothing else. It computes no statistic, decides no gate, and reaches no
network: every one of those already exists in a part that specified it, and a second
implementation here would be a second answer to a question that already has one.

It is **not** a new B-part. `docs/backend/INDEX.md` stops at B8 and names no orchestration
part, so there is no spec to satisfy here and no numbered part to claim. What it must not
break is written down: the eight invariants in that index, the human-only commands, and the
open acceptance items that stay open.
"""

from __future__ import annotations

from .controller import (
    OPEN_HUMAN_ITEMS,
    RESEARCH_CYCLE,
    STOP_REASONS as RUN_STOP_REASONS,
    Controller,
    ControllerRefused,
    Proposal,
    ProposalRequest,
    Proposer,
    RoundOutcome,
    RunLimits,
    run,
)
from .intake import (
    Intake,
    IntakeRefused,
    ResearchInput,
    admit,
    human_author,
)
from .metrics_adapter import (
    ADAPTER_REASONS,
    CALLER_ONLY_METRICS,
    MEASURED_METRIC_FIELDS,
    YEARLY_STATS_ALIASES,
    AdapterContractViolation,
    EvidenceMapping,
    MetricsMapping,
    evidence_from_packet,
    metrics_from_packet,
    trial_count_for,
)
from .pump import COUNTED_STATES, STOP_REASONS as PUMP_STOP_REASONS, PumpReport, pump
from .result import (
    TERMINAL_STATES,
    CandidateReport,
    GateOutcome,
    ResultContractViolation,
    RunResult,
    SeatReport,
    TrialAccounting,
    Waiting,
)
from .wiring import (
    DB_NAMES,
    PACKAGE_ROOT,
    UNIMPLEMENTED_KINDS,
    Runtime,
    RuntimePaths,
    StartupOutcome,
    StartupRefused,
    WiringReport,
    attempt_ledger_sink,
    attribution_from_sim_store,
    bind_b6_handlers,
    boot,
    budget_reference,
    build_runtime,
    enqueue_sink,
    provenance_from_preregistrations,
    register_handlers,
    start,
)

__all__ = [
    "ADAPTER_REASONS",
    "CALLER_ONLY_METRICS",
    "COUNTED_STATES",
    "DB_NAMES",
    "MEASURED_METRIC_FIELDS",
    "OPEN_HUMAN_ITEMS",
    "PACKAGE_ROOT",
    "PUMP_STOP_REASONS",
    "RESEARCH_CYCLE",
    "RUN_STOP_REASONS",
    "TERMINAL_STATES",
    "UNIMPLEMENTED_KINDS",
    "YEARLY_STATS_ALIASES",
    "AdapterContractViolation",
    "CandidateReport",
    "Controller",
    "ControllerRefused",
    "EvidenceMapping",
    "GateOutcome",
    "Intake",
    "IntakeRefused",
    "MetricsMapping",
    "Proposal",
    "ProposalRequest",
    "Proposer",
    "PumpReport",
    "ResearchInput",
    "ResultContractViolation",
    "RoundOutcome",
    "RunLimits",
    "RunResult",
    "Runtime",
    "RuntimePaths",
    "SeatReport",
    "StartupOutcome",
    "StartupRefused",
    "TrialAccounting",
    "Waiting",
    "WiringReport",
    "admit",
    "attempt_ledger_sink",
    "attribution_from_sim_store",
    "bind_b6_handlers",
    "boot",
    "budget_reference",
    "build_runtime",
    "enqueue_sink",
    "evidence_from_packet",
    "human_author",
    "metrics_from_packet",
    "provenance_from_preregistrations",
    "pump",
    "register_handlers",
    "run",
    "start",
    "trial_count_for",
]
