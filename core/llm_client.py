"""Shared configured chat-model boundary for AlphaForge agents."""

from __future__ import annotations

import json
import os
import time
import uuid
from datetime import datetime, timezone
from typing import Protocol

import requests

from .provider_config import load_project_env

load_project_env()


def _env_float(name: str, default: float) -> float:
    try:
        value = float(os.getenv(name, ""))
    except ValueError:
        return default
    return value if value > 0 else default


def _env_int(name: str, default: int) -> int:
    try:
        value = int(os.getenv(name, ""))
    except ValueError:
        return default
    return value if value >= 0 else default


class ProviderResponseError(ValueError):
    """The gateway answered, but not with a usable completion.

    Distinct from a caller's own parsing/validation error: this means the
    *provider* did not deliver a complete answer (empty body, truncated reply,
    non-JSON envelope), which is a legitimate reason to try another model. It
    subclasses ``ValueError`` so existing callers keep working.
    """


class ChatModel(Protocol):
    provider: str
    model: str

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
        """Return model text or raise when the gateway cannot answer."""


class DeepSeekChatClient:
    """DeepSeek-compatible client using the repository's environment contract."""

    provider = "deepseek"

    #: Reasoning-style gateways spend part of ``max_tokens`` on hidden
    #: reasoning before emitting ``content``. A caller asking for 200 tokens
    #: therefore gets a truncated, unparseable answer even though the request
    #: succeeded. Floor every request so the visible answer has room.
    default_min_max_tokens = 1500

    #: Some gateways sit behind a bot-protection layer that rejects the default
    #: python-requests User-Agent with an HTML 403 before the API ever sees the
    #: request. Presenting a standard SDK agent avoids that false failure.
    default_user_agent = "openai-python/1.40.0"

    def __init__(
        self,
        *,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
        timeout: float | None = None,
        session: requests.Session | None = None,
        usage_writer: object | None = None,
        min_max_tokens: int | None = None,
        max_attempts: int | None = None,
        provider_name: str | None = None,
    ) -> None:
        self.api_key = api_key or os.getenv("DEEPSEEK_API_KEY")
        self.base_url = (
            base_url or os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com/v1")
        ).rstrip("/")
        self.model = model or os.getenv("DEEPSEEK_MODEL", "deepseek-chat")
        if provider_name:
            # Instance override so a non-DeepSeek gateway is labelled honestly
            # in usage rows instead of being recorded as "deepseek".
            self.provider = provider_name
        self.timeout = (
            timeout
            if timeout is not None
            else _env_float("DEEPSEEK_TIMEOUT_SECONDS", 120.0)
        )
        self.session = session or requests.Session()
        self.usage_writer = usage_writer
        #: The model name the *gateway* said it served, from the last parseable reply. Set
        #: because a gateway may quietly substitute one: `claude-opus-5-thinking` was requested
        #: and `claude-opus-5` came back, and a health check that reported the requested name as
        #: confirmed working would be reporting a model nobody had reached. Empty until a reply
        #: parses; never part of auth, routing or escalation.
        self.last_served_model = ""
        self.min_max_tokens = (
            min_max_tokens
            if min_max_tokens is not None
            else _env_int("DEEPSEEK_MIN_MAX_TOKENS", self.default_min_max_tokens)
        )
        self.max_attempts = max(
            1,
            max_attempts
            if max_attempts is not None
            else _env_int("DEEPSEEK_MAX_ATTEMPTS", 2),
        )

    @property
    def available(self) -> bool:
        return bool(self.api_key)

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
        if not self.api_key:
            raise RuntimeError(
                "DeepSeek gateway is unavailable: DEEPSEEK_API_KEY is not configured"
            )
        body = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": temperature,
            "max_tokens": max(max_tokens, self.min_max_tokens),
            **({"response_format": {"type": "json_object"}} if json_response else {}),
        }
        last_error: Exception | None = None
        for attempt in range(self.max_attempts):
            started = time.monotonic()
            try:
                return self._attempt(
                    body,
                    role=role,
                    trial_id=trial_id,
                    tier=tier,
                    started=started,
                    json_response=json_response,
                )
            except Exception as exc:
                last_error = exc
                self._record_failure(
                    exc, role=role, trial_id=trial_id, tier=tier, started=started
                )
                if attempt + 1 >= self.max_attempts or not _is_transient(exc):
                    raise
        raise last_error if last_error else RuntimeError("DeepSeek request failed")

    def _attempt(
        self,
        body: dict,
        *,
        role: str | None,
        trial_id: str | None,
        tier: str | None,
        started: float,
        json_response: bool = False,
    ) -> str:
        response = self.session.post(
            f"{self.base_url}/chat/completions",
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
                "Accept": "application/json",
                "User-Agent": self.default_user_agent,
            },
            json=body,
            timeout=self.timeout,
        )
        response.raise_for_status()
        try:
            payload = response.json()
        except ValueError as exc:
            raise ProviderResponseError(
                "model gateway returned a non-JSON body"
            ) from exc
        self.last_served_model = (
            str(payload.get("model") or "") if isinstance(payload, dict) else ""
        )
        try:
            choice = payload["choices"][0]
            content = choice["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise ProviderResponseError(
                "model gateway returned an invalid chat response"
            ) from exc
        if not isinstance(content, str) or not content.strip():
            raise ProviderResponseError("model gateway returned an empty response")
        if isinstance(choice, dict) and choice.get("finish_reason") == "length":
            # Truncated output is indistinguishable from a malformed answer for
            # every structured caller, so surface it as a provider failure and
            # let the router fall back instead of returning a partial answer.
            raise ProviderResponseError(
                "model gateway truncated the response before it finished "
                "(finish_reason=length)"
            )
        text = content.strip()
        if json_response:
            # Not every gateway honours json_object mode. Some wrap the object
            # in a markdown fence; some surround it with prose. The caller asked
            # for one JSON object, so normalize that here rather than making
            # every caller re-learn each gateway's habits.
            text = _extract_json_object(text)
        self._record_usage(
            payload, role=role, trial_id=trial_id, tier=tier, started=started
        )
        return text

    def _record_usage(
        self,
        payload: dict,
        *,
        role: str | None,
        trial_id: str | None,
        tier: str | None,
        started: float | None = None,
    ) -> None:
        if self.usage_writer is None:
            return
        from storage.trial_record_storage import LLMUsageEvent

        usage = payload.get("usage")
        usage = usage if isinstance(usage, dict) else {}
        event_id = payload.get("id")
        if not isinstance(event_id, str) or not event_id:
            event_id = uuid.uuid4().hex
        cost = usage.get("cost")
        if isinstance(cost, bool) or not isinstance(cost, (int, float)):
            cost = None
        event = LLMUsageEvent(
            event_id=event_id,
            trial_id=trial_id,
            role=role,
            provider=self.provider,
            model=self.model,
            tier=tier,
            prompt_tokens=_optional_int(usage.get("prompt_tokens")),
            completion_tokens=_optional_int(usage.get("completion_tokens")),
            total_tokens=_optional_int(usage.get("total_tokens")),
            monetary_cost=float(cost) if cost is not None else None,
            timestamp=datetime.now(timezone.utc).isoformat(),
            request_id=payload.get("id") if isinstance(payload.get("id"), str) else None,
            status="success",
            latency_ms=_elapsed_ms(started),
        )
        self.usage_writer.log_llm_usage(event)

    def _record_failure(
        self,
        error: Exception,
        *,
        role: str | None,
        trial_id: str | None,
        tier: str | None,
        started: float | None,
    ) -> None:
        if self.usage_writer is None:
            return
        from storage.trial_record_storage import LLMUsageEvent

        try:
            self.usage_writer.log_llm_usage(
                LLMUsageEvent(
                    event_id=uuid.uuid4().hex,
                    trial_id=trial_id,
                    role=role,
                    provider=self.provider,
                    model=self.model,
                    tier=tier,
                    prompt_tokens=None,
                    completion_tokens=None,
                    total_tokens=None,
                    monetary_cost=None,
                    timestamp=datetime.now(timezone.utc).isoformat(),
                    status="failure",
                    latency_ms=_elapsed_ms(started),
                    error_type=type(error).__name__,
                )
            )
        except Exception:  # observability must never break the call path
            pass


def _extract_json_object(text: str) -> str:
    """Return the single JSON object in ``text``, unwrapping fences and prose.

    Callers that asked for ``json_object`` mode get exactly one object back. If
    nothing parseable is found the text is returned unchanged, so the caller's
    own validation still reports the real problem.
    """
    if _parses_as_json(text):
        return text

    fenced = _fenced_blocks(text)
    for block in fenced:
        if _parses_as_json(block):
            return block

    # Prose-wrapped object: take the widest balanced {...} span that parses.
    start = text.find("{")
    while start != -1:
        end = text.rfind("}")
        while end > start:
            candidate = text[start : end + 1]
            if _parses_as_json(candidate):
                return candidate
            end = text.rfind("}", start, end)
        start = text.find("{", start + 1)
    return text


def _fenced_blocks(text: str) -> list[str]:
    """Contents of every ``` fenced block, outermost first."""
    blocks: list[str] = []
    lines = text.splitlines()
    buffer: list[str] | None = None
    for line in lines:
        if line.strip().startswith("```"):
            if buffer is None:
                buffer = []
            else:
                blocks.append("\n".join(buffer).strip())
                buffer = None
            continue
        if buffer is not None:
            buffer.append(line)
    if buffer:
        blocks.append("\n".join(buffer).strip())
    return [block for block in blocks if block]


def _parses_as_json(text: str) -> bool:
    try:
        return isinstance(json.loads(text), (dict, list))
    except (ValueError, TypeError):
        return False


def _elapsed_ms(started: float | None) -> int | None:
    if started is None:
        return None
    return int((time.monotonic() - started) * 1000)


def _is_transient(error: Exception) -> bool:
    """Only retry failures a second attempt could plausibly survive."""
    if isinstance(error, (requests.Timeout, requests.ConnectionError)):
        return True
    status = getattr(getattr(error, "response", None), "status_code", None)
    return isinstance(status, int) and (status == 429 or 500 <= status < 600)


def _optional_int(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value
