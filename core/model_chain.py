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
from typing import Any, Iterable, Sequence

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

#: Failure classes that justify moving to the next model.
_ESCALATE_STATUS = frozenset({401, 402, 403, 404, 408, 409, 429})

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

    @property
    def key(self) -> str:
        """Stable breaker identity. Contains no credential."""
        return f"{self.base_url}::{self.model}"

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


@dataclass
class _BreakerState:
    opened_at: float
    reason: str
    failures: int = 1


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

    def snapshot(self, *, now: float | None = None) -> dict[str, Any]:
        moment = now if now is not None else time.monotonic()
        with self._lock:
            return {
                key: {
                    "reason": state.reason,
                    "failures": state.failures,
                    "cooldown_remaining_s": round(
                        max(0.0, self.cooldown_seconds - (moment - state.opened_at)), 1
                    ),
                }
                for key, state in self._open.items()
            }


#: Process-wide default so breaker state is shared across callers.
SHARED_BREAKER = EndpointBreaker()


def should_escalate(error: BaseException) -> bool:
    """True when ``error`` is a provider/model fault another model could survive.

    Deliberately excludes content-level problems -- a parseable-but-wrong answer,
    or a caller's own validation failure. Those are not fixed by changing models
    and must not make the system cycle through the whole chain.
    """
    if isinstance(error, (requests.Timeout, requests.ConnectionError)):
        return True
    status = getattr(getattr(error, "response", None), "status_code", None)
    if isinstance(status, int) and (status in _ESCALATE_STATUS or 500 <= status < 600):
        return True
    if isinstance(error, requests.RequestException):
        return True
    if isinstance(error, ProviderResponseError):
        # Empty body, truncated reply, or an unusable envelope: the gateway did
        # not deliver a complete answer.
        return True
    if isinstance(error, RuntimeError):
        # DeepSeekChatClient raises this for an unconfigured key.
        return True
    return False


def build_endpoints(
    config: ConfigManager | None = None,
    *,
    env: dict[str, str] | None = None,
) -> tuple[ModelEndpoint, ...]:
    """Resolve the configured chain against the environment.

    Links whose credentials are absent are dropped when marked ``optional`` and
    kept (so their explicit "not configured" error is visible) otherwise.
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
    raw = manager.get(SECTION, "chain", [])
    if not isinstance(raw, list) or not raw:
        raise ValueError("model_chain.chain must be a non-empty list")

    source = env if env is not None else os.environ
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
        deadline = (
            time.monotonic() + self.request_budget_seconds
            if self.request_budget_seconds
            else None
        )
        for endpoint in order:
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
                errors.append(f"{endpoint.model}: {reason}")
                if not should_escalate(exc):
                    # Content-level problem: the caller decides, and no other
                    # model is tried. Surface it unchanged.
                    self.breaker.record_success(endpoint.key)
                    raise
                self.breaker.record_failure(endpoint.key, reason[:200])
                logger.warning(
                    "model chain: %s (%s) failed -> %s",
                    endpoint.model, endpoint.name, reason[:200],
                )
                continue
            self.breaker.record_success(endpoint.key)
            self.last_endpoint = endpoint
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
                return clone
        raise KeyError(f"model {model!r} is not part of this chain")

    def snapshot(self) -> dict[str, Any]:
        return {
            "chain": [endpoint.describe() for endpoint in self.endpoints],
            "active_model": self.last_endpoint.model,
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
