"""The single canonicalisation and hashing entry point for B7 (S-11).

Three rules shape this module.

**It is pure.** No clock, no database, no filesystem, no randomness, no network.
Every hash B7 stores — a `batch_hash`, an `idempotency_key`, a `packet_hash` — is
recomputed on replay (`B7_EXPANDED.md` §24 step 11) and compared byte for byte, so
anything that could differ between two runs of the same input cannot appear here.

**It hashes nothing itself.** The canonical form and the digest come from
`core.contracts.identifiers`, which is B2's and is already what B5 hashes with. S-11
asks for exactly one `sha256(` call site across B7's modules; delegating gives *zero*,
which is the same guarantee held one level tighter — there is no second
implementation to drift because there is no first one. `test_single_hash_implementation`
asserts the stronger property, and the deviation from S-11's letter is recorded in
`docs/backend/B7_RESULTS.md`.

**It never raises a verdict.** A mismatch is a fact this module reports
(:func:`matches`); deciding that the fact is a `DETERMINISM_VIOLATION` belongs to the
caller, because the caller is the one that also has to quarantine the artefact. Keeping
the raise out of here is also what keeps this module a leaf: `errors.py` scrubs its
messages through `redaction.py`, `redaction.py` fingerprints through this file, and a
raise from here would close that loop into an import cycle.
"""

from __future__ import annotations

from typing import Any, Iterable, Sequence

from ..contracts.identifiers import canonical, short_fingerprint, stable_hash

#: Length of a logged fingerprint. Six hex characters identify a value across two log
#: lines without carrying the value, which is the whole of I7's logging rule.
FINGERPRINT_CHARS = 6


def canonical_form(value: Any) -> Any:
    """The JSON-ready form of ``value``: sorted keys, enums by value, no ``float`` drift.

    Exposed separately from :func:`digest` so a test can assert what was hashed rather
    than only that two hashes agree.
    """
    return canonical(value)


def digest(value: Any) -> str:
    """The 64-char hex sha256 of ``value``'s canonical form.

    Byte-identical to `B5_EXPANDED.md` §6.6 (B5 prefixes the stored string with
    ``"sha256:"``; the hex itself is the same), which is what lets a B7 packet hash and
    a B5 attempt-ledger row refer to the same configuration.
    """
    return stable_hash(value)


def fp6(value: Any) -> str:
    """A six-character fingerprint of ``value``, for logs and event payloads (I7).

    Takes any value, not just a string: the things B7 fingerprints are a warning text,
    an idempotency key, and a packet hash, and forcing every call site to stringify
    first is how one of them ends up stringifying a dict by ``repr`` and logging its
    contents. Non-strings go through the canonical form so the fingerprint is stable.
    """
    text = value if isinstance(value, str) else canonical_json(value)
    return short_fingerprint(text)[:FINGERPRINT_CHARS]


def canonical_json(value: Any) -> str:
    """The exact bytes that get hashed, as a ``str``.

    ``separators`` and ``sort_keys`` match `B5_EXPANDED.md` §6.6. ``ensure_ascii`` is
    left at its default ``True`` for the same reason B5 leaves it there: a platform
    message can contain any code point, and an ASCII-escaped form is stable across
    filesystem encodings.
    """
    import json  # local: keeps the module's import surface to canonicalisation only

    return json.dumps(canonical(value), sort_keys=True, separators=(",", ":"))


def config_hash(config: Any) -> str:
    """The identity of one simulation configuration.

    Delegates to :func:`digest` rather than to B3's ``idempotency.config_hash`` even
    though the two are equal today, because B3's is read-only to B7 (§4.1) and a
    same-named import would make a future change over there silently change B7's
    stored hashes. `test_hash_canonicalisation_matches_b5` pins the equality instead.
    """
    return digest(config)


def batch_hash(config_hashes: Iterable[str]) -> str:
    """The identity of a *set* of children, order-independent.

    Sorted before hashing so that two packers that produce the same children in a
    different order produce the same batch identity. Child *ordering inside the
    parent* is still deterministic (`batch_packer` sorts by
    ``(config_hash, correlation_id)``); this hash deliberately does not depend on it,
    so a reordering that changes nothing about what was submitted does not look like a
    different submission.
    """
    return digest(sorted(str(item) for item in config_hashes))


def idempotency_key(
    *,
    child_config_hashes: Sequence[str],
    hypothesis_version_id: str,
    attempt_ordinal: int,
) -> str:
    """`B7_EXPANDED.md` §5.3's key: the same batch always produces the same key.

    The three inputs are exactly the three things that make a submission a *different*
    submission. Same children, same hypothesis, same attempt → same key, which is what
    makes a crash-retry safe: the journal refuses the second INTENT and no second POST
    happens. A shrink changes the children, so it changes the key by construction
    (`test_shrink_creates_new_key_and_hash`), and a deliberate resubmission changes
    ``attempt_ordinal``, which is a human decision with an audit row (§18).

    ``attempt_ordinal`` starts at 1. Zero is rejected because a stored ``0`` reads as
    "unset" and an unset ordinal cannot be told from a first attempt.
    """
    ordinal = int(attempt_ordinal)
    if ordinal < 1:
        raise ValueError("attempt_ordinal starts at 1")
    if not str(hypothesis_version_id):
        raise ValueError("idempotency requires a hypothesis_version_id")
    return digest(
        {
            "batch": sorted(str(item) for item in child_config_hashes),
            "hypothesis_version_id": str(hypothesis_version_id),
            "attempt_ordinal": ordinal,
        }
    )


def correlation_id(*, hypothesis_version_id: str, config_hash_value: str, child_index: int) -> str:
    """The per-child attribution id, recomputable from its three inputs (§5.2).

    Deliberately *not* a hash: it is read by humans on the quarantine board, and the
    hypothesis id and the child index are the two things a human needs to see there.
    Only the configuration is compressed, to a fingerprint. `uuid4()` would be shorter
    to write and impossible to recompute, and recomputing it is the entire reason it
    exists — on an unknown outcome, reconciliation has to be able to ask the platform
    for ids it never received.
    """
    index = int(child_index)
    if index < 0:
        raise ValueError("child_index must be non-negative")
    return f"{hypothesis_version_id}:{fp6(config_hash_value)}:{index}"


def matches(expected: str, actual: str) -> bool:
    """Whether a recomputed hash agrees with a stored one.

    A plain equality, named, because the call sites that need it are the ones that must
    *not* be tempted to write ``if stored != fresh: stored = fresh``. F-26 and N-42 both
    say the same thing: a mismatch is a violation to surface, never a hash to repair.
    """
    return str(expected) == str(actual)
