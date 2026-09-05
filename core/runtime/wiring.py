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

from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping

from ..queue import job_kinds
from ..queue.job_store import JobStore
from ..queue.worker import QueueWorker
from .calibration import CalibrationReport, load_calibration
from .lessons import lessons_ledger

__all__ = [
    "B6_COLLABORATOR_KEYWORD",
    "DB_NAMES",
    "OPTIONAL_KINDS",
    "PACKAGE_ROOT",
    "UNIMPLEMENTED_KINDS",
    "Runtime",
    "RuntimePaths",
    "StartupOutcome",
    "StartupRefused",
    "WiringReport",
    "attempt_ledger_sink",
    "attribution_from_sim_store",
    "bind_b6_handlers",
    "boot",
    "budget_reference",
    "build_runtime",
    "enqueue_sink",
    "provenance_from_preregistrations",
    "register_handlers",
    "start",
]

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

#: The nine kinds a **default** composition leaves without a handler. Kept as data so
#: :attr:`WiringReport.unhandled` is a comparison against a written expectation rather than
#: whatever the registry happened to contain.
#:
#: Eight of the nine have no implementation anywhere — `docs/development_state.md`'s runtime
#: checkpoint records the ruling on each, and the short form is that seven are done in-process by a caller that holds
#: something a JSON payload cannot carry (a model chain, nine live seats, a deterministic gate
#: that takes microseconds) and one would need an endpoint outside the documented read surface.
#: The ninth, ``SENTINEL_SWEEP``, *is* implemented — see :mod:`core.runtime.watch` — and is
#: listed here because it stays unregistered unless a caller asks for it by name. See
#: :attr:`OPTIONAL_KINDS`.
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

#: Implemented, and off unless asked for. Registering `SENTINEL_SWEEP` is what makes
#: `ensure_enqueuable` accept one, and a sweep reads every queue row, every open quarantine and
#: every database file, then **writes** findings and baselines to `B8Store`. `build_runtime`'s
#: contract is that nothing here runs; acquiring a capability that writes on the next queue turn
#: is a decision for the process that will also decide how often it turns — B8 §28 puts a floor
#: under the interval for the same reason. The GUI's read-model builder wants stores, not a
#: monitor, so the default is off and `boot(sweeps=True)` is how a running process opts in.
OPTIONAL_KINDS: tuple[str, ...] = ("SENTINEL_SWEEP",)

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
    """The built system: the stores, the collaborators that read them, and what was wired.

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
    #: B5's `PreregistrationStore`. Held on the runtime because three separate parts read the
    #: same policy row — `core.sweep` its declared grid, `config_from_prereg` its thresholds,
    #: `assert_round_startable` its frozen state — and a second store over the same table would
    #: be a second answer to "what was preregistered".
    preregistrations: Any | None = None
    #: B5's `AttemptLedger`, the read-only union of the governance ledger and B3's
    #: ``qm_attempt_ledger``. Two council seats need it — `experiment_statistician` reads the
    #: search history to answer whether the evidence is interpretable, `family_historian` reads
    #: it to size the selection-bias discount — and both must read *the same* history as
    #: `attempt_ledger_sink` writes, or the seats would be reasoning about a different search
    #: than the one that happened.
    attempts: Any | None = None
    #: The empirical decay prior and its provenance, from `core.runtime.calibration`. Never
    #: ``None`` and never a bare number: the default is a real `CalibrationReport` in state
    #: ``NOT_REQUESTED``, which reads no file and applies no discount. It is held on the runtime
    #: rather than passed at the call site because `family_historian` is a **binding** seat — the
    #: multiplier it uses changes a grade, so which prior was in force has to be a property of the
    #: composed system a status panel can print, not an argument one function happened to receive.
    calibration: CalibrationReport = field(default_factory=load_calibration)
    #: `core.lessons.LessonsLedger`, on the governance database. The one thing written to it is an
    #: advisory seat that answered outside its declared shape — see :mod:`core.runtime.lessons` for
    #: why that is the only category one council run can prove. ``None`` when the package could not
    #: be opened, which the controller treats as "nowhere to write" and never as a reason to stop:
    #: a ledger of past mistakes is not a prerequisite for doing research.
    lessons: Any | None = None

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


def provenance_from_preregistrations(
    store: Any,
    *,
    on_skip: Callable[[str, Mapping[str, Any]], None] | None = None,
) -> Callable[[str], Mapping[str, Any] | None]:
    """Resolve the preregistration a packet cites, from ``family_id``, or refuse.

    B7's `FETCH_RECORD_SETS` needs a ``prereg_id`` and a ``rule_bundle_hash`` to build a packet
    and stores neither — `jobs.py:1302` says so and returns `PROVENANCE_UNAVAILABLE` rather than
    citing a preregistration nobody made. Nothing was passing it this lookup, so *every* packet
    was refused and every round reported `NO_PACKETS`: the pipeline ran to the last job and
    produced no evidence.

    The record has to be **FROZEN**. A packet cites a preregistration to say "these thresholds
    were fixed before the numbers arrived", and a `DRAFT` can still be edited afterwards, so a
    citation to one is a claim the store cannot back. Refusing is recoverable — the reason code
    reaches the job result and the round says it read nothing; a packet citing a mutable document
    is a falsified audit trail that no later step can detect.

    Both refusals go through ``on_skip`` with the family id and the state, because
    `PROVENANCE_UNAVAILABLE` alone cannot distinguish "no preregistration" from "not frozen yet",
    and those call for opposite responses.
    """

    def report(reason: str, payload: Mapping[str, Any]) -> None:
        if on_skip is not None:
            try:
                on_skip(reason, dict(payload))
            except Exception:  # noqa: BLE001 - an observer must not fail the job it observes
                pass

    def provenance(family_id: str) -> Mapping[str, Any] | None:
        if not family_id:
            return None
        try:
            record = store.for_family(str(family_id))
        except KeyError:
            report("PROVENANCE_NO_PREREGISTRATION", {"family_id": str(family_id)})
            return None
        except Exception as failure:  # noqa: BLE001 - a store read, reported not raised
            report(
                "PROVENANCE_LOOKUP_FAILED",
                {"family_id": str(family_id), "error": type(failure).__name__},
            )
            return None
        state = str(getattr(record, "state", "") or "")
        if state != "FROZEN":
            report(
                "PROVENANCE_NOT_FROZEN",
                {"family_id": str(family_id), "state": state or "UNKNOWN"},
            )
            return None
        return {
            "preregistration_id": str(getattr(record, "preregistration_id", "") or ""),
            "rule_bundle_hash": str(getattr(record, "rule_bundle_hash", "") or ""),
        }

    return provenance


def budget_reference(hypothesis_version_id: str, attempt_ordinal: int) -> str:
    """The one string that ties a B5 statistical reservation to a B7 submission attempt.

    B5 and B7 both reserve, and they reserve different things: `BudgetGate.reserve` holds a
    slice of the family's *trial* budget, B3's Quartermaster holds *platform* slots. Their
    identifiers are unrelated, and `record_attempt` refuses a reservation id it did not issue
    — "attempt requires a live matching reservation". So the join cannot be either side's key;
    it has to be a value both sides already know, computed the same way in both places.

    ``(hypothesis_version_id, attempt_ordinal)`` is that value. The controller knows it before
    the POST, and `sim_batch` and `sim_submission_journal` both store it, so the attribution
    below can recompute it from stored rows without the controller telling it anything.
    """
    return f"b5:{hypothesis_version_id}:{int(attempt_ordinal)}"


def attribution_from_sim_store(
    store: Any,
    *,
    budget: Any | None = None,
) -> Callable[[Mapping[str, Any]], tuple[str | None, str | None]]:
    """Resolve ``(family_id, reservation_id)`` for a B7 ledger row, from stored rows only.

    B5 counts trials per family; B7 cannot see a ``family_id`` at all — `child_fanout.py:84`
    says so and is why the ledger seam is a callable. The chain is four hops, every one of
    them a row this repository already writes: ``correlation_id`` → `sim_batch_child` →
    ``batch_id`` → `sim_batch` → ``(idempotency_key, attempt_ordinal)`` → the submission
    journal, which carries both ``family_id`` and ``reservation_id`` ``NOT NULL``.

    The ``reservation_id`` it returns is **B5's, never B7's.** The journal's own
    ``reservation_id`` is the Quartermaster's slot key, and handing that to
    `record_attempt` raises ``ValueError: attempt requires a live matching reservation`` —
    which the ledger sink records as a skip, so the visible effect is that no trial is ever
    counted and B5's multiple-comparison denominator stays at zero. The lookup is
    `reservation_for_reference` against `budget_reference`, and it is a read of the row the
    controller wrote before the POST.

    Without ``budget`` — or when that reservation has already been fully consumed — the
    reservation comes back ``None``, which makes `record_attempt` reserve one fresh trial for
    the child it is recording. That charges the trial late rather than not at all: a settled
    child *is* a trial, and losing the row understates the search I3 exists to count.

    Returns ``(None, None)`` when any hop is missing. It never guesses: a wrong family charges
    the trial to the wrong multiple-comparison correction, which is worse than an attempt the
    caller can see was not attributed.
    """

    def reservation_for(version_id: Any, ordinal: Any) -> str | None:
        if budget is None or not version_id or ordinal is None:
            return None
        try:
            held = budget.reservation_for_reference(budget_reference(str(version_id), int(ordinal)))
        except Exception:  # noqa: BLE001 - a ledger read must never fail the job above it
            return None
        return str(held.reservation_id) if held is not None else None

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
        version = journal.get("hypothesis_version_id") or (batch or {}).get("hypothesis_version_id")
        return (
            str(family) if family else None,
            reservation_for(version, journal.get("attempt_ordinal", ordinal)),
        )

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
    watch: Any | None = None,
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

    ``watch`` is a `runtime.watch.WatchSources` — four read-only handles — and supplying it
    registers `SENTINEL_SWEEP`. It is the narrowest thing that can do the job: the sweep reads
    B4's rows, B7's quarantines, the database files and B8's backoff table, and holds no
    Quartermaster, no budget gate and no write path. Absent, the kind stays unhandled and
    `ensure_enqueuable` refuses it, which is the same honest refusal as the other eight.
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
    if watch is not None:
        from .watch import register_sentinel_handler

        registered.extend(
            register_sentinel_handler(job_kinds.register_handler, sources=watch)
        )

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


def _catalogue_fetcher(fetcher: Any | None, transport: Any | None) -> Any | None:
    """The object whose ``page_data_fields`` B6 calls, built when — and only when — there is a
    metered transport for it to call through.

    This closes a defect rather than adding a feature. `FieldCatalogue._live_fetch` calls
    ``fetcher.page_data_fields(..., transport=self._transport)``, and `_snapshot_live` refuses with
    *"no live catalogue transport is configured"* when ``self._fetcher`` is `None`. `build_runtime`
    passed ``transport=`` and never ``fetcher=`` — so a runtime built with a real session held a
    metered transport, a `FieldCatalogue` that could not use it, and a `REFRESH_CATALOGUE_SNAPSHOT`
    handler that pinned an `UNAVAILABLE` snapshot with zero fields. Every B6 test supplied its own
    double, which is exactly why nothing caught it.

    `DataFieldFetcher` is imported lazily and built with ``session=None`` on purpose: the credential
    stays inside the Quartermaster, `page_data_fields` prefers the ``transport`` it is handed over
    its own session, and a fetcher holding a second copy of the session would be a second
    unmetered path to the same endpoint.
    """
    if fetcher is not None:
        return fetcher
    if transport is None:
        return None
    from data_fetcher.data_field_fetcher import DataFieldFetcher

    return DataFieldFetcher(session=None, cache_dir=str(PACKAGE_ROOT / "constants"))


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
    fetcher: Any | None = None,
    preregistrations: Any | None = None,
    at_risk_threshold: float | None = None,
    cache: Any | None = None,
    program_trial_budget: int | None = None,
    clock: Callable[[], str] = _utc_now,
    on_event: Callable[[str, Mapping[str, Any]], None] | None = None,
    b7_kinds: tuple[str, ...] | None = None,
    register: bool = True,
    sweeps: bool = False,
    empirical_decay: bool = False,
    calibration_source: str | Path | None = None,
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

    ``fetcher`` is the ``/data-fields`` pager. Left alone it is built for you whenever a metered
    transport exists — see :func:`_catalogue_fetcher`, which documents the defect that made this
    argument necessary — and a test passes its own to script the catalogue without a network.

    ``program_trial_budget`` is forwarded only when given, so the number lives in exactly one
    place — `BudgetGate.__init__`'s own default. The `BudgetGate` is always built with
    ``quartermaster_db_path``: `core/multiple_testing/budget_tracker.py:96` records why, and
    it is I3 again — *"without it this tracker reports only the locally recorded half of the
    search and understates every family"*.

    ``sweeps`` registers `SENTINEL_SWEEP` against this runtime's own four read handles. Off by
    default and for a stated reason — :attr:`OPTIONAL_KINDS` carries it: a sweep writes findings,
    and a builder documented as *"nothing here runs"* should not hand every caller a capability
    that writes on the next queue turn. A process that means to monitor says so, and then also
    owns the interval.

    ``empirical_decay`` loads the decay prior for `family_historian` — off by default because that
    seat is **binding** and the figure available is a within-sample proxy;
    `core.runtime.calibration` argues the whole choice and this line does not repeat it.
    ``calibration_source`` names a corpus other than the packaged one. Either way
    :attr:`Runtime.calibration` is a report, so a run can always state which prior it used.
    """
    from ..b8_store import B8Store
    from ..entities.store import EntityStore
    from ..fields.catalogue import FieldCatalogue, MeteredReadTransport
    from ..fields.dataset_usage_monitor import DatasetUsageMonitor
    from ..fields.field_store import FieldStore
    from ..fields.funnel import Funnel
    from ..governance.attempt_ledger import AttemptLedger
    from ..governance.budget_reservation import BudgetGate
    from ..governance.preregistration import PreregistrationStore
    from ..scouts.provenance_auditor import ProvenanceAuditor
    from ..simulation.sim_store import SimStore
    from ..simulation.submission_journal import SubmissionJournal
    from ..simulation.unknown_state import Quarantine
    from .watch import WatchSources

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

    if preregistrations is None:
        # Built here rather than left to the caller because every part that reads a
        # preregistration reads *this* one: `config_from_prereg` for B6's thresholds,
        # `core.sweep.declared_values` for the grid, `assert_round_startable` before a round.
        # A runtime without it can freeze no policy and start no round, and the previous default
        # — leave it `None` and let the funnel hold `None` too — made that failure look like a
        # missing keyword argument rather than a missing bound.
        #
        # ``db_path=where.fields`` and not the BudgetGate's own file, and that is a correctness
        # fix rather than a preference. `fld_funnel_run` carries
        # ``FOREIGN KEY(preregistration_id) REFERENCES gov_preregistration(preregistration_id)``,
        # and `FieldStore.insert_run` documents it as *the* mechanism behind "no run without a
        # frozen preregistration": *"if B5's table is not in this database the insert cannot
        # succeed"*. Defaulting to `budget_gate.db_path` put the policy row in
        # `generation_two_governance.db` and the funnel run in `generation_two_fields.db`, so every
        # `RUN_FIELD_FUNNEL` in a composed runtime raised `PreregistrationNotFrozen("no
        # preregistration table in this database")` and dead-lettered after three attempts — while
        # the preregistration was, in fact, `FROZEN`. B6's own harnesses share one file for exactly
        # this reason (`tests/test_field_funnel.py:115`), and nothing else joins
        # ``gov_preregistration`` in SQL: the BudgetGate is reached through
        # `register_family`, a Python call, so its tables stay where they are.
        preregistrations = PreregistrationStore(
            entity_store=entities, budget_gate=budget, db_path=where.fields
        )

    transport = MeteredReadTransport(quartermaster) if quartermaster is not None else None
    catalogue = FieldCatalogue(
        field_store,
        fetcher=_catalogue_fetcher(fetcher, transport),
        transport=transport,
        cache=cache,
        clock=clock,
        on_event=on_event,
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

    # The same two databases `attempt_ledger_sink` writes through, read back the other way. Built
    # here and not by the controller because a second ledger over the same two files would answer
    # "how many things has this family tried" differently depending on which object you asked —
    # and that number is the multiple-comparison correction's denominator.
    attempts = AttemptLedger(where.governance, quartermaster_db_path=where.quartermaster)

    # Anchored at `PACKAGE_ROOT` and deliberately *not* at ``where`` — the corpus is a
    # checked-in document, not durable state, so a runtime pointed at a temporary directory for
    # its databases still reads the real one rather than reporting `SOURCE_ABSENT` about a file
    # that exists. `load_calibration` reads no disk at all when `empirical_decay` is false.
    calibration = load_calibration(requested=bool(empirical_decay), source=calibration_source)

    # Into `where.governance` rather than an eighth database. `RuntimePaths` publishes seven names
    # and every one of them is read by something outside this module; an eighth would be a schema
    # change to a written contract for a table that `CREATE TABLE IF NOT EXISTS` can add to a file
    # B5 already owns. Never raises: `lessons_ledger` returns ``None`` if the package cannot open.
    lessons = lessons_ledger(where.governance)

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
                attribution=attribution_from_sim_store(simulations, budget=budget),
                on_skip=(lambda reason, row: on_event(reason, row)) if on_event else None,
            ),
            provenance=provenance_from_preregistrations(
                preregistrations,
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
            # Built from the locals rather than from the `Runtime`, which does not exist yet.
            # `WatchSources` exists for this: it is the four handles a sweep reads and nothing
            # else, so the bound handler cannot reach the Quartermaster, the budget gate or B7's
            # submitter even though the object that holds all three is one line below.
            watch=(
                WatchSources(
                    paths=where, queue=queue, simulations=simulations, b8=b8
                )
                if sweeps
                else None
            ),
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
        preregistrations=preregistrations,
        attempts=attempts,
        calibration=calibration,
        lessons=lessons,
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
    #: `capability_wall.capability_note()`, carried because the wall's guarantee is an
    #: *import*: reporting the note is how a reader can tell the import happened. Empty only
    #: on a `StartupOutcome` assembled by something other than :func:`start`.
    capabilities: str = ""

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
            "capabilities": self.capabilities,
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
    """Validate B8's capability wall, then run B8's read-model startup and B6's field
    reconciliation, in that order.

    **The wall first, because it is the only one of the three that can refuse before any state is
    read.** `core/ai_interface/capability_wall.py` states its own contract as "these run at
    import; a failure prevents startup (§24 step 12)" — five assertions over the tool catalogue,
    checked while the module loads. The assertions were real and the sentence was not: nothing on
    the automated path imported the module, so the only thing that ever ran them was
    `tests/test_b8_ai_interface.py`. A wall whose validation runs in the test suite and not in the
    process is the exact failure §5.9 describes — "a capability that exists but is unused passes
    every test until the day someone calls it" — one level up, applied to the wall itself. The
    import below is the whole fix; `CapabilityWallBreached` propagates rather than being folded
    into `healthy`, because a breached wall is not a condition an operator overrides.

    B8 next, and the order of the remaining two is not arbitrary. `readmodel_ledger.startup`
    replays a bounded window and raises when the fold is not a function of its log — a determinism
    failure (I6), and the most fundamental refusal this process can hit. Reconciling B6's
    snapshots inside a process whose read models do not reproduce would be work done under an
    assumption that has already failed. Its own docstring puts the same rule the other way round:
    *"Commands stay off until this returns."*

    ``require_healthy`` is on by default and raises `StartupRefused`. A closed snapshot is not
    unhealthy — `StartupReport.healthy` already draws that line, calling a crash-closed
    snapshot *"the honest outcome of a crash, already recorded"* — so what this refuses on is a
    manifest mismatch, a missing trigger, or read models the replay would not enable commands
    for. Passing ``False`` gets the outcome back to inspect, which is what a status panel wants
    and what an operator deciding whether to override needs.
    """
    from ..ai_interface.capability_wall import capability_note
    from ..fields.service import startup_reconcile
    from ..readmodels import readmodel_ledger

    capabilities = capability_note()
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
        capabilities=capabilities,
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
