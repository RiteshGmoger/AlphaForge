"""Durable B4 entity value objects with explicit provenance."""
from __future__ import annotations
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

def now_iso() -> str: return datetime.now(timezone.utc).isoformat()
def new_id(prefix: str) -> str: return f"{prefix}-{uuid4().hex}"

@dataclass
class Entity:
    entity_id: str = ""
    parent_id: str|None = None
    version: int = 1
    created_at: str = field(default_factory=now_iso)
    config_hash: str = "UNKNOWN"
    rule_bundle_hash: str = "UNKNOWN"
    model_identity: str|None = None
    status: str = "DRAFT"
    def __post_init__(self):
        if not self.entity_id: self.entity_id = new_id(self.__class__.__name__.lower())
        if not self.config_hash or not self.rule_bundle_hash: raise ValueError("provenance hashes are required")
    def to_dict(self) -> dict[str,Any]: return asdict(self)

def human_author(author_id: str|None) -> str:
    if not author_id or not str(author_id).strip(): raise ValueError("authored_by is required")
    value=str(author_id).strip(); lowered=value.lower()
    if lowered.startswith(("agent:","agent-","bot:","bot-","model:","model-","ai:","ai-","system:")):
        raise ValueError("authored_by must identify a human actor")
    return value

@dataclass
class ResearchProgram(Entity):
    global_fwer_budget: float = 0.05
    quarter_objective: str = ""
    status: str = "ACTIVE"

@dataclass
class Hypothesis(Entity):
    authored_by: str = ""
    hypothesis_text: str = ""
    economic_rationale: str = ""
    previous_active_state: str|None = None
    status: str = "DRAFT"
    def __post_init__(self):
        super().__post_init__(); self.authored_by=human_author(self.authored_by)
        if not self.hypothesis_text.strip(): raise ValueError("hypothesis_text is required")

@dataclass
class HypothesisVersion(Entity):
    hypothesis_id: str = ""
    hypothesis_text: str = ""
    authored_by: str = ""
    derived_from_version_id: str|None = None
    change_reason: str|None = None
    budget_allocation: float = 0.0
    status: str = "IMMUTABLE"
    def __post_init__(self):
        super().__post_init__(); self.authored_by=human_author(self.authored_by)
        if not self.hypothesis_id or not self.hypothesis_text.strip(): raise ValueError("hypothesis_id and hypothesis_text are required")
        if self.derived_from_version_id and not self.change_reason: raise ValueError("derived versions require a written change_reason")

@dataclass
class Preregistration(Entity):
    hypothesis_version_id: str = ""
    state: str = "DRAFT"
    fields: dict[str,Any] = field(default_factory=dict)
    frozen_at: str|None = None
    def __post_init__(self):
        super().__post_init__(); self.status=self.state
        if self.state not in {"DRAFT","FROZEN"}: raise ValueError("invalid preregistration state")

@dataclass
class ExperimentRound(Entity):
    hypothesis_version_id: str = ""
    round_number: int = 1
    purpose: str = "generation"
    status: str = "DRAFT"

@dataclass
class TemplateFamily(Entity):
    experiment_round_id: str = ""
    name: str = ""
    dimensions: dict[str,Any] = field(default_factory=dict)
    status: str = "DRAFT"

@dataclass
class TemplateCandidate(Entity):
    family_id: str = ""
    expression: str = ""
    provenance: dict[str,Any] = field(default_factory=dict)
    status: str = "DRAFT"

@dataclass
class SimulationBatch(Entity):
    template_candidate_ids: list[str] = field(default_factory=list)
    idempotency_key: str = ""
    child_count: int = 0
    status: str = "DRAFT"

@dataclass
class SimulationJob(Entity):
    batch_id: str = ""
    alpha_id: str|None = None
    state: str = "DRAFT"
    payload: dict[str,Any] = field(default_factory=dict)

@dataclass
class EvidencePacket(Entity):
    simulation_job_id: str = ""
    packet_hash: str = ""
    facts: dict[str,Any] = field(default_factory=dict)
    status: str = "IMMUTABLE"
    def __post_init__(self):
        super().__post_init__()
        if not self.packet_hash: raise ValueError("packet_hash is required")

@dataclass
class ModelReview(Entity):
    evidence_packet_id: str = ""
    seat: str = ""
    verdict: str = ""
    reasoning: str = ""
    evidence_ids: list[str] = field(default_factory=list)
    status: str = "COMPLETE"

@dataclass
class GateDecision(Entity):
    evidence_packet_id: str = ""
    gate: str = "G0"
    decision: str = "NOT_EVALUATED"
    severity: str = "INFO"
    evidence_ids: list[str] = field(default_factory=list)
    status: str = "RECORDED"

@dataclass
class SubmissionCandidate(Entity):
    gate_decision_id: str = ""
    expression: str = ""
    approval_state: str = "AWAITING_HUMAN"

@dataclass
class AuditEvent(Entity):
    action: str = ""
    target_entity_id: str = ""
    actor: str = ""
    before: dict[str,Any] = field(default_factory=dict)
    after: dict[str,Any] = field(default_factory=dict)
    status: str = "RECORDED"

ENTITY_TYPES = (ResearchProgram,Hypothesis,HypothesisVersion,Preregistration,ExperimentRound,TemplateFamily,TemplateCandidate,SimulationBatch,SimulationJob,EvidencePacket,ModelReview,GateDecision,SubmissionCandidate,AuditEvent)
ENTITY_BY_NAME = {c.__name__: c for c in ENTITY_TYPES}
