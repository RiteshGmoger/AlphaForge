"""Provider health classification: what each failure means, at whose layer, and nothing more.

The audit this module enforces began with a live smoke test whose report was wrong in the most
expensive direction. Four gateways, seventeen links, and a summary that read as *five broken
models* on one gateway and *five more* on another. Neither claim was true. One gateway had
answered `401 unauthorized client detected` before any model ran; the other had answered
`402 Budget pool quota has been exhausted`, which is a balance and not a model. A third answered
`200` for a model nobody had asked for. Two answered `200` with an empty body.

Every test below is one of those confusions, made impossible:

* a client rejection (`401`/`403`) is `AUTH_REJECTED` at the **account**, and never a statement
  about the models behind it;
* a drained balance (`402`) is `QUOTA_EXHAUSTED`, records **one** row for a five-model gateway,
  and stops that account for the rest of the walk — because there is no reading of `402` under
  which the second model on the same balance succeeds;
* a `503` that names a missing model is `MODEL_UNAVAILABLE` and cools **no** credential, while a
  bare `503` is `SERVER_ERROR` and does;
* a parseable-but-wrong answer still escalates nothing, exactly as before;
* an empty or truncated body is never `SUCCESS`;
* nothing printed anywhere — a breaker key, a snapshot, an error list, a probe line — contains a
  key, a URL or a host.

A new file rather than rows in `tests/test_model_chain.py` or `tests/test_runtime_surfaces.py`:
the B8 gate's `test_tree` step permits *added* files under `tests/` and fails a modification to
anything that is not one of B8's own test modules, because B8 must not be made to pass by editing
tests elsewhere.

Offline. Every link is a scripted double; nothing here opens a socket.
"""

from __future__ import annotations

import inspect
import io
from contextlib import redirect_stderr, redirect_stdout

import pytest
import requests

from core.b8_store import COOLDOWN_REASONS
from core.llm_client import ProviderResponseError
from core.model_chain import (
    ACCOUNT_SCOPE_OUTCOMES,
    IN_WALK_ACCOUNT_STOP,
    ChainedChatClient,
    ChainUnavailableError,
    EndpointBreaker,
    LinkOutcome,
    ModelEndpoint,
    account_key,
    classify_failure,
    should_escalate,
    status_of,
)
from core.runtime import __main__ as cli
from core.runtime import provider_probe
from core.runtime.providers import (
    COOLDOWN_FOR_STATUS,
    cooldown_reason_for,
    retry_after_seconds,
)
from core.security import credential_pool
from core.judges.severity import ThresholdSource
from core.security.contracts import CooldownReason

#: A value shaped like a live key. It is configured on every endpoint below and must not appear
#: in anything this code prints, stores or raises.
SECRET = "sk-live-classification-must-never-print-this-value"

#: The body the Claude gateway actually returned with its `503`. One model declined, not an outage.
NO_CHANNEL = '{"error":{"message":"No available channel for model claude-opus-4-8"}}'

#: AgentRouter's own two refusals, verbatim, because the words are what misled the first report.
QUOTA_BODY = '{"error":{"message":"Budget pool quota has been exhausted"}}'
UNAUTHORIZED_BODY = '{"error":{"message":"unauthorized client detected"}}'


class _Response:
    """The two attributes `status_of` and `_names_a_missing_model` read, and no more."""

    def __init__(self, status: int, body: str = "", headers: dict[str, str] | None = None) -> None:
        self.status_code = status
        self.text = body
        self.headers = dict(headers or {})


def _refused(status: int, body: str = "", **headers: str) -> requests.HTTPError:
    """A gateway refusal as `requests` delivers it: a status on a response, hung off the error."""
    return requests.HTTPError(
        f"{status} Client Error: refused for url: https://gw.test/v1/chat/completions",
        response=_Response(status, body, headers),
    )


def _endpoint(
    gateway: str, model: str, *, base_url: str, tag: str = "", key: str | None = None
) -> ModelEndpoint:
    """One configured link. ``key=""`` means *unconfigured* and is honoured as written."""
    return ModelEndpoint(
        name=f"{gateway}:{model}" + (f"#{tag}" if tag else ""),
        provider=gateway,
        model=model,
        base_url=base_url,
        api_key=key if key is not None else f"{SECRET}-{tag or 'primary'}",
        credential_tag=tag,
    )


class _Link:
    """One scripted link. Counts its calls, so "exactly one request" is a checkable claim."""

    def __init__(self, endpoint: ModelEndpoint, script: dict) -> None:
        self.endpoint = endpoint
        self.model = endpoint.model
        self.provider = endpoint.provider
        self.timeout = 60.0
        self.usage_writer = None
        self.calls = 0
        self.last_served_model = ""
        self._script = script

    def complete(self, **_options: object) -> str:
        self.calls += 1
        answer = self._script.get(self.endpoint.key, self._script.get(self.endpoint.model))
        if answer is None:
            answer = self._script.get("*", "OK")
        if isinstance(answer, BaseException):
            raise answer
        if isinstance(answer, tuple):
            text, self.last_served_model = answer
            return text
        self.last_served_model = self.endpoint.model
        return str(answer)


class _Factory:
    """`client_factory` for both `ChainedChatClient` and `probe_chain`, with the links kept."""

    def __init__(self, script: dict) -> None:
        self.script = script
        self.links: dict[str, _Link] = {}

    def __call__(self, endpoint: ModelEndpoint, _session: object, _writer: object = None) -> _Link:
        link = _Link(endpoint, self.script)
        self.links[endpoint.key] = link
        return link

    def calls_on(self, gateway: str) -> int:
        return sum(
            link.calls for link in self.links.values() if link.endpoint.provider == gateway
        )


def _chain(endpoints, script, *, breaker: EndpointBreaker | None = None):
    """A chain over scripted links with its **own** breaker — never the process-wide one."""
    factory = _Factory(script)
    client = ChainedChatClient(
        endpoints,
        breaker=breaker if breaker is not None else EndpointBreaker(300.0),
        client_factory=factory,
        request_budget_seconds=1000.0,
    )
    return client, factory


def _ask(client: ChainedChatClient) -> str:
    return client.complete(system_prompt="s", user_prompt="u", json_response=False)


AGENTROUTER = "https://agentrouter.test/v1"
JUSTWORKER = "https://justworker.test/v1"
FIVE_MODELS = ("gpt-5.6-sol", "claude-opus-5", "claude-opus-4-8", "deepseek-v4-flash", "glm-5.3")


# ---------------------------------------------------------------------------
# The table: one status, one meaning.
# ---------------------------------------------------------------------------


class TestWhatEachStatusMeans:
    @pytest.mark.parametrize(
        ("status", "expected"),
        [
            (401, LinkOutcome.AUTH_REJECTED),
            (402, LinkOutcome.QUOTA_EXHAUSTED),
            (403, LinkOutcome.AUTH_REJECTED),
            (404, LinkOutcome.MODEL_UNAVAILABLE),
            (408, LinkOutcome.NETWORK_TIMEOUT),
            (409, LinkOutcome.UNCLASSIFIED),
            (429, LinkOutcome.RATE_LIMITED),
            (500, LinkOutcome.SERVER_ERROR),
            (502, LinkOutcome.SERVER_ERROR),
            (503, LinkOutcome.SERVER_ERROR),
        ],
    )
    def test_each_status_gets_exactly_one_name(self, status, expected):
        assert classify_failure(_refused(status)) is expected

    def test_a_401_is_a_client_rejection_and_not_a_model_verdict(self):
        """Requirements 4 and 6, at the smallest possible scale.

        The gateway refused the client before any model ran, so the one thing the answer must not
        be is `MODEL_UNAVAILABLE`. This is the assertion that stops "401 on five models" from
        being written down as five broken models.
        """
        outcome = classify_failure(_refused(401, UNAUTHORIZED_BODY))
        assert outcome is LinkOutcome.AUTH_REJECTED
        assert outcome is not LinkOutcome.MODEL_UNAVAILABLE

    def test_a_402_is_a_balance_and_says_so(self):
        assert classify_failure(_refused(402, QUOTA_BODY)) is LinkOutcome.QUOTA_EXHAUSTED

    def test_a_503_that_names_a_missing_model_is_about_the_model(self):
        """The Claude gateway's real `503`. An outage and a declined model need different answers:
        one is the gateway's fault and cools the credential, the other cools nothing."""
        assert classify_failure(_refused(503, NO_CHANNEL)) is LinkOutcome.MODEL_UNAVAILABLE
        assert classify_failure(_refused(503, "upstream is down")) is LinkOutcome.SERVER_ERROR

    @pytest.mark.parametrize(
        "body",
        ["model_not_found", "MODEL_NOT_SUPPORTED", "unknown model xyz", "no such model"],
    )
    def test_the_marker_scan_is_case_insensitive(self, body):
        assert classify_failure(_refused(500, body)) is LinkOutcome.MODEL_UNAVAILABLE

    def test_a_body_only_json_response_is_still_scanned(self):
        """Some clients hand back a response with no `.text`. The marker still has to be found,
        or a declined model cools a healthy key."""

        class _JsonOnly:
            status_code = 503
            text = None

            @staticmethod
            def json() -> dict:
                return {"error": {"code": "model_not_found"}}

        failure = requests.HTTPError("503", response=_JsonOnly())
        assert classify_failure(failure) is LinkOutcome.MODEL_UNAVAILABLE

    def test_an_unreadable_body_says_nothing_rather_than_raising(self):
        class _Hostile:
            status_code = 500
            text = None

            @staticmethod
            def json() -> dict:
                raise ValueError("not json")

        assert classify_failure(requests.HTTPError("500", response=_Hostile())) is (
            LinkOutcome.SERVER_ERROR
        )


class TestWhatIsNotAProviderFault:
    """`None` is a verdict too, and it is the one that keeps a bad answer from cycling the chain."""

    @pytest.mark.parametrize("status", [400, 405, 411, 413, 415, 422, 451])
    def test_a_status_with_no_name_escalates_but_charges_nothing(self, status):
        """These escalated before this vocabulary existed, because `requests.HTTPError` is a
        `RequestException`, and they escalate now — unchanged. What matters is the second half: a
        status nobody has reasoned about must not rest a credential, and `UNCLASSIFIED` is the
        name that carries exactly that much information."""
        failure = _refused(status)
        assert classify_failure(failure) is LinkOutcome.UNCLASSIFIED
        assert should_escalate(failure) is True
        assert cooldown_reason_for(failure) is None

    @pytest.mark.parametrize(
        "failure",
        [
            ValueError("the caller's own validator refused this answer"),
            KeyError("expected field"),
            AssertionError("a gate said no"),
            TypeError("wrong shape"),
        ],
    )
    def test_a_content_problem_is_never_a_provider_fault(self, failure):
        assert classify_failure(failure) is None

    def test_status_of_finds_nothing_where_there_is_nothing(self):
        assert status_of(ValueError("no response here")) is None
        assert status_of(_refused(429)) == 429

    def test_classify_never_answers_success(self):
        """`SUCCESS` is a caller's observation of a reply, not something inferable from an error."""
        candidates = [
            _refused(code) for code in (400, 401, 402, 403, 404, 408, 409, 429, 500, 503)
        ] + [
            requests.Timeout("slow"),
            requests.ConnectionError("refused"),
            requests.RequestException("odd"),
            ProviderResponseError("empty"),
            RuntimeError("unconfigured"),
            ValueError("content"),
        ]
        assert all(classify_failure(item) is not LinkOutcome.SUCCESS for item in candidates)


class TestTransportAndBodyFaults:
    @pytest.mark.parametrize(
        "failure",
        [
            requests.Timeout("read timed out"),
            requests.ConnectTimeout("connect timed out"),
            requests.ReadTimeout("read timed out"),
            requests.ConnectionError("connection reset"),
            TimeoutError("builtin"),
            ConnectionError("builtin"),
            ConnectionResetError("builtin reset"),
        ],
    )
    def test_a_transport_fault_is_a_timeout_whatever_library_raised_it(self, failure):
        assert classify_failure(failure) is LinkOutcome.NETWORK_TIMEOUT

    def test_an_odd_request_exception_is_unclassified_rather_than_guessed(self):
        assert classify_failure(requests.RequestException("something new")) is (
            LinkOutcome.UNCLASSIFIED
        )

    @pytest.mark.parametrize(
        "message",
        [
            "model gateway returned an empty response",
            "model gateway truncated the response before it finished (finish_reason=length)",
            "model gateway returned a non-JSON body",
            "model gateway returned an invalid chat response",
        ],
    )
    def test_an_incomplete_body_escalates_and_is_never_success(self, message):
        """Requirement 5, at the layer that observed it. Two gateways answered `200` with an empty
        completion during the live check; a report that counted those as working models would have
        recommended them."""
        failure = ProviderResponseError(message)
        assert classify_failure(failure) is LinkOutcome.MODEL_UNAVAILABLE
        assert should_escalate(failure) is True

    def test_an_unconfigured_link_is_a_configuration_fact(self):
        """`DeepSeekChatClient` raises `RuntimeError` when its key is absent. That is not a
        provider verdict, so it names no account and cools no credential."""
        failure = RuntimeError("DeepSeek gateway is unavailable: DEEPSEEK_API_KEY is not configured")
        assert classify_failure(failure) is LinkOutcome.UNCLASSIFIED
        assert cooldown_reason_for(failure) is None


# ---------------------------------------------------------------------------
# Scope: whose fault was it — the account's or the model's.
# ---------------------------------------------------------------------------


class TestScopeIsPartOfTheClassification:
    def test_the_account_scoped_set_is_exactly_the_three_credential_failures(self):
        assert ACCOUNT_SCOPE_OUTCOMES == frozenset(
            {
                LinkOutcome.AUTH_REJECTED,
                LinkOutcome.QUOTA_EXHAUSTED,
                LinkOutcome.RATE_LIMITED,
            }
        )

    @pytest.mark.parametrize(
        "outcome",
        [
            LinkOutcome.MODEL_UNAVAILABLE,
            LinkOutcome.SERVER_ERROR,
            LinkOutcome.NETWORK_TIMEOUT,
            LinkOutcome.UNCLASSIFIED,
        ],
    )
    def test_a_model_or_transport_fault_is_never_charged_to_the_account(self, outcome):
        assert outcome not in ACCOUNT_SCOPE_OUTCOMES

    def test_only_a_drained_balance_stops_the_account_mid_walk(self):
        """`401`/`403` deliberately stay out: gateways scope entitlement per model, so the next
        model on the same account has earned exactly one attempt. A balance cannot be per-model."""
        assert IN_WALK_ACCOUNT_STOP == frozenset({LinkOutcome.QUOTA_EXHAUSTED})
        assert LinkOutcome.AUTH_REJECTED not in IN_WALK_ACCOUNT_STOP
        assert LinkOutcome.RATE_LIMITED not in IN_WALK_ACCOUNT_STOP

    def test_one_account_key_covers_every_model_it_serves(self):
        first = _endpoint("agentrouter", "glm-5.3", base_url=AGENTROUTER)
        second = _endpoint("agentrouter", "claude-opus-5", base_url=AGENTROUTER)
        assert account_key(first) == account_key(second)
        assert first.key != second.key

    def test_two_accounts_on_one_gateway_are_two_keys(self):
        """Without this the second account is rested by the first account's `402`, and the failover
        the second key exists for never happens."""
        primary = _endpoint("agentrouter", "glm-5.3", base_url=AGENTROUTER)
        second = _endpoint(
            "agentrouter", "glm-5.3", base_url=AGENTROUTER, tag="AGENTROUTER_API_KEY_2"
        )
        assert account_key(primary) != account_key(second)
        assert "primary" in account_key(primary)

    def test_an_account_key_carries_a_variable_name_and_never_a_credential(self):
        tagged = _endpoint(
            "agentrouter", "glm-5.3", base_url=AGENTROUTER, tag="AGENTROUTER_API_KEY_2"
        )
        key = account_key(tagged)
        assert key.startswith("account:")
        assert "AGENTROUTER_API_KEY_2" in key
        assert SECRET not in key

    def test_an_account_key_cannot_collide_with_a_model_key(self):
        endpoint = _endpoint("agentrouter", "glm-5.3", base_url=AGENTROUTER)
        assert account_key(endpoint) != endpoint.key
        assert "::" in endpoint.key and "::" not in account_key(endpoint)


class TestTheBreakerWritesOneRowPerFact:
    def test_a_quota_failure_on_five_models_is_one_row(self):
        """Requirement 3, exactly. Five rows read as five broken models, and the next request would
        then skip five models for a reason none of them caused."""
        breaker = EndpointBreaker(300.0)
        for model in FIVE_MODELS:
            endpoint = _endpoint("agentrouter", model, base_url=AGENTROUTER)
            breaker.record_outcome(endpoint, LinkOutcome.QUOTA_EXHAUSTED, "402 quota")
        snapshot = breaker.snapshot()
        assert len(snapshot) == 1
        [key] = snapshot
        assert key.startswith("account:")
        assert snapshot[key]["outcome"] == "QUOTA_EXHAUSTED"
        assert snapshot[key]["failures"] == 5

    def test_no_model_row_is_opened_by_an_account_failure(self):
        """Requirement 2's second half: the provider is put into cooldown, and not one of its
        models is disabled."""
        breaker = EndpointBreaker(300.0)
        endpoints = [
            _endpoint("agentrouter", model, base_url=AGENTROUTER) for model in FIVE_MODELS
        ]
        breaker.record_outcome(endpoints[0], LinkOutcome.QUOTA_EXHAUSTED, "402 quota")
        assert all(not breaker.is_open(endpoint.key) for endpoint in endpoints)
        assert breaker.resting_accounts() == frozenset({account_key(endpoints[0])})

    def test_a_model_failure_opens_the_model_and_leaves_the_account_alone(self):
        breaker = EndpointBreaker(300.0)
        endpoint = _endpoint("claude_gateway", "claude-opus-4-8", base_url=JUSTWORKER)
        breaker.record_outcome(endpoint, LinkOutcome.MODEL_UNAVAILABLE, "503 no channel")
        assert breaker.is_open(endpoint.key)
        assert breaker.resting_accounts() == frozenset()

    def test_one_account_resting_does_not_rest_the_other(self):
        breaker = EndpointBreaker(300.0)
        first = _endpoint("agentrouter", "glm-5.3", base_url=AGENTROUTER)
        second = _endpoint(
            "agentrouter", "glm-5.3", base_url=AGENTROUTER, tag="AGENTROUTER_API_KEY_2"
        )
        breaker.record_outcome(first, LinkOutcome.QUOTA_EXHAUSTED, "402")
        assert breaker.resting_accounts() == frozenset({account_key(first)})
        assert account_key(second) not in breaker.resting_accounts()

    def test_an_answer_clears_the_model_and_the_account(self):
        """A reply is proof the credential works, so a stale account row must not outlive it."""
        breaker = EndpointBreaker(300.0)
        endpoint = _endpoint("agentrouter", "glm-5.3", base_url=AGENTROUTER)
        breaker.record_outcome(endpoint, LinkOutcome.RATE_LIMITED, "429")
        breaker.record_outcome(endpoint, LinkOutcome.MODEL_UNAVAILABLE, "404")
        assert breaker.is_open(endpoint.key) and breaker.resting_accounts()
        breaker.record_recovery(endpoint)
        assert not breaker.is_open(endpoint.key)
        assert breaker.resting_accounts() == frozenset()

    def test_an_account_row_expires_on_its_own_clock(self):
        breaker = EndpointBreaker(60.0)
        endpoint = _endpoint("agentrouter", "glm-5.3", base_url=AGENTROUTER)
        breaker.record_outcome(endpoint, LinkOutcome.QUOTA_EXHAUSTED, "402", now=1_000.0)
        assert breaker.resting_accounts(now=1_059.0)
        assert breaker.resting_accounts(now=1_060.0) == frozenset()
        assert breaker.snapshot() == {}, "an expired row is pruned, not merely ignored"

    def test_nothing_the_breaker_holds_or_prints_contains_a_credential(self):
        """Requirement 9. The reason is truncated provider text and the key is an address plus a
        variable name, so this is the assertion that keeps both honest."""
        breaker = EndpointBreaker(300.0)
        endpoint = _endpoint(
            "agentrouter", "glm-5.3", base_url=AGENTROUTER, tag="AGENTROUTER_API_KEY_2"
        )
        written = breaker.record_outcome(endpoint, LinkOutcome.AUTH_REJECTED, "401 unauthorized")
        assert SECRET not in written
        assert SECRET not in str(breaker.snapshot())
        assert SECRET not in breaker.reason_for(written)
        assert breaker.reason_for("no such key") == ""


# ---------------------------------------------------------------------------
# The walk: what a whole gateway going down costs, and what still runs after it.
# ---------------------------------------------------------------------------


def _agentrouter_then_justworker(*, tag: str = "") -> tuple[ModelEndpoint, ...]:
    """The user's real chain shape: a five-model gateway first, a one-model gateway behind it."""
    return tuple(
        _endpoint("agentrouter", model, base_url=AGENTROUTER, tag=tag) for model in FIVE_MODELS
    ) + (_endpoint("justworker", "claude-opus-5-thinking", base_url=JUSTWORKER),)


class TestATemporaryQuotaOutageFailsOverInsteadOfCollapsing:
    """Requirements 2, 3 and 13, driven through the chain rather than asserted about a table."""

    def test_one_402_costs_one_request_and_the_next_gateway_answers(self):
        endpoints = _agentrouter_then_justworker()
        script = {model: _refused(402, QUOTA_BODY) for model in FIVE_MODELS}
        script["claude-opus-5-thinking"] = "OK"
        client, factory = _chain(endpoints, script)

        assert _ask(client) == "OK"
        assert factory.calls_on("agentrouter") == 1, "four models were asked a question already answered"
        assert factory.calls_on("justworker") == 1
        assert client.last_endpoint.provider == "justworker"

    def test_the_five_skipped_models_are_reported_as_skipped_not_as_failures(self):
        endpoints = tuple(
            _endpoint("agentrouter", model, base_url=AGENTROUTER) for model in FIVE_MODELS
        )
        client, factory = _chain(
            endpoints, {model: _refused(402, QUOTA_BODY) for model in FIVE_MODELS}
        )
        with pytest.raises(ChainUnavailableError) as raised:
            _ask(client)
        message = str(raised.value)
        assert message.count("QUOTA_EXHAUSTED") == 1
        assert message.count("skipped (account out of quota this request)") == 4
        assert factory.calls_on("agentrouter") == 1

    def test_the_outage_leaves_one_row_and_it_is_the_account(self):
        breaker = EndpointBreaker(300.0)
        endpoints = _agentrouter_then_justworker()
        script = {model: _refused(402, QUOTA_BODY) for model in FIVE_MODELS}
        script["claude-opus-5-thinking"] = "OK"
        client, _ = _chain(endpoints, script, breaker=breaker)
        _ask(client)
        assert list(breaker.snapshot()) == [account_key(endpoints[0])]

    def test_the_second_account_on_the_same_gateway_is_still_tried(self):
        """The failover a second key exists for. The first account's balance is spent; the second
        one's is not, and nothing about the first says otherwise."""
        first = tuple(
            _endpoint("agentrouter", model, base_url=AGENTROUTER) for model in FIVE_MODELS
        )
        second = tuple(
            _endpoint(
                "agentrouter", model, base_url=AGENTROUTER, tag="AGENTROUTER_API_KEY_2"
            )
            for model in FIVE_MODELS
        )
        script = {endpoint.key: _refused(402, QUOTA_BODY) for endpoint in first}
        script[second[0].key] = "answered on the second key"
        client, factory = _chain(first + second, script)
        assert _ask(client) == "answered on the second key"
        assert factory.calls_on("agentrouter") == 2
        assert client.last_endpoint.credential_tag == "AGENTROUTER_API_KEY_2"

    def test_the_next_request_skips_the_drained_account_without_asking(self):
        """Requirement 2's "temporary": the account rests, the chain keeps working, and nothing
        was permanently disabled — the row expires on the breaker's own clock."""
        breaker = EndpointBreaker(300.0)
        endpoints = _agentrouter_then_justworker()
        script = {model: _refused(402, QUOTA_BODY) for model in FIVE_MODELS}
        script["claude-opus-5-thinking"] = "OK"
        client, factory = _chain(endpoints, script, breaker=breaker)
        _ask(client)
        before = factory.calls_on("agentrouter")
        assert _ask(client) == "OK"
        assert factory.calls_on("agentrouter") == before, "a resting account was asked again"
        assert factory.calls_on("justworker") == 2


class TestA401DoesNotCondemnTheModelsBehindIt:
    """Requirements 4 and 6, driven through the walk.

    The live smoke test that started this audit reported `401` on five AgentRouter models and the
    obvious reading was five dead models. The gateway had refused the client. These tests are the
    two halves of not making that mistake: within one request every model still gets its attempt,
    and the row that *is* written names the account.
    """

    def test_every_model_on_the_account_still_gets_its_own_attempt(self):
        endpoints = tuple(
            _endpoint("agentrouter", model, base_url=AGENTROUTER) for model in FIVE_MODELS
        )
        script = {model: _refused(401, UNAUTHORIZED_BODY) for model in FIVE_MODELS}
        script[FIVE_MODELS[-1]] = "the last one was entitled after all"
        client, factory = _chain(endpoints, script)
        assert _ask(client) == "the last one was entitled after all"
        assert factory.calls_on("agentrouter") == 5

    def test_a_401_opens_no_model_row(self):
        breaker = EndpointBreaker(300.0)
        endpoints = tuple(
            _endpoint("agentrouter", model, base_url=AGENTROUTER) for model in FIVE_MODELS
        )
        client, _ = _chain(
            endpoints, {model: _refused(401, UNAUTHORIZED_BODY) for model in FIVE_MODELS}, breaker=breaker
        )
        with pytest.raises(ChainUnavailableError):
            _ask(client)
        assert all(not breaker.is_open(endpoint.key) for endpoint in endpoints)
        assert list(breaker.snapshot()) == [account_key(endpoints[0])]

    def test_the_errors_name_the_class_so_a_reader_cannot_misread_them(self):
        endpoints = tuple(
            _endpoint("agentrouter", model, base_url=AGENTROUTER) for model in FIVE_MODELS
        )
        client, _ = _chain(
            endpoints, {model: _refused(401, UNAUTHORIZED_BODY) for model in FIVE_MODELS}
        )
        with pytest.raises(ChainUnavailableError) as raised:
            _ask(client)
        assert str(raised.value).count("AUTH_REJECTED") == 5
        assert "MODEL_UNAVAILABLE" not in str(raised.value)

    def test_the_account_rests_from_the_next_request_and_the_chain_continues(self):
        breaker = EndpointBreaker(300.0)
        endpoints = _agentrouter_then_justworker()
        script = {model: _refused(401, UNAUTHORIZED_BODY) for model in FIVE_MODELS}
        script["claude-opus-5-thinking"] = "OK"
        client, factory = _chain(endpoints, script, breaker=breaker)
        assert _ask(client) == "OK"
        assert factory.calls_on("agentrouter") == 5
        assert _ask(client) == "OK"
        assert factory.calls_on("agentrouter") == 5, "a rejected account was asked a sixth time"


class TestRateLimitsAndServerFaultsKeepTheirOwnShapes:
    def test_a_429_rests_the_account_and_is_never_retried_in_place(self):
        """Requirement 8's other side: rotation is the answer to a rate limit, a second attempt on
        the same key is not. One call, one row, next gateway."""
        breaker = EndpointBreaker(300.0)
        endpoints = _agentrouter_then_justworker()
        script = {model: _refused(429, "slow down") for model in FIVE_MODELS}
        script["claude-opus-5-thinking"] = "OK"
        client, factory = _chain(endpoints, script, breaker=breaker)
        assert _ask(client) == "OK"
        assert factory.links[endpoints[0].key].calls == 1
        assert list(breaker.snapshot()) == [account_key(endpoints[0])]
        assert breaker.snapshot()[account_key(endpoints[0])]["outcome"] == "RATE_LIMITED"

    def test_a_declined_model_rests_that_model_and_no_credential(self):
        breaker = EndpointBreaker(300.0)
        endpoints = (
            _endpoint("claude_gateway", "claude-opus-4-8", base_url=JUSTWORKER),
            _endpoint("claude_gateway", "claude-opus-5", base_url=JUSTWORKER),
        )
        client, factory = _chain(
            endpoints,
            {"claude-opus-4-8": _refused(503, NO_CHANNEL), "claude-opus-5": "OK"},
            breaker=breaker,
        )
        assert _ask(client) == "OK"
        assert breaker.is_open(endpoints[0].key)
        assert breaker.resting_accounts() == frozenset(), "a routing decision rested a credential"
        assert factory.calls_on("claude_gateway") == 2

    def test_a_real_outage_does_rest_the_model_with_a_server_error(self):
        breaker = EndpointBreaker(300.0)
        endpoints = _agentrouter_then_justworker()
        script = {model: _refused(500, "internal error") for model in FIVE_MODELS}
        script["claude-opus-5-thinking"] = "OK"
        client, _ = _chain(endpoints, script, breaker=breaker)
        assert _ask(client) == "OK"
        snapshot = breaker.snapshot()
        assert len(snapshot) == 5 and all(not key.startswith("account:") for key in snapshot)
        assert {row["outcome"] for row in snapshot.values()} == {"SERVER_ERROR"}

    def test_a_timeout_rests_the_model_it_hung_on(self):
        breaker = EndpointBreaker(300.0)
        endpoints = _agentrouter_then_justworker()
        script = {model: requests.ReadTimeout("read timed out") for model in FIVE_MODELS}
        script["claude-opus-5-thinking"] = "OK"
        client, _ = _chain(endpoints, script, breaker=breaker)
        assert _ask(client) == "OK"
        assert {row["outcome"] for row in breaker.snapshot().values()} == {"NETWORK_TIMEOUT"}

    def test_an_empty_completion_escalates_and_is_not_recorded_as_an_answer(self):
        breaker = EndpointBreaker(300.0)
        endpoints = _agentrouter_then_justworker()
        script = {
            model: ProviderResponseError("model gateway returned an empty response")
            for model in FIVE_MODELS
        }
        script["claude-opus-5-thinking"] = "OK"
        client, _ = _chain(endpoints, script, breaker=breaker)
        assert _ask(client) == "OK"
        assert {row["outcome"] for row in breaker.snapshot().values()} == {"MODEL_UNAVAILABLE"}
        assert client.last_endpoint.provider == "justworker"

    def test_a_content_refusal_stops_the_walk_and_reaches_the_caller(self):
        """Unchanged behaviour, asserted here because the classification rewrite passes through it:
        a caller's own `ValueError` must not make the chain try five more models."""
        endpoints = _agentrouter_then_justworker()
        script = {FIVE_MODELS[0]: ValueError("this answer is wrong, not missing")}
        client, factory = _chain(endpoints, script)
        with pytest.raises(ValueError, match="this answer is wrong"):
            _ask(client)
        assert factory.calls_on("agentrouter") == 1
        assert factory.calls_on("justworker") == 0









class TestTheCooldownVocabularyIsClosedAndConsistent:
    """The 402 row exists in three places and all three have to agree.

    This class is here because the first attempt at HTTP402 did not: the enum learned the word and
    the schema did not, and `core/security/contracts.py` refused to import at all. A drift guard
    that fires is the correct behaviour; a test that would have caught it before a human did is
    the missing half.
    """

    def test_a_drained_balance_has_its_own_reason(self):
        """`cooldown_reason_for` takes the *failure*, not a status: it asks
        `model_chain.classify_failure` rather than holding a second opinion about the same
        exception, so "should this key rest" cannot answer differently from "should we escalate"."""
        assert cooldown_reason_for(_refused(402, QUOTA_BODY)) is CooldownReason.HTTP402
        assert cooldown_reason_for(_refused(401, UNAUTHORIZED_BODY)) is CooldownReason.HTTP401
        assert cooldown_reason_for(_refused(403, "abusive use")) is CooldownReason.HTTP403
        assert cooldown_reason_for(_refused(429, "slow down")) is CooldownReason.HTTP429

    def test_only_the_four_account_statuses_cool_a_credential(self):
        assert set(COOLDOWN_FOR_STATUS) == {401, 402, 403, 429}
        assert cooldown_reason_for(_refused(503, NO_CHANNEL)) is None, "a routing decision"
        assert cooldown_reason_for(_refused(404, "no such model")) is None
        assert cooldown_reason_for(_refused(400, "bad request")) is None, "unnamed, so unclassified"
        assert cooldown_reason_for(ValueError("the model's answer was wrong")) is None
        assert cooldown_reason_for(_refused(500, "internal")) is CooldownReason.HTTP5XX
        assert cooldown_reason_for(requests.ReadTimeout("hung")) is CooldownReason.TIMEOUT

    def test_the_enum_and_the_schema_vocabulary_are_the_same_list_in_the_same_order(self):
        """`core/security/contracts.py` raises `ScopeMalformed` at *import* when these differ, and
        it compares tuples — so membership is not enough, the order is part of the contract."""
        assert tuple(reason.value for reason in CooldownReason) == COOLDOWN_REASONS
        assert "HTTP402" in COOLDOWN_REASONS

    def test_a_drained_balance_cools_and_does_not_disable(self):
        """Requirement 2 in one assertion. `disables` is the permanent verdict; a balance is not."""
        assert credential_pool.disables(CooldownReason.HTTP402) is False
        assert credential_pool.seconds_for(CooldownReason.HTTP402) > 0.0
        assert credential_pool.seconds_for(CooldownReason.HTTP402) == pytest.approx(300.0)

    def test_no_transient_reason_disables_a_key(self):
        transient = (
            CooldownReason.HTTP402,
            CooldownReason.HTTP429,
            CooldownReason.HTTP5XX,
            CooldownReason.TIMEOUT,
        )
        assert [credential_pool.disables(reason) for reason in transient] == [False] * 4

    def test_every_reason_carries_a_measured_duration_and_a_stated_why(self):
        """The table is `(seconds, source, rationale)` and B8's own security suite already requires
        a non-negative duration, a `POLICY` source when it is zero, and a rationale long enough to
        be an argument. `HTTP402` is a new row and gets the same bar, not a pass for being new."""
        for reason in CooldownReason:
            seconds, source, rationale = credential_pool.COOLDOWN_SECONDS[reason.value]
            assert seconds >= 0.0, reason.value
            assert len(rationale) > 40, reason.value
            assert (source is ThresholdSource.POLICY) == (seconds == 0.0), reason.value

    def test_the_gateways_own_retry_after_is_honoured_when_it_is_a_number(self):
        assert retry_after_seconds(_refused(429, "", **{"Retry-After": "45"})) == pytest.approx(45.0)

    def test_an_unusable_retry_after_yields_no_number_rather_than_a_guess(self):
        assert retry_after_seconds(_refused(429, "", **{"Retry-After": "soon"})) is None
        assert retry_after_seconds(_refused(429, "", **{"Retry-After": "-30"})) is None
        assert retry_after_seconds(_refused(429)) is None
        assert retry_after_seconds(requests.ReadTimeout("no response, no header")) is None

    def test_a_live_database_that_predates_a_new_reason_is_reported_not_assumed(self, tmp_path):
        """SQLite cannot widen a `CHECK` and every B8 table is `CREATE TABLE IF NOT EXISTS`, so a
        database made before `HTTP402` existed keeps the narrower constraint. A fresh one is clean;
        the method exists so an operator with an old one is told which words it would refuse."""
        from core.b8_store import B8Store

        store = B8Store(tmp_path / "b8.sqlite3")
        try:
            assert store.stale_cooldown_vocabulary() == ()
        finally:
            store.close()


class TestTheProbeMeasuresRatherThanGuesses:
    """Requirement 5, which is the whole reason `provider_probe` exists.

    `--show-providers` reads a file. `--check-providers` asks a question. The distinction these
    tests defend is that the second one reports only what came back: a reply is an answer, an
    empty 200 is not, a substituted model is named, and a link nobody asked is `NOT_MEASURED`
    rather than either verdict.
    """

    def test_a_real_reply_is_the_only_thing_called_answered(self):
        endpoint = _endpoint("justworker", "claude-opus-5-thinking", base_url=JUSTWORKER)
        probe = provider_probe.probe_link(
            endpoint, client_factory=_Factory({"*": "OK"}), clock=iter([1.0, 1.5]).__next__
        )
        assert probe.answered is True
        assert probe.outcome == "SUCCESS"
        assert probe.status == 200
        assert probe.reply_chars == 2
        assert probe.elapsed_seconds == pytest.approx(0.5)
        assert probe.substituted is False

    def test_an_empty_200_is_not_an_answer(self):
        """Observed live on `glm-4.5-air` and `step-3.7-flash`: status 200, nothing in the body.
        The client raises `ProviderResponseError`, and the probe reports that rather than a reply
        of zero characters — which a summary would otherwise count as a working model."""
        endpoint = _endpoint("hcnsec", "glm-4.5-air", base_url="https://hcnsec.test/v1")
        script = {"*": ProviderResponseError("model gateway returned an empty response")}
        probe = provider_probe.probe_link(endpoint, client_factory=_Factory(script))
        assert probe.answered is False
        assert probe.outcome == "MODEL_UNAVAILABLE"
        assert probe.reply_chars == 0

    def test_a_substituted_model_is_named_instead_of_being_reported_as_the_one_requested(self):
        """The live JustWorker result: `200` for `claude-opus-5-thinking`, served by
        `claude-opus-5`. A report that echoed the request would have recorded the wrong model as
        confirmed working — the one failure mode requirement 5 is aimed at."""
        endpoint = _endpoint("justworker", "claude-opus-5-thinking", base_url=JUSTWORKER)
        script = {"*": ("OK", "claude-opus-5")}
        probe = provider_probe.probe_link(endpoint, client_factory=_Factory(script))
        assert probe.answered is True
        assert probe.substituted is True
        assert probe.served_model == "claude-opus-5"
        assert "served=claude-opus-5" in probe.line()
        summary = provider_probe.probe_summary([probe])
        assert summary["answered"] == 1
        assert summary["substituted"] == (
            "justworker/claude-opus-5-thinking served claude-opus-5",
        )

    def test_an_unconfigured_link_is_not_measured_and_costs_no_request(self):
        endpoint = _endpoint("agentrouter", "glm-5.3", base_url=AGENTROUTER, key="")
        factory = _Factory({"*": "OK"})
        probe = provider_probe.probe_link(endpoint, client_factory=factory)
        assert probe.outcome == provider_probe.NOT_MEASURED
        assert probe.answered is False
        assert factory.links == {}, "a link with no credential was still asked"
        assert "no credential configured" in probe.detail

    def test_a_402_stops_that_account_and_the_rest_are_reported_as_unasked(self):
        """Requirement 3, in the diagnostic. Five models on one drained balance produce one
        measurement and four `NOT_MEASURED` rows — not five failures."""
        endpoints = tuple(
            _endpoint("agentrouter", model, base_url=AGENTROUTER) for model in FIVE_MODELS
        )
        factory = _Factory({model: _refused(402, QUOTA_BODY) for model in FIVE_MODELS})
        probes = provider_probe.probe_chain(endpoints, client_factory=factory, session=object())
        assert probes[0].outcome == "QUOTA_EXHAUSTED"
        assert [probe.outcome for probe in probes[1:]] == [provider_probe.NOT_MEASURED] * 4
        assert factory.calls_on("agentrouter") == 1
        summary = provider_probe.probe_summary(probes)
        assert summary["answered"] == 0
        assert summary["by_outcome"] == {"NOT_MEASURED": 4, "QUOTA_EXHAUSTED": 1}
        assert summary["accounts_rejected"] == ("agentrouter[primary]",)
        assert all("about the account and not about this model" in p.detail for p in probes[1:])

    def test_a_drained_account_does_not_stop_the_next_gateway(self):
        """Requirement 13, measured rather than assumed: a quota outage at the first gateway must
        leave the second one probed, exactly as the chain would walk it."""
        endpoints = _agentrouter_then_justworker()
        script = {model: _refused(402, QUOTA_BODY) for model in FIVE_MODELS}
        script["claude-opus-5-thinking"] = "OK"
        factory = _Factory(script)
        probes = provider_probe.probe_chain(endpoints, client_factory=factory, session=object())
        assert probes[-1].gateway == "justworker" and probes[-1].answered is True
        assert factory.calls_on("justworker") == 1

    def test_a_401_leaves_every_model_on_the_account_measured(self):
        """The other half of requirement 4: entitlement is scoped per model on real gateways, so
        a client rejection must not skip the remaining models the way a drained balance does."""
        endpoints = tuple(
            _endpoint("agentrouter", model, base_url=AGENTROUTER) for model in FIVE_MODELS
        )
        factory = _Factory({model: _refused(401, UNAUTHORIZED_BODY) for model in FIVE_MODELS})
        probes = provider_probe.probe_chain(endpoints, client_factory=factory, session=object())
        assert [probe.outcome for probe in probes] == ["AUTH_REJECTED"] * 5
        assert factory.calls_on("agentrouter") == 5
        assert provider_probe.NOT_MEASURED not in {probe.outcome for probe in probes}

    def test_the_summary_counts_answers_and_never_claims_working(self):
        endpoints = _agentrouter_then_justworker()
        script = {model: _refused(401, UNAUTHORIZED_BODY) for model in FIVE_MODELS}
        script["claude-opus-5-thinking"] = ("OK", "claude-opus-5")
        probes = provider_probe.probe_chain(
            endpoints, client_factory=_Factory(script), session=object()
        )
        summary = provider_probe.probe_summary(probes)
        assert summary == {
            "links": 6,
            "answered": 1,
            "by_outcome": {"AUTH_REJECTED": 5, "SUCCESS": 1},
            "substituted": ("justworker/claude-opus-5-thinking served claude-opus-5",),
            "accounts_rejected": ("agentrouter[primary]",),
        }
        assert "working" not in repr(summary).lower()

    def test_a_base_url_with_no_path_is_reported_without_printing_the_address(self):
        """`DeepSeekChatClient` posts to `{base_url}/chat/completions`, so a bare host resolves to
        a path no OpenAI-compatible gateway listens on. Stated, not corrected — appending `/v1`
        would be this diagnostic editing the configuration it was asked to report on."""
        endpoint = _endpoint("bare", "some-model", base_url="https://bare.test")
        probe = provider_probe.probe_link(endpoint, client_factory=_Factory({"*": "OK"}))
        assert "no path segment" in probe.note
        assert "bare.test" not in probe.line()
        assert "https://" not in probe.line()

    def test_the_probe_takes_no_store_and_no_breaker_so_it_cannot_change_what_it_measures(self):
        """Structural, because the guarantee is an absence and an absence has no behaviour to
        assert. A diagnostic that cooled a key would alter the state it was called to report."""
        for function in (provider_probe.probe_link, provider_probe.probe_chain):
            parameters = set(inspect.signature(function).parameters)
            assert not parameters & {"store", "breaker", "pool", "monitor"}, function.__name__
        source = inspect.getsource(provider_probe)
        for forbidden in ("B8Store", "EndpointBreaker", "ThreadPool", "observe_key", "cool_key"):
            assert forbidden not in source, forbidden

    def test_a_link_failure_never_escapes_as_an_exception(self):
        """The probe's contract: every failure is a row. A raise here would end a seventeen-link
        report at link three, which is how a diagnostic loses the information it exists to give."""
        for failure in (
            _refused(402, QUOTA_BODY),
            requests.ConnectTimeout("no route"),
            ProviderResponseError("empty"),
            KeyboardInterrupt(),
            RuntimeError("something nobody predicted"),
        ):
            probe = provider_probe.probe_link(
                _endpoint("gw", "m", base_url="https://gw.test/v1"),
                client_factory=_Factory({"*": failure}),
            )
            assert probe.answered is False
            assert probe.outcome != provider_probe.NOT_MEASURED


class TestNoCredentialAndNoAddressReachesAReport:
    """Requirement 9, asserted against every surface this audit added or widened.

    §19 rule 6: a gateway is a *name*. The tests below are the four places a value could have
    leaked — a breaker key, a chain's error, a probe line, a probe's failure detail — plus the
    one that actually did leak and was fixed: `requests` volunteers a hostname in every timeout
    message, and a hostname is not a URL, so `redaction.scrub` walks straight past it.
    """

    def test_no_breaker_key_or_snapshot_carries_a_key(self):
        breaker = EndpointBreaker(300.0)
        endpoints = _agentrouter_then_justworker(tag="key3")
        script = {model: _refused(402, QUOTA_BODY) for model in FIVE_MODELS}
        script["claude-opus-5-thinking"] = "OK"
        client, _ = _chain(endpoints, script, breaker=breaker)
        _ask(client)
        printed = repr(breaker.snapshot()) + repr(list(breaker.resting_accounts()))
        assert SECRET not in printed
        assert "key3" in printed, "the account label is a name and must still be printable"

    def test_the_chains_own_failure_message_carries_no_key(self):
        endpoints = tuple(
            _endpoint("agentrouter", model, base_url=AGENTROUTER, tag="key1")
            for model in FIVE_MODELS
        )
        client, _ = _chain(
            endpoints, {model: _refused(401, UNAUTHORIZED_BODY) for model in FIVE_MODELS}
        )
        with pytest.raises(ChainUnavailableError) as raised:
            _ask(client)
        message = str(raised.value)
        assert SECRET not in message
        assert "unauthorized client detected" not in message, "a gateway body reached a caller"

    def test_an_account_key_is_derived_from_the_address_and_the_tag_never_the_key(self):
        endpoint = _endpoint("agentrouter", "glm-5.3", base_url=AGENTROUTER, tag="key3")
        assert SECRET not in account_key(endpoint)
        assert account_key(endpoint).endswith("#key3")

    def test_no_probe_line_carries_a_key_a_url_or_a_body(self):
        endpoints = _agentrouter_then_justworker(tag="key1")
        script = {model: _refused(402, QUOTA_BODY) for model in FIVE_MODELS}
        script["claude-opus-5-thinking"] = "OK"
        probes = provider_probe.probe_chain(
            endpoints, client_factory=_Factory(script), session=object()
        )
        printed = "\n".join(probe.line() for probe in probes)
        printed += repr(provider_probe.probe_summary(probes))
        assert SECRET not in printed
        assert "https://" not in printed
        assert "agentrouter.test" not in printed
        assert "Budget pool quota has been exhausted" not in printed
        assert "agentrouter/glm-5.3 [key1]" in printed, "the name must still identify the link"

    def test_a_timeouts_hostname_is_replaced_by_the_gateways_name(self):
        """The leak this test exists for was live output: `HTTPSConnectionPool(host='api.hcnsec.cn',
        port=443)`. `scrub` removes URLs and credential-shaped values; a bare host is neither."""
        endpoint = _endpoint("deepseek", "DeepSeek-V4-Flash", base_url="https://api.hcnsec.test/v1")
        failure = requests.ReadTimeout(
            "HTTPSConnectionPool(host='api.hcnsec.test', port=443): Read timed out. (read=30)"
        )
        probe = provider_probe.probe_link(
            endpoint, client_factory=_Factory({"*": failure})
        )
        assert probe.outcome == "NETWORK_TIMEOUT"
        assert "api.hcnsec.test" not in probe.detail
        assert "host='deepseek'" in probe.detail
        assert "api.hcnsec.test" not in probe.line()

    def test_a_gateway_that_echoes_a_credential_back_is_still_not_printed(self):
        """Hostile input, not a hypothetical: a gateway that quotes the Authorization header in its
        error body would otherwise print the key through `detail`. `scrub` is what stops it."""
        endpoint = _endpoint("gw", "m", base_url="https://gw.test/v1")
        failure = _refused(400, "")
        failure.args = (f"rejected request with api_key={SECRET} for url https://gw.test/v1",)
        probe = provider_probe.probe_link(endpoint, client_factory=_Factory({"*": failure}))
        assert SECRET not in probe.detail
        assert SECRET not in probe.line()
        assert "https://gw.test" not in probe.line()


class TestTheCommandAHumanRunsBeforeARun:
    """`--check-providers` end to end, with `_default_client` scripted so nothing opens a socket.

    Driven through `cli.main` rather than through `_check_providers`, because the flag's whole
    reason for existing is that it needs neither `--research` nor `--author` — and that is a fact
    about argument parsing, which only `main` performs.
    """

    ENV = (
        "ALPHAFORGE_CHAIN=agentrouter,justworker\n"
        f"AGENTROUTER_BASE_URL={AGENTROUTER}\n"
        "AGENTROUTER_MODELS=" + ",".join(FIVE_MODELS) + "\n"
        f"AGENTROUTER_API_KEY={SECRET}-one\n"
        f"JUSTWORKER_BASE_URL={JUSTWORKER}\n"
        "JUSTWORKER_MODELS=claude-opus-5-thinking\n"
        f"JUSTWORKER_API_KEY={SECRET}-two\n"
    )

    def _run(self, tmp_path, monkeypatch, script):
        from core import model_chain

        path = tmp_path / "creds.env"
        path.write_text(self.ENV, encoding="utf-8")
        factory = _Factory(script)
        monkeypatch.setattr(model_chain, "_default_client", factory)
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(["--check-providers", "--credentials", str(path)])
        return code, out.getvalue(), err.getvalue(), factory

    def test_one_live_link_is_a_zero_exit_even_when_five_were_refused(self, tmp_path, monkeypatch):
        """A chain exists so that one live link is enough. Exiting non-zero on a resting spare
        would make a healthy configuration read as broken in CI."""
        script = {model: _refused(401, UNAUTHORIZED_BODY) for model in FIVE_MODELS}
        script["claude-opus-5-thinking"] = "OK"
        code, printed, _, _ = self._run(tmp_path, monkeypatch, script)
        assert code == 0
        assert "1 of 6 link(s) returned a model reply" in printed
        assert "AUTH_REJECTED: 5" in printed
        assert "account-level refusal: agentrouter[primary]" in printed

    def test_no_answer_anywhere_is_a_refusal(self, tmp_path, monkeypatch):
        code, printed, _, _ = self._run(
            tmp_path, monkeypatch, {"*": _refused(401, UNAUTHORIZED_BODY)}
        )
        assert code == cli.REFUSED_EXIT
        assert "0 of 6 link(s) returned a model reply" in printed

    def test_a_timeout_footer_says_which_ceiling_was_reached(self, tmp_path, monkeypatch):
        """A `NETWORK_TIMEOUT` at the probe's 30s ceiling is not a model that cannot answer in the
        60s a real run allows, and a report that did not say so would be requirement 6's mistake
        wearing a different status code."""
        script = {"*": requests.ReadTimeout("read timed out")}
        script["claude-opus-5-thinking"] = "OK"
        code, printed, _, _ = self._run(tmp_path, monkeypatch, script)
        assert code == 0
        assert "5 link(s) hit this report's 30s ceiling" in printed
        assert "A real run allows 60s per link" in printed

    def test_the_footer_is_absent_when_nothing_timed_out(self, tmp_path, monkeypatch):
        _, printed, _, _ = self._run(tmp_path, monkeypatch, {"*": "OK"})
        assert "hit this report's" not in printed
        assert "6 of 6 link(s) returned a model reply" in printed

    def test_the_whole_report_carries_no_key_and_no_url(self, tmp_path, monkeypatch):
        script = {model: _refused(402, QUOTA_BODY) for model in FIVE_MODELS}
        script["claude-opus-5-thinking"] = ("OK", "claude-opus-5")
        _, printed, stderr, _ = self._run(tmp_path, monkeypatch, script)
        assert SECRET not in printed + stderr
        assert "agentrouter.test" not in printed
        assert "https://" not in printed
        assert "served claude-opus-5" in printed, "the substitution must still be reported"

    def test_a_drained_account_costs_one_request_not_five(self, tmp_path, monkeypatch):
        script = {model: _refused(402, QUOTA_BODY) for model in FIVE_MODELS}
        script["claude-opus-5-thinking"] = "OK"
        code, printed, _, factory = self._run(tmp_path, monkeypatch, script)
        assert code == 0
        assert factory.calls_on("agentrouter") == 1
        rows = [line for line in printed.splitlines() if "NOT_MEASURED" in line and ". " in line]
        assert len(rows) == 4, "four models on the drained balance must read as unasked"
        assert "NOT_MEASURED: 4" in printed
        assert "QUOTA_EXHAUSTED: 1" in printed
