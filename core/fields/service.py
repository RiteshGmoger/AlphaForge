"""§24's startup reconciliation and §4-row-9's three B4 job handlers.

Two jobs live here, and they are the same job seen from two sides: **what B6 must do before
it accepts work**, and **how B4 hands it work**. Both are glue. Neither owns a table, and
neither decides anything a stage could decide — that is why they are in a separate module
rather than inside :mod:`core.fields.funnel`, whose §3.1 boundary is the funnel itself.

The startup sequence is `B6_EXPANDED.md` §24, run in order, and its recurring principle is
worth stating before the code repeats it: **a crash produces a terminal, honest,
non-resumable state.** B6 never resumes a snapshot or a run. Not because resuming is hard,
but because everything B6 does is cheap to redo and expensive to get subtly wrong — a resumed
snapshot could merge pages taken either side of a catalogue drift (F-4), and no hash would
show it. That is the opposite of B4's saga-checkpoint design, correctly so: a B4 job spends
irreplaceable platform quota, a B6 run spends CPU.

The handlers are equally deliberate about what they *don't* do. Step 9 forbids replaying
events, so nothing here re-emits; ``AUDIT_PROVENANCE`` and ``RUN_FIELD_FUNNEL`` reach no
network at all; and ``REFRESH_CATALOGUE_SNAPSHOT`` is registered as requiring the
Quartermaster, so B4 refuses to enqueue it without one (§1.4 row 1).
"""
from __future__ import annotations

from dataclasses import dataclass, field as dataclass_field
from datetime import datetime, timezone
from typing import Any, Callable, Mapping, Sequence

from .cache_integrity import CsvCache
from .contracts import FieldScope
from .dataset_usage_monitor import DatasetUsageMonitor
from .errors import ForeignKeysDisabled
from .field_store import FieldStore

#: `B6_EXPANDED.md` §4 row 9. Exported so a caller can register all three without naming
#: them one by one, and so a test can prove the registry and this module agree.
B6_JOB_KINDS: tuple[str, ...] = (
    "REFRESH_CATALOGUE_SNAPSHOT", "RUN_FIELD_FUNNEL", "AUDIT_PROVENANCE",
)

#: The one kind that reaches the platform. Kept here as well as in ``core/queue`` because a
#: reader of this file should not have to open another package to learn which handler can
#: make a request.
QUARTERMASTER_KINDS: frozenset[str] = frozenset({"REFRESH_CATALOGUE_SNAPSHOT"})

CITATION = "B6_EXPANDED.md:24"


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def scope_from(value: Any) -> Any:
    """A `FieldScope`, or the mapping a queue row's JSON turned one into.

    ``JobStore.enqueue`` JSON-dumps the payload, so a `FieldScope` enqueued as a dataclass comes
    back as a ``dict`` and `_require_scope` refuses it — which made both scope-carrying kinds
    callable directly and unenqueueable, the opposite of what B4 declares them to be. Rehydrating
    here is a strict widening: a `FieldScope` is returned untouched, anything else is left alone
    for the callee to refuse, and only a mapping with all four components is rebuilt. No default
    is supplied for a missing component — §9.4's whole point is that a partial scope is refused
    rather than completed.
    """
    if value is None or isinstance(value, FieldScope):
        return value
    if isinstance(value, Mapping):
        wanted = ("instrument_type", "region", "delay", "universe")
        if not all(key in value for key in wanted):
            return value
        return FieldScope(
            instrument_type=str(value["instrument_type"]),
            region=str(value["region"]),
            delay=int(value["delay"]),
            universe=str(value["universe"]),
        )
    return value


@dataclass(frozen=True, slots=True)
class StartupReport:
    """What reconciliation found, step by step, in §24's order.

    Every field is a *finding*, not an action taken later: by the time this is returned the
    database is already consistent. It exists so the operator sees what a crash cost, and so
    a test can assert the sequence ran rather than assert it was called.
    """

    foreign_keys_on: bool
    schema_version: int
    missing_tables: tuple[str, ...] = ()
    missing_triggers: tuple[str, ...] = ()
    snapshots_closed: tuple[str, ...] = ()
    runs_failed: tuple[str, ...] = ()
    orphan_stage_runs: tuple[str, ...] = ()
    cache_mismatches: tuple[str, ...] = ()
    cache_unreadable: tuple[str, ...] = ()
    usage_findings: tuple[Mapping[str, Any], ...] = ()
    in_flight: Mapping[str, str] = dataclass_field(default_factory=dict)
    events_replayed: int = 0

    @property
    def healthy(self) -> bool:
        """True when nothing needs a human. A closed snapshot is *not* unhealthy — it is
        the honest outcome of a crash, already recorded. A manifest mismatch or a category
        state with no path to it is, because both mean something on disk disagrees with
        what B6 believes."""
        return not (
            self.missing_tables or self.missing_triggers
            or self.cache_mismatches or self.usage_findings
        )


def startup_reconcile(
    store: FieldStore,
    *,
    cache: CsvCache | None = None,
    monitor: DatasetUsageMonitor | None = None,
    now: str | None = None,
    on_event: Callable[[str, Mapping[str, Any]], None] | None = None,
) -> StartupReport:
    """Run §24's nine steps in order and return what they found.

    Steps 1 and 2 *raise*: a database whose foreign keys are off, or whose triggers are
    missing, cannot be reconciled — the guarantees reconciliation relies on are the very
    things that are absent. Everything after that is recorded and returned, because a
    snapshot closed by a crash or a poisoned cache file is a fact to surface, not a reason
    to refuse to start.
    """
    when = str(now or _utc_now())

    # Step 1. ``connect`` reads the pragma back and raises ``ForeignKeysDisabled`` if it
    # did not take. Doing it here rather than trusting the constructor means a store handed
    # in already-built is checked too.
    with store.reading() as connection:
        enabled = connection.execute("PRAGMA foreign_keys").fetchone()
        if enabled is None or int(enabled[0]) != 1:
            raise ForeignKeysDisabled("foreign key enforcement unavailable")

    # Step 2. Thirteen tables and every trigger, or refuse to start.
    missing_tables, missing_triggers = store.missing_schema()
    store.verify_schema()

    # Steps 3, 4, 5 and 8 are one transaction in the store: closing a snapshot and failing
    # a run have to be atomic with each other, or a restart between them would leave a run
    # pointing at a snapshot that had just become ``UNAVAILABLE``.
    reconciled = store.reconcile(now=when)

    # Step 6. Verify every manifested cache file. A mismatch is emitted *and* remembered:
    # ``CsvCache`` marks the file unreadable for this process lifetime, so a later reader
    # cannot get the poisoned bytes by asking a second time.
    mismatches: list[str] = []
    unreadable: tuple[str, ...] = ()
    if cache is not None:
        for check in cache.verify_all(now=when):
            if not check.readable:
                mismatches.append(str(check.path))
                if on_event is not None:
                    on_event("CACHE_MANIFEST_MISMATCH", {
                        "path": str(check.path),
                        "expected_fp6": check.expected_fp6 or "",
                        "actual_fp6": check.actual_fp6 or "",
                        "verdict": check.verdict,
                        "citation": CITATION,
                    })
        unreadable = tuple(sorted(cache.unreadable))

    # Step 7. A category state with no path from ``AVAILABLE`` is kept — it is an
    # observation, and deleting observations to make an audit pass is the failure mode §20.1
    # exists to prevent — and surfaced.
    usage_findings: tuple[Mapping[str, Any], ...] = ()
    if monitor is not None:
        usage_findings = tuple(monitor.audit())

    # Step 9. No events are replayed. The count is reported as zero so that a reader of the
    # report can see the decision was made rather than forgotten.
    return StartupReport(
        foreign_keys_on=True,
        schema_version=store.stored_schema_version(),
        missing_tables=tuple(missing_tables),
        missing_triggers=tuple(missing_triggers),
        snapshots_closed=tuple(reconciled.get("snapshots_closed", ())),
        runs_failed=tuple(reconciled.get("runs_failed", ())),
        orphan_stage_runs=tuple(reconciled.get("orphan_stage_runs", ())),
        cache_mismatches=tuple(mismatches),
        cache_unreadable=unreadable,
        usage_findings=usage_findings,
        # Step 8: rebuilt from the database, never from process memory.
        in_flight={
            str(row["preregistration_id"]): str(row["run_id"])
            for row in store.run_rows(status="RUNNING")
        },
        events_replayed=0,
    )


# ---------------------------------------------------------------------------
# B4 job handlers (§4 row 9)
# ---------------------------------------------------------------------------
#
# A B4 handler is ``(payload, checkpoint, token) -> dict | None``. B6's three obey two rules
# that the signature does not enforce:
#
# * **the cancellation token is checked, and checking it is the only way to stop.** A
#   handler that ignored the token would leave B4 waiting for a lease it had already been
#   told to release;
# * **the checkpoint is written but never *read*.** §24 forbids resuming, so a checkpoint
#   here is progress reporting for a human, not a resume point. Saving one and then
#   resuming from it is exactly the F-4 merge-across-a-drift bug, arriving by a different
#   road.


class _NullCheckpoint:
    """A checkpoint that discards. Handlers must work without B4 present (§32's unit tests
    call them directly), and the alternative — ``if checkpoint is not None`` at four call
    sites — is how a real checkpoint eventually gets skipped by accident."""

    def step(self) -> int:
        return 0

    def save(self, step: int, partial: Mapping[str, Any]) -> None:
        del step, partial

    def resume(self) -> tuple[int, dict[str, Any]]:
        return 0, {}


def _checked(token: Any) -> None:
    """Ask the token to raise if cancellation was requested. A token that offers neither
    ``check`` nor ``requested`` is treated as "not cancelled" rather than as an error: B6's
    handlers are callable outside B4, and a missing token is the absence of a cancel
    request, not a malformed one."""
    if token is None:
        return
    check = getattr(token, "check", None)
    if callable(check):
        check()


def _cancel_probe(token: Any) -> Callable[[], bool] | None:
    """Turn B4's token into the ``cancelled()`` predicate B6's engines take.

    B4's ``CancellationToken.requested`` is a **method**, and ``bool`` of a bound method is
    always true — so a probe that merely read the attribute would report every job as
    cancelled the moment it began, and every catalogue refresh would return a
    zero-page snapshot that looked like a human had stopped it. Hence the ``callable``
    test rather than a truth test.

    A token offering only the raising ``check`` form yields ``False`` here on purpose:
    :func:`_checked` already enforces that form at the stage boundaries, and swallowing its
    exception to convert it into a boolean would hide a cancellation as a quiet stop.
    """
    if token is None:
        return None

    def probe() -> bool:
        requested = getattr(token, "requested", None)
        if callable(requested):
            return bool(requested())
        if requested is not None:
            return bool(requested)
        return False

    return probe


def refresh_catalogue_snapshot_handler(
    payload: Mapping[str, Any], checkpoint: Any = None, token: Any = None, *,
    catalogue: Any = None,
) -> dict[str, Any]:
    """``REFRESH_CATALOGUE_SNAPSHOT``: page ``/data-fields`` and pin a snapshot.

    The handler supplies **no** filters, budget or scope of its own — all four come from the
    payload a human's ``REFRESH_CATALOGUE_SNAPSHOT`` command put there. A default budget
    here would be a request cap nobody authorised, which is F-07 with a friendly face.
    """
    board = catalogue if catalogue is not None else payload.get("catalogue")
    if board is None:
        raise ValueError("REFRESH_CATALOGUE_SNAPSHOT requires a catalogue")
    scope = scope_from(payload.get("scope"))
    if scope is None:
        raise ValueError("REFRESH_CATALOGUE_SNAPSHOT requires a full FieldScope")
    budget = payload.get("request_budget")
    if budget is None:
        raise ValueError("REFRESH_CATALOGUE_SNAPSHOT requires an explicit request budget")
    _checked(token)
    keeper = checkpoint if checkpoint is not None else _NullCheckpoint()
    keeper.save(1, {"phase": "PAGING"})
    snapshot = board.snapshot(
        scope=scope, filters=dict(payload.get("filters") or {}), request_budget=budget,
        prefer=str(payload.get("prefer", "LIVE_API")),
        cancelled=_cancel_probe(token),
    )
    _checked(token)
    keeper.save(2, {"phase": "PINNED", "snapshot_id": str(snapshot.snapshot_id)})
    return {
        "snapshot_id": str(snapshot.snapshot_id), "status": str(snapshot.status),
        "field_count": int(snapshot.field_count), "requests_used": int(snapshot.request_count),
        # ``content_hash`` is the fallback because a pin that lost a content collision to a pin
        # of a different status carries no ``snapshot_hash``, and an empty fingerprint in the
        # response is the one thing an operator cannot correlate anything against.
        "snapshot_hash_fp6": str(snapshot.snapshot_hash or snapshot.content_hash or "")[:6],
    }


def run_field_funnel_handler(
    payload: Mapping[str, Any], checkpoint: Any = None, token: Any = None, *,
    funnel: Any = None,
) -> dict[str, Any]:
    """``RUN_FIELD_FUNNEL``: the seven stages against an already-pinned snapshot.

    Reaches no network. The one platform-touching thing a funnel run does is the model call
    in stage 7, and that is not a `/data-fields` request — which is why this kind does not
    require the Quartermaster and ``REFRESH_CATALOGUE_SNAPSHOT`` does.
    """
    engine = funnel if funnel is not None else payload.get("funnel")
    if engine is None:
        raise ValueError("RUN_FIELD_FUNNEL requires a funnel")
    _checked(token)
    keeper = checkpoint if checkpoint is not None else _NullCheckpoint()
    keeper.save(1, {"phase": "STAGES"})
    run = engine.run(
        snapshot_id=payload["snapshot_id"], scope=scope_from(payload["scope"]),
        prereg_id=payload["prereg_id"],
        cancelled=_cancel_probe(token),
    )
    _checked(token)
    keeper.save(2, {"phase": "CLOSED", "run_id": str(run.run_id)})
    return {
        "run_id": str(run.run_id), "status": str(run.status),
        "shortlist": list(run.final_shortlist), "stage_count": int(run.stage_count),
        "run_hash_fp6": str(run.run_hash or "")[:6],
    }


def audit_provenance_handler(
    payload: Mapping[str, Any], checkpoint: Any = None, token: Any = None, *,
    auditor: Any = None,
) -> dict[str, Any]:
    """``AUDIT_PROVENANCE``: §13's seven deterministic checks over a shortlist.

    Deterministic and local. The narrator, if the payload carries one, may only add prose —
    ``provenance_auditor`` recomputes the verdict either way, which is why a job that runs
    with no model available produces the same verdicts as one that runs with a model.
    """
    scout = auditor if auditor is not None else payload.get("auditor")
    if scout is None:
        raise ValueError("AUDIT_PROVENANCE requires a provenance auditor")
    fields: Sequence[Any] = tuple(payload.get("fields") or ())
    _checked(token)
    keeper = checkpoint if checkpoint is not None else _NullCheckpoint()
    keeper.save(1, {"phase": "AUDITING", "field_count": len(fields)})
    findings = scout.audit_fields(
        fields, corpus_wrapped=payload.get("corpus_wrapped", ""),
        run_id=payload.get("run_id"), scope=payload.get("scope"),
        coverage_min=payload.get("coverage_min"),
        decommissioned=tuple(payload.get("decommissioned") or ()),
        at_risk_datasets=tuple(payload.get("at_risk_datasets") or ()),
        universe_is_point_in_time=payload.get("universe_is_point_in_time"),
    )
    _checked(token)
    verdicts = {item.field_id: item.verdict for item in findings}
    keeper.save(2, {"phase": "DONE", "finding_count": len(findings)})
    return {
        "finding_count": len(findings), "verdicts": verdicts,
        "unknown_count": sum(1 for value in verdicts.values() if value == "UNKNOWN"),
        "risk_count": sum(1 for value in verdicts.values() if value == "RISK"),
    }


#: Kind → handler, for a caller that wants all three at once.
B6_HANDLERS: dict[str, Callable[..., dict[str, Any]]] = {
    "REFRESH_CATALOGUE_SNAPSHOT": refresh_catalogue_snapshot_handler,
    "RUN_FIELD_FUNNEL": run_field_funnel_handler,
    "AUDIT_PROVENANCE": audit_provenance_handler,
}


def register_b6_handlers(register: Callable[..., None]) -> tuple[str, ...]:
    """Bind B6's three handlers into B4's registry, and return what was bound.

    ``register`` is passed in rather than imported so that this module does not depend on
    ``core.queue``: B6 is a *producer* of job kinds, and a hard import would make the field
    funnel untestable without the queue. ``REFRESH_CATALOGUE_SNAPSHOT`` is registered with
    ``requires_quartermaster=True`` explicitly, even though B4's registry defaults it that
    way, because a default that silently flips is a request that silently escapes.
    """
    for kind, handler in B6_HANDLERS.items():
        register(kind, handler, requires_quartermaster=kind in QUARTERMASTER_KINDS)
    return tuple(B6_HANDLERS)


__all__ = [
    "B6_HANDLERS", "B6_JOB_KINDS", "CITATION", "QUARTERMASTER_KINDS", "StartupReport",
    "audit_provenance_handler", "refresh_catalogue_snapshot_handler",
    "register_b6_handlers", "run_field_funnel_handler", "scope_from", "startup_reconcile",
]
