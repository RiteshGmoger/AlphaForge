"""Fail-closed governance boundary for generated code changes (Module 6.1)."""
from __future__ import annotations

import difflib
import hashlib
import uuid
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Optional

try:
    from ..rule_book.rule_engine import RuleBook, RuleVerdict
except ImportError:
    from rule_book.rule_engine import RuleBook, RuleVerdict
from .lockdown_policy import ProtectedTarget, SelfModificationLockdownPolicy

BLOCKED = "BLOCKED"
REQUIRES_HUMAN_REVIEW = "REQUIRES_HUMAN_REVIEW"
APPROVED_AFTER_HUMAN_REVIEW = "APPROVED_AFTER_HUMAN_REVIEW"
REJECTED_BY_HUMAN = "REJECTED_BY_HUMAN"


@dataclass(frozen=True)
class CodeChangeProposal:
    proposal_id: str
    target_path: str
    target_paths: tuple[str, ...]
    proposed_content: str
    created_at: str
    generator: str
    metadata: Mapping[str, Any]


@dataclass(frozen=True)
class HumanReview:
    reviewer: str
    approved: bool
    reason: str
    reviewed_at: str


@dataclass(frozen=True)
class GovernanceResult:
    proposal_id: str
    decision: str
    target_path: str
    rendered_diff: str
    files_changed: tuple[str, ...]
    additions: int
    deletions: int
    rule_verdicts: tuple[RuleVerdict, ...]
    rule_violations: tuple[str, ...]
    review_requirements: tuple[str, ...]
    human_review: Optional[HumanReview]
    decided_at: str
    proposal_digest: str
    base_digest: str
    metadata: Mapping[str, Any]
    protected_targets: tuple[ProtectedTarget, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class SelfEvolutionGovernanceGate:
    """Rule-check, render, and hold every proposal for explicit human review."""

    def __init__(self, rule_book: RuleBook, *, workspace_root: str | Path) -> None:
        self.rule_book = rule_book
        self.workspace_root = Path(workspace_root).resolve()
        self.lockdown_policy = SelfModificationLockdownPolicy(workspace_root=self.workspace_root)
        self._proposals: dict[str, CodeChangeProposal] = {}
        self._results: dict[str, GovernanceResult] = {}

    def create_proposal(
        self,
        *,
        target_path: str,
        target_paths: Optional[tuple[str, ...]] = None,
        proposed_content: str,
        generator: str = "self_evolution",
        metadata: Optional[Mapping[str, Any]] = None,
        proposal_id: Optional[str] = None,
        now: Optional[datetime] = None,
    ) -> GovernanceResult:
        identifier = proposal_id or uuid.uuid4().hex
        if identifier in self._proposals:
            raise ValueError(f"duplicate proposal_id {identifier!r}")
        all_targets = tuple(dict.fromkeys((target_path, *(target_paths or ()))))
        proposal = CodeChangeProposal(
            identifier, target_path, all_targets, proposed_content,
            _utc_iso(now), generator,
            dict(metadata or {}),
        )
        self._proposals[identifier] = proposal
        result = self._review(proposal, now=now)
        self._results[identifier] = result
        return result

    def record_human_review(
        self,
        proposal_id: str,
        *,
        reviewer: str,
        approved: bool,
        reason: str,
        now: Optional[datetime] = None,
    ) -> GovernanceResult:
        if not reviewer.strip() or not reason.strip():
            raise ValueError("reviewer and reason are required for an explicit human review")
        current = self.get_result(proposal_id)
        if current.decision != REQUIRES_HUMAN_REVIEW:
            raise PermissionError(f"proposal is not awaiting review: {current.decision}")
        proposal = self._proposals[proposal_id]
        try:
            target = self._resolve_target(proposal.target_path)
            current_base = target.read_text(encoding="utf-8") if target.exists() else ""
        except Exception as exc:
            blocked = replace(
                current, decision=BLOCKED,
                rule_violations=current.rule_violations + (f"target revalidation failed: {exc}",),
                decided_at=_utc_iso(now),
            )
            self._results[proposal_id] = blocked
            return blocked
        if _digest(current_base) != current.base_digest:
            blocked = replace(
                current, decision=BLOCKED,
                rule_violations=current.rule_violations + ("target changed after diff review",),
                decided_at=_utc_iso(now),
            )
            self._results[proposal_id] = blocked
            return blocked
        review = HumanReview(reviewer.strip(), approved, reason.strip(), _utc_iso(now))
        decision = APPROVED_AFTER_HUMAN_REVIEW if approved else REJECTED_BY_HUMAN
        result = replace(current, decision=decision, human_review=review, decided_at=_utc_iso(now))
        self._results[proposal_id] = result
        return result

    def get_result(self, proposal_id: str) -> GovernanceResult:
        try:
            return self._results[proposal_id]
        except KeyError as exc:
            raise KeyError(f"unknown proposal_id {proposal_id!r}") from exc

    def get_approved_proposal(self, proposal_id: str) -> CodeChangeProposal:
        result = self.get_result(proposal_id)
        if result.decision != APPROVED_AFTER_HUMAN_REVIEW or result.human_review is None:
            raise PermissionError("proposal has not received explicit human approval")
        return self._proposals[proposal_id]

    def _review(self, proposal: CodeChangeProposal, *, now: Optional[datetime]) -> GovernanceResult:
        try:
            if not isinstance(proposal.proposed_content, str):
                raise TypeError("proposed_content must be text")
            target = self._resolve_target(proposal.target_path)
            lockdown = self.lockdown_policy.inspect(proposal.target_paths)
            base = target.read_text(encoding="utf-8") if target.exists() else ""
            rendered = "".join(difflib.unified_diff(
                base.splitlines(keepends=True), proposal.proposed_content.splitlines(keepends=True),
                fromfile=f"a/{proposal.target_path}", tofile=f"b/{proposal.target_path}",
            ))
            if not rendered:
                raise ValueError("proposal produces no inspectable change")
            additions, deletions = _line_counts(rendered)
            candidate = {
                "proposal_id": proposal.proposal_id,
                "target_path": proposal.target_path,
                "target_paths": proposal.target_paths,
                "diff": rendered,
                "proposed_content": proposal.proposed_content,
                "generator": proposal.generator,
                "metadata": dict(proposal.metadata),
            }
            verdicts = tuple(self.rule_book.check_candidate(candidate))
        except Exception as exc:
            return GovernanceResult(
                proposal.proposal_id, BLOCKED, proposal.target_path, "", (), 0, 0, (),
                (f"governance evaluation failed closed: {type(exc).__name__}: {exc}",),
                ("resolve the governance failure before resubmission",), None,
                _utc_iso(now), _digest(str(proposal.proposed_content)), "", dict(proposal.metadata), (),
            )
        hard_blocks = tuple(
            f"{verdict.rule_id}@{verdict.rule_version}: {verdict.reasoning}"
            for verdict in verdicts
            if verdict.tier == "hard" and verdict.verdict != "pass"
        )
        decision = BLOCKED if hard_blocks else REQUIRES_HUMAN_REVIEW
        requirements = (
            "explicit human review of the complete rendered diff",
            "explicit reviewer identity and approval/rejection reason",
        )
        if lockdown.requires_protected_review:
            requirements += (
                "mandatory protected-path review; lockdown cannot be disabled by configuration",
            )
        return GovernanceResult(
            proposal.proposal_id, decision, proposal.target_path, rendered,
            lockdown.inspected_paths, additions, deletions, verdicts, hard_blocks,
            requirements, None, _utc_iso(now), _digest(proposal.proposed_content),
            _digest(base), dict(proposal.metadata), lockdown.protected_targets,
        )

    def _resolve_target(self, target_path: str) -> Path:
        if not isinstance(target_path, str) or not target_path.strip():
            raise ValueError("target_path must be a non-empty relative path")
        if Path(target_path).is_absolute():
            raise ValueError("target_path must be relative to the governed workspace")
        candidate = (self.workspace_root / target_path).resolve()
        if candidate == self.workspace_root or self.workspace_root not in candidate.parents:
            raise ValueError("target_path escapes the governed workspace")
        return candidate


def _line_counts(diff: str) -> tuple[int, int]:
    additions = sum(1 for line in diff.splitlines() if line.startswith("+") and not line.startswith("+++"))
    deletions = sum(1 for line in diff.splitlines() if line.startswith("-") and not line.startswith("---"))
    return additions, deletions


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _utc_iso(now: Optional[datetime]) -> str:
    value = now or datetime.now(timezone.utc)
    if value.tzinfo is None:
        raise ValueError("timestamps must be timezone-aware")
    return value.astimezone(timezone.utc).isoformat()
