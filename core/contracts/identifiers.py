"""Typed identifiers and deterministic content hashes for B2 contracts."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, is_dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from typing import Any, Mapping, NewType

ProgramId = NewType("ProgramId", str)
HypothesisId = NewType("HypothesisId", str)
CandidateId = NewType("CandidateId", str)
CampaignId = NewType("CampaignId", str)
PacketId = NewType("PacketId", str)
EventId = NewType("EventId", str)
CommandId = NewType("CommandId", str)


def canonical(value: Any) -> Any:
    """Reduce a value to a JSON-canonical form with no address-dependent parts.

    A default ``repr`` embeds the object's memory address, which would make the
    same content hash differently between runs. Anything not reducible raises.
    """
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, Enum):
        return canonical(value.value)
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, (bytes, bytearray)):
        return value.hex()
    if is_dataclass(value) and not isinstance(value, type):
        return canonical(asdict(value))
    if isinstance(value, Mapping):
        return {str(key): canonical(item) for key, item in value.items()}
    if isinstance(value, (set, frozenset)):
        return sorted(canonical(item) for item in value)
    if isinstance(value, (list, tuple)):
        return [canonical(item) for item in value]
    raise TypeError(f"value of type {type(value).__name__} is not hashable content")


def stable_hash(value: Any) -> str:
    """Return SHA-256 over canonical JSON without executing or persisting data."""
    encoded = json.dumps(canonical(value), sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def short_fingerprint(value: str) -> str:
    """Return the six-character non-secret fingerprint permitted by invariant I7."""
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:6]


__all__ = [
    "ProgramId", "HypothesisId", "CandidateId", "CampaignId", "PacketId", "EventId", "CommandId",
    "canonical", "stable_hash", "short_fingerprint",
]
