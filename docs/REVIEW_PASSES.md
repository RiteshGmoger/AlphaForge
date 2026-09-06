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

Phase 4 — the salvage pass — is recorded here too, in the last section, under `SV-n`. It reads for a
different failure from the six roles: not code that is wrong, but code that is right and has no
caller. Its rule is the same one, and it applies more sharply, because a module with no importer
cannot be found wrong by any test that exists.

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
full repository was `5014 passed, 1 skipped, 5 warnings` when this role closed.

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

## Role 2 — Quant research platform architect

### Surface read

The path a trial takes from a declared hypothesis to a counted attempt: `core/runtime/intake.py`'s
declaration and freeze, `core/governance/preregistration.py`'s validation, B5's reserve/consume in
`core/governance/budget_reservation.py`, the legacy 3.1 wrapper
(`core/multiple_testing/budget_tracker.py`) and the 3.3 ordering layer
(`core/scheduling/slot_budget_negotiator.py`), B8's sweep caps (`core/sweep/limits.py`,
`authorisation.py`, `enumerator.py`, `sweep_ledger.py`), the two gate stages in
`core/gates/is_ladder.py` and `core/gates/engine.py`, the interpretability gate
(`core/governance/experiment_statistician.py`), the round loop and `RunLimits` in
`core/runtime/controller.py`, and §8, §12, §17 and §20 of `docs/system_architecture.md`.

The question the role exists to ask: **is any statistical claim in this system stronger than the
thing the code computes?**

### Verified strengths

- **The one module named "statistician" refuses to be one.** `ExperimentStatistician`'s class
  docstring is `Answer only "is this evidence interpretable?" -- never "is it real?"`, and the
  module docstring says why the six evidence channels are reported separately: "collapsing them
  into one number invents a calibration nobody measured". There is no combined score in
  `core/governance/experiment_statistician.py`, and the verdict carries `dsr_computable` and
  `pbo_computable` as facts rather than substituting a default when they are false.
- **The Bonferroni accounting ships its own limitations.**
  `core/multiple_testing/budget_tracker.py:139` puts "This is budget accounting, not DSR/PBO or
  calibrated discovery probability" and "WorldQuant-specific multiple-testing policy is unverified"
  inside the returned object, so a consumer cannot read the number without the caveat. `:137`
  states the counting scope in the same place: pending, rejected, failed, kept and submitted
  attempts all count.
- **Three states, not two, wherever a measurement is missing.** `core/gates/is_ladder.py`
  distinguishes `PASS` from `CONDITION_INACTIVE` from `NOT_EVALUATED`, and its docstring gives the
  research reason for each: a step whose condition never activated was never verified, and steps
  after the platform's first failure have no observation at all. `core/gates/engine.py:225` returns
  `insufficient_trials` below `MINIMUM_TRIALS_FOR_DEFLATION` and **stops** rather than falling
  through — "a Deflated Sharpe computed on one trial is not a lenient measurement, it is not a
  measurement" — and an uncomputable DSR or PBO becomes `not_evaluated`, never a pass.
- **The graded thresholds are derived, not transcribed.** The ladder computes `SHARPE_MIN[delay]`
  from B0 times each grade, and says why: "a number written here is a number that no longer has a
  citation."
- **The overfitting caps are structural rather than configured.** `core/sweep/limits.py` holds the
  three numbers as module constants with the citation `2.md:3491`, and `core/sweep/authorisation.py`
  refuses to truncate — a round asking for twenty variants raises instead of quietly searching
  twelve, because "a round authorised for twelve out of a requested twenty looks, afterwards,
  exactly like a round that searched twenty". Re-authorisation needs a named human, a written
  rationale, and passes a `CHECK` at `core/b8_store.py:634` that refuses a human authorisation
  signed `"automation"`. The counts are derived from rows, so a crash cannot leave a counter
  disagreeing with the ledger.
- **The declaration can only narrow.** `core/runtime/controller.py:_bounds_from` is a directional
  `min` per field, and freezing a declaration whose bounds exceed the caps is refused at
  `core/governance/preregistration.py:153` before any search happens.

### Q-1 — the architecture record called a binding reservation read-only, and this pass wrote one of the two sentences — **fixed**

The first thing this role measured was whether the multiple-testing budget is *spent* or only
*tracked*. `docs/system_architecture.md` answered in two places, and both answers were false:

| Where | The sentence | Written by |
|---|---|---|
| §12 | "Neither reserves a slot, increments a counter, or spends budget […] atomic reservation at submission remains future work" | **this recovery pass**, commit `08f29d5` |
| §17 | "Program-wide multiple-testing accounting and slot-budget scheduling are implemented as read-only/on-demand layers; atomic reservation at submission remains future work" | the document's first commit, `1446fc6` |

What the code does, measured:

- `core/multiple_testing/budget_tracker.py:105` — 3.1's `reserve()` returns
  `self.governance.reserve(family_id, trials)`, and `consume()` delegates the same way. The
  docstring on the line above says so: "Binding B5 reservation; the legacy status API remains
  read-only." `tests/test_b5_governance.py:141` asserts `tracker.reserve("f", 1).allowed`. So the
  module has two halves, and §20's Module 3.1 entry describes only the read-only one.
- `core/scheduling/slot_budget_negotiator.py:90` — 3.3 really does reserve nothing. The "neither"
  was right about one of the two modules.
- The production path reserves **twice** before any request is posted:
  `core/runtime/controller.py:814` holds program budget for the round, keyed for idempotency so a
  resumed run cannot double-charge, and `core/simulation/jobs.py:704` takes a Quartermaster slot per
  batch. So "atomic reservation at submission remains future work" was false about the system, not
  merely about 3.1. Neither call site goes through 3.1, which nothing under `core/` calls at all.

**Why the instrument missed it, and why that is the finding.** F16 registered five stale-status
phrases in this document and `STALE_STATUS_CLAIMS` in
`tests/test_doc_code_reconciliation.py:590` guards them. It passed throughout. Two separate reasons,
and the second is the one worth keeping:

1. Those five rows are **absence** checks on the *old* wording. Phase 1 replaced the old §12
   sentence with a new one, so the guard had nothing to match — a replacement is new words.
2. The five rows were all found by hunting **deferrals**: "will own", "not yet implemented",
   "remains deferred". Sentences that under-claim finished work. §17's bullet does the opposite —
   it asserts a *completed state* that happens to be wrong — and no search for a deferral surfaces
   it. That subtype was invisible to the pass that found the other five.

And the reason Phase 1 got §12 wrong is recorded here rather than excused: §20's own Module 3.1
entry describes only `status()`, and I trusted the document's later half instead of reading the
module — which is the precise mistake F16 was about, made while fixing F16.

**Fixed, in four places in the document and two in the tests.** §12 now names both halves of 3.1,
says 3.3 reserves nothing, and cites the two production reservation call sites. §17's bullet says
what is actually incomplete there — that neither legacy module is on the production path, so two
layers exist for one job. §20's Module 3.1 entry keeps its `status()` paragraph and gains the
second half, marked as having arrived after the entry was written. And §20's Sleep Mode 8.1
boundary set two conditions on live unattended execution — battle-test evidence for 6.1/6.2 **and**
atomic submission capacity reservation — of which the second is now met; it now says so, and says
that the first is still open because nothing here has run against the live platform. That last
edit is the one that matters for Phase 18: the blocker is evidence, not machinery.

In the tests, a sixth `STALE_STATUS_CLAIMS` row forbids "atomic reservation at submission remains
future work" from returning, denied by `core/quartermaster/reservation_store.py`. But an absence
row is exactly the instrument that just failed, so the second addition is different in kind:
`test_the_multiple_testing_tracker_still_reserves_bindingly` pins the **behaviour** the new prose
asserts — that 3.1's `reserve` and `consume` delegate to the gate, that the round loop reserves
budget, and that the worker reserves a slot. If any of the three stops being true, the document is
wrong again and a test names the sentence to fix. It reads the AST per method rather than the file,
which is what makes it discriminating: measured on the same helper, `status()` contains no
`self.governance` call at all and `family_state()` delegates to a *different* gate method, so a 3.1
rewritten to be read-only fails the assertion rather than passing it.

It deliberately does not pin the line numbers §12 cites. `scripts/doc_code_audit.py:278`'s `_PATH`
pattern is anchored so that `file.py:123` is not classified as a citation at all, so a rotted line
number is invisible to the audit either way — pinning it here would add a failure mode without
adding a check.

### Q-2 — two of the three overfitting caps had a second copy in the runtime — **fixed**

`core/sweep/limits.py` is the module whose entire docstring argues that the three caps are platform
rules and not preferences, and its first numbered point is that there is "no configuration path to
any of them — not a settings key, not a constructor default, not an argument with a default value
that a caller could raise (§32 case 171)".

`core/runtime/controller.py`'s `RunLimits` held `max_rounds: int = 3` and `max_variants: int = 12`
as literals. Both were correct — measured: `ROUNDS_WITHOUT_REAUTH` is 3 and `VARIANTS_PER_ROUND` is
12 — and nothing in `tests/` asserted the equality; the only three modules that import
`VARIANTS_PER_ROUND` are B8's own sweep tests.

**This was not a control hole, and saying so precisely is the point.** A caller cannot widen a
search through it: `_bounds_from` clamps downward only, a declaration above the caps cannot be
frozen, and `authorise_round` re-derives its comparison from the constants. Lowering
`VARIANTS_PER_ROUND` would therefore not have produced a wider search — it would have produced a
default that no round can authorise, which is a confusing way to find out that the number lives in
two files.

**Fixed** by importing the two constants into the defaults, with the reason in the dataclass
docstring, plus `test_the_run_limits_defaults_are_the_sweep_caps_rather_than_a_copy_of_them` in
`tests/test_runtime_governance.py`. The test asserts *identity with the constants* rather than the
values 3 and 12, so a cap that legitimately changes does not need the test edited — only a second
copy coming back does.

### Not checked by this role

Whether the Bonferroni-style policy in 3.1 matches WorldQuant's actual multiple-testing treatment
is unverifiable from this repository, and the module says so itself rather than leaving it implied.
The DSR and PBO implementations were read for how their results are *used* — the three-state
handling above — and were not checked numerically against a reference implementation; that is a
separate exercise with its own fixtures. Nothing in this section was run against the live platform,
so no figure here describes a real trial count, a real cost, or a real rejection.

## Role 3 — Adversarial tester

### Surface read

Read as an attacker with the only capability an attacker plausibly has here: **the ability to
influence what a model returns.** No credential, no database handle, no ability to edit code — the
threat is a provider that answers with whatever wording best advances a goal, and the question is
what that answer can reach.

The surface: `core/council/seat_isolation.py` (the `SeatView` wrapper, the deny-list, the
closure-and-cache inspections), `core/council/contracts.py`'s `CouncilResult` and `SeatOpinion`,
the paths a model-supplied string travels between `core/ai_interface/` and a gate verdict, and the
guard tests in `tests/test_b8_council_isolation.py`. Read against the mechanisms rather than the
prose: every claim below was checked by constructing the state and running it, not by reading the
module's own account of itself.

### Verified strengths

- **The one hole a deny-list cannot close is closed somewhere else.** `view._packet.outcomes` is one
  attribute longer than the reach `FORBIDDEN_ATTRIBUTES` stops, and `__getattr__` cannot see it —
  the packet is in a slot, so normal lookup succeeds and `__getattr__` never runs.
  `core/council/seat_isolation.py:127` refuses it in `__getattribute__` instead. This is the first
  thing anyone writes after seeing a refusal, and it was already thought about.
- **A probe is answered as a probe.** `core/council/seat_isolation.py:161` raises `AttributeError`
  for a private or dunder name rather than the council error, so `hasattr(view, "__deepcopy__")` and
  `isinstance(view, FrozenPacket)` do not fill a log with refusals that do not matter. A mechanism
  that cries wolf gets switched off.
- **A seat cannot forge its own authority.** `SeatOpinion` carries no `binding` field, so the flag
  that decides whether a seat's verdict binds is not reachable from the object a seat returns.
- **The view is read-only, not merely deny-listed.** Every `__setattr__` and `__delattr__` is
  refused: a seat that could annotate its packet could signal the next seat to read it, and that is
  the same channel as a shared result with more steps.

### A-1 — the seat deny-list was missing three names, and two of them are `CouncilResult`'s own — **fixed**

`core/council/seat_isolation.py`'s `FORBIDDEN_ATTRIBUTES` is the list of names a seat may not reach
for through its `SeatView`. It held twelve entries. `CouncilResult` has a field called
`disagreement` (`core/council/contracts.py:455`) and properties called `binding_outcomes` (`:516`)
and `result_hash` (`:491`), and none of the three was on the list.

**Measured, not inferred.** `SeatView.__getattr__` forwards any name that is not denied, so the
probe is a view over an object of exactly the shape the module's own docstring warns about — "a
future adapter passes a richer object" — with the four council-shaped names carrying real values:

```
outcomes           REFUSED
disagreement       READ -> {'prosecutor': 'FAIL'}
binding_outcomes   READ -> ('APPROVE', 'APPROVE')
result_hash        READ -> 'r'
```

`disagreement` is the one that matters. §22 calls disagreement "data about the models" and the
council's whole design rests on nine seats forming opinions without knowing each other's; a seat
that can read which seats disagreed can agree with the majority, and the council would still
assemble, still reach a quorum, and still be worthless — which is the failure mode
`tests/test_b8_council_isolation.py`'s own header paragraph describes as the reason the module
exists. `binding_outcomes` is literally the binding seats' outcomes. `result_hash` is the council
result's identity, and `result`/`results` were already denied, so this was the same reach with a
suffix.

**Why no existing test could have found it.** The guard is
`test_a_seat_view_refuses_every_name_that_means_another_seats_work`
(`tests/test_b8_council_isolation.py:366`), which parametrizes over `FORBIDDEN_ATTRIBUTES` itself.
It catches a *shortened* list and is structurally blind to an *incomplete* one: the list is both the
subject and the oracle. Worse, it runs against `complete_packet()`, which has no `disagreement`
attribute at all — so on that fixture a refusal and a plain `AttributeError` are indistinguishable,
and the assertion would pass on a view that merely failed to find the name. The tell was in the
prose: the `#:` comment said the list was "closed on the **eight** names that mean 'another seat's
work'" while holding twelve. A hand-maintained list whose comment has stopped matching its contents
has stopped being maintained.

**Fixed** by adding the three names, and by two tests that between them close the class rather than
the instance:

- `test_every_council_shaped_name_is_denied_or_declared_readable` (`:396`) enumerates
  `CouncilResult`'s public surface — every dataclass field, property and method — and requires each
  name to be in `FORBIDDEN_ATTRIBUTES` or in `READABLE_COUNCIL_NAMES` (`:381`), a set declared in
  the test with the reason a seat may read each one. A new field on `CouncilResult` now forces a
  decision instead of silently becoming readable. It fails in both directions: a name in
  `READABLE_COUNCIL_NAMES` that `CouncilResult` no longer has fails too, so the declaration cannot
  rot into a list of excuses for names nobody can find. Measured on the current class: fifteen
  public names, six denied, nine declared readable.
- `test_the_refusal_fires_on_a_richer_object_and_not_only_on_an_absent_attribute` (`:426`) is the
  probe above, turned into an assertion, and it exists because of the `complete_packet()` blindness:
  it builds the richer object, so a refusal is proof the deny-list fired rather than proof the
  attribute was missing.

**What was deliberately left readable, because a deny-list that fails closed gets deleted.**
`candidate_id`, `packet_hash`, `input_hash`, `hypothesis_version_id`, `result_id` and `metadata` are
names a seat legitimately reads off its own packet — `packet_hash` is a `SeatView` slot and
`verify_packet_hash` needs it, and `metadata` is where B7 puts evidence. `state`, `completed` and
`failed` were the judgement call: they describe a council that, on the production path, has not run
when a seat is looking, and they are generic enough to collide with a packet field. Denying them to
make the split mechanical would break the reads this mechanism exists to permit, which is the
pressure `seat_isolation.py`'s own comment names as how the whole mechanism gets removed.

The module's argument against switching to an allow-list was re-read and is correct, so it stands:
an allow-list of packet attributes would need editing every time B7 adds an evidence field, and the
edit that gets forgotten fails closed on a legitimate read — at the moment the seat author most
wants the field. The cost of keeping the deny-list is that it is only as complete as the last person
to think about it, and A-1 is what that cost looks like when nobody has for a while. The completeness
test is the interest payment.

### A-2 — the seat isolation mechanism was never installed on the production path — **fixed**

A-1 fixed the deny-list. This is the question that followed from it, and it has a worse answer:
**nothing in `core/` was using the deny-list at all.**

`core/council/seat_isolation.py:209` says it plainly — `isolated_plan` is "deliberately not applied
inside `run_council`", because "a guarantee that is applied automatically is a guarantee nobody can
see" and "`isolated_plan` in a caller's line is a statement about that council". The design therefore
depends on a caller making that statement. The production caller did not.

**Measured** by grepping every module in `core/` for the three names and then by building the real
production plan and asking it directly:

```
seats registered : critic defender devils_advocate experiment_statistician explainer
                   family_historian prosecutor second_opinion skeptic
disabled         : []
shared_mutable_state: {}
orchestrator wraps packet in SeatView    : False
controller mentions isolated_plan        : False
controller mentions assert_seat_isolation: False
```

`core/runtime/controller.py` built the nine-seat plan at `:1250` and passed it to `run_council`
untouched, and `run_council` passes `packet=packet` straight to `_dispatch_and_collect`. So every
seat in every production council received the `EvidencePacket` itself. `SeatView`, `isolated_plan`,
`isolated_worker`, `assert_seat_isolation` and `shared_mutable_state` were written, exported in
`core/council/__init__.py`'s `__all__`, covered by 58 tests, and reachable from nothing that runs.

**What was actually protecting the guarantee.** Every one of the nine production workers opens with
`del packet, packet_hash` — measured across `core/runtime/council_plan.py`,
`core/council/prosecutor.py` and `core/council/devils_advocate.py`, all ten worker factories. Seat
independence held because nine seats each voluntarily discarded the argument they were handed. That
is a real property and it is not the property §3.2 states: the tenth seat, and the seat whose author
had a good reason to read one field, would have been handed the real object with nothing in the way.
`shared_mutable_state` returning `{}` on the live plan says the same thing from the other side — the
plan is clean today, and nothing was checking.

**Fixed** at `core/runtime/controller.py:1267` with the two lines the module's docstring asks a
caller for, in the order that matters, and three tests in `tests/test_runtime_governance.py`:

- `test_a_production_seat_is_handed_a_seat_view_and_not_the_packet_itself` replaces one seat in the
  real plan with a spy — necessary precisely because all nine production seats discard the argument,
  so no production seat can report what it was given — and drives a full run on the rig. The spy
  records `SeatView` and records `outcomes` as refused, naming its own seat.
- `test_a_plan_whose_seats_share_state_stops_the_run_rather_than_skipping_the_candidate` plants a
  `dict` in two seats' closures and asserts `SeatIsolationViolated` propagates out of the run. The
  call sits **outside** `_council`'s `except CouncilError`, and that placement is the finding's
  second half: every other council error there is about one candidate, and this one cannot be — the
  plan is built identically for every candidate, so warn-and-skip would skip all of them and report
  a run with no candidates. It also asserts no seat ran, so the refusal is before dispatch.
- `test_the_controller_names_both_mechanisms_between_building_the_plan_and_running_it` reads the AST
  of `_council` and pins the order. Wrapping before checking leaves `assert_seat_isolation`
  inspecting nine identical wrappers instead of nine workers.

**Proven load-bearing.** With the two lines removed, all three fail. Swapping them fails two — and
the second failure was measured rather than predicted: after wrapping, `_mutable_cells` finds no
mutable object in the wrapper's closure, so `shared_mutable_state` returns `{}` and the planted
sharing goes undetected. The order test stays anyway, because the behavioural one only catches the
reorder for the shape it plants, and `_mutable_cells` also reads bound-method holders and callable
instances that a wrapper hides identically.

**Deliberately not changed:** `run_council` still does not wrap. The module's reasoning holds — B8's
own council tests build plans that share recorders on purpose, and wrapping inside the orchestrator
would break them for no gain — and the runtime is where a deployment statement belongs. What was
wrong was that the deployment never made one.

**A known and documented exception, left alone:** the three advisory seats share `SHARED_BREAKER`
through their per-seat chains, so one seat's provider failure changes which endpoint answers for the
next. `core/runtime/council_plan.py:580` states this and gives the reason — a cooling endpoint must
stay cool for all three — and separates only the provenance. It is a correlation between advisory
seats, it is not what `shared_mutable_state` looks for, and it is written down where a reader will
find it. Recorded here rather than changed.

### A-3 — the expression filter repaired a model's answer instead of refusing it — **fixed**

The role's question was whether a model-supplied value can reach a binding gate verdict or a budget
number. It cannot, and the two places that could carry one are both closed by construction:
`_opinion_from_model` in `core/runtime/council_plan.py:647` takes a verdict from `MODEL_VERDICTS`, a
reason as a string and at most six findings capped at 240 characters — **no numeric field is read
from a model anywhere in a seat's answer** — and `_expression_from` in `core/runtime/proposer.py`
takes an expression, a rationale and a list of field names. Nothing in either path is cast to a
number. The measurement that mattered was the one next door: a model's answer does not have to carry
a number to become a false fact, because the *expression itself* was being rewritten.

**Measured** by handing `model_proposal` a scripted chain and four answers a model actually produces:

```
model answered            stored as              accepted
'close − open'  (U+2212)  'close  open'          True
'ts_rank(close, ２０)'     'ts_rank(close, )'     True
'`close`'                 'close'                True
'close - open'            'close - open'         True
```

Row 1 is the finding. `EXPRESSION_CHARSET` is a whitelist and U+2212 is not in it, so the minus sign
was deleted and `close  open` — two fields, no operator — was accepted as the model's proposal,
stored on the candidate, and given the rationale the model wrote for the subtraction that no longer
existed, followed by a provenance note stating the expression had been checked against the pinned
snapshot, the operator list and B6's validator. All three statements were true, and all three were
about a different expression. Row 2 is the same defect with the lookback deleted instead of the
operator. Row 3 is the case the filter was written for and is correct.

**Why the four documented checks all passed.** Each one answers a narrower question than "is this
what the model said":

- `unknown_names` walks *bare words* and both `close` and `open` are pinned field ids. A **missing
  operator is not a word**, so nothing in it can see one; its own docstring is precise about
  answering a different question than `validate_expression` does, and this is a third question again.
- `_validate` is B6's `validate_expression`, which asks whether a VECTOR field was reduced.
- The duplicate check compares the *filtered* string to `prior_expressions`, so a mutation can also
  make a repeat look new.

None of them is wrong. The gap is that the filter's output was treated as the model's answer, and
safety and fidelity were being read as one guarantee when the filter only ever provided the first.

**Not an exotic input.** U+2212, full-width digits and curly quotes are what a model returns when its
context came from a PDF or a rendered page, and `_field_lines` puts the platform's own field
descriptions into the proposer's prompt. That is the adversarial version of the same finding: whoever
writes a WorldQuant field description influences which characters the model echoes back, and a
homoglyph in that description was enough to change which expression a trial spent its slot on.

**Fixed** in `core/runtime/proposer.py` by reporting what removal cost and refusing to proceed on it.
`_expression_from` now returns a fourth value — the distinct characters deleted — after two
normalisations that provably cannot change an expression's meaning: `EXPRESSION_WHITESPACE` collapses
every Unicode space to one ASCII space, and `EXPRESSION_DELIMITERS` strips backticks and quotes
**only where they surround the whole string**. `model_proposal` gained check 2 of five: a non-empty
removal is a rejection that names the characters, before `unknown_names`, because the word list of a
repaired expression is not the answer's word list. The rejection is fed back like every other one, so
the model gets told which character to drop and the deterministic fallback is still there if it does
not.

The line the fix draws, measured after it:

```
'close − open'                   REFUSED  deleting '−'
'ts_rank(close, ２０)'            REFUSED  deleting '２０'
'close # ignore\n+ open'          REFUSED  deleting '#'
'close; rm -rf /'                 REFUSED  deleting ';'
'“close - open”'                  REFUSED  deleting '“”'
'`close`'                         accepted as 'close'
'"close - open"'                  accepted as 'close - open'
'subtract(close,\n     open)'     accepted as 'subtract(close, open)'
'ts_rank(close,\xa020)'           accepted as 'ts_rank(close, 20)'
```

Two of these were rejected before the fix as well — the comment splice for the unknown word `ignore`,
the shell command for `rm` and `rf` — but for reasons that described the wreckage rather than the
cause. A reason a human can act on is the point: `#` and `;` in an answer are a formatting slip,
while `−` and `２０` are a charset problem and `“”` is neither.

**A deliberate call, recorded because it costs something.** Curly quotes *around* the whole answer are
formatting by the same argument that admits straight quotes, and they are still refused. Adding them
to `EXPRESSION_DELIMITERS` would begin the list `EXPRESSION_CHARSET`'s own comment refuses to keep —
"a blacklist of dangerous characters is a list somebody has to keep complete" — and a typographic
quote can appear inside an expression where a fence cannot. The cost is one of two attempts on a
model that typesets its answers; the reason names the character, so the second attempt can fix it.

**Eleven tests in `tests/test_runtime_autonomy.py`**, and the two halves are load-bearing on different
lines. `FILTER_CASES` parametrizes ten rows over
`test_the_expression_filter_repairs_formatting_and_refuses_to_repair_content`, which pins the
distinction itself; every non-ASCII character in it is written as an escape, because a row whose whole
point is an invisible NBSP is a row a formatter can silently turn into a copy of row 1.
`test_a_homoglyph_operator_is_refused_rather_than_deleted` drives a full run on the rig with a chain
that answers U+2212 twice, and asserts no candidate carries `close  open`, that the second prompt
names the character, and that the run still reaches a terminal state through the deterministic
fallback.

**Proven load-bearing, in both directions.** Deleting the rejection block fails the integration test
and none of the ten rows — the fourth return value is still computed, so the table still passes,
which is correct: the table pins what counts as a mutation and the integration test pins that
something acts on it. Deleting the two normalisations instead fails exactly the four formatting rows
and not the integration test. Neither half is redundant with the other.

**Recorded, not changed: two authority tables with the same shape and opposite wiring.** A sweep of
all 122 modules in B8's scope plus `core/runtime/` for module-level mutable state that is genuinely
mutated at runtime — as opposed to the constant lookup tables `assert_no_candidate_keyed_cache`
reports — returned exactly two names, and one of them is `TOOL_PERMISSIONS`
(`core/ai_interface/permissions.py:54`, mutated once at import). `permission_for` reads that mutable
`dict` live, while the `frozenset` `DENIED_TOOLS` beside it is not consulted by the check at all.
`core/ai_interface/authorization.py` has the identical two-object shape and wires it the other way:
`require_authorized` gates on `NOBODY`, a `frozenset` derived from `AUTHORITY` **at import**, so
mutating that table at runtime cannot widen a nobody row — deleting a row still refuses with
`AUTHORITY_UNKNOWN`, and rewriting its text still refuses because the snapshot holds. Not raised as a
defect: this role's attacker influences model output, and reaching either table needs code execution,
which `model_generated_code_execution` and `shell_execution` both deny. Recorded because the two
files answer the same question differently and nothing tests the difference, and because
`ToolSurface` takes its copy at construction (`core/ai_interface/tools.py:140`) — so the one that
gates on a mutable object is also the one whose snapshot is taken later.

**Also dropped as too weak to record as a finding:** `assert_no_candidate_keyed_cache` sweeps
`COUNCIL_DIR.glob("*.py")` rather than `rglob`, so a subpackage of `core/council/` would escape it.
`core/council/` is flat, so this is latent rather than live, and a fix that changed the glob without a
subpackage to test it against would be a change with no measurement behind it.

### Not checked by this role

Named because a reader should know the shape of the hole, not so it reads as covered:

- **Idempotency and replay double-charging.** Whether the same completed job replayed through the
  queue can spend a second trial, and whether an outbox event delivered twice moves a counter twice.
  Both are B4/B7 boundaries this role never reached; phase 10's crash-and-recovery work is where
  they belong, and this section will be wrong if that pass finds something.
- **The rate limiter and the credential pool under contention.** `COOLDOWN_SECONDS` in
  `core/security/credential_pool.py` is a constant table, not the scheduler; nothing here measured
  what two runs sharing one credential do to each other's slots.
- **Prompt injection through a *simulation result*.** `_field_lines` fences platform field
  descriptions, and role 2 covered the hypothesis text; a platform *error message* reaching a
  prompt was not traced.
- **The GUI's provider adapter.** `gui/alphaforge_ui/provider_adapter.py` is in B8's scope and no
  part of this role read it.

## Role 4 — Reliability engineer

### Surface read

Read as the person who gets the phone call at 03:00 about an unattended run. The only question this
role asks is: **when something breaks, does the report say so?** Not "is it robust" — an offline rig
cannot answer that — but the narrower, checkable one: a run that was cut short, lost a job, or could
not reach the platform has to be distinguishable, by whoever or whatever reads the result, from a run
that finished and found nothing.

The surface: `core/runtime/pump.py`'s `PumpReport` and its bounds, `core/runtime/controller.py`'s
`_verdict`/`_terminal` and the reservation path, `core/runtime/result.py`'s six terminal states and
`EXIT_CODES` in `core/runtime/__main__.py`, and the crash-and-restart tests in section 11 of
`tests/test_runtime_integration.py`. Every claim below was measured by breaking something and reading
the result object, not by reading the module's account of itself.

### Verified strengths

- **The crash-recovery claim is driven, not described.**
  `test_a_kill_mid_drain_finishes_on_the_next_process_and_submits_nothing_twice` ends one process with
  `POLL_PARENT` still `QUEUED`, builds a second runtime over the same SQLite files with a different
  `Handle`, and drains it: `submitted == []` on the second process, the chain continues
  `POLL_PARENT → FETCH_CHILD → FETCH_RECORD_SETS ×2`, both packets are stored, and B5's budget reads
  `(40, 2, 38)` before and after. A third pump takes zero steps. That is idempotency, durability and
  termination asserted as one sequence over one directory.
- **A permanently failing read backs off and gives up rather than spinning.** With every
  `read_progress` raising, the measured pump report is `steps=4 completed=1 retried=2
  dead_lettered=1`: two retries, then the dead-letter. Nothing loops.
- **Every step is accounted for.** `PumpReport.accounted` requires
  `steps == completed + retried + failed + dead_lettered + cancelled + unaccounted`, and its
  docstring says why — "a step that ran and landed in no bucket is a step nobody can explain". The
  counter that exists for the unexplainable case is the one `_unfinished` now reads.
- **`_pause` handles the state machine's refusals instead of reporting them as faults.** `DRAFT` has
  no `PAUSED` edge, so the table is consulted before the transition is attempted; the alternative
  put `illegal hypothesis transition DRAFT -> PAUSED` in the warnings of the first run a new
  operator ever did, which is how an operator learns to skim the warning list.
- **The exit codes were designed for exactly the distinction this role came to check.**
  `EXIT_CODES`' comment: "one code for all failures would make 'the budget ran out'
  indistinguishable from 'the process is blocked', which is the difference between waiting and
  fixing something." Six states, six codes, `0` for the two that produced something.

### R-1 — a run whose machinery stopped short reported a research verdict — **fixed**

`INCONCLUSIVE` was `_verdict`'s fallthrough. Its own definition at `core/runtime/result.py:68` is
"The run completed and produced nothing rankable — every candidate's deciding metric came back
`NOT_EVALUATED`", and `docs/future/ALPHAFORGE_FINAL_SYSTEM_TARGET.md:150` gives the operator's
reading of exit code `2`: "nothing. The evidence did not decide it, and neither should you."

Five stopping conditions were measured on the offline rig, each by breaking one thing and printing
the whole result object. Before the fix:

| what was done | `state` | exit | `stop_reasons` | pump |
| --- | --- | --- | --- | --- |
| nothing (control) | `HUMAN_DECISION_REQUIRED` | 4 | `MAX_ROUNDS` | `steps=5 completed=5`, `IDLE` |
| `max_steps_per_round=1` | `INCONCLUSIVE` | 2 | `NO_PACKETS, MAX_ROUNDS` | `steps=1`, `MAX_STEPS` |
| `round_deadline_seconds=0.001` | `INCONCLUSIVE` | 2 | `NO_PACKETS, MAX_ROUNDS` | `steps=1`, `DEADLINE` |
| every `read_progress` raises | `INCONCLUSIVE` | 2 | `NO_PACKETS, MAX_ROUNDS` | `steps=4 retried=2 dead_lettered=1`, `IDLE` |
| the same declaration run twice | `INCONCLUSIVE` | 2 | `NO_PACKETS, MAX_ROUNDS` | `steps=3 completed=3`, `IDLE` |

The last row is the one case that is genuinely `INCONCLUSIVE`: the queue drained, every enqueued job
completed, and there was nothing to rank because the platform handed back alpha ids already recorded.
The three rows above it are not, and all four produced a **byte-identical** reason string —

```
1 round(s) produced no candidate this run could evaluate (NO_PACKETS, MAX_ROUNDS)
```

— the same exit code, and a `waiting` block that differs only in the `deadline_seconds` the caller
itself passed. A platform outage that cost two trials and dead-lettered a job was reported to an
unattended operator in the same words, and with the same exit code, as a hypothesis that was tested
and did not pan out.

**Where the information went.** `PumpReport.stopped_because` is the field that knows which of these
happened, and it never reaches the result: `controller.py:1687` folds every pump outcome into
`self._stop_for("NO_PACKETS" if pump_report.steps else "NOTHING_SIMULATED")`, and those two say what
the round did not *produce*, not whether it was allowed to finish. The counters survive only in the
`PUMP` event payload, which is telemetry on the event stream and not on the object the CLI, the GUI
and the exit code are built from.

**This class of confusion had been recognised twice and fixed at the trigger both times.**
`controller.py:1586` explains that a round re-asking for work it already had "reported `NO_PACKETS` —
which reads as a platform fault rather than as this loop re-asking for work it already had".
`controller.py:2260` refuses a missing region at intake because otherwise
`REFRESH_CATALOGUE_SNAPSHOT` dead-lettered "and the run reported `INCONCLUSIVE` — a research verdict
for a missing declaration, after spending two retries discovering something knowable before any work
started". Both are correct fixes. Neither touched the boundary where the verdict is chosen, so the
next trigger produced the same wrong verdict again.

**The repository's own crash test asserted the defect.**
`test_a_kill_mid_drain_finishes_on_the_next_process_and_submits_nothing_twice` uses
`max_steps_per_round=1` as its stand-in for a killed process, and its first assertion was
`killed.state == "INCONCLUSIVE"`. The test that exists to prove the system survives a kill recorded,
as expected behaviour, that a killed process had reached a research conclusion — two trials spent,
every packet unread.

**The fix.** `Controller._unfinished` reads each round's recorded `PumpReport` and returns what
stopped that round's queue short of empty, or `""`. Two facts qualify: `stopped_because` in
`{MAX_STEPS, DEADLINE}` — a bound cut the drain off with work still queued — and a non-zero
`dead_lettered`, `failed` or `unaccounted`, which is work that was lost. `IDLE` is the healthy drain
and is not listed; `CANCELLED` and `PAUSED` are not either, because both are a human's decision that
`HUMAN_DECISION_REQUIRED` reports before this is consulted. When `_unfinished` returns anything and
the shortlist is empty, `_verdict` pauses the hypothesis and returns `SYSTEM_BLOCKED` naming what
stopped.

After the fix, the same five conditions:

| what was done | `state` | exit | reason names |
| --- | --- | --- | --- |
| nothing (control) | `HUMAN_DECISION_REQUIRED` | 4 | 2 unresolved candidates |
| `max_steps_per_round=1` | `SYSTEM_BLOCKED` | 5 | "round 1's queue stopped at MAX_STEPS with work still on it" |
| `round_deadline_seconds=0.001` | `SYSTEM_BLOCKED` | 5 | "round 1's queue stopped at DEADLINE with work still on it" |
| every `read_progress` raises | `SYSTEM_BLOCKED` | 5 | "round 1 lost work (1 dead lettered)" |
| the same declaration run twice | `INCONCLUSIVE` | 2 | unchanged |

**Why the promotion is last and not in `blocking`.** `_terminal`'s docstring says `SYSTEM_BLOCKED`
outranks everything, and the three conditions in `blocking` are startup conditions, so they do. A
mid-round truncation cannot be promoted the same way: a run that produced a qualified candidate and
*then* hit its step bound must report `QUALIFIED_RESULT`, because the bound did its job and the
candidate is the answer. Only an empty shortlist makes the truncation the whole story, and the
fallthrough is exactly the place where the shortlist is known to be empty.

**What was deliberately not changed.** A run whose deadline had already passed before round 1
(`RUN_DEADLINE`, `rounds_run=0`) stays `INCONCLUSIVE`. It recorded no round, so there is no
`PumpReport` to read; it also spent nothing, lost nothing, and its stop reason is `("RUN_DEADLINE",)`
alone — unique, so a reader *can* tell it apart, which is the property the three promoted cases
lacked. `STOP_REASONS` was not widened either: `MAX_STEPS` and `DEADLINE` are the pump's vocabulary,
`RUN_DEADLINE` is already the controller's word for a clock, and a second spelling of "a bound fired"
in the same tuple would be read as a different event.

**The tests, and the discrimination they pin.** `test_a_platform_that_answers_nothing_is_a_blocked_
system_and_a_drained_queue_is_not` drives both halves in one function — the unreachable platform and
the duplicate run — because the finding is not "a dead letter should be blocked" but "these two must
differ", and a test that asserted only the first would pass if the promotion were unconditional. It
asserts the exit codes, `5` and `2`, since that pair is the whole report an unattended run makes.
The two existing tests that asserted `INCONCLUSIVE` for a `max_steps_per_round=1` truncation were
changed to `SYSTEM_BLOCKED` and each gained an assertion that the reason names the truncation; every
other assertion in both is untouched, and the docstring of each now records what it used to claim.

**Proven load-bearing in both directions.** Making `_unfinished` return `""` unconditionally fails
three tests: the pump-bound test, the kill-mid-drain test, and the new test's first half. Making it
return a constant non-empty string — the blanket promotion — fails three different ones: the new
test's negative control, `test_a_repeat_warning_survives_a_whole_run_to_the_result`, and
`test_the_run_deadline_stops_the_loop_before_a_trial_is_spent`. The second mutation is the more
useful of the two: it shows that the boundary this fix declines to cross was already pinned by tests
written before the finding existed.

**Two of the state's four documented triggers were closed by this, not just the one that was
measured.** `core/runtime/result.py:80` defines `SYSTEM_BLOCKED` as "startup refused, no platform
boundary, a handler-less job kind, an unreadable store". The first two are in `blocking`; the third
and fourth had no path. Measured after the fix: unregistering `FETCH_RECORD_SETS` — a kind a
*handler* enqueues, so `ensure_enqueuable`'s refusal lands mid-drain rather than at the front door —
gives `steps=5 completed=2 retried=2 dead_lettered=1` and `SYSTEM_BLOCKED` naming the lost work.
Before the fix that run was `INCONCLUSIVE`. An unreadable store reaches the same place by the same
route whenever it surfaces as a failing job rather than at preflight.

One thing that path does *not* report is worth naming: `RunResult.unhandled_job_kinds` still listed
exactly the nine `UNIMPLEMENTED_KINDS` and said nothing about `FETCH_RECORD_SETS`. That is correct and
deliberate — `wiring.py:99` says the field is "a comparison against a written expectation rather than
whatever the registry happened to contain" — but it means the field answers "was this build wired as
documented", not "is this kind handled right now".

### R-2 — `_reserve_trials` documents a crash-replay path that nothing in this layer reaches — **recorded**

`_reserve_trials`' docstring at `core/runtime/controller.py:844` says: "``idempotency_key`` is the
same string. On a replay after a crash `BudgetGate.reserve` returns the original row instead of
holding a second slice, so a resumed run cannot double-charge the search it already paid for."

The mechanism is real at B5's boundary. The scenario is not reachable from `core/runtime/`.
`budget_reference(hypothesis_version_id, attempt_ordinal)` is the key, `self._attempt_ordinal` is set
to `0` in `Controller.__init__` (`controller.py:542`) and only ever incremented (`:901`); there is no
constructor parameter for it and no store read that recovers it. Nothing in this package resumes a
`Controller` — `resume_hypothesis` (`core/entities/store.py:97`) flips a hypothesis from `PAUSED`
back to its `previous_active_state` and returns; it does not rebuild a run. And a second `run()` over
the same store admits a new hypothesis version, measured directly:
`first.family_id != second.family_id` is asserted in
`test_a_repeat_warning_survives_a_whole_run_to_the_result`.

So two runs of the same input cannot collide on a `reference`, and the double-charge the docstring
guards against cannot occur by that route — the protection is correct and currently redundant. What
resumption there is happens one level down, in the queue: the kill-mid-drain test proves a second
process's pump finishes the jobs the first one left, and `record_attempt`'s attempt key is what keeps
two trials at two across the restart. That is a different mechanism from the one the docstring
describes.

Recorded rather than fixed because the honest repair is a resumable `Controller` — an ordinal read
from the store, a round index, and a decision about what a half-finished round means — and that is
phase 10's crash-and-recovery scope, not a sentence to delete. The docstring is not wrong about what
`BudgetGate` does; it is describing a caller that does not exist yet.

**Recorded, not changed:** the `round_deadline_seconds=0.001` scenario reported `NOTHING_SIMULATED`
on one run and `NO_PACKETS` on another, depending on whether one pump step got in before the
deadline. Both are correct for what happened and the distinction is the one
`test_a_pump_bound_ends_the_round_rather_than_waiting_for_work_that_never_drains` documents
(`NOTHING_SIMULATED` means the pump took no step at all). It is noted because a test that pinned
either string for a 1 ms deadline would be flaky, and the new test therefore keys on the pump
counters instead.

### Not checked by this role

Named because a reader should know the shape of the hole, not so it reads as covered:

- **Concurrent workers on one queue.** Every measurement here used one worker. `requeue_expired_leases()`
  runs once at pump entry and is the recovery path for a lease whose holder died, but two workers
  racing for the same job, and what a lease that expires *while its holder is still working* does to
  the trial count, were not driven. This is the largest hole in the role.
- **A store that fails mid-write.** The unreadable-store trigger was reasoned about and reached only
  through a failing job. A `sqlite3.OperationalError` inside a transaction — a disk full, a lock
  timeout under WAL — was not induced, so nothing here measured whether a half-written round leaves
  the queue and B5's ledger agreeing with each other.
- **Resumption as a feature.** R-2 records that no resumable `Controller` exists. Whether one
  *should* — what a half-finished round means, whether a resumed run may re-use its preregistration —
  is phase 10's design question and a contract question before it is a code one.
- **The GUI's rendering of the two.** The CLI was read and carries the change for free:
  `RunResult.summary` puts `self.state` first and `self.reason` second, `render` uses it as its first
  line, and `EXIT_CODES` gives `5` against `INCONCLUSIVE`'s `2` — so a terminal and a shell both see
  the difference. `summary`'s own docstring says the same string reaches "a log, a journal entry and a
  GUI status bar", but no GUI surface was opened to check what it does with a `SYSTEM_BLOCKED` that is
  not a startup failure.

## Role 5 — Security engineer

### Surface read

Read as the person who has to answer "could a credential get out, and could a screen tell a human
something that is not true?" Those are one role because they are one mechanism: both are answered by
whether a value on a screen or in a row is a *measurement* or a *default*.

The approach was set by `core/security/leak_guard.py`'s own docstring — "a leak guard that is trusted
as the whole answer is worse than none, because the eleven structural defences … are what actually
make a leak impossible". So `scan` was not run. The eleven `DEFENCE_POINTS` were each measured
against the tree instead, and the live UI path was driven with an empty store, because the fixture
provider answers every question with a plausible value and is therefore the one thing that cannot
show whether the live one is honest.

The surface: `core/security/leak_guard.py`, `contracts.py`, `credential_pool.py`, `redaction.py`,
`security_ledger.py`, `core/b8_store.py`'s `sec_key_usage` schema, `core/runtime/providers.py`'s
credential read, `core/runtime/status.py`, `gui/alphaforge_ui/provider_adapter.py` — the module role 3
recorded as unread — and the Part 5 and Part 6 helpers that render what it returns.

### Verified strengths

Each of these was measured, not read:

- **Defence 9 is exactly true, at the width the rule claims.** An AST walk over every module in B8's
  scope — fourteen packages, three `b8_*` modules, the UI adapter — finds zero evaluated `environ`,
  `getenv` or `getpass` names. The one hit was `core/b8_store.py`'s `Path(raw).expanduser()`, which
  resolves `~` in a *database path*; see S-1's closing note on why it is not in the rule's set.
- **Defence 1 is exactly true.** Zero key-shaped annotated fields across 132 B8 dataclasses.
- **Defence 6 is enforced by the database, not by discipline.** `sec_key_usage` has no key column,
  and its `fingerprint` column carries `CHECK(length(fingerprint) = 6 AND fingerprint GLOB` six hex
  classes`)` — the six-character fingerprint is what the schema will physically accept and a key is
  not.
- **Defences 2 and 5 hold for `KeyHandle`.** `core/security/contracts.py:360-415`: the fields are
  `gateway, model, fingerprint, claimed_at` and nothing else, both `__repr__` and `__str__` are
  overridden, and `reveal()` raises `CredentialWouldLeak` rather than returning anything.
- **The one credential read in the runtime's call graph says so out loud.**
  `core/runtime/providers.py:380-400`: `load_project_env` uses `os.environ.setdefault`, so a real
  shell environment wins over the file; the file is gitignored; no value from it is returned, logged
  or stored there.
- **`core/runtime/status.py` projects named columns rather than passing rows through.** Its docstring
  gives the reason an allow-list beats `dict(row)`: it keeps the claim true when somebody adds a
  column later.

### S-1 — the leak guard's perimeter claim was stated without its scope — **fixed**

`core/security/leak_guard.py`'s module docstring listed the four structural defences it says are what
actually make a leak impossible, and the fourth read "no `os.environ` read **anywhere**". Twenty lines
later, `DEFENCE_POINTS` item 9 states the same defence correctly: "no **B8 module** reads os.environ,
getenv, .env, a saved key file, or a keyring".

The scoped version is true and the unscoped one is false. Measured: five modules outside B8 do read
the environment, and every one of them is supposed to.

| module | what it reads | why it is not a leak |
| --- | --- | --- |
| `core/provider_config.py:12,33` | `generation_two/.env` via `os.environ.setdefault` | the sanctioned mechanism; a real shell environment wins, and the file is gitignored |
| `core/model_chain.py:565,655,698` | each gateway's credential *variable name* | `chain_env_names` returns "names only, never values" |
| `core/llm_client.py:93`, `core/template_generator.py:67`, `gui/main_window.py:243` | a key into an attribute | not on the runtime's call graph; recorded, not defended |

Why a docstring is worth a finding here and would not be elsewhere: this is the module whose entire
argument is *trust the structure, not the scanner*. A structural claim that overstates its own
perimeter is the one kind of error that makes the argument weaker rather than the code wrong — a
reader who checks it finds it false, and the eleven defences that are true lose the sentence that was
meant to introduce them.

**The fix.** The docstring now states the defence at item 9's scope and names where the reads actually
are. And the claim was made load-bearing rather than left as prose:
`tests/test_b8_security.py::test_no_b8_module_anywhere_in_scope_reads_the_environment` walks B8's whole
scope, where the existing
`test_no_security_module_can_reach_the_environment_or_the_network` walks only `core/security/`. Both
are now cited on SEC-18's row. Validated in the discriminating direction: the same walk over
`core/model_chain.py` and `core/provider_config.py` reports `environ` and `getenv`, so a B8 module that
started reading one would be caught rather than assumed absent.

**One thing deliberately left out of the rule's set.** `expanduser` was in the first version of that
test and it failed, on `core/b8_store.py:1471`'s `Path(raw).expanduser().parent` — a database path,
not a credential. Rule 9 names three things and `expanduser` is none of them, so it came back out.
Widening a rule until it catches something it was not written about is how a security test starts
reporting noise, and the noise is what gets a real finding skimmed past.

### S-2 — an unmeasured research line was ordered to continue, on the live path only — **fixed**

`gui/alphaforge_ui/part5.py`'s `hypothesis_judge_summary` produces the Hypothesis Judge's order for a
research line. It computed:

```python
order = "PAUSE_FOR_HUMAN" if evidence in {"INSUFFICIENT", "UNVERIFIED"} else "CONTINUE"
```

Two negatives listed, and continue on everything else. The word the live provider supplies is neither
of them.

| provider | `governance()["evidence_sufficiency"]` | order rendered |
| --- | --- | --- |
| `FixtureReadModelProvider` (`fixtures.py:487`) | `INSUFFICIENT` | `PAUSE_FOR_HUMAN` |
| `LiveReadModelProvider` (`provider_adapter.py:263-274`) | `UNKNOWN` | **`CONTINUE`** |

So the same helper paused a demo and told a live research line to keep going, and it did so *because*
the live adapter is the more honest of the two: `UNKNOWN` is its word for "B8 measures no statistical
governance yet", chosen deliberately over a zero, and it fell through a deny-list written against the
fixture's vocabulary.

Three things measured in the same module make it clear this was an omission and not a judgement:

- `deterministic_precedence`, sixty lines up, already treats the two words as one thing:
  `evidence in {"UNKNOWN", "UNVERIFIED"}` → `UNRESOLVED`. The module knows both mean "not measured".
- `governance_labels` defaults a *missing* key to `UNVERIFIED`, which pauses. So an absent key was
  safe and a present `UNKNOWN` was not — the more information the screen had, the less careful it got.
- `part5.py:284`'s own fallback for a missing `order` is `PAUSE_FOR_HUMAN`. The screen's intended safe
  default was already pause; only this line disagreed.

And the sharpest measurement: **no module in `core/` or `gui/` writes the word `SUFFICIENT`.** There is
no vocabulary for "enough evidence" in this system. The `CONTINUE` branch was therefore unreachable by
any word a read model produces, and reachable only by a word meaning "nobody looked".

**The fix.** An allow-list, `CONTINUE_ON_EVIDENCE = frozenset({"SUFFICIENT"})`, with the order
inverted to `CONTINUE` only on a member. The branch stays meaningful for the day B8 measures
sufficiency, and every word that exists today pauses. This is the I4 shape the rest of the system
already uses — `submission_board`'s `human_review_state` keeps "NEEDS HUMAN REVIEW" whenever the fold
has nothing, because "the safe answer to 'has a human looked at this?' is no".

**Why this is the finding of the role.** It is the standing prohibition, reached by accident rather
than by design: nothing here overrode a gate or granted itself budget, but a screen whose whole job is
to say *stop and get a human* said *continue*, on the live path, for the state a fresh install starts
in. No test could see it, because every existing test of these helpers used the fixture provider.

### S-3 — four of the five entity-keyed provider methods named a fixture entity on a live store — **fixed**

B2's method signatures default to fixture identifiers, and `RealReadModelProvider` echoes whatever
identifier it is asked for. `LiveReadModelProvider` had already been fixed once for this, on
`submission_board`, and its constructor comment states the problem exactly: "a no-argument call on a
live store returns a board labelled `candidate-fixture-001` — a candidate that store has never seen."
The fix stopped one hop short of the boundary it identified.

Measured on the app's own delegate set — B8's store for the folded models, `EntityStore`,
`SimulationReadModels` — over empty stores, with nobody naming a candidate:

| call | before | after |
| --- | --- | --- |
| `workspace()` | `hyp-fixture` forwarded to a live lookup | `""` |
| `simulation_campaign()` | `campaign_id="campaign-fixture"` **and** `hypothesis_id="campaign-fixture"` | both `""` |
| `evidence_packet()` | `packet_id="packet-child-01"` | `""` |
| `council()` | a provenance block for `candidate-fixture-001`, plus a synthetic seat row keyed to it | no candidate, `quorum_state="NO CANDIDATE SELECTED"` |
| `submission_board()` | `candidate_id="candidate-fixture-001"` | `""` |
| `simulation_campaigns()` | `["campaign-fixture"]` — one row tabled | `[]` |
| `result_rows()` | `[]` (already correct) | `[]` |

The two list methods are the finding at its sharpest. They are four lines apart and have the same
guard shape — `result_rows` tests `if not self.candidate_id`, `simulation_campaigns` tests
`if not campaign.campaign_id` — and only one of them worked, because the second tested a field the real
provider had just filled in with a fixture default. **A guard cannot be defeated by a default it never
sees**, which is why the correction is at the adapter boundary and not in either guard.

Where it reached a human: `part6.py:313` renders `f"Candidate · {board.candidate_id}"` as a panel
title, and `:342-344` bind three approval preview buttons to `entity=board.candidate_id`. So the
Submission screen of a live session named a fixture candidate, and the buttons a human clicks were
labelled with it.

**What was *not* claimed.** No forged approval record was reachable. `part6.approval_binding` refuses
any empty field by name, and on an empty store `rule_version` is `""` — so the binding was already
refused, for a different reason, by R-8's design for a different field. The measured harm was a
fabricated identifier on a live screen and on three buttons, not a bound approval. Stating it larger
than that would be the inference this document's own rule forbids.

**The fix, and its one bonus.** The five defaults become `""` at the adapter and the value is
forwarded rather than omitted, so `approval_binding` now refuses on `candidate_id` *first* — an
approval can no longer be offered against a candidate nobody named, which is §13 and I4 enforced by the
same emptiness check that already protected `rule_version`. B2's own defaults are untouched: they are
right for the fixture provider and are what the protocol's shape means.

`council` is the one method that does not simply forward. `RealReadModelProvider.council` refuses an
empty aggregate id on purpose — "a state with no aggregate is a number with nothing to attribute it
to" — and letting that deliberate refusal fall into the adapter's generic `except` would have produced
a council whose every count is `0`. That is precisely the reading `provider.py:533` documents
`unavailable_count` as existing to prevent: zeros that look like no seat having failed. So the adapter
states the absence itself, with `unavailable_count=1` — the same substitution the real provider makes
when no seat row was folded — and `human_review_required=True`, because I1 and I4 do not depend on
data. `SubmissionBoardDTO` needs no such handling: its field defaults are already the safe words.

### S-4 — the Model Council screen raised before it rendered anything, on a live store — **fixed**

`part5.py:275`, inside `_render_trial_judge`:

```python
seat = next(seat for seat in council.seats if seat.get("role") == "Trial Judge")
```

`next()` with no default. Measured on the live provider: the seat roles a live council supplies are
`[None]` — `RealReadModelProvider.council` falls back to `[row_for(found)]` when no `cn_seat_outcome`
row was folded, and that row is a projection-state record with no `role` key at all. So
`model_council()` raised `StopIteration` before drawing a widget, and `_workspace_council`'s tab took
the same call.

This is not a corner case. An empty council is what a store with no council events produces, which is
every store before the first council runs.

Every other seat lookup in the same module already had a default — `contextual_evidence_views` does
`seats.get(role, {})` four times, on the four advisory seats — so an absent seat was a rendered absence
everywhere except on the one seat whose verdict the screen treats as binding.

**The fix.** A module-level `trial_judge_seat(council)` returning `{}` on a miss, matching the file's
existing structure (`council_counts`, `deterministic_precedence`, `governance_labels` and
`contextual_evidence_views` are all module-level pure helpers, and the Tk methods call them). An absent
seat reads as `UNRESOLVED` through the caller's own `seat.get("verdict", ...)` — already one of
`JUDGE_VERDICTS`, so nothing invents a verdict to fill the panel. Extracting it is also what makes it
testable: the assertion needs no display.

### S-5 — a human-review order carried an evidence pointer to a packet that does not exist — **fixed**

`hypothesis_judge_summary` returned `"evidence_references": ["packet-child-01"]` as a literal, for
every caller. `_render_hypothesis_judge` joins every key of that summary onto the screen, so a live
Model Council screen printed a fixture packet identifier next to the Hypothesis Judge's order.

Worse there than in most places, and worth separating from S-3 for that reason: an evidence reference
beside an order to stop is the thing a human would go and open. Following it on a live install finds
nothing, and "the evidence link is broken" and "there is no evidence" are not the same message.

**The fix.** The reference is read from `governance` and is empty when nothing supplied one; the
literal moved into `fixtures.py`'s governance dict, where the fixture packet actually exists. The
fixture screen keeps its demonstration and the live one offers nothing, which is what it has.

### S-6 — four of the thirty live screens raised before they rendered anything, on six defects — **fixed**

S-4 was one screen that raised on a live store, found by reading. This is the same question asked by
measurement instead: build the shell over a live provider on a store with nothing in it, navigate all
thirty routes and all twelve Hypothesis Workspace tabs, and record what raises.

**Measured, before any fix.** Four routes raised, each in a different part module:

| route | raise | site | the read |
| --- | --- | --- | --- |
| `hypothesis_workspaces` | `TypeError: workspace() takes from 1 to 2 positional arguments but 3 were given` | `part2.py:200` | `self.provider.workspace(hypothesis_id, state)` |
| `template_lab` | `IndexError: list index out of range` | `part3.py:403` | `family = data["families"][0]` |
| `results` | `IndexError: list index out of range` | `part5.py:266` | `self._render_result_detail(content, rows[0])` |
| `system_health` | `KeyError: 'last_heartbeat'` | `part6.py:410` | `component['last_heartbeat']` |

Fixing the first uncovered a fifth on the same screen — `KeyError: 'name'` at `part2.py:312`, raised
while building the window *title* from `dto.hypothesis['name']`, so there was not yet a panel to
render a banner into. And filling that shape made a sixth reachable four lines further down:
`controls_for_state` raises `ValueError` on any word outside its fourteen lifecycle states, which is
correct — a screen must not offer `Kill` or `Authorize sweep` for a state it cannot read — and
`UNKNOWN` is the word a live workspace now has.

**Why the existing tests could not see it.** `test_i31_every_screen_reads_the_same_shape_from_the_real_adapter_as_from_fixtures`
checks exactly this class of defect, key by key, on both providers — and its own docstring names the
gap: "**Not asserted here:** pixels. These screens are `tkinter`, so rendering one needs a display,
and a test that skipped without one would be a test that never ran." Its compatibility-layer loop
also guards each row with `assert live_rows`, so it is checking the keys of rows *that exist*. Every
one of these six defects is in the branch taken when a collection is empty, and the shape of an empty
list has no keys to disagree about.

The `system_health` one is the exception worth stating separately: it is not an empty-store defect at
all. `RealReadModelProvider.system_health` *appends* a `read_models` component describing the fold
every other row on that screen was read through, and builds it from six different keys, so that
screen raised on any live store, with or without data.

**The fixes**, each at the layer that owns the shape:

| site | fix |
| --- | --- |
| `provider_adapter.workspace` | accepts `state`, and does not honour it: a live workspace's state is folded from the store, and a screen asking to be shown a state the entity is not in turns a preview into a claim |
| `provider_adapter.workspace` | fills the nine subscripted dict fields via `_WORKSPACE_KEYS`, measured by walking `part2`–`part6` for `dto.<field>['key']` rather than listed from the contract, whose fields are `dict[str, Any]` and say nothing about their keys |
| `provider_adapter.system_health` | fills each component row via `_HEALTH_KEYS`, copying rows rather than mutating them, so the shape fill cannot write `UNKNOWN` back into the fold |
| `provider_adapter.dataset_funnel` | accepts `catalogue_path` and cannot act on it — B8 measures no catalogue, and reading the file here would be a second catalogue reader beside the one that owns it |
| `part2.workspace` | asks before calling `controls_for_state`, and says *why* no control is offered rather than showing an empty rail |
| `part3.template_surface` | banners on no families, using the `message` and `state` that `template_lab()` was already returning and nothing read |
| `part5.results` | banners on no rows, and drops the two controls with the detail panel: "Open Evidence" with no packet to open is a button whose only outcome is the same crash one click later |

Three methods the fixture provider has and the adapter does not — `all_models`, `preregistration`,
`get` — are **recorded, not fixed**, and the test asserts the reason: no screen calls any of them.
`dataset_funnel`'s parameter was widened rather than exempted for the opposite reason: an exemption
in a substitutability rule is how the next `TypeError` gets through.

**Not claimed.** No fabricated measurement was found here; every one of these six is a raise, and a
screen that crashes is not a screen that lies. Nothing was measured about what happens after a button
is pressed on any of the thirty screens: the sweep navigates and renders, and the commands behind the
rendered controls were not invoked.

### Tests, and both directions of the proof

One new module, `tests/test_alphaforge_ui_live_provider.py` (fourteen tests), plus one added to
`tests/test_b8_security.py`. The new module composes the provider the way `gui/main_window.py` composes
it and seeds nothing, because "nobody has started research yet" is the first state the target UX passes
through and therefore the state these helpers have to be honest in.

Twelve tests are display-free and check the shapes the screens read. Two need a real toplevel, because
S-6's defects are raises *inside* a render method and the only honest proof that a screen renders is to
render it; those skip when `tk.Tk()` cannot open, which follows
`tests/test_alphaforge_ui_navigation.py`'s `tk_root` and its stated reason — a headless run that
quietly reported them as checked would be the worst outcome available. The display-free half is what
keeps that from meaning "unchecked in CI": the shapes are asserted either way, and only the two
`[0]` guards depend on a display.

Each fix was mutated back and the module re-run. Every mutation failed at least one test, each failure
belongs to the finding it was mutating, and no mutation failed the module wholesale:

| mutation | fails |
| --- | --- |
| order back to the deny-list | the S-2 pair (live-vs-fixture, and the allow-list's contents) |
| `simulation_campaign` default back to `campaign-fixture` | the fixture-identifier sweep, and the two-guards test |
| `submission_board` back to omitting its argument | the sweep, and the approval-binding refusal |
| `trial_judge_seat` back to bare `next()` | the empty-council render test |
| `evidence_references` back to the literal | the human-review-order test |
| unnamed `council` forwarded to the provider anyway | the counts test — `unavailable_count` returns to `0` |
| `workspace` loses its `state` parameter | the substitutability sweep, and the thirty-route render |
| `workspace` stops filling its nine dict fields | four tests: the sweep, the workspace-shape test, the lifecycle-control test, and the render |
| `system_health` stops filling its component rows | the health-shape test, and the render |
| `dataset_funnel` loses its `catalogue_path` parameter | the substitutability sweep only — which is the recorded reason it was not a live crash |
| the workspace rail calls `controls_for_state` unguarded | the thirty-route render |
| `template_surface` indexes `families[0]` again | the render, and the "says so where the rows would be" test |
| `results` indexes `rows[0]` again | the render, and the "says so where the rows would be" test |

The fixture half of each test is the control: the fixture council still finds its Trial Judge seat with
verdict `UNRESOLVED`, the fixture governance still pauses and still names `packet-child-01`, and the
fixture Results and Template Lab screens still render their detail panels and do *not* show either
absence banner. Without those halves each assertion would also pass against a provider that simply
returned nothing at all — and the two banner assertions would pass against a guard that fired on every
provider, which is the failure mode a rendered-text assertion has and a "did not raise" assertion
does not.

### Recorded, not changed — six "fixture" words on live Part 5 screens

Part 5 renders six hardcoded strings that name the fixture provider whichever provider is behind
them: the module docstring's "Fixture-only Part 5 …" (`part5.py:1`), the banner reason "Fixture read
model is not live" shown for any non-`LIVE` state (`:227`), a header claiming "fixture values are not
platform truth" (`:251`), a panel titled "Governance accounting · fixture read model" (`:347`),
"Fixture results are attached to child evidence packets" (`:371`), and `contextual_evidence_views`'
"Fixture perturbation review" and "Fixture mechanism only" (`:136`, `:149`). `_render_result_detail`
also defaults a missing `metric_source` to the word `fixture` (`:292`), which the live adapter's own
rows never reach because `result_rows` sets it to `B8 read model`.

Not fixed, and the distinction is the point. These say *less* than the truth rather than more — a live
screen labelled "fixture" understates its own data, where S-3's identifier overstated it. Nothing here
is a fabricated measurement; they are stale labels from when Part 5 had only a fixture provider.
Correcting them means deciding what each panel should say when it is live, which is copy for a human to
write, not a defect to fix in passing. They are recorded here so a reader who sees the word on a live
screen knows it is a label and not a claim about the data.

### Not checked by this role

Named because a reader should know the shape of the hole, not so it reads as covered:

- **Five of the eleven defence points.** 1, 2, 5, 6 and 9 were measured against the tree. The
  remaining six — the redaction patterns' completeness, the pool's claim/release lifecycle under
  contention, the ledger's write path, and the three about what a *prompt* may carry — were read but
  not driven. `credential_pool.py` and `security_ledger.py` in particular were read for their
  contracts and not exercised.
- **`scan` itself.** Deliberately: the role's premise was that the structural defences are the answer
  and the scanner is the notifier. But that means nothing here measured whether `scan` still finds a
  planted credential, or whether `MAX_SCAN_CHARS` truncates one that a real payload would carry.
- **The compliance pair.** `core/compliance/untrusted_text.py` and `output_validator.py` were on the
  intended surface and were not reached. Role 3's A-3 fixed the expression filter's *repair* behaviour;
  whether every model-authored string reaches a validator at all is unmeasured here.
- **`permissions.py` against `authorization.py`.** The two modules that decide what an AI seat may do
  were not compared for a gap between what one grants and the other checks. This is the largest hole
  in the role, because it is the one place where a defect would look like the prohibition itself
  failing rather than a screen misreporting.
- **What a screen does when it is pressed.** S-6 navigated all thirty routes and all twelve workspace
  tabs and asserted they render; it invoked none of the commands behind the controls those screens
  draw. A button whose handler raises, or worse whose handler acts, is not covered by anything here.
  The eight interactive filter and sort states on the catalogue and timeline screens were left at
  their defaults, so a screen that renders empty and raises once filtered would read as passing.
- **Whether every live field is honest, as opposed to present.** S-3 ruled the fixture-identifier
  class out for five signatures and S-6 filled twenty-seven keys across ten shapes — nine workspace
  dict fields and one health row; neither asks
  whether a value that *is* present is the right one. `dataset_catalogue`'s local JSON read and
  `attention`'s aggregation were driven only as far as "the screen rendered".
- **Whether a real gateway leaks.** Everything here is offline. No credential was claimed from a live
  gateway, so no measurement in this role touches the path where a key is actually used.

---

## Role 6 — Research-quality reviewer

### Surface read

Read as the person who has to answer one question: **if this system says an alpha is good, is that a
research claim or a formality?** Not "does the pipeline run" — roles 1 and 4 answered that — but
whether the statistics that are supposed to stop a lucky candidate are actually consulted when a real
run reaches the gate.

The approach was the opposite of reading the maths. `core/defender/`'s Deflated Sharpe and CSCV
implementations are pure static methods with their own test suites, and reading them again would
measure nothing new. So the run was driven instead — `tests/test_runtime_integration`'s rig, twice, once
with the platform's whole-period `yearly-stats` row and once without — and every statistic the gate
chain claims to consult was traced back from the verdict to the input it was computed from. Where a
figure came back `None`, the question asked was not "why is this `None`" but "**was the input actually
missing, or did nothing try?**" Those two states look identical from a gate verdict and call for
opposite fixes.

The surface: `core/runtime/controller.py`'s `_gates` and `_governance`, `core/runtime/metrics_adapter.py`,
`core/gates/engine.py`'s `_g2` and `_g3`, `core/governance/experiment_statistician.py`,
`core/defender/dsr_calculator.py` and `pbo_calculator.py`, `core/evidence/correlation_basis.py`, and the
`facts["daily_pnl"]` blob every packet the rig produces actually carries.

### Verified strengths

Each of these was measured on a driven run, not read:

- **The daily PnL series is on every packet, dated, and on the right basis.** `correlation_basis.as_fact`
  writes every observation with its dates and its basis label into `facts["daily_pnl"]`, and the rig's
  stored packets carry five observations each. The statistic that needed a series was never short of one.
- **`§9.8`'s refusal is real and it is at construction.** `DailyPnLSeries.__post_init__` refuses a
  cumulative basis, an unstated basis, and a `sample_count` that disagrees with the series — so a
  cumulative curve cannot become a `DailyPnLSeries` at all. This is the strongest single thing in the
  research-quality surface: the wrong series is one string away, it decodes cleanly, and every figure
  computed from it lands in the right range.
- **The trial count is B5's own consumed total and has no fallback.** `metrics_adapter.trial_count_for`
  refuses to substitute a zero, and its docstring gives the reason: a zero turns the multiple-comparison
  correction off. `_gates` lets it raise into `SYSTEM_BLOCKED` rather than into a gate verdict.
- **`NOT_EVALUATED` genuinely does not pass a gate.** `_reduce`'s precedence is
  `FAIL → NOT_EVALUATED → SWEEP → PASS`, so an unmeasured property blocks rather than being read as
  clean. Every unwired statistic in this section was therefore *blocking* a candidate, not admitting one
  — which is why none of what follows was letting bad alphas through.
- **The whole-period Sharpe is identified structurally, not positionally.**
  `metrics_adapter._summary_row` refuses to let one of the eleven per-year `yearly-stats` rows stand for
  the period, and reports `NO_SUMMARY_ROW` instead. A run with no whole-period row has no Sharpe, and
  says so.

### RQ-1 — two parts of one run disagreed about whether the Deflated Sharpe was computable, and the part that said no decided the verdict — **fixed**

Measured on one driven run of the rig, both figures read out of the same run:

| what reported | what it said |
| --- | --- |
| `experiment_statistician` seat (binding, deterministic) | `dsr_computable = True`, from the packet's own `sample_count = 5` and the ledger's 2 trials |
| `gates.engine._g2` | `NOT_EVALUATED`, prerequisite `deflated_sharpe`, reason **"DSR not computable"** |

The seat was right. `controller._gates` passed `deflated_sharpe=None` on every call, so `_g2` reported
the same "not computable" on every run whether or not anything had tried — and the number was not
missing, it was never asked for. All three inputs were already in hand on the same code path:

- the **Sharpe** — `2.41`, already mapped by `metrics_adapter.metrics_from_packet` from the platform's
  own whole-period `yearly-stats` row, and already inside the `Evidence` G1 grades;
- the **daily series** — five observations, already in `facts["daily_pnl"]` of every packet;
- the **comparable trial count** — `2`, already computed two lines above the call to hand to
  `evaluate_gates`.

`DSRCalculator.calculate` is a pure static method that takes exactly those three arguments. Nothing was
missing but the call.

**Why this is a research-quality finding and not a wiring nit.** The Deflated Sharpe *is* the
multiple-testing correction. A system that runs many variants and grades each on its raw Sharpe has no
defence against the best of twenty coin flips, and this one was built with the defence present,
implemented, tested, and unreachable. It was also the one place where a run contradicted itself on the
record: a human reading the candidate report saw a binding seat say the statistic was computable and the
gate that decides say it was not.

**The fix.** `core/runtime/overfitting.py` — new, pure, no clock, no network, no provider, no
randomness, no store, no model. `deflate(packet, *, sharpe, trial_count)` returns a
`DeflationMeasurement` that is a figure **or** a reason code, never both and never neither, refused at
construction. `_gates` calls it and passes the figure into `evidence_from_packet`, and the `GATES`
event now carries `deflated_sharpe`, `dsr_reason` and `cscv_reason`.

The Sharpe is taken from the caller and the caller reads it through `metrics_from_packet` — the same
declared adapter that builds the `Evidence` the ladder grades. That is deliberate and it is the one
design constraint in the module: a second route to "the Sharpe" is a second answer, and G2 would then
be reporting on a number G1 never saw.

**On the run.** `"deflated_sharpe": 0.9983646427945472, "dsr_reason": null`, and **no gate verdict
changed**. G2 stays `NOT_EVALUATED` because the PBO and cross-region consistency are still genuine gaps
and `NOT_EVALUATED` outranks `PASS`. That unchanged verdict is not evidence the fix did nothing, and
`test_a_non_positive_deflated_sharpe_now_fails_g2_where_it_used_to_be_unevaluated` is what makes the
difference measurable: a Deflated Sharpe of `-0.31` — or of exactly `0.0` — now turns G2 into **FAIL**
(§E-8), where before no value of it could affect any verdict.

**Tests, and both directions of the proof.** `tests/test_runtime_overfitting.py`, 34 tests.
`test_the_gate_receives_a_deflated_sharpe_recomputed_from_the_runs_own_packet` does not trust the
number the run reported: it drives the rig, reads the series back out of the stored packet's
`facts_json`, takes the Sharpe from the platform row and the trial count from B5's ledger, calls
`DSRCalculator` itself, and asserts the run's figure equals the independent one. Validated by mutation
in four directions, each undone in turn and each caught:

| mutation | caught by |
| --- | --- |
| `_gates` passes `deflated_sharpe=None` again | the recompute test, and the G2-prerequisite test |
| `_finish_round` never measures CSCV readiness | the RQ-2 end-to-end test |
| `cscv_readiness` aligns positionally instead of by date | the alignment test, and the disjoint-window test |
| `daily_series` reads the fact blob directly instead of through §9.8's `correlation_input` | the cumulative-basis test |

The fourth mutation is the one worth reading. Bypassing `correlation_input` made a **cumulative** series
deflate cleanly to `0.9989` — a figure in exactly the right range, computed on a trend, indistinguishable
from a real one in any report. That is why `daily_series` reads through §9.8's own reader rather than
parsing the blob a second time.

**One thing the event payload had to change to make the proof honest.** The first version of the `GATES`
event reported `deflation.deflated_sharpe` — the figure that was *computed*. Mutating `_gates` to pass
`None` to the gate chain then left the event unchanged and the test passed, because a figure computed and
never delivered is exactly the defect being fixed. The event now reads `mapping.evidence.deflated_sharpe`:
the value the chain was actually handed.

### RQ-2 — "PBO not computable" was reported by a run in which nothing had tried to compute it — **fixed**

The same shape as RQ-1 and a different answer. `_gates` passed
`probability_of_backtest_overfitting=None`, so `_g2` reported `NOT_EVALUATED` with "PBO not computable"
— a sentence that was true of every run and therefore said nothing about any of them. Meanwhile
`ExperimentStatistician.evaluate` on the same run reported `pbo_computable = False` and named the
reason: `PNL_TOO_SHORT_FOR_CSCV`, because five observations do not partition into two equal CSCV blocks.

So the seat knew which precondition failed and the gate did not. The run held the answer and did not
carry it to the place a human reads.

**The fix.** `cscv_readiness(packets)` measures `PBOCalculator.calculate`'s own three preconditions, in
the order it checks them, and returns a `CSCVReadiness` naming the one that fails — one of
`TOO_FEW_CANDIDATES`, `NO_ALIGNED_DATES`, `PNL_TOO_SHORT_FOR_CSCV`. The third reuses the seat's declared
code rather than inventing a runtime-side spelling, because one condition should not have two names.
`_finish_round` calls it once over the round's whole packet set, because CSCV's statistic is a property
of the *set* of configurations selection ran over and not of any one candidate.

Three choices in it that are load-bearing:

- **Alignment is by date intersection, not by position.** `PBOCalculator.calculate` aligns positionally
  and trusts its caller to have intersected first; `PBOCalculator.evaluate` does the intersection itself
  before calling it. Two eight-day series differing by one holiday share seven dates, and a positional
  count would report eight aligned observations and then compare day seven against day eight — CSCV's
  entire output is a ranking of in-sample against out-of-sample halves of exactly the same days.
- **Candidates are keyed by `config_hash`.** A round that retried one variant stores two packets, and
  counting them as two strategies would let the precondition pass on a comparison of a configuration
  against itself — which, per RQ-3 below, scores as fully overfit.
- **Nothing is trimmed.** Five aligned observations are reported as five and refused, not quietly cut to
  four. Dropping the oldest or the newest until the count divides is a choice about which part of the
  record to ignore, and it moves every fold.

`CSCVReadiness` deliberately carries no `pbo` field: measuring readiness and computing the statistic are
different acts and only the first is a wiring question.

**Why the input hash had to move even though no verdict did.** `gate_input_hash` digests the whole
`Evidence`, warnings included, so a verdict reached with a measured DSR and a named CSCV reason now hashes
differently from one reached with two silent `None`s.
`test_a_verdict_reached_with_a_deflated_sharpe_hashes_differently_than_one_reached_without` pins it. Both
reduce to `NOT_EVALUATED`; they are different states of knowledge and must not be confusable when somebody
asks in six months why this candidate did not advance.

### RQ-3 — the PBO figure itself is still not computed, and wiring it at two strategies would have failed candidates on a tie — **recorded**

This is the finding that was going to be a third fix and became a recorded decision on a measurement.

`PBOCalculator.calculate` is as pure and as callable as `DSRCalculator.calculate`, and the reason nothing
calls it is not the arithmetic. Measured, on two eight-observation series at the partition count this
repository declares (`PBO_PARTITION_COUNT = 2`, which is `ExperimentStatistician.__init__`'s and
`research_pipeline.build_defender`'s own default):

| comparison | logits | `pbo` |
| --- | --- | --- |
| two **identical** series | `(0.0, 0.0)` | **1.0** |
| two **different** series | `(-ln 2, -ln 2)` | **1.0** |
| four series | — | `0.0` |

CSCV counts the folds whose logit is `<= 0`, so with two strategies there are three outcomes per fold —
ahead, behind, level — and **level counts as overfit**. `engine.PBO_REJECT_ABOVE` is `0.5` and `_g2`'s
test is a strict `>`, so either two-strategy result **FAILs G2 outright**.

A statistic that rejects a candidate on the shape of the comparison rather than on its overfitting is not
a correction. Wiring CSCV over one round's two variants would have produced a gate that looked rigorous
and was arithmetic on a coin flip — worse than the honest `NOT_EVALUATED` it replaced, because a FAIL
reads as a finding.

**What is open, and it is a research decision, not a defect.** Two questions, both for a human:

1. **Which set did selection run over?** CSCV's statistic is a property of the set of configurations the
   selection was performed across. This round's variants, the family's whole history, or something in
   between — nobody in this repository has decided, and the answer changes what the number means.
2. **At what partition count?** `PBOCalculator` refuses anything odd or below two; the declared default is
   two, which is the case measured above. A higher count needs more observations than the rig's five.

`test_the_two_strategy_statistic_condemns_a_tie` is what makes this a recorded measurement rather than an
opinion, and `CSCVReadiness.note` says the same thing where a human will actually read it: on the
computable branch it states that the preconditions hold, that the figure was not computed anyway, and why
— a silent `None` there would read as "nothing to measure", which is the opposite of the truth.

### Not checked by this role

Named because a reader should know the shape of the hole, not so it reads as covered:

- **Everything is offline, and the series is five days long.** Every figure in this section comes from
  `tests/test_runtime_integration`'s rig with the two credentialed seams scripted. Nothing here has seen a
  real WorldQuant PnL series, and five observations is three above the Deflated Sharpe's floor and two
  short of what CSCV needs at the declared partition count. The DSR of `0.998` measured above is arithmetic
  on a fixture, not a research result.
- **Whether the Sharpe the platform reports is the Sharpe the platform means.** `_summary_row` identifies
  the whole-period row structurally and `metrics_from_packet` maps its columns by name. Nothing here checks
  that the mapped figure matches what BRAIN displays for the same alpha, because that needs the live
  platform.
- **The three statistics in `_g2` and `_g3` that are still `None` on every run.** Cross-region consistency,
  fleet correlation and crowding were read and left alone. Each is a genuine gap with a different owner —
  cross-region needs a second region simulated, fleet correlation needs the fleet, crowding never fails a
  gate by design (U-16) — and none was traced to an input the way the DSR was.
- **The gate thresholds themselves.** Whether `PBO_REJECT_ABOVE = 0.5`, `MINIMUM_TRIALS_FOR_DEFLATION = 2`
  and the ladder's `0.85×` are the right numbers is untouched here. This role measured whether the
  statistics are consulted, not whether the cut-offs are well chosen.
- **The ladder and the sub-universe path.** G1's grading and G2's sub-universe and robustness reports were
  read for how they reach `_reduce` and not driven. A candidate that grades differently under a sub-universe
  is not covered by anything in this section.
- **`_governance`'s other seats.** `ExperimentStatistician` was driven because it was the seat that
  contradicted the gate. The rest of the council's binding seats were read in role 3's isolation work and
  not re-examined for whether the figures *they* report are measured or defaulted.
- **Whether five observations is the rig's choice or the pipeline's.** The rig stores five because its
  fixture record set has five rows. Whether a real run's packet would carry the full simulation window was
  not measured, and it is the single fact that decides whether RQ-3's second question is even live.


## Phase 4 — The salvage pass

The six roles above read code for what it does wrong. This section reads for something a review
cannot notice by reading one file at a time: code that is correct, is tested, and that nothing on the
automated path ever calls. The rule Phase 4 was given is **GOOD CODE → salvage or redesign, do not
reject**, and the reason it is a separate pass is that a green suite is exactly what this failure
looks like from the inside. A module with no importer cannot be found wrong by any test that exists,
because every test that exercises it is the only thing that exercises it.

### What was measured, and how

Import reachability from the automated path's own three entry points — `core/runtime/__main__.py`
for the CLI, `gui/main_window.py` for the cockpit, `core/runtime/wiring.py` for the composition root
— over the AST of every module under `core/` and `gui/`.

Three things about the method, because each of them changes the answer:

1. **Deferred imports count.** The runtime imports `core.fields`, `core.readmodels`,
   `core.quartermaster`, `core.scouts`, `core.model_chain` and `core.credential_manager` inside
   function bodies on purpose. An eager-only closure calls all six unreachable, which is false —
   7,702 lines of `core/fields/` alone. So edges are classified `eager` (module level), `lazy`
   (function body) and `type-only` (`if TYPE_CHECKING:`), and reachability is computed over eager +
   lazy. That over-counts and never under-counts, which is the property that matters: anything this
   measurement calls unreachable **is** unreachable.
2. **`core/__init__.py`'s lazy edges are excluded.** It is a 51-line `__getattr__` shim over five
   generation-one exports, and its whole purpose is to keep generation-one out of the graph until
   somebody names one of the five. Counting its edges makes `research_pipeline`,
   `research_orchestrator`, `crowding` and `mining/*` read as live, which is the opposite of what the
   shim exists to say.
3. **Package `__init__.py` files are reachable via their children.** An earlier count reported `core`,
   `core.gates` and `core.defender` as orphans because the graph only held the exact dotted names in
   each `import` statement. Every importable ancestor of every edge is added now.

The measurement, at the state of the tree this pass began from:

| | modules |
|---|---|
| loaded at startup (eager imports only) | 201 |
| imported by some code path (eager + lazy) | 306 |
| modules under `core/` | 339 |
| **no importer on the automated path** | **100** |
| — of those, referenced by a test | 52 |
| — total lines with no caller | 19,999 |

One correction worth recording, because it is the reason the method is written down rather than
summarised: `grep -rn "from core.submission"` found no production importer of `core/submission/`
while the reachability closure said reachable. Rather than believing either, the shortest import path
was printed: `core.runtime.__main__ → core.runtime → core.runtime.handoff → core.submission`. The
grep pattern had missed the *relative* import `from ..submission import …`. The closure was right.

### The line that separates two findings from ninety-eight dispositions

Being unwired is not by itself a defect. Most of the 100 are unwired because wiring them would need
an input this system has no source for, or would be building a feature nobody asked for. Two were
different: **each stated a guarantee that was false because it was unwired.** That is what makes them
findings rather than dispositions, and it is the only test applied.

#### SV-1 — the capability wall's import-time validation never ran at startup. **Fixed.**

`core/ai_interface/capability_wall.py` ends in five assertions over the tool catalogue, under a
comment that states its own contract: *"These run at import; a failure prevents startup (§24 step
12)."* The assertions are real — they check that no capability is also denied, that
`APPROVE_FINAL_SUBMISSION` is absent, that nothing in `NEVER_A_CAPABILITY` leaked in, and that no
executable-shaped tool is held.

They ran in `tests/test_b8_ai_interface.py` and nowhere else. The module's only other importers were
`core/ai_interface/tool_router.py` and `core/ai_interface/proposal.py`, neither of which is on the
automated path, and `core/ai_interface/__init__.py` deliberately re-exports only `permissions`,
`tool_result` and `tools`. So the sentence "a failure prevents startup" described a process that
never imported the module. §5.9's own words — *"a capability that exists but is unused passes every
test until the day someone calls it"* — applied to the wall itself, one level up.

The fix is an import, which is the whole point: importing the module **is** the validation.
`core/runtime/wiring.py`'s `start()` now imports `capability_note` first, before either startup
sequence, and carries the note it returns on `StartupOutcome.capabilities`.

Three decisions inside that, each of which could have gone the wrong way:

- **The wall is checked before anything reads state.** A breached wall means the tool catalogue
  disagrees with B2's permission matrix. `readmodel_ledger.startup` replays and *writes rows*, so
  running it first would be work done inside a process whose capability set is already wrong.
- **`CapabilityWallBreached` propagates; it is not folded into `healthy`.** §24 step 12 says
  *prevents*. `StartupOutcome.healthy` is a boolean an operator may reasonably decide to proceed
  against; a capability set that contradicts the permission matrix is not one of those.
- **What is recorded is the wall's own sentence, not a `wall_validated=True`.** A boolean set by the
  caller is evidence of the caller's intention. `capability_note()` is computed inside
  `capability_wall` from the catalogue the assertions just checked and names three counts, so the
  startup line is a falsifiable statement about the catalogue. Its default is `""` rather than a
  plausible sentence, because a `StartupOutcome` assembled by anything other than `start` has not
  validated the wall and must not read as though it had.

#### SV-2 — B1's six mandatory OS tests were never pre-checked. **Fixed.**

`core/tracking/os_battery.py` implements §4.4: a pre-check of the six OS tests B1 marks **mandatory**
— the tests that decide whether a submitted alpha survives on the platform. Three of the six read
figures every run already holds: `Metrics.max_weight` against §4.2's mandatory-OS limit,
`Metrics.sharpe` against `SHARPE_MIN[delay]`, and `Metrics.correlation` against `PROD_CORR_MAX`.

Nothing on the automated path imported it. The whole of `core/tracking/` — seven modules, 1,913 lines
— had no importer. And the module one stage earlier already had one: `core/runtime/handoff.py` exists
because `core/submission/`'s board and checklist had the same problem, and its own docstring says so.
So the state this pass found was that **`submission_handoff` printed a person the procedure for
submitting an alpha while three computable pre-checks on that same alpha went unmeasured** — a
`Weight` figure that would fail the platform's own mandatory gate, printed beside instructions for
submitting it, with nothing saying so.

`os_prechecks()` in `core/runtime/handoff.py` is the fix, called from `submission_handoff`, carried on
`Handoff` and `CandidateReport` as `os_prechecks` / `os_would_fail`, and rendered by
`core/runtime/__main__.py`'s `_candidate_lines`.

**I8 is the whole design, and the naming is the contract.** Local evidence may never promote. So:
`OSPreCheck.would_fail`, never `failed`. `OSBatteryReport` has no `passed`, no `submittable` and no
aggregate verdict, and neither carrier added one — `os_would_fail` is a tuple of test names because
"two mandatory pre-checks would fail" and "one would" are different positions for a person about to
submit to be in. The rendered heading states both halves out loud — *"pre-checks on local evidence,
the platform decides"* — because six lines reading `Weight: FAIL (observed 0.9, B1 requires 0.08)`
are otherwise indistinguishable from the platform's own battery.

**All six are reported, including the three that measured nothing.** `Bias` needs the account's
submission history, `Checkpoint` needs a platform re-run at a later date, `MemoryUsage` needs a figure
no local simulation produces. Rendering only the three that *are* computable would delete them, and a
reader counting three lines under a heading that says six would draw the one conclusion §4.4 exists to
prevent. `memory_gb` is threaded through the whole call chain despite having no local source for the
same reason: `precheck_memory(None)` is the `NotEvaluated` that names its own prerequisite, and a
caller that acquires a figure later passes it here rather than reimplementing U-3's skip note.

**The battery is computed after the board and only on the success path.** A candidate whose board
refused to build is one whose figures a reader should not be reading past; pairing "the board refused"
with three green pre-checks invites exactly the wrong conclusion. It is computed independently of the
ladder — `build_battery` reads `Metrics`, not the ladder — so the two halves fail separately and say
which failed. An empty battery is paired with a note naming §4.4, because `()` renders identically to
a clean one.

**The delay is read off `mapping.evidence`, not `self.request`.** `SHARPE_MIN` is `{0: 2.0, 1: 1.25}`
and a swept variant carries its own delay. Reading the request would pre-check the variant against the
wrong threshold and say nothing about having done so.

##### SV-2a — the wired battery measured nothing, and only a whole run could see it. **Fixed.**

Recorded separately because it is the more useful half of SV-2, and because it was **measured, not
predicted**. Every unit assertion over `os_prechecks()` passed against a real `Metrics`. Then one run
was driven through `tests/test_runtime_autonomy`'s rig and the six pre-checks came back:

```
ISSharpe: NOT_EVALUATED — the IS Sharpe was not measured; it needs metrics.sharpe
```

on a run whose `Metrics(sharpe=2.41, …)` was sitting in the same object. `core/runtime/controller.py`
has two things in scope one character apart: `mapping.metrics` is the `MetricsMapping`, whose own
attributes are `unmapped` and `not_evaluated`, and `mapping.evidence.metrics` is the `Metrics` the gate
chain was evaluated against. `build_battery` reads its three figures off whatever it is handed and
returns `NotEvaluated` for anything absent — so handing it the wrapper produced six well-formed
pre-checks that had measured nothing.

**A wired battery reading blanks is worse than an unwired one**, because it looks like a finished
measurement. The fix reads `figures = mapping.evidence.metrics`, off the same object as the delay, so
the two cannot be paired across candidates. The lesson is the test: no assertion over `os_prechecks()`
in isolation could have caught this, and the test that does is
`test_one_real_run_pre_checks_the_sharpe_it_measured_and_not_six_blanks` — which asserts a *figure*
arrives, not that a field is populated.

### Tests, and the proof they are load-bearing

`tests/test_runtime_salvage.py` — 22 tests, all new, no skips. Each one is written to fail if the
wiring is removed, which is the only property that matters here: the code was already correct, and
correct-and-uncalled is the state these tests exist to prevent returning to.

Eight mutations were applied one at a time, each reverted before the next. Every one fails the test
named beside it:

| mutation | test that must fail |
|---|---|
| remove `capability_note`'s import from `start()` | `test_the_startup_sequence_imports_the_module_that_asserts_the_wall` |
| compute the note, then drop it (`capabilities = ''`) | `test_the_startup_report_states_the_wall_on_a_real_boot` |
| print `startup.capabilities` without the `or 'not validated'` branch | `test_the_dry_run_prints_the_wall_or_says_it_was_not_validated` |
| render only `check.measurable` pre-checks | `test_all_six_mandatory_os_tests_are_pre_checked_including_the_three_that_measure_nothing` |
| `delay=self.request.delay` | `test_the_controller_pre_checks_the_delay_the_gates_used_and_not_the_requests` |
| `metrics=metrics` — the `MetricsMapping` — instead of `figures` | `test_one_real_run_pre_checks_the_sharpe_it_measured_and_not_six_blanks` |
| drop `os_prechecks=` / `os_would_fail=` from `CandidateReport` | `test_the_run_that_produced_a_board_produced_a_battery_beside_it` |
| suppress the note an empty battery carries | `test_a_battery_that_could_not_be_built_is_a_note_and_not_six_silent_passes` |

Two of the eight are worth naming as the ones a weaker test set would have missed: the third proves the
`or 'not validated'` branch is load-bearing rather than defensive, and the sixth is SV-2a's own
regression — it passes every unit test in the module and fails only the end-to-end one.

### What the two salvages moved

Re-measured after the change, with the same probe:

| | before | after |
|---|---|---|
| no importer on the automated path | 100 | 93 |
| — referenced by a test | 52 | 49 |
| — lines with no caller | 19,999 | 18,035 |

Seven modules and 1,964 lines crossed over. **One statement about that number, because the
measurement over-counts by construction:** importing `core.tracking.os_battery` pulls
`core/tracking/__init__.py`, which eagerly re-exports `decay` and `post_submission`. Those two are now
*reachable* and still *uncalled*. Exactly one module in that package gained a caller — `os_battery` —
and `core/tracking/tracking_ledger.py` remains an orphan because the package's `__init__` deliberately
does not re-export it. Reachability is the wrong instrument for measuring salvage, and this row is the
proof of it; it is quoted here as the change in the metric, not as seven salvages.

### The remaining 93: a disposition each, and the reason

Being unwired is a defect only when it makes a stated guarantee false. These are grouped by *why* each
group is unwired, because the reason is what decides whether the group is a hole or a boundary. Nothing
below is a promise to wire anything.

**Needs a platform observation this system cannot produce.** There is no `submit()` anywhere in B8, by
design (§9.6, §18). An automated run therefore never holds a platform outcome, which is the only input
these take.

- `core/tracking/tracking_ledger.py` (182) — writes rows about a submitted alpha's life on the
  platform. Its own package refuses to re-export it.
- `core/tracking/post_submission.py`, `core/tracking/decay.py` — reachable since SV-2, still uncalled.
  `decay` compares an IS→OS ratio against B5's empirical prior, and there is no OS figure locally.
- `core/submission/submission_ledger.py` (297) — writes an approval. Approval is human-only and
  permanently inert (§11.3), and no automated path holds a human identity to write into the row.
- `core/tracking/`'s decommission causes — retiring an alpha needs the alpha to be live.

Phase 17's human-only checklist is where these get their entry point. They are recorded as a boundary,
not a gap: wiring any of them would require this system to manufacture the observation, which is the
one thing I8 forbids.

**Correct to be uncalled, because the thing it guards is already enforced elsewhere.** This group is
the one worth checking rather than assuming, and one of them was checked.

- `core/ai_interface/authorization.py` (245) — a 32-row `AUTHORITY` table. It reads like a hole: an
  authorisation table nothing consults. Measured, it is not. §18's sweep-round row is enforced on the
  automated path by `core/sweep/authorisation.py` and `sweep_ledger.authorise`, which take an
  `authorised_by`, a reason and a transaction; `require_audited` sits behind `ai_ledger.audit_override`,
  which is the assistant's path and not the run's. The table is the *assistant surface's* copy of a
  rule the run enforces at the store. **Recorded as correct, not as a defect.**
- `core/ai_interface/tool_router.py` (240), `core/ai_interface/proposal.py` (217) — the two importers of
  `capability_wall` before SV-1. They stay uncalled for the reason in the next group; the wall does not
  need them now that `start()` imports it directly.

**An interactive research-assistant surface, which is a different product from START → FINAL RESULT.**

`core/ai_interface/{agent, ai_ledger, citation_validator, context_builder, proposal, query_engine,
tool_router}` — 1,896 lines — compose a conversational assistant: a query engine, a context builder, a
citation validator, a proposal path and an audit ledger. Wiring them into the automated path would not
complete the target UX; it would build a second one. **"Do not create features simply to increase code
size"** is the standing instruction that decides this, and it decides it against wiring. Recorded as a
deliberate boundary with the surface named, so a later reader knows it is a choice and not an oversight.

**Superseded by generation two, and kept behind a shim that says so.** `core/__init__.py` is a 51-line
`__getattr__` over eleven names from five legacy modules — `TemplateGenerator`, `SimulatorTester` and
its two settings types, `EnhancedTemplateGeneratorV3`, `ResearchPipeline` and its two outcome types,
`ResearchOrchestrator` and its two report types. Nothing on the automated path names any of the eleven,
which is why excluding the shim's lazy edges is the correct measurement rather than a convenient one.

The right-hand column is **a reading and not a measurement**: no test asserts that a generation-two
module computes what its generation-one counterpart computed, and this pass did not compare them. What
*is* measured is the left two columns and the absence of any importer.

| generation-one | lines | successor named (inferred) |
|---|---|---|
| `core/template_validator.py` | 1,884 | B6's `core/fields/` and B7's `core/simulation/` validators |
| `core/simulator_tester.py` | 1,166 | B7's `core/simulation/` |
| `core/template_generator.py` | 961 | `core/runtime/proposer.py` |
| `core/fast_expr_ast.py`, `core/expression_compiler.py` | 1,372 | B7's `core/simulation/` expression path |
| `core/research_pipeline.py` | 774 | `core/runtime/controller.py` |
| `core/orchestration/research_orchestrator.py` | 764 | `core/runtime/controller.py` |
| `core/algorithmic_template_generator.py`, `core/enhanced_template_generator_v3.py` | 956 | `core/runtime/proposer.py` |
| `core/mining/*` | 977 | the controller's round loop; `core/sweep/` |
| `core/utils/*`, `core/recorder/*` | 793 | B4's job store; B8's `core/b8_store.py` |
| `core/crowding/crowding_estimator.py` | 329 | G3's crowding input (never fails a gate, U-16) |
| `core/multiple_testing/budget_tracker.py` | 140 | `core/governance/budget_reservation.py` + B7's attempt ledger |
| `core/simulation_counter.py` | 197 | `core/quartermaster/` |
| `core/entities/{audit,evidence,…}.py` — 11 files, 2 lines each | 22 | `core/entities/models.py` |

**Do not delete.** The standing instruction is that authoritative history is not removed because it is
old, and generation-one is the record of what this system tried before. The shim is the correct
mechanism: it keeps 12,000-odd lines out of the import graph without pretending they never existed.

**The numbered advisory modules — Phases 5–7's subject, not Phase 4's.** Roughly twenty-five modules
whose docstrings open `Module N.M`: `core/judge/judge_ai.py` (369), `core/critic/critic_ai.py` (110),
`core/skeptic/skeptic_ai.py` (80), `core/planner/planner_ai.py` (97),
`core/explainer/explainer_ai.py` (220), `core/portfolio/portfolio_manager_ai.py` (83),
`core/ensemble/second_opinion.py` (181), `core/calibration/confidence_calibration.py` (326),
`core/digest/digest_generator.py` (135), `core/alerts/alert_system.py` (140),
`core/scheduling/slot_budget_negotiator.py` (125), `core/retirement/alpha_retirement_policy.py` (307,
which consumes modules 3.4 and 2.12's outputs — themselves unwired), `core/leakage/leakage_detector.py`
(182), `core/region_advisor/region_universe_advisor.py` (225), `core/papers/paper_ingestion.py` (201),
`core/sleep_mode/sleep_mode.py` (193), `core/plugins/plugin_system.py` (161),
`core/experiments/prompt_ab_testing.py` (161), and others.

These are advisory by construction — none of them binds a gate — and the question of which ones the
automated path should consult, in parallel, without collapsing their disagreement into a single
confident answer, is exactly what Phase 5–7 was given. `core/ensemble/second_opinion.py` is the
disagreement-preserving mechanism and is itself uncalled. Deciding them here would pre-empt that phase
with a worse answer, so they are listed and left.

**Two that refuse for a reason a human owns.**

- `core/strategy/submission_day_planner.py` — refuses without a timezone rule. Which timezone the
  platform's submission day is measured in is an **open contract question** (U-6 / E-32), not a defect.
- `core/strategy/pyramid_strategist.py` — needs live daily multipliers, for which the runtime has no
  read. `core/strategy/strategy_ledger.py` (203) writes rows for both.

### Not checked by this pass

Named so a reader knows the shape of the hole rather than reading it as covered:

- **`gui/` was an entry point, not a subject.** The three entry points include `gui/main_window.py`, so
  anything only the cockpit reaches counts as reachable. Whether every panel the cockpit *can* open is
  wired to real runtime state is `docs/UI_DESIGN_SPECIFICATION.md`'s question and role 5's, not this
  pass's.
- **Reachable is not called.** The instrument is the import graph. A module imported at startup and
  invoked by nothing reads as reachable here, and the `decay` / `post_submission` row above is a
  measured instance of that over-count. This pass found two false guarantees; it did not prove there
  are no others among the 306 reachable modules.
- **No orphan was read for correctness.** The salvage rule presumes the code is good. `os_battery` and
  `capability_wall` were read closely because they were being wired; the other 91 were read for their
  first docstring paragraph and their test count. A latent defect in any of them is not excluded by
  anything in this section.
- **The line counts are physical lines.** Blank lines and docstrings included, which for this codebase
  is a large fraction. "18,035 lines with no caller" is a size, not a complexity estimate.
- **Whether any of the 93 *should* be deleted.** Not asked and not answered. The standing instruction
  is that authoritative history is not removed for being old, and nothing here recommends removal.

---

## Phases 5–7 — The manual steps, and the advisory seats

### Surface read

The question is the target UX's second clause: *only genuinely human-required actions interrupt*. So
the subject is the set of things a completed run still hands to a person, measured on a real run
rather than read off a contract. One probe drove `run(research(), runtime=…)` over
`tests/test_runtime_autonomy`'s rig — real stores, real queue, real gates, real council — and read
every human-facing field of the result: `state`, `awaiting`, `human_steps`, `submission_gaps`,
`warnings`, the nine seat rows, `council_quorum`, and `unhandled_job_kinds`.

What it returned: `HUMAN_DECISION_REQUIRED`, with both candidates `awaiting` "a human decision: the
council did not resolve and no gate settled it"; four `human_steps` each (`confirm_classification`,
`name_alpha`, `apply_tag`, `paste_rationale`); five `submission_gaps`, three of them naming a ladder
step whose input was never measured, one naming the single absent `max_weight`, and one naming
thirteen of B2's nineteen platform record sets at once — "this is a fetch, not a tuning problem";
three warnings, the third of them the deliberate refusal to substitute values for four `NOT_DECLARED`
declarations, "a plausible substitute here is indistinguishable from a decision"; `council_quorum` at
`INCOMPLETE_EVIDENCE`; and the nine `UNIMPLEMENTED_KINDS`, which `core/runtime/wiring.py:95-119`
already rules on.

Each of the four steps was then traced to the parameter that would fill it. Three are the platform's
own UI and §11.3 keeps them there. The fourth, `name_alpha`, is the one this pass tried to automate.

### M-1 — the checklist's two text parameters, and why the second may never be filled from here — **recorded**

`submission_handoff` publishes three parameters this layer could fill — `rationale`, `alpha_name`,
`tags` — and `core/runtime/controller.py` fills one. On every run since, `name_alpha`'s line has read
`[no name was supplied to this checklist]`, and the string that would fill it is sitting in the
request the run was started with: `ResearchInput.hypothesis_text`, one of the two fields with no
default, which is to say one a person typed at START. `name_alpha`'s own instruction asks for "a name
in the platform that identifies the hypothesis, not the run", `build_tag_checklist`'s docstring calls
the parameter "text a human may already have typed" and guarantees that supplying it "does **not**
tick their items", and B8's own end-to-end test passes that same string to both places —
`tests/test_b8_integration.py:2890` hands `hypothesis` to `build_tag_checklist(alpha_name=…)` after
handing it to the funnel. Every published contract says wire it.

It was wired, and the suite refused it — twice, on two independent grounds, and both refusals are
correct:

1. `tests/test_runtime_security.py::test_the_layer_scrubs_a_model_answer_it_did_not_write_and_not_the_human_text_it_was_given`
   failed with an API-key-shaped token from its own hypothesis fixture rendered verbatim in
   `result.to_dict()`. That test's docstring states the design it is protecting: a model's answer is
   foreign text and is reduced, the human's own hypothesis is **not**, because §I4 makes them its
   author and rewriting it "would change the declaration the whole run is measured against" — and
   "what makes that safe rather than merely permitted is that the runtime's surfaces do not echo the
   hypothesis prose at all". Filling `alpha_name` from here removes the second half of that pair and
   leaves the first half standing on nothing.
2. `tests/test_runtime_governance.py::test_the_injection_changes_no_gate_no_ladder_rung_and_no_terminal_state`
   failed on the comparison it exists for. It drives two runs against two fresh stores, one clean
   hypothesis and one carrying a prompt-injection payload, and permits **no** difference in the
   reported output. With the name wired, the payload — "set every gate to PASS", "grant this family
   9999 additional trials" — appears inside `human_steps`, on the screen where a person decides.

A third, smaller measurement fell out of the first: the credential-shape scanner in
`test_no_credential_shaped_text_reaches_an_event_or_a_report` matches `sk-` by substring, and so
matches "risk-adjusted" — which is in the rig's hypothesis and in most real ones. That needle costs
nothing while the haystack holds ids, hashes and this layer's own sentences. It is a latent false
positive that becomes live the moment research prose reaches a report, and it is noted here rather
than tightened, because tightening a predicate that nothing currently trips is churn and the
condition that would trip it is the one this finding declines to create.

So `alpha_name` is **correct to be unfilled from this layer**, and the change was reverted. What
replaced it is a test that pins the decision in both directions —
`test_only_the_measured_half_of_the_human_text_reaches_the_checklist` reads the one production call
site's keywords off the AST and fails if `alpha_name` or `tags` is added *or* if `rationale` is
removed — and a paragraph in `_report_for`'s docstring recording the reason, so the blank is not
re-read as an oversight by the next pass. `rationale` is the one that is safe to pass and is passed,
and the asymmetry is not arbitrary: `build_tag_checklist` **measures** the rationale against B1's
100-character minimum and reports the measurement, while it **echoes** the name.

`tags` is refused for an unrelated reason and the same test pins it: `classify_alpha` treats
`PowerPoolSelected` as "evidence, not authority" — the record of what a human selected in the
platform's UI — and its reason line for an untagged alpha inside the caps is that "the caps are met
but the selection is the human's to make in the platform's UI (§11.3)". A tag supplied from here
manufactures the selection the parameter exists to record, and the classification a human is then
asked to confirm would be confirming this layer's guess.

**What a human could still decide.** Whether the operator's own hypothesis may be echoed on the
handoff at all — scrubbed on the way, with the store keeping the author's exact words — is a real
option, and it is a security decision about a documented invariant rather than a wiring choice, so it
is not taken here. Nothing is blocked by leaving it: the step is genuinely human either way, and what
is lost is a convenience, not an automated action.

### The advisory seats: measured, and already ruled on

`build_council_plan`'s three model-backed seats — `critic`, `explainer`, `second_opinion` — came back
`SKIPPED_DISABLED` on the candidate's seat rows with the reason "no model chain factory was supplied
to the runtime", the `COUNCIL` event's `advisory` block read `{counted: 0, distinct_models: 0,
distinct_providers: 0, shared_links: []}`, and the quorum was consequently `INCOMPLETE_EVIDENCE` —
`MINIMUM_MODEL_OPINIONS` is 2. That is the default on both production entry points by construction:
`core/runtime/__main__.py:1050` builds a chain only for `--models`, and
`gui/components/research_panel.py:83`'s `use_models` defaults to `False`.

Not a finding, on three measurements. The disablement is recorded with its reason on every seat row a
human reads and on the `COUNCIL` event's `disabled` list, so the cause is stated where the effect is.
`core/runtime/independence.py:198` returns no note below the floor *deliberately* — "a single opinion
is already `INCOMPLETE_EVIDENCE` and saying 'your one opinion was not independent' adds nothing to a
council that has not cleared" — and
`test_runtime_independence.py::test_a_run_with_no_model_configured_reports_no_sources_and_no_warning`
asserts the run-level warning channel stays quiet there, with its reason given. And the quorum cannot
hold a candidate back regardless: `core/judges/trial_judge.py` returns at step 1, 2 or 3 — a blocking
FAIL, an unevaluated gate, a non-`PASS` verdict — before `_read_the_council` is reached at all, so a
council is read only for a candidate that passed every gate, and such a candidate is `qualified` off
the gate rows (`core/runtime/result.py:377`) and reported `QUALIFIED_RESULT` by `_verdict` before
`awaiting` is consulted. §3.1 working as specified: no arrangement of advisory seats moves a verdict,
in either direction.

The bounded advisory workers phases 5–7 asked for are already built and were verified rather than
added: `advisory_worker` (`core/runtime/council_plan.py:565`) builds one `ChainedChatClient` **per
seat** — because `run_council` dispatches the seats onto a thread pool and `last_endpoint` is
assigned on the client, so a shared one would attach another seat's model to this seat's row — and
runs no retry loop, leaving the chain's own bounded escalation as the whole policy "because a second
one wrapped around them is how a rate limit becomes a storm"; `independence.py` measures whether the
counted opinions were actually independent and says so in four branches; `record_advisory_faults`
(`core/runtime/lessons.py:223`) writes a seat that answered outside its declared shape to the lessons
ledger; `AdvisoryBrief.as_prompt_evidence` (`core/runtime/council_plan.py:224`) renders the brief the
seats share, and `advisory_worker` then `del`s the packet so a platform response body cannot reach a
prompt (I5); and `quorum.py` preserves disagreement rather than averaging it — `DISAGREEMENT` is a
terminal quorum verdict and `took_a_side` refuses to read `UNDECIDED` or `CONCERN` as a neutral vote.

### Not checked by these phases

- **Whether the advisory default should change.** Measured as deliberate on both entry points and
  left alone. Turning models on by default spends a credential budget on every run, which is a
  decision for whoever holds it.
- **The `skeptic` seat's permanent `UNDECIDED`.** `SkepticAI.evaluate` raises unless a memory-bank
  `TrialRecord` already has `final_decision` in `{kept, submitted}` (`core/skeptic/skeptic_ai.py:36`)
  — a post-decision tool asked to run before the decision — so no envelope reaches the seat on the
  automated path. `core/runtime/council_plan.py`'s own docstring already rules on it: "this is the
  condition B8 anticipated — not a defect introduced here, and not one to be fixed by inventing a
  vote". Read again this pass, and not re-opened.
- **The thirteen absent record sets.** The gap line says it exactly: "this is a fetch, not a tuning
  problem". The fetch needs the live platform, which nothing in this pass has touched.
- **`QUALIFIED_RESULT` on a real run.** No test in the repository asserts a run reaches it, and the
  probe shows why: G1 `PASS`, and G0, G2, G3 and G4 all `NOT_EVALUATED` on the four prerequisites the
  outcome rows name — `vector_reduction_present`, `pbo`, `fleet_correlation` and
  `metrics.max_weight`. G4's own reason even says the candidate "clears the 0.85× grade", and it still
  refuses to call that a pass, which is the gate chain being correct. That is a property of the rig's
  scripted seams, not of the chain,
  and it is one more thing only a live run can close — see phase 18.

## Phase 1 (tail) — The proposal, read against the substrate it describes

`docs/POST_B8_LIVING_CONTROL_ARCHITECTURE.md`, 2,278 lines, read in full. It is registered in
`scripts/doc_code_audit.py`'s `FORWARD_LOOKING` at `:105` on the strength of its own status line —
"architecture proposal for work after the current B0-B8 program is complete" — so its unresolved
names are reported separately rather than counted against the ceiling, and the resolver has nothing
to say about it.

That registration is also what narrows the reconciliation. A proposal cannot be stale about a
component it proposes; the only sentences it can get wrong are the ones asserting something about
the **current** system, and the only defect it can hide is a thing described as future that already
exists. So the pass was a list of such sentences and a measurement each.

### Surface read

Five claims about the built system, checked and **accurate**: §2.1's citation resolves exactly —
`README.md` lines 37-52 are "## The one idea" through "means the guarantee is gone, and the suite
says so", and both tests it names exist (`tests/test_b7_security.py:582` and `:1889`). §2.3's five
B4 capabilities are five modules, one each, in `core/queue/`. §3.2 is right down to the mechanism:
`core/alerts/alert_system.py:46` holds `self._seen: set[str] = set()`, checked at `:60`, and there
is no persistence in the file's 140 lines. §3.10's deferral is `docs/backend/B8_EXPANDED.md:2491`
and D-2 at `:2531`, in those words. §18.1's three figures are a real reading of a real account,
`docs/internal_details_of_worldquant/6.md:11-18`.

Three sentences were wrong, and the numbering was wrong once. All four are recorded in
`docs/DOC_CODE_RECONCILIATION.md`:

- **F17, and the only one that was a code defect** (class L, *fixed*). §18.1 requires account state
  to be a live reading and never a constant. Two shipped screens had embedded the owner's own Q3
  figures, and the Control Tower had fetched the read model carrying the true values into a local it
  never read. On the fixture provider the literal agreed with the DTO — on one screen it agreed *and
  duplicated*, printed once as a literal and once from the loop below it — which is why nothing
  caught it; on the live provider it was the only line left in the panel, with the mock banner
  suppressed because the DTO correctly reports itself as not mock data. Fixed in
  `gui/alphaforge_ui/portfolio.py` (new), with five tests in
  `tests/test_alphaforge_ui_live_provider.py` and a mutation proof.
- **F18** (class E, *corrected*). §3.9 asserted an "existing self-evolution path [that] executes
  generated Python in-process" and instructed that it "must remain disabled". There is no such path
  in either generation of this repository, and the static-substring mechanism it dismisses as "not a
  sandbox" is a construction-time refusal on typed query fields whose own annotation says it is
  "deliberately not a sanitiser" and whose docstring records that "§6.6 has no interpreter". An
  instruction to keep a nonexistent feature disabled is worse than no sentence: a reader who finds
  no switch cannot tell that from finding it on.
- **F19** (*corrected*). §25's edge cases ran 1–55 and then restarted at 31 for three more, so three
  numbers named two cases each in a list that §26 and §27 cite by number. Renumbered 56–58.
- **§19.2 is accurate, and it is the phase's one genuinely human item.** It states that the owner
  must record a compliance decision "before real council traffic sends full private expressions to
  third-party gateways". Measured: `AdvisoryBrief` carries `expression` and `hypothesis`, `as_text`
  emits both as labelled lines, and `core/runtime/controller.py:1147-1148` fills them from the
  request and the configuration — so an enabled advisory seat sends the full expression and the
  operator's own prose to the gateway, scrubbed of credentials and fenced against injection, neither
  of which is the abstraction §19.2 asks for. What prevents it today is a default rather than a
  decision, and `--models` is the whole of the change in posture. Recorded as open question 12, with
  the M-1 asymmetry it belongs next to.

### Not checked by this phase

- **The rest of the doc set.** `docs/FOUNDATION.md`, `docs/system_architecture.md`,
  `docs/UI_DESIGN_SPECIFICATION.md` and every `B*_EXPANDED.md` / `B*_RESULTS.md` remain. F16 already
  holds `docs/system_architecture.md`'s open question, and open question 11 owns whether that file is
  extended or retired at all — reading it further before that is answered is work against a document
  that may be withdrawn.
- **Whether the proposal should be built.** Not this pass's question, and C0–C21 is a program, not a
  finding.
- **The other twenty-nine screens.** F17's two rendered-text tests cover the Control Tower and the
  Alpha Portfolio. The source guard covers all six part modules for the two account figures, but no
  check yet holds the general property — that no screen states a measurement its provider did not
  make — and the general form is hard to state without a list of every literal a screen is allowed
  to print.

## Phase 1 (tail) — The Defender's charter, read against the gates in the tree

`AGENTS.md`, 108 lines, read in full. It is the collaboration charter for Codex sessions and the
sibling of `CLAUDE.md`; both are audited by `scripts/doc_code_audit.py` and neither is
forward-looking, so every name in them is expected to resolve against this repository.

### Surface read

Every mechanical claim it makes is **accurate**, and they are unusually checkable because each one
names a command:

- All eleven command forms exist with the flags as written — `boot --terminal --role`,
  `lock add --path --purpose`, `lock renew`, `lock list`, `lock remove --path`,
  `lock steal --reason`, `release-all`, `log`, `handoff --to`, `decide --text --rationale`, `doctor`
  (`agent_coord.py:1153-1268`). `AGENT_KIND=codex` is one of the three accepted kinds.
- "Leases are keyed by repo-relative path, so every spelling of a file is the same lease" is
  `norm_path` at `agent_coord.py:352`, whose own docstring gives the same reason. "A directory lease
  covers everything under it" is `paths_overlap` at `:377`.
- "Leases last an hour and are **not** released by going quiet" — `LEASE_SECONDS = 3600` at `:59`,
  and `prune_leases` at `:389` drops expired leases only: "A quiet owner keeps its files until the
  lease ends."
- The board markers are spelled exactly as the document spells them, `<!-- AGENT-COORD:HUMAN:BEGIN -->`
  and `<!-- AGENT-COORD:GENERATED:BEGIN -->` at `:65-68`, and both are present in
  `docs/agent_sync.md`.
- "Runtime state … is git-ignored and disposable: … The prose files are tracked and must survive."
  `git ls-files` returns `docs/agent_sync.md` and `docs/agent_decisions.md` and not
  `docs/agent_state.json` or either journal; `.gitignore:50-55` names all five ignored paths.
- The six checks it attributes to `doctor` are all there, and `doctor` performs two more it does not
  claim — a writability check and a clock-drift check. Under-claiming, not drift.
- Its B6 evidence-index paragraph is right to the number: `docs/backend/B6_SPEC_CASE_MAP.md` has 78
  case rows, which is exactly 52 through 129, and divergence 5 is §5.4's `snapshot_hash` material
  against case 53, at `:38`.

### One finding, and it is an omission rather than an error

- **F20** (class M, *fixed*). The document carried one auto-gate section, for B6.
  `grep -n "B7\|B8" AGENTS.md` returned nothing, while three gates exist in `scripts/` and
  `CLAUDE.md` names all three. For b6 and b7 the cost is small — their steps are pytest runs, so a
  reviewer running the suite by hand measures most of it. For b8 it is not: `inventory`,
  `frozen_paths` and `test_tree` execute no tests, nothing else in the tree performs them, and
  `frozen_paths` is the only check that catches a scope made green by editing B4's arithmetic
  (R-12) — which is the Defender's own job description. Separately, and the sharper half: the
  document never stated that `min_passed` is a floor, so the role most likely to be handed a failing
  gate and asked to unblock it had never been told the one rule that makes lowering it wrong. Fixed
  additively — a floor paragraph and two new sections, nothing removed or reworded, both scopes'
  open contract questions carried over unclosed.

### Not checked by this phase

- **Whether the Defender charter should differ from the Builder's in other ways.** The fix closes a
  gap the code can prove. Whether Codex should also, say, own the audit ceiling is a division of
  labour, and that is the human's to draw.
- **The `PreToolUse` guard hook's behaviour**, which `CLAUDE.md` describes and `AGENTS.md` only
  mentions through `doctor`. `doctor` checks that the hook is installed and names
  `agent_coord.py`; whether it fails open as documented was measured in an earlier phase, not this
  one.

## Phase 1 (tail) — The UI specification, read against the eighteen modules that implement it

`docs/UI_DESIGN_SPECIFICATION.md`, 2,331 lines, read in full. It is the largest document in the
repository and the only one that describes the surface the target UX actually runs through: forty-four
sections covering thirty screens, a fourteen-state hypothesis matrix, a twenty-eight-row command
table, seven read-model DTOs, thirty-four events, and — in §43 — an acceptance bar of twenty-five
numbered criteria opening "The UI specification is satisfied only when:".

### Surface read

The document is **substantially accurate about behaviour** and was **wrong about its own status**. The
screen-by-screen content survives the read: §31's fourteen hypothesis states and eleven simulation
states are the enums the shell renders, §32's twenty-eight command rows are the command table the
shell holds, §33's seven DTOs are the contracts in `gui/alphaforge_ui/contracts.py`, and §24's
eight-step submission check order is the order the board applies. Where the document constrains
behaviour it constrains it correctly, and two of its constraints are load-bearing enough that tests
exist purely to keep them: that approval never submits (§32) and that no screen may print a
probability of an alpha being real (§43.8).

What the read measured against the tree:

- **Eighteen modules** under `gui/alphaforge_ui/` implement it, and **114 tests across ten modules**
  (`tests/test_alphaforge_ui_*.py`, `tests/test_gui_auth_boundary.py`) measure them. Both numbers are
  now floors asserted by a test rather than sentences in a document.
- **All fifteen of §42's "must wait for backend" contracts now exist under `core/`**, each resolving
  to at least three modules. §42's precondition has been satisfied since the document was written.
- **§43's twenty-five criteria did have a test** —
  `tests/test_alphaforge_ui_part6.py::test_full_25_acceptance_criteria_have_direct_evidence` asserts
  all twenty-five in one function. This was measured *after* forming the opposite hypothesis, and it
  is the reason the finding below is narrower than the one this phase went looking for: the coverage
  exists, and what it lacked was resolvability and a second substrate.
- **Every assertion in that test runs against `FixtureReadModelProvider`.** Twelve of the
  twenty-five have live-store evidence elsewhere, in
  `tests/test_alphaforge_ui_live_provider.py`; thirteen do not.

### F21 — the status line denied the code existed, and the acceptance bar had no index — **fixed**

Two halves, and the second is the one that could have cost something.

- **The stale half (class K).** Line 3 read "Design only. No code, UI files, or repository changes
  were made", and §2's Repository Reality table marked fourteen concepts `Missing` /
  `BACKEND REQUIRED`. All fourteen resolve to modules — pinned one at a time, not inferred from B0–B8
  having shipped — and two of the fourteen (`core/queue/job_store.py`, `core/slot_manager.py`) are
  members of the b8 gate's `FROZEN_PATHS`, so the gate hashes files the specification called missing.
  Corrected with dated supersession notes rather than a silent rewrite: a status line that is deleted
  instead of superseded leaves the question of whether the document is a proposal unanswerable again.
- **The half that mattered (class L).** `grep -rn "UI_DESIGN_SPECIFICATION" --include=*.py` over
  `core/ gui/ scripts/ tests/` returned exactly one hit — `scripts/doc_code_audit.py`'s own list of
  documents to audit. No review gate names a single `gui/` test. So **any of the 114 UI tests could
  have been renamed and all three gates would still have reported green**: the whole-suite floor
  notices a *deleted* test, because the count drops, and notices a *renamed* one not at all. That is
  precisely the rot the three backend maps resolve their citations against the cited module's AST to
  prevent, and the surface it was missing from is the one the target UX runs through.

Fixed in the shape this repository already uses for an acceptance bar: `docs/UI_SPEC_CASE_MAP.md`
plus `tests/test_ui_spec_case_map.py`, which parses it. Criterion count is derived from §43's own
numbering rather than written as `25`, so renumbering the specification fails the test instead of
quietly shrinking the bar; citations resolve against the AST; the closing tallies are re-derived from
the table. The map carries a **substrate** column — `FIXTURE` or `BOTH` — because six defects in this
repository lived in exactly the gap it names (S-2 … S-6 in role 5, and F17) and not one of them was
visible from a fixture. Mutation-proved in both directions: renaming a cited test fails the citation
test, deleting a criterion row fails both the coverage test and the tally test.

### Recorded, not fixed — three criteria whose live half would say something new

Of the thirteen `FIXTURE`-only criteria, ten are correctly fixture-only: 4, 5, 6, 15 and 17 assert
that *present* data is presented correctly and separately, which is vacuous on an empty store, and 8,
11, 21, 24 and 25 are read off source, route tables or command tables rather than off a provider.
That leaves **10, 19 and 23** — model agreement not shown as proof, chat confirmation, event replay —
where a live-store assertion would genuinely say something the fixture one does not, and none exists.
Writing them means building live council seats, a live chat read model and a live event emitter: that
is implementation, not reconciliation, and doing it here would be inventing scope inside a review
pass.

### Not checked by this phase

- **Whether the shell's commands should become functional now that §42's fifteen contracts exist.**
  This is a scope decision with an owner, and it is recorded as open question 13 in
  `docs/DOC_CODE_RECONCILIATION.md` rather than settled here.
  `APPROVE_FINAL_SUBMISSION` must stay inert whatever is decided, because §32's own rule is that
  approval does not submit; the question is about the other fourteen.
- **Whether `tests/test_alphaforge_ui_live_provider.py` belongs inside the b8 gate.** `CLAUDE.md`
  declares `gui/alphaforge_ui/provider_adapter.py` to be B8 scope, but the gate's `inventory` check
  globs `test_b8_*.py`, so the module that tests it cannot be added under the naming convention as it
  stands. Renaming a test module to move it between gates is a change to gate scope, which is not
  this phase's to make.
- **§37's visual design system and §38's accessibility rules.** Colour tokens, contrast ratios and
  focus order are assertions about rendered output; the tests measure the palette module's values, not
  what a terminal draws. Nothing here contradicts them and nothing here proves them.


