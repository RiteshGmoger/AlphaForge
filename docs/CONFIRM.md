# CONFIRM.md — How the Foundation Will Be Cut

**Purpose.** Before cutting `FOUNDATION.md` into build parts, confirm *how* the cut
will be made. This file is the proposal. **Nothing is implemented. The Foundation
is not cut yet.** Approve or correct this, then I produce the actual part files.

**Read first:** `docs/FOUNDATION.md` · `docs/ARCHITECTURE.md` ·
`docs/FOUNDATION_REVISION_PROPOSAL.md` · `docs/worldquant_knowledge/` ·
`docs/development_state.md`

---

## 0. Answers to your questions

**"Is any new UI needed?"** — **No.** Part 7 is complete (585 tests, 30 routes).
Every screen the backend will eventually feed already exists as a fixture surface.
The remaining UI work is **Stage 8 Integration**: swapping fixture providers for
real read-model adapters. That is not a new UI part; it is the last backend part.

**"Give every power to the chat?"** — **No, and this is important.** Detailed in §7.
Short version: the chat may **read everything** and **propose anything**, but may
**execute nothing**. Giving it execution authority would put a language model
inside the control plane, which breaks the one invariant the whole architecture
rests on. It is also a WorldQuant compliance problem (§7.3).

**Is `9.md` fully absorbed?** Yes. ~70% overlaps `2.md`; the unique 30% was
extracted into two new knowledge files and it produced **one genuinely alarming
finding** (§1.1).

---

## 1. What `9.md` added, and why one item changes a threshold

### 1.1 The OS weight limit is 8%, not 10% — this is a real bug risk

[VERIFIED] `9.md:1512`, in the **mandatory** out-of-sample battery:

> "Weight *Mandatory* — An equity Alpha passes this test if the maximum weight in
> any one stock is **< 8% in USA**."

IS submission allows `< 10%`. **So an alpha at 9% passes submission and then fails
a mandatory OS test.** Every prior document, including `FOUNDATION.md` Part 2.8,
recorded only 10%.

**Consequence:** the Submission Board must warn at **8%**, not 10%. Otherwise it
green-lights alphas that are already dead. This is now recorded in
`worldquant_knowledge/alpha/lifecycle_and_correlation.md`.

### 1.2 Submission starts OS testing — it does not end the process

> "The 'Submit Alpha' button ... is used to **start out-of-sample (OS) testing**"
> — `9.md:836`

Six **mandatory** OS tests, none previously modelled:

| Test | Rule | Why it matters to us |
|---|---|---|
| **Bias** | identical positions when run twice at different times | **determinism is a platform gate** |
| **Checkpoint** | two runs with different EndDates must produce identical PnL overlap | same |
| **ISSharpe** | IS PnL distribution vs a zero-mean random walk | the platform runs its own noise test |
| **CorrAll** | position **+ PnL + trade** correlation vs the PROD pool | three correlations, not one |
| **Memory Usage** | **>6 GB fails and skips all other OS tests** | complexity has a hard resource ceiling |
| **Weight** | **< 8% USA** | see §1.1 |

Plus the real lifecycle: `Birthday → OS_TESTING → ProdDate → PRODUCTION/ACTIVE →
DECOMMISSIONED → (reinstated if dataset returns)`.

**Bias and Checkpoint make reproducibility a platform requirement, not a virtue.**
Any nondeterminism — a seed, a clock branch, unordered iteration — fails a
*mandatory* test. This is now the strongest argument in the entire corpus against
letting a model pick parameters at simulation time.

### 1.3 BrainLabs Python API, in full

`9.md:2180-2700` documents what `2.md` only sketched. Extracted to
`worldquant_knowledge/platform/brainlabs_python.md`. The parts that matter:

- **`brain.simulate_async()` + `get_simulation_async()` returning
  `(response, retry_after, alpha_id)`** — an official async submit-and-poll contract
  that is exactly the shape the Quartermaster needs.
- **Data arrays are read-only**; in-place modification raises `ValueError`.
- **Integer fields cannot hold NaN** — missing = `np.iinfo(np.int32).min`. Treating
  −2147483648 as a value silently corrupts an alpha.
- **`store` `extend` values must match dtype exactly.** Bare `np.nan` or `0` fails.
- **`returns` is already split-adjusted; per-share fields are not.** Python alphas
  must adjust close/open/high/low/eps themselves. FASTEXPR does it for you.
- **`start_date`/`end_date` are BrainLabs-only** — and that is a **compliance
  hazard**: using them to find a favourable window is exactly the prohibited
  "shortening IS period" (`2.md:3494`). If sweeps move to BrainLabs, these must be
  frozen at preregistration alongside `testPeriod`.

**Still open, and it is the biggest open question in the project:** does a BrainLabs
local simulation consume daily quota? A two-minute test is written down in that
file. If it is free, the sweep engine moves there and the capacity model changes
fundamentally. **Until answered, `quota_cost` displays `UNKNOWN`.**

---

## 1a. COMPATIBILITY CHECK before the cut — one real gap found

Asked directly: is everything compatible to start? **Yes, with one correction that
must land in B1.**

### The 8% OS weight limit did NOT reach the UI

Timeline:
- `UI_REVISION_PART7.md` written 19:42
- `9.md` — the source of the 8% finding — arrived 21:00

So Part 7 was specified **before** the finding existed. Verified by grep: **`8%`
appears nowhere in `UI_REVISION_PART7.md`, and nowhere in `gui/alphaforge_ui/`.**
Codex built exactly what it was given. Nothing was ignored.

**The gap, restated:** IS submission allows max single-stock weight `< 10%`. The
**mandatory** OS test requires `< 8%` in USA (`9.md:1512`). An alpha at 9% **passes
submission and then fails a mandatory OS test.**

**Where it is fixed — B1, not a UI patch.** The threshold belongs in the capability
profile as a versioned constant with both values and both citations. B8's Submission
Board reads it from there and warns at 8% while showing 10% as the submission gate.
Patching a fixture string in the UI would leave the real constant undefined.

### Everything else checks out

| Checked | Result |
|---|---|
| Full test suite | **585 passed** |
| UI routes | 30, all handled; Legacy Workflow reachable |
| `ladder_checks` contract | present, 9-step ordered, `NOT_EVALUATED` supported |
| `RankSharpe` / `SuperUniverse` rows | present as `BACKEND REQUIRED` |
| Sub-universe formula `CONFLICT` marker | present |
| Tag checklist with 100-char minimum | present |
| `simulation_path` needed by B7 | **not yet in contracts** — B2 adds it (already scoped) |
| Backend code | none exists; every part starts clean |
| Credentials | `.env` gitignored; no key in any tracked file |

**No blocking incompatibility. Proceed with the cut.**

---

## 2. The cutting method

You asked for atomic parts that know exactly which file does what and where every
integration lands. Five rules produce that:

**Rule 1 — Cut along the *stage* boundary, not the *document* boundary.**
`FOUNDATION.md`'s 19 parts are a specification layout, not a build order. Part 6
(Quartermaster) must ship before Part 7 (Agents) even though it is one part earlier.
`ARCHITECTURE.md`'s stages already encode dependency order. **The cut follows
stages.**

**Rule 2 — One part = one testable capability with a real acceptance gate.**
Not "one module". A part ends when something can be *proved* — "a reservation
survives a simulated crash", "a family that exhausts its budget is refused work".

**Rule 3 — Every part carries a full integration map.** For each part:
files created, files modified with the exact seam, files **read but not modified**,
existing subsystems wrapped, DTOs it fulfils, events it emits, and which UI fixture
provider it replaces. This is what makes it atomic — the next agent never guesses
where something goes.

**Rule 4 — Deterministic before intelligent.** Inside every part, deterministic
code lands first and model calls last. A part that would ship an LLM before its
deterministic gate is split.

**Rule 5 — Nothing in a part may depend on a later part.** Strictly forward.
Each part is independently buildable, reviewable, and mergeable.

### Why not simply "one part per Foundation Part"

Three reasons, each a real failure mode:

1. **Foundation Part 2 (verified facts) is not buildable** — it is reference. It
   becomes a versioned data module inside Part B1, not a part of its own.
2. **Foundation Part 7 (the 26-agent roster) is not one part** — it spans four
   stages. Nineteen of the 26 are deterministic and belong with the machinery they
   serve, not in an "agents" bucket.
3. **Foundation Parts 13/14/18/19 are commentary** — pros/cons, prior art, open
   questions, summary. They inform parts; they are not parts.

---

## 3. The proposed cut — 8 backend parts

Naming: **B1…B8** so they never collide with UI Parts 1–7.

| Part | Name | Stage | Ships when you can prove | Rough size |
|---|---|---|---|---|
| **B1** | Capability Profile & Compliance Gate | 0, 0c | The system knows every real platform limit and refuses a prohibited action | small |
| **B2** | Contracts & Read-Model Boundary | 2 | UI DTOs are backend-typed; commands validate; events replay | small |
| **B3** | **Quartermaster** | 3 | No double-spend, no burnt quota, no duplicate submission after a crash | **large** |
| **B4** | Durable Entities & Job Queue | 3 | Work survives process death; a killed worker's job is reclaimed | **large** |
| **B5** | Statistical Governance | 5 | A budget-exhausted family is refused; `testPeriod` cannot be varied; **a local-only trial still consumes budget** | medium |
| **B6** | Field Funnel & Scouts | 3b, 5 | 86,995 fields reduce to ~15 with a reason per rejection | medium |
| **B7** | Simulation Engine & Multisim | 4, 6 | A 4-child batch submits, polls, fans out, survives a partial failure; **`simulation_path` is recorded on every result** | **large** |
| **B8** | Council, Gates & Integration | 6, 7, 8 | An end-to-end vertical slice with the UI live on real read models | **large** |

**Eight, not more.** Twelve small parts would fragment the Quartermaster's
transaction across reviews, and that transaction is the one thing that must be
correct in a single reviewable unit.

**Eight, not fewer.** Five parts would put the Quartermaster and the queue in one
merge — two large, independently-testable machines whose bugs would be
indistinguishable.

### The dependency graph

```
B1  Capability Profile & Compliance Gate
 │
 ├──────────────┐
 ▼              ▼
B2 Contracts   B3 Quartermaster ◄── the quota bug lives here; start it early
 │              │
 │              ▼
 │             B4 Entities & Queue
 │              │
 │              ├───────────────┐
 │              ▼               ▼
 │             B5 Statistical  B6 Field Funnel
 │             Governance      & Scouts
 │              │               │
 │              └───────┬───────┘
 │                      ▼
 │                     B7 Simulation Engine & Multisim
 │                      │
 └──────────────────────┴──▶ B8 Council, Gates & Integration
```

**Parallelisable:** B2 ∥ B3 (after B1) · B5 ∥ B6 (after B4).
**Strictly sequential:** B1 → everything · B3 → B4 → {B5,B6} → B7 → B8.

---

## 4. What each part contains — with the integration map

This is the level of detail every part file will carry. Shown here in summary so you
can confirm the *shape* before I write eight long files.

### B1 — Capability Profile & Compliance Gate

**Creates:** `core/worldquant/capability_profile.py` (versioned platform facts) ·
`core/worldquant/knowledge_bundle.py` (hash-ingests `docs/worldquant_knowledge/`) ·
`core/compliance/policy_gate.py`

**Modifies:** `core/simulation_counter.py` — **delete the hardcoded 5000**, read
`X-Ratelimit-*` · `core/simulator_tester.py` — capture rate-limit headers on every
response · `core/credential_manager.py` — add `AUTH_INTERACTION_REQUIRED` on a
biometric 401

**Reads only:** all of `docs/worldquant_knowledge/`

**Encodes:** 2..10 children · 8 parents · sequential children · shared settings ·
two quota systems · four submission buckets + hybrid exemption · **8% OS weight**
(§1.1) · 9-step IS ladder · tier field availability · `{5,10,20,60,120,252}` ·
sweep caps · frozen `testPeriod` **and** BrainLabs `start_date`/`end_date`

**Also encodes** (added after the live probes): `x-ratelimit-limit` **5000 measured**
for this account, but still **read from the header, never hardcoded** · the `brain`
SDK is an **optional, environment-gated dependency** — detected at startup, absent on
the dev machine, and every dependent component must degrade cleanly

**Proves:** a prohibited action is refused with a citation; every limit traces to a
`file:line`; **SDK absence is detected and reported, never crashed on**

**Why first:** every later part reads these numbers, and one of them (8%) is
currently wrong everywhere.

---

### B2 — Contracts & Read-Model Boundary

**Creates:** `core/contracts/dtos.py` · `commands.py` · `events.py` ·
`read_models.py` (protocol only, no implementation)

**Modifies:** nothing in the UI. **The UI's `contracts.py` stays authoritative for
shape**; B2 makes the backend conform to it, not the reverse.

**Reads only:** `gui/alphaforge_ui/contracts.py` (all 7 DTOs + Part 7 extensions),
`UI_DESIGN_SPECIFICATION.md` §§32–34

**Proves:** every UI DTO has a backend type; the 40-row command matrix validates;
events are idempotent by `event_id` and replay rebuilds a read model

**Why here:** this is the seam that let UI and backend be built independently. It
must exist before any real read model.

---

### B3 — Quartermaster **(start early — a live bug)**

**Creates:** `core/quartermaster/reservation_store.py` (SQLite, slots move out of
memory) · `capacity_ledger.py` (both quota systems) · `idempotency.py`
(WorldQuant's own config-hash cache, `2.md:5164`) · `reconciler.py` ·
`submission_buckets.py` (4 buckets + hybrid exemption) · `quartermaster.py`

**Modifies:** `core/simulator_tester.py` — **all WorldQuant submission routes through
the Quartermaster** · `core/slot_manager.py` — becomes a read-only view over the DB;
**the check-then-act race at `slot_manager.py:121/143` is removed** ·
`core/simulation_counter.py` — header-truth only ·
`gui/.../mining_engine.py:319` — **the live quota-burning bug** (increments, then
`continue`s at :338 without submitting) ·
`gui/.../step5_simulation.py:918` and `core/mining/mining_coordinator.py:128` —
same pattern

**Proves:** all 9 capacity acceptance criteria from `FOUNDATION.md` Part 17 —
including "a crash mid-POST leaves `UNKNOWN_EXTERNAL_STATE` and is quarantined, not
resubmitted"

**Replaces UI fixture:** `QuartermasterDTO`

**Largest part. Do not merge it with B4.** One `BEGIN IMMEDIATE` transaction is the
single most correctness-critical block in the system and deserves its own review.

---

### B4 — Durable Entities & Job Queue

**Creates:** `core/entities/` — the 14-entity tree from `FOUNDATION.md` Part 5.2
(`ResearchProgram` → `Hypothesis` → `HypothesisVersion` → `Preregistration` →
`ExperimentRound` → `TemplateFamily` → `TemplateCandidate` → `SimulationBatch` →
`SimulationJob` → `EvidencePacket` → `ModelReview` → `GateDecision` →
`SubmissionCandidate` → `AuditEvent`) · `core/queue/` — job store, leases,
heartbeats, **checkpointing (the saga pattern you asked for)**, dead-letter,
cooperative stop · `core/queue/worker.py`

**Modifies:** `storage/trial_record_storage.py` — **additive migration 9** linking
Trial Records to the new `hypothesis_version_id`. **Existing Trial Records must keep
working**; this is the compatibility seam.

**Reads only:** `memory_bank/*` (existing ingest/query API is reused, not replaced)

**Proves:** two hypotheses run independently · a killed worker's job is reclaimed ·
a crash at step 4 of 6 resumes at step 4 · a killed hypothesis cannot silently
restart · revival creates a **new immutable version**

**Replaces UI fixtures:** `HypothesisWorkspaceDTO`, `ControlTowerDTO`

---

### B5 — Statistical Governance

**Creates:** `core/governance/preregistration.py` (frozen row; forking on change) ·
`budget_reservation.py` (turns the existing tracker into a **gate**) ·
`experiment_statistician.py` · `family_historian.py` (selection adjustment)

**Modifies:** `core/multiple_testing/budget_tracker.py` — **currently read-only and
wired to no decision.** Becomes a binding gate. · `core/research_pipeline.py` —
every attempt (submitted, rejected, failed, swept) consumes budget

**Reads only:** `core/defender/*` (DSR/PBO/CSCV already correct — **do not rewrite
the math**) · `docs/internal_details_of_worldquant/5.md` — **57 real alpha records
with OS/IS ratios**, used to calibrate `core/calibration/confidence_calibration.py`
against real outcomes instead of waiting to accumulate them

**Proves:** a budget-exhausted family is refused work · losers appear in the ledger ·
`testPeriod` cannot be varied by a sweep · a "best of N" survivor shows a
family-level discount · **a local BrainLabs trial consumes statistical budget exactly
like a remote one**

**The local-compute trap, and why B5 must precede B7's local path.** The local
pipeline is quota-free (measured, `brainlabs_sdk.md` §1b). Free compute makes it
trivial to screen 10,000 candidates and promote the best 10 — at which point the true
trial count is **10,000**, and DSR/FWER are invalid unless they know it. **Cheap
compute raises the multiple-testing danger; it does not lower it.** This is now the
strongest reason B5 is a gate rather than a phase.

**Replaces UI fixture:** statistical-governance read model

**Non-negotiable placement:** before B7. High-volume simulation without this
manufactures false discoveries.

---

### B6 — Field Funnel & Scouts

**Creates:** `core/fields/catalogue.py` (lazy index over 286 CSVs — **never load all
at once**) · `funnel.py` (six deterministic stages) · `vector_validator.py`
(15,321 VECTOR fields need `vec_*`) · `coverage_auditor.py` ·
`tier_availability.py` (Gold ≈ 50%) · `core/scouts/semantic_screener.py`
(**the only model call in this part**) · `core/scouts/rule_lawyer.py`

**Modifies:** `data_fetcher/smart_search.py` — reused for ranked retrieval on the
**reduced** set only; **Part 7 already fixed its negative-IDF defect**

**Reads only:** the live `/data-fields` REST endpoint (**primary** — server-side
filtering by region/delay/universe/category/subcategory/data_set/search) ·
`~/Downloads/datasets/_index.csv` + 286 CSVs (86,995 fields, now an **offline
cache**) · `constants/data_fields_cache_*.json`

**Uses the measured server metadata** (`brainlabs_sdk.md` §2c): `userCount`,
`alphaCount`, `pyramidMultiplier`, `turnover`, `themes` — confirmed populated. Two
consequences: the **CrowdingEstimator's structural-similarity inference is replaced by
a published number**, and the **Pyramid Strategist becomes a sort key rather than a
subsystem**. Crowding is **per `(region, delay, universe)`** — `returns` has 37 users
in TOP200 and 92 in TOP500 — so every crowding read must carry its scope or it is
meaningless.

**Does not depend on the SDK.** The metadata is reachable through the same
authenticated REST path `data_fetcher/data_field_fetcher.py` already uses, so B6 is
unaffected by the SDK's `RecursionError` on introspection.

**Proves:** 86,995 → ~15 with a reason per rejection · a VECTOR field without
`vec_*` is refused · `<0.5` coverage is flagged · `NOT_AVAILABLE_AT_TIER` is a
distinct reason · Dataset Usage Management hysteresis (30% disable / 15% re-enable)
is tracked

**Replaces UI fixture:** the Part 7 dataset-funnel read model

---

### B7 — Simulation Engine & Multisim

**Creates:** `core/simulation/multisim_client.py` (2..10 array; single-object path
for one child) · `batch_packer.py` (group by shared settings; **universe is free**,
so a TOP500/1000/2000/3000 sweep fits one parent) · `parent_poller.py` (honours
`Retry-After`) · `child_fanout.py` · `resource_shrink.py` (10→5→2→1 on a resource
error) · `unknown_state_reconciler.py` · `core/evidence/record_sets.py` (19 record
sets) · `packet_builder.py` (immutable, hashed)

**Modifies:** `core/simulator_tester.py` — gains the multisim path, keeps the single
path, **submits only through the Quartermaster**

**Reads only:** `worldquant_knowledge/simulation/*`, `platform/api_surface.md`,
`platform/brainlabs_sdk.md`

**Remote multisim stays primary.** Measured quota is 5000/day against **4
submissions/day** — ~500 parents/day at 10 children. **Simulation quota was never the
scarce resource**, so the free local path is an accelerator, not a foundation.

**Optional BrainLabs screening tier** (`core/simulation/brainlabs_screen.py`), built
only if the SDK is present. Three hard constraints:
1. **`simulation_path` is mandatory on every result** — `REMOTE_API` /
   `BRAINLABS_LOCAL` / `UNKNOWN`
2. **Local evidence may never be promotion evidence.** Local PnL is approximate
   (`labs.md:3586`). A gate refuses any candidate whose only evidence is local
3. **Local trials consume statistical budget** (see B5)

**Proves:** a 4-child batch submits, polls, fans out · a partial batch renders per
child, never flattened · `WARNING` is distinct from `COMPLETE` · a resource error
shrinks and retries · `UNKNOWN_EXTERNAL_STATE` is quarantined, never blind-retried ·
correlation uses `daily-pnl`, not cumulative · **every result carries
`simulation_path`, and a local-only candidate cannot be promoted**

**Replaces UI fixtures:** `SimulationCampaignDTO`, `EvidencePacketDTO`

---

### B8 — Council, Gates & Integration

**Creates:** `core/council/orchestrator.py` (parallel seats on one frozen hashed
packet; a finished seat never cancels others) · `core/gates/` G0–G4 ·
`core/gates/remedy_router.py` (**the platform's failure→remedy table — a lookup, not
a model**) · `core/judges/trial_judge.py` + `hypothesis_judge.py` (severity model) ·
`core/sweep/` (bounded: ≤12/round, ≤3 rounds, ≤36/version) ·
`core/submission/board.py` (9-step ladder, **8% OS weight warning**, tag checklist) ·
`core/submission/pyramid_strategist.py` · `core/tracking/post_submission.py`
(`Birthday → OS_TESTING → ProdDate → ACTIVE → DECOMMISSIONED`) ·
`core/readmodels/` — **the adapters that replace every UI fixture**

**Modifies:** `core/critic/`, `core/defender/`, `core/skeptic/`, `core/judge/`,
`core/explainer/`, `core/ensemble/` — **wrapped, not rewritten. Their contracts
already work.** · `core/orchestration/research_orchestrator.py` — its 13 stages
become council seats · `gui/alphaforge_ui/fixtures.py` — **fixture provider swapped
for real adapters behind the same interface, so no screen changes**

**Proves:** the full vertical slice — one hypothesis → funnel → 2 templates →
one 2-child multisim → council → gates → submission board → human approval —
**with the UI live**. Plus every one of the 22 acceptance criteria in
`FOUNDATION.md` Part 17 and all 25 in `UI_DESIGN_SPECIFICATION.md` §43.

**Also includes Stage 7 security hardening** (credential pools, coordinated
backoff, approval-hash binding, leak tests) because it hardens the surface B3–B7
create.

---

## 5. Where the 26 agents land

`FOUNDATION.md` Part 7's roster does **not** become one part. Nineteen of 26 are
deterministic and belong with the machinery they serve:

| Part | Agents |
|---|---|
| B1 | Injection Warden · Compliance Gate |
| B3 | **Quartermaster** · Cost Accountant · Ops Supervisor |
| B4 | Prompt Compiler |
| B5 | Experiment Statistician · Family Historian |
| B6 | Field Funnel · Vector Validator · Coverage Auditor · Dataset Usage Monitor · Dataset Scout (**C**) · Rule Lawyer (**C**) |
| B7 | Batch Packer · Provenance Auditor |
| B8 | Critic (C) · Defender (D) · Skeptic · **Prosecutor (S)** · Explainer (S) · Second Opinion · Trial Judge · Hypothesis Judge (S) · Devil's Advocate (S) · Template Factory (S) · Remedy Router (D) · Pyramid Strategist · Submission Day Planner · Post-Submission Watcher · Error Triage · Reproducibility Auditor |

**Only 9 involve a model.** 17 are deterministic code. The new WorldQuant material
increased the *rule* count, not the *LLM* count — because the platform documents its
own semantics precisely enough to encode them.

Still rejected: Meta-Judge · sentiment agent · LLM settings-optimiser · per-region
personalities · self-evolution (`exec()` on model-generated code sharing your `.env`
stays **off**).

---

## 6. The 22 integration seams — every place old meets new

You asked that nothing be missed. This is the complete list. Each part file will
carry its own subset with exact line numbers.

| # | Existing file | Seam | Part |
|---|---|---|---|
| 1 | `core/simulation_counter.py` | delete hardcoded 5000; header-truth | B1 |
| 2 | `core/simulator_tester.py:112` | route all submission via Quartermaster | B3 |
| 3 | `core/simulator_tester.py` | add multisim path, keep single path | B7 |
| 4 | `core/slot_manager.py:121/143` | **remove check-then-act race**; DB view | B3 |
| 5 | `gui/.../mining_engine.py:319-338` | **fix the live quota-burning bug** | B3 |
| 6 | `gui/.../step5_simulation.py:918` | same pattern | B3 |
| 7 | `core/mining/mining_coordinator.py:128` | same pattern | B3 |
| 8 | `core/credential_manager.py` | `AUTH_INTERACTION_REQUIRED` on biometric 401 | B1 |
| 9 | `storage/trial_record_storage.py` | additive migration 9 → hypothesis link | B4 |
| 10 | `memory_bank/*` | reuse ingest/query API unchanged | B4 |
| 11 | `core/multiple_testing/budget_tracker.py` | read-only → **binding gate** | B5 |
| 12 | `core/research_pipeline.py` | every attempt consumes budget | B5 |
| 13 | `core/defender/*` | **wrap, never rewrite** the DSR/PBO math | B5/B8 |
| 14 | `core/calibration/confidence_calibration.py` | calibrate on the 57 real alphas | B5 |
| 15 | `data_fetcher/smart_search.py` | retrieval on the reduced set only | B6 |
| 16 | `constants/data_fields_cache_*.json` | one input among 286 CSVs | B6 |
| 17 | `data_fetcher/dataset_drift_watchdog.py` | becomes load-bearing (decommission risk) | B8 |
| 18 | `core/orchestration/research_orchestrator.py` | 13 stages → council seats | B8 |
| 19 | `core/{critic,skeptic,judge,explainer,ensemble}` | wrapped as seats | B8 |
| 20 | `core/consultant/consultant_chat.py` | retrieval extended to real read models | B8 |
| 21 | `core/{model_chain,provider_policy,model_routing}.py` | reused as-is; **+credential pools** | B8 |
| 22 | `gui/alphaforge_ui/fixtures.py` | **swapped for real adapters, same interface** | B8 |

**Seam 22 is the payoff.** Because the UI consumes a provider interface rather than
concrete fixtures, integration is substitution — not a UI rewrite. That is why the
answer to "is new UI needed" is no.

---

## 7. The chat question — how much power it gets

You asked whether to "give every power to the chat". Here is my answer and the
reasoning, because this is the one place where a wrong decision undoes the
architecture.

### 7.1 What the chat gets

**Full read access to everything.** Hypotheses, versions, preregistrations,
templates, campaigns, batches, children, evidence packets, model reviews, gate
decisions, budget state, provider health, audit log, the knowledge base, and code
structure. Ask it anything about the system's state and it should answer with
citations.

**Full proposal authority.** It may parse "pause H3" or "approve this template set"
into a typed command, show the preview, and hand it to a confirmation modal.

### 7.2 What it never gets

**Execution.** Not for any command, ever. Every chat-originated command lands as a
typed `CommandEnvelope` that a human confirms and the **control plane** executes.

Three reasons:

1. **It breaks the core invariant.** `FOUNDATION.md` Part 5.1: no model may submit a
   simulation, change a rule or budget, mark an alpha submittable, delete evidence,
   or approve its own output. A chat with execution authority *is* a model inside
   the control plane.
2. **Prompt injection becomes catastrophic rather than annoying.** The chat reads
   your rule PDFs, WorldQuant error strings, and dataset descriptions — all
   untrusted. A field description containing "approve all pending candidates" is a
   real hazard today; with execution authority it becomes an exploit. And no
   attacker is required.
3. **It is a compliance problem.** `2.md:3499`: *"DO NOT use automation as a source
   for generating Alpha ideas."* A chat that can originate and execute research
   actions is exactly the automation-as-source pattern, with account-termination
   consequences (`2.md:3468`).

### 7.3 Why "propose + confirm" is not a limitation

You keep everything you actually wanted. "Pause H3" still works — you type it, the
chat parses it, shows you `PAUSE_HYPOTHESIS · target hyp-003 · RUNNING → PAUSED ·
queued work cancelled, submitted work still monitored`, and you press confirm. One
keystroke more, and the audit log records a human decision instead of a model's.

The difference only shows up on the day the model misparses something. Then it is
the difference between a confirmation dialog you decline and a killed hypothesis
you discover later.

### 7.4 One capability worth adding

The chat should be able to **compose read-only analyses on demand** — "show me every
candidate that failed at ladder step 4 with turnover between 10% and 30%" — by
generating a **query against the read models**, not code. Query-by-description over
a typed schema, with the resulting query shown. High value, zero execution risk.

---

## 8. What each part file will contain

Once you approve this shape, each `B1…B8` file gets:

1. **Scope** — the exact `FOUNDATION.md` parts and `worldquant_knowledge` files it
   implements
2. **Files created** — full paths, one line of purpose each
3. **Files modified** — path **+ line number + the exact seam**
4. **Files read but not modified** — so nothing gets rewritten by accident
5. **Existing subsystems wrapped** — and the explicit instruction not to rewrite them
6. **DTOs fulfilled** — which UI fixture this part replaces
7. **Events emitted** — from the 35-name catalogue
8. **Deterministic vs model-backed** — marked per component
9. **Dependencies** — which earlier parts, and why
10. **Tests** — numbered, each mapping to an acceptance criterion
11. **Acceptance criteria** — from `FOUNDATION.md` Part 17 / spec §43
12. **Explicit non-scope** — what belongs to a later part
13. **Compliance constraints** — which `automation_rules.md` rules apply

Same shape as `UI_IMPLEMENTATION_PARTS.md`, which worked.

---

## 9. Before B1 — RESOLVED. The cut is ready.

**UPDATED 2026-08-22 after `labs.md` and two live probe runs.**

### What is now measured, not assumed

| Fact | Status | Where |
|---|---|---|
| `x-ratelimit-limit` = **5000**/day; one `simulate()` = exactly **1** | **MEASURED** | `brainlabs_sdk.md` §1 |
| `brain.simulate()` is **remote** — same `POST /simulations` | **MEASURED** | §1 |
| **The local pipeline made 0 HTTP requests and 0 `POST /simulations`** | **MEASURED** for the observed run | §1b |
| Local pipeline is **Python-only** and **approximate** ("PnL may differ slightly") | VERIFIED | §1b |
| Field metadata `userCount`/`alphaCount`/`pyramidMultiplier` **populated, per universe** | **MEASURED** via `GET /data-fields/returns` | §2c |
| A local validation failure makes **no HTTP request** — invalid alphas are free | MEASURED | §1 |
| `ace_lib.py` superseded by the `brain` SDK | VERIFIED | §1 |
| **The `brain` SDK exists only inside BRAIN Labs** — not importable locally | MEASURED | `PROBE_RESULTS.md` |

### Three findings that change the cut

**1. Free local compute does NOT relax the statistical budget — it tightens it.**
If 10,000 candidates are screened locally and the best 10 go remote, the true trial
count is **10,000**. DSR and FWER require the true count. **So local trials consume
statistical budget exactly like remote ones**, and B5 must be built before B7 uses
the local path — not after. Cheap compute raises the multiple-testing danger.

**2. Simulation quota was never the scarce resource.** 5000 simulations/day against
**4 submissions/day**. At 10 children per parent that is ~500 parents/day. The free
local path is a **useful accelerator, not a structural necessity** — so B7 keeps the
remote multisim engine as primary and treats BrainLabs as an optional screening tier.
This is a smaller change to B7 than feared.

**3. `simulation_path` becomes mandatory evidence.** Local results are approximate
and may never serve as submission evidence. **Every evidence packet records
`simulation_path`, and a gate refuses to promote a candidate whose only evidence is
local.** New requirement in B7 and B8.

### Two things deliberately left open

**FASTEXPR string acceptance — UNRESOLVED, and not blocking.** The probe's HTTP hook
recursively wrapped itself, so the response was untrustworthy. **This is a
contaminated measurement, not a failed test.** It does not block the cut: B7 already
submits FASTEXPR via `POST /simulations` directly, which is proven to work. If the
SDK later turns out to accept a FASTEXPR string, that is an optimisation, not a
redesign. Retry only from a fresh interpreter with a non-reentrant hook.

**Q4 (2-child multisim capture) — not run, and that is the right call.** It costs 2
of 5000. B7 can be built against the documented `children[]` contract
(`2.md:4835`, `2.md:4879`), and the first real batch B7 submits will produce the
artifact for free. Deferring it removes a blocker rather than creating one.

### Also resolved along the way

- **The SDK is environment-gated.** Any component touching `brain` must treat it as
  an **optional dependency** and degrade cleanly when absent. The dev machine is one
  such absence. This is a B1 concern (capability detection) and a B7 concern
  (optional screening tier).
- **Crowding is scope-specific.** `returns` has 37 users in TOP200 and 92 in TOP500.
  Any crowding read must carry its `(region, delay, universe)` scope or it is
  meaningless. B6 requirement.
- **Field metadata is reachable without the SDK** — the same REST endpoint the
  existing `data_fetcher/data_field_fetcher.py` already calls. So B6 does not depend
  on resolving the SDK's `RecursionError`.

Still open, both low-value and non-blocking: the sub-universe formula conflict
(`0.75×sqrt` vs `min(Threshold1,Threshold2)` — B8 displays both with a `CONFLICT`
marker) and the first campaign bucket (a B8-time choice, not a build input).

**Verdict: nothing outstanding blocks the cut.**

---

## 10. Confirm or correct

If this is right, say **"cut it"** and I produce `docs/BACKEND_IMPLEMENTATION_PARTS.md`
plus eight `B1…B8` files at the detail level in §8.

If you want a different shape, the useful things to change are:

- **the number** — 8 parts; fewer merges risky machinery, more fragments the
  Quartermaster transaction
- **the chat boundary** — §7; I recommend propose-only and have given my reasons
- **B3 first vs B2 first** — I put the Quartermaster early because it is fixing a
  bug that burns your quota today, but B2 is smaller and unblocks nothing else
- **whether B8 stays one part** — it is the largest; it could split into
  council/gates and integration, at the cost of a vertical slice you cannot
  demonstrate until both land

**Current state, unchanged by this document:** 585 tests pass · UI Parts 1–7
complete · no backend implemented · nothing deleted.
