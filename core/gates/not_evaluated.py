"""The third state, as a type rather than as a convention (`B8_EXPANDED.md` §3.2).

A gate has three outcomes, not two: it passed, it failed, or it never ran because
something it needed was absent. The third one is the whole reason this module exists,
and the reason it is a *type* is that every cheaper representation reads as one of the
other two:

* ``None`` is falsy, so ``if verdict:`` treats "not checked" as "failed".
* ``"NOT_EVALUATED"`` is a non-empty string, so the same line treats it as "passed".
* a `GateVerdict.NOT_EVALUATED` enum member compares happily with `<` and `>`, so a
  "worst verdict wins" reducer silently orders it against real verdicts.

So :class:`NotEvaluated` refuses all three. ``bool()`` raises, ordering raises, and
equality with a real verdict is ``False`` rather than an error — because a test wants to
*assert* that inequality (§32 test 114) and an exception there would be indistinguishable
from a bug.

The asymmetry is deliberate: equality is answerable ("no, this is not `PASS`"), while
truthiness and ordering are not. There is no correct answer to "is not-evaluated true?",
and the honest response to an unanswerable question is to refuse it rather than to pick
the reading that happens to keep the caller running.

Pure by requirement (§3.2's purity list): no clock, no provider, no network, no
randomness. It imports nothing from B8.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Final, TypeGuard

__all__ = [
    "INSUFFICIENT_TRIALS",
    "NOT_EVALUATED",
    "NotEvaluated",
    "NotEvaluatedIsNotABool",
    "NotEvaluatedIsNotOrdered",
    "insufficient_trials",
    "is_not_evaluated",
    "not_evaluated",
]


class NotEvaluatedIsNotABool(TypeError):
    """Raised by ``bool(NotEvaluated(...))`` — §32 test 113, N-12.

    A ``TypeError`` rather than a bespoke base, because the mistake it catches is a
    *type* mistake: a caller used a three-state value where the language wanted two.
    ``TypeError`` is also what `pytest.raises` in the §40.2 check A one-liner expects,
    and what an editor's type checker already warns about.
    """


class NotEvaluatedIsNotOrdered(TypeError):
    """Raised by ``<``, ``<=``, ``>`` and ``>=`` — §32 test 114, N-13.

    "Worse than FAIL" and "better than PASS" are both false statements about a check
    that never ran. Ordering exists so a reducer can pick the worst verdict in a chain;
    letting this participate would make that reducer answer a question it cannot.
    """


#: The reason code §5.3 requires when G2 is asked to evaluate on too few trials. It is a
#: *reason on a NotEvaluated*, never a verdict of its own: `B8.md` test 18 says G2
#: refuses, §5.3 says the refusal is `NOT_EVALUATED`, and N-15 names the reason a caller
#: reads. All three are the same fact expressed at three levels, and one string here
#: keeps them from drifting.
INSUFFICIENT_TRIALS: Final[str] = "INSUFFICIENT_TRIALS"

_DEFAULT_REASON: Final[str] = "prerequisite absent"


@dataclass(frozen=True, eq=False)
class NotEvaluated:
    """A check that did not run, carrying *why* and *what it needed*.

    ``reason`` is a short stable code a UI can group on; ``prerequisite`` names the thing
    whose absence caused it, so "why is G3 not evaluated" is answerable from the row
    rather than from the code that wrote it.

    ``state`` is a non-init field so the canonical form (and therefore the hash) of a
    stored verdict carries the discriminator. Without it a serialised `NotEvaluated`
    canonicalises to a bare ``{"reason": ..., "prerequisite": ...}`` mapping, which is
    indistinguishable from any other two-key dict in a replayed row.
    """

    reason: str = _DEFAULT_REASON
    prerequisite: str | None = None
    state: str = field(default="NOT_EVALUATED", init=False)

    def __post_init__(self) -> None:
        text = str(self.reason).strip()
        if not text:
            raise ValueError("a NotEvaluated must say why; an empty reason explains nothing")
        object.__setattr__(self, "reason", text)
        if self.prerequisite is not None:
            named = str(self.prerequisite).strip()
            object.__setattr__(self, "prerequisite", named or None)

    # -- the three refusals --------------------------------------------------

    def __bool__(self) -> bool:
        raise NotEvaluatedIsNotABool(
            "NOT_EVALUATED has no truth value; test it with is_not_evaluated() "
            f"(reason={self.reason!r})"
        )

    def __lt__(self, other: Any) -> bool:
        raise NotEvaluatedIsNotOrdered("NOT_EVALUATED is not ordered against a verdict")

    __le__ = __lt__
    __gt__ = __lt__
    __ge__ = __lt__

    # -- equality, which *is* answerable -------------------------------------

    def __eq__(self, other: Any) -> bool:
        """``False`` against anything that is not another `NotEvaluated`.

        Deliberately not ``NotImplemented``: that would delegate to the other operand's
        ``__eq__`` and, for a `str`-valued enum member, produce the same ``False`` by a
        route that depends on the enum's implementation. Test 114 asserts a property of
        *this* class, so this class answers it.
        """
        if isinstance(other, NotEvaluated):
            return (self.reason, self.prerequisite) == (other.reason, other.prerequisite)
        return False

    def __hash__(self) -> int:
        return hash(("NOT_EVALUATED", self.reason, self.prerequisite))

    def __str__(self) -> str:
        return "NOT_EVALUATED"

    def __repr__(self) -> str:
        if self.prerequisite is None:
            return f"NotEvaluated(reason={self.reason!r})"
        return f"NotEvaluated(reason={self.reason!r}, prerequisite={self.prerequisite!r})"


#: The canonical instance, so §40.2's check A (``bool(NOT_EVALUATED)``) has something to
#: import. Reason-bearing instances come from :func:`not_evaluated`.
NOT_EVALUATED: Final[NotEvaluated] = NotEvaluated()


def not_evaluated(reason: str, prerequisite: str | None = None) -> NotEvaluated:
    """A `NotEvaluated` with a reason. The plain constructor works; this reads better."""
    return NotEvaluated(reason, prerequisite)


def insufficient_trials(trial_count: int, minimum: int) -> NotEvaluated:
    """G2's refusal (§5.3). Names both numbers, because the gap is the actionable part.

    A Deflated Sharpe corrects a Sharpe ratio for the number of trials that produced it.
    On fewer trials than the correction needs there is nothing to deflate, so the only
    honest verdict is "not checked" — and the operator's next question is always "how
    many more?", which is why ``prerequisite`` carries the arithmetic rather than a
    generic "more trials".
    """
    return NotEvaluated(
        INSUFFICIENT_TRIALS, f"trial_count>={int(minimum)} (saw {int(trial_count)})"
    )


def is_not_evaluated(value: Any) -> TypeGuard[NotEvaluated]:
    """The only sanctioned test. ``isinstance`` works; this is what call sites read as.

    Every branch in B8 that has to distinguish the third state calls this, so a grep for
    the name finds all of them — which is what makes "did anyone forget to handle
    NOT_EVALUATED here?" a reviewable question.
    """
    return isinstance(value, NotEvaluated)
