"""Typed, credential-safe B6 refusals.

§19 rule 3: no B6 exception message includes a header, a cookie, a URL with a
query string, or a response body. On an auth failure B6 raises
``CatalogueUnavailable`` with a reason code and nothing else. That is enforced
here rather than trusted to every raise site: the constructor scrubs whatever it
is handed (SEC-05, SEC-07, SEC-18).
"""
from __future__ import annotations

import re
from typing import Any

#: Longest message B6 will carry out of a failure. A response body is large; a
#: reason code is small.
MAX_MESSAGE_CHARS = 240

_URL = re.compile(r"\b(?:https?|ftp|ws|wss)://\S*", re.IGNORECASE)
_QUERY = re.compile(r"\?[^\s]*=[^\s]*")
_CREDENTIAL_SHAPED = re.compile(
    r"(?i)\b(?:password|passwd|secret|token|cookie|authorization|api[_-]?key|bearer|session[_-]?id|"
    r"brain[_-]?pass|credential)\b\s*[:=]?\s*\S*"
)
_LONG_OPAQUE = re.compile(r"\b[A-Za-z0-9+/=_\-]{40,}\b")

REDACTED = "[REDACTED]"


def scrub(value: Any) -> str:
    """Reduce arbitrary text to something safe to surface to a human or a log."""
    text = "" if value is None else str(value)
    text = _URL.sub(REDACTED, text)
    text = _QUERY.sub(REDACTED, text)
    text = _CREDENTIAL_SHAPED.sub(REDACTED, text)
    text = _LONG_OPAQUE.sub(REDACTED, text)
    text = text.replace("\n", " ").replace("\r", " ")
    return text[:MAX_MESSAGE_CHARS]


class B6Error(Exception):
    """Base refusal. ``code`` is the machine-readable reason a UI may render."""

    code = "B6_ERROR"

    def __init__(self, message: str = "", *, reason_code: str | None = None, **details: Any) -> None:
        self.reason_code = str(reason_code or self.code)
        self.details: dict[str, str] = {str(key): scrub(item) for key, item in details.items()}
        safe = scrub(message) or self.reason_code
        super().__init__(safe)

    def __repr__(self) -> str:
        return f"{type(self).__name__}(reason_code={self.reason_code!r}, message={str(self)!r})"

    def ui_error(self) -> dict[str, str]:
        """§19 rule 8: the UI-facing object carries a reason code, never a traceback."""
        return {"error_code": self.reason_code, "message": str(self)}


class CatalogueUnavailable(B6Error):
    code = "CATALOGUE_UNAVAILABLE"


class SnapshotStale(B6Error):
    code = "SNAPSHOT_STALE"


class CacheIntegrityFailure(B6Error):
    code = "CACHE_INTEGRITY_FAILURE"


class ScopeRequired(B6Error):
    code = "SCOPE_REQUIRED"


class UngroundedField(B6Error):
    code = "UNGROUNDED"


class RequestBudgetExhausted(B6Error):
    code = "REQUEST_BUDGET_EXHAUSTED"


class CategoryDisabled(B6Error):
    code = "CATEGORY_DISABLED_IN_REGION"


class PagingInconsistent(B6Error):
    code = "PAGING_INCONSISTENT"


class MalformedResponse(B6Error):
    code = "MALFORMED_RESPONSE"


class RuleBundleMismatch(B6Error):
    code = "RULE_BUNDLE_MISMATCH"


class DeterminismViolation(B6Error):
    code = "DETERMINISM_VIOLATION"


class RunInFlight(B6Error):
    code = "RUN_IN_FLIGHT"


class Cancelled(B6Error):
    code = "CANCELLED"


class PreregistrationNotFrozen(B6Error):
    code = "PREREGISTRATION_NOT_FROZEN"


class FieldNotInSnapshot(B6Error):
    code = "FIELD_NOT_IN_SNAPSHOT"


class SchemaIncomplete(B6Error):
    """§24 step 2: a missing table or trigger means immutability was enforced by
    nothing. B6 refuses to start rather than run unprotected."""

    code = "SCHEMA_INCOMPLETE"


class ForeignKeysDisabled(B6Error):
    """§24 step 1: SQLite defaults ``foreign_keys`` off, which makes the link from
    a run to its frozen preregistration decorative."""

    code = "FOREIGN_KEYS_DISABLED"


class ApprovalRequired(B6Error):
    code = "APPROVAL_REQUIRED"


class ModelUnavailable(B6Error):
    code = "SKIPPED_MODEL_UNAVAILABLE"


class ClockSkew(B6Error):
    """F-26: a write whose timestamp precedes the previous row is rejected."""

    code = "CLOCK_SKEW"


B6_ERROR_TYPES: tuple[type[B6Error], ...] = (
    B6Error, CatalogueUnavailable, SnapshotStale, CacheIntegrityFailure, ScopeRequired,
    UngroundedField, RequestBudgetExhausted, CategoryDisabled, PagingInconsistent,
    MalformedResponse, RuleBundleMismatch, DeterminismViolation, RunInFlight, Cancelled,
    PreregistrationNotFrozen, FieldNotInSnapshot, SchemaIncomplete, ForeignKeysDisabled,
    ApprovalRequired, ModelUnavailable, ClockSkew,
)
