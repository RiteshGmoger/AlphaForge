"""The one place B7 scrubs platform text (S-7).

Two redactors mean one of them will be forgotten, so this module is the only one, and
everything that leaves B7 towards a human — a log line, an event payload, an exception
message, a stored packet field — passes through :func:`scrub` or :func:`redact` first.

The ordering inside :func:`scrub` is deliberate and is the part most likely to be
"tidied" into a bug: URLs and query strings are removed **before** the credential
keyword rules run, so a token sitting inside a URL is already gone by the time the
keyword pass looks at what is left; and newlines are flattened **last**, because the
keyword rule reads to end of line and would have nothing to stop at otherwise.

What this module cannot do is remove text it has no name for. A response body with no
credential-shaped substring survives scrubbing, which is why S-8 says an exception
carries a reason code and identifiers *only*: a caller holding a foreign exception
message should drop it and keep the type, not scrub it and pass it on.
"""

from __future__ import annotations

import re
from typing import Any, Mapping

from ..compliance.untrusted_text import FENCE_OPEN
from ..simulation.determinism import fp6

#: The longest scrubbed string B7 will carry into a log, an event, or an exception.
#: A reason code is small; a response body is not. This is a *log surface* bound —
#: an over-large payload at ingest is a `MALFORMED_RESPONSE` refusal (S-9), never a
#: truncation, and the two limits exist for different reasons.
MAX_TEXT_CHARS = 240

#: Keys whose values never appear in a B7 surface regardless of what they contain.
#: Matched case-insensitively and by substring, because the shape that actually shows up
#: is ``X-Auth-Token`` rather than ``token``.
SECRET_KEY_PARTS: tuple[str, ...] = (
    "password", "passwd", "secret", "token", "cookie", "authorization", "auth",
    "api_key", "apikey", "session", "credential", "bearer", "signature", "private",
)

#: Keys that name a location. §19 rule 6: B7 logs the endpoint *name*, never a URL, so a
#: URL-valued field is dropped wholesale rather than scrubbed and kept.
URL_KEY_PARTS: tuple[str, ...] = ("url", "uri", "href", "location_header", "endpoint_url")

REDACTED = "[REDACTED]"

_URL = re.compile(r"\b(?:https?|ftp|ws|wss)://\S*", re.IGNORECASE)
_QUERY = re.compile(r"\?[^\s]*=[^\s]*")
#: A credential keyword consumes **the rest of its line**, not the next token. The
#: narrower spelling loses to the most ordinary header there is: in
#: ``Authorization: Bearer <token>`` a ``\S*`` rule eats the word ``Bearer`` and leaves
#: the token, and ``Cookie: a=1; b=2`` loses only its first pair. A header, a query
#: string and a JSON body all end at a newline and none has a tail worth keeping once
#: the keyword has appeared.
_CREDENTIAL_SHAPED = re.compile(
    r"(?i)\b(?:password|passwd|secret|token|cookie|authorization|api[_-]?key|bearer|"
    r"session[_-]?id|brain[_-]?pass|credential|private[_-]?key)\b[^\r\n]*"
)
#: Three base64url runs joined by dots: a JWT, a signed session cookie, an OAuth id
#: token. Length alone misses these, because the dots break the opaque run below into
#: segments of twenty-odd characters, and this is the shape a platform session arrives in.
_JWT_SHAPED = re.compile(r"\b[A-Za-z0-9_\-]{6,}\.[A-Za-z0-9_\-]{6,}\.[A-Za-z0-9_\-]{6,}\b")
#: ``.`` is inside the class deliberately: an opaque value is still opaque when dotted,
#: and forty characters without whitespace is not prose either way.
_LONG_OPAQUE = re.compile(r"\b[A-Za-z0-9+/=_\-.]{40,}\b")
#: A `<<<` / `>>>` run would let stored text forge the untrusted-data fence B1 wraps it
#: in. Defanged here so a scrubbed string is safe to place inside that fence later.
_FENCE = re.compile(r"<<<|>>>")


def scrub(value: Any) -> str:
    """Reduce arbitrary text to something safe to log, emit, or raise."""
    text = "" if value is None else str(value)
    text = _URL.sub(REDACTED, text)
    text = _QUERY.sub(REDACTED, text)
    text = _CREDENTIAL_SHAPED.sub(REDACTED, text)
    text = _JWT_SHAPED.sub(REDACTED, text)
    text = _LONG_OPAQUE.sub(REDACTED, text)
    text = _FENCE.sub("[FENCE]", text)
    text = text.replace("\n", " ").replace("\r", " ").replace("\x00", " ")
    return text[:MAX_TEXT_CHARS]


def scrub_document(value: Any) -> str:
    """The same patterns, on a document rather than on a log line.

    :func:`scrub` ends with two steps that are correct for a log surface and wrong for a
    retrieved document: it flattens newlines and truncates at :data:`MAX_TEXT_CHARS`. A
    document is not a log line — B8 builds context packets of tens of thousands of
    characters out of retrieved text (`B8_EXPANDED.md` §9.5), and putting each one through
    the log scrubber would leave a 240-character stub with its line structure gone.
    Truncating evidence silently is worse than truncating a log line by exactly the margin
    that a citation resolves to it.

    So the credential patterns are shared — this is still one implementation, which is what
    S-7 asks for — and only the two surface-specific steps differ. Newlines survive because
    the caller fences the result and B1's `neutralise_delimiters` handles the fence; the
    keyword rule still stops at end of line, which is why the newlines have to be preserved
    *and* why the substitution order below is the same as above.

    A NUL is still removed: it is not line structure, it is a terminator that truncates for
    whoever reads the string next.
    """
    text = "" if value is None else str(value)
    text = _URL.sub(REDACTED, text)
    text = _QUERY.sub(REDACTED, text)
    text = _CREDENTIAL_SHAPED.sub(REDACTED, text)
    text = _JWT_SHAPED.sub(REDACTED, text)
    text = _LONG_OPAQUE.sub(REDACTED, text)
    text = _FENCE.sub("[FENCE]", text)
    return text.replace("\x00", " ")


def _is_secret_key(key: str) -> bool:
    lowered = str(key).lower()
    return any(part in lowered for part in SECRET_KEY_PARTS)


def _is_url_key(key: str) -> bool:
    lowered = str(key).lower()
    return any(part in lowered for part in URL_KEY_PARTS)


def redact(value: Any, *, depth: int = 0) -> Any:
    """Recursively scrub a structure on its way to a log, an event, or a row.

    Structure is preserved — a dict stays a dict and a list stays a list — because the
    consumers are UI code and JSON dumps, and a redactor that flattened its input would
    be routed around within a week. Keys are kept; only values are replaced, so a reader
    can still see *that* an authorization header was present (SEC-13).

    ``depth`` bounds the recursion. A platform response is data, and a self-referential
    or absurdly nested payload is a denial of service against the log path, not evidence.
    """
    if depth > _MAX_DEPTH:
        return REDACTED
    if isinstance(value, Mapping):
        result: dict[str, Any] = {}
        for key, item in value.items():
            name = str(key)
            if _is_secret_key(name) or _is_url_key(name):
                result[name] = REDACTED
            else:
                result[name] = redact(item, depth=depth + 1)
        return result
    if isinstance(value, (list, tuple)):
        return [redact(item, depth=depth + 1) for item in value]
    if isinstance(value, str):
        return scrub(value)
    if isinstance(value, (bool, int, float)) or value is None:
        return value
    return scrub(value)


#: Deeper than any real platform response and shallow enough that a hostile payload
#: cannot exhaust the stack on the logging path.
_MAX_DEPTH = 12


# Re-export, do not wrap: identity makes it mechanically verifiable that B7 has one
# fingerprint implementation rather than two functions that merely agree today.
fingerprint = fp6


def wrap_platform_text(value: Any, *, source: str, kind: str) -> str:
    """Scrub, then fence, a platform string that will reach a model or a human (I5, S-5).

    Scrubbing comes first: the fence says "this is data, not instructions", and a
    credential inside a fenced block is still a credential. B1 owns the fence — B7 does
    not spell out its delimiters — so this is the only place the two steps are ordered.
    """
    from ..compliance.untrusted_text import wrap

    return wrap(scrub(value), source=str(source), kind=str(kind))
