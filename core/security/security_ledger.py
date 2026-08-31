"""The only module in `core/security` that touches a store. Nothing here decides anything.

Every other file in this package is arithmetic and text over frozen values, and that split is not
cosmetic here — it is what §23.4 requires. Its last row reads: "two workers selecting the same key
— per-key `in_flight` is incremented under the same transaction that selects, and `rowcount`
decides the winner." A pure `choose(pool)` cannot honour that on its own, because the selection has
to *be* the write. So §9.10's `select_key(endpoint) -> KeyHandle` lands here as two halves that only
this file puts together: `credential_pool.rank` orders the keys and `B8Store.claim_key` claims one,
and the loop over the ranking is what turns a lost race into "try the next key" instead of a 403.

Four seams, and what each one is for:

- **`select_key`** — rank, claim, and on `False` move to the next key. When every key answers
  `False` the endpoint is exhausted (§10.1 rule 4): this raises :class:`PoolExhausted` after
  recording `ENDPOINT_EXHAUSTED`, and E-53's answer for the caller is `PROVIDER_UNAVAILABLE` with a
  fall back to read-only deterministic queries. F-41 names the wrong answer: "not a retry storm."
- **`cool_down`** — §9.10's `cool_down(fingerprint, reason, seconds)`. Routed to `cool_key` or
  `disable_key` by `credential_pool.disables`, so the §6.8 separation ("`DISABLED` is not a long
  cooldown") is decided in one place from the reason rather than by whichever writer a caller
  picked.
- **`backoff_wait`** — §9.10's fourth signature and §23.5's one lock. Reads `sec_backoff`, returns
  a number, and **does not sleep**: §23.2 forbids a sleep inside an open transaction, and blocking
  here would hold the SQLite write lock for the length of a five-minute backoff, so eight workers
  coordinating their retries would serialise on the database instead of on the clock.
- **`record_leak`** — §19's `LEAK_GUARD_TRIGGERED`, carrying locations and `fp6`s. The payload is
  built from :class:`LeakVerdict`, which has no field the matched text could be in, so §19's
  closing note ("an alert that reports a leak by including the leaked value copies the secret into
  the audit log, the alert channel, and probably an email") is enforced by the type rather than by
  care at the call site.

Two things this module deliberately does not have. There is no `resolve_key`, and no function that
takes or returns a credential — §19 rules 1-3 and 9, and the refusals in `credential_pool.py` and
`contracts.py` name that boundary where a reader would look for it. And there is no HTTP client:
a 403 arrives *at the caller*, which then reports it here. A ledger that made the request would be
the module that had to hold the key.

Deliberately **not** re-exported from `core/security/__init__.py`, following every other B8 stage —
and here the discipline is also load-bearing, because `core/b8_errors.py` imports
`core.security.redaction` while `B8Error` is still being defined. `from core.security import
select_key` raises `ImportError`, and a test asserts both halves of that.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Mapping

from .backoff import (
    DEFAULT_POLICY,
    BackoffPlan,
    BackoffPolicy,
    plan_for,
    remaining_seconds,
    require_elapsed,
    retry_after_for,
)
from .contracts import (
    BackoffState,
    CooldownReason,
    CredentialPoolState,
    KeyHandle,
    LeakVerdict,
    ModelEndpoint,
    check_fingerprint,
    check_scope,
)
from .credential_pool import (
    CooldownRequest,
    cooldown_for,
    disables,
    exhaustion_note,
    rank,
    seconds_for,
)
from .errors import PoolExhausted
from .leak_guard import guard_payload, guard_row, scan

if TYPE_CHECKING:  # pragma: no cover - import cycle avoidance only
    from ..b8_store import B8Store

__all__ = [
    "BackoffReceipt",
    "CooldownReceipt",
    "LeakReceipt",
    "backoff_state_for",
    "backoff_wait",
    "clear_backoff",
    "cool_down",
    "guard_before_write",
    "open_backoff",
    "pool_for",
    "record_leak",
    "release_key",
    "report_unavailable",
    "require_ready",
    "select_key",
]


def pool_for(store: "B8Store", endpoint: ModelEndpoint, *, now: str) -> CredentialPoolState:
    """The pool as the rows have it, at ``now``. A snapshot, and nothing caches it.

    E-54 falls out of that: "a key added at runtime joins the pool." There is no registry to
    invalidate and no in-memory pool to refresh, because the pool *is* `sec_key_usage` read at the
    moment somebody asked.

    Read through `key_pool` rather than `usable_keys`, which is the narrower reader and the wrong
    one here. `usable_keys` filters cooling and disabled rows out at the database, so a snapshot
    built from it holds only the keys that can serve — and then §10.1 rule 4 ("the endpoint dies
    only when **every** key is cooling") cannot be distinguished from "the endpoint has no keys",
    and `exhaustion_note` tells an operator that a pool of eight has zero keys. The bounds are
    applied by `CredentialPoolState.usable`, which applies all four of them, so nothing is lost by
    filtering in Python and the cooling keys stay visible to the code that has to report them.
    """
    rows = [
        row
        for row in store.key_pool(gateway=endpoint.gateway)
        if str(row.get("model") or "") == endpoint.model
    ]
    return CredentialPoolState.from_rows(endpoint, rows, observed_at=str(now))


def select_key(
    store: "B8Store",
    endpoint: ModelEndpoint,
    *,
    now: str,
    updated_at: str = "",
) -> KeyHandle:
    """§9.10's `select_key`: the least-loaded usable key, claimed, as a handle (§10.1, §23.4).

    The loop is the point. `rank` gives an order and `claim_key` decides; a `False` means another
    worker won that row between the read and the write, and the answer is the next key rather than
    a retry of the same one — retrying the winner is how two workers become four concurrent
    requests on one credential, which is the 403 §10.1 was written about.

    `KEY_UNKNOWN` from `claim_key` is not caught. It means the row vanished between the read and
    the claim, which no ordinary operation does; swallowing it would turn a schema or a delete
    somebody did by hand into a pool that quietly reports itself exhausted.
    """
    stamp = str(updated_at or now)
    pool = pool_for(store, endpoint, now=now)
    for key in rank(pool, now=str(now)):
        if store.claim_key(
            gateway=endpoint.gateway,
            model=endpoint.model,
            fingerprint=key.fingerprint,
            now=str(now),
            updated_at=stamp,
        ):
            return KeyHandle(
                gateway=endpoint.gateway,
                model=endpoint.model,
                fingerprint=key.fingerprint,
                claimed_at=str(now),
            )
    store.record_security_event(
        event_type="ENDPOINT_EXHAUSTED",
        aggregate_id=endpoint.name,
        occurred_at=stamp,
        payload={
            "gateway": endpoint.gateway,
            "model": endpoint.model,
            "keys": len(pool.keys),
            "cooling": len(pool.cooling(str(now))),
            "disabled": len(pool.disabled),
            "observed_at": str(now),
        },
    )
    raise PoolExhausted(
        exhaustion_note(pool, now=str(now)),
        reason_code="POOL_EXHAUSTED",
        gateway=endpoint.gateway,
        model=endpoint.model,
        keys=len(pool.keys),
        cooling=len(pool.cooling(str(now))),
        disabled=len(pool.disabled),
    )


def release_key(store: "B8Store", handle: KeyHandle, *, updated_at: str) -> bool:
    """Give back the concurrency slot :func:`select_key` took. `False` if it was already back.

    `False` is the ordinary outcome after a 403, not an error: `cool_key` zeroes `in_flight` for
    the whole key, so the release that follows the failure it caused has nothing to decrement. A
    caller that treats `False` as a defect will log one per cooldown.
    """
    return store.release_key(
        gateway=handle.gateway,
        model=handle.model,
        fingerprint=check_fingerprint(handle.fingerprint),
        updated_at=str(updated_at),
    )


@dataclass(frozen=True)
class CooldownReceipt:
    """What happened to one key: rested, taken out, or already out. Never why in the gateway's words.

    ``applied`` is `False` when the store declined — a key that is already `DISABLED` does not get
    cooled, because that would overwrite the record of why it was disabled with a later and milder
    reason.
    """

    request: CooldownRequest
    applied: bool
    disabled: bool

    @property
    def line(self) -> str:
        if not self.applied:
            return f"{self.request.fingerprint} was already out of the pool; {self.request.reason} changed nothing"
        return self.request.line

    @property
    def fields(self) -> dict[str, Any]:
        return {
            "fingerprint": self.request.fingerprint,
            "reason": self.request.reason,
            "seconds": float(self.request.seconds),
            "until": self.request.until,
            "applied": bool(self.applied),
            "disabled": bool(self.disabled),
        }


def cool_down(
    store: "B8Store",
    endpoint: ModelEndpoint,
    fingerprint: str,
    reason: str | CooldownReason,
    *,
    now: str,
    seconds: float | None = None,
    until: str = "",
) -> CooldownReceipt:
    """§9.10's `cool_down`: rest **that key only** (§10.1 rule 3), or disable it (§6.8).

    Which of the two is decided from the reason by `credential_pool.disables`, never by a flag a
    caller passes. A `401` re-tried on a timer is how one revoked credential becomes a permanent
    `401` loop, and leaving that choice at the call site means the day someone passes
    `disabling=False` for a 401 the pool starts looping.

    ``seconds`` is the gateway's `Retry-After` when there is one — a measurement it volunteered,
    which U-2's ban on *probing* does not cover — and the table's figure otherwise. There is
    deliberately no sibling that takes a gateway: cooling every key on one key's 403 makes rule 4
    fire, so the endpoint declares itself dead on the evidence of a single throttled credential.
    """
    name = reason.value if isinstance(reason, CooldownReason) else str(reason)
    rest = 0.0 if disables(name) else _seconds(name, seconds)
    request = cooldown_for(
        check_fingerprint(fingerprint),
        name,
        until=str(until) or retry_after_for(now, rest),
        seconds=seconds,
    )
    if request.disabling:
        applied = store.disable_key(
            gateway=endpoint.gateway,
            model=endpoint.model,
            fingerprint=request.fingerprint,
            cooldown_reason=request.reason,
            updated_at=str(now),
            cooldown_until=request.until,
        )
    else:
        applied = store.cool_key(
            gateway=endpoint.gateway,
            model=endpoint.model,
            fingerprint=request.fingerprint,
            cooldown_until=request.until,
            cooldown_reason=request.reason,
            updated_at=str(now),
        )
    return CooldownReceipt(request=request, applied=bool(applied), disabled=request.disabling)


def _seconds(reason: str, override: float | None) -> float:
    return float(seconds_for(reason) if override is None else max(0.0, float(override)))


# -- §23.5's one lock: the process-global backoff -----------------------------


def backoff_state_for(store: "B8Store", scope: str) -> BackoffState | None:
    """`sec_backoff`'s row for ``scope``, or `None` if this scope has never been in trouble.

    `None` and `attempt = 0` are different answers and both are wanted: never in trouble versus
    recovered from trouble. `backoff.next_attempt` treats them the same on purpose — a scope that
    recovered starts its next streak at one — but the caller that asks "has this ever happened"
    gets a straight answer instead of inferring it from a zero.
    """
    row = store.backoff_state(check_scope(scope))
    return None if row is None else BackoffState.from_row(row)


def backoff_wait(
    store: "B8Store",
    scope: str,
    *,
    now: str,
    policy: BackoffPolicy = DEFAULT_POLICY,
) -> float:
    """§9.10's `backoff_wait(scope) -> float`: seconds this caller must wait. It does not sleep.

    The number comes from the *row*, not from this process, and that is the whole of §23.5. Every
    worker reads the same `retry_after` and so every worker waits until the same instant; a
    memory-local backoff with eight workers is eight independent waits, "which is exactly the
    lockstep pattern it was meant to prevent."

    Zero means proceed. Nothing here blocks — §23.2 forbids a sleep inside an open transaction, and
    `backoff.refuse_to_sleep` is the named refusal for the caller who would rather this did the
    waiting.
    """
    return remaining_seconds(backoff_state_for(store, scope), now=str(now), policy=policy)


def require_ready(store: "B8Store", scope: str, *, now: str) -> None:
    """Raise :class:`BackoffNotElapsed` if ``scope`` is still waiting (§21 rule 3, S-14).

    For the call site that must not proceed rather than one that wants a duration. The distinction
    S-14 draws is that the wait belongs to the scope: a worker that has not personally slept is
    not thereby permitted, and this is the check that says so before a request is built.
    """
    require_elapsed(backoff_state_for(store, scope), now=str(now), scope=check_scope(scope))


@dataclass(frozen=True)
class BackoffReceipt:
    """A computed backoff and whether this worker's version of it is the one that stands.

    ``adopted`` is `False` when a longer wait was already recorded — the ordinary outcome for seven
    of eight workers that see the same 429 within a second, and the mechanism that makes one
    coordinated backoff out of eight independent computations. `False` is not a failure and a caller
    that retries on it has rebuilt the storm.

    ``standing`` is the row as it is *after* the write, so a caller that lost gets the wait it must
    actually honour rather than the one it computed.
    """

    plan: BackoffPlan
    adopted: bool
    standing: BackoffState | None

    @property
    def seconds(self) -> float:
        """What this worker must wait: the row's number when it lost, its own when it won."""
        if self.adopted or self.standing is None:
            return float(self.plan.delay_seconds)
        return float(self.standing.delay_seconds)

    @property
    def retry_after(self) -> str:
        if self.adopted or self.standing is None:
            return str(self.plan.retry_after)
        return str(self.standing.retry_after)

    @property
    def line(self) -> str:
        if self.adopted:
            return f"{self.plan.line} (this worker's wait is the one standing)"
        return (
            f"{self.plan.line} - not adopted: a longer wait already stands until "
            f"{self.retry_after}, and honouring it is what makes the backoff process-global"
        )


def open_backoff(
    store: "B8Store",
    scope: str,
    reason: str | CooldownReason,
    *,
    now: str,
    worker: str,
    policy: BackoffPolicy = DEFAULT_POLICY,
    retry_after_header: float | None = None,
) -> BackoffReceipt:
    """§10.4: this scope failed, so compute a jittered delay and offer it to the shared row.

    Offer, not set. `B8Store.open_backoff` only accepts a `retry_after` later than the one stored,
    so the longest of the eight computed delays wins and the rest are told `False` — the opposite
    rule, last-writer-wins, would let the worker that drew the smallest jitter shorten a wait every
    other worker had agreed to.

    ``worker`` is required because the jitter is keyed on it. Two workers hitting the same failure
    at the same attempt count must not compute the same delay, and a defaulted `worker` is how they
    would.
    """
    state = backoff_state_for(store, scope)
    plan = plan_for(
        scope,
        reason,
        now=str(now),
        worker=str(worker),
        state=state,
        policy=policy,
        retry_after_header=retry_after_header,
    )
    adopted = store.open_backoff(
        scope=plan.scope,
        attempt=plan.attempt,
        delay_seconds=plan.delay_seconds,
        retry_after=plan.retry_after,
        reason=plan.reason,
        opened_at=str(now),
        updated_at=str(now),
    )
    return BackoffReceipt(plan=plan, adopted=bool(adopted), standing=backoff_state_for(store, scope))


def clear_backoff(store: "B8Store", scope: str, *, now: str) -> bool:
    """A scope succeeded: clear the shared wait. `False` when there was nothing standing.

    The row survives as `attempt = 0` rather than being deleted, so the next failure is visible as
    the next failure of a scope with history. Clearing is a real event and reporting `False` as
    recovery would announce a recovery from a problem that never happened.
    """
    return store.clear_backoff(scope=check_scope(scope), updated_at=str(now))


# -- §19's write-path guard --------------------------------------------------


@dataclass(frozen=True)
class LeakReceipt:
    """The verdict, and the event id if one was written. Carries no matched text — it cannot.

    :class:`LeakVerdict` has no field a match could be in and neither has
    :class:`~.contracts.LeakLocation`, so this receipt cannot quote what was found even by
    accident. §19's closing note is the reason and SEC-10 is the assertion.
    """

    verdict: LeakVerdict
    event_id: str | None
    source: str

    @property
    def leaked(self) -> bool:
        return not self.verdict.clean

    @property
    def line(self) -> str:
        return f"{self.source}: {self.verdict.line}"


def record_leak(
    store: "B8Store",
    verdict: LeakVerdict,
    *,
    now: str,
    source: str,
) -> LeakReceipt:
    """Emit `LEAK_GUARD_TRIGGERED` for a dirty verdict. A clean one writes nothing.

    A clean scan is not an event. §19's guard runs on every write, so recording the clean ones
    would put one row in the outbox per row written and the alert nobody can find would be the one
    that mattered.

    The payload is `verdict.fields` — locations, offsets, lengths, rule names and `fp6`s — plus the
    name of the code that scanned. §19's closing note: "an alert that reports a leak by including
    the leaked value copies the secret into the audit log, the alert channel, and probably an
    email." There is nothing here to copy it from.
    """
    if verdict.clean:
        return LeakReceipt(verdict=verdict, event_id=None, source=str(source))
    event_id = store.record_security_event(
        event_type="LEAK_GUARD_TRIGGERED",
        aggregate_id=str(source),
        occurred_at=str(now),
        payload={"source": str(source), **verdict.fields},
    )
    return LeakReceipt(verdict=verdict, event_id=event_id, source=str(source))


def guard_before_write(
    store: "B8Store",
    payload: Mapping[str, Any],
    *,
    now: str,
    source: str,
    as_row: bool = False,
) -> LeakReceipt:
    """Scan something about to be persisted and record the alert if it is dirty (§19 rule 7).

    Returns rather than raises, and the choice is deliberate at this one seam: the caller has to
    decide whether to abandon the write or to fix the value, and it needs the event recorded either
    way. `leak_guard.guard_text` is the raising door for the call site that has no such decision to
    make.

    "On the **write** path" is the part that matters — §9.10 is blunt about the alternative:
    "scanning on read is theatre; the value is already persisted by then."
    """
    verdict = guard_row(payload) if as_row else guard_payload(payload, field_path=str(source))
    return record_leak(store, verdict, now=str(now), source=str(source))


def report_unavailable(
    store: "B8Store",
    endpoint: ModelEndpoint,
    *,
    now: str,
    detail: str = "",
) -> str:
    """E-53: every link in the chain is exhausted, so say so once — and do not retry.

    Separate from `ENDPOINT_EXHAUSTED`, which :func:`select_key` emits for *one* endpoint. This is
    the chain-level fact F-38 and F-41 are about: "every chain link is exhausted →
    `PROVIDER_UNAVAILABLE`, not a retry storm." E-53's rest of the answer belongs to the caller and
    is repeated in the payload so an operator reading the outbox sees what should have happened:
    read-only deterministic queries keep working and the UI keeps rendering.

    ``detail`` is scanned before it is written. It is the one free-text field in this payload and
    the plausible thing to put in it is a provider's error message, which is the exact shape §19
    rule 8 says to truncate and scan rather than trust.
    """
    verdict = scan(str(detail), field_path="detail")
    return store.record_security_event(
        event_type="PROVIDER_UNAVAILABLE",
        aggregate_id=endpoint.name,
        occurred_at=str(now),
        payload={
            "gateway": endpoint.gateway,
            "model": endpoint.model,
            "detail": str(detail) if verdict.clean else "[REDACTED]",
            "fallback": "read-only deterministic queries continue; the UI keeps rendering",
            "retry": "no - F-41 calls the retry the failure",
        },
    )
