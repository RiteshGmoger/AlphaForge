"""What the Sentinel refuses, spelled as types — and most of them refuse *itself*.

Every other package in B8 raises when a caller asks for something impossible. Half of this
file raises when a caller asks the Sentinel to be useful in the wrong way: to free the slot
it just found leaked, to delete the log file it just measured, to hand a `FATAL` straight to
the control plane without the Judge seeing it. `B8.md` checklist item 49 is one sentence —
"**The Sentinel detects; it never acts directly**" — and a monitor that acts is a monitor
that can cause what it reports.

The refusals, and the failure each one prevents:

- `SentinelWouldAct` — the guard for §3.1's four must-not rows. It is raised by named
  functions in `sweeper`, `storage_watch`, `liveness` and `report` that exist **only** to
  raise, because "there is no such function" is invisible to a reader and a function that
  says why there is no such function is not. §32 cases 155-157 and 166 are all this error.
- `BaselineAbsent` — a growth watch asked for a comparison it has no baseline for. E-39: the
  first-ever sweep emits one `ROUTINE` finding saying "not watching yet" and **no alarm**,
  because "the database grew 400%" measured against nothing is a false alarm that trains an
  operator to ignore the next one.
- `UnitMismatch` — a reading in bytes compared against a baseline in rows. Both are numbers
  and the division would succeed; the ratio would be meaningless and would look exactly like
  a real one.
- `ThresholdUnknown` — a watch asking for a threshold `thresholds.py` does not carry. §3.1:
  "thresholds scattered across watchers are thresholds nobody can review", so a watch cannot
  fall back to a literal of its own.
- `FindingMalformed` — a finding with no `threshold_source` (§6.4, case 162), or a `CLEAR`
  that measured nothing (case 159). Both are also `CHECK`s on `sn_finding`; this is the
  application half of §7.2's deliberate duplication.
- `SweepIntervalTooSmall` — §28: the sweep interval is "configurable, with a floor", because
  "a sweep that runs continuously is itself a load problem" and the Sentinel would then be
  the load it reports.

`B8Error` is the base, so every one of these scrubs its message the same way (I7).
"""

from __future__ import annotations

from ..b8_errors import B8Error

__all__ = [
    "BaselineAbsent",
    "FindingMalformed",
    "SentinelError",
    "SentinelWouldAct",
    "SweepIntervalTooSmall",
    "ThresholdUnknown",
    "UnitMismatch",
]


class SentinelError(B8Error):
    """Base for everything the Sentinel refuses.

    Separate from `JudgeError` even though findings go to the Judge: a watch declining to
    measure is a different event for an operator than a Judge declining to pass, and a
    single ``except`` catching both would file them under one heading.
    """

    code = "SENTINEL_ERROR"


class SentinelWouldAct(SentinelError):
    """Something asked the Sentinel to do rather than to report (§3.1, checklist 49, S-19).

    Raised by functions whose whole body is this raise. That is deliberate: §3.1's must-not
    rows say `sweeper.py` must not "act on a finding", `storage_watch.py` must not "delete
    anything", `liveness.py` must not "free a slot or requeue a job" and `report.py` must not
    "route around the Judge to the control plane". An absent function communicates none of
    that to a reader adding a feature under time pressure; a function named
    `refuse_to_free_a_slot` that raises with §30.6's sentence in it does.

    Carries ``action`` and ``target`` so the audit trail says what was attempted on what.
    """

    code = "SENTINEL_WOULD_ACT"


class BaselineAbsent(SentinelError):
    """A growth comparison was required and no baseline exists for that target (E-39).

    Raised only by the ``require_*`` route. The ordinary route returns one `ROUTINE` finding
    saying the target is not being watched yet, because §8.5 starts the watch state machine
    at `BASELINE_ABSENT` and a first run that alarmed on everything would be indistinguishable
    from a first run that found everything broken.
    """

    code = "BASELINE_ABSENT"


class UnitMismatch(SentinelError):
    """A reading and its baseline are not measurements of the same thing.

    Bytes against rows divides cleanly and means nothing. Refused rather than compared
    because the resulting ratio would be a number with a threshold beside it and a
    `threshold_source` claiming provenance, which is the exact shape of a finding an operator
    would act on.
    """

    code = "UNIT_MISMATCH"


class ThresholdUnknown(SentinelError):
    """A watch asked for a threshold that `thresholds.py` does not carry.

    §3.1's reason for that file existing: "thresholds scattered across watchers are
    thresholds nobody can review". So there is no fallback here — a watch that cannot find
    its number stops, and the missing name goes in the message rather than a literal going
    into the watch.
    """

    code = "THRESHOLD_UNKNOWN"


class FindingMalformed(SentinelError):
    """A finding that could not be recorded honestly (§6.4).

    Two shapes, both also `CHECK`s on `sn_finding`: a missing `threshold_source`, which is
    what makes an `UNMEASURED` threshold visible as one (case 162); and a `CLEAR` with
    ``measured=None``, which claims a watch looked and found nothing when the watch did not
    look at all (case 159, F-26).
    """

    code = "FINDING_MALFORMED"


class SweepIntervalTooSmall(SentinelError):
    """§28's floor on the sweep interval, enforced rather than documented.

    "A sweep that runs continuously is itself a load problem", and §27 records a sweep as
    `[UNMEASURED]` and "the most likely source of surprise" because it touches the filesystem
    and every table. A configurable interval with no floor is one config edit away from the
    monitor being the outage.
    """

    code = "SWEEP_INTERVAL_TOO_SMALL"
