from datetime import datetime, timezone
from pathlib import Path

import pytest

from rule_book.ingestion import ParsedRule
from rule_book.rule_engine import RuleBook
from self_evolution.code_evaluator import CodeEvaluator
from self_evolution.code_generator import CodeGenerator
from self_evolution.evolution_executor import EvolutionExecutor
from self_evolution.governance_gate import (
    APPROVED_AFTER_HUMAN_REVIEW,
    BLOCKED,
    REJECTED_BY_HUMAN,
    REQUIRES_HUMAN_REVIEW,
    SelfEvolutionGovernanceGate,
)


NOW = datetime(2026, 8, 15, tzinfo=timezone.utc)


def rule_book(*, hard_checker=None, soft_checker=None) -> RuleBook:
    book = RuleBook()
    rules = []
    if hard_checker is not None:
        rules.append(ParsedRule("hard", "Generated code must satisfy the hard rule.", "rules.md", "hard", NOW.isoformat()))
    if soft_checker is not None:
        rules.append(ParsedRule("soft", "Generated code should satisfy the soft rule.", "rules.md", "soft", NOW.isoformat()))
    book.ingest_parsed_rules(rules, now=NOW)
    if hard_checker is not None:
        book.classify_rule("hard", "hard", now=NOW)
        book.attach_checker("hard", hard_checker)
    if soft_checker is not None:
        book.classify_rule("soft", "soft", now=NOW)
        book.attach_checker("soft", soft_checker)
    return book


class FixedGenerator(CodeGenerator):
    def __init__(self, code: str):
        super().__init__()
        self.code = code

    def generate_optimization_strategy(self, **kwargs):
        return self.code


class CountingEvaluator(CodeEvaluator):
    def __init__(self):
        super().__init__()
        self.evaluate_calls = 0
        self.load_calls = 0

    def evaluate_module(self, *args, **kwargs):
        self.evaluate_calls += 1
        return super().evaluate_module(*args, **kwargs)

    def load_module(self, *args, **kwargs):
        self.load_calls += 1
        return super().load_module(*args, **kwargs)


def executor(tmp_path: Path, book: RuleBook, code: str = "VALUE = 1\n", callback=None):
    evaluator = CountingEvaluator()
    gate = SelfEvolutionGovernanceGate(book, workspace_root=tmp_path)
    return EvolutionExecutor(FixedGenerator(code), evaluator, gate, integration_callback=callback), evaluator, gate


def test_hard_rule_violation_is_blocked_and_cannot_execute(tmp_path: Path):
    engine, evaluator, gate = executor(tmp_path, rule_book(hard_checker=lambda candidate: "dangerous" not in candidate["diff"]), "dangerous = True\n")
    cycle = engine.execute_evolution_cycle(["unsafe"], 1)
    result = cycle.gate_results[0]
    assert result.decision == BLOCKED
    assert result.rule_verdicts[0].verdict == "fail"
    with pytest.raises(PermissionError):
        gate.record_human_review(result.proposal_id, reviewer="Ratan", approved=True, reason="approve")
    assert evaluator.evaluate_calls == 0
    assert not list(tmp_path.rglob("*.py"))


def test_clean_diff_requires_human_review_and_does_not_execute(tmp_path: Path):
    engine, evaluator, _ = executor(tmp_path, rule_book())
    cycle = engine.execute_evolution_cycle(["clean"], 1)
    result = cycle.gate_results[0]
    assert result.decision == REQUIRES_HUMAN_REVIEW
    assert result.rendered_diff.startswith("--- a/generated_modules/")
    assert result.additions == 1 and result.deletions == 0
    assert evaluator.evaluate_calls == 0
    assert cycle.generated_modules == []


def test_explicit_human_approval_allows_existing_executor_path(tmp_path: Path):
    integrated = []
    engine, evaluator, gate = executor(tmp_path, rule_book(), callback=lambda module, name: integrated.append((module.VALUE, name)))
    cycle = engine.execute_evolution_cycle(["clean"], 1)
    outcome = engine.approve_and_execute(cycle.proposal_ids[0], reviewer="Ratan", reason="Reviewed complete diff")
    assert outcome.gate_result.decision == APPROVED_AFTER_HUMAN_REVIEW
    assert outcome.gate_result.human_review.reviewer == "Ratan"
    assert outcome.evaluation.success and outcome.integrated
    assert evaluator.evaluate_calls == 1 and evaluator.load_calls == 1
    assert integrated == [(1, "evolved_1_0")]
    assert Path(outcome.module_path).read_text(encoding="utf-8") == "VALUE = 1\n"
    assert gate.get_approved_proposal(cycle.proposal_ids[0]).proposed_content == "VALUE = 1\n"


def test_explicit_human_rejection_prevents_execution(tmp_path: Path):
    engine, evaluator, _ = executor(tmp_path, rule_book())
    cycle = engine.execute_evolution_cycle(["clean"], 1)
    result = engine.reject_proposal(cycle.proposal_ids[0], reviewer="Ratan", reason="Not acceptable")
    assert result.decision == REJECTED_BY_HUMAN
    assert evaluator.evaluate_calls == 0
    assert not list(tmp_path.rglob("*.py"))


def test_rule_engine_failure_fails_closed(tmp_path: Path):
    class FailedRuleBook:
        def check_candidate(self, candidate):
            raise RuntimeError("rule service unavailable")

    engine, evaluator, _ = executor(tmp_path, FailedRuleBook())
    result = engine.execute_evolution_cycle(["clean"], 1).gate_results[0]
    assert result.decision == BLOCKED
    assert "rule service unavailable" in result.rule_violations[0]
    assert evaluator.evaluate_calls == 0


def test_diff_rendering_failure_and_workspace_escape_fail_closed(tmp_path: Path):
    gate = SelfEvolutionGovernanceGate(rule_book(), workspace_root=tmp_path)
    unchanged = tmp_path / "same.py"
    unchanged.write_text("VALUE = 1\n", encoding="utf-8")
    no_diff = gate.create_proposal(target_path="same.py", proposed_content="VALUE = 1\n", now=NOW)
    escape = gate.create_proposal(target_path="../escape.py", proposed_content="VALUE = 2\n", now=NOW)
    assert no_diff.decision == BLOCKED and escape.decision == BLOCKED
    assert gate.get_result(no_diff.proposal_id).human_review is None


def test_executor_cannot_be_constructed_without_gate_and_cycle_cannot_bypass_it(tmp_path: Path):
    with pytest.raises(ValueError, match="mandatory"):
        EvolutionExecutor(FixedGenerator("VALUE = 1\n"), CountingEvaluator(), None)
    engine, evaluator, _ = executor(tmp_path, rule_book())
    cycle = engine.execute_evolution_cycle(["clean"], 1)
    assert cycle.proposal_ids and cycle.gate_results
    assert evaluator.evaluate_calls == 0
    with pytest.raises(PermissionError):
        engine.governance_gate.get_approved_proposal(cycle.proposal_ids[0])


def test_real_rule_engine_soft_warning_still_requires_human_review(tmp_path: Path):
    engine, evaluator, _ = executor(tmp_path, rule_book(soft_checker=lambda candidate: False))
    result = engine.execute_evolution_cycle(["soft warning"], 1).gate_results[0]
    assert result.rule_verdicts[0].tier == "soft"
    assert result.rule_verdicts[0].verdict == "warn"
    assert result.decision == REQUIRES_HUMAN_REVIEW
    assert evaluator.evaluate_calls == 0


def test_target_change_after_review_fails_closed(tmp_path: Path):
    engine, evaluator, _ = executor(tmp_path, rule_book())
    cycle = engine.execute_evolution_cycle(["clean"], 1)
    target = tmp_path / "generated_modules" / "evolved_1_0.py"
    target.parent.mkdir(parents=True)
    target.write_text("CHANGED = True\n", encoding="utf-8")
    outcome = engine.approve_and_execute(cycle.proposal_ids[0], reviewer="Ratan", reason="Reviewed")
    assert outcome.gate_result.decision == BLOCKED
    assert evaluator.evaluate_calls == 0
    assert target.read_text(encoding="utf-8") == "CHANGED = True\n"
