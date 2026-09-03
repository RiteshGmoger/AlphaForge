"""The environment-declared model chain: order, accounts, and every refusal it should make.

`ALPHAFORGE_CHAIN` exists so that adding a gateway is three lines in `.env` rather than an edit
to `core/model_chain.py`. That makes the environment a routing surface, and a routing surface
needs the same scrutiny as a config file: what order does it produce, what does it do with two
accounts on one site, and what does it do when a site is half-declared.

The last question is the one these tests spend the most on. A silently skipped link is the worst
failure this mechanism can have — the operator believes four gateways are live, one is, and the
evidence that the other three were never contacted is absent. So every skip must name the
variable that was missing, and none of them may name a key.

Offline by construction: no test here builds a session or makes a call. `build_endpoints` and
`discover_chain` are pure functions of a mapping, and every test passes that mapping explicitly.
"""

from __future__ import annotations

import json
import logging
import os

import pytest

from core.config.config_manager import ConfigManager
from core.model_chain import (
    CHAIN_ENV,
    DEFAULT_CHAIN,
    MAX_ACCOUNTS_PER_GATEWAY,
    EndpointBreaker,
    build_chain,
    build_endpoints,
    chain_env_names,
    discover_chain,
)

#: A key value that must never appear in a log line, a config file or a row dict.
SECRET = "sk-live-do-not-log-me"

#: Four gateways, ordered the way an operator with four separate accounts would order them:
#: the ones they want used first, and the one they want used only when the others are down last.
FOUR_SITES = {
    CHAIN_ENV: "justworker, agentrouter, claude_gateway, deepseek",
    "JUSTWORKER_BASE_URL": "https://api.justwoker.icu/v1",
    "JUSTWORKER_API_KEY": SECRET,
    "JUSTWORKER_MODELS": "claude-opus-5-thinking",
    "AGENTROUTER_BASE_URL": "https://agentrouter.org/v1",
    "AGENTROUTER_API_KEY": SECRET + "-ar",
    "AGENTROUTER_MODELS": "claude-sonnet-4-6",
    "CLAUDE_GATEWAY_BASE_URL": "https://tabitoken.com/v1",
    "CLAUDE_GATEWAY_API_KEY": SECRET + "-tt",
    "CLAUDE_GATEWAY_MODELS": "claude-opus-4-8",
    "DEEPSEEK_BASE_URL": "https://api.hcnsec.cn/v1",
    "DEEPSEEK_API_KEY": SECRET + "-hc",
    "DEEPSEEK_MODELS": "DeepSeek-V4-Pro, glm-5.2, MiniMax-M3",
}


def config(tmp_path) -> ConfigManager:
    """A fresh config, so the pinned default chain is the fallback rather than a stale file."""
    return ConfigManager(str(tmp_path / "chain.json"))


def names(endpoints) -> list[str]:
    return [endpoint.name for endpoint in endpoints]


#: The environment as it looks before `ALPHAFORGE_CHAIN` existed: one gateway, three models,
#: resolved from the configured chain. Used as the parity baseline.
LEGACY_ENV = {
    "DEEPSEEK_BASE_URL": "https://api.hcnsec.cn/v1",
    "DEEPSEEK_API_KEY": SECRET + "-hc",
}


class TestDeclaredOrder:
    """The order in the variable is the order of attempts. Nothing re-sorts it."""

    def test_every_declared_gateway_appears(self, tmp_path):
        endpoints = build_endpoints(config(tmp_path), env=FOUR_SITES)
        assert [endpoint.provider for endpoint in endpoints] == [
            "justworker",
            "agentrouter",
            "claude_gateway",
            "deepseek",
            "deepseek",
            "deepseek",
        ]

    def test_the_site_listed_last_is_reached_last(self, tmp_path):
        """`hcnsec` is the operator's reserve, so every link before it is tried first."""
        endpoints = build_endpoints(config(tmp_path), env=FOUR_SITES)
        hosts = [endpoint.base_url for endpoint in endpoints]
        assert hosts[-3:] == ["https://api.hcnsec.cn/v1"] * 3
        assert "https://api.hcnsec.cn/v1" not in hosts[:-3]

    def test_models_within_a_gateway_keep_their_written_order(self, tmp_path):
        endpoints = build_endpoints(config(tmp_path), env=FOUR_SITES)
        assert [e.model for e in endpoints if e.provider == "deepseek"] == [
            "DeepSeek-V4-Pro",
            "glm-5.2",
            "MiniMax-M3",
        ]

    def test_reordering_the_variable_reorders_the_chain(self, tmp_path):
        reversed_env = dict(FOUR_SITES, **{CHAIN_ENV: "deepseek, claude_gateway, justworker"})
        endpoints = build_endpoints(config(tmp_path), env=reversed_env)
        assert [endpoint.provider for endpoint in endpoints][0] == "deepseek"
        assert [endpoint.provider for endpoint in endpoints][-1] == "justworker"

    def test_a_site_name_is_read_case_insensitively(self, tmp_path):
        mixed = dict(FOUR_SITES, **{CHAIN_ENV: "JustWorker"})
        assert names(build_endpoints(config(tmp_path), env=mixed)) == [
            "JustWorker:claude-opus-5-thinking"
        ]

    def test_a_dash_in_a_site_name_reads_an_underscored_prefix(self, tmp_path):
        env = {
            CHAIN_ENV: "claude-gateway",
            "CLAUDE_GATEWAY_BASE_URL": "https://tabitoken.com/v1",
            "CLAUDE_GATEWAY_API_KEY": SECRET,
            "CLAUDE_GATEWAY_MODELS": "claude-opus-4-8",
        }
        assert len(build_endpoints(config(tmp_path), env=env)) == 1

    def test_semicolons_separate_as_well_as_commas(self, tmp_path):
        env = dict(FOUR_SITES, **{CHAIN_ENV: "justworker; claude_gateway"})
        assert len(build_endpoints(config(tmp_path), env=env)) == 2

    def test_a_singular_models_variable_is_accepted(self, tmp_path):
        """`DEEPSEEK_MODEL` predates this mechanism and generation-one still reads it."""
        env = {
            CHAIN_ENV: "deepseek",
            "DEEPSEEK_BASE_URL": "https://api.hcnsec.cn/v1",
            "DEEPSEEK_API_KEY": SECRET,
            "DEEPSEEK_MODEL": "DeepSeek-V4-Pro",
        }
        assert [e.model for e in build_endpoints(config(tmp_path), env=env)] == [
            "DeepSeek-V4-Pro"
        ]

    def test_the_plural_wins_when_both_are_set(self, tmp_path):
        env = dict(FOUR_SITES, **{CHAIN_ENV: "deepseek", "DEEPSEEK_MODEL": "ignored-single"})
        models = [endpoint.model for endpoint in build_endpoints(config(tmp_path), env=env)]
        assert "ignored-single" not in models
        assert models == ["DeepSeek-V4-Pro", "glm-5.2", "MiniMax-M3"]


#: Two accounts on one gateway: two balances, two rate limits, one URL and one model name.
TWO_ACCOUNTS = {
    CHAIN_ENV: "justworker",
    "JUSTWORKER_BASE_URL": "https://api.justwoker.icu/v1",
    "JUSTWORKER_API_KEY": SECRET + "-one",
    "JUSTWORKER_API_KEY_2": SECRET + "-two",
    "JUSTWORKER_MODELS": "claude-opus-5-thinking",
}


class TestSeparateAccounts:
    """Two keys are two accounts. Collapsing them is the defect this guards."""

    def test_both_accounts_become_links(self, tmp_path):
        endpoints = build_endpoints(config(tmp_path), env=TWO_ACCOUNTS)
        assert len(endpoints) == 2
        assert [endpoint.api_key for endpoint in endpoints] == [
            SECRET + "-one",
            SECRET + "-two",
        ]

    def test_the_second_account_is_not_dropped_as_a_duplicate(self, tmp_path):
        """Same URL, same model: only `credential_tag` distinguishes them."""
        endpoints = build_endpoints(config(tmp_path), env=TWO_ACCOUNTS)
        assert len({endpoint.key for endpoint in endpoints}) == 2
        assert endpoints[0].base_url == endpoints[1].base_url
        assert endpoints[0].model == endpoints[1].model

    def test_one_accounts_outage_does_not_park_the_other(self, tmp_path):
        """The reason the discriminator has to be in `key`: the breaker is keyed on it."""
        first, second = build_endpoints(config(tmp_path), env=TWO_ACCOUNTS)
        breaker = EndpointBreaker(300.0)
        breaker.record_failure(first.key, "429 rate limited")
        assert breaker.is_open(first.key) is True
        assert breaker.is_open(second.key) is False

    def test_each_account_gets_its_own_client(self, tmp_path):
        """`ChainedChatClient` keys its clients on `key` too, so a collapse would halve them."""
        built: list[str] = []

        def factory(endpoint, session, usage_writer):
            built.append(endpoint.key)
            return object()

        chain = build_chain(config(tmp_path), env=TWO_ACCOUNTS, client_factory=factory)
        assert len(built) == len(set(built)) == 2
        assert len(chain._clients) == 2

    def test_accounts_are_the_outer_loop_and_models_the_inner(self, tmp_path):
        """This account's models, then the next account's — so an exhausted account costs
        one refusal rather than one per model."""
        env = dict(TWO_ACCOUNTS, JUSTWORKER_MODELS="model-a, model-b")
        endpoints = build_endpoints(config(tmp_path), env=env)
        assert [(e.model, e.credential_tag) for e in endpoints] == [
            ("model-a", ""),
            ("model-b", ""),
            ("model-a", "JUSTWORKER_API_KEY_2"),
            ("model-b", "JUSTWORKER_API_KEY_2"),
        ]

    def test_a_single_account_key_is_byte_identical_to_the_historic_form(self, tmp_path):
        """No `#tag` when there is one account, so no existing breaker state is invalidated."""
        env = {key: value for key, value in TWO_ACCOUNTS.items() if key != "JUSTWORKER_API_KEY_2"}
        (only,) = build_endpoints(config(tmp_path), env=env)
        assert only.key == "https://api.justwoker.icu/v1::claude-opus-5-thinking"
        assert only.credential_tag == ""

    def test_the_name_distinguishes_the_accounts_for_a_human(self, tmp_path):
        assert names(build_endpoints(config(tmp_path), env=TWO_ACCOUNTS)) == [
            "justworker:claude-opus-5-thinking",
            "justworker:claude-opus-5-thinking#JUSTWORKER_API_KEY_2",
        ]

    def test_the_last_searched_account_slot_is_read(self, tmp_path):
        env = dict(TWO_ACCOUNTS)
        env[f"JUSTWORKER_API_KEY_{MAX_ACCOUNTS_PER_GATEWAY}"] = SECRET + "-last"
        keys = [endpoint.api_key for endpoint in build_endpoints(config(tmp_path), env=env)]
        assert SECRET + "-last" in keys

    def test_a_slot_past_the_search_is_not_read(self, tmp_path):
        """A typo in `_API_KEY_47` must fail as an unused variable, not extend the scan."""
        env = dict(TWO_ACCOUNTS)
        env[f"JUSTWORKER_API_KEY_{MAX_ACCOUNTS_PER_GATEWAY + 1}"] = SECRET + "-typo"
        keys = [endpoint.api_key for endpoint in build_endpoints(config(tmp_path), env=env)]
        assert SECRET + "-typo" not in keys

    def test_a_blank_account_slot_is_skipped(self, tmp_path):
        env = dict(TWO_ACCOUNTS, JUSTWORKER_API_KEY_2="   ")
        assert len(build_endpoints(config(tmp_path), env=env)) == 1


class TestHalfDeclaredGateways:
    """A skipped link must say which variable was missing. Silence here is the worst failure
    this mechanism can have: the operator believes four gateways are live and one is."""

    @pytest.mark.parametrize(
        "dropped, expected",
        [
            ("JUSTWORKER_BASE_URL", "JUSTWORKER_BASE_URL"),
            ("JUSTWORKER_API_KEY", "JUSTWORKER_API_KEY"),
            ("JUSTWORKER_MODELS", "JUSTWORKER_MODELS"),
        ],
    )
    def test_the_missing_variable_is_named(self, caplog, dropped, expected):
        env = {key: value for key, value in TWO_ACCOUNTS.items() if key != dropped}
        env.pop("JUSTWORKER_API_KEY_2", None)
        with caplog.at_level(logging.INFO, logger="core.model_chain"):
            assert discover_chain(env) == ()
        assert expected in caplog.text
        assert "justworker" in caplog.text

    def test_the_skip_is_at_least_info_not_debug(self, caplog):
        env = {key: value for key, value in FOUR_SITES.items() if key != "AGENTROUTER_MODELS"}
        with caplog.at_level(logging.INFO, logger="core.model_chain"):
            discover_chain(env)
        skips = [r for r in caplog.records if "not configured" in r.getMessage()]
        assert skips and all(record.levelno >= logging.INFO for record in skips)

    def test_a_half_declared_gateway_does_not_remove_the_others(self, tmp_path):
        env = {key: value for key, value in FOUR_SITES.items() if key != "AGENTROUTER_API_KEY"}
        providers = {e.provider for e in build_endpoints(config(tmp_path), env=env)}
        assert providers == {"justworker", "claude_gateway", "deepseek"}

    def test_a_model_is_never_invented(self, tmp_path):
        """A guessed identifier would send a real request to a real account for a model that
        does not exist, and be billed for the attempt."""
        env = {key: value for key, value in TWO_ACCOUNTS.items() if key != "JUSTWORKER_MODELS"}
        assert discover_chain(env) == ()
        with pytest.raises(ValueError):
            build_endpoints(config(tmp_path), env={CHAIN_ENV: "justworker", **env})

    def test_an_empty_link_name_is_skipped_with_a_warning(self, caplog):
        with caplog.at_level(logging.INFO, logger="core.model_chain"):
            assert discover_chain({CHAIN_ENV: "-"}) == ()
        assert "empty link" in caplog.text

    def test_separators_alone_declare_nothing_and_say_nothing(self, caplog):
        """No declaration is not a misconfiguration, so it must not produce a diagnostic."""
        with caplog.at_level(logging.DEBUG, logger="core.model_chain"):
            assert discover_chain({CHAIN_ENV: " , ,"}) == ()
        assert caplog.records == []

    def test_a_chain_that_resolves_nothing_says_it_is_falling_back(self, caplog):
        with caplog.at_level(logging.INFO, logger="core.model_chain"):
            assert discover_chain({CHAIN_ENV: "justworker, agentrouter"}) == ()
        assert "falling back to the configured chain" in caplog.text

    def test_the_fallback_is_the_configured_chain_unchanged(self, tmp_path):
        """The behaviour that existed before this mechanism, byte for byte."""
        before = build_endpoints(config(tmp_path), env=LEGACY_ENV)
        after = build_endpoints(
            config(tmp_path), env={CHAIN_ENV: "justworker", **LEGACY_ENV}
        )
        assert before == after
        assert names(before) == ["primary", "secondary", "tertiary"]

    def test_one_resolved_link_is_enough_to_take_precedence(self, tmp_path):
        """An operator who declared their gateways said which ones and in what order; a
        configured default quietly overriding that would be a routing decision nobody made."""
        env = dict(LEGACY_ENV, **{CHAIN_ENV: "deepseek", "DEEPSEEK_MODELS": "glm-5.2"})
        endpoints = build_endpoints(config(tmp_path), env=env)
        assert names(endpoints) == ["deepseek:glm-5.2"]

    def test_precedence_holds_even_when_the_configured_chain_would_resolve_more(self, tmp_path):
        env = dict(LEGACY_ENV, **{CHAIN_ENV: "deepseek", "DEEPSEEK_MODELS": "glm-5.2"})
        assert len(build_endpoints(config(tmp_path), env=env)) < len(
            build_endpoints(config(tmp_path), env=LEGACY_ENV)
        )

    def test_an_unset_chain_leaves_the_default_chain_in_charge(self, tmp_path):
        endpoints = build_endpoints(config(tmp_path), env=LEGACY_ENV)
        assert [endpoint.model for endpoint in endpoints] == [
            entry["model"] for entry in DEFAULT_CHAIN if entry["provider"] == "deepseek"
        ]

    def test_the_same_gateway_declared_twice_collapses(self, tmp_path):
        """Repeating a name adds latency, never resilience — the same key, the same account."""
        env = dict(TWO_ACCOUNTS, **{CHAIN_ENV: "justworker, justworker"})
        assert len(build_endpoints(config(tmp_path), env=env)) == 2


class TestNoCredentialEscapes:
    """I7. The keys are real money on four separate accounts; nothing here may carry one."""

    def test_a_discovered_row_names_the_variable_and_never_holds_the_value(self):
        rows = discover_chain(FOUR_SITES)
        assert rows
        for row in rows:
            assert SECRET not in json.dumps(row)
            assert row["api_key_env"].endswith("_API_KEY") or "_API_KEY_" in row["api_key_env"]

    def test_no_log_line_contains_a_key(self, caplog, tmp_path):
        partial = {key: value for key, value in FOUR_SITES.items() if key != "AGENTROUTER_MODELS"}
        with caplog.at_level(logging.DEBUG, logger="core.model_chain"):
            build_endpoints(config(tmp_path), env=partial)
        assert caplog.text
        assert SECRET not in caplog.text

    def test_credential_tag_is_a_variable_name_not_a_secret(self, tmp_path):
        endpoints = build_endpoints(config(tmp_path), env=TWO_ACCOUNTS)
        tags = [endpoint.credential_tag for endpoint in endpoints]
        assert tags == ["", "JUSTWORKER_API_KEY_2"]
        assert all(SECRET not in tag for tag in tags)

    def test_the_breaker_identity_contains_no_credential(self, tmp_path):
        for endpoint in build_endpoints(config(tmp_path), env=TWO_ACCOUNTS):
            assert SECRET not in endpoint.key

    def test_describe_stays_credential_free(self, tmp_path):
        for endpoint in build_endpoints(config(tmp_path), env=FOUR_SITES):
            described = endpoint.describe()
            assert SECRET not in json.dumps(described)
            assert described["configured"] is True

    def test_the_config_file_never_gains_a_key(self, tmp_path):
        path = tmp_path / "chain.json"
        manager = ConfigManager(str(path))
        build_endpoints(manager, env=FOUR_SITES)
        manager.save()
        assert SECRET not in path.read_text(encoding="utf-8")

    def test_chain_env_names_returns_names_only(self):
        found = chain_env_names(FOUR_SITES)
        assert CHAIN_ENV in found
        assert "JUSTWORKER_API_KEY" in found
        assert f"JUSTWORKER_API_KEY_{MAX_ACCOUNTS_PER_GATEWAY}" in found
        assert all(SECRET not in name for name in found)

    def test_chain_env_names_covers_every_variable_the_resolver_reads(self):
        """The guardrail that strips live keys asks this function what to strip, so a variable
        the resolver reads and this omits is a hole in the guardrail."""
        found = set(chain_env_names(FOUR_SITES))
        assert set(FOUR_SITES) <= found

    def test_chain_env_names_is_empty_of_links_when_nothing_is_declared(self):
        assert chain_env_names({}) == (CHAIN_ENV,)


class TestProviderLabel:
    """`core.runtime.providers.link_description` maps `provider` onto B8's `gateway` column, so
    this label is what an operator reads in the RUNTIME panel and in the key-pool rows."""

    def test_the_provider_defaults_to_the_site_name(self, tmp_path):
        endpoints = build_endpoints(config(tmp_path), env=TWO_ACCOUNTS)
        assert {endpoint.provider for endpoint in endpoints} == {"justworker"}

    def test_the_provider_can_be_overridden(self, tmp_path):
        env = dict(TWO_ACCOUNTS, JUSTWORKER_PROVIDER="anthropic_gateway")
        endpoints = build_endpoints(config(tmp_path), env=env)
        assert {endpoint.provider for endpoint in endpoints} == {"anthropic_gateway"}

    def test_each_site_keeps_its_own_label(self, tmp_path):
        labels = {e.provider for e in build_endpoints(config(tmp_path), env=FOUR_SITES)}
        assert labels == {"justworker", "agentrouter", "claude_gateway", "deepseek"}

    def test_a_per_site_timeout_is_carried_through(self, tmp_path):
        env = dict(TWO_ACCOUNTS, JUSTWORKER_TIMEOUT="12.5")
        assert {e.timeout for e in build_endpoints(config(tmp_path), env=env)} == {12.5}

    def test_no_timeout_leaves_the_link_default_in_charge(self, tmp_path):
        assert {e.timeout for e in build_endpoints(config(tmp_path), env=TWO_ACCOUNTS)} == {None}

    def test_a_junk_timeout_is_named_and_dropped(self, caplog, tmp_path):
        """Not silently ignored: an operator who set it deserves to be told it did nothing."""
        env = dict(TWO_ACCOUNTS, JUSTWORKER_TIMEOUT="soon")
        with caplog.at_level(logging.INFO, logger="core.model_chain"):
            endpoints = build_endpoints(config(tmp_path), env=env)
        assert {endpoint.timeout for endpoint in endpoints} == {None}
        assert "JUSTWORKER_TIMEOUT" in caplog.text

    def test_a_non_positive_timeout_is_refused(self, caplog, tmp_path):
        env = dict(TWO_ACCOUNTS, JUSTWORKER_TIMEOUT="0")
        with caplog.at_level(logging.INFO, logger="core.model_chain"):
            endpoints = build_endpoints(config(tmp_path), env=env)
        assert {endpoint.timeout for endpoint in endpoints} == {None}
        assert "must be positive" in caplog.text


    def test_a_declared_link_says_where_it_came_from(self, tmp_path):
        for endpoint in build_endpoints(config(tmp_path), env=FOUR_SITES):
            assert endpoint.note == f"declared by {CHAIN_ENV}"

    def test_a_trailing_slash_is_normalised_away(self, tmp_path):
        env = dict(TWO_ACCOUNTS, JUSTWORKER_BASE_URL="https://api.justwoker.icu/v1/")
        for endpoint in build_endpoints(config(tmp_path), env=env):
            assert endpoint.base_url == "https://api.justwoker.icu/v1"


class TestTheSuiteCannotReachAPaidGateway:
    """The rootdir `conftest.py` guard. Every gateway declared here is billed per call, and a
    declared chain in the developer's own shell is exactly what a test that "unconfigures" a
    link would fall through to. The fixture is autouse, so these tests observe its effect."""

    def test_the_declaration_is_not_visible_to_a_test(self):
        assert CHAIN_ENV not in os.environ

    def test_no_declared_credential_is_visible_to_a_test(self):
        assert discover_chain() == ()
        assert [name for name in chain_env_names(os.environ) if name in os.environ] == []

    def test_a_default_argument_reads_the_stripped_environment(self):
        """`discover_chain()` with no argument is the production call path; it must see the
        same empty environment the explicit-mapping tests construct."""
        assert discover_chain(None) == discover_chain({})

    def test_the_guard_leaves_unrelated_variables_alone(self):
        """A link named `path` would take `PATH` with it if the guard stripped by prefix."""
        assert os.environ.get("PATH")









