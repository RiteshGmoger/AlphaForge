# Review Passes

## What this document is

Phase 3 of the recovery pass asks for the codebase to be read by six reviewers in sequence —
a distributed-systems architect, a quant research platform architect, an adversarial tester, a
reliability engineer, a security engineer, and a research-quality reviewer — each reading for
the failures their discipline notices and nobody else's.

Each role's section below is written to one rule: **a finding states what was measured, not what
was inferred.** Where a claim rests on reading code, it says so; where it rests on running
something, the measurement is in the section. A finding that turned out to be wrong when measured
is recorded with the correction rather than deleted, because "I expected X and the machine said
Y" is the most useful sentence a review produces.

Findings are numbered per role (`D-n` for distributed systems, and so on). A finding is either
**fixed in this pass** — with the change, its test, and the proof the test is load-bearing — or
**recorded**, with the reason it was not fixed. Nothing is silently repaired: the point of a
review pass is the list, not the diff.

## Role 1 — Distributed systems architect

### Surface read

Every SQLite store in `core/` and `storage/` (connection setup, pragmas, transaction discipline),
the job queue's claim and lease protocol (`core/queue/job_store.py`), B7's in-lease sleeping
(`core/simulation/jobs.py`), the runtime's entry point and round loop
(`core/runtime/__main__.py`, `core/runtime/controller.py`), the intake path that admits and
freezes a declaration (`core/runtime/intake.py`), and the ten test modules that spawn threads or
processes.

### Verified strengths

These are worth naming because each is a mistake the repository does *not* make, and a review
that lists only faults misrepresents the thing it reviewed.

- **Every governed store takes the write lock up front.** `BEGIN IMMEDIATE`, never a deferred
  `BEGIN`, in `core/queue/job_store.py:125`, `core/quartermaster/reservation_store.py:62` and
  their siblings. The classic SQLite footgun — two connections both read, both try to upgrade,
  one dies at `COMMIT` — is absent repository-wide, and `docs/backend/B3.md:139` states the
  reason in the spec rather than leaving it to be rediscovered.
- **Conditional updates check `rowcount`.** `core/queue/job_store.py:246` refuses a claim whose
  compare-and-swap matched no row rather than proceeding as though it had won. The same guard
  appears at `:271`, `:299`, `:307` and `:315`.
- **No naive clocks.** No `datetime.now()` without a timezone in the runtime or in any B-part
  store; the stores read `datetime.now(timezone.utc)`.
- **In-lease sleeping is bounded by a fraction of the lease.**
  `core/simulation/jobs.py:103` caps a backoff sleep at 30 seconds against a 120-second lease,
  and `:505` records that the bound is a lease-safety property and not a tuning knob. A worker
  that would sleep past its lease re-enqueues instead of waking up holding nothing.
- **Concurrent reservations are already tested for slot exclusivity.**
  `tests/test_quartermaster_reservation.py::test_atomic_concurrent_reservations_never_share_slots`
  runs eight threads against six slots and asserts six distinct winners.

### D-1 — the one database with several owners was the one without WAL — **fixed**

`core/quartermaster/reservation_store.py` set `timeout=30`, `PRAGMA busy_timeout=30000` and
`BEGIN IMMEDIATE`, and did not set `journal_mode`. So the Quartermaster's database stayed in
rollback-journal mode while every other store in the repository ran in WAL:

| Store | Journal mode, measured on a fresh file |
|---|---|
| `core/quartermaster/reservation_store.py` | **rollback (`delete`)** |
| `core/governance/budget_reservation.py` | WAL |
| `core/queue/job_store.py` | WAL |
| `core/lessons/ledger.py` | WAL |
| `storage/backtest_storage.py` (pre-B0 layer) | rollback (`delete`) |

The working tree's own `generation_two_backtests.db` reads `delete` in its file header, and
`generation_two_governance.db` reads `wal`, so this was the live state and not a property of a
test fixture. (Header byte 19, read without opening the database, so a user's file was never
locked or checkpointed.)

What makes this file different from the other nine is that **its owners were never designed
together.** `core/runtime/wiring.py:93` points the Quartermaster at
`generation_two_backtests.db`; B5 opens *the same file* as a second connection to import remote
attempts (`core/governance/attempt_ledger.py:174`,
`core/governance/budget_reservation.py:637`); and `storage/backtest_storage.py`,
`storage/cluster_analysis.py`, `core/mining/duplicate_detector.py`,
`core/mining/correlation_tracker.py`, `core/simulation_counter.py`, `core/template_generator.py`,
`core/template_validator.py` and `gui/main_window.py:234` all default to that same filename —
three parts and two generations of the system, none of which knows about the others. The
governance database is shared as well, but by three B5 stores written to one design that set the
same pragmas; every other file here has exactly one owner.

**The measurement corrected the finding.** I set out to write "a writer blocks every reader on
the submission path". That is false, and the machine said so:

| | rollback (`delete`) | WAL |
|---|---|---|
| open reader, then a writer tries to `COMMIT` | **refused — `database is locked`** | fine |
| writer mid-transaction, then a new reader | fine | fine |

A rollback-journal writer does not block a reader — its changed pages are still in its own cache.
What it cannot do is commit while a reader holds a shared lock. So the blocking runs **reader →
writer**: a B5 attempt-ledger import stalls a B3 reservation commit, not the other way round. And
because these connections carry `busy_timeout=30000`, the production symptom is not an error but
a submission path that waits — up to thirty seconds, and only then fails.

`docs/backend/B3.md` mandates the write lock (§3.2) and is silent on the journal mode, so this
was never a spec violation. It is the earliest part having been written before the house
standardised: `docs/backend/B4.md:218` states the reason ("so readers do not block the writer"),
and B5, B6, B7 and B8 all specify `journal_mode=WAL` explicitly in their expanded documents.

**Fixed** at `core/quartermaster/reservation_store.py:55`, one line, with the reasoning in the
method's docstring. WAL is a property of the file rather than of the connection, so it is a
one-time conversion and a no-op afterwards, and it cannot fail closed — if the exclusive moment
the conversion needs is unavailable, SQLite returns the existing mode and the store carries on
exactly as before. `.gitignore` already ignored `*.db-wal` and `*.db-shm`, so the sidecar files
were anticipated.

Three tests, `tests/test_quartermaster_journal_mode.py`: the file really converts, the blocking
is really gone, and the write lock is still exclusive. Two of the three were checked against the
code as it was, to prove they are load-bearing rather than decorative — with the pragma removed,
`test_the_reservation_database_is_in_wal_mode` reports `'delete'` and
`test_an_open_reader_does_not_block_a_reservation_from_committing` reports `database is locked`.
The third,
`test_the_write_lock_is_still_exclusive_under_wal`, passes in both modes **by design**: its job
is to catch a future change that reads WAL as permission for two concurrent writers, which B3
§3.2 forbids. All 46 pre-existing Quartermaster tests pass unchanged under WAL, including
`test_reserve_transaction_takes_an_immediate_write_lock` and the two-process §12.9 pack, and the
full repository is `5014 passed, 1 skipped, 5 warnings`.

### D-2 — there is no single-instance guard, and what that does and does not cost — **recorded**

Nothing in the repository takes an exclusive lock on "a run". Verified by absence: no `fcntl`,
no flock, no pidfile, and no exclusive-create or exclusive-lock flag anywhere under `core/`,
`scripts/`, `gui/` or `tests/`, and no run-lock concept in `core/runtime/` or `core/queue/`. A run
is a synchronous function call — `core/runtime/__main__.py:65` imports `run` from
`core/runtime/controller.py`, which constructs a `Controller` at `:2292` and calls `.run()` — not
a leased unit of work with an owner and an expiry, which is what the job queue underneath it
*is*.

**What two concurrent runs cannot break, verified rather than assumed.** Slots cannot be
double-claimed (`BEGIN IMMEDIATE` plus the eight-thread test above). A job cannot be claimed
twice (`core/queue/job_store.py:246`'s compare-and-swap). A frozen preregistration cannot be
edited (B5's immutability triggers). Budget rows cannot be lost to an interleave (WAL plus
`BEGIN IMMEDIATE`). Two runs at once would be wasteful and confusing; they would not corrupt a
store or hand the same slot to two callers.

**What it does cost.** `core/runtime/intake.py:438` reads prior declarations *before* anything is
written — the comment at `:437` says so, and it is exactly right sequentially — and then writes
four entities and a preregistration in five separate store transactions with no enclosing
transaction. Two concurrent `admit()` calls for the same declaration therefore each see the other
as absent, and the repeat notice at `:529` fires for neither.

That notice is a **warning**, not a refusal, which is what keeps this finding small and honest.
The hole it warns about is already recorded: `core/runtime/intake.py:489-495` explains that a
family id is not stable across re-runs, so the same declaration admitted twice yields two
families and two budgets, and row 175 of the open table in
`docs/future/ALPHAFORGE_FINAL_SYSTEM_TARGET.md` carries it as an open question with `--program-id`
as the remedy. So **D-2 is not a new hole. It is a second route into a recorded one**, and the
recorded remedy closes both, because naming a program charges every attempt to one pool however
the attempts arrived.

It is recorded here anyway for one reason: the open question is written in terms of *restart*,
which is sequential. A reader who closes it with a "have I admitted this declaration before?"
check — the obvious reading — closes the sequential route and leaves the concurrent one open,
because that check is a read followed by a write. Whoever answers row 175 should answer it with a
uniqueness constraint or a lease, not a lookup.

Not fixed in this pass, and not because it is hard. A single-instance guard is a policy decision
about what the system should do when a second run starts — refuse, wait, or join — and it
interacts with `--program-id`'s semantics, which is the same human decision. Choosing it here
would be inventing a requirement.

### D-3 — B5's attempt ledger is in WAL only because another store put it there — **recorded**

`core/governance/attempt_ledger.py:130` sets `foreign_keys` and `busy_timeout` and no journal
mode. Its file is in WAL regardless, because `BudgetGate` (`core/governance/budget_reservation.py`)
and `PreregistrationStore` (`core/governance/preregistration.py`) both set it and
`core/runtime/wiring.py:800` points all three at `generation_two_governance.db`. Measured: an
`AttemptLedger` constructed alone on a fresh file leaves it in `delete`; constructed on a file
`BudgetGate` opened first, it is `wal`.

So this is correct today and correct by inheritance, which is a different thing from correct by
construction. A future wiring that gives the attempt ledger its own file — or that constructs it
before the gate on a fresh deployment — gets rollback-journal mode with nothing to notice. Left as
a recorded observation rather than a fix: adding the pragma is a one-line change, but it is not a
defect today, and this pass's rule is that a review records what it found instead of accumulating
opportunistic edits. It belongs in the same change as whoever gives that store its own file.

### Not checked by this role

Multi-process behaviour under real contention was not load-tested; the measurements above are
two-connection and two-process, which is enough to establish which direction blocks and not
enough to state a throughput figure. Nothing here was run against the live WorldQuant platform,
so no statement in this section describes observed platform latency or observed platform
concurrency limits.


