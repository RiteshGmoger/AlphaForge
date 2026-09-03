"""§10.1's five rules as pure functions over a pool snapshot. Nothing here holds a key.

§3.1's row for this file is two columns. Must: "per-key health". Must not: "**log, return, or
`repr` a key**." The second column is satisfied structurally — there is no key in
:class:`KeyState`, no key in :class:`KeyHandle`, and no argument to any function here that could
carry one — and the refusals at the bottom exist for the reader who is about to add one.

§10.1's five rules, and where each lives:

1. **Least-loaded healthy key wins** — :func:`rank`, which sorts on `KeyState.load`:
   `in_flight`, then `rpm_used`, then `fingerprint`. Deterministic to the last field, because
   §23.4's race ("two workers selecting the same key") is only testable if two workers reading one
   pool make the same choice and one of them loses on `rowcount`.
2. **Per-key concurrency and per-key rate window — both** — `KeyState.available`, which is four
   bounds and not a subset. Either bound alone is insufficient in a way that looks fine in
   testing: sixty sequential requests never exceed a concurrency of one.
3. **A 403/429 cools that key only** — :func:`cooldown_for` returns a request naming one
   fingerprint, and there is no function here that takes a gateway and cools it.
4. **The endpoint dies only when every key is cooling** — :func:`choose` raises
   :class:`PoolExhausted` when and only when `CredentialPoolState.usable(now)` is empty, and E-53
   says what the caller does with that: `PROVIDER_UNAVAILABLE`, fall back to read-only
   deterministic queries, **no retry storm**.
5. **Usage rows record a 6-char fingerprint, never the key** — the only fingerprint constructor
   reachable from here is `contracts.fingerprint_of`, which is `fp6` by identity.

The cooldown *durations* are `[UNMEASURED]`, and the table says so rather than hiding three
literals in three branches. U-2 forbids probing a gateway for its real limits, and §10.1's one
observed number — the Claude gateway's 403 at four concurrent requests — is a concurrency
observation, not a duration. So :data:`COOLDOWN_SECONDS` is marked, `POLICY` where a policy is
what it is, and E-54 falls out for free: a key added at runtime joins the pool `HEALTHY` because
the pool is a snapshot of rows and nothing here caches one.

Pure: no clock, no store, no `random`, no filesystem. `now` is always a caller argument, which is
what lets a test sit exactly on a cooldown boundary instead of near it.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..judges.severity import ThresholdSource
from .contracts import (
    CooldownReason,
    CredentialPoolState,
    KeyHandle,
    KeyState,
    ModelEndpoint,
    check_fingerprint,
)
from .errors import CredentialWouldLeak, KeyUnknown, PoolExhausted

__all__ = [
    "COOLDOWN_SECONDS",
    "DISABLING_REASONS",
    "POOL_RULES",
    "CooldownRequest",
    "choose",
    "cooldown_for",
    "disables",
    "exhaustion_note",
    "handle_for",
    "pool_note",
    "rank",
    "refuse_to_read_a_key",
    "refuse_to_share_a_cooldown",
    "seconds_for",
]

#: §10.1's five rules, in the spec's own words, so a reader can check the code against the list
#: without opening the spec — and so a rule that gets dropped in a refactor leaves a visible hole.
POOL_RULES: tuple[str, ...] = (
    "least-loaded healthy key wins",
    "per-key concurrency and per-key rate window - both",
    "a 403/429 cools that key only",
    "the endpoint dies only when every key is cooling",
    "usage rows record a 6-char SHA-256 fingerprint, never the key",
)

#: How long each status code cools a key, by name, with its source marked. Not literals in
#: branches: §3.1's argument for `thresholds.py` applies verbatim here — "thresholds scattered
#: across watchers are thresholds nobody can review".
#:
#: `HTTP401` is `POLICY` at zero because a 401 does not cool a key at all: it disables it. A
#: credential that is rejected as invalid will be rejected again in four minutes, and a pool that
#: retries it on a timer turns one bad key into a permanent 401 loop (§6.8, `disable_key`).
COOLDOWN_SECONDS: dict[str, tuple[float, ThresholdSource, str]] = {
    CooldownReason.HTTP401.value: (
        0.0,
        ThresholdSource.POLICY,
        "a 401 disables rather than cools: a key that is rejected as invalid is still invalid "
        "later, and re-trying it on a timer is how a 401 loop becomes a lockout",
    ),
    CooldownReason.HTTP403.value: (
        240.0,
        ThresholdSource.UNMEASURED,
        "the 240s in B8.md §10.1's diagram is an illustration, not a measurement; nobody has "
        "measured how long the Claude gateway's 'abusive or non-compliant use' lasts, and U-2 "
        "forbids probing for it",
    ),
    CooldownReason.HTTP402.value: (
        300.0,
        ThresholdSource.UNMEASURED,
        "the longest wait here and still bounded: a drained budget is refilled by a billing "
        "action or a provider-side reset, neither of which this process can observe, so a "
        "shorter number would only buy another 402 - and it cools rather than disables because "
        "a spent balance is not a revoked credential",
    ),
    CooldownReason.HTTP429.value: (
        60.0,
        ThresholdSource.UNMEASURED,
        "one minute is the window a per-minute rate limit is expressed in, which is a guess about "
        "the limit's shape rather than a measurement of this gateway's",
    ),
    CooldownReason.HTTP5XX.value: (
        30.0,
        ThresholdSource.UNMEASURED,
        "a server error is not the key's fault, so this is the shortest cooldown here; it exists "
        "at all so eight workers do not all discover the same outage at once",
    ),
    CooldownReason.TIMEOUT.value: (
        30.0,
        ThresholdSource.UNMEASURED,
        "a timeout may be the network, the gateway, or this key's queue position - unknowable "
        "from here, so it is treated as the mildest thing it could be",
    ),
    CooldownReason.MANUAL.value: (
        0.0,
        ThresholdSource.POLICY,
        "a human said stop, and a human says start: zero, because a manual intervention that "
        "expires on a timer is not an intervention",
    ),
}

#: Reasons that take a key **out** of the pool rather than resting it. §6.8: "`DISABLED` is not a
#: long cooldown", and the separation is the difference between a gateway under load and a
#: credential that has been revoked.
DISABLING_REASONS: tuple[str, ...] = (CooldownReason.HTTP401.value, CooldownReason.MANUAL.value)


def seconds_for(reason: str | CooldownReason) -> float:
    """How long ``reason`` rests a key, from :data:`COOLDOWN_SECONDS` and nowhere else.

    Raises for an unknown reason rather than defaulting. A default here would be a threshold
    nobody reviewed, applied to a status code nobody expected — and the closed vocabulary exists
    precisely so an unexpected one is a visible refusal.
    """
    name = reason.value if isinstance(reason, CooldownReason) else str(reason)
    if name not in COOLDOWN_SECONDS:
        raise KeyUnknown(
            "no cooldown is defined for that reason, and a default would be an unreviewed "
            "threshold applied to an unexpected status code",
            reason_code="COOLDOWN_REASON_UNKNOWN",
            cooldown_reason=name,
        )
    return float(COOLDOWN_SECONDS[name][0])


def disables(reason: str | CooldownReason) -> bool:
    """Does ``reason`` disable the key instead of cooling it? §6.8's separation, in one place."""
    name = reason.value if isinstance(reason, CooldownReason) else str(reason)
    return name in DISABLING_REASONS


@dataclass(frozen=True)
class CooldownRequest:
    """§9.10's `cool_down(fingerprint, reason, seconds)` as a value, before anybody writes it.

    A value rather than a call because the write is a transaction the store owns, and because the
    decision "this 403 rests key `a3f9c1` for 240 seconds" is worth being able to inspect, log and
    test without a database. `disabling` is computed from the reason, so a caller cannot cool a
    401 by passing the wrong flag.

    ``until`` is a caller-supplied instant, not `now + seconds` computed here. §3.2 keeps this
    module clock-free, and the arithmetic on ISO-8601 strings belongs where a clock already is.
    """

    fingerprint: str
    reason: str
    seconds: float
    until: str
    disabling: bool = False

    def __post_init__(self) -> None:
        check_fingerprint(self.fingerprint)
        if str(self.reason) not in COOLDOWN_SECONDS:
            raise KeyUnknown(
                "a cooldown reason is one of the closed status codes",
                reason_code="COOLDOWN_REASON_UNKNOWN",
                cooldown_reason=str(self.reason),
            )

    @property
    def line(self) -> str:
        verb = "disables" if self.disabling else f"cools for {self.seconds:g}s until {self.until}"
        return f"{self.reason} {verb} key {self.fingerprint}"

    @property
    def note(self) -> str:
        """Why this duration, in the words of the table it came from."""
        return COOLDOWN_SECONDS[str(self.reason)][2]

    @property
    def source(self) -> ThresholdSource:
        return COOLDOWN_SECONDS[str(self.reason)][1]


def cooldown_for(
    fingerprint: str, reason: str | CooldownReason, *, until: str, seconds: float | None = None
) -> CooldownRequest:
    """One key's cooldown, for one status code. §10.1 rule 3: **that key only**.

    There is deliberately no sibling that takes a gateway. A 403 arrives on one request made with
    one key, and cooling the gateway would rest keys that never saw the error — which is both
    wrong and self-fulfilling, since the endpoint then reports itself exhausted (rule 4) on the
    evidence of one key's failure.

    ``seconds`` overrides the table only when a caller has something better: a `Retry-After`
    header is a *measured* instruction from the gateway, and honouring it is not the same as
    inventing a threshold. The override is not scrubbed of meaning — it still travels with the
    table's note, so a reader can see what it replaced.
    """
    name = reason.value if isinstance(reason, CooldownReason) else str(reason)
    return CooldownRequest(
        fingerprint=check_fingerprint(fingerprint),
        reason=name,
        seconds=float(seconds_for(name) if seconds is None else max(0.0, float(seconds))),
        until=str(until),
        disabling=disables(name),
    )


def rank(pool: CredentialPoolState, *, now: str) -> tuple[KeyState, ...]:
    """The pool's usable keys, least loaded first (§10.1 rule 1).

    A tuple rather than a generator: the caller is about to try them in order and may need to try
    the second one when the first loses `claim_key`'s `rowcount` race, and a consumed generator
    would make that retry silently skip a key.
    """
    return pool.usable(str(now))


def handle_for(endpoint: ModelEndpoint, key: KeyState, *, now: str) -> KeyHandle:
    """The opaque handle for one chosen key (§9.10, §19 rule 2).

    Built from the endpoint and the fingerprint, so the handle carries no more than the row does.
    """
    return KeyHandle(
        gateway=endpoint.gateway,
        model=endpoint.model,
        fingerprint=check_fingerprint(key.fingerprint),
        claimed_at=str(now),
    )


def choose(pool: CredentialPoolState, *, now: str) -> KeyHandle:
    """§9.10's `select_key`, without the claim: the least-loaded usable key, as a handle.

    Raises :class:`PoolExhausted` when nothing is usable — which is rule 4 exactly, since
    `usable` already applies health, cooldown expiry, concurrency and rate. E-53's answer to that
    exception is `PROVIDER_UNAVAILABLE` and a fall back to read-only deterministic queries;
    F-41's is "not a retry storm". Returning `None` here would make both of those a caller's
    afterthought.

    This is the *decision*. The `in_flight` increment that makes it safe under concurrency is
    `B8Store.claim_key`, called in the same transaction that wins the row — §23.4's last line —
    and `security_ledger.select_key` is where the two are put together.
    """
    ranked = rank(pool, now=now)
    if not ranked:
        raise PoolExhausted(
            "every key on this endpoint is cooling, disabled, or at its limit: §10.1 rule 4 says "
            "the endpoint dies only when every key is cooling, and E-53 answers with "
            "PROVIDER_UNAVAILABLE and read-only queries - never a retry storm (F-41)",
            reason_code="POOL_EXHAUSTED",
            gateway=pool.endpoint.gateway,
            model=pool.endpoint.model,
            keys=len(pool.keys),
            cooling=len(pool.cooling(str(now))),
            disabled=len(pool.disabled),
        )
    return handle_for(pool.endpoint, ranked[0], now=now)


def pool_note(pool: CredentialPoolState, *, now: str) -> str:
    """One paragraph for an operator: the pool, its bounds, and what is unmeasured about them."""
    ranked = rank(pool, now=now)
    unmeasured = sorted(
        name for name, (_, source, _) in COOLDOWN_SECONDS.items()
        if source is ThresholdSource.UNMEASURED
    )
    return (
        f"{pool.note(str(now))}. Least loaded first: "
        + (", ".join(key.fingerprint for key in ranked) if ranked else "none")
        + f". Cooldown durations for {', '.join(unmeasured)} are [UNMEASURED] (U-2 forbids "
        "probing a gateway for its real limits), and no key's rate limit is measured either"
    )


def exhaustion_note(pool: CredentialPoolState, *, now: str) -> str:
    """What a caller should do when the pool is empty, in one sentence (E-53, F-38, F-41)."""
    return (
        f"{pool.endpoint.name}: {len(pool.keys)} keys, none usable at {now} - "
        f"{len(pool.cooling(str(now)))} cooling, {len(pool.disabled)} disabled. E-53: emit "
        "PROVIDER_UNAVAILABLE, keep serving read-only deterministic queries, keep rendering the "
        "UI, and do not retry - F-41 calls the retry the failure"
    )


def refuse_to_read_a_key(fingerprint: str = "", *, reason: str = "") -> None:
    """§3.1's must-not row for this file, as a function that exists only to say no.

    The tempting caller is the honest one: a client assembling an `Authorization` header needs the
    credential, and this module knows which key was chosen. §19 rules 1-3 answer it — the key is
    never a field, `select_key` returns a handle, and `cool_down` takes a fingerprint precisely so
    that *no caller needs a key to manage one*. Resolution happens inside the client, from the
    chain that already owns the secret, keyed by the fingerprint this module hands over.

    The message says "pool" where a reader would expect "credential", and that is not squeamishness:
    `B8Error` scrubs its own message (SEC-09) with B7's redactor, whose credential-keyword rule
    consumes the rest of the line it matches. A refusal written in the vocabulary it is refusing
    arrives as `[REDACTED]`, which explains nothing to the person it was written for. It is also
    kept short, because the same base class truncates at `MAX_TEXT_CHARS` and ``reason`` is appended
    last — the part a reader most needs is the part a long sentence here would cut off.
    """
    raise CredentialWouldLeak(
        "the pool will not read, return, log or repr a key: §3.1's must-not row and §19 rules 1-3. "
        "It holds fingerprints, and the client is what resolves one into a header"
        + (f" (asked because: {reason})" if reason else ""),
        reason_code="CREDENTIAL_WOULD_LEAK",
        fingerprint=str(fingerprint or "unstated"),
    )


def refuse_to_share_a_cooldown(gateway: str, *, reason: str = "") -> None:
    """The same refusal under the name a "cool the whole gateway" shortcut would reach for.

    §10.1 rule 3 is "a 403/429 cools **that key only**", and the failure this prevents is
    self-inflicted: cooling every key on the evidence of one key's 403 makes rule 4 fire — every
    key is cooling — so the endpoint declares itself dead because one credential was throttled.

    Short, like :func:`refuse_to_read_a_key`, because `B8Error` truncates at `MAX_TEXT_CHARS` and
    ``reason`` is appended last: a longer sentence here would eat the part that says who asked.
    """
    raise CredentialWouldLeak(
        f"the pool will not cool every key on {gateway}: §10.1 rule 3 cools that key only, and "
        "resting the gateway on one key's 403 makes rule 4 fire - the endpoint then calls itself "
        "exhausted"
        + (f" (asked because: {reason})" if reason else ""),
        reason_code="CREDENTIAL_WOULD_LEAK",
        gateway=str(gateway),
    )
