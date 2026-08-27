from generation_two.gui.alphaforge_ui.contracts import CouncilDTO, EvidencePacketDTO
from generation_two.gui.alphaforge_ui.fixtures import FixtureReadModelProvider
from generation_two.gui.alphaforge_ui.part5 import (
    JUDGE_VERDICTS, PART5_INERT_COMMANDS, council_counts, contextual_evidence_views,
    deterministic_precedence, governance_labels, hypothesis_judge_summary,
    metric_rows_with_evidence,
)


def test_every_result_metric_has_immutable_evidence_link():
    rows = metric_rows_with_evidence(FixtureReadModelProvider().result_rows())
    assert rows
    assert all(item["evidence"]["packet_id"] != "UNKNOWN" for item in rows)
    assert all(item["evidence"]["packet_hash"] != "UNKNOWN" for item in rows)
    assert all(item["evidence"]["source"] for item in rows)
    assert all(item["evidence"]["timestamp"] for item in rows)


def test_incomplete_child_never_looks_passed_or_approved():
    row = FixtureReadModelProvider().result_rows()[1]
    assert row["status"] == "ERROR"
    assert row["evidence_state"] == "INCOMPLETE EVIDENCE"
    assert deterministic_precedence(row, "POSITIVE") == {
        "outcome": "BLOCKED", "binding": True,
        "reason": "Deterministic evidence blocks approval", "model_opinion": "POSITIVE",
    }


def test_ui_does_not_expose_probability_of_real():
    provider = FixtureReadModelProvider()
    assert "probability_of_real" not in str(provider.all_models()).lower()
    assert "probability_of_real" not in str(contextual_evidence_views(provider.evidence_packet(), provider.council())).lower()


def test_council_counts_keep_failure_unavailable_and_disagreement_separate():
    council = FixtureReadModelProvider().council()
    counts = council_counts(council.seats)
    assert counts["completed"] == 5
    assert counts["failed"] == 1
    assert counts["unavailable"] == 1
    assert counts["disagreement"] == 1
    assert counts["human_review"] >= 1


def test_provider_failure_is_incomplete_evidence_not_approval():
    council = FixtureReadModelProvider().council()
    failed = next(seat for seat in council.seats if seat["role"] == "Explainer")
    assert failed["status"] == "FAILED"
    assert failed["verdict"] == "INCOMPLETE EVIDENCE"
    assert failed["error"]


def test_trial_judge_unresolved_is_distinct():
    assert set(JUDGE_VERDICTS) == {"KEEP", "REJECT", "UNRESOLVED"}
    assert "UNRESOLVED" != "KEEP" and "UNRESOLVED" != "REJECT"
    judge = next(seat for seat in FixtureReadModelProvider().council().seats if seat["role"] == "Trial Judge")
    assert judge["verdict"] == "UNRESOLVED"


def test_governance_preserves_losers_selection_adjustment_and_frozen_confirmation():
    governance = FixtureReadModelProvider().governance()
    labels = dict(governance_labels(governance))
    assert governance["attempts"]["failed"] == 1
    assert governance["attempts"]["rejected"] == 2
    assert governance["failed_attempts"][0]["counted"] is True
    assert governance["rejected_attempts"][0]["counted"] is True
    assert labels["Family selection adjustment"] == "SELECTION ADJUSTMENT REQUIRED"
    assert labels["Confirmation"] == "CONFIRMATION PROTECTED"
    assert labels["Frozen test period"] == "P1Y6M"


def test_pnl_window_is_exact_and_unsmoothed():
    packet = FixtureReadModelProvider().evidence_packet()
    assert packet.data_window["observations"] == len(packet.daily_pnl)
    assert packet.data_window["smoothing"] == "NONE"
    assert packet.data_window["start"] and packet.data_window["end"]


def test_part5_commands_are_inert_and_dto_round_trip():
    assert set(PART5_INERT_COMMANDS.values()) == {"RETRY_MODEL_REVIEW", "RUN_DEEP_REVIEW", "MARK_HUMAN_REVIEW", "AUTHORIZE_SWEEP"}
    provider = FixtureReadModelProvider()
    packet = EvidencePacketDTO.from_dict(provider.evidence_packet().to_dict())
    council = CouncilDTO.from_dict(provider.council().to_dict())
    assert packet.packet_hash == "e7a1-fixture-001"
    assert council.unavailable_count == 1


def test_hypothesis_judge_requires_human_when_evidence_insufficient():
    summary = hypothesis_judge_summary(FixtureReadModelProvider().governance())
    assert summary["order"] == "PAUSE_FOR_HUMAN"
    assert summary["evidence_sufficiency"] == "INSUFFICIENT"
