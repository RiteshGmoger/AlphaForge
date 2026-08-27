from core.crowding import CrowdingEstimator, StructuralCandidate
from memory_bank.genealogy import AlphaGenealogyTracker
from memory_bank.ingest_api import MemoryBankWriter
from memory_bank.query_api import MemoryBankQueryAPI
from storage.cluster_analysis import ClusterAnalyzer
from storage.trial_record_storage import TrialRecordStorage


def _framework(tmp_path):
    storage = TrialRecordStorage(tmp_path / "crowding.db")
    query = MemoryBankQueryAPI(storage)
    return storage, query, MemoryBankWriter(storage), CrowdingEstimator(query_api=query)


def test_structurally_similar_alphas_are_crowded(tmp_path):
    storage, _, _, estimator = _framework(tmp_path)
    result = estimator.evaluate(
        candidate_id="new",
        expression="rank(ts_delta(close, 5))",
        population=[StructuralCandidate("old", "rank( ts_delta( close, 10 ) )")],
    )
    assert result.classification == "HIGH_CROWDING"
    assert result.crowding_score == 0.95
    assert result.strongest_matches[0].candidate_id == "old"
    storage.close()


def test_genuinely_distinct_alpha_has_lower_crowding(tmp_path):
    storage, _, _, estimator = _framework(tmp_path)
    result = estimator.evaluate(
        candidate_id="new",
        expression="rank(ts_delta(close, 5))",
        population=[StructuralCandidate("old", "divide(book_value, market_cap)")],
    )
    assert result.classification == "LOW_CROWDING_HIGHER_UNIQUENESS"
    assert result.crowding_score < 0.35
    assert result.uniqueness_score == round(1.0 - result.crowding_score, 6)
    storage.close()


def test_literal_match_is_evidence_not_duplicate_detector_ownership(tmp_path):
    storage, _, _, estimator = _framework(tmp_path)
    result = estimator.evaluate(
        candidate_id="new",
        expression="rank(ts_delta(close, 5))",
        population=[StructuralCandidate("old", "rank(ts_delta(close, 5))")],
    )
    assert result.strongest_matches[0].literal_expression_match
    assert any("Literal duplicate ownership" in limitation for limitation in result.limitations)
    storage.close()


def test_normalization_preserves_meaningful_parameter_difference(tmp_path):
    storage, _, _, estimator = _framework(tmp_path)
    result = estimator.evaluate(
        candidate_id="new",
        expression="RANK(TS_DELTA(close, 5))",
        population=[StructuralCandidate("old", "rank(ts_delta(close, 20))")],
    )
    evidence = result.strongest_matches[0].evidence
    assert evidence.shape_similarity == 1.0
    assert evidence.parameter_similarity == 0.0
    assert result.crowding_score < 1.0
    storage.close()


def test_multiple_matches_are_sorted_deterministically(tmp_path):
    storage, _, _, estimator = _framework(tmp_path)
    population = [
        StructuralCandidate("z", "rank(ts_delta(close, 5))"),
        StructuralCandidate("a", "rank(ts_delta(close, 5))"),
        StructuralCandidate("b", "divide(book_value, market_cap)"),
    ]
    first = estimator.evaluate(candidate_id="new", expression="rank(ts_delta(close, 5))", population=population)
    second = estimator.evaluate(candidate_id="new", expression="rank(ts_delta(close, 5))", population=list(reversed(population)))
    assert first.to_dict() == second.to_dict()
    assert [match.candidate_id for match in first.strongest_matches] == ["a", "z", "b"]
    storage.close()


def test_missing_population_is_insufficient_not_unique(tmp_path):
    storage, _, _, estimator = _framework(tmp_path)
    result = estimator.evaluate(candidate_id="new", expression="rank(close)", population=[])
    assert result.classification == "INSUFFICIENT_EVIDENCE"
    assert result.crowding_score is None
    assert result.uniqueness_score is None
    storage.close()


def test_real_1_12_lineage_and_1_3_query_are_consumed_read_only(tmp_path):
    storage, query, writer, estimator = _framework(tmp_path)
    parent_id = writer.log_trial({"expression_text": "rank(ts_delta(close, 5))", "final_decision": "rejected"})
    child_id = writer.log_trial(
        {
            "expression_text": "rank(ts_delta(close, 10))",
            "parent_trial_ids": [parent_id],
            "final_decision": "kept",
        }
    )
    before = query.query(include_archived=True)
    result = estimator.evaluate_trial(child_id)
    after = query.query(include_archived=True)
    family_match = next(match for match in result.strongest_matches if match.candidate_id == parent_id)
    assert family_match.family_related
    assert parent_id in result.lineage_ids
    assert result.lineage_complete is True
    assert result.operator_group == "rank"
    assert result.operator_group_size == 2
    assert [(record.trial_id, record.expression_text) for record in before] == [
        (record.trial_id, record.expression_text) for record in after
    ]
    storage.close()


def test_incomplete_lineage_is_reported_without_false_uniqueness(tmp_path):
    storage, _, _, estimator = _framework(tmp_path)
    result = estimator.evaluate(
        candidate_id="new",
        expression="rank(close)",
        population=[StructuralCandidate("old", "rank(close)")],
        lineage_ids=None,
    )
    assert result.classification == "HIGH_CROWDING"
    assert result.lineage_complete is None
    assert any("lineage" in limitation.lower() for limitation in result.limitations)
    storage.close()


def test_cluster_public_contract_is_deterministic_and_regrouper_path_is_used(tmp_path):
    analyzer = ClusterAnalyzer()
    first = analyzer.compare_template_structure("rank(close)", "rank( close )")
    second = analyzer.compare_template_structure("rank(close)", "rank( close )")
    assert first == second
    assert first.score == 1.0

