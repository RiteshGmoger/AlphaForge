"""Focused tests for the DeepSeek-primary provider policy.

Every test here is offline: no test may reach a real gateway. The DeepSeek
client is exercised against a stubbed ``requests.Session``.
"""

from __future__ import annotations

import json

import pytest
import requests

from core.config.config_manager import ConfigManager
from core.consultant.consultant_chat import ConsultantChat
from core.ensemble.second_opinion import SecondOpinionEnsemble
from core.judge.judge_ai import JudgeAI
from core.llm_client import DeepSeekChatClient
from core.model_routing import (
    LOCAL,
    REASONING,
    LLMRouter,
    RoleRoutingConfig,
    RoutingUnavailableError,
)
from core.provider_policy import ProviderStack
from core.template_validator import TemplateValidator


# --------------------------------------------------------------------------
# Doubles
# --------------------------------------------------------------------------


class StubResponse:
    def __init__(self, payload: dict, status: int = 200) -> None:
        self._payload = payload
        self.status_code = status

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code} Client Error", response=self)

    def json(self) -> dict:
        return self._payload


class StubSession:
    """Replays queued outcomes and records every request body."""

    def __init__(self, *outcomes) -> None:
        self.outcomes = list(outcomes)
        self.requests: list[dict] = []

    def post(self, url, *, headers, json, timeout):  # noqa: A002 - requests' name
        self.requests.append({"url": url, "headers": headers, "body": json})
        outcome = self.outcomes.pop(0) if self.outcomes else self.outcomes
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def deepseek_payload(content: str, *, finish_reason: str = "stop") -> dict:
    return {
        "id": "req-1",
        "choices": [
            {"message": {"content": content}, "finish_reason": finish_reason}
        ],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
    }


class StubOllama:
    is_available = True
    model = "qwen-fixture"

    def __init__(self, response="ollama answer", *, fail=False) -> None:
        self.response = response
        self.fail = fail
        self.calls = 0

    def generate(self, prompt, system_prompt=None, temperature=0.2, max_tokens=900):
        self.calls += 1
        if self.fail:
            raise RuntimeError("ollama offline")
        return self.response


class OfflineOllama(StubOllama):
    is_available = False


class RecordingWriter:
    def __init__(self) -> None:
        self.events = []

    def log_llm_usage(self, event):
        self.events.append(event)
        return event.event_id


@pytest.fixture
def routing(tmp_path) -> RoleRoutingConfig:
    return RoleRoutingConfig(ConfigManager(str(tmp_path / "routing.json")))


def stack(session_outcomes, *, ollama=None, routing=None, writer=None, key="k"):
    session = StubSession(*session_outcomes)
    deepseek = DeepSeekChatClient(
        api_key=key, base_url="https://gateway.test/v1", model="stub-model",
        session=session, max_attempts=1,
    )
    return (
        ProviderStack(
            deepseek=deepseek,
            ollama=ollama,
            router=LLMRouter(routing) if routing is not None else None,
            usage_writer=writer,
        ),
        session,
    )


# --------------------------------------------------------------------------
# 1-3. DeepSeek primary; success means Ollama is never called
# --------------------------------------------------------------------------


def test_deepseek_answers_and_ollama_is_never_called(routing):
    ollama = StubOllama()
    provider, session = stack(
        [StubResponse(deepseek_payload("deepseek answer"))],
        ollama=ollama, routing=routing,
    )
    result = provider.route(
        role="template_validator", system_prompt="s", user_prompt="u"
    )
    assert result.text == "deepseek answer"
    assert result.provider == "deepseek"
    assert result.fallback_used is False
    assert ollama.calls == 0
    assert len(session.requests) == 1


def test_deepseek_timeout_falls_back_to_ollama(routing):
    ollama = StubOllama("ollama answer")
    provider, _ = stack(
        [requests.Timeout("read timed out")], ollama=ollama, routing=routing
    )
    result = provider.route(role="template_validator", system_prompt="s", user_prompt="u")
    assert result.text == "ollama answer"
    assert result.provider == "ollama"
    assert result.fallback_from_tier == REASONING
    assert ollama.calls == 1


def test_deepseek_auth_failure_falls_back_to_ollama(routing):
    ollama = StubOllama("ollama answer")
    provider, _ = stack(
        [StubResponse({"error": "unauthorized"}, status=401)],
        ollama=ollama, routing=routing,
    )
    result = provider.route(role="template_validator", system_prompt="s", user_prompt="u")
    assert result.provider == "ollama"
    assert any("401" in error for error in result.errors)


def test_unconfigured_deepseek_falls_back_without_any_http_call(routing, monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    ollama = StubOllama("ollama answer")
    provider, session = stack([], ollama=ollama, routing=routing, key=None)
    result = provider.route(role="template_validator", system_prompt="s", user_prompt="u")
    assert result.provider == "ollama"
    assert session.requests == []
    assert any("not configured" in error for error in result.errors)


def test_truncated_deepseek_output_is_treated_as_failure(routing):
    """A reasoning gateway can spend the budget before emitting content."""
    ollama = StubOllama("ollama answer")
    provider, _ = stack(
        [StubResponse(deepseek_payload('{"partial": ', finish_reason="length"))],
        ollama=ollama, routing=routing,
    )
    result = provider.route(role="template_validator", system_prompt="s", user_prompt="u")
    assert result.provider == "ollama"
    assert any("truncated" in error for error in result.errors)


def test_empty_deepseek_output_falls_back_to_ollama(routing):
    ollama = StubOllama("ollama answer")
    provider, _ = stack(
        [StubResponse(deepseek_payload("   "))], ollama=ollama, routing=routing
    )
    result = provider.route(role="template_validator", system_prompt="s", user_prompt="u")
    assert result.provider == "ollama"


def test_min_max_tokens_floor_prevents_reasoning_starvation():
    session = StubSession(StubResponse(deepseek_payload("ok")))
    client = DeepSeekChatClient(
        api_key="k", base_url="https://gateway.test/v1", model="m",
        session=session, min_max_tokens=1500,
    )
    client.complete(system_prompt="s", user_prompt="u", max_tokens=200)
    assert session.requests[0]["body"]["max_tokens"] == 1500


def test_transient_failure_retries_but_auth_failure_does_not():
    session = StubSession(
        requests.Timeout("boom"), StubResponse(deepseek_payload("second try"))
    )
    client = DeepSeekChatClient(
        api_key="k", base_url="https://gateway.test/v1", model="m",
        session=session, max_attempts=2,
    )
    assert client.complete(system_prompt="s", user_prompt="u") == "second try"
    assert len(session.requests) == 2

    auth_session = StubSession(StubResponse({}, status=401), StubResponse(deepseek_payload("x")))
    auth_client = DeepSeekChatClient(
        api_key="k", base_url="https://gateway.test/v1", model="m",
        session=auth_session, max_attempts=2,
    )
    with pytest.raises(requests.HTTPError):
        auth_client.complete(system_prompt="s", user_prompt="u")
    assert len(auth_session.requests) == 1, "auth failures must not be retried"


# --------------------------------------------------------------------------
# 6-7. Ollama failure -> deterministic fallback; both down -> explicit failure
# --------------------------------------------------------------------------


def test_both_providers_failing_uses_the_callers_deterministic_fallback(routing):
    provider, _ = stack(
        [requests.Timeout("down")], ollama=StubOllama(fail=True), routing=routing
    )
    result = provider.route(
        role="template_validator", system_prompt="s", user_prompt="u",
        algorithmic_fallback=lambda: "deterministic",
    )
    assert result.text == "deterministic"
    assert result.selected_tier == "algorithmic"


def test_both_providers_unavailable_without_fallback_fails_explicitly(routing):
    provider, _ = stack(
        [requests.Timeout("down")], ollama=StubOllama(fail=True), routing=routing
    )
    with pytest.raises(RoutingUnavailableError, match="no model route available"):
        provider.route(role="template_validator", system_prompt="s", user_prompt="u")


# --------------------------------------------------------------------------
# 9. TemplateValidator uses DeepSeek first
# --------------------------------------------------------------------------


def test_template_validator_repairs_via_deepseek_before_ollama(routing):
    ollama = StubOllama("rank(ts_delta(close, 9))")
    provider, session = stack(
        [
            StubResponse(deepseek_payload("Missing comma.")),
            StubResponse(deepseek_payload("rank(ts_delta(close, 5))")),
        ],
        ollama=ollama, routing=routing,
    )
    validator = TemplateValidator(
        operators=[{"name": "ts_delta"}], data_fields=[{"id": "close"}],
        ollama_manager=ollama, provider_stack=provider,
    )
    fixed, _ = validator._fix_with_prompt_engineering(
        "rank(ts_delta(close 5))", "Unexpected character '5'"
    )
    assert fixed == "rank(ts_delta(close, 5))"
    assert ollama.calls == 0, "Ollama must not be called while DeepSeek answers"
    assert len(session.requests) == 2  # diagnosis + fix


def test_template_validator_falls_back_to_ollama_then_deterministic(routing):
    ollama = StubOllama("rank(ts_delta(close, 5))")
    provider, _ = stack(
        [requests.Timeout("down"), requests.Timeout("down")],
        ollama=ollama, routing=routing,
    )
    validator = TemplateValidator(
        operators=[{"name": "ts_delta"}], ollama_manager=ollama, provider_stack=provider
    )
    fixed, _ = validator._fix_with_prompt_engineering(
        "rank(ts_delta(close 5))", "Unexpected character '5'"
    )
    assert fixed == "rank(ts_delta(close, 5))"
    assert ollama.calls == 2  # diagnosis + fix both fell through

    dead, _ = stack([requests.Timeout("down")], ollama=OfflineOllama(), routing=routing)
    offline = TemplateValidator(operators=[], provider_stack=dead)
    template = "rank(ts_delta(close 5))"
    # Every provider is gone: the caller keeps its deterministic path and the
    # template is returned unchanged rather than raising.
    assert offline._fix_with_prompt_engineering(template, "err") == (template, [])


# --------------------------------------------------------------------------
# 11-12. Explainer and Consultant follow the same policy
# --------------------------------------------------------------------------


CONSULTANT_ANSWER = json.dumps(
    {"answer": "Momentum trials were rejected.", "citations": ["trial:T-1"],
     "uncertainty": ["Small sample."]}
)


class StubLedger:
    def extract_failure_patterns(self, **kwargs):
        return []


def consultant_services(tmp_path):
    """A real Memory Bank so the Consultant's deterministic retrieval runs."""
    from memory_bank.ingest_api import MemoryBankWriter
    from memory_bank.query_api import MemoryBankQueryAPI
    from storage.trial_record_storage import TrialRecordStorage

    storage = TrialRecordStorage(tmp_path / "consultant.db")
    writer = MemoryBankWriter(storage)
    writer.log_trial({
        "expression_text": "rank(momentum)",
        "hypothesis_text": "momentum underreaction",
        "region": "USA",
        "final_decision": "rejected",
        "trial_id": "T-1",
    })
    return storage, MemoryBankQueryAPI(storage)


def test_consultant_uses_deepseek_first_then_ollama(routing, tmp_path):
    storage, query = consultant_services(tmp_path)
    provider, session = stack(
        [StubResponse(deepseek_payload(CONSULTANT_ANSWER))],
        ollama=StubOllama(CONSULTANT_ANSWER), routing=routing,
    )
    answer = ConsultantChat(query, StubLedger(), provider_stack=provider).ask(
        "Why did we reject momentum in USA?"
    )
    assert answer.status == "ANSWERED"
    assert answer.provider == "deepseek"
    assert len(session.requests) == 1

    fallback, _ = stack(
        [requests.Timeout("down")],
        ollama=StubOllama(CONSULTANT_ANSWER), routing=routing,
    )
    answer = ConsultantChat(query, StubLedger(), provider_stack=fallback).ask(
        "Why did we reject momentum in USA?"
    )
    assert answer.status == "ANSWERED"
    assert answer.provider == "ollama"
    storage.close()


def test_consultant_reports_unavailable_when_both_providers_fail(routing, tmp_path):
    storage, query = consultant_services(tmp_path)
    provider, _ = stack(
        [requests.Timeout("down")], ollama=StubOllama(fail=True), routing=routing
    )
    answer = ConsultantChat(query, StubLedger(), provider_stack=provider).ask(
        "Why did we reject momentum in USA?"
    )
    assert answer.status == "LLM_UNAVAILABLE"
    storage.close()


# --------------------------------------------------------------------------
# 13. Second Opinion stays DeepSeek + Ollama (documented exception)
# --------------------------------------------------------------------------


def test_second_opinion_keeps_two_distinct_providers(routing):
    verdict = json.dumps({"verdict": "plausible", "confidence": 0.8, "evidence": ["e"]})
    provider, _ = stack([StubResponse(deepseek_payload(verdict))], routing=routing)
    ollama = StubOllama(json.dumps(
        {"verdict": "implausible", "confidence": 0.3, "evidence": ["e"]}
    ))
    result = SecondOpinionEnsemble(deepseek=provider.deepseek, ollama=ollama).review(
        "Reversal exists in small caps."
    )
    assert {opinion.provider for opinion in result.opinions} == {"deepseek", "ollama"}
    assert ollama.calls == 1, "the ensemble must still ask the local model"
    assert result.requires_human_review is True


def test_second_opinion_refuses_a_single_provider_on_both_sides():
    shared = StubOllama()
    with pytest.raises(ValueError, match="two distinct providers"):
        SecondOpinionEnsemble(deepseek=shared, ollama=shared)


# --------------------------------------------------------------------------
# 14. Judge stays deterministic
# --------------------------------------------------------------------------


def test_judge_without_a_model_or_stack_makes_no_llm_call(tmp_path):
    """Judge's deterministic policy must stand alone, with no provider wired."""
    from core.defender import DefenderVerdict
    from memory_bank.ingest_api import MemoryBankWriter
    from memory_bank.query_api import MemoryBankQueryAPI
    from storage.trial_record_storage import TrialRecordStorage

    storage = TrialRecordStorage(str(tmp_path / "memory.db"))
    writer = MemoryBankWriter(storage=storage)
    query = MemoryBankQueryAPI(storage=storage)
    defender = DefenderVerdict(
        target_trial_id="J-1",
        probability_of_real=0.9,
        reasoning="defender numbers",
        hardened_variant=None,
        subcheck_results=(
            {"check_name": "dsr", "probability_of_real": 0.9, "reasoning": "dsr",
             "details": {"dsr": 1.4}},
        ),
        timestamp="2026-01-01T00:00:00+00:00",
    ).to_dict()
    trial_id = writer.log_trial({
        "trial_id": "J-1",
        "expression_text": "rank(close)",
        "defender_verdict": defender,
        "final_decision": "kept",
    })
    judge = JudgeAI(query_api=query, writer=writer)
    assert judge.model is None and judge.provider_stack is None
    result = judge.judge_trial(trial_id, persist=False)
    assert result.model_explanation is None
    assert result.status == "ARBITRATED"
    assert result.final_verdict == "KEEP"
    storage.close()


def test_judge_explanation_follows_the_provider_policy_without_changing_verdict(
    routing, tmp_path
):
    from core.defender import DefenderVerdict
    from memory_bank.ingest_api import MemoryBankWriter
    from memory_bank.query_api import MemoryBankQueryAPI
    from storage.trial_record_storage import TrialRecordStorage

    storage = TrialRecordStorage(str(tmp_path / "judge.db"))
    writer = MemoryBankWriter(storage=storage)
    query = MemoryBankQueryAPI(storage=storage)
    defender = DefenderVerdict(
        target_trial_id="J-2", probability_of_real=0.9, reasoning="defender numbers",
        hardened_variant=None,
        subcheck_results=(
            {"check_name": "dsr", "probability_of_real": 0.9, "reasoning": "dsr",
             "details": {"dsr": 1.4}},
        ),
        timestamp="2026-01-01T00:00:00+00:00",
    ).to_dict()
    trial_id = writer.log_trial({
        "trial_id": "J-2", "expression_text": "rank(close)",
        "defender_verdict": defender, "final_decision": "kept",
    })
    baseline = JudgeAI(query_api=query, writer=writer).judge_trial(
        trial_id, persist=False
    )
    explanation = json.dumps({
        "explanation": "Defender numbers support keeping this candidate.",
        "citations": [f"defender:{trial_id}"],
    })
    # DeepSeek is down, so Ollama supplies the prose. The verdict is unchanged.
    ollama = StubOllama(explanation)
    provider, _ = stack([requests.Timeout("down")], ollama=ollama, routing=routing)
    result = JudgeAI(
        query_api=query, writer=writer, provider_stack=provider
    ).judge_trial(trial_id, persist=False)
    assert ollama.calls == 1
    assert result.final_verdict == baseline.final_verdict
    assert result.model_explanation == "Defender numbers support keeping this candidate."
    storage.close()


# --------------------------------------------------------------------------
# 15-16. No credential leakage; usage logging records provider and fallback
# --------------------------------------------------------------------------


def test_credentials_never_appear_in_results_or_usage_rows(routing):
    secret = "sk-super-secret-value"
    writer = RecordingWriter()
    provider, session = stack(
        [requests.Timeout("down")], ollama=StubOllama("ollama answer"),
        routing=routing, writer=writer, key=secret,
    )
    result = provider.route(role="judge_ai", system_prompt="s", user_prompt="u")
    assert secret not in repr(result)
    assert secret not in repr(writer.events)
    assert secret not in repr(provider.snapshot())
    # The key is only ever in the Authorization header of the request itself.
    assert session.requests[0]["headers"]["Authorization"] == f"Bearer {secret}"


def test_usage_rows_record_provider_status_latency_and_fallback(routing):
    writer = RecordingWriter()
    provider, _ = stack(
        [requests.Timeout("down")], ollama=StubOllama("ollama answer"),
        routing=routing, writer=writer,
    )
    provider.route(
        role="explainer_ai", system_prompt="s", user_prompt="u", trial_id="T-1"
    )
    by_provider = {event.provider: event for event in writer.events}
    assert by_provider["deepseek"].status == "failure"
    assert by_provider["deepseek"].error_type == "Timeout"
    assert by_provider["ollama"].status == "success"
    assert by_provider["ollama"].fallback_from == "deepseek"
    assert by_provider["ollama"].tier == LOCAL
    assert all(event.latency_ms is not None for event in writer.events)
    assert all(event.role == "explainer_ai" for event in writer.events)


def test_successful_deepseek_call_is_logged_once_not_twice(routing):
    """The client owns its own rows; the router must not duplicate them."""
    writer = RecordingWriter()
    provider, _ = stack(
        [StubResponse(deepseek_payload("answer"))],
        ollama=StubOllama(), routing=routing, writer=writer,
    )
    provider.route(role="explainer_ai", system_prompt="s", user_prompt="u")
    deepseek_rows = [e for e in writer.events if e.provider == "deepseek"]
    assert len(deepseek_rows) == 1
    assert deepseek_rows[0].total_tokens == 15


def test_failure_rows_are_excluded_from_cost_aggregation(tmp_path):
    from core.cost_roi import CostROIDataLayer
    from memory_bank.ingest_api import MemoryBankWriter
    from memory_bank.query_api import MemoryBankQueryAPI
    from storage.trial_record_storage import LLMUsageEvent, TrialRecordStorage

    storage = TrialRecordStorage(tmp_path / "memory.db")
    writer = MemoryBankWriter(storage)
    query = MemoryBankQueryAPI(storage)
    common = dict(
        trial_id=None, role="explainer_ai", model="m", tier=REASONING,
        timestamp="2026-08-01T00:00:00+00:00",
    )
    writer.log_llm_usage(LLMUsageEvent(
        event_id="ok", provider="deepseek", prompt_tokens=10, completion_tokens=5,
        total_tokens=15, monetary_cost=0.5, status="success", **common,
    ))
    writer.log_llm_usage(LLMUsageEvent(
        event_id="bad", provider="deepseek", prompt_tokens=None, completion_tokens=None,
        total_tokens=None, monetary_cost=None, status="failure",
        error_type="Timeout", **common,
    ))
    dataset = CostROIDataLayer(query).build()
    assert dataset.total_events == 1
    assert dataset.total_tokens == 15
    assert dataset.events_missing_cost == 0
    # The failure row is still durably stored for provider reliability.
    assert {event.status for event in query.llm_usage()} == {"success", "failure"}
    storage.close()


# --------------------------------------------------------------------------
# 17. No duplicate provider calls on a single logical request
# --------------------------------------------------------------------------


def test_one_logical_request_makes_one_call_per_provider(routing):
    ollama = StubOllama("ollama answer")
    provider, session = stack(
        [requests.Timeout("down")], ollama=ollama, routing=routing
    )
    provider.route(role="judge_ai", system_prompt="s", user_prompt="u")
    assert len(session.requests) == 1
    assert ollama.calls == 1


# --------------------------------------------------------------------------
# 10. Generator still gets a bare expression out of a reasoning model
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("rank(ts_delta(close, 5))", "rank(ts_delta(close, 5))"),
        ("```fast\nrank(ts_delta(close, 5))\n```", "rank(ts_delta(close, 5))"),
        ("Fixed expression: rank(ts_delta(close, 5))", "rank(ts_delta(close, 5))"),
        # Reasoning models like to name the result; the label is not FASTEXPR.
        ("alpha = ts_rank(close, 20)", "ts_rank(close, 20)"),
        # A real multi-statement chain uses semicolons and must survive intact.
        ("a = ts_rank(close, 5); ts_mean(a, 3)", "a = ts_rank(close, 5); ts_mean(a, 3)"),
        ("x == ts_rank(close, 5)", "x == ts_rank(close, 5)"),
        ("Note: this is momentum\nts_rank(close, 20)", "ts_rank(close, 20)"),
        ("", ""),
    ],
)
def test_expression_extraction_handles_chat_style_answers(raw, expected):
    from core.template_validator import extract_expression_from_response

    assert extract_expression_from_response(raw) == expected


def test_generator_extracts_expression_from_a_chatty_reasoning_answer():
    from core.template_generator import TemplateGenerator

    generator = TemplateGenerator.__new__(TemplateGenerator)  # no auth/network
    session = StubSession(
        StubResponse(deepseek_payload(
            "Here is the corrected expression:\n```fast\nts_rank(close, 20)\n```"
        ))
    )
    generator.deepseek_client = DeepSeekChatClient(
        api_key="k", base_url="https://gateway.test/v1", model="m",
        session=session, max_attempts=1,
    )
    assert generator._generate_with_deepseek("momentum", "USA", []) == "ts_rank(close, 20)"


def test_generator_returns_none_when_deepseek_fails_so_ollama_can_run():
    from core.template_generator import TemplateGenerator

    generator = TemplateGenerator.__new__(TemplateGenerator)
    generator.deepseek_client = DeepSeekChatClient(
        api_key="k", base_url="https://gateway.test/v1", model="m",
        session=StubSession(requests.Timeout("down")), max_attempts=1,
    )
    assert generator._generate_with_deepseek("momentum", "USA", []) is None


