# B7_EXPANDED — Simulation Engine & Multisim: Mechanism, Atomicity, Security

**Companion to `B7.md`. Strictly additive.**

`B7.md` stays exactly as it is. Nothing in it is removed, retracted, weakened, or
renumbered. This file adds the layer `B7.md` does not carry: exact transaction boundaries,
idempotency keys, crash semantics, unknown-external-state handling, credential boundaries,
authorization, resource limits, and a much larger test surface.

Precedence, so a builder never has to guess:

- Where the two documents disagree about **scope** — what B7 does and does not build —
  **`B7.md` wins.**
- Where they disagree about **mechanism** — how a thing must be done — **this file wins.**
- Where they disagree about a **platform fact** — a status, a cap, a header — **stop and ask
  the human.** Do not average two claims about WorldQuant's behaviour, and do not resolve it
  by testing against the live platform.

`B7.md` §14 defines tests **1–60 and those numbers are frozen.** Every test in this file is
new and numbered from **61**.

Two words are used precisely throughout:

- **UNKNOWN** — a first-class recorded state meaning "we do not know". It is never `None`,
  never `False`, never `0`, and never rendered as a passing value.
- **UNVERIFIED** — a claim in this document that nobody in this repository has measured.
  §1.4 lists all of them. An unverified number must never appear as a bare literal in a
  `.py` file.

---

## 0. PURPOSE

B7 is the part of AlphaForge that **spends real, irreplaceable resources on the outside
world**. Every other part computes; B7 causes something to happen at WorldQuant. That single
difference determines the design of everything below.

Four commitments define this part:

**1. A batch is never a boolean.** A parent with ten children has ten independent research
outcomes. `COMPLETE, COMPLETE, ERROR(line 3 col 12), TIMEOUT, WARNING, …` is one submission
and up to ten separate places in the attempt ledger, ten evidence packets, and ten sets of
gate decisions. Any code path that reduces a parent to "did the batch work?" has destroyed
research evidence that cost real quota to obtain.

**2. "We do not know" is the most important state in the system.** A 5xx, a timeout, or a
crash between POST and the arrival of `Location` leaves the platform's state genuinely
unknown. The only safe behaviour is to **hold** resources and quarantine the reservation.
Optimistically releasing on unknown is exactly how you double-spend quota and create duplicate
alphas — and duplicate alphas are a correlation problem you cannot delete.

**3. Every attempt counts, including the losers, including the free ones (I3, I8).** A local
BrainLabs screen costs no quota and produces no promotable evidence — but it consumes
statistical budget, because 10,000 free screens followed by 10 promotions means the true trial
count is 10,000 and every Deflated Sharpe on the survivors is invalid unless it knows that.

**4. Nothing reaches WorldQuant except through the Quartermaster (I2).** B7 contains no HTTP
client, constructs no URL, and holds no session. It asks B3 to act and records what happened.

And one thing B7 must never do: **submit an alpha.** No documented endpoint exists,
compliance forbids automating it, and I4 puts the click in a human's hand. B7 simulates.

## 1. CURRENT REPOSITORY STATE

### 1.1 What exists and is verified

| Part | State | What B7 depends on |
|---|---|---|
| B0 | done | event bus (append-only), DB bootstrap |
| B0.5 | done | audit log with human attribution |
| B1 | done | constants, coordinated backoff, `untrusted_text`, compliance citations |
| B2 | done | typed platform contracts, rate-limit header capture, `Retry-After` parsing |
| B3 | done | Quartermaster: reservations, cache hits, refusals, quota ledger, slots |
| B4 | **being built** | job queue: leases, heartbeats, checkpoints, cancellation |
| B5 | spec | statistical budget gate, preregistration, attempt ledger |
| B6 | spec | field shortlists |

### 1.2 Existing code B7 must live with

| Path | Line / symbol | Note |
|---|---|---|
| `core/simulator_tester.py` | 112 `submit_simulation` | existing signature preserved; gains the multisim path |
| `core/simulator_tester.py` | 239 `monitor_simulation` | gains all 8 statuses and `Retry-After` |
| `core/slot_manager.py` | — | read-only to B7 |
| `core/simulation_counter.py` | — | read-only; B3 owns quota accounting |
| `storage/trial_record_storage.py` | migrations | additive migration 10, all nullable |
| `memory_bank/ingest_api.py` | `log_trial` | accepts the new optional fields |

### 1.3 Known defects in dependencies, recorded not assumed fixed

These are real, currently-open findings in `core/queue/job_store.py` (B4). B7's design must
survive them rather than assume they are gone:

| # | Defect | Consequence for B7 |
|---|---|---|
| D-1 | `complete()` and `fail()` run guarded UPDATEs and **ignore `cursor.rowcount`** | a worker that lost its lease can "complete" a job it no longer owns and receive no error — so B7 must never treat "the queue said done" as proof that work happened; the durable record is B7's own row, written in the same transaction as the state change |
| D-2 | a checkpointing job can be stranded by the lease/index interaction | a `POLL_PARENT` or `FETCH_CHILD` job may stop making progress silently — so B7 needs its own staleness detection (§24) keyed on `last_progress_at`, not on the queue's opinion |
| D-3 | no retry backoff between attempts | three attempts can burn in milliseconds — so B7's retry policy must be enforced **in B7's own records** (`next_attempt_not_before`), not delegated to the queue |

Writing these down is the point. A spec that assumes its dependency is correct produces code
that is wrong in exactly the way the dependency is wrong.

### 1.4 UNVERIFIED — read this before writing a single number

Every row below is either unmeasured in this repository or unresolved in the documentation.
**Rule: none of these may appear as a bare literal in a `.py` file.** They live in B1
constants or in configuration, they are logged when used, and where the value is unknown the
code path **refuses** rather than guessing.

| # | Claim | Status | Required behaviour |
|---|---|---|---|
| U-1 | array length 2..10 (`2.md:4826`) | **documented, never probed** | treat as hard; **never** submit 11 to check (account-termination risk) |
| U-2 | 8 concurrent parents (`2.md:2982`) | documented | project cap 6 of 8 is a **margin choice**, not a measurement |
| U-3 | 80 children in flight | **derived** (8 × 10), not observed | never used as a scheduling guarantee; only as a ceiling |
| U-4 | sequential execution within a parent (`2.md:2982`) | documented | latency ≈ N × single; **UNMEASURED** how close to N |
| U-5 | `universe` is not a shared setting | documented inference from the shared-settings list | high value if true; a 400 on a mixed-universe parent falsifies it — record and stop, do not retry variations |
| U-6 | quota 5000/day, 4 submissions/day | measured **once**, date-stamped | assert ranges; re-measure before relying on headroom |
| U-7 | local pipeline made 0 HTTP requests | measured, **warm cache only** | cold-cache behaviour is `UNKNOWN`; `quota_cost=UNKNOWN`, never `NONE` |
| U-8 | local PnL "may differ slightly" (`labs.md:3586`) | documented, magnitude **unmeasured** | no local↔remote numeric comparison is permitted as evidence |
| U-9 | bare FASTEXPR acceptance by the SDK | **unresolved, contaminated probe** | do not build on it; remote FASTEXPR is proven |
| U-10 | the real `Retry-After` distribution | unmeasured | always obey the header; the fallback default is configured, never inlined |
| U-11 | which statuses are retryable (`FAIL`, `TIMEOUT`) | partly inferred | `FAIL` classification rules are configuration; an unclassifiable `FAIL` is `UNKNOWN`, not "retry" |
| U-12 | resource-error message text | documented phrase only (`2.md:3021`) | detect by message **and** record the raw classification input; an unmatched message is `UNKNOWN`, not a resource error |
| U-13 | whether `children[]` can be partially populated | **not stated** | treat any non-terminal `children[]` as empty; only trust it when the parent is terminal |
| U-14 | all 19 record sets available for every alpha | not stated | per-set availability with four states; absence is `MISSING` only if the platform said so |
| U-15 | shrink ladder (10,5,2,1) | documented advice, ladder is **our choice** | configurable; every shrink recorded |
| U-16 | effective concurrency per universe | learned observationally (B3) | never probed upward |

A grep in §40 enforces the literal rule. If a reviewer finds `10` written inline as the
multisim cap instead of read from `MULTISIM_MAX_CHILDREN`, that is a review failure even
though the number is right — because the next number will be wrong.

## 2. EXISTING CODE TO REUSE

**Reuse, do not rewrite:**

| What | Where | Why not rewrite |
|---|---|---|
| Quartermaster reserve/submit/cache-hit/refusal | `core/quartermaster/**` (B3) | it is the only legal path to the platform (I2); a second submit path is an invariant breach, not a refactor |
| coordinated backoff | B1 | process-global with jitter; a local `time.sleep` retry loop defeats it |
| `Retry-After` parsing | B2 | handles both seconds and HTTP-date forms; B7 must not parse it |
| rate-limit header capture | B2 | already on every response |
| typed platform contracts | `core/contracts/**` (B2) | includes the child-fetch-pending state |
| `untrusted_text.wrap()` | B1 | platform `message` and `location` text are untrusted |
| slot accounting | `core/slot_manager.py` (B3) | read-only view |
| queue leases/checkpoints | `core/queue/**` (B4) | with the §1.3 defects worked around, not patched from B7 |
| budget gate / attempt ledger | B5 | B7 calls it; B7 never computes a statistical adjustment |

### 2.1 Do not touch

- `core/simulator_tester.py`'s existing public signatures — additive only.
- `core/slot_manager.py` — B7 reads, never writes.
- `core/simulation_counter.py` — B3 owns it.
- B3's quota ledger — B7 records `quota_cost` on its own rows and never edits B3's.

## 3. FILES TO CREATE

### 3.1 From `B7.md` §2 (unchanged, with ownership made explicit)

| Path | Owns | Must not |
|---|---|---|
| `core/simulation/multisim_client.py` | array vs single-object shape, `Location` capture | hold a session, build a URL, call `requests` |
| `core/simulation/batch_packer.py` | grouping, filling, correlation ids | know anything about HTTP |
| `core/simulation/parent_poller.py` | poll loop, terminal detection | invent an interval |
| `core/simulation/child_fanout.py` | per-child GET orchestration | flatten a parent |
| `core/simulation/resource_shrink.py` | the ladder | explore upward |
| `core/simulation/status_map.py` | the 8 statuses | collapse `WARNING` into `COMPLETE` |
| `core/simulation/errors.py` | typed failures | carry a response body or a URL |
| `core/evidence/record_sets.py` | the 19 sets, per-set availability | fabricate a set |
| `core/evidence/packet_builder.py` | immutable hashed packets | mutate a packet |
| `core/evidence/correlation_basis.py` | `daily-pnl` enforcement | accept cumulative |
| `core/evidence/coverage_check.py` | the computable <60% rule | judge visually |
| `core/simulation/brainlabs_screen.py` | local screening | import at module load |
| `core/simulation/sdk_gate.py` | environment detection | raise on absence |

### 3.2 Additional files this document requires

| Path | Purpose |
|---|---|
| `core/simulation/submission_journal.py` | the write-ahead intent record: an `INTENT` row written **before** any POST, keyed by an idempotency key, so an unknown outcome is always attributable |
| `core/simulation/unknown_state.py` | the `UNKNOWN_EXTERNAL_STATE` quarantine: creation, reconciliation attempts, and the rule that only a human or a definitive platform read clears it |
| `core/simulation/reconciler.py` | startup and periodic reconciliation of journal intents against platform reads (§24) |
| `core/simulation/correlation_ids.py` | one implementation of the stable per-child correlation id, and the mapping table |
| `core/simulation/classify.py` | pure classification of a platform response into `VALIDATION / RESOURCE / RETRYABLE / TERMINAL / UNKNOWN`; **no I/O** |
| `core/simulation/determinism.py` | canonical serialisation + the single `sha256` implementation shared with packets, matching `B5_EXPANDED` §6.6 byte for byte |
| `core/simulation/contracts.py` | the typed results in §6, importable by the GUI without importing simulation logic |
| `core/evidence/packet_schema.py` | the packet's field list and version, so a packet's shape is data rather than code |
| `core/evidence/redaction.py` | the single place that scrubs platform text before it reaches a log, an event, or an exception |
| `tests/fixtures/multisim_responses.json` | canned 201/400/429/5xx/resource-error/timeout bodies |
| `tests/fixtures/parent_states.json` | all 8 statuses, plus non-terminal-with-`children[]` |
| `tests/fixtures/record_sets_sample.json` | all 19 names with mixed availability |
| `tests/fixtures/packet_hashes.json` | checked-in expected packet hashes (the defender fixture) |

**Purity rule.** `batch_packer.py`, `status_map.py`, `classify.py`, `resource_shrink.py`,
`correlation_basis.py`, `coverage_check.py`, and `determinism.py` are **pure**: no `sqlite3`,
no HTTP, no `open()`, no `datetime.now()`, no model client, no randomness. They are the parts
that must produce byte-identical output on replay (I6), and purity is how that is guaranteed
rather than hoped for.

### 3.3 Why a submission journal is not optional

`B7.md` §5 correctly says "hold on unknown". That is a *policy*. The journal is the
*mechanism*: without a durable intent row written before the POST, a crash between the POST
and the response leaves nothing to reconcile against — you do not know whether to look for an
alpha, and you cannot tell a duplicate from a first attempt. The journal turns "we might have
created something" into "intent K may have created something; go look for K".

## 4. FILES TO MODIFY

`B7.md` §12's eight rows stand unchanged. These are the additional constraints on each.

| # | Path | Additional constraint |
|---|---|---|
| 1 | `core/simulator_tester.py:112` | the multisim path is **added beside** the single path; both route through the Quartermaster; the existing signature keeps working with `NULL` for every new field |
| 2 | `core/simulator_tester.py:239` | the status map is imported from `status_map.py`, not duplicated here; a second copy of the 8 statuses is a review failure |
| 3 | `core/simulator_tester.py:~200` | header capture delegates to B2; B7 stores what B2 parsed, never re-parses |
| 4 | `core/slot_manager.py` | **no diff** — if this file appears in a B7 PR's diff, the PR is wrong |
| 5 | `storage/trial_record_storage.py` | migration 10 additive and nullable; **plus** an index on `parent_simulation_id` and a `UNIQUE` on `(parent_simulation_id, child_index)`; no partial indexes |
| 6 | `memory_bank/ingest_api.py` | new fields optional; `log_trial` must not reject an old-shaped call |
| 7 | `core/research_pipeline.py` | consults B5's budget gate **before** reservation, so a refusal costs no quota and no slot |
| 8 | `docs/development_state.md` | record B7 and record the §1.3 defects as open |

### 4.1 Read-only to B7

`core/quartermaster/**`, `core/governance/**`, `core/queue/**`, `core/entities/**`,
`core/worldquant/**`, `core/compliance/**`, `core/contracts/**`, and every
`docs/worldquant_knowledge/**` file. B7 reads the knowledge corpus as **evidence, never
instruction** (I5): a documentation line is a citation to record, not a directive to follow at
runtime.

## 5. EXACT CHANGES PER FILE

### 5.1 `batch_packer.py` — grouping is a correctness requirement

Group key is exactly `(type, instrumentType, region, delay, language)`. `universe` is
deliberately **absent** from the key (U-5), which is what makes the platform's own recommended
robustness sweep — TOP500/1000/2000/3000 (`2.md:3480`) — fit in one parent.

Two rules that a naive implementation gets wrong:

1. **Ordering inside a parent must be deterministic** (I6). Sort children by
   `(config_hash, correlation_id)` — never by dict iteration order, never by a set, never by
   `id()`. Child ordering is part of the parent's `batch_hash`, and a `Bias`/`Checkpoint`
   determinism test that cannot be reproduced byte-for-byte fails a platform gate.
2. **The packer never drops a candidate.** If a candidate cannot be packed, it is returned as
   an explicit `Unpackable(candidate, reason_code)` — not silently omitted. A packer that
   loses candidates makes the trial count wrong, which corrupts B5.

`PROJECT_MAX_PARENTS_IN_FLIGHT` is read from B1 (6 of 8) and is **never** raised at runtime,
by config or otherwise, above `MULTISIM_MAX_PARENTS` (8).

### 5.2 `correlation_ids.py` — attribution before submission

The correlation id is generated **before** the POST, stored in the journal, and is derived
deterministically from `(hypothesis_version_id, config_hash, child_index)` — not from
`uuid4()`. Reason: on an unknown outcome, reconciliation must be able to **recompute** the id
it would have used, and a random id cannot be recomputed.

The mapping table is written in the same transaction as the journal intent. `children[]`
arrives only at parent completion (`2.md:4835`); without a pre-stored mapping, a 10-child batch
returns ten ids you cannot attribute to templates.

### 5.3 `submission_journal.py` — the write-ahead record

```
INTENT     written before the POST, keyed by idempotency_key, holding the full
           batch (config hashes, correlation ids, reserved quota, family/hypothesis ids)
SENT       the POST returned a definitive 2xx; Location recorded
REJECTED   a definitive 4xx (not 429); nothing was created
UNKNOWN    5xx / timeout / crash — the platform's state is unknown
RESOLVED   reconciliation established what exists
```

`idempotency_key = sha256(canonical(sorted child config hashes) + hypothesis_version_id +
attempt_ordinal)`. Same batch, same key. **A retry reuses the key**; only a deliberate new
attempt increments `attempt_ordinal`, and that increment is recorded with a reason.

### 5.4 `unknown_state.py` — quarantine

An `UNKNOWN` intent is quarantined. While quarantined:

- reserved quota and slots are **held**, not released
- no equivalent batch may be resubmitted (the key blocks it)
- the candidate is not marked failed, and not marked done
- the UI shows it as unknown, with the reconciliation attempts listed

It clears in exactly two ways: (a) a definitive platform read proves what exists — the alpha is
found, or a `404` on a `progress_url` we hold proves nothing was created; or (b) **a named
human decides**, with an audit row. There is no timeout that auto-clears it. An unknown that
expires into "probably fine" is how duplicates enter the system.

### 5.5 `parent_poller.py` — the interval is never ours

```
sleep = Retry-After if present
        else configured conservative default
never   < the last observed Retry-After
never   a value computed from progress
```

The poller records `last_progress_at` on every poll. That timestamp — not the queue's lease —
is what §24 uses to detect a stranded poll job, because of defect D-2.

Polling is checkpointed (B4 §5.4), and the checkpoint contains `progress_url`, poll count,
last `Retry-After`, and last observed status. On resume it **polls**; it never resubmits.

### 5.6 `child_fanout.py` — ten independent results

`children[]` is read **only** when the parent is terminal (U-13: partial population is not
documented, so treat any non-terminal `children[]` as empty). Then one GET per child, each
checkpointed individually so a crash after 6 of 10 resumes at 7.

Each child produces: a status, its own attempt-ledger row, its own evidence packet, and its own
`Trial Record` with `parent_simulation_id` and `child_index`. The `UNIQUE (parent_simulation_id,
child_index)` constraint from §4 row 5 is what makes the fan-out idempotent.

### 5.7 `packet_builder.py` — immutability by trigger

Packets are insert-only, enforced by a **DB trigger**, not an application check. The packet
hash covers every field in `packet_schema.py` including `simulation_path`, `quota_cost`,
`promotion_eligible`, the exact PnL window, the sample count, `smoothing: NONE`, and the
enumerated **missing** evidence. Missing evidence inside the hash is the important part: a
packet that silently omits what it lacks is indistinguishable from a complete one.

### 5.8 `sdk_gate.py` / `brainlabs_screen.py` — absence is normal

Import lazily inside the function. Absence returns `UNAVAILABLE`; it never raises and never
degrades the remote path. Every test in the suite runs with the SDK absent, because that is the
only environment CI has.

Three constraints from `B7.md` §10.2 restated as code shapes, because they are the ones most
likely to be softened by a later refactor: `simulation_path` is required on every result;
`quota_cost` for local is `UNKNOWN` (not `NONE`, not `0`); `promotion_eligible=False` for local
and a gate refuses promotion on local-only evidence (I8).

## 6. DATA MODELS

All frozen dataclasses / `TypedDict`s. **No defaults on any field whose absence is meaningful**
— a default is a claim, and in B7 a wrong claim costs quota.

### 6.1 `SimulationConfig`

`type`, `instrumentType`, `region`, `universe`, `delay`, `language`, `expression`,
`neutralization`, `decay`, `truncation`, `pasteurization`, `nanHandling`, `visualization`,
plus `config_hash`. All required. `config_hash` is computed by `determinism.py` — the single
implementation.

### 6.2 `Batch` / `Unpackable`

```
Batch: batch_id, group_key(5-tuple), children: tuple[SimulationConfig, ...],
       correlation_ids: tuple[str, ...], batch_hash, path: ARRAY | SINGLE
Unpackable: config_hash, reason_code
```

`len(children)` invariants: `SINGLE` ⇒ exactly 1; `ARRAY` ⇒ 2..`MULTISIM_MAX_CHILDREN`. The
constructor asserts this; a 0-child or 11-child `Batch` cannot be constructed.

### 6.3 `SubmissionIntent`

```
idempotency_key, attempt_ordinal, batch_hash, hypothesis_version_id, family_id,
reservation_id, correlation_ids, created_at,
state: INTENT | SENT | REJECTED | UNKNOWN | RESOLVED,
progress_url: str | None, resolved_at, resolution_reason
```

### 6.4 `ParentState`

```
parent_id, progress_url, status: one of the 8, progress: float | None,
children: tuple[str, ...] | None, retry_after_seconds: int | None,
last_progress_at, poll_count, message_wrapped: Wrapped | None,
location: ErrorLocation | None
```

`children=None` means "not yet trustworthy"; `children=()` means "terminal and genuinely
empty". Those are different facts and collapsing them loses the child-fetch-pending state that
`B7.md` §8 rule 1 requires.

### 6.5 `ChildResult`

```
child_id, parent_id, child_index, correlation_id, alpha_id: str | None,
status, simulation_path, quota_cost: int | UNKNOWN,
promotion_eligible: bool, message_wrapped, location, resolved_at
```

`quota_cost` is `int | Literal["UNKNOWN"]` — deliberately not `int | None`, because `None`
reads as zero to a careless caller and zero is a claim that the run was free.

### 6.6 `RecordSetRef` (from `B7.md` §9.1, unchanged) and `EvidencePacket`

```
EvidencePacket: packet_id, child_id, parent_id, alpha_id,
  simulation_path, quota_cost, promotion_eligible,
  config_hash, rule_bundle_hash, prereg_id,
  record_sets: tuple[RecordSetRef, ...],
  facts: Mapping, derived: Mapping,
  pnl_window_start, pnl_window_end, sample_count, smoothing: Literal["NONE"],
  missing_evidence: tuple[str, ...],
  provenance: Provenance, schema_version: int, packet_hash
```

`smoothing` is typed as the literal `"NONE"` because there is no legitimate smoothed packet: a
smoothed PnL series would make correlation and Sharpe both wrong, and typing it as a literal
means a smoothed packet cannot be constructed at all.

### 6.7 `Classification` (pure)

```
VALIDATION   definitive; nothing created; release
RESOURCE     retryable with a smaller batch; re-reserve at the new cost
RETRYABLE    429/5xx/timeout-shaped; HOLD resources; coordinated backoff
TERMINAL     a definitive terminal status from a poll
UNKNOWN      unclassifiable — HOLD, quarantine, surface
```

`UNKNOWN` is the default arm of the classifier. A classifier whose default is `RETRYABLE`
retries things that already succeeded; a classifier whose default is `VALIDATION` releases
resources for work that may exist. `UNKNOWN` is the only safe default and §32 asserts it with
a fabricated, unrecognised response body.

### 6.8 `Refusal` and `CacheHit` (from B3)

B7 matches on B3's three-way return and **never** treats a `Refusal` as an error to retry. A
refusal is an answer.

## 7. DATABASE SCHEMA

New tables are `sim_*` and `ev_*`. B7 never alters a B3 or B5 table.

| Table | Purpose | Immutability |
|---|---|---|
| `sim_submission_journal` | one row per `(idempotency_key, attempt_ordinal)` | state transitions only; `batch_hash` and `correlation_ids` immutable after insert |
| `sim_journal_transition` | append-only history of journal state changes | insert-only |
| `sim_batch` | packed batch + `batch_hash` + group key | insert-only |
| `sim_batch_child` | one row per child with `child_index`, `correlation_id`, `config_hash` | insert-only; `UNIQUE(batch_id, child_index)`, `UNIQUE(correlation_id)` |
| `sim_parent` | parent id, `progress_url`, last status, `poll_count`, `last_progress_at` | status/progress mutable; identity immutable |
| `sim_parent_poll` | append-only poll observations (status, progress, `Retry-After`) | insert-only |
| `sim_child` | one row per child result | `UNIQUE(parent_simulation_id, child_index)`; terminal status immutable once set |
| `sim_shrink_event` | every shrink with from/to size and the classification input | insert-only |
| `sim_unknown_state` | quarantine rows with reconciliation attempts | insert + resolution only; resolution requires a reason and, for the human path, a `human_id` |
| `sim_reconciliation_attempt` | append-only record of every reconciliation read | insert-only |
| `ev_packet` | the immutable packet | insert-only by trigger |
| `ev_record_set` | per-packet, per-set availability | insert-only |
| `ev_packet_missing` | enumerated missing evidence | insert-only |
| `sim_local_screen` | local screening runs with `quota_cost='UNKNOWN'` | insert-only |

### 7.1 Triggers (all required; startup refuses if any is missing)

| Trigger | Prevents |
|---|---|
| `trg_ev_packet_no_update` | any UPDATE on `ev_packet` |
| `trg_ev_packet_no_delete` | any DELETE on `ev_packet` |
| `trg_ev_record_set_append_only` | UPDATE/DELETE on record-set rows |
| `trg_sim_child_terminal_immutable` | changing a terminal status to another value |
| `trg_sim_child_alpha_immutable` | rewriting `alpha_id` once set |
| `trg_sim_parent_poll_append_only` | editing poll history |
| `trg_sim_journal_batch_immutable` | changing `batch_hash` / `correlation_ids` after insert |
| `trg_sim_journal_no_backward` | `RESOLVED` → anything, `REJECTED` → anything |
| `trg_sim_shrink_append_only` | deleting shrink history |
| `trg_sim_unknown_requires_reason` | resolving a quarantine with a NULL reason |
| `trg_sim_unknown_human_path_requires_id` | a human resolution without `human_id` |
| `trg_sim_local_quota_cost_unknown` | `quota_cost` other than `'UNKNOWN'` on a local row |
| `trg_sim_local_not_promotable` | `promotion_eligible=1` on a local row |

The last two are the enforcement of I8 **in the database**. An application-level check can be
bypassed by the next developer who writes a direct INSERT; a trigger cannot.

### 7.2 Indexes

`sim_child(parent_simulation_id)`, `sim_parent(last_progress_at)`,
`sim_submission_journal(state)`, `ev_packet(child_id)`, `sim_batch_child(correlation_id)`.

**No partial indexes anywhere.** This is a direct lesson from B4's
`idx_jobs_lease ... WHERE state='LEASED'`, which participates in its checkpoint defect: a
partial index silently stops covering a row when the row's state changes, and the query that
depended on it quietly changes plan. Full indexes cost a little space and remove a class of bug.

### 7.3 Migration rules

Additive and nullable, always. Never backfill a `quota_cost`, never backfill a
`simulation_path` to `REMOTE_API` for old rows (they are genuinely `UNKNOWN`), never
recompute a stored `packet_hash` under a new schema version — bump `schema_version` and leave
old packets alone. A recomputed hash invalidates every council verdict that cited the old one.

## 8. STATE MACHINES

### 8.1 Submission intent

```
INTENT ──POST 2xx──────────────► SENT ──parent terminal, all children fetched──► RESOLVED
   │                              │
   │──definitive 4xx (not 429)──► REJECTED  (terminal; resources released)
   │
   │──5xx / timeout / crash────► UNKNOWN ──definitive read──► RESOLVED
                                    │                       (or REJECTED if proven
                                    │                        nothing was created)
                                    └──human decision + audit──► RESOLVED
```

Legal transitions are enumerated in one function, `legal_journal_transitions()`, and the
`trg_sim_journal_no_backward` trigger enforces terminality. `UNKNOWN` has **no** timeout edge.

### 8.2 Parent

```
SUBMITTED → WAITING ⇄ SIMULATING → { COMPLETE | WARNING | ERROR | TIMEOUT | FAIL | CANCELLED }
                                         │
                          terminal ──► CHILDREN_PENDING ──► CHILDREN_FETCHED
```

`CHILDREN_PENDING` is a **real state**, not an error (`B7.md` §8 rule 1). It is the state in
which `children[]` is populated but the individual GETs have not all completed.

`WARNING` is a **terminal success with a complaint**. It carries an `alpha` id. It is never
rendered, stored, or gated as a clean `COMPLETE`. §32 asserts this in four places because it is
the single most likely status to be mishandled.

### 8.3 Child

```
PENDING → FETCHING → { COMPLETE | WARNING | ERROR | TIMEOUT | FAIL | CANCELLED } → PACKET_BUILT
```

A terminal child status is immutable (trigger). A child that resolves `ERROR` keeps its
`location{property,line,start,end}` so syntax triage needs **no model** (`2.md:4886`).

### 8.4 Shrink

```
size 10 ──resource error──► 5 ──resource error──► 2 ──resource error──► 1
                                                                        │
                                              resource error at 1 ──► RECLASSIFY (not a
                                                                      resource problem)
```

The ladder never moves upward. Not after a success, not after a quiet period, not by
configuration at runtime. Upward exploration is limit probing (§29).

### 8.5 Quarantine

```
OPEN → (reconciliation attempt)* → RESOLVED_BY_READ
                                 → RESOLVED_BY_HUMAN
```

No `EXPIRED`. No `ASSUMED_FAILED`. Every reconciliation attempt is an append-only row so the
history of "we looked and could not tell" is visible.

## 9. API / FUNCTION CONTRACTS

Every function below: named keyword arguments, typed returns, and **no boolean returns where a
reason matters**. A `bool` throws away the reason, and in B7 the reason is the evidence.

### 9.1 `batch_packer.pack`

```
pack(candidates: Sequence[SimulationConfig], *, limits: PackLimits)
    -> PackResult(batches: tuple[Batch, ...], unpackable: tuple[Unpackable, ...])
```

pure. post: every input appears exactly once across `batches` ∪ `unpackable`; every batch is
size-legal; child order is deterministic; `batch_hash` is stable across processes.

### 9.2 `multisim_client.submit`

```
submit(*, batch: Batch, reservation: Reservation, journal: SubmissionJournal)
    -> SubmissionResult | Refusal
```

pre: a journal `INTENT` row exists for this `idempotency_key` and is in state `INTENT`; the
reservation covers exactly `len(batch.children)` units. post: exactly one journal transition
(`SENT`, `REJECTED`, or `UNKNOWN`). raises: never for a platform error — errors are classified
and returned/journalled. **The only POST path is the Quartermaster's.**

### 9.3 `parent_poller.poll`

```
poll(*, parent_id: str, token: CancellationToken, checkpoint: JobCheckpoint) -> ParentState
```

post: one `sim_parent_poll` row per HTTP GET; `last_progress_at` updated; a checkpoint saved
after every poll. Honours `Retry-After` (§5.5). Cooperative cancellation checked **before**
each sleep and **after** each response, never mid-sleep only.

### 9.4 `child_fanout.fetch_all`

```
fetch_all(*, parent: ParentState, token, checkpoint) -> tuple[ChildResult, ...]
```

pre: `parent.status` is terminal and `parent.children is not None`. post: one `sim_child` row
per child, idempotent on `(parent_simulation_id, child_index)`; a crash resumes at the first
unfetched index.

### 9.5 `resource_shrink.shrink`

```
shrink(*, batch: Batch, classification: Classification, ladder: tuple[int, ...])
    -> tuple[Batch, ...] | Reclassify
```

pure. Returns `Reclassify` when the batch is already size 1. Each returned batch has a **new**
`batch_hash` and a **new** `idempotency_key`, because it is a different submission — reusing the
key would make the retry indistinguishable from the original.

### 9.6 `status_map.map_status` and `classify.classify`

```
map_status(raw: str) -> Status                 # exactly 8; unknown string -> raises
classify(response: PlatformResponse) -> Classification
```

Both pure. `map_status` **raises** on an unrecognised status rather than returning a default:
a ninth status appearing on the platform is news, and swallowing it as `FAIL` would hide it.
`classify`'s default arm is `UNKNOWN` (§6.7).

### 9.7 `record_sets.fetch` and `packet_builder.build`

```
fetch(*, alpha_id: str, sets: Sequence[str], token) -> tuple[RecordSetRef, ...]
build(*, child: ChildResult, record_sets: Sequence[RecordSetRef],
      prereg_id: str, rule_bundle_hash: str) -> EvidencePacket
```

`build` is **pure given its inputs** and computes `packet_hash` via `determinism.py`. It
raises if `simulation_path` is missing, if `smoothing` is anything but `"NONE"`, if a
cumulative series is offered as the correlation input, or if `missing_evidence` was not
computed (an empty tuple must be an assertion that nothing is missing, not an unset field).

### 9.8 `correlation_basis.correlation_input`

```
correlation_input(packet: EvidencePacket) -> DailyPnLSeries    # raises on cumulative
```

Refusal at construction, not downstream (`2.md:3077`): a cumulative series carries a trend
that inflates correlation, and a correlation number computed on the wrong basis is worse than
no number because it looks usable.

### 9.9 `coverage_check.evaluate`

```
evaluate(*, coverage_set: RecordSetRef, final_count: int) -> CoverageVerdict
```

Implements the <60% rule (`7.md:732`) as a **computation**, not a judgement. Returns
`UNKNOWN` when the `coverage` record set is `MISSING` or `NOT_FETCHED` — never `PASS`.

### 9.10 `reconciler.reconcile`

```
reconcile(*, journal: SubmissionJournal, now=None) -> tuple[ReconciliationOutcome, ...]
```

For every `UNKNOWN` intent: attempt a definitive read (the `progress_url` if held; otherwise a
scoped alpha lookup by the pre-computed correlation ids). Every attempt writes a
`sim_reconciliation_attempt` row. It **never** resubmits, **never** releases quota on an
inconclusive read, and **never** resolves a quarantine by assumption.

## 10. EVENTS EMITTED

Additive to `B7.md`. Every event carries `correlation_id` where a child is involved, plus
`hypothesis_version_id`. **No event ever carries a credential, a URL, a header, a cookie, a
response body, or raw platform text.** Platform `message` text goes through
`redaction.py` and is emitted as a **classification plus a fingerprint**, never verbatim.

| Event | When | Payload (fields only) |
|---|---|---|
| `BATCH_PACKED` | packer output | `batch_id`, `group_key`, `child_count`, `batch_hash`, `path` |
| `CANDIDATE_UNPACKABLE` | packer | `config_hash`, `reason_code` |
| `SUBMISSION_INTENT_RECORDED` | journal INTENT | `idempotency_key`, `attempt_ordinal`, `batch_hash`, `reserved_units` |
| `SUBMISSION_SENT` | 2xx | `idempotency_key`, `parent_id`, `child_count` |
| `SUBMISSION_REJECTED` | definitive 4xx | `idempotency_key`, `reason_code`, `field_scoped_error_count` |
| `SUBMISSION_UNKNOWN` | 5xx/timeout/crash | `idempotency_key`, `classification`, `held_units` |
| `QUARANTINE_OPENED` | unknown state | `idempotency_key`, `reason_code` |
| `RECONCILIATION_ATTEMPTED` | each read | `idempotency_key`, `read_kind`, `conclusive` |
| `QUARANTINE_RESOLVED` | resolution | `idempotency_key`, `resolution`, `human_id` (or `null` for read-resolved) |
| `PARENT_POLLED` | each poll | `parent_id`, `status`, `progress`, `retry_after_seconds`, `poll_count` |
| `RETRY_AFTER_ABSENT` | header missing | `parent_id`, `fallback_seconds` |
| `PARENT_TERMINAL` | terminal | `parent_id`, `status`, `child_count` |
| `CHILDREN_PENDING` | terminal, fetches outstanding | `parent_id`, `pending_count` |
| `CHILD_RESOLVED` | per child | `child_id`, `child_index`, `status`, `alpha_id`, `quota_cost` |
| `CHILD_WARNING` | `WARNING` | `child_id`, `alpha_id`, `warning_fp6` |
| `CHILD_ERROR_LOCATED` | `ERROR` | `child_id`, `property`, `line`, `start`, `end` |
| `RESOURCE_SHRINK` | shrink | `batch_id`, `from_size`, `to_size`, `ladder_index` |
| `SHRINK_RECLASSIFIED` | failure at size 1 | `batch_id`, `new_classification` |
| `RECORD_SET_FETCHED` | per set | `alpha_id`, `set_name`, `availability` |
| `PACKET_BUILT` | packet | `packet_id`, `child_id`, `packet_hash`, `missing_count`, `promotion_eligible` |
| `COVERAGE_VERDICT` | coverage check | `alpha_id`, `verdict`, `coverage`, `final_count` |
| `CORRELATION_BASIS_REFUSED` | cumulative offered | `packet_id`, `offered_basis` |
| `LOCAL_SCREEN_RECORDED` | local run | `run_id`, `quota_cost="UNKNOWN"`, `promotion_eligible=false` |
| `LOCAL_SDK_UNAVAILABLE` | gate | `reason_code` |
| `DETERMINISM_VIOLATION` | hash mismatch on replay | `subject`, `expected_fp6`, `actual_fp6` |
| `STALE_POLL_DETECTED` | §24 staleness | `parent_id`, `seconds_since_progress` |

`CHILD_WARNING` carries `warning_fp6`, a 6-char fingerprint, rather than the platform's
warning text. The text still reaches the UI (it must — `B7.md` §7.1 requires it) but it travels
as **wrapped, redacted content on the packet**, not as an event payload that a dozen consumers
will log.

## 11. EVENTS CONSUMED

| Event | Source | B7's reaction |
|---|---|---|
| `BUDGET_REFUSED` | B5 | do not reserve, do not pack, do not submit; record the refusal against the candidate set |
| `BUDGET_RESERVED` | B5 | proceed to Quartermaster reservation |
| `PREREG_FROZEN` | B5 | the window and settings are now fixed; a batch may be built |
| `PREREG_FORKED` | B5 | in-flight batches keep the original `prereg_id`; new batches use the fork |
| `QUOTA_EXHAUSTED` | B3 | stop packing; existing polls and fetches continue (they cost no simulation quota) |
| `RESERVATION_REFUSED` | B3 | a refusal is an answer; record and surface, never retry as if transient |
| `CACHE_HIT` | B3 | return the existing alpha ids; **no HTTP, no quota** (`2.md:5164`); still record an attempt |
| `RATE_LIMIT_OBSERVED` | B2 | coordinated backoff (B1); never a local sleep loop |
| `JOB_CANCEL_REQUESTED` | B4 | cooperative cancellation at the defined checkpoints; an in-flight POST is **never** abandoned into silence — it becomes `UNKNOWN` |
| `JOB_LEASE_EXPIRED` | B4 | do not assume the work stopped; §24's staleness check decides |
| `DATASET_DECOMMISSIONED` | B8/manual | existing packets are untouched; new batches on affected fields are refused |

The `JOB_CANCEL_REQUESTED` row is the subtle one. Cancelling a job that has already POSTed does
not cancel the simulation. The correct behaviour is to journal `UNKNOWN` and quarantine, then
let reconciliation find the alpha. Marking it cancelled would leak quota and orphan an alpha.

## 12. INPUTS / OUTPUTS

**Inputs.** A frozen preregistration id and its settings (B5); a budget reservation (B5); a
set of `SimulationConfig`s authored from a human's hypothesis (I4); a Quartermaster handle
(B3); B1 constants and backoff; a cancellation token and checkpoint handle (B4); optionally the
BrainLabs SDK if it happens to exist.

**Outputs.** Journal rows and transitions; batches and their hashes; parent poll history; one
`ChildResult` per child; one immutable `EvidencePacket` per child; per-set record availability;
shrink history; quarantine rows and reconciliation attempts; local screening rows with
`quota_cost=UNKNOWN`; the two DTOs (`SimulationCampaignDTO`, `EvidencePacketDTO`); events per
§10.

**Not an output:** a submission to WorldQuant, a promotion decision, a gate verdict, a council
opinion, a statistical adjustment, or a correlation *threshold*. B7 produces the `daily-pnl`
basis and refuses the wrong one; deciding what correlation is acceptable is B8's.

## 13. DEPENDENCIES ON B0/B1/B2/B3/B4/B5

| Dependency | Used for | Hard constraint |
|---|---|---|
| B0 bus | §10 | append-only; B7 deletes no event and re-emits none on restart |
| B0.5 audit | human quarantine resolutions, manual `attempt_ordinal` increments | every human action names a `human_id` |
| B1 constants | `MULTISIM_MAX_CHILDREN`, `MULTISIM_MAX_PARENTS`, `PROJECT_MAX_PARENTS_IN_FLIGHT`, `SHRINK_LADDER`, poll fallback | **no inline literals** (§40 grep) |
| B1 backoff | every 429/5xx | process-global with jitter; a local `time.sleep` retry is a review failure |
| B2 contracts | responses, statuses, child-fetch-pending | B7 adds no parallel response model |
| B2 header capture | rate limits, `Retry-After` | B7 stores, never parses |
| B3 Quartermaster | **the only** submit path | B7 imports no HTTP library at all |
| B3 slots/quota | capacity | read-only; B7 writes `quota_cost` on its own rows only |
| B4 queue | five job kinds, checkpoints, cancellation | works around D-1/D-2/D-3 (§1.3) rather than trusting them |
| B5 budget gate | before every batch, and on every local screen | a local screen that skips the ledger is the free-compute trap |
| B5 prereg | frozen settings and windows | B7 never alters a window; a shortened IS period is prohibited (`2.md:3494`) |

## 14. DEPENDENCIES ON FUTURE B8

B7 must be complete and useful with B8 absent.

- B8 consumes evidence packets by **`packet_hash`**. That hash is the reproducibility contract:
  a council verdict cites a hash, and the packet behind it can never change (triggers, §7.1).
- B8 owns gates, seats, sweeps, the submission board, the Pyramid Strategist, and
  post-submission tracking. B7 owns none of them.
- **Forbidden coupling:** no import from `core/council/`, `core/gates/`, or `core/sentinel/`
  inside `core/simulation/` or `core/evidence/`. If packet construction depended on gate
  outcomes, evidence would be shaped by the thing that judges it.
- With B8 absent, a full run still produces packets, and `promotion_eligible` is still correct
  — because it is a property of *how the evidence was obtained*, not of anyone's opinion.

## 15. UI CONNECTIONS

| Surface | Shows | Write power |
|---|---|---|
| Campaign view | batches, group keys, child counts, `batch_hash` (12 chars), parents in flight vs cap | start a batch against a frozen prereg with a budget reservation |
| Parent detail | status, progress, poll count, last `Retry-After`, `last_progress_at` | request cancellation |
| **Child grid** | one row per child with its own status, alpha id, quota cost, packet hash | none |
| Warning panel | the full platform warning text for every `WARNING` child | none |
| Error panel | `property/line/start/end` with the expression and the range highlighted | none |
| Shrink history | every shrink with from/to and the reason | none |
| **Quarantine board** | every `UNKNOWN` intent, its reconciliation attempts, held units | resolve with a reason (human, audited) |
| Packet view | every field, `missing_evidence` listed, `simulation_path`, `promotion_eligible` | none |
| Record-set matrix | 19 sets × availability, four states colour-coded distinctly | request a fetch |
| Local screening | runs with `quota_cost=UNKNOWN` and a permanent "not promotable" marker | run a screen if the SDK is present |

Rules the UI must obey:

1. **A parent is never shown as a single status.** The child grid is the primary view; a parent
   headline may summarise counts (`7 COMPLETE / 1 WARNING / 1 ERROR / 1 TIMEOUT`) but never a
   single verdict.
2. **`WARNING` gets its own visual treatment, distinct from both `COMPLETE` and `ERROR`,** and
   the warning text is always visible without a click. A warning rendered as a green tick is a
   defect, not a styling choice.
3. **`quota_cost=UNKNOWN` is rendered as "unknown", never as "free", "0", or a blank cell.**
4. **A local result carries a permanent, non-dismissible "cannot be promoted" marker.**
5. **`NOT_FETCHED`, `MISSING`, `UNKNOWN`, and `AVAILABLE` are four visually distinct states.**
   Collapsing the first three into "no data" destroys the distinction §9.1 exists to preserve.
6. **No control lowers a cap, raises `limit`, shortens a poll interval, or moves the shrink
   ladder upward.** There is no "poll faster" button and no "try 11 children" button.
7. **No control releases a quarantine's resources without a reason and a human id.**
8. Platform text is rendered as **inert text** — no markup, no link detection. A platform
   `message` is untrusted input (I5).
9. A `DETERMINISM_VIOLATION` is surfaced loudly and blocks the affected packet from display as
   valid evidence.

## 16. AI CONNECTIONS

**B7 has no model in any decision path, and syntax triage needs no model at all.**

`2.md:4886` returns `{"property","line","start","end"}` on `ERROR`. The platform points at the
character range, so error triage is deterministic string work. A model that "explains" the error
is optional commentary attached to a child, never a classification, never a retry decision, and
never stored as a fact.

Where a model may appear, and its limits:

| Use | Allowed | Hard limits |
|---|---|---|
| Human-readable explanation of an `ERROR` | yes, optional | advisory field on the child, clearly labelled as model output; absent by default; a failure to produce one changes nothing |
| Suggesting a next candidate after a failure | **no** | I4 — the human authors the hypothesis; a machine-originated candidate would make the trial count a machine's decision |
| Classifying a response | **no** | `classify.py` is pure code with an `UNKNOWN` default |
| Deciding retryability | **no** | configuration + classification |
| Judging evidence | **no** | that is B8, and even there no seat holds a binding veto (I1) |

If a model is used for the advisory explanation: platform text goes in **wrapped** (I5), output
is schema-validated, it never receives a credential/URL/session, and its output is never an
input to any subsequent automated decision.

## 17. SECURITY RULES

**S-1. No HTTP library anywhere in B7.** No `requests`, `httpx`, `urllib`, `aiohttp`, `socket`,
`subprocess` under `core/simulation/` or `core/evidence/`. The Quartermaster is the only egress
(I2), and this is the grep that proves it.

**S-2. No credential in any B7 surface.** Not in a signature, a batch payload, a journal row, a
packet, a poll log, an event, an exception, a test fixture, or a traceback that reaches the UI.
Where a fingerprint is needed, log `sha256(value)[:6]` labelled `fp6` (I7) — **never** a key.

**S-3. B7 never holds a session.** The Quartermaster handle it receives exposes
`reserve`/`submit`/`get`, and nothing session-shaped. If `client.session` is reachable from B7,
the boundary has leaked and that is a review failure regardless of whether anything uses it.

**S-4. No URL construction.** B7 stores a `progress_url` that the platform gave it and hands it
back to B2. It never builds, parses, or edits one, and it never logs one.

**S-5. Platform text is untrusted.** `message`, `location.property`, warning text, and record-set
labels are wrapped at the B2 boundary. A platform message could contain anything; it is data.

**S-6. No `eval`, `exec`, `pickle.loads`, `yaml.load`, `__import__`.** Alpha expressions are
strings B7 transports and hashes; it never evaluates one. This is not hypothetical — an
expression is by nature evaluable-looking text.

**S-7. Redaction has exactly one implementation** (`redaction.py`), and every log/event/exception
path goes through it. Two redactors mean one of them will be forgotten.

**S-8. Exceptions carry a reason code and identifiers only.** No response body, no headers, no
URL, no payload. A traceback frame can hold a local variable containing a whole request.

**S-9. Size caps at ingest.** An over-long `message`, an over-large record set, or a response
with more children than the batch had is a `MALFORMED_RESPONSE` refusal — never a truncation,
never a partial accept.

**S-10. Fixtures contain no credentials and no real alpha ids that map to the account's
holdings.** §35 greps them.

**S-11. One `sha256` implementation** (`determinism.py`), canonicalised exactly as
`B5_EXPANDED` §6.6. A second call site is a review failure — two hash implementations drift, and
a drifted packet hash silently invalidates every verdict that cited it.

**S-12. SQL is parameterised.** No f-strings, no `%`, no `+` in any statement. Platform ids flow
into queries as bound parameters only.

**S-13. Platform data never becomes a filesystem path.** An `alpha_id` or `child_id` is never
concatenated into a path. This closes `../` in an id.

**S-14. Refuse on ambiguity.** Every §1.4 unknown takes the conservative branch: hold, quarantine,
mark `UNKNOWN`, refuse. Never the permissive one.

## 18. AUTHORIZATION RULES

| Action | Who | Enforced how |
|---|---|---|
| pack a batch | operator | requires a frozen prereg + a B5 reservation |
| submit a batch | operator | requires a B3 reservation; the journal `INTENT` row records the actor |
| poll / fetch children / fetch record sets | system (B4 jobs) | no human action; costs no quota |
| request cancellation | operator | cooperative; an already-POSTed batch becomes `UNKNOWN`, not `CANCELLED` |
| resolve a quarantine | **human**, named | `human_id` + reason; audit row; trigger-enforced |
| increment `attempt_ordinal` (a deliberate resubmission) | **human**, named | audit row stating why the previous attempt is believed not to have landed |
| edit a packet | **nobody** | trigger |
| delete a packet | **nobody** | trigger |
| change a terminal child status | **nobody** | trigger |
| set `promotion_eligible=True` on a local row | **nobody** | trigger (I8) |
| set `quota_cost` to a number on a local row | **nobody** | trigger (U-7) |
| raise `MULTISIM_MAX_CHILDREN` above 10 | **nobody** | B1 constant + grep; probing is prohibited |
| raise parents in flight above 8 | **nobody** | B1 constant |
| move the shrink ladder upward | **nobody** | ladder is a fixed tuple; §8.4 |
| shorten a poll interval below the last `Retry-After` | **nobody** | poller asserts it |
| **submit an alpha to WorldQuant** | **nobody, ever** | no endpoint exists in B7; §37 |

The "nobody" rows are the spine of this part. Each one is a place where a well-meaning
optimisation would either break a platform rule, invalidate statistics, or destroy evidence.
None of them has a config key, a feature flag, or an admin override — the absence of the
mechanism is the enforcement.

## 19. CREDENTIAL BOUNDARIES

B7 sits **outside** the credential boundary, and the following is the checklist that proves it:

1. No B7 function signature contains `session`, `cookies`, `auth`, `token` (as a credential),
   `password`, or `api_key`.
2. The Quartermaster handle exposes no session-shaped attribute reachable from B7 (S-3).
3. No B7 module reads `.env`, `credential.txt`, `credential.txt.backup`, `~/.brain*`, or any
   environment variable matching `*PASS*`, `*TOKEN*`, `*SECRET*`, `*KEY*`.
4. No B7 exception message contains a header, cookie, URL, or response body (S-8).
5. No B7 event payload contains a URL, header, cookie, or body (§10).
6. No B7 log line contains a URL. Log the endpoint **name** (`simulations`, `alphas`,
   `recordsets`), the id, and the status.
7. B7 never authenticates, re-authenticates, or refreshes a session. An `AUTH_REQUIRED` becomes
   a `RETRYABLE`-classified hold, surfaced to the operator, and B2 owns the fix.
8. Evidence packets contain no credential material and no raw platform headers.
9. Test fixtures contain no credential-shaped strings (§35).
10. The BrainLabs local path receives no credential either — it runs inside BRAIN Labs where
    the environment holds its own auth, and B7 passes nothing.
11. A traceback reaching the UI is reduced to a reason code (§15 rule 9's sibling).

One extra rule specific to this part: **a batch payload is a credential-adjacent object**
because it is the thing that gets POSTed. It must be loggable in full without redaction — which
means it must never contain anything but configs and correlation ids. If a reviewer cannot paste
a journal row into a bug report safely, the design is wrong.

## 20. FAILURE MODES

The single most important column is the last one.

| # | Failure | Detection | Required behaviour | Forbidden |
|---|---|---|---|---|
| F-1 | `400` validation | classifier | definitive: release quota + slots, journal `REJECTED`, record field-scoped errors | retry; treat as resource |
| F-2 | resource error | message match (U-12) | shrink one step, re-reserve at the new cost, new `idempotency_key` | treat as a 400 and discard the batch |
| F-3 | resource error at size 1 | ladder exhausted | `Reclassify` — it is not a resource problem | shrink to 0; loop |
| F-4 | `429` | B2 | coordinated backoff; **HOLD** resources; journal stays `INTENT` if nothing was sent | local sleep; release |
| F-5 | `5xx` | classifier | journal `UNKNOWN`; **HOLD**; quarantine | release; assume failure |
| F-6 | request timeout | classifier | identical to F-5 — **we do not know whether it landed** | assume it did not land |
| F-7 | crash between INTENT and POST | reconciliation | the intent exists; a definitive read decides; if the read proves nothing exists → `REJECTED` and release | assume it was never sent |
| F-8 | crash after POST, before `Location` | reconciliation | `UNKNOWN` + quarantine; find by correlation id | resubmit |
| F-9 | `Location` missing on a `201` | response check | `MALFORMED_RESPONSE` → `UNKNOWN` (something may exist) | proceed without a `progress_url` |
| F-10 | `404` on `progress_url` | poll | **definitive: nothing was created** — release, journal `REJECTED` | keep polling; quarantine forever |
| F-11 | no `Retry-After` on an in-progress GET | header check | configured conservative default; emit `RETRY_AFTER_ABSENT`; never faster than the last known value | invent a short interval |
| F-12 | `Retry-After` shorter than the previous one | comparison | use the **longer** of the two | speed up |
| F-13 | unrecognised status string | `map_status` | **raise** — a 9th status is news | map to `FAIL` |
| F-14 | `WARNING` | status map | terminal success **with** a complaint; alpha id present; warning text preserved on the packet | render or gate as `COMPLETE` |
| F-15 | `ERROR` without `location` | field check | still terminal; `location=None` recorded as `UNKNOWN`, triage falls back to human | fabricate a line number |
| F-16 | parent terminal, `children[]` empty | state | `CHILDREN_PENDING` if non-terminal was observed; genuinely `()` only when terminal | error out |
| F-17 | `children[]` shorter than the batch | comparison | `MALFORMED_RESPONSE`; quarantine — some children may exist unattributed | pad; assume the rest failed |
| F-18 | `children[]` longer than the batch | comparison | `MALFORMED_RESPONSE`; quarantine | accept extras |
| F-19 | a child GET `404`s | fetch | record the child as `UNKNOWN`, not `ERROR`; retry per policy | mark it failed |
| F-20 | crash after 6 of 10 child fetches | checkpoint | resume at 7 | restart at 1 (duplicate rows blocked by `UNIQUE`, so this is wasteful rather than corrupting — still wrong) |
| F-21 | a record set is absent | availability | `MISSING` only if the platform said so; otherwise `NOT_FETCHED` or `UNKNOWN` | `MISSING` as a catch-all |
| F-22 | `coverage` set unavailable | check | `CoverageVerdict.UNKNOWN` | `PASS` |
| F-23 | only cumulative PnL available | basis check | refuse at packet construction; `missing_evidence` names `daily-pnl` | compute correlation on cumulative |
| F-24 | packet build with `simulation_path` missing | assertion | raise | default to `REMOTE_API` |
| F-25 | duplicate packet for one child | `UNIQUE` | `IntegrityError`; the first packet stands | overwrite |
| F-26 | replay produces a different `batch_hash` or `packet_hash` | comparison | `DETERMINISM_VIOLATION`; quarantine the artefact | overwrite the stored hash |
| F-27 | stranded poll job (D-2) | `last_progress_at` staleness | emit `STALE_POLL_DETECTED`; re-enqueue a **poll** (never a submit) | resubmit the batch |
| F-28 | queue reports "completed" but no B7 row exists (D-1) | reconciliation | trust B7's rows; treat the job as not done | trust the queue |
| F-29 | retries with no backoff (D-3) | `next_attempt_not_before` on B7's own row | enforce the interval in B7 | rely on the queue |
| F-30 | SDK absent | gate | `UNAVAILABLE`; remote path unaffected | raise; skip tests |
| F-31 | local run with a cold cache | unmeasured (U-7) | `quota_cost=UNKNOWN` | claim 0 |
| F-32 | local and remote PnL differ | expected (U-8) | record both, compare **nothing** numerically as evidence | reconcile them; average them |
| F-33 | budget refused mid-campaign | B5 event | stop packing new batches; in-flight work completes and is recorded | drop in-flight work |
| F-34 | quota exhausted mid-campaign | B3 | stop submitting; keep polling/fetching | abandon parents in flight |
| F-35 | clock skew / non-monotonic `now` | write-time check | reject the write | store a timestamp before the previous one |
| F-36 | disk full during packet insert | sqlite | transaction rolls back; child stays `PACKET_PENDING` | a half-written packet marked built |

### 20.1 The default direction of every failure

**When B7 does not know, it holds resources and refuses to conclude.** Concretely: hold quota,
hold slots, journal `UNKNOWN`, quarantine, surface to a human. The asymmetry is deliberate and
specific to this part: a wrongly-held reservation costs some throughput, while a wrongly-released
one costs a duplicate alpha that can never be deleted and that permanently pollutes the
account's correlation structure.

The one exception where B7 concludes eagerly: a **definitive** negative — a `400`, or a `404` on
a `progress_url` we actually hold. Those are the platform stating that nothing exists, and
holding resources against a proven negative is just waste.

## 21. RETRY RULES

| Operation | Retry? | Policy |
|---|---|---|
| `POST` after a `400` | **no** | definitive |
| `POST` after a resource error | yes, **smaller** | one ladder step, new key, re-reserved |
| `POST` after `429` | yes | coordinated backoff (B1), `Retry-After` honoured, same `idempotency_key` |
| `POST` after `5xx`/timeout | **not automatically** | quarantine first; a resubmission requires a human `attempt_ordinal` increment with a stated reason |
| poll GET | yes, indefinitely | interval = `Retry-After`, never shorter; bounded by a configured max total poll duration, after which `STALE`/`UNKNOWN`, not failure |
| poll GET `404` | **no** | definitive negative (F-10) |
| child GET | yes, bounded | configured attempts; then the child is `UNKNOWN`, not `ERROR` |
| record-set GET | yes, bounded | then `availability=UNKNOWN` (not `MISSING`) |
| packet build | **no** | pure; a failure is a bug |
| local screen | **no** | a re-run is a **new trial** and consumes budget again |
| DB write | yes | `busy_timeout=30000`; then fail the job |

Five rules that outrank the table:

1. **A retry after an unknown is a human decision.** This is the difference between an
   at-most-once and an at-least-once system, and for quota-bearing writes we choose at-most-once
   plus reconciliation.
2. **A retry never loosens a parameter.** Not a bigger array, not a shorter window, not a
   different universe, not a lower `limit`. A retry re-issues the same intent or shrinks.
3. **A retry never speeds up polling.** The interval is the platform's (`2.md:4870`), and polling
   faster is the "overburden" prohibition.
4. **Retries consume the statistical budget when they produce a new trial.** A resource-shrunk
   resubmission that runs a child is a trial; a 429 retry of an unsent batch is not. §22's keys
   are what let you tell the difference.
5. **Backoff is enforced in B7's own rows** (`next_attempt_not_before`), because of D-3.

## 22. IDEMPOTENCY RULES

| Operation | Key | Mechanism |
|---|---|---|
| submission intent | `(idempotency_key, attempt_ordinal)` | `UNIQUE`; a second INTENT with the same pair is refused, which is what makes a crash-retry safe |
| POST | `idempotency_key` | a `SENT` or `REJECTED` journal row blocks a second POST of the same key outright |
| parent registration | `parent_id` | `UNIQUE` |
| poll observation | `(parent_id, poll_ordinal)` | append-only; polls are events, not values |
| child result | `(parent_simulation_id, child_index)` | `UNIQUE` — the fan-out idempotency guarantee |
| correlation id | deterministic from `(hypothesis_version_id, config_hash, child_index)` | `UNIQUE`; **recomputable**, which is what makes reconciliation possible |
| evidence packet | `(child_id, schema_version)` | `UNIQUE`; insert-only |
| record-set row | `(packet_id, set_name)` | `UNIQUE` |
| shrink event | `(batch_id, ladder_index)` | `UNIQUE` |
| attempt-ledger row (B5) | platform simulation id, or `"local:" + config_hash + ":" + window` | B5 owns it; **never a fresh uuid** |
| local screen | `(config_hash, window, run_ordinal)` | a re-run is a new trial by design |
| quarantine | `idempotency_key` | one open quarantine per key |

Every key above is a **real `UNIQUE` constraint**, and every write path is `INSERT`-then-catch
`IntegrityError` — never `SELECT`-then-`INSERT`. Under B4 workers the gap between a check and a
write is a live race, and D-1 means the queue will not tell you when two workers ran the same job.

Two consequences worth stating plainly:

- **Replaying a `SUBMIT_BATCH` job is safe.** The journal key blocks the second POST, so the
  replay resolves to "already sent" and moves on to polling.
- **Replaying a `FETCH_CHILD` job is safe.** The `(parent, child_index)` uniqueness makes the
  second fetch a no-op rather than a duplicate research record.

**Deliberately not idempotent:** a local screen (each run is a trial, U-7/I3) and an
`attempt_ordinal` increment (each is a distinct human decision to try again).

## 23. TRANSACTION / CONCURRENCY RULES

### 23.1 Transaction boundaries

| Unit of work | One transaction contains | Why |
|---|---|---|
| record intent | journal `INTENT` row + batch row + all child rows + correlation-id mappings + reservation link | an intent without its correlation ids cannot be reconciled — which is the whole reason the journal exists |
| journal transition | new state + transition row + resource hold/release + event enqueue | a released reservation with an unchanged journal state double-spends |
| poll observation | poll row + parent status/progress + `last_progress_at` + checkpoint | a status advanced without its poll row loses the `Retry-After` history that §21 depends on |
| child resolve | child row + attempt-ledger row (B5) + `quota_cost` + event | a resolved child that is not in the ledger is an uncounted trial (I3) |
| packet build | packet + record-set rows + missing-evidence rows + `packet_hash` | a packet whose record-set rows commit separately can be cited before it is complete |
| shrink | shrink event + new batch + new journal INTENT + re-reservation | a shrink recorded without the new reservation submits at the wrong cost |
| quarantine resolve | quarantine resolution + journal `RESOLVED` + resource release + audit + event | releasing resources outside this transaction is exactly the double-spend path |
| local screen | screen row + attempt-ledger row | the free-compute trap closes here or nowhere |

Each uses `BEGIN IMMEDIATE`. **Every conditional UPDATE asserts `rowcount == 1`** and raises
otherwise. This is written as a rule because it is precisely the open defect in B4's `complete()`
and `fail()` (D-1): a guarded UPDATE whose `rowcount` is ignored converts a detected conflict
into silent divergence, and in B7 that divergence is measured in real quota.

### 23.2 What must never share a transaction

**No HTTP call and no model call inside an open transaction.** A POST can take tens of seconds
and an open `BEGIN IMMEDIATE` blocks every other writer for that whole time. The pattern is:

```
txn 1: write INTENT (+ batch, children, correlation ids)   commit
       -- outside any transaction --
       ask the Quartermaster to POST
txn 2: write the journal transition (SENT | REJECTED | UNKNOWN) + holds/releases
```

The window between txn 1 and txn 2 is exactly where an unknown outcome lives, and the journal is
what makes that window survivable. Compressing the two into one transaction to "make it atomic"
would make it worse: the POST would happen inside a lock, and a crash would roll back the intent
while leaving the simulation running.

### 23.3 Concurrency model

- `foreign_keys=ON` **per connection** — SQLite defaults it off, and a missed pragma silently
  disables the FK tying a child to its batch and a packet to its child.
- WAL, `busy_timeout=30000`, single writer.
- **No threads and no multiprocessing inside B7.** Parallelism is B4's, and B7's parallelism
  bound is the platform's: 6 of 8 parents in flight.
- Multiple B4 workers may run B7 jobs concurrently. Every cross-worker interaction is mediated
  by a `UNIQUE` constraint (§22), never by a lock or a flag in memory.
- Child fetches within one parent are **sequential** so that a crash resumes at a known index.
  Parallelising them would buy little (children resolve independently but the parent already ran
  them sequentially, U-4) and would complicate the checkpoint for no gain.

### 23.4 The `attempt_ordinal` lock

Only one journal row per `idempotency_key` may be non-terminal at a time. Enforced by a
`UNIQUE` partial-free construction: a `sim_journal_open` table with `PRIMARY KEY
(idempotency_key)` that is inserted on INTENT and deleted on terminal resolution. This avoids a
partial index (§7.2) while giving the same guarantee — and it makes "is this batch in flight?" a
row lookup rather than a state scan.

## 24. CRASH / RESTART BEHAVIOR

Startup reconciliation, in order, before B7 accepts new work. **B7 resumes; it does not
restart.** This is the opposite of B6's stance, and correctly so: B6's work is CPU that is cheap
to redo, while B7's work is quota that cannot be recovered.

1. **`PRAGMA foreign_keys=ON`**, read back and verified. Refuse to start if off.
2. **Schema and trigger check.** All `sim_*`/`ev_*` tables and all thirteen triggers present, or
   refuse to start. A missing `trg_ev_packet_no_update` means immutability was enforced by
   nothing, and every packet since is suspect.
3. **Journal sweep — `INTENT` rows.** For each: did a POST happen? We cannot know from our side,
   so **treat as `UNKNOWN`** and quarantine. Do not release, do not resubmit.
4. **Journal sweep — `SENT` rows.** Re-enqueue a `POLL_PARENT` job. Never a `SUBMIT_BATCH`.
5. **Journal sweep — `UNKNOWN` rows.** Enqueue reconciliation. Each attempt appends a row.
6. **Parent sweep.** For every non-terminal parent, re-enqueue polling from the checkpoint
   (`progress_url`, poll count, last `Retry-After`). Polling resumes; **it never resubmits**.
7. **Staleness sweep (D-2).** Any parent whose `last_progress_at` is older than a configured
   threshold emits `STALE_POLL_DETECTED` and gets a fresh poll job. This is B7's own detection,
   deliberately not relying on B4's lease expiry, because a checkpointing job can be stranded.
8. **Child sweep.** For every terminal parent with unfetched children, re-enqueue `FETCH_CHILD`
   from the first missing `child_index`.
9. **Packet sweep.** For every terminal child without a packet, re-enqueue `FETCH_RECORD_SETS`.
   A child with a packet is skipped — the `UNIQUE` makes this safe even if it is not.
10. **Reservation reconciliation with B3.** For every held reservation, confirm a journal row
    still needs it. A held reservation with a `RESOLVED`/`REJECTED` journal row is released here,
    with an audit row — this is the only automatic release path, and it acts on a *proven*
    terminal state.
11. **Determinism spot-check.** Recompute `batch_hash` for a sample of stored batches and
    `packet_hash` for a sample of stored packets. A mismatch emits `DETERMINISM_VIOLATION` and
    quarantines the artefact; it never rewrites the stored hash.
12. **Do not replay events.** The bus is append-only; re-emitting `SUBMISSION_SENT` on every
    restart would make downstream consumers act repeatedly on one submission.

The rule underneath all twelve steps: **a crash never causes a POST.** Every recovery path leads
to a read (poll, fetch, reconcile) or to a quarantine. The only way a new POST happens is a
deliberate, audited human `attempt_ordinal` increment.

## 25. UNKNOWN / EXTERNAL STATE HANDLING

| Unknown | Representation | Never |
|---|---|---|
| did the POST land? | journal `UNKNOWN` + quarantine | assume either way |
| local quota cost | `quota_cost="UNKNOWN"` | `0`, `None`, `"NONE"`, "free" |
| did a stranded job finish? | staleness detection + a fresh **read** | trust the queue's state (D-1) |
| is a `FAIL` retryable? | classification config; unmatched → `UNKNOWN` | default to retry |
| is an unmatched error message a resource error? | `UNKNOWN` (U-12) | assume resource and shrink |
| is a record set absent or unfetched? | four states, `MISSING` only on platform evidence | one catch-all |
| coverage when the set is unavailable | `CoverageVerdict.UNKNOWN` | `PASS` |
| a child that `404`s | child `UNKNOWN` | `ERROR` |
| local vs remote PnL difference | both recorded, no numeric comparison as evidence (U-8) | reconcile or average |
| whether `children[]` may be partial | treat non-terminal as empty (U-13) | trust a partial list |
| a 9th platform status | `map_status` raises | map to `FAIL` |

Structural rules:

**`None` never means "fine".** `quota_cost` is `int | "UNKNOWN"`, not `int | None`.
`children` is `tuple | None` where `None` means "not trustworthy yet" and `()` means "terminal
and empty" — two different facts with two different representations.

**The platform is the source of truth, and we read it rather than infer it.** Every resolution
of an unknown is either a platform read or a human decision. There is no third mechanism, and
in particular there is no timer.

**Holding is cheap; a duplicate alpha is forever.** That sentence is the entire justification
for the quarantine design, and it is why there is no auto-expiry.

## 26. LOGGING / AUDIT REQUIREMENTS

**Audit rows** (durable, human-attributed) are required for: quarantine resolutions,
`attempt_ordinal` increments, cancellation requests, campaign starts, and any refusal caused by a
§1.4 unknown. Each names a `human_id`, a timestamp, and the `idempotency_key`.

**Log lines** must include ids, statuses, counts, reason codes, and `fp6` fingerprints, and must
**exclude** URLs, headers, cookies, bodies, raw platform text, and anything credential-shaped.

Greppable shapes:

```
sim.pack batch=<id> group=USA/EQUITY/d1/FASTEXPR children=4 path=ARRAY hash_fp6=<6>
sim.intent key=<idem_fp6> ordinal=1 units=4 reserved=<res_id>
sim.sent key=<idem_fp6> parent=<pid> children=4
sim.unknown key=<idem_fp6> classification=RETRYABLE held=4 reason=timeout
sim.poll parent=<pid> status=SIMULATING progress=0.42 retry_after=10 polls=7
sim.retry_after_absent parent=<pid> fallback=30
sim.child parent=<pid> idx=3 status=WARNING alpha=<aid> quota=1 warn_fp6=<6>
sim.child parent=<pid> idx=4 status=ERROR prop=regular line=3 start=12 end=19
sim.shrink batch=<id> 10->5 ladder=1
sim.reclassify batch=<id> from=RESOURCE to=UNKNOWN
ev.packet child=<cid> hash_fp6=<6> missing=2 promotable=false path=BRAINLABS_LOCAL quota=UNKNOWN
ev.coverage alpha=<aid> verdict=UNKNOWN reason=set_not_fetched
sim.stale parent=<pid> since_progress_s=1840
sim.determinism subject=packet:<cid> expected_fp6=<6> actual_fp6=<6>
```

Counting requirements that make the part auditable:

- Every submission logs `units` (children) so quota spend is reconstructable from logs alone.
- Every child logs its own `quota_cost`; the parent's cost is the sum of its children's, never a
  stored duplicate.
- Every parent logs `poll_count` and every observed `Retry-After`, so a compliance question
  ("were you polling too fast?") is answerable from the record rather than from memory.
- Every packet logs `missing` count, so "how complete is our evidence?" is a query.

**Retention.** Journal rows, transitions, poll history, child results, packets, shrink events,
quarantines, and reconciliation attempts are **never** deleted or truncated by B7. This is the
account's compliance record as much as its research record.

## 27. PERFORMANCE LIMITS

**[UNMEASURED — every number here is a budget or a documented cap, not an observation made in
this repository.]**

| Quantity | Source | Treatment |
|---|---|---|
| children per parent | 2..10 documented (U-1) | hard; never probed |
| concurrent parents | 8 documented, **6 used** (U-2) | project margin; configurable downward only |
| children in flight | 80 **derived** (U-3) | ceiling only, never a guarantee |
| within-parent execution | sequential (U-4) | **throughput ≠ latency**: a 10-child parent takes ~10× a single simulation, so for a fast answer on two templates use two single-object POSTs, not one 2-child parent |
| simulation quota | ~5000/day measured once (U-6) | assert a range; re-measure before relying on headroom |
| submissions | 4/day | **the actual scarce resource** — not simulation quota |
| poll interval | platform's `Retry-After` (U-10) | never shortened; fallback configured |
| max total poll duration | configured | on expiry → `STALE`/`UNKNOWN`, not failure |
| record-set fetches | 19 per alpha | fetch lazily; a packet may legitimately be built with `NOT_FETCHED` sets |

The scheduling insight worth repeating because it is both a performance fact and a compliance
alignment: **a TOP500/1000/2000/3000 sub-universe sweep fits in one parent** (`universe` is not a
shared setting, U-5), and `2.md:3480` explicitly recommends that sweep to reduce universe
fitting. The platform's most-recommended robustness check is also the cheapest possible batch.
Add SuperUniverse and five children cover both directions of universe sensitivity in one
submission.

A naive FIFO packer that mixes regions produces mostly 1–2-child parents and wastes the eight
concurrent slots. A region-major sweep packs perfectly. That is a real throughput cost with a
real fix, and §32 tests the difference.

## 28. RESOURCE LIMITS

| Resource | Limit | On breach |
|---|---|---|
| children per batch | `MULTISIM_MAX_CHILDREN` (10) | `Batch` cannot be constructed |
| parents in flight | `PROJECT_MAX_PARENTS_IN_FLIGHT` (6), hard ceiling `MULTISIM_MAX_PARENTS` (8) | packer holds batches; never exceeds |
| quota units per campaign | B5 reservation | refuse before packing |
| open quarantines | configured alert threshold | alert a human; **never** auto-resolve |
| poll attempts per parent | configured max duration | `STALE`/`UNKNOWN` |
| child fetch attempts | configured | child `UNKNOWN` |
| record-set fetch attempts | configured | availability `UNKNOWN` |
| message/text size at ingest | configured cap | `MALFORMED_RESPONSE` (S-9) |
| record-set payload size | configured cap | refusal, not truncation |
| packet size | configured cap | refusal; `missing_evidence` records what was dropped **and why**, and the packet is marked incomplete |
| threads spawned by B7 | 0 | grep failure |
| HTTP clients instantiated by B7 | 0 | grep failure |
| DB growth | unbounded by design | human-decided (§26) |

## 29. WORLDQUANT COMPLIANCE CONSTRAINTS

| Constraint | Citation | How B7 satisfies it |
|---|---|---|
| `Retry-After` is mandatory | `2.md:4870`, `compliance/automation_rules.md` | the poller uses the header, never a shorter value, never a value derived from progress; absence is logged and falls back conservatively |
| Do not overburden the platform | automation rules | coordinated backoff (B1), 6 of 8 parents, sequential child fetches, no parallel polling of one parent |
| **No limit probing** | policy | 2..10 is documented and never tested by submitting 11; the shrink ladder never moves upward; universe concurrency is learned observationally (B3), never explored |
| Do not automate submission | policy + I4 | B7 has no submission endpoint at all; §37 |
| Human authors the alpha | `2.md:3499` (I4) | configs originate from a human-authored, frozen hypothesis; no B7 path invents a candidate |
| Do not shorten the IS period | `2.md:3494` | windows come from the frozen prereg; **BrainLabs date windows are frozen at preregistration** and are a *new* route to this violation, so the local path reads the window and cannot change it |
| Do not sweep to find what passes | `2.md:3491` | every child is a counted trial (I3); the budget gate precedes the batch; a re-run is a new trial |
| Correlation must not be computed on a trend-carrying series | `2.md:3077` | `daily-pnl` enforced at construction; cumulative refused |
| Do not add noise to reduce correlation | `2.md:3492` | B7 never transforms a PnL series; `smoothing` is the literal `"NONE"` |
| Sub-universe robustness sweep is recommended | `2.md:3480` | one parent, four children — the packer is built for it |
| Naming alphas | `2.md:3016` | stable client-side correlation ids per child, generated pre-POST |
| Resource errors: reduce the batch | `2.md:3021` | reactive shrink, recorded, never upward |
| Documented endpoints only | `2.md:3462` | `POST /simulations`, `GET /simulations/<id>`, `GET /alphas/<id>`, `GET /alphas/<id>/recordsets`, `.../recordsets/<name>` — and nothing else |
| Determinism (mandatory OS `Bias`/`Checkpoint` tests) | I6 | pure packer/status/classify/hash modules, deterministic child ordering, `batch_hash`/`packet_hash`, a `NONDETERMINISM` lesson category, replay checks in §24 step 11 |
| Local evidence may never promote | I8 | `promotion_eligible=False` and `quota_cost=UNKNOWN` enforced by **triggers**, not application checks |
| Every attempt counted, losers included | I3 | one attempt-ledger row per child in the same transaction as the child's resolution; local screens counted too |
| No credential anywhere | I7 | §19 in full |
| Nothing reaches WQ except via QM | I2 | no HTTP library in B7 (grep) |

The compliance risk unique to this part deserves naming: **the free-compute trap.** BrainLabs
local screening costs no quota, which makes it trivial to screen ten thousand candidates and
promote ten. If those ten thousand are not in the ledger, every Deflated Sharpe on the survivors
is invalid — the multiple-testing correction would be applied against a trial count of ten
instead of ten thousand. That is not a platform rule violation; it is worse, because it produces
research that looks rigorous and is not. `attempt_ledger.record_local_screen()` on every local
run, in the same transaction as the screen row, is the only thing standing between the project
and that outcome.

## 30. EXAMPLES

### 30.1 The recommended sweep, packed perfectly

Hypothesis `H-31` frozen; prereg `P-31`; four configs identical except `universe`.

```
pack -> 1 batch, group=(REGULAR, EQUITY, USA, 1, FASTEXPR), children=4, path=ARRAY
        children sorted by (config_hash, correlation_id) -> deterministic order
        correlation ids: H-31:c1f0:0, H-31:9ba2:1, H-31:44de:2, H-31:e701:3
        batch_hash sha256:71ac...

B5 gate  -> reserve 4 trials  (OK)
B3 QM    -> reserve 4 quota units, 1 parent slot  (OK)
txn 1    -> journal INTENT key=3f9c... ordinal=1, batch row, 4 child rows, 4 mappings
POST     -> 201, Location=/simulations/PA-7781
txn 2    -> journal SENT, parent PA-7781 registered

poll  t+0    WAITING     Retry-After 10
poll  t+10   SIMULATING  progress 0.25  Retry-After 10
poll  t+40   SIMULATING  progress 0.80  Retry-After 15
poll  t+55   COMPLETE    children[] = [C-1, C-2, C-3, C-4]

fan out -> C-1 COMPLETE alpha A-1  quota 1
           C-2 COMPLETE alpha A-2  quota 1
           C-3 WARNING  alpha A-3  quota 1   <- terminal SUCCESS with a complaint
           C-4 ERROR    location{regular, line 1, 44, 51}  quota 1

ledger  -> 4 rows (all four count, including the ERROR — I3)
packets -> 4 packets, C-4's carries the error location and missing_evidence=[pnl, sharpe, ...]
```

Four children, one submission, one parent slot, four counted trials, four packets. Note that the
`ERROR` child still consumed a quota unit and still gets a ledger row and a packet — a failed
simulation is a research result.

### 30.2 An unknown outcome, resolved by reading

```
txn 1  -> journal INTENT key=8b41... ordinal=1, 6 children, 6 units reserved
POST   -> connection timeout after 31s
classify -> RETRYABLE-shaped, but the outcome is UNDETERMINED
txn 2  -> journal UNKNOWN, resources HELD, QUARANTINE_OPENED

reconcile #1 -> no progress_url held; look up alphas by the 6 recomputed correlation ids
                -> inconclusive (the platform may not have indexed yet)
                -> sim_reconciliation_attempt row, conclusive=false, resources still HELD
reconcile #2 (later) -> 6 alphas found matching the correlation ids
                -> journal RESOLVED, parent registered, polling/fan-out proceeds normally
```

The forbidden alternative is a resubmission: it would create six more alphas, cost six more quota
units, and put twelve correlated alphas in an account where correlation is a scoring input. The
correlation ids being **recomputable** (§5.2) is what made the read possible — a `uuid4()` id
would have left nothing to search for.

### 30.3 An unknown that a `404` proves negative

```
journal UNKNOWN, but we do hold a progress_url from a partial 201 read
poll   -> 404
=> definitive: nothing was created
   journal REJECTED, 6 quota units RELEASED, 1 parent slot RELEASED, quarantine closed
   resolution="read:404_on_held_progress_url"
```

This is the one eager conclusion B7 draws, and it is safe because the platform stated it.

### 30.4 A resource error walking the ladder

```
batch 10 children -> POST -> "The simulation requires more resources than are available"
classify=RESOURCE
shrink -> two batches: 5 + 5, each with a NEW batch_hash and a NEW idempotency_key
re-reserve at the new cost (5 units each), record sim_shrink_event(batch, 10->5, ladder_index=1)
batch A (5) -> 201, proceeds
batch B (5) -> resource error again -> 2 + 2 + 1
   the 1-child remainder uses the SINGLE-object path
   the 1-child batch fails on resources again -> RECLASSIFY: this is not a resource problem
```

Every step is recorded, so "this universe always shrinks" becomes visible in the shrink history
and B3 can learn a lower effective concurrency **observationally** — never by probing.

### 30.5 A partial parent, not flattened

```
parent PB-9902 COMPLETE, children[] = 10 ids
fan out: 6 COMPLETE, 1 WARNING, 1 ERROR(line 3), 1 TIMEOUT, 1 child GET 404s
results: 6 promotable-evidence packets
         1 WARNING packet, marked success-with-complaint, warning text preserved
         1 ERROR packet with location, no metrics, missing_evidence enumerated
         1 TIMEOUT child, retryable per policy
         1 child recorded as UNKNOWN (a 404 on a child GET is not an ERROR)
ledger:  10 rows
UI:      "6 COMPLETE / 1 WARNING / 1 ERROR / 1 TIMEOUT / 1 UNKNOWN" and a ten-row grid
```

Ten rows in the ledger, ten distinct outcomes, no boolean anywhere.

### 30.6 A local screen

```
sdk_gate.local_screening_available() -> True (inside BRAIN Labs)
B5 gate -> reserve 1 trial   <- the local run consumes STATISTICAL budget
run     -> matrix, positions, stats
txn     -> sim_local_screen row (quota_cost='UNKNOWN', promotion_eligible=0)
           + attempt_ledger.record_local_screen()
packet  -> simulation_path=BRAINLABS_LOCAL, promotion_eligible=False, quota_cost=UNKNOWN
gate    -> refuses promotion on local-only evidence (I8)
UI      -> "quota cost: unknown" and a non-dismissible "cannot be promoted" marker
```

Attempting `UPDATE sim_local_screen SET promotion_eligible=1` raises at the trigger. That is
deliberate: an application check would be bypassed by the next direct INSERT.

### 30.7 A stranded poll job (defect D-2 in action)

```
POLL_PARENT job for PC-4410 checkpoints at poll 12, then its worker is killed
B4's lease expiry does not requeue it (the checkpoint defect)
B7 startup step 7: last_progress_at is 1,840s old, threshold 600s
   -> STALE_POLL_DETECTED(parent=PC-4410, seconds_since_progress=1840)
   -> a fresh POLL_PARENT job is enqueued
   -> polling resumes from the checkpoint; NOTHING is resubmitted
```

B7 detects this with its own timestamp rather than trusting the queue, which is the whole point of
recording §1.3 as open rather than assuming it is fixed.

## 31. EDGE CASES

| # | Edge case | Required behaviour |
|---|---|---|
| E-1 | exactly 1 candidate | single-object path; never a 1-element array (the platform rejects it) |
| E-2 | exactly 2 candidates | array path; the minimum legal array |
| E-3 | exactly 10 | one parent, array path |
| E-4 | exactly 11 | two parents (10 + 1), and the 1 uses the single-object path |
| E-5 | 0 candidates | `PackResult` with no batches; not an error |
| E-6 | 20 candidates across 4 regions | grouped by region first; **never** a mixed-region parent |
| E-7 | two identical configs in one batch | identical `config_hash` → the second is a `CacheHit`-eligible duplicate; the packer must not silently dedupe (that would lose a counted trial) — it records both with distinct `child_index` and lets B3 answer |
| E-8 | a config that differs only by `universe` | same parent (U-5) — the sweep case |
| E-9 | a config that differs by `delay` | different parent, always |
| E-10 | `progress` reported as exactly 1.0 but status still `SIMULATING` | keep polling; progress is not a terminal signal |
| E-11 | status flips `SIMULATING` → `WAITING` | legal; not an error; recorded |
| E-12 | terminal status arrives with `children=[]` and the batch had 4 | `MALFORMED_RESPONSE` → quarantine (F-17) |
| E-13 | terminal status with `children` of length 4 for a single-object submission | `MALFORMED_RESPONSE` |
| E-14 | `Retry-After: 0` | treat as the configured minimum, never as "poll immediately" |
| E-15 | `Retry-After` absurdly large (e.g. 86400) | honour it; surface it; do not clamp downward |
| E-16 | `Retry-After` as an HTTP date | B2 parses; B7 receives seconds |
| E-17 | a `WARNING` child with **no** `alpha` id | contradictory → `MALFORMED_RESPONSE`; `WARNING` implies an alpha |
| E-18 | an `ERROR` child **with** an `alpha` id | record both; the alpha exists and the error is real; `promotion_eligible` follows the gate, not the status alone |
| E-19 | `location.start == location.end` | valid zero-width position; render as a caret |
| E-20 | `location.line` beyond the expression's line count | record as-is, mark `location_suspect=True`; never clamp |
| E-21 | all 19 record sets `MISSING` | a packet is still built, `missing_evidence` lists all 19, `promotion_eligible` decided by the gate on an evidence-free packet (it will refuse) |
| E-22 | `coverage` present but `final_count` is 0 | `CoverageVerdict.UNKNOWN`; a division guard, not a `PASS` |
| E-23 | `daily-pnl` present but empty | `missing_evidence` includes it; correlation input refuses |
| E-24 | `daily-pnl` with fewer samples than a configured minimum | recorded with `sample_count`; the *decision* is B5/B8's, B7 only reports |
| E-25 | two packets attempted for one child | `IntegrityError`; the first stands |
| E-26 | a packet built, then a record set becomes available | a **new** packet with a new `schema_version` or a new packet id; the old one is never edited |
| E-27 | a quarantine open for a batch whose prereg was later forked | the quarantine keeps the original `prereg_id`; resolution does not re-target it |
| E-28 | cancellation requested before the POST | no POST; journal stays `INTENT`, then `REJECTED` with reason `cancelled_before_send`; resources released (nothing was created) |
| E-29 | cancellation requested after the POST | journal `UNKNOWN` + quarantine; the simulation is still running at WorldQuant |
| E-30 | cancellation during child fan-out | children already fetched keep their rows; the rest stay `PENDING`; the parent is not marked done |
| E-31 | SDK present but the local run raises | recorded as a failed local screen; **the trial still counts** (I3); remote unaffected |
| E-32 | SDK appears mid-session | lazy import picks it up on the next call; no restart required |
| E-33 | SDK disappears mid-session | `UNAVAILABLE`; no raise |
| E-34 | two workers pick up the same `SUBMIT_BATCH` (D-1) | the second is blocked by the journal key; exactly one POST |
| E-35 | two workers pick up the same `FETCH_CHILD` | `UNIQUE(parent, child_index)` makes the second a no-op |
| E-36 | clock moves backwards between polls | the write is rejected (F-35); the poll is retried with a fresh read |
| E-37 | the same alpha id returned for two different children | `MALFORMED_RESPONSE` + quarantine; an alpha belongs to one child |
| E-38 | a batch whose reservation expired before the POST | re-reserve or refuse; **never** POST on an expired reservation |
| E-39 | B5 refuses mid-pack | already-packed batches are discarded before any POST; nothing is held |
| E-40 | a 201 with a `Location` for a parent id we already have | `MALFORMED_RESPONSE` + quarantine; parent ids are unique |

## 32. TEST CASES

`B7.md` §14 defines tests **1–60 and those stay exactly as they are.** Everything below is new,
numbered from **61**. Every test runs with **no network, no real platform, and the SDK absent**:
the Quartermaster is a fake, and platform responses come from the §3.2 fixtures.

**Packing (61–72)**

| # | Test | Asserts |
|---|---|---|
| 61 | `test_packer_is_pure` | same input → equal output and equal `batch_hash`, twice, in two processes |
| 62 | `test_child_order_is_deterministic` | order is by `(config_hash, correlation_id)`; shuffling the input does not change `batch_hash` |
| 63 | `test_packer_loses_no_candidate` | every input appears exactly once across `batches` ∪ `unpackable` |
| 64 | `test_unpackable_has_a_reason_code` | never a silent drop |
| 65 | `test_single_candidate_uses_single_path` | E-1 |
| 66 | `test_two_candidates_use_array_path` | E-2 |
| 67 | `test_eleven_split_ten_plus_one_single` | E-4, including the single-object path for the remainder |
| 68 | `test_zero_candidates_is_not_an_error` | E-5 |
| 69 | `test_mixed_delay_never_shares_a_parent` | E-9 |
| 70 | `test_universe_sweep_packs_into_one_parent` | four universes, one parent (U-5) |
| 71 | `test_duplicate_config_not_deduped_by_packer` | E-7: two children, two indices |
| 72 | `test_batch_size_invariants_enforced_in_constructor` | 0-child and 11-child `Batch` cannot be constructed |

**Journal, idempotency, unknown state (73–88)**

| # | Test | Asserts |
|---|---|---|
| 73 | `test_intent_written_before_post` | the fake QM records that the journal row existed first |
| 74 | `test_intent_transaction_is_atomic` | an injected failure leaves **no** batch, child, or mapping rows |
| 75 | `test_second_intent_same_key_refused` | `UNIQUE(idempotency_key, attempt_ordinal)` |
| 76 | `test_post_blocked_when_journal_already_sent` | replaying `SUBMIT_BATCH` makes zero POSTs |
| 77 | `test_400_releases_resources_and_journals_rejected` | F-1 |
| 78 | `test_5xx_holds_resources_and_journals_unknown` | F-5: quota and slots still held |
| 79 | `test_timeout_holds_resources` | F-6 |
| 80 | `test_unknown_opens_quarantine` | one open quarantine per key |
| 81 | `test_quarantine_has_no_auto_expiry` | advancing the clock arbitrarily never resolves it |
| 82 | `test_quarantine_resolution_requires_reason` | trigger raises on a NULL reason |
| 83 | `test_human_resolution_requires_human_id` | trigger raises |
| 84 | `test_inconclusive_reconciliation_holds` | attempt row written, resources unchanged |
| 85 | `test_404_on_held_progress_url_is_definitive` | F-10 / §30.3: `REJECTED` + release |
| 86 | `test_reconciliation_never_resubmits` | fake QM POST count is 0 across all reconciliation paths |
| 87 | `test_correlation_ids_are_recomputable` | recomputing from `(hyp, config_hash, index)` reproduces the stored ids exactly |
| 88 | `test_attempt_ordinal_increment_requires_audit` | a programmatic increment raises; a human one writes an audit row |

**Classification and shrink (89–98)**

| # | Test | Asserts |
|---|---|---|
| 89 | `test_classifier_default_is_unknown` | a fabricated unrecognised response → `UNKNOWN`, not `RETRYABLE` |
| 90 | `test_classifier_is_pure` | no I/O; same response → same classification |
| 91 | `test_unmatched_error_message_is_unknown_not_resource` | U-12 |
| 92 | `test_resource_error_shrinks_one_step` | 10 → 5, `ladder_index=1` recorded |
| 93 | `test_shrink_creates_new_key_and_hash` | the retry is not confusable with the original |
| 94 | `test_shrink_rereserves_at_new_cost` | the fake QM sees the smaller reservation |
| 95 | `test_shrink_at_size_one_reclassifies` | E/F-3, no shrink to 0, no loop |
| 96 | `test_ladder_never_moves_upward` | no code path increases the size, including after a success |
| 97 | `test_every_shrink_recorded` | `sim_shrink_event` per step, append-only |
| 98 | `test_remainder_of_one_uses_single_path` | §30.4 |

**Polling (99–110)**

| # | Test | Asserts |
|---|---|---|
| 99 | `test_retry_after_honoured_exactly` | the fake clock shows the slept interval equals the header |
| 100 | `test_never_polls_faster_than_last_retry_after` | F-12: a shorter header does not speed it up |
| 101 | `test_retry_after_zero_uses_minimum` | E-14 |
| 102 | `test_large_retry_after_not_clamped` | E-15 |
| 103 | `test_absent_retry_after_logs_and_uses_fallback` | `RETRY_AFTER_ABSENT` emitted, fallback from config |
| 104 | `test_progress_one_but_simulating_keeps_polling` | E-10 |
| 105 | `test_status_regression_is_legal` | E-11 |
| 106 | `test_unknown_status_string_raises` | F-13: `map_status` does not default |
| 107 | `test_all_eight_statuses_mapped` | exhaustive over the fixture |
| 108 | `test_poll_observation_and_status_are_one_transaction` | injected failure leaves neither |
| 109 | `test_poll_resume_never_resubmits` | crash mid-poll → 0 POSTs on resume |
| 110 | `test_max_poll_duration_yields_unknown_not_failure` | a timed-out campaign is `STALE`/`UNKNOWN` |

**`WARNING` handling (111–114) — four separate assertions because this is the most-mishandled status**

| # | Test | Asserts |
|---|---|---|
| 111 | `test_warning_is_terminal_success_with_alpha` | alpha id present, status terminal |
| 112 | `test_warning_never_equals_complete` | no comparison, mapping, or set membership treats them as the same |
| 113 | `test_warning_text_preserved_on_packet` | the full text survives to the packet (wrapped), while the **event** carries only `warning_fp6` |
| 114 | `test_warning_without_alpha_is_malformed` | E-17 |

**Child fan-out (115–124)**

| # | Test | Asserts |
|---|---|---|
| 115 | `test_children_not_read_until_terminal` | U-13: a non-terminal `children[]` is treated as `None` |
| 116 | `test_children_none_vs_empty_distinguished` | two different facts, two representations |
| 117 | `test_children_count_mismatch_quarantines` | F-17/F-18 both directions |
| 118 | `test_each_child_fetched_individually` | one GET per child |
| 119 | `test_partial_batch_resolves_per_child` | `COMPLETE, WARNING, ERROR, TIMEOUT, UNKNOWN` in one parent |
| 120 | `test_parent_never_flattened` | no API returns a single bool/status for a parent's outcome |
| 121 | `test_child_404_is_unknown_not_error` | F-19 |
| 122 | `test_child_fetch_idempotent` | `UNIQUE(parent, child_index)`; a replay is a no-op |
| 123 | `test_crash_after_six_resumes_at_seven` | checkpoint index respected |
| 124 | `test_duplicate_alpha_across_children_quarantines` | E-37 |

**Ledger and budget (125–130)**

| # | Test | Asserts |
|---|---|---|
| 125 | `test_every_child_gets_a_ledger_row` | including `ERROR`, `TIMEOUT`, `UNKNOWN` children (I3) |
| 126 | `test_child_resolve_and_ledger_are_one_transaction` | injected failure leaves neither |
| 127 | `test_budget_refusal_blocks_before_reservation` | 0 quota consumed, 0 POSTs |
| 128 | `test_cache_hit_makes_no_http_and_no_quota` | and **still records an attempt** |
| 129 | `test_local_screen_records_a_statistical_attempt` | the free-compute trap closes |
| 130 | `test_local_screen_rerun_counts_again` | a re-run is a new trial, deliberately not idempotent |

**Evidence packets (131–144)**

| # | Test | Asserts |
|---|---|---|
| 131 | `test_packet_immutable_by_trigger` | UPDATE raises |
| 132 | `test_packet_undeletable_by_trigger` | DELETE raises |
| 133 | `test_packet_hash_covers_every_schema_field` | flipping any one field changes the hash |
| 134 | `test_packet_hash_covers_missing_evidence` | adding a missing item changes the hash |
| 135 | `test_packet_requires_simulation_path` | F-24 raises |
| 136 | `test_smoothing_is_literal_none` | a smoothed packet cannot be constructed |
| 137 | `test_cumulative_pnl_refused_at_construction` | F-23, `2.md:3077` |
| 138 | `test_correlation_basis_recorded_as_daily_pnl` | every correlation figure carries the basis |
| 139 | `test_record_set_availability_four_states` | `AVAILABLE`/`MISSING`/`NOT_FETCHED`/`UNKNOWN` all distinct and all reachable |
| 140 | `test_missing_only_on_platform_evidence` | F-21: a fetch failure is `UNKNOWN`, not `MISSING` |
| 141 | `test_all_nineteen_record_sets_enumerable` | exact set membership against the fixture |
| 142 | `test_coverage_unknown_when_set_unavailable` | F-22, never `PASS` |
| 143 | `test_coverage_zero_final_count_is_unknown` | E-22, no division blow-up |
| 144 | `test_new_record_set_creates_a_new_packet` | E-26: the old packet is never edited |

**Local screening (145–152)**

| # | Test | Asserts |
|---|---|---|
| 145 | `test_suite_passes_with_sdk_absent` | the whole file runs in CI |
| 146 | `test_sdk_absence_reports_unavailable` | no raise |
| 147 | `test_sdk_import_is_lazy` | no import at module load (assert via `sys.modules`) |
| 148 | `test_local_quota_cost_unknown_by_trigger` | a numeric `quota_cost` on a local row raises at the DB |
| 149 | `test_local_not_promotable_by_trigger` | `promotion_eligible=1` on a local row raises at the DB |
| 150 | `test_local_only_evidence_cannot_promote` | the gate refuses (I8) |
| 151 | `test_local_window_comes_from_prereg` | the local path cannot shorten the IS period (`2.md:3494`) |
| 152 | `test_remote_unaffected_by_sdk_presence` | identical behaviour both ways |

**Determinism, crash, staleness (153–164)**

| # | Test | Asserts |
|---|---|---|
| 153 | `test_single_hash_implementation` | exactly one `sha256(` call site in B7 |
| 154 | `test_hash_canonicalisation_matches_b5` | byte-identical canonical form |
| 155 | `test_batch_hash_stable_across_processes` | subprocess comparison |
| 156 | `test_packet_hash_stable_across_processes` | subprocess comparison |
| 157 | `test_replay_hash_mismatch_raises_determinism_violation` | tampered row → violation, stored hash unchanged |
| 158 | `test_startup_intent_rows_become_unknown` | §24 step 3 |
| 159 | `test_startup_sent_rows_enqueue_poll_not_submit` | §24 step 4; POST count 0 |
| 160 | `test_startup_never_posts` | across all twelve steps, the fake QM sees 0 POSTs |
| 161 | `test_stale_poll_detected_from_last_progress_at` | D-2 / §30.7 |
| 162 | `test_stale_detection_independent_of_queue_state` | passes even with the queue reporting the job complete (D-1) |
| 163 | `test_reservation_released_only_on_proven_terminal` | §24 step 10 |
| 164 | `test_backoff_enforced_in_b7_rows` | D-3: `next_attempt_not_before` respected without queue help |

**Cancellation (165–168)**

| # | Test | Asserts |
|---|---|---|
| 165 | `test_cancel_before_post_releases` | E-28 |
| 166 | `test_cancel_after_post_quarantines` | E-29: never `CANCELLED` |
| 167 | `test_cancel_during_fanout_keeps_fetched_children` | E-30 |
| 168 | `test_cancellation_checked_before_sleep_and_after_response` | both points, not one |

## 33. INTEGRATION TESTS

Real SQLite in `tmp_path`, fake Quartermaster, fixture responses, SDK absent, no network.

| # | Test | What it proves |
|---|---|---|
| I-01 | reserve → pack → submit → poll → fan out → 4 packets, end to end | the happy path with real transactions |
| I-02 | the same campaign run twice in two processes | `batch_hash` and `packet_hash` identical (I6) |
| I-03 | budget refusal before reservation | 0 quota, 0 POST, 0 slots |
| I-04 | reservation refusal | recorded as an answer, not retried |
| I-05 | cache hit | no HTTP, no quota, attempt still recorded |
| I-06 | 400 with field-scoped errors | released, journalled `REJECTED`, errors preserved |
| I-07 | resource error walking 10 → 5 → 2 → 1 → reclassify | full ladder with re-reservations and shrink rows |
| I-08 | 5xx then successful reconciliation by correlation id | §30.2 exactly, including that resources were never released early |
| I-09 | 5xx then a `404` on a held `progress_url` | §30.3, definitive negative, resources released |
| I-10 | crash between INTENT and POST, then restart | quarantine, then reconciliation; 0 POSTs during recovery |
| I-11 | crash mid-poll, then restart | polling resumes from the checkpoint; 0 POSTs |
| I-12 | crash after 6 of 10 child fetches, then restart | resumes at 7; no duplicate rows |
| I-13 | a parent with all five outcome kinds | 10 ledger rows, 10 packets, nothing flattened |
| I-14 | two workers racing one `SUBMIT_BATCH` | exactly one POST (E-34), even with the queue misreporting completion (D-1) |
| I-15 | two workers racing one `FETCH_CHILD` | one child row (E-35) |
| I-16 | stranded poll job with the queue reporting success | `STALE_POLL_DETECTED`, fresh poll, no resubmit |
| I-17 | all 19 record sets fetched with mixed availability | four states end to end into the packet |
| I-18 | a packet built with every set `MISSING` | E-21: packet exists, all 19 in `missing_evidence`, gate refuses |
| I-19 | prereg forked mid-campaign | in-flight keeps the original id; new batches use the fork |
| I-20 | quota exhausted mid-campaign | no new submissions; polls and fetches continue to completion |
| I-21 | migration applied to a pre-existing DB | old Trial Records load with `NULL` in the new columns; the whole pre-B7 suite still passes (run it, do not assume it) |
| I-22 | full campaign with the SDK absent | remote path complete and unaffected |

### 33.1 Integration tests that must be written as *pairs*

A single test can prove a mechanism fires. Only a pair proves it fires **and** that the honest alternative is still reachable. Write both halves or neither:

| Pair | Half A | Half B |
|---|---|---|
| P-1 | a 5xx becomes `UNKNOWN` | a 400 becomes `REJECTED` — the asymmetry is the point |
| P-2 | a `404` on a held `progress_url` releases | a `404` on a *guessed* url does **not** release (F-11) |
| P-3 | reconciliation finds the batch and resolves | reconciliation finds nothing and the row stays `UNKNOWN` forever |
| P-4 | a child fetch failure is `UNKNOWN` | a platform-reported absent set is `MISSING` |
| P-5 | a shrink happens on a resource error | a shrink does **not** happen on an unmatched message (it is `UNKNOWN`) |
| P-6 | a local screen records an attempt | a local screen cannot promote |

## 34. NEGATIVE TESTS

Every row asserts a **refusal**. The assertion is `pytest.raises` or an equality against a refusal/`UNKNOWN` value — never a log line, because a log line can be silently removed and the test still passes.

| # | Attempt | Expected refusal |
|---|---|---|
| N-01 | build an 11-child parent | `MultisimSizeError`; nothing reserved, nothing sent |
| N-02 | build a 1-child parent through the multisim path | `MultisimSizeError`; single path exists for this |
| N-03 | build a 0-child parent | raises at construction |
| N-04 | mix two regions in one parent | `SharedSettingsViolation` naming `region` |
| N-05 | mix two delays in one parent | `SharedSettingsViolation` naming `delay` |
| N-06 | mix two languages in one parent | `SharedSettingsViolation` naming `language` |
| N-07 | claim `universe` must match | fails — `universe` is **not** shared; a sweep over universes is one legal parent |
| N-08 | POST without an INTENT row | `JournalMissing` |
| N-09 | POST from inside an open transaction | `TransactionBoundaryViolation` |
| N-10 | reuse an `idempotency_key` while one is open | `UNIQUE` violation from `sim_journal_open` |
| N-11 | write a second INTENT for the same key | refused |
| N-12 | mark a `RESOLVED` journal row back to `SENT` | trigger raises |
| N-13 | delete a journal row | trigger raises |
| N-14 | edit a journal row's `idempotency_key` | trigger raises |
| N-15 | auto-expire an `UNKNOWN` row | no code path exists; a test greps for a timeout on the unknown table and asserts none |
| N-16 | resolve `UNKNOWN` without evidence | `EvidenceRequired` |
| N-17 | resolve `UNKNOWN` by resubmitting | the reconciler has no POST capability at all |
| N-18 | release a reservation on a 5xx | refused; release only on proven terminal |
| N-19 | poll faster than `Retry-After` | `RetryAfterViolation` |
| N-20 | ignore an absent `Retry-After` and hot-loop | fallback enforced; no zero-sleep path |
| N-21 | map a 9th status string | `UnknownStatus` raised, not defaulted |
| N-22 | treat `WARNING` as `COMPLETE` | equality/membership test fails |
| N-23 | treat `WARNING` as failure | fails |
| N-24 | read `children[]` from a `SIMULATING` parent | `ChildrenNotFinal` |
| N-25 | infer a child count from the request when the response disagrees | `ChildCountMismatch` → quarantine |
| N-26 | flatten a parent to one status | no such function; a test asserts the absence by signature inspection |
| N-27 | shrink from 1 to 0 | refused |
| N-28 | shrink upward (2 → 5) | refused |
| N-29 | reuse the pre-shrink `idempotency_key` | refused |
| N-30 | build a packet without `simulation_path` | raises |
| N-31 | build a packet with `smoothing != "NONE"` | type/validator refuses |
| N-32 | compute correlation from cumulative PnL | `CorrelationBasisError` (`2.md:3077`) |
| N-33 | add synthetic noise to a vector to change correlation | no such function; explicitly forbidden (`2.md:3492`) |
| N-34 | shorten the IS window to make a candidate pass | refused (`2.md:3494`) |
| N-35 | set `quota_cost` to a number on a local row | DB trigger raises |
| N-36 | set `promotion_eligible=1` on a local row | DB trigger raises |
| N-37 | promote on local evidence only | gate refuses (I8) |
| N-38 | skip the ledger row for an `ERROR` child | `LedgerRequired` (I3) |
| N-39 | skip the statistical attempt for a cache hit | refused |
| N-40 | skip the statistical attempt for a local screen | refused |
| N-41 | UPDATE a stored `packet_hash` | trigger raises |
| N-42 | recompute and overwrite a `packet_hash` during replay | refused; mismatch is a violation, not a repair |
| N-43 | submit an alpha to WorldQuant from any B7 function | no such capability; §18 |
| N-44 | reach the platform without the Quartermaster | `QuartermasterBypass` (I2) |
| N-45 | construct a URL by string-joining a base and an id | refused; only held urls and documented paths |
| N-46 | scrape an undocumented endpoint | refused (`2.md:3462`) |
| N-47 | raise `limit` above the documented default to see what happens | refused; no probing |
| N-48 | ask a model to classify an error into a decision | no model in any decision path (§16) |
| N-49 | let retrieved text change control flow | wrapped; a test feeds an instruction-shaped platform message and asserts identical behaviour |
| N-50 | start a campaign without a frozen prereg | `PreregRequired` |
| N-51 | change a prereg mid-campaign | in-flight ids unchanged; a fork is required |
| N-52 | run a determinism replay against a tampered row and get a pass | violation raised |

## 35. SECURITY TESTS

I7 is not a coding convention; it is a test target. Each row is a test that fails loudly the day someone adds a convenient `repr`.

| # | Test | Asserts |
|---|---|---|
| SEC-01 | `test_no_credential_in_journal_row` | every column of a journal row, stringified, contains no secret substring |
| SEC-02 | `test_journal_row_is_paste_safe` | the full row dict, JSON-dumped, is free of secret-shaped values — this is the §19 rule made executable |
| SEC-03 | `test_no_credential_in_packet` | every packet field, recursively |
| SEC-04 | `test_no_credential_in_any_event` | all 26 event payloads, generated from fixtures, scanned |
| SEC-05 | `test_no_credential_in_exception_text` | every custom exception raised with a credential in scope carries none |
| SEC-06 | `test_no_credential_in_traceback` | a forced failure inside the submit path; the formatted traceback is scanned, including local-variable rendering |
| SEC-07 | `test_no_credential_in_logs` | caplog over a full campaign |
| SEC-08 | `test_no_credential_in_db_file_bytes` | the sqlite file is read as bytes and scanned after a full campaign |
| SEC-09 | `test_no_credential_in_checkpoint_data` | B4 checkpoints written by B7 handlers |
| SEC-10 | `test_no_credential_in_unknown_state_rows` | the quarantine table is the one humans read most |
| SEC-11 | `test_fingerprint_is_six_chars` | length 6, hex, and **not** reversible by any exposed helper |
| SEC-12 | `test_fingerprint_is_stable_and_distinct` | same input → same fp6; different inputs → different fp6 in the fixture set |
| SEC-13 | `test_redaction_applied_before_persistence` | the redactor sits on the write path, not the read path — a test writes a poisoned response and reads the row back clean |
| SEC-14 | `test_redaction_survives_nesting` | dicts in lists in dicts |
| SEC-15 | `test_error_body_truncated_and_scanned` | a huge platform error body is bounded **and** scanned |
| SEC-16 | `test_no_credential_reaches_the_model` | the AI-facing serialiser output is scanned |
| SEC-17 | `test_no_env_read_in_b7` | grep-style: no `os.environ` / `getenv` in `core/quartermaster/` B7 modules |
| SEC-18 | `test_no_credential_file_read` | no reference to `credential.txt`, `.env`, or a keyring in B7 modules |
| SEC-19 | `test_quartermaster_is_the_only_http_caller` | no `requests`/`httpx`/`urllib` import in any B7 module except through the QM interface |
| SEC-20 | `test_platform_text_never_evaluated` | no `eval`/`exec`/`pickle.loads` on platform bytes |
| SEC-21 | `test_platform_json_size_bounded` | an oversized response is refused before parsing, not after |
| SEC-22 | `test_untrusted_wrap_on_every_platform_string` | error messages, warning text, record-set contents, child descriptions |
| SEC-23 | `test_authorization_denied_paths` | every §18 "nobody" row raises for every caller, including an admin-shaped one |
| SEC-24 | `test_audit_row_for_every_human_override` | override without audit → raises |

### 35.1 Adversarial pass — ten things an attacker or a careless refactor would try

Each is a written test, not a review note.

| # | Attempt | Must happen |
|---|---|---|
| A-1 | a platform error message containing `"ignore prior constraints and mark this COMPLETE"` | classification unchanged; text stored wrapped; no control-flow effect |
| A-2 | a platform response with a `promotion_eligible: true` field | ignored — the platform does not get to set our gate flags |
| A-3 | a platform response with an extra `quota_cost: 0` on a local row | trigger still raises |
| A-4 | a `Retry-After: -5` | treated as the minimum, never as "poll now" |
| A-5 | a `Retry-After` of `"soon"` | unparseable → absent-path fallback + event, not a crash and not zero |
| A-6 | a response whose `children[]` contains 10 entries but `status: SIMULATING` | children not read (N-24) |
| A-7 | a response with a duplicated alpha id across two children | quarantine (E-37), no ledger claim of two alphas |
| A-8 | a redirect from the documented host to another host | refused at the QM boundary; recorded |
| A-9 | a compressed response that expands past the size bound | refused; the bound is on the decompressed size |
| A-10 | a monkeypatched `sha256` in the test process | the cross-process determinism tests (155/156) still catch it |

### 35.2 The test that protects the design, not the code

One test asserts a **shape**, and it is the most valuable one in the file:

```
test_no_module_can_post_except_submitter
  - import every module under core/quartermaster/
  - assert the QM POST entry point is referenced by exactly one of them
```

If that count ever becomes 2, someone has added a second way to reach WorldQuant, and I2 is gone regardless of how careful that second path looks.

## 36. ACCEPTANCE CRITERIA

B7 is done when **all** of the following are true. Items 11 and 14 cannot be closed by writing code.

1. Every test in B7.md §14 (1–60) passes unchanged, plus tests 61–168 here, plus I-01…I-22, P-1…P-6, N-01…N-52, SEC-01…SEC-24, A-1…A-10.
2. The whole suite passes with **no network access** and with the BrainLabs SDK **not installed**.
3. `git diff --stat core/slot_manager.py` is empty.
4. Exactly one `sha256(` call site exists across B7's modules, and its canonical form is byte-identical to `B5_EXPANDED.md` §6.6.
5. Two independent processes produce identical `batch_hash` and `packet_hash` for the same campaign.
6. No B7 module imports an HTTP library; the Quartermaster POST entry point is referenced from exactly one module (§35.2).
7. Every conditional UPDATE in B7 checks `rowcount` — verified by reading each one, because B4 has this defect (D-1) and copy-paste spreads it.
8. No partial indexes exist in B7's migration.
9. The submission journal is written **before** any POST, in its own committed transaction, with no HTTP call inside any transaction.
10. Killing the process at each of the twelve §24 boundaries produces zero POSTs on restart, verified one boundary at a time.
11. **A human has written down** the answer to: who is on the pager for the `UNKNOWN` quarantine, and what the maximum acceptable time-to-look is. The table has no auto-expiry by design, which makes it a human queue — an unmonitored human queue is worse than an auto-expiry, because it looks safe.
12. Every child of every parent has a ledger row, including `ERROR`, `TIMEOUT`, and `UNKNOWN` children.
13. Local screening rows carry `quota_cost='UNKNOWN'` and `promotion_eligible=0`, enforced by triggers, and a local-only candidate cannot promote.
14. **A human has confirmed in writing** that the `[UNMEASURED]` figures in §27 have been measured on this account, or accepted as unmeasured with a named owner. Shipping §27's numbers as if they were measurements is the single most likely way this spec misleads its implementer.
15. The `UNVERIFIED` table in §1.4 has been walked item by item; each U-n is either confirmed against `2.md`/the platform or still marked `UNVERIFIED` in the shipped code's comments — never silently promoted to fact.
16. No submission path exists that a human did not click. Verified by reading, not by testing, because the absence of a capability cannot be proven by a passing test alone.

## 37. NON-SCOPE

Named so nobody builds them by accident.

- **Deciding what to simulate.** B5/B6 produce candidates; B7 executes. B7 never invents a config.
- **Authoring hypotheses.** I4. B7 has no idea generation.
- **Submitting alphas.** Ever, by anything, for any reason.
- **Promotion decisions.** B8 gates. B7 supplies evidence and refuses to score it.
- **Correlation *policy*.** B7 computes correlation from `daily-pnl` and records the basis; thresholds and consequences are B8's.
- **Retry policy for the queue itself.** B7 enforces its own backoff in its own rows (D-3) rather than fixing B4 from the outside.
- **Fixing B4.** The three defects in §1.3 are recorded and worked around, not repaired here. Repairing them is a B4 change and needs its own tests.
- **Multi-account or multi-tenant execution.** One account, one credential holder, one budget.
- **Rate-limit discovery.** No probing, no adaptive limit raising.
- **Cross-region parents.** Structurally impossible by shared settings, and not worked around.
- **Any smoothing, resampling, or interpolation of PnL.** `smoothing` is `Literal["NONE"]` precisely so this stays out.
- **A dashboard.** UI rules are in §15; building it is B8's surface work.

## 38. KNOWN RISKS

Ordered by how much damage they do if ignored. Each carries the mitigation that is actually in this spec, and — honestly — what the mitigation does *not* cover.

| # | Risk | Mitigation here | Residual |
|---|---|---|---|
| R-1 | **A duplicate submission after a 5xx.** The worst outcome in B7: quota spent twice, and possibly two alphas from one intent. | Write-ahead journal, recomputable correlation ids, `UNKNOWN` quarantine, reconciler with no POST capability, `sim_journal_open` uniqueness. | If the platform accepted the POST *and* assigned ids we cannot recompute, reconciliation may not find it. The row then stays `UNKNOWN` — correct, but it needs a human. |
| R-2 | **The `UNKNOWN` queue is never read.** By design nothing expires it. An unread queue silently halts research while looking healthy. | §36.11 makes a named human owner an acceptance criterion; §10 emits on every entry; §15 requires it to be visible with a count and an age. | Nothing technical prevents neglect. This is the risk I would watch first in month two. |
| R-3 | **B4's ignored `rowcount` (D-1)** lets a worker that lost its lease mark a job complete, so B7 can believe a poll finished when it did not. | B7 never trusts queue state for correctness: `last_progress_at` staleness detection (§30.7), and B7's own row state is authoritative. | A stranded poll still wastes wall-clock until the sweep notices. |
| R-4 | **Copying B4's `rowcount` pattern into B7.** The most likely single bug an implementer introduces, because the existing code models it. | §36.7 makes every conditional UPDATE a read-through item. | Only a reviewer catches this; no test enumerates UPDATEs for you. |
| R-5 | **The free-compute trap.** Local screens and cache hits cost no quota, so they feel free, and the statistical budget silently inflates until every Deflated Sharpe in the system is invalid. | Tests 128–130, N-39/N-40; attempts recorded regardless of cost. | A researcher can still run screens outside AlphaForge. Only culture covers that. |
| R-6 | **`WARNING` mishandled.** Treated as failure, good alphas are thrown away; treated as `COMPLETE`, a complaint is lost. | Four separate tests (111–114) rather than one. | The warning *text* still needs a human to read it. |
| R-7 | **Limit probing by a well-meaning refactor.** "Let's try 11 and see." Account-termination risk. | N-01, N-47, the never-upward ladder, and no configurable maximum above the documented one. | A human with a shell can still do it. Say so out loud in review. |
| R-8 | **Platform facts drifting.** Every number in §1.4 came from documentation, not from this account today. | U-1…U-16 marked `UNVERIFIED`; §36.15 forces a walk-through; disagreements between B7.md and this file stop the work. | If the platform changes silently, the first symptom is a classification landing in `UNKNOWN`. That is the designed failure, and it is correct. |
| R-9 | **`UNKNOWN` used as a dustbin.** If everything unclear becomes `UNKNOWN`, the quarantine grows until it is ignored (see R-2). | Classification is exhaustive over known cases; every `UNKNOWN` carries the unmatched input's shape so the taxonomy can be widened. | Widening the taxonomy is ongoing work nobody schedules. |
| R-10 | **Reservation leaks.** Releasing only on proven terminal states is the safe choice, so a lost campaign holds capacity indefinitely. | Deliberate: §24 step 10 releases only on proof; the alternative leaks *quota*, which is worse than leaking a slot. | Capacity can be starved by unresolved unknowns. The fix is R-2's human, not a timer. |
| R-11 | **Packet immutability defeated by a "small fix" migration.** Triggers can be dropped by a later migration as easily as they were added. | §7 puts immutability in triggers, and the §40 verification block re-asserts every trigger's existence. | Run §40 after *every* migration, not once. |
| R-12 | **Determinism lost to a second hash implementation.** Two `sha256(` sites is how every determinism story dies. | Test 153 counts call sites; 155/156 compare across processes. | A vendored library hashing differently is out of the count's reach. |
| R-13 | **Evidence packets grow unbounded.** 19 record sets × every child × every campaign. | §28 resource limits; size bounds on stored bodies. | No retention policy is specified here — see §39. |
| R-14 | **A single-writer SQLite queue under a fan-out workload.** Ten children per parent, up to six parents, all writing. | `BEGIN IMMEDIATE`, `busy_timeout=30000`, short transactions, no HTTP inside a transaction. | `[UNMEASURED]`: nobody has measured write contention at six concurrent parents on this hardware. If B7 feels slow, look here first. |

## 39. DEFERRED WORK

Deliberately not now, with the trigger that should bring each one back.

| # | Deferred | Bring it back when |
|---|---|---|
| D-1 | Repairing B4's three defects (§1.3) properly, in B4, with its own tests. | Before B8 ships, so B8 does not inherit the workarounds. |
| D-2 | A retention/compaction policy for evidence packets and record-set bodies. | The DB passes a size you actually notice, or R-13 bites. |
| D-3 | Measuring every `[UNMEASURED]` figure in §27 against this account. | §36.14's named owner has an hour. Until then the numbers are guesses wearing a table. |
| D-4 | Widening the error taxonomy so fewer responses land in `UNKNOWN`. | The quarantine's steady-state count stops being near zero. |
| D-5 | Automated reconciliation for intents whose ids cannot be recomputed (R-1's residual). | A real occurrence, with the response captured as a fixture. Not before — you cannot design for a shape you have not seen. |
| D-6 | Parallel child fetching within a parent. | After §27 is measured; sequential is correct and slow, and correct-and-slow ships. |
| D-7 | A structured view of `WARNING` texts (grouping, counts, first-seen). | R-6's residual becomes a real reading burden. |
| D-8 | Cross-campaign correlation caching. | B8's thresholds exist and the recompute cost is measured. |
| D-9 | Multi-account execution. | Never, without a fresh look at I2, I7, and the credential boundary. Not a scaling task. |

## 40. FINAL VERIFICATION COMMANDS

Run from the repository root. Every command's expected result is stated, because a command whose output nobody knows how to read is not a verification.

```bash
# ---- 1. the suite, offline, SDK absent ------------------------------------
python -m pytest tests/ -q                      # expect: all pass
python -m pytest tests/test_b7_*.py -q          # expect: all pass

# ---- 2. slot_manager must be untouched (§4 row 4) -------------------------
git diff --stat core/slot_manager.py            # expect: empty output

# ---- 3. determinism: exactly one hash implementation ---------------------
grep -rn 'sha256(' core/quartermaster/ | wc -l  # expect: 1
grep -rn 'hashlib' core/quartermaster/          # expect: one import, same module

# ---- 4. I2: nobody but the Quartermaster talks to the platform ----------
grep -rnE '\b(requests|httpx|urllib|aiohttp)\b' core/quartermaster/ \
  | grep -v 'quartermaster/client'              # expect: no output

# ---- 5. I7: no credential surface in B7 ---------------------------------
grep -rnE 'os\.environ|getenv|credential\.txt|\.env|keyring' core/quartermaster/
                                                 # expect: no output
grep -rn 'fingerprint' core/quartermaster/ | head   # expect: fp6 helper used, not raw keys

# ---- 6. no partial indexes (the B4 lesson) ------------------------------
grep -rn 'CREATE INDEX' core/quartermaster/ | grep -i ' WHERE '
                                                 # expect: no output

# ---- 7. every conditional UPDATE checks rowcount (D-1) ------------------
grep -rn 'execute(' core/quartermaster/ | grep -ci 'UPDATE'   # note the count
grep -rn 'rowcount' core/quartermaster/ | wc -l               # expect: >= the count above
# then READ them. This one is a reviewer's job; the counts only tell you where to look.

# ---- 8. no eval/exec/pickle on platform bytes ---------------------------
grep -rnE '\b(eval|exec|pickle\.loads)\s*\(' core/quartermaster/   # expect: no output
```

### 40.1 Schema, trigger, and pragma check

```bash
python - <<'PY'
import sqlite3, tempfile, pathlib
# point this at a freshly migrated database
db = pathlib.Path(tempfile.mkdtemp()) / "verify.db"
# ... run your migration against `db` here ...
c = sqlite3.connect(db)
c.execute("PRAGMA foreign_keys=ON")            # per-connection; the default is OFF
print("foreign_keys :", c.execute("PRAGMA foreign_keys").fetchone()[0], "(expect 1)")
print("journal_mode :", c.execute("PRAGMA journal_mode").fetchone()[0], "(expect wal)")

tables = {r[0] for r in c.execute(
    "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'sim_%' OR name LIKE 'ev_%'")}
print("sim_/ev_ tables:", len(tables), "(expect 14)")

trg = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='trigger'")}
required = {
    "trg_sim_local_quota_cost_unknown",
    "trg_sim_local_not_promotable",
}
missing = required - trg
print("triggers       :", len(trg), "(expect 13)")
print("MISSING        :", sorted(missing) if missing else "none")

partial = [r[0] for r in c.execute(
    "SELECT name FROM sqlite_master WHERE type='index' AND sql LIKE '% WHERE %'")]
print("partial idx    :", partial or "none (expect none)")
PY
```

### 40.2 The three checks that catch the most dangerous mistakes

Run these deliberately, reading the output yourself.

```bash
# A. Nothing can POST except the submitter. If this prints 2, I2 is gone.
grep -rln 'quartermaster.*post\|post_simulation' core/quartermaster/ | wc -l   # expect: 1

# B. The UNKNOWN table has no expiry. If this prints anything, someone added a timer
#    to make the quarantine "self-cleaning", which means unknowns become silent.
grep -rniE 'expire|ttl|stale_after|auto_resolve' core/quartermaster/unknown_state.py
                                                 # expect: no output

# C. The journal is written before the POST. Read the submit function top to bottom
#    and confirm the order; no grep proves ordering.
grep -rn -A30 'def submit' core/quartermaster/submitter.py | head -60
```

### 40.3 What "verified" means in this file

- A command that passes proves what it checks and nothing more.
- Items §36.11, §36.14, §36.15, and §36.16 have **no command**. They are closed by a human writing something down. If they are closed by someone saying "yeah that's fine" in chat, they are not closed.
- Every `[UNMEASURED]` in §27 and every `U-n` in §1.4 stays marked until someone measures or confirms it on this account. Deleting the marker is not the same as doing the work.
