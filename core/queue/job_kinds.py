"""B4 job kind registry and handler bindings."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

JobHandler = Callable[[dict[str, Any], Any, Any], dict[str, Any] | None]

SUPPORTED_JOB_KINDS: tuple[str, ...] = (
    "SCOUT_FIELDS",
    "SCOUT_RULES",
    "WRITE_TEMPLATES",
    "REPAIR_TEMPLATE",
    "SUBMIT_BATCH",
    "POLL_PARENT",
    "FETCH_CHILD",
    "FETCH_RECORD_SETS",
    "RUN_COUNCIL_SEAT",
    "RUN_GATE",
    "LOCAL_SCREEN",
    "RECONCILE",
    "SENTINEL_SWEEP",
    "RECOMPUTE_FAMILY_ADJUSTMENT",
    "SEED_CALIBRATION",
    # B6 (`B6_EXPANDED.md` §4 row 9). Appended, never renamed: an existing kind's
    # spelling is a value already written into queued rows.
    "REFRESH_CATALOGUE_SNAPSHOT",
    "RUN_FIELD_FUNNEL",
    "AUDIT_PROVENANCE",
)

#: B6's three kinds. ``REFRESH_CATALOGUE_SNAPSHOT`` reaches the platform's `/data-fields`
#: endpoint and so must be routed through B2's Quartermaster; the other two are local
#: computation over an existing snapshot and reach nothing.
B6_JOB_KINDS: tuple[str, ...] = (
    "REFRESH_CATALOGUE_SNAPSHOT", "RUN_FIELD_FUNNEL", "AUDIT_PROVENANCE",
)

_HANDLERS: dict[str, JobHandler] = {}
#: Kinds that touch the platform and therefore may not run outside B3's Quartermaster.
#: ``REFRESH_CATALOGUE_SNAPSHOT`` joins ``SUBMIT_BATCH`` here because it issues real
#: `/data-fields` requests (`B6_EXPANDED.md` §1.4 row 1). It is a *read*, so it must not
#: decrement simulation quota — that distinction belongs to the Quartermaster's routing,
#: not to whether it is consulted at all.
_REQUIRES_QUARTERMASTER = {"SUBMIT_BATCH", "REFRESH_CATALOGUE_SNAPSHOT"}


def is_known_kind(kind: str) -> bool:
    return kind in SUPPORTED_JOB_KINDS


def register_handler(kind: str, handler: JobHandler, *, requires_quartermaster: bool | None = None) -> None:
    if not is_known_kind(kind):
        raise ValueError(f"unknown job kind: {kind}")
    required = kind in _REQUIRES_QUARTERMASTER if requires_quartermaster is None else requires_quartermaster
    if kind in _REQUIRES_QUARTERMASTER and not required:
        raise ValueError(f"{kind} handlers must require Quartermaster")
    setattr(handler, "requires_quartermaster", required)
    _HANDLERS[kind] = handler


def requires_quartermaster(kind: str) -> bool:
    """Return whether a registered kind must be executed through B3."""
    return kind in _REQUIRES_QUARTERMASTER


def unregister_handler(kind: str) -> None:
    _HANDLERS.pop(kind, None)


def clear_handlers() -> None:
    _HANDLERS.clear()


def has_handler(kind: str) -> bool:
    return kind in _HANDLERS


def ensure_enqueuable(kind: str, *, quartermaster=None) -> None:
    if not is_known_kind(kind):
        raise ValueError(f"unknown job kind: {kind}")
    if not has_handler(kind):
        raise ValueError(f"job kind has no registered handler: {kind}")
    if kind in _REQUIRES_QUARTERMASTER and quartermaster is None:
        raise ValueError(f"{kind} requires a Quartermaster instance")


def handler_for(kind: str, *, quartermaster=None) -> JobHandler:
    ensure_enqueuable(kind, quartermaster=quartermaster)
    return _HANDLERS[kind]
