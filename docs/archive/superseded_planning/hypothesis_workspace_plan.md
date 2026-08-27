# AlphaForge → Hypothesis Research Workspace: Research Plan

Status: **PLAN ONLY. No code written.** This document is the input to a later
roadmap. Nothing here is implemented yet.

Author's note on how to read this: sections 1–3 are verified facts and the core
architectural decision. Section 12 is where I disagree with parts of the brief —
read that before approving anything. Section 15 is the phase outline that the
detailed `1.1 / 1.2 / …` roadmap will be built from.

---

## 1. Verified facts (checked, not assumed)

I checked these against the live platform library and the existing repo before
planning, because the whole design depends on them.

### 1.1 Multi-simulation is real, and it is a list payload

`POST https://api.worldquantbrain.com/simulations` accepts **either** a single
alpha object **or a JSON array of alpha objects**. Confirmed from the `wqb`
package (v0.2.5, `wqb/wqb_session.py`):

```python
async def simulate(self, target: Alpha | MultiAlpha, ...):
    resp = self.post(URL_SIMULATIONS, json=target, expected=self.expected_location, ...)
    url = resp.headers[LOCATION]      # parent progress URL
    resp = await self.retry(GET, url, max_tries=range(600), ...)
```

and the batching helper:

```python
>>> multi_alphas = list(wqb.to_multi_alphas(alphas, 3))
[[{...}, {...}, {...}], [{...}, {...}, {...}]]
```

So a "multisim" is literally `json=[alpha0, alpha1, ... alphaN]`, and the
response `Location` header gives one parent progress URL for the whole batch.

**What is NOT confirmed:** the hard cap on batch size, and the exact field on the
completed parent that lists child simulation ids. `wqb` documents
`concurrency = 8  # 1 <= concurrency <= 10` — but that is a *parallel request*
limit, not a batch-size limit, and its example `to_multi_alphas(alphas, 10)`
carries no claim that 10 is a ceiling. Treating 10 as the max would be a guess.

> **ACTION FOR YOU (blocks Phase 2):** from your Consultant account, tell me
> (a) the max children the UI/API accepts in one multisim, (b) how many multisims
> you can have in flight at once, and (c) one captured completed-parent JSON
> response so I can read the children field name instead of guessing it.
> Everything else in this plan can be built without it.

### 1.2 What the repo already has (reuse, do not rebuild)

| Capability | Where | State |
|---|---|---|
| Single-sim submit + poll | `core/simulator_tester.py:112` (`POST /simulations`, reads `Location`) | Works. Sends **one** `{'type','settings','regular'}` object. |
| Slot accounting | `core/slot_manager.py:85` — `max_slots: int = 8` | Exists, models 8 concurrent slots. Not multisim-aware. |
| 13-stage post-sim pipeline | `core/orchestration/research_orchestrator.py:75` `STAGE_ORDER` = simulation → critic → defender → leakage → crowding → portfolio → health → skeptic → judge → retirement → cost_roi → alerts → digest | Works, per-trial. |
| Statistical battery | `core/defender/` — `dsr_calculator`, `pbo_calculator`, `cross_region_transfer`, `regime_breakdown`, `complexity_penalty`, `correlation_to_fleet` | Real, deterministic. |
| Program-wide FWER budget | `core/multiple_testing/budget_tracker.py` | Exists, quarter-scoped. |
| Trial Record store | `storage/trial_record_storage.py:138` | 15 columns + `trial_pnl_series` + `trial_lineage`. **`hypothesis_text` is a free-text column — there is no Hypothesis entity.** |
| Provider chain | `core/model_chain.py`, `core/provider_policy.py`, `core/model_routing.py` | Just built. glm-5.2 → DeepSeek-V4-Pro → MiniMax-M3 → claude-opus-4-8 → Ollama → deterministic. |
| Rule engine | `rule_book/` — hard (auto-block) / soft (warn), versioned | Works. Ingests md/pdf/txt. |
| Field caches | `constants/data_fields_cache_<REGION>_<DELAY>_<UNIVERSE>.json` | USA=240 fields, ASI/CHN ≈ 230KB each. Rich metadata (dataset, category, subcategory, type). |
| Field search | `data_fetcher/smart_search.py:16` `SmartSearchEngine` — TF-IDF + cosine | Exists, unused by any agent. |
| GUI | `gui/components/workflow_steps/step1…step6` | **Linear 6-step wizard.** This is the single biggest mismatch with what you want. |
| Job queue / worker pool | — | **Does not exist.** Only ad-hoc threads in `simulator_tester.py` and GUI panels. |

### 1.3 The three hard gaps

1. **No Hypothesis entity.** Everything is trial-centric. You want N hypotheses
   running independently, each with its own agent council and its own verdict.
2. **No multisim.** One expression per request today.
3. **No scheduler.** Nothing can keep 1000s of sims flowing, restart after a
   crash, or arbitrate which hypothesis gets the next slot.

---

## 2. The core architectural decision

Your description is a **long-running autonomous research loop**, not a wizard.
The existing GUI is a wizard where *you* press the button at each step. Bolting
"press template → press simulate" onto a wizard will not survive 1000 sims.

So: introduce a **durable job queue + worker pool**, and make the GUI a *view of
queue state* rather than the thing that drives work.

```
                    ┌──────────────────────────────────────────┐
                    │  HYPOTHESIS  (new first-class entity)     │
                    │  text · rules-version · budget · status   │
                    └───────────────┬──────────────────────────┘
                                    │ 1:N
                    ┌───────────────▼──────────────────────────┐
                    │  JOB QUEUE (SQLite, durable, restartable)│
                    │  job = (hypothesis_id, kind, payload)    │
                    └───────────────┬──────────────────────────┘
                                    │
        ┌───────────────────────────┼───────────────────────────┐
        ▼                           ▼                           ▼
  SCOUT workers            GENERATOR workers           SIM workers
  (cheap model:            (strong model:              (no LLM;
   filter 240 fields       write N templates           multisim batches
   → shortlist)            from shortlist)             → poll → store)
        │                           │                           │
        └───────────────────────────┴───────────┬───────────────┘
                                                ▼
                                    COUNCIL workers (per trial)
                                    critic · defender · skeptic
                                    · judge · explainer
                                                │
                                                ▼
                                    HYPOTHESIS JUDGE (per hypothesis)
                                    "is this line of enquiry alive?"
                                    → kill / continue / escalate
```

Each box is a job kind. The queue is the only shared state. That gives you, for
free: crash recovery, "press stop and it stops", per-hypothesis isolation, and
the ability to run 5 hypotheses at different stages simultaneously.

---

## 3. Two-tier model routing (your "small model reads the big file" idea)

This is a good instinct and it maps cleanly onto the chain that already exists.
The rule: **cheap model for wide-and-shallow, strong model for narrow-and-deep.**

| Job kind | Tier | Why | Rough context |
|---|---|---|---|
| `SCOUT_FIELDS` | cheap (glm-5.2 / MiniMax-M3) | Reads 240-field catalogue, returns a shortlist of ~15 eligible fields + reason. Pure filtering. | 30–60k chars in, small out |
| `SCOUT_RULES` | cheap | Reads your submittable/not-submittable rule docs, returns the constraint set relevant to *this* hypothesis. | large in, small out |
| `WRITE_TEMPLATES` | **strong (claude-opus)** | Given shortlist + constraints + operator semantics, write N candidate expressions. This is where quality pays. | small in, structured out |
| `REPAIR_TEMPLATE` | cheap first, strong on 2nd failure | FASTEXPR syntax repair. Already proven 3/3 on cheap models. | medium |
| `COUNCIL_CRITIC` | cheap | High-frequency pre-sim screen. | small |
| `COUNCIL_DEFENDER` | deterministic + **strong** for the write-up | Numbers are deterministic (DSR/PBO). The model only narrates. | medium |
| `COUNCIL_SKEPTIC` | strong | Adversarial. Wants the good model. | medium |
| `HYPOTHESIS_JUDGE` | **strong** | Kills or continues a whole line of research. Highest-stakes call in the system. | large |

Cost discipline you asked for: the strong model is never used for bulk reading.
Scouts compress; opus decides. That is the whole point of the split.

---

## 4. Multi-model council: what actually works vs what you described

You said: *"give all 3 models the same work, when one is done it flags done, then
all stop."* Then you corrected yourself mid-message — and your correction was
right. Let me be explicit about why, because it matters.

**Racing models and taking the first answer is the one pattern to avoid.** It
selects for the *fastest* model, not the *best* one — and on your gateway the
fastest is whichever happens to be least loaded that second. It makes results
non-reproducible: the same hypothesis run twice gives different verdicts for no
research reason. And it wastes the other two models' work entirely.

Use instead, per council seat:

- **Independent opinions, then compare** (this is the existing 8.2 Second Opinion
  contract, and it already forbids collapsing both sides onto one provider).
  Disagreement is *signal* — it's the flag for human review, not noise to
  suppress.
- **Sequential escalation** for cost: cheap model answers; if it reports low
  confidence *or* the deterministic numbers are borderline, re-ask the strong
  model. Only spend opus where it changes the decision.
- **Agreement is not truth.** Two models sharing a training bias agree
  confidently and wrongly. So: *every* council verdict stays advisory, and the
  binding gate is always the deterministic statistics (DSR / PBO / correlation /
  rule engine). That is already how `core/defender/` and `core/judge/` are built
  and it should not be relaxed.

**Concurrency:** yes, multiple models can genuinely run at once — the gateway
handles independent HTTP requests, and different seats can use different models
simultaneously. One measured caveat: the Claude gateway returned HTTP 403
"abusive or non-compliant use" under parallel load in testing. So the worker pool
needs a per-gateway concurrency cap, not just a global one.

---

## 5. Your retry idea — sharpened

You said: *"if deepseek fails, don't throw it away — keep testing every 5 or 10
seconds until it works, then continue after the other guy is freed."*

Half right, and the half that's wrong is important. Retrying a *hung* gateway
every 5s while a job waits is how you turn a 10-second job into a 10-minute one.
The measured reality: `api.hcnsec.cn` timed out roughly 1 in 3 calls in testing.

What to do instead — and the pieces already exist:

- **Don't block the job.** The chain escalates to the next model immediately
  (already built). The job finishes on time using a different model.
- **Do remember the failure.** The circuit breaker already parks a dead link for
  ~300s instead of re-probing it per request (already built).
- **Add a background health prober** (new, cheap): one tiny request per parked
  endpoint every ~60s, *off* the request path. When it succeeds, close the
  breaker early. This is your "keep testing until it works" — but it never makes
  a research job wait for it.
- **Add a dead-letter queue** (new): a job whose every provider failed goes back
  on the queue with a backoff and an attempt counter, not into the void. That is
  the real version of "don't throw it away."

---

## 6. The hypothesis lifecycle (the loop you described, made concrete)

```
[you type a hypothesis]                    ← or paste 20 of them
        │
        ▼
 SCOUT_RULES  +  SCOUT_FIELDS               ← cheap models, parallel
        │         reads your docs +          returns: eligible fields,
        │         240-field catalogue        forbidden constructs
        ▼
 WRITE_TEMPLATES (opus)                      ← N templates, N configurable
        │                                      (you said "think 2 now" → N=2)
        ▼
 PRE-SIM GATE  (deterministic + critic)      ← rule engine hard-block,
        │                                      duplicate check, syntax
        ▼
 MULTISIM BATCH  (k children per request)    ← THE NEW CAPABILITY
        │         poll parent → fan out to child results
        ▼
 per-trial COUNCIL  (parallel seats)         ← defender numbers first,
        │                                      then critic/skeptic/explainer
        ▼
 DEFENDER TRIAGE                             ← lenient early: "not enough
        │                                      info" ≠ "reject"
        ├── thin evidence  → VARIATION SWEEP ─┐
        │                    (±decay, ±trunc, │  back to MULTISIM
        │                     neutralization, │  with mutated settings
        │                     liquidity caps) ─┘
        │
        └── enough evidence → HYPOTHESIS JUDGE
                                   │
                    ┌──────────────┼──────────────┐
                    ▼              ▼              ▼
                  KILL         CONTINUE       PROMOTE
             (hypothesis   (another sweep)  (submittable set →
              is dead,                       your review panel)
              stop all its
              jobs)
```

The **variation sweep** is the "it never stopped, it went to the next stage
itself, it tried 20+ / 20− / 2300 liquidity" behaviour you described. It is a
deterministic settings-mutation generator feeding new multisim batches — not an
LLM guessing. The LLM proposes *which dimension* to sweep; code enumerates it.

**Defender leniency, staged** (your "not strict at first"):

| Gate | When | Rule |
|---|---|---|
| G0 syntax/rules | pre-sim | hard block, no appeal |
| G1 triage | first result | reject only on clear failure; "insufficient evidence" → sweep |
| G2 statistical | after sweep, ≥N trials | DSR / PBO / cross-region — now strict |
| G3 portfolio | survivors only | correlation to existing book, crowding |
| G4 submittable | final | your documented criteria, all must pass |

G2 is where it gets strict, and it *can't* be strict earlier — DSR and PBO are
meaningless on one trial. That's a statistical fact, not a policy choice, and it
happens to match your instinct exactly.

---

## 7. What I need from you (docs)

You offered to put files in `generation_two/`. Here is exactly what to drop, and
where. Proposed location: `generation_two/knowledge/`.

| File | Content | Used by |
|---|---|---|
| `submittable_criteria.md` | Hard thresholds for submission: Sharpe, fitness, turnover bounds, max correlation to your book, IS/OOS requirements, min universe. **Numbers, not prose.** | G4 gate — becomes deterministic code, not an LLM judgement |
| `forbidden_constructs.md` | "This kind of thing cannot be submitted." Operators/patterns that get auto-rejected, lookahead traps, banned field combos. | G0 hard rules via `rule_book/` |
| `consultant_limits.md` | Your Consultant-tier facts: neutralization options available to you, region/universe access, delay options, **multisim batch cap**, concurrent sim cap, daily quota. | Scheduler + slot manager |
| `operator_semantics.md` | Anything the operator API doesn't tell you — gotchas, which operators need lookback, event-input restrictions. | `WRITE_TEMPLATES` prompt context |
| `hypotheses.md` | Your actual research ideas, one per block. Seed corpus. | Hypothesis intake |
| A captured multisim JSON | One completed parent response, verbatim. | Multisim client (unblocks Phase 2) |

Also useful if you have it: a few examples of alphas that **passed** and a few
that **failed with the reason**. Few-shot examples beat instructions for template
generation.

Format: plain markdown, headings per rule. The rule engine ingests md/pdf/txt
already, so structure matters more than polish.

---

## 8. Chat-over-the-repo (your "like Codex" ask)

`core/consultant/consultant_chat.py` already does grounded Q&A over research
history: it retrieves deterministically *first*, then asks the model, and rejects
any answer whose citations aren't in the retrieved evidence packet. That anti-
hallucination contract is the valuable part and should be kept.

What it needs to become what you described: extend retrieval beyond Trial Records
to (a) hypothesis state, (b) queue/job state, (c) the knowledge docs from §7,
(d) code structure. You marked this "not that important" — I agree, it's Phase 7.
But it's cheap because the hard part is done.

---

## 9. UI: from wizard to cockpit

The current 6-step wizard is the wrong shape for this. Proposed:

```
┌─ HYPOTHESES ─────────────────────────────────────────────────────┐
│ ▸ H1  momentum×illiquidity   ALIVE   47 trials   3 submittable   │
│ ▸ H2  earnings drift small   SWEEP   12 trials   0              │
│ ▸ H3  analyst revisions      KILLED  8 trials    judge: no edge  │
│ [+ add hypothesis]                            [pause all] [stop] │
├─ H1 DETAIL ──────────────────────────────────────────────────────┤
│ pipeline: scout✓ write✓ presim✓ multisim●●●○○ council○ judge○    │
│ live sims: 6/8 slots   queue: 23 jobs   spend: 412k tok          │
│ ┌ trials ────────────────────────────────────────────────────┐   │
│ │ expr                    sharpe  fit  turn  DSR  PBO  gate  │   │
│ │ ts_rank(...)             1.84  1.31  0.42  1.2  .08  G4 ✓  │   │
│ │ ts_delta(...)            0.91  0.72  0.61  0.3  .44  G2 ✗  │   │
│ └────────────────────────────────────────────────────────────┘   │
├─ SUBMITTABLE (needs your call) ──────────────────────────────────┤
│ H1: ts_rank(...) passes all G4 criteria    [submit] [improve]    │
├─ COUNCIL FEED ───────────────────────────────────────────────────┤
│ 14:22 skeptic(opus)  H1/t-47: perturbation drops sharpe 38%…     │
│ 14:23 judge(opus)    H3: killed — 8 trials, no DSR > 0.5         │
└──────────────────────────────────────────────────────────────────┘
```

Key properties: nothing here *drives* work (the queue does), so closing the
window doesn't stop research. Submission stays a human click — I'd push back hard
on ever automating that, and you said you don't care much about auto-submit
anyway.

---

## 10. Reusing prior art

The public WorldQuant tooling is thin, but two things are worth taking:

- **`wqb` (PyPI, v0.2.5)** — the multisim payload shape and the
  `Location`-header-then-poll flow. I'd take the *contract*, not the dependency:
  it's async-first (`asyncio`) while this repo is threads, and adding an async
  runtime for one call is not worth it. Reimplement ~40 lines in
  `simulator_tester.py`.
- **`wqbkit` (PyPI)** — claims correlation analysis and lifecycle automation.
  Worth reading for ideas before Phase 5; not worth depending on.

Everything else I found (`q3yi/worldquant`, `RussellDash332/WQ-Brain`,
`alexisdpc/WorldQuant-alpha-trading`) is single-script automation or example
expressions — no reusable architecture, and no multisim documentation at all.
Nothing found is a substitute for §7's `consultant_limits.md` from your account.

---

## 11. Recommendations you didn't ask for

1. **Log every trial, including failures.** Already the repo's stated rule, and
   DSR/PBO are *arithmetically invalid* without the loss count. With 1000s of
   sims this is the difference between real validation and self-deception.
2. **Version the hypothesis, not just the trial.** When you reword a hypothesis,
   past trials were run under the old wording. Store `hypothesis_version` on the
   trial or you can't interpret your own history later.
3. **Per-hypothesis token budget with a hard stop.** You said don't worry about
   tokens — but a runaway sweep loop can burn a lot with nothing to show. A cap
   that pauses (not kills) is cheap insurance.
4. **Global FWER budget across hypotheses.** `core/multiple_testing/` exists but
   isn't wired to any decision. Running 20 hypotheses × 100 trials means ~2000
   tests; at p<0.05 you get ~100 "significant" results from pure noise. Without
   a program-wide budget, scaling up *manufactures* false discoveries. This is
   the single most important thing on this list and it is currently unwired.
5. **Don't let the sweep run unbounded.** "It never stopped" is exciting until
   it's 400 variants of one dead idea. Cap variants per hypothesis; make the
   judge justify each extension.
6. **Keep submission manual.** One human click between the machine and your
   Consultant record.

---

## 12. Where I'd push back

- **"All 3 models same work, first done wins"** — no. Non-reproducible and
  selects for speed over quality. Use independent-then-compare, or sequential
  escalation. (§4)
- **"Retry every 5s until it works"** — not on the request path. Escalate
  immediately, probe in the background. (§5)
- **"Defender is Claude itself"** — the Defender's *numbers* must stay
  deterministic. Let the model narrate them, never compute them. An LLM
  estimating a Sharpe ratio is worse than useless.
- **UI last, not first.** You said UI matters and it does — but building the
  cockpit before the queue exists gives you a beautiful view of nothing.

---

## 13. Risk register

| Risk | Severity | Mitigation |
|---|---|---|
| Multisim cap unknown | blocks Phase 2 | §7 action; build client with configurable `k`, discover cap empirically at k=2 |
| Gateway instability (1-in-3 timeout measured) | high | chain + breaker (built) + background prober + dead-letter queue |
| Claude gateway 403 under load | medium | per-gateway concurrency cap |
| False discovery at scale | **critical** | wire the FWER budget (rec #4) |
| Sweep runs away | medium | variant cap + judge justification |
| WQ rate limits / account risk | high | scheduler respects documented quota only; never probe limits by hammering |
| Hypothesis-level state corruption on crash | medium | queue is the single source of truth, in SQLite, with idempotent jobs |

---

## 14. Explicit non-goals

Not in this plan: auto-submission without a human click; LLM-computed
statistics; replacing the deterministic Defender battery; touching WorldQuant
simulation semantics; removing Ollama or the algorithmic fallback; Track 9.

---

## 15. Phase outline (the roadmap will expand these into 1.1 / 1.2 / …)

Ordered by dependency, not excitement. Each phase ends with something testable.

| Phase | Deliverable | Depends on | Blocked? |
|---|---|---|---|
| **P0** | Knowledge docs ingested (§7); `consultant_limits.md` facts encoded | you | **needs your docs** |
| **P1** | Hypothesis entity + durable job queue + worker pool. No new agents. | — | ready |
| **P2** | Multisim client: `k`-child batch submit, parent poll, child fan-out, slot accounting | P1, captured JSON | **needs multisim cap** |
| **P3** | Scout tier: `SCOUT_FIELDS` + `SCOUT_RULES` on cheap models | P0, P1 | ready |
| **P4** | Generation: `WRITE_TEMPLATES` on opus with scout output + few-shot | P3 | ready |
| **P5** | Council wiring per trial + staged gates G0–G4 + **FWER budget** | P2, existing agents | ready |
| **P6** | Variation sweep engine + Hypothesis Judge (kill/continue/promote) | P5 | ready |
| **P7** | Cockpit UI + repo-wide chat | P1–P6 | ready |

P1 and P3 can start immediately and in parallel. P2 is the only hard blocker,
and only on facts you can get in five minutes from your account.

---

## 16. Open questions for you

1. Multisim: max children per batch, max batches in flight? (§7)
2. `N` templates per hypothesis per round — you said 2 for now. Default, or
   per-hypothesis setting?
3. Sweep budget: max variants per hypothesis before the judge must re-justify?
4. When the judge says KILL, do you want a veto prompt, or silent kill with a
   log line?
5. Do you want hypotheses to compete for slots (bandit allocation — the repo has
   `evolution/advanced_bandits.py`), or strict round-robin fairness?


