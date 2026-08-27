"""Structural validators for model-produced artifacts."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping


@dataclass(frozen=True)
class Verdict:
    allowed: bool
    reason: str = ""
    details: Mapping[str, Any] = field(default_factory=dict)

    @property
    def status(self) -> str:
        return "ALLOWED" if self.allowed else "REFUSED"

    def __bool__(self) -> bool:
        return self.allowed


def _allowed(**details: Any) -> Verdict:
    return Verdict(True, "", details)


def _refused(reason: str, **details: Any) -> Verdict:
    return Verdict(False, reason, details)


def validate_fields_exist(claimed: list[str], catalogue: set[str]) -> Verdict:
    missing = tuple(sorted(set(claimed) - set(catalogue)))
    return _refused("claimed fields do not exist in the catalogue", missing=missing) if missing else _allowed()


def validate_expression_compiles(expr: str, compiler: Callable[[str], Any] | Any) -> Verdict:
    try:
        function = compiler if callable(compiler) else getattr(compiler, "compile")
        result = function(expr)
    except Exception as exc:
        return _refused("expression does not compile", error=type(exc).__name__)
    if result is False or (isinstance(result, Mapping) and result.get("valid") is False):
        return _refused("expression does not compile")
    return _allowed()


def validate_citations_resolve(cites: list[str], packet_ids: set[str]) -> Verdict:
    missing = tuple(sorted(set(cites) - set(packet_ids)))
    return _refused("citations do not resolve to the evidence packet", missing=missing) if missing else _allowed()


def _matches_type(value: Any, expected: str) -> bool:
    kinds = {
        "object": dict, "array": list, "string": str, "number": (int, float),
        "integer": int, "boolean": bool, "null": type(None),
    }
    kind = kinds.get(expected)
    return kind is not None and isinstance(value, kind) and not (expected in {"number", "integer"} and isinstance(value, bool))


def _validate_node(value: Any, schema: Mapping[str, Any], path: str) -> str | None:
    expected = schema.get("type")
    if expected and not _matches_type(value, expected):
        return f"{path} must be {expected}"
    if "enum" in schema and value not in schema["enum"]:
        return f"{path} is not an allowed value"
    if isinstance(value, dict):
        required = schema.get("required", ())
        missing = [name for name in required if name not in value]
        if missing:
            return f"{path} is missing required fields: {', '.join(missing)}"
        properties = schema.get("properties", {})
        if schema.get("additionalProperties") is False:
            extras = sorted(set(value) - set(properties))
            if extras:
                return f"{path} has unexpected fields: {', '.join(extras)}"
        for name, child_schema in properties.items():
            if name in value:
                error = _validate_node(value[name], child_schema, f"{path}.{name}")
                if error:
                    return error
    if isinstance(value, list) and "items" in schema:
        for index, item in enumerate(value):
            error = _validate_node(item, schema["items"], f"{path}[{index}]")
            if error:
                return error
    return None


def validate_schema(payload: dict, schema: dict) -> Verdict:
    error = _validate_node(payload, schema, "payload")
    return _refused(error) if error else _allowed()


_CREDENTIAL_PATTERNS = (
    re.compile(r"\b(?:sk|pk)-[A-Za-z0-9_-]{12,}\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |ENCRYPTED )?PRIVATE KEY-----"),
    re.compile(r"\bBearer\s+[A-Za-z0-9._~+/-]{12,}", re.IGNORECASE),
    re.compile(r"[\"']?(?:api[_-]?key|password|client[_-]?secret|access[_-]?token)[\"']?\s*[:=]\s*[\"'][^\"']{4,}[\"']", re.IGNORECASE),
    # JSON Web Token: three base64url segments, the first decoding to '{"'
    re.compile(r"\beyJ[A-Za-z0-9_-]{6,}\.[A-Za-z0-9_-]{6,}\.[A-Za-z0-9_-]{4,}"),
    # Provider-specific token prefixes
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{16,}\b"),
    re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}\b"),
    re.compile(r"\bAIza[A-Za-z0-9_-]{30,}\b"),
    # `user:password` and URL userinfo
    re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\s*:\s*\S{6,}"),
    re.compile(r"\b[a-z][a-z0-9+.-]*://[^/\s:@]+:[^/\s@]{3,}@"),
    # A raw header line, however it was assembled
    re.compile(r"\bauthorization\b\s*[:=]\s*\S{8,}", re.IGNORECASE),
    re.compile(r"\b(?:set-)?cookie\b\s*[:=]\s*\S{8,}", re.IGNORECASE),
    # Credential-bearing file references: naming the vault is as good as opening it
    re.compile(r"\bcredentials?\.(?:txt|json|ya?ml|ini|cfg)\b(?:\.[A-Za-z0-9]+)?", re.IGNORECASE),
    re.compile(r"(?:^|[\s/\\'\"])\.env(?:\.[A-Za-z0-9]+)?\b"),
    re.compile(r"\bid_(?:rsa|dsa|ecdsa|ed25519)\b"),
)

#: Key names that may never appear in a persisted payload, however nested.
SECRET_KEY_NAMES = frozenset({
    "password", "passwd", "pwd", "secret", "token", "access_token", "refresh_token",
    "id_token", "session_token", "api_key", "apikey", "apisecret", "api_secret",
    "client_secret", "private_key", "privatekey", "authorization", "auth", "cookie",
    "credential", "credentials", "jwt", "bearer", "session", "jsessionid", "passphrase",
})

#: Substrings that make a key name credential-shaped even when it is not an exact match.
_SECRET_KEY_FRAGMENTS = (
    "password", "passwd", "secret", "token", "api_key", "apikey", "authorization",
    "private_key", "privatekey", "credential", "passphrase", "cookie",
)


def validate_no_credential(text: str) -> Verdict:
    for pattern in _CREDENTIAL_PATTERNS:
        match = pattern.search(text)
        if match is not None:
            # The reason names the rule, never the matched material.
            return _refused(
                "key-shaped credential material is forbidden in output",
                rule=pattern.pattern[:40],
            )
    return _allowed()


def is_secret_key_name(name: object) -> bool:
    """True when a mapping key is credential-shaped by name alone."""
    lowered = str(name).strip().lower().replace("-", "_")
    if lowered in SECRET_KEY_NAMES:
        return True
    return any(fragment in lowered for fragment in _SECRET_KEY_FRAGMENTS)


def validate_payload_no_credential(value: Any, *, path: str = "payload") -> Verdict:
    """Recursively refuse credential-shaped keys *and* credential-shaped values.

    Key-name screening alone is not enough: a secret pasted into a free-text field
    called ``note`` is still a secret. Both halves run on every node.
    """
    if isinstance(value, Mapping):
        for key, item in value.items():
            if is_secret_key_name(key):
                return _refused(
                    "credential-shaped key is forbidden in persisted data",
                    at=f"{path}.{key}",
                )
            verdict = validate_payload_no_credential(item, path=f"{path}.{key}")
            if not verdict.allowed:
                return verdict
        return _allowed()
    if isinstance(value, (list, tuple, set, frozenset)):
        for index, item in enumerate(value):
            verdict = validate_payload_no_credential(item, path=f"{path}[{index}]")
            if not verdict.allowed:
                return verdict
        return _allowed()
    if isinstance(value, str):
        verdict = validate_no_credential(value)
        if not verdict.allowed:
            return _refused(
                "credential-shaped value is forbidden in persisted data", at=path
            )
    return _allowed()


def assert_no_credential(value: Any, *, context: str = "payload") -> None:
    """Raise ``ValueError`` when `value` carries credential-shaped material.

    The message names the location and the rule, never the offending text, so the
    exception itself cannot become the leak (B5 §19 "Exceptions").
    """
    verdict = validate_payload_no_credential(value, path=context)
    if not verdict.allowed:
        where = verdict.details.get("at", context)
        raise ValueError(f"{verdict.reason}: {where}")


_OPAQUE_KEY = re.compile(r"^[A-Za-z0-9:_.\-]{1,128}$")


def validate_opaque_key(value: object, *, name: str = "key") -> str:
    """Validate a caller-supplied identifier used in logs, rows, and error text.

    A key carrying newlines or ANSI escapes is a log-injection primitive, so the
    character set is a whitelist rather than a denylist (B5 §17 S-12 / SEC-11).
    """
    text = "" if value is None else str(value)
    if not text.strip():
        raise ValueError(f"{name} must be a non-empty identifier")
    if not _OPAQUE_KEY.match(text):
        raise ValueError(
            f"{name} must be 1-128 chars of [A-Za-z0-9:_.-] with no whitespace or control characters"
        )
    return text


_TOKEN_SPLIT = re.compile(r"[\s,;|\"'\[\]{}()<>]+")
_HEXISH = re.compile(r"^(?:sha256:)?[0-9a-f]+$")
_IDISH = re.compile(r"^[0-9a-z_.:\-]+$")


def _shannon_bits_per_char(token: str) -> float:
    from collections import Counter
    from math import log2

    total = len(token)
    if total == 0:
        return 0.0
    return -sum((n / total) * log2(n / total) for n in Counter(token).values())


def high_entropy_tokens(text: str, *, min_length: int = 24, min_bits: float = 3.5) -> tuple[str, ...]:
    """Return tokens that look like raw secret material.

    Deliberately *not* wired into any write path: content hashes and expressions are
    legitimately high-entropy, so this is the row-scanning test primitive of B5
    §35 SEC-02. Hex digests, UUIDs, and lowercase identifiers are excluded because
    those are the shapes the system stores on purpose.
    """
    found: list[str] = []
    for token in _TOKEN_SPLIT.split(text):
        token = token.strip()
        if len(token) < min_length:
            continue
        if _HEXISH.match(token) or _IDISH.match(token):
            continue
        classes = (
            any(c.islower() for c in token),
            any(c.isupper() for c in token),
            any(c.isdigit() for c in token),
        )
        if not all(classes):
            continue
        if _shannon_bits_per_char(token) >= min_bits:
            found.append(token)
    return tuple(found)
