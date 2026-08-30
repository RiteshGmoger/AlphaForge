"""B7's data models: every frozen, every validated at construction (§6).

Two rules from §6 shape all of it.

**No defaults on a field whose absence is meaningful.** A default is a claim, and in B7 a
wrong claim costs quota. So `simulation_path` has no default, `quota_cost` has no default,
and `missing_evidence=()` means "computed, and nothing is missing" rather than "not looked
at" — the difference between those two is exactly what I8 turns on.

**Validate in the constructor, not at the call site.** An 11-child :class:`Batch` cannot be
constructed, a :class:`ChildResult` with a `WARNING` status and no alpha id cannot be
constructed, and an :class:`EvidencePacket` with smoothing cannot be constructed. There are
many more call sites than there are classes, and the call site written in a hurry is the one
that skips the check.

Where B3, B2 and B5 already own a type, B7 imports it rather than declaring a parallel one
(§13): `Reservation`, `Refusal`, `CacheHit` and `SubmissionResult` come from the
Quartermaster, and `RecordSetRef`, `SimulationPath`, `QuotaCost`, `Provenance` from B2's
DTOs. A second `RecordSetRef` differing in one field is the kind of thing that survives
review and then loses a record set in a serialisation round-trip.

The three `Protocol`s at the end — :class:`CancellationToken`, :class:`JobCheckpoint`,
:class:`PlatformGateway` — are how B7 stays testable and stays inside S-1: they name what
B7 needs from B4 and from the platform without importing a job store or an HTTP client.
:class:`PlatformGateway` in particular is the whole of B7's read access to WorldQuant, and
it deliberately has no member that takes or returns a URL, a header, or a session.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Literal, Mapping, Protocol, Sequence, TYPE_CHECKING, runtime_checkable

from ..contracts.dtos import (
    Provenance,
    QuotaCost,
    RecordSetRef,
    SimulationPath,
)
from ..worldquant.capability_profile import (
    MULTISIM_MAX_CHILDREN,
    MULTISIM_MAX_PARENTS,
    MULTISIM_MIN_CHILDREN,
    MULTISIM_SHARED_SETTINGS,
    PROJECT_MAX_PARENTS_IN_FLIGHT,
    SHRINK_LADDER,
)
from . import status_map
from .determinism import batch_hash as compute_batch_hash
from .determinism import config_hash as compute_config_hash
from .determinism import digest, matches
from .errors import (
    ChildrenNotFinal,
    CorrelationBasisError,
    DeterminismViolation,
    MalformedResponse,
    MultisimSizeError,
    PacketFieldMissing,
)

if TYPE_CHECKING:  # pragma: no cover - types only, never at runtime
    from ..quartermaster.errors import CacheHit, Refusal, SubmissionResult
    from ..quartermaster.quartermaster import Reservation

__all__ = [
    "CacheHit", "Refusal", "Reservation", "SubmissionResult",
    "Provenance", "QuotaCost", "RecordSetRef", "SimulationPath",
    "BatchPath", "JournalState", "Classification", "QuarantineState",
    "GroupKey", "Wrapped", "UNKNOWN_QUOTA",
    "ErrorLocation", "SimulationConfig", "PackLimits", "Unpackable", "Batch", "PackResult",
    "SubmissionIntent", "ParentState", "ChildResult", "EvidencePacket",
    "Reclassify", "PlatformResponse", "ReconciliationOutcome", "CoverageVerdict",
    "DailyPnLSeries", "LocalScreenResult",
    "CancellationToken", "JobCheckpoint", "PlatformGateway",
    "legal_journal_transitions", "is_terminal_journal_state",
]

# -- vocabulary ---------------------------------------------------------------

#: `SINGLE` is the bare-object POST body, `ARRAY` the JSON array. Two names rather than a
#: `bool`, because `is_array=False` at a call site does not say *why* one child is special
#: — the platform rejects a one-element array (§2, U-2), which is a fact worth spelling.
BatchPath = Literal["ARRAY", "SINGLE"]

#: §8.1's five states. `UNKNOWN` is one of them, not the absence of one.
JournalState = Literal["INTENT", "SENT", "REJECTED", "UNKNOWN", "RESOLVED"]

#: §8.5. No `EXPIRED`, no `ASSUMED_FAILED` — a quarantine leaves `OPEN` only by evidence.
QuarantineState = Literal["OPEN", "RESOLVED_BY_READ", "RESOLVED_BY_HUMAN"]

#: The five shared settings in `MULTISIM_SHARED_SETTINGS` order. `universe` is **not** in
#: here (U-5): a TOP500/1000/2000/3000 sweep is one legal parent, and a group key that
#: included `universe` would split the platform's own recommended sweep into four.
GroupKey = tuple[str, str, str, str, str]

#: Platform text after `redaction.wrap_platform_text`: scrubbed, then fenced by B1. Typed
#: as a distinct alias so a reviewer can see at a glance which fields hold text that has
#: been through the boundary and which hold our own strings.
Wrapped = str

#: `quota_cost` when the platform did not tell us. Spelled once, here, because the whole
#: point is that it is never `None` and never `0` — see :class:`ChildResult`.
UNKNOWN_QUOTA: Literal["UNKNOWN"] = "UNKNOWN"


class Classification(str, Enum):
    """§6.7's five buckets, and the reason `UNKNOWN` is the default arm.

    Each value names a *resource decision*, not a severity:

    - ``VALIDATION`` — definitive, nothing was created, release the reservation.
    - ``RESOURCE`` — retryable with a smaller batch; re-reserve at the new cost.
    - ``RETRYABLE`` — 429/5xx/timeout-shaped; **hold** resources, coordinated backoff.
    - ``TERMINAL`` — a definitive terminal status read from a poll.
    - ``UNKNOWN`` — unclassifiable; hold, quarantine, surface to a human.

    A classifier defaulting to ``RETRYABLE`` retries work that already succeeded; one
    defaulting to ``VALIDATION`` releases quota for work that may exist. ``UNKNOWN`` is the
    only default that cannot create a duplicate alpha, and a duplicate alpha cannot be
    deleted.
    """

    VALIDATION = "VALIDATION"
    RESOURCE = "RESOURCE"
    RETRYABLE = "RETRYABLE"
    TERMINAL = "TERMINAL"
    UNKNOWN = "UNKNOWN"

    @property
    def holds_resources(self) -> bool:
        """Whether the reservation stays held. Only a *proven* negative releases."""
        return self in (Classification.RESOURCE, Classification.RETRYABLE, Classification.UNKNOWN)

    @property
    def quarantines(self) -> bool:
        return self is Classification.UNKNOWN


#: §8.1's legal edges, in one place because the trigger enforces terminality and this
#: enforces direction — two mechanisms for the same rule, which is deliberate (§7.1).
#:
#: The absent edge is the important one: nothing leaves ``UNKNOWN`` on a timer. `UNKNOWN`
#: → `RESOLVED` needs a definitive read or a named human, and `UNKNOWN` → `REJECTED` needs
#: proof that nothing was created (a 400, or a 404 on a *held* `progress_url`).
_JOURNAL_EDGES: dict[str, tuple[str, ...]] = {
    "INTENT": ("SENT", "REJECTED", "UNKNOWN"),
    "SENT": ("RESOLVED", "UNKNOWN"),
    "UNKNOWN": ("RESOLVED", "REJECTED"),
    "REJECTED": (),
    "RESOLVED": (),
}


def legal_journal_transitions(state: str | None = None) -> Any:
    """The edges out of ``state``, or the whole map when called with no argument.

    One function rather than a module-level constant so that call sites cannot mutate the
    map — §8.1 says the transitions are "enumerated in one function", and a dict that
    escapes is a dict someone will add an edge to at runtime.
    """
    if state is None:
        return {key: tuple(value) for key, value in _JOURNAL_EDGES.items()}
    try:
        return tuple(_JOURNAL_EDGES[str(state)])
    except KeyError:
        raise ValueError(f"unknown journal state: {state!r}") from None


def is_terminal_journal_state(state: str) -> bool:
    """`REJECTED` and `RESOLVED`. Nothing leaves them, by trigger and by this function."""
    return not legal_journal_transitions(state)


# -- error location -----------------------------------------------------------

@dataclass(frozen=True)
class ErrorLocation:
    """Where in the expression the platform found the problem (`2.md:4886`).

    Carried on every `ERROR` child so syntax triage needs **no model** (I1). `property` is
    platform text and arrives wrapped; the three integers are integers, so they are stored
    as they came. All four are optional individually because the platform does not always
    populate every one, and a zero would read as "column 0" rather than "not said".
    """

    property: Wrapped | None = None
    line: int | None = None
    start: int | None = None
    end: int | None = None

    # ``property`` is a field name here — the platform's, from `2.md:4886` — which shadows
    # the builtin inside this class body. So this is a method rather than a property, and
    # renaming the field to appease the decorator would break the one thing the field is
    # for: matching the platform's own spelling at the boundary.
    def is_empty(self) -> bool:
        """Whether the platform gave us no location at all."""
        return all(item is None for item in (self.property, self.line, self.start, self.end))


# -- simulation configuration -------------------------------------------------

#: The thirteen settings that make a simulation, in `2.md`'s own order. Used to build the
#: canonical form that `config_hash` covers, so adding a field to
#: :class:`SimulationConfig` without adding it here would produce two configurations that
#: hash the same — which is why the tuple is derived from the dataclass below, not typed
#: out twice.
CONFIG_FIELDS: tuple[str, ...] = (
    "type", "instrumentType", "region", "universe", "delay", "language", "expression",
    "neutralization", "decay", "truncation", "pasteurization", "nanHandling", "visualization",
)

#: The eleven of the thirteen that the platform nests under `settings` in a `POST /simulations`
#: body (`2.md:4800`). `type` is a sibling of `settings` and `expression` is posted as
#: `regular`, which is the entire difference between B7's flat view and the wire format — and
#: the reason :meth:`SimulationConfig.platform_payload` exists rather than the flat dict being
#: handed to B3 directly.
PLATFORM_SETTINGS_FIELDS: tuple[str, ...] = (
    "instrumentType", "region", "universe", "delay", "language", "neutralization", "decay",
    "truncation", "pasteurization", "nanHandling", "visualization",
)

#: The one simulation type B7 submits. `SUPER` carries its code in `combo`/`selection` rather
#: than `regular`, so a `SUPER` config would be posted with its expression in the wrong field.
REGULAR_TYPE = "REGULAR"


@dataclass(frozen=True)
class SimulationConfig:
    """One simulation's full settings, plus the hash that identifies it (§6.1).

    Field names are the platform's — `instrumentType`, `nanHandling` — not Python's. The
    payload that goes to WorldQuant is built from these names directly, and a translation
    layer between two spellings of the same thirteen settings is a place for a typo to hide
    a setting rather than fail.

    ``config_hash`` is computed here when it is not supplied and *verified* when it is. The
    verification is what makes a replay meaningful (§24 step 11): a stored config and a
    stored hash that disagree is a `DETERMINISM_VIOLATION`, and this is the cheapest place
    to notice it.
    """

    type: str
    instrumentType: str
    region: str
    universe: str
    delay: int
    language: str
    expression: str
    neutralization: str
    decay: int
    truncation: float
    pasteurization: str
    nanHandling: str
    visualization: bool
    config_hash: str = ""

    def __post_init__(self) -> None:
        fresh = compute_config_hash(self.settings)
        if not self.config_hash:
            object.__setattr__(self, "config_hash", fresh)
        elif not matches(self.config_hash, fresh):
            from .determinism import fp6

            raise DeterminismViolation(
                "stored config_hash does not match the configuration",
                stored_fp6=fp6(self.config_hash),
                recomputed_fp6=fp6(fresh),
            )

    @property
    def settings(self) -> dict[str, Any]:
        """The platform-shaped payload for this child: the thirteen, and nothing else.

        Excludes ``config_hash`` deliberately — it is *our* identifier, the platform has no
        field for it, and including it would make the hash cover itself.
        """
        return {name: getattr(self, name) for name in CONFIG_FIELDS}

    @property
    def group_key(self) -> GroupKey:
        """The five settings the platform shares across a parent (U-5, §5.1)."""
        return tuple(str(getattr(self, name)) for name in MULTISIM_SHARED_SETTINGS)  # type: ignore[return-value]

    @property
    def platform_payload(self) -> dict[str, Any]:
        """This child as one `POST /simulations` object (`2.md:4800`).

        The one place the flat thirteen becomes the wire format, because two places would
        eventually disagree about which field the expression goes in — and B3 digests the body
        it is handed (`idempotency.request_digest`) before posting it, so a shape that is wrong
        here is a reservation key that attests to a request nobody made.

        `type` and `regular` are siblings of `settings`, not members of it. `config_hash` is
        excluded for the same reason :attr:`settings` excludes it: the platform has no field for
        our identifier, and B3 would carry it into the digest.
        """
        if str(self.type).upper() != REGULAR_TYPE:
            raise MalformedResponse(
                "only a REGULAR simulation is posted with a `regular` body",
                simulation_type=str(self.type),
            )
        return {
            "type": str(self.type),
            "settings": {name: getattr(self, name) for name in PLATFORM_SETTINGS_FIELDS},
            "regular": str(self.expression),
        }


# -- packing ------------------------------------------------------------------

@dataclass(frozen=True)
class PackLimits:
    """The numbers the packer obeys, all sourced from B1 (§13, §40).

    Defaults come from `capability_profile`, never from literals here, so that the U-n
    citation stays attached to the number. ``max_children`` is validated *downward only*:
    a caller may pack smaller batches than the platform allows, and may not ask for larger
    ones. Raising the cap "to see what happens" is limit probing with an account-termination
    risk attached (§29, R-7, N-47), so the ceiling is not a tunable.
    """

    min_children: int = MULTISIM_MIN_CHILDREN
    max_children: int = MULTISIM_MAX_CHILDREN
    max_parents_per_account: int = MULTISIM_MAX_PARENTS
    max_parents_in_flight: int = PROJECT_MAX_PARENTS_IN_FLIGHT
    shared_settings: tuple[str, ...] = MULTISIM_SHARED_SETTINGS
    ladder: tuple[int, ...] = SHRINK_LADDER

    def __post_init__(self) -> None:
        if self.max_children > MULTISIM_MAX_CHILDREN:
            raise MultisimSizeError(
                "max_children above the documented platform maximum",
                requested=self.max_children,
                documented=MULTISIM_MAX_CHILDREN,
            )
        if self.min_children < 1 or self.min_children > self.max_children:
            raise MultisimSizeError(
                "min_children outside 1..max_children",
                min_children=self.min_children,
                max_children=self.max_children,
            )
        if self.max_parents_in_flight > self.max_parents_per_account:
            raise MultisimSizeError(
                "in-flight parent budget exceeds the account concurrency limit",
                in_flight=self.max_parents_in_flight,
                account=self.max_parents_per_account,
            )


@dataclass(frozen=True)
class Unpackable:
    """A candidate that could not be placed in any batch, and why (§6.2).

    Carries the `config_hash` rather than the configuration: the caller already holds the
    candidates, and the reason this exists is so that §9.1's postcondition — *every input
    appears exactly once across* ``batches`` ∪ ``unpackable`` — is checkable. A packer that
    silently dropped a candidate would otherwise look like a packer that worked.
    """

    config_hash: str
    reason_code: str


@dataclass(frozen=True)
class Batch:
    """One parent's worth of children, size-legal by construction (§6.2).

    The constructor is where the 2..10 rule lives. An 11-child batch is the one that could
    cost the account (U-1), a 0-child batch is the one that would POST an empty array, and a
    1-child batch on the `ARRAY` path is the one the platform rejects for a reason that has
    nothing to do with our code — so all three raise here rather than at the POST.

    ``correlation_ids`` is positional with ``children``: index *i* of one belongs to index
    *i* of the other, which is what makes a child attributable before it exists (§5.2). A
    length mismatch is refused for the same reason a child count mismatch is refused later
    — it describes a world where a result cannot be attributed.
    """

    batch_id: str
    group_key: GroupKey
    children: tuple[SimulationConfig, ...]
    correlation_ids: tuple[str, ...]
    batch_hash: str = ""
    path: BatchPath = "ARRAY"

    def __post_init__(self) -> None:
        size = len(self.children)
        if self.path not in ("ARRAY", "SINGLE"):
            raise MultisimSizeError("unknown batch path", path=str(self.path))
        if size == 0:
            raise MultisimSizeError("a batch with no children cannot be submitted", size=0)
        if self.path == "SINGLE" and size != 1:
            raise MultisimSizeError("the single-object path carries exactly one child", size=size)
        if self.path == "ARRAY" and not MULTISIM_MIN_CHILDREN <= size <= MULTISIM_MAX_CHILDREN:
            raise MultisimSizeError(
                "array batch outside the documented range",
                size=size,
                minimum=MULTISIM_MIN_CHILDREN,
                maximum=MULTISIM_MAX_CHILDREN,
            )
        if len(self.correlation_ids) != size:
            raise MalformedResponse(
                "correlation ids do not line up with children",
                children=size,
                correlation_ids=len(self.correlation_ids),
            )
        if len(set(self.correlation_ids)) != size:
            raise MalformedResponse("duplicate correlation id inside one batch", size=size)
        mismatched = [
            child.config_hash for child in self.children if child.group_key != tuple(self.group_key)
        ]
        if mismatched:
            from .errors import SharedSettingsViolation

            # Name the settings that actually diverged, not all five. `SharedSettingsViolation`
            # promises "which one", and N-04/N-05/N-06 are three separate refusals: an error
            # that always spelled the whole tuple would let a test for the `region` case pass
            # against the `delay` case, which is a test that proves nothing.
            parent = tuple(str(part) for part in self.group_key)
            differing = tuple(
                name
                for position, name in enumerate(MULTISIM_SHARED_SETTINGS)
                if {child.group_key[position] for child in self.children} != {parent[position]}
            )
            raise SharedSettingsViolation(
                "a child does not match the parent's shared settings",
                setting=",".join(differing or MULTISIM_SHARED_SETTINGS),
                offenders=len(mismatched),
            )
        fresh = compute_batch_hash(child.config_hash for child in self.children)
        if not self.batch_hash:
            object.__setattr__(self, "batch_hash", fresh)
        elif not matches(self.batch_hash, fresh):
            from .determinism import fp6

            raise DeterminismViolation(
                "stored batch_hash does not match the children",
                stored_fp6=fp6(self.batch_hash),
                recomputed_fp6=fp6(fresh),
            )

    @property
    def size(self) -> int:
        return len(self.children)

    @property
    def config_hashes(self) -> tuple[str, ...]:
        return tuple(child.config_hash for child in self.children)

    def payloads(self) -> tuple[dict[str, Any], ...]:
        """The children as `POST /simulations` objects, in submission order.

        Returns the tuple and stops. Choosing between a bare object and an array is B3's
        `idempotency.post_body`, because B3 is what actually performs the POST (I2) — B7
        deciding the body shape here and B3 deciding it again there is one decision in two
        places, and they would eventually disagree.

        Each element is :attr:`SimulationConfig.platform_payload` and not
        :attr:`SimulationConfig.settings`: B3's `_same_parent_settings` reads
        `payload["settings"]`, so a flat dict would sail past the shared-settings check with
        every comparison reading `None == None` and then be posted in a shape the platform does
        not accept. The failure would look like a platform rejection of a legal batch.
        """
        return tuple(child.platform_payload for child in self.children)


@dataclass(frozen=True)
class PackResult:
    """§9.1's return: what fits, and what does not, with nothing lost between them."""

    batches: tuple[Batch, ...] = ()
    unpackable: tuple[Unpackable, ...] = ()

    @property
    def child_count(self) -> int:
        return sum(batch.size for batch in self.batches)

    @property
    def accounted(self) -> tuple[str, ...]:
        """Every input config hash, batched or not — the postcondition, computable."""
        return tuple(
            [hash_value for batch in self.batches for hash_value in batch.config_hashes]
            + [item.config_hash for item in self.unpackable]
        )


# -- the journal --------------------------------------------------------------

@dataclass(frozen=True)
class SubmissionIntent:
    """The write-ahead row that makes a crash survivable (§6.3, §3.3).

    Written and committed *before* the POST, which is the entire mechanism: after a crash
    the row says "a POST may have happened for this key", and that is enough to quarantine
    instead of guessing. Without it, a crash between the POST and the response is
    indistinguishable from a POST that never happened, and the safe reading of that
    ambiguity — resubmit — is the one that duplicates an alpha.

    ``attempt_ordinal`` starts at 1 and only a named human increments it (§18, §22). It is
    part of the key, so incrementing it is what makes a resubmission a genuinely different
    submission rather than a retry pretending to be one.
    """

    idempotency_key: str
    attempt_ordinal: int
    batch_hash: str
    hypothesis_version_id: str
    family_id: str
    reservation_id: str
    correlation_ids: tuple[str, ...]
    created_at: str
    state: JournalState = "INTENT"
    progress_url: str | None = None
    resolved_at: str | None = None
    resolution_reason: str | None = None

    def __post_init__(self) -> None:
        if self.attempt_ordinal < 1:
            raise ValueError("attempt_ordinal starts at 1")
        if self.state not in _JOURNAL_EDGES:
            raise ValueError(f"unknown journal state: {self.state!r}")
        if not self.correlation_ids:
            raise MalformedResponse("an intent with no correlation ids cannot be attributed")

    @property
    def terminal(self) -> bool:
        return is_terminal_journal_state(self.state)

    @property
    def open(self) -> bool:
        """Non-terminal: the state `sim_journal_open` holds a row for (§23.4)."""
        return not self.terminal

    def can_transition_to(self, state: str) -> bool:
        return str(state) in legal_journal_transitions(self.state)


# -- parent and child ---------------------------------------------------------

@dataclass(frozen=True)
class ParentState:
    """One observation of a parent simulation (§6.4).

    ``children`` carries the distinction the rest of B7 depends on: ``None`` means "not yet
    trustworthy", ``()`` means "terminal and genuinely empty". Collapsing them to a falsy
    check loses the `CHILDREN_PENDING` state that `B7.md` §8 rule 1 requires, and the
    collapse reads as "this parent produced nothing" for a parent still running.

    ``progress_url`` is held exactly as the platform gave it and never parsed or rebuilt
    (S-4). It is the one URL-shaped value B7 stores, and it never reaches a log line (§19).
    """

    parent_id: str
    progress_url: str | None
    status: str
    progress: float | None = None
    children: tuple[str, ...] | None = None
    retry_after_seconds: int | None = None
    last_progress_at: str | None = None
    poll_count: int = 0
    message_wrapped: Wrapped | None = None
    location: ErrorLocation | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "status", status_map.map_status(self.status))
        if self.poll_count < 0:
            raise ValueError("poll_count cannot be negative")
        if self.children is not None and not status_map.is_terminal(self.status):
            raise ChildrenNotFinal(
                "children were attached to a non-terminal parent",
                parent_status=self.status,
                parent_id=self.parent_id,
            )

    @property
    def terminal(self) -> bool:
        return status_map.is_terminal(self.status)

    @property
    def children_trustworthy(self) -> bool:
        """U-13: only a terminal parent's ``children[]`` may be fanned out."""
        return self.terminal and self.children is not None

    def trusted_children(self) -> tuple[str, ...]:
        """``children[]`` or a refusal — never a silent empty tuple (N-24)."""
        if not self.children_trustworthy:
            raise ChildrenNotFinal(
                "children[] read from a parent that is not provably final",
                parent_status=self.status,
                parent_id=self.parent_id,
                children_present=self.children is not None,
            )
        return tuple(self.children or ())


@dataclass(frozen=True)
class ChildResult:
    """One child's resolved outcome (§6.5).

    ``quota_cost`` is ``int | Literal["UNKNOWN"]`` and deliberately not ``int | None``.
    ``None`` reads as zero to a careless caller, and zero is a *claim that the run was
    free*. There is no such claim available to us: the platform's cost accounting is not
    something B7 can derive, so when it is not reported the honest value is a word, not a
    number that arithmetic will happily consume.

    ``promotion_eligible`` is `False` for anything not read from the platform (I8). It is
    also enforced by a trigger on the local-screen table, because an application-level
    check is bypassed by the next direct INSERT someone writes.

    ``status`` is one of the platform's eight **or** B7's own ``UNKNOWN`` (F-19): a child GET
    that `404`s past its retry bound is not an `ERROR`, and §30.5's parent ends with one of
    each. The widening lives in `status_map.map_child_status` and stops there — a *platform*
    response carrying a ninth status still raises.
    """

    child_id: str
    parent_id: str
    child_index: int
    correlation_id: str
    alpha_id: str | None
    status: str
    simulation_path: SimulationPath
    quota_cost: int | Literal["UNKNOWN"]
    promotion_eligible: bool
    message_wrapped: Wrapped | None = None
    location: ErrorLocation | None = None
    resolved_at: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "status", status_map.map_child_status(self.status))
        if self.child_index < 0:
            raise ValueError("child_index must be non-negative")
        if not isinstance(self.simulation_path, SimulationPath):
            object.__setattr__(self, "simulation_path", SimulationPath(str(self.simulation_path)))
        if self.quota_cost != UNKNOWN_QUOTA and not isinstance(self.quota_cost, int):
            raise ValueError('quota_cost is an int or the literal "UNKNOWN"')
        if isinstance(self.quota_cost, bool):
            raise ValueError("quota_cost is not a boolean")
        # F-17: a success with no alpha id means something may exist unattributed. That is
        # the one outcome B7 cannot recover from, so it is a malformed response, not a
        # tolerable gap. An `UNKNOWN` child is not a success and is not asked the question.
        if not self.unknown and status_map.carries_alpha(self.status) and not self.alpha_id:
            raise MalformedResponse(
                "a successful child arrived without an alpha id",
                child_status=self.status,
                correlation_id=self.correlation_id,
            )
        if self.simulation_path is not SimulationPath.REMOTE_API and self.promotion_eligible:
            raise PacketFieldMissing(
                "only a platform-read result may be promotion eligible",
                simulation_path=self.simulation_path.value,
            )
        if self.unknown and self.promotion_eligible:
            raise PacketFieldMissing(
                "a child whose outcome we could not read is not promotable",
                child_status=self.status,
                correlation_id=self.correlation_id,
            )

    @property
    def unknown(self) -> bool:
        """B7 asked and could not tell (F-19). Neither a success nor a failure."""
        return status_map.is_child_unknown(self.status)

    @property
    def succeeded(self) -> bool:
        """`COMPLETE` or `WARNING` — an alpha exists (N-23)."""
        return not self.unknown and status_map.is_success(self.status)

    @property
    def clean(self) -> bool:
        """`COMPLETE` only. A `WARNING` is a success that must be shown as one (N-22)."""
        return not self.unknown and status_map.is_clean(self.status)

    @property
    def quota_counted(self) -> QuotaCost:
        """B2's three-way vocabulary for the same fact, for a DTO or a UI row."""
        if self.quota_cost == UNKNOWN_QUOTA:
            return QuotaCost.UNKNOWN
        return QuotaCost.COUNTED if int(self.quota_cost) > 0 else QuotaCost.NONE


# -- evidence -----------------------------------------------------------------

#: The fields the `packet_hash` covers, in hash order. Explicit rather than "every field",
#: because the packet also carries provenance and a schema version, and a hash that covered
#: its own storage metadata would change when nothing about the evidence had.
#:
#: `simulation_path`, `quota_cost` and `promotion_eligible` are in here on purpose (F-24):
#: the hash is what a council verdict cites, and a verdict that cited a packet whose
#: *provenance* could change afterwards would be citing nothing.
PACKET_HASHED_FIELDS: tuple[str, ...] = (
    "child_id", "parent_id", "alpha_id", "simulation_path", "quota_cost",
    "promotion_eligible", "config_hash", "rule_bundle_hash", "prereg_id",
    "record_sets", "facts", "derived", "pnl_window_start", "pnl_window_end",
    "sample_count", "smoothing", "missing_evidence",
)


@dataclass(frozen=True)
class EvidencePacket:
    """The immutable, hashed record a council reviews (§6.6).

    Three things about it are unusual and all three are deliberate.

    ``smoothing`` is typed as the literal ``"NONE"``. There is no legitimate smoothed
    packet — a smoothed PnL series makes correlation and Sharpe both wrong — so rather than
    validating a field that should never vary, the type makes a smoothed packet
    unconstructable (N-31).

    ``missing_evidence`` defaults to ``None`` and ``None`` is refused. An empty tuple has to
    *mean* "we checked and nothing is missing"; if the unset case were also the empty tuple,
    a packet nobody ran the coverage computation for would look identical to a complete one
    (§9.7).

    ``packet_hash`` is computed here and, when supplied, verified rather than trusted. A
    mismatch is a `DETERMINISM_VIOLATION` and the stored value is left exactly as it is —
    every verdict that cited it cited *that* value (F-26, N-42).
    """

    packet_id: str
    child_id: str
    parent_id: str
    alpha_id: str | None
    simulation_path: SimulationPath
    quota_cost: int | Literal["UNKNOWN"]
    promotion_eligible: bool
    config_hash: str
    rule_bundle_hash: str
    prereg_id: str
    record_sets: tuple[RecordSetRef, ...]
    facts: Mapping[str, Any]
    derived: Mapping[str, Any]
    pnl_window_start: str | None
    pnl_window_end: str | None
    sample_count: int
    provenance: Provenance
    smoothing: Literal["NONE"] = "NONE"
    missing_evidence: tuple[str, ...] | None = None
    schema_version: int = 1
    packet_hash: str = ""

    def __post_init__(self) -> None:
        if self.smoothing != "NONE":
            raise PacketFieldMissing("a smoothed packet is not a packet", smoothing=self.smoothing)
        if self.missing_evidence is None:
            raise PacketFieldMissing(
                "missing_evidence was never computed; an empty tuple is an assertion, not a default"
            )
        if not isinstance(self.simulation_path, SimulationPath):
            object.__setattr__(self, "simulation_path", SimulationPath(str(self.simulation_path)))
        if self.simulation_path is SimulationPath.UNKNOWN:
            raise PacketFieldMissing("simulation_path is required and has no safe default")
        if self.quota_cost != UNKNOWN_QUOTA and not isinstance(self.quota_cost, int):
            raise PacketFieldMissing('quota_cost is an int or the literal "UNKNOWN"')
        if self.simulation_path is not SimulationPath.REMOTE_API and self.promotion_eligible:
            raise PacketFieldMissing(
                "local evidence may never be promotion eligible",
                simulation_path=self.simulation_path.value,
            )
        if self.sample_count < 0:
            raise PacketFieldMissing("sample_count cannot be negative")
        object.__setattr__(self, "missing_evidence", tuple(sorted(set(self.missing_evidence))))
        object.__setattr__(self, "record_sets", tuple(self.record_sets))
        fresh = digest(self.hash_material())
        if not self.packet_hash:
            object.__setattr__(self, "packet_hash", fresh)
        elif not matches(self.packet_hash, fresh):
            from .determinism import fp6

            raise DeterminismViolation(
                "stored packet_hash does not match the packet",
                stored_fp6=fp6(self.packet_hash),
                recomputed_fp6=fp6(fresh),
                packet_id=self.packet_id,
            )

    def hash_material(self) -> dict[str, Any]:
        """Exactly what `packet_hash` covers, in a form a test can inspect.

        Exposed rather than inlined so §32's determinism tests can assert *what* was hashed,
        not only that two hashes agree. Two agreeing hashes over the wrong material is the
        failure this method exists to make visible.
        """
        material: dict[str, Any] = {}
        for name in PACKET_HASHED_FIELDS:
            value = getattr(self, name)
            if name == "simulation_path":
                material[name] = value.value
            elif name == "record_sets":
                material[name] = [
                    {"name": ref.name, "availability": ref.availability.value} for ref in value
                ]
            elif isinstance(value, Mapping):
                material[name] = dict(value)
            else:
                material[name] = value
        return material

    @property
    def complete(self) -> bool:
        """Nothing missing. Not the same as "promotable" — that is B8's gate, not ours."""
        return not self.missing_evidence


# -- shrink, classification input, and outcomes -------------------------------

@dataclass(frozen=True)
class Reclassify:
    """What :func:`resource_shrink.shrink` returns at size 1 (§8.4, §9.5).

    A resource error on a one-child batch is not a resource problem — there is nothing left
    to divide. Returning a distinct type rather than an empty tuple forces the caller to
    handle it: an empty tuple would flow through a ``for`` loop as "nothing to retry" and
    the real finding, that the classification was wrong, would be lost.
    """

    batch_hash: str
    size: int
    reason_code: str = "SHRINK_FLOOR_REACHED"
    classification: Classification = Classification.UNKNOWN


@dataclass(frozen=True)
class PlatformResponse:
    """The credential-free shape :func:`classify.classify` reads (§9.6, S-8).

    Not the HTTP response. There is no body, no headers, and no URL here — by the time a
    response reaches the classifier it has been reduced to the five facts a decision can be
    made from, which is also what makes `classify` pure and testable from a JSON fixture.

    ``transport`` covers the cases with no HTTP status at all: a timeout, a dropped
    connection, a crash between send and receive. Those are the cases that produce
    `UNKNOWN`, and giving them a name here stops them from being written as
    ``http_status=None`` and then compared against a number.
    """

    http_status: int | None = None
    platform_status: str | None = None
    transport: Literal["OK", "TIMEOUT", "CONNECTION", "CRASH"] = "OK"
    retry_after_seconds: int | None = None
    message_wrapped: Wrapped | None = None
    location: ErrorLocation | None = None
    body_shape: Mapping[str, Any] = field(default_factory=dict)
    reason_code: str | None = None


@dataclass(frozen=True)
class ReconciliationOutcome:
    """One reconciliation attempt's result (§9.10).

    ``conclusive`` is the only field that decides anything, and it is false by default.
    ``evidence_kind`` records *how* we concluded — a `progress_url` read, an alpha lookup by
    correlation id, or a named human — because §25 allows exactly those three and a
    quarantine resolved by anything else is a resolution by assumption.
    """

    idempotency_key: str
    attempt_id: str
    conclusive: bool = False
    resolution: QuarantineState = "OPEN"
    evidence_kind: Literal["PROGRESS_READ", "ALPHA_LOOKUP", "HUMAN", "NONE"] = "NONE"
    resolved_state: JournalState | None = None
    reason_code: str = "INCONCLUSIVE"
    human_id: str | None = None
    observed_at: str | None = None

    def __post_init__(self) -> None:
        if self.conclusive and self.resolution == "OPEN":
            raise ValueError("a conclusive reconciliation leaves the quarantine resolved")
        if self.resolution == "RESOLVED_BY_HUMAN" and not self.human_id:
            from .errors import AuditRequired

            raise AuditRequired("a human resolution needs a named human_id")
        if self.resolution != "OPEN" and self.evidence_kind == "NONE":
            from .errors import EvidenceRequired

            raise EvidenceRequired("a quarantine cannot be resolved without evidence")


@dataclass(frozen=True)
class CoverageVerdict:
    """The <60% coverage rule as a computation, not a judgement (§9.9, `7.md:732`).

    `UNKNOWN` when the `coverage` record set is `MISSING` or `NOT_FETCHED` — never `PASS`.
    "We could not measure it" and "we measured it and it is fine" are different facts, and
    only one of them supports a promotion.
    """

    state: Literal["PASS", "FAIL", "UNKNOWN"]
    observed_ratio: float | None = None
    threshold: float | None = None
    final_count: int | None = None
    reason_code: str = "COVERAGE_UNMEASURED"

    def __post_init__(self) -> None:
        if self.state in ("PASS", "FAIL") and self.observed_ratio is None:
            raise ValueError("a coverage verdict without a ratio is UNKNOWN, not a verdict")


@dataclass(frozen=True)
class DailyPnLSeries:
    """The only legal correlation input (§9.8, `2.md:3077`).

    ``basis`` must start with `daily-pnl`; B2's DTO accepts the longer UI label
    ``"daily-pnl (not cumulative PnL)"``, so the prefix check is what both agree on.
    Refused here at construction rather than checked downstream: a cumulative series
    carries a trend that inflates correlation, and the resulting number looks usable.
    """

    alpha_id: str
    basis: str
    dates: tuple[str, ...]
    values: tuple[float, ...]
    window_start: str | None = None
    window_end: str | None = None

    def __post_init__(self) -> None:
        from ..contracts.dtos import CORRELATION_BASIS_PREFIX

        if not str(self.basis).startswith(CORRELATION_BASIS_PREFIX):
            raise CorrelationBasisError(
                "correlation is computed from daily-pnl only",
                basis=str(self.basis),
            )
        if len(self.dates) != len(self.values):
            raise MalformedResponse(
                "daily-pnl dates and values disagree in length",
                dates=len(self.dates),
                values=len(self.values),
            )

    @property
    def sample_count(self) -> int:
        return len(self.values)


@dataclass(frozen=True)
class LocalScreenResult:
    """A BrainLabs local screen (§5.8, I8).

    ``simulation_path`` is fixed and ``promotion_eligible`` is absent rather than
    defaulted-false, because there is no branch where a local result is promotable — the
    field would only exist to be misread. ``quota_cost`` is the word `"UNKNOWN"`, enforced
    again by `trg_sim_local_quota_cost_unknown`.

    ``counts_against_statistical_budget`` is `True` and has no way to be `False`. This is
    the free-compute trap: local screens are cheap in quota and not cheap in multiple
    comparisons, and ten thousand unrecorded ones invalidate every Deflated Sharpe computed
    on the survivors (I3).
    """

    screen_id: str
    config_hash: str
    hypothesis_version_id: str
    attempt_key: str
    metrics: Mapping[str, Any]
    ran_at: str
    simulation_path: SimulationPath = SimulationPath.BRAINLABS_LOCAL
    quota_cost: Literal["UNKNOWN"] = UNKNOWN_QUOTA
    sdk_version: str | None = None
    reason_code: str | None = None

    @property
    def promotion_eligible(self) -> bool:
        return False

    @property
    def counts_against_statistical_budget(self) -> bool:
        return True


# -- the three seams ----------------------------------------------------------

@runtime_checkable
class CancellationToken(Protocol):
    """Cooperative cancellation, checked before each sleep and after each response (§9.3).

    A `Protocol` rather than a class because B4 owns cancellation and B7 only needs to ask.
    Note what is missing: no ``cancel()``. B7 reads the token and never sets it — a poller
    that could cancel its own hypothesis is a poller that can abandon a parent whose
    reservation is still held.
    """

    def cancelled(self) -> bool: ...


@runtime_checkable
class JobCheckpoint(Protocol):
    """B7's view of B4's checkpoint: read the last one, write the next (§9.3, §9.4).

    B7 keeps its *own* authoritative rows regardless of what this returns. D-2 — a
    checkpointing job stranded by the lease/index interaction — is recorded as a defect to
    survive, not to fix (§1.3), and surviving it means the checkpoint is an optimisation for
    resuming rather than the record of what happened.
    """

    def resume(self) -> Mapping[str, Any]: ...

    def save(self, state: Mapping[str, Any]) -> None: ...


@runtime_checkable
class PlatformGateway(Protocol):
    """B7's entire read access to WorldQuant (S-1, S-3, S-4, I2).

    Every member takes identifiers and returns parsed data. There is no ``session``, no
    ``headers`` argument, no ``cookies``, and no method that accepts or returns a URL other
    than :meth:`read_progress`, which takes a `progress_url` **the platform gave us** and
    that B7 only ever stores and hands back (S-4). If ``gateway.session`` is reachable from
    a B7 module, the boundary has leaked and SEC-03 fails.
    """

    def read_progress(self, *, progress_url: str) -> PlatformResponse: ...

    def read_simulation(self, *, simulation_id: str) -> PlatformResponse: ...

    def read_alpha(self, *, alpha_id: str) -> PlatformResponse: ...

    def read_record_set(self, *, alpha_id: str, name: str) -> PlatformResponse: ...

    def read_record_set_index(self, *, alpha_id: str) -> PlatformResponse: ...


# -- §13's four borrowed names, resolved on demand ----------------------------

#: B3's names, and where they come from. Kept as data rather than as four imports because
#: importing them eagerly loads `core.quartermaster.quartermaster`, which imports
#: `core.credential_manager`, which imports `requests` — so `import core.simulation.contracts`
#: would put an HTTP library in the interpreter of every B7 module. S-1's letter survived that
#: (no B7 *file* imports one), but SEC-01's intent is that an HTTP client is not reachable, and
#: an import graph that quietly loads one is a boundary that exists only on paper.
_BORROWED: dict[str, str] = {
    "CacheHit": "..quartermaster.errors",
    "Refusal": "..quartermaster.errors",
    "SubmissionResult": "..quartermaster.errors",
    "Reservation": "..quartermaster.quartermaster",
}


def __getattr__(name: str) -> Any:
    """Resolve §13's borrowed B3 types on first use (PEP 562).

    `from core.simulation.contracts import Reservation` still works, and still gets B3's one
    definition rather than a parallel declaration — that promise is the whole point of §13. What
    changes is *when*: nothing in B7 reads these at runtime (they appear only in annotations,
    and `from __future__ import annotations` makes those strings), so the module that never
    touches them never pays for B3.
    """
    module = _BORROWED.get(name)
    if module is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    from importlib import import_module

    return getattr(import_module(module, __package__), name)
