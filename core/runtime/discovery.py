"""B6, run for real: pin the catalogue, then narrow it — both through B4's queue.

B6 was the part with the most complete implementation and the least reachable one. Its three
handlers were registered by `register_handlers` and never enqueued by anything, so a production
process held a `FieldCatalogue` with a live transport, a `Funnel` with seven stages and a
`FieldStore` with an empty ``fld_snapshot`` table. The controller walked into ``SCOUTING`` — the
state whose whole meaning is "the fields are being chosen" — and chose no fields.

This module is the caller. Two calls, in the only order the stores allow:

1. :func:`pin_catalogue` — ``REFRESH_CATALOGUE_SNAPSHOT``. Pages ``/data-fields`` through the
   Quartermaster's metered transport and pins an immutable snapshot. Needs a session and no
   preregistration, which is why it can run *before* intake and hand real platform field names
   to a proposer that would otherwise be guessing them.
2. :func:`narrow` — ``RUN_FIELD_FUNNEL``. The seven deterministic stages against that pin, which
   needs the **frozen** preregistration (`config_from_prereg` reads its thresholds), so it runs
   after intake.

Both go through `JobStore.enqueue` and the pump rather than calling the bound handler directly,
and that is the point rather than an implementation detail. Enqueuing is what routes
``REFRESH_CATALOGUE_SNAPSHOT`` through `ensure_enqueuable`'s Quartermaster requirement, what
gives the work a lease that a crashed process returns to `QUEUED`, and what makes B4's declared
job kind an actually-dispatched one. A direct call would produce the same fields and would leave
the queue exactly as unproven as it was.

Nothing here decides anything about a field. Every verdict, rejection and reason code is the
funnel's; every fetched row is the catalogue's. What this module owns is the scope, the request
budget, and reading the answer back out of the job row.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping

from .pump import pump

__all__ = [
    "DEFAULT_FIELD_REQUEST_BUDGET",
    "DISCOVERY_REASONS",
    "Discovery",
    "narrow",
    "pin_catalogue",
    "scope_for",
]

#: Requests one catalogue sweep may spend. `FieldCatalogue.snapshot`'s own default, used rather
#: than re-chosen: the handler refuses to supply one (F-07 — "a default budget here would be a
#: request cap nobody authorised"), so the caller must, and the caller should not invent a
#: second number when the callee already documents one. `ResearchInput.retrieval_cutoff` overrides
#: it, because that field is preregistered and this constant is not.
DEFAULT_FIELD_REQUEST_BUDGET = 200

#: Why discovery produced nothing. Codes rather than prose so the controller can branch, with the
#: sentence in :attr:`Discovery.reason`.
DISCOVERY_REASONS = (
    "NO_QUEUE",
    "NO_PLATFORM_BOUNDARY",
    "NOT_ENQUEUABLE",
    "JOB_DID_NOT_COMPLETE",
    "NO_SNAPSHOT",
    "EMPTY_SNAPSHOT",
    "NO_PREREGISTRATION",
    "FUNNEL_DID_NOT_COMPLETE",
    "EMPTY_SHORTLIST",
)


@dataclass(frozen=True)
class Discovery:
    """What B6 found, and what it cost to find it.

    ``fields`` is the pinned rows as `DataFieldRecord`s — the objects `validate_expression` wants,
    carrying `WrappedText` descriptions so a proposer that shows one to a model shows it wrapped.
    ``shortlist`` is field *ids* because that is what `FunnelRun.final_shortlist` is; resolving
    them back to records is :meth:`shortlisted`, which reads the same pin rather than re-fetching.

    ``reason`` is empty on success and a member of :data:`DISCOVERY_REASONS` otherwise. It is not
    an exception because a run with no field catalogue is a run that reports what it could not do,
    not a crashed process.
    """

    snapshot_id: str = ""
    snapshot_status: str = ""
    field_count: int = 0
    fields: tuple[Any, ...] = field(default_factory=tuple, repr=False)
    requests_used: int = 0
    funnel_run_id: str = ""
    funnel_status: str = ""
    shortlist: tuple[str, ...] = ()
    stage_count: int = 0
    reason: str = ""
    detail: str = ""
    warnings: tuple[str, ...] = ()

    @property
    def pinned(self) -> bool:
        return bool(self.snapshot_id) and self.field_count > 0

    @property
    def narrowed(self) -> bool:
        return bool(self.funnel_run_id) and bool(self.shortlist)

    def shortlisted(self) -> tuple[Any, ...]:
        """The shortlisted records, in the funnel's own order, read off the same pin."""
        by_id = {str(getattr(record, "field_id", "")): record for record in self.fields}
        return tuple(by_id[key] for key in self.shortlist if key in by_id)

    def datasets(self) -> tuple[str, ...]:
        """The datasets the shortlist actually draws on, deduplicated in first-seen order.

        This is what `ResearchInput.datasets` should have said. Intake warns when that tuple is
        empty — *"the preregistration bounds the search to nothing nameable"* — and until now
        there was no non-manual way to fill it, because nothing in the runtime had ever read a
        dataset name off a real field.
        """
        seen: dict[str, None] = {}
        for record in self.shortlisted() or self.fields:
            name = str(getattr(record, "dataset", "") or "")
            if name:
                seen.setdefault(name, None)
        return tuple(seen)

    def to_dict(self) -> dict[str, Any]:
        return {
            "snapshot_id": self.snapshot_id,
            "snapshot_status": self.snapshot_status,
            "field_count": int(self.field_count),
            "requests_used": int(self.requests_used),
            "funnel_run_id": self.funnel_run_id,
            "funnel_status": self.funnel_status,
            "shortlist_size": len(self.shortlist),
            "stage_count": int(self.stage_count),
            "reason": self.reason,
            "detail": self.detail,
        }


def scope_for(request: Any) -> Any:
    """The `FieldScope` a `ResearchInput` describes. All four components or none.

    ``instrument_type`` comes from `intake.DEFAULT_SETTINGS` rather than being spelled again here,
    so the scope B6 pins against and the `SimulationConfig` B7 submits cannot disagree about what
    instrument this run is about.
    """
    from ..fields.contracts import FieldScope
    from .intake import DEFAULT_SETTINGS

    return FieldScope(
        instrument_type=str(DEFAULT_SETTINGS["instrumentType"]),
        region=str(request.region),
        delay=int(request.delay),
        universe=str(request.universe),
    )


def _drain(
    runtime: Any,
    job_id: str,
    *,
    worker_id: str,
    max_steps: int,
    deadline_seconds: float | None,
    cancelled: Callable[[], bool] | None,
) -> dict[str, Any]:
    """Pump until this job leaves `QUEUED`/`LEASED`, then return its row.

    ``stop_when_idle=True`` is correct here and wrong for a simulation round: neither B6 kind
    enqueues a successor, so an empty queue means this job is finished rather than that its
    continuation has not been written yet.
    """
    worker = runtime.worker(worker_id=worker_id)
    pump(
        worker,
        max_steps=int(max_steps),
        deadline_seconds=deadline_seconds,
        stop_when_idle=True,
        cancelled=cancelled,
    )
    return runtime.queue.get(job_id)


def _result_of(row: Mapping[str, Any]) -> dict[str, Any]:
    payload = row.get("result_json")
    if not payload:
        return {}
    try:
        parsed = json.loads(str(payload))
    except (TypeError, ValueError):
        return {}
    return dict(parsed) if isinstance(parsed, Mapping) else {}


def _failed(row: Mapping[str, Any], reason: str, what: str) -> Discovery:
    """A job that did not complete, described by its row rather than by a guess.

    `JobStore.fail` records the exception *type* and not its message (I7), so ``last_error`` is
    safe to surface and is the only thing about the failure this layer knows.
    """
    return Discovery(
        reason=reason,
        detail=(
            f"{what} finished in state {row.get('state', 'UNKNOWN')} after"
            f" {row.get('attempts', 0)} attempt(s); the queue recorded"
            f" {row.get('last_error') or 'no error type'}"
        ),
    )


def pin_catalogue(
    runtime: Any,
    request: Any,
    *,
    request_budget: int | None = None,
    filters: Mapping[str, Any] | None = None,
    prefer: str = "LIVE_API",
    worker_id: str = "runtime-discovery",
    max_steps: int = 8,
    deadline_seconds: float | None = 900.0,
    cancelled: Callable[[], bool] | None = None,
    on_event: Callable[[str, Mapping[str, Any]], None] | None = None,
) -> Discovery:
    """``REFRESH_CATALOGUE_SNAPSHOT`` through the queue, then the pinned rows.

    Runs before intake on purpose. A proposer needs real platform field names, the platform is the
    only place they exist, and this is the one read that reaches it. The alternative — let a model
    invent field names from a hypothesis — produces expressions that fail at the platform for a
    reason no gate in this repository can explain.

    Refuses rather than degrades when there is no boundary. `ensure_enqueuable` would refuse the
    kind anyway; catching it here means the reason names the missing session instead of surfacing
    as a queue error two layers down.
    """
    queue = getattr(runtime, "queue", None)
    if queue is None:
        return Discovery(reason="NO_QUEUE", detail="the runtime holds no JobStore")
    if getattr(runtime, "quartermaster", None) is None:
        return Discovery(
            reason="NO_PLATFORM_BOUNDARY",
            detail=(
                "REFRESH_CATALOGUE_SNAPSHOT is the one B6 kind that reaches /data-fields, so B4"
                " refuses to enqueue it without a Quartermaster; build the runtime with"
                " session= to get one"
            ),
        )

    scope = scope_for(request)
    budget = int(request_budget or getattr(request, "retrieval_cutoff", 0) or DEFAULT_FIELD_REQUEST_BUDGET)
    payload: dict[str, Any] = {
        "scope": {
            "instrument_type": scope.instrument_type,
            "region": scope.region,
            "delay": int(scope.delay),
            "universe": scope.universe,
        },
        "filters": dict(filters or {}),
        "request_budget": budget,
        "prefer": str(prefer),
    }
    try:
        job_id = queue.enqueue(
            kind="REFRESH_CATALOGUE_SNAPSHOT",
            payload=payload,
            hypothesis_version_id=None,
            quartermaster=runtime.quartermaster,
        )
    except Exception as failure:  # noqa: BLE001 - the refusal is the answer, not a crash
        return Discovery(
            reason="NOT_ENQUEUABLE",
            detail=f"the queue refused REFRESH_CATALOGUE_SNAPSHOT: {type(failure).__name__}: {failure}",
        )
    _emit(on_event, "RUNTIME_CATALOGUE_REQUESTED", {"job_id": job_id, "request_budget": budget})

    row = _drain(
        runtime,
        job_id,
        worker_id=worker_id,
        max_steps=max_steps,
        deadline_seconds=deadline_seconds,
        cancelled=cancelled,
    )
    if str(row.get("state")) != "COMPLETED":
        return _failed(row, "JOB_DID_NOT_COMPLETE", "REFRESH_CATALOGUE_SNAPSHOT")

    result = _result_of(row)
    snapshot_id = str(result.get("snapshot_id") or "")
    if not snapshot_id:
        return Discovery(
            reason="NO_SNAPSHOT",
            detail="the handler completed and named no snapshot, so there is nothing pinned to read",
        )
    records = tuple(runtime.catalogue.all_fields(snapshot_id))
    found = Discovery(
        snapshot_id=snapshot_id,
        snapshot_status=str(result.get("status") or ""),
        field_count=len(records),
        fields=records,
        requests_used=int(result.get("requests_used") or 0),
        reason="" if records else "EMPTY_SNAPSHOT",
        detail=(
            ""
            if records
            else "the snapshot pinned zero fields; a shortlist from an empty pin would be invented"
        ),
    )
    _emit(on_event, "RUNTIME_CATALOGUE_PINNED", found.to_dict())
    return found


def narrow(
    runtime: Any,
    discovery: Discovery,
    *,
    intake: Any,
    request: Any,
    worker_id: str = "runtime-discovery",
    max_steps: int = 8,
    deadline_seconds: float | None = 1800.0,
    cancelled: Callable[[], bool] | None = None,
    on_event: Callable[[str, Mapping[str, Any]], None] | None = None,
) -> Discovery:
    """``RUN_FIELD_FUNNEL`` through the queue: the seven stages against the pin.

    Reaches no network — `run_field_funnel_handler` says so, and it is why this kind does not
    require the Quartermaster. It does require a **frozen** preregistration: `config_from_prereg`
    reads its thresholds and `_config_for` refuses a draft, so a `--dry-run` (which leaves the row
    `DRAFT` on purpose) gets a named refusal here rather than a shortlist nobody declared.

    The returned `Discovery` carries the pin forward, so a caller holds one object describing both
    halves and cannot pass a shortlist from one snapshot with the records of another.
    """
    if not discovery.pinned:
        return discovery
    prereg_id = str(getattr(getattr(intake, "preregistration_record", None), "preregistration_id", "") or "")
    if not prereg_id:
        return _with(
            discovery,
            reason="NO_PREREGISTRATION",
            detail=(
                "no B5 preregistration row exists, so the funnel has no declared thresholds to"
                " narrow against; every stage bound would be one this module chose"
            ),
        )

    scope = scope_for(request)
    payload = {
        "snapshot_id": discovery.snapshot_id,
        "prereg_id": prereg_id,
        "scope": {
            "instrument_type": scope.instrument_type,
            "region": scope.region,
            "delay": int(scope.delay),
            "universe": scope.universe,
        },
    }
    try:
        job_id = runtime.queue.enqueue(
            kind="RUN_FIELD_FUNNEL",
            payload=payload,
            hypothesis_version_id=str(getattr(intake, "hypothesis_version_id", "") or "") or None,
            program_id=str(getattr(intake, "program_id", "") or "") or None,
            family_id=str(getattr(intake, "family_id", "") or "") or None,
            quartermaster=getattr(runtime, "quartermaster", None),
        )
    except Exception as failure:  # noqa: BLE001
        return _with(
            discovery,
            reason="NOT_ENQUEUABLE",
            detail=f"the queue refused RUN_FIELD_FUNNEL: {type(failure).__name__}: {failure}",
        )
    _emit(on_event, "RUNTIME_FUNNEL_REQUESTED", {"job_id": job_id, "snapshot_id": discovery.snapshot_id})

    row = _drain(
        runtime,
        job_id,
        worker_id=worker_id,
        max_steps=max_steps,
        deadline_seconds=deadline_seconds,
        cancelled=cancelled,
    )
    if str(row.get("state")) != "COMPLETED":
        failure = _failed(row, "FUNNEL_DID_NOT_COMPLETE", "RUN_FIELD_FUNNEL")
        return _with(discovery, reason=failure.reason, detail=failure.detail)

    result = _result_of(row)
    shortlist = tuple(str(item) for item in (result.get("shortlist") or ()))
    narrowed = _with(
        discovery,
        funnel_run_id=str(result.get("run_id") or ""),
        funnel_status=str(result.get("status") or ""),
        shortlist=shortlist,
        stage_count=int(result.get("stage_count") or 0),
        reason="" if shortlist else "EMPTY_SHORTLIST",
        detail=(
            ""
            if shortlist
            else "the funnel cleared no field; §20.1 records that as a stage outcome, and a"
            " shortlist of zero is the honest one rather than a relaxed threshold"
        ),
    )
    _emit(on_event, "RUNTIME_FUNNEL_COMPLETED", narrowed.to_dict())
    return narrowed


def _with(discovery: Discovery, **changes: Any) -> Discovery:
    from dataclasses import replace

    return replace(discovery, **changes)


def _emit(
    sink: Callable[[str, Mapping[str, Any]], None] | None, name: str, payload: Mapping[str, Any]
) -> None:
    if sink is None:
        return
    try:
        sink(name, dict(payload))
    except Exception:  # noqa: BLE001 - an observer must not decide whether discovery happened
        pass
