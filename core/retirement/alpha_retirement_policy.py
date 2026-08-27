"""Module 3.5: reversible alpha retirement policy.

The policy consumes existing 3.4 and 2.12 outputs. It does not recompute
health or marginal value, and it never deletes Trial Records or lineage.
"""

from __future__ import annotations

import hashlib
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
from typing import Any, Mapping, Optional, Sequence

from evolution.alpha_quality_monitor import AlphaQualityMonitor
from memory_bank.genealogy import AlphaGenealogyTracker, TrialNotFoundError
from memory_bank.ingest_api import MemoryBankWriter
from memory_bank.query_api import MemoryBankQueryAPI


POLICY_VERSION = "retirement-policy-v1"
VALID_DECISIONS = ("KEEP", "RETIRE", "NO_DECISION")
HEALTH_STATES = ("healthy", "degrading")
MARGINAL_STATES = (
    "HIGH MARGINAL VALUE",
    "INTERMEDIATE MARGINAL VALUE",
    "LOW MARGINAL VALUE",
)


@dataclass(frozen=True)
class FamilyContext:
    family_id: str
    member_ids: tuple[str, ...]
    lineage_complete: bool
    limitations: tuple[str, ...]


@dataclass(frozen=True)
class RetirementDecision:
    """Auditable, reversible retirement decision."""

    target_trial_id: str
    family_id: str
    family_member_ids: tuple[str, ...]
    decision: str
    current_tracking_status: str
    resulting_tracking_status: str
    health_evidence: Mapping[str, Any]
    marginal_value_evidence: Mapping[str, Any]
    policy_version: str
    decision_timestamp: str
    reasoning: str
    limitations: tuple[str, ...]
    reversible: bool = True
    applied_trial_ids: tuple[str, ...] = tuple()

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class AlphaRetirementPolicy:
    """Conservative policy over real 3.4/2.12 evidence.

    A retirement decision requires a terminal 3.4 ``degrading`` status with
    sufficient history and a real 2.12 ``LOW MARGINAL VALUE`` result. Healthy
    but redundant alphas are kept: low marginal value alone is not a health
    failure and does not justify destructive-looking lifecycle behavior.
    """

    def __init__(
        self,
        *,
        query_api: Optional[MemoryBankQueryAPI] = None,
        genealogy: Optional[AlphaGenealogyTracker] = None,
        health_monitor: Optional[AlphaQualityMonitor] = None,
        writer: Optional[MemoryBankWriter] = None,
        db_path: str = "generation_two_memory_bank.db",
    ):
        self.query_api = query_api if query_api is not None else MemoryBankQueryAPI(db_path=db_path)
        self.genealogy = genealogy if genealogy is not None else AlphaGenealogyTracker(query_api=self.query_api)
        self.health_monitor = health_monitor
        self.writer = writer

    def decide(
        self,
        health_status: Any,
        marginal_value: Any,
        *,
        target_trial_id: Optional[str] = None,
        family_id: Optional[str] = None,
        family_member_ids: Optional[Sequence[str]] = None,
        lineage_complete: Optional[bool] = None,
        current_tracking_status: str = "active",
        decision_timestamp: Optional[str] = None,
    ) -> RetirementDecision:
        """Evaluate existing upstream results without changing state."""
        if current_tracking_status not in ("active", "retired"):
            raise ValueError("current_tracking_status must be 'active' or 'retired'")
        health = _mapping(health_status)
        marginal = _mapping(marginal_value)
        target = target_trial_id or health.get("alpha_id") or marginal.get("candidate_trial_id")
        target = str(target or "")
        members = tuple(sorted(set(family_member_ids or ((target,) if target else ()))))
        resolved_family_id = family_id or _default_family_id(target, members)
        limitations: list[str] = [
            "Retirement changes tracking status only; Trial Records, PnL, verdicts, and lineage remain intact.",
            "This policy does not recompute 3.4 health or 2.12 marginal value.",
            "No acknowledgement, cooldown, or durable retirement-decision history exists in the current architecture.",
        ]
        if lineage_complete is False:
            limitations.append("Family lineage is incomplete; only visible in-store members can be addressed.")
        if not target:
            return self._no_decision(
                target,
                resolved_family_id,
                members,
                current_tracking_status,
                health,
                marginal,
                decision_timestamp,
                limitations + ["No alpha/trial identity was supplied by the upstream results."],
                "No safe retirement decision is possible without an alpha identity.",
            )

        health_state = health.get("status")
        marginal_state = marginal.get("classification")
        health_ready = (
            health_state in HEALTH_STATES
            and health.get("sufficient_history") is True
            and health.get("is_degrading") is not None
        )
        marginal_ready = marginal.get("evidence_sufficient") is True and marginal_state in MARGINAL_STATES
        if not health_ready:
            return self._no_decision(
                target, resolved_family_id, members, current_tracking_status, health, marginal,
                decision_timestamp, limitations + ["3.4 health evidence is untracked, insufficient, or unavailable."],
                "3.4 does not provide sufficient terminal health evidence; tracking state is unchanged.",
            )
        if not marginal_ready:
            return self._no_decision(
                target, resolved_family_id, members, current_tracking_status, health, marginal,
                decision_timestamp, limitations + ["2.12 marginal-value evidence is insufficient or unavailable."],
                "2.12 does not provide sufficient marginal-value evidence; tracking state is unchanged.",
            )

        if health_state == "degrading" and health.get("is_degrading") is True and marginal_state == "LOW MARGINAL VALUE":
            decision = "RETIRE"
            resulting_status = "retired"
            reasoning = (
                "3.4 reports sustained degradation with sufficient history and 2.12 reports low marginal value. "
                "The family is eligible to stop active tracking while its historical evidence remains preserved."
            )
        else:
            decision = "KEEP"
            resulting_status = "active"
            if health_state == "healthy" and marginal_state == "LOW MARGINAL VALUE":
                reasoning = (
                    "3.4 reports a healthy alpha while 2.12 reports low marginal value. "
                    "Low marginal value alone is not treated as a health failure, so active tracking is retained."
                )
            else:
                reasoning = (
                    f"3.4 reports {health_state} evidence and 2.12 reports {marginal_state}; "
                    "the available marginal-value evidence does not meet the conservative retirement rule."
                )
        return RetirementDecision(
            target_trial_id=target,
            family_id=resolved_family_id,
            family_member_ids=members,
            decision=decision,
            current_tracking_status=current_tracking_status,
            resulting_tracking_status=resulting_status,
            health_evidence=health,
            marginal_value_evidence=marginal,
            policy_version=POLICY_VERSION,
            decision_timestamp=decision_timestamp or _utcnow(),
            reasoning=reasoning,
            limitations=tuple(limitations),
        )

    def evaluate_trial(
        self,
        trial_id: str,
        marginal_value: Any,
        *,
        decision_timestamp: Optional[str] = None,
    ) -> RetirementDecision:
        """Read a real Trial Record, 3.4 status, and 1.12 family context."""
        record = self.query_api.get_by_id(trial_id)
        if record is None:
            raise TrialNotFoundError(f"no such trial_id: {trial_id!r}")
        if self.health_monitor is None:
            health = None
        else:
            health = self.health_monitor.get_alpha_health_status(trial_id)
        context = self._family_context(trial_id)
        decision = self.decide(
            health,
            marginal_value,
            target_trial_id=trial_id,
            family_id=context.family_id,
            family_member_ids=context.member_ids,
            lineage_complete=context.lineage_complete,
            current_tracking_status=record.tracking_status,
            decision_timestamp=decision_timestamp,
        )
        if context.limitations:
            decision = replace(decision, limitations=decision.limitations + context.limitations)
        return decision

    def apply(self, decision: RetirementDecision) -> RetirementDecision:
        """Apply only the intended reversible tracking-state change."""
        if decision.decision not in ("KEEP", "RETIRE"):
            return decision
        writer = self.writer
        if writer is None:
            writer = MemoryBankWriter(storage=self.query_api.storage)
        desired = decision.resulting_tracking_status
        changed: list[str] = []
        for trial_id in decision.family_member_ids or (decision.target_trial_id,):
            record = self.query_api.get_by_id(trial_id)
            if record is None or record.tracking_status == desired:
                continue
            writer.log_trial({"tracking_status": desired}, trial_id=trial_id)
            changed.append(trial_id)
        return replace(decision, applied_trial_ids=tuple(sorted(changed)))

    def _family_context(self, trial_id: str) -> FamilyContext:
        limitations: list[str] = []
        try:
            tree = self.genealogy.family_tree(trial_id)
            nodes = [*tree["ancestors"], *tree["descendants"]]
            roots = [
                node.trial_id
                for node in tree["ancestors"]
                if not node.in_store or not node.record.parent_trial_ids
            ]
            if not roots:
                roots = [trial_id]
            all_ids = {trial_id, *(node.trial_id for node in nodes)}
            # Include visible siblings/branches by walking descendants of the
            # same root through the existing 1.12 API, without inventing a
            # second family store.
            for root_id in roots:
                try:
                    for node in self.genealogy.descendants(root_id):
                        all_ids.add(node.trial_id)
                except TrialNotFoundError:
                    limitations.append(f"Lineage root {root_id!r} is outside the current store.")
            lineage_complete = all(node.in_store for node in nodes)
            if not lineage_complete:
                limitations.append("One or more lineage references are outside the current store.")
            family_key = "|".join(sorted(set(roots)))
            family_id = "lineage:" + hashlib.sha256(family_key.encode()).hexdigest()[:16]
            return FamilyContext(family_id, tuple(sorted(all_ids)), lineage_complete, tuple(limitations))
        except TrialNotFoundError:
            return FamilyContext(
                family_id=_default_family_id(trial_id, (trial_id,)),
                member_ids=(trial_id,),
                lineage_complete=False,
                limitations=("1.12 lineage was unavailable; using a singleton family scope.",),
            )

    @staticmethod
    def _no_decision(
        target: str,
        family_id: str,
        members: tuple[str, ...],
        current_tracking_status: str,
        health: Mapping[str, Any],
        marginal: Mapping[str, Any],
        decision_timestamp: Optional[str],
        limitations: Sequence[str],
        reasoning: str,
    ) -> RetirementDecision:
        return RetirementDecision(
            target_trial_id=target,
            family_id=family_id,
            family_member_ids=members,
            decision="NO_DECISION",
            current_tracking_status=current_tracking_status,
            resulting_tracking_status=current_tracking_status,
            health_evidence=health,
            marginal_value_evidence=marginal,
            policy_version=POLICY_VERSION,
            decision_timestamp=decision_timestamp or _utcnow(),
            reasoning=reasoning,
            limitations=tuple(limitations),
        )


def _mapping(value: Any) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    if hasattr(value, "to_dict"):
        result = value.to_dict()
        return dict(result) if isinstance(result, Mapping) else {}
    return {}


def _default_family_id(target: str, members: Sequence[str]) -> str:
    key = "|".join(sorted(set(members or (target,))))
    return "lineage:" + hashlib.sha256(key.encode()).hexdigest()[:16]


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()
