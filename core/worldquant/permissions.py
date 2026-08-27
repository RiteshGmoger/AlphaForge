"""Fetch and assert documented WorldQuant authentication permissions."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger(__name__)
AUTHENTICATION_URL = "https://api.worldquantbrain.com/authentication"
MULTI_SIMULATION = "MULTI_SIMULATION"


class PermissionFetchError(RuntimeError):
    pass


class MultiSimulationUnavailable(PermissionError):
    pass


@dataclass(frozen=True)
class Permissions:
    values: tuple[str, ...]
    user_id: str | None = None
    token_expiry: int | None = None

    def __contains__(self, permission: str) -> bool:
        return permission in self.values


def fetch(session: Any) -> Permissions:
    response = session.get(AUTHENTICATION_URL)
    if response.status_code != 200:
        raise PermissionFetchError(f"GET /authentication returned HTTP {response.status_code}")
    payload = response.json()
    values = payload.get("permissions", ())
    if not isinstance(values, (list, tuple)):
        raise PermissionFetchError("GET /authentication returned invalid permissions")
    user = payload.get("user") or {}
    token = payload.get("token") or {}
    return Permissions(tuple(str(value) for value in values), user.get("id"), token.get("expiry"))


def has_multi_simulation(permissions: Permissions | tuple[str, ...] | list[str] | dict[str, Any]) -> bool:
    if isinstance(permissions, Permissions):
        values = permissions.values
    elif isinstance(permissions, dict):
        values = permissions.get("permissions", ())
    else:
        values = permissions
    return MULTI_SIMULATION in values


def assert_multi_simulation(permissions: Permissions | tuple[str, ...] | list[str] | dict[str, Any]) -> None:
    if not has_multi_simulation(permissions):
        raise MultiSimulationUnavailable(
            "MULTI_SIMULATION permission is absent; disable batch submission and use the documented single-simulation path"
        )


def check_multi_simulation_at_startup(session: Any) -> Permissions | None:
    """Assert `MULTI_SIMULATION` at startup, degrading loudly rather than silently.

    B1 §6 requires the assertion to actually run: the permission is present today
    [ACCOUNT] but a tier change can revoke it (`2.md:4339`), and B7 must then fall
    back to single submission. A degradation is logged at WARNING; it never
    interrupts an existing session, because losing batch capability is not a reason
    to refuse all work. Returns None when `/authentication` could not be read.
    """
    try:
        permissions = fetch(session)
    except Exception as exc:  # a permission read must never break authentication
        logger.warning("Could not read WorldQuant permissions (%s); batch submission "
                       "capability is UNKNOWN and must not be assumed", type(exc).__name__)
        return None
    if not has_multi_simulation(permissions):
        logger.warning("DEGRADED: %s is absent from permissions[]. Batch/multisim "
                       "submission is unavailable; only the single-simulation path may "
                       "be used (2.md:4339 — a tier change can revoke it).", MULTI_SIMULATION)
    else:
        logger.info("%s permission confirmed; batch submission is available.", MULTI_SIMULATION)
    return permissions
