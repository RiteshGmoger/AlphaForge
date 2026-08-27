"""
Evolution Executor
Executes and manages self-evolution cycles
"""

import logging
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional
from dataclasses import dataclass

from .code_generator import CodeGenerator
from .code_evaluator import CodeEvaluator, EvaluationResult
from .governance_gate import (
    APPROVED_AFTER_HUMAN_REVIEW,
    GovernanceResult,
    SelfEvolutionGovernanceGate,
)

logger = logging.getLogger(__name__)


@dataclass
class EvolutionCycle:
    """A single evolution cycle"""
    cycle_id: int
    timestamp: float
    generated_modules: List[str]
    evaluated_modules: List[EvaluationResult]
    best_module: Optional[str] = None
    improvement_score: float = 0.0
    proposal_ids: List[str] = None
    gate_results: List[GovernanceResult] = None

    def __post_init__(self) -> None:
        if self.proposal_ids is None:
            self.proposal_ids = []
        if self.gate_results is None:
            self.gate_results = []


@dataclass(frozen=True)
class GovernedExecution:
    proposal_id: str
    gate_result: GovernanceResult
    module_path: Optional[str]
    evaluation: Optional[EvaluationResult]
    integrated: bool


class EvolutionExecutor:
    """
    Executes self-evolution cycles
    
    Manages:
    - Code generation
    - Evaluation
    - Selection of best modules
    - Integration into system
    """
    
    def __init__(
        self,
        code_generator: CodeGenerator,
        code_evaluator: CodeEvaluator,
        governance_gate: SelfEvolutionGovernanceGate,
        integration_callback: Optional[Callable] = None
    ):
        """
        Initialize evolution executor
        
        Args:
            code_generator: CodeGenerator instance
            code_evaluator: CodeEvaluator instance
            governance_gate: mandatory 6.1 execution boundary
            integration_callback: Callback to integrate successful modules
        """
        self.code_generator = code_generator
        self.code_evaluator = code_evaluator
        if governance_gate is None:
            raise ValueError("governance_gate is mandatory; self-evolution cannot run ungated")
        self.governance_gate = governance_gate
        self.integration_callback = integration_callback
        
        self.evolution_history: List[EvolutionCycle] = []
        self.active_modules: Dict[str, Any] = {}
        self.cycle_count = 0
        self._proposal_cycles: Dict[str, EvolutionCycle] = {}
    
    def execute_evolution_cycle(
        self,
        objectives: List[str],
        num_modules: int = 3
    ) -> EvolutionCycle:
        """
        Execute a single evolution cycle
        
        Args:
            objectives: List of objectives for code generation
            num_modules: Number of modules to generate
            
        Returns:
            EvolutionCycle result
        """
        self.cycle_count += 1
        cycle = EvolutionCycle(
            cycle_id=self.cycle_count,
            timestamp=time.time(),
            generated_modules=[],
            evaluated_modules=[]
        )
        
        logger.info(f"Starting evolution cycle {self.cycle_count}")
        
        # Generate proposals only. Saving, evaluating (which executes code), loading,
        # and integration are forbidden until approve_and_execute() records a human review.
        for i, objective in enumerate(objectives[:num_modules]):
            logger.info(f"Generating module {i+1}/{num_modules} for: {objective}")
            
            # Generate code. LLM proposals follow DeepSeek -> Ollama; with no
            # provider wired, the deterministic template generator is used.
            if self.code_generator.llm_enabled:
                code = self.code_generator.generate_with_llm(
                    f"Create an optimization strategy: {objective}",
                    module_type="strategy"
                )
            else:
                code = self.code_generator.generate_optimization_strategy(
                    strategy_name=f"Strategy_{self.cycle_count}_{i}",
                    objective=objective,
                    constraints=[],
                    parameters={'learning_rate': 0.01, 'exploration': 0.1}
                )
            
            if code:
                module_name = f"evolved_{self.cycle_count}_{i}"
                target_path = f"generated_modules/{module_name}.py"
                gate_result = self.governance_gate.create_proposal(
                    target_path=target_path,
                    proposed_content=code,
                    generator=type(self.code_generator).__name__,
                    metadata={"cycle_id": cycle.cycle_id, "objective": objective, "module_name": module_name},
                )
                cycle.proposal_ids.append(gate_result.proposal_id)
                cycle.gate_results.append(gate_result)
                self._proposal_cycles[gate_result.proposal_id] = cycle
        
        self.evolution_history.append(cycle)
        
        return cycle

    def approve_and_execute(
        self, proposal_id: str, *, reviewer: str, reason: str
    ) -> GovernedExecution:
        """Record explicit human approval, then execute the exact reviewed proposal."""
        gate_result = self.governance_gate.record_human_review(
            proposal_id, reviewer=reviewer, approved=True, reason=reason
        )
        if gate_result.decision != APPROVED_AFTER_HUMAN_REVIEW:
            return GovernedExecution(proposal_id, gate_result, None, None, False)
        proposal = self.governance_gate.get_approved_proposal(proposal_id)
        target = self.governance_gate.workspace_root / proposal.target_path
        module_path = self.code_generator.save_module(
            proposal.proposed_content, target.stem, output_dir=str(target.parent)
        )
        result = self.code_evaluator.evaluate_module(proposal.proposed_content, target.stem)
        cycle = self._proposal_cycles[proposal_id]
        cycle.generated_modules.append(module_path)
        cycle.evaluated_modules.append(result)
        integrated = False
        if result.success:
            score = result.performance_score + result.safety_score
            if score >= cycle.improvement_score:
                cycle.best_module = result.module_name
                cycle.improvement_score = score
            if self.integration_callback:
                module = self.code_evaluator.load_module(module_path)
                if module is not None:
                    self.integration_callback(module, result.module_name)
                    self.active_modules[result.module_name] = module
                    integrated = True
        return GovernedExecution(proposal_id, gate_result, module_path, result, integrated)

    def reject_proposal(self, proposal_id: str, *, reviewer: str, reason: str) -> GovernanceResult:
        """Record explicit rejection; no generated code is saved or executed."""
        return self.governance_gate.record_human_review(
            proposal_id, reviewer=reviewer, approved=False, reason=reason
        )
    
    def get_evolution_stats(self) -> Dict:
        """Get evolution statistics"""
        if not self.evolution_history:
            return {}
        
        total_cycles = len(self.evolution_history)
        total_modules = sum(len(c.generated_modules) for c in self.evolution_history)
        successful_modules = sum(
            len([r for r in c.evaluated_modules if r.success])
            for c in self.evolution_history
        )
        
        avg_improvement = sum(c.improvement_score for c in self.evolution_history) / total_cycles
        
        return {
            'total_cycles': total_cycles,
            'total_modules_generated': total_modules,
            'successful_modules': successful_modules,
            'success_rate': successful_modules / total_modules if total_modules > 0 else 0.0,
            'avg_improvement_score': avg_improvement,
            'active_modules': len(self.active_modules)
        }
