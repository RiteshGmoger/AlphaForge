"""The values `core/security` passes around, and the one that deliberately holds nothing.

§6.8 gives the shapes and §19 gives the rule that shapes them: "a key is never a field on any
dataclass, anywhere in B8. `KeyState` has `fingerprint`." Every type here obeys that by
construction rather than by review — there is no `key`, no `secret`, no `raw`, no `value`, and
:class:`KeyHandle` overrides `__repr__` and `__str__` so the default dataclass rendering cannot
print what a future field might hold (§19 rule 5, SEC-05).

Four families:

1. :class:`ModelEndpoint` and :class:`KeyState` / :class:`CredentialPoolState` — §6.8's pool,
   built from `sec_key_usage` rows by `from_row`, so the pool a decision is made against is the
   pool the database actually holds.
2. :class:`KeyHandle` — §9.10's return type. An opaque token naming *which* key was chosen, for
   a client that resolves the credential itself through the existing chain (§19 rule 9: no B8
   module reads `os.environ`, a keyring, or a `.env`).
3. :class:`LeakLocation` and :class:`LeakVerdict` — §10.2's `scan` result. A location and an
   `fp6`, never the matched text, because §19's closing note says an alert that quotes the leak
   *is* the leak.
4. :class:`BackoffState` — §23.5's row as a value.

The drift guards at the bottom `raise` at import time. `KeyHealth` and `CooldownReason` are the
same closed vocabularies `sec_key_usage`'s `CHECK`s are generated from, and the guard is what
stops this file and the schema disagreeing about whether `THROTTLED` is a health: an enum member
the column refuses is a value that constructs fine and fails at the `INSERT`, three call sites
away from the mistake.

Pure: no clock, no store, no filesystem. Every timestamp is a caller argument, which is what
makes a cooldown boundary a thing a test can sit exactly on.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any, Mapping

from ..b8_store import COOLDOWN_REASONS, KEY_HEALTH
from ..simulation.determinism import fp6
from .errors import (
    CredentialWouldLeak,
    FingerprintMalformed,
    LeakDetected,
    ScopeMalformed,
)

__all__ = [
    "BACKOFF_CITATION",
    "FINGERPRINT_CHARS",
    "POOL_CITATION",
    "BackoffState",
    "CooldownReason",
    "CredentialPoolState",
    "KeyHandle",
    "KeyHealth",
    "KeyState",
    "LeakLocation",
    "LeakVerdict",
    "ModelEndpoint",
    "check_fingerprint",
    "check_scope",
    "fingerprint_of",
]

#: §11 rule 6 and §11.6: "usage rows record a **6-char SHA-256 fingerprint**, never the key."
#: Six is not a security parameter, it is a *log* parameter — enough to tell two keys apart in an
#: alert, far too little to reconstruct one. Widening it would make the column more useful to an
#: attacker and no more useful to an operator.
FINGERPRINT_CHARS = 6

POOL_CITATION = "B8.md §10.1, B8_EXPANDED.md §6.8, §19 rules 1-6"
BACKOFF_CITATION = "B8.md §10.4, B8_EXPANDED.md §23.5, S-14, §21 rule 3"

_HEX = frozenset("0123456789abcdef")


class KeyHealth(str, Enum):
    """§6.8's three. `DISABLED` is terminal until a human intervenes; `COOLDOWN` is not.

    §6.8 separates them deliberately and `disable_key`'s docstring says why: "a pool that quietly
    re-enables a revoked key on a timer is how a `401` loop becomes a lockout."
    """

    HEALTHY = "HEALTHY"
    COOLDOWN = "COOLDOWN"
    DISABLED = "DISABLED"


class CooldownReason(str, Enum):
    """Why a key or a scope is waiting: a status code, never a response body.

    §6.8 is explicit — `cooldown_reason` is "`HTTP403` / `HTTP429` — never a response body" — and
    §19 rule 8 gives the reason: "`requests`/`httpx` exceptions can embed headers." A closed
    vocabulary means a body cannot arrive here even by accident.

    `HTTP402` is the one member B8.md §6.8 does not list, and it is here because the alternative
    was worse in both directions. A gateway answering `402 Budget pool quota has been exhausted`
    used to fall through `cooldown_reason_for` to `None`, so a drained account was the one
    credential failure this ledger never recorded and every worker re-presented on the next
    request. Spending it as `HTTP429` instead would have been a fabricated record — "too fast"
    is not "out of budget", and the two have different remedies. It is a status code, which is
    all §6.8 asks of a member, and it does not disable: see `DISABLING_REASONS`. Recorded in
    `docs/backend/B8_RESULTS.md`, with the reason it is not `HTTP429` and the reason it cools.
    """

    HTTP401 = "HTTP401"
    HTTP402 = "HTTP402"
    HTTP403 = "HTTP403"
    HTTP429 = "HTTP429"
    HTTP5XX = "HTTP5XX"
    TIMEOUT = "TIMEOUT"
    MANUAL = "MANUAL"


def check_fingerprint(value: Any) -> str:
    """``value`` if it is six lowercase hex characters; otherwise :class:`FingerprintMalformed`.

    The check that matters is not the length — it is that a *whole key* fails it. A caller who
    reaches for the credential when the signature asked for a fingerprint is stopped here, before
    the value travels into a column, an event payload, or an exception detail.
    """
    text = "" if value is None else str(value)
    if len(text) != FINGERPRINT_CHARS or not set(text) <= _HEX:
        raise FingerprintMalformed(
            f"a fingerprint is {FINGERPRINT_CHARS} lowercase hex characters",
            fingerprint_length=len(text),
        )
    return text


def fingerprint_of(secret: Any) -> str:
    """The `fp6` of ``secret`` — the one direction that exists (§19 rule 4, SEC-11).

    A thin, named door onto `core.simulation.determinism.fp6` rather than a second
    implementation: `redaction.py` re-exports the same function by identity for the same reason,
    and "B8 has one fingerprint implementation" is only mechanically checkable if there is one
    function.

    There is no inverse and no table mapping a fingerprint back to a key. §19 rule 4 requires
    that absence, and six characters of a SHA-256 makes it structural as well as intentional.
    """
    return fp6(secret)


def check_scope(value: Any) -> str:
    """A backoff scope that is a stable name: non-blank and unpadded.

    `sec_backoff`'s primary key is the scope, so `""` merges every gateway's backoff into one row
    and `" claude "` splits one gateway's across two. Both are invisible until the day the
    backoff fails to apply to the worker that needed it.
    """
    text = "" if value is None else str(value)
    if not text or text.strip() != text:
        raise ScopeMalformed("a backoff scope is a non-blank, unpadded name", scope_length=len(text))
    return text


@dataclass(frozen=True)
class ModelEndpoint:
    """`(gateway, model)` — §10.1's unit of pooling, and nothing else.

    Not a URL. §19 rule 6's neighbour in B7 is the same rule: "B7 logs the endpoint *name*, never
    a URL", and `URL_KEY_PARTS` in `redaction.py` drops a URL-valued field wholesale. An endpoint
    that carried its address would put that address in every log line about a cooldown.
    """

    gateway: str
    model: str

    def __post_init__(self) -> None:
        if not str(self.gateway).strip() or not str(self.model).strip():
            raise ScopeMalformed(
                "an endpoint is a gateway and a model, both named",
                gateway=str(self.gateway),
            )

    @property
    def name(self) -> str:
        return f"{self.gateway}/{self.model}"

    @property
    def scope(self) -> str:
        """The backoff scope for this endpoint's gateway.

        The *gateway*, not the endpoint: §10.4 backs off "WorldQuant and every gateway", and a 429
        is a fact about the account behind the gateway rather than about one model on it. Scoping
        per model would let eight models on one gateway keep hammering it in eight locksteps.
        """
        return str(self.gateway)


@dataclass(frozen=True)
class KeyState:
    """§6.8's `KeyState`. **The key itself is not a field**, and there is nowhere to put one.

    `concurrency` and `rpm_limit` are optional because the honest value is unknown: U-2 says the
    per-gateway request rate is `[UNMEASURED]` and "the pool respects the configured value and
    **never probes** for the real one". `None` here means "no configured bound", which
    :meth:`available` treats as unbounded rather than as zero — a bound nobody set must not become
    a bound of nothing.
    """

    fingerprint: str
    health: str
    in_flight: int = 0
    concurrency: int | None = None
    rpm_used: int = 0
    rpm_limit: int | None = None
    rpm_limit_source: str = "UNMEASURED"
    cooldown_until: str | None = None
    cooldown_reason: str | None = None
    updated_at: str = ""

    def __post_init__(self) -> None:
        check_fingerprint(self.fingerprint)
        if str(self.health) not in KEY_HEALTH:
            raise FingerprintMalformed(
                "a key health is one of the schema's three",
                health=str(self.health),
                fingerprint=str(self.fingerprint),
            )
        if self.cooldown_reason is not None and str(self.cooldown_reason) not in COOLDOWN_REASONS:
            raise FingerprintMalformed(
                "a cooldown reason is a closed status code, never a response body",
                fingerprint=str(self.fingerprint),
            )

    @classmethod
    def from_row(cls, row: Mapping[str, Any]) -> "KeyState":
        """One `sec_key_usage` row as a value. The row has no key column to read (§11.6)."""
        return cls(
            fingerprint=str(row["fingerprint"]),
            health=str(row["health"]),
            in_flight=int(row.get("in_flight") or 0),
            concurrency=None if row.get("concurrency") is None else int(row["concurrency"]),
            rpm_used=int(row.get("rpm_used") or 0),
            rpm_limit=None if row.get("rpm_limit") is None else int(row["rpm_limit"]),
            rpm_limit_source=str(row.get("rpm_limit_source") or "UNMEASURED"),
            cooldown_until=None if row.get("cooldown_until") is None
            else str(row["cooldown_until"]),
            cooldown_reason=None if row.get("cooldown_reason") is None
            else str(row["cooldown_reason"]),
            updated_at=str(row.get("updated_at") or ""),
        )

    @property
    def disabled(self) -> bool:
        return str(self.health) == KeyHealth.DISABLED.value

    def cooling(self, now: str) -> bool:
        """Is this key still inside its cooldown at ``now``?

        A `COOLDOWN` whose `cooldown_until` has passed is not cooling. The store makes the same
        call in :meth:`B8Store.usable_keys` and deliberately does not write `HEALTHY` back — "a
        background sweep that flipped health on a timer would be a second writer of the same
        column" — so the expiry is evaluated, in both places, from the same two values.
        """
        if str(self.health) != KeyHealth.COOLDOWN.value:
            return False
        return str(self.cooldown_until or "") > str(now)

    @property
    def concurrency_free(self) -> bool:
        """Room under the per-key concurrency bound. `None` is unbounded, not zero (U-2)."""
        return self.concurrency is None or int(self.in_flight) < int(self.concurrency)

    @property
    def rate_free(self) -> bool:
        """Room in the per-key rate window. §10.1 rule 2 wants this **and** the one above."""
        return self.rpm_limit is None or int(self.rpm_used) < int(self.rpm_limit)

    def available(self, now: str) -> bool:
        """May this key serve a request at ``now``? All four bounds, never a subset.

        §10.1 rule 2 is the whole sentence: "per-key concurrency **and** per-key rate window —
        both". Either alone is insufficient in a way that is easy to miss — sixty sequential
        requests never exceed a concurrency of one, and two simultaneous requests never exceed
        sixty per minute — and the Claude gateway's 403 at four concurrent requests is what the
        first half was written about.
        """
        return (
            not self.disabled
            and not self.cooling(now)
            and self.concurrency_free
            and self.rate_free
        )

    @property
    def load(self) -> tuple[int, int, str]:
        """The sort key §10.1 rule 1 means by "least-loaded": in flight, then rate, then name.

        `fingerprint` last as a tiebreak, so the choice is deterministic. Two workers reading an
        identical pool pick the same key and one of them loses the `rowcount` race in
        :meth:`B8Store.claim_key` — a decided outcome. Randomising the tiebreak would spread load
        marginally better and make §23.4's race untestable.
        """
        return (int(self.in_flight), int(self.rpm_used), str(self.fingerprint))

    @property
    def limit_measured(self) -> bool:
        """Did the rate limit come from a measurement? U-2 says: not today, and never by probing."""
        return self.rpm_limit is not None and str(self.rpm_limit_source) != "UNMEASURED"


@dataclass(frozen=True)
class CredentialPoolState:
    """§6.8's `CredentialPoolState`: one endpoint, its keys, as of one instant.

    A snapshot, not a live view. The pool a decision was made against is the pool that decision
    can be explained by later, and a mutable object shared between eight workers would make
    "which key was least loaded?" a question with no answer after the fact.
    """

    endpoint: ModelEndpoint
    keys: tuple[KeyState, ...] = ()
    observed_at: str = ""

    @classmethod
    def from_rows(
        cls, endpoint: ModelEndpoint, rows: Any, *, observed_at: str = ""
    ) -> "CredentialPoolState":
        return cls(
            endpoint=endpoint,
            keys=tuple(KeyState.from_row(row) for row in rows),
            observed_at=str(observed_at),
        )

    def usable(self, now: str) -> tuple[KeyState, ...]:
        """Every key that may serve a request at ``now``, least loaded first (§10.1 rule 1)."""
        return tuple(sorted((key for key in self.keys if key.available(now)), key=lambda k: k.load))

    def cooling(self, now: str) -> tuple[KeyState, ...]:
        return tuple(key for key in self.keys if key.cooling(now))

    @property
    def disabled(self) -> tuple[KeyState, ...]:
        return tuple(key for key in self.keys if key.disabled)

    def exhausted(self, now: str) -> bool:
        """§10.1 rule 4: "the endpoint dies only when **every** key is cooling."

        An empty pool is exhausted too, and that is not a technicality — E-53's answer is
        `PROVIDER_UNAVAILABLE` with a fall back to read-only deterministic queries, and a pool with
        no keys configured needs exactly the same answer. Distinguishing them here would produce
        two code paths to the same outcome and one of them would rot.
        """
        return not self.usable(now)

    def note(self, now: str) -> str:
        """One line for an operator: how many keys, how many usable, and why the rest are not."""
        usable = self.usable(now)
        return (
            f"{self.endpoint.name}: {len(self.keys)} keys, {len(usable)} usable, "
            f"{len(self.cooling(now))} cooling, {len(self.disabled)} disabled "
            f"({POOL_CITATION})"
        )


@dataclass(frozen=True)
class KeyHandle:
    """§9.10's return type: which key, never the key. There is no field that could hold one.

    The client resolves the credential itself, through the chain that already owns that
    responsibility (§19 rule 9 — no B8 module reads `os.environ`, a keyring or a `.env`). What
    crosses back out of `select_key` is this: a gateway, a model, and six hex characters.

    `__repr__` and `__str__` are overridden because §19 rule 5 requires it and SEC-05 asserts it:
    "the default `repr` of a dataclass prints everything." Today there is nothing here worth
    hiding, and that is precisely when the override must be added — the day a field arrives is the
    day the default `repr` starts printing it, and nobody rereads a `repr` when adding a field.
    """

    gateway: str
    model: str
    fingerprint: str
    claimed_at: str = ""

    def __post_init__(self) -> None:
        check_fingerprint(self.fingerprint)

    @property
    def endpoint(self) -> ModelEndpoint:
        return ModelEndpoint(gateway=self.gateway, model=self.model)

    @property
    def name(self) -> str:
        return f"{self.gateway}/{self.model}#{self.fingerprint}"

    def __repr__(self) -> str:  # pragma: no cover - exercised through str()
        return f"KeyHandle({self.name})"

    def __str__(self) -> str:
        return self.name

    def reveal(self) -> str:
        """There is nothing to reveal, and asking is the mistake this method names (§19 rule 2).

        A handle whose key could be fetched is a key with an extra step. The tempting caller is a
        sincere one — a client that wants the credential for the header it is about to build — and
        the answer is that resolution happens inside that client, from the chain that owns the
        secret, keyed by the fingerprint. Nothing hands the key back across this boundary.

        The message avoids the word "credential" on purpose, and so does every other refusal in
        this package. `B8Error` scrubs its own message through B7's redactor (SEC-09), and that
        redactor's credential-keyword rule "consumes the rest of its line" — correct for a header
        and ruinous for prose, since a refusal explaining itself would reach the reader as
        `[REDACTED]`. A refusal that cannot be read is not a refusal, so the vocabulary is chosen
        to survive the write path it is subject to.
        """
        raise CredentialWouldLeak(
            "a KeyHandle names a key and never carries one: §19 rule 2 says the key is never "
            "returned, logged, or stored on a model, and rule 9 says no B8 module resolves one. "
            "Resolve it inside the client, by fingerprint",
            reason_code="CREDENTIAL_WOULD_LEAK",
            fingerprint=str(self.fingerprint),
        )


@dataclass(frozen=True)
class LeakLocation:
    """Where a credential-shaped string was found, and nothing about what it said.

    Three fields, chosen so that a human can go and look: which field, how far into it, which rule
    matched, and the `fp6` of the match so two alerts about the same value can be recognised as
    one. §19's closing note is the constraint — "`LEAK_GUARD_TRIGGERED` must not quote the string
    it found" — and SEC-10 asserts it against this type.
    """

    field_path: str
    rule: str
    offset: int
    length: int
    match_fp6: str

    def __post_init__(self) -> None:
        check_fingerprint(self.match_fp6)

    @property
    def line(self) -> str:
        return (
            f"{self.field_path}[{self.offset}:{self.offset + self.length}] matched {self.rule} "
            f"(fp6 {self.match_fp6})"
        )

    @property
    def fields(self) -> dict[str, Any]:
        """The payload shape `LEAK_GUARD_TRIGGERED` carries. No `match`, no `text`, no `value`."""
        return {
            "field_path": str(self.field_path),
            "rule": str(self.rule),
            "offset": int(self.offset),
            "length": int(self.length),
            "match_fp6": str(self.match_fp6),
        }


@dataclass(frozen=True)
class LeakVerdict:
    """§10.2's `scan` result: whether anything credential-shaped was found, and where.

    ``clean`` rather than a bare boolean field named `leaked` in the payload, because the honest
    reading of a clean verdict is narrow and worth writing down: §19 rule 8 and B7's redaction
    docstring both say a scanner "cannot remove text it has no name for". A clean verdict means no
    *known shape* matched, which is why :attr:`rules_applied` travels with it — an audit six months
    from now needs to know which rules were in force, not just that they passed.
    """

    clean: bool
    locations: tuple[LeakLocation, ...] = ()
    rules_applied: tuple[str, ...] = ()
    scanned_chars: int = 0
    truncated: bool = False

    def __post_init__(self) -> None:
        if self.clean and self.locations:
            raise LeakDetected(
                "a clean verdict cannot carry locations",
                reason_code="LEAK_VERDICT_INCOHERENT",
                locations=len(self.locations),
            )
        if not self.clean and not self.locations:
            raise LeakDetected(
                "a leak verdict names where it found something, or it is clean",
                reason_code="LEAK_VERDICT_INCOHERENT",
            )

    @property
    def leaked(self) -> bool:
        return not self.clean

    @property
    def rules_matched(self) -> tuple[str, ...]:
        return tuple(sorted({location.rule for location in self.locations}))

    @property
    def fields(self) -> dict[str, Any]:
        """The event payload. Locations only — the matched text is not in this object to put in it."""
        return {
            "clean": bool(self.clean),
            "locations": [location.fields for location in self.locations],
            "rules_matched": list(self.rules_matched),
            "rules_applied": list(self.rules_applied),
            "scanned_chars": int(self.scanned_chars),
            "truncated": bool(self.truncated),
        }

    @property
    def line(self) -> str:
        if self.clean:
            return (
                f"leak guard clean over {self.scanned_chars} chars against "
                f"{len(self.rules_applied)} rules"
            )
        return "leak guard found " + "; ".join(location.line for location in self.locations)


@dataclass(frozen=True)
class BackoffState:
    """§23.5's row as a value: one scope, how many consecutive failures, and until when.

    ``attempt`` of zero with a row present is a scope that recovered, and it is a different fact
    from no row at all — which is why `B8Store.backoff_state` returns `None` for the second. A
    scope on its fifth failure that succeeds once should not have its sixth failure treated as a
    first, and the surviving row is what remembers.
    """

    scope: str
    attempt: int = 0
    retry_after: str = ""
    delay_seconds: float = 0.0
    reason: str | None = None
    opened_at: str = ""
    updated_at: str = ""

    def __post_init__(self) -> None:
        check_scope(self.scope)
        if self.reason is not None and str(self.reason) not in COOLDOWN_REASONS:
            raise ScopeMalformed(
                "a backoff reason is a closed status code, never a response body",
                scope=str(self.scope),
            )

    @classmethod
    def from_row(cls, row: Mapping[str, Any]) -> "BackoffState":
        return cls(
            scope=str(row["scope"]),
            attempt=int(row.get("attempt") or 0),
            retry_after=str(row.get("retry_after") or ""),
            delay_seconds=float(row.get("delay_seconds") or 0.0),
            reason=None if row.get("reason") is None else str(row["reason"]),
            opened_at=str(row.get("opened_at") or ""),
            updated_at=str(row.get("updated_at") or ""),
        )

    @classmethod
    def clear(cls, scope: str) -> "BackoffState":
        """The state of a scope with no standing backoff — including one that never had one."""
        return cls(scope=check_scope(scope))

    @property
    def open(self) -> bool:
        return int(self.attempt) > 0

    def elapsed(self, now: str) -> bool:
        """May this scope be called at ``now``? String comparison, on purpose.

        Every timestamp in B8 is an ISO-8601 UTC string, and ISO-8601 UTC sorts
        lexicographically. Parsing here would import `datetime` into a module §3.2 keeps free of
        clocks, and the comparison would then depend on a parser's tolerance for a `Z` suffix.
        """
        return not self.open or str(now) >= str(self.retry_after)

    @property
    def fields(self) -> dict[str, Any]:
        return {
            "scope": str(self.scope),
            "attempt": int(self.attempt),
            "retry_after": str(self.retry_after),
            "delay_seconds": float(self.delay_seconds),
            "reason": None if self.reason is None else str(self.reason),
            "opened_at": str(self.opened_at),
            "updated_at": str(self.updated_at),
        }

    @property
    def line(self) -> str:
        if not self.open:
            return f"{self.scope}: no backoff standing"
        return (
            f"{self.scope}: attempt {self.attempt}, waiting {self.delay_seconds:g}s until "
            f"{self.retry_after} after {self.reason}"
        )


# ---------------------------------------------------------------------------
# Drift guards. These `raise` at import, so a mismatch is a failure to start rather than a
# refusal at the first `INSERT` — three call sites away from the enum that caused it.
# ---------------------------------------------------------------------------

if tuple(member.value for member in KeyHealth) != tuple(KEY_HEALTH):
    raise ScopeMalformed(  # pragma: no cover - import-time guard
        "KeyHealth and sec_key_usage's CHECK have drifted apart",
        reason_code="VOCABULARY_DRIFT",
        enum=", ".join(member.value for member in KeyHealth),
        schema=", ".join(KEY_HEALTH),
    )

if tuple(member.value for member in CooldownReason) != tuple(COOLDOWN_REASONS):
    raise ScopeMalformed(  # pragma: no cover - import-time guard
        "CooldownReason and the schema's closed status codes have drifted apart",
        reason_code="VOCABULARY_DRIFT",
        enum=", ".join(member.value for member in CooldownReason),
        schema=", ".join(COOLDOWN_REASONS),
    )
