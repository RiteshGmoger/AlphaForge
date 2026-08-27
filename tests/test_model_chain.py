"""Focused tests for the ordered cloud-model chain.

Every test is offline: the chain is driven through stub sessions. The chain must
try exactly one model on the healthy path and escalate only on genuine
provider/model failure.
"""

from __future__ import annotations

import json

import pytest
import requests

from core.config.config_manager import ConfigManager
from core.ensemble.second_opinion import SecondOpinionEnsemble
from core.llm_client import DeepSeekChatClient
from core.model_chain import (
    DEFAULT_CHAIN,
    PINNED_MODEL_BY_ROLE,
    PINNED_SINGLE_MODEL_ROLES,
    SECTION,
    ChainedChatClient,
    ChainUnavailableError,
    EndpointBreaker,
    ModelEndpoint,
    build_chain,
    build_endpoints,
    should_escalate,
)
from core.model_routing import REASONING, LLMRouter, RoleRoutingConfig
from core.provider_policy import ProviderStack
from tests.test_provider_policy import (
    StubOllama,
    StubResponse,
    StubSession,
    deepseek_payload,
)


ENV = {
    "DEEPSEEK_BASE_URL": "https://gw-a.test/v1",
    "DEEPSEEK_API_KEY": "key-a",
    "CLAUDE_GATEWAY_BASE_URL": "https://gw-b.test/v1",
    "CLAUDE_GATEWAY_API_KEY": "key-b",
}


def endpoint(model: str, *, name: str = "l", url: str = "https://gw-a.test/v1",
             key: str | None = "key-a", provider: str = "deepseek") -> ModelEndpoint:
    return ModelEndpoint(name=name, provider=provider, model=model, base_url=url, api_key=key)


def chain(*specs, breaker: EndpointBreaker | None = None, writer=None):
    """Build a chain whose links each replay a queued list of outcomes."""
    sessions: dict[str, StubSession] = {}
    endpoints = []
    for model, outcomes in specs:
        endpoints.append(endpoint(model, name=model))
        sessions[model] = StubSession(*outcomes)

    def factory(ep, _shared, usage_writer):
        return DeepSeekChatClient(
            api_key=ep.api_key, base_url=ep.base_url, model=ep.model,
            session=sessions[ep.model], usage_writer=usage_writer, max_attempts=1,
            provider_name=ep.provider,
        )

    client = ChainedChatClient(
        endpoints, breaker=breaker or EndpointBreaker(), usage_writer=writer,
        client_factory=factory,
    )
    return client, sessions


def ask(client, **kw):
    return client.complete(system_prompt="s", user_prompt="u", **kw)


# --------------------------------------------------------------------------
# Configuration resolution
# --------------------------------------------------------------------------


def config(tmp_path) -> ConfigManager:
    return ConfigManager(str(tmp_path / "chain.json"))


def test_default_chain_order_is_the_approved_order(tmp_path):
    endpoints = build_endpoints(config(tmp_path), env=ENV)
    assert [e.model for e in endpoints] == [
        "glm-5.2", "DeepSeek-V4-Pro", "MiniMax-M3", "claude-opus-4-8"
    ]
    assert endpoints[0].name == "primary"


def test_config_and_module_default_chains_agree(tmp_path):
    """A drifting duplicate would silently change routing."""
    configured = [entry["model"] for entry in config(tmp_path).get(SECTION, "chain")]
    assert configured == [entry["model"] for entry in DEFAULT_CHAIN]


def test_credentials_come_from_the_environment_not_config(tmp_path):
    raw = config(tmp_path).get(SECTION, "chain")
    blob = json.dumps(raw)
    assert "key-a" not in blob and "sk-" not in blob
    for entry in raw:
        assert entry["api_key_env"] and entry["base_url_env"]
        assert "api_key" not in entry


def test_optional_link_is_dropped_when_its_gateway_is_unconfigured(tmp_path):
    partial = {k: v for k, v in ENV.items() if not k.startswith("CLAUDE_")}
    models = [e.model for e in build_endpoints(config(tmp_path), env=partial)]
    assert models == ["glm-5.2", "DeepSeek-V4-Pro", "MiniMax-M3"]


def test_no_usable_link_fails_loudly(tmp_path):
    with pytest.raises(ValueError, match="no usable model-chain link"):
        build_endpoints(config(tmp_path), env={})


def test_duplicate_gateway_and_model_is_collapsed(tmp_path):
    manager = config(tmp_path)
    manager.set(SECTION, "chain", [
        {"name": "a", "model": "glm-5.2", "base_url_env": "DEEPSEEK_BASE_URL",
         "api_key_env": "DEEPSEEK_API_KEY"},
        {"name": "b", "model": "glm-5.2", "base_url_env": "DEEPSEEK_BASE_URL",
         "api_key_env": "DEEPSEEK_API_KEY"},
    ])
    # A repeated link adds latency on failure and never adds resilience.
    assert len(build_endpoints(manager, env=ENV)) == 1


def test_config_entry_without_env_var_names_is_rejected(tmp_path):
    manager = config(tmp_path)
    manager.set(SECTION, "chain", [{"name": "x", "model": "m", "api_key": "sk-inline"}])
    with pytest.raises(ValueError, match="base_url_env and api_key_env"):
        build_endpoints(manager, env=ENV)


@pytest.mark.parametrize("bad", [[], "glm", None, [{"name": "x"}]])
def test_malformed_chain_configuration_is_rejected(tmp_path, bad):
    manager = config(tmp_path)
    manager.set(SECTION, "chain", bad)
    with pytest.raises(ValueError):
        build_endpoints(manager, env=ENV)


def test_build_chain_uses_configured_cooldown(tmp_path):
    manager = config(tmp_path)
    manager.set(SECTION, "cooldown_seconds", 42.0)
    assert build_chain(manager, env=ENV).breaker.cooldown_seconds == 42.0


# --------------------------------------------------------------------------
# Healthy path: exactly one model per request
# --------------------------------------------------------------------------


def test_primary_answers_and_no_other_model_is_touched():
    client, sessions = chain(
        ("glm-5.2", [StubResponse(deepseek_payload("primary answer"))]),
        ("DeepSeek-V4-Pro", []),
        ("MiniMax-M3", []),
    )
    assert ask(client) == "primary answer"
    assert len(sessions["glm-5.2"].requests) == 1
    assert sessions["DeepSeek-V4-Pro"].requests == []
    assert sessions["MiniMax-M3"].requests == []
    assert client.model == "glm-5.2"
    assert client.last_escalations == ()


def test_repeated_healthy_calls_never_drift_off_the_primary():
    client, sessions = chain(
        ("glm-5.2", [StubResponse(deepseek_payload("a")),
                     StubResponse(deepseek_payload("b")),
                     StubResponse(deepseek_payload("c"))]),
        ("DeepSeek-V4-Pro", []),
    )
    for _ in range(3):
        ask(client)
    assert len(sessions["glm-5.2"].requests) == 3
    assert sessions["DeepSeek-V4-Pro"].requests == []


# --------------------------------------------------------------------------
# Escalation only on genuine provider/model failure
# --------------------------------------------------------------------------


@pytest.mark.parametrize("failure", [
    requests.Timeout("read timed out"),
    requests.ConnectionError("dns"),
    # Observed live against a flaky gateway.
    requests.exceptions.SSLError("handshake failed"),
    requests.exceptions.ChunkedEncodingError("stream broke"),
    StubResponse({}, status=401),
    StubResponse({}, status=403),
    StubResponse({"error": {"message": "model is not found"}}, status=404),
    StubResponse({}, status=429),
    StubResponse({}, status=500),
    StubResponse({}, status=503),
    StubResponse(deepseek_payload("   ")),
    StubResponse(deepseek_payload('{"partial":', finish_reason="length")),
    StubResponse({"choices": []}),
])
def test_each_provider_fault_escalates_to_the_next_model(failure):
    client, sessions = chain(
        ("glm-5.2", [failure]),
        ("DeepSeek-V4-Pro", [StubResponse(deepseek_payload("second answer"))]),
    )
    assert ask(client) == "second answer"
    assert client.model == "DeepSeek-V4-Pro"
    assert client.last_escalations == ("DeepSeek-V4-Pro",)
    assert len(sessions["DeepSeek-V4-Pro"].requests) == 1


def test_escalation_walks_the_whole_chain_in_order():
    client, sessions = chain(
        ("glm-5.2", [requests.Timeout("down")]),
        ("DeepSeek-V4-Pro", [StubResponse({}, status=500)]),
        ("MiniMax-M3", [StubResponse(deepseek_payload("third answer"))]),
    )
    assert ask(client) == "third answer"
    assert all(len(s.requests) == 1 for s in sessions.values())
    assert client.last_escalations == ("DeepSeek-V4-Pro", "MiniMax-M3")


def test_every_model_failing_raises_so_the_router_reaches_ollama():
    client, _ = chain(
        ("glm-5.2", [requests.Timeout("down")]),
        ("DeepSeek-V4-Pro", [requests.Timeout("down")]),
    )
    with pytest.raises(ChainUnavailableError, match="every configured cloud model failed"):
        ask(client)


def test_unconfigured_link_escalates_without_an_http_call():
    sessions = {"glm-5.2": StubSession(), "DeepSeek-V4-Pro": StubSession(
        StubResponse(deepseek_payload("second")))}

    def factory(ep, _shared, writer):
        return DeepSeekChatClient(
            api_key=ep.api_key, base_url=ep.base_url, model=ep.model,
            session=sessions[ep.model], usage_writer=writer, max_attempts=1,
        )

    client = ChainedChatClient(
        [endpoint("glm-5.2", key=None), endpoint("DeepSeek-V4-Pro")],
        breaker=EndpointBreaker(), client_factory=factory,
    )
    assert ask(client) == "second"
    assert sessions["glm-5.2"].requests == []


# --------------------------------------------------------------------------
# Malformed-but-parseable output must NOT cycle models
# --------------------------------------------------------------------------


def test_content_level_failure_does_not_cycle_models():
    """A wrong-but-complete answer is the caller's problem, not a provider fault."""
    class PickyClient:
        provider, model, usage_writer = "deepseek", "glm-5.2", None

        def complete(self, **kwargs):
            raise KeyError("caller rejected the payload shape")

    calls = {"second": 0}

    class SecondClient:
        provider, model, usage_writer = "deepseek", "DeepSeek-V4-Pro", None

        def complete(self, **kwargs):
            calls["second"] += 1
            return "should not be reached"

    clients = {"glm-5.2": PickyClient(), "DeepSeek-V4-Pro": SecondClient()}
    client = ChainedChatClient(
        [endpoint("glm-5.2"), endpoint("DeepSeek-V4-Pro")],
        breaker=EndpointBreaker(),
        client_factory=lambda ep, _s, _w: clients[ep.model],
    )
    with pytest.raises(KeyError):
        ask(client)
    assert calls["second"] == 0, "a content error must not escalate to another model"


def test_should_escalate_classifies_faults_and_content_separately():
    from core.llm_client import ProviderResponseError

    assert should_escalate(requests.Timeout("t"))
    assert should_escalate(requests.ConnectionError("c"))
    assert should_escalate(ProviderResponseError("empty response"))
    assert should_escalate(RuntimeError("DEEPSEEK_API_KEY is not configured"))
    # Content-level problems: another model does not fix these.
    assert not should_escalate(KeyError("missing field"))
    assert not should_escalate(json.JSONDecodeError("bad", "{", 0))
    assert not should_escalate(TypeError("wrong type"))
    assert not should_escalate(ValueError("caller rejected the payload"))


# --------------------------------------------------------------------------
# Circuit breaker: learn a failure once, do not re-probe every request
# --------------------------------------------------------------------------


def test_a_failed_model_is_skipped_while_cooling_down():
    breaker = EndpointBreaker(cooldown_seconds=600.0)
    client, sessions = chain(
        ("glm-5.2", [StubResponse({}, status=404)]),
        ("DeepSeek-V4-Pro", [StubResponse(deepseek_payload("a")),
                             StubResponse(deepseek_payload("b"))]),
        breaker=breaker,
    )
    assert ask(client) == "a"
    assert ask(client) == "b"
    # The dead model was probed once, not once per request.
    assert len(sessions["glm-5.2"].requests) == 1
    assert len(sessions["DeepSeek-V4-Pro"].requests) == 2


def test_cooldown_expiry_restores_the_primary():
    breaker = EndpointBreaker(cooldown_seconds=1.0)
    breaker.record_failure("k", "boom", now=100.0)
    assert breaker.is_open("k", now=100.5)
    assert not breaker.is_open("k", now=101.5)


def test_success_closes_the_breaker_immediately():
    breaker = EndpointBreaker(cooldown_seconds=600.0)
    breaker.record_failure("k", "boom")
    breaker.record_success("k")
    assert not breaker.is_open("k")


def test_breaker_snapshot_reports_reason_and_remaining_cooldown():
    breaker = EndpointBreaker(cooldown_seconds=300.0)
    breaker.record_failure("https://gw/v1::m", "HTTPError: 404", now=10.0)
    breaker.record_failure("https://gw/v1::m", "HTTPError: 404", now=12.0)
    snap = breaker.snapshot(now=12.0)["https://gw/v1::m"]
    assert snap["failures"] == 2
    assert snap["reason"].startswith("HTTPError")
    assert 0 < snap["cooldown_remaining_s"] <= 300.0


def test_all_links_cooling_down_still_raises_rather_than_hanging():
    breaker = EndpointBreaker(cooldown_seconds=600.0)
    client, sessions = chain(
        ("glm-5.2", [requests.Timeout("x")]),
        ("DeepSeek-V4-Pro", [requests.Timeout("y")]),
        breaker=breaker,
    )
    with pytest.raises(ChainUnavailableError):
        ask(client)
    with pytest.raises(ChainUnavailableError, match="cooling down"):
        ask(client)
    assert len(sessions["glm-5.2"].requests) == 1


# --------------------------------------------------------------------------
# Integration with the existing router and tiers
# --------------------------------------------------------------------------


def test_router_reports_the_chain_link_that_actually_answered(tmp_path):
    client, _ = chain(
        ("glm-5.2", [requests.Timeout("down")]),
        ("DeepSeek-V4-Pro", [StubResponse(deepseek_payload("answer"))]),
    )
    stack = ProviderStack(
        deepseek=client, ollama=StubOllama(),
        router=LLMRouter(RoleRoutingConfig(config(tmp_path))),
    )
    result = stack.route(role="template_validator", system_prompt="s", user_prompt="u")
    assert result.text == "answer"
    assert result.selected_tier == REASONING
    assert result.provider == "deepseek"
    assert result.model == "DeepSeek-V4-Pro", "must not report the primary that failed"
    assert result.fallback_used is False, "model escalation is not a tier fallback"


def test_ollama_is_reached_only_after_every_cloud_model_fails(tmp_path):
    client, _ = chain(
        ("glm-5.2", [requests.Timeout("down")]),
        ("DeepSeek-V4-Pro", [requests.Timeout("down")]),
    )
    ollama = StubOllama("ollama answer")
    stack = ProviderStack(
        deepseek=client, ollama=ollama,
        router=LLMRouter(RoleRoutingConfig(config(tmp_path))),
    )
    result = stack.route(role="template_validator", system_prompt="s", user_prompt="u")
    assert result.provider == "ollama"
    assert result.fallback_from_tier == REASONING
    assert ollama.calls == 1


def test_deterministic_fallback_still_ends_the_policy(tmp_path):
    client, _ = chain(("glm-5.2", [requests.Timeout("down")]))
    stack = ProviderStack(
        deepseek=client, ollama=StubOllama(fail=True),
        router=LLMRouter(RoleRoutingConfig(config(tmp_path))),
    )
    result = stack.route(
        role="template_validator", system_prompt="s", user_prompt="u",
        algorithmic_fallback=lambda: "deterministic",
    )
    assert result.text == "deterministic"
    assert result.selected_tier == "algorithmic"


def test_stack_snapshot_exposes_the_chain_without_credentials(tmp_path):
    client, _ = chain(("glm-5.2", []), ("DeepSeek-V4-Pro", []))
    stack = ProviderStack(
        deepseek=client, ollama=StubOllama(),
        router=LLMRouter(RoleRoutingConfig(config(tmp_path))),
    )
    snap = stack.snapshot()
    assert [c["model"] for c in snap["cloud_chain"]["chain"]] == ["glm-5.2", "DeepSeek-V4-Pro"]
    assert "key-a" not in repr(snap)


def test_late_bound_usage_writer_reaches_every_link():
    client, _ = chain(("glm-5.2", []), ("DeepSeek-V4-Pro", []))
    sentinel = object()
    client.usage_writer = sentinel
    assert all(c.usage_writer is sentinel for c in client._clients.values())


def test_non_deepseek_gateway_is_labelled_honestly_in_usage():
    """A Claude gateway must not be recorded as provider "deepseek"."""
    class Writer:
        def __init__(self): self.events = []
        def log_llm_usage(self, e): self.events.append(e); return e.event_id

    writer = Writer()
    session = StubSession(StubResponse(deepseek_payload("hi")))
    ep = endpoint("claude-opus-4-8", url="https://gw-b.test/v1", key="key-b",
                  provider="anthropic_gateway")
    client = ChainedChatClient(
        [ep], breaker=EndpointBreaker(), usage_writer=writer,
        client_factory=lambda e, _s, w: DeepSeekChatClient(
            api_key=e.api_key, base_url=e.base_url, model=e.model, session=session,
            usage_writer=w, max_attempts=1, provider_name=e.provider),
    )
    ask(client)
    assert writer.events[0].provider == "anthropic_gateway"
    assert writer.events[0].model == "claude-opus-4-8"


# --------------------------------------------------------------------------
# Second Opinion stays pinned to one cloud model
# --------------------------------------------------------------------------


def test_second_opinion_role_is_pinned_to_a_single_model():
    client, sessions = chain(
        ("glm-5.2", []),
        ("DeepSeek-V4-Pro", [StubResponse(deepseek_payload("answer"))]),
        ("MiniMax-M3", []),
    )
    assert PINNED_MODEL_BY_ROLE["second_opinion_ensemble"] == "DeepSeek-V4-Pro"
    assert ask(client, role="second_opinion_ensemble") == "answer"
    assert sessions["glm-5.2"].requests == [], "pinned role must not use the primary"
    assert sessions["MiniMax-M3"].requests == []


def test_second_opinion_does_not_escalate_when_its_pinned_model_fails():
    client, sessions = chain(
        ("glm-5.2", [StubResponse(deepseek_payload("wrong side"))]),
        ("DeepSeek-V4-Pro", [requests.Timeout("down")]),
        ("MiniMax-M3", [StubResponse(deepseek_payload("also wrong"))]),
    )
    with pytest.raises(ChainUnavailableError):
        ask(client, role="second_opinion_ensemble")
    # Independence beats availability here: no other cloud model is substituted.
    assert sessions["glm-5.2"].requests == []
    assert sessions["MiniMax-M3"].requests == []


def test_ensemble_construction_collapses_a_chain_to_its_pinned_link():
    client, _ = chain(("glm-5.2", []), ("DeepSeek-V4-Pro", []), ("MiniMax-M3", []))
    ensemble = SecondOpinionEnsemble(deepseek=client, ollama=StubOllama())
    assert [e.model for e in ensemble.deepseek.endpoints] == ["DeepSeek-V4-Pro"]
    assert PINNED_SINGLE_MODEL_ROLES == frozenset({"second_opinion_ensemble"})


def test_ensemble_still_accepts_a_plain_injected_client():
    plain = DeepSeekChatClient(api_key="k", base_url="https://gw/v1", model="m",
                               session=StubSession(), max_attempts=1)
    ensemble = SecondOpinionEnsemble(deepseek=plain, ollama=StubOllama())
    assert ensemble.deepseek is plain


def test_ensemble_keeps_two_distinct_providers_with_a_chain():
    verdict = json.dumps({"verdict": "plausible", "confidence": 0.8, "evidence": ["e"]})
    client, _ = chain(("glm-5.2", []), ("DeepSeek-V4-Pro", [StubResponse(deepseek_payload(verdict))]))
    ollama = StubOllama(json.dumps(
        {"verdict": "implausible", "confidence": 0.2, "evidence": ["e"]}))
    result = SecondOpinionEnsemble(deepseek=client, ollama=ollama).review("A hypothesis.")
    assert {o.provider for o in result.opinions} == {"deepseek", "ollama"}
    assert ollama.calls == 1
    assert result.requires_human_review is True


def test_single_rejects_a_model_outside_the_chain():
    client, _ = chain(("glm-5.2", []))
    with pytest.raises(KeyError):
        client.single("not-in-chain")


def test_single_view_shares_breaker_state_with_its_parent():
    breaker = EndpointBreaker(cooldown_seconds=600.0)
    client, _ = chain(("glm-5.2", []), ("DeepSeek-V4-Pro", []), breaker=breaker)
    view = client.single("DeepSeek-V4-Pro")
    assert view.breaker is breaker
    breaker.record_failure(view.endpoints[0].key, "boom")
    with pytest.raises(ChainUnavailableError, match="cooling down"):
        ask(view)


# --------------------------------------------------------------------------
# Latency: escalation must not multiply a hung gateway's timeout
# --------------------------------------------------------------------------


def test_request_budget_stops_escalation_before_latency_explodes():
    """Three 60s hangs must not become a three-minute "fast" call."""
    class Hanging:
        provider, usage_writer = "deepseek", None
        timeout = 60.0

        def __init__(self, model):
            self.model = model
            self.seen: list[float] = []

        def complete(self, **kwargs):
            self.seen.append(self.timeout)
            raise requests.Timeout("hang")

    clients = {m: Hanging(m) for m in ("glm-5.2", "DeepSeek-V4-Pro", "MiniMax-M3")}
    client = ChainedChatClient(
        [endpoint(m, name=m) for m in clients],
        breaker=EndpointBreaker(),
        client_factory=lambda ep, _s, _w: clients[ep.model],
        request_budget_seconds=90.0,
    )
    with pytest.raises(ChainUnavailableError):
        ask(client)
    # The first link gets the full per-link timeout; later links are squeezed
    # into whatever remains of the budget.
    assert clients["glm-5.2"].seen == [60.0]
    assert clients["DeepSeek-V4-Pro"].seen and clients["DeepSeek-V4-Pro"].seen[0] <= 60.0


def test_an_untried_gateway_still_gets_a_chance_after_the_budget_is_spent():
    """A whole-gateway outage is exactly when the cross-gateway reserve matters."""
    class Hanging:
        provider, usage_writer = "deepseek", None
        timeout = 60.0

        def __init__(self, model):
            self.model = model
            self.calls = 0

        def complete(self, **kwargs):
            self.calls += 1
            raise requests.Timeout("gateway A is down")

    class Reserve:
        provider, model, usage_writer = "anthropic_gateway", "claude-opus-4-8", None
        timeout = 60.0

        def __init__(self):
            self.calls = 0

        def complete(self, **kwargs):
            self.calls += 1
            return "reserve answer"

    same_gateway = {m: Hanging(m) for m in ("glm-5.2", "DeepSeek-V4-Pro", "MiniMax-M3")}
    reserve = Reserve()
    endpoints = [endpoint(m, name=m) for m in same_gateway]
    endpoints.append(endpoint("claude-opus-4-8", name="claude_reserve",
                              url="https://gw-b.test/v1", key="key-b",
                              provider="anthropic_gateway"))

    def factory(ep, _s, _w):
        return reserve if ep.model == "claude-opus-4-8" else same_gateway[ep.model]

    client = ChainedChatClient(
        endpoints, breaker=EndpointBreaker(),
        client_factory=factory, request_budget_seconds=1.0,
    )
    assert ask(client) == "reserve answer"
    assert reserve.calls == 1
    assert client.model == "claude-opus-4-8"


def test_budget_still_skips_extra_links_on_an_already_tried_gateway():
    class Hanging:
        provider, usage_writer = "deepseek", None
        timeout = 60.0

        def __init__(self, model):
            self.model = model
            self.calls = 0

        def complete(self, **kwargs):
            self.calls += 1
            raise requests.Timeout("hang")

    clients = {m: Hanging(m) for m in ("glm-5.2", "DeepSeek-V4-Pro", "MiniMax-M3")}
    client = ChainedChatClient(
        [endpoint(m, name=m) for m in clients], breaker=EndpointBreaker(),
        client_factory=lambda ep, _s, _w: clients[ep.model],
        request_budget_seconds=1.0,
    )
    with pytest.raises(ChainUnavailableError, match="budget"):
        ask(client)
    assert clients["glm-5.2"].calls == 1
    assert clients["DeepSeek-V4-Pro"].calls == 0, "same gateway, no budget left"


def test_link_timeout_is_restored_after_a_call():
    class Client:
        provider, model, usage_writer = "deepseek", "glm-5.2", None
        timeout = 60.0

        def complete(self, **kwargs):
            return "ok"

    stub = Client()
    client = ChainedChatClient(
        [endpoint("glm-5.2")], breaker=EndpointBreaker(),
        client_factory=lambda ep, _s, _w: stub, request_budget_seconds=30.0,
    )
    assert ask(client) == "ok"
    assert stub.timeout == 60.0, "a squeezed timeout must not leak into later calls"


def test_default_link_timeout_is_shorter_than_the_single_client_default():
    from core.llm_client import DeepSeekChatClient as Single
    from core.model_chain import DEFAULT_LINK_TIMEOUT_SECONDS, _default_client

    built = _default_client(endpoint("glm-5.2"), requests.Session(), None)
    assert built.timeout == DEFAULT_LINK_TIMEOUT_SECONDS
    # Abandoning a dead link quickly is the whole point of having a chain.
    assert built.timeout < Single(api_key="k").timeout
    assert built.max_attempts == 1, "the chain owns escalation, not the link"


# --------------------------------------------------------------------------
# Gateway quirks observed in the real audit
# --------------------------------------------------------------------------


def test_json_mode_response_wrapped_in_a_markdown_fence_is_unwrapped():
    """Observed on the Claude gateway: JSON mode honoured, but fenced."""
    fenced = '```json\n{"verdict": "plausible"}\n```'
    client = DeepSeekChatClient(
        api_key="k", base_url="https://gw/v1", model="m",
        session=StubSession(StubResponse(deepseek_payload(fenced))), max_attempts=1,
    )
    text = client.complete(system_prompt="s", user_prompt="u", json_response=True)
    assert json.loads(text) == {"verdict": "plausible"}


def test_json_mode_response_surrounded_by_prose_is_extracted():
    """Also observed live: the model comments before and after the object."""
    chatty = (
        "This looks like an alpha spec. I'll answer, but with caveats.\n\n"
        '```json\n{"rationale": "ok", "limitations": ["a"]}\n```\n\n'
        "One note: I chose to surface these limitations."
    )
    client = DeepSeekChatClient(
        api_key="k", base_url="https://gw/v1", model="m",
        session=StubSession(StubResponse(deepseek_payload(chatty))), max_attempts=1,
    )
    text = client.complete(system_prompt="s", user_prompt="u", json_response=True)
    assert json.loads(text) == {"rationale": "ok", "limitations": ["a"]}


@pytest.mark.parametrize("raw,expected", [
    ('{"a": 1}', {"a": 1}),
    ('Some prose {"a": 1} and a tail', {"a": 1}),
    ('{"outer": {"inner": 2}} trailing', {"outer": {"inner": 2}}),
    ("```\n[1, 2]\n```", [1, 2]),
])
def test_json_extraction_handles_gateway_wrapping(raw, expected):
    from core.llm_client import _extract_json_object

    assert json.loads(_extract_json_object(raw)) == expected


def test_unparseable_json_mode_text_is_returned_unchanged():
    """The caller's own validation must still report the real problem."""
    from core.llm_client import _extract_json_object

    assert _extract_json_object("I cannot help with that.") == "I cannot help with that."


def test_plain_text_mode_leaves_fences_alone():
    client = DeepSeekChatClient(
        api_key="k", base_url="https://gw/v1", model="m",
        session=StubSession(StubResponse(deepseek_payload("```\nrank(close)\n```"))),
        max_attempts=1,
    )
    text = client.complete(system_prompt="s", user_prompt="u", json_response=False)
    assert text.startswith("```"), "callers own their own plain-text cleanup"


def test_sdk_user_agent_is_sent_so_bot_protection_does_not_reject_the_call():
    """A gateway behind Cloudflare 403s the default python-requests agent."""
    session = StubSession(StubResponse(deepseek_payload("ok")))
    client = DeepSeekChatClient(
        api_key="k", base_url="https://gw/v1", model="m", session=session,
        max_attempts=1,
    )
    client.complete(system_prompt="s", user_prompt="u")
    assert session.requests[0]["headers"]["User-Agent"] == client.default_user_agent


def test_non_json_body_is_a_provider_fault_and_escalates():
    class HtmlResponse(StubResponse):
        def json(self):
            raise ValueError("Expecting value: line 1 column 1 (char 0)")

    client, sessions = chain(
        ("glm-5.2", [HtmlResponse({}, status=200)]),
        ("DeepSeek-V4-Pro", [StubResponse(deepseek_payload("second"))]),
    )
    assert ask(client) == "second"
    assert len(sessions["DeepSeek-V4-Pro"].requests) == 1
