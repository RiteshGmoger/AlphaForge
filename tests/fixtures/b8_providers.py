"""§3.2's row: "a fake provider chain with per-key 403/429 behaviour, so no security test needs a
network" — plus the five read-model delegates B8's provider composes.

Two halves, one reason to be one file: both are stand-ins for something outside B8 that a test must
not really call. The first is an LLM gateway; the second is four other parts of this system. Neither
half imports a network client, a store or a GUI module, which is the whole point — importing
`gui.alphaforge_ui.fixtures` for its DTOs would pull `tkinter` and the entire desktop app into a
backend test run.

**The provider chain.** :class:`FakeProviderChain` answers per key: a key in `forbidden` gets a `403`,
one in `throttled` gets a `429` with a `Retry-After`, everything else succeeds. Behaviour is keyed by
the *fingerprint*, never by the key material (I7), and every call is recorded so a test can assert
what a backoff actually did rather than that it "worked".

**The read-model delegates.** :func:`delegates` returns the five callables
`core.readmodels.readmodel_ledger.provider_for` expects, each producing a real DTO from
`core/contracts/dtos.py` with its default `mock_marker` left in place. That default is load-bearing in
the tests: `RealReadModelProvider` must erase it, and a delegate that handed over an already-blank
marker would make that assertion vacuous.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Mapping

from core.contracts.dtos import (
    ControlTowerDTO, EvidencePacketDTO, HypothesisWorkspaceDTO, QuartermasterDTO,
    SimulationCampaignDTO,
)

__all__ = [
    "DEFAULT_RETRY_AFTER",
    "FakeProviderChain",
    "ProviderReply",
    "delegates",
    "fingerprint_of",
]

#: The `Retry-After` a throttled key answers with. A number, and a fixed one: a fixture that varied it
#: would make a backoff test assert against a value the test itself chose at random.
DEFAULT_RETRY_AFTER = 30


def fingerprint_of(key: str) -> str:
    """Six hex characters standing for a key's fingerprint, without hashing anything.

    Deliberately not a real digest. These fixtures never hold key material — the arguments below are
    already fingerprints — and a helper that hashed a secret would be a place a secret could be passed
    in and then logged by a failing assertion.
    """
    return str(key)[-6:].rjust(6, "0")


@dataclass(frozen=True)
class ProviderReply:
    """One reply from the fake chain: a status, a body, and the headers a caller must read."""

    status: int
    body: str = ""
    headers: Mapping[str, str] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return self.status == 200


@dataclass
class FakeProviderChain:
    """A chain of keys with per-key `403`/`429` behaviour and a record of every call.

    `calls` is a list of `(fingerprint, status)` in the order they happened, which is what makes a
    failover test able to assert *the order* keys were tried in. A fake that only counted would pass
    for an implementation that retried the dead key three times before moving on.
    """

    forbidden: frozenset[str] = frozenset()
    throttled: frozenset[str] = frozenset()
    calls: list[tuple[str, int]] = field(default_factory=list)

    def ask(self, fingerprint: str, prompt: str = "") -> ProviderReply:
        """One call against one key. Never raises — a status is a fact, not an exception."""
        found = str(fingerprint)
        if found in self.forbidden:
            reply = ProviderReply(403, "forbidden", {"x-key-state": "DISABLED"})
        elif found in self.throttled:
            reply = ProviderReply(
                429, "throttled", {"Retry-After": str(DEFAULT_RETRY_AFTER)}
            )
        else:
            reply = ProviderReply(200, f"answered:{len(str(prompt))}")
        self.calls.append((found, reply.status))
        return reply

    def statuses(self) -> tuple[int, ...]:
        return tuple(status for _, status in self.calls)


def delegates(**overrides: Callable[..., Any]) -> dict[str, Callable[..., Any]]:
    """The five delegate callables `provider_for` wires in, each returning a defaulted DTO.

    `overrides` replaces one by name, for the test that needs a specific field on a delegated DTO. The
    defaults are deliberately empty DTOs: a delegate's *content* is B3's, B7's and the entity store's
    business, and a read-model test asserting on it would be testing those parts through B8.
    """
    built: dict[str, Callable[..., Any]] = {
        "control_tower": lambda: ControlTowerDTO(),
        "workspace": lambda hypothesis_id="hyp-fixture": HypothesisWorkspaceDTO(),
        "simulation_campaign": lambda campaign_id="campaign-fixture": SimulationCampaignDTO(
            campaign_id=str(campaign_id)
        ),
        "quartermaster": lambda: QuartermasterDTO(),
        "evidence_packet": lambda packet_id="packet-child-01": EvidencePacketDTO(
            packet_id=str(packet_id)
        ),
    }
    built.update(overrides)
    return built
