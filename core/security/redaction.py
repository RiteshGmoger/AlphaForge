"""B8's redaction door — one implementation, applied on the write path (§3.2, S-7).

§3.2 asks for `core/security/redaction.py` and says, in the same breath, "shared with
B7. **One implementation**, applied on the **write** path". Those two sentences pull in
opposite directions if this file contains regexes: a second set of patterns is a second
implementation, and the one that is not being maintained is the one that will miss the
next credential shape.

So this module is a **door, not a copy**. The patterns live in
`core.evidence.redaction`, which B7 already routes every log line, event payload and
exception message through. Here B8 adds the two things §3.2 actually asked for and B7's
module deliberately does not own:

* :func:`on_write` — the write-path application. Every B8 store method that persists
  free text calls it, so a poisoned value is clean *in the database* rather than clean
  only when something happens to render it (SEC-12).
* :func:`safe_row` — the same rule for a whole row, so §19.11's "a reviewer can paste
  any row into a bug report" is a function call rather than a promise (SEC-02).

:func:`scrub_document` is re-exported rather than defined here, and it is worth knowing why it
exists: :func:`scrub` flattens newlines and truncates at :data:`MAX_TEXT_CHARS`, which is right for
a log line and destroys a retrieved document. B8's context packets are tens of thousands of
characters of retrieved text, so they take the same patterns without the two log-surface steps.

The direction matters. Redacting on read leaves the secret on disk, where the next
reader is a backup, a `sqlite3` shell, or a support engineer with a copy of the file —
and SEC-07 reads the database file as **bytes**, which no read-path filter can pass.

Pure by requirement (§3.2's purity list): no clock, no network, no provider, no
randomness.
"""

from __future__ import annotations

from typing import Any, Mapping

from ..evidence.redaction import (
    MAX_TEXT_CHARS,
    REDACTED,
    SECRET_KEY_PARTS,
    URL_KEY_PARTS,
    redact,
    scrub,
    scrub_document,
    wrap_platform_text,
)
from ..simulation.determinism import fp6

__all__ = [
    "MAX_TEXT_CHARS",
    "REDACTED",
    "SECRET_KEY_PARTS",
    "URL_KEY_PARTS",
    "fp6",
    "on_write",
    "redact",
    "safe_row",
    "scrub",
    "scrub_document",
    "wrap_platform_text",
]


def on_write(value: Any) -> str | None:
    """Scrub a free-text value on its way *into* a B8 table (SEC-12).

    ``None`` survives as ``None`` rather than becoming ``"None"``: a nullable column
    means "this fact is absent", and stringifying it would make an absence look like a
    recorded value — the same mistake §4.3 warns about for pre-B8 rows.
    """
    if value is None:
        return None
    return scrub(value)


def safe_row(row: Mapping[str, Any]) -> dict[str, Any]:
    """§19.11 as a function: the row, paste-safe, with structure preserved.

    Delegates to :func:`redact`, which drops whole values for secret- and URL-shaped
    *keys* and scrubs the rest. Kept as a named function rather than inlined at call
    sites so SEC-02 can assert against the same thing an operator would run.
    """
    return {str(key): redact(item) for key, item in row.items()}
