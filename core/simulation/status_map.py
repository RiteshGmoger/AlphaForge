"""The eight platform statuses, and the refusal to invent a ninth (§9.6).

Pure. No clock, no database, no network — a status string in, a `Status` out, and an
exception when the string is not one of the eight `2.md:4886` documents.

Two decisions here are load-bearing.

**There is no default arm.** :func:`map_status` raises `UnknownStatus` on anything it does
not recognise. The tempting alternative — fall back to `FAIL` — files a genuinely new
platform status as a routine failure, and the run that discovered it looks like the
thousand runs that failed for ordinary reasons. A raise puts it on the quarantine board
where a human will read it.

**`WARNING` is a terminal success.** It carries an alpha id and it is never `COMPLETE`.
§8.2 calls it "a terminal success with a complaint", and §32 asserts the distinction in
four separate places because it is the single most likely status to be mishandled: every
natural spelling of "did it work?" — truthiness, `in SUCCESS`, `== "COMPLETE"`, `not in
FAILURES` — gets one of the four cases wrong. So this module exposes the four questions
separately (:func:`is_terminal`, :func:`is_success`, :func:`is_clean`, :func:`carries_alpha`)
rather than one ``ok`` predicate that would have to pick a side.

The names come from B1 (`SIMULATION_STATUSES`, `TERMINAL_STATUSES`, `SUCCESS_STATUSES`),
never from literals here — §40 greps for a status tuple spelled out in a B7 module.
"""

from __future__ import annotations

from typing import Any

from ..worldquant.capability_profile import (
    SIMULATION_STATUSES,
    SUCCESS_STATUSES,
    TERMINAL_STATUSES,
)
from .errors import UnknownStatus

#: A status is a plain ``str`` chosen from :data:`SIMULATION_STATUSES`, not an ``Enum``.
#: An enum would have to be kept in sync with B1's tuple by hand, and the failure mode of
#: that drift is a status that exists in one place and not the other.
Status = str

#: The two statuses that are terminal, unsuccessful, and *not* the platform's fault in the
#: way `ERROR` is: a cancellation is a human's decision and a timeout is the platform
#: giving up. Kept separate from `ERROR`/`FAIL` because `classify` treats them differently.
STOPPED_STATUSES: tuple[str, ...] = ("CANCELLED", "TIMEOUT")

#: In-flight, in the platform's vocabulary. Complement of :data:`TERMINAL_STATUSES` within
#: the eight, computed rather than written down so the two can never disagree.
PENDING_STATUSES: tuple[str, ...] = tuple(
    status for status in SIMULATION_STATUSES if status not in TERMINAL_STATUSES
)

#: The one status that is a success *and* carries a complaint. Named so that call sites
#: read `status == WARNING` rather than a bare string, and so a grep finds every place that
#: special-cases it.
WARNING: Status = "WARNING"
COMPLETE: Status = "COMPLETE"

#: B7's own word for a child it asked about and could not learn the outcome of (F-19, §30.5).
#: The platform never says this — which is exactly why it is defined here and not added to
#: :data:`SIMULATION_STATUSES`. :func:`map_status` must keep raising on it, because a platform
#: response carrying the literal string ``"UNKNOWN"`` *is* a ninth status and *is* news.
CHILD_UNKNOWN: Status = "UNKNOWN"

#: The vocabulary a `sim_child` row may hold: the platform's eight, plus B7's one. §30.5's
#: parent resolves to "6 COMPLETE / 1 WARNING / 1 ERROR / 1 TIMEOUT / 1 UNKNOWN" and puts ten
#: rows in the ledger, so the ninth value has to be storable somewhere.
CHILD_STATUSES: tuple[str, ...] = SIMULATION_STATUSES + (CHILD_UNKNOWN,)


def map_status(raw: Any) -> Status:
    """Normalise a platform status string, or raise `UnknownStatus`.

    Whitespace and case are normalised because a header-ish string arrives with either at
    some point and neither changes the fact being reported. Nothing else is: a status that
    is *close* to one of the eight is still not one of the eight, and guessing which one it
    meant is exactly the inference this function exists to refuse.

    ``None`` and an empty string are `UnknownStatus` too, not a pending state. A response
    with no status is a malformed response, and the caller that turns that into a
    quarantine has more context than this function does.
    """
    if raw is None:
        raise UnknownStatus("status absent", status_fp6="")
    text = str(raw).strip().upper()
    if text in SIMULATION_STATUSES:
        return text
    # The raw value is scrubbed by the exception constructor; it is still identified by
    # fingerprint so two occurrences of the same unknown status can be matched in a log.
    from .determinism import fp6

    raise UnknownStatus("unrecognised platform status", status_fp6=fp6(text))


def is_known(raw: Any) -> bool:
    """Whether :func:`map_status` would succeed. For a guard, not for control flow.

    Exists so a caller can *count* unknown statuses without a try/except around every
    read. A caller that uses this to skip the raise and carry on with a default has
    reimplemented the default arm §9.6 forbids.
    """
    return raw is not None and str(raw).strip().upper() in SIMULATION_STATUSES


def is_child_unknown(status: Any) -> bool:
    """Whether this is B7's own `UNKNOWN`, rather than one of the platform's eight.

    Every predicate below is about the platform's vocabulary and raises on anything else, so
    the two call sites that must handle a `404`-ed child — :class:`ChildResult` and the fan-out
    — ask this question *first* rather than being handed a `map_status` that quietly widened.
    """
    return status is not None and str(status).strip().upper() == CHILD_UNKNOWN


def map_child_status(raw: Any) -> Status:
    """:func:`map_status`, widened by exactly one value: B7's own `UNKNOWN` (F-19).

    A child GET that `404`s after its bounded retries is recorded as `UNKNOWN`, not `ERROR`,
    because the two license opposite decisions: an `ERROR` child is a research result with a
    location a human can act on, and an unknown child is a question still open. §30.5's parent
    ends with one of each and a ten-row ledger, so both have to be storable.

    Widening happens here and not in :func:`map_status` on purpose. The platform sending the
    string `"UNKNOWN"` is a ninth status and must still raise — this function accepts the value
    only because B7 is the one that wrote it.
    """
    if is_child_unknown(raw):
        return CHILD_UNKNOWN
    return map_status(raw)


def is_terminal(status: Status) -> bool:
    """Whether the platform is done with this simulation, successfully or not.

    This is the only question `children[]` may be trusted on (U-13): a non-terminal parent
    can still grow children, so a list read from one describes a moment that has already
    passed.
    """
    return map_status(status) in TERMINAL_STATUSES


def is_pending(status: Status) -> bool:
    """`WAITING` or `SIMULATING` — still in flight, keep polling."""
    return map_status(status) in PENDING_STATUSES


def is_success(status: Status) -> bool:
    """`COMPLETE` **or** `WARNING`: an alpha exists and quota was spent.

    `WARNING` is in here on purpose (N-23: treating it as a failure is a bug). What it is
    not is *clean* — see :func:`is_clean`.
    """
    return map_status(status) in SUCCESS_STATUSES


def is_clean(status: Status) -> bool:
    """`COMPLETE` and nothing else (N-22).

    The predicate a gate or a UI badge should use. `WARNING` is deliberately false here:
    the platform complained about something, and a surface that renders it identically to
    `COMPLETE` has thrown that complaint away.
    """
    return map_status(status) == COMPLETE


def is_warning(status: Status) -> bool:
    """`WARNING` exactly — a success that must be shown with its complaint."""
    return map_status(status) == WARNING


def is_failure(status: Status) -> bool:
    """Terminal and not a success. `WARNING` is **not** a failure."""
    mapped = map_status(status)
    return mapped in TERMINAL_STATUSES and mapped not in SUCCESS_STATUSES


def carries_alpha(status: Status) -> bool:
    """Whether an alpha id must be present for this status to be well-formed.

    True for both success statuses. A `WARNING` with no alpha id is a `MalformedResponse`
    (F-17), not a warning to shrug at — the alpha may exist unattributed, which is the one
    outcome B7 cannot recover from.
    """
    return is_success(status)


def requires_location(status: Status) -> bool:
    """Whether `location{property,line,start,end}` is expected (`2.md:4886`).

    Only `ERROR` carries it. Keeping this as a predicate rather than an ``if`` at the call
    site is what makes the "syntax triage needs no model" claim (§8.3, I1) checkable: the
    location is either present in the row or the row says the status did not offer one.
    """
    return map_status(status) == "ERROR"
