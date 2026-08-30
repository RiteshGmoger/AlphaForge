"""The root of every B8 refusal, and the ones the durable store raises.

There is one base class for all of B8 so that a caller at a seam — the GUI, B4's worker
loop, the AI interface — can write ``except B8Error`` and be sure it has caught a *refusal*
rather than a bug. That distinction is load-bearing in this backend: §20's asymmetry says a
refusal is a recorded outcome to be shown to a human, while an `AttributeError` is a defect
to be fixed, and code that catches both the same way turns the second into the first.

`core.gates.errors.GateError` derives from :class:`B8Error` for that reason, and so does
everything here. Every subclass carries a ``reason_code``, scrubs its message and its details
in the constructor (SEC-06, SEC-09), and renders to the UI through :meth:`B8Error.ui_error`
without a traceback.

The store's refusals are separated from the gates' because they answer a different question.
A `GateError` says "this candidate cannot be judged"; a `StoreRefused` says "the database
declined to record something", which is never the candidate's fault and never something a
retry of the same write will fix.
"""

from __future__ import annotations

import re
from typing import Any

from .b8_hash import HASH_PREFIX
from .security.redaction import scrub

__all__ = [
    "B8Error",
    "CapExceeded",
    "ForeignKeysDisabled",
    "ImmutableRow",
    "LostCompareAndSwap",
    "SchemaIncomplete",
    "StoreRefused",
]

#: A stored hash, whole and nothing else. The redaction door treats any 40-plus-character opaque
#: run as a possible bearer token — correctly, because a token looks exactly like a digest — and a
#: refusal whose details read `packet_hash=[REDACTED], claimed=[REDACTED]` is unactionable in the
#: one case where the identifiers are the entire diagnosis. The exemption is deliberately the
#: narrowest shape that cannot be anything else: the `"sha256:"` tag, sixty-four lowercase hex
#: digits, and no other character before or after. A credential embedded in a longer string, or a
#: bare hex run without the tag, still goes through `scrub`.
_STORED_HASH = re.compile(r"\A" + re.escape(HASH_PREFIX) + r"[0-9a-f]{64}\Z")


def _detail(value: Any) -> str:
    """Scrub one detail value, keeping a whole stored hash legible.

    Applied to details only. The *message* is scrubbed unconditionally, because a message is
    assembled prose and a hash inside one is surrounded by text this predicate would not match
    anyway — the identifiers belong in the details, where a UI can render them as fields.
    """
    text = "" if value is None else str(value)
    return text if _STORED_HASH.match(text) else scrub(value)


class B8Error(Exception):
    """Base B8 refusal. ``reason_code`` is what a UI renders and a log line carries.

    Scrubbing happens here rather than at each ``raise`` site because there are hundreds of
    raise sites across eleven packages and one of them will eventually be written in a hurry.
    A message assembled from a provider response or a SQLite constraint string is exactly the
    kind of text that can carry a key fragment, and the constructor is the only place that
    catches all of them.
    """

    code = "B8_ERROR"

    def __init__(self, message: str = "", *, reason_code: str | None = None, **details: Any) -> None:
        self.reason_code = str(reason_code or self.code)
        self.details: dict[str, str] = {str(key): _detail(item) for key, item in details.items()}
        super().__init__(scrub(message) or self.reason_code)

    def __repr__(self) -> str:
        return f"{type(self).__name__}(reason_code={self.reason_code!r}, message={str(self)!r})"

    def ui_error(self) -> dict[str, str]:
        """The UI gets a reason code and identifiers, never a traceback (SEC-09)."""
        return {"reason_code": self.reason_code, "message": str(self), **self.details}


class SchemaIncomplete(B8Error):
    """A table, trigger or index §7 requires is absent (§24 step 2).

    Raised eagerly at construction rather than lazily on first write. A store that migrated
    on demand would pass startup and fail in the middle of a unit of work — after the
    council had already spent nine model calls.
    """

    code = "SCHEMA_INCOMPLETE"


class ForeignKeysDisabled(B8Error):
    """`PRAGMA foreign_keys` read back as `0` on a connection (§7.4).

    SQLite defaults this **off**, per connection. A silently-off pragma makes every
    `REFERENCES` clause in the schema decorative: a `sw_sweep_variant` would insert against
    a round that does not exist, and the cap trigger counting that round's variants would
    count zero.
    """

    code = "FOREIGN_KEYS_DISABLED"


class StoreRefused(B8Error):
    """The database declined a write for a reason that is not a duplicate row.

    A `CHECK`, a foreign key, or a trigger's `RAISE(ABORT, ...)`. All three arrive as the same
    `sqlite3.IntegrityError` as a replay does, so every `INSERT`-then-catch path in the store
    discriminates on the message and raises this for anything it does not recognise. Reporting
    a trigger abort as a successful replay is the specific failure this prevents.
    """

    code = "STORE_REFUSED"


class ImmutableRow(B8Error):
    """An UPDATE or DELETE was attempted against a row §7.2 makes immutable.

    The trigger is what actually refuses; this is the typed form the store re-raises it as,
    so a caller can tell "you tried to rewrite history" from "your row was malformed".
    """

    code = "IMMUTABLE_ROW"


class LostCompareAndSwap(B8Error):
    """A conditional UPDATE touched a number of rows other than one (§23.3).

    `rowcount == 0` means the row was not in the state the caller assumed — someone else got
    there first. That is a real outcome and the caller must re-read and decide, which is why
    it is raised rather than logged. B4 ignores `rowcount` (D-1); this exists so B8 cannot
    inherit that defect by copy-paste.
    """

    code = "LOST_COMPARE_AND_SWAP"


class CapExceeded(B8Error):
    """A platform overfitting prohibition was reached (§5.8, `2.md:3491`).

    Twelve variants in a round, thirty-six candidates for a hypothesis version. Raised, never
    truncated: a truncated sweep looks like a completed sweep, and the researcher believes
    twelve of their twenty variants were the whole answer. There is no config key that raises
    the cap, and the cap itself is enforced by a trigger so an application-level bypass cannot
    exist.
    """

    code = "CAP_EXCEEDED"
