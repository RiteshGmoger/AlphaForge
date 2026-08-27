"""Canonical B6 serialisation and content-addressed snapshot helpers.

**The only hash implementation in B6.** S-11/SEC-15 require exactly one
``sha256(`` call site across ``core/fields/`` and ``core/scouts/``; every other
module hashes by calling into this file. Two implementations drift, and a drifted
hash turns "replay reproduces the run" into a claim nobody can check.

Canonicalisation matches B5 §6.6 byte for byte:
``json.dumps(sort_keys=True, separators=(",", ":"))``.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, is_dataclass
from typing import Any, Iterable

#: The material a snapshot hash is taken over (B6_EXPANDED §5.4), in a fixed order.
HASH_MATERIAL_KEYS: tuple[str, ...] = (
    "field_id", "type", "coverage", "turnover", "user_count", "alpha_count",
    "pyramid_multiplier", "dataset", "category", "subcategory",
)

#: Length of an I7 fingerprint. Log the fingerprint, never the value (S-2).
FP6_LENGTH = 6


def canonical_json(value: Any) -> str:
    """Deterministic serialisation shared by every hash B6 takes."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def _digest(payload: bytes) -> str:
    """The single hash call site in B6 (S-11)."""
    return hashlib.sha256(payload).hexdigest()


def content_hash(value: Any) -> str:
    return _digest(canonical_json(value).encode("utf-8"))


def bytes_hash(value: bytes) -> str:
    return _digest(value)


def text_hash(value: str) -> str:
    return _digest(value.encode("utf-8"))


def fp6(value: str) -> str:
    """A 6-char fingerprint of an already-computed hash, or of a raw string.

    Untrusted bytes must never ride an audit channel verbatim (§10), so callers
    fingerprint first and log the fingerprint.
    """
    candidate = str(value)
    digest = candidate if _looks_hex(candidate) else text_hash(candidate)
    return digest[:FP6_LENGTH]


def _looks_hex(value: str) -> bool:
    return len(value) >= FP6_LENGTH and all(char in "0123456789abcdef" for char in value.lower())


def field_hash_material(field: Any) -> dict[str, Any]:
    if is_dataclass(field) and not isinstance(field, type):
        field = asdict(field)
    return {key: field.get(key) for key in HASH_MATERIAL_KEYS}


def snapshot_hash(fields: Iterable[Any]) -> str:
    """Content identity of a catalogue pin.

    Sorted before hashing, so two ingests of the same catalogue in a different
    page order produce the same hash (test 52).
    """
    material = sorted((field_hash_material(item) for item in fields), key=lambda row: str(row["field_id"]))
    return content_hash(material)


def stage_hash(input_ids: Iterable[str], output_ids: Iterable[str]) -> str:
    """Per-stage determinism witness over ``(sorted input ids, sorted output ids)``."""
    return content_hash({"input": sorted(str(item) for item in input_ids), "output": sorted(str(item) for item in output_ids)})


def run_hash(snapshot_hash_value: str, rule_book_version: str, hypothesis_text_hash: str, config_hash: str) -> str:
    return content_hash({
        "snapshot_hash": snapshot_hash_value,
        "rule_book_version": rule_book_version,
        "hypothesis_text_hash": hypothesis_text_hash,
        "config_hash": config_hash,
    })


def prompt_hash(*, model: str, template_hash: str, candidates: Iterable[tuple[str, str]], constraints: Any) -> str:
    """§22's model-call idempotency key.

    Covers the model id, the prompt template, the wrapped candidate set (ids plus
    description hashes, sorted) and the constraint values, so identical inputs make
    zero extra model calls.
    """
    material = {
        "model": model,
        "template_hash": template_hash,
        "candidates": sorted([str(field_id), str(description_hash)] for field_id, description_hash in candidates),
        "constraints": constraints if isinstance(constraints, (dict, list, tuple, str, int, float, type(None))) else canonical_json(constraints),
    }
    return content_hash(material)
