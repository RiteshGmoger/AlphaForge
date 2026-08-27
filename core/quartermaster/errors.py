"""Typed Quartermaster outcomes and refusals."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


class QuartermasterError(RuntimeError):
    """Base class for local control-plane faults."""


class ReservationNotFound(QuartermasterError):
    pass


class HumanReviewRequired(QuartermasterError):
    """A reservation may exist on the platform and only a human may resolve it.

    Raised by the reconciler for `SUBMITTING` rows that aged out and for
    `UNKNOWN_EXTERNAL_STATE` rows with no progress URL (B3 §6). Resources stay held.
    The completed `ReconcileReport` travels on `.report` so a caller that catches this
    still sees everything the pass did.
    """

    def __init__(self, keys: "tuple[str, ...] | list[str]", report: Any | None = None) -> None:
        self.keys = tuple(str(key) for key in keys)
        self.report = report
        super().__init__(
            f"{len(self.keys)} reservation(s) require human review: {', '.join(self.keys)}"
        )


@dataclass(frozen=True)
class Refusal:
    reason: str
    code: str
    requested_cost: int = 0
    remaining: int | None = None
    details: dict[str, Any] = field(default_factory=dict)
    allowed: bool = False

    def __bool__(self) -> bool:
        return False


@dataclass(frozen=True)
class CacheHit:
    key: str
    alpha_ids: tuple[str, ...]
    simulation_ids: tuple[str, ...] = ()
    allowed: bool = True

    def __bool__(self) -> bool:
        return True


@dataclass(frozen=True)
class SubmissionResult:
    key: str
    state: str
    progress_url: str | None = None
    status_code: int | None = None
    alpha_ids: tuple[str, ...] = ()
    error_code: str | None = None
    error_detail: str | None = None
    quota_cost: int = 0
    allowed: bool = True

    def __bool__(self) -> bool:
        return self.allowed and self.state in {"SUBMITTED", "RECONCILED"}


@dataclass(frozen=True)
class ReconcileReport:
    inspected: int
    released: int
    quarantined: int
    reconciled: int
    held: int
    human_review_required: bool = False
    details: tuple[dict[str, Any], ...] = ()
    human_review_keys: tuple[str, ...] = ()
