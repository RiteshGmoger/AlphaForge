"""
Self-Evolution Engine
Dynamically writes, evaluates, and executes modular code for self-improvement
"""

from .code_generator import CodeGenerator, ModuleTemplate
from .code_evaluator import CodeEvaluator, EvaluationResult
from .evolution_executor import EvolutionExecutor, GovernedExecution
from .governance_gate import (
    APPROVED_AFTER_HUMAN_REVIEW,
    BLOCKED,
    REJECTED_BY_HUMAN,
    REQUIRES_HUMAN_REVIEW,
    CodeChangeProposal,
    GovernanceResult,
    HumanReview,
    SelfEvolutionGovernanceGate,
)
from .lockdown_policy import (
    PROTECTED_COMPONENTS,
    LockdownResult,
    ProtectedTarget,
    SelfModificationLockdownPolicy,
)

__all__ = [
    'CodeGenerator',
    'ModuleTemplate',
    'CodeEvaluator',
    'EvaluationResult',
    'EvolutionExecutor',
    'GovernedExecution',
    'SelfEvolutionGovernanceGate',
    'CodeChangeProposal',
    'HumanReview',
    'GovernanceResult',
    'BLOCKED',
    'REQUIRES_HUMAN_REVIEW',
    'APPROVED_AFTER_HUMAN_REVIEW',
    'REJECTED_BY_HUMAN',
    'SelfModificationLockdownPolicy',
    'ProtectedTarget',
    'LockdownResult',
    'PROTECTED_COMPONENTS',
]
