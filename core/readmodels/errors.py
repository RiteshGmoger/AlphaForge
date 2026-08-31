"""What a read model refuses, and the one refusal that is `FATAL` rather than a decision.

Every other package in B8 refuses things a human asked for: a denied tool, an unauthorised
override, a candidate that cannot be judged. This package mostly refuses things *about itself* —
an impure `apply`, a replay that came back different — and the distinction matters for how each
one is handled. `B8_EXPANDED.md` §20's asymmetry: a refusal is a recorded outcome to be shown to
a human; a defect is something to fix. Most of the family below is the second kind wearing the
first kind's clothes, on purpose, so that a defect in a projection surfaces as a named event with
identifiers in it rather than as a stack trace in a log nobody reads.

The family, and the failure each one prevents:

- :class:`ReplayMismatch` — F-31, and the only `FATAL` in this file. "A replay that differs means
  `apply` is impure, which means every historical number is unreliable" (§5.10). §24 step 7 runs a
  bounded replay at startup and blocks command enabling on a mismatch, so this class is what that
  step raises — it carries both fingerprints because the diff is the whole diagnosis.
- :class:`ProjectionImpure` — the check §9.9 asks for, as a refusal: "`apply` takes no clock and no
  connection." Raised by the guard that scans this package's own import graph, so a `datetime.now`
  added to a projection fails a test rather than producing a read model that is different every
  time it is built.
- :class:`EventOutOfOrder` — E-43. An event whose sequence is behind what the aggregate has already
  applied. Not raised on arrival — §5.10 wants that aggregate marked `STALE`, not the fold aborted —
  so this is for the case a caller asks `apply` to go *backwards*, which is an un-application and
  has no meaning in an append-only fold.
- :class:`AggregateStale` — the named refusal for "a caller asked for a number this aggregate cannot
  supply". Distinct from returning `STALE`, and both exist: the *state* is what the UI renders, and
  the *refusal* is what a caller gets if it tries to read a value out of a stale aggregate anyway.
  R-8 is the reason both are needed — "a zero where an unknown belongs is indistinguishable from a
  real zero, forever."
- :class:`FabricatedNumber` — test 207 and rule 4 of §15. A read-model field that has a number
  without the events to support it. Raised by the DTO builder against its own output, which is the
  only place that can tell a measured zero from an absent one.
- :class:`ProviderContractBroken` — case 206: "protocol conformance, not duck typing by luck". B2's
  `ReadModelProvider` is a `Protocol` with eighteen methods; a `runtime_checkable` `isinstance` check
  only verifies the *names* exist, so the adapter checks itself against the protocol's members and
  raises this when one is missing or is not callable.
- :class:`CursorInvalid` — the refresh feed's refusal. §28 forbids pushing unbounded history to the
  UI, so a cursor that asks for everything, or that asks for a window past the bound, is refused
  rather than served — a feed that quietly capped would make "the UI is behind" indistinguishable
  from "the UI is caught up".

Two things deliberately **not** here.

`STALE` and `UNKNOWN` are not exceptions. They are the values §5.10 wants reaching the UI *as
themselves*, and an exception is how a state becomes an error page. :class:`~.contracts.Freshness`
carries them.

A read model that has no events for an aggregate is not an error either. It is `UNKNOWN`, which is
F-33's whole point — distinct from `STALE`, and distinct from empty.
"""

from __future__ import annotations

from ..b8_errors import B8Error

__all__ = [
    "AggregateStale",
    "CursorInvalid",
    "EventOutOfOrder",
    "FabricatedNumber",
    "ProjectionImpure",
    "ProviderContractBroken",
    "ReadModelError",
    "ReplayMismatch",
]


class ReadModelError(B8Error):
    """Base for every refusal in `core/readmodels`.

    Its own family because a read-model refusal is read by a different person than a gate's. A
    `GateError` says something about a candidate; these say something about whether the numbers on
    the screen can be trusted at all.
    """

    code = "READ_MODEL_ERROR"


class ReplayMismatch(ReadModelError):
    """A replay reproduced different read models from the same events (F-31, §5.10, §24 step 7).

    `FATAL`, and the word is load-bearing: this is not a retry candidate. §21's table lists a replay
    as "pure; a differing replay is `FATAL`, not a retry candidate", because a second attempt that
    happens to agree with the first proves nothing about the third.

    Carries both fingerprints. A mismatch reported without them leaves the next reader with "the
    numbers disagreed" and no way to find out how.
    """

    code = "REPLAY_MISMATCH"


class ProjectionImpure(ReadModelError):
    """`apply` reached a clock, a connection, or a random source (§9.9, case 198).

    Raised by this package's own structural guard rather than at runtime. A projection that reads a
    clock produces a read model that differs on every rebuild, which presents as a `REPLAY_MISMATCH`
    — the same symptom as a genuine data problem, discovered later and much harder.
    """

    code = "PROJECTION_IMPURE"


class EventOutOfOrder(ReadModelError):
    """A fold was asked to apply an event behind the sequence already applied (E-43).

    Note what this is *not*: an out-of-order arrival is handled by marking the aggregate `STALE`
    until the gap fills, per E-43, and that path returns a state rather than raising. This is the
    stricter case — a caller explicitly rewinding an append-only fold, which would un-apply an event
    and leave a state no event stream can account for.
    """

    code = "EVENT_OUT_OF_ORDER"


class AggregateStale(ReadModelError):
    """A value was read out of an aggregate that is `STALE` or `UNKNOWN` (R-8, rule 4 of §15).

    The state reaches the UI as itself; this refusal is what stops a *caller* from treating it as
    zero. Both are needed because the dangerous path is not the screen that renders `STALE` — it is
    the code that adds up a column and gets a plausible total.
    """

    code = "AGGREGATE_STALE"


class FabricatedNumber(ReadModelError):
    """A read-model field carries a number its events do not support (test 207, R-8).

    Checked against the built DTO rather than against the intention upstream of it, following
    `context_builder.serialise`: the row that is about to be rendered is the only artefact that can
    be examined for a number nobody measured.
    """

    code = "FABRICATED_NUMBER"


class ProviderContractBroken(ReadModelError):
    """The adapter does not satisfy B2's `ReadModelProvider` (case 206).

    §2.1's trap, in the other direction: "change the protocol to fit the adapter" is the mistake, and
    the defence is an adapter that checks itself against the protocol's own member list. A missing
    method found here is found before a screen renders; found later, it is an `AttributeError` in a
    UI callback.
    """

    code = "PROVIDER_CONTRACT_BROKEN"


class CursorInvalid(ReadModelError):
    """A refresh cursor that asks for unbounded or backwards history (§28, §3.1's feed rule).

    Refused rather than capped. A feed that silently trimmed would make a UI that is thousands of
    events behind look exactly like a UI that is up to date, which is rule 4 of §15 defeated by the
    transport instead of by the projection.
    """

    code = "CURSOR_INVALID"
