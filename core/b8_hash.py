"""B8's single hashing entry point (§40 check 3, S-16).

§40's verification block greps for ``sha256(`` across B8's eleven packages and expects
**exactly one** site. This module gives **zero**, which is the same guarantee held one
notch tighter: the canonical form and the digest come from
`core.contracts.identifiers`, which is B2's, which is what B5 hashes with, which is what
B7's `core/simulation/determinism.py` delegates to. There is no second implementation to
drift because there is no first one, and
``test_exactly_one_hash_implementation`` (§35.2) asserts the stronger property.

The deviation from §40's letter is recorded in `docs/backend/B8_RESULTS.md`, and it is
the same deviation B7 recorded for S-11 — deliberately, so a reviewer comparing the two
parts finds one pattern rather than two.

Two things this module adds on top of B7's:

**The stored prefix.** §7 says every hash B8 stores is ``"sha256:"``-prefixed. B7 stores
bare hex. Both refer to the same bytes, and the prefix is what lets a reader of a
`gt_gate_eval` row tell a digest from an opaque identifier without consulting a schema.
:func:`digest` produces the prefixed form; :func:`raw_digest` the bare hex, for the
places that must line up byte-for-byte with a B5 ledger row or a B7 packet hash.

**Float normalisation before hashing.** ``-0.0 == 0.0`` is true and
``json.dumps(-0.0) != json.dumps(0.0)``, so a metric that arrives as negative zero
changes a hash without changing a number (E-16). ``NaN`` is refused outright rather than
normalised: a hash over a value that is not equal to itself is a hash nobody can
reproduce, and §0.2 would rather stop than record something unreproducible.

Pure: no clock, no network, no provider, no randomness.
"""

from __future__ import annotations

import json
import math
from typing import Any

from .contracts.identifiers import canonical, short_fingerprint, stable_hash

__all__ = [
    "HASH_PREFIX",
    "NotANumber",
    "canonical_json",
    "digest",
    "fp6",
    "hashable",
    "normalise_float",
    "raw_digest",
    "stored_hash",
    "strip_prefix",
]

#: §7's stored-hash prefix. One constant, so a reader and a writer cannot disagree.
HASH_PREFIX = "sha256:"


class NotANumber(ValueError):
    """A ``NaN`` reached a place that has to produce a reproducible value (E-15/E-16).

    Raised rather than substituted. A substituted ``0.0`` would hash cleanly and be
    wrong, and §0.2's rule is that a missing number stops a human while a fabricated one
    convinces them.
    """


def normalise_float(value: float) -> float:
    """``-0.0`` becomes ``0.0``; ``NaN`` raises; everything else is unchanged (E-16).

    Infinities pass through. They are extreme but reproducible, and a metric that is
    genuinely infinite is a fact worth recording rather than one worth hiding behind a
    refusal.
    """
    number = float(value)
    if math.isnan(number):
        raise NotANumber("NaN cannot be hashed reproducibly")
    return 0.0 if number == 0.0 else number


def hashable(value: Any) -> Any:
    """``value``'s canonical form with float edge cases normalised first.

    Walks containers and dataclasses itself before handing off, because
    :func:`canonical` reaches ``float`` values only after it has already turned the
    structure around them into JSON-ready form — and by then a ``-0.0`` deep inside a
    `LadderStep` has no separate opportunity to be fixed.
    """
    if isinstance(value, bool) or value is None or isinstance(value, (int, str)):
        return canonical(value)
    if isinstance(value, float):
        return normalise_float(value)
    if isinstance(value, (list, tuple)):
        return [hashable(item) for item in value]
    if isinstance(value, dict):
        return {str(key): hashable(item) for key, item in value.items()}
    reduced = canonical(value)
    # `canonical` turns a dataclass into a mapping and an enum into its value, so one
    # more pass over the *reduced* form catches the floats it exposed. The recursion
    # terminates because `canonical` of a mapping is a mapping of already-canonical
    # values, which the branches above handle without reaching this line again.
    if isinstance(reduced, (dict, list)):
        return hashable(reduced)
    if isinstance(reduced, float):
        return normalise_float(reduced)
    return reduced


def raw_digest(value: Any) -> str:
    """The 64-character hex digest of ``value``'s normalised canonical form.

    Byte-identical to B5's and B7's digest of the same content, which is what lets a B8
    approval cite a B7 packet hash and a B5 attempt-ledger row cite the same
    configuration.
    """
    return stable_hash(hashable(value))


def digest(value: Any) -> str:
    """§7's stored form: :func:`raw_digest` behind a ``"sha256:"`` prefix."""
    return HASH_PREFIX + raw_digest(value)


def strip_prefix(stored: str) -> str:
    """The bare hex of a stored hash, whether or not it carries the prefix.

    Comparisons cross the boundary constantly — a B7 packet hash arrives bare, a B8 row
    stores it prefixed — and a comparison that forgets is a mismatch that looks like
    tampering. One function, used on both sides.
    """
    text = str(stored)
    return text[len(HASH_PREFIX):] if text.startswith(HASH_PREFIX) else text


def stored_hash(value: str) -> str:
    """Normalize B7's bare digest to B8's prefixed stored form at the ledger seam."""
    text = str(value)
    if text.startswith(HASH_PREFIX) or len(text) != 64:
        return text
    try:
        int(text, 16)
    except ValueError:
        return text
    return HASH_PREFIX + text


def fp6(value: Any) -> str:
    """A six-character fingerprint for logs and event payloads (I7).

    Takes any value rather than only a string, for the same reason B7's does: the things
    B8 fingerprints are a failure reason, a leak-guard match location and a key, and
    forcing every call site to stringify first is how one of them ends up stringifying a
    key into a log line on the way.
    """
    return short_fingerprint(value if isinstance(value, str) else repr(hashable(value)))


def canonical_json(value: Any) -> str:
    """``value`` as the text a `*_json` column stores: sorted keys, no incidental spaces.

    Deliberately the *same* normalisation :func:`raw_digest` hashes, not a parallel one.
    A stored `disagreement_json` and the `result_hash` computed over the same seats have to
    agree about what the content was, and two serialisers — one for the column, one for the
    digest — is how they stop agreeing: a ``-0.0`` margin would round-trip through the
    column unchanged and change the hash, and the mismatch would read as tampering.

    A string passes through untouched, because a caller that has already serialised (a
    `citations_json` assembled elsewhere) must not be double-encoded into a JSON string
    containing JSON.
    """
    if isinstance(value, str):
        return value
    return json.dumps(hashable(value), sort_keys=True, separators=(",", ":"), default=str)
