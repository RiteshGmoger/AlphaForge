"""The terminal report: six ways a run can end, and no seventh.

A run ends in exactly one of :data:`TERMINAL_STATES`. The list is closed because the failure
this module exists to prevent is a run that ends in *neither* success nor failure — a function
that returns `None` after the queue went quiet, and a caller that reads the absence as "fine".
`RunResult.__post_init__` refuses a state outside the six, so there is no way to construct the
seventh by accident.

Three words are deliberately absent from the vocabulary, and each was a real temptation:

* **"perfect"** and **"optimal"**, because nothing measured here supports either. The strongest
  thing a run can report is :data:`QUALIFIED_RESULT` — every gate the repository implements
  returned `PASS` for one candidate — and that is a statement about five gates and a nine-rung
  ladder, not about the alpha.
* **"approved"**, because approval is a human act (I4) and `APPROVE_FINAL_SUBMISSION` is inert
  by design. A qualified candidate is *awaiting* a human, which is what
  :data:`HUMAN_DECISION_REQUIRED` and `CandidateReport.awaiting` say.
* **"success"**, because :data:`BUDGET_EXHAUSTED` and :data:`INCONCLUSIVE` are ordinary, correct
  outcomes of a bounded search and a boolean would file them next to a crash.

Two absences are kept apart everywhere in this module, because collapsing them is how a
research system starts lying: a gate that returned `FAIL` measured something and rejected it; a
gate that returned `NOT_EVALUATED` measured nothing. `GateVerdict` deliberately excludes the
second (it is a separate `NotEvaluated` object, and `bool()` on one raises), and
:func:`verdict_label` preserves the distinction as a string rather than reducing to a flag.

I8 is structural here, not advisory: :class:`TrialAccounting` has no single `used` field. It
carries `remote` and `local` separately and refuses a total that does not add up, because local
BrainLabs evidence may never promote and a merged count is exactly the number that hides it.

Pure: no clock, no store, no network, no provider, no randomness, no model. Every figure is
handed in by the controller, which read it from the part that owns it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

__all__ = [
    "BEST_AVAILABLE_RESULT",
    "BUDGET_EXHAUSTED",
    "HUMAN_DECISION_REQUIRED",
    "INCONCLUSIVE",
    "NOT_EVALUATED_LABEL",
    "QUALIFIED_RESULT",
    "SYSTEM_BLOCKED",
    "TERMINAL_STATES",
    "CandidateReport",
    "GateOutcome",
    "ResultContractViolation",
    "RunResult",
    "SeatReport",
    "TrialAccounting",
    "Waiting",
    "verdict_label",
]

#: One candidate cleared every gate this repository implements and the IS ladder, and is now
#: waiting for a human. Not "approved" and not "perfect": five gates and nine rungs.
QUALIFIED_RESULT = "QUALIFIED_RESULT"

#: Nothing cleared everything, and the run is reporting the best *measured* candidate anyway,
#: with the gate that stopped it named. Distinct from `INCONCLUSIVE` because a ranked shortlist
#: and an empty one are answers to different questions.
BEST_AVAILABLE_RESULT = "BEST_AVAILABLE_RESULT"

#: The run completed and produced nothing rankable — every candidate's deciding metric came
#: back `NOT_EVALUATED`. This is the state that a fabricated default would have hidden.
INCONCLUSIVE = "INCONCLUSIVE"

#: B5 refused further trials. `BudgetGate.state(family_id).exhausted`, not a local counter.
BUDGET_EXHAUSTED = "BUDGET_EXHAUSTED"

#: The next step is a command only a human may issue — submission approval, a budget
#: re-authorisation, or a preregistration fork. The run stops *at* the boundary, holding
#: everything needed to decide, and does not step over it.
HUMAN_DECISION_REQUIRED = "HUMAN_DECISION_REQUIRED"

#: The run could not proceed for a reason that is not about the research: startup refused, no
#: platform boundary, a handler-less job kind, an unreadable store. Kept separate from
#: `INCONCLUSIVE` because only one of the two is fixed by looking at the system.
SYSTEM_BLOCKED = "SYSTEM_BLOCKED"

#: The six, in the order a reader should think about them: cleared, partial, empty, stopped,
#: handed over, broken.
TERMINAL_STATES: tuple[str, ...] = (
    QUALIFIED_RESULT,
    BEST_AVAILABLE_RESULT,
    INCONCLUSIVE,
    BUDGET_EXHAUSTED,
    HUMAN_DECISION_REQUIRED,
    SYSTEM_BLOCKED,
)

#: How an unmeasured gate is spelled in a report. The same string B8's read models use, so a
#: screen and a CLI say the same word for the same absence.
NOT_EVALUATED_LABEL = "NOT_EVALUATED"


class ResultContractViolation(ValueError):
    """A report that would misstate what happened. Raised at construction, never returned."""


def verdict_label(verdict: Any) -> str:
    """Render a gate verdict as a string without flattening `NOT_EVALUATED` into a failure.

    `GateVerdict` is a `(str, Enum)`, so `str()` on it yields ``'GateVerdict.PASS'`` — the
    qualified name, which is not what a report should carry. A `NotEvaluated` is not an enum
    member at all and has no `.value`. Both cases are handled by name here rather than at four
    call sites, because the interesting bug is the one where an unmeasured gate renders as
    something orderable and a shortlist silently sorts it above a real `FAIL`.
    """
    value = getattr(verdict, "value", None)
    if isinstance(value, str):
        return value
    if verdict is None:
        return NOT_EVALUATED_LABEL
    name = type(verdict).__name__
    if name == "NotEvaluated" or "NotEvaluated" in {base.__name__ for base in type(verdict).__mro__}:
        return NOT_EVALUATED_LABEL
    return str(verdict)


@dataclass(frozen=True, slots=True)
class GateOutcome:
    """One gate's answer, flattened for a report and not reduced.

    ``reason_code`` and ``citation`` are separate fields because a rejection a researcher can
    act on needs both: the code says which rule, the citation says where the rule is written.
    B8's gate reasons already carry the citation inline in their text; the controller splits
    them where it can and leaves ``citation`` empty rather than inventing one where it cannot.

    ``prerequisite`` is set only for `NOT_EVALUATED` and names the input that was missing — the
    single most useful field in the whole report, because it turns "we could not tell" into
    "supply `metrics.sharpe`".
    """

    gate: str
    verdict: str
    reasons: tuple[str, ...] = ()
    reason_code: str = ""
    citation: str = ""
    prerequisite: str | None = None
    trial_count: int | None = None

    def __post_init__(self) -> None:
        if not str(self.gate).strip():
            raise ResultContractViolation("a gate outcome must name its gate")
        if self.verdict == NOT_EVALUATED_LABEL and self.prerequisite is None and not self.reasons:
            raise ResultContractViolation(
                f"{self.gate} is NOT_EVALUATED with neither a prerequisite nor a reason;"
                " an unexplained absence reads as an oversight rather than a measurement gap"
            )
        if self.verdict != NOT_EVALUATED_LABEL and self.prerequisite is not None:
            raise ResultContractViolation(
                f"{self.gate} carries a prerequisite but was evaluated;"
                " a prerequisite names what was missing and nothing was"
            )

    @property
    def evaluated(self) -> bool:
        return self.verdict != NOT_EVALUATED_LABEL

    def to_dict(self) -> dict[str, Any]:
        return {
            "gate": self.gate,
            "verdict": self.verdict,
            "reasons": list(self.reasons),
            "reason_code": self.reason_code,
            "citation": self.citation,
            "prerequisite": self.prerequisite,
            "trial_count": self.trial_count,
        }


@dataclass(frozen=True, slots=True)
class SeatReport:
    """One council seat's row, carrying whether it was allowed to name a model.

    ``binding`` and ``model`` are both here so I1 is checkable from the report alone: a binding
    seat with a model named is a violation, and `__post_init__` refuses to render one. Reading
    it off the report matters because the report is what a human sees, and an invariant nobody
    can check from the artifact is an invariant enforced only where the tests look.
    """

    seat: str
    status: str
    verdict: str | None = None
    binding: bool = False
    model: str | None = None
    reason: str | None = None
    findings: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.binding and self.model:
            raise ResultContractViolation(
                f"seat {self.seat} is binding and names a model (I1)"
            )
        if self.status != "COMPLETED" and not self.reason:
            raise ResultContractViolation(
                f"seat {self.seat} did not complete and gives no reason;"
                " a silent non-completion is the thing SeatOutcome already refuses"
            )

    def to_dict(self) -> dict[str, Any]:
        return {
            "seat": self.seat,
            "status": self.status,
            "verdict": self.verdict,
            "binding": self.binding,
            "model": self.model,
            "reason": self.reason,
            "findings": list(self.findings),
        }


@dataclass(frozen=True, slots=True)
class TrialAccounting:
    """Trials spent, split by where the simulation ran, and the budget that remains.

    There is no ``used`` field and adding one would be a mistake. I8 says local BrainLabs
    evidence may never promote a candidate, so "we used 40 trials" is not a number anyone can
    act on until it is split — 40 remote is a spent budget, 40 local is a screening run that has
    not touched the platform. `__post_init__` refuses a `counted` that is not the sum, because
    the one way this type could still mislead is by carrying a total that disagrees with its
    parts.

    ``unattributed`` is B5's own refusal, surfaced. `attempt_ledger_sink` records rather than
    raises when it cannot resolve a family, so an attempt that happened on the platform and
    could not be charged is a fact this report has to carry — I3 counts every attempt including
    the ones nobody could file.
    """

    remote: int = 0
    local: int = 0
    unattributed: int = 0
    budget_total: int | None = None
    budget_remaining: int | None = None
    exhausted: bool = False

    def __post_init__(self) -> None:
        for name in ("remote", "local", "unattributed"):
            if int(getattr(self, name)) < 0:
                raise ResultContractViolation(f"{name} trials cannot be negative")
        if self.budget_total is not None and self.budget_remaining is not None:
            if self.budget_remaining > self.budget_total:
                raise ResultContractViolation(
                    "more budget remains than was ever allocated"
                )

    @property
    def counted(self) -> int:
        """Attempts B5 recorded. Deliberately a property, so it cannot be set to a third number."""
        return int(self.remote) + int(self.local)

    @property
    def promotable_trials(self) -> int:
        """The half of the search that could clear a submission gate (I8)."""
        return int(self.remote)

    def to_dict(self) -> dict[str, Any]:
        return {
            "remote": self.remote,
            "local": self.local,
            "counted": self.counted,
            "unattributed": self.unattributed,
            "promotable_trials": self.promotable_trials,
            "budget_total": self.budget_total,
            "budget_remaining": self.budget_remaining,
            "exhausted": self.exhausted,
        }


@dataclass(frozen=True, slots=True)
class Waiting:
    """What the run was waiting on when the clock ran out, and how long it actually waited.

    Measured, never announced. `elapsed_seconds` is a monotonic difference the controller took;
    nothing in this package estimates a remaining time, because the two honest answers to "how
    long will this take" are a platform-supplied `Retry-After` and "unknown", and a made-up ETA
    is worse than either.
    """

    what: str
    elapsed_seconds: float
    deadline_seconds: float | None = None
    detail: str = ""

    def __post_init__(self) -> None:
        if not str(self.what).strip():
            raise ResultContractViolation("a wait must name what it was waiting on")
        if float(self.elapsed_seconds) < 0:
            raise ResultContractViolation("elapsed time cannot be negative")

    def to_dict(self) -> dict[str, Any]:
        return {
            "what": self.what,
            "elapsed_seconds": round(float(self.elapsed_seconds), 3),
            "deadline_seconds": self.deadline_seconds,
            "detail": self.detail,
        }


@dataclass(frozen=True, slots=True)
class CandidateReport:
    """One candidate as a reader needs it: what it is, what was measured, what stopped it.

    ``expression`` and ``settings`` are both carried because a WorldQuant expression without its
    region, delay, universe and neutralisation is not reproducible, and a report a human cannot
    reproduce from is a report they have to trust instead of check.

    ``packet_hash`` is the binding identity — the same hash B7 computed, the council bound to,
    and the gate ledger cited. It is copied, never recomputed: recomputing it here would compare
    this module's hashing against itself and agree even when the packet is the wrong one.

    ``unmapped_metrics`` comes from `metrics_adapter`, and it is on the *candidate* rather than
    the run because it is a fact about this packet's columns. It is the field that answers "why
    is G1 NOT_EVALUATED" without anyone opening a database.
    """

    candidate_id: str
    expression: str = ""
    settings: Mapping[str, Any] = field(default_factory=dict)
    packet_hash: str = ""
    simulation_path: str = ""
    promotion_eligible: bool = False
    gates: tuple[GateOutcome, ...] = ()
    blocked_at: str | None = None
    ladder_clears_at: str | None = None
    ladder_first_failure: int | None = None
    weight_band: str = NOT_EVALUATED_LABEL
    sharpe_base: float | None = None
    seats: tuple[SeatReport, ...] = ()
    council_quorum: str | None = None
    council_disagreement: tuple[str, ...] = ()
    unmapped_metrics: tuple[str, ...] = ()
    not_evaluated_metrics: Mapping[str, str] = field(default_factory=dict)
    awaiting: str | None = None
    notes: tuple[str, ...] = ()
    #: §9.6's board, as the lines a person reads: each failing ladder step with B1's own remedy,
    #: then each thing the board could not read. Empty when the gate chain stopped before the
    #: platform ladder ran, which is a different fact from "no gaps" and is why `submission_gaps`
    #: is never used to decide anything — `qualified` reads the gate rows, as it always did.
    submission_gaps: tuple[str, ...] = ()
    #: §9.6's tag checklist, as ``key: instruction``. The procedure a human performs in the
    #: platform's own UI; nothing here is ticked, and ticking one needs the name of whoever did it.
    human_steps: tuple[str, ...] = ()
    #: §4.4's pre-checks over B1's six **mandatory** OS tests, all six of them, including the three
    #: no local simulation can measure. Pre-checks and not results (I8): the platform runs the
    #: battery, and a tuple that held only the measured three would read as a complete one.
    os_prechecks: tuple[str, ...] = ()
    #: The mandatory OS tests whose local pre-check would fail. Conditional by construction —
    #: `OSPreCheck.would_fail` means "if the platform measures what this run measured" — and empty
    #: both when none would fail and when none could be measured, which is why `os_prechecks`
    #: carries the reasons and this field is never read on its own.
    os_would_fail: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not str(self.candidate_id).strip():
            raise ResultContractViolation("a candidate report must name its candidate")
        # I8, asserted where the report is built rather than where it is read. B7 already
        # refuses `promotion_eligible` on a non-REMOTE_API packet; this is the same refusal one
        # layer out, so a report assembled from loose parts cannot claim it either.
        if self.promotion_eligible and self.simulation_path not in ("", "REMOTE_API"):
            raise ResultContractViolation(
                f"candidate {self.candidate_id} claims promotion eligibility from"
                f" simulation_path={self.simulation_path!r} (I8)"
            )
        seen = [outcome.gate for outcome in self.gates]
        if len(seen) != len(set(seen)):
            raise ResultContractViolation(
                f"candidate {self.candidate_id} reports the same gate twice: {seen}"
            )

    @property
    def qualified(self) -> bool:
        """Every gate reported returned `PASS`, and at least one gate was reported.

        Written as an explicit loop rather than `all(...)`: the gates tuple can hold a
        `NOT_EVALUATED` row, `all()` on the underlying verdicts would treat the absence as
        truthy-or-falsy depending on spelling, and the whole point of the third state is that it
        is neither. An empty tuple is not qualified, because a candidate nobody evaluated has
        not cleared anything.
        """
        if not self.gates:
            return False
        for outcome in self.gates:
            if outcome.verdict != "PASS":
                return False
        return True

    @property
    def unevaluated_gates(self) -> tuple[str, ...]:
        return tuple(item.gate for item in self.gates if not item.evaluated)

    @property
    def failed_gates(self) -> tuple[str, ...]:
        return tuple(item.gate for item in self.gates if item.verdict == "FAIL")

    def to_dict(self) -> dict[str, Any]:
        return {
            "candidate_id": self.candidate_id,
            "expression": self.expression,
            "settings": dict(self.settings),
            "packet_hash": self.packet_hash,
            "simulation_path": self.simulation_path,
            "promotion_eligible": self.promotion_eligible,
            "gates": [item.to_dict() for item in self.gates],
            "blocked_at": self.blocked_at,
            "ladder_clears_at": self.ladder_clears_at,
            "ladder_first_failure": self.ladder_first_failure,
            "weight_band": self.weight_band,
            "sharpe_base": self.sharpe_base,
            "seats": [item.to_dict() for item in self.seats],
            "council_quorum": self.council_quorum,
            "council_disagreement": list(self.council_disagreement),
            "unmapped_metrics": list(self.unmapped_metrics),
            "not_evaluated_metrics": dict(self.not_evaluated_metrics),
            "awaiting": self.awaiting,
            "notes": list(self.notes),
            "submission_gaps": list(self.submission_gaps),
            "human_steps": list(self.human_steps),
            "os_prechecks": list(self.os_prechecks),
            "os_would_fail": list(self.os_would_fail),
            "qualified": self.qualified,
            "failed_gates": list(self.failed_gates),
            "unevaluated_gates": list(self.unevaluated_gates),
        }


@dataclass(frozen=True, slots=True)
class RunResult:
    """What one research run produced. One of six states, and everything behind it.

    ``reason`` is required and is not the state repeated in lower case. The state says which of
    six things happened; the reason says which specific fact made it that one — "G1 is
    NOT_EVALUATED for every candidate: no yearly-stats summary row" rather than "inconclusive".

    ``open_human_items`` is carried on every result, including a `QUALIFIED_RESULT`. B6's, B7's
    and B8's human-only acceptance items are open with no assigned owner, and a green run says
    nothing about any of them; a report that dropped them when things went well would be the
    exact reading those items exist to prevent.
    """

    state: str
    reason: str
    hypothesis_id: str = ""
    hypothesis_version_id: str = ""
    program_id: str = ""
    preregistration_id: str = ""
    family_id: str = ""
    author: str = ""
    rounds_run: int = 0
    max_rounds: int | None = None
    stop_reasons: tuple[str, ...] = ()
    candidates: tuple[CandidateReport, ...] = ()
    trials: TrialAccounting = field(default_factory=TrialAccounting)
    waiting: Waiting | None = None
    startup: Mapping[str, Any] = field(default_factory=dict)
    unhandled_job_kinds: tuple[str, ...] = ()
    open_human_items: tuple[str, ...] = ()
    events: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.state not in TERMINAL_STATES:
            raise ResultContractViolation(
                f"{self.state!r} is not one of the six terminal states {TERMINAL_STATES}"
            )
        if not str(self.reason).strip():
            raise ResultContractViolation(
                f"a {self.state} needs a reason; the state alone does not say what happened"
            )
        if self.state == QUALIFIED_RESULT:
            if not any(item.qualified for item in self.candidates):
                raise ResultContractViolation(
                    "QUALIFIED_RESULT with no candidate that cleared every gate"
                )
            # A qualified candidate is not an approved one. `APPROVE_FINAL_SUBMISSION` is inert
            # by design (I4), so the report has to name the human step rather than imply it was
            # taken — this is the one place a run could read as "done" when it is not.
            if not any(item.awaiting for item in self.candidates):
                raise ResultContractViolation(
                    "a qualified candidate must name the human step it awaits (I4)"
                )
        if self.state == BEST_AVAILABLE_RESULT and not self.candidates:
            raise ResultContractViolation(
                "BEST_AVAILABLE_RESULT with no candidates; that is INCONCLUSIVE"
            )
        if self.state == BUDGET_EXHAUSTED and not self.trials.exhausted:
            raise ResultContractViolation(
                "BUDGET_EXHAUSTED without B5 reporting exhaustion;"
                " the state is read from BudgetGate.state, never from a local count"
            )
        if self.max_rounds is not None and self.rounds_run > int(self.max_rounds):
            raise ResultContractViolation(
                f"{self.rounds_run} rounds run against a preregistered max of {self.max_rounds}"
            )

    @property
    def qualified_candidates(self) -> tuple[CandidateReport, ...]:
        return tuple(item for item in self.candidates if item.qualified)

    @property
    def best(self) -> CandidateReport | None:
        """The first candidate, which the controller has already ordered. Not a re-rank.

        Ranking is a research decision made where the metrics are, and doing it again here from
        whatever fields happen to be on the report would be a second answer — reachable, and
        different, the moment one candidate's deciding metric is `NOT_EVALUATED`.
        """
        return self.candidates[0] if self.candidates else None

    @property
    def blocked(self) -> bool:
        return self.state == SYSTEM_BLOCKED

    @property
    def needs_human(self) -> bool:
        return self.state in (HUMAN_DECISION_REQUIRED, QUALIFIED_RESULT)

    def to_dict(self) -> dict[str, Any]:
        return {
            "state": self.state,
            "reason": self.reason,
            "hypothesis_id": self.hypothesis_id,
            "hypothesis_version_id": self.hypothesis_version_id,
            "program_id": self.program_id,
            "preregistration_id": self.preregistration_id,
            "family_id": self.family_id,
            "author": self.author,
            "rounds_run": self.rounds_run,
            "max_rounds": self.max_rounds,
            "stop_reasons": list(self.stop_reasons),
            "candidates": [item.to_dict() for item in self.candidates],
            "trials": self.trials.to_dict(),
            "waiting": self.waiting.to_dict() if self.waiting else None,
            "startup": dict(self.startup),
            "unhandled_job_kinds": list(self.unhandled_job_kinds),
            "open_human_items": list(self.open_human_items),
            "events": list(self.events),
            "warnings": list(self.warnings),
            "needs_human": self.needs_human,
        }

    def summary(self) -> str:
        """One line for a terminal, and the state is the first thing on it.

        Deliberately not a table and deliberately not coloured: this string goes into a log, a
        journal entry and a GUI status bar, and a reader scanning any of the three should get the
        terminal state before anything that could be mistaken for one.
        """
        parts = [self.state, self.reason]
        if self.candidates:
            parts.append(
                f"{len(self.qualified_candidates)}/{len(self.candidates)} candidates cleared every gate"
            )
        parts.append(
            f"trials remote={self.trials.remote} local={self.trials.local}"
            + (f" unattributed={self.trials.unattributed}" if self.trials.unattributed else "")
        )
        if self.trials.budget_remaining is not None:
            parts.append(f"budget remaining={self.trials.budget_remaining}")
        if self.waiting is not None:
            parts.append(
                f"waited {self.waiting.elapsed_seconds:.1f}s on {self.waiting.what}"
            )
        return " | ".join(parts)


def gate_outcomes(
    evaluations: Sequence[Any],
    *,
    citations: Mapping[str, str] | None = None,
) -> tuple[GateOutcome, ...]:
    """Flatten B8's `GateEval` rows into report rows, preserving all three verdicts.

    Separate from `CandidateReport` so the conversion has one implementation and one test. The
    `prerequisite` field is read off the `GateEval` rather than derived from the reasons: B8 sets
    it precisely when it declined to evaluate, and inferring it from text would guess.
    """
    lookup = dict(citations or {})
    rows: list[GateOutcome] = []
    for item in evaluations:
        gate = getattr(getattr(item, "gate", ""), "value", None) or str(getattr(item, "gate", ""))
        label = verdict_label(getattr(item, "verdict", None))
        reasons = tuple(str(text) for text in getattr(item, "reasons", ()) or ())
        prerequisite = getattr(item, "prerequisite", None)
        rows.append(
            GateOutcome(
                gate=gate,
                verdict=label,
                reasons=reasons,
                reason_code=_reason_code(label, reasons),
                citation=lookup.get(gate, ""),
                prerequisite=str(prerequisite) if prerequisite else None,
                trial_count=getattr(item, "trial_count", None),
            )
        )
    return tuple(rows)


def _reason_code(label: str, reasons: Sequence[str]) -> str:
    """A short machine code for a rejection, or empty when the gate passed.

    Derived from the gate's own first reason by upper-casing it, and *only* when the gate did not
    pass. It is not a new taxonomy: B8's reasons are the authored text, and a code invented here
    that disagreed with it would be the second answer this layer is not allowed to have. Empty
    is the honest value when no reason was given.
    """
    if label == "PASS" or not reasons:
        return ""
    head = str(reasons[0]).strip()
    if not head:
        return ""
    words = [part for part in head.replace("-", " ").replace("/", " ").split() if part.isalnum()]
    return "_".join(word.upper() for word in words[:6])
