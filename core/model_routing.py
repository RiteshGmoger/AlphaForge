"""Module 5.3: per-role model-tier configuration over existing providers.

Provider policy (single source of truth for every real LLM caller):

    DeepSeek (REASONING) -> Ollama (LOCAL) -> caller's deterministic fallback

``REASONING`` means the configured DeepSeek gateway, ``LOCAL`` means Ollama.
A role may prefer ``LOCAL`` only when it is a declared local-only exception
(see ``LOCAL_ONLY_ROLES``); every other role attempts DeepSeek first even if
its configured tier says otherwise, because a stale config value must not
silently downgrade a caller to the weaker provider.
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Callable, Mapping

from .config.config_manager import ConfigManager

REASONING = "reasoning"
LOCAL = "local"
DEFAULT = "default"
VALID_TIERS = frozenset({REASONING, LOCAL, DEFAULT})

#: Roles that are deliberately allowed to try Ollama before DeepSeek. Only add
#: a role here with a written reason -- everything else is DeepSeek-primary.
LOCAL_ONLY_ROLES: frozenset[str] = frozenset()

CONFIRMED_AGENT_ROLES = (
    "critic_ai",
    "defender_ai",
    "explainer_ai",
    "leakage_bias_detector",
)
EXISTING_LLM_CALLER_ROLES = (
    "template_generator",
    "template_validator",
    "consultant_chat",
    "judge_ai",
    "self_evolution_code_generator",
    "second_opinion_ensemble",
)

# Every role is DeepSeek-primary. Tiers stay configurable so a future
# local-only exception can be expressed, but LLMRouter enforces the
# DeepSeek-first order for any role outside LOCAL_ONLY_ROLES.
DEFAULT_ROLE_TIERS = {
    "critic_ai": REASONING,
    "defender_ai": REASONING,
    "explainer_ai": REASONING,
    "leakage_bias_detector": REASONING,
    "template_generator": REASONING,
    "template_validator": REASONING,
    "consultant_chat": REASONING,
    "judge_ai": REASONING,
    "self_evolution_code_generator": REASONING,
    "second_opinion_ensemble": REASONING,
}

#: Provider name recorded in observability for each tier.
TIER_PROVIDERS = {REASONING: "deepseek", LOCAL: "ollama", "algorithmic": "algorithmic"}


class RoutingUnavailableError(RuntimeError):
    """Raised after the configured tier and existing fallbacks are exhausted."""


class RoleRoutingConfig:
    """Validated view of the central ConfigManager model-routing section."""

    section = "model_routing"

    def __init__(self, config: ConfigManager | None = None) -> None:
        self.config = config or ConfigManager()
        if self.config.get_section(self.section) is None:
            self.config.add_section(
                self.section,
                {
                    "default_tier": DEFAULT,
                    "roles": dict(DEFAULT_ROLE_TIERS),
                },
                "Per-role preferred model tier; credentials remain provider-owned.",
            )
        self._validate_section()
        self._normalize_local_preferences()

    def _normalize_local_preferences(self) -> list[str]:
        """Repair persisted configs that still prefer Ollama for a role.

        Older configs were written when several roles defaulted to ``LOCAL``.
        Leaving those values in place would keep the stored policy disagreeing
        with the DeepSeek-primary policy the router enforces, so rewrite them.
        """
        roles = self._roles()
        repaired = [
            role
            for role, tier in roles.items()
            if tier == LOCAL and role not in LOCAL_ONLY_ROLES
        ]
        if repaired:
            for role in repaired:
                roles[role] = REASONING
            self.config.set(self.section, "roles", roles)
        return repaired

    def resolve(self, role: str) -> str:
        if not isinstance(role, str) or not role.strip():
            raise ValueError("role must be a non-empty string")
        roles = self._roles()
        tier = roles.get(role, self.config.get(self.section, "default_tier", DEFAULT))
        return self._validate_tier(tier)

    def set_role_tier(self, role: str, tier: str) -> None:
        if not isinstance(role, str) or not role.strip():
            raise ValueError("role must be a non-empty string")
        validated = self._validate_tier(tier)
        roles = self._roles()
        roles[role] = validated
        self.config.set(self.section, "roles", roles)

    def snapshot(self) -> dict[str, object]:
        return {
            "default_tier": self._validate_tier(
                self.config.get(self.section, "default_tier", DEFAULT)
            ),
            "roles": dict(sorted(self._roles().items())),
            "valid_tiers": sorted(VALID_TIERS),
        }

    def _roles(self) -> dict[str, str]:
        roles = self.config.get(self.section, "roles", {})
        if not isinstance(roles, dict):
            raise ValueError("model_routing.roles must be an object")
        return dict(roles)

    def _validate_section(self) -> None:
        self._validate_tier(
            self.config.get(self.section, "default_tier", DEFAULT)
        )
        for role, tier in self._roles().items():
            if not isinstance(role, str) or not role.strip():
                raise ValueError("model_routing role names must be non-empty strings")
            self._validate_tier(tier)

    @staticmethod
    def _validate_tier(tier: object) -> str:
        if not isinstance(tier, str) or tier not in VALID_TIERS:
            raise ValueError(
                f"model tier must be one of {sorted(VALID_TIERS)}, got {tier!r}"
            )
        return tier


@dataclass(frozen=True)
class RoutingResult:
    text: str
    role: str
    preferred_tier: str
    selected_tier: str
    fallback_used: bool
    attempted_tiers: tuple[str, ...]
    errors: tuple[str, ...]
    #: Tier that failed immediately before the one that answered, or None.
    fallback_from_tier: str | None = None
    #: Per-tier wall-clock milliseconds, in attempt order.
    latencies_ms: tuple[int, ...] = ()
    #: Model that answered. For the reasoning tier this is the chain link that
    #: succeeded, which may not be the configured primary.
    model: str | None = None

    @property
    def provider(self) -> str:
        return TIER_PROVIDERS.get(self.selected_tier, self.selected_tier)

    def with_model(self, model: str | None) -> "RoutingResult":
        return replace(self, model=model)


class LLMRouter:
    """Order existing provider handlers according to the provider policy.

    DeepSeek (``REASONING``) is attempted first for every role that is not a
    declared local-only exception; Ollama (``LOCAL``) is the secondary; the
    caller's ``algorithmic_fallback`` is last.
    """

    def __init__(self, config: RoleRoutingConfig | None = None) -> None:
        self.config = config or RoleRoutingConfig()

    def route(
        self,
        role: str,
        *,
        handlers: Mapping[str, Callable[[], str | None]],
        algorithmic_fallback: Callable[[], str] | None = None,
        usage_writer: object | None = None,
        trial_id: str | None = None,
        self_reporting_tiers: frozenset[str] = frozenset(),
        models: Mapping[str, str | None] | None = None,
    ) -> RoutingResult:
        """Try each tier in policy order and return the first usable answer.

        ``self_reporting_tiers`` names tiers whose provider client already
        writes its own usage events (the DeepSeek client does when it has a
        writer), so the router does not duplicate those rows.
        """
        preferred = self.config.resolve(role)
        order = self._order(role, preferred)
        attempted: list[str] = []
        errors: list[str] = []
        latencies: list[int] = []
        for tier in order:
            handler = handlers.get(tier)
            if handler is None:
                continue
            attempted.append(tier)
            started = time.monotonic()
            failure: str | None = None
            value: str | None = None
            try:
                value = handler()
            except Exception as exc:
                failure = f"{type(exc).__name__}: {exc}"
                errors.append(f"{tier}: {failure}")
            elapsed = int((time.monotonic() - started) * 1000)
            latencies.append(elapsed)
            if failure is None and isinstance(value, str) and value.strip():
                fallback_from = attempted[-2] if len(attempted) > 1 else None
                self._log(
                    usage_writer, role, tier, trial_id, self_reporting_tiers, models,
                    status="success", latency_ms=elapsed, error_type=None,
                    fallback_from=TIER_PROVIDERS.get(fallback_from) if fallback_from else None,
                )
                return RoutingResult(
                    value.strip(),
                    role,
                    preferred,
                    tier,
                    tier != order[0],
                    tuple(attempted),
                    tuple(errors),
                    fallback_from,
                    tuple(latencies),
                    (models or {}).get(tier),
                )
            if failure is None:
                failure = "unavailable or empty response"
                errors.append(f"{tier}: {failure}")
            self._log(
                usage_writer, role, tier, trial_id, self_reporting_tiers, models,
                status="failure", latency_ms=elapsed,
                error_type=failure.split(":", 1)[0], fallback_from=None,
            )

        if algorithmic_fallback is not None:
            attempted.append("algorithmic")
            value = algorithmic_fallback()
            if not isinstance(value, str) or not value.strip():
                raise RoutingUnavailableError(
                    "algorithmic fallback returned an empty response"
                )
            return RoutingResult(
                value.strip(),
                role,
                preferred,
                "algorithmic",
                True,
                tuple(attempted),
                tuple(errors),
                attempted[-2] if len(attempted) > 1 else None,
                tuple(latencies),
            )
        raise RoutingUnavailableError(
            f"no model route available for role {role!r}; "
            + ("; ".join(errors) if errors else "no handlers configured")
        )

    @staticmethod
    def _log(
        usage_writer: object | None,
        role: str,
        tier: str,
        trial_id: str | None,
        self_reporting_tiers: frozenset[str],
        models: Mapping[str, str | None] | None,
        *,
        status: str,
        latency_ms: int,
        error_type: str | None,
        fallback_from: str | None,
    ) -> None:
        if usage_writer is None or tier in self_reporting_tiers:
            return
        from storage.trial_record_storage import LLMUsageEvent

        try:
            usage_writer.log_llm_usage(
                LLMUsageEvent(
                    event_id=uuid.uuid4().hex,
                    trial_id=trial_id,
                    role=role,
                    provider=TIER_PROVIDERS.get(tier, tier),
                    model=(models or {}).get(tier),
                    tier=tier,
                    prompt_tokens=None,
                    completion_tokens=None,
                    total_tokens=None,
                    monetary_cost=None,
                    timestamp=datetime.now(timezone.utc).isoformat(),
                    status=status,
                    latency_ms=latency_ms,
                    error_type=error_type,
                    fallback_from=fallback_from,
                )
            )
        except Exception:  # observability must never break the call path
            pass

    @staticmethod
    def _order(role: str, preferred: str) -> tuple[str, str]:
        # A stale or mistaken LOCAL preference must not silently downgrade a
        # caller to Ollama; only declared local-only roles may go local first.
        if preferred == LOCAL and role in LOCAL_ONLY_ROLES:
            return (LOCAL, REASONING)
        return (REASONING, LOCAL)
