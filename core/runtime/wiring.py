"""Composition root: every durable store built once, and the nine handlers bound.

Two facts about this repository make this file necessary, and both are checkable rather
than argued.

First, ``core.queue.job_kinds._HANDLERS`` is empty at import, and the two functions that
fill it — `core.fields.service.register_b6_handlers` and
`core.simulation.jobs.register_all` — have no caller outside ``tests/``. Nine of B4's
eighteen declared kinds have a written implementation and none of them was ever
registered in a running process, so `JobStore.enqueue` refuses all eighteen: it calls
`ensure_enqueuable`, which raises ``job kind has no registered handler``.

Second, every store from B4 to B8 takes a path and nothing decides what that path is.
``gui/main_window.py:229`` already had to fix this once for two databases, anchoring them
at the package directory, because a relative database name moves when the process's
working directory does — and a queue in a second file is a queue nobody drains.

So this module owns three things and no others: **where** the durable files live, **which**
collaborators each handler was bound to, and **what order** startup runs in. It computes no
statistic and reaches no network. A gate decision or a trial count appearing here would be a
second answer to a question a B-part already answered.

Two deliberate refusals, both because the alternative is a fabricated value:

* The nine kinds with no implementation anywhere (`SCOUT_FIELDS`, `WRITE_TEMPLATES`,
  `RUN_COUNCIL_SEAT`, `RUN_GATE`, `SENTINEL_SWEEP`, …) are left unregistered and reported in
  :attr:`WiringReport.unhandled`. `ensure_enqueuable` then refuses them, which is the honest
  state; a stub handler would make the queue offer work that cannot be done.
* `DatasetUsageMonitor` needs an ``at_risk_threshold`` and no document in this repository
  fixes one — only the platform's own ``DISABLE_ABOVE = 0.30`` ceiling. Passing a number
  here would be a policy nobody set, so the monitor is opt-in and §24's usage audit is
  skipped, reported, when it is absent.

The handler registry is process-global; that is a property of B4, not a choice made here.
`build_runtime` records every kind that already had a handler when it ran
(:attr:`WiringReport.rebound`) rather than rebinding silently, because two runtimes in one
process share one registry and the last writer wins.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping

from ..queue import job_kinds
from ..queue.job_store import JobStore
from ..queue.worker import QueueWorker

#: ``generation_two/``. Three parents up from ``core/runtime/wiring.py``, and the same
#: anchor `gui/main_window.py` uses, so the GUI and the runtime open the same files.
PACKAGE_ROOT = Path(__file__).resolve().parents[2]

#: Store → filename. The five that already have production callers are spelled exactly as
#: those callers spell them — `gui/main_window.py` for `entities`/`b8`/`simulations`/
#: `quartermaster` and `core/research_pipeline.py` for `governance` — so this module opens
#: the databases the running application already writes rather than a private copy.
#:
#: ``queue`` and ``fields`` are new: `JobStore` and `FieldStore` have no non-test
#: constructor anywhere in the repository, so no established name exists to match. They
#: follow the same convention as the other five.
DB_NAMES: Mapping[str, str] = {
    "entities": "generation_two_entities.db",
    "b8": "generation_two_b8.db",
    "simulations": "generation_two_simulations.db",
    "governance": "generation_two_governance.db",
    "quartermaster": "generation_two_backtests.db",
    "queue": "generation_two_queue.db",
    "fields": "generation_two_fields.db",
}

#: The nine kinds B4 declares and nothing implements, as of this commit. Kept as data so
#: :attr:`WiringReport.unhandled` is a comparison against a written expectation rather than
#: whatever the registry happened to contain.
UNIMPLEMENTED_KINDS: tuple[str, ...] = (
    "SCOUT_FIELDS",
    "SCOUT_RULES",
    "WRITE_TEMPLATES",
    "REPAIR_TEMPLATE",
    "RUN_COUNCIL_SEAT",
    "RUN_GATE",
    "SENTINEL_SWEEP",
    "RECOMPUTE_FAMILY_ADJUSTMENT",
    "SEED_CALIBRATION",
)

#: B6's three kinds and the keyword each handler takes its collaborator under. The handlers
#: fall back to ``payload.get(<name>)``, which cannot work in a running process: `enqueue`
#: JSON-dumps the payload, so a live `Funnel` cannot travel in one. Binding here is what
#: makes the fallback unreachable rather than merely unused.
B6_COLLABORATOR_KEYWORD: Mapping[str, str] = {
    "REFRESH_CATALOGUE_SNAPSHOT": "catalogue",
    "RUN_FIELD_FUNNEL": "funnel",
    "AUDIT_PROVENANCE": "auditor",
}


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass(frozen=True)
class RuntimePaths:
    """Where the durable files are. One object, so nothing else has to guess.

    Anchored rather than relative because the failure is silent: a process started from a
    different directory gets a second empty database, every read returns nothing, and the
    run looks like a system with no history instead of a system that cannot find its own.
    """

    root: Path
    entities: Path
    b8: Path
    simulations: Path
    governance: Path
    quartermaster: Path
    queue: Path
    fields: Path

    @classmethod
    def anchored(cls, root: str | Path | None = None) -> "RuntimePaths":
        """The seven paths under ``root``, defaulting to the package directory."""
        base = Path(root).expanduser().resolve() if root is not None else PACKAGE_ROOT
        return cls(root=base, **{name: base / file for name, file in DB_NAMES.items()})

    def as_dict(self) -> dict[str, str]:
        return {name: str(getattr(self, name)) for name in ("root", *DB_NAMES)}


@dataclass(frozen=True)
class WiringReport:
    """What got bound, what did not, and which capabilities the process actually has.

    Every field is an observation about *this* process. `complete` is deliberately false
    today and will stay false until something implements the other nine kinds: a report that
    called a nine-of-eighteen registry complete would be the fabricated green the whole layer
    exists to prevent.
    """

    registered: tuple[str, ...] = ()
    rebound: tuple[str, ...] = ()
    unhandled: tuple[str, ...] = ()
    quartermaster_kinds: tuple[str, ...] = ()
    #: I3. False means B7's child fan-out has nowhere to record a trial, so an attempt could
    #: run without being counted. The controller refuses to start a remote run on a false.
    attempt_ledger_wired: bool = False
    #: A `PlatformGateway` is present, so B7's six kinds could be registered at all.
    platform_boundary: bool = False
    #: A narrowed `B7SubmissionHandle` is present, so `SUBMIT_BATCH` has a POST path.
    submission_handle: bool = False
    #: §24's usage audit ran. False when no ``at_risk_threshold`` was supplied.
    usage_monitor: bool = False

    @property
    def complete(self) -> bool:
        """Every kind B4 declares has a handler in this process."""
        return not self.unhandled

    def to_dict(self) -> dict[str, Any]:
        return {
            "registered": list(self.registered),
            "rebound": list(self.rebound),
            "unhandled": list(self.unhandled),
            "quartermaster_kinds": list(self.quartermaster_kinds),
            "attempt_ledger_wired": self.attempt_ledger_wired,
            "platform_boundary": self.platform_boundary,
            "submission_handle": self.submission_handle,
            "usage_monitor": self.usage_monitor,
            "complete": self.complete,
        }


@dataclass(frozen=True)
class Runtime:
    """The built system: seven stores, five collaborators, and what was wired.

    Frozen because composition happens once. A caller that wants a different funnel builds a
    second `Runtime`; mutating this one would leave the registry pointing at collaborators
    the object no longer names, and the registry is the thing a queue worker reads.
    """

    paths: RuntimePaths
    entities: Any
    b8: Any
    simulations: Any
    queue: JobStore
    fields: Any
    budget: Any
    catalogue: Any
    funnel: Any
    auditor: Any
    journal: Any
    quarantine: Any
    report: WiringReport
    quartermaster: Any | None = None
    #: `SimulationJobs`, or ``None`` when no `PlatformGateway` was available. None means
    #: B7's six kinds are unregistered, not that they were stubbed.
    jobs: Any | None = None
    #: `DatasetUsageMonitor`, or ``None`` when no ``at_risk_threshold`` was supplied.
    monitor: Any | None = None
    #: `CsvCache`, or ``None``. Absent means §24 step 6 verifies nothing and says so.
    cache: Any | None = None

    def worker(self, *, worker_id: str, **options: Any) -> QueueWorker:
        """A `QueueWorker` over this runtime's queue, holding this runtime's Quartermaster.

        The Quartermaster is passed because `handler_for` refuses a `SUBMIT_BATCH` or
        `REFRESH_CATALOGUE_SNAPSHOT` handler without one (B4's `_REQUIRES_QUARTERMASTER`).
        A worker built without it can still drain every local kind and will refuse the two
        that spend quota — which is the correct shape for a screening-only process.
        """
        options.setdefault("quartermaster", self.quartermaster)
        return QueueWorker(self.queue, worker_id=worker_id, **options)


# -- the two adapters B7 declares and leaves to its caller ---------------------


def enqueue_sink(
    store: JobStore, *, quartermaster: Any | None = None, max_attempts: int = 3
) -> Callable[[str, Mapping[str, Any]], None]:
    """B7's ``EnqueueSink`` over B4's `JobStore`.

    `core/simulation/reconciler.py:98` states why this adapter exists rather than a direct
    import: a `JobStore` handed to B7 would bring ``quartermaster=`` with it, *"a submission
    path into a module whose whole purpose is that a crash cannot cause one"*. So B7 emits
    ``(kind, payload)`` and the wiring supplies everything B4 additionally needs.

    B7's chained payloads are id-only by design — ``{"parent_id": …}``, ``{"child_id": …}`` —
    so the queue row's lineage columns are read from the payload when present and left empty
    when not. The lineage is in the `SimStore` rows those ids point at; copying a guess into
    the queue row would put a second, divergent answer next to the real one.
    """

    def enqueue(kind: str, payload: Mapping[str, Any]) -> None:
        body = dict(payload or {})
        store.enqueue(
            kind=str(kind),
            payload=body,
            hypothesis_version_id=body.get("hypothesis_version_id"),
            program_id=body.get("program_id"),
            family_id=body.get("family_id"),
            quartermaster=quartermaster,
            max_attempts=int(max_attempts),
        )

    return enqueue


def attribution_from_sim_store(
    store: Any,
) -> Callable[[Mapping[str, Any]], tuple[str | None, str | None]]:
    """Resolve ``(family_id, reservation_id)`` for a B7 ledger row, from stored rows only.

    B5 counts trials per family; B7 cannot see a ``family_id`` at all — `child_fanout.py:84`
    says so and is why the ledger seam is a callable. The chain is four hops, every one of
    them a row this repository already writes: ``correlation_id`` → `sim_batch_child` →
    ``batch_id`` → `sim_batch` → ``(idempotency_key, attempt_ordinal)`` → the submission
    journal, which carries both ``family_id`` and ``reservation_id`` ``NOT NULL``.

    The ``reservation_id`` matters as much as the family. `BudgetGate.record_attempt` reserves
    a *fresh* trial when it is given none, so recording a child without it would charge a
    second trial for a simulation whose budget was reserved before the POST — B5's correction
    would then tighten on attempts that never happened.

    Returns ``(None, None)`` when any hop is missing. It never guesses: a wrong family charges
    the trial to the wrong multiple-comparison correction, which is worse than an attempt the
    caller can see was not attributed.
    """

    def attribution(row: Mapping[str, Any]) -> tuple[str | None, str | None]:
        correlation_id = row.get("correlation_id")
        if not correlation_id:
            return (str(row["family_id"]) if row.get("family_id") else None, None)
        child = store.batch_child_for_correlation(str(correlation_id))
        batch = store.batch(str(child["batch_id"])) if child else None
        key = (batch or {}).get("idempotency_key")
        ordinal = (batch or {}).get("attempt_ordinal")
        if not key or ordinal is None:
            return (str(row["family_id"]) if row.get("family_id") else None, None)
        journal = store.journal_row(str(key), int(ordinal)) or {}
        family = journal.get("family_id") or row.get("family_id")
        reservation = journal.get("reservation_id")
        return (str(family) if family else None, str(reservation) if reservation else None)

    return attribution


def attempt_ledger_sink(
    gate: Any,
    *,
    attribution: Callable[[Mapping[str, Any]], tuple[str | None, str | None]],
    on_skip: Callable[[str, Mapping[str, Any]], None] | None = None,
) -> Callable[[Mapping[str, Any]], None]:
    """B7's ``LedgerSink`` over B5's `BudgetGate`. This is where I3 is actually satisfied.

    Every settled child becomes one `record_attempt`, keyed by the platform's own simulation
    id. `child_fanout.py:598` fixes that key and explains the arithmetic: a fresh uuid would
    make every replay of a `FETCH_CHILD` a new trial and B5's correction would loosen on each
    retry. The same key is what makes a replay return the original row instead of consuming a
    second trial, so the crash-safety property is the idempotency property.

    A refusal is recorded and not raised. Three reasons, in order of how much they matter:
    the attempt being recorded has *already happened* on the platform, so losing the record
    understates the search that I3 exists to count; a raise here would fail the `FETCH_CHILD`
    job whose real work is storing the platform's answer; and `record_attempt` has already
    emitted its own ``BudgetExhausted`` event outside the transaction, so the refusal is in
    B5's audit trail whatever this function does with the exception. Exhaustion still stops the
    run — through `BudgetGate.state(family_id).exhausted`, which is the designed path.
    """

    def ledger(row: Mapping[str, Any]) -> None:
        family_id, reservation_id = attribution(row)
        if not family_id:
            _skip(on_skip, "ATTEMPT_FAMILY_UNRESOLVED", row)
            return
        try:
            gate.record_attempt(
                family_id,
                outcome=str(row.get("outcome") or "UNKNOWN"),
                simulation_path=str(row.get("simulation_path") or ""),
                config_hash=row.get("config_hash"),
                reason=row.get("reason_code"),
                reservation_id=reservation_id,
                attempt_key=str(row.get("ledger_row_key") or ""),
            )
        except KeyError:
            _skip(on_skip, "ATTEMPT_FAMILY_NOT_REGISTERED", row)
        except Exception as exc:  # noqa: BLE001 - see the docstring: recorded, never raised
            _skip(on_skip, f"ATTEMPT_REFUSED:{type(exc).__name__}", row)

    return ledger


def _skip(
    on_skip: Callable[[str, Mapping[str, Any]], None] | None,
    reason: str,
    row: Mapping[str, Any],
) -> None:
    """Report an attempt that was not counted. Never the row itself: a ledger row carries a
    ``config_hash`` and an ``alpha_id``, and a skip notice is a place they do not need to be."""
    if on_skip is None:
        return
    on_skip(
        reason,
        {
            "ledger_row_key": str(row.get("ledger_row_key") or ""),
            "correlation_id": str(row.get("correlation_id") or ""),
            "outcome": str(row.get("outcome") or ""),
            "simulation_path": str(row.get("simulation_path") or ""),
        },
    )


# -- handler registration -----------------------------------------------------


def bind_b6_handlers(
    *, catalogue: Any, funnel: Any, auditor: Any
) -> dict[str, Callable[..., dict[str, Any]]]:
    """B6's three handlers with their collaborators closed over, as plain functions.

    Plain functions for the reason `core/simulation/jobs.py:1514` already records for B7:
    `register_handler` does ``setattr(handler, "requires_quartermaster", …)`` and a bound
    method has no writable attributes. Closed over rather than passed through the payload
    because `JobStore.enqueue` JSON-dumps the payload — a live `Funnel` cannot survive that
    trip, so the handlers' ``payload.get("funnel")`` fallback is unreachable in a real queue
    and binding is the only registration that works outside a direct call.
    """
    collaborators = {"catalogue": catalogue, "funnel": funnel, "auditor": auditor}

    def wrap(kind: str, raw: Callable[..., dict[str, Any]]) -> Callable[..., dict[str, Any]]:
        keyword = B6_COLLABORATOR_KEYWORD[kind]
        bound = collaborators[keyword]

        def handler(
            payload: Mapping[str, Any] | None = None,
            checkpoint: Any = None,
            token: Any = None,
        ) -> dict[str, Any]:
            return raw(dict(payload or {}), checkpoint, token, **{keyword: bound})

        handler.__name__ = f"b6_{kind.lower()}"
        handler.__qualname__ = handler.__name__
        handler.__doc__ = raw.__doc__
        return handler

    from ..fields.service import B6_HANDLERS

    return {kind: wrap(kind, raw) for kind, raw in B6_HANDLERS.items()}


def register_handlers(
    *,
    catalogue: Any,
    funnel: Any,
    auditor: Any,
    jobs: Any | None = None,
    b7_kinds: tuple[str, ...] | None = None,
) -> WiringReport:
    """Fill B4's registry, and report exactly what that process can now run.

    B6 goes through `register_b6_handlers` rather than around it: that function is where
    ``REFRESH_CATALOGUE_SNAPSHOT`` is registered with ``requires_quartermaster=True``
    explicitly, and its own docstring says why — *"a default that silently flips is a request
    that silently escapes"*. The ``register`` argument it takes is injected for precisely this
    reason, so the shim below substitutes each collaborator-bound wrapper for the raw module
    function while leaving that decision where B6 made it.

    B7 goes through `register_all`, which refuses to register `SUBMIT_BATCH` with
    ``requires_quartermaster=False``. Neither registrar is bypassed, so the one path that
    spends quota cannot be wired around B3 from here either.
    """
    before = tuple(kind for kind in job_kinds.SUPPORTED_JOB_KINDS if job_kinds.has_handler(kind))
    bound = bind_b6_handlers(catalogue=catalogue, funnel=funnel, auditor=auditor)

    def register(kind: str, _raw: Any, *, requires_quartermaster: bool | None = None) -> None:
        job_kinds.register_handler(
            kind, bound[kind], requires_quartermaster=requires_quartermaster
        )

    from ..fields.service import register_b6_handlers

    registered = list(register_b6_handlers(register))
    if jobs is not None:
        from ..simulation.jobs import register_all

        registered.extend(register_all(jobs, kinds=b7_kinds))

    handled = frozenset(registered) | frozenset(before)
    return WiringReport(
        registered=tuple(sorted(registered)),
        rebound=tuple(sorted(frozenset(before) & frozenset(registered))),
        unhandled=tuple(k for k in job_kinds.SUPPORTED_JOB_KINDS if k not in handled),
        quartermaster_kinds=tuple(
            sorted(k for k in registered if job_kinds.requires_quartermaster(k))
        ),
    )


# -- the composition root ------------------------------------------------------


def build_runtime(
    *,
    root: str | Path | None = None,
    paths: RuntimePaths | None = None,
    session: Any | None = None,
    quartermaster: Any | None = None,
    gateway: Any | None = None,
    handle: Any | None = None,
    release: Callable[[str, str], None] | None = None,
    screener: Any | None = None,
    preregistrations: Any | None = None,
    at_risk_threshold: float | None = None,
    cache: Any | None = None,
    program_trial_budget: int | None = None,
    clock: Callable[[], str] = _utc_now,
    on_event: Callable[[str, Mapping[str, Any]], None] | None = None,
    b7_kinds: tuple[str, ...] | None = None,
    register: bool = True,
) -> Runtime:
    """Build the seven stores and the five collaborators, and bind the handlers.

    Nothing here runs. `build_runtime` opens databases, migrates them (each store's
    constructor does that), and fills B4's registry; `start` is the separate call that runs
    B6's and B8's startup sequences. Split in two because a caller that only wants to read a
    read model — the GUI's `_build_alphaforge_provider`, for instance — must not be made to
    run a reconciliation to get a store, and a caller that *is* starting a run must not be
    able to skip one by forgetting an argument.

    ``session`` builds the Quartermaster and, through it, the platform boundary; without one
    the runtime is complete except that B7's six kinds stay unregistered and B6's catalogue
    has no live source. That is the ordinary CI shape and it is reported, not simulated.
    Passing ``gateway`` directly is how a test drives the full pipeline against scripted
    platform responses without a session existing at all.

    ``program_trial_budget`` is forwarded only when given, so the number lives in exactly one
    place — `BudgetGate.__init__`'s own default. The `BudgetGate` is always built with
    ``quartermaster_db_path``: `core/multiple_testing/budget_tracker.py:96` records why, and
    it is I3 again — *"without it this tracker reports only the locally recorded half of the
    search and understates every family"*.
    """
    from ..b8_store import B8Store
    from ..entities.store import EntityStore
    from ..fields.catalogue import FieldCatalogue, MeteredReadTransport
    from ..fields.dataset_usage_monitor import DatasetUsageMonitor
    from ..fields.field_store import FieldStore
    from ..fields.funnel import Funnel
    from ..governance.budget_reservation import BudgetGate
    from ..scouts.provenance_auditor import ProvenanceAuditor
    from ..simulation.sim_store import SimStore
    from ..simulation.submission_journal import SubmissionJournal
    from ..simulation.unknown_state import Quarantine

    where = paths or RuntimePaths.anchored(root)
    entities = EntityStore(where.entities)
    b8 = B8Store(where.b8)
    simulations = SimStore(where.simulations)
    queue = JobStore(where.queue)
    field_store = FieldStore(where.fields)

    if quartermaster is None and session is not None:
        from ..quartermaster.quartermaster import Quartermaster

        quartermaster = Quartermaster(where.quartermaster, session=session)

    budget_options: dict[str, Any] = {"quartermaster_db_path": where.quartermaster}
    if program_trial_budget is not None:
        budget_options["program_trial_budget"] = int(program_trial_budget)
    budget = BudgetGate(where.governance, **budget_options)

    transport = MeteredReadTransport(quartermaster) if quartermaster is not None else None
    catalogue = FieldCatalogue(
        field_store, transport=transport, cache=cache, clock=clock, on_event=on_event
    )
    monitor = (
        DatasetUsageMonitor(
            field_store,
            at_risk_threshold=float(at_risk_threshold),
            clock=clock,
            on_event=on_event,
        )
        if at_risk_threshold is not None
        else None
    )
    funnel = Funnel(
        catalogue,
        store=field_store,
        screener=screener,
        preregistrations=preregistrations,
        usage_monitor=monitor,
        clock=clock,
        on_event=on_event,
    )
    auditor = ProvenanceAuditor(store=field_store, clock=clock, on_event=on_event)

    journal = SubmissionJournal(simulations, on_event=on_event)
    quarantine = Quarantine(journal, on_event=on_event)
    if gateway is None and quartermaster is not None:
        # `boundary_for` narrows the Quartermaster to a `B7SubmissionHandle` and checks the
        # narrowing at construction (SEC-03), so the happy path is the verified path. It
        # raises `TypeError` when no HTTP transport is reachable, which is a Quartermaster
        # built without a session — a real state, and not one to crash a build over.
        from ..quartermaster.b7_boundary import boundary_for

        try:
            handle, gateway, release = boundary_for(quartermaster)
        except TypeError:
            handle, gateway, release = None, None, None

    jobs = None
    if gateway is not None:
        from ..simulation.jobs import SimulationJobs

        jobs = SimulationJobs(
            quarantine,
            gateway,
            clock=clock,
            handle=handle,
            on_event=on_event,
            enqueue=enqueue_sink(queue, quartermaster=quartermaster),
            release=release,
            ledger=attempt_ledger_sink(
                budget,
                attribution=attribution_from_sim_store(simulations),
                on_skip=(lambda reason, row: on_event(reason, row)) if on_event else None,
            ),
            screener=screener,
        )

    report = (
        register_handlers(
            catalogue=catalogue,
            funnel=funnel,
            auditor=auditor,
            jobs=jobs,
            b7_kinds=b7_kinds,
        )
        if register
        else WiringReport(unhandled=job_kinds.SUPPORTED_JOB_KINDS)
    )
    report = replace(
        report,
        attempt_ledger_wired=jobs is not None,
        platform_boundary=gateway is not None,
        submission_handle=handle is not None,
        usage_monitor=monitor is not None,
    )
    return Runtime(
        paths=where,
        entities=entities,
        b8=b8,
        simulations=simulations,
        queue=queue,
        fields=field_store,
        budget=budget,
        catalogue=catalogue,
        funnel=funnel,
        auditor=auditor,
        journal=journal,
        quarantine=quarantine,
        report=report,
        quartermaster=quartermaster,
        jobs=jobs,
        monitor=monitor,
        cache=cache,
    )


# -- startup -------------------------------------------------------------------


class StartupRefused(RuntimeError):
    """Startup completed and found something a human has to look at first.

    Distinct from the exceptions the two startup sequences raise themselves: those mean the
    sequence could not run (foreign keys off, a schema short of thirteen tables, a replay that
    does not reproduce). This one means it ran and the answer was no.
    """

    def __init__(self, reason: str, outcome: "StartupOutcome") -> None:
        super().__init__(reason)
        self.reason = reason
        self.outcome = outcome


@dataclass(frozen=True)
class StartupOutcome:
    """What the two startup sequences found, kept separate rather than reduced to a boolean."""

    readmodels: Mapping[str, Any]
    fields: Any
    commands_enabled: bool
    fields_healthy: bool

    @property
    def healthy(self) -> bool:
        """Both sequences agree the process may proceed."""
        return bool(self.commands_enabled and self.fields_healthy)

    def to_dict(self) -> dict[str, Any]:
        report = self.fields
        return {
            "commands_enabled": self.commands_enabled,
            "fields_healthy": self.fields_healthy,
            "healthy": self.healthy,
            "readmodels": dict(self.readmodels),
            "fields": {
                "schema_version": getattr(report, "schema_version", None),
                "missing_tables": list(getattr(report, "missing_tables", ()) or ()),
                "missing_triggers": list(getattr(report, "missing_triggers", ()) or ()),
                "snapshots_closed": list(getattr(report, "snapshots_closed", ()) or ()),
                "runs_failed": list(getattr(report, "runs_failed", ()) or ()),
                "orphan_stage_runs": list(getattr(report, "orphan_stage_runs", ()) or ()),
                "cache_mismatches": list(getattr(report, "cache_mismatches", ()) or ()),
                "cache_unreadable": list(getattr(report, "cache_unreadable", ()) or ()),
                "usage_findings": len(getattr(report, "usage_findings", ()) or ()),
                "in_flight": dict(getattr(report, "in_flight", {}) or {}),
            },
        }


def start(
    runtime: Runtime,
    *,
    updated_at: str | None = None,
    enforce: bool = True,
    require_healthy: bool = True,
    on_event: Callable[[str, Mapping[str, Any]], None] | None = None,
) -> StartupOutcome:
    """Run B8's read-model startup and B6's field reconciliation, in that order.

    B8 first, and the order is not arbitrary. `readmodel_ledger.startup` replays a bounded
    window and raises when the fold is not a function of its log — a determinism failure (I6),
    and the most fundamental refusal this process can hit. Reconciling B6's snapshots inside a
    process whose read models do not reproduce would be work done under an assumption that has
    already failed. Its own docstring puts the same rule the other way round: *"Commands stay
    off until this returns."*

    ``require_healthy`` is on by default and raises `StartupRefused`. A closed snapshot is not
    unhealthy — `StartupReport.healthy` already draws that line, calling a crash-closed
    snapshot *"the honest outcome of a crash, already recorded"* — so what this refuses on is a
    manifest mismatch, a missing trigger, or read models the replay would not enable commands
    for. Passing ``False`` gets the outcome back to inspect, which is what a status panel wants
    and what an operator deciding whether to override needs.
    """
    from ..fields.service import startup_reconcile
    from ..readmodels import readmodel_ledger

    when = str(updated_at or _utc_now())
    readmodels = readmodel_ledger.startup(runtime.b8, updated_at=when, enforce=enforce)
    fields_report = startup_reconcile(
        runtime.fields,
        cache=runtime.cache,
        monitor=runtime.monitor,
        now=when,
        on_event=on_event,
    )
    outcome = StartupOutcome(
        readmodels=dict(readmodels),
        fields=fields_report,
        commands_enabled=bool(readmodels.get("commands_enabled")),
        fields_healthy=bool(getattr(fields_report, "healthy", False)),
    )
    if require_healthy and not outcome.healthy:
        raise StartupRefused(
            "COMMANDS_DISABLED" if not outcome.commands_enabled else "FIELDS_UNRECONCILED",
            outcome,
        )
    return outcome


def boot(**options: Any) -> tuple[Runtime, StartupOutcome]:
    """`build_runtime` then `start`: the one call an entry point makes.

    Split out rather than folded into `build_runtime` so that "the stores exist" and "the
    process may run" stay two answerable questions. Startup-only keywords are routed here so a
    caller does not have to know which of the two functions owns each one.
    """
    startup_keys = ("updated_at", "enforce", "require_healthy")
    startup_options = {key: options.pop(key) for key in startup_keys if key in options}
    if "on_event" in options:
        startup_options["on_event"] = options["on_event"]
    runtime = build_runtime(**options)
    return runtime, start(runtime, **startup_options)
