"""The types a judge returns, and the one it hands to the journal.

Separated from both judges because the two of them share exactly one thing — the shape of a
decision — and because a contract module with no policy in it can be imported by the store's tests,
the read models and the UI without pulling either judge's import graph along.

Three shapes, and each one exists to close a specific hole:

- **`TrialVerdict` with a conservatism rank.** `KEEP < UNRESOLVED < REJECT`, so combining two
  verdicts is a `max` over an explicit table and never an average. §34's N-30 is "average
  `UNRESOLVED` away", and the reason it is a negative test rather than a convention is that two
  `KEEP`s and a `REJECT` have an obvious mean and no honest meaning.
- **`HypothesisAction` with six members and no `SUBMIT`.** §5.3's list is continue · narrow · sweep ·
  confirm · pause · kill. `CONFIRM` is the most permissive thing a judge can say and it means "put
  this in front of a human", not "send it" — I4 owns the click and I2 owns the wire.
- **`Decision`, which carries no verb the control plane could execute.** A decision names a target,
  a word, a severity and the hash of what it was decided from. It has no `apply()`, no `execute()`
  and no reference to a queue: §5.1's "the Judge emits a decision; it never cancels jobs itself" is
  a property of this dataclass having nothing to cancel with.

Pure: no clock, no store, no provider. `decided_at` arrives as a parameter at the journal, which is
the only module here that touches a database.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Mapping

from ..b8_hash import digest
from .severity import Severity

__all__ = [
    "ACTIONS",
    "CONSERVATISM",
    "FORWARD_ACTIONS",
    "TRIAL_VERDICTS",
    "Decision",
    "HypothesisAction",
    "HypothesisDecision",
    "TrialJudgement",
    "TrialVerdict",
    "decision_id",
    "more_conservative",
]


class TrialVerdict(str, Enum):
    """§5.2's three. `UNRESOLVED` is a verdict, not a missing one.

    Spelled as a member rather than as ``None`` because ``None`` is falsy, and `if verdict:` is how
    "arbitration could not tell" silently becomes "arbitration said no". A researcher who sees
    `UNRESOLVED` knows a human owes them an answer; a researcher who sees nothing assumes the
    pipeline is still running.
    """

    KEEP = "KEEP"
    REJECT = "REJECT"
    UNRESOLVED = "UNRESOLVED"


TRIAL_VERDICTS: tuple[str, ...] = tuple(verdict.value for verdict in TrialVerdict)

#: How cautious each verdict is, worst-for-the-candidate highest. Declared as data so
#: :func:`more_conservative` is a table lookup a test can assert whole, and so that adding a fourth
#: verdict forces a decision about where it sits rather than inheriting a position from
#: declaration order.
CONSERVATISM: Mapping[TrialVerdict, int] = {
    TrialVerdict.KEEP: 0,
    TrialVerdict.UNRESOLVED: 1,
    TrialVerdict.REJECT: 2,
}


def more_conservative(left: TrialVerdict, right: TrialVerdict) -> TrialVerdict:
    """The more cautious of two verdicts. Never a blend.

    Used where a second opinion is allowed to *withhold* a `KEEP` but never to grant one. That
    asymmetry is what lets `trial_judge` consult `core/judge/judge_ai.py` at all: an arbitrator that
    could only move the verdict in the conservative direction cannot manufacture a pass, so
    wrapping it does not hand it a veto's opposite.
    """
    return max((TrialVerdict(left), TrialVerdict(right)), key=lambda item: CONSERVATISM[item])


class HypothesisAction(str, Enum):
    """§5.3's six, and deliberately no seventh.

    There is no `SUBMIT` and no `PROMOTE_TO_LIVE`. `CONFIRM` is the ceiling: it means the research
    line has earned a human's attention, which is the most a deterministic policy is entitled to
    conclude (I4). Anything past that is a person clicking a button on the platform.
    """

    CONTINUE = "CONTINUE"
    NARROW = "NARROW"
    SWEEP = "SWEEP"
    CONFIRM = "CONFIRM"
    PAUSE = "PAUSE"
    KILL = "KILL"


ACTIONS: tuple[str, ...] = tuple(action.value for action in HypothesisAction)

#: The three actions that claim a research line may keep spending. Named so
#: `judge_hypothesis` can check a *requested* action against a deterministic failure without
#: enumerating the same three in an `in` clause at each site — and so §9.3's rule reads as one
#: membership test rather than as a condition somebody can extend by accident.
FORWARD_ACTIONS: frozenset[HypothesisAction] = frozenset(
    {HypothesisAction.CONTINUE, HypothesisAction.SWEEP, HypothesisAction.CONFIRM}
)


def decision_id(
    *, target_kind: str, target_id: str, decision: str, severity: str, inputs_hash: str
) -> str:
    """A journal id derived from what was decided, so a replayed commit collapses.

    Derived rather than random for the reason §22 gives about every other B8 identifier: a retried
    write after a crash must land on the row it already wrote. Two *different* decisions about one
    target are two ids and both rows survive — that is what `SUPERSEDED` is for — but the same
    decision from the same inputs is one row however many times the process dies mid-commit.
    """
    return digest(
        {
            "target_kind": target_kind,
            "target_id": target_id,
            "decision": decision,
            "severity": severity,
            "inputs_hash": inputs_hash,
        }
    )


@dataclass(frozen=True)
class Decision:
    """One judgement, in the shape the journal stores and nothing more.

    No `apply`, no `execute`, no queue handle. §5.1 separates the Judge from the control plane, and
    the separation is real only if the object the Judge produces is inert — a decision with a
    method that carried it out would put the control plane one attribute away from every judge.

    ``journal_id`` is filled from `decision_id` when the caller leaves it blank, which is almost
    always: a caller that supplies its own is either replaying a stored row or making a mistake, and
    both are visible in the diff.
    """

    target_kind: str
    target_id: str
    decision: str
    severity: Severity
    inputs_hash: str
    reasons: tuple[str, ...] = ()
    journal_id: str = ""
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not str(self.decision or "").strip():
            raise ValueError("a decision needs a word; an empty one journals as a blank row")
        if not str(self.target_id or "").strip():
            raise ValueError("a decision needs a target; §8.3 supersedes by target, not by id")
        if not self.journal_id:
            object.__setattr__(
                self,
                "journal_id",
                decision_id(
                    target_kind=self.target_kind,
                    target_id=self.target_id,
                    decision=self.decision,
                    severity=Severity(self.severity).value,
                    inputs_hash=self.inputs_hash,
                ),
            )

    def as_row(self) -> dict[str, Any]:
        """The store's keywords for `record_decision`, with the enum rendered once."""
        return {
            "journal_id": self.journal_id,
            "target_kind": self.target_kind,
            "target_id": self.target_id,
            "decision": self.decision,
            "severity": Severity(self.severity).value,
            "inputs_hash": self.inputs_hash,
        }


@dataclass(frozen=True)
class TrialJudgement:
    """What `judge_trial` concluded about one candidate, and what it read to conclude it.

    ``escalate`` is a property rather than a stored flag so it cannot drift from the verdict. §5.2
    routes `UNRESOLVED` to a human, and a boolean somebody set by hand is a boolean somebody can
    forget to set — at which point an unresolved candidate quietly leaves the pipeline.

    ``council_result_id`` and ``gates_input_hash`` are both here because the judgement is only
    auditable if the two things it read can be found again. A verdict whose evidence cannot be
    located is an opinion with a timestamp.
    """

    candidate_id: str
    verdict: TrialVerdict
    severity: Severity
    reasons: tuple[str, ...] = ()
    quorum: str | None = None
    consensus: str | None = None
    blocked_at: str | None = None
    not_evaluated: tuple[str, ...] = ()
    council_result_id: str | None = None
    gates_input_hash: str | None = None
    arbitration_status: str | None = None

    @property
    def escalate(self) -> bool:
        """§5.2: `UNRESOLVED` goes to a human. Derived, so it cannot disagree with the verdict."""
        return self.verdict is TrialVerdict.UNRESOLVED

    @property
    def inputs_hash(self) -> str:
        """The hash of everything this judgement was derived from.

        Covers the council id, the gate chain's own `input_hash`, the blocking gate and the
        unevaluated set — not the verdict. A hash that included the conclusion would make two
        judgements over identical evidence into two journal rows, and §22's "a new decision is a new
        row" is about a *changed* decision, not about a re-read of the same one.
        """
        return digest(
            {
                "candidate_id": self.candidate_id,
                "council_result_id": self.council_result_id,
                "gates_input_hash": self.gates_input_hash,
                "quorum": self.quorum,
                "consensus": self.consensus,
                "blocked_at": self.blocked_at,
                "not_evaluated": list(self.not_evaluated),
                "arbitration_status": self.arbitration_status,
            }
        )

    def as_decision(self) -> Decision:
        """The journal's shape. Named `as_decision`, not `record` — this writes nothing."""
        return Decision(
            target_kind="candidate",
            target_id=self.candidate_id,
            decision=self.verdict.value,
            severity=self.severity,
            inputs_hash=self.inputs_hash,
            reasons=tuple(self.reasons),
        )


@dataclass(frozen=True)
class HypothesisDecision:
    """Whether a research line continues, and on what grounds (§5.3).

    ``blocking_gate`` is populated whenever a deterministic gate is what settled it. The action alone
    is not enough for the researcher who has to act on it: `NARROW` because G3 reported crowding and
    `NARROW` because the sweep cap was reached are the same word and different work.
    """

    version_id: str
    action: HypothesisAction
    severity: Severity
    reasons: tuple[str, ...] = ()
    blocking_gate: str | None = None
    requested: HypothesisAction | None = None
    gates_input_hash: str | None = None
    rounds_used: int = 0
    candidates_used: int = 0

    @property
    def inputs_hash(self) -> str:
        return digest(
            {
                "version_id": self.version_id,
                "gates_input_hash": self.gates_input_hash,
                "blocking_gate": self.blocking_gate,
                "requested": None if self.requested is None else self.requested.value,
                "rounds_used": int(self.rounds_used),
                "candidates_used": int(self.candidates_used),
            }
        )

    @property
    def spends_more_quota(self) -> bool:
        """Whether carrying this out costs simulations. `SWEEP` and `CONTINUE` do; the rest do not.

        The property a budget owner asks for, kept here rather than recomputed at each caller: an
        `in`-clause written twice is an `in`-clause that disagrees with itself after somebody adds
        the seventh action.
        """
        return self.action in {HypothesisAction.CONTINUE, HypothesisAction.SWEEP}

    def as_decision(self) -> Decision:
        return Decision(
            target_kind="hypothesis_version",
            target_id=self.version_id,
            decision=self.action.value,
            severity=self.severity,
            inputs_hash=self.inputs_hash,
            reasons=tuple(self.reasons),
        )
