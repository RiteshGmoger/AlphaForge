"""§10.2's `scan`: find credential-shaped text, report **where**, never quote **what**.

§3.1's row for this file is two columns. Must: "leak detection." Must not: "be the *only*
defence (§19)." The second column is the more important one, so :func:`defences` enumerates the
other ten points of §19 and :func:`scan`'s own docstring says which ones it cannot substitute
for. A leak guard that is trusted as the whole answer is worse than none, because the eleven
structural defences — no key field on any dataclass, no key column in any table, a handle instead
of a key, no `os.environ` read in any B8 module — are what actually make a leak impossible, and this
module is what notices when one of them has been quietly removed.

The fourth of those is scoped, and this sentence used to state it unscoped. §19's defence is "no
**B8** module reads `os.environ`, `getenv`, a `.env` file, a saved key file, or a keyring", which
:func:`defences` item 9 says correctly and which measures true across every module in B8's scope,
not just this package's. What does read the environment is outside that perimeter and is supposed
to — `core/provider_config.py` loads `generation_two/.env` through `os.environ.setdefault`, and
`core/model_chain.py` resolves each gateway's credential by variable *name*, returning names and
never values. Claiming the whole repository never reads an environment variable would be false, and
a false claim in the one module whose argument is "trust the structure, not the scanner" is the
claim most worth getting right (`docs/REVIEW_PASSES.md` S-1).

The rules are B7's, by import, not by copy. `core/evidence/redaction.py` owns the patterns
(§3.2: "shared with B7. **One implementation**, applied on the **write** path"), and this module
adds only the *locating*: `scrub` replaces a match and moves on, while a leak guard has to say
which field, how far in, and which rule fired, so that a human can go and fix the code that
produced it. Two pattern sets would drift, and the one that drifted would be this one.

What a verdict carries, and the one thing it must not:

- a field path, an offset, a length, the rule that matched, and the `fp6` of the matched text.
- **not the matched text.** §19's closing paragraph is the entire design of this module: "an
  alert that reports a leak by including the leaked value copies the secret into the audit log,
  the alert channel, and probably an email." SEC-10 asserts it against `LeakVerdict.fields`, and
  :class:`LeakLocation` has no field a match could be put in.

`scan` runs on the **write** path (§9.10: "scanning on read is theatre; the value is already
persisted by then"), which is why :func:`guard_row` and :func:`guard_payload` exist: a row and an
event payload are the two things B8 writes, and a guard that had to be called per-string would be
called per-string-somebody-remembered.

Pure: no clock, no store, no filesystem, no `os`. Nothing here writes the
`LEAK_GUARD_TRIGGERED` event it prepares the payload for — that needs a store, and it lives in
`security_ledger.py` for the same reason every other writer in B8 does.
"""

from __future__ import annotations

import json
import re
from typing import Any, Iterable, Mapping

from ..evidence.redaction import (
    MAX_TEXT_CHARS,
    SECRET_KEY_PARTS,
    URL_KEY_PARTS,
    scrub,
)
from .contracts import LeakLocation, LeakVerdict, fingerprint_of
from .errors import LeakDetected

__all__ = [
    "DEFENCE_POINTS",
    "MAX_SCAN_CHARS",
    "REDACTED_MARKER",
    "RULES",
    "SCAN_CITATION",
    "agrees_with_redactor",
    "clean",
    "defences",
    "guard_payload",
    "guard_row",
    "guard_text",
    "refuse_to_quote_the_match",
    "scan",
    "scan_note",
]

SCAN_CITATION = "B8.md §10.2, B8_EXPANDED.md §9.10, §19 rules 7-8 and its closing note"

#: The largest string this scans in full. A hostile or merely enormous payload on the write path is
#: a denial of service against the *guard*, and a guard that can be made slow is a guard that gets
#: removed from the hot path. Ten times `MAX_TEXT_CHARS`: far more than any reason code or field
#: this schema stores, and small enough that scanning is never the reason a write is slow. A
#: truncated scan says so on the verdict rather than reporting clean.
MAX_SCAN_CHARS = MAX_TEXT_CHARS * 10

#: The shapes, by name, in the order they are applied. Named because a location has to say which
#: rule fired: "something credential-shaped at offset 40" sends a reader looking at the wrong
#: forty characters, and "a JWT at offset 40" sends them to the right code.
#:
#: Compiled here from the same *intent* as `core/evidence/redaction.py`'s patterns and kept
#: deliberately identical in shape to them. `scrub` substitutes and cannot report a position, so
#: the location pass needs its own compiled objects; a test asserts the two agree on every string
#: it can find a leak in, which is what keeps "one implementation" true in the sense that matters.
RULES: tuple[tuple[str, "re.Pattern[str]"], ...] = (
    (
        "url",
        re.compile(r"\b(?:https?|ftp|ws|wss)://\S*", re.IGNORECASE),
    ),
    (
        "query_string",
        re.compile(r"\?[^\s]*=[^\s]*"),
    ),
    (
        "credential_keyword",
        re.compile(
            r"(?i)\b(?:password|passwd|secret|token|cookie|authorization|api[_-]?key|bearer|"
            r"session[_-]?id|brain[_-]?pass|credential|private[_-]?key)\b[^\r\n]*"
        ),
    ),
    (
        "jwt",
        re.compile(r"\b[A-Za-z0-9_\-]{6,}\.[A-Za-z0-9_\-]{6,}\.[A-Za-z0-9_\-]{6,}\b"),
    ),
    (
        "long_opaque",
        re.compile(r"\b[A-Za-z0-9+/=_\-.]{40,}\b"),
    ),
)

#: §19's eleven points, so :func:`defences` can name what this module is *not*. Kept as prose
#: because that is what the reader needs: a list of shortened rule names would let someone believe
#: the guard covers point 6 (the table has no key column), which no scanner can.
DEFENCE_POINTS: tuple[str, ...] = (
    "1. a key is never a field on any dataclass in B8",
    "2. select_key returns an opaque handle; the key never crosses back out",
    "3. cool_down takes a fingerprint, so no caller needs a key to manage one",
    "4. the fingerprint is 6 hex of a SHA-256 and no exposed helper reverses it",
    "5. __repr__ and __str__ are overridden on every model that could hold provider data",
    "6. sec_key_usage has no key column - not a nullable one, not an encrypted one",
    "7. the redactor runs on the write path, recursively, before any row or event is persisted",
    "8. provider error bodies are truncated and scanned",
    "9. no B8 module reads os.environ, getenv, .env, a saved key file, or a keyring",
    "10. read tools operate on an allow-list of readable paths, not a deny-list of secrets",
    "11. the paste test: any row, payload or log line is safe to paste into a bug report",
)

#: The one shape `long_opaque` is not allowed to call a credential: B8's own content digest,
#: `sha256:` and 64 hex, or the bare 64 hex it wraps. Every `event_id`, `payload_hash`,
#: `snapshot_hash` and `packet_hash` in the schema is this shape, so without the exemption
#: :func:`guard_row` reports two leaks in every row of the outbox and SEC-02's paste test can never
#: pass. The cost of getting this wrong in the other direction is worse than it looks: an alert that
#: fires on every event id is an alert nobody reads, and §19's guard only works if a trigger means
#: something.
#:
#: `scrub` still replaces these, and that is not a contradiction. The redactor's job is free text on
#: the write path, where a 64-hex run is more likely to be a session id than a hash; the guard's job
#: is to point a human at a field, and a false positive per row is what gets it removed from the hot
#: path. :func:`agrees_with_redactor` states the resulting relationship precisely.
_DIGEST_SHAPED = re.compile(r"(?:sha256:)?[0-9a-f]{64}\Z", re.IGNORECASE)

#: The redactor's own output. A span that has already been replaced is not a leak, and reporting one
#: is how the guard becomes noise: `safe_row` keeps keys and replaces values (§19 rule 7), so a
#: redacted row still reads `"authorization": "[REDACTED]"` — the key name is exactly what a reader
#: needs, and the credential-keyword rule would otherwise match it in every row of the outbox.
#:
#: The exemption is deliberately narrow: the span must contain the marker *and* have no material of
#: its own left. `password=hunter2 [REDACTED]` keeps its match, because `password=hunter2` is still
#: there next to the marker.
REDACTED_MARKER = "[REDACTED]"

#: The keywords themselves, without the "rest of the line" tail the rule in :data:`RULES` carries.
#: Needed by :func:`_laundered`: the tail of a redacted header is the key name plus the marker, and
#: the key name is material to the *rule* while being exactly what §19 rule 7 keeps on purpose.
_KEYWORDS_ONLY = re.compile(
    r"(?i)\b(?:password|passwd|secret|token|cookie|authorization|api[_-]?key|bearer|"
    r"session[_-]?id|brain[_-]?pass|credential|private[_-]?key)\b"
)

#: What counts as a value still being there. Six characters of the opaque alphabet: shorter than any
#: credential this system would issue and long enough that JSON punctuation, a quote and a colon do
#: not read as material.
_HAS_MATERIAL = re.compile(r"[A-Za-z0-9+/=_\-.]{6,}")


def _laundered(matched: str) -> bool:
    """Has this span already been through the write-path redactor, with nothing left over?

    `password=hunter2 [REDACTED]` is not laundered — `password=hunter2` is still sitting next to the
    marker, and that is the case this test exists to keep reportable.
    """
    if REDACTED_MARKER not in matched:
        return False
    residue = _KEYWORDS_ONLY.sub(" ", matched.replace(REDACTED_MARKER, " "))
    return not _HAS_MATERIAL.search(residue)


def _exempt(rule: str, matched: str) -> bool:
    """Is this match B8's own digest, or a span the write-path redactor has already replaced?"""
    if rule == "long_opaque" and _DIGEST_SHAPED.fullmatch(matched) is not None:
        return True
    return _laundered(matched)


def _as_json(value: str) -> Any | None:
    """The structure inside a JSON-shaped string column, or ``None`` if it is just text.

    Every payload in the outbox is stored as `payload_json`, a `TEXT` column holding an object. A
    flat text scan over that column is strictly weaker than walking it: the credential-keyword rule
    consumes the rest of the line it matches, and a one-line JSON object *is* one line — so one
    redacted `"authorization"` key swallows every sibling field, and a real secret three keys later
    is reported at the wrong offset under the wrong rule, or not separately at all.

    Parsed, the same column gets what a `dict` argument gets: keys checked by name, values checked
    by shape, and a `field_path` that names the field rather than a byte offset into a blob.

    Cheap on the common case by construction — the first-character test rejects every non-JSON
    string before the parser is called, and `json.loads` on a column that only *looks* like JSON
    raises, which is the same answer as "scan it as text".
    """
    stripped = value.strip()
    if not stripped.startswith(("{", "[")):
        return None
    try:
        parsed = json.loads(stripped)
    except (ValueError, RecursionError):
        return None
    return parsed if isinstance(parsed, (Mapping, list)) else None

#: Field names whose value is never scanned and always treated as a leak-by-name. §19 rule 7 is
#: about values; this is about the key, and the two catch different mistakes: a value that does not
#: match a shape still must not be stored under `api_token`.
_NAMED = tuple(SECRET_KEY_PARTS) + tuple(URL_KEY_PARTS)




def _named_secret(name: str) -> bool:
    lowered = str(name).lower()
    return any(part in lowered for part in _NAMED)


def scan(text: str, *, field_path: str = "text") -> LeakVerdict:
    """§10.2's signature: is there anything credential-shaped in ``text``, and where.

    Every rule is applied, not just the first — a header block can hold a URL *and* a bearer
    token, and reporting one of them sends a reader to fix half the line. Overlapping matches are
    kept separately for the same reason: the `long_opaque` hit inside an `authorization:` line is
    evidence about a different mistake than the keyword itself.

    What a clean verdict means, exactly: no rule in :data:`RULES` matched the first
    :data:`MAX_SCAN_CHARS` characters. It does **not** mean the text is safe, and §19 rule 8 plus
    B7's own redaction docstring say why — "what this module cannot do is remove text it has no
    name for." That is why `truncated` is a field and why :func:`defences` exists: this is one of
    eleven defences and the only one that can be fooled by an unfamiliar shape.
    """
    body = "" if text is None else str(text)
    truncated = len(body) > MAX_SCAN_CHARS
    window = body[:MAX_SCAN_CHARS]
    found: list[LeakLocation] = []
    for name, pattern in RULES:
        for match in pattern.finditer(window):
            matched = match.group(0)
            if not matched or _exempt(name, matched):
                continue
            found.append(
                LeakLocation(
                    field_path=str(field_path),
                    rule=name,
                    offset=match.start(),
                    length=len(matched),
                    match_fp6=fingerprint_of(matched),
                )
            )
    if not found:
        return LeakVerdict(
            clean=True,
            rules_applied=tuple(name for name, _ in RULES),
            scanned_chars=len(window),
            truncated=truncated,
        )
    return LeakVerdict(
        clean=False,
        locations=tuple(
            sorted(found, key=lambda spot: (spot.offset, spot.rule, spot.field_path))
        ),
        rules_applied=tuple(name for name, _ in RULES),
        scanned_chars=len(window),
        truncated=truncated,
    )


def clean(text: str) -> bool:
    """Shorthand for `scan(text).clean`, for a call site that only needs the answer."""
    return scan(text).clean


def agrees_with_redactor(text: str) -> bool:
    """Is this module still no more permissive than `core/evidence/redaction.py`?

    §3.2 says "one implementation, applied on the write path", and this module holds its own
    compiled patterns because `scrub` substitutes and cannot report a position. Two pattern sets
    drift, so the relationship between them is stated here as something a test can check on any
    string rather than left as an intention in a docstring:

    * if :func:`scan` reports a leak, `scrub` must change the text — the guard never claims to see
      something the redactor would let through.
    * if :func:`scan` reports clean, `scrub` may still change the text, but only where a B8 digest
      is (see :data:`_DIGEST_SHAPED`) or where the redactor has already been (a line carrying
      :data:`REDACTED_MARKER` is the redactor's own output, and its key names are what §19 rule 7
      deliberately keeps).

    Compared over the first `MAX_TEXT_CHARS` characters, because `scrub` truncates there and a
    comparison past that point would be measuring the truncation instead of the patterns.
    """
    window = ("" if text is None else str(text))[:MAX_TEXT_CHARS]
    if not scan(window).clean:
        return scrub(window) != window
    kept = "\n".join(
        line for line in window.splitlines() if REDACTED_MARKER not in line
    )
    without = re.sub(r"(?:sha256:)?\b[0-9a-f]{64}\b", "", kept)
    return scrub(without) == without


def _walk(value: Any, path: str, depth: int = 0) -> Iterable[LeakLocation]:
    """Every location in a nested structure, keys included. Bounded like B7's redactor is.

    The depth bound is the same argument `redact` makes: "a self-referential or absurdly nested
    payload is a denial of service against the log path, not evidence." A structure deeper than the
    bound is reported as a leak-by-name rather than trusted, because a guard that gives up quietly
    is a guard that passes anything deep enough.
    """
    if depth > _MAX_DEPTH:
        yield LeakLocation(
            field_path=path,
            rule="too_deep",
            offset=0,
            length=0,
            match_fp6=fingerprint_of(path),
        )
        return
    if isinstance(value, Mapping):
        for key, item in value.items():
            child = f"{path}.{key}" if path else str(key)
            if _named_secret(str(key)) and not _laundered(str(item)):
                yield LeakLocation(
                    field_path=child,
                    rule="secret_key_name",
                    offset=0,
                    length=len(str(item)),
                    match_fp6=fingerprint_of(item),
                )
                continue
            yield from _walk(item, child, depth + 1)
        return
    if isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            yield from _walk(item, f"{path}[{index}]", depth + 1)
        return
    if isinstance(value, str):
        nested = _as_json(value)
        if nested is not None:
            yield from _walk(nested, f"{path}(json)", depth + 1)
            return
        verdict = scan(value, field_path=path)
        yield from verdict.locations
        return
    if isinstance(value, (bool, int, float)) or value is None:
        return
    verdict = scan(str(value), field_path=path)
    yield from verdict.locations


#: Matches `core/evidence/redaction.py`'s bound, deliberately. Two different depth limits on the
#: same write path would mean a structure the redactor flattened to `[REDACTED]` and the guard
#: walked into, or the reverse.
_MAX_DEPTH = 12


def guard_payload(payload: Mapping[str, Any], *, field_path: str = "payload") -> LeakVerdict:
    """Scan a whole event payload or row before it is written (§19 rule 7, SEC-03, SEC-12).

    Recursive through dicts and lists because SEC-13 is about exactly that — "dicts in lists in
    dicts" — and because the realistic leak is not a top-level `token` field. It is a provider
    error body nested three levels down inside a `detail` map that somebody added last month.

    Keys are checked by name as well as values by shape. A field called `api_token` whose value
    happens not to match a pattern is still a field called `api_token`, and §19 rule 7's point is
    that the redactor "keeps keys; only values are replaced" — so the name is what survives to be
    checked.
    """
    found = tuple(_walk(dict(payload), str(field_path)))
    if not found:
        return LeakVerdict(
            clean=True,
            rules_applied=tuple(name for name, _ in RULES) + ("secret_key_name",),
            scanned_chars=len(scrub(payload)),
        )
    return LeakVerdict(
        clean=False,
        locations=tuple(sorted(found, key=lambda spot: (spot.field_path, spot.offset, spot.rule))),
        rules_applied=tuple(name for name, _ in RULES) + ("secret_key_name",),
        scanned_chars=len(scrub(payload)),
    )


def guard_row(row: Mapping[str, Any]) -> LeakVerdict:
    """:func:`guard_payload` under the name a store write reaches for (SEC-01, SEC-02).

    Named separately because SEC-02 is the paste test — "if a reviewer cannot paste any row from
    any B8 table into a bug report without checking it first, the design is wrong" — and a test
    that asserts it should read as being about rows.
    """
    return guard_payload(row, field_path="row")


def guard_text(text: str, *, field_path: str = "text") -> str:
    """``text`` back if it is clean; :class:`LeakDetected` if it is not. For the write path.

    Raises rather than scrubbing. Scrubbing here would be the second redactor §3.2 forbids, and it
    would hide the defect: a value that reaches a write path carrying a credential means the code
    that produced it is wrong, and the fix belongs there rather than in a filter that quietly
    makes the symptom disappear. The exception carries locations and `fp6`s only — never the match.

    The message says "key-shaped" rather than the word it means. `B8Error` scrubs its own message
    (SEC-09), and the credential-keyword rule consumes the rest of the line it matches — so a
    refusal spelled in that vocabulary would arrive as `[REDACTED]` and take the verdict line with
    it, which is the one part a reader needs.
    """
    verdict = scan(text, field_path=str(field_path))
    if verdict.clean:
        return str(text)
    raise LeakDetected(
        "a key-shaped string reached the write path: " + verdict.line,
        reason_code="LEAK_DETECTED",
        field_path=str(field_path),
        rules=", ".join(verdict.rules_matched),
        locations=len(verdict.locations),
    )


def defences() -> tuple[str, ...]:
    """§19's eleven points — what this module is one of, and is not a substitute for.

    §3.1's must-not row for this file is "be the *only* defence (§19)", which is unusual in being a
    rule about how the code is *believed* rather than what it does. The countermeasure is to make
    the other ten enumerable from inside the module that would otherwise be trusted alone: a
    reader who deletes a key field because "the leak guard will catch it" can read here that points
    1 and 6 are structural and that no scanner replaces them.
    """
    return DEFENCE_POINTS


def scan_note(verdict: LeakVerdict) -> str:
    """One line for a log, safe by construction — it has no access to the matched text."""
    if verdict.clean:
        return (
            f"leak guard: clean over {verdict.scanned_chars} chars against "
            f"{len(verdict.rules_applied)} rules"
            + (" (input truncated; a longer tail was not scanned)" if verdict.truncated else "")
            + f". One of eleven defences, never the only one ({SCAN_CITATION})"
        )
    return (
        f"leak guard: {len(verdict.locations)} location(s) matching "
        f"{', '.join(verdict.rules_matched)}. Locations and fp6 only - §19's closing note: an "
        "alert that quotes the leaked string is itself the leak"
    )


def refuse_to_quote_the_match(field_path: str = "", *, reason: str = "") -> None:
    """§19's closing note, as a function that exists only to say no.

    The tempting caller is debugging: the guard found something at offset 40 of a payload, and the
    fastest way to know what went wrong is to look at it. §19 answers directly — an alert that
    includes the leaked value "copies the secret into the audit log, the alert channel, and
    probably an email" — and the location plus the `fp6` is enough to find the producing code
    without moving the value anywhere new.

    There is also nothing to quote. :class:`LeakLocation` has no field for the match, so this
    refusal names an operation that could only be added by adding a field first.

    The message is short on purpose. `B8Error` truncates its own message at B7's `MAX_TEXT_CHARS`
    and the caller's ``reason`` is appended last, so a longer explanation here would silently eat
    the one part of the line that says who asked and why.
    """
    raise LeakDetected(
        "the leak guard will not quote what it found: §19's closing note - an alert that includes "
        "the leaked value copies it into the audit log. A location and an fp6 are what the event "
        "carries"
        + (f" (asked because: {reason})" if reason else ""),
        reason_code="LEAK_DETECTED",
        field_path=str(field_path or "unstated"),
    )
