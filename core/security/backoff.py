"""§10.4's coordinated backoff: how long to wait, computed once, shared by every worker.

§3.2's row for this file is one sentence with the whole design in it: "the process-global
coordinated backoff with jitter — **process-global means it needs an owner, not a decorator per
call site**." A `@retry(backoff=...)` decorator is per-call-site by construction, so eight
workers get eight independent backoffs and §10.4's failure arrives anyway: "eight workers
retrying in lockstep looks exactly like an attack."

The owner is a database row. §23.5 is explicit — "it is held in a database row, not in memory,
because 'process-global' across multiple worker processes is only achievable through shared
storage" — so this module computes and the row remembers. `sec_backoff` is that row and
`security_ledger.py` is the only place that writes it; the split is the house pattern and it is
also what keeps this module testable without a database.

Three decisions worth stating, because each has a plausible opposite:

1. **The jitter is deterministic, and its salt includes the worker.** No `random` module: a
   backoff computed from a seeded hash is reproducible, so "why did this worker wait 41 seconds"
   is a question with an answer six months later. But the salt *must* include the caller's own
   identity — jitter derived from `(scope, attempt)` alone gives all eight workers the same
   number, which is lockstep reached through the mechanism meant to prevent it. So
   :func:`jitter_fraction` takes a ``worker`` and case 242's "repeated waits are not identical"
   holds along both axes: different workers differ at one attempt, and one worker differs across
   attempts.
2. **Equal jitter, not full jitter.** Half the delay is fixed and half is spread, so a delay is
   always at least half the ceiling. Full jitter — a uniform draw over the whole interval —
   decorrelates marginally better and can return nearly zero, which on the fifth consecutive
   `429` is a retry that arrives immediately and looks exactly like the storm F-41 names.
3. **Nothing here sleeps.** :func:`remaining_seconds` returns a number; the caller waits. §23.2
   forbids a sleep inside an open transaction, and a module that slept would make that a rule
   about call sites rather than a property of the code. :func:`refuse_to_sleep` says so under the
   name someone would reach for.

The policy's numbers are `[UNMEASURED]` and say so. U-2 forbids probing a gateway for its real
limits, and nobody has measured how long WorldQuant or the Claude gateway stays annoyed; the one
number `B8.md` supplies — 403 at four concurrent requests — is a concurrency observation and lives
in `credential_pool.py`'s table, not here.

Pure: no clock, no store, no `random`, no filesystem. `datetime` is imported for `retry_after`
arithmetic and never for the current time.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from ..b8_hash import digest
from ..judges.severity import ThresholdSource
from .contracts import BACKOFF_CITATION, BackoffState, CooldownReason, check_scope
from .errors import BackoffNotElapsed, ScopeMalformed

__all__ = [
    "BACKOFF_CITATION",
    "DEFAULT_POLICY",
    "JITTER_HEX_CHARS",
    "BackoffPlan",
    "BackoffPolicy",
    "delay_for",
    "elapsed",
    "jitter_fraction",
    "next_attempt",
    "plan_for",
    "policy_note",
    "refuse_to_sleep",
    "remaining_seconds",
    "require_elapsed",
    "retry_after_for",
]

#: How many hex characters of the salt digest become the jitter fraction. Eight gives 2**32
#: distinct fractions — far finer than any wait is measured to — and keeps the arithmetic in an
#: `int` a reader can check by hand.
JITTER_HEX_CHARS = 8


@dataclass(frozen=True)
class BackoffPolicy:
    """The four numbers a delay is computed from, each marked with where it came from.

    Marked rather than bare, following `core/sentinel/thresholds.py`'s argument: a threshold
    nobody can review is a threshold nobody reviews. Three of these are `[UNMEASURED]` and the
    fourth is a policy, and none of them is a measurement of a real gateway — U-2 forbids
    obtaining one by probing.
    """

    base_seconds: float = 1.0
    factor: float = 2.0
    max_seconds: float = 300.0
    jitter_ratio: float = 0.5
    source: ThresholdSource = ThresholdSource.UNMEASURED
    rationale: str = (
        "doubling from one second to a five-minute ceiling is the ordinary shape of a retry "
        "curve, not a measurement of how long any gateway stays annoyed; U-2 forbids probing for "
        "the real figure, so the numbers are marked rather than presented as observed"
    )

    def __post_init__(self) -> None:
        if self.base_seconds <= 0 or self.factor < 1.0 or self.max_seconds < self.base_seconds:
            raise ScopeMalformed(
                "a backoff policy grows: a positive base, a factor of at least 1, and a ceiling "
                "no smaller than the base",
                reason_code="BACKOFF_POLICY_INVALID",
                base_seconds=self.base_seconds,
                factor=self.factor,
                max_seconds=self.max_seconds,
            )
        if not 0.0 <= self.jitter_ratio <= 1.0:
            raise ScopeMalformed(
                "a jitter ratio is a fraction of the delay, between 0 and 1",
                reason_code="BACKOFF_POLICY_INVALID",
                jitter_ratio=self.jitter_ratio,
            )

    @property
    def measured(self) -> bool:
        return self.source is not ThresholdSource.UNMEASURED

    @property
    def marker(self) -> str:
        return "" if self.measured else "[UNMEASURED]"

    def ceiling(self, attempt: int) -> float:
        """The un-jittered delay for ``attempt``: exponential, capped.

        Capped rather than unbounded, because an eighth consecutive failure at a factor of two is
        two minutes and a sixteenth is nine hours — long enough that a gateway which recovered
        keeps looking dead, which is a self-inflicted outage.
        """
        count = int(attempt)
        if count < 1:
            return 0.0
        return min(
            float(self.max_seconds),
            float(self.base_seconds) * float(self.factor) ** (count - 1),
        )

    @property
    def note(self) -> str:
        return (
            f"backoff {self.base_seconds:g}s x{self.factor:g} capped at {self.max_seconds:g}s "
            f"with {self.jitter_ratio:g} jitter ({self.source.value}) {self.marker}: "
            f"{self.rationale}"
        ).strip()


#: The one policy in force. A single value rather than a per-scope table: §10.4 applies the same
#: backoff "to WorldQuant and every gateway", and a per-gateway table would be four unmeasured
#: guesses instead of one, each looking more authoritative for being specific.
DEFAULT_POLICY = BackoffPolicy()


def jitter_fraction(scope: str, attempt: int, worker: str) -> float:
    """A stable fraction in `[0, 1)` for one `(scope, attempt, worker)`, without `random`.

    ``worker`` is not optional and not defaulted, and that is the whole point of the signature.
    Jitter exists to decorrelate *callers*; a fraction derived from the scope and the attempt alone
    is identical for every worker that hits the same failure at the same count, which is lockstep
    with extra steps. A caller with no stable identity should pass its process id — anything that
    differs between the workers that would otherwise collide.

    Deterministic so that a wait can be explained after the fact and asserted in a test. `digest`
    is B8's one hash implementation, so this adds no second one (case 229).
    """
    material = digest(
        {"scope": check_scope(scope), "attempt": int(attempt), "worker": str(worker)}
    )
    tail = material.rsplit(":", 1)[-1][:JITTER_HEX_CHARS]
    return int(tail, 16) / float(16**JITTER_HEX_CHARS)


def delay_for(
    scope: str, attempt: int, worker: str, *, policy: BackoffPolicy = DEFAULT_POLICY
) -> float:
    """Seconds to wait before the ``attempt``-th try of ``scope``, jittered for ``worker``.

    Equal jitter: half the ceiling plus a spread over the other half, so the result is in
    `[ceiling/2, ceiling)`. Attempt 0 is zero seconds — there is nothing to wait for before the
    first try, and returning a base delay there would make a healthy scope pay for a failure it
    never had.
    """
    ceiling = policy.ceiling(int(attempt))
    if ceiling <= 0:
        return 0.0
    fixed = ceiling * (1.0 - float(policy.jitter_ratio))
    spread = ceiling * float(policy.jitter_ratio)
    return fixed + spread * jitter_fraction(scope, int(attempt), worker)


def retry_after_for(now: str, delay_seconds: float) -> str:
    """``now`` plus ``delay_seconds``, as the ISO-8601 UTC string every B8 column stores.

    Stored rather than recomputed on read, so a worker that reads the row needs no arithmetic and
    no agreement about which policy was in force when the backoff opened. An unreadable ``now``
    raises: a retry instant guessed from a bad timestamp is a wait of unknown length, and the
    plausible guesses are "no wait" and "forever".

    A fractional delay rounds **up** to the next whole second. B8's timestamps are second-resolution
    strings, so truncating instead — the obvious choice — would turn the first attempt's 0.7-second
    wait into `retry_after == now`, which `BackoffState.elapsed` reads as "may proceed": a first
    backoff that does not back off. Rounding up costs at most a second and errs toward waiting,
    which is the direction F-41 cares about.
    """
    text = str(now or "").strip()
    try:
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        raise ScopeMalformed(
            f"{text!r} is not a timestamp a retry instant can be computed from",
            reason_code="BACKOFF_TIMESTAMP_INVALID",
            now=text,
        ) from None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    later = moment.astimezone(timezone.utc) + timedelta(seconds=max(0.0, float(delay_seconds)))
    if later.microsecond:
        later += timedelta(seconds=1)
    return later.replace(microsecond=0).isoformat().replace("+00:00", "Z")


def next_attempt(state: BackoffState | None) -> int:
    """The attempt number this failure is: one more than the row remembers.

    `None` and a cleared row both give 1, and the difference between them is kept elsewhere — the
    row survives being cleared so that history is visible, but a scope that recovered genuinely
    starts its next streak at one. Treating a recovered scope's next failure as its sixth would
    make one bad minute cost five minutes for the rest of the day.
    """
    if state is None:
        return 1
    return int(state.attempt) + 1


@dataclass(frozen=True)
class BackoffPlan:
    """A computed backoff, before anybody writes it: the whole decision as one inspectable value.

    A value rather than a call for the same reason `CooldownRequest` is one — the write is a
    transaction the store owns, and "the WorldQuant scope's third 429 waits 3.1 seconds until
    12:09:03Z" is worth being able to log, test and explain without a database. It also makes
    §23.5's ordering visible: this is computed *outside* the transaction that persists it, because
    §23.2 forbids the sleep and the arithmetic that follows from happening inside one.
    """

    scope: str
    attempt: int
    delay_seconds: float
    retry_after: str
    reason: str
    worker: str
    policy: BackoffPolicy = DEFAULT_POLICY

    def __post_init__(self) -> None:
        check_scope(self.scope)
        if int(self.attempt) < 1:
            raise ScopeMalformed(
                "a backoff plan is made for a failure, so its attempt starts at 1; attempt 0 is "
                "the absence of a backoff and needs no plan",
                reason_code="BACKOFF_ATTEMPT_INVALID",
                scope=str(self.scope),
                attempt=self.attempt,
            )

    @property
    def ceiling(self) -> float:
        """The un-jittered delay this plan was drawn from, for a reader comparing two workers."""
        return self.policy.ceiling(int(self.attempt))

    @property
    def fraction(self) -> float:
        """Where in the jitter window this worker landed, in `[0, 1)`."""
        return jitter_fraction(str(self.scope), int(self.attempt), str(self.worker))

    @property
    def fields(self) -> dict[str, object]:
        """What `security_ledger.open_backoff` writes — no worker, and no `Retry-After` header.

        ``worker`` is deliberately absent: `sec_backoff` is one row per scope because the backoff
        is process-global, and a `worker` column would invite eight rows and eight waits. It stays
        on the plan, where it explains this worker's jitter, and off the row, which is shared.
        """
        return {
            "scope": str(self.scope),
            "attempt": int(self.attempt),
            "delay_seconds": float(self.delay_seconds),
            "retry_after": str(self.retry_after),
            "reason": str(self.reason),
        }

    @property
    def line(self) -> str:
        return (
            f"{self.scope}: attempt {self.attempt} after {self.reason} waits "
            f"{self.delay_seconds:.3f}s (of a {self.ceiling:g}s ceiling) until {self.retry_after}"
        )

    @property
    def note(self) -> str:
        return f"{self.line}. {self.policy.note}"


def plan_for(
    scope: str,
    reason: str | CooldownReason,
    *,
    now: str,
    worker: str,
    state: BackoffState | None = None,
    policy: BackoffPolicy = DEFAULT_POLICY,
    retry_after_header: float | None = None,
) -> BackoffPlan:
    """The whole §10.4 computation for one failure: attempt, delay, jitter, retry instant.

    ``state`` is the row as it stands, so the attempt count comes from shared storage rather than
    from a counter in this process — which is the difference between one coordinated backoff and
    eight independent ones (§23.5). Passing `None` means "no row yet", not "attempt 0".

    ``retry_after_header`` is honoured when the gateway sends one, and it is the only number here
    that is not a guess: a `Retry-After` is a *measurement* the provider volunteered, so U-2's ban
    on probing does not apply to reading it. It still passes through the jitter-free path
    deliberately — the gateway named an instant, and spreading eight workers *later* than it is
    fine while spreading them earlier is not, so the header is used as a floor on the delay.
    """
    attempt = next_attempt(state)
    computed = delay_for(scope, attempt, worker, policy=policy)
    if retry_after_header is not None:
        computed = max(computed, max(0.0, float(retry_after_header)))
    name = reason.value if isinstance(reason, CooldownReason) else str(reason)
    return BackoffPlan(
        scope=check_scope(scope),
        attempt=attempt,
        delay_seconds=computed,
        retry_after=retry_after_for(now, computed),
        reason=name,
        worker=str(worker),
        policy=policy,
    )


def elapsed(state: BackoffState | None, *, now: str) -> bool:
    """May this scope be called at ``now``? `None` is yes — there is no row and no wait."""
    if state is None:
        return True
    return state.elapsed(str(now))


def remaining_seconds(
    state: BackoffState | None, *, now: str, policy: BackoffPolicy = DEFAULT_POLICY
) -> float:
    """§9.10's `backoff_wait`: how long this caller must wait, as a number it does not sleep for.

    Zero when no backoff stands or the instant has passed. Otherwise the gap between ``now`` and
    the row's ``retry_after``, so every worker waits until the *same* instant rather than each
    starting its own timer — that identity is what makes the backoff process-global in effect and
    not just in name.

    The wait is capped at the policy ceiling. A row with a corrupt far-future `retry_after` would
    otherwise stop a scope for as long as the corruption says, and a bad string should cost one
    interval at most.
    """
    if state is None or not state.open:
        return 0.0
    target = str(state.retry_after)
    if str(now) >= target:
        return 0.0
    try:
        left = datetime.fromisoformat(target.replace("Z", "+00:00")) - datetime.fromisoformat(
            str(now).replace("Z", "+00:00")
        )
    except ValueError:
        return float(state.delay_seconds)
    return max(0.0, min(float(policy.max_seconds), left.total_seconds()))


def require_elapsed(state: BackoffState | None, *, now: str, scope: str = "") -> None:
    """Raise :class:`BackoffNotElapsed` if this scope may not be called yet (§21 rule 3, S-14).

    For the call site that must not proceed rather than one that wants to know how long. §21 rule 3
    and S-14 make the same point from two directions: the wait belongs to the scope, so "this
    worker has not personally slept" is not a question the row answers and not a defence a caller
    can offer.
    """
    if elapsed(state, now=now):
        return
    assert state is not None  # elapsed() returns True for None; narrows for the reader and mypy
    raise BackoffNotElapsed(
        f"{state.scope} is backing off until {state.retry_after}: the wait is process-global "
        "(§23.5 holds it in a row precisely so it is not eight independent waits), so proceeding "
        "because this worker has not slept is the lockstep §10.4 forbids",
        reason_code="BACKOFF_NOT_ELAPSED",
        scope=str(scope or state.scope),
        attempt=int(state.attempt),
        retry_after=str(state.retry_after),
        reason=str(state.reason or "unstated"),
    )


def policy_note(policy: BackoffPolicy = DEFAULT_POLICY) -> str:
    """One line for an operator, saying which numbers are measured. None of them are."""
    return f"{policy.note} ({BACKOFF_CITATION})"


def refuse_to_sleep(scope: str = "", *, seconds: float = 0.0) -> None:
    """The sleep this module will not do, as a function that exists only to say no.

    The tempting caller is the obvious one: `backoff_wait` knows the duration, so having it block
    would save every call site a line. §23.2 is why not — no sleep inside an open transaction —
    and a `time.sleep` here would turn that from a property of the code into a rule about call
    sites, enforceable only by review. The second reason is worse: a blocking wait inside the
    transaction that wrote the row holds the SQLite write lock for the length of the backoff, so
    eight workers coordinating their retries would serialise on the database instead.

    So this returns a number and the caller waits — in its own event loop, its own thread, or by
    simply doing something else until `retry_after`.
    """
    raise BackoffNotElapsed(
        "backoff computes a duration and never sleeps for it: §23.2 forbids a sleep inside an "
        "open transaction, and blocking here would hold the write lock for the length of the "
        f"wait{f' ({seconds:g}s)' if seconds else ''}. Call remaining_seconds and wait in the "
        "caller",
        reason_code="BACKOFF_NOT_ELAPSED",
        scope=str(scope or "unstated"),
        seconds=float(seconds),
    )
