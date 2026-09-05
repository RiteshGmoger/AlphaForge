"""B8 S9: credential pools, the leak guard, and §23.5's one lock.

§32's cases 235–242 live here, together with the SEC-01…SEC-24 rows that S9 owns. The shape of the
file follows the shape of the invariant: I7 is "no credential in any surface", which is a claim
about *absence*, and absence is only testable structurally. So most of what follows asserts that
something cannot happen rather than that something does.

The eight cases, and what makes each one more than a smoke test:

1. **235, least-loaded healthy key wins.** Asserted on a pool where the least-loaded key is *not*
   first in insertion order and not first alphabetically, because a ranking that happens to agree
   with `ORDER BY fingerprint` proves nothing.
2. **236, concurrency and rate — both.** Two separate pools, each of which satisfies one bound and
   violates the other. §10.1's "either alone is insufficient" is the assertion: sixty sequential
   requests never exceed a concurrency of one, and two requests inside one rate window are still
   two concurrent requests.
3. **237, a 403 cools that key only.** The other keys' health, `cooldown_until` and `in_flight` are
   asserted unchanged, and the named refusal for the gateway-wide shortcut is asserted to raise.
4. **238, the endpoint dies only when every key is cooling.** Cooled one at a time, with the pool
   asserted still usable after each of the first two — a check that fails if exhaustion is computed
   from "any key cooling".
5. **239, E-53.** `PoolExhausted` carries the gateway and the counts, `ENDPOINT_EXHAUSTED` is in the
   outbox, and `report_unavailable`'s payload names the fallback and says `no` to the retry. F-41
   calls the retry the failure, so the absence of one is the assertion.
6. **240, E-54.** A key inserted after the first selection is picked by the next one, with no
   refresh call in between — the pool is a snapshot, not a cache.
7. **241 / SEC-23, the backoff is global.** Two real subprocesses, each with its own interpreter and
   its own module state, over one database file. A same-process test would pass against a
   module-level dict, which is exactly the implementation §23.5 forbids.
8. **242, jitter.** Along both axes: two workers at one attempt differ, and one worker across
   attempts differs. A test of only the second passes for a delay keyed on `(scope, attempt)`,
   which gives eight workers one number.

SEC-10 is the one to read twice. `LEAK_GUARD_TRIGGERED` must not quote what it found, and the test
asserts it over a payload whose secret is a known string: the event JSON is scanned for that
string, for its fragments, and then the whole `LeakLocation` dataclass is asserted to have no field
that could hold it. The second half is what survives a refactor.
"""

from __future__ import annotations

import ast
import dataclasses
import json
import pathlib
import subprocess
import sys

import pytest

from core.b8_errors import B8Error
from core.b8_hash import fp6
from core.b8_store import SECURITY_EVENT_TYPES, B8Store, StoreRefused
from core.contracts.events import ALL_EVENT_TYPES
from core.judges.severity import ThresholdSource
from core.security import backoff, credential_pool, leak_guard
from core.security import security_ledger as ledger
from core.security.contracts import (
    BACKOFF_CITATION,
    POOL_CITATION,
    BackoffState,
    CooldownReason,
    CredentialPoolState,
    KeyHandle,
    KeyHealth,
    KeyState,
    LeakLocation,
    LeakVerdict,
    ModelEndpoint,
    check_fingerprint,
    check_scope,
    fingerprint_of,
)
from core.security.errors import (
    BackoffNotElapsed,
    CredentialWouldLeak,
    FingerprintMalformed,
    KeyUnknown,
    LeakDetected,
    PoolExhausted,
    ScopeMalformed,
    SecurityError,
)

NOW = "2026-08-31T12:00:00Z"
LATER = "2026-08-31T12:10:00Z"
CLAUDE = ModelEndpoint(gateway="claude", model="opus")

#: A credential-shaped string that appears in no assertion by accident. Long, opaque, and unique,
#: so "is this substring anywhere in the database file" is a question with a trustworthy answer.
SECRET = "sk-ant-api03-ZZTOPSECRET9x8w7v6u5t4s3r2q1p0oNMLKJIHGFEDCBA"

PACKAGE = pathlib.Path(__file__).resolve().parents[1] / "core" / "security"
PURE_MODULES = ("backoff", "contracts", "credential_pool", "errors", "leak_guard", "redaction")


@pytest.fixture()
def store() -> B8Store:
    """A fresh in-memory store per test.

    Fresh because several of these count outbox rows, and a shared store would make those counts
    depend on test order — a suite that passes in one sequence only.
    """
    return B8Store()


def _register(
    store: B8Store,
    fingerprint: str,
    *,
    in_flight: int = 0,
    concurrency: int | None = 4,
    rpm_used: int = 0,
    rpm_limit: int | None = None,
    health: str = "HEALTHY",
) -> str:
    store.observe_key(
        gateway=CLAUDE.gateway,
        model=CLAUDE.model,
        fingerprint=fingerprint,
        updated_at=NOW,
        in_flight=in_flight,
        concurrency=concurrency,
        rpm_used=rpm_used,
        rpm_limit=rpm_limit,
        rpm_limit_source=(
            ThresholdSource.UNMEASURED if rpm_limit is None else ThresholdSource.MEASURED
        ),
        health=health,
    )
    return fingerprint


# =============================================================================
# §32 cases 235–242 — credential pools and backoff
# =============================================================================

def test_least_loaded_healthy_key_selected(store: B8Store) -> None:
    """Case 235. The chosen key is the least loaded one, not the first or the alphabetical one.

    `aaaaaa` is registered first *and* sorts first *and* is the most loaded, so a ranking that
    reads insertion order or falls back to the fingerprint picks it. The right answer is `ffffff`,
    which is loaded least and would be picked last by either wrong rule.
    """
    _register(store, "aaaaaa", in_flight=3)
    _register(store, "cccccc", in_flight=2)
    _register(store, "ffffff", in_flight=0)
    handle = ledger.select_key(store, CLAUDE, now=NOW)
    assert handle.fingerprint == "ffffff"
    assert isinstance(handle, KeyHandle)
    # The claim happened in the same breath as the selection (§23.4), so the next selection sees the
    # load it created rather than the load it read. `ffffff` is still least loaded at 1 against 2,
    # and stays the answer until its load catches up — at which point `rpm_used` breaks the tie in
    # favour of the key that has spent less of its rate window.
    assert ledger.select_key(store, CLAUDE, now=NOW).fingerprint == "ffffff"
    assert ledger.select_key(store, CLAUDE, now=NOW).fingerprint == "cccccc"
    row = store.usable_keys(gateway=CLAUDE.gateway, model=CLAUDE.model, now=NOW)
    loads = {entry["fingerprint"]: (entry["in_flight"], entry["rpm_used"]) for entry in row}
    assert loads["ffffff"] == (2, 2)
    assert loads["cccccc"] == (3, 1)


def test_key_load_breaks_ties_deterministically() -> None:
    """Two keys at equal load rank by fingerprint, so §23.4's race is testable at all.

    Not decoration: the race in case 241's neighbourhood is "two workers select the same key", and
    that is only assertable if two workers reading one pool make the *same* choice. A tie broken
    arbitrarily would make the losing worker's retry look like correct behaviour half the time.
    """
    pool = CredentialPoolState(
        endpoint=CLAUDE,
        keys=(
            KeyState(fingerprint="bbbbbb", health="HEALTHY", in_flight=1, concurrency=4),
            KeyState(fingerprint="aaaaaa", health="HEALTHY", in_flight=1, concurrency=4),
        ),
        observed_at=NOW,
    )
    assert [key.fingerprint for key in credential_pool.rank(pool, now=NOW)] == [
        "aaaaaa",
        "bbbbbb",
    ]
    assert credential_pool.choose(pool, now=NOW).fingerprint == "aaaaaa"


def test_concurrency_and_rate_both_enforced(store: B8Store) -> None:
    """Case 236: either bound alone is insufficient, so both are in the `WHERE` clause.

    Two keys, each violating exactly one bound and comfortably inside the other. `atrate` has a
    concurrency of 8 with nothing in flight and is out of rate window; `atconc` has an rpm limit of
    100 with one request made and is at its concurrency. A pool that checked only concurrency picks
    `atrate`; one that checked only rate picks `atconc`. Both are wrong and the endpoint is
    exhausted.
    """
    _register(store, "a11111", in_flight=0, concurrency=8, rpm_used=60, rpm_limit=60)
    _register(store, "b22222", in_flight=2, concurrency=2, rpm_used=1, rpm_limit=100)
    with pytest.raises(PoolExhausted):
        ledger.select_key(store, CLAUDE, now=NOW)

    rate_bound = KeyState(
        fingerprint="a11111", health="HEALTHY", in_flight=0, concurrency=8,
        rpm_used=60, rpm_limit=60,
    )
    conc_bound = KeyState(
        fingerprint="b22222", health="HEALTHY", in_flight=2, concurrency=2,
        rpm_used=1, rpm_limit=100,
    )
    assert rate_bound.concurrency_free and not rate_bound.rate_free
    assert conc_bound.rate_free and not conc_bound.concurrency_free
    assert not rate_bound.available(NOW) and not conc_bound.available(NOW)


def test_unlimited_key_is_bounded_by_nothing_it_does_not_know(store: B8Store) -> None:
    """A `NULL` limit is "unmeasured", and U-2 forbids inventing the number it would replace.

    The alternative — defaulting an unknown rpm limit to some figure — is a threshold nobody
    reviewed applied to a gateway nobody measured, and `rpm_limit_source` exists precisely so the
    absence stays visible instead of becoming a plausible integer.
    """
    _register(store, "c33333", concurrency=None, rpm_limit=None)
    key = KeyState.from_row(
        store.usable_keys(gateway=CLAUDE.gateway, model=CLAUDE.model, now=NOW)[0]
    )
    assert key.available(NOW)
    assert key.rpm_limit is None and not key.limit_measured
    assert key.rpm_limit_source == ThresholdSource.UNMEASURED.value


def test_403_cools_only_that_key(store: B8Store) -> None:
    """Case 237, §10.1 rule 3. One key rests; the other two are untouched in every column.

    Asserted column by column rather than by "the other keys are still selectable", because a
    gateway-wide cooldown that happened to leave one key selectable would pass the weaker check.
    """
    for name in ("d44444", "e55555", "f66666"):
        _register(store, name)
    receipt = ledger.cool_down(store, CLAUDE, "d44444", CooldownReason.HTTP403, now=NOW)
    assert receipt.applied and not receipt.disabled
    assert receipt.request.seconds == 240.0
    assert receipt.request.source is ThresholdSource.UNMEASURED

    rows = {
        row["fingerprint"]: row for row in store.key_pool(gateway=CLAUDE.gateway)
    }
    assert rows["d44444"]["health"] == "COOLDOWN"
    assert rows["d44444"]["cooldown_reason"] == "HTTP403"
    for untouched in ("e55555", "f66666"):
        assert rows[untouched]["health"] == "HEALTHY"
        assert rows[untouched]["cooldown_until"] is None
        assert rows[untouched]["cooldown_reason"] is None
        assert rows[untouched]["in_flight"] == 0
    assert {key.fingerprint for key in ledger.pool_for(store, CLAUDE, now=NOW).usable(NOW)} == {
        "e55555",
        "f66666",
    }


def test_gateway_wide_cooldown_is_refused() -> None:
    """The shortcut §10.1 rule 3 forbids, asserted at the name a caller would reach for.

    The failure is self-inflicted rather than merely wrong: resting every key on one key's 403 makes
    rule 4 fire, so the endpoint reports itself exhausted on the evidence of a single throttled
    credential — and E-53's fallback engages for a gateway that was mostly healthy.
    """
    with pytest.raises(CredentialWouldLeak) as raised:
        credential_pool.refuse_to_share_a_cooldown("claude", reason="the 403 looked gateway-wide")
    assert "that key only" in str(raised.value)
    assert not hasattr(credential_pool, "cool_gateway")
    assert not hasattr(ledger, "cool_gateway")


def test_endpoint_dies_only_when_all_keys_cool(store: B8Store) -> None:
    """Case 238. Still alive after one cooled, still alive after two, dead after three.

    Checked after *each* cooldown rather than only at the end, because "exhausted when any key is
    cooling" also ends with an exhausted endpoint and would pass a test that only looked at the
    last step.
    """
    names = ("a12345", "b12345", "c12345")
    for name in names:
        _register(store, name)
    for index, name in enumerate(names):
        ledger.cool_down(store, CLAUDE, name, CooldownReason.HTTP429, now=NOW)
        pool = ledger.pool_for(store, CLAUDE, now=NOW)
        if index < len(names) - 1:
            assert not pool.exhausted(NOW), f"died after {index + 1} of {len(names)} cooled"
            assert ledger.select_key(store, CLAUDE, now=NOW).fingerprint != name
        else:
            assert pool.exhausted(NOW)
    with pytest.raises(PoolExhausted):
        ledger.select_key(store, CLAUDE, now=NOW)
    # And it comes back on its own: a cooldown expires without anybody writing `HEALTHY` back.
    assert not ledger.pool_for(store, CLAUDE, now=LATER).exhausted(LATER)
    assert ledger.select_key(store, CLAUDE, now=LATER).fingerprint in names


def test_all_gateways_exhausted_yields_provider_unavailable(store: B8Store) -> None:
    """Case 239 / E-53 / F-41. The exception, the event, and the absence of a retry.

    The last assertion is the one F-41 is about. `select_key` makes exactly one pass over the
    ranking and raises; a pool of three cooling keys must produce three `claim_key` attempts at
    most, not a loop that keeps asking. `rpm_used` is the witness — a retry storm would have moved
    it.
    """
    _register(store, "d12345")
    ledger.cool_down(store, CLAUDE, "d12345", CooldownReason.HTTP403, now=NOW)
    before = store.key_pool(gateway=CLAUDE.gateway)[0]["rpm_used"]
    with pytest.raises(PoolExhausted) as raised:
        ledger.select_key(store, CLAUDE, now=NOW)
    assert raised.value.details["gateway"] == "claude"
    assert raised.value.details["cooling"] == "1"
    assert store.key_pool(gateway=CLAUDE.gateway)[0]["rpm_used"] == before

    kinds = [event["event_type"] for event in store.events()]
    assert "ENDPOINT_EXHAUSTED" in kinds
    event_id = ledger.report_unavailable(store, CLAUDE, now=NOW, detail="chain exhausted")
    payload = next(
        json.loads(event["payload_json"])
        for event in store.events()
        if event["event_id"] == event_id
    )
    assert payload["retry"].startswith("no")
    assert "read-only" in payload["fallback"]


def test_key_added_at_runtime_joins_pool(store: B8Store) -> None:
    """Case 240 / E-54. No refresh call, no invalidation, no restart.

    The second `select_key` is given the same arguments as the first and returns the new key,
    because the pool is a read of `sec_key_usage` and not an object anybody constructed at startup.
    A cached pool would need a call between these two lines, and there is nowhere to put one.
    """
    _register(store, "e12345", concurrency=1)
    assert ledger.select_key(store, CLAUDE, now=NOW).fingerprint == "e12345"
    with pytest.raises(PoolExhausted):
        ledger.select_key(store, CLAUDE, now=NOW)
    _register(store, "f12345", concurrency=1)
    assert ledger.select_key(store, CLAUDE, now=NOW).fingerprint == "f12345"


def test_disabled_key_is_not_revived_by_a_cooldown_expiring(store: B8Store) -> None:
    """§6.8: `DISABLED` is not a long cooldown, and a 401 disables rather than cools.

    The failure this prevents is a lockout: a revoked key retried every four minutes is a `401`
    loop that the provider is entitled to treat as an attack. `disables` decides from the reason, so
    the choice cannot be made differently at two call sites.
    """
    _register(store, "aa1111")
    receipt = ledger.cool_down(store, CLAUDE, "aa1111", CooldownReason.HTTP401, now=NOW)
    assert receipt.disabled and receipt.applied
    assert credential_pool.disables("HTTP401") and credential_pool.seconds_for("HTTP401") == 0.0
    row = store.key_pool(gateway=CLAUDE.gateway)[0]
    assert row["health"] == "DISABLED"
    for moment in (NOW, LATER, "2027-01-01T00:00:00Z"):
        with pytest.raises(PoolExhausted):
            ledger.select_key(store, CLAUDE, now=moment)
    kinds = [event["event_type"] for event in store.events()]
    assert "KEY_DISABLED" in kinds and "KEY_COOLDOWN_STARTED" not in kinds


def test_retry_after_header_overrides_the_unmeasured_table(store: B8Store) -> None:
    """A `Retry-After` is a measurement the gateway volunteered, and U-2 bans probing, not reading.

    The table's 60 seconds for a 429 is `[UNMEASURED]` and says so; a header that says 5 is better
    evidence than a guess, and the receipt still carries the table's note so a reader can see what
    was replaced.
    """
    _register(store, "bb1111")
    receipt = ledger.cool_down(
        store, CLAUDE, "bb1111", CooldownReason.HTTP429, now=NOW, seconds=5.0
    )
    assert receipt.request.seconds == 5.0
    assert receipt.request.source is ThresholdSource.UNMEASURED
    assert "guess" in receipt.request.note
    assert credential_pool.seconds_for(CooldownReason.HTTP429) == 60.0


# =============================================================================
# §23.5's one lock — cases 241, 242 and SEC-23
# =============================================================================

_WORKER_SCRIPT = """
import json, sys
sys.path.insert(0, {root!r})
from core.b8_store import B8Store
from core.security import security_ledger as ledger

store = B8Store({path!r})
receipt = ledger.open_backoff(
    store, "worldquant", "HTTP429", now={now!r}, worker=sys.argv[1]
)
print(json.dumps({{
    "worker": sys.argv[1],
    "adopted": receipt.adopted,
    "computed": receipt.plan.delay_seconds,
    "attempt": receipt.plan.attempt,
    "standing_until": receipt.retry_after,
    "wait": ledger.backoff_wait(store, "worldquant", now={now!r}),
}}))
"""


def _run_worker(tmp_path: pathlib.Path, name: str, *, now: str = NOW) -> dict[str, object]:
    root = str(pathlib.Path(__file__).resolve().parents[1])
    script = _WORKER_SCRIPT.format(root=root, path=str(tmp_path / "b8.sqlite3"), now=now)
    finished = subprocess.run(
        [sys.executable, "-c", script, name],
        capture_output=True,
        text=True,
        timeout=120,
        cwd=root,
    )
    assert finished.returncode == 0, finished.stderr
    return json.loads(finished.stdout.strip().splitlines()[-1])


def test_backoff_is_global_across_processes(tmp_path: pathlib.Path) -> None:
    """Case 241 / SEC-23. Two interpreters, one row, one wait.

    Two real subprocesses, not two objects. A module-level dict or a `functools.lru_cache` would
    pass any same-process version of this test and fail in production exactly the way §23.5
    describes: "a memory-local backoff with eight workers is eight independent backoffs, which is
    exactly the lockstep pattern it was meant to prevent."

    The second worker's `attempt` is 2, which is the other half of sharing. It reads the streak the
    first worker recorded rather than starting its own, so the delay grows once per failure and not
    once per failure per process.
    """
    first = _run_worker(tmp_path, "worker-1")
    second = _run_worker(tmp_path, "worker-2")

    assert first["adopted"] is True
    assert first["attempt"] == 1
    assert second["attempt"] == 2, "the second process did not see the first one's row"
    assert float(second["wait"]) > 0.0
    # Whoever wins, both processes are waiting until the same instant — that identity is what
    # "process-global" means operationally.
    assert second["standing_until"] >= first["standing_until"]


def test_backoff_has_jitter() -> None:
    """Case 242, along both axes — and the second axis is the one that is easy to miss.

    Different workers at one attempt must differ, or eight workers compute one number and retry
    together, which is the lockstep the jitter exists to break. One worker across attempts must also
    differ. A delay keyed on `(scope, attempt)` alone passes the second check and fails the first.
    """
    same_attempt = {backoff.delay_for("wq", 3, f"worker-{index}") for index in range(8)}
    assert len(same_attempt) == 8

    one_worker = [backoff.delay_for("wq", attempt, "worker-1") for attempt in range(1, 6)]
    assert len(set(one_worker)) == 5
    assert one_worker == sorted(one_worker), "equal jitter keeps the curve monotonic"

    # Equal jitter, not full jitter: never below half the ceiling, never above it.
    for attempt in range(1, 10):
        ceiling = backoff.DEFAULT_POLICY.ceiling(attempt)
        for worker in ("a", "b", "c", "d"):
            delay = backoff.delay_for("wq", attempt, worker)
            assert ceiling / 2 <= delay < ceiling

    # Deterministic: the same three inputs give the same number in six months.
    assert backoff.delay_for("wq", 3, "worker-1") == backoff.delay_for("wq", 3, "worker-1")
    assert 0.0 <= backoff.jitter_fraction("wq", 3, "worker-1") < 1.0


def test_the_longest_wait_wins_among_workers_that_share_an_attempt(store: B8Store) -> None:
    """Eight workers that all read the row before any of them wrote it: one wait survives.

    This is case 241's mechanism in one process, where the interleaving can be made exact. Each
    worker plans from the *same* `state` — which is what "all eight saw the same 429" means — and
    then offers its plan to the row. The store accepts only a `retry_after` later than the one
    stored, so what stands at the end is the longest of the eight; last-writer-wins would let the
    worker that drew the smallest jitter shorten a wait every other worker had already agreed to.

    Attempt 5 rather than 1 on purpose: a first attempt's delays all fall inside one second and
    round to one instant, which would make "the longest won" indistinguishable from "the first won".
    """
    fifth = BackoffState(
        scope="worldquant", attempt=4, retry_after=NOW, delay_seconds=8.0,
        reason="HTTP429", opened_at=NOW, updated_at=NOW,
    )
    plans = [
        backoff.plan_for(
            "worldquant", "HTTP429", now=NOW, worker=f"w{index}", state=fifth
        )
        for index in range(8)
    ]
    assert {plan.attempt for plan in plans} == {5}
    assert len({plan.retry_after for plan in plans}) > 1, "attempt 5 spreads over several seconds"

    adopted = [
        store.open_backoff(
            scope=plan.scope,
            attempt=plan.attempt,
            delay_seconds=plan.delay_seconds,
            retry_after=plan.retry_after,
            reason=plan.reason,
            opened_at=NOW,
            updated_at=NOW,
        )
        for plan in plans
    ]
    assert adopted.count(False) >= 1, "every worker's wait was accepted; the row is not shared"
    standing = store.backoff_state("worldquant")
    assert standing is not None
    assert standing["retry_after"] == max(plan.retry_after for plan in plans)
    assert standing["attempt"] == 5, "eight reports of one failure are one failure"


def test_a_worker_that_loses_honours_the_standing_wait(store: B8Store) -> None:
    """The receipt of a worker whose backoff was not adopted reports the wait that *is* standing.

    `adopted=False` is the ordinary outcome, not an error, and a caller that retried on it would
    have rebuilt the storm. So the receipt answers with the row's number rather than its own — the
    wait a worker must honour is the shared one.
    """
    first = ledger.open_backoff(
        store, "worldquant", "HTTP429", now=NOW, worker="w1", retry_after_header=120.0
    )
    assert first.adopted and first.seconds >= 120.0

    second = ledger.open_backoff(store, "worldquant", "HTTP429", now=NOW, worker="w2")
    assert not second.adopted
    assert second.plan.delay_seconds < 120.0, "its own computed wait was shorter"
    assert second.seconds == first.seconds
    assert second.retry_after == first.retry_after
    assert "process-global" in second.line


def test_backoff_clears_on_success_but_the_row_remembers(store: B8Store) -> None:
    """Recovery resets the streak to zero without deleting the row (§23.5, `next_attempt`).

    A `DELETE` would make the next failure look like a first one and halve the wait a scope with a
    history deserves. `None` and `attempt = 0` therefore stay distinguishable, and only the first
    means "this has never happened".
    """
    assert ledger.backoff_state_for(store, "worldquant") is None
    ledger.open_backoff(store, "worldquant", "HTTP5XX", now=NOW, worker="w1")
    assert ledger.clear_backoff(store, "worldquant", now=LATER) is True
    assert ledger.clear_backoff(store, "worldquant", now=LATER) is False

    state = ledger.backoff_state_for(store, "worldquant")
    assert state is not None and not state.open
    assert state.attempt == 0 and state.reason is None
    assert ledger.backoff_wait(store, "worldquant", now=LATER) == 0.0
    assert backoff.next_attempt(state) == 1
    assert state.line == "worldquant: no backoff standing"


def test_backoff_wait_returns_a_number_and_never_sleeps(store: B8Store) -> None:
    """§9.10's `backoff_wait(scope) -> float`, and §23.2's reason it is only that.

    A sleep inside the transaction that wrote the row would hold SQLite's write lock for the length
    of the backoff, so eight workers coordinating their retries would serialise on the database
    instead of on the clock. `refuse_to_sleep` is the named door for the caller who would rather
    this blocked.
    """
    ledger.open_backoff(store, "worldquant", "HTTP429", now=NOW, worker="w1")
    waited = ledger.backoff_wait(store, "worldquant", now=NOW)
    assert waited > 0.0
    assert ledger.backoff_wait(store, "worldquant", now=LATER) == 0.0
    with pytest.raises(BackoffNotElapsed):
        ledger.require_ready(store, "worldquant", now=NOW)
    ledger.require_ready(store, "worldquant", now=LATER)
    with pytest.raises(BackoffNotElapsed) as raised:
        backoff.refuse_to_sleep("worldquant", seconds=waited)
    assert "never sleeps" in str(raised.value)

    # An AST scan rather than a substring scan: `refuse_to_sleep`'s own docstring says the words
    # "time.sleep" in order to refuse them, and a grep-shaped assertion would forbid the module
    # from explaining itself.
    tree = ast.parse((PACKAGE / "backoff.py").read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            imported.add(node.module.split(".")[0])
    assert not imported & {"time", "asyncio", "threading", "random", "os"}


# =============================================================================
# SEC-01…SEC-24 — I7, which is a claim about absence
# =============================================================================

def test_leak_guard_reports_where_and_never_what(store: B8Store) -> None:
    """SEC-10 and §19's closing note. The alert names a field and an offset, never the string.

    The payload nests the secret three levels down inside a list, because the realistic leak is a
    provider error body somebody added to a `detail` map — not a top-level `token` field that a
    reviewer would have noticed.

    Two assertions, and the second is the one that survives a refactor. First: the event JSON does
    not contain the secret, nor a long fragment of it — a substring check catches a payload that
    "redacted" by truncating. Second: :class:`LeakLocation` has no field a match *could* be put in,
    so quoting one would require adding a field first.
    """
    payload = {
        "candidate_id": "cand-1",
        "detail": {"provider": {"headers": [{"authorization": f"Bearer {SECRET}"}]}},
    }
    receipt = ledger.guard_before_write(store, payload, now=NOW, source="council_write")
    assert receipt.leaked and receipt.event_id

    events = store.events(aggregate_type="credential_key", aggregate_id="council_write")
    assert [event["event_type"] for event in events] == ["LEAK_GUARD_TRIGGERED"]
    blob = json.dumps(events[0], sort_keys=True)
    assert SECRET not in blob
    assert SECRET[:20] not in blob and SECRET[-20:] not in blob
    assert "Bearer" not in blob

    body = json.loads(events[0]["payload_json"])
    assert body["source"] == "council_write"
    assert body["clean"] is False
    assert body["locations"], "an alert with no location sends nobody anywhere"
    fields = {field.name for field in dataclasses.fields(LeakLocation)}
    assert fields == {"field_path", "rule", "offset", "length", "match_fp6"}
    assert not fields & {"match", "matched", "text", "value", "sample", "excerpt"}
    for location in body["locations"]:
        assert set(location) == fields
        assert len(location["match_fp6"]) == 6


def test_a_location_is_enough_to_find_the_producing_code() -> None:
    """The other half of SEC-10: a report that quotes nothing must still be actionable.

    An offset and a rule name are only useful if they identify the exact span, so the test slices
    the plaintext with them — something a test may do and an alert may not. Every rule is reported
    rather than the first, because an `authorization:` line holding a JWT is two mistakes.
    """
    header = "GET https://api.example.com/v1/x?token=abc\nauthorization: Bearer aa.bbbbbb.cccccc\n"
    verdict = leak_guard.scan(header, field_path="header")
    assert verdict.rules_matched == ("credential_keyword", "query_string", "url")
    for location in verdict.locations:
        span = header[location.offset : location.offset + location.length]
        assert len(span) == location.length
        assert location.match_fp6 == fingerprint_of(span)
        assert location.field_path == "header"
    assert verdict.locations[0].rule == "url", "locations are ordered by where a reader will look"


def test_a_scan_that_gave_up_says_so_rather_than_reporting_clean() -> None:
    """A truncated scan is not a clean scan, and the verdict carries the difference.

    An enormous payload on the write path is a denial of service against the guard, so the scan is
    bounded — but a bound that reports `clean` for the tail it never read is worse than no bound,
    because the alert nobody got is indistinguishable from the leak that was not there.
    """
    padding = "the market is quiet. " * 130
    assert len(padding) > leak_guard.MAX_SCAN_CHARS
    verdict = leak_guard.scan(padding + " " + SECRET)
    assert verdict.clean is True, "the secret is past the window"
    assert verdict.truncated is True, "and the verdict admits it did not look"
    assert "not scanned" in leak_guard.scan_note(verdict)
    assert leak_guard.scan(SECRET + " " + padding).truncated is True
    assert leak_guard.scan("nothing to see").truncated is False
    assert leak_guard.clean("nothing to see") is True


def test_the_write_path_refuses_rather_than_scrubbing() -> None:
    """`guard_text` raises. Scrubbing here would hide the defect instead of reporting it.

    A value that reaches a write path carrying a credential means the code that produced it is
    wrong. A filter that quietly cleans it makes the symptom disappear and leaves the producer in
    place — and §3.2 allows exactly one redactor, on the write path, in `redaction.py`.
    """
    assert leak_guard.guard_text("a reason code and a number") == "a reason code and a number"
    with pytest.raises(LeakDetected) as raised:
        leak_guard.guard_text(f"authorization: Bearer {SECRET}", field_path="row.detail")
    message = str(raised.value)
    assert SECRET not in message and SECRET[:20] not in message
    assert "row.detail" in message, "the refusal names the field, since it cannot name the value"
    assert message != "[REDACTED]", "a refusal the redactor ate explains nothing to its reader"


def test_the_guard_will_not_be_talked_into_quoting_what_it_found() -> None:
    """§19's closing note as a named door, for the caller who is debugging and wants a look."""
    with pytest.raises(LeakDetected) as raised:
        leak_guard.refuse_to_quote_the_match("row.detail", reason="debugging a failed write")
    message = str(raised.value)
    assert "debugging a failed write" in message
    assert "audit log" in message
    assert message != "[REDACTED]"


def test_the_guard_names_the_ten_defences_it_is_not() -> None:
    """§3.1's must-not row for `leak_guard.py` is "be the *only* defence", which is a rule about
    how the module is *believed*. The countermeasure is that the other ten are enumerable from
    inside it, so a reader who deletes a key field because "the scanner will catch it" can read
    that points 1 and 6 are structural and that no scanner replaces them.
    """
    points = leak_guard.defences()
    assert len(points) == 11
    assert points is leak_guard.DEFENCE_POINTS
    joined = " ".join(points).lower()
    for phrase in ("never a field", "opaque handle", "fingerprint", "no key column", "paste test"):
        assert phrase in joined
    assert "os.environ" in joined, "point 9 is the one a new module breaks by accident"


def test_every_named_refusal_keeps_the_reason_it_was_given() -> None:
    """SEC-09, from the direction that actually broke: the refusal, not the leak.

    `B8Error` scrubs and truncates its own message. B7's credential-keyword rule consumes the rest
    of the line it matches and `MAX_TEXT_CHARS` cuts at 240, so a refusal written in the vocabulary
    it is refusing arrives as `[REDACTED]`, and a long one arrives with the caller's ``reason``
    sliced off the end. Both failures are silent and both make the refusal useless to the person it
    was written for, so every door is asserted here rather than trusted to stay short.
    """
    reason = "a client is assembling a request header"
    doors = (
        (leak_guard.refuse_to_quote_the_match, ("row.detail",), LeakDetected),
        (credential_pool.refuse_to_read_a_key, ("a3f9c1",), CredentialWouldLeak),
        (credential_pool.refuse_to_share_a_cooldown, ("claude",), CredentialWouldLeak),
    )
    for door, args, expected in doors:
        with pytest.raises(expected) as raised:
            door(*args, reason=reason)
        message = str(raised.value)
        assert reason in message, f"{door.__name__} lost the caller's reason to truncation"
        assert "[REDACTED]" not in message, f"{door.__name__} was eaten by its own redactor"
        assert len(message) <= 240
    with pytest.raises(BackoffNotElapsed) as slept:
        backoff.refuse_to_sleep("worldquant", seconds=3.0)
    assert "[REDACTED]" not in str(slept.value)

    # And the rule holds in the other direction, which is why the wording above is so careful: a
    # caller whose reason names a credential has its reason scrubbed, not the refusal weakened.
    with pytest.raises(CredentialWouldLeak) as spoken:
        credential_pool.refuse_to_read_a_key("a3f9c1", reason=f"Authorization: Bearer {SECRET}")
    assert SECRET not in str(spoken.value)
    assert "[REDACTED]" in str(spoken.value)


def test_any_row_in_any_security_table_is_safe_to_paste(store: B8Store) -> None:
    """SEC-01 and SEC-02, as §19.11 words it: a reviewer pastes a row without checking it first.

    Every write this package can make is made — a key observed, claimed, released, cooled,
    disabled, a backoff opened and cleared, all three security events emitted — and then every row
    every reader returns is put back through the guard. A pool row is the interesting case: it is
    the only place in B8 that is *about* a credential, so if the paste test holds there it holds.
    """
    kept = _register(store, "a3f9c1", in_flight=1, rpm_used=5, rpm_limit=60)
    cooled = _register(store, "b7e2d4")
    dead = _register(store, "c1c1c1")
    store.claim_key(
        gateway=CLAUDE.gateway, model=CLAUDE.model, fingerprint=kept, now=NOW, updated_at=NOW
    )
    store.release_key(
        gateway=CLAUDE.gateway, model=CLAUDE.model, fingerprint=kept, updated_at=NOW
    )
    ledger.cool_down(store, CLAUDE, cooled, "HTTP403", now=NOW, until=LATER)
    ledger.cool_down(store, CLAUDE, dead, "HTTP401", now=NOW)
    ledger.open_backoff(store, "worldquant", "HTTP429", now=NOW, worker="w1")
    resting = store.backoffs()
    ledger.clear_backoff(store, "worldquant", now=LATER)
    cleared = store.backoff_state("worldquant")
    ledger.report_unavailable(store, CLAUDE, now=NOW, detail=f"Bearer {SECRET} was rejected")
    ledger.guard_before_write(store, {"detail": SECRET}, now=NOW, source="paste_test")

    rows = store.key_pool() + resting + [cleared] + store.events()
    assert len(rows) >= 9
    assert {"PROVIDER_UNAVAILABLE", "LEAK_GUARD_TRIGGERED"} <= {
        str(row.get("event_type")) for row in store.events()
    }
    for row in rows:
        assert row is not None
        verdict = leak_guard.guard_row(row)
        assert verdict.clean, f"a row a reviewer would paste is not safe: {verdict.line}"
        assert SECRET not in json.dumps(row, sort_keys=True, default=str)


def test_no_table_in_the_schema_has_a_column_that_could_hold_a_key(store: B8Store) -> None:
    """§19 rule 6 and N-74: not a nullable key column, not an encrypted one — none.

    §7.2 lists `trg_sec_key_usage_no_key_column` as "enforced by schema: the column does not
    exist", which is not a trigger and cannot be. The sweep covers every table rather than the one
    everybody watches, because the realistic regression is an `api_token` on a table added later.
    """
    assert store.secret_columns() == ()
    assert store.describe_schema()["secret_columns"] == []
    _register(store, "a3f9c1")
    row = store.key_pool()[0]
    assert "fingerprint" in row, "six hex is the substitute, and it is what the row holds"
    for column in row:
        lowered = column.lower()
        assert lowered == "fingerprint" or not any(
            marker in lowered
            for marker in ("key", "secret", "token", "password", "credential", "bearer")
        ), f"{column} is a column a credential could be put in"


def test_the_database_file_does_not_contain_the_secret_as_bytes(tmp_path: pathlib.Path) -> None:
    """SEC-07, which no read-path filter can pass: the file is searched as bytes.

    Redacting on read leaves the value on disk, where the next reader is a backup, a `sqlite3`
    shell, or a support engineer with a copy of the file. So the secret is pushed through every door
    that takes free text — a provider error detail, a leak-guard source, a cooldown — and then the
    database, its WAL and its shared-memory file are read as bytes and searched.
    """
    path = tmp_path / "b8.sqlite3"
    filed = B8Store(path)
    try:
        filed.observe_key(
            gateway=CLAUDE.gateway,
            model=CLAUDE.model,
            fingerprint=fingerprint_of(SECRET),
            updated_at=NOW,
            rpm_limit_source=ThresholdSource.UNMEASURED,
        )
        ledger.cool_down(
            filed, CLAUDE, fingerprint_of(SECRET), "HTTP403", now=NOW, until=LATER
        )
        ledger.report_unavailable(filed, CLAUDE, now=NOW, detail=f"401 for Bearer {SECRET}")
        ledger.guard_before_write(
            filed, {"detail": {"body": [f"api_key={SECRET}"]}}, now=NOW, source="provider_error"
        )
        ledger.open_backoff(filed, "worldquant", "HTTP429", now=NOW, worker="w1")
    finally:
        filed.close()

    raw = b"".join(
        candidate.read_bytes()
        for candidate in sorted(tmp_path.iterdir())
        if candidate.is_file()
    )
    assert raw, "the test would pass vacuously against an empty file"
    assert SECRET.encode() not in raw
    assert SECRET[:24].encode() not in raw, "a truncating redactor is not a redactor"
    assert b"[REDACTED]" in raw, "the value reached a column and was replaced there"
    assert fingerprint_of(SECRET).encode() in raw, "and the fingerprint is what stands in for it"


def test_no_contract_in_the_package_has_a_field_a_key_could_go_in() -> None:
    """SEC-05 and §19 rules 1 and 5, checked over every dataclass rather than the two obvious ones.

    Field names first, because that is the structural half: a key cannot be logged out of an object
    that has nowhere to put one. Then `repr` and `str` on :class:`KeyHandle`, which is the type that
    travels furthest — it is what `select_key` returns, so it ends up in log lines written by code
    that has never read this file.
    """
    forbidden = ("key", "secret", "token", "password", "credential", "bearer", "raw", "value")
    allowed = {"fingerprint", "match_fp6"}
    for kind in (KeyState, KeyHandle, LeakLocation, LeakVerdict, BackoffState, ModelEndpoint):
        for field in dataclasses.fields(kind):
            if field.name in allowed:
                continue
            lowered = field.name.lower()
            assert not any(marker in lowered for marker in forbidden), (
                f"{kind.__name__}.{field.name} is a field a credential could be assigned to"
            )
    handle = KeyHandle(gateway="claude", model="opus", fingerprint="a3f9c1", claimed_at=NOW)
    assert repr(handle) == "KeyHandle(claude/opus#a3f9c1)"
    assert str(handle) == "claude/opus#a3f9c1"
    assert "fingerprint=" not in repr(handle), "the default dataclass repr has been replaced"
    with pytest.raises(CredentialWouldLeak):
        handle.reveal()


def test_the_fingerprint_goes_one_way_and_nothing_here_reverses_it() -> None:
    """SEC-11 and §19 rule 4: six hex of a SHA-256, and no exposed helper that inverts it.

    The check that matters is not the length — it is that a *whole key* fails `check_fingerprint`,
    so a caller who reaches for the credential where the signature asked for a fingerprint is
    stopped before the value reaches a column, a payload, or an exception detail.
    """
    printed = fingerprint_of(SECRET)
    assert printed == fp6(SECRET), "one fingerprint implementation, by identity"
    assert len(printed) == 6 and printed == printed.lower()
    assert set(printed) <= set("0123456789abcdef")
    assert check_fingerprint(printed) == printed
    with pytest.raises(FingerprintMalformed):
        check_fingerprint(SECRET)
    with pytest.raises(FingerprintMalformed):
        check_fingerprint(printed.upper())
    reversers = [
        name
        for module in (leak_guard, credential_pool, backoff, ledger)
        for name in getattr(module, "__all__", ())
        if any(word in name.lower() for word in ("reveal", "unhash", "resolve", "lookup_key"))
    ]
    assert reversers == [], f"a door back to the key was added: {reversers}"


def test_the_guard_walks_dicts_in_lists_in_dicts(store: B8Store) -> None:
    """SEC-13's shape exactly. A guard that only reads the top level guards nothing real.

    The realistic leak is not a top-level `token` field — a reviewer would have caught that. It is a
    provider error body three levels down inside a `detail` map somebody added last month, which is
    why the field path in the alert is a path and not a name.
    """
    payload = {
        "candidate_id": "cand-1",
        "attempts": [
            {"status": 200, "detail": {"note": "fine"}},
            {"status": 401, "detail": {"headers": [{"authorization": f"Bearer {SECRET}"}]}},
        ],
    }
    verdict = leak_guard.guard_payload(payload, field_path="attempt")
    assert verdict.leaked
    paths = {location.field_path for location in verdict.locations}
    assert any(path.startswith("attempt.attempts[1].detail.headers[0]") for path in paths)
    assert not any("attempts[0]" in path for path in paths), "the clean branch is not reported"
    receipt = ledger.record_leak(store, verdict, now=NOW, source="provider_error")
    assert receipt.event_id
    assert SECRET not in json.dumps(store.events(), default=str)

    # Depth is bounded like B7's redactor is, and a structure past the bound is reported rather
    # than trusted: a guard that gives up quietly passes anything nested deeply enough.
    deep: dict[str, object] = {"leaf": SECRET}
    for _ in range(30):
        deep = {"nest": deep}
    assert leak_guard.guard_payload(deep).leaked
    assert "too_deep" in leak_guard.guard_payload(deep).rules_matched


def test_a_secret_field_name_is_a_leak_even_when_the_value_is_boring() -> None:
    """§19 rule 7 keeps keys and replaces only values, so the key is what survives to be checked.

    A field called `api_token` whose value happens to match no pattern is still a field called
    `api_token`, and the mistake it represents — a credential column added to a payload — is the
    one worth an alert. The value is not scanned at all in that case; its length is reported so a
    reader knows whether something was actually there.
    """
    verdict = leak_guard.guard_payload({"api_token": "short", "note": "fine"})
    assert verdict.leaked
    assert verdict.rules_matched == ("secret_key_name",)
    location = verdict.locations[0]
    assert location.field_path == "payload.api_token"
    assert location.length == len("short")
    assert location.match_fp6 == fingerprint_of("short")
    assert "secret_key_name" in leak_guard.guard_payload({"x": 1}).rules_applied
    for name in ("password", "session_id", "endpoint_url", "private_key", "cookie"):
        assert leak_guard.guard_payload({name: "x"}).leaked, f"{name} is not treated as a name"


def test_the_guard_is_never_more_permissive_than_the_write_path_redactor() -> None:
    """§3.2's "one implementation" in the sense that can be checked: the two agree, or the guard is
    stricter. The one documented exception is B8's own digest, which `scrub` replaces and the guard
    deliberately does not — an alert on every `event_id` is an alert nobody reads.
    """
    corpus = (
        "",
        "nothing to see here",
        "candidate cand-1 scored 0.42 on 2026-08-31",
        SECRET,
        f"authorization: Bearer {SECRET}",
        "https://api.example.com/v1/simulate?token=abc",
        "aaaaaa.bbbbbb.cccccc",
        "sha256:" + "ab" * 32,
        "event " + "cd" * 32,
        f"password: {SECRET}",
        "brain_pass = hunter2",
        '"authorization": "[REDACTED]"',
        '{"detail": "[REDACTED]", "gateway": "claude"}',
    )
    for text in corpus:
        assert leak_guard.agrees_with_redactor(text), f"the guard and the redactor disagree: {text}"
    # The exception, stated the other way round so it cannot be widened by accident.
    digest = "sha256:" + "ab" * 32
    assert leak_guard.clean(digest), "a content hash is not a credential"
    assert leak_guard.scan("x" * 41).leaked, "and an opaque run that is not a digest still is"
    assert leak_guard.clean('"authorization": "[REDACTED]"'), "the redactor's output is not a leak"
    assert leak_guard.scan(f"password=hunter2 {leak_guard.REDACTED_MARKER}").leaked, (
        "but a marker next to surviving material does not launder it"
    )


# =============================================================================
# Structural — I7 is a claim about absence, so most of it is checked in the AST
# =============================================================================

#: Absolute top-level imports no module in this package may make. `os` and `time` are here for §19
#: rule 9 and §23.2; the HTTP names are SEC-17, which matters because a security module that could
#: reach a provider is a security module that will end up holding a credential to do it with.
FORBIDDEN_IMPORTS = (
    "os", "time", "random", "socket", "subprocess", "threading", "asyncio", "pathlib",
    "requests", "httpx", "urllib", "http", "aiohttp", "dotenv", "keyring", "boto3",
)


def _module_sources() -> list[tuple[str, str]]:
    return [
        (path.name, path.read_text(encoding="utf-8"))
        for path in sorted(PACKAGE.glob("*.py"))
        if path.name != "__init__.py"
    ]


def _imported_roots(source: str) -> set[str]:
    """Top-level names of every *absolute* import in ``source``. Relative imports excluded."""
    roots: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            roots.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            roots.add(node.module.split(".")[0])
    return roots


def test_no_security_module_can_reach_the_environment_or_the_network() -> None:
    """§19 rules 9 and 10, SEC-17 and SEC-18, as an import check rather than a promise.

    Rule 9 is "no B8 module reads `os.environ`, `getenv`, `.env`, a saved key file, or a keyring",
    and the only way to assert that structurally is to check that the names are unreachable. An
    attribute scan for `environ` would miss `from os import environ`; an import scan misses nothing,
    because a module that cannot import `os` cannot read it under any spelling.
    """
    for name, source in _module_sources():
        offending = _imported_roots(source) & set(FORBIDDEN_IMPORTS)
        assert not offending, f"{name} imports {sorted(offending)}"
        tree = ast.parse(source)
        attributes = {
            node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)
        } | {
            node.id for node in ast.walk(tree) if isinstance(node, ast.Name)
        }
        for absent in ("environ", "getenv", "getpass", "urlopen", "Session", "connect"):
            assert absent not in attributes, f"{name} touches {absent}"


def test_no_b8_module_anywhere_in_scope_reads_the_environment() -> None:
    """§19 rule 9 at its documented width, which is B8 and not just `core/security/`.

    The test above checks this package. Rule 9 says "no **B8** module", and B8 is fourteen packages
    plus four single modules and an adapter — so the narrow test could pass while a new judge or
    sweep module read a key straight out of the environment. `docs/REVIEW_PASSES.md` S-1 is why this
    exists: `leak_guard`'s own docstring stated the perimeter without its scope, and the way to make
    a perimeter claim honest is to measure it at the width it claims.

    An AST walk rather than a substring search, because `# os.environ` in a comment is not a read and
    a docstring that quotes rule 9 is not a violation — several of these modules do both. What counts
    is a name or attribute the interpreter would evaluate.

    The set is rule 9's own three names. `expanduser` is deliberately not in it: `core/b8_store.py`
    resolves `~` in a *database path* with it, which reads `$HOME` and no credential. Adding it here
    failed on that line, and widening a rule until it catches something it was not written about is
    how a security test starts reporting noise instead of leaks.
    """
    scope = (
        "council", "gates", "judges", "sweep", "strategy", "submission", "tracking", "sentinel",
        "ai_interface", "readmodels", "security",
    )
    root = PACKAGE.parent
    paths = [path for package in scope for path in sorted((root / package).rglob("*.py"))]
    paths += [root / name for name in ("b8_store.py", "b8_hash.py", "b8_errors.py")]
    paths.append(root.parent / "gui" / "alphaforge_ui" / "provider_adapter.py")
    assert len(paths) > 90, "the scope list stopped matching the tree; a package was renamed"

    for path in paths:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        reads = {
            node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)
        } | {
            node.id for node in ast.walk(tree) if isinstance(node, ast.Name)
        }
        offending = reads & {"environ", "getenv", "getpass"}
        assert not offending, f"{path.relative_to(root.parent)} reads {sorted(offending)}"


def test_only_the_ledger_module_touches_a_store() -> None:
    """§3.2's purity list, and the one seam it allows.

    `contracts.py` imports from `b8_store`, which looks like a violation and is not: it takes two
    frozen vocabularies — the cooldown reasons and the health values — so that the enum here and
    the CHECK constraint there cannot drift. The test asserts that is *all* it takes, because an
    import of `B8Store` itself would put a database inside the pure half of the package.
    """
    for name, source in _module_sources():
        if name == "security_ledger.py":
            continue
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and (node.module or "").endswith("b8_store"):
                imported = [alias.name for alias in node.names]
                assert name == "contracts.py", f"{name} imports from b8_store"
                assert all(part.isupper() for part in imported), imported
        # Names the code uses, not names its prose mentions: `credential_pool.py`'s docstring names
        # `B8Store.claim_key` in order to explain what it deliberately does not do.
        used = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
        assert "B8Store" not in used, f"{name} uses B8Store"
    assert "TYPE_CHECKING" in (PACKAGE / "security_ledger.py").read_text(encoding="utf-8")


def _export_order(name: str) -> tuple[int, str]:
    """B8's house `__all__` order: constants, then types, then functions."""
    if name.isupper():
        return (0, name)
    return (1 if name[:1].isupper() else 2, name)


def test_every_module_lists_its_surface_in_house_order() -> None:
    """Constants, then types, then functions — the same order as the rest of B8."""
    import importlib

    for name, _ in _module_sources():
        module = importlib.import_module(f"core.security.{name[:-3]}")
        exported = list(module.__all__)
        assert exported == sorted(exported, key=_export_order), name
        assert len(exported) == len(set(exported)), name
        for exported_name in exported:
            assert hasattr(module, exported_name), f"core.security.{name[:-3]}.{exported_name}"


def test_the_package_re_exports_only_the_redaction_door() -> None:
    """The import cycle, asserted from both ends — and it is a cycle, not a style preference.

    `core/b8_errors.py` does `from .security.redaction import scrub` at module scope, so
    `core.security.__init__` runs *inside* `core.b8_errors`'s own import, before `B8Error` exists.
    Re-exporting anything from this package that imports `..b8_errors` — which is every other
    module here, through `errors.py` — makes `import core.b8_errors` fail outright.

    So the package surface is three names, everything else is reached by module path, and the second
    half of this test is a fresh interpreter importing `core.b8_errors` first: the failure this
    guards against does not reproduce once `core.security` is already in `sys.modules`.
    """
    import core.security as package

    assert package.__all__ == ["on_write", "safe_row", "scrub"]
    assert package.__all__ == sorted(package.__all__, key=_export_order)
    for name in ("select_key", "scan", "backoff_wait", "choose", "KeyHandle"):
        assert not hasattr(package, name), f"core.security.{name} re-opens the cycle"

    proof = subprocess.run(
        [sys.executable, "-c", "import core.b8_errors; import core.security; print('ok')"],
        cwd=str(PACKAGE.parents[1]),
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert proof.returncode == 0, proof.stderr
    assert proof.stdout.strip() == "ok"


def test_the_errors_are_one_family_with_distinct_reason_codes() -> None:
    """One `except B8Error` catches the lot, and each carries its own code (§3.1's errors row).

    Distinctness is the part worth asserting: a reason code that two failures share is a reason code
    a dashboard cannot filter on, and the copy-paste that produces one leaves no other trace.
    """
    family = (
        SecurityError,
        CredentialWouldLeak,
        PoolExhausted,
        LeakDetected,
        BackoffNotElapsed,
        FingerprintMalformed,
        ScopeMalformed,
        KeyUnknown,
    )
    codes = []
    for error in family:
        assert issubclass(error, SecurityError)
        assert issubclass(error, B8Error)
        assert error.code and error.code.isupper()
        codes.append(error.code)
    assert len(set(codes)) == len(codes), codes
    assert SecurityError.code == "SECURITY_ERROR"
    assert CredentialWouldLeak.code == "CREDENTIAL_WOULD_LEAK"
    assert PoolExhausted.code == "POOL_EXHAUSTED"
    assert LeakDetected.code == "LEAK_DETECTED"


def test_the_outbox_door_is_an_allow_list_of_three_event_types(store: B8Store) -> None:
    """`record_security_event` is the one public way into the outbox, and it is not `emit()`.

    §7.1 declares no leak table and no exhaustion table, so the three facts S9 records are events or
    they are nothing. `_emit` stays private because §23.1 boundaries 7-8 need the event and the
    state change to commit together, and a general `emit()` would let any caller write any event
    type with no state change at all. An allow-list of three is the narrowest door that works.
    """
    assert SECURITY_EVENT_TYPES == (
        "ENDPOINT_EXHAUSTED", "PROVIDER_UNAVAILABLE", "LEAK_GUARD_TRIGGERED"
    )
    for event_type in SECURITY_EVENT_TYPES:
        assert event_type in ALL_EVENT_TYPES, f"{event_type} is not a registered B8 event"
    with pytest.raises(StoreRefused) as raised:
        store.record_security_event(
            event_type="COUNCIL_COMPLETED",
            aggregate_id="claude/opus",
            occurred_at=NOW,
            payload={},
        )
    assert raised.value.reason_code == "EVENT_TYPE_UNKNOWN"


def test_a_clean_scan_is_not_an_event(store: B8Store) -> None:
    """§19's guard runs on every write, so recording the clean ones buries the one that matters.

    One row in the outbox per row written is not an audit trail, it is a second copy of the
    database — and the alert nobody can find in it would be the leak.
    """
    receipt = ledger.guard_before_write(
        store, {"candidate_id": "cand-1", "score": 0.42}, now=NOW, source="council_write"
    )
    assert receipt.verdict.clean
    assert receipt.event_id is None
    assert receipt.leaked is False
    assert store.events() == []
    assert "clean" in receipt.line
    assert "never the only one" in leak_guard.scan_note(receipt.verdict), "one of eleven defences"


def test_every_threshold_here_is_marked_measured_or_not(store: B8Store) -> None:
    """U-2 forbids probing a gateway for its real limits, so the numbers say where they came from.

    §10.1's one observed number — the Claude gateway's 403 at four concurrent requests — is a
    *concurrency* observation, and none of the cooldown durations follow from it. Marking them keeps
    the honest reading available to whoever tunes them later; three literals in three branches would
    read as measurements.
    """
    for name, (seconds, source, rationale) in credential_pool.COOLDOWN_SECONDS.items():
        assert name in {reason.value for reason in CooldownReason}
        assert seconds >= 0.0
        assert rationale and len(rationale) > 40, f"{name} has no argument for its number"
        if seconds == 0.0:
            assert source is ThresholdSource.POLICY, f"{name} is a decision, not a measurement"
        else:
            assert source is ThresholdSource.UNMEASURED, name
    assert backoff.DEFAULT_POLICY.source is ThresholdSource.UNMEASURED
    assert not backoff.DEFAULT_POLICY.measured
    assert "[UNMEASURED]" in backoff.DEFAULT_POLICY.marker
    assert credential_pool.seconds_for(CooldownReason.HTTP403) == 240.0
    with pytest.raises(KeyUnknown) as raised:
        credential_pool.seconds_for("HTTP418")
    assert raised.value.reason_code == "COOLDOWN_REASON_UNKNOWN"

    _register(store, "a3f9c1")
    note = credential_pool.pool_note(
        ledger.pool_for(store, CLAUDE, now=NOW), now=NOW
    )
    assert "[UNMEASURED]" in note and "U-2" in note
    assert "§10.1" in POOL_CITATION and "§10.4" in BACKOFF_CITATION
    assert "never sleeps" in backoff.policy_note(backoff.DEFAULT_POLICY) or backoff.policy_note(
        backoff.DEFAULT_POLICY
    ).startswith("backoff")


def test_the_closed_vocabularies_refuse_what_is_not_in_them() -> None:
    """A scope, a health value and a cooldown reason are all closed sets, and each refusal is named.

    `sec_backoff`'s primary key is the scope, so `""` merges every gateway's backoff into one row
    and `" claude "` splits one gateway's across two — both invisible until the day the backoff
    fails to apply to the worker that needed it.
    """
    assert check_scope("worldquant") == "worldquant"
    for bad in ("", " claude ", "claude "):
        with pytest.raises(ScopeMalformed):
            check_scope(bad)
    assert {health.value for health in KeyHealth} == {"HEALTHY", "COOLDOWN", "DISABLED"}
    assert len(credential_pool.POOL_RULES) == 5
    assert credential_pool.disables(CooldownReason.HTTP401)
    assert credential_pool.disables(CooldownReason.MANUAL)
    assert not credential_pool.disables(CooldownReason.HTTP429)


def test_a_poisoned_payload_is_redacted_on_the_way_into_the_outbox(store: B8Store) -> None:
    """SEC-03 and SEC-12 at the one door that can receive provider free text.

    `record_security_event` is where a `LEAK_GUARD_TRIGGERED` or `PROVIDER_UNAVAILABLE` payload is
    assembled by code that has just been holding a credential-shaped string, so the redaction
    happens on the way *in*: §9.10 is blunt that "scanning on read is theatre; the value is already
    persisted by then", and SEC-07 reads the file as bytes, which no read-path filter can pass.

    Keys survive and values are replaced, which is §19 rule 7's shape — the field name is what a
    reader needs in order to go and fix the code that produced it.
    """
    store.record_security_event(
        event_type="PROVIDER_UNAVAILABLE",
        aggregate_id=CLAUDE.name,
        occurred_at=NOW,
        payload={
            "gateway": "claude",
            "attempts": [{"authorization": f"Bearer {SECRET}"}],
            "detail": f"api_key={SECRET} was rejected",
        },
    )
    row = store.events()[0]
    stored = json.loads(row["payload_json"])
    assert SECRET not in json.dumps(stored)
    assert set(stored) == {"gateway", "attempts", "detail"}, "keys are kept; only values go"
    assert stored["gateway"] == "claude", "a value that is not credential-shaped is untouched"
    assert "[REDACTED]" in json.dumps(stored)
    assert leak_guard.guard_row(row).clean
    assert row["payload_hash"], "the hash is over what was actually stored"










