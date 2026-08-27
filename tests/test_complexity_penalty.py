from __future__ import annotations

import inspect
from pathlib import Path

import pytest

from core.defender import DefenderAI, PipelineComplexityPenalty, SubCheckResult
from memory_bank.genealogy import AlphaGenealogyTracker
from memory_bank.ingest_api import MemoryBankWriter
from memory_bank.query_api import MemoryBankQueryAPI
from storage.trial_record_storage import TrialRecordStorage


def _system(tmp_path: Path):
    storage = TrialRecordStorage(tmp_path / "trials.db")
    writer = MemoryBankWriter(storage=storage)
    query = MemoryBankQueryAPI(storage=storage)
    tracker = AlphaGenealogyTracker(query_api=query)
    check = PipelineComplexityPenalty(query, tracker)
    return storage, writer, query, check


def test_basic_ordering_identical_count_and_monotonicity():
    assert PipelineComplexityPenalty.penalty_for_count(100) < PipelineComplexityPenalty.penalty_for_count(1000)
    assert PipelineComplexityPenalty.penalty_for_count(100) == PipelineComplexityPenalty.penalty_for_count(100)
    values = [PipelineComplexityPenalty.penalty_for_count(count) for count in (1, 2, 10, 100, 1000, 10**100)]
    assert values == sorted(values)
    assert all(0.0 <= value < 1.0 for value in values)
    assert values[0] == 0.0
    assert PipelineComplexityPenalty.penalty_for_count(100) == pytest.approx(0.5)


@pytest.mark.parametrize("value", [0, -1])
def test_zero_and_negative_counts_are_missing_or_invalid(value):
    with pytest.raises(ValueError):
        PipelineComplexityPenalty.penalty_for_count(value)


@pytest.mark.parametrize("value", ["10", 1.5, True, None])
def test_malformed_counts_fail(value):
    with pytest.raises(TypeError):
        PipelineComplexityPenalty.penalty_for_count(value)


def test_real_112_connected_family_count_includes_siblings(tmp_path: Path):
    storage, writer, _, check = _system(tmp_path)
    root = writer.log_trial({"expression_text": "root"})
    child_a = writer.log_trial({"expression_text": "a", "parent_trial_ids": [root]})
    child_b = writer.log_trial({"expression_text": "b", "parent_trial_ids": [root]})
    grandchild = writer.log_trial({"expression_text": "c", "parent_trial_ids": [child_a]})

    result = check.evaluate({"trial_id": grandchild})

    assert result.details["variant_count"] == 4
    assert result.details["variant_count_source"] == "genealogy_connected_family"
    assert set(result.details["lineage_family_trial_ids"]) == {root, child_a, child_b, grandchild}
    assert result.details["lineage_completeness"] == "complete"
    storage.close()


def test_stored_proxy_is_used_only_when_genealogy_is_singleton(tmp_path: Path):
    storage, writer, _, check = _system(tmp_path)
    trial_id = writer.log_trial({"expression_text": "proxy", "metrics": {"variant_count": 1000}})
    result = check.evaluate({"trial_id": trial_id})
    assert result.details["variant_count"] == 1000
    assert result.details["variant_count_source"] == "trial_metrics.variant_count"
    assert result.details["lineage_family_count"] == 1
    storage.close()


def test_genealogy_has_priority_over_proxy_when_family_exists(tmp_path: Path):
    storage, writer, _, check = _system(tmp_path)
    root = writer.log_trial({"expression_text": "root"})
    child = writer.log_trial({"expression_text": "child", "parent_trial_ids": [root], "metrics": {"variant_count": 999}})
    result = check.evaluate({"trial_id": child})
    assert result.details["variant_count"] == 2
    assert result.details["variant_count_source"] == "genealogy_connected_family"
    assert result.details["fallback_variant_count"] is None
    storage.close()


def test_partial_lineage_is_traceable(tmp_path: Path):
    storage, writer, _, check = _system(tmp_path)
    trial_id = writer.log_trial({"expression_text": "child", "parent_trial_ids": ["external-parent"]})
    with pytest.raises(ValueError, match="lineage is partial"):
        check.evaluate({"trial_id": trial_id})
    storage.close()


def test_partial_lineage_can_use_explicit_stored_fallback(tmp_path: Path):
    storage, writer, _, check = _system(tmp_path)
    trial_id = writer.log_trial({
        "expression_text": "child",
        "parent_trial_ids": ["external-parent"],
        "metrics": {"variant_count": 20},
    })
    result = check.evaluate({"trial_id": trial_id})
    assert result.details["variant_count"] == 20
    assert result.details["variant_count_source"] == "trial_metrics.variant_count"
    assert result.details["lineage_completeness"] == "partial"
    assert result.details["missing_parent_ids"] == ["external-parent"]
    storage.close()


def test_invalid_fallback_is_not_treated_as_zero_complexity(tmp_path: Path):
    storage, writer, _, check = _system(tmp_path)
    trial_id = writer.log_trial({"expression_text": "bad", "metrics": {"variant_count": "100"}})
    with pytest.raises(TypeError, match="variant_count"):
        check.evaluate({"trial_id": trial_id})
    storage.close()


def test_real_defender_22_consumes_and_persists_28(tmp_path: Path):
    storage, writer, query, check = _system(tmp_path)
    trial_id = writer.log_trial({"expression_text": "candidate", "metrics": {"variant_count": 100}})

    class FixedCheck:
        check_name = "fixed"
        def evaluate(self, simulation_result):
            return SubCheckResult(self.check_name, 0.5, "fixed")

    verdict = DefenderAI([FixedCheck() for _ in range(5)] + [check], writer).evaluate(
        {"trial_id": trial_id}, target_trial_id=trial_id
    )
    complexity = verdict.subcheck_results[-1]
    assert complexity["check_name"] == "pipeline_complexity_penalty"
    assert complexity["details"]["penalty"] == pytest.approx(0.5)
    assert query.get_by_id(trial_id).defender_verdict["subcheck_results"][-1] == complexity
    storage.close()


def test_no_dsr_pbo_simulation_or_write_dependencies():
    import core.defender.complexity_penalty as module
    source = inspect.getsource(module)
    for forbidden in ("DSRCalculator", "PBOCalculator", "calculate_dsr", "calculate_pbo", "SimulatorTester", "submit_simulation", "MemoryBankWriter", "sqlite3"):
        assert forbidden not in source
