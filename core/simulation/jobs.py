"""B7's six B4 job handlers (§11), and the four adapters that make them fit B4's worker.

This is the only module in B7 that knows B4 exists as a *caller*. Everything else in
`core.simulation` takes its collaborators as arguments, which is why the poller, the fan-out and
the reconciler can be driven from a test with no queue at all. Here the shapes finally have to
meet, and they do not match:

* B4 hands a handler ``(payload, checkpoint, token)`` where ``checkpoint`` is
  ``step()/save(step, partial)/resume() -> (int, dict)`` and ``token`` is
  ``requested()``/``check()``. B7's Protocols are ``resume() -> Mapping``/``save(state)`` and
  ``cancelled()``. :class:`_Checkpoint` and :class:`_Token` are the two adapters; neither adds
  behaviour, and both are deliberately one-way (B7 never cancels, §9.3).
* B4's queue has no not-before column and `core/queue/**` is read-only to B7 (D-3), so the
  backoff §21 rule 5 demands is enforced here, against `sim_submission_journal`'s own
  `next_attempt_not_before`, by :meth:`SimulationJobs.await_backoff`.
* B4's lease is not B7's staleness detector (D-2/F-27). A stranded poll is found by
  `last_progress_at`, and the reconciler already owns that sweep.

Every handler is **replay-safe by a UNIQUE constraint, not by a flag** (§22): a re-run of
`SUBMIT_BATCH` is refused by the journal key, a re-run of `FETCH_CHILD` by
`(parent_simulation_id, child_index)`, a re-run of `FETCH_RECORD_SETS` by
`(child_id, schema_version)`. The one kind that is deliberately *not* idempotent is
`LOCAL_SCREEN`: each run is a separate statistical trial (U-7, I3), and making it idempotent
would be the free-compute trap.

No HTTP library is imported here and no credential is accepted by any signature. The submission
path takes the narrow :class:`~core.simulation.multisim_client.SubmissionHandle` and nothing
wider; `core.quartermaster.b7_boundary.boundary_for` builds the three objects this module needs.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from datetime import datetime, timedelta, timezone
from typing import Any

from ..worldquant.capability_profile import (
    PARENT_PROGRESS_STALE_SECONDS,
    POLL_INTERVAL_FALLBACK_SECONDS,
)
from . import batch_packer, determinism, resource_shrink, status_map
from .child_fanout import ChildFanout, LedgerSink, child_result_from_row, tally
from .classify import classify, is_resource_error
from .contracts import (
    Batch,
    Classification,
    PackLimits,
    ParentState,
    PLATFORM_SETTINGS_FIELDS,
    PlatformGateway,
    Reclassify,
    SimulationConfig,
    SubmissionIntent,
)
from .errors import SimulationError
from .multisim_client import (
    parent_handle,
    refuse_session_shaped,
    response_from_result,
    submit as post_batch,
)
from .parent_poller import ParentPoller
from .reconciler import EnqueueSink, EventSink, Reconciler, ReleaseSink
from .sim_store import SimStore
from .submission_journal import SubmissionJournal

__all__ = [
    "JOB_KINDS",
    "SUBMIT_BATCH",
    "POLL_PARENT",
    "FETCH_CHILD",
    "FETCH_RECORD_SETS",
    "LOCAL_SCREEN",
    "RECONCILE",
    "MAX_BACKOFF_SLEEP_SECONDS",
    "SimulationJobs",
    "ProvenanceLookup",
    "handlers",
    "register_all",
    "platform_payload",
    "configs_from",
]

# -- the six kinds ------------------------------------------------------------

SUBMIT_BATCH = "SUBMIT_BATCH"
POLL_PARENT = "POLL_PARENT"
FETCH_CHILD = "FETCH_CHILD"
FETCH_RECORD_SETS = "FETCH_RECORD_SETS"
LOCAL_SCREEN = "LOCAL_SCREEN"
RECONCILE = "RECONCILE"

#: §11's five kinds plus `RECONCILE`, which §9.10 requires and §11's table omits. All six are
#: already in B4's `SUPPORTED_JOB_KINDS`, so B7 registers handlers and changes no registry.
JOB_KINDS: tuple[str, ...] = (
    SUBMIT_BATCH, POLL_PARENT, FETCH_CHILD, FETCH_RECORD_SETS, LOCAL_SCREEN, RECONCILE,
)

#: The longest a handler will sit inside B4's lease waiting out a backoff. B4's default
#: `lease_ttl_seconds` is 120 and a worker that sleeps past its own lease hands the job to a
#: second worker while still holding it — so the cap is a quarter of the lease, and a wait
#: longer than this is served by re-enqueueing rather than by sleeping.
MAX_BACKOFF_SLEEP_SECONDS = 30

#: The eleven `settings` members of a `POST /simulations` body, re-exported from `contracts` so
#: a reader of this module can see the wire shape without leaving it. One definition, one home.
PAYLOAD_SETTINGS: tuple[str, ...] = PLATFORM_SETTINGS_FIELDS

#: Reason codes this module produces. Every early return names one, because a handler that
#: returns `None` for six different reasons is a handler whose result tells an operator nothing.
GATED = "BACKOFF_NOT_ELAPSED"
CANCELLED = "CANCELLED"
#: E-28's own reason code, spelled as the spec spells it. Lower case on purpose: §31 quotes the
#: string `cancelled_before_send` and a stored reason a reviewer has to translate is a stored
#: reason that drifts. It is deliberately *not* `CANCELLED` — that one means "we stopped before
#: we started", while this one means "a row exists, it was never sent, and it never will be".
CANCELLED_BEFORE_SEND = "cancelled_before_send"
NOTHING_TO_DO = "NOTHING_TO_DO"
PARENT_MISSING = "PARENT_MISSING"
CHILD_MISSING = "CHILD_MISSING"
CHILDREN_PENDING = "CHILDREN_PENDING"
ALREADY_SETTLED = "ATTEMPT_ALREADY_SETTLED"
RESERVATION_REFUSED = "RESERVATION_REFUSED"
CACHE_HIT = "SUBMISSION_CACHE_HIT"
NO_HANDLE = "SUBMISSION_HANDLE_ABSENT"
PROVENANCE_MISSING = "PROVENANCE_UNAVAILABLE"
NO_ALPHA = "ALPHA_ID_UNKNOWN"
PACKET_EXISTS = "PACKET_ALREADY_STORED"

#: ``family_id`` → the preregistration a packet cites. B6 owns both halves; B7 asks.
ProvenanceLookup = Callable[[str], Mapping[str, Any] | None]


# -- the two adapters ---------------------------------------------------------

class _Checkpoint:
    """B4's `(step, partial)` checkpoint as B7's `Mapping` one.

    B7 stores whole state dictionaries and has no use for a step *number*; B4 stores a number
    and a payload. The step is derived rather than invented: it is B4's own last step plus one
    on every save, so a job's checkpoint history stays monotonic for anything reading B4's
    tables, while B7 keeps writing the only thing it cares about.

    A `resume()` that raises returns `{}`. The checkpoint is an optimisation for resuming and
    never the record of what happened (D-2) — B7's rows are — so a checkpoint table that is
    unreadable must degrade to "start from the rows", not fail the job.
    """

    __slots__ = ("_inner",)

    def __init__(self, inner: Any) -> None:
        self._inner = inner

    def resume(self) -> Mapping[str, Any]:
        if self._inner is None:
            return {}
        try:
            resumed = self._inner.resume()
        except Exception:  # noqa: BLE001 - a queue read must not fail a platform job
            return {}
        if isinstance(resumed, Mapping):
            return dict(resumed)
        if isinstance(resumed, tuple) and len(resumed) == 2:
            _, partial = resumed
            return dict(partial or {})
        return {}

    def save(self, state: Mapping[str, Any]) -> None:
        if self._inner is None:
            return
        try:
            step = int(self._inner.step()) + 1
        except Exception:  # noqa: BLE001 - see resume()
            step = 1
        try:
            self._inner.save(step, dict(state))
        except Exception:  # noqa: BLE001 - see resume()
            return


class _Token:
    """B4's `requested()` as B7's `cancelled()`, and nothing else.

    Deliberately does not forward `check()`. B4's `check()` raises `Cancelled`, and every B7
    cancellation path is a *return* with committed rows: a cancelled fan-out has already written
    the children it fetched, and an exception thrown out of the middle of it would make B4 mark
    the job cancelled while B7's journal still says the parent is being fanned out. `cancelled()`
    is asked at the safe boundaries §9.3 names, and the handler decides what to do.

    A token that raises is read as "not cancelled". The opposite default would let an unreadable
    queue row abandon a parent whose reservation is still held (§20.1).
    """

    __slots__ = ("_inner",)

    def __init__(self, inner: Any) -> None:
        self._inner = inner

    def cancelled(self) -> bool:
        if self._inner is None:
            return False
        asker = getattr(self._inner, "cancelled", None)
        if callable(asker):
            try:
                return bool(asker())
            except Exception:  # noqa: BLE001 - an unreadable token is not a cancellation
                return False
        asker = getattr(self._inner, "requested", None)
        if not callable(asker):
            return False
        try:
            return bool(asker())
        except Exception:  # noqa: BLE001 - see above
            return False


# -- pure helpers -------------------------------------------------------------

def platform_payload(config: SimulationConfig) -> dict[str, Any]:
    """One child as a `POST /simulations` object — :attr:`SimulationConfig.platform_payload`.

    A named function here because `SUBMIT_BATCH` is where the wire format is *used* and a
    reader looking for "what does B7 actually post" should find it in the job that posts it.
    It delegates rather than reimplements: the translation has exactly one home (§5.4's rule
    about two hashers applies just as much to two body builders), and B3 digests the body
    before posting it, so a second implementation would eventually attest to a request nobody
    made.
    """
    return config.platform_payload


def configs_from(items: Sequence[Any]) -> tuple[SimulationConfig, ...]:
    """Rebuild `SimulationConfig`s from a B4 payload, which is JSON and holds no objects.

    A mapping is expanded by keyword so that `__post_init__` recomputes `config_hash` from the
    thirteen fields rather than trusting a hash that travelled through the queue beside them.
    A payload whose stored hash disagrees with the recomputed one is the one case that must not
    pass silently: it means the config was edited in flight, and §5.4's identity would then
    describe something other than what gets submitted.
    """
    built: list[SimulationConfig] = []
    for item in items:
        if isinstance(item, SimulationConfig):
            built.append(item)
            continue
        if not isinstance(item, Mapping):
            raise SimulationError(
                "a batch child is a mapping or a SimulationConfig",
                reason_code="CONFIG_MALFORMED",
            )
        fields = dict(item)
        declared = str(fields.pop("config_hash", "") or "")
        config = SimulationConfig(**fields)
        if declared and declared != config.config_hash:
            raise SimulationError(
                "the config hash that arrived does not describe the config",
                reason_code="CONFIG_HASH_MISMATCH",
                declared=declared,
                recomputed=config.config_hash,
            )
        built.append(config)
    return tuple(built)


def _seconds_until(moment: Any, *, now: str) -> int:
    """Whole seconds from ``now`` to ``moment``, never negative, `0` on anything unparsable.

    Zero on a bad parse rather than a raise, and rounded *up*, so that a stored timestamp B7
    cannot read produces "act now" instead of "wait forever" — the queue is the thing that would
    hang, and a wait nobody can end is worse than a retry that arrives a second early.
    """
    if moment in (None, ""):
        return 0
    try:
        target = _parse(str(moment))
        current = _parse(str(now))
    except ValueError:
        return 0
    delta = (target - current).total_seconds()
    if delta <= 0:
        return 0
    return int(delta) + (1 if delta % 1 else 0)


def _parse(text: str) -> datetime:
    moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def _shifted(now: str, *, seconds: int) -> str:
    """``now`` plus ``seconds``, in the one format B7 stores and compares as text."""
    try:
        moment = _parse(str(now))
    except ValueError:
        return str(now)
    ahead = moment + timedelta(seconds=max(0, int(seconds)))
    return ahead.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _attr(record: Any, name: str) -> Any:
    """One field of B6's preregistration record, whether it is an object or a mapping.

    B7 asks B6 for provenance through an injected callable and never imports
    `core.governance.preregistration`, so the shape that comes back is whatever the wiring chose:
    the real `PreregistrationRecord`, or a dict in a test. Reading both is what keeps that seam a
    callable instead of a type dependency.
    """
    if isinstance(record, Mapping):
        return record.get(name)
    return getattr(record, name, None)


# -- the six handlers ---------------------------------------------------------

class SimulationJobs:
    """The six B4 handlers over one set of injected collaborators.

    A class rather than six module functions because all six need the same five things — the
    store, the gateway, a clock, an event sink and a way to enqueue the next job — and threading
    those through free functions would mean either module-level state (which two B4 workers in
    one process would share) or a five-argument prefix on every handler.

    The collaborators that cost money are optional and their absence is a *reason code*, not a
    crash: without a `handle` there is no submission path, without a `screener` there is no local
    tier, and both are the ordinary CI configuration. A job that cannot run returns why.

    `handle` is checked at construction by `refuse_session_shaped`, not at first use. A wide
    Quartermaster passed here would otherwise sit in the object until the first `SUBMIT_BATCH`,
    and SEC-03's failure should be at wiring time where a test can see it.
    """

    def __init__(
        self,
        quarantine: Any,
        gateway: PlatformGateway,
        *,
        clock: Callable[[], str],
        sleep: Callable[[int], Any] | None = None,
        handle: Any = None,
        on_event: EventSink | None = None,
        enqueue: EnqueueSink | None = None,
        release: ReleaseSink | None = None,
        ledger: LedgerSink | None = None,
        provenance: ProvenanceLookup | None = None,
        screener: Any = None,
        screen_settings: Mapping[str, Any] | None = None,
        limits: PackLimits | None = None,
        max_backoff_seconds: int = MAX_BACKOFF_SLEEP_SECONDS,
        stale_after_seconds: int = PARENT_PROGRESS_STALE_SECONDS,
        fallback_seconds: int = POLL_INTERVAL_FALLBACK_SECONDS,
    ) -> None:
        if handle is not None:
            refuse_session_shaped(handle)
        self._quarantine = quarantine
        self._journal: SubmissionJournal = quarantine.journal
        self._store: SimStore = quarantine.store
        self._gateway = gateway
        self._clock = clock
        self._sleep = sleep
        self._handle = handle
        self._on_event = on_event
        self._enqueue = enqueue
        self._release = release
        self._ledger = ledger
        self._provenance = provenance
        self._screener = screener
        self._screen_settings = screen_settings
        self._limits = limits
        self._max_backoff = max(1, int(max_backoff_seconds))
        self._stale_after = int(stale_after_seconds)
        self._fallback = int(fallback_seconds)
        self._poller: ParentPoller | None = None
        self._fanout: ChildFanout | None = None
        self._reconciler: Reconciler | None = None
        self._fetcher: Any = None
        self._builder: Any = None

    # -- reads ---------------------------------------------------------------

    @property
    def store(self) -> SimStore:
        return self._store

    @property
    def journal(self) -> SubmissionJournal:
        return self._journal

    def _emit(self, name: str, payload: Mapping[str, Any]) -> None:
        if self._on_event is not None:
            self._on_event(name, dict(payload))

    def _queue(self, kind: str, payload: Mapping[str, Any]) -> bool:
        if self._enqueue is None:
            return False
        self._enqueue(kind, dict(payload))
        return True

    def _nap(self, seconds: int) -> None:
        if self._sleep is not None and seconds > 0:
            self._sleep(int(seconds))

    # -- lazily built collaborators ------------------------------------------

    @property
    def poller(self) -> ParentPoller:
        """§9.3's poller. Built on first use so a `LOCAL_SCREEN`-only worker builds nothing."""
        if self._poller is None:
            self._poller = ParentPoller(
                self._gateway,
                self._quarantine,
                clock=self._clock,
                sleep=self._sleep or (lambda _seconds: None),
                on_event=self._on_event,
                fallback_seconds=self._fallback,
            )
        return self._poller

    @property
    def fanout(self) -> ChildFanout:
        if self._fanout is None:
            self._fanout = ChildFanout(
                self._gateway,
                self._quarantine,
                clock=self._clock,
                sleep=self._sleep,
                on_event=self._on_event,
                ledger=self._ledger,
                fallback_seconds=self._fallback,
            )
        return self._fanout

    @property
    def reconciler(self) -> Reconciler:
        if self._reconciler is None:
            self._reconciler = Reconciler(
                self._gateway,
                self._quarantine,
                clock=self._clock,
                on_event=self._on_event,
                enqueue=self._enqueue,
                release=self._release,
                stale_after_seconds=self._stale_after,
            )
        return self._reconciler

    @property
    def fetcher(self) -> Any:
        """`core.evidence.record_sets.RecordSetFetcher`, imported at first use.

        The import is deferred because `core.evidence` is the packet side of the boundary and a
        worker that only submits and polls has no reason to load it — and because a module-level
        import here would make `core.simulation.jobs` pull half of B7 into the interpreter for
        anything that merely wants to read `JOB_KINDS`.
        """
        if self._fetcher is None:
            from ..evidence.record_sets import RecordSetFetcher

            self._fetcher = RecordSetFetcher(
                self._gateway,
                clock=self._clock,
                sleep=self._sleep,
                on_event=self._on_event,
            )
        return self._fetcher

    @property
    def builder(self) -> Any:
        if self._builder is None:
            from ..evidence.packet_builder import PacketBuilder

            self._builder = PacketBuilder(clock=self._clock, on_event=self._on_event)
        return self._builder

    @property
    def screener(self) -> Any:
        """`core.simulation.brainlabs_screen.LocalScreener`, built on first use.

        Built unconditionally rather than gated on the SDK being importable, because the screener
        is the thing that *decides* whether the SDK is importable (`sdk_gate`) and returns a
        recorded-`False` outcome when it is not. A `None` screener here would turn "the SDK is
        absent" — an ordinary CI state — into "this worker has no local tier", which is a
        different fact and one §10.4 does not allow B7 to invent.
        """
        if self._screener is None:
            from .brainlabs_screen import LocalScreener

            self._screener = LocalScreener(
                self._store,
                clock=self._clock,
                settings=self._screen_settings,
                on_event=self._on_event,
                ledger=self._ledger,
            )
        return self._screener

    # -- F-29 / D-3: the backoff gate ----------------------------------------

    def await_backoff(self, *, idempotency_key: str, attempt_ordinal: int) -> int:
        """Wait out `next_attempt_not_before`. Returns the seconds still owed, `0` when clear.

        The wait is enforced here and not by the queue because of D-3: `core/queue/**` is
        read-only to B7 and `JobStore.claim` has no not-before column, so a delay handed to B4
        would be a delay nobody applies. The row is the schedule (§21 rule 5).

        Bounded by :data:`MAX_BACKOFF_SLEEP_SECONDS`, and the bound is not a tuning knob: B4's
        default lease is 120 seconds and a handler that sleeps past its lease has its job
        re-claimed by a second worker while the first is still holding the connection. So a wait
        longer than the cap sleeps the cap, returns what is left, and the caller re-enqueues —
        which turns one long sleep into several short ones and keeps the lease honest.

        A missing journal row returns `0`. Not every kind has one (`LOCAL_SCREEN` has no journal
        row at all), and refusing to run a job because the thing that schedules it does not exist
        would deadlock the kinds that never get scheduled.
        """
        if not idempotency_key:
            return 0
        row = self._store.journal_row(str(idempotency_key), int(attempt_ordinal))
        if row is None:
            return 0
        owed = _seconds_until(row["next_attempt_not_before"], now=str(self._clock()))
        if owed <= 0:
            return 0
        nap = min(owed, self._max_backoff)
        self._nap(nap)
        # Re-read the clock rather than subtracting: the sleep is a request, not a guarantee, and
        # a `sleep` double that returns instantly must not be credited with the time it skipped.
        return _seconds_until(row["next_attempt_not_before"], now=str(self._clock()))

    def defer(
        self, *, idempotency_key: str, attempt_ordinal: int, seconds: int, reason_code: str
    ) -> str:
        """Write the not-before timestamp §21 rule 5 requires, and say when it is.

        The event is emitted here rather than by the caller so that every deferral in B7 is
        visible under one name with the same three fields, whatever decided it — a `429`'s
        `Retry-After`, a resource refusal, or a shrink that has run out of ladder.
        """
        when = _shifted(str(self._clock()), seconds=max(0, int(seconds)))
        self._store.defer_attempt(
            idempotency_key=str(idempotency_key),
            attempt_ordinal=int(attempt_ordinal),
            not_before=when,
        )
        self._emit(
            "SUBMISSION_DEFERRED",
            {
                "idempotency_key": str(idempotency_key),
                "attempt_ordinal": int(attempt_ordinal),
                "seconds": max(0, int(seconds)),
                "reason_code": str(reason_code),
            },
        )
        return when

    # -- §11 row 1: SUBMIT_BATCH ---------------------------------------------

    def submit_batch(
        self, payload: Mapping[str, Any], checkpoint: Any = None, token: Any = None
    ) -> dict[str, Any]:
        """pack → reserve → INTENT → POST → journal, once per packed batch.

        §11's table reads "reserve → pack → submit → record"; the order here is pack first,
        because the reservation is sized in children and the number of children per parent is
        what packing decides. Reserving before packing would mean reserving for a batch that
        does not exist yet — recorded in `B7_RESULTS.md`.

        §23.2 is the shape of the rest: the `INTENT` row commits, the POST happens with no
        transaction open, and the journal edge is a second transaction. The window between them
        is where an unknown outcome lives, and it is survivable precisely because the intent is
        already on disk.

        One payload may pack into several parents (eleven candidates become ten and one), and
        each is submitted under its own `idempotency_key`. The checkpoint carries the keys
        already dealt with so a crash between two parents does not re-offer the first.
        """
        state = _Checkpoint(checkpoint)
        cancel = _Token(token)
        hypothesis = str(payload.get("hypothesis_version_id") or "")
        family = str(payload.get("family_id") or "UNKNOWN")
        ordinal = max(1, int(payload.get("attempt_ordinal") or 1))
        result: dict[str, Any] = {
            "kind": SUBMIT_BATCH, "hypothesis_version_id": hypothesis, "attempt_ordinal": ordinal,
            "sent": 0, "batches": [], "unpackable": [],
        }
        if self._handle is None:
            result["reason_code"] = NO_HANDLE
            return result
        configs = configs_from(payload.get("configs") or ())
        if not configs:
            result["reason_code"] = NOTHING_TO_DO
            return result

        packed = batch_packer.pack(
            configs, limits=self._limits, hypothesis_version_id=hypothesis
        )
        result["unpackable"] = [
            {"config_hash": item.config_hash, "reason_code": item.reason_code}
            for item in packed.unpackable
        ]
        self._emit(
            "BATCH_PACKED",
            {
                "hypothesis_version_id": hypothesis,
                "batches": len(packed.batches),
                "children": packed.child_count,
                "unpackable": len(packed.unpackable),
            },
        )
        for item in packed.unpackable:
            self._emit(
                "CANDIDATE_UNPACKABLE",
                {"config_hash": item.config_hash, "reason_code": item.reason_code},
            )

        settled = list(state.resume().get("settled_keys") or ())
        for batch in packed.batches:
            key = determinism.idempotency_key(
                child_config_hashes=batch.config_hashes,
                hypothesis_version_id=hypothesis,
                attempt_ordinal=ordinal,
            )
            if key in settled:
                continue
            if cancel.cancelled():
                result["reason_code"] = CANCELLED
                break
            arm = self._submit_one(
                batch=batch, idempotency_key=key, attempt_ordinal=ordinal,
                hypothesis_version_id=hypothesis, family_id=family, cancel=cancel,
            )
            result["batches"].append(arm)
            if arm.get("sent"):
                result["sent"] = int(result["sent"]) + 1
            if arm.get("reason_code") == CANCELLED_BEFORE_SEND:
                # The arm keeps E-28's precise reason; the *job* reports that it was cancelled,
                # because that is the question B4 asks of the return value. Without this a
                # single-parent payload cancelled between txn 1 and the POST would answer
                # `reason_code=None`, which reads as "ran to completion, sent nothing".
                result["reason_code"] = CANCELLED
            settled.append(key)
            state.save({"kind": SUBMIT_BATCH, "settled_keys": settled})
        result.setdefault("reason_code", None)
        return result

    # -- one batch: gate, route, reserve, POST -------------------------------

    def _submit_one(
        self,
        *,
        batch: Batch,
        idempotency_key: str,
        attempt_ordinal: int,
        hypothesis_version_id: str,
        family_id: str,
        depth: int = 0,
        cancel: Any = None,
    ) -> dict[str, Any]:
        """§24 steps 1–9 for one parent-sized batch. Returns what happened, never raises for it.

        ``depth`` is the shrink recursion, bounded by `SHRINK_LADDER` (four rungs) rather than by
        a guard: each rung is strictly smaller than the last and the floor reclassifies instead
        of dividing. The bound is asserted anyway, because a ladder misconfigured to
        `(10, 10, ...)` would otherwise recurse until the stack ran out, and a stack overflow in
        the submission path is the one failure that leaves a reservation held with no row saying
        why.

        ``cancel`` is the caller's token, re-read once more between txn 1 and the POST. `None`
        means "nobody is asking", not "cancelled" — the same one-way default as :class:`_Token`.
        """
        arm: dict[str, Any] = {
            "idempotency_key": idempotency_key,
            "attempt_ordinal": int(attempt_ordinal),
            "batch_hash": batch.batch_hash,
            "size": batch.size,
            "sent": False,
        }
        if depth > len(resource_shrink.SHRINK_LADDER):
            arm["reason_code"] = "SHRINK_LADDER_EXHAUSTED"
            return arm

        owed = self.await_backoff(
            idempotency_key=idempotency_key, attempt_ordinal=attempt_ordinal
        )
        if owed > 0:
            arm["reason_code"] = GATED
            arm["seconds_owed"] = owed
            self._queue(
                SUBMIT_BATCH,
                {
                    "hypothesis_version_id": hypothesis_version_id,
                    "family_id": family_id,
                    "attempt_ordinal": int(attempt_ordinal),
                    "configs": [dict(child.settings) for child in batch.children],
                },
            )
            return arm

        row = self._store.journal_row(idempotency_key, int(attempt_ordinal))
        if row is not None:
            routed = self._route_existing(row=row, batch=batch, arm=arm)
            if routed is not None:
                return routed

        reserved = self._handle.reserve(  # type: ignore[union-attr]
            list(batch.payloads()),
            hypothesis_version_id=hypothesis_version_id,
            family_id=family_id,
        )
        if not reserved:
            arm["reason_code"] = RESERVATION_REFUSED
            arm["refusal_code"] = str(getattr(reserved, "code", "") or RESERVATION_REFUSED)
            return arm
        if not hasattr(reserved, "child_count"):
            # A `CacheHit`: B3 has seen this exact request digest before and will not pay for it
            # twice. There is nothing to journal — no POST is being made — and the alphas it names
            # already have rows from the run that created them. The *statistical* attempt is a
            # different currency and is recorded anyway (§30's `CACHE_HIT` row, case 128, N-39):
            # a config that has been looked at is a hypothesis that has been tested, whether or
            # not the platform charged for the second look.
            arm["reason_code"] = CACHE_HIT
            arm["alpha_ids"] = [str(value) for value in getattr(reserved, "alpha_ids", ()) or ()]
            arm["attempts_recorded"] = self._record_cache_hit(
                batch=batch, hypothesis_version_id=hypothesis_version_id
            )
            return arm

        reservation_id = str(getattr(reserved, "key", "") or "")
        arm["reservation_id"] = reservation_id
        created_at = self._clock()
        intent = SubmissionIntent(
            idempotency_key=idempotency_key,
            attempt_ordinal=int(attempt_ordinal),
            batch_hash=batch.batch_hash,
            hypothesis_version_id=hypothesis_version_id,
            family_id=family_id,
            reservation_id=reservation_id,
            correlation_ids=batch.correlation_ids,
            created_at=created_at,
        )
        if row is None:
            # txn 1. §23.2: this commits, and the POST happens after it, outside any transaction.
            self._journal.record_intent(
                intent=intent, batch=batch, reserved_units=int(reserved.child_count)
            )
        else:
            # The deliberate retry of §9.2's `RETRYABLE` arm. The row already exists and stays in
            # `INTENT` under the same key on purpose; what has to change is the reservation it
            # names, because B3 released the previous one before this job ever ran.
            self._store.rearm_attempt(
                idempotency_key=idempotency_key,
                attempt_ordinal=int(attempt_ordinal),
                reservation_id=reservation_id,
            )
            arm["rearmed"] = True

        if cancel is not None and _Token(cancel).cancelled():
            return self._cancel_before_send(intent=intent, arm=arm)

        return self._post(
            batch=batch,
            intent=intent,
            reservation=reserved,
            arm=arm,
            hypothesis_version_id=hypothesis_version_id,
            family_id=family_id,
            depth=depth,
            cancel=cancel,
        )

    def _cancel_before_send(
        self, *, intent: SubmissionIntent, arm: dict[str, Any]
    ) -> dict[str, Any]:
        """E-28 / §32 case 165: the cancellation that arrives between txn 1 and the POST.

        This is the one cancellation window that needs a write. Before the intent there is nothing
        to undo — :meth:`submit_batch` breaks and no row exists. After the POST there is nothing to
        undo either, and E-29 is emphatic about it: the simulation is running at WorldQuant, so the
        attempt goes `UNKNOWN` and gets quarantined, never `CANCELLED`. In between sits a committed
        `INTENT` row holding a reservation for a batch that will never be sent, and leaving it is
        exactly the shape §24's reconciliation cannot tell apart from a crash — it would quarantine
        the key and hold the capacity until a human read it.

        So the row is closed on the definitive edge: `REJECTED`, reason `cancelled_before_send`.
        `REJECTED` is honest here for the same reason a `400` is — **nothing was created**, so the
        reservation is ours to hand back rather than the platform's to charge for.

        B3 is released *before* the journal moves, which is the order :mod:`reconciler` uses for
        its stale holds and it fails in the safe direction. `mark_rejected` sets `resources_held=0`;
        a row that claims capacity was returned when B3 refused the call is a lie that no later
        read can detect. If the release raises, the row stays `INTENT`, this returns the refusal,
        and the next run of the job re-arms and re-reads the token — a retry, not a leak.
        """
        arm["state"] = "INTENT"
        released = self._hand_back(
            reservation_id=intent.reservation_id, reason_code=CANCELLED_BEFORE_SEND
        )
        if released is not True:
            arm["reason_code"] = str(released)
            return arm
        self._journal.mark_rejected(
            idempotency_key=intent.idempotency_key,
            attempt_ordinal=int(intent.attempt_ordinal),
            reason_code=CANCELLED_BEFORE_SEND,
            occurred_at=self._clock(),
        )
        arm["reason_code"] = CANCELLED_BEFORE_SEND
        arm["state"] = "REJECTED"
        arm["released"] = True
        return arm

    def _hand_back(self, *, reservation_id: str, reason_code: str) -> bool | str:
        """Give a reservation back to B3. `True`, or the reason code of B3's refusal.

        Errors are returned rather than raised because a failed release is not a failed
        submission: the caller has a row to leave in a recoverable state and a result to report,
        and B3's exception type is not B7's to re-raise (:mod:`reconciler` takes the same view).
        A missing sink is `True` — a deployment with no release path never held anything.
        """
        if self._release is None:
            return True
        try:
            self._release(str(reservation_id), str(reason_code))
        except Exception as failure:  # noqa: BLE001 - B3's failure is not B7's crash
            return str(getattr(failure, "reason_code", "") or "RESERVATION_RELEASE_FAILED")
        return True

    def _record_cache_hit(self, *, batch: Batch, hypothesis_version_id: str) -> int:
        """One statistical attempt per child of a cached batch. Returns how many were written.

        §30's classification table says a `CACHE_HIT` returns the existing alpha ids with "**no
        HTTP, no quota**; still record an attempt", and §34's N-39 makes skipping that a refusal.
        The two halves are not in tension: platform quota and statistical trials are different
        currencies (R-5, the free-compute trap). A family that probes the same ten configs, gets
        them all from B3's cache and pays nothing has still looked at ten hypotheses, and a
        Deflated Sharpe computed against a trial count that ignores them is wrong in the
        direction that flatters the result.

        The key is the child's own `correlation_id`, which is derived from
        `(hypothesis_version_id, config_hash, child_index)` and therefore identical on a re-run of
        the same `SUBMIT_BATCH`. B5 replays on `attempt_key`, so a retried job records nothing
        twice — the same property that makes `FETCH_CHILD` safe to re-run. B5 prices the row at
        zero consumption itself (`consumed = outcome != "CACHE_HIT"`); B7 does not decide that and
        does not pass a `quota_cost` at all.

        A missing sink is not an error here. `SimulationJobs(ledger=None)` is the shape B7's own
        tests use, and `research_pipeline.budget_ledger_sink` already raises
        `GovernanceNotConfigured` when governance is required and no gate is wired — which is the
        right place for that refusal, since it is the only one that knows.

        No `simulation_path` is sent, so the sink's own `REMOTE_MULTISIM` default applies. That is
        deliberate: a cache hit is a remote trial whose answer happened to be on hand, and
        `attempt_ledger.classify_path` would read a literal `"CACHE"` as *unclassified* — a row
        that counts as neither remote nor local is a row that vanishes from both tallies.
        """
        if self._ledger is None:
            return 0
        for index, child in enumerate(batch.children):
            self._ledger(
                {
                    "ledger_row_key": batch.correlation_ids[index],
                    "outcome": "CACHE_HIT",
                    "config_hash": child.config_hash,
                    "hypothesis_version_id": hypothesis_version_id,
                    "correlation_id": batch.correlation_ids[index],
                    "child_index": index,
                    "reason_code": CACHE_HIT,
                }
            )
        self._emit(
            "SUBMISSION_CACHE_HIT",
            {
                "batch_hash": batch.batch_hash,
                "children": batch.size,
                "attempts_recorded": batch.size,
            },
        )
        return batch.size

    def _route_existing(
        self, *, row: Mapping[str, Any], batch: Batch, arm: dict[str, Any]
    ) -> dict[str, Any] | None:
        """What an existing journal row means for a re-run. `None` means "carry on and POST".

        §24 step 3 is the whole of this method, and it is the one place in B7 where the obvious
        reading is the dangerous one: *"there is no parent row, so the POST never landed, so send
        it"* is wrong in exactly the case that matters — the crash between the POST and the
        response. So an `INTENT` row is never re-POSTed on that reasoning. It becomes `UNKNOWN`,
        the reservation stays held, and a human decides.

        The one exception is an `INTENT` row carrying a `next_attempt_not_before`, and it is an
        exception because that timestamp is *B7's own writing*: the only path that sets it is the
        `RETRYABLE` deferral, and the only responses that reach that arm are `429`/`401`/`403`
        (`classify` sends 5xx to `UNKNOWN`, not `RETRYABLE`, because the request may have landed).
        All three are pre-acceptance refusals B3 has already released — nothing was created — so
        this row is a batch we know we did *not* send, and re-POSTing it is safe. A row with no
        such timestamp carries no such knowledge.
        """
        state = str(row["state"] or "")
        arm["existing_state"] = state
        if state == "SENT":
            parent_id = row["parent_id"]
            if parent_id:
                self._queue(POLL_PARENT, {"parent_id": str(parent_id)})
            arm["reason_code"] = "ALREADY_SENT"
            arm["parent_id"] = None if parent_id is None else str(parent_id)
            return arm
        if state == "UNKNOWN":
            self._queue(
                RECONCILE,
                {
                    "idempotency_key": arm["idempotency_key"],
                    "attempt_ordinal": arm["attempt_ordinal"],
                },
            )
            arm["reason_code"] = "AWAITING_RECONCILIATION"
            return arm
        if state in ("REJECTED", "RESOLVED"):
            arm["reason_code"] = ALREADY_SETTLED
            return arm
        if row["next_attempt_not_before"] is not None:
            return None
        self._journal.mark_unknown(
            idempotency_key=arm["idempotency_key"],
            attempt_ordinal=arm["attempt_ordinal"],
            batch_hash=batch.batch_hash,
            reason_code="INTENT_OF_UNKNOWN_FATE",
            occurred_at=self._clock(),
            held_units=batch.size,
            reservation_id=str(row["reservation_id"] or "") or None,
        )
        self._queue(
            RECONCILE,
            {
                "idempotency_key": arm["idempotency_key"],
                "attempt_ordinal": arm["attempt_ordinal"],
            },
        )
        arm["reason_code"] = "INTENT_OF_UNKNOWN_FATE"
        return arm

    def _post(
        self,
        *,
        batch: Batch,
        intent: SubmissionIntent,
        reservation: Any,
        arm: dict[str, Any],
        hypothesis_version_id: str,
        family_id: str,
        depth: int,
        cancel: Any = None,
    ) -> dict[str, Any]:
        """txn 2 and the follow-up work each edge implies. Outside any transaction (§23.2).

        The edge itself is taken inside `multisim_client.submit`; this method only reads back
        *which* edge was taken and does the next thing. It reads it from the row rather than from
        the classification, because the row is what a reconciliation will read after a crash here
        and the two must not be able to disagree.

        A row still in `INTENT` after the call is §9.2's deliberate no-edge arm, and it is the
        only case where this method has to re-derive the classification: `RESOURCE` goes down the
        ladder, `RETRYABLE` gets a `next_attempt_not_before` and a re-enqueue.
        """
        observed_at = self._clock()
        result = post_batch(
            batch=batch,
            reservation=reservation,
            journal=self._journal,
            quartermaster=self._handle,
            intent=intent,
            observed_at=observed_at,
        )
        row = self._store.journal_row(intent.idempotency_key, intent.attempt_ordinal)
        state = "INTENT" if row is None else str(row["state"] or "")
        arm["state"] = state
        arm["http_status"] = getattr(result, "status_code", None)

        if state == "SENT":
            parent_id = parent_handle(
                idempotency_key=intent.idempotency_key,
                attempt_ordinal=intent.attempt_ordinal,
            )
            arm["sent"] = True
            arm["parent_id"] = parent_id
            arm["quota_cost"] = int(getattr(result, "quota_cost", 0) or 0)
            self._queue(POLL_PARENT, {"parent_id": parent_id})
            return arm
        if state == "REJECTED":
            arm["reason_code"] = str((row or {})["resolution_reason"] or "PRE_ACCEPTANCE_FAILURE")
            return arm
        if state == "UNKNOWN":
            arm["reason_code"] = str((row or {})["resolution_reason"] or "UNKNOWN_EXTERNAL_STATE")
            self._queue(
                RECONCILE,
                {
                    "idempotency_key": intent.idempotency_key,
                    "attempt_ordinal": intent.attempt_ordinal,
                },
            )
            return arm

        response = response_from_result(result)
        classification = classify(response)
        arm["classification"] = classification.value
        if classification is Classification.RESOURCE:
            return self._shrink(
                batch=batch,
                intent=intent,
                arm=arm,
                response=response,
                hypothesis_version_id=hypothesis_version_id,
                family_id=family_id,
                depth=depth,
                cancel=cancel,
            )

        # `RETRYABLE`: a `429`, or a `401`/`403` B3 raised through after releasing. Nothing was
        # created, the reservation is B3's to have released, and the attempt stays `INTENT` under
        # the same key so the retry is the same submission rather than a second one.
        #
        # The wait is B1's fallback interval and not a `Retry-After`, because B3's
        # `SubmissionResult` does not carry the header — `response_from_result` reduces it to
        # eight credential-free facts and the header is not among them. Waiting the configured
        # interval is the conservative reading (S-14): it is never shorter than what the platform
        # would have asked for on the read path, and B7 may not widen B3's return type.
        seconds = max(1, int(response.retry_after_seconds or self._fallback))
        arm["reason_code"] = GATED
        arm["seconds_owed"] = seconds
        arm["not_before"] = self.defer(
            idempotency_key=intent.idempotency_key,
            attempt_ordinal=intent.attempt_ordinal,
            seconds=seconds,
            reason_code=str(response.reason_code or "RATE_LIMITED"),
        )
        self._queue(
            SUBMIT_BATCH,
            {
                "hypothesis_version_id": hypothesis_version_id,
                "family_id": family_id,
                "attempt_ordinal": intent.attempt_ordinal,
                "configs": [dict(child.settings) for child in batch.children],
            },
        )
        return arm

    def _shrink(
        self,
        *,
        batch: Batch,
        intent: SubmissionIntent,
        arm: dict[str, Any],
        response: Any,
        hypothesis_version_id: str,
        family_id: str,
        depth: int,
        cancel: Any = None,
    ) -> dict[str, Any]:
        """§9.5: one rung down the ladder, or the floor's reclassification.

        The original attempt is closed **before** the new ones are reserved, and the order is
        forced by the parent cap rather than chosen for tidiness: a ten-child batch occupies one
        parent slot and its two five-child replacements occupy two, so a ladder that reserved
        before releasing would compete with itself for slots and refuse at the top rung.

        `record_shrink` is called with no ``new_intents``. Its one-transaction guarantee exists so
        that a shrink can never be recorded while the old, larger reservation is still held — and
        here that cannot happen, because the release has already committed. Each replacement then
        goes through :meth:`_submit_one`, which reserves for its own size and writes its own
        `INTENT`, so the smaller batches are submitted at the cost they actually are.
        """
        occurred_at = self._clock()
        produced = resource_shrink.shrink(batch=batch, classification=Classification.RESOURCE)
        # Recomputed rather than assumed. `classify` reaching `RESOURCE` implies the phrase
        # matched, but the shrink row is the evidence a human reads when asking why a batch was
        # divided, and "the classifier said so" is not that evidence — F-2 requires the match on
        # B1's phrase list, so the row records the match itself.
        phrase = is_resource_error(response)

        if isinstance(produced, Reclassify):
            self._store.record_shrink(
                batch_id=batch.batch_id,
                ladder_index=resource_shrink.ladder_index(batch.size),
                from_size=batch.size,
                to_size=None,
                classification=Classification.RESOURCE.value,
                occurred_at=occurred_at,
                reclassified=True,
                new_classification=produced.classification.value,
                reason_code=produced.reason_code,
                http_status=getattr(response, "http_status", None),
                platform_status=getattr(response, "platform_status", None),
                resource_phrase_matched=phrase,
            )
            self._emit(
                "SHRINK_RECLASSIFIED",
                {
                    "batch_hash": produced.batch_hash,
                    "size": produced.size,
                    "reason_code": produced.reason_code,
                    "new_classification": produced.classification.value,
                },
            )
            self._journal.mark_unknown(
                idempotency_key=intent.idempotency_key,
                attempt_ordinal=intent.attempt_ordinal,
                batch_hash=intent.batch_hash,
                reason_code=produced.reason_code,
                occurred_at=occurred_at,
                held_units=batch.size,
                reservation_id=intent.reservation_id,
                http_status=getattr(response, "http_status", None),
                platform_status=getattr(response, "platform_status", None),
            )
            self._queue(
                RECONCILE,
                {
                    "idempotency_key": intent.idempotency_key,
                    "attempt_ordinal": intent.attempt_ordinal,
                },
            )
            arm["reason_code"] = produced.reason_code
            arm["reclassified"] = True
            return arm

        resource_shrink.verify_partition(batch, produced)
        self._journal.mark_rejected(
            idempotency_key=intent.idempotency_key,
            attempt_ordinal=intent.attempt_ordinal,
            reason_code="SHRUNK_AND_RESUBMITTED",
            occurred_at=occurred_at,
            classification=Classification.RESOURCE,
            http_status=getattr(response, "http_status", None),
            platform_status=getattr(response, "platform_status", None),
        )
        to_size = max(part.size for part in produced)
        self._store.record_shrink(
            batch_id=batch.batch_id,
            ladder_index=resource_shrink.ladder_index(to_size),
            from_size=batch.size,
            to_size=to_size,
            classification=Classification.RESOURCE.value,
            occurred_at=occurred_at,
            http_status=getattr(response, "http_status", None),
            platform_status=getattr(response, "platform_status", None),
            resource_phrase_matched=phrase,
        )
        self._emit(
            "RESOURCE_SHRINK",
            {
                "batch_hash": batch.batch_hash,
                "from_size": batch.size,
                "to_size": to_size,
                "parts": len(produced),
                "ladder_index": resource_shrink.ladder_index(to_size),
            },
        )
        arm["reason_code"] = "RESOURCE_SHRINK"
        arm["shrunk_to"] = to_size
        arm["parts"] = []
        for part in produced:
            key = determinism.idempotency_key(
                child_config_hashes=part.config_hashes,
                hypothesis_version_id=hypothesis_version_id,
                attempt_ordinal=intent.attempt_ordinal,
            )
            arm["parts"].append(
                self._submit_one(
                    batch=part,
                    idempotency_key=key,
                    attempt_ordinal=intent.attempt_ordinal,
                    hypothesis_version_id=hypothesis_version_id,
                    family_id=family_id,
                    depth=depth + 1,
                    cancel=cancel,
                )
            )
        arm["sent"] = any(bool(part.get("sent")) for part in arm["parts"])
        return arm

    # -- POLL_PARENT ---------------------------------------------------------

    def poll_parent(
        self, payload: Mapping[str, Any], checkpoint: Any = None, token: Any = None
    ) -> dict[str, Any]:
        """§9.3: poll one parent to a terminal status, then queue the fan-out.

        The loop, the `Retry-After` floor, the poll rows and the abandonment bound all live in
        `ParentPoller`; this handler is the B4 shape around it. It returns the *state* it observed
        and not a verdict — an abandoned poll returns the last thing the platform said while the
        journal says `UNKNOWN`, and reading a verdict off the return value would lose that.

        A terminal parent with trustworthy `children[]` gets exactly one `FETCH_CHILD` enqueued,
        at the first unfetched index, not one per child. `ChildFanout.fetch_all` walks the rest
        sequentially — the platform serves them that way (§9.4) — so nine extra jobs would be
        nine workers contending for one sequence.
        """
        parent_id = str(payload.get("parent_id") or "")
        result: dict[str, Any] = {"kind": POLL_PARENT, "parent_id": parent_id}
        if not parent_id:
            result["reason_code"] = NOTHING_TO_DO
            return result
        try:
            state = self.poller.poll(
                parent_id=parent_id,
                token=_Token(token),
                checkpoint=_Checkpoint(checkpoint),
            )
        except SimulationError as failure:
            result["reason_code"] = str(getattr(failure, "reason_code", "") or PARENT_MISSING)
            return result

        result["status"] = state.status
        result["terminal"] = state.terminal
        result["poll_count"] = int(state.poll_count)
        result["child_count"] = None if state.children is None else len(state.children)
        if not state.children_trustworthy:
            result["reason_code"] = None if state.terminal else CHILDREN_PENDING
            return result
        row = self._store.parent(parent_id)
        index = self._store.next_child_index(parent_id, child_count=len(state.children))
        if index is None:
            result["reason_code"] = "CHILDREN_FETCHED"
            return result
        self._queue(
            FETCH_CHILD,
            {
                "parent_id": parent_id,
                "child_index": int(index),
                "idempotency_key": None if row is None else row["idempotency_key"],
                "attempt_ordinal": 1 if row is None else int(row["attempt_ordinal"] or 1),
            },
        )
        result["next_child_index"] = int(index)
        return result

    # -- FETCH_CHILD ---------------------------------------------------------

    def fetch_child(
        self, payload: Mapping[str, Any], checkpoint: Any = None, token: Any = None
    ) -> dict[str, Any]:
        """§9.4: fan the parent out into one `sim_child` row per child, then queue evidence.

        The handler re-reads the parent with one documented `GET` before fanning out, and that
        read is not redundant. `sim_parent` stores a `child_count` and no child *ids*: the ids
        live only in the platform's `children[]`, which is only trustworthy on a terminal parent
        (U-13). Storing them at submission time is not an option either — they do not exist until
        the platform creates them — so the choice is one read here or a schema that caches
        platform-assigned ids B7 has no way to validate.

        A non-terminal parent, or a terminal one whose `children[]` is absent, re-queues a poll and
        returns `CHILDREN_PENDING`. That is §8.2's real state and not an error: the fan-out has
        nothing to fan out yet.
        """
        parent_id = str(payload.get("parent_id") or "")
        result: dict[str, Any] = {"kind": FETCH_CHILD, "parent_id": parent_id}
        if not parent_id:
            result["reason_code"] = NOTHING_TO_DO
            return result
        if self._store.parent(parent_id) is None:
            result["reason_code"] = PARENT_MISSING
            return result

        outcome = self.poller.poll_once(parent_id=parent_id)
        state = outcome.state
        result["resolution"] = outcome.resolution
        if state is None or not state.children_trustworthy:
            self._queue(POLL_PARENT, {"parent_id": parent_id})
            result["reason_code"] = CHILDREN_PENDING
            result["status"] = None if state is None else state.status
            return result

        results = self.fanout.fetch_all(
            parent=state, token=_Token(token), checkpoint=_Checkpoint(checkpoint)
        )
        result["children"] = len(results)
        result["tally"] = tally(results)
        queued: list[str] = []
        for child in results:
            if not child.alpha_id:
                continue
            if self._store.packet_for(child.child_id) is not None:
                continue
            if self._queue(
                FETCH_RECORD_SETS,
                {
                    "child_id": child.child_id,
                    "alpha_id": child.alpha_id,
                    "parent_id": child.parent_id,
                },
            ):
                queued.append(child.child_id)
        result["record_set_jobs"] = queued
        return result

    # -- FETCH_RECORD_SETS ---------------------------------------------------

    def fetch_record_sets(
        self, payload: Mapping[str, Any], checkpoint: Any = None, token: Any = None
    ) -> dict[str, Any]:
        """§9.7 and §9.8: nineteen reads, then one evidence packet.

        Provenance is looked up and never defaulted. A packet cites a preregistration id and a
        rule-bundle hash, B7 stores neither, and the only honest route to them is the family the
        submission was made under: child → `sim_parent` → `sim_submission_journal.family_id` →
        B6's `PreregistrationStore.for_family`. When that lookup yields nothing the handler
        refuses with `PROVENANCE_UNAVAILABLE` (S-14) rather than writing a packet that cites a
        preregistration nobody made — an uncitable packet is a recoverable inconvenience, a packet
        citing a fabricated prereg id is a falsified audit trail.

        A packet that already exists for this `(child_id, schema_version)` short-circuits before
        the reads. Nineteen `GET`s to rebuild a packet the store will refuse to insert is quota
        spent to learn nothing.
        """
        child_id = str(payload.get("child_id") or "")
        result: dict[str, Any] = {"kind": FETCH_RECORD_SETS, "child_id": child_id}
        if not child_id:
            result["reason_code"] = NOTHING_TO_DO
            return result
        row = self._store.child(child_id)
        if row is None:
            result["reason_code"] = CHILD_MISSING
            return result
        alpha_id = str(row["alpha_id"] or payload.get("alpha_id") or "")
        if not alpha_id:
            result["reason_code"] = NO_ALPHA
            return result
        if self._store.packet_for(child_id) is not None:
            result["reason_code"] = PACKET_EXISTS
            return result

        child = child_result_from_row(row)
        provenance = self._provenance_for(child)
        if provenance is None:
            result["reason_code"] = PROVENANCE_MISSING
            return result
        config_hash = provenance.get("config_hash") or ""
        if not config_hash:
            result["reason_code"] = "CONFIG_HASH_UNKNOWN"
            return result

        report = self.fetcher.fetch(alpha_id=alpha_id, token=_Token(token))
        result["availability"] = dict(report.counts)
        result["missing_evidence"] = list(report.missing_evidence)
        built = self.builder.build(
            child=child,
            record_sets=report.refs,
            prereg_id=str(provenance["prereg_id"]),
            rule_bundle_hash=str(provenance["rule_bundle_hash"]),
            config_hash=str(config_hash),
            tables=report.tables,
        )
        stored = self._store.store_packet(
            packet=built.packet, created_at=self._clock(), record_sets=report.refs
        )
        result["packet_id"] = built.packet.packet_id
        result["stored"] = bool(stored)
        result["complete"] = bool(built.complete)
        if not stored:
            result["reason_code"] = PACKET_EXISTS
        return result

    def _provenance_for(self, child: Any) -> dict[str, Any] | None:
        """The prereg id, rule-bundle hash and config hash a packet has to cite. `None` if absent.

        Three hops, each of them a stored row rather than a guess: the parent names the
        `idempotency_key`, the journal row under that key names the `family_id`, and B6 owns the
        map from family to preregistration. The config hash comes from `sim_batch_child` by
        correlation id, which is the row that recorded what was actually submitted — reading it
        off the live config would let a config edited after submission rewrite history.
        """
        parent = self._store.parent(str(child.parent_id))
        if parent is None:
            return None
        journal_row = self._store.journal_row(
            str(parent["idempotency_key"] or ""), int(parent["attempt_ordinal"] or 1)
        )
        if journal_row is None:
            return None
        batch_child = self._store.batch_child_for_correlation(str(child.correlation_id))
        config_hash = "" if batch_child is None else str(batch_child["config_hash"] or "")
        if self._provenance is None:
            return None
        record = self._provenance(str(journal_row["family_id"] or ""))
        if record is None:
            return None
        prereg_id = _attr(record, "preregistration_id") or _attr(record, "prereg_id")
        bundle = _attr(record, "rule_bundle_hash")
        if not prereg_id or not bundle:
            return None
        return {
            "prereg_id": str(prereg_id),
            "rule_bundle_hash": str(bundle),
            "config_hash": config_hash,
            "family_id": str(journal_row["family_id"] or ""),
        }

    # -- LOCAL_SCREEN --------------------------------------------------------

    def local_screen(
        self, payload: Mapping[str, Any], checkpoint: Any = None, token: Any = None
    ) -> dict[str, Any]:
        """§10.4: one local BrainLabs screen, counted as a statistical trial.

        The one handler that is deliberately **not** idempotent. `(config_hash, window,
        run_ordinal)` is unique and the ordinal increments on every run, so a re-run is a second
        trial and is counted as one (U-7, I3). Making it idempotent is the free-compute trap: a
        local run costs no platform quota, which makes it feel free, and it is not — it is a look
        at the data, and looks are what multiple-comparison correction is spending.

        Neither an absent SDK nor a disabled setting raises. Both come back as an outcome with
        `recorded=False` and a reason, because a screening tier that can take the remote path down
        is not optional.
        """
        result: dict[str, Any] = {"kind": LOCAL_SCREEN}
        configs = configs_from(payload.get("configs") or ())
        if not configs:
            single = payload.get("config")
            configs = configs_from((single,)) if isinstance(single, Mapping) else ()
        if not configs:
            result["reason_code"] = NOTHING_TO_DO
            return result
        hypothesis = str(payload.get("hypothesis_version_id") or "")
        window = str(payload.get("window") or "")
        cancel = _Token(token)
        screened: list[dict[str, Any]] = []
        recorded = 0
        for config in configs:
            if cancel.cancelled():
                result["reason_code"] = CANCELLED
                break
            outcome = self.screener.screen(
                config=config,
                hypothesis_version_id=hypothesis,
                window=window,
                attempt_key=str(payload.get("attempt_key") or ""),
            )
            # Counted off the outcome, not off its event payload. `ScreenOutcome.as_event` has no
            # `recorded` key — the event *name* carries that distinction — so summing the payloads
            # reported zero screens recorded no matter how many rows were written.
            recorded += 1 if outcome.recorded else 0
            screened.append(outcome.as_event())
        result["screens"] = screened
        result["recorded"] = recorded
        result.setdefault("reason_code", None)
        return result

    # -- RECONCILE -----------------------------------------------------------

    def reconcile(
        self, payload: Mapping[str, Any], checkpoint: Any = None, token: Any = None
    ) -> dict[str, Any]:
        """§9.10: one quarantined attempt, or the whole startup sweep.

        Two jobs in one kind because they are the same operation at two scales, and the payload
        says which: an `idempotency_key` reconciles that attempt, no key runs `startup_reconcile`.
        Splitting them into two kinds would have meant a second registry entry for a handler whose
        body is one `if`.

        Nothing here resolves a quarantine on an assumption. §25 allows three kinds of evidence —
        a `progress_url` read, an alpha lookup by correlation id, or a named human — and the
        reconciler refuses anything else; an inconclusive attempt is recorded as inconclusive and
        the units stay held.
        """
        key = str(payload.get("idempotency_key") or "")
        result: dict[str, Any] = {"kind": RECONCILE, "idempotency_key": key or None}
        if key:
            try:
                outcome = self.reconciler.reconcile_one(
                    idempotency_key=key,
                    attempt_ordinal=int(payload.get("attempt_ordinal") or 1),
                )
            except SimulationError as failure:
                result["reason_code"] = str(
                    getattr(failure, "reason_code", "") or "JOURNAL_ROW_MISSING"
                )
                return result
            result["conclusive"] = bool(outcome.conclusive)
            result["evidence_kind"] = outcome.evidence_kind
            result["resolved_state"] = outcome.resolved_state
            result["reason_code"] = outcome.reason_code
            return result
        report = self.reconciler.startup_reconcile()
        result["clean"] = bool(report.clean)
        result["enqueued"] = len(report.enqueued)
        result["intents_quarantined"] = len(report.intents_quarantined)
        result["refusals"] = [list(item) for item in report.refusals]
        result["reason_code"] = None
        return result

    # -- B4 registration -----------------------------------------------------

    def bound(self) -> dict[str, Callable[..., dict[str, Any]]]:
        """The six kinds mapped to their bound methods.

        Returned as data so a caller can register a subset — a worker pool that only screens
        locally has no business holding a submission handle — and so a test can call a handler
        directly with a plain dict and no queue at all.
        """
        return {
            SUBMIT_BATCH: self.submit_batch,
            POLL_PARENT: self.poll_parent,
            FETCH_CHILD: self.fetch_child,
            FETCH_RECORD_SETS: self.fetch_record_sets,
            LOCAL_SCREEN: self.local_screen,
            RECONCILE: self.reconcile,
        }


# -- the B4 seam --------------------------------------------------------------

def handlers(jobs: SimulationJobs) -> dict[str, Callable[..., dict[str, Any]]]:
    """The six kinds as plain functions B4 can annotate.

    Plain functions and not the bound methods, because `register_handler` does
    ``setattr(handler, "requires_quartermaster", ...)`` and a bound method has no writable
    attributes. Wrapping is the difference between "B7 registers" and "B7 raises `AttributeError`
    at wiring time", and the wrapper is also where B4's positional
    ``(payload, checkpoint, token)`` becomes B7's keyword shape.
    """
    bound = jobs.bound()

    def wrap(kind: str, method: Callable[..., dict[str, Any]]) -> Callable[..., dict[str, Any]]:
        def handler(
            payload: Mapping[str, Any] | None = None,
            checkpoint: Any = None,
            token: Any = None,
        ) -> dict[str, Any]:
            return method(dict(payload or {}), checkpoint, token)

        handler.__name__ = f"b7_{kind.lower()}"
        handler.__qualname__ = handler.__name__
        handler.__doc__ = method.__doc__
        return handler

    return {kind: wrap(kind, method) for kind, method in bound.items()}


def register_all(
    jobs: SimulationJobs, *, kinds: Sequence[str] | None = None
) -> dict[str, Callable[..., dict[str, Any]]]:
    """Register B7's handlers with `core.queue.job_kinds`. Returns what was registered.

    All six kinds are already in B4's `SUPPORTED_JOB_KINDS`, so this changes no registry and adds
    no kind — it fills in the six handlers that were declared and unimplemented. `SUBMIT_BATCH` is
    already in B4's `_REQUIRES_QUARTERMASTER`, and `register_handler` refuses to register it with
    `requires_quartermaster=False`, so the one path that spends quota cannot be wired around B3
    even by a caller trying to.

    ``kinds`` narrows the registration for a worker pool with a narrower job. Registering
    `SUBMIT_BATCH` in a process that holds no submission handle would make the queue offer work
    the process can only refuse.
    """
    from ..queue.job_kinds import register_handler

    wanted = tuple(kinds) if kinds is not None else JOB_KINDS
    built = handlers(jobs)
    registered: dict[str, Callable[..., dict[str, Any]]] = {}
    for kind in wanted:
        if kind not in built:
            raise SimulationError(f"not a B7 job kind: {kind}", reason_code="UNKNOWN_JOB_KIND")
        register_handler(
            kind, built[kind], requires_quartermaster=True if kind == SUBMIT_BATCH else None
        )
        registered[kind] = built[kind]
    return registered
