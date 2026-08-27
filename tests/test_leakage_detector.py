from __future__ import annotations

from core.critic.critic_ai import AgentVerdictEnvelope
from core.leakage import LeakageBiasDetector
from data_fetcher import DataFieldFetcher, DataFieldProvenanceCatalog
from memory_bank.ingest_api import MemoryBankWriter
from memory_bank.query_api import MemoryBankQueryAPI
from storage.trial_record_storage import TrialRecordStorage


def system(tmp_path, fields):
    storage = TrialRecordStorage(tmp_path / "memory.db")
    writer = MemoryBankWriter(storage)
    query = MemoryBankQueryAPI(storage)
    fetcher = DataFieldFetcher(cache_dir=tmp_path / "field-cache")
    fetcher.data_fields["USA"] = fields
    detector = LeakageBiasDetector(
        query, writer, DataFieldProvenanceCatalog(fetcher)
    )
    return storage, writer, query, detector


def field(field_id="factor", dataset="fundamental", **metadata):
    return {"id": field_id, "dataset": {"id": dataset}, **metadata}


def trial(writer, *, dataset="fundamental", created_at="2020-01-10T00:00:00+00:00"):
    return writer.log_trial(
        {
            "created_at": created_at,
            "expression_text": "rank(factor)",
            "datasets_used": [dataset],
            "operators_used": ["rank"],
            "region": "USA",
            "universe": "TOP3000",
        }
    )


def test_point_in_time_violation_and_clean_control_are_distinguished(tmp_path):
    fields = [
        field("late_factor", availableAt="2020-02-01T00:00:00+00:00", pointInTime=True),
        field(
            "clean_factor",
            dataset="clean",
            availableAt="2020-01-01T00:00:00+00:00",
            pointInTime=True,
            survivorshipFree=True,
            isRevised=False,
        ),
    ]
    storage, writer, query, detector = system(tmp_path, fields)
    violator = trial(writer)
    clean = trial(writer, dataset="clean")

    bad = detector.evaluate(violator)
    good = detector.evaluate(clean)

    assert bad.verdict == "suspected"
    assert bad.verdict_payload["leakage_types"] == ["POINT_IN_TIME"]
    assert "late_factor" in bad.reasoning
    assert good.verdict == "no_evidence_of_leakage"
    assert good.verdict_payload["leakage_suspected"] is False
    assert query.get_by_id(violator).leakage_verdict["verdict"] == "suspected"
    assert query.get_by_id(clean).leakage_verdict["verdict"] == "no_evidence_of_leakage"
    assert len(query.query()) == 2
    storage.close()


def test_survivorship_risk_requires_explicit_metadata(tmp_path):
    storage, writer, _, detector = system(
        tmp_path,
        [
            field(
                universeConstruction="current_constituents",
                survivorshipFree=False,
                availableAt="2019-01-01T00:00:00+00:00",
            )
        ],
    )
    result = detector.evaluate(trial(writer))
    assert result.verdict == "suspected"
    assert result.verdict_payload["leakage_types"] == ["SURVIVORSHIP"]
    assert result.verdict_payload["findings"][0]["dataset"] == "fundamental"
    storage.close()


def test_data_revision_after_cutoff_is_flagged(tmp_path):
    storage, writer, _, detector = system(
        tmp_path,
        [
            field(
                revisedAt="2021-03-01T00:00:00+00:00",
                sourceVersion="vendor-2021.03",
                pointInTime=True,
            )
        ],
    )
    result = detector.evaluate(trial(writer))
    assert result.verdict == "suspected"
    assert result.verdict_payload["leakage_types"] == ["DATA_REVISION"]
    finding = result.verdict_payload["findings"][0]
    assert finding["source_version"] == "vendor-2021.03"
    assert "2021-03-01" in finding["reasoning"]
    storage.close()


def test_benign_refresh_metadata_is_not_revision_evidence(tmp_path):
    storage, writer, _, detector = system(
        tmp_path,
        [
            field(
                availableAt="2019-12-01T00:00:00+00:00",
                pointInTime=True,
                survivorshipFree=True,
                isRevised=False,
                updatedAt="2026-08-18T00:00:00+00:00",
            )
        ],
    )
    result = detector.evaluate(trial(writer))
    assert result.verdict == "no_evidence_of_leakage"
    assert result.verdict_payload["findings"] == []
    storage.close()


def test_missing_provenance_is_explicitly_insufficient(tmp_path):
    storage, writer, query, detector = system(tmp_path, [field()])
    trial_id = trial(writer)
    result = detector.evaluate(trial_id)
    assert result.verdict == "insufficient_evidence"
    assert result.verdict_payload["leakage_suspected"] is False
    assert "could not be assessed" in result.reasoning
    assert query.get_by_id(trial_id).leakage_verdict["verdict"] == "insufficient_evidence"
    storage.close()


def test_real_contract_and_persistence_preserve_identity_without_mutation(tmp_path):
    storage, writer, query, detector = system(
        tmp_path,
        [field(pointInTime=False, sourceVersion="v7")],
    )
    trial_id = trial(writer)
    before = query.get_by_id(trial_id)
    result = detector.evaluate(trial_id)
    after = query.get_by_id(trial_id)

    assert isinstance(result, AgentVerdictEnvelope)
    assert result.target_trial_id == trial_id
    assert result.verdict_payload["evidence"][0]["raw_metadata"]["id"] == "factor"
    assert before.expression_text == after.expression_text
    assert before.final_decision == after.final_decision
    assert query.query() == [after]
    storage.close()


def test_missing_trial_raises_without_creating_record(tmp_path):
    storage, _, query, detector = system(tmp_path, [])
    try:
        detector.evaluate("missing")
    except KeyError as exc:
        assert "missing" in str(exc)
    else:
        raise AssertionError("missing trial should raise")
    assert query.query() == []
    storage.close()
