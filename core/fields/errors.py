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
#: A credential keyword takes **the rest of its line**, not the next whitespace-delimited
#: token. The narrower spelling (``\S*``) was defeated by the most ordinary header there is:
#: in ``Authorization: Bearer <token>`` the value it consumed was the word ``Bearer``, so the
#: token itself survived one character past the redaction — and ``Cookie: a=1; b=2`` lost only
#: its first pair. A header, a query string and a JSON body all end at a newline, and none of
#: them has a part that is safe to keep once the keyword has appeared. Found by the §35.1
#: adversarial pass, attempt 9.
_CREDENTIAL_SHAPED = re.compile(
    r"(?i)\b(?:password|passwd|secret|token|cookie|authorization|api[_-]?key|bearer|session[_-]?id|"
    r"brain[_-]?pass|credential)\b[^\r\n]*"
)
#: Three base64url runs joined by dots: a JWT, a signed session cookie, an OAuth id token.
#: Length alone does not catch these — the dots break the opaque run below into segments of
#: twenty-odd characters each — and they are the shape a platform session actually arrives in.
_JWT_SHAPED = re.compile(r"\b[A-Za-z0-9_\-]{6,}\.[A-Za-z0-9_\-]{6,}\.[A-Za-z0-9_\-]{6,}\b")
#: ``.`` is inside the class for the same reason: an opaque value is still opaque when it is
#: dotted, and 40 characters without whitespace is not prose either way.
_LONG_OPAQUE = re.compile(r"\b[A-Za-z0-9+/=_\-.]{40,}\b")

REDACTED = "[REDACTED]"


def scrub(value: Any) -> str:
    """Reduce arbitrary text to something safe to surface to a human or a log.

    Ordered deliberately: URLs and query strings go first so that a token inside one is gone
    before the keyword rules look at what is left, and the newline flattening goes last
    because the keyword rule reads to end of line and would have nothing to stop at
    otherwise.

    What this cannot do is remove text it has no name for. A response body with no credential
    keyword in it survives, so a caller holding a *foreign* exception message should not scrub
    it and pass it on — it should drop it and keep the exception type, which is what
    :meth:`FieldCatalogue.snapshot` and :meth:`Funnel.run` do.
    """
    text = "" if value is None else str(value)
    text = _URL.sub(REDACTED, text)
    text = _QUERY.sub(REDACTED, text)
    text = _CREDENTIAL_SHAPED.sub(REDACTED, text)
    text = _JWT_SHAPED.sub(REDACTED, text)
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


class ThresholdsNotPreregistered(B6Error):
    """A run was handed thresholds that its frozen preregistration does not contain.

    §9.2 puts every threshold in B5 and none in B6, which the frozen check alone does not
    achieve: ``Funnel.run`` accepted a ready-made ``FunnelConfig`` and used it verbatim, so a
    caller could keep a ``FROZEN`` preregistration and still run at whatever ``coverage_min``
    it liked, with the run row attributed to the untouched prereg. Found by the §35.1
    adversarial pass; distinct from :class:`PreregistrationNotFrozen`, which is about the
    record's *state* rather than about thresholds that came from somewhere else.
    """

    code = "THRESHOLDS_NOT_PREREGISTERED"


class FieldNotInSnapshot(B6Error):
    code = "FIELD_NOT_IN_SNAPSHOT"


class SnapshotTampered(B6Error):
    """The pin's rows no longer match what closing it recorded.

    Separate from :class:`DeterminismViolation`, which reports a *replay* that disagreed with
    a recorded run. This one says the recorded run's own input was edited, so replaying it
    proves nothing either way. Raised by :meth:`FieldCatalogue.all_fields` after the §35.1
    adversarial pass got a field into a shortlist by appending a row to a closed snapshot.
    """

    code = "SNAPSHOT_TAMPERED"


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


class FunnelRunFailed(B6Error):
    """A funnel run stopped for a reason that was not itself a B6 refusal.

    Exists because of what escaped before it did. ``Funnel.run``'s catch-all clause closed
    the run honestly and then re-raised the original exception, so a model client that put a
    URL, a cookie or a bearer token in its own error message handed that message to whatever
    was above the funnel — and to any traceback rendered from it. The stored row and the
    event payload were clean; the exception was not. §19 rule 3 (SEC-05/07/18) applies to
    every refusal that leaves B6, including the ones B6 did not choose to make, so the
    original is replaced by this one with its message scrubbed and its ``__cause__`` dropped.

    ``reason_code`` is ``RUN_ERROR`` — the same string ``_close`` already writes to
    ``partial_reason`` — so the exception a caller catches and the row an operator reads name
    the outcome identically. Found by the §35.1 adversarial pass, attempt 9.
    """

    code = "RUN_ERROR"


class ClockSkew(B6Error):
    """F-26: a write whose timestamp precedes the previous row is rejected."""

    code = "CLOCK_SKEW"


B6_ERROR_TYPES: tuple[type[B6Error], ...] = (
    B6Error, CatalogueUnavailable, SnapshotStale, CacheIntegrityFailure, ScopeRequired,
    UngroundedField, RequestBudgetExhausted, CategoryDisabled, PagingInconsistent,
    MalformedResponse, RuleBundleMismatch, DeterminismViolation, RunInFlight, Cancelled,
    PreregistrationNotFrozen, FieldNotInSnapshot, SnapshotTampered, SchemaIncomplete,
    ForeignKeysDisabled, ApprovalRequired, ModelUnavailable, ClockSkew,
    ThresholdsNotPreregistered, FunnelRunFailed,
)
