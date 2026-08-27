"""Confirmation-period immutability for remote and BrainLabs execution.

`2.md:3494` prohibits shortening the IS period. `testPeriod` is the remote route
to that; BrainLabs `start_date`/`end_date` are a second route that only exists
because local simulation accepts a date range the remote path does not. Both are
frozen here, and an unregistered window is a violation rather than a free pass --
otherwise omitting a field from the preregistration would unfreeze it.
"""
from __future__ import annotations
from dataclasses import dataclass
from typing import Any, Mapping

from core.compliance.policy_gate import CompliancePolicyGate

from .errors import ConfirmationVaried


@dataclass(frozen=True)
class ConfirmationViolation:
    intact: bool
    changed_fields: tuple[str, ...] = ()
    reason: str = ""
    unregistered_fields: tuple[str, ...] = ()


class ConfirmationFirewall:
    FIELDS = ("testPeriod", "brainlabs_start_date", "brainlabs_end_date")
    _REMOTE_NAMES = {
        "testPeriod": "testPeriod",
        "brainlabs_start_date": "start_date",
        "brainlabs_end_date": "end_date",
    }

    def check(
        self, preregistered: Mapping[str, Any], proposed: Mapping[str, Any]
    ) -> ConfirmationViolation:
        unregistered = tuple(
            name
            for name in self.FIELDS
            if name not in preregistered and name in proposed
        )
        normalized_registered = {
            remote: preregistered.get(local)
            for local, remote in self._REMOTE_NAMES.items()
            if local in preregistered
        }
        normalized_proposed = {
            remote: proposed.get(local)
            for local, remote in self._REMOTE_NAMES.items()
            if local in preregistered
        }
        decision = CompliancePolicyGate().test_period_frozen(
            normalized_registered, normalized_proposed
        )
        reverse = {remote: local for local, remote in self._REMOTE_NAMES.items()}
        changed = tuple(
            reverse.get(name, name) for name in decision.details.get("changed", ())
        )
        if unregistered:
            return ConfirmationViolation(
                False,
                changed + unregistered,
                "a confirmation window absent from the preregistration cannot be set later",
                unregistered,
            )
        return ConfirmationViolation(bool(decision), changed, decision.reason)

    def enforce(
        self, preregistered: Mapping[str, Any], proposed: Mapping[str, Any]
    ) -> None:
        verdict = self.check(preregistered, proposed)
        if not verdict.intact:
            raise ConfirmationVaried(
                f"confirmation window changed: {', '.join(verdict.changed_fields)}"
            )

    @classmethod
    def forbidden_sweep_axes(cls) -> tuple[str, ...]:
        """Axes the sweep engine (B8) may never vary. B5 supplies the caps."""
        return cls.FIELDS

    @classmethod
    def assert_sweep_axes_allowed(cls, axes: tuple[str, ...] | list[str]) -> None:
        forbidden = tuple(name for name in axes if name in cls.FIELDS)
        if forbidden:
            raise ConfirmationVaried(
                f"sweep may not vary confirmation axes: {', '.join(forbidden)}"
            )
