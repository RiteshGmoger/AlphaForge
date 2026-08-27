from __future__ import annotations

from pathlib import Path

from core.critic import AgentVerdictEnvelope
from core.defender import DefenderVerdict
from core.judge import JudgeAI
from core.skeptic import SkepticConfig
from memory_bank.ingest_api import MemoryBankWriter
from memory_bank.query_api import MemoryBankQueryAPI
from storage.trial_record_storage import TrialRecordStorage


class StubModel:
    provider = "test"
    model = "judge-fixture"

    def __init__(self, response: str):
        self.response = response
        self.calls = []

    def complete(self, **kwargs):
        self.calls.append(kwargs)
        return self.response


def _critic(trial_id: str, verdict: str = "pass") -> dict:
    return AgentVerdictEnvelope(
        "critic_ai", "2.1.0", trial_id, verdict, 1.0 if verdict == "pass" else 0.0,
        1.0, "critic evidence", "deterministic", "test", "2026-01-01T00:00:00+00:00",
    ).to_dict()


def _defender(trial_id: str, probability: float, *, dsr: float = 1.4, pbo: float = 0.08) -> dict:
    return DefenderVerdict(
        target_trial_id=trial_id,
        probability_of_real=probability,
        reasoning="defender numbers",
        hardened_variant=None,
        subcheck_results=(
            {"check_name": "dsr", "probability_of_real": probability, "reasoning": "dsr", "details": {"dsr": dsr}},
            {"check_name": "pbo", "probability_of_real": probability, "reasoning": "pbo", "details": {"pbo": pbo}},
        ),
        timestamp="2026-01-01T00:00:00+00:00",
    ).to_dict()


def _skeptic(trial_id: str, verdict: str, change: float = 0.0) -> dict:
    return AgentVerdictEnvelope(
        "skeptic_ai", "2.13.0", trial_id, verdict, 0.0, 1.0,
        "skeptic evidence", "deterministic", "test", "2026-01-01T00:00:00+00:00",
        {"perturbations": [{"perturbation_name": "remove_largest_absolute_pnl", "relative_change": change, "result": "sensitive" if change else "robust"}]},
    ).to_dict()


def _framework(tmp_path: Path):
    storage = TrialRecordStorage(str(tmp_path / "judge.db"))
    writer = MemoryBankWriter(storage=storage)
    query = MemoryBankQueryAPI(storage=storage)
    return storage, writer, query


def _trial(writer: MemoryBankWriter, trial_id: str, critic: dict, defender: dict, skeptic: dict) -> str:
    return writer.log_trial({
        "trial_id": trial_id,
        "expression_text": "rank(close)",
        "critic_verdict": critic,
        "defender_verdict": defender,
        "skeptic_verdict": skeptic,
        "final_decision": "kept",
    })


def test_strong_defender_and_skeptic_warning_is_not_majority_vote(tmp_path: Path):
    storage, writer, query = _framework(tmp_path)
    trial_id = _trial(writer, "strong-sensitive", _critic("strong-sensitive", "pass"), _defender("strong-sensitive", .9), _skeptic("strong-sensitive", "sensitive", .8))
    result = JudgeAI(query_api=query).judge_trial(trial_id, persist=False)
    assert result.final_verdict == "REJECT"
    assert "Skeptic" in " ".join(result.disagreement_summary)
    storage.close()


def test_critic_reject_defender_strong_is_unresolved_not_rhetorical(tmp_path: Path):
    storage, writer, query = _framework(tmp_path)
    trial_id = _trial(writer, "critic-vs-defender", _critic("critic-vs-defender", "fail"), _defender("critic-vs-defender", .9), _skeptic("critic-vs-defender", "robust"))
    result = JudgeAI(query_api=query).judge_trial(trial_id, persist=False)
    assert result.final_verdict == "UNRESOLVED"
    assert result.defender_numbers["probability_of_real"] == .9
    assert result.defender_numbers["subcheck_details"]["dsr"]["dsr"] == 1.4
    assert result.defender_numbers["subcheck_details"]["pbo"]["pbo"] == .08
    storage.close()


def test_high_quality_skeptic_counterevidence_overturns_strong_defender(tmp_path: Path):
    storage, writer, query = _framework(tmp_path)
    trial_id = _trial(writer, "counter", _critic("counter", "pass"), _defender("counter", .95), _skeptic("counter", "robust", 0.75))
    result = JudgeAI(query_api=query).judge_trial(trial_id, persist=False)
    assert result.final_verdict == "REJECT"
    assert any("Skeptic" in item for item in result.disagreement_summary)
    storage.close()


def test_majority_vote_trap_follows_hard_defender_numbers(tmp_path: Path):
    storage, writer, query = _framework(tmp_path)
    trial_id = _trial(writer, "majority", _critic("majority", "pass"), _defender("majority", .1), _skeptic("majority", "robust"))
    result = JudgeAI(query_api=query).judge_trial(trial_id, persist=False)
    assert result.final_verdict == "REJECT"
    storage.close()


def test_insufficient_evidence_is_unresolved(tmp_path: Path):
    storage, writer, query = _framework(tmp_path)
    trial_id = writer.log_trial({"trial_id": "missing", "expression_text": "rank(close)", "critic_verdict": _critic("missing"), "final_decision": "kept"})
    result = JudgeAI(query_api=query).judge_trial(trial_id, persist=False)
    assert result.status == "INSUFFICIENT_EVIDENCE"
    assert result.final_verdict == "UNRESOLVED"
    storage.close()


def test_persistence_and_real_1_3_readback(tmp_path: Path):
    storage, writer, query = _framework(tmp_path)
    trial_id = _trial(writer, "persist", _critic("persist"), _defender("persist", .85), _skeptic("persist", "robust"))
    result = JudgeAI(query_api=query, writer=writer).judge_trial(trial_id)
    fetched = query.get_by_id(trial_id)
    assert result.persisted is True
    assert fetched is not None
    assert fetched.judge_verdict["final_verdict"] == "KEEP"
    assert fetched.critic_verdict == _critic("persist")
    storage.close()


def test_invalid_model_response_is_not_persisted(tmp_path: Path):
    storage, writer, query = _framework(tmp_path)
    trial_id = _trial(writer, "bad-model", _critic("bad-model"), _defender("bad-model", .85), _skeptic("bad-model", "robust"))
    model = StubModel('{"explanation":"unsupported", "citations":["trial:bad-model"]}')
    result = JudgeAI(query_api=query, writer=writer, model=model).judge_trial(trial_id)
    assert result.status == "INVALID_MODEL_RESPONSE"
    assert query.get_by_id(trial_id).judge_verdict is None
    storage.close()


def test_valid_model_explanation_is_bounded_to_supplied_evidence(tmp_path: Path):
    storage, writer, query = _framework(tmp_path)
    trial_id = _trial(writer, "good-model", _critic("good-model"), _defender("good-model", .85), _skeptic("good-model", "robust"))
    model = StubModel('{"explanation":"Numbers support keeping this case.", "citations":["defender:good-model", "critic:good-model"]}')
    result = JudgeAI(query_api=query, writer=writer, model=model).judge_trial(trial_id)
    assert result.status == "ARBITRATED"
    assert result.model_explanation == "Numbers support keeping this case."
    assert query.get_by_id(trial_id).judge_verdict["model_explanation"] == result.model_explanation
    storage.close()


def test_deterministic_and_read_only_upstream_verdicts(tmp_path: Path):
    storage, writer, query = _framework(tmp_path)
    trial_id = _trial(writer, "deterministic", _critic("deterministic"), _defender("deterministic", .85), _skeptic("deterministic", "robust"))
    before = query.get_by_id(trial_id)
    first = JudgeAI(query_api=query).judge_trial(trial_id, persist=False).to_dict()
    second = JudgeAI(query_api=query).judge_trial(trial_id, persist=False).to_dict()
    after = query.get_by_id(trial_id)
    assert first == second
    assert before.critic_verdict == after.critic_verdict
    assert before.defender_verdict == after.defender_verdict
    assert before.skeptic_verdict == after.skeptic_verdict
    storage.close()
