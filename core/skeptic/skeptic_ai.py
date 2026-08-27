"""2.13 deterministic adversarial checks over an existing survivor."""
from __future__ import annotations

import re
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from typing import Any

from ..critic.critic_ai import AgentVerdictEnvelope
from memory_bank.ingest_api import MemoryBankWriter
from memory_bank.query_api import MemoryBankQueryAPI

_LOOKAHEAD = re.compile(r"\b(?:lead|future)\s*\(|\b(?:ts_delay|delay|shift)\s*\([^,]+,\s*-\d+", re.IGNORECASE)


@dataclass(frozen=True)
class SkepticConfig:
    outlier_change_threshold: float = 0.5
    endpoint_change_threshold: float = 0.35
    minimum_observations: int = 3


class SkepticAI:
    _SURVIVORS = frozenset({"kept", "submitted"})

    def __init__(self, query_api: MemoryBankQueryAPI, writer: MemoryBankWriter, *, config: SkepticConfig | None = None, agent_version: str = "2.13.0"):
        self.query_api = query_api
        self.writer = writer
        self.config = config or SkepticConfig()
        self.agent_version = agent_version

    def evaluate(self, trial_id: str) -> AgentVerdictEnvelope:
        record = self.query_api.get_by_id(trial_id)
        if record is None:
            raise KeyError(f"no Trial Record with trial_id={trial_id!r}")
        if record.final_decision not in self._SURVIVORS:
            raise ValueError(f"trial {trial_id!r} is not a canonical survivor")
        lookahead = bool(_LOOKAHEAD.search(record.expression_text or ""))
        ordered = sorted(record.pnl_series.items())
        perturbations: list[dict[str, Any]] = []
        if len(ordered) >= self.config.minimum_observations:
            values = [float(value) for _, value in ordered]
            original = sum(values)
            largest_index = max(range(len(values)), key=lambda index: (abs(values[index]), index))
            without_outlier = sum(value for index, value in enumerate(values) if index != largest_index)
            perturbations.append(_result("remove_largest_absolute_pnl", {"removed_date": ordered[largest_index][0]}, original, without_outlier, self.config.outlier_change_threshold))
            without_last = sum(values[:-1])
            perturbations.append(_result("drop_latest_observation", {"removed_date": ordered[-1][0]}, original, without_last, self.config.endpoint_change_threshold))
        sensitive = any(item["result"] == "sensitive" for item in perturbations)
        if lookahead:
            verdict = "suspected_issue"
            reasoning = "Adversarial expression scan found explicit future/negative-delay syntax; this is behavioral suspicion, not 2.10 provenance analysis."
        elif not perturbations:
            verdict = "insufficient_evidence"
            reasoning = f"At least {self.config.minimum_observations} PnL observations are required for deterministic perturbation checks."
        elif sensitive:
            verdict = "sensitive"
            reasoning = "The survivor is materially sensitive to at least one deterministic PnL perturbation."
        else:
            verdict = "robust_under_tests"
            reasoning = "The survivor remained within configured sensitivity thresholds under the tested deterministic perturbations; this does not prove validity."
        payload = {
            "lookahead_suspected": lookahead,
            "lookahead_evidence": [record.expression_text] if lookahead else [],
            "perturbations": perturbations,
            "configuration": asdict(self.config),
            "observed_pnl_points": len(ordered),
            "advisory_only": True,
            "limitations": ["These cheap deterministic attacks do not replace Defender validation.", "Expression timing suspicion is not dataset provenance analysis; Module 2.10 owns provenance leakage detection.", "Surviving tested perturbations does not prove the alpha is valid."],
        }
        envelope = AgentVerdictEnvelope("skeptic_ai", self.agent_version, trial_id, verdict, 0.0, 1.0 if lookahead or perturbations else 0.0, reasoning, "deterministic-red-team", "existing Trial Record expression and PnL only", datetime.now(timezone.utc).isoformat(), payload)
        self.writer.log_trial({"skeptic_verdict": envelope.to_dict()}, trial_id=trial_id)
        return envelope


def _result(name: str, parameters: dict[str, Any], original: float, perturbed: float, threshold: float) -> dict[str, Any]:
    change = abs(perturbed - original) / max(abs(original), 1e-12)
    sign_flip = original != 0 and perturbed != 0 and (original > 0) != (perturbed > 0)
    sensitive = sign_flip or change > threshold
    return {"perturbation_name": name, "parameters": parameters, "original_measurement": original, "perturbed_measurement": perturbed, "relative_change": change, "threshold": threshold, "sign_flip": sign_flip, "result": "sensitive" if sensitive else "robust", "interpretation": "Cumulative PnL changed materially under this perturbation." if sensitive else "Cumulative PnL stayed within the configured sensitivity threshold."}
