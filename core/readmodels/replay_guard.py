"""§24 step 7's guard: a replay that differs is `FATAL`, and `FATAL` here means "no commands".

```
| 7 | run `replay_guard` over a bounded recent window; a mismatch is FATAL and blocks command enabling |
```

F-31 states the stake plainly — "a replay produces different read models → `REPLAY_MISMATCH`,
`FATAL`. Every historical number is suspect until resolved" — and §21's retry table adds the part
that decides this module's shape: "a differing replay is `FATAL`, **not a retry candidate**". So
nothing here retries, and :func:`require_enabled` raises rather than returning a flag a caller can
ignore. A second attempt that happened to agree would prove nothing about the third.

**What is compared, and why not the obvious thing.** The obvious check is "fold the recent window,
compare it to the live read models", and it is wrong: a bounded window starts partway through every
aggregate's sequence, so a fold of the tail alone shows gaps that are not there and would report
`STALE` for a perfectly healthy projection. :func:`replay` therefore folds *the same window twice*
and compares the two results. That is the exact property F-31 is about — `apply` being a function of
its arguments — and it is testable at startup without reading the whole log (R-14: "a full replay at
every boot is an outage").

:func:`verify` is the other direction, for a caller that already has a fingerprint it expects: the
checkpoint written by the last clean run, or a fixture's known value. Both routes end in the same
:class:`ReplayVerdict`, and :attr:`ReplayVerdict.commands_enabled` is the one boolean §24 step 7
turns on.

**A mismatch names the aggregates.** :attr:`ReplayVerdict.differing` is why: E-46 is "a replay
differs in **one** aggregate", and a mismatch reported as two whole-model hashes leaves the next
reader with "the numbers disagreed" and nowhere to look. The diff is the diagnosis, so it is carried
on the verdict and in the exception's details.

Pure: no clock, no store, no provider, no randomness. Everything is a function of the events handed
in — which is the property it exists to check, so it had better be true of the checker too.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Sequence

from ..judges.severity import Severity
from .contracts import MAX_REPLAY_WINDOW, Event, ReadModels
from .errors import ReplayMismatch
from .projections import rebuild

__all__ = [
    "MISMATCH_SEVERITY",
    "ReplayVerdict",
    "bounded_window",
    "differing",
    "fingerprint",
    "replay",
    "require_enabled",
    "verify",
]

#: `FATAL`, from B8's one severity table rather than as a local string. `SEVERITY_RULES` carries the
#: same word for the `REPLAY_MISMATCH` kind, and importing it here is what keeps the guard and the
#: alert path from disagreeing about how bad this is — §4.2 forbids rate-limiting a `FATAL` away, and
#: that protection only applies if both places agree it is one.
MISMATCH_SEVERITY = Severity.FATAL


def fingerprint(state: ReadModels) -> str:
    """The read models' byte-for-byte identity, as one hash. §5.10's comparison, named."""
    return state.fingerprint


def differing(left: ReadModels, right: ReadModels) -> tuple[str, ...]:
    """Aggregate keys whose folded state differs, including those present in only one side.

    Sorted, so a mismatch reported twice reads the same both times. An aggregate missing from one
    side is listed rather than skipped: "this aggregate did not appear in the replay" is a difference,
    and the reading that treats an absence as agreement is the one that would let a dropped event
    stream pass the guard.
    """
    keys = set(left.aggregates) | set(right.aggregates)
    return tuple(
        key for key in sorted(keys)
        if (
            key not in left.aggregates
            or key not in right.aggregates
            or left.aggregates[key].fingerprint != right.aggregates[key].fingerprint
        )
    )


@dataclass(frozen=True)
class ReplayVerdict:
    """The result of one guard run: both fingerprints, the differing aggregates, and the gate.

    Both hashes are carried even when they match. §10's row asks for "both hashes" on the event, and
    a verdict that only kept them on failure would mean the clean case has nothing to record — so a
    startup log line cannot say *which* state it verified, and the next mismatch has nothing to be
    compared against.
    """

    expected: str
    observed: str
    events: int
    window: int
    differing: tuple[str, ...] = ()
    state: ReadModels | None = None

    @property
    def matched(self) -> bool:
        return self.expected == self.observed and not self.differing

    @property
    def commands_enabled(self) -> bool:
        """§24 step 7's gate. `False` on any mismatch, with no override and no timeout."""
        return self.matched

    @property
    def severity(self) -> Severity | None:
        return None if self.matched else MISMATCH_SEVERITY

    def details(self) -> dict[str, Any]:
        """The fields a `REPLAY_MISMATCH` line carries. No values, only hashes and identifiers."""
        return {
            "expected": self.expected,
            "observed": self.observed,
            "events": self.events,
            "window": self.window,
            "differing": list(self.differing),
            "severity": None if self.matched else MISMATCH_SEVERITY.value,
        }


def bounded_window(
    events: Sequence[Event], *, limit: int = MAX_REPLAY_WINDOW
) -> tuple[Event, ...]:
    """The most recent `limit` events, as the window §24 step 7 replays.

    The tail, in the order given. Note what this window is **not** good for: folding it from zero and
    comparing the result to the live read models. Every aggregate whose earlier events fall outside
    the window would come back `STALE` — a false gap, produced by the bound rather than by the log.
    :func:`replay` avoids that by comparing two folds of this same window instead, which is the
    property F-31 actually asks about.

    `limit` is clamped to at least one event rather than refused: a startup guard configured to zero
    should verify the newest event, not silently verify nothing and report success.
    """
    size = max(1, int(limit))
    ordered = tuple(events)
    return ordered[-size:]


def replay(
    events: Sequence[Event], *, limit: int = MAX_REPLAY_WINDOW
) -> ReplayVerdict:
    """Fold the bounded window twice and compare. §24 step 7's check, and F-31's exact property.

    Two folds of one input. If `apply` reads a clock, a random source or a connection, the second
    fold differs from the first and this is where it is caught — before a screen renders a number
    from it, and with the aggregate named.
    """
    window = bounded_window(events, limit=limit)
    first = rebuild(window)
    second = rebuild(window)
    return ReplayVerdict(
        expected=first.fingerprint,
        observed=second.fingerprint,
        events=len(window),
        window=max(1, int(limit)),
        differing=differing(first, second),
        state=first,
    )


def verify(
    events: Iterable[Event],
    expected: str,
    *,
    limit: int = MAX_REPLAY_WINDOW,
    initial: ReadModels | None = None,
) -> ReplayVerdict:
    """Compare a fold of these events against a fingerprint a caller already holds.

    For the checkpoint case: the last clean run recorded a fingerprint, this run rebuilds and checks
    it. `initial` lets a bounded window be folded on top of the state the checkpoint accounts for,
    which is the only correct way to compare a *tail* to a *whole-model* fingerprint.

    `differing` is empty here by necessity — a fingerprint is not a read model, so there is nothing
    to diff against. A caller that wants the per-aggregate diagnosis keeps the previous
    :class:`ReadModels`, not just its hash, and calls :func:`differing` directly.
    """
    window = bounded_window(tuple(events), limit=limit)
    rebuilt = rebuild(window, initial=initial)
    return ReplayVerdict(
        expected=str(expected),
        observed=rebuilt.fingerprint,
        events=len(window),
        window=max(1, int(limit)),
        state=rebuilt,
    )


def require_enabled(verdict: ReplayVerdict) -> ReplayVerdict:
    """Raise :class:`~.errors.ReplayMismatch` unless the replay matched (§24 step 7, E-46).

    The literal "blocks command enabling" step. A function that returned `False` would leave the
    block to a caller's `if`, and the caller here is a startup sequence — the one place where "carry
    on and hope" is most tempting, because the alternative is a system that will not boot. That is
    the correct outcome: every historical number is unreliable until somebody looks.
    """
    if verdict.matched:
        return verdict
    raise ReplayMismatch(
        "a replay of the same events produced different read models, so apply is not a function of "
        "its arguments and every historical number is unreliable until this is resolved",
        reason_code="REPLAY_MISMATCH",
        expected=verdict.expected,
        observed=verdict.observed,
        differing=",".join(verdict.differing)[:160],
        events=verdict.events,
        severity=MISMATCH_SEVERITY.value,
    )
