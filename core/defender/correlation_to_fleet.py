"""Module 2.6: adapt the real 3.2 fleet result to Defender 2.2.

Correlation mathematics, stable selection, and scoring belong exclusively to
``CorrelationFleetMonitor`` (3.2). This module delegates once, validates the
small part of the result required by Defender, and preserves the complete raw
3.2 mapping as audit evidence.
"""
from __future__ import annotations

from copy import deepcopy
from typing import Any, Mapping, Protocol

from .contracts import SubCheckResult


class CorrelationFleetMonitorPort(Protocol):
    """Structural interface implemented by the real Module 3.2.

    Module 3.2 owns the stable/fleet lookup and every correlation decision.
    Its output must already include Defender-compatible probability_of_real
    and reasoning fields because deriving either inside 2.6 would add
    correlation policy to what must remain a pure adapter.
    """

    def evaluate_candidate(
        self,
        *,
        expression: str,
        returns: Any,
    ) -> Mapping[str, Any]: ...


class CorrelationToFleetWrapper:
    """Delegate a candidate to Module 3.2 and preserve its raw output."""

    check_name = "correlation_to_fleet"

    def __init__(self, fleet_monitor: CorrelationFleetMonitorPort) -> None:
        self.fleet_monitor = fleet_monitor

    def evaluate(self, simulation_result: Any) -> SubCheckResult:
        data = (
            simulation_result
            if isinstance(simulation_result, Mapping)
            else vars(simulation_result)
        )
        expression = (
            data.get("expression_text")
            or data.get("expression")
            or data.get("template")
        )
        if not isinstance(expression, str) or not expression.strip():
            raise ValueError(
                "simulation_result must provide expression_text, expression, or template"
            )

        if "pnl_series" in data:
            candidate_returns = data["pnl_series"]
        elif "returns" in data:
            candidate_returns = data["returns"]
        else:
            raise ValueError("simulation_result must provide pnl_series or returns")

        raw_output = self.fleet_monitor.evaluate_candidate(
            expression=expression,
            returns=candidate_returns,
        )
        if not isinstance(raw_output, Mapping):
            raise TypeError("Correlation Fleet Monitor output must be a mapping")

        if "probability_of_real" not in raw_output:
            raise ValueError(
                "Correlation Fleet Monitor output must provide probability_of_real; "
                "2.6 does not invent a correlation-to-probability policy"
            )
        probability = raw_output["probability_of_real"]
        if isinstance(probability, bool) or not isinstance(probability, (int, float)):
            raise TypeError("Correlation Fleet Monitor probability_of_real must be numeric")

        reasoning = raw_output.get("reasoning")
        if not isinstance(reasoning, str) or not reasoning.strip():
            raise ValueError("Correlation Fleet Monitor output must provide reasoning")

        suggestion = raw_output.get("hardened_variant_suggestion")
        if suggestion is not None and not isinstance(suggestion, str):
            raise TypeError("hardened_variant_suggestion must be a string or None")

        return SubCheckResult(
            check_name=self.check_name,
            probability_of_real=float(probability),
            reasoning=reasoning,
            hardened_variant_suggestion=suggestion,
            details=deepcopy(dict(raw_output)),
        )
