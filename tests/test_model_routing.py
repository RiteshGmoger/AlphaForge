from __future__ import annotations

import json

import pytest

from core.config.config_manager import ConfigManager
from core.explainer import ExplainerAI
from core.model_routing import (
    CONFIRMED_AGENT_ROLES,
    DEFAULT,
    DEFAULT_ROLE_TIERS,
    EXISTING_LLM_CALLER_ROLES,
    LOCAL,
    LOCAL_ONLY_ROLES,
    REASONING,
    LLMRouter,
    RoleRoutingConfig,
)
from memory_bank.ingest_api import MemoryBankWriter
from memory_bank.query_api import MemoryBankQueryAPI
from storage.trial_record_storage import TrialRecordStorage


def config(tmp_path) -> RoleRoutingConfig:
    return RoleRoutingConfig(ConfigManager(str(tmp_path / "routing.json")))


def test_every_confirmed_role_resolves_to_repository_default(tmp_path):
    routing = config(tmp_path)
    assert set(CONFIRMED_AGENT_ROLES) == {
        "critic_ai", "defender_ai", "explainer_ai", "leakage_bias_detector"
    }
    for role in CONFIRMED_AGENT_ROLES:
        assert routing.resolve(role) == DEFAULT_ROLE_TIERS[role]


def test_every_known_role_prefers_deepseek(tmp_path):
    """The stored policy must agree with the DeepSeek-primary contract."""
    routing = config(tmp_path)
    assert not LOCAL_ONLY_ROLES, "a local-only exception needs a documented reason"
    for role in (*CONFIRMED_AGENT_ROLES, *EXISTING_LLM_CALLER_ROLES):
        assert routing.resolve(role) == REASONING
        assert LLMRouter(routing)._order(role, routing.resolve(role))[0] == REASONING


def test_unknown_role_uses_documented_default(tmp_path):
    routing = config(tmp_path)
    assert routing.resolve("future_agent") == REASONING
    result = LLMRouter(routing).route(
        "future_agent", handlers={REASONING: lambda: "reasoning"}
    )
    assert result.selected_tier == REASONING
    assert result.fallback_used is False


def test_deepseek_is_tried_first_and_ollama_is_not_called(tmp_path):
    routing = config(tmp_path)
    calls = []
    result = LLMRouter(routing).route(
        "critic_ai",
        handlers={
            LOCAL: lambda: calls.append(LOCAL) or "local result",
            REASONING: lambda: calls.append(REASONING) or "reasoning result",
        },
    )
    assert result.text == "reasoning result"
    assert result.selected_tier == REASONING
    assert result.provider == "deepseek"
    assert calls == [REASONING]


def test_stale_local_preference_does_not_downgrade_to_ollama(tmp_path):
    """A config that still says LOCAL must not silently skip DeepSeek."""
    routing = config(tmp_path)
    routing.config.set(routing.section, "roles", {"critic_ai": LOCAL})
    calls = []
    result = LLMRouter(routing).route(
        "critic_ai",
        handlers={
            LOCAL: lambda: calls.append(LOCAL) or "local result",
            REASONING: lambda: calls.append(REASONING) or "reasoning result",
        },
    )
    assert result.selected_tier == REASONING
    assert calls == [REASONING]


def test_persisted_local_preference_is_repaired_on_load(tmp_path):
    manager = ConfigManager(str(tmp_path / "routing.json"))
    manager.set("model_routing", "roles", {"critic_ai": LOCAL, "explainer_ai": LOCAL})
    routing = RoleRoutingConfig(manager)
    assert routing.resolve("critic_ai") == REASONING
    assert routing.resolve("explainer_ai") == REASONING


def test_deepseek_failure_falls_back_to_ollama(tmp_path):
    routing = config(tmp_path)
    calls = []

    def unavailable():
        calls.append(REASONING)
        raise TimeoutError("deepseek timeout")

    result = LLMRouter(routing).route(
        "critic_ai",
        handlers={
            REASONING: unavailable,
            LOCAL: lambda: calls.append(LOCAL) or "fallback result",
        },
    )
    assert result.selected_tier == LOCAL
    assert result.provider == "ollama"
    assert result.fallback_used is True
    assert result.fallback_from_tier == REASONING
    assert result.attempted_tiers == (REASONING, LOCAL)
    assert calls == [REASONING, LOCAL]
    assert "deepseek timeout" in result.errors[0]


def test_multiple_roles_and_runtime_config_change_apply_next_call(tmp_path):
    routing = config(tmp_path)
    router = LLMRouter(routing)
    handlers = {LOCAL: lambda: "local", REASONING: lambda: "reasoning"}
    assert router.route("critic_ai", handlers=handlers).selected_tier == REASONING
    assert router.route("explainer_ai", handlers=handlers).selected_tier == REASONING
    routing.set_role_tier("explainer_ai", DEFAULT)
    assert router.route("explainer_ai", handlers=handlers).selected_tier == REASONING


def test_algorithmic_fallback_remains_router_owned(tmp_path):
    routing = config(tmp_path)
    result = LLMRouter(routing).route(
        "explainer_ai",
        handlers={REASONING: lambda: None, LOCAL: lambda: ""},
        algorithmic_fallback=lambda: "algorithmic",
    )
    assert result.selected_tier == "algorithmic"
    assert result.attempted_tiers == (REASONING, LOCAL, "algorithmic")


@pytest.mark.parametrize("tier", ["premium", "", 1, None])
def test_invalid_tier_configuration_fails_clearly(tmp_path, tier):
    routing = config(tmp_path)
    with pytest.raises(ValueError, match="model tier"):
        routing.set_role_tier("explainer_ai", tier)


class LocalExplainer:
    is_available = True
    model = "local-fixture"

    def __init__(self):
        self.calls = 0

    def generate(self, prompt, system_prompt, temperature, max_tokens):
        self.calls += 1
        return json.dumps(
            {
                "rationale": "The stored momentum expression may reflect underreaction.",
                "mechanisms": ["behavioral underreaction"],
                "observed_facts": ["The expression is rank(momentum)."],
                "interpretations": ["Delayed price response is a hypothesis."],
                "limitations": ["This is not causal proof."],
            }
        )


def test_real_explainer_falls_back_to_local_when_deepseek_is_unconfigured(
    tmp_path, monkeypatch
):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    storage = TrialRecordStorage(tmp_path / "memory.db")
    writer = MemoryBankWriter(storage)
    query = MemoryBankQueryAPI(storage)
    trial_id = writer.log_trial(
        {
            "expression_text": "rank(momentum)",
            "hypothesis_text": "behavioral underreaction",
            "final_decision": "kept",
        }
    )
    local = LocalExplainer()
    verdict = ExplainerAI(
        query,
        writer,
        router=LLMRouter(config(tmp_path)),
        local_model=local,
    ).explain(trial_id)
    assert local.calls == 1
    assert verdict.model == "local:local-fixture"
    persisted = query.get_by_id(trial_id)
    assert persisted.explainer_verdict["model"] == "local:local-fixture"
    storage.close()

