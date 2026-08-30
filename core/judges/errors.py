"""What a judge refuses to do, spelled as types.

Every error here exists because the alternative was a judge that *did* the thing. §18's
authorisation table gives the Judge exactly one power — to decide — and gives the control plane
the power to act. That boundary cannot be enforced by a comment, and it cannot be enforced by a
reviewer who reads the diff and not the call graph, so it is enforced by functions that raise.

The three that matter, and the failure each one prevents:

- `CannotOverrideDeterministic` — the check §9.3 requires to live *inside* `judge_hypothesis`
  rather than in its caller. A strong model arguing for continuation past a PBO of 0.6 is not a
  bug in the caller that believed it; it is the model doing what a model does. The refusal has to
  be somewhere the model's persuasion cannot reach, which means it has to be below the call.
- `VerdictNotAveraged` — raised when someone asks for an arithmetic reduction of verdicts.
  §34's N-30 is "average `UNRESOLVED` away", and the reason it is a *negative test* rather than a
  convention is that averaging is the single most natural thing to write: two `KEEP`s and one
  `REJECT` has an obvious mean and no honest meaning.
- `DecisionUnjournalled` — the control plane refusing to act on a decision that was never written
  down. §5.7's ordering is journal-then-act, and the only way to keep it is for the actor to
  demand the receipt.

`B8Error` is the base, so a caller catching B8's errors catches these too and every one of them
scrubs its details the same way (I7).
"""

from __future__ import annotations

from ..b8_errors import B8Error

__all__ = [
    "CannotOverrideDeterministic",
    "DecisionUnjournalled",
    "JudgeError",
    "SignalUnclassified",
    "VerdictNotAveraged",
]


class JudgeError(B8Error):
    """Base for everything a judge refuses.

    Separate from `GateError` even though both are `B8Error`s: a gate refusing to evaluate and a
    judge refusing to decide are different events for an operator, and a single `except` that
    caught both would report them under one heading.
    """

    code = "JUDGE_ERROR"


class CannotOverrideDeterministic(JudgeError):
    """§9.3: a research line may not be continued past a deterministic G0–G4 failure.

    Carries the gate and the verdict that blocked it, because "the gates say no" is not actionable
    and "G2 FAILed on PBO 0.61" is. The blocking gate is named in `details` rather than only in the
    message so a UI can link to the row.
    """

    code = "CANNOT_OVERRIDE_DETERMINISTIC"


class VerdictNotAveraged(JudgeError):
    """§34's N-30: `UNRESOLVED` is a verdict, not a missing number to interpolate.

    Raised by the reducer when it is handed something it cannot resolve by *policy*, so a caller
    reaching for a mean gets a refusal at the point of the reach. Averaging launders uncertainty
    into false confidence, and the confidence is what makes it dangerous — nobody double-checks a
    verdict that arrived with a decimal point.
    """

    code = "VERDICT_NOT_AVERAGED"


class DecisionUnjournalled(JudgeError):
    """The control plane was asked to act on a decision with no `DECIDED` row behind it.

    §5.7's ordering exists for the crash between deciding and acting. An action taken without the
    journal row is an action nobody can find afterwards, which is indistinguishable — from the
    outside — from an action the system took on its own.
    """

    code = "DECISION_UNJOURNALLED"


class SignalUnclassified(JudgeError):
    """A signal that carries no severity and no recognisable kind.

    `severity.classify_severity` deliberately answers `ELEVATED` for an unknown *kind*, because an
    unrecognised alarm might matter. This error is for the other case: a signal with no kind at
    all, which is not an alarm but a malformed call.
    """

    code = "SIGNAL_UNCLASSIFIED"
