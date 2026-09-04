"""Ordered cloud-model chain beneath the existing 5.3 provider router.

One logical LLM request tries exactly one model on the healthy path. It moves to
the next model in the chain only after a *genuine provider or model failure* --
transport error, auth/entitlement rejection, unknown model, rate limit, server
error, empty body, or a truncated reply. A parseable-but-wrong answer is the
caller's business and never triggers escalation, so a bad answer cannot make the
system cycle through every model.

Layering (no caller ever selects a model):

    caller -> LLMRouter (reasoning|local tiers, module 5.3)
                -> ProviderStack
                    -> ChainedChatClient   <- this module: model chain
                        -> DeepSeekChatClient per link (auth + HTTP, reused)
                    -> OllamaManager
                -> caller's deterministic fallback

Endpoints are declared in the central ConfigManager. Credentials are never
stored there: each link names the *environment variables* that hold its base URL
and API key, and the value is read from the process environment at build time.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from dataclasses import dataclass, field, replace
from enum import Enum
from typing import Any, Iterable, Mapping, Sequence

import requests

from .config.config_manager import ConfigManager
from .llm_client import ChatModel, DeepSeekChatClient, ProviderResponseError
from .provider_config import load_project_env

load_project_env()

logger = logging.getLogger(__name__)

SECTION = "model_chain"

#: Default chain. Every entry below passed a bounded real smoke test on
#: 2026-08-20 (structured JSON 4/4, FASTEXPR repair 3/3, >20k-token context).
#: Model IDs were read from each gateway's live /models response, never guessed.
DEFAULT_CHAIN: tuple[dict[str, Any], ...] = (
    {
        "name": "primary",
        "provider": "deepseek",
        "base_url_env": "DEEPSEEK_BASE_URL",
        "api_key_env": "DEEPSEEK_API_KEY",
        "model": "glm-5.2",
        "note": "fastest validated: 4/4 JSON, 3/3 repair, no hidden-reasoning tax",
    },
    {
        "name": "secondary",
        "provider": "deepseek",
        "base_url_env": "DEEPSEEK_BASE_URL",
        "api_key_env": "DEEPSEEK_API_KEY",
        "model": "DeepSeek-V4-Pro",
        "note": "previously configured primary; reasoning-style, slower",
    },
    {
        "name": "tertiary",
        "provider": "deepseek",
        "base_url_env": "DEEPSEEK_BASE_URL",
        "api_key_env": "DEEPSEEK_API_KEY",
        "model": "MiniMax-M3",
        "note": "third validated opinion on the same gateway",
    },
    {
        # Different gateway, so it survives a whole-gateway outage. Optional:
        # skipped silently when its environment variables are absent.
        "name": "claude_reserve",
        "provider": "anthropic_gateway",
        "base_url_env": "CLAUDE_GATEWAY_BASE_URL",
        "api_key_env": "CLAUDE_GATEWAY_API_KEY",
        "model": "claude-opus-4-8",
        "optional": True,
        "note": "cross-gateway reserve; validated 3/3 repair, 4/4 JSON, 33k ctx",
    },
)

#: Second Opinion must not silently escalate across cloud models -- its whole
#: purpose is independent judgement. It pins this single link.
PINNED_SINGLE_MODEL_ROLES: frozenset[str] = frozenset({"second_opinion_ensemble"})

class LinkOutcome(str, Enum):
    """What happened on one link, in the smallest vocabulary that separates the causes.

    A single boolean ("did this escalate?") was enough while the only question was *whether* to
    try the next model. It stopped being enough the moment a gateway answered `402 Budget pool
    quota has been exhausted`: escalating is still right, but the reason a five-model gateway
    just failed five times is one drained account, not five broken models. These names exist so
    that difference is recorded rather than inferred.

    ``SUCCESS`` is never returned by :func:`classify_failure` — it is the value a caller that
    actually received a model's answer uses, and it is deliberately not something this module
    can conclude from the absence of an exception in someone else's code path.

    ``UNCLASSIFIED`` is the honest answer for a provider fault whose status this table has no
    argument about. It escalates, like everything else here, and it cools nothing: the same
    reasoning as `Metrics`' `NOT_EVALUATED`, where a plausible-looking default would be a
    fabricated measurement wearing a type annotation.
    """

    SUCCESS = "SUCCESS"
    AUTH_REJECTED = "AUTH_REJECTED"
    QUOTA_EXHAUSTED = "QUOTA_EXHAUSTED"
    RATE_LIMITED = "RATE_LIMITED"
    MODEL_UNAVAILABLE = "MODEL_UNAVAILABLE"
    NETWORK_TIMEOUT = "NETWORK_TIMEOUT"
    SERVER_ERROR = "SERVER_ERROR"
    UNCLASSIFIED = "UNCLASSIFIED"


#: What each observed status says, and nothing more than it says.
#:
#: `401`/`403` are `AUTH_REJECTED` and not `MODEL_UNAVAILABLE` for a reason with teeth: a gateway
#: that refuses the client before the model runs has said nothing whatsoever about the model, and
#: recording it as a model failure is how a live smoke test ends up "proving" five working models
#: are broken. `404` is the opposite case — the gateway accepted the client and denied the model.
_OUTCOME_BY_STATUS: Mapping[int, LinkOutcome] = {
    401: LinkOutcome.AUTH_REJECTED,
    402: LinkOutcome.QUOTA_EXHAUSTED,
    403: LinkOutcome.AUTH_REJECTED,
    404: LinkOutcome.MODEL_UNAVAILABLE,
    408: LinkOutcome.NETWORK_TIMEOUT,
    409: LinkOutcome.UNCLASSIFIED,
    429: LinkOutcome.RATE_LIMITED,
}

#: Failure classes that justify moving to the next model. Derived from the table above so the
#: two cannot drift: a status this module has a word for is a status it escalates on.
_ESCALATE_STATUS = frozenset(_OUTCOME_BY_STATUS)

#: Which failures are facts about the *account* — this credential on this gateway — rather than
#: about one model. §10.1 rule 3 already says a 403/429 cools that key only; this is the same
#: statement one layer up, where the breaker lives.
ACCOUNT_SCOPE_OUTCOMES: frozenset[LinkOutcome] = frozenset(
    {LinkOutcome.AUTH_REJECTED, LinkOutcome.QUOTA_EXHAUSTED, LinkOutcome.RATE_LIMITED}
)

#: The one class that also stops the *current* escalation walk on that account.
#:
#: A drained budget cannot be model-specific: there is no reading of `402` under which the second
#: model on the same account succeeds, so trying the other four is four requests whose outcome is
#: already known. `401`/`403` are not in this set on purpose — gateways do scope entitlement per
#: model, so the next model on the same account has earned exactly one attempt.
IN_WALK_ACCOUNT_STOP: frozenset[LinkOutcome] = frozenset({LinkOutcome.QUOTA_EXHAUSTED})

#: Body markers that turn a 5xx into a statement about the model. Observed live: a gateway
#: answering `503` with "No available channel for model claude-opus-4-8" is not having an outage,
#: it is declining one model — and cooling the credential for it would take a healthy key out of
#: the pool over a routing decision.
_MODEL_MISSING_MARKERS: tuple[str, ...] = (
    "model_not_found",
    "model_not_supported",
    "no available channel",
    "unsupported model",
    "unknown model",
    "invalid model",
    "does not exist",
    "no such model",
)

#: How much of a provider's reply is scanned for those markers. Bounded because the reply is
#: untrusted text of unknown size, and it is scanned rather than kept: a provider error body can
#: echo the credential that was presented, so the only thing that leaves `_names_a_missing_model`
#: is a boolean.
_BODY_SCAN_CHARS = 2000

#: Whole-request wall-clock ceiling across every link. Without this, a gateway
#: that hangs on several models multiplies its own timeout by the chain length
#: (three 120s hangs = a six-minute "fast" repair). When the budget is spent the
#: chain stops escalating and raises, so the router reaches Ollama promptly.
DEFAULT_REQUEST_BUDGET_SECONDS = 150.0

#: Per-link ceiling. Deliberately below the single-client default: escalation is
#: only useful if a dead link is abandoned quickly.
DEFAULT_LINK_TIMEOUT_SECONDS = 60.0

#: Floor for a squeezed link timeout. Below this an attempt is not worth making.
_MIN_LINK_SECONDS = 20.0


class ChainUnavailableError(RuntimeError):
    """Every link in the chain failed. Raised so the router falls back to Ollama."""


@dataclass(frozen=True)
class ModelEndpoint:
    """One (gateway, model) pair. Credentials come from the environment."""

    name: str
    provider: str
    model: str
    base_url: str
    api_key: str | None
    timeout: float | None = None
    min_max_tokens: int | None = None
    note: str = ""
    #: Which *account* on this gateway supplied the key, as the name of the environment
    #: variable it came from — never the key, and never a hash of it. Empty for the
    #: one-account case, which keeps :attr:`key` byte-identical to what it has always been.
    #:
    #: This exists because two accounts on one gateway are two separate balances. Without a
    #: discriminator they collapse: `build_endpoints` would drop the second as a duplicate,
    #: and `EndpointBreaker` would open one account's cooldown over the other's failure — so
    #: the second account, which is the whole point of having it, would never be tried.
    credential_tag: str = ""

    @property
    def key(self) -> str:
        """Stable breaker identity. Contains no credential."""
        base = f"{self.base_url}::{self.model}"
        return f"{base}#{self.credential_tag}" if self.credential_tag else base

    def describe(self) -> dict[str, Any]:
        """Credential-free description for logs and snapshots."""
        return {
            "name": self.name,
            "provider": self.provider,
            "model": self.model,
            "base_url": self.base_url,
            "configured": bool(self.api_key),
            "note": self.note,
        }


#: Prefix that keeps the account namespace from ever colliding with :attr:`ModelEndpoint.key`.
_ACCOUNT_PREFIX = "account:"


def account_key(endpoint: Any) -> str:
    """Breaker identity for *this credential on this gateway*, across every model it serves.

    Two accounts on one gateway are two balances, so the discriminator is `credential_tag` — the
    name of the environment variable the key came from, never the key and never a hash of it. The
    primary account has no tag, and it gets the literal ``primary`` rather than an empty suffix:
    without it the primary account's row would be the bare base URL, and one account's 402 would
    rest the other account, which is the failover this whole mechanism exists to keep.

    The ``account:`` prefix guarantees the namespace cannot meet a model key, which always
    contains ``::``.
    """
    tag = str(getattr(endpoint, "credential_tag", "") or "") or "primary"
    return f"{_ACCOUNT_PREFIX}{getattr(endpoint, 'base_url', '')}#{tag}"


@dataclass
class _BreakerState:
    opened_at: float
    reason: str
    failures: int = 1
    outcome: str = ""


class EndpointBreaker:
    """Skip a link that just failed hard, instead of re-probing it every call.

    Shared per process so one model's outage is learned once rather than
    rediscovered by every caller. Cooldown is deliberately short: a link is
    parked, never permanently removed.
    """

    def __init__(self, cooldown_seconds: float = 300.0) -> None:
        if cooldown_seconds <= 0:
            raise ValueError("cooldown_seconds must be positive")
        self.cooldown_seconds = cooldown_seconds
        self._open: dict[str, _BreakerState] = {}
        self._lock = threading.Lock()

    def is_open(self, key: str, *, now: float | None = None) -> bool:
        moment = now if now is not None else time.monotonic()
        with self._lock:
            state = self._open.get(key)
            if state is None:
                return False
            if moment - state.opened_at >= self.cooldown_seconds:
                del self._open[key]
                return False
            return True

    def record_failure(self, key: str, reason: str, *, now: float | None = None) -> None:
        moment = now if now is not None else time.monotonic()
        with self._lock:
            state = self._open.get(key)
            if state is None:
                self._open[key] = _BreakerState(moment, reason)
            else:
                state.opened_at = moment
                state.reason = reason
                state.failures += 1

    def record_success(self, key: str) -> None:
        with self._lock:
            self._open.pop(key, None)

    # -- scope-aware surface ------------------------------------------------
    # `is_open`/`record_failure`/`record_success` above stay exactly as they are: they are the
    # primitive, they take a key, and callers that already hold one keep working. What follows
    # adds the only thing they could not express — that some failures are facts about the
    # credential rather than about the model — by writing the same rows under the account key.

    def record_outcome(
        self,
        endpoint: Any,
        outcome: "LinkOutcome",
        reason: str,
        *,
        now: float | None = None,
    ) -> str:
        """Record one failure at the scope its evidence actually covers. Returns the key used.

        A 402 across a five-model gateway writes *one* row on the account, not five rows on five
        models. That is the whole point: five rows read as five broken models, and the next
        request would then skip five models for a reason none of them caused.
        """
        key = (
            account_key(endpoint)
            if outcome in ACCOUNT_SCOPE_OUTCOMES
            else str(getattr(endpoint, "key", endpoint))
        )
        moment = now if now is not None else time.monotonic()
        with self._lock:
            state = self._open.get(key)
            if state is None:
                self._open[key] = _BreakerState(moment, reason, outcome=outcome.value)
            else:
                state.opened_at = moment
                state.reason = reason
                state.outcome = outcome.value
                state.failures += 1
        return key

    def record_recovery(self, endpoint: Any) -> None:
        """An answer clears this link *and* its account: the credential provably works."""
        with self._lock:
            self._open.pop(str(getattr(endpoint, "key", endpoint)), None)
            self._open.pop(account_key(endpoint), None)

    def resting_accounts(self, *, now: float | None = None) -> frozenset[str]:
        """Account keys currently cooling, as one snapshot.

        A snapshot, because :class:`ChainedChatClient` takes it *before* it starts escalating.
        Reading the live rows inside the walk would mean a 401 on the first model silently
        cancelled every other model on that account in the same request — a whole gateway
        abandoned on one sample, when gateways really do scope entitlement per model.
        """
        moment = now if now is not None else time.monotonic()
        with self._lock:
            expired = [
                key
                for key, state in self._open.items()
                if key.startswith(_ACCOUNT_PREFIX)
                and moment - state.opened_at >= self.cooldown_seconds
            ]
            for key in expired:
                del self._open[key]
            return frozenset(
                key for key in self._open if key.startswith(_ACCOUNT_PREFIX)
            )

    def reason_for(self, key: str) -> str:
        """The recorded reason for an open row, or `""`. Never a credential — see `record_outcome`."""
        with self._lock:
            state = self._open.get(key)
            return "" if state is None else state.reason

    def snapshot(self, *, now: float | None = None) -> dict[str, Any]:
        moment = now if now is not None else time.monotonic()
        with self._lock:
            return {
                key: {
                    "reason": state.reason,
                    "outcome": state.outcome,
                    "failures": state.failures,
                    "cooldown_remaining_s": round(
                        max(0.0, self.cooldown_seconds - (moment - state.opened_at)), 1
                    ),
                }
                for key, state in self._open.items()
            }


#: Process-wide default so breaker state is shared across callers.
SHARED_BREAKER = EndpointBreaker()


def status_of(error: BaseException) -> int | None:
    """The HTTP status an exception carries, or `None`. One reader, so nothing disagrees."""
    status = getattr(getattr(error, "response", None), "status_code", None)
    return int(status) if isinstance(status, int) else None


def _is_transport_fault_name(class_name: str) -> bool:
    """Is this exception *class name* a transport fault, whatever library it came from?

    `TimeoutError`, `socket.timeout` and `httpx.ConnectError` are the same event as
    `requests.Timeout` and must classify the same. Matching the class name is how
    `providers.cooldown_reason_for` has always recognised them.
    """
    name = class_name.lower()
    return "timeout" in name or "connection" in name


def _names_a_missing_model(error: BaseException) -> bool:
    """Does this failure's own text say the *model* is the thing that was unavailable?

    Returns a boolean and nothing else. The text scanned here is untrusted provider output that
    can echo the credential it rejected, so it is never returned, logged or stored — SEC-12's
    reasoning applied at the one place that has to look at a body at all.
    """
    parts: list[str] = [str(error)]
    response = getattr(error, "response", None)
    if response is not None:
        text = getattr(response, "text", None)
        if isinstance(text, str):
            parts.append(text)
        else:
            reader = getattr(response, "json", None)
            if callable(reader):
                try:
                    parts.append(str(reader()))
                except Exception:  # noqa: BLE001 - an unreadable body simply says nothing
                    pass
    blob = " ".join(parts)[:_BODY_SCAN_CHARS].lower()
    return any(marker in blob for marker in _MODEL_MISSING_MARKERS)


def classify_failure(error: BaseException) -> LinkOutcome | None:
    """Which :class:`LinkOutcome` this failure is, or `None` when it is not a provider fault.

    `None` is the same judgement :func:`should_escalate` has always made about content: a
    parseable-but-wrong answer, or the caller's own validation refusing it, is not fixed by
    changing models and must not make the system cycle through the chain.

    The status is read first and the type second, because the status is the provider's own
    statement and the type is only how it reached us. A status this table has no word for is not
    guessed at — it falls through to the type checks and lands on `UNCLASSIFIED`, which is what a
    `400` has always been: it escalates, because `requests.HTTPError` is a `RequestException`, and
    it cools no credential, because `providers._REASON_BY_OUTCOME` has no row for it.
    """
    status = status_of(error)
    if status is not None:
        outcome = _OUTCOME_BY_STATUS.get(status)
        if outcome is not None:
            return outcome
        if 500 <= status < 600:
            return (
                LinkOutcome.MODEL_UNAVAILABLE
                if _names_a_missing_model(error)
                else LinkOutcome.SERVER_ERROR
            )
    if isinstance(error, (requests.Timeout, requests.ConnectionError)):
        return LinkOutcome.NETWORK_TIMEOUT
    if _is_transport_fault_name(type(error).__name__):
        # `socket.timeout`, `TimeoutError`, `httpx.ConnectError`: the same fault arriving in a
        # class that does not inherit from `requests`. `cooldown_reason_for` has always read the
        # class name for this, and the two must not disagree about the same exception.
        return LinkOutcome.NETWORK_TIMEOUT
    if isinstance(error, requests.RequestException):
        return LinkOutcome.UNCLASSIFIED
    if isinstance(error, ProviderResponseError):
        # Empty body, truncated reply, or an unusable envelope: the gateway did not deliver a
        # complete answer, and requirement is that this never reads as a working model.
        return LinkOutcome.MODEL_UNAVAILABLE
    if isinstance(error, RuntimeError):
        # DeepSeekChatClient raises this for an unconfigured key. It is a configuration fact
        # rather than a provider verdict, so it names no account and cools no credential.
        return LinkOutcome.UNCLASSIFIED
    return None


def should_escalate(error: BaseException) -> bool:
    """True when ``error`` is a provider/model fault another model could survive.

    Deliberately excludes content-level problems -- a parseable-but-wrong answer,
    or a caller's own validation failure. Those are not fixed by changing models
    and must not make the system cycle through the whole chain.

    One expression over :func:`classify_failure` rather than a second truth table, so "does this
    escalate" and "what was it" can never answer differently about the same exception.
    """
    return classify_failure(error) is not None


#: One environment variable declares the whole ordered chain, so adding a gateway is three
#: lines in `.env` rather than an edit to this module. Highest priority first: the first link
#: that answers is the one used, and the rest exist for the moment it does not.
#:
#: ``ALPHAFORGE_CHAIN=justworker,agentrouter,claude_gateway,deepseek`` reads, for each name,
#: ``<NAME>_BASE_URL``, ``<NAME>_MODELS`` (or ``<NAME>_MODEL``) and ``<NAME>_API_KEY`` plus
#: ``_API_KEY_2`` … ``_API_KEY_9``. When it is unset, nothing changes: the configured chain in
#: ``generation_two_config.json`` remains the mechanism, seeded from :data:`DEFAULT_CHAIN`.
CHAIN_ENV = "ALPHAFORGE_CHAIN"

#: Numbered credentials per gateway. Nine is not a capacity claim — it is where the search for
#: ``_API_KEY_n`` stops, so a typo in ``_API_KEY_47`` fails visibly as an unused variable rather
#: than by extending an unbounded scan over the environment.
MAX_ACCOUNTS_PER_GATEWAY = 9


def _env_prefix(name: str) -> str:
    """``justworker`` → ``JUSTWORKER``, ``agent-router`` → ``AGENT_ROUTER``."""
    cleaned = "".join(char if char.isalnum() else "_" for char in name.strip().upper())
    while "__" in cleaned:
        cleaned = cleaned.replace("__", "_")
    return cleaned.strip("_")


def _split_list(raw: str) -> list[str]:
    """A comma- or semicolon-separated environment value, in the order written."""
    return [item.strip() for item in raw.replace(";", ",").split(",") if item.strip()]


def _declared_timeout(environment: Any, variable: str) -> float | None:
    """A per-link timeout from the environment, or ``None`` with the reason logged.

    The parsing has to happen here rather than in :func:`_optional_float`, which takes config
    values and correctly refuses a string: an environment value is *always* a string, so leaving
    it to that function means every ``_TIMEOUT`` an operator sets is silently ignored and the
    link waits the default instead. A value that is not a number is named and dropped, because
    the alternative — a link with no ceiling, or one that raises at call time — is worse than a
    documented default.
    """
    raw = str(environment.get(variable) or "").strip()
    if not raw:
        return None
    try:
        seconds = float(raw)
    except ValueError:
        logger.warning("model chain: %s is not a number (%r); using the default", variable, raw)
        return None
    if seconds <= 0:
        logger.warning("model chain: %s must be positive (%r); using the default", variable, raw)
        return None
    return seconds


def discover_chain(source: Any = None) -> tuple[dict[str, Any], ...]:
    """The chain declared by :data:`CHAIN_ENV`, as rows :func:`build_endpoints` already accepts.

    Rows are produced, not endpoints, so every declared gateway goes through the same
    validation, the same duplicate collapse and the same credential-never-in-config rule as a
    configured one. There is one resolution path, not two.

    Two orderings matter and both are the caller's, never a heuristic of mine:

    * **Gateways** are tried in the order written in :data:`CHAIN_ENV`. A site listed last is
      the site reached last, which is how "use that one only if the others are down" is said.
    * **Accounts** within a gateway come before models: this account's models, then the next
      account's. A gateway that is out of credit fails on its first call and
      :class:`EndpointBreaker` skips its remaining links, so the cost of an exhausted account
      is one refusal rather than one per model.

    A model is never guessed. A gateway with a URL and a key but no ``_MODELS`` is skipped and
    says so, because inventing an identifier here would send a real request to a real account
    for a model that does not exist.
    """
    environment = os.environ if source is None else source
    declared = _split_list(str(environment.get(CHAIN_ENV) or ""))
    if not declared:
        return ()

    rows: list[dict[str, Any]] = []
    for name in declared:
        prefix = _env_prefix(name)
        if not prefix:
            logger.warning("model chain: %s names an empty link; skipping", CHAIN_ENV)
            continue
        base_url = str(environment.get(f"{prefix}_BASE_URL") or "").strip()
        models = _split_list(
            str(environment.get(f"{prefix}_MODELS") or environment.get(f"{prefix}_MODEL") or "")
        )
        accounts = [
            variable
            for variable in (
                f"{prefix}_API_KEY",
                *(f"{prefix}_API_KEY_{n}" for n in range(2, MAX_ACCOUNTS_PER_GATEWAY + 1)),
            )
            if str(environment.get(variable) or "").strip()
        ]
        missing = [
            label
            for label, present in (
                (f"{prefix}_BASE_URL", base_url),
                (f"{prefix}_API_KEY", accounts),
                (f"{prefix}_MODELS", models),
            )
            if not present
        ]
        if missing:
            # INFO, not debug: a link the user believes they configured, silently absent, is the
            # single most expensive way for this mechanism to fail.
            logger.info(
                "model chain: link %r not configured (%s unset); skipping",
                name,
                ", ".join(missing),
            )
            continue
        provider = str(environment.get(f"{prefix}_PROVIDER") or name).strip()
        timeout = _declared_timeout(environment, f"{prefix}_TIMEOUT")
        for account in accounts:
            # The tag names the account slot, never the secret in it. `credential_tag` is what
            # keeps a second account from being collapsed into the first.
            tag = "" if account == f"{prefix}_API_KEY" else account
            for model in models:
                rows.append(
                    {
                        "name": f"{name}:{model}" + (f"#{tag}" if tag else ""),
                        "provider": provider,
                        "model": model,
                        "base_url_env": f"{prefix}_BASE_URL",
                        "api_key_env": account,
                        "credential_tag": tag,
                        "optional": True,
                        "timeout": timeout,
                        "note": f"declared by {CHAIN_ENV}",
                    }
                )
    if not rows:
        logger.warning(
            "model chain: %s named %d link(s) and none resolved; falling back to the "
            "configured chain",
            CHAIN_ENV,
            len(declared),
        )
    return tuple(rows)


#: The per-gateway variables :func:`discover_chain` reads, as suffixes on the gateway's prefix.
#: Named once so a diagnostic, a guardrail and the resolver cannot disagree about the set.
_LINK_ENV_SUFFIXES: tuple[str, ...] = (
    "_BASE_URL",
    "_MODELS",
    "_MODEL",
    "_PROVIDER",
    "_TIMEOUT",
)


def chain_env_names(source: Any = None) -> tuple[str, ...]:
    """Every environment variable the declared chain would read, in order, including the key.

    For diagnostics and for test isolation: the variables that carry a credential here are not
    a fixed list — they are whatever :data:`CHAIN_ENV` names — so anything that needs to reason
    about them (a "what did you actually look at" line, a fixture stripping live keys before a
    suite runs) has to ask rather than hard-code. Returns names only, never values.
    """
    environment = os.environ if source is None else source
    names: list[str] = [CHAIN_ENV]
    for name in _split_list(str(environment.get(CHAIN_ENV) or "")):
        prefix = _env_prefix(name)
        if not prefix:
            continue
        names.extend(f"{prefix}{suffix}" for suffix in _LINK_ENV_SUFFIXES)
        names.append(f"{prefix}_API_KEY")
        names.extend(
            f"{prefix}_API_KEY_{n}" for n in range(2, MAX_ACCOUNTS_PER_GATEWAY + 1)
        )
    return tuple(names)


def build_endpoints(
    config: ConfigManager | None = None,
    *,
    env: dict[str, str] | None = None,
) -> tuple[ModelEndpoint, ...]:
    """Resolve the configured chain against the environment.

    Links whose credentials are absent are dropped when marked ``optional`` and
    kept (so their explicit "not configured" error is visible) otherwise.

    :data:`CHAIN_ENV` takes precedence when it resolves at least one link: an operator who has
    declared their gateways in `.env` has said which ones and in what order, and a configured
    default silently overriding that would be a routing decision nobody made. When it resolves
    nothing — unset, or every named link short of a URL, a key or a model — the configured chain
    is used unchanged, so the fallback is the behaviour that existed before it.
    """
    manager = config or ConfigManager()
    if manager.get_section(SECTION) is None:
        manager.add_section(
            SECTION,
            {
                "chain": [dict(entry) for entry in DEFAULT_CHAIN],
                "cooldown_seconds": 300.0,
                "request_budget_seconds": DEFAULT_REQUEST_BUDGET_SECONDS,
                "pinned_single_model_roles": sorted(PINNED_SINGLE_MODEL_ROLES),
            },
            "Ordered cloud-model chain. Credentials are referenced by "
            "environment-variable name and never stored here.",
        )
    source = env if env is not None else os.environ
    declared = discover_chain(source)
    raw: Any = list(declared) if declared else manager.get(SECTION, "chain", [])
    if not isinstance(raw, list) or not raw:
        raise ValueError("model_chain.chain must be a non-empty list")

    endpoints: list[ModelEndpoint] = []
    seen: set[str] = set()
    for index, entry in enumerate(raw):
        if not isinstance(entry, dict):
            raise ValueError(f"model_chain.chain[{index}] must be an object")
        model = entry.get("model")
        if not isinstance(model, str) or not model.strip():
            raise ValueError(f"model_chain.chain[{index}].model must be a non-empty string")
        base_url_env = entry.get("base_url_env")
        api_key_env = entry.get("api_key_env")
        if not isinstance(base_url_env, str) or not isinstance(api_key_env, str):
            raise ValueError(
                f"model_chain.chain[{index}] must name base_url_env and api_key_env; "
                "credentials are never stored in configuration"
            )
        base_url = (source.get(base_url_env) or entry.get("base_url_default") or "").strip()
        api_key = source.get(api_key_env) or None
        optional = bool(entry.get("optional"))
        if not base_url or not api_key:
            if optional:
                logger.debug(
                    "model chain: skipping optional link %r (%s unset)",
                    entry.get("name", model), base_url_env if not base_url else api_key_env,
                )
                continue
            if not base_url:
                # A required link with no URL cannot even produce a useful
                # error; skipping keeps the chain usable.
                logger.warning(
                    "model chain: link %r has no %s; skipping",
                    entry.get("name", model), base_url_env,
                )
                continue
        endpoint = ModelEndpoint(
            name=str(entry.get("name") or f"link{index}"),
            provider=str(entry.get("provider") or "deepseek"),
            model=model.strip(),
            base_url=base_url.rstrip("/"),
            api_key=api_key,
            timeout=_optional_float(entry.get("timeout")),
            min_max_tokens=_optional_int(entry.get("min_max_tokens")),
            note=str(entry.get("note") or ""),
            credential_tag=str(entry.get("credential_tag") or ""),
        )
        if endpoint.key in seen:
            continue  # same gateway+model twice adds latency, never resilience
        seen.add(endpoint.key)
        endpoints.append(endpoint)

    if not endpoints:
        raise ValueError(
            "no usable model-chain link resolved; set the configured base-URL and "
            "API-key environment variables"
        )
    return tuple(endpoints)


class ChainedChatClient:
    """A ``ChatModel`` that escalates across an ordered list of cloud models."""

    def __init__(
        self,
        endpoints: Sequence[ModelEndpoint],
        *,
        usage_writer: Any | None = None,
        breaker: EndpointBreaker | None = None,
        session: requests.Session | None = None,
        client_factory: Any | None = None,
        request_budget_seconds: float | None = None,
    ) -> None:
        if not endpoints:
            raise ValueError("a model chain requires at least one endpoint")
        self.endpoints = tuple(endpoints)
        self.breaker = breaker if breaker is not None else SHARED_BREAKER
        self._usage_writer = usage_writer
        self.request_budget_seconds = (
            request_budget_seconds
            if request_budget_seconds is not None
            else DEFAULT_REQUEST_BUDGET_SECONDS
        )
        # One pooled session across links unless a caller injects its own.
        shared = session if session is not None else requests.Session()
        factory = client_factory or _default_client
        self._clients = {
            endpoint.key: factory(endpoint, shared, usage_writer)
            for endpoint in self.endpoints
        }
        #: Set to the link that answered the most recent successful call.
        self.last_endpoint: ModelEndpoint = self.endpoints[0]
        self.last_escalations: tuple[str, ...] = ()
        #: The model name the gateway itself put in the reply, when it named one and it differs
        #: from nothing else here. `last_endpoint.model` is what was *asked for*; a gateway is free
        #: to serve something else and some of them do — measured live on this tree, where
        #: `deepseek/DeepSeek-V4-Pro` answered as `nvidia/nemotron-3-ultra-550b-a55b`. The client
        #: already parses it and `provider_probe` already reports it; nothing on the council path
        #: read it, so a substituted model was recorded under the requested name.
        #:
        #: This matters beyond provenance. `core/runtime/independence.py` warns when two advisory
        #: seats were answered by one model, and it compares requested names — so two seats asking
        #: for two different models and both served the same substitute read as independent when
        #: they were one opinion counted twice.
        self.last_served_model: str = ""

    # -- ChatModel surface -------------------------------------------------
    @property
    def provider(self) -> str:
        return self.last_endpoint.provider

    @property
    def model(self) -> str:
        """Model that answered last, falling back to the configured primary."""
        return self.last_endpoint.model

    @property
    def primary(self) -> ModelEndpoint:
        return self.endpoints[0]

    @property
    def available(self) -> bool:
        return any(endpoint.api_key for endpoint in self.endpoints)

    @property
    def usage_writer(self) -> Any | None:
        return self._usage_writer

    @usage_writer.setter
    def usage_writer(self, value: Any | None) -> None:
        """Propagate a late-bound writer to every link, so all usage is logged."""
        self._usage_writer = value
        for client in self._clients.values():
            client.usage_writer = value

    def complete(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.2,
        max_tokens: int = 900,
        json_response: bool = True,
        role: str | None = None,
        trial_id: str | None = None,
        tier: str | None = None,
    ) -> str:
        order = self._order(role)
        errors: list[str] = []
        escalations: list[str] = []
        attempted = 0
        tried_gateways: set[str] = set()
        # Taken once, before the walk. Accounts already resting from an *earlier* request are
        # skipped; a row this walk opens is honoured on the next request, not retroactively
        # against models this walk has not tried yet.
        resting = self.breaker.resting_accounts()
        # Grown during the walk, and only by the one class that cannot be model-specific: a
        # drained budget. This is what turns five doomed requests into one.
        out_of_quota: set[str] = set()
        deadline = (
            time.monotonic() + self.request_budget_seconds
            if self.request_budget_seconds
            else None
        )
        for endpoint in order:
            account = account_key(endpoint)
            if account in out_of_quota:
                errors.append(f"{endpoint.model}: skipped (account out of quota this request)")
                continue
            if account in resting:
                errors.append(f"{endpoint.model}: skipped (account cooling down)")
                continue
            if self.breaker.is_open(endpoint.key):
                errors.append(f"{endpoint.model}: skipped (cooling down)")
                continue
            remaining = None if deadline is None else deadline - time.monotonic()
            if remaining is not None and remaining <= _MIN_LINK_SECONDS and attempted:
                # Escalating further would blow the caller's latency budget --
                # except for a link on a gateway we have not tried yet. A
                # whole-gateway outage is exactly when the budget is most spent
                # and when a cross-gateway reserve matters most, so that link
                # always gets one attempt.
                if endpoint.base_url in tried_gateways:
                    errors.append(
                        f"{endpoint.model}: skipped (request budget of "
                        f"{self.request_budget_seconds:.0f}s exhausted)"
                    )
                    continue
                remaining = _MIN_LINK_SECONDS
            if attempted:
                escalations.append(endpoint.model)
            attempted += 1
            tried_gateways.add(endpoint.base_url)
            client = self._clients[endpoint.key]
            try:
                text = self._call(
                    client,
                    system_prompt=system_prompt,
                    user_prompt=user_prompt,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    json_response=json_response,
                    role=role,
                    trial_id=trial_id,
                    tier=tier,
                    remaining=remaining,
                )
            except Exception as exc:
                reason = f"{type(exc).__name__}: {exc}"
                outcome = classify_failure(exc)
                if outcome is None:
                    # Content-level problem: the caller decides, and no other
                    # model is tried. Surface it unchanged.
                    errors.append(f"{endpoint.model}: {reason}")
                    self.breaker.record_recovery(endpoint)
                    raise
                errors.append(f"{endpoint.model}: {outcome.value}: {reason}")
                if outcome in IN_WALK_ACCOUNT_STOP:
                    out_of_quota.add(account)
                self.breaker.record_outcome(endpoint, outcome, reason[:200])
                logger.warning(
                    "model chain: %s (%s) failed -> %s [%s]",
                    endpoint.model, endpoint.name, reason[:200], outcome.value,
                )
                continue
            self.breaker.record_recovery(endpoint)
            self.last_endpoint = endpoint
            # Read from the client that answered, not from the endpoint that was asked. Empty when
            # the gateway named no model, which is the common case and is not a substitution.
            self.last_served_model = str(getattr(client, "last_served_model", "") or "")
            self.last_escalations = tuple(escalations)
            if escalations:
                logger.info(
                    "model chain: answered by %s after escalating past %s",
                    endpoint.model, ", ".join(escalations[:-1]) or "the primary",
                )
            return text

        self.last_escalations = tuple(escalations)
        raise ChainUnavailableError(
            "every configured cloud model failed; " + "; ".join(errors)
        )

    @staticmethod
    def _call(client: Any, *, remaining: float | None, **kwargs: Any) -> str:
        """Invoke one link, shrinking its timeout to fit the remaining budget."""
        original = getattr(client, "timeout", None)
        if remaining is not None and isinstance(original, (int, float)):
            client.timeout = max(_MIN_LINK_SECONDS, min(float(original), remaining))
        try:
            return client.complete(**kwargs)
        finally:
            if original is not None:
                client.timeout = original

    # -- helpers -----------------------------------------------------------
    def _order(self, role: str | None) -> tuple[ModelEndpoint, ...]:
        """Chain order for ``role``; pinned roles get exactly one model."""
        if role in PINNED_SINGLE_MODEL_ROLES:
            return (self.pinned_endpoint(role),)
        return self.endpoints

    def pinned_endpoint(self, role: str) -> ModelEndpoint:
        """The single model a pinned role is allowed to use.

        Second Opinion needs a stable, independent cloud identity: escalating it
        to another cloud model would make its "two independent providers"
        contract false without anyone noticing.
        """
        preferred = PINNED_MODEL_BY_ROLE.get(role)
        if preferred:
            for endpoint in self.endpoints:
                if endpoint.model == preferred:
                    return endpoint
        return self.endpoints[0]

    def single(self, model: str) -> "ChainedChatClient":
        """A one-link view of this chain, sharing breaker and clients."""
        for endpoint in self.endpoints:
            if endpoint.model == model:
                clone = ChainedChatClient.__new__(ChainedChatClient)
                clone.endpoints = (endpoint,)
                clone.breaker = self.breaker
                clone._usage_writer = self._usage_writer
                clone.request_budget_seconds = self.request_budget_seconds
                clone._clients = {endpoint.key: self._clients[endpoint.key]}
                clone.last_endpoint = endpoint
                clone.last_escalations = ()
                clone.last_served_model = ""
                return clone
        raise KeyError(f"model {model!r} is not part of this chain")

    def snapshot(self) -> dict[str, Any]:
        return {
            "chain": [endpoint.describe() for endpoint in self.endpoints],
            "active_model": self.last_endpoint.model,
            # What the gateway said it served, when it said anything. Empty is the common case and
            # means "not stated", never "the same as active_model" — conflating those two is how a
            # substitution becomes invisible in the one report someone reads to check for it.
            "served_model": self.last_served_model,
            "cooling_down": self.breaker.snapshot(),
        }


#: Which single model each pinned role uses. Kept beside the chain so the
#: pinning decision is visible in one place.
PINNED_MODEL_BY_ROLE: dict[str, str] = {"second_opinion_ensemble": "DeepSeek-V4-Pro"}


def _default_client(
    endpoint: ModelEndpoint, session: requests.Session, usage_writer: Any | None
) -> DeepSeekChatClient:
    """Reuse the existing single-endpoint client for auth and HTTP."""
    kwargs: dict[str, Any] = {
        "api_key": endpoint.api_key,
        "base_url": endpoint.base_url,
        "model": endpoint.model,
        "session": session,
        "usage_writer": usage_writer,
        # The chain owns escalation, so each link tries once and hands over.
        "max_attempts": 1,
        "provider_name": endpoint.provider,
        # A hung link must be abandoned quickly enough that the next model is
        # still worth trying.
        "timeout": (
            endpoint.timeout
            if endpoint.timeout is not None
            else DEFAULT_LINK_TIMEOUT_SECONDS
        ),
    }
    if endpoint.min_max_tokens is not None:
        kwargs["min_max_tokens"] = endpoint.min_max_tokens
    return DeepSeekChatClient(**kwargs)


def build_chain(
    config: ConfigManager | None = None,
    *,
    usage_writer: Any | None = None,
    env: dict[str, str] | None = None,
    breaker: EndpointBreaker | None = None,
    client_factory: Any | None = None,
) -> ChainedChatClient:
    """Build the configured chain, or raise ``ValueError`` if none resolves.

    ``client_factory`` is forwarded untouched to :class:`ChainedChatClient`, which is the only
    reason it is here: a caller that wants accounting around each link — B8's credential pool in
    `core.runtime.providers`, for instance — needs the per-link seam *and* this function's config
    resolution (endpoint order, cooldown, request budget). Rebuilding the chain afterwards to
    swap the links would construct every default client twice and discard a pooled session.
    """
    manager = config or ConfigManager()
    endpoints = build_endpoints(manager, env=env)
    cooldown = _optional_float(manager.get(SECTION, "cooldown_seconds", None))
    if breaker is None and cooldown:
        breaker = EndpointBreaker(cooldown)
    return ChainedChatClient(
        endpoints,
        usage_writer=usage_writer,
        breaker=breaker,
        client_factory=client_factory,
        request_budget_seconds=_optional_float(
            manager.get(SECTION, "request_budget_seconds", None)
        ),
    )


def _optional_float(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if value > 0 else None


def _optional_int(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        return None
    return value
