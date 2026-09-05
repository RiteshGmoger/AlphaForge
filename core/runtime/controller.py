"""The research controller: one hypothesis, driven to one of six terminal states.

This is the caller B0–B8 never had. Every part it uses already existed and was already
tested; what did not exist was a function that ran them in order, so a research idea could
enter the application and a report could come out. Nothing here re-implements a gate, a
council, a budget or a state machine — it calls them, in the order the repository's own
constraints force, and it stops for a named reason.

Four properties are structural rather than conventional, and each is checked somewhere a
future edit would trip over it.

**The loop is bounded by construction.** The round loop is a ``for`` over
``range(max_rounds)``. There is no ``while``, no ``retry``, no recursion and no "until
converged". `max_rounds` comes from the frozen preregistration, `pump` takes its own
`max_steps` and monotonic deadline, and the whole run takes a wall-clock deadline. A run
that reaches its bound stops with `stop_reasons` naming which bound it was.

**The state machine is B4's.** Every stage change is
`EntityStore.transition_hypothesis`, which refuses an illegal edge against
`core/contracts/states.py`'s own table. The research cycle is the legal one that was
already there — ``ANALYZING → SWEEP_PENDING → RUNNING → ANALYZING`` — so this module adds
no competing machine and cannot drift from the one B4 enforces.

**A model never decides anything.** `evaluate_gates` runs first and a FAIL ends the
candidate before the council is assembled (`judge_trial`'s step 1). The council's three
model-backed seats are advisory, and `quorum_report` gives the two adversarial ones no
vote at all. What a model can do here is add a reason to a report and, at most, leave a
candidate `UNRESOLVED` — which routes to a human, never to a pass.

**Nothing irreversible happens without a human.** `judge_hypothesis` returning `KILL`
pauses the line and reports the recommendation; it does not transition to `KILLED`,
because the only edge out of `KILLED` is `revive`, which needs a named human, a reason and
fresh budget. `CONFIRM` reaches `PROMOTION_REVIEW` and stops. There is no `submit()` in
this package and `APPROVE_FINAL_SUBMISSION` stays inert.

What this module refuses to invent, spelled out because each was a live temptation:

* **A field name.** An expression is composed when the researcher typed none — `proposer_for`
  builds one out of names the platform's own catalogue listed, and `pin_catalogue` is the read
  that gets them. What is refused is composing one *without* that catalogue: with no session
  there are no real field names, the run is `SYSTEM_BLOCKED` naming that fact, and a model
  guessing `close_to_open_ratio` would produce an expression that fails at the platform for a
  reason no gate here can explain. (Until `proposer.py` existed this bullet said an expression
  itself was refused, because `WRITE_TEMPLATES` has no handler. That is still true of
  `WRITE_TEMPLATES`; it is no longer true of the runtime.)
* **A sweep vocabulary.** Variants come from the preregistration's declared grid through
  `enumerate_sweep`, which raises rather than guessing values for a dimension the grid
  omits. A grid-less run tests the base configuration once and says so.
* **A "good enough" threshold.** There is no `perfect_alpha` criterion in this repository
  and none is added. The gates decide; `judge_hypothesis` decides what the line does next.
* **A skeptic vote.** `SkepticAI.evaluate` refuses any trial that is not already
  ``kept``/``submitted``, so there is no B7 packet it will accept. Its seat takes an
  injected envelope; absent one, the seat is `UNDECIDED`, the quorum is
  `INCOMPLETE_EVIDENCE` with ``missing_deterministic == ("skeptic",)`` — the exact tuple
  `core/council/quorum.py`'s docstring uses as its own recoverable example — and the run
  ends `HUMAN_DECISION_REQUIRED`. That is the state B8 anticipated, not a defect here.
* **An estimated finish time.** Every wait is a real monotonic deadline and the report
  carries elapsed seconds and what was being waited on. Nothing announces an ETA.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field, fields as dataclass_fields, replace
from datetime import datetime, timezone
from typing import Any, Callable, Mapping, Sequence

from ..b8_errors import CapExceeded
from ..contracts.dtos import Provenance, RecordSetAvailability, RecordSetRef, SimulationPath
from ..contracts.states import can_transition, legal_transitions
from ..council.council_ledger import record_council
from ..council.devils_advocate import NoveltyFacts
from ..council.errors import CouncilError
from ..council.orchestrator import run_council
from ..council.prosecutor import ProsecutionFacts
from ..council.quorum import quorum_report
from ..council.seat_isolation import assert_seat_isolation, isolated_plan
from ..gates.contracts import GateChainResult, LadderReport
from ..gates.engine import evaluate_gates
from ..gates.errors import GateError
from ..gates.gate_ledger import record_chain
from ..governance.attempt_ledger import classify_path
from ..governance.experiment_statistician import ExperimentStatistician
from ..governance.family_historian import FamilyHistorian
from ..judges.contracts import TrialVerdict
from ..judges.decision_journal import act, decide
from ..judges.errors import DecisionUnjournalled
from ..judges.hypothesis_judge import HypothesisHistory, hypothesis_decision, judge_hypothesis
from ..judges.trial_judge import judge_trial, trial_decision
from ..queue import job_kinds
from ..simulation.contracts import UNKNOWN_QUOTA, EvidencePacket, SimulationConfig
from ..simulation.errors import DeterminismViolation
from ..simulation.jobs import SUBMIT_BATCH
from ..sweep.contracts import VariantSet
from ..sweep.enumerator import GRID_KEYS, enumerate_sweep, sweepable
from ..sweep.errors import ReauthorisationRequired, SweepError
from ..sweep.limits import ROUNDS_WITHOUT_REAUTH, VARIANTS_PER_ROUND
from ..sweep.sweep_ledger import counts_for
from ..sweep.sweep_ledger import sweep as record_sweep
from .council_plan import AdvisoryBrief, CouncilFacts, build_council_plan
from .discovery import Discovery, narrow, pin_catalogue
from .handoff import submission_handoff
from .independence import OpinionSources, advisory_sources, independence_note
from .intake import Intake, IntakeRefused, ResearchInput, admit
from .lessons import record_advisory_faults
from .metrics_adapter import evidence_from_packet, metrics_from_packet, trial_count_for
from .overfitting import cscv_readiness, deflate
from .proposer import ProposalAttempt, proposer_for
from .pump import PumpReport, pump
from .result import (
    BEST_AVAILABLE_RESULT,
    BUDGET_EXHAUSTED,
    HUMAN_DECISION_REQUIRED,
    INCONCLUSIVE,
    NOT_EVALUATED_LABEL,
    QUALIFIED_RESULT,
    SYSTEM_BLOCKED,
    CandidateReport,
    RunResult,
    SeatReport,
    TrialAccounting,
    Waiting,
    gate_outcomes,
)
from .watch import DEFAULT_WINDOW_SECONDS as SWEEP_WINDOW_SECONDS
from .watch import SWEEP_KIND
from .wiring import budget_reference

#: The states between `DRAFT` and the first simulation, in `TRANSITIONS['hypothesis']`'s own
#: order. Walked one edge at a time rather than jumped, because each edge is a legality check
#: and skipping to `RUNNING` would be this module deciding that four of B4's states are
#: decoration. `SCOUTING` is where the fields are chosen, `PLAN_READY` where a proposal
#: exists, `TEMPLATE_REVIEW` where it has been validated, `READY_FOR_SIMULATION` where the
#: variants are authorised.
RAMP: tuple[str, ...] = (
    "SCOUTING",
    "PLAN_READY",
    "TEMPLATE_REVIEW",
    "READY_FOR_SIMULATION",
    "RUNNING",
)

#: The legal cycle a second and later round runs, from `ANALYZING`. Already in B4's table;
#: this module names it so the loop reads as the machine rather than as three string literals.
RESEARCH_CYCLE: tuple[str, ...] = ("SWEEP_PENDING", "RUNNING")

#: `HypothesisAction` → the word journalled through `decision_journal.act`. Every value is in
#: `IDEMPOTENT_ACTIONS`, which is not a coincidence: a crash between `decide` and `act` replays
#: the action, and `is_idempotent` returns `False` for anything it has not heard of, so a word
#: outside that set would make the recovery path unsafe by construction.
#:
#: `KILL` maps to `BAR_SWEEP` and not to a kill. Barring further sweeping is the part a
#: deterministic policy is entitled to do; ending the lineage is not, because `KILLED`'s only
#: outgoing edge is `revive`, which requires a named human, a reason and fresh budget.
JOURNAL_ACTION_FOR: Mapping[str, str] = {
    "CONTINUE": "RECORD_ONLY",
    "SWEEP": "RECORD_ONLY",
    "NARROW": "MARK_FOR_REVIEW",
    "CONFIRM": "PRESENT_TO_HUMAN",
    "PAUSE": "PAUSE_HYPOTHESIS",
    "KILL": "BAR_SWEEP",
}

#: The three actions that end the run rather than starting another round.
TERMINAL_ACTIONS: frozenset[str] = frozenset({"CONFIRM", "PAUSE", "KILL"})

#: `TrialVerdict` → the word journalled through `decision_journal.act` for one candidate. Every
#: value is in B8's `IDEMPOTENT_ACTIONS` for the same reason `JOURNAL_ACTION_FOR`'s are: a crash
#: between `decide` and `act` replays the action, and `is_idempotent` returns `False` for anything
#: it has not heard of.
#:
#: `KEEP` journals as `RECORD_ONLY` and not as a promotion. Keeping a candidate is a note about
#: evidence; promoting one is a command with a human on the other end of it.
TRIAL_ACTION_FOR: Mapping[str, str] = {
    "KEEP": "RECORD_ONLY",
    "REJECT": "RECORD_ONLY",
    "UNRESOLVED": "PRESENT_TO_HUMAN",
}

#: Why a run stopped, as codes rather than prose, so a caller can branch on one. Prose goes in
#: `RunResult.reason`, which is a sentence naming the specific fact.
STOP_REASONS: tuple[str, ...] = (
    "MAX_ROUNDS",
    "RUN_DEADLINE",
    "BUDGET_EXHAUSTED",
    "SWEEP_CAP",
    "REAUTHORISATION_REQUIRED",
    "NO_PROPOSAL",
    "NO_VARIANTS",
    "NOTHING_SIMULATED",
    "NO_PACKETS",
    "JUDGE_CONFIRM",
    "JUDGE_PAUSE",
    "JUDGE_KILL",
    "COUNCIL_UNRESOLVED",
    "STARTUP_UNHEALTHY",
    "NO_PLATFORM_BOUNDARY",
    "DETERMINISM_VIOLATION",
    "NO_DIMINISHING_RETURN",
    "GRID_EXHAUSTED",
    "CANCELLED",
)

#: The human-only acceptance items every result carries, in their documents' own words. Carried
#: on a `QUALIFIED_RESULT` too: a green suite closes none of them, and a report that dropped
#: them when things went well would be the exact misreading they exist to prevent.
OPEN_HUMAN_ITEMS: tuple[str, ...] = (
    "APPROVE_FINAL_SUBMISSION is inert by design (B8.md §11.3); a qualified candidate is not"
    " an approved one",
    "B8.md §36 items 13–17 are open with no assigned owner",
    "B7's six open items and §30.2's fifth reconciliation rung are open contract questions",
    "B6_SPEC_CASE_MAP divergence 5 (§5.4's snapshot_hash material) is an open contract"
    " question",
)

#: Steps the pump may take per round before it reports `MAX_STEPS`. Sized from the work one
#: round can create: twelve variants pack into at most twelve parents, and each parent can
#: enqueue a poll, a fan-out, a child fetch and a record-set fetch per child. Generous rather
#: than tight, because the bound that matters for termination is the deadline.
DEFAULT_MAX_STEPS_PER_ROUND = 400

#: The per-round pump deadline in seconds. A platform simulation is minutes, not seconds, and
#: B7's poller honours the platform's own `Retry-After`, so this is a ceiling on one round's
#: draining rather than an estimate of how long a round takes.
DEFAULT_ROUND_DEADLINE_SECONDS = 1800.0

#: The whole run's wall-clock ceiling. Present so an unattended run cannot outlive the reason
#: somebody started it.
DEFAULT_RUN_DEADLINE_SECONDS = 21600.0

#: How much better a round's best ladder grade must be than the previous round's for the run to
#: count as still improving. Compared against the grade the ladder itself publishes — not
#: against a Sharpe — because `LadderReport.clears_at` is the repository's own notion of "how
#: far up did this get", and inventing a second one would be inventing a threshold.
DEFAULT_IMPROVEMENT_EPSILON = 0.0


class ControllerRefused(RuntimeError):
    """Raised for a caller error the run cannot start from — never for a research outcome.

    A hypothesis that produces nothing is `INCONCLUSIVE`, a blocked system is `SYSTEM_BLOCKED`,
    and both are returned as a `RunResult`. This exception is for the arguments: a runtime with
    no `EntityStore`, a request that is not a `ResearchInput`. Keeping the two apart matters
    because a caller must not have to distinguish "the search found nothing" from "you called
    this wrong" by reading an exception message.
    """


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass(frozen=True, slots=True)
class Proposal:
    """One expression to test, and the dimension the round will vary.

    ``expression`` is the whole of what a proposer contributes. It is not validated here —
    `_g0` compiles it and `Evidence.syntax_valid` carries the answer — because a second
    validator in this module would be a second opinion about what the platform accepts.

    ``dimension`` names the sweep axis for the round. It is checked against
    `core.sweep.sweepable`, so a proposal cannot ask for a round over `testPeriod`: the
    enumerator would refuse to enumerate it and the authorisation row would otherwise claim a
    search nobody could have run.

    ``rationale`` and ``source`` are recorded, never read. ``source`` in particular says whether
    a human typed this or a proposer produced it, which is the difference between a
    preregistered hypothesis and a machine's suggestion.
    """

    expression: str
    dimension: str = ""
    rationale: str = ""
    source: str = "researcher"
    fields_used: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not str(self.expression).strip():
            raise ControllerRefused(
                "a proposal with no expression is not a proposal; a placeholder here would be a"
                " fabricated hypothesis"
            )


@dataclass(frozen=True, slots=True)
class ProposalRequest:
    """What a proposer is given. Facts about the run so far, and nothing it could act with.

    Deliberately carries no store, no queue and no gateway — the same rule
    `core/council/seat.py` applies to a seat worker, for the same reason. A proposer that held
    an `EntityStore` could write a preregistration, and a proposer that could write a
    preregistration could edit the declaration it is meant to be searching inside.

    ``prior_failures`` is the reason text from earlier rounds, wrapped by the caller before it
    reaches any model. ``prior_expressions`` lets a proposer avoid repeating itself without
    needing to query anything.

    This layer writes neither, and `_proposal_request` says why: one proposal per run, before the
    freeze, because the expression is a frozen field. The two lists are the API a *continuation*
    needs — a run built on a forked preregistration, which is a new family and a human's
    authorisation — and `proposer.py` reads them so that caller does not have to be written twice.
    ``round_index`` is 0 for the same reason, and `deterministic_proposal` rotates its starting form
    by it so the continuation gets a different form rather than the same one again.
    """

    hypothesis_text: str
    round_index: int
    region: str
    universe: str
    delay: int
    allowed_fields: tuple[str, ...] = ()
    allowed_operators: tuple[str, ...] = ()
    allowed_datasets: tuple[str, ...] = ()
    declared_dimensions: tuple[str, ...] = ()
    prior_expressions: tuple[str, ...] = ()
    prior_failures: tuple[str, ...] = ()
    economic_rationale: str = ""


#: A proposer returns a `Proposal` or `None`. `None` means "I have nothing for this round",
#: which stops the run with `NO_PROPOSAL` — the honest outcome, and the one a caller can act on.
Proposer = Callable[[ProposalRequest], "Proposal | None"]


@dataclass(frozen=True, slots=True)
class RunLimits:
    """Every bound one run obeys, in one object so none of them is a keyword nobody passed.

    ``max_rounds`` is the only one that may be overridden downward by the preregistration and
    never upward: a caller asking for twenty rounds against a declaration of three gets three.
    `_bounds_from` is where that clamp happens, and it clamps in one direction only.

    ``run_deadline_seconds`` and ``round_deadline_seconds`` are monotonic durations, not
    timestamps. A wall clock moves under NTP and B8's determinism rule (I6) exists because a
    clock branch reaching a decision is a reproducibility failure.

    The two sweep bounds are **imported** rather than written here. `core/sweep/limits.py` calls
    them overfitting prohibitions and forbids "an argument with a default value that a caller
    could raise"; a literal `12` in this dataclass was a second copy of that number, and a copy
    is a thing that drifts. They were equal when this was written, and nothing said so.
    """

    max_rounds: int = ROUNDS_WITHOUT_REAUTH
    max_variants: int = VARIANTS_PER_ROUND
    max_steps_per_round: int = DEFAULT_MAX_STEPS_PER_ROUND
    round_deadline_seconds: float = DEFAULT_ROUND_DEADLINE_SECONDS
    run_deadline_seconds: float = DEFAULT_RUN_DEADLINE_SECONDS
    improvement_epsilon: float = DEFAULT_IMPROVEMENT_EPSILON
    require_improvement_after: int = 2

    def __post_init__(self) -> None:
        if int(self.max_rounds) < 1:
            raise ControllerRefused("a run of zero rounds is not a run")
        if int(self.max_variants) < 1:
            raise ControllerRefused("a round of zero variants is not a round")
        for name in ("round_deadline_seconds", "run_deadline_seconds"):
            if float(getattr(self, name)) <= 0:
                raise ControllerRefused(f"{name} must be positive")

    def to_dict(self) -> dict[str, Any]:
        return {
            "max_rounds": self.max_rounds,
            "max_variants": self.max_variants,
            "max_steps_per_round": self.max_steps_per_round,
            "round_deadline_seconds": self.round_deadline_seconds,
            "run_deadline_seconds": self.run_deadline_seconds,
            "improvement_epsilon": self.improvement_epsilon,
            "require_improvement_after": self.require_improvement_after,
        }


@dataclass(frozen=True, slots=True)
class RoundOutcome:
    """One round, as the report needs it and as the next round's guard reads it.

    ``best_grade`` is `LadderReport.clears_at` as a float, or `None`. `None` and `0.75` are
    different facts — the first is "cleared no grade it could measure", which `_g4` turns into a
    `NOT_EVALUATED` rather than a `FAIL` — and the diminishing-return check treats them
    differently for that reason.
    """

    round_index: int
    round_ordinal: int
    dimension: str
    expression: str
    variants: int
    sweep_written: bool
    submitted: int
    packets: int
    candidates: tuple[CandidateReport, ...] = ()
    verdicts: Mapping[str, str] = field(default_factory=dict)
    action: str = ""
    action_reasons: tuple[str, ...] = ()
    journal_id: str = ""
    best_grade: float | None = None
    pump: Mapping[str, Any] = field(default_factory=dict)
    notes: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "round_index": self.round_index,
            "round_ordinal": self.round_ordinal,
            "dimension": self.dimension,
            "variants": self.variants,
            "sweep_written": self.sweep_written,
            "submitted": self.submitted,
            "packets": self.packets,
            "candidates": [item.candidate_id for item in self.candidates],
            "verdicts": dict(self.verdicts),
            "action": self.action,
            "action_reasons": list(self.action_reasons),
            "journal_id": self.journal_id,
            "best_grade": self.best_grade,
            "pump": dict(self.pump),
            "notes": list(self.notes),
        }


#: `Provenance`'s own field names, so a stored `provenance_json` carrying a key this repository no
#: longer has is dropped rather than raising. Provenance is outside `PACKET_HASHED_FIELDS`, so a
#: rebuild that loses a key still verifies — and one that *invented* a key would too, which is why
#: the filter is a whitelist read off the dataclass rather than a `try`/`except TypeError`.
_PROVENANCE_FIELDS: frozenset[str] = frozenset(f.name for f in dataclass_fields(Provenance))


def packet_from_row(
    row: Mapping[str, Any],
    record_sets: Sequence[Mapping[str, Any]] = (),
    *,
    missing_evidence: Sequence[str] | None = None,
) -> EvidencePacket:
    """Rebuild B7's stored packet, letting `EvidencePacket.__post_init__` verify its own hash.

    Deliberately not a trusted copy. The stored `packet_hash` is passed back in, so the constructor
    recomputes the digest over `PACKET_HASHED_FIELDS` and raises `DeterminismViolation` when the row
    and the hash disagree. Every read-back on the way to a council is therefore an integrity check
    rather than a cast, and this module's `SYSTEM_BLOCKED` / `DETERMINISM_VIOLATION` pair is what a
    caller sees if one ever fails.

    The round trip is designed for rather than lucky. `packet_id`, `provenance` and `schema_version`
    are outside the hashed set; `hash_material()` reduces a record set to ``{"name", "availability"}``;
    `core/evidence/packet_builder.py` emits record sets sorted by name and `SimStore.record_sets_for`
    reads them back ``ORDER BY set_name``; and the store's `_json` and `b8_hash`'s canonical form are
    both sorted-key JSON with the same separators. ``title`` may come back regenerated from the name
    by `RecordSetRef.from_mapping` — it is not hashed, and a title is not evidence.
    """
    quota_text = str(row.get("quota_cost") or UNKNOWN_QUOTA)
    quota: int | str = int(quota_text) if quota_text.lstrip("-").isdigit() else UNKNOWN_QUOTA
    stored_missing = row.get("missing_evidence_json")
    missing = (
        tuple(missing_evidence)
        if missing_evidence is not None
        else tuple(json.loads(stored_missing) if stored_missing else ())
    )
    provenance_fields = json.loads(row.get("provenance_json") or "{}")
    return EvidencePacket(
        packet_id=str(row["packet_id"]),
        child_id=str(row["child_id"]),
        parent_id=str(row["parent_id"]),
        alpha_id=row.get("alpha_id"),
        simulation_path=str(row["simulation_path"]),
        quota_cost=quota,  # type: ignore[arg-type]
        promotion_eligible=bool(row.get("promotion_eligible")),
        config_hash=str(row["config_hash"]),
        rule_bundle_hash=str(row["rule_bundle_hash"]),
        prereg_id=str(row["prereg_id"]),
        record_sets=tuple(
            RecordSetRef.from_mapping({**dict(item), "name": item.get("set_name", "")})
            for item in record_sets
        ),
        facts=json.loads(row.get("facts_json") or "{}"),
        derived=json.loads(row.get("derived_json") or "{}"),
        pnl_window_start=row.get("pnl_window_start"),
        pnl_window_end=row.get("pnl_window_end"),
        sample_count=int(row.get("sample_count") or 0),
        provenance=Provenance(
            **{k: v for k, v in provenance_fields.items() if k in _PROVENANCE_FIELDS}
        ),
        smoothing="NONE",
        missing_evidence=missing,
        schema_version=int(row.get("schema_version") or 1),
        packet_hash=str(row["packet_hash"]),
    )


@dataclass
class Controller:
    """One hypothesis, driven to one terminal state by calling parts that already existed.

    Not a frozen dataclass, and the exception is narrow: the round list, the stop reasons and the
    event log grow as the run proceeds. Every *decision* input is frozen — `request`, `intake` and
    `limits` are all frozen dataclasses — so what varies here is the record of what happened, never
    the terms it happened under.

    The ramp is walked in three pieces rather than one, because two of B4's edges mean something
    that has to be true before the edge is legal to take. `SCOUTING` is entered before anything is
    chosen; `PLAN_READY` and `TEMPLATE_REVIEW` are taken only once an expression exists;
    `READY_FOR_SIMULATION` and `RUNNING` only once a round's variants have been authorised. Jumping
    straight to `RUNNING` would pass `can_transition` and would be this module deciding that three
    of B4's states are decoration.
    """

    runtime: Any
    intake: Intake
    request: ResearchInput
    limits: RunLimits = field(default_factory=RunLimits)
    startup: Any = None
    chain_factory: Callable[[], Any] | None = None
    seat_models: Mapping[str, str] = field(default_factory=dict)
    disable_seats: Mapping[str, str] = field(default_factory=dict)
    skeptic_envelope: Any = None
    caller_metrics: Mapping[str, Any] = field(default_factory=dict)
    attempts: Any = None
    discovery: Discovery | None = None
    on_event: Callable[[str, Mapping[str, Any]], None] | None = None
    cancelled: Callable[[], bool] | None = None
    monotonic: Callable[[], float] = time.monotonic
    clock: Callable[[], str] = _utc_now

    def __post_init__(self) -> None:
        if self.runtime is None or getattr(self.runtime, "entities", None) is None:
            raise ControllerRefused(
                "a run needs a Runtime holding an EntityStore; core.runtime.wiring.boot() builds one"
            )
        if not isinstance(self.request, ResearchInput):
            raise ControllerRefused("request must be a ResearchInput; see core.runtime.intake")
        self._events: list[str] = []
        self._warnings: list[str] = []
        self._stop: list[str] = []
        self._rounds: list[RoundOutcome] = []
        self._reports: dict[str, CandidateReport] = {}
        self._chains: dict[str, Any] = {}
        self._configs: dict[str, SimulationConfig] = {}
        self._judged: set[str] = set()
        self._cscv: Any = None
        self._dimensions: list[str] = []
        self._verdicts: dict[str, int] = {"KEEP": 0, "REJECT": 0, "UNRESOLVED": 0}
        self._expression: str = ""
        self._state: str = "DRAFT"
        self._started: float = self.monotonic()
        self._waiting: Waiting | None = None
        self._blocked: str = ""
        self._attempt_ordinal: int = 0

    # -- bookkeeping ---------------------------------------------------------

    def _emit(self, name: str, payload: Mapping[str, Any] | None = None) -> None:
        """One event line, ids and counts only.

        The line is built from a mapping the caller assembled, and nothing here reads a
        configuration, a header or an environment variable — B8's I7 rule is that a credential never
        reaches a log line, and the cheapest way to keep it is for this method to have nothing to
        redact.
        """
        body = dict(payload or {})
        line = name if not body else f"{name} {json.dumps(body, sort_keys=True, default=str)}"
        self._events.append(line)
        if self.on_event is not None:
            self.on_event(name, body)

    def _warn(self, text: str) -> None:
        if text not in self._warnings:
            self._warnings.append(text)

    def _stop_for(self, code: str) -> None:
        if code not in STOP_REASONS:
            raise ControllerRefused(f"{code} is not one of STOP_REASONS")
        if code not in self._stop:
            self._stop.append(code)

    def _elapsed(self) -> float:
        return self.monotonic() - self._started

    def _unfinished(self) -> str:
        """What stopped a round's queue short of empty, per round, or `""` if nothing did.

        Read from the `PumpReport` each round recorded rather than from `self._stop`, because
        `stopped_because` never reaches the stop reasons: `_round` folds every pump outcome into
        `NO_PACKETS` or `NOTHING_SIMULATED`, which say what the round did not *produce* and are
        silent on whether it was allowed to finish. `docs/REVIEW_PASSES.md` R-1 is the measurement —
        a bound the operator set and a platform that answered nothing arrived at a byte-identical
        result — and this is the fact that separates them.

        `IDLE` is the healthy drain and is not listed. `CANCELLED` and `PAUSED` are not either: both
        are a human's decision, and `_verdict`'s `HUMAN_DECISION_REQUIRED` branch reports them as
        one before this is consulted.
        """
        truncating = {"MAX_STEPS", "DEADLINE"}
        found: list[str] = []
        for outcome in self._rounds:
            pump = outcome.pump or {}
            where = f"round {outcome.round_ordinal}"
            if str(pump.get("stopped_because") or "") in truncating:
                found.append(
                    f"{where}'s queue stopped at {pump['stopped_because']} with work still on it"
                )
            # `unaccounted` belongs here with the other two: `PumpReport.accounted` calls a step that
            # landed in no bucket "a step nobody can explain", and an unexplained step is exactly the
            # thing a research verdict must not be read from.
            lost = [
                f"{int(pump[name])} {name.replace('_', ' ')}"
                for name in ("dead_lettered", "failed", "unaccounted")
                if int(pump.get(name) or 0)
            ]
            if lost:
                found.append(f"{where} lost work ({', '.join(lost)})")
        return "; ".join(found)

    def _seconds_left(self) -> float:
        return float(self.limits.run_deadline_seconds) - self._elapsed()

    def _is_cancelled(self) -> bool:
        return bool(self.cancelled is not None and self.cancelled())

    def _wait_note(self, what: str, *, deadline: float | None, detail: str = "") -> None:
        """Record what the run was waiting on, measured — never an estimate of when it will end.

        `Waiting.elapsed_seconds` is a monotonic difference and `deadline_seconds` is the ceiling
        that was set, so a reader can see "42s into a 1800s ceiling on a batch poll". There is
        deliberately no field for a predicted finish: nothing in this repository can know one, and a
        number in that shape would be read as a promise.
        """
        self._waiting = Waiting(
            what=what,
            elapsed_seconds=round(self._elapsed(), 3),
            deadline_seconds=deadline,
            detail=detail,
        )

    # -- the state machine, which is B4's ------------------------------------

    def _transition(self, to_state: str) -> None:
        self.runtime.entities.transition_hypothesis(self.intake.hypothesis_id, to_state)
        self._state = to_state
        self._emit("HYPOTHESIS_STATE", {"hypothesis_id": self.intake.hypothesis_id, "state": to_state})

    def _walk(self, states: Sequence[str]) -> None:
        for state in states:
            self._transition(state)

    def _pause(self, reason: str) -> None:
        """`PAUSED`, which stores `previous_active_state` so `resume_hypothesis` has somewhere to go.

        Used for every ending that is a human's to make, including `KILL`. `KILLED` is never entered
        here: its only outgoing edge is `revive`, and `revive` needs a named human, a reason and
        fresh positive budget — three things a controller has no business supplying.

        **`DRAFT` has no `PAUSED` edge, and that is B2's answer rather than a gap.**
        `states.TRANSITIONS["hypothesis"]["DRAFT"]` is ``("SCOUTING", "KILLED")``: a hypothesis that
        never started is still a draft, and `START_RESEARCH` accepts ``DRAFT`` and ``PAUSED`` alike,
        so leaving it there costs the operator nothing and loses no work. Every blocked run reaches
        this method — an offline run is refused at `_preflight`, before `_round` walks the ramp — so
        asking for the transition anyway put ``illegal hypothesis transition DRAFT -> PAUSED`` in the
        warnings of the first run a new operator ever does. That reads as a broken machine reporting
        itself, when what happened is a state machine correctly refusing a meaningless edge, and a
        warning that fires on every ordinary run is how an operator learns to skim the warning list.
        So the table is consulted first and the outcome is recorded as an event; the ``except`` stays
        as a backstop for a store that disagrees with this mirror, which would be a real fault.
        """
        if self._state == "PAUSED":
            return
        came_from = self._state
        if not can_transition("hypothesis", came_from, "PAUSED"):
            self._emit(
                "HYPOTHESIS_PAUSE_NOT_APPLICABLE",
                {"state": came_from, "reason": reason, "legal": list(legal_transitions("hypothesis", came_from))},
            )
            return
        try:
            self._transition("PAUSED")
        except (KeyError, ValueError) as failure:  # pragma: no cover - B4 owns the table
            self._warn(f"could not pause the hypothesis from {came_from}: {failure}")
            return
        self._emit("HYPOTHESIS_PAUSED", {"from_state": came_from, "reason": reason})

    # -- preflight -----------------------------------------------------------

    def _preflight(self) -> bool:
        """The three facts a round needs that are not about the hypothesis. False stops the run.

        Each one is a refusal this repository already makes somewhere; the controller's job is to
        read the answer rather than to decide it. An unhealthy startup is `readmodel_ledger`'s and
        `startup_reconcile`'s verdict, an absent platform boundary is `build_runtime` reporting that
        no gateway was supplied, and an exhausted budget is `BudgetGate.state`.
        """
        startup = self.startup
        if startup is not None and not bool(getattr(startup, "healthy", False)):
            self._blocked = (
                "startup reported unhealthy: commands stay off until the read-model ledger and the"
                " field reconciliation both pass"
            )
            self._stop_for("STARTUP_UNHEALTHY")
            return False
        report = getattr(self.runtime, "report", None)
        if report is not None and not bool(getattr(report, "platform_boundary", False)):
            self._blocked = (
                "no platform boundary is wired: build_runtime was given no gateway and no submission"
                " handle, so there is nothing to simulate against and nothing here will invent one"
            )
            self._stop_for("NO_PLATFORM_BOUNDARY")
            return False
        state = self._budget_state()
        if state is not None and bool(getattr(state, "exhausted", False)):
            self._stop_for("BUDGET_EXHAUSTED")
            self._warn(
                "the family trial budget is exhausted before the first round;"
                " REAUTHORISE_FAMILY_BUDGET requires a named human"
            )
            return False
        return True

    def _budget_state(self) -> Any:
        gate = getattr(self.runtime, "budget", None)
        if gate is None:
            return None
        try:
            return gate.state(self.intake.family_id)
        except Exception as failure:  # pragma: no cover - a missing family is a caller error
            self._warn(f"budget state unavailable for {self.intake.family_id}: {failure}")
            return None

    # -- the sweep vocabulary, which comes from the declaration ---------------

    def declared_grid(self) -> Mapping[str, Any]:
        """The grid the **frozen preregistration** declares, which is the only authority on it.

        Read from the record rather than from `request.sweep_grid`, and that is a correctness fix
        rather than a preference. `intake.preregistration_fields` defaults an empty grid to `decay`
        over `CANONICAL_LOOKBACKS` before freezing it — so a run started without a grid *does* have
        a declaration, and a controller reading the request instead saw nothing and stopped with
        `NO_VARIANTS` while the frozen row said otherwise. `declared_values` reads the record too,
        so this is now the same source both halves of the sweep consult.

        `GRID_KEYS` is `core.sweep`'s own precedence order, imported rather than re-spelled: B0's
        `Preregistration.fields` is free-form and three parts write into it, so the accepted
        spellings have to be the enumerator's.
        """
        fields = getattr(self.intake.preregistration_record, "fields", None)
        if isinstance(fields, Mapping):
            for key in GRID_KEYS:
                found = fields.get(key)
                if isinstance(found, Mapping) and found:
                    return dict(found)
        return dict(self.request.sweep_grid or {})

    def declared_dimensions(self) -> tuple[str, ...]:
        """The grid's sweepable dimensions, in the order they were declared.

        Filtered through `core.sweep.sweepable`, so a grid naming `testPeriod` loses that entry and
        gains a warning rather than reaching `enumerate_sweep`, which would refuse it. Declaration
        order is kept because it is the researcher's own ordering of what matters — re-sorting it
        here would be this module ranking their hypothesis for them.
        """
        if self._dimensions:
            return tuple(self._dimensions)
        for raw in self.declared_grid():
            try:
                name = sweepable(raw).value
            except (SweepError, ValueError) as failure:
                self._warn(f"the declared grid names {raw!r}, which no round may sweep: {failure}")
                continue
            if name not in self._dimensions:
                self._dimensions.append(name)
        return tuple(self._dimensions)

    def _variants_for(self, dimension: str) -> VariantSet | None:
        """`enumerate_sweep` over the frozen preregistration's own grid, or `None` with a reason.

        Every failure mode here is a refusal some other module makes: an undeclared dimension, a
        grid that collapsed to one variant, a thirteenth variant, a thirty-seventh candidate, a
        fourth unauthorised round. None of them is recovered from by guessing a value — §5.8's own
        words are that a sweep "is refused rather than truncated".
        """
        try:
            return enumerate_sweep(
                dimension, self.intake.preregistration_record, base=self.intake.base_config
            )
        except ReauthorisationRequired as failure:
            self._stop_for("REAUTHORISATION_REQUIRED")
            self._warn(f"a re-authorisation is due before another round: {failure}")
        except CapExceeded as failure:
            self._stop_for("SWEEP_CAP")
            self._warn(f"the declared grid does not fit §5.8's caps: {failure}")
        except SweepError as failure:
            self._stop_for("NO_VARIANTS")
            self._warn(f"no variants could be enumerated for {dimension}: {failure}")
        return None

    # -- authorisation, then the queue ---------------------------------------

    def _authorise(self, variants: VariantSet) -> Any:
        """`sweep_ledger.sweep`: authorise against the store's own counts, then write the round.

        The one-call path rather than `authorise_round` plus `record_round`, because that path reads
        the caps from the same rows the store's triggers count. A set already recorded for this
        version returns its existing round with ``written=False`` — which is what makes a crashed and
        restarted run re-enter the same round instead of consuming a second one.
        """
        try:
            receipt = record_sweep(
                self.runtime.b8,
                variants,
                authorised_at=self.clock(),
                rationale=f"declared-grid round over {variants.dimension.value}",
            )
        except ReauthorisationRequired as failure:
            self._stop_for("REAUTHORISATION_REQUIRED")
            self._warn(f"a recorded re-authorisation is due before another round: {failure}")
            return None
        except CapExceeded as failure:
            self._stop_for("SWEEP_CAP")
            self._warn(f"§5.8 refuses this round rather than truncating it: {failure}")
            return None
        except SweepError as failure:
            self._stop_for("NO_VARIANTS")
            self._warn(f"the round could not be recorded: {failure}")
            return None
        self._emit(
            "SWEEP_ROUND",
            {
                "round_id": receipt.round_id,
                "round_ordinal": receipt.round_ordinal,
                "variants": receipt.variants,
                "written": receipt.written,
                "dimension": variants.dimension.value,
            },
        )
        return receipt

    def _sweep_counts(self) -> Any:
        try:
            return counts_for(self.runtime.b8, self.intake.hypothesis_version_id)
        except Exception as failure:  # pragma: no cover - a store read, reported not swallowed
            self._warn(f"sweep counts unavailable: {failure}")
            return None

    def _reserve_trials(self, count: int, *, reference: str) -> bool:
        """Hold `count` trials of the family's B5 budget before anything is sent.

        The reservation happens *before* the POST, which is the only order that means anything:
        a trial reserved after the platform has already run the simulation is a receipt, not a
        budget. `record_attempt` then settles against this row — that is what the shared
        ``reference`` is for, and `wiring.budget_reference` is where its shape is written down.

        ``idempotency_key`` is the same string. On a replay after a crash `BudgetGate.reserve`
        returns the original row instead of holding a second slice, so a resumed run cannot
        double-charge the search it already paid for.

        A `Refusal` stops the round rather than shrinking it. Simulating a subset of a declared
        grid is a different experiment from the one that was preregistered, and topping the
        budget up is `REAUTHORISE_FAMILY_BUDGET`, which requires a named human.
        """
        budget = getattr(self.runtime, "budget", None)
        if budget is None:  # pragma: no cover - build_runtime always supplies one
            return True
        try:
            held = budget.reserve(
                self.intake.family_id,
                int(count),
                reference_id=reference,
                path="REMOTE_API",
                idempotency_key=reference,
            )
        except Exception as failure:  # noqa: BLE001 - reported as a stop, never as a traceback
            self._stop_for("BUDGET_EXHAUSTED")
            self._warn(f"B5 refused a reservation for {count} trial(s): {failure}")
            return False
        if not bool(getattr(held, "allowed", False)):
            self._stop_for("BUDGET_EXHAUSTED")
            self._warn(
                f"B5 refused {count} trial(s) for this round:"
                f" {getattr(held, 'reason', 'no reason given')};"
                f" the remedy is {getattr(held, 'remedy', 'REQUEST_REAUTHORISATION')},"
                " which requires a named human"
            )
            return False
        self._emit(
            "TRIALS_RESERVED",
            {
                "reservation_id": getattr(held, "reservation_id", None),
                "trials": int(getattr(held, "trials", count)),
                "reference_id": reference,
                "path": "REMOTE_API",
            },
        )
        return True

    def _simulate(
        self, configs: Sequence[SimulationConfig], *, round_index: int
    ) -> PumpReport | None:
        """Enqueue one `SUBMIT_BATCH` and drain the chain it creates, under two bounds.

        The controller enqueues exactly one job. Everything after it — `POLL_PARENT`, `FETCH_CHILD`,
        `FETCH_RECORD_SETS`, and `RECONCILE` when an outcome was never observed — is enqueued by B7's
        own handlers, so the shape of the pipeline stays in B7 where it is tested. What this method
        owns is the two bounds: `max_steps` and a monotonic deadline that is also clipped to whatever
        is left of the whole run's ceiling.

        `None` means B5 refused the trials and nothing was sent — distinct from a report with
        ``steps == 0``, which means the queue was drained and produced nothing.
        """
        self._attempt_ordinal += 1
        reference = budget_reference(self.intake.hypothesis_version_id, self._attempt_ordinal)
        if not self._reserve_trials(len(configs), reference=reference):
            return None
        for item in configs:
            self._configs[item.config_hash] = item
        job_id = self.runtime.queue.enqueue(
            kind=SUBMIT_BATCH,
            payload={
                "hypothesis_version_id": self.intake.hypothesis_version_id,
                "family_id": self.intake.family_id,
                "attempt_ordinal": self._attempt_ordinal,
                "configs": [dict(item.settings, config_hash=item.config_hash) for item in configs],
            },
            hypothesis_version_id=self.intake.hypothesis_version_id,
            program_id=self.intake.program_id,
            family_id=self.intake.family_id,
            quartermaster=getattr(self.runtime, "quartermaster", None),
        )
        budget = min(float(self.limits.round_deadline_seconds), max(1.0, self._seconds_left()))
        self._emit(
            "BATCH_ENQUEUED",
            {"job_id": job_id, "children": len(configs), "round_index": round_index},
        )
        self._wait_note(
            "SUBMIT_BATCH and the poll, fan-out and record-set jobs it enqueues",
            deadline=round(budget, 3),
            detail=f"round {round_index + 1} of at most {self.limits.max_rounds}",
        )
        self._sweep(round_index=round_index)
        report = pump(
            self.runtime.worker(worker_id=f"controller-round-{round_index + 1}"),
            max_steps=int(self.limits.max_steps_per_round),
            deadline_seconds=budget,
            cancelled=self.cancelled,
            monotonic=self.monotonic,
        )
        self._emit("PUMP", report.to_dict())
        if report.stopped_because == "CANCELLED":
            self._stop_for("CANCELLED")
        return report

    def _sweep(self, *, round_index: int) -> str | None:
        """Enqueue one `SENTINEL_SWEEP` for this round's pump to run, if this process has one.

        Conditional on `has_handler` rather than on a flag the controller carries, because whether
        a process monitors itself is decided at composition — `build_runtime(sweeps=True)` — and a
        second switch here could disagree with the first. Off, this method enqueues nothing and the
        round is byte-for-byte what it was.

        Enqueued immediately before the pump turns and never earlier: a sweep left QUEUED by a round
        that refused its trials would be measured whenever some later pump happened to reach it,
        against a window floored from that moment. One per round also keeps the cadence honest
        without a scheduler — a platform simulation is minutes, so rounds are minutes apart, well
        clear of §28's floor under the sweep interval.

        The result is a *report*, and this method does nothing with it beyond emitting the id. The
        sweep's `requests` — `PAUSE_QUEUE`, `RELEASE_SLOT` — travel in the job result and into
        `sn_finding` for `runtime.status` to project; §3.1's must-not row for the sweeper is "act on
        a finding", and a controller that read its own monitor's request and obeyed it would put the
        detector and the actor back in one loop. Two actors, two records.
        """
        if not job_kinds.has_handler(SWEEP_KIND):
            return None
        job_id = self.runtime.queue.enqueue(
            kind=SWEEP_KIND,
            payload={"window_seconds": SWEEP_WINDOW_SECONDS},
            hypothesis_version_id=self.intake.hypothesis_version_id,
            program_id=self.intake.program_id,
            family_id=self.intake.family_id,
        )
        self._emit("SWEEP_ENQUEUED", {"job_id": job_id, "round_index": round_index})
        return job_id

    # -- packet discovery, through B7's own readers ---------------------------

    def _packets(self) -> tuple[tuple[Mapping[str, Any], EvidencePacket], ...]:
        """Every unassessed `(child row, packet)` pair for this version, rebuilt and hash-verified.

        The child row travels with the packet because `sim_child.message_wrapped` is the platform's
        own message for that child — already wrapped as untrusted text by B7 — and it is the only
        source for the `CHILD_WARNING` text `ProsecutionFacts.platform_warnings` is for. A terminal
        success that arrived with a complaint would otherwise reach nobody.

        The route is public B7 API only: journal rows for this `hypothesis_version_id` give the
        parents, `children_for` gives the children, `packet_for` gives the row, `record_sets_for`
        gives its sets. `INTENT` and `REJECTED` rows never produced a parent, and an `UNKNOWN` row is
        B7's quarantine — an attempt whose outcome nobody observed. That last one is counted and
        reported, never read as a result: `RECONCILE` owns it, and treating an unobserved outcome as
        a negative one is the exact mistake the quarantine exists to prevent.
        """
        sim = getattr(self.runtime, "simulations", None)
        if sim is None:  # pragma: no cover - build_runtime always supplies one
            return ()
        version = self.intake.hypothesis_version_id
        found: list[tuple[Mapping[str, Any], EvidencePacket]] = []
        unresolved = 0
        for row in sim.journal_rows_in_state("SENT", "RESOLVED", "UNKNOWN"):
            if str(row.get("hypothesis_version_id") or "") != version:
                continue
            if str(row.get("state") or "") == "UNKNOWN":
                unresolved += 1
                continue
            parent_id = str(row.get("parent_id") or "")
            if not parent_id:
                continue
            for child in sim.children_for(parent_id):
                child_id = str(child.get("child_id") or "")
                if not child_id or child_id in self._judged:
                    continue
                packet_row = sim.packet_for(child_id)
                if packet_row is None:
                    continue
                sets = sim.record_sets_for(str(packet_row["packet_id"]))
                try:
                    found.append((dict(child), packet_from_row(packet_row, sets)))
                except DeterminismViolation as failure:
                    self._blocked = (
                        "a stored packet_hash does not match the packet it was stored with; every"
                        " verdict that cited that hash cited a different packet, so the run stops"
                        " rather than judging it"
                    )
                    self._stop_for("DETERMINISM_VIOLATION")
                    self._warn(str(failure))
                    return tuple(found)
        if unresolved:
            self._warn(
                f"{unresolved} submission attempt(s) for this version sit in B7's UNKNOWN"
                " quarantine; RECONCILE owns them and this run does not read them as results"
            )
        return tuple(found)

    # -- the gates, which decide ---------------------------------------------

    def _gates(self, packet: EvidencePacket) -> tuple[Any, Any]:
        """`evidence_from_packet` then `evaluate_gates`, with every unmeasured input left `None`.

        What is passed is what was measured. ``region``, ``delay`` and ``universe`` come from the
        config this run submitted, matched by `config_hash`. ``syntax_valid`` is `True` only for a
        `REMOTE_API` packet, because there the platform's own compiler accepted the expression — that
        is a measurement.

        ``deflated_sharpe`` is measured too, as of RQ-1, and `core.runtime.overfitting` is where and
        why. The three inputs the Deflated Sharpe needs were all already on this path — the Sharpe
        `metrics_from_packet` maps from the whole-period row, the daily series
        `correlation_basis.as_fact` writes into every packet, and the trial count computed four lines
        down — while G2 reported "DSR not computable" on every run. The Sharpe is read through the
        same adapter call that builds the evidence, so the number being deflated is the number being
        graded; `deflate` returns a declared reason code instead of a figure when it cannot, and both
        the figure and the reason are recorded on the evidence as a note.

        Everything else the repository does not compute for a B7 packet — vector reduction, PBO,
        cross-region consistency, fleet correlation, crowding — is left `None`, which `Metrics` and
        the gates both read as `NOT_EVALUATED`. Passing a plausible number for any of them would be
        inventing evidence, and the gates would then pass on it. The PBO is the interesting one and
        it stays `None` on purpose: `_finish_round` measures whether CSCV *could* run and the note
        says which precondition failed, but the comparison set and the partition count are an unmade
        research decision (`docs/REVIEW_PASSES.md` RQ-3), and at two strategies the statistic fails a
        candidate on a tie.

        `trial_count_for` is allowed to raise. Its own docstring refuses a fallback zero, because a
        zero turns the multiple-comparison correction off; the caller turns that into
        `SYSTEM_BLOCKED` rather than into a gate verdict.
        """
        config = self._configs.get(packet.config_hash)
        candidate_id = packet.config_hash
        trials = trial_count_for(self.runtime.budget, self.intake.family_id)
        figures = metrics_from_packet(packet, caller_metrics=self.caller_metrics)
        deflation = deflate(packet, sharpe=figures.metrics.sharpe, trial_count=trials)
        notes = [deflation.note]
        if self._cscv is not None:
            notes.append(self._cscv.note)
        mapping = evidence_from_packet(
            packet,
            candidate_id=candidate_id,
            caller_metrics=self.caller_metrics,
            preregistration_frozen=bool(self.intake.frozen),
            region=str(config.region) if config is not None else None,
            delay=int(config.delay) if config is not None else None,
            universe=str(config.universe) if config is not None else None,
            syntax_valid=True if packet.simulation_path is SimulationPath.REMOTE_API else None,
            deflated_sharpe=deflation.deflated_sharpe,
            warnings=tuple(notes),
        )
        result = evaluate_gates(candidate_id, mapping.evidence, trials)
        record_chain(
            self.runtime.b8,
            result,
            preregistration_id=self.intake.preregistration_id,
            packet_hash=packet.packet_hash,
            decided_at=self.clock(),
        )
        self._emit(
            "GATES",
            {
                "candidate_id": candidate_id,
                "blocked_at": getattr(result.blocked_at, "value", result.blocked_at),
                "not_evaluated": [
                    str(getattr(name, "value", name)) for name in result.not_evaluated
                ],
                "trial_count": trials,
                # Read off the `Evidence` the chain was handed, not off the measurement — the
                # defect this replaced was a figure that existed and never reached the gate, and an
                # event that reported the measurement would have looked identical in both states.
                "deflated_sharpe": mapping.evidence.deflated_sharpe,
                "dsr_reason": deflation.reason,
                "cscv_reason": None if self._cscv is None else self._cscv.reason,
            },
        )
        return mapping, result

    # -- the council, whose four binding seats hold no model -------------------

    def _brief(
        self,
        packet: EvidencePacket,
        mapping: Any,
        result: GateChainResult,
        *,
        trials: int | None,
    ) -> AdvisoryBrief:
        """What the three model-backed seats are shown: measured figures, and nothing to act with.

        Assembled from the same two objects the deterministic seats read, so an advisory seat and a
        binding seat cannot be looking at different numbers. `AdvisoryBrief.as_prompt_evidence`
        fences this as untrusted data before it reaches a provider — the brief itself carries no
        instruction, no store handle and no credential, which is what makes the fencing a second
        line of defence rather than the only one.

        ``metrics`` holds only the fields `MetricsMapping.sources` says were mapped from a real
        platform column. A `NOT_EVALUATED` field is named in ``not_evaluated`` and left out of the
        numbers, because a model shown ``sharpe: None`` reasons about a zero soon enough.
        """
        metrics = getattr(mapping, "metrics", None)
        measured: dict[str, float | None] = {}
        sources: Mapping[str, str] = dict(getattr(metrics, "sources", {}) or {})
        for name in sources:
            value = getattr(getattr(metrics, "metrics", None), name, None)
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                measured[name] = float(value)
        ladder = result.ladder
        config = self._configs.get(packet.config_hash)
        return AdvisoryBrief(
            candidate_id=result.candidate_id,
            hypothesis=self.request.hypothesis_text,
            expression=self._expression or (str(config.expression) if config is not None else ""),
            region=str(config.region) if config is not None else None,
            delay=int(config.delay) if config is not None else None,
            universe=str(config.universe) if config is not None else None,
            metrics=measured,
            gate_rows=tuple(
                (row.gate, row.verdict) for row in gate_outcomes(result.evaluations)
            ),
            ladder_clears_at=None if ladder is None else ladder.clears_at,
            ladder_first_failure=None if ladder is None else ladder.first_failure,
            trials_used=trials,
            simulation_path=getattr(packet.simulation_path, "value", str(packet.simulation_path)),
            not_evaluated=tuple(sorted(dict(getattr(metrics, "not_evaluated", {}) or {}))),
            unmapped=tuple(getattr(metrics, "unmapped", ()) or ()),
            notes=tuple(getattr(metrics, "unverified", ()) or ()),
        )

    def _prosecution(
        self,
        packet: EvidencePacket,
        mapping: Any,
        *,
        child: Mapping[str, Any],
        adjustment: Any,
    ) -> ProsecutionFacts:
        """The Prosecutor's inputs, every one of them measured. A missing fact stays absent.

        `ProsecutionFacts`' own docstring makes the asymmetry explicit: a default is the *absence*
        of a smell, so a field this run cannot measure is a check the Prosecutor did not perform
        rather than an objection nobody can act on. ``dataset_categories`` and ``lookbacks`` stay
        empty for that reason — the declaration names datasets, not their platform categories, and
        no lookback is recoverable from a packet.

        ``platform_warnings`` is `sim_child.message_wrapped`: the platform's own complaint about a
        child that nonetheless succeeded. B7 wrapped it as untrusted text when it stored it, and the
        Prosecutor puts it in a finding — a warning that only reached the board is a warning that
        got scrolled past (`B8_EXPANDED.md` E-6).
        """
        figures = getattr(getattr(mapping, "metrics", None), "metrics", None)
        counts = self._sweep_counts()
        warning = str(child.get("message_wrapped") or "").strip()
        return ProsecutionFacts(
            dataset_ids=tuple(self.request.datasets),
            turnover=getattr(figures, "turnover", None),
            max_weight=getattr(figures, "max_weight", None),
            promotion_eligible=bool(packet.promotion_eligible),
            local_only_evidence=bool(getattr(mapping.evidence, "local_only", False)),
            selected_from=None if counts is None else int(counts.candidates_used),
            family_discount_applied=(
                None if adjustment is None else bool(getattr(adjustment, "discount_applied", 0.0) > 0)
            ),
            platform_warnings=(warning,) if warning else (),
        )

    def _novelty(self, packet: EvidencePacket, *, family_size: int | None) -> NoveltyFacts:
        """The Devil's Advocate's inputs, pinned at `PRE_SIMULATION`.

        `devils_advocate_opinion` raises on any other stage, and the refusal is right: the seat
        attacks a *proposal*, and `NoveltyFacts` deliberately has no `sharpe` and no `fitness` so a
        novelty attack cannot start arguing about performance. `self_correlation` and `crowding`
        therefore stay `None` here even though a packet exists — this repository computes neither,
        and a plausible number in either field is the fabrication B8's `NOT_EVALUATED` exists for.
        """
        return NoveltyFacts(
            prior_rejections=tuple(
                sorted(report.candidate_id for report in self._reports.values() if report.failed_gates)
            ),
            distinct_dimensions=self.declared_dimensions(),
            family_members=family_size,
            economic_rationale=self.request.economic_rationale or None,
            metadata={"packet_hash": packet.packet_hash},
        )

    def _governance(self, packet: EvidencePacket, mapping: Any) -> tuple[Any, Any, int | None]:
        """B5's two statistical readings, or `None` and a recorded reason for each.

        Both read the same `AttemptLedger` that `attempt_ledger_sink` writes through, which is why
        `wiring` holds one rather than each caller building its own: the search history is the
        denominator of the multiple-comparison correction, and two objects over the same two files
        answering "how many trials" differently is the failure mode that makes a correction
        meaningless.

        A `None` is returned rather than a substituted verdict. `build_council_plan` turns each one
        into a seat that names the input it did not get, so the council reports `INCOMPLETE_EVIDENCE`
        — an honest "nobody measured this" — instead of a seat that quietly voted on nothing.
        """
        ledger = self.attempts if self.attempts is not None else getattr(self.runtime, "attempts", None)
        if ledger is None:
            self._warn(
                "no AttemptLedger is wired, so neither interpretability nor the selection-bias"
                " discount was measured; two binding seats will report a missing input"
            )
            return None, None, None
        budget = getattr(self.runtime, "budget", None)
        interpretability = None
        try:
            interpretability = ExperimentStatistician(ledger, budget).evaluate(
                self.intake.family_id, pnl_observation_count=int(packet.sample_count or 0)
            )
        except Exception as failure:  # a store read or an empty family, reported not swallowed
            self._warn(f"interpretability was not measured for {self.intake.family_id}: {failure}")
        figures = getattr(getattr(mapping, "metrics", None), "metrics", None)
        sharpe = getattr(figures, "sharpe", None)
        adjustment = None
        family_size: int | None = None
        if sharpe is None:
            self._warn(
                "the packet carries no mapped Sharpe, so the selection-bias discount was not"
                " estimated; the family historian reports a missing input rather than a zero"
            )
        else:
            try:
                # The prior comes from the composed runtime, never from a read this method does
                # itself. `Runtime.calibration` is always a `CalibrationReport`, and its `prior` is
                # `None` unless the operator asked for it with `--empirical-decay` — so the default
                # multiplier stays exactly 1.0 and `decay_source` stays "none". This seat is
                # binding: the difference between those two states can cost a candidate a grade,
                # which is why the choice is the account owner's and is reported either way.
                adjustment = FamilyHistorian(
                    ledger, calibration_prior=self._calibration_prior()
                ).adjust(self.intake.family_id, best_observed_sharpe=float(sharpe))
                family_size = int(adjustment.family_size)
            except Exception as failure:
                self._warn(f"no selection-bias discount for {self.intake.family_id}: {failure}")
        return interpretability, adjustment, family_size

    def _calibration_prior(self) -> Any:
        """The `CalibrationPrior` this run is entitled to hand a binding seat, or ``None``.

        Reads `Runtime.calibration.prior` and nothing else. It does not parse a corpus, does not
        choose between the prior's two medians and does not substitute a figure when the report
        carries none — `core.runtime.calibration` states why all three would be defects.
        """
        report = getattr(self.runtime, "calibration", None)
        return getattr(report, "prior", None)

    def _council(
        self,
        packet: EvidencePacket,
        mapping: Any,
        result: GateChainResult,
        *,
        child: Mapping[str, Any],
        trials: int | None,
    ) -> Any:
        """Nine seats over one frozen packet, recorded before anything reads the answer.

        `build_council_plan` decides which seat holds a model and this method does not get a vote:
        the four binding seats are deterministic by invariant I1 and `Seat.__post_init__` raises
        `CouncilContractViolation` on a binding seat that is not, so putting a model behind the
        Defender is not a policy this module could break even by trying.

        A failure to *run* the council is not a candidate's failure. It returns `None`, the candidate
        is reported with no seats and `judge_trial` then reads the gates alone — which is the
        ordering §3.1 already fixes, since a deterministic FAIL is returned before the council is
        read at all.
        """
        interpretability, adjustment, family_size = self._governance(packet, mapping)
        facts = CouncilFacts(
            gate_result=result,
            interpretability=interpretability,
            family_adjustment=adjustment,
            ladder=result.ladder,
            prosecution=self._prosecution(packet, mapping, child=child, adjustment=adjustment),
            novelty=self._novelty(packet, family_size=family_size),
            skeptic_envelope=self.skeptic_envelope,
            brief=self._brief(packet, mapping, result, trials=trials),
        )
        plan = build_council_plan(
            facts,
            chain_factory=self.chain_factory,
            seat_models=self.seat_models,
            disable=self.disable_seats,
        )
        # §3.2's two mechanisms, applied here because `seat_isolation.py` says they have to be
        # applied by a caller — `isolated_plan` is "deliberately not applied inside `run_council`",
        # so a council that does not name it in a caller's line is not isolated. This was that
        # council: `docs/REVIEW_PASSES.md` A-2 measured nine production seats whose independence
        # rested entirely on each one voluntarily discarding the packet it was handed.
        #
        # `assert_seat_isolation` is outside the `try` on purpose. Every `CouncilError` below is
        # about this candidate, and this one cannot be: the plan is built the same way for every
        # candidate in the run, so a shared-state violation warned-and-skipped here would be warned
        # and skipped for all of them. It stops the run instead, naming the seats.
        assert_seat_isolation(plan)
        plan = isolated_plan(plan)
        try:
            council = run_council(
                result.candidate_id,
                packet,
                packet.packet_hash,
                plan,
                monotonic=self.monotonic,
                hypothesis_version_id=self.intake.hypothesis_version_id,
            )
        except CouncilError as failure:
            self._warn(f"the council did not assemble for {result.candidate_id}: {failure}")
            return None
        record_council(self.runtime.b8, council, created_at=self.clock())
        faults = self._record_advisory_faults(council)
        report = quorum_report(council)
        sources = self._record_advisory_sources(council)
        self._emit(
            "COUNCIL",
            {
                "candidate_id": result.candidate_id,
                "result_id": council.result_id,
                "state": council.state.value,
                "quorum": report.verdict.value,
                "consensus": report.consensus.value,
                "advises_proceed": report.advises_proceed,
                "disagreement": list(council.disagreement),
                "disabled": sorted(plan.disabled),
                "schema_faults": [fault.seat_name for fault in faults],
                "advisory": sources.to_dict(),
            },
        )
        return council

    def _record_advisory_faults(self, council: Any) -> tuple[Any, ...]:
        """Advisory seats that answered outside their declared shape, written to the lessons ledger.

        After `record_council` and never before it: the council result is the evidence, and a fold
        that wrote a derived observation first would have a ledger row pointing at a council that a
        crash could still lose. Ordered this way, a lost row is a lost note about a recorded council.

        Nothing here can fail the run. `record_advisory_faults` swallows a ledger error and returns
        the faults it found, so a missing or unwritable ledger costs the note and not the research —
        which is the correct weighting for a bystander observing work that already succeeded.
        """
        try:
            return record_advisory_faults(
                getattr(self.runtime, "lessons", None),
                council.outcomes,
                packet_hash=council.packet_hash,
                clock=self.clock,
            )
        except Exception as failure:  # noqa: BLE001 - reported, never raised past the council
            self._warn(f"advisory faults were not recorded for {council.result_id}: {failure}")
            return ()

    def _record_advisory_sources(self, council: Any) -> OpinionSources:
        """Which model answered each counted advisory opinion, warned about when they were one model.

        The run-level warning list rather than the candidate's notes, and deduplicated by `_warn`:
        this is a fact about how this process composed its provider chains, not about the candidate
        the council was reading. Five candidates answered by one model produce one warning, which is
        the number of problems there are.

        Never raises. The measurement is a read over outcomes already in memory, and the branch that
        catches is here for the same reason its sibling has one — an observation about a completed
        council must not be able to turn it into a lost one.
        """
        try:
            sources = advisory_sources(council.outcomes)
            note = independence_note(sources)
        except Exception as failure:  # noqa: BLE001 - reported, never raised past the council
            self._warn(f"advisory sources were not measured for {council.result_id}: {failure}")
            return OpinionSources()
        if note:
            self._warn(note)
        return sources

    # -- one candidate, gates then council then judge --------------------------

    def _seat_reports(self, council: Any) -> tuple[Any, ...]:
        """Nine `SeatReport` rows, or none. Never a subset presented as the council.

        `SeatReport.__post_init__` refuses a binding seat that names a model, so I1 is asserted a
        second time here, at the boundary where the result is written for a human to read. That is
        deliberate duplication: the council enforces it at construction, and a report assembled from
        loose parts by some later caller has to fail too.
        """
        if council is None:
            return ()
        return tuple(
            SeatReport(
                seat=outcome.seat_name,
                status=outcome.status.value,
                verdict=None if outcome.verdict is None else outcome.verdict.value,
                binding=bool(outcome.binding),
                model=outcome.model_link,
                reason=outcome.reason,
                findings=tuple(outcome.findings),
            )
            for outcome in council.outcomes
        )

    def _assess(self, child: Mapping[str, Any], packet: EvidencePacket) -> CandidateReport | None:
        """One packet to one `CandidateReport`: gates, council, judgement, journal.

        The order is §3.1's and it is the whole point. `evaluate_gates` runs first and
        `judge_trial` reads a deterministic FAIL before it reads a single seat opinion, so no
        arrangement of advisory answers can reach this candidate's verdict. The council is recorded
        before the judge reads it, and the judgement is journalled before anything acts on it
        (§5.7) — so a crash between the two leaves a `DECIDED` row with no action, which is
        recoverable, rather than an action with no decision, which is not.
        """
        try:
            mapping, result = self._gates(packet)
        except GateError as failure:
            self._warn(f"the gates refused to evaluate {packet.child_id}: {failure}")
            return None
        except Exception as failure:
            self._blocked = (
                "the trial count could not be read, and a substituted zero would turn the"
                f" multiple-comparison correction off: {failure}"
            )
            self._stop_for("DETERMINISM_VIOLATION")
            return None
        trials = next(
            (row.trial_count for row in gate_outcomes(result.evaluations) if row.trial_count),
            None,
        )
        council = self._council(packet, mapping, result, child=child, trials=trials)
        judgement = judge_trial(council, result)
        self._chains[result.candidate_id] = result
        self._verdicts[judgement.verdict.value] = self._verdicts.get(judgement.verdict.value, 0) + 1
        self._journal_trial(judgement)
        return self._report_for(packet, mapping, result, council, judgement)

    def _journal_trial(self, judgement: Any) -> str:
        """`decide` then `act`, in that order, for one candidate's verdict.

        `act` refuses a `journal_id` with no `DECIDED` row, which is what turns §5.7's ordering from
        a convention into a mechanism. Both calls are replay-safe by construction: `journal_id` is
        derived from the target, the word, the severity and the inputs' hash, so the same judgement
        recorded twice is one row, and every word in `TRIAL_ACTION_FOR` is in B8's
        `IDEMPOTENT_ACTIONS`.
        """
        decision = trial_decision(judgement)
        try:
            receipt = decide(self.runtime.b8, decision, decided_at=self.clock())
            act(
                self.runtime.b8,
                receipt.journal_id,
                action_taken=TRIAL_ACTION_FOR[judgement.verdict.value],
                acted_at=self.clock(),
            )
        except (DecisionUnjournalled, ValueError) as failure:
            self._warn(f"the verdict for {judgement.candidate_id} was not journalled: {failure}")
            return ""
        self._emit(
            "TRIAL_VERDICT",
            {
                "candidate_id": judgement.candidate_id,
                "verdict": judgement.verdict.value,
                "severity": judgement.severity.value,
                "journal_id": receipt.journal_id,
                "written": receipt.written,
                "quorum": judgement.quorum,
                "consensus": judgement.consensus,
                "blocked_at": judgement.blocked_at,
            },
        )
        return receipt.journal_id

    def _report_for(
        self,
        packet: EvidencePacket,
        mapping: Any,
        result: GateChainResult,
        council: Any,
        judgement: Any,
    ) -> CandidateReport:
        """The row a human reads. Every field is copied from something that measured it.

        ``awaiting`` is the one field this method decides, and it decides it in the only direction
        that is safe: a candidate that cleared every gate awaits `APPROVE_FINAL_SUBMISSION`, which
        is inert by design (B8.md §11.3), and `RunResult.__post_init__` refuses a `QUALIFIED_RESULT`
        whose candidates name no human step. A qualified candidate is not an approved one, and this
        is the one place a run could read as "done" when it is not.

        ``submission_gaps`` and ``human_steps`` come from `handoff.submission_handoff`, which is this
        repository's first production call into `core/submission/`. They are built here rather than at
        the surface because `build_board` needs the `LadderReport` and refuses to invent an empty one,
        and the report is in hand at exactly this point and nowhere later. Neither field decides
        anything: `qualified` reads the gate rows, as it always did.

        `submission_handoff` publishes three parameters this layer could fill and fills exactly one.
        ``rationale`` is `ResearchInput.economic_rationale`, and it is safe because
        `build_tag_checklist` *measures* it against B1's 100-character minimum rather than echoing
        it. ``alpha_name`` is not passed, and `hypothesis_text` is why rather than an oversight:
        that item's `detail` renders the string verbatim, and two registered tests hold the property
        that makes this layer's treatment of the author's own words safe — `test_runtime_security`
        does not scrub the hypothesis (I4 makes the human its author and rewriting it would change
        the declaration the run is measured against) *because* no rendered surface echoes it, and
        `test_runtime_governance` requires a run over an injection payload pasted into the
        hypothesis to be byte-identical to a run over a clean one. Echoing it would break both at
        once, and print a paste on the screen where a human decides. ``tags`` is not passed either,
        for an unrelated reason: `classify_alpha` reads `PowerPoolSelected` as evidence of what a
        human selected in the platform's UI (§11.3), and its reason line for an untagged alpha
        inside the caps is that "the selection is the human's to make". A tag from here would
        manufacture the selection the parameter exists to record.

        ``os_prechecks`` is the same argument one stage later, for `core/tracking/os_battery.py`.
        §4.4 pre-checks B1's six **mandatory** OS tests and three of them read `Metrics.max_weight`,
        `Metrics.sharpe` against `SHARPE_MIN[delay]` and `Metrics.correlation` — all three already in
        hand here, and previously measured by nothing. It decides nothing either, and its naming is
        why: a pre-check is not an OS test result (I8), so `os_would_fail` is conditional and there is
        no aggregate verdict anywhere on the path from `build_battery` to `RunResult`.

        The battery reads ``figures`` and not ``metrics``, and the two are one attribute apart:
        ``metrics`` is the `MetricsMapping`, whose own attributes are `unmapped` and
        `not_evaluated`, while the `Metrics` the gates were evaluated against is
        ``mapping.evidence.metrics``. `build_battery` reads its three figures off whatever it is
        handed and returns `NotEvaluated` for anything absent, so handing it the wrapper produced
        six well-formed pre-checks that had measured nothing — a wired battery reading blanks,
        which is worse than an unwired one because it looks like a finished measurement. Both come
        off ``mapping.evidence`` now, so the figures and the delay cannot be paired across
        candidates.
        """
        ladder: LadderReport | None = result.ladder
        metrics = getattr(mapping, "metrics", None)
        #: The `Metrics` the gate chain was actually evaluated against, for B1's OS pre-checks.
        #: Not `metrics` above: that is the `MetricsMapping`, whose own attributes are `unmapped`
        #: and `not_evaluated`, and `build_battery` reads `sharpe`/`correlation`/`max_weight` off
        #: whatever it is handed — so passing the wrapper returns six `NotEvaluated`s that look
        #: exactly like an alpha nobody measured. Read off `mapping.evidence` so the figures and
        #: the delay below come from one object and cannot be paired across candidates.
        figures = getattr(getattr(mapping, "evidence", None), "metrics", None)
        config = self._configs.get(packet.config_hash)
        rows = gate_outcomes(result.evaluations)
        cleared = bool(rows) and all(row.verdict == "PASS" for row in rows)
        awaiting = None
        if cleared:
            awaiting = (
                "APPROVE_FINAL_SUBMISSION — human-only and inert by design (B8.md §11.3);"
                " this run neither submits nor approves"
            )
        elif judgement.verdict is TrialVerdict.UNRESOLVED:
            awaiting = "a human decision: the council did not resolve and no gate settled it"
        handoff = submission_handoff(
            result.candidate_id,
            ladder,
            config=config,
            fields=self.request.allowed_fields,
            available_record_sets=[
                ref.name for ref in packet.record_sets if ref.availability is RecordSetAvailability.AVAILABLE
            ],
            rationale=self.request.economic_rationale or None,
            metrics=figures,
            # The delay `evaluate_gates` was given, not `request.delay`: a swept candidate may carry
            # its own, and `SHARPE_MIN` is indexed by delay, so reading the request here would
            # pre-check the variant against the wrong threshold and say nothing about having done so.
            delay=getattr(getattr(mapping, "evidence", None), "delay", None),
        )
        return CandidateReport(
            candidate_id=result.candidate_id,
            expression=str(config.expression) if config is not None else self._expression,
            settings=dict(config.settings) if config is not None else {},
            packet_hash=packet.packet_hash,
            simulation_path=getattr(packet.simulation_path, "value", str(packet.simulation_path)),
            promotion_eligible=bool(packet.promotion_eligible),
            gates=rows,
            blocked_at=getattr(result.blocked_at, "value", result.blocked_at),
            ladder_clears_at=None if ladder is None else ladder.clears_at,
            ladder_first_failure=None if ladder is None else ladder.first_failure,
            weight_band=(
                NOT_EVALUATED_LABEL
                if ladder is None
                else getattr(ladder.weight_band, "value", str(ladder.weight_band))
            ),
            sharpe_base=None if ladder is None else ladder.sharpe_base,
            seats=self._seat_reports(council),
            council_quorum=None if council is None or council.quorum is None else council.quorum.value,
            council_disagreement=() if council is None else tuple(council.disagreement),
            unmapped_metrics=tuple(getattr(metrics, "unmapped", ()) or ()),
            not_evaluated_metrics=dict(getattr(metrics, "not_evaluated", {}) or {}),
            awaiting=awaiting,
            notes=tuple(judgement.reasons),
            submission_gaps=() if handoff is None else handoff.gaps,
            human_steps=() if handoff is None else handoff.steps,
            os_prechecks=() if handoff is None else handoff.os_prechecks,
            os_would_fail=() if handoff is None else handoff.os_would_fail,
        )

    # -- the round-level judgement, which decides whether there is another round

    def _judge_round(
        self, *, round_index: int, gates: GateChainResult | None, reports: Sequence[CandidateReport]
    ) -> tuple[str, tuple[str, ...], str]:
        """`judge_hypothesis` over counted history, journalled, then acted on.

        Every number in `HypothesisHistory` is counted from what this run recorded, and ``requested``
        is left `None`. That is not an omission: `judge_hypothesis` *checks* a requested action and
        never weighs it, so passing one would at best fail to be refused — and a controller that
        requested `CONTINUE` every round would be a controller quietly asking to be allowed to keep
        spending.

        `KILL` journals as `BAR_SWEEP`. Barring further sweeping is what a deterministic policy is
        entitled to do; ending the lineage is not, because `KILLED`'s only outgoing edge is `revive`,
        which needs a named human, a reason and fresh budget.
        """
        counts = self._sweep_counts()
        history = HypothesisHistory(
            version_id=self.intake.hypothesis_version_id,
            gates=gates,
            trials=sum(self._verdicts.values()),
            keeps=self._verdicts.get("KEEP", 0),
            rejects=self._verdicts.get("REJECT", 0),
            unresolved=self._verdicts.get("UNRESOLVED", 0),
            rounds_used=round_index + 1,
            candidates_used=0 if counts is None else int(counts.candidates_used),
            distinct_dimensions=self.declared_dimensions(),
            human_pause_requested=self._is_cancelled(),
            reauthorised_rounds=0,
            metadata={"reports": str(len(reports))},
        )
        decision = judge_hypothesis(history)
        journal_id = ""
        try:
            receipt = decide(self.runtime.b8, hypothesis_decision(decision), decided_at=self.clock())
            journal_id = receipt.journal_id
            act(
                self.runtime.b8,
                journal_id,
                action_taken=JOURNAL_ACTION_FOR[decision.action.value],
                acted_at=self.clock(),
            )
        except (DecisionUnjournalled, ValueError) as failure:
            self._warn(f"the round's action was not journalled: {failure}")
        self._emit(
            "HYPOTHESIS_ACTION",
            {
                "round_index": round_index,
                "action": decision.action.value,
                "severity": decision.severity.value,
                "blocking_gate": decision.blocking_gate,
                "journal_id": journal_id,
            },
        )
        return decision.action.value, tuple(decision.reasons), journal_id

    # -- one round -------------------------------------------------------------

    def _round(self, round_index: int) -> RoundOutcome | None:
        """Authorise, simulate, assess, judge. `None` means the run stopped inside this round.

        The dimension rotates through the declared grid rather than being chosen: round *n* sweeps
        `declared_dimensions()[n]`. That is the researcher's own ordering of what matters, and
        picking a "best" axis here would be this module doing research instead of running it.

        **The rotation does not wrap, and that is an accounting rule.** It used to be
        ``dimensions[round_index % len(dimensions)]``, which meant a declaration with one sweepable
        dimension and ``--max-rounds 3`` ran that dimension three times. All three inputs to
        `enumerate_sweep` are frozen — the dimension, the preregistration record and the base config
        — so round *n* and round *n + len(dimensions)* enumerate a byte-identical variant set. B8's
        sweep ledger knew: it returned the first round again with ``written=False``. Nothing read
        that, so each wrapped round reserved a fresh slice of the family's B5 budget under a fresh
        `budget_reference`, posted the same configs, and then reported `NO_PACKETS` — which reads as
        a platform fault rather than as this loop re-asking for work it already had. Measured on
        `tests/test_runtime_controller_grid.py`: three rounds over a one-dimension grid consumed six
        trials to produce the two the declaration actually described.

        So a wrap stops the run instead. There is no further *declared* work: another dimension is a
        different preregistration, and B0 makes that a human's signature rather than a loop's
        decision.
        """
        if self._is_cancelled():
            self._stop_for("CANCELLED")
            return None
        if self._seconds_left() <= 0:
            self._stop_for("RUN_DEADLINE")
            return None
        state = self._budget_state()
        if state is not None and bool(getattr(state, "exhausted", False)):
            self._stop_for("BUDGET_EXHAUSTED")
            return None

        dimensions = self.declared_dimensions()
        if not dimensions:
            self._stop_for("NO_VARIANTS")
            self._warn(
                "the preregistration declares no sweepable dimension, so there is no round to run;"
                " a dimension invented here would be a search nobody declared"
            )
            return None
        if round_index >= len(dimensions):
            self._stop_for("GRID_EXHAUSTED")
            self._warn(
                f"the declared grid has {len(dimensions)} sweepable dimension(s)"
                f" ({', '.join(dimensions)}) and all of them have been swept, so round"
                f" {round_index + 1} of at most {self.limits.max_rounds} would re-enumerate a"
                " variant set B8 has already recorded and charge the family budget for it again."
                " More search here means declaring another dimension, which is a new"
                " preregistration and a named human's signature"
            )
            return None
        dimension = dimensions[round_index]
        variants = self._variants_for(dimension)
        if variants is None:
            return None
        if len(variants.variants) > int(self.limits.max_variants):
            self._stop_for("SWEEP_CAP")
            self._warn(
                f"the declared grid over {dimension} enumerates {len(variants.variants)} variants"
                f" against a cap of {self.limits.max_variants}; §5.8 refuses a round rather than"
                " truncating it, so none of them is dropped to make this one fit"
            )
            return None
        receipt = self._authorise(variants)
        if receipt is None:
            return None

        self._walk(("READY_FOR_SIMULATION", "RUNNING") if round_index == 0 else RESEARCH_CYCLE)
        configs = tuple(variant.config for variant in variants.variants)
        pump_report = self._simulate(configs, round_index=round_index)
        if pump_report is None:
            return None
        if self._is_cancelled():
            self._stop_for("CANCELLED")
        return self._finish_round(
            round_index=round_index,
            receipt=receipt,
            variants=variants,
            configs=configs,
            pump_report=pump_report,
        )

    def _finish_round(
        self,
        *,
        round_index: int,
        receipt: Any,
        variants: VariantSet,
        configs: Sequence[SimulationConfig],
        pump_report: PumpReport,
    ) -> RoundOutcome:
        """Read what the pump produced, assess each packet once, then judge the round.

        `ANALYZING` is entered before the packets are read and not after, because that is what the
        state means: B4's edge out of `RUNNING` is the claim that this round's simulating is over.
        A round that produced nothing still transitions and still gets judged — `NOTHING_SIMULATED`
        is a finding about the round, not a reason to leave the machine in `RUNNING`.

        The CSCV readiness is measured once here rather than once per candidate, because the
        statistic it is about is a property of the set: `PBOCalculator` ranks each configuration's
        out-of-sample half against the others', so "is it computable" is a question about this
        round's candidates together. What the measurement is *for* is the reason each candidate's
        evidence can name — `PNL_TOO_SHORT_FOR_CSCV` rather than a bare "PBO not computable". It
        does not compute the figure; see `core.runtime.overfitting` and RQ-3.
        """
        self._transition("ANALYZING")
        pairs = self._packets()
        self._cscv = cscv_readiness([packet for _, packet in pairs])
        reports: list[CandidateReport] = []
        for child, packet in pairs:
            report = self._assess(child, packet)
            self._judged.add(packet.child_id)
            if report is None:
                continue
            reports.append(report)
            self._reports[report.candidate_id] = report
        ordered = _order_candidates(reports)
        # The chain the round is judged on is the *best* candidate's, not the last one read. The
        # judge looks for a blocking gate, and the blocking gate of whichever packet happened to be
        # iterated last is not a fact about the round.
        last_chain = self._chains.get(ordered[0].candidate_id) if ordered else None
        if not pairs:
            self._stop_for("NO_PACKETS" if pump_report.steps else "NOTHING_SIMULATED")
            self._warn(
                f"round {round_index + 1} produced no evidence packet after"
                f" {pump_report.steps} queue step(s), stopping because {pump_report.stopped_because}"
            )
        action, reasons, journal_id = self._judge_round(
            round_index=round_index, gates=last_chain, reports=reports
        )
        grade = _best_grade(reports)
        outcome = RoundOutcome(
            round_index=round_index,
            round_ordinal=int(receipt.round_ordinal),
            dimension=variants.dimension.value,
            expression=self._expression,
            variants=len(variants.variants),
            sweep_written=bool(receipt.written),
            submitted=len(configs),
            packets=len(pairs),
            candidates=tuple(ordered),
            verdicts={report.candidate_id: _verdict_of(report) for report in ordered},
            action=action,
            action_reasons=reasons,
            journal_id=journal_id,
            best_grade=grade,
            pump=pump_report.to_dict(),
        )
        self._emit("ROUND", outcome.to_dict())
        return outcome

    # -- the run ---------------------------------------------------------------

    def _improving(self) -> bool:
        """Whether the last round beat the one before it by more than `improvement_epsilon`.

        Compared on `LadderReport.clears_at` — the repository's own answer to "how far up did this
        get" — and not on a Sharpe. A second notion of progress invented here would be a threshold,
        and the one threshold this layer is not allowed to invent is the one that decides whether to
        keep spending trials.

        A `None` grade is not a zero. "Cleared no grade it could measure" and "cleared grade 0.0" are
        different facts, and a round that measured nothing is not evidence of decline: it returns
        `True`, so the loop's other bounds — rounds, deadline, budget, the judge — end the run
        instead of a comparison against an absence.
        """
        recent = [item for item in self._rounds if item.best_grade is not None]
        if len(recent) < max(2, int(self.limits.require_improvement_after)):
            return True
        if self._rounds[-1].best_grade is None:
            return True
        return (recent[-1].best_grade or 0.0) - (recent[-2].best_grade or 0.0) > float(
            self.limits.improvement_epsilon
        )

    def _narrow_fields(self) -> None:
        """``RUN_FIELD_FUNNEL`` against the pinned snapshot: B6's seven stages, inside `SCOUTING`.

        This is what the state means. `SCOUTING` is *"the fields are being chosen"*, and until this
        call existed a production run entered it and chose nothing — `fld_funnel_run` stayed empty in
        every real run while B6's most complete subsystem sat behind a registered handler nothing
        enqueued.

        It runs here rather than before the freeze because `config_from_prereg` refuses a `DRAFT`
        row: the funnel's stage bounds are read out of the frozen preregistration, so narrowing
        earlier would mean narrowing against thresholds nobody had declared yet.

        The verdict is **recorded, not enforced.** The proposal was already composed from the whole
        pin and folded into the frozen `config_hash`; substituting a different field here would mean
        simulating something the declaration never named. So a field the funnel dropped becomes a
        warning that names it and the shortlist it is missing from, which is the honest form of the
        finding and the one a human can act on.
        """
        if self.discovery is None or not getattr(self.discovery, "pinned", False):
            return
        if self._is_cancelled():
            return
        narrowed = narrow(
            self.runtime,
            self.discovery,
            intake=self.intake,
            request=self.request,
            deadline_seconds=max(60.0, self._seconds_left()),
            cancelled=self.cancelled,
            on_event=self.on_event,
        )
        self.discovery = narrowed
        self._emit("RUNTIME_FIELDS_NARROWED", narrowed.to_dict())
        if narrowed.reason:
            self._warn(
                f"B6's funnel produced no shortlist ({narrowed.reason}): {narrowed.detail}."
                " The run continues on the pinned snapshot, and no field was screened"
            )
            return
        declared = tuple(str(name) for name in self.request.allowed_fields)
        dropped = tuple(name for name in declared if name not in narrowed.shortlist)
        if dropped:
            self._warn(
                "the frozen expression names "
                + ", ".join(dropped)
                + f", which B6's funnel run {narrowed.funnel_run_id} did not shortlist out of"
                f" {len(narrowed.shortlist)} field(s); the declaration is what runs, so this is"
                " recorded rather than substituted"
            )

    def run(self) -> RunResult:
        """One hypothesis to one of six terminal states, in at most `max_rounds` rounds.

        A `for` over `range(max_rounds)`, so termination is a property of the loop's shape rather
        than of every `break` inside it being correct. Four further bounds narrow it: the run
        deadline, the family budget, the judge's action, and the diminishing-return check.
        """
        self._emit("RUN_START", {**self.limits.to_dict(), "author": self.intake.author})
        if not self.intake.frozen:
            self._warn(
                "the preregistration is not frozen, so nothing here may start a round;"
                " freezing needs a named human author (I4)"
            )
            self._blocked = "the preregistration was never frozen"
            self._stop_for("STARTUP_UNHEALTHY")
            return self._terminal()
        if not self._preflight():
            return self._terminal()

        self._walk(("SCOUTING",))
        self._narrow_fields()
        if not self._expression:
            self._expression = str(self.intake.base_config.expression)
        self._walk(("PLAN_READY", "TEMPLATE_REVIEW"))

        for round_index in range(int(self.limits.max_rounds)):
            outcome = self._round(round_index)
            if outcome is None:
                break
            self._rounds.append(outcome)
            if outcome.action in TERMINAL_ACTIONS:
                self._stop_for(f"JUDGE_{outcome.action}")
                break
            if not self._improving():
                self._stop_for("NO_DIMINISHING_RETURN")
                self._warn(
                    "the last round did not improve on the one before it by more than"
                    f" {self.limits.improvement_epsilon}, so the run stops rather than spending"
                    " another round's trials on a flat ladder"
                )
                break
            if self._is_cancelled():
                self._stop_for("CANCELLED")
                break
        else:
            self._stop_for("MAX_ROUNDS")
        return self._terminal()

    def _accounting(self) -> TrialAccounting:
        """Trials split local from remote, read from the two ledgers that recorded them.

        The split is `classify_path`'s, not this module's: I8 makes `simulation_path` mandatory
        precisely so a local screen and a platform simulation are never added together, and an
        `unclassified` path is carried as its own number rather than folded into either side. Guessing
        which one it belonged to is how a local screen ends up counted as evidence.

        ``exhausted`` is `BudgetState.exhausted` and never a local comparison. `RunResult` refuses a
        `BUDGET_EXHAUSTED` that B5 did not report, so a count derived here could not produce that
        state even if it disagreed.
        """
        state = self._budget_state()
        ledger = self.attempts if self.attempts is not None else getattr(self.runtime, "attempts", None)
        remote = local = unclassified = 0
        if ledger is not None:
            try:
                for path, count in ledger.by_path(self.intake.family_id).items():
                    kind = classify_path(path)
                    if kind == "remote":
                        remote += int(count)
                    elif kind == "local":
                        local += int(count)
                    else:
                        unclassified += int(count)
            except Exception as failure:  # pragma: no cover - a store read, reported not swallowed
                self._warn(f"the attempt ledger could not be split by path: {failure}")
        return TrialAccounting(
            remote=remote,
            local=local,
            unattributed=unclassified,
            budget_total=None if state is None else int(state.allocated),
            budget_remaining=None if state is None else int(state.remaining),
            exhausted=bool(state is not None and state.exhausted),
        )

    def _terminal(self) -> RunResult:
        """One of the six states, chosen by a fixed precedence and given a reason that names a fact.

        The precedence is not a ranking of good news. `SYSTEM_BLOCKED` outranks everything because a
        run that could not read its own evidence has no findings to report; `QUALIFIED_RESULT`
        outranks `BUDGET_EXHAUSTED` because a candidate that cleared every gate is the answer even if
        the budget then ran out; and `HUMAN_DECISION_REQUIRED` outranks `BEST_AVAILABLE_RESULT`
        because a pending human step is not a result.

        There is no seventh state and no "perfect". `RunResult.__post_init__` refuses anything
        outside the six, refuses a `QUALIFIED_RESULT` whose candidate names no human step, and
        refuses a `BUDGET_EXHAUSTED` that B5 did not report.
        """
        accounting = self._accounting()
        ordered = _order_candidates(self._reports.values())
        state, reason = self._verdict(accounting, ordered)
        report = getattr(self.runtime, "report", None)
        result = RunResult(
            state=state,
            reason=reason,
            hypothesis_id=self.intake.hypothesis_id,
            hypothesis_version_id=self.intake.hypothesis_version_id,
            program_id=self.intake.program_id,
            preregistration_id=self.intake.preregistration_id,
            family_id=self.intake.family_id,
            author=self.intake.author,
            rounds_run=len(self._rounds),
            max_rounds=int(self.limits.max_rounds),
            stop_reasons=tuple(self._stop),
            candidates=tuple(ordered),
            trials=accounting,
            waiting=self._waiting,
            startup=self.startup.to_dict() if hasattr(self.startup, "to_dict") else {},
            unhandled_job_kinds=tuple(getattr(report, "unhandled", ()) or ()),
            open_human_items=OPEN_HUMAN_ITEMS,
            events=tuple(self._events),
            warnings=tuple(self._warnings) + tuple(self.intake.warnings),
        )
        self._emit("RUN_END", {"state": state, "stop_reasons": list(self._stop)})
        return result

    def _verdict(
        self, accounting: TrialAccounting, ordered: Sequence[CandidateReport]
    ) -> tuple[str, str]:
        """The state and the sentence, in one place so the two cannot disagree.

        Each branch also pauses the hypothesis where a human has to look at it. `PAUSED` stores
        `previous_active_state`, so `resume_hypothesis` has somewhere to go — which is what makes
        "stopped for a human" different from "abandoned".

        `SYSTEM_BLOCKED` is reachable from two places, first and last. First for the three startup
        conditions, which outrank every finding. Last for a pipeline that stopped short *and*
        produced nothing — see `_unfinished`, and the comment on that branch for why it cannot move
        up. There is no third: a mid-run fault that still yielded a rankable candidate is reported as
        the candidate, with the fault in `warnings` and the pump counters in the round's event.
        """
        blocking = {"STARTUP_UNHEALTHY", "NO_PLATFORM_BOUNDARY", "DETERMINISM_VIOLATION"}
        if self._blocked or blocking.intersection(self._stop):
            self._pause("the run stopped on a system condition, not on a finding")
            return SYSTEM_BLOCKED, self._blocked or (
                "the run stopped on a system condition: " + ", ".join(sorted(blocking & set(self._stop)))
            )
        qualified = [item for item in ordered if item.qualified]
        if qualified:
            self._pause("a candidate cleared every gate and awaits a human decision")
            return QUALIFIED_RESULT, (
                f"{len(qualified)} candidate(s) cleared every gate that was evaluated over"
                f" {len(self._rounds)} round(s); APPROVE_FINAL_SUBMISSION is human-only and inert by"
                " design, so nothing was submitted"
            )
        if accounting.exhausted:
            self._pause("the family trial budget is exhausted")
            return BUDGET_EXHAUSTED, (
                f"B5 reports the family budget exhausted after {accounting.counted} recorded trial(s)"
                f" ({accounting.remote} remote, {accounting.local} local);"
                " REAUTHORISE_FAMILY_BUDGET requires a named human"
            )
        human = {"JUDGE_CONFIRM", "JUDGE_PAUSE", "JUDGE_KILL", "REAUTHORISATION_REQUIRED", "CANCELLED"}
        pending = human.intersection(self._stop)
        awaiting = [item for item in ordered if item.awaiting]
        if pending or awaiting:
            self._pause("a decision this run may not make is outstanding")
            detail = ", ".join(sorted(pending)) if pending else f"{len(awaiting)} unresolved candidate(s)"
            return HUMAN_DECISION_REQUIRED, (
                f"the run stopped for a decision it may not make ({detail});"
                " the hypothesis is PAUSED and resume_hypothesis can continue it"
            )
        if ordered:
            return BEST_AVAILABLE_RESULT, (
                f"{len(ordered)} candidate(s) were evaluated over {len(self._rounds)} round(s) and"
                f" none cleared every gate; the best is {ordered[0].candidate_id}, blocked at"
                f" {ordered[0].blocked_at or 'no gate'}"
            )
        # The second `SYSTEM_BLOCKED`, and deliberately *here* rather than in `blocking` above.
        # `blocking` holds three startup conditions, which outrank everything because a run that
        # never had a platform has no findings at all. A queue truncated mid-round is different: if
        # it produced a candidate first, the bound did its job and the candidate is the answer, so
        # promoting on the bound alone would relabel a good run. Only an *empty* shortlist makes the
        # truncation the whole story, and an empty shortlist is exactly what this branch is.
        unfinished = self._unfinished()
        if unfinished:
            self._pause("the run stopped on a system condition, not on a finding")
            return SYSTEM_BLOCKED, (
                f"{len(self._rounds)} round(s) produced no candidate because the pipeline did not"
                f" finish: {unfinished}. Nothing was measured, so there is no evidence for the"
                " research to be inconclusive about; the hypothesis is PAUSED and this is one of"
                " the two that is fixed by looking at the system"
                f" ({', '.join(self._stop) or 'no stop reason recorded'})"
            )
        return INCONCLUSIVE, (
            f"{len(self._rounds)} round(s) produced no candidate this run could evaluate"
            f" ({', '.join(self._stop) or 'no stop reason recorded'})"
        )


# =============================================================================
# Ordering and the front door.
# =============================================================================


def _verdict_of(report: CandidateReport) -> str:
    """The one-word summary of a report, from its own gate rows and nothing else."""
    if report.qualified:
        return "PASS"
    if report.failed_gates:
        return "FAIL"
    return NOT_EVALUATED_LABEL


def _best_grade(reports: Sequence[CandidateReport]) -> float | None:
    """The highest ladder grade any of these candidates cleared, or `None` if none measured one.

    `None` rather than `0.0`, because `_g4` turns an unmeasurable ladder into a `NOT_EVALUATED`
    rather than a `FAIL`, and a zero here would tell the diminishing-return check that a round which
    measured nothing performed worse than one that cleared grade zero.
    """
    grades = [
        float(item.ladder_clears_at)
        for item in reports
        if item.ladder_clears_at not in (None, "")
        and str(item.ladder_clears_at).replace(".", "", 1).isdigit()
    ]
    return max(grades) if grades else None


def _order_candidates(reports: Any) -> tuple[CandidateReport, ...]:
    """Qualified first, then by ladder grade descending, then by id.

    `RunResult.best` returns `candidates[0]` and explicitly does not re-rank, so this is the run's
    one ranking. The third key is the candidate id, which is deterministic: two candidates with the
    same grade must come back in the same order on a replay, or the "best" candidate changes between
    two runs over identical evidence (I6).

    A `None` grade sorts last and is not treated as a zero, for `_best_grade`'s reason.
    """

    def key(item: CandidateReport) -> tuple[int, float, str]:
        grade = _best_grade((item,))
        return (0 if item.qualified else 1, -(grade if grade is not None else -1.0), item.candidate_id)

    return tuple(sorted(reports, key=key))


def _bounds_from(request: ResearchInput, limits: RunLimits) -> RunLimits:
    """The caller's limits, clamped down by the declaration and never up.

    A caller asking for twenty rounds against a preregistered three gets three. The clamp is one
    directional `min` per field rather than a merge, because the other direction is the whole risk:
    a run that could widen its own declared bounds would make the declaration a suggestion, and the
    declaration is the only reason the trial count means anything.
    """
    return RunLimits(
        max_rounds=min(int(limits.max_rounds), int(request.max_rounds)),
        max_variants=min(int(limits.max_variants), int(request.max_variants)),
        max_steps_per_round=int(limits.max_steps_per_round),
        round_deadline_seconds=float(limits.round_deadline_seconds),
        run_deadline_seconds=float(limits.run_deadline_seconds),
        improvement_epsilon=float(limits.improvement_epsilon),
        require_improvement_after=int(limits.require_improvement_after),
    )


def _with_proposal(request: ResearchInput, proposal: Proposal) -> tuple[ResearchInput, tuple[str, ...]]:
    """The request as the proposal makes it, resolved *before* anything is frozen.

    This is why a proposer is consulted here and not inside the round loop. `admit` builds the base
    `SimulationConfig` from `request.expression` and freezes the preregistration around that
    `config_hash`; an expression injected after the freeze would mean every simulation ran something
    the frozen declaration never named, and the whole preregistration would be decoration.

    A proposal's ``dimension`` reorders the declared grid so its axis is swept first. It cannot
    *add* one: a dimension with no declared values cannot be enumerated, and accepting it here would
    record an authorisation for a search nobody could have run.
    """
    notes: list[str] = []
    grid = dict(request.sweep_grid or {})
    wanted = str(proposal.dimension or "").strip()
    if wanted:
        try:
            name = sweepable(wanted).value
        except (SweepError, ValueError) as failure:
            name = ""
            notes.append(f"the proposal asks for a round over {wanted!r}, which no round may sweep: {failure}")
        if name and name in grid:
            grid = {name: grid[name], **{k: v for k, v in grid.items() if k != name}}
        elif name:
            notes.append(
                f"the proposal asks for a round over {name!r}, which the declared grid does not"
                " name; the declaration decides what may be swept, so the request is recorded and"
                " the grid is left as declared"
            )
    fields = tuple(dict.fromkeys(tuple(request.allowed_fields) + tuple(proposal.fields_used)))
    return (
        replace(request, expression=proposal.expression, sweep_grid=grid, allowed_fields=fields),
        tuple(notes),
    )


def region_defaults(request: ResearchInput) -> tuple[ResearchInput, tuple[str, ...]]:
    """Fill the two settings the repository states a default for, and only those two.

    Public because `__main__`'s ``--dry-run`` needs the same derivation. A dry run calls `admit`
    directly to show the declaration a real run would freeze, and while this function was private to
    `run` the two disagreed: a real run given ``--region USA`` and no universe froze
    ``TOP3000``, and the dry run that was supposed to preview it refused for a blank universe. A
    preview that rejects input the real command accepts is worse than no preview.

    `admit` refuses a blank ``region`` *or* ``universe`` because "neither has a repository-stated
    default to fall back on". That is right about one of them. `core/region_config.py` publishes
    `REGION_DEFAULT_UNIVERSE` and `REGION_DEFAULT_NEUTRALIZATION` — six regions each, with the
    platform's own names — so a universe is derivable from a region with a citation, while a region
    is derivable from nothing and stays the one setting a human must state.

    Filling it *here* rather than inside `admit` keeps the derivation visible: the value lands in the
    request before the freeze, so the frozen row records the universe that actually ran and the note
    records where the value came from.
    """
    from ..region_config import get_default_neutralization, get_default_universe

    notes: list[str] = []
    changes: dict[str, Any] = {}
    region = str(request.region or "").strip().upper()
    if region and not str(request.universe or "").strip():
        derived = get_default_universe(region)
        changes["universe"] = derived
        notes.append(
            f"no universe was declared, so {region}'s documented default {derived} was used"
            " (core/region_config.py REGION_DEFAULT_UNIVERSE); the frozen row records the derived"
            " value, not a blank"
        )
    if region and not str(request.neutralization or "").strip():
        derived = get_default_neutralization(region)
        changes["neutralization"] = derived
        notes.append(
            f"no neutralization was declared, so {region}'s documented default {derived} was used"
            " (core/region_config.py REGION_DEFAULT_NEUTRALIZATION)"
        )
    if region and region != request.region:
        changes["region"] = region
    if not changes:
        return request, ()
    return replace(request, **changes), tuple(notes)


def _with_datasets(request: ResearchInput, found: Discovery) -> tuple[ResearchInput, tuple[str, ...]]:
    """``allowed_datasets`` from the fields the expression actually names, read off the pin.

    Intake warns when this tuple is empty — *"the preregistration bounds the search to nothing
    nameable"* — and until the catalogue was pinned there was no non-manual way to fill it, because
    nothing in the runtime had ever read a dataset name off a real platform field.

    The narrow source is deliberate. `Discovery.datasets()` would give every dataset in the snapshot,
    which is a bound in name only; resolving the *proposal's own* field ids to their datasets gives
    the set the frozen expression can be checked against. A declared value is never overwritten: the
    human's declaration outranks anything derived from a snapshot.
    """
    if request.datasets:
        return request, ()
    wanted = {str(name) for name in request.allowed_fields}
    if not wanted:
        return request, ()
    seen: dict[str, None] = {}
    for record in found.fields:
        if str(getattr(record, "field_id", "")) in wanted:
            name = str(getattr(record, "dataset", "") or "")
            if name:
                seen.setdefault(name, None)
    if not seen:
        return request, ()
    return (
        replace(request, datasets=tuple(seen)),
        (
            "allowed_datasets was empty and is now "
            + ", ".join(seen)
            + f", read off snapshot {found.snapshot_id} for the fields the expression names",
        ),
    )


def _proposal_request(request: ResearchInput) -> ProposalRequest:
    """The one proposal request a run makes, before anything is frozen.

    ``round_index=0`` is a constant here and there is no parameter to make it anything else. The
    proposal happens once, ahead of `admit`, because the expression it produces is one of the fields
    the preregistration freezes; a proposer called again at round 2 would name an expression the
    frozen declaration does not contain, and simulating that is the search-after-the-fact this whole
    layer is arranged to prevent. It is the same rule `_round`'s `GRID_EXHAUSTED` stop applies to
    dimensions, one field over: more search means a new declaration and a named human's signature.

    ``prior_expressions`` and ``prior_failures`` are therefore left empty, and that is a statement
    rather than an omission — `ProposalRequest` documents both, and `proposer.py` reads both, for the
    caller that legitimately proposes twice: a continuation built on
    `PreregistrationStore.fork`, which supersedes the frozen record with a new family and takes a
    human's authorisation to do it. That surface does not exist yet; until it does, a populated
    ``prior_expressions`` would mean this function had started one round of search inside a
    declaration that was already closed.
    """
    return ProposalRequest(
        hypothesis_text=request.hypothesis_text,
        round_index=0,
        region=str(request.region),
        universe=str(request.universe),
        delay=int(request.delay),
        allowed_fields=tuple(request.allowed_fields),
        allowed_operators=tuple(request.allowed_operators),
        allowed_datasets=tuple(request.datasets),
        declared_dimensions=tuple(dict(request.sweep_grid or {})),
        economic_rationale=request.economic_rationale,
    )


def _blocked_result(request: ResearchInput, found: Discovery) -> RunResult:
    """A run that could not get real field names, reported as the boundary it could not cross.

    Two outcomes, and the difference matters to whoever reads it. `NO_PLATFORM_BOUNDARY`, `NO_QUEUE`
    and `NOT_ENQUEUABLE` are `SYSTEM_BLOCKED`: something about this process is wrong and fixing it is
    a configuration change. An empty or failed snapshot is `INCONCLUSIVE`: the wiring worked and the
    platform had nothing to give, which is a research outcome rather than a defect.
    """
    blocked = found.reason in ("NO_PLATFORM_BOUNDARY", "NO_QUEUE", "NOT_ENQUEUABLE")
    stop = "NO_PLATFORM_BOUNDARY" if blocked else "NO_PROPOSAL"
    return RunResult(
        state=SYSTEM_BLOCKED if blocked else INCONCLUSIVE,
        reason=(
            "no expression was supplied and the field catalogue could not be pinned"
            f" ({found.reason or 'UNKNOWN'}): {found.detail or 'no detail recorded'}."
            " Composing an expression from field names nobody fetched would produce a simulation"
            " that fails at the platform for a reason no gate here can explain"
        ),
        author=request.author,
        stop_reasons=(stop,),
        warnings=(found.detail,) if found.detail else (),
        open_human_items=OPEN_HUMAN_ITEMS,
    )


def run(
    request: ResearchInput,
    *,
    runtime: Any,
    startup: Any = None,
    limits: RunLimits | None = None,
    proposer: Proposer | None = None,
    discover: bool = True,
    discovery: Discovery | None = None,
    chain_factory: Callable[[], Any] | None = None,
    seat_models: Mapping[str, str] | None = None,
    disable_seats: Mapping[str, str] | None = None,
    skeptic_envelope: Any = None,
    caller_metrics: Mapping[str, Any] | None = None,
    attempts: Any = None,
    on_event: Callable[[str, Mapping[str, Any]], None] | None = None,
    cancelled: Callable[[], bool] | None = None,
    freeze: bool = True,
    monotonic: Callable[[], float] = time.monotonic,
    clock: Callable[[], str] = _utc_now,
) -> RunResult:
    """One research input to one terminal state. The single orchestration path.

    The CLI, the GUI's START control and the integration test all call *this* function, so there is
    one place where a round is authorised and one place where a verdict is reached. Two entry points
    that each drove the machine would be two answers to "what does this system do".

    Order matters and is fixed here, by the stores rather than by preference:

    1. **Defaults.** The universe and neutralization a region documents are filled in, so the frozen
       row records what ran.
    2. **The catalogue.** `pin_catalogue` needs a session and *no* preregistration, which is the only
       reason a proposer can be handed real platform field names instead of guessing them.
    3. **The proposal.** Composed from the pin, then folded into the request.
    4. **The declaration.** `admit` builds the base `SimulationConfig` from `request.expression` and
       freezes the preregistration around that `config_hash`, so consulting a proposer any later
       would simulate something the frozen declaration never named.
    5. **The funnel**, from inside `SCOUTING` — `config_from_prereg` refuses a `DRAFT` row, so B6's
       stages cannot run until step 4 has happened.

    ``discover=False`` skips step 2, which is what a caller with its own expression and no session
    wants; an already-pinned `Discovery` can be passed in instead, and then no second sweep is spent.

    `IntakeRefused` is allowed to propagate. A malformed research input is not a run that reached a
    terminal state — there is no hypothesis, no family and no budget to report against — and
    manufacturing one of the six states for it would put a reason in the record for work nobody did.
    """
    notes: list[str] = []
    if not str(request.region or "").strip():
        # Refused here rather than three queue attempts later. Without a region B6's `scope_for`
        # cannot build a scope, so `REFRESH_CATALOGUE_SNAPSHOT` dead-lettered with `ScopeRequired`
        # and the run reported `INCONCLUSIVE` — a research verdict for a missing declaration, after
        # spending two retries discovering something knowable before any work started.
        raise IntakeRefused(
            "a region is the one setting this repository states no default for, and the settings"
            " that do have defaults are published per region: `core/region_config.py` maps"
            " USA/GLB/EUR/ASI/CHN/JPN to a universe and a neutralisation, and the IS ladder's"
            " thresholds are read per region and delay. Name one and the universe follows"
        )
    request, filled = region_defaults(request)
    notes.extend(filled)

    #: An injected proposer is always consulted, which is the contract this function has had since
    #: it was written and the one the integration test relies on. One is *built* only when the run
    #: genuinely cannot start without it — no caller-supplied proposer and no expression — so a
    #: caller that passed its own expression never spends a catalogue sweep on a proposal it did not
    #: ask for.
    injected = proposer is not None
    need_fields = not injected and not str(request.expression or "").strip()

    found = discovery if discovery is not None else Discovery()
    if discover and not found.pinned and (need_fields or not request.datasets):
        found = pin_catalogue(runtime, request, cancelled=cancelled, on_event=on_event)
        if found.reason:
            notes.append(f"the field catalogue was not pinned ({found.reason}): {found.detail}")
    if need_fields and not found.pinned:
        return _blocked_result(request, found)

    if need_fields:
        proposer = proposer_for(found.fields, chain_factory=chain_factory)
    if proposer is not None and (injected or need_fields):
        proposal = proposer(_proposal_request(request))
        if proposal is None:
            return RunResult(
                state=INCONCLUSIVE,
                reason=(
                    "the proposer had no expression for this hypothesis, so no declaration was"
                    " frozen and no trial was spent; NO_PROPOSAL is the honest outcome rather than a"
                    " placeholder expression"
                ),
                author=request.author,
                stop_reasons=("NO_PROPOSAL",),
                open_human_items=OPEN_HUMAN_ITEMS,
            )
        request, proposal_notes = _with_proposal(request, proposal)
        notes.extend(proposal_notes)

    if found.pinned:
        request, dataset_notes = _with_datasets(request, found)
        notes.extend(dataset_notes)

    intake = admit(runtime, request, freeze=freeze, on_event=on_event)
    controller = Controller(
        runtime=runtime,
        intake=intake,
        request=request,
        limits=_bounds_from(request, limits or RunLimits()),
        startup=startup,
        chain_factory=chain_factory,
        seat_models=dict(seat_models or {}),
        disable_seats=dict(disable_seats or {}),
        skeptic_envelope=skeptic_envelope,
        caller_metrics=dict(caller_metrics or {}),
        attempts=attempts,
        discovery=found if found.pinned else None,
        on_event=on_event,
        cancelled=cancelled,
        monotonic=monotonic,
        clock=clock,
    )
    for note in notes:
        controller._warn(note)
    return controller.run()


__all__ = [
    "JOURNAL_ACTION_FOR",
    "OPEN_HUMAN_ITEMS",
    "RAMP",
    "RESEARCH_CYCLE",
    "STOP_REASONS",
    "TERMINAL_ACTIONS",
    "TRIAL_ACTION_FOR",
    "Controller",
    "ControllerRefused",
    "Proposal",
    "ProposalRequest",
    "Proposer",
    "RoundOutcome",
    "RunLimits",
    "packet_from_row",
    "region_defaults",
    "run",
]
