"""§8.4's six states, B1's OS battery as *pre-checks*, and B5's decay prior — as values.

Three vocabularies live here and each one is read from somewhere else rather than retyped:

- **The lifecycle states are B1's.** `LifecycleState`'s members are checked against
  `POST_SUBMISSION_STATES` at import, and the legal edges come from `core.b8_store`'s
  `LIFECYCLE_TRANSITIONS` — the same mapping `tr_post_submission`'s `CHECK`s are generated from.
  A state this package accepts is therefore never one the database will refuse. The check raises
  at import rather than in a test, because a drift here means every row written until the next
  test run names a state one half of the system does not have.
- **The OS tests are B1's six mandatory and seven optional.** `MANDATORY_OS_TESTS` is
  `OS_TESTS_MANDATORY`; the 6 GB figure U-3 records is `OS_MEMORY_LIMIT_GB`. Nothing in this
  module spells a test name or a limit as a literal.
- **The decay prior is B5's.** `DecayComparison` carries the prior's own `source`,
  `record_count` and `limitations` alongside the number, so a screen showing a decay figure shows
  where it came from and what its 57 records cannot support.

Two absences are the point of the file:

- **`Timeline` has no `state` field, only a `state` property reading the last transition.** §8.4
  makes every transition an appended row and the current state a *consequence* of them. A stored
  state field would be the in-place update that spec line refuses, and it would be the value a
  caller trusted after a failed read.
- **`OSBatteryReport` has no `passed`, and `OSPreCheck` has no `result`.** §3.1: the battery
  pre-checks, the platform decides. `OSPreCheck.would_fail` is deliberately conditional in its
  name, because a local `Weight` pre-check reading 0.091 and the platform's mandatory `Weight`
  test are different measurements on different data, and only one of them decides anything (I8).

`UNKNOWN` is a member of `LifecycleState` and it is an *answer* (F-25, E-38). An alpha whose
status has not been read is `UNKNOWN`, never "presumably `ACTIVE`" — time passing is not an
observation. Nothing transitions *to* `UNKNOWN`: forgetting a state once observed is not an
observation of a new one, so `Transition` refuses that edge and so does the schema.

Pure: no clock, no store instance, no provider, no randomness. Every timestamp arrives as an
argument; `tracking_ledger` is the module that reads and writes rows.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any, Mapping

from ..b8_store import LIFECYCLE_STATES, LIFECYCLE_TRANSITIONS, UNKNOWN_LIFECYCLE
from ..gates.contracts import LadderVerdict
from ..gates.not_evaluated import NotEvaluated, is_not_evaluated
from ..worldquant.capability_profile import (
    CITATIONS,
    OS_MEMORY_LIMIT_GB,
    OS_TESTS_MANDATORY,
    OS_TESTS_OPTIONAL,
    POST_SUBMISSION_STATES,
)
from .errors import TrackingError, TransitionIllegal, TransitionUnobserved

__all__ = [
    "DECAY_CITATION",
    "DECOMMISSION_CAUSES",
    "LIFECYCLE_CITATION",
    "MANDATORY_OS_TESTS",
    "OPTIONAL_OS_TESTS",
    "OS_BATTERY_CITATION",
    "OS_MEMORY_LIMIT_GB",
    "UNOBSERVABLE_OS_TESTS",
    "DecayComparison",
    "EvidenceKind",
    "LifecycleState",
    "OSBatteryReport",
    "OSPreCheck",
    "Timeline",
    "Transition",
]

#: §8.4 is the state machine and the observed-evidence rule; §12 is the causes and the decay
#: prior; `9.md:1500` is where B1 read the six states from, quoted through B1's own citation map
#: so this string cannot outlive the fact.
LIFECYCLE_CITATION = (
    "B8.md:§12; B8_EXPANDED.md:§8.4 (a state is entered on observed evidence; time passing is "
    f"not an observation); POST_SUBMISSION_STATES <- {CITATIONS['POST_SUBMISSION_STATES']}"
)

#: §3.1's must-not row for `os_battery.py`, in the citation itself, because a reader who sees
#: this string beside a number needs to know the number is a pre-check.
OS_BATTERY_CITATION = (
    "B8_EXPANDED.md:§3.1 (os_battery pre-checks; the platform decides); B1 OS_TESTS_MANDATORY "
    f"<- {CITATIONS['OS_TESTS_MANDATORY']}; U-3 the {OS_MEMORY_LIMIT_GB} GB memory figure and "
    "the skip behaviour are documentation-only and unverified here"
)

#: §12's OS decay line and where the prior actually lives. `calibration_seed`'s own docstring is
#: quoted because it is the promise this comparison depends on.
DECAY_CITATION = (
    "B8.md:§12 (OS decay against the empirical IS->OS prior from the 57 real alphas, B5); "
    "core.governance.calibration_seed: 'Missing platform OS/IS values remain missing; no "
    "synthetic ratio is invented.'"
)

#: B1's six mandatory OS tests and seven optional ones, read not retyped (U-16).
MANDATORY_OS_TESTS: tuple[str, ...] = tuple(OS_TESTS_MANDATORY)
OPTIONAL_OS_TESTS: tuple[str, ...] = tuple(OS_TESTS_OPTIONAL)

#: The two mandatory tests with no local analogue at all. `Bias` is a property of how the alpha
#: was *developed* — the platform compares against its own submission history — and `Checkpoint`
#: is a platform re-run of the alpha at a later date. No local simulation produces either, so
#: their pre-checks are `NotEvaluated` with a reason rather than a `PASS` nobody measured.
UNOBSERVABLE_OS_TESTS: tuple[str, ...] = ("Bias", "Checkpoint")

#: §12's three causes of a decommissioning, verbatim: "**dataset removed** · **prolonged OS
#: underperformance** · WorldQuant discretion". A `DECOMMISSIONED` transition may carry one or
#: `None`; an observation that did not say why is not one of the three.
DECOMMISSION_CAUSES: tuple[str, ...] = (
    "DATASET_REMOVED",
    "PROLONGED_OS_UNDERPERFORMANCE",
    "WORLDQUANT_DISCRETION",
)


class LifecycleState(str, Enum):
    """§8.4's six states plus `UNKNOWN`, which is an answer rather than a failure.

    The members are B1's `POST_SUBMISSION_STATES` in B1's order, with `UNKNOWN` first because
    that is where every alpha starts from this system's point of view — B8 may begin watching an
    alpha that has been live for a month, and the first observation can find it anywhere.

    §8.4's diagram spells the third state `PROD_DATE_SET` while B1 spells it `PRODUCTION`. B1 and
    the store win, because `tr_post_submission`'s `CHECK` is generated from B1's tuple and a
    fourth spelling would be a row the database refuses. Recorded as a divergence in
    `B8_RESULTS.md` rather than reconciled in silence.
    """

    UNKNOWN = UNKNOWN_LIFECYCLE
    SUBMITTED = "SUBMITTED"
    OS_TESTING = "OS_TESTING"
    PRODUCTION = "PRODUCTION"
    ACTIVE = "ACTIVE"
    DECOMMISSIONED = "DECOMMISSIONED"
    REINSTATED = "REINSTATED"

    @property
    def observed(self) -> bool:
        """`False` only for `UNKNOWN`: the one member that names an absence of observation."""
        return self is not LifecycleState.UNKNOWN


_DECLARED = tuple(state.value for state in LifecycleState)
if _DECLARED != tuple(LIFECYCLE_STATES):  # pragma: no cover - import-time drift guard
    raise TrackingError(
        "LifecycleState has drifted from the store's LIFECYCLE_STATES, which is B1's "
        f"POST_SUBMISSION_STATES with UNKNOWN in front: this module declares {_DECLARED} and the "
        f"schema is generated from {tuple(LIFECYCLE_STATES)}. One of them writes rows the other "
        "refuses, so this raises at import rather than at the next test run",
        reason_code="TRACKING_ERROR",
        declared=",".join(_DECLARED),
        store=",".join(LIFECYCLE_STATES),
    )
if tuple(_DECLARED[1:]) != tuple(POST_SUBMISSION_STATES):  # pragma: no cover - drift guard
    raise TrackingError(
        "the six post-submission states here are not B1's six; B1 is the platform fact and this "
        "module is a reader of it (U-16)",
        reason_code="TRACKING_ERROR",
        declared=",".join(_DECLARED[1:]),
        b1=",".join(POST_SUBMISSION_STATES),
    )


class EvidenceKind(str, Enum):
    """How this system came to *see* a state. §8.4's "observed evidence", enumerated.

    `tr_post_submission.evidence_kind` is a non-blank `TEXT` column rather than a closed
    vocabulary, so a caller may name a kind this enum does not have. These are the three this
    package can produce, and the reason for naming them at all is the fourth one that is missing:

    **There is no `ELAPSED_TIME`, no `INFERRED` and no `ASSUMED`.** §8.4: "Time passing is not an
    observation." A member for it would make the fabrication §3.1 forbids `post_submission.py`
    into a one-word argument, and the row it wrote would be indistinguishable from a real read
    forever afterwards.
    """

    #: A fetched platform alpha record — the state came out of a response body.
    PLATFORM_RECORD = "PLATFORM_RECORD"
    #: A notice the platform sent (a decommissioning mail, a production-date notification).
    PLATFORM_NOTICE = "PLATFORM_NOTICE"
    #: A person read the platform's own UI and typed what it said. Still an observation, and
    #: named differently because its failure mode is a typo rather than a parse error.
    HUMAN_READ = "HUMAN_READ"


@dataclass(frozen=True)
class Transition:
    """One observed lifecycle edge (§8.4). Validated at construction, so a bad one never exists.

    Four refusals, all of them also `CHECK`s on `tr_post_submission` (§7.2's deliberate
    duplication — the application half is what a refactor deletes):

    - a blank ``evidence_kind`` raises `TransitionUnobserved`, because that field is what makes
      the row a record rather than an assumption;
    - ``to_state=UNKNOWN`` raises `TransitionIllegal` — forgetting is not observing;
    - ``from_state == to_state`` raises, because re-reading the same state is not a transition
      (it is worth recording elsewhere, and this table is not that place);
    - an edge outside `LIFECYCLE_TRANSITIONS` raises, naming the edges the from-state does have.

    ``cause`` is one of §12's three and only on a `DECOMMISSIONED` edge. `None` is the honest
    value for a decommissioning whose cause the platform did not state, and it stays `None`
    rather than defaulting to `WORLDQUANT_DISCRETION`: "we don't know why" and "WorldQuant
    exercised discretion" are different facts about the same alpha.
    """

    alpha_id: str
    from_state: LifecycleState
    to_state: LifecycleState
    observed_at: str
    evidence_kind: str
    evidence_ref: str | None = None
    cause: str | None = None
    reasons: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        alpha = str(self.alpha_id or "").strip()
        if not alpha:
            raise TransitionUnobserved(
                "a transition is a fact about one alpha and this one names none",
                reason_code="TRANSITION_UNOBSERVED",
                missing="alpha_id",
            )
        object.__setattr__(self, "alpha_id", alpha)
        object.__setattr__(self, "from_state", LifecycleState(self.from_state))
        object.__setattr__(self, "to_state", LifecycleState(self.to_state))
        when = str(self.observed_at or "").strip()
        if not when:
            raise TransitionUnobserved(
                "§8.4 enters a state on observed evidence, so a transition says when it was "
                "observed; this one does not",
                reason_code="TRANSITION_UNOBSERVED",
                missing="observed_at",
                alpha_id=alpha,
            )
        object.__setattr__(self, "observed_at", when)
        kind = str(self.evidence_kind or "").strip()
        if not kind:
            raise TransitionUnobserved(
                "§8.4: a state is only entered on observed evidence, and time passing is not an "
                "observation; this transition names no evidence_kind, so nothing distinguishes it "
                f"from an inference about {alpha}",
                reason_code="TRANSITION_UNOBSERVED",
                missing="evidence_kind",
                alpha_id=alpha,
                edge=f"{self.from_state.value}->{self.to_state.value}",
            )
        object.__setattr__(self, "evidence_kind", kind)
        ref = None if self.evidence_ref is None else str(self.evidence_ref).strip() or None
        object.__setattr__(self, "evidence_ref", ref)
        self._refuse_an_impossible_edge()
        self._refuse_a_misplaced_cause()

    def _refuse_an_impossible_edge(self) -> None:
        """§8.4's table, applied. The message names what the from-state *can* reach."""
        if self.to_state is LifecycleState.UNKNOWN:
            raise TransitionIllegal(
                "nothing transitions to UNKNOWN: forgetting a state that was once observed is "
                "not an observation of a new one, and an edge back to UNKNOWN would let a failed "
                "read erase a known fact (§0.2, §8.4)",
                reason_code="TRANSITION_ILLEGAL",
                alpha_id=self.alpha_id,
                edge=f"{self.from_state.value}->UNKNOWN",
            )
        if self.from_state is self.to_state:
            raise TransitionIllegal(
                f"{self.from_state.value} to itself is not a transition; re-observing a state an "
                "alpha is already in is a confirmation, and tr_post_submission's rows are edges",
                reason_code="TRANSITION_ILLEGAL",
                alpha_id=self.alpha_id,
                edge=f"{self.from_state.value}->{self.to_state.value}",
            )
        allowed = tuple(LIFECYCLE_TRANSITIONS.get(self.from_state.value, ()))
        if self.to_state.value not in allowed:
            raise TransitionIllegal(
                f"§8.4 has no {self.from_state.value} -> {self.to_state.value} edge; from "
                f"{self.from_state.value} an alpha reaches "
                + (", ".join(allowed) if allowed else "nothing")
                + ". Either an observation between the two was never made, or the platform does "
                "something U-15 records as unconfirmed and the transition table has to change — "
                "the append-only property does not",
                reason_code="TRANSITION_ILLEGAL",
                alpha_id=self.alpha_id,
                edge=f"{self.from_state.value}->{self.to_state.value}",
                allowed=",".join(allowed),
            )

    def _refuse_a_misplaced_cause(self) -> None:
        """§12's three causes, and only on the edge they are causes of."""
        if self.cause is None:
            return
        cause = str(self.cause).strip().upper()
        object.__setattr__(self, "cause", cause or None)
        if not cause:
            return
        if self.to_state is not LifecycleState.DECOMMISSIONED:
            raise TransitionIllegal(
                f"{cause} is one of §12's decommissioning causes and this edge ends in "
                f"{self.to_state.value}; a cause on another edge would read as an explanation of "
                "something it does not explain",
                reason_code="TRANSITION_ILLEGAL",
                alpha_id=self.alpha_id,
                edge=f"{self.from_state.value}->{self.to_state.value}",
                cause=cause,
            )
        if cause not in DECOMMISSION_CAUSES:
            raise TransitionIllegal(
                f"{cause} is not one of §12's three causes ("
                + ", ".join(DECOMMISSION_CAUSES)
                + "); a decommissioning whose cause the platform did not state carries None, "
                "because 'we do not know why' and 'WorldQuant exercised discretion' are "
                "different facts",
                reason_code="TRANSITION_ILLEGAL",
                alpha_id=self.alpha_id,
                cause=cause,
                causes=",".join(DECOMMISSION_CAUSES),
            )

    @property
    def edge(self) -> str:
        """`"FROM->TO"`, which is how the store's replay message and the journal name it."""
        return f"{self.from_state.value}->{self.to_state.value}"

    @property
    def first_observation(self) -> bool:
        """`True` when this is the first thing ever seen about the alpha (`UNKNOWN ->` …).

        B8 may start watching an alpha that has been live for a month, so a first observation of
        `ACTIVE` is normal and is not a claim that the earlier states did not happen.
        """
        return self.from_state is LifecycleState.UNKNOWN

    @property
    def decommission(self) -> bool:
        return self.to_state is LifecycleState.DECOMMISSIONED

    @property
    def reinstatement(self) -> bool:
        return self.to_state is LifecycleState.REINSTATED

    @property
    def fields(self) -> dict[str, Any]:
        """The keyword arguments `B8Store.record_transition` takes, and nothing else.

        ``cause`` and ``reasons`` are not in here: `tr_post_submission` has no column for either.
        The cause is carried on the value for a board to render and is recorded in the decision
        journal by the caller that has one — inventing a column for it in passing would put a
        schema change inside a contracts module.
        """
        return {
            "alpha_id": self.alpha_id,
            "from_state": self.from_state.value,
            "to_state": self.to_state.value,
            "observed_at": self.observed_at,
            "evidence_kind": self.evidence_kind,
            "evidence_ref": self.evidence_ref,
        }


@dataclass(frozen=True)
class Timeline:
    """Every transition observed for one alpha, oldest first, with nothing collapsed.

    E-37 is the case this shape exists for: an alpha decommissioned, reinstated, decommissioned
    and reinstated again is **four rows**, and a reader has to be able to say which four. So
    `transitions` is the whole sequence and the current state is a *property* computed from its
    last element — there is no stored state field to fall out of step with the rows, and no
    de-duplication that would make the second decommissioning look like the first.

    `state` is `UNKNOWN` for an empty timeline and `observed` is `False`. Both are needed: a
    caller that wants to know "has anyone looked?" asks `observed`, and one that wants to render
    a state reads `state` and gets `UNKNOWN` rather than a plausible `ACTIVE` (E-38, F-25).
    """

    alpha_id: str
    transitions: tuple[Transition, ...] = ()
    reasons: tuple[str, ...] = ()
    citation: str = LIFECYCLE_CITATION

    @property
    def observed(self) -> bool:
        """Has anything at all ever been seen about this alpha?"""
        return bool(self.transitions)

    @property
    def state(self) -> LifecycleState:
        """The last state observed, or `UNKNOWN` when nothing was.

        Read off the last transition rather than stored, because §8.4 makes the current state a
        consequence of the appended rows and a second copy would eventually disagree with them.
        """
        if not self.transitions:
            return LifecycleState.UNKNOWN
        return self.transitions[-1].to_state

    @property
    def states_seen(self) -> tuple[LifecycleState, ...]:
        """Every state this alpha was observed in, in the order it was observed in them.

        Repeats are kept. `ACTIVE, DECOMMISSIONED, REINSTATED, ACTIVE, DECOMMISSIONED` is five
        entries because it was five observations, and the second `ACTIVE` is not the first one.
        """
        return tuple(step.to_state for step in self.transitions)

    @property
    def edges(self) -> tuple[str, ...]:
        return tuple(step.edge for step in self.transitions)

    @property
    def decommission_count(self) -> int:
        return sum(1 for step in self.transitions if step.decommission)

    @property
    def reinstatement_count(self) -> int:
        return sum(1 for step in self.transitions if step.reinstatement)

    @property
    def causes(self) -> tuple[str, ...]:
        """The stated causes of every decommissioning, in order. `UNSTATED` where there is none.

        A placeholder rather than a silent omission, so a timeline with two decommissionings and
        one stated cause renders two entries and a reader can see which one went unexplained.
        """
        return tuple(
            step.cause or "UNSTATED" for step in self.transitions if step.decommission
        )

    @property
    def last_observed_at(self) -> str | None:
        return self.transitions[-1].observed_at if self.transitions else None

    @property
    def rows(self) -> tuple[Mapping[str, Any], ...]:
        """One dict per transition for a UI or a journal entry, in observation order."""
        return tuple(
            {
                **step.fields,
                "cause": step.cause,
                "edge": step.edge,
                "first_observation": step.first_observation,
            }
            for step in self.transitions
        )


@dataclass(frozen=True)
class OSPreCheck:
    """One of B1's OS tests, pre-checked locally. **Not** a result (§3.1, I8).

    Every name in this class is conditional on purpose. There is no `passed` and no `result`;
    there is `would_fail`, and it means "if the platform's test measures what this local
    simulation measured, it fails". Those are different measurements — the platform runs the OS
    test on out-of-sample data this system does not have — and the naming is the only thing
    stopping a UI from rendering the second as the first.

    ``verdict`` is B2's three-valued `LadderVerdict` or a `NotEvaluated`. `Bias` and `Checkpoint`
    are always `NotEvaluated`: no local simulation produces either, and a `PASS` there would be
    the strongest possible claim made from no evidence at all.
    """

    test: str
    mandatory: bool
    verdict: LadderVerdict | NotEvaluated
    observed: float | None = None
    required: float | None = None
    note: str = ""
    citation: str = OS_BATTERY_CITATION

    @property
    def measurable(self) -> bool:
        """Did this pre-check have the evidence to run at all?"""
        return not is_not_evaluated(self.verdict)

    @property
    def would_fail(self) -> bool:
        """`True` only for a measured `FAIL`. A `NotEvaluated` is not a failure and not a pass."""
        return self.verdict is LadderVerdict.FAIL

    @property
    def clears(self) -> bool:
        """`True` only for a measured `PASS`, so an unmeasured test never reads as clear."""
        return self.verdict is LadderVerdict.PASS

    @property
    def reason(self) -> str:
        """Why this pre-check says what it says, including the `NotEvaluated` reason."""
        if is_not_evaluated(self.verdict):
            missing = getattr(self.verdict, "prerequisite", None)
            because = getattr(self.verdict, "reason", "")
            tail = f"; it needs {missing}" if missing else ""
            return f"{self.test} was not pre-checked: {because}{tail}"
        return self.note or f"{self.test} pre-check: {self.verdict.value}"


@dataclass(frozen=True)
class OSBatteryReport:
    """§4.4's pre-checks over B1's mandatory battery. A description of local evidence.

    There is deliberately **no** `passed`, no `submittable` and no aggregate verdict. §3.1: the
    battery pre-checks, the platform decides. What a caller can read is which pre-checks *would*
    fail, which could not be measured, and — U-3's case — whether a memory figure above B1's
    limit means the rest of the battery would not be reached at all.

    ``skips_remaining`` is U-3 and is flagged as documentation-only wherever it is rendered: the
    6 GB figure and the skip behaviour both come from `9.md` and neither is verified here. A
    board that showed it as a measured platform behaviour would be laundering a documentation
    note into a fact.
    """

    candidate_id: str
    checks: tuple[OSPreCheck, ...] = ()
    skips_remaining: bool = False
    reasons: tuple[str, ...] = ()
    citation: str = OS_BATTERY_CITATION

    @property
    def mandatory(self) -> tuple[OSPreCheck, ...]:
        return tuple(check for check in self.checks if check.mandatory)

    @property
    def would_fail(self) -> tuple[str, ...]:
        """The tests whose local pre-check failed, mandatory ones first."""
        failing = [check for check in self.checks if check.would_fail]
        failing.sort(key=lambda check: (0 if check.mandatory else 1, check.test))
        return tuple(check.test for check in failing)

    @property
    def not_measurable(self) -> tuple[str, ...]:
        """The tests this system had no evidence for. Not passes, not failures (§5.4's third)."""
        return tuple(check.test for check in self.checks if not check.measurable)

    @property
    def clears(self) -> tuple[str, ...]:
        return tuple(check.test for check in self.checks if check.clears)

    def check(self, test: str) -> OSPreCheck | None:
        name = str(test).strip().lower()
        for candidate in self.checks:
            if candidate.test.lower() == name:
                return candidate
        return None


@dataclass(frozen=True)
class DecayComparison:
    """One alpha's IS→OS ratio against B5's empirical prior, or an honest refusal to compare.

    ``comparable`` is `False` whenever any of the three inputs is absent — the IS Sharpe, the OS
    Sharpe, or the prior's median — and then `worse_than_prior` and `percentile` are both `None`.
    §32 case 197: "absent prior → no comparison, not a fabricated one". This is the shape that
    makes the refusal survivable, because a caller reading `worse_than_prior is None` cannot
    accidentally treat it as `False`.

    The prior's own `source`, `record_count` and `limitations` are carried alongside the number.
    Fifty-seven records is a small sample and `calibration_seed` says so in its `limitations`
    tuple; a decay figure shown without them invites a decision the sample cannot support.
    """

    alpha_id: str
    is_sharpe: float | None = None
    os_sharpe: float | None = None
    observed_ratio: float | None = None
    prior_median: float | None = None
    prior_source: str | None = None
    prior_record_count: int = 0
    comparable: bool = False
    worse_than_prior: bool | None = None
    percentile: float | None = None
    limitations: tuple[str, ...] = ()
    reasons: tuple[str, ...] = ()
    citation: str = DECAY_CITATION

    @property
    def missing_inputs(self) -> tuple[str, ...]:
        """Which of the three things a comparison needs were not there."""
        absent: list[str] = []
        if self.is_sharpe is None:
            absent.append("is_sharpe")
        if self.os_sharpe is None:
            absent.append("os_sharpe")
        if self.prior_median is None:
            absent.append("prior_median")
        return tuple(absent)

    @property
    def prior_present(self) -> bool:
        return self.prior_median is not None









