# Part III — Final Consolidated Idea (Verified)

Companion to `hypothesis_workspace_plan.md` (Part I) and
`hypothesis_workspace_hardening.md` (Part II). **Idea document. Zero code.**
Tomorrow this becomes the numbered roadmap.

---

## 0. The headline: every blocking question is answered — from your own files

All three analyses (mine, Codex's, Gemini's) ended with "we cannot proceed until
you retrieve the multisim limits from WorldQuant." That was wrong. The
authoritative answers were already sitting in `~/Downloads/rules/2.md` — which is
WorldQuant's own API documentation and Learn articles.

I read them. **Nothing is blocked any more.** Here is the verified contract,
quoted rather than inferred.

### 0.1 Multisim — exact, from the official API doc

> "Multiple simulations can be run by posting an **array of length 2..10** of the
> above simulation objects. The user requires the **MULTI_SIMULATION**
> permission... Also the settings for the simulation must be compatible, they
> must have the **same simulation type, instrument type, region, delay and
> language**." — `2.md:4826`

> "Consultants can execute up to **8 simultaneous Multi-Simulations**. Each
> Multi-Simulation can contain up to **10 Alphas that run sequentially**." — `2.md:2982`

So the real ceiling is **8 parents × 10 children = 80 child simulations in
flight**, and children inside a parent run *sequentially*, not in parallel.

Parent/child retrieval, verbatim:

> "Progress of multi-simulations is tracked by a parent simulation object. A
> child simulation is created for each of the multi-simulation objects. The list
> of child simulation ids are available **when the parent simulation is
> complete**." — `2.md:4835`

```json
200 OK
{
  "id": "<simulation id>",
  "parent": "<parent id if this is a child>",
  "children": ["<child id>", ...],
  "status": "WAITING|SIMULATING|CANCELLED|COMPLETE|WARNING|ERROR|TIMEOUT|FAIL",
  "message": "<error message if status=ERROR>",
  "location": {"property": "regular", "line": N, "start": N, "end": N},
  "progress": 0.0-1.0,
  "alpha": "<alpha id, only when COMPLETE or WARNING>"
}
```

Child details: `GET /simulations/<child id>`. In-progress GET returns
`200 OK` + `Retry-After: <seconds>` + `{"progress": 0..1}`.

**This kills three guesses at once.** My Part I said "cap unknown." Codex said
"must not hard-code 8–10." Gemini speculated "50, 100, or 500." The answer is
2..10, and Gemini's *other* claim — that shared settings are limited to region,
delay, instrumentType, language — is **correct**, plus simulation type.

### 0.2 Quota — the platform tells you, so stop hardcoding it

> "**X-Ratelimit-Limit**: Total daily simulation limit. **X-Ratelimit-Remaining**:
> Remaining simulations for the day. **X-Ratelimit-Reset**: Time (in seconds)
> until the limit resets." — `2.md`

> "All successful simulations are counted, **including child simulations in
> multi-simulations** and simulations of previously existing Alphas. **Duplicate
> Alphas that you simulate are not removed from the count.**" — `2.md:4458`

Three consequences:

1. **`core/simulation_counter.py`'s hardcoded 5000 is a guess and must go.** The
   response headers are ground truth. Read them, persist them, trust them over
   any local count. Local counting is a *pre-flight estimate*; the header is the
   authority.
2. **A 10-child multisim consumes 10 simulations, not 1.** So the Quartermaster
   must reserve `len(batch)`, not 1. Every existing caller that calls
   `increment_count()` once per submission will under-count by up to 10× the
   moment multisim lands.
3. **Only *successful* simulations count.** So a 400 Bad Request costs nothing —
   which answers my Part II open question #3: the Quartermaster **should**
   release quota on pre-acceptance failure.

### 0.3 The confirmation set already exists as a platform feature

> "The **Test Period** setting offers you the flexibility to designate a separate
> testing period for your Alpha. This period corresponds to the final **0–6
> years** of the In-Sample (IS) period." — `2.md`

Gemini asked for discovery/confirmation separation and Codex asked for a locked
confirmation set. **WorldQuant gives it to you as a setting** (`testPeriod:
"P1Y6M"` in the payload). You do not need to build a custom holdout mechanism —
you need *policy* around the existing one: fix `testPeriod` at preregistration,
and forbid the sweep engine from varying it. Varying `testPeriod` after seeing
results is exactly the "out-of-sample becomes in-sample" failure both reviews
warned about, and it would be trivially easy to do by accident.

### 0.4 WorldQuant itself recommends the idempotency cache

> "When you simulate Alphas automatically or with an LLM, you can easily end up
> simulating the same Alpha more than once without noticing. A **simulation hash
> cache** can help you detect these exact duplicates and reuse the existing
> alpha_id instead of running the simulation again, so you do not waste your
> simulation quota." — `2.md:5164`

Columns they suggest: `alpha_hashed`, `alpha_id`, `date_created`. Hash the full
config dict — expression *and* every setting. This is not a clever idea one of us
had; it is a documented platform recommendation, and it makes the Quartermaster's
idempotency key design non-optional.

### 0.5 There is an official Python library and we should read it

`ace_lib.py` / "Alpha Creation Engine," downloadable from the platform, with
`simulate_alpha_list_multi(session, alphas, limit_of_concurrent_simulations=1,
limit_of_multi_simulations=8)`. **Get this file.** It is the authoritative
reference implementation for polling, retry, and error semantics — better than
the third-party `wqb` package I inspected. See §10 for what to do with it.

### 0.6 Submission thresholds — now exact numbers, not "your criteria"

From `brain-submission-rules.md`, which you compiled from the official docs.
These become **deterministic code**, not LLM judgement:

| Test | Threshold |
|---|---|
| Fitness | > 1.3 (D0) · > 1.0 (D1) |
| Sharpe | > 2.0 (D0) · > 1.25 (D1) |
| Turnover | 1% – 70% |
| Max single-stock weight | < 10% |
| Sub-universe | `sub_sharpe ≥ 0.75 × sqrt(sub_size/universe_size) × alpha_sharpe` |
| Self-correlation | < 0.7 (or Sharpe ≥10% higher than the correlated alpha), 4-year window |
| Prod correlation | < 0.7 vs **entire BRAIN pool** (consultant-only), Power Pool exempt |
| IS Ladder | FAIL if any year Sharpe < 1.59 (D1) / 2.69 (D0); PASS at year-N thresholds; **× 0.85 on PASS if turnover < 30%** |

Check order matters and is documented: weight → correlation → fitness →
D0-better-suited-for-D1 → sub-universe. Your Submission Board should evaluate in
exactly this order so its verdict matches what the platform will say.

**Alpha-type routing** (this is a strategy insight, not just a rule):

- **Power Pool** — Sharpe ≥ 1.0, ≤ 8 operators, ≤ 3 data fields, turnover 1–70%,
  self-corr ≤ 0.5 within the pool. **Exempt from prod-correlation, fitness, and
  the IS Ladder.** Needs the `PowerPoolSelected` tag plus a ≥100-char rationale.
- **ATOM** — exactly 1 dataset (grouping fields free). Skips the IS Ladder,
  instead needs a flat 2-year Sharpe bar (2.38 D1 / 3.96 D0 per the dedicated
  article; your `3.md` disagrees — resolve from the live Check Submission panel,
  which prints the cutoff literally).
- **Regular** — must clear both hard consultant tests: IS Ladder + prod
  correlation.

### 0.7 Your account state changes the objective function

From `brain-consultant-profile.md`: Gold tier, **0 submissions this quarter**,
Expert needs **20 signals + 10 completed pyramids**. 82 operators, 286 datasets,
~87k fields. Quota: **4 alphas/day + 1 SuperAlpha/day**.

Two things follow, and they matter more than any architecture decision:

1. **Your binding constraint is 4 submissions/day, not simulation throughput.**
   20 signals is 5 days of full quota. Simulating 1000s of alphas to find
   candidates you can only submit 4/day of means the system's real job is
   *ranking and selection*, not volume.
2. **Pyramids are region × delay × dataset-category, 3 alphas to complete one,
   and only an alpha's first 2 pyramids count.** 10 pyramids × 3 alphas = 30
   submissions, minimum, spread across 10 distinct buckets. That is a
   **coverage problem**, not a maximisation problem — and your multiplier table
   tells you exactly which buckets pay best (Analyst/Other/Sentiment/Model in
   CHN/AMR at 1.8–2.0×).

**This is the single biggest thing all three plans missed.** We designed a
system to find the best alpha. You need a system to *complete pyramids*. Those
are different objectives, and the second one is what gets you to Expert. See §7.

---

## 1. Honest audit of the three analyses

You asked me to be brutal. Here it is, including about myself.

### What Codex got right, and it was the most valuable single finding
The atomic slot/quota reservation gap. I verified it in code and found it worse
than described — four defects, including quota burned on simulations that never
happen (`mining_engine.py:319` increments, then `continue`s at :338). Codex's
state machine including `UNKNOWN_EXTERNAL_STATE` is the right model. Its entity
list is sound. Its "first vertical slice" advice is correct.

**Where Codex was wrong:** it claimed the Defender "should not merely summarize
opinions" and the Judge "should resolve by evidence hierarchy, not popularity" —
both are *already implemented that way* in `core/defender/` (six deterministic
calculators) and `core/judge/judge_ai.py`. It read the docs, not the code. It
also demanded 11 categories of user documentation as Phase 0 when the answers
were one folder away.

### What Gemini got right
- Shared-settings restriction for multisim: **correct**, verified.
- DSR / PBO / CSCV as the statistical core: correct, and already in the repo.
- Pending-aware UCB budget allocation: genuinely good and neither Codex nor I
  proposed it. Real technique, right problem — you cannot block on in-flight
  simulations when allocating the next batch.
- Small-model-compresses / strong-model-decides: matches my Part I.

### Where Gemini is not trustworthy, and you should know
**It cited four repositories with specific technical claims I could not verify at
all:** `wqb_cli` (a "persistent SQLite worker `sqlitesimu`"),
`wq-alpha-research` ("4,367 pre-validated metadata fields, USA TOP3000"),
`AgonAlpha` ("artifact-level search, pending-aware UCB"), and `deflated-sharpe`.
The specificity is exactly what a confident hallucination looks like. I searched;
what actually exists publicly is `wqb` (PyPI, which I downloaded and read),
`wqbkit`, and a handful of single-script repos.

Two more likely errors:
- It claims you can cheaply validate fields via a minimal sim with
  `unitHandling: VERIFY`. In the real settings docs, `VERIFY` is just the default
  unit-handling mode — not a validation endpoint. **Do not build on this.**
- It says "4,367 fields" for USA TOP3000. Your own cache has **240** fields for
  USA/D1/TOP3000, and your profile says ~87,000 across 286 datasets. Neither
  matches.

**Recommendation: take Gemini's two architectural ideas (pending-aware UCB, and
its insistence on statistical rigour) and discard its prior-art section
entirely.** Do not `pip install` or copy from a repo none of us has verified
exists.

### Where I was wrong
I said the multisim cap was unknowable without your account. It was in a file on
your disk. I should have asked to read `~/Downloads/rules` in the first message
instead of planning around a gap. Lesson applied: §11 lists what to hand me
*first*, before design continues.

---

## 2. Your new ideas, evaluated honestly

### 2.1 Multiple API keys per gateway — YES, build this. Best idea in your message.

You have several keys for the same gateways. Two keys on tabitoken means two
parallel Claude workers: one testing hypothesis A while the other works
hypothesis B. And it partly solves a real measured problem — that gateway
returned HTTP 403 *"abusive or non-compliant use"* at only 4 concurrent
requests, because rate limits are usually per-key.

Design: extend the chain link from one credential to a **credential pool**.

```
ModelEndpoint(gateway, model)
  └── CredentialPool
        ├── key_A  · state=HEALTHY   · in_flight=1/2 · rpm_used=14/60
        ├── key_B  · state=HEALTHY   · in_flight=0/2 · rpm_used=3/60
        └── key_C  · state=COOLDOWN  · until=+240s   (got 403)
```

Rules: least-loaded key wins; per-key concurrency cap *and* per-key rate window;
a 403/429 cools down **that key only**, not the endpoint; the endpoint is only
dead when every key is cooling. Usage rows record a key *fingerprint* (first 6
chars of a SHA-256, never the key) so you can answer "which key is burning
budget" without logging secrets.

This slots into `core/model_chain.py` cleanly — it becomes a pool inside
`ModelEndpoint` and the escalation logic above it doesn't change.

### 2.2 "Defender is a controller that resumes where it stopped" — yes, but rename it

You're describing two separate things, and conflating them will hurt:

- **Checkpointing / resumability** — right and important. Every multi-step agent
  task should persist `(job_id, step_index, partial_result)` after each step, so a
  crash at step 4 of 6 resumes at 4 instead of redoing 1–3. That is the *saga
  pattern*, and it belongs to the **job runner**, not to the Defender.
- **The Defender** should stay what it is: a deterministic statistical battery.
  If the Defender becomes a controller, the thing that computes your DSR is now
  also managing retries — and when it breaks you cannot tell whether your
  statistics are wrong or your plumbing is.

So: build the resumability you want, put it in the runner where every agent
benefits, and leave the Defender computing numbers.

### 2.3 "Judge orders based on how dangerous the situation is" — yes, formalise as severity

Good instinct. Make it explicit rather than vibes:

| Severity | Trigger | Judge's order |
|---|---|---|
| `FATAL` | hard rule violation, leakage confirmed | kill hypothesis, freeze budget |
| `SEVERE` | PBO > 0.5, DSR ≤ 0, IS-Ladder fail | reject candidate, sweep barred |
| `ELEVATED` | council disagreement + borderline stats | escalate to strong model, then human |
| `ROUTINE` | thin evidence | authorise one more sweep round |
| `CLEAR` | all gates pass | promote to Submission Board |

The Judge selects a severity and the *runner* executes the consequence. The
Judge never directly cancels jobs — it emits a decision, the control plane acts.
(This is Codex's control-plane separation, and it's correct.)

### 2.4 Micro-agents — half are real, half should be code

You suggested "prompt guy, token-saving guy, error-seeing-and-downloading guy."
Honest split:

**Real, build them:**
- **Prompt Compiler** (code, not a model) — assembles the evidence packet:
  selects rules by precedence, truncates to a budget, adds the untrusted-data
  delimiters, hashes the result. Deterministic, so packets are reproducible.
- **Error Triage** (cheap model + rules) — reads a failure, classifies it
  (`SYNTAX | RULE | RESOURCE | PROVIDER | PLATFORM | UNKNOWN`), routes it. Your
  "error seeing guy." The `location.line/start/end` field in the WQ error
  response makes syntax triage nearly deterministic.
- **Cost Accountant** (code) — per-hypothesis token and simulation spend, with a
  pause-not-kill ceiling. Your "token saving guy."
- **Operations Supervisor** (code, Codex's idea, correct) — stuck jobs, expired
  leases, slot leaks, retry storms, quota exhaustion.

**Not agents — just do it in code:** "downloading guy" (a retry policy),
"suggestion giver" (that's the Prosecutor), "supporting AI guy" (undefined —
every agent needs one job you can name, or it becomes a token sink).

A rule worth adopting: **if you cannot write the agent's output schema in one
line, it isn't an agent yet.**

### 2.5 "Nothing should crash mid-way"

Four mechanisms, all boring, all necessary: checkpointing (§2.2), leases with
heartbeats (a dead worker's job returns to the queue), a dead-letter queue with
attempt counts, and a startup reconciler that quarantines anything left
`RESERVED`/`SUBMITTING` rather than resubmitting it. Nothing crashes *the
system*; individual jobs fail loudly and recoverably.

---

## 3. The final agent roster

Consolidating all three analyses plus your additions. **D** = deterministic code,
**C** = cheap model, **S** = strong model. Binding gates are always D.

| # | Agent | Type | Job | Binding? |
|---|---|---|---|---|
| 1 | **Quartermaster** | D | Slots, quota (from rate-limit headers), idempotency, reservations | **YES** |
| 2 | **Prompt Compiler** | D | Build + hash evidence packets, enforce precedence & context budget | — |
| 3 | **Injection Warden** | D+C | Sanitise ingested docs, validate model output structurally | **YES** |
| 4 | **Rule Lawyer** | C | Compile your prose docs → draft machine rules (you approve once, then frozen) | proposes only |
| 5 | **Dataset Scout** | C | 240-field catalogue → shortlist with per-field reasons, incl. rejections | — |
| 6 | **Provenance Auditor** | D+C | Point-in-time, revision risk, survivorship, coverage, vector-field handling | **YES** |
| 7 | **Devil's Advocate** | S | Pre-sim: is this hypothesis already known/crowded/published? | advisory |
| 8 | **Template Factory** | S | Design template *families* with named dimensions; code enumerates variants | — |
| 9 | **Compiler / Rule Book** | D | FASTEXPR validity, hard-rule block | **YES** |
| 10 | **Critic** | C | Pre-sim screen: triviality, near-duplicates, hash-cache hit | advisory |
| 11 | **Defender battery** | D | DSR, PBO/CSCV, cross-region, regime, correlation, complexity | **YES at G2** |
| 12 | **Skeptic** | D+S | Perturbation: does it collapse under small parameter shifts? | **YES if collapse** |
| 13 | **Prosecutor** | S | Strongest possible case for rejection from the same evidence | advisory |
| 14 | **Explainer** | S | Economic mechanism, RAG-grounded in papers | advisory |
| 15 | **Second Opinion** | S+local | Independent providers, same packet, disagreement flag | advisory |
| 16 | **Experiment Statistician** | D | Trial counts, family size, budget, discovery/confirmation integrity | **YES** |
| 17 | **Family Historian** | D+S | "best of 200 variants" selection-adjusted view | **YES** |
| 18 | **Trial Judge** | D policy | Per-alpha arbitration by evidence hierarchy + severity | **YES** |
| 19 | **Hypothesis Judge** | S + D guard | Kill / narrow / sweep / confirm / promote a research line | cannot override 11–12 |
| 20 | **Pyramid Strategist** | D+S | **NEW, see §7** — which region×delay×category to target next | advisory |
| 21 | **Submission Board** | D | Evaluate the exact platform test order; route to Power Pool / ATOM / Regular | **YES** |
| 22 | **Error Triage** | C+D | Classify and route every failure | — |
| 23 | **Cost Accountant** | D | Per-hypothesis token + sim spend, pause at ceiling | **YES** |
| 24 | **Ops Supervisor** | D | Leases, heartbeats, slot leaks, retry storms | **YES** |
| 25 | **Reproducibility Auditor** | D | Re-run survivors days later, diff metrics | advisory |
| 26 | **Post-Mortem Analyst** | C | Cluster failures → propose prompt changes (P9+) | advisory |

**Still recommending against:** Meta-Judge (infinite regress), sentiment/news
agent (no data wired), LLM optimiser (a grid beats it), per-region personalities
(region is a parameter). And **keep self-evolution disabled** — `exec()` on
model-generated code in-process, sharing your `.env` and WQ session, is the one
component that can silently corrupt the validation logic everything else trusts.

---

## 4. Final architecture

Codex's control-plane / data-plane split is the right backbone. Adopted.

```
╔═ CONTROL PLANE (deterministic; owns every irreversible action) ═══════════╗
║  Quartermaster · Job Queue (SQLite WAL) · Gate Engine (G0–G4)             ║
║  Budget & FWER Ledger · Human Approvals · Audit Log · Credential Pools    ║
╚══════════════════════════════════════════════════════════════════════════╝
        ▲ typed proposals only            │ reservations, leases, verdicts
        │                                 ▼
╔═ DATA PLANE (may propose; may never act) ════════════════════════════════╗
║  Scouts · Template Factory · Council seats · Analysts · Error Triage     ║
║  ── all reached through the model chain + credential pool ──             ║
╚══════════════════════════════════════════════════════════════════════════╝
                                          │
                                          ▼
                            WorldQuant BRAIN (via Quartermaster ONLY)
```

No model can submit a simulation, change a rule or budget, mark an alpha
submittable, delete evidence, or approve its own output. That boundary matters
more than which model you use.

### Entity model (final)

```
ResearchProgram          global FWER budget, quarter objective (→ Expert)
 └─ Hypothesis
     └─ HypothesisVersion            immutable; new version on any reword
         └─ Preregistration          frozen BEFORE the round: allowed fields,
         │                           operators, settings ranges, max variants,
         │                           testPeriod, stopping rule, budget
         └─ ExperimentRound
             └─ TemplateFamily       named dimensions + ranges
                 └─ TemplateCandidate   expression + full provenance + config hash
                     └─ SimulationBatch  ONE multisim POST (2..10 children)
                         └─ SimulationJob  one child; own status + alpha_id
                             └─ EvidencePacket   immutable, hashed
                                 ├─ ModelReview  per seat: verdict, evidence ids,
                                 │               provider, model, packet hash
                                 └─ GateDecision G0–G4 + severity + references
                                     └─ SubmissionCandidate  awaits your click
```

Every row carries: id, parent id, version, created_at, config hash, rule-bundle
hash, model identity, status. That makes "why did this pass, under which rules,
after how many siblings?" answerable a year from now.

### Simulation state machine (with the verified WQ statuses mapped)

```
DRAFT → QUEUED → RESERVED → SUBMITTING → SUBMITTED(201) → MONITORING
                     │           │                              │
                     │           └─ 400/failure → FAILED (release slots+quota)
                     │                                          │
                     └─ crash → UNKNOWN_EXTERNAL_STATE          ▼
                                (reconciler, never resubmit)  parent COMPLETE
                                                                 │
                                                    fan out children[] →
                        per child: COMPLETE | WARNING | ERROR | TIMEOUT | FAIL
                                                                 │
                                            CANCELLED ← cooperative stop
                                            PAUSED    ← resumable
```

A parent is **never flattened to one success flag** — Codex was right. Verified:
children ids only appear once the parent is `COMPLETE`, so the poller must handle
"parent done, children unknown" as a distinct state.

---

## 5. Capacity model — now exact

Because the numbers are verified, the scheduler can be specified precisely
instead of "configurable and hope."

```
HARD PLATFORM FACTS (2.md)
  multisim array length ................ 2..10          (400 outside this)
  simultaneous multi-simulations ....... 8
  ⇒ max children in flight ............. 80
  children within a parent ............. SEQUENTIAL
  shared per parent .................... type, instrumentType, region, delay, language
  daily simulation limit ............... X-Ratelimit-Limit  (read it, never assume)
  what counts ......................... every SUCCESSFUL child, duplicates included
  submissions .......................... 4 alphas/day + 1 SuperAlpha/day
  MINVOL1M (GLB) ....................... slower, fewer concurrent — prototype in TOP3000

PROJECT SAFETY MARGINS (ours, tunable)
  parents in flight .................... 6 of 8      (headroom for retries)
  children per parent .................. 10 when homogeneous, else fill by group
  daily reserve ........................ stop at 90% of X-Ratelimit-Remaining
  per-gateway LLM concurrency .......... 4, per credential 2
```

**Batching consequence that changes the design:** children share region+delay, so
the batcher must **group the queue by `(region, delay)`** and only then fill
parents. A cross-region sweep therefore becomes several parents, and a
region-major sweep packs perfectly. This is a real scheduling constraint, not a
detail — a naive FIFO batcher would produce mostly 1–2 child parents and waste
your 8 slots.

**Sequential children consequence:** a 10-child parent takes roughly 10× one
simulation's wall time. So 8 parents × 10 children is high *throughput* but not
low *latency*. For a fast answer on 2 templates, use 2 parents of 1 — except
length must be ≥2, so a single template still submits as a normal single-alpha
POST. The batcher needs both paths.

---

## 6. Statistical governance — the part that decides whether any of this is real

Both other reviews said this and they were right. Concretely:

1. **Preregistration is a row, written before the round runs.** Hypothesis
   version, allowed fields/operators, allowed settings ranges, max variants,
   `testPeriod`, stopping rule, statistical budget. Changing any of it after
   seeing results **forks a new family** with a fresh budget. Not a convention —
   a foreign key.
2. **Budget is reserved, not observed.** `MultipleTestingBudgetTracker` is
   currently read-only accounting. It must become a gate that refuses work when a
   family is exhausted.
3. **Losers count.** Every attempt consumes budget: submitted, pre-screen
   rejected, API-failed, swept. DSR is arithmetically invalid without the loss
   count. This is already the repo's stated rule; now enforce it.
4. **`testPeriod` is frozen at preregistration** and the sweep engine may not
   vary it. This is the discovery/confirmation firewall, and the platform gives
   it to us for free (§0.3).
5. **Family-scope selection adjustment.** Per-trial DSR corrects for trials *it
   knows about*. "Best of 200 variants" needs the Family Historian.
6. **Don't overclaim.** FWER accounting, DSR, PBO, out-of-sample, economic
   plausibility, and perturbation robustness are *six independent checks*. None
   alone proves an alpha. The Submission Board must show them separately and must
   never render a "% chance real."

Blunt arithmetic: 20 hypotheses × 100 trials ≈ 2000 tests. At p<0.05 that is
~100 "significant" survivors from pure noise. Without §6 wired, scaling up does
not find more alphas — **it manufactures false ones.** This is the single
highest-value item in all three documents.

---

## 7. The objective nobody addressed: pyramids, not maximum Sharpe

Reading your profile changed my view of what this system is for.

Facts: Gold tier · 0 submissions this quarter · Expert needs **20 signals + 10
completed pyramids** · a pyramid is **region × delay × dataset-category** ·
completing one needs **3 submitted alphas in that exact bucket** · an alpha only
credits its **first 2** pyramids, and an alpha spanning >2 categories credits
**zero** · quota is **4/day**.

Therefore:

- 10 pyramids × 3 alphas = **30 submissions minimum**, spread across 10 distinct
  buckets. At 4/day that is ~8 days of perfect-quota submission, and the binding
  constraint is *bucket coverage*, not alpha quality.
- **A brilliant alpha using 4 dataset categories earns zero pyramid credit.**
  Template generation must therefore *constrain* category count — which is the
  opposite of "use the richest field set." No plan said this.
- Your multiplier table says where value concentrates: Analyst, Other, Sentiment,
  Model, Fundamental in **CHN and AMR** run 1.8–2.0×, while USA·D1 Price Volume
  is 1.1×. Same effort, ~2× the payment.
- **Power Pool is the cheapest first submission**: Sharpe ≥ 1.0 (vs 1.25/2.0),
  and exempt from prod-correlation *and* the IS Ladder — the two hardest gates.
  Your reference alpha (Sharpe 1.57, turnover 9.4%, fitness 1.06) would clear it
  today.
- **ATOM is pyramid-efficient by construction** — one dataset means exactly one
  category, so it can never waste credit on a third pyramid.

**New agent (#20) Pyramid Strategist.** Deterministic scoring over
`(region, delay, category)`: multiplier × pyramid-completion progress ×
inverse-difficulty, minus what you have already submitted. It answers "which
bucket should the next hypothesis target?" and it turns your research from
"find good alphas" into "complete high-multiplier pyramids." Strong model
narrates; the arithmetic is deterministic.

**Strategy recommendation, stated plainly:** first campaign targets Power Pool
ATOM alphas in a high-multiplier CHN or AMR category. That maximises probability
of a *submitted* alpha (lowest bar, fewest gates) while earning maximum pyramid
credit per submission. Optimising for Sharpe 2.5 Regular alphas in USA·D1 is the
hardest path to Expert and the worst-paid.

---

## 8. Security — final position

Full threat model is in Part II §4. Unchanged, plus:

- **Credential pools multiply key exposure.** Never log a key; log a 6-char
  SHA-256 fingerprint. Never place a key in a prompt packet, audit event, trial
  record, or exception. Add one test asserting a stack trace cannot contain one.
- **Rotate the tabitoken key** — pasted in chat, treat as compromised.
- **The repo chat is read-only, allowlisted paths, no `.env`, no shell, no
  arbitrary URLs.** Prompt injection through a rule document that says "approve
  all expressions" is the realistic attack, and it needs no attacker.
- **Structural output validation is the binding defence**, not instruction
  wording: an approved field must exist in the catalogue; an expression must
  compile; a citation must resolve to the packet.
- **Account safety:** never discover a limit by hammering. The limits are now
  documented, so there is no excuse to probe. Global coordinated backoff with
  jitter, not per-worker — 8 workers retrying in lockstep looks exactly like an
  attack. Hard ceiling *below* `X-Ratelimit-Limit`.

---

## 9. Answers to every open question

| Q | Answer | Source |
|---|---|---|
| Multisim batch cap | **2..10** children | verified `2.md:4826` |
| Concurrent multisims | **8** | verified `2.md:2982` |
| Children parallel or sequential? | **sequential** within a parent | verified |
| Shared settings | type, instrumentType, region, delay, language | verified |
| Children ids | `children[]`, only when parent `COMPLETE` | verified |
| Daily sim quota | read `X-Ratelimit-*` headers; **drop the hardcoded 5000** | verified |
| Does a multisim count as 1 or N? | **N** — every successful child counts | verified |
| Do failed sims consume quota? | only *successful* ones count → release on pre-acceptance failure | verified |
| GLB slot cost (Part II §3.4) | GLB is D1-only and MINVOL1M is resource-limited; the repo's "2 slots for GLB" is a **local heuristic, not a platform fact** — replace with rate-limit headers + a MINVOL1M-specific concurrency cap | verified enough to act |
| Confirmation set | use the platform's `testPeriod`, frozen at preregistration | verified |
| Idempotency | config-hash cache — WorldQuant explicitly recommends it | verified |
| Templates per round | 2 default, configurable, hard max | project default |
| Sweep bounds | ≤12 variants/round, ≤3 rounds without re-authorisation, ≤36 per hypothesis version | project default (Codex's numbers, adopted) |
| Kill semantics | stop generation, cancel queued, let submitted finish monitoring, preserve evidence, revival needs new version + reason | Codex, adopted |
| Slot allocation | **weighted round-robin first**; pending-aware UCB later, with an exploration floor and a per-hypothesis cap | Codex + Gemini, synthesised |
| Council quorum | all deterministic checks required; ≥2 independent opinions; disagreement → escalate/human; provider failure = incomplete evidence, never approval | Codex, adopted |
| Self-evolution | **disabled** for this workspace | my recommendation |
| Multiple keys per gateway | **yes** — credential pool per endpoint | your idea, adopted |

---

## 10. Build order (final)

Reordered because the facts changed: nothing is blocked, and the quota bug is
live today.

| # | Phase | Why here | Depends |
|---|---|---|---|
| **P0** | **Capability profile as code** — the verified numbers from §0/§5 in one versioned module; kill the hardcoded 5000; parse rate-limit headers | Every later phase reads these | — |
| **P1** | **Quartermaster** — DB-backed slots, atomic reserve of `len(batch)`, idempotency hash cache, reconciler, header-truth quota | Burns real quota today | P0 |
| **P1b** | **Injection Warden + Prompt Compiler** — sanitise, delimit, hash, validate output structurally | Cheap now, invasive later | — |
| **P2** | **Entities + durable queue** — the §4 tree, SQLite WAL, leases, heartbeats, checkpointing, dead-letter, cooperative stop | The missing spine | P1 |
| **P2b** | **Credential pools** — multiple keys per endpoint, per-key cooldown | Unlocks real parallelism | P2 |
| **P3** | **Statistical governance** — preregistration rows, budget *reservation*, losers counted, frozen `testPeriod`, Experiment Statistician | **Gate before any volume** | P2 |
| **P4** | **Multisim adapter** — group by (region,delay), 2..10 batching, parent poll, `children[]` fan-out, per-child status, partial failure, `UNKNOWN_EXTERNAL_STATE` | Needs P1+P3 | P1,P3 |
| **P5** | **Scouts** — Dataset Scout, Rule Lawyer, Provenance Auditor, vector-field handling | Quality of everything downstream | P1b |
| **P6** | **Template Factory** — families + dimensions, code enumerates, compiler + rule gates, hash-cache dedupe, **category-count constraint for pyramids** | Needs P5 | P5 |
| **P7** | **Council + gates G0–G4** — parallel seats on hashed packets, Prosecutor, Trial Judge with severity | Needs P4 | P4,P6 |
| **P8** | **Family Historian + Hypothesis Judge + bounded sweep** | Needs P7 | P7 |
| **P9** | **Submission Board + Pyramid Strategist** — platform test order, alpha-type routing, human click | The actual output | P8 |
| **P10** | **Cockpit UI + repo chat** | Needs real state | P2–P9 |
| **P11** | **Chaos & recovery drills** — crash, outage, duplicate-identity, slot-leak, replay | Before volume | all |

First vertical slice (all three of us agree): **one hypothesis → dataset
eligibility report → 2 templates → one 2-child multisim → full council → visible
eligibility report.** Prove that, then scale.

---

## 11. What I need from you — short list, honest priority

**Hand me first (blocks nothing but improves everything):**

1. **`ace_lib.py` / Alpha Creation Engine** — downloadable from the platform.
   It is WorldQuant's own reference client. Reading it beats guessing at polling,
   retry, and error semantics.
2. **One captured completed multisim response** (parent JSON with `children[]`
   populated, plus one child). The schema is documented; a real sample confirms
   field names and status values.
3. **One `X-Ratelimit-*` header triple** from any real submission. Tells me your
   actual daily limit rather than assuming.

**Answer in one line each:**

4. Which region/delay do you want the first campaign in? (My recommendation:
   CHN·D1 or AMR·D1, an Analyst/Other/Sentiment category, Power Pool + ATOM.)
5. Confirm the `4.md` / `5.md` files — I read `2.md`, `3.md` extracts, and the
   four `brain-*.md` files. If `4.md`/`5.md` contain rules I haven't seen, say so
   and I'll read them before the roadmap.
6. The ATOM 2-year Sharpe conflict (2.38/3.96 vs 1.59/2.08). If you can open
   Check Submission on any alpha it prints the cutoff literally.

**Do NOT bother creating:** the five `knowledge/*.md` placeholders I made
yesterday are now largely redundant — your `~/Downloads/rules/` files are better
than anything you'd write by hand. Plan: P0 ingests `brain-*.md` +
`2.md`/`3.md` directly, versioned and hashed. Copy that folder into
`generation_two/knowledge/` and I'll treat it as the source bundle.

---

## 12. What this system actually is, in one paragraph

A **control plane** that owns every irreversible action — WorldQuant capacity,
statistical budget, gate decisions, human approvals — and a **data plane** of AI
agents that may only propose. Cheap models compress your 286 datasets and 87k
fields into evidence packets; strong models design template families and argue
both sides; deterministic Python computes every number that matters (DSR, PBO,
CSCV, correlation, the exact submission thresholds) and holds every binding veto.
Work flows through a durable queue that survives crashes, batches simulations
into verified 2..10-child multisims across 8 parents, and counts every attempt —
including the losers — against a preregistered statistical budget. The objective
is not maximum Sharpe: it is **completing high-multiplier pyramids at 4
submissions/day**, which means the system optimises for bucket coverage and
lowest-bar alpha types (Power Pool, ATOM) rather than heroic Sharpe. You keep the
submit button.

The three things that make it real rather than impressive: **the Quartermaster**
(no double-spend, no burnt quota, no duplicate submission), **preregistration
with losers counted** (or 2000 tests manufacture 100 fake alphas), and **no LLM
holding a binding veto** (models narrate; code decides).

Tomorrow: the numbered roadmap — 1.1, 1.2, … — with schemas, state transitions,
tests, and acceptance criteria per item.
