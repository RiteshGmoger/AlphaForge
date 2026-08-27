"""Shared cloud-primary provider stack for AlphaForge's LLM callers.

This is glue, not a second router: it owns no credentials, no HTTP, and no
tier ordering. It builds the handler mapping that :class:`core.model_routing.
LLMRouter` expects from the cloud model chain and the one
:class:`ollama.OllamaManager`, so every caller gets the same policy:

    cloud model chain (reasoning) -> Ollama (local) -> deterministic fallback

The ``reasoning`` tier is itself an ordered chain of validated cloud models
(:mod:`core.model_chain`): one model per healthy request, escalating to the next
only after a genuine provider/model failure. Callers never name a model.

Callers that already accept an injected model keep doing so; this stack is the
default they fall back to when nothing is injected.
"""

from __future__ import annotations

import logging
from typing import Any, Callable, Mapping

from .llm_client import DeepSeekChatClient
from .model_routing import LOCAL, REASONING, LLMRouter, RoutingResult

logger = logging.getLogger(__name__)


def build_default_cloud_client(usage_writer: Any | None = None) -> Any:
    """The configured cloud model chain, or a single client if none resolves.

    Falling back to :class:`DeepSeekChatClient` keeps a misconfigured chain from
    taking the whole reasoning tier offline.
    """
    try:
        from .model_chain import build_chain

        return build_chain(usage_writer=usage_writer)
    except Exception as exc:
        logger.warning(
            "model chain unavailable (%s: %s); using the single configured client",
            type(exc).__name__, exc,
        )
        return DeepSeekChatClient(usage_writer=usage_writer)


class ProviderStack:
    """Route one prompt through the repository's configured providers."""

    def __init__(
        self,
        *,
        deepseek: Any | None = None,
        ollama: Any | None = None,
        router: LLMRouter | None = None,
        usage_writer: Any | None = None,
    ) -> None:
        if deepseek is None:
            deepseek = build_default_cloud_client(usage_writer)
        elif usage_writer is not None and getattr(deepseek, "usage_writer", None) is None:
            deepseek.usage_writer = usage_writer
        self.deepseek = deepseek
        self.ollama = ollama
        self.router = router or LLMRouter()
        self._usage_writer = usage_writer

    @property
    def usage_writer(self) -> Any | None:
        """Writer for router-owned rows.

        Read through to the DeepSeek client so a writer attached to that client
        after this stack was built (the generator wires it once a Memory Bank
        exists) still records Ollama attempts and fallbacks.
        """
        return self._usage_writer or getattr(self.deepseek, "usage_writer", None)

    @usage_writer.setter
    def usage_writer(self, value: Any | None) -> None:
        self._usage_writer = value

    @property
    def cloud(self) -> Any:
        """The cloud provider for this stack (a model chain or single client)."""
        return self.deepseek

    def pinned_cloud(self, role: str) -> Any:
        """A single-model cloud client for a role that must not escalate.

        Second Opinion depends on two *independent* providers. If its cloud side
        silently escalated to another cloud model, "both providers agreed" would
        stop meaning what it says, so that role gets one fixed model.
        """
        pinned = getattr(self.deepseek, "pinned_endpoint", None)
        single = getattr(self.deepseek, "single", None)
        if callable(pinned) and callable(single):
            return single(pinned(role).model)
        return self.deepseek

    @property
    def deepseek_available(self) -> bool:
        return bool(self.deepseek is not None and getattr(self.deepseek, "available", True))

    @property
    def ollama_available(self) -> bool:
        return bool(self.ollama is not None and getattr(self.ollama, "is_available", False))

    @property
    def any_available(self) -> bool:
        return self.deepseek_available or self.ollama_available

    def route(
        self,
        *,
        role: str,
        system_prompt: str,
        user_prompt: str,
        max_tokens: int = 900,
        temperature: float = 0.2,
        json_response: bool = False,
        trial_id: str | None = None,
        algorithmic_fallback: Callable[[], str] | None = None,
    ) -> RoutingResult:
        """Return the first usable provider answer, DeepSeek attempted first."""
        handlers: dict[str, Callable[[], str | None]] = {}
        models: dict[str, str | None] = {}
        self_reporting: set[str] = set()

        if self.deepseek is not None:
            # Registered even without a key: the client raises its own explicit
            # "not configured" error, which is both a clearer failure than "no
            # handlers" and the auth-failure case the policy wants to fall back
            # from. It raises before any HTTP call, so this costs nothing.
            handlers[REASONING] = lambda: self.deepseek.complete(
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                temperature=temperature,
                max_tokens=max_tokens,
                json_response=json_response,
                role=role,
                trial_id=trial_id,
                tier=REASONING,
            )
            models[REASONING] = getattr(self.deepseek, "model", None)
            # The DeepSeek client writes its own success/failure rows when it
            # has a writer; let it, so usage is not double-counted.
            if getattr(self.deepseek, "usage_writer", None) is not None:
                self_reporting.add(REASONING)

        if self.ollama_available:
            handlers[LOCAL] = lambda: self.ollama.generate(
                user_prompt,
                system_prompt,
                temperature=temperature,
                max_tokens=max_tokens,
            )
            models[LOCAL] = getattr(self.ollama, "model", None)

        result = self.router.route(
            role,
            handlers=handlers,
            algorithmic_fallback=algorithmic_fallback,
            usage_writer=self.usage_writer,
            trial_id=trial_id,
            self_reporting_tiers=frozenset(self_reporting),
            models=models,
        )
        if result.selected_tier == REASONING:
            # Report the model that actually answered, which may be a later link
            # in the chain than the configured primary.
            answered = getattr(self.deepseek, "model", None)
            if answered and answered != models.get(REASONING):
                result = result.with_model(answered)
        return result

    def snapshot(self) -> Mapping[str, Any]:
        """Credential-free description of what this stack can currently reach."""
        snapshot: dict[str, Any] = {
            "cloud_available": self.deepseek_available,
            "cloud_model": getattr(self.deepseek, "model", None),
            # Legacy key names kept so existing callers/tests keep working.
            "deepseek_available": self.deepseek_available,
            "deepseek_model": getattr(self.deepseek, "model", None),
            "ollama_available": self.ollama_available,
            "ollama_model": getattr(self.ollama, "model", None),
            "routing": self.router.config.snapshot(),
        }
        chain = getattr(self.deepseek, "snapshot", None)
        if callable(chain) and hasattr(self.deepseek, "endpoints"):
            snapshot["cloud_chain"] = chain()
        return snapshot
