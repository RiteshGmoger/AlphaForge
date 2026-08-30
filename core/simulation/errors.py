"""Typed, credential-safe B7 refusals.

Every exception in B7 lives here, and every one of them carries a reason code and
identifiers only (S-8). No response body, no headers, no URL, no payload, and no
platform text beyond what :func:`~core.evidence.redaction.scrub` allows — enforced in
the constructor rather than trusted to each ``raise`` site, because there are dozens of
raise sites and one of them will eventually be written in a hurry.

The base class exists mostly to make two properties true everywhere at once: a
formatted traceback contains no credential (SEC-06), and the ``details`` mapping is safe
to paste into a bug report (SEC-02). The second one is the practical test — §19's last
rule says if a reviewer cannot paste a journal row into a bug report safely, the design
is wrong, and the same standard applies to the exception that reports the failure.

Naming follows `B7_EXPANDED.md` §34: each negative test names the refusal it expects, so
the class names are part of the contract rather than an implementation choice.
"""

from __future__ import annotations

from typing import Any

from ..evidence.redaction import scrub


class SimulationError(Exception):
    """Base B7 refusal. ``reason_code`` is what a UI renders and a log line carries."""

    code = "SIMULATION_ERROR"

    def __init__(self, message: str = "", *, reason_code: str | None = None, **details: Any) -> None:
        self.reason_code = str(reason_code or self.code)
        self.details: dict[str, str] = {str(key): scrub(item) for key, item in details.items()}
        super().__init__(scrub(message) or self.reason_code)

    def __repr__(self) -> str:
        return f"{type(self).__name__}(reason_code={self.reason_code!r}, message={str(self)!r})"

    def ui_error(self) -> dict[str, str]:
        """§15 rule 9's sibling: the UI gets a reason code, never a traceback."""
        return {"reason_code": self.reason_code, "message": str(self), **self.details}


# -- shape and grouping (N-01…N-07) ------------------------------------------

class MultisimSizeError(SimulationError):
    """A batch outside 2..10 tried to use the array path, or 0 children were packed.

    Both directions matter. Eleven is the one that could cost the account (U-1: the cap
    is documented and deliberately never probed), and one is the one that would fail
    silently — the platform rejects a one-element array, and the single-object path
    exists precisely for that case.
    """

    code = "MULTISIM_SIZE"


class SharedSettingsViolation(SimulationError):
    """Two children in one parent disagree on a setting the platform shares.

    Always names the offending setting, because the useful half of this error is *which*
    one: `universe` is deliberately **not** in the shared set (U-5), and a version of
    this check that included it would break the platform's own recommended robustness
    sweep while looking more careful.
    """

    code = "SHARED_SETTINGS_VIOLATION"


# -- journal and transactions (N-08…N-14) ------------------------------------

class JournalMissing(SimulationError):
    """A POST was attempted with no committed `INTENT` row to attribute it to."""

    code = "JOURNAL_MISSING"


class JournalStateError(SimulationError):
    """An illegal journal transition, or a second POST of a key already resolved."""

    code = "JOURNAL_STATE"


class SubmissionAlreadyOpen(SimulationError):
    """Another attempt for this `idempotency_key` is still non-terminal (§23.4)."""

    code = "SUBMISSION_ALREADY_OPEN"


class TransactionBoundaryViolation(SimulationError):
    """An HTTP or model call was attempted inside an open transaction (§23.2).

    Raised by the guard rather than discovered as a latency problem: a POST inside
    ``BEGIN IMMEDIATE`` blocks every other writer for the whole request, and a crash
    rolls back the intent while leaving the simulation running.
    """

    code = "TRANSACTION_BOUNDARY"


# -- unknown state (N-15…N-18) -----------------------------------------------

class EvidenceRequired(SimulationError):
    """A quarantine resolution arrived without a platform read or a named human.

    There is no third mechanism and no timer (§25). An unknown that expires into
    "probably fine" is how a duplicate alpha enters the account, and a duplicate alpha
    cannot be deleted.
    """

    code = "EVIDENCE_REQUIRED"


class ReservationReleaseRefused(SimulationError):
    """A release was attempted against a state that is not provably terminal (F-5)."""

    code = "RESERVATION_RELEASE_REFUSED"


# -- polling (N-19…N-25) -----------------------------------------------------

class RetryAfterViolation(SimulationError):
    """A poll interval shorter than the platform asked for was requested.

    `2.md:4870` makes the header mandatory, so this is a compliance refusal rather than a
    tuning guard: polling faster is the "overburden" prohibition, and the fact that the
    shorter value came from the platform's own later response does not licence it (F-12).
    """

    code = "RETRY_AFTER_VIOLATION"


class UnknownStatus(SimulationError):
    """A status string outside the documented eight (F-13).

    Raising is the whole point. A ninth status appearing on the platform is news, and a
    default arm that mapped it to `FAIL` would file that news as a routine failure.
    """

    code = "UNKNOWN_STATUS"


class ChildrenNotFinal(SimulationError):
    """``children[]`` was read from a parent that is not terminal (U-13, N-24)."""

    code = "CHILDREN_NOT_FINAL"


class MalformedResponse(SimulationError):
    """The platform said something structurally impossible (S-9, F-9, F-17, F-18).

    Never a truncation and never a partial accept: a response with more children than the
    batch had, or a `WARNING` with no alpha id, describes a world we cannot reason about,
    and the safe reading is that something may exist unattributed → quarantine.
    """

    code = "MALFORMED_RESPONSE"


class ChildCountMismatch(MalformedResponse):
    """``children[]`` is longer or shorter than the batch that produced it."""

    code = "CHILD_COUNT_MISMATCH"


class ResponseTooLarge(MalformedResponse):
    """An ingest size cap was exceeded (S-9, SEC-21, A-9).

    The bound is on the *decompressed* size, because a bound on the compressed size is
    not a bound at all.
    """

    code = "RESPONSE_TOO_LARGE"


# -- shrink (N-27…N-29) ------------------------------------------------------

class ShrinkLadderViolation(SimulationError):
    """A shrink to zero, a shrink upward, or a retry reusing the pre-shrink key.

    All three are the same mistake wearing different clothes: they make a *different*
    submission look like the same one. Upward movement is also limit probing (§29).
    """

    code = "SHRINK_LADDER_VIOLATION"


# -- evidence (N-30…N-34, N-41, N-42) ---------------------------------------

class PacketFieldMissing(SimulationError):
    """A packet was built without a field whose absence is meaningful (F-24).

    ``simulation_path`` is the canonical case. Defaulting it to `REMOTE_API` would make a
    local result promotable by omission, which is exactly what I8 exists to prevent.
    """

    code = "PACKET_FIELD_MISSING"


class CorrelationBasisError(SimulationError):
    """Correlation was asked for on anything but `daily-pnl` (`2.md:3077`, N-32).

    Refused at construction rather than downstream: a cumulative series carries a trend
    that inflates correlation, and a correlation number computed on the wrong basis is
    worse than no number because it looks usable.
    """

    code = "CORRELATION_BASIS"


class DeterminismViolation(SimulationError):
    """A recomputed hash disagreed with a stored one (F-26, N-42, N-52).

    Carries fingerprints, never the hashes themselves, and never repairs anything. The
    stored hash stays exactly as it is: every council verdict that cited it cited *that*
    value, and overwriting it would silently rewrite the evidence those verdicts rest on.
    """

    code = "DETERMINISM_VIOLATION"


# -- ledger and governance (N-38…N-40, N-43…N-51) ---------------------------

class LedgerRequired(SimulationError):
    """A child resolved, or a screen ran, without a statistical attempt row (I3).

    This is the free-compute trap's tripwire. Ten thousand unrecorded local screens make
    every Deflated Sharpe on the survivors invalid — not by breaking a platform rule, but
    by producing research that looks rigorous and is not.
    """

    code = "LEDGER_REQUIRED"


class QuartermasterBypass(SimulationError):
    """Something tried to reach the platform without going through B3 (I2, N-44)."""

    code = "QUARTERMASTER_BYPASS"


class PreregRequired(SimulationError):
    """A campaign was started without a frozen preregistration (N-50)."""

    code = "PREREG_REQUIRED"


class AuthorizationDenied(SimulationError):
    """A §18 "nobody" action was attempted, by any caller including an admin-shaped one.

    None of those rows has a config key, a feature flag, or an override. The absence of
    the mechanism is the enforcement; this class is what the absence sounds like.
    """

    code = "AUTHORIZATION_DENIED"


class AuditRequired(SimulationError):
    """A human override arrived without a named ``human_id`` and a reason (SEC-24)."""

    code = "AUDIT_REQUIRED"


class AuthRequired(SimulationError):
    """A `401`/`403` reached a B7 read, and B7 is not allowed to do anything about it.

    §19 rule 7 spells out both halves: B7 never authenticates, re-authenticates, or refreshes
    a session, and an `AUTH_REQUIRED` becomes a `RETRYABLE`-classified hold surfaced to the
    operator. So this is a refusal rather than a status: the alternative is recording the
    platform's "who are you?" as a research outcome, which would file a finished simulation as
    permanently unreadable when the only broken thing was our session.

    Nothing about the *simulation* is asserted by raising this, which is why it opens no
    quarantine and takes no journal edge. The work is re-runnable the moment B2 fixes the
    session; a quarantine would additionally block a resubmission that was never needed.
    """

    code = "AUTH_REQUIRED"


# -- startup and lifecycle (§24 steps 1-2, F-35) -----------------------------
#
# §34 does not name these three, because they are not things a caller does wrong — they
# are conditions under which B7 declines to run at all. They still live here so that the
# "every B7 refusal is a SimulationError" property in §35.2's shape test holds without an
# exception list.

class ForeignKeysDisabled(SimulationError):
    """``PRAGMA foreign_keys`` read back off (§24 step 1).

    Read back rather than assumed: the pragma is per-connection and silently ignored on a
    build without foreign-key support, so setting it proves nothing. With it off, a child
    row can outlive its parent and the schema's shape stops being an argument about the
    data.
    """

    code = "FOREIGN_KEYS_DISABLED"


class SchemaIncomplete(SimulationError):
    """A table, trigger, or index is missing at startup (§24 step 2).

    Names what is missing, and refuses rather than creating it. A missing
    ``trg_ev_packet_no_update`` means packet immutability was enforced by nothing for as
    long as it was absent, so every packet written in that window is suspect — installing
    the trigger now would hide exactly the fact a reviewer needs.
    """

    code = "SCHEMA_INCOMPLETE"


class ClockSkew(SimulationError):
    """A timestamp moved backwards where B7 reasons about elapsed time (F-35, E-36).

    B7's staleness and poll-ceiling checks are the only places a clock decides anything,
    and a wall clock stepping backwards there would read as "no time has passed" forever.
    Refusing is the conservative branch: a stalled poll that is *reported* beats one that
    is silently never retried.
    """

    code = "CLOCK_SKEW"


class Cancelled(SimulationError):
    """A human cancelled the hypothesis while this unit of work was in flight.

    Not a failure, and deliberately not silent. The loops that raise it — polling, child
    fan-out, record-set fetching — are all *reads*, so stopping one is always safe; what
    is not safe is stopping without saying so, because an in-flight parent still has a
    reservation held against it and a resolution nobody has read yet.
    """

    code = "CANCELLED"
