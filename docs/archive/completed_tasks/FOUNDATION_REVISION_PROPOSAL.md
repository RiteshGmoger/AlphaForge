# Foundation Revision Proposal

**Status:** Discovery and architecture-redesign. **No code changed. No Foundation
rewritten. No UI rewritten. Nothing deleted.**

**Inputs read for this proposal:** `docs/development_state.md` (all 500 lines),
the built UI (`gui/alphaforge_ui/*.py`, 3,251 lines + 542 test lines),
`docs/FOUNDATION.md`, `docs/ARCHITECTURE.md`, `docs/UI_DESIGN_SPECIFICATION.md`,
`docs/UI_IMPLEMENTATION_PARTS.md`, the full raw corpus in
`docs/internal_details_of_worldquant/` (~9,300 lines across 8 files plus 4
reference sheets), and the dataset catalogue at `~/Downloads/datasets/`
(286 datasets, 86,995 fields, measured directly).

**Output:** a new structured knowledge base at `docs/worldquant_knowledge/`
(10 files, 1,198 lines, every fact carrying a `file:line` citation), plus this
proposal.

---

## 0. Verdict in one paragraph

The Foundation's **architecture is sound and does not need redesign.** Control
plane / data plane, the Quartermaster, deterministic-binding-gates, and
preregistration all survive contact with the new material intact. What the new
material breaks is **six specific factual assumptions** and it reveals **eleven
capabilities that were not modelled at all**. Two of the six are severe enough to
change component design (the dataset catalogue is 360× larger than assumed; the
submission check is a graded 9-step ladder, not a threshold set). One newly
discovered platform rule — WorldQuant's explicit prohibition on using automation
as a *source of alpha ideas* — is a compliance constraint that the existing
design already happens to satisfy, but which must now be stated as a requirement
rather than a preference. UI Parts 1–6 are **not wasted**: four need contract
extensions, two need a genuine screen addition, none needs rebuilding.

---

## 1. Assumptions in FOUNDATION.md that are now invalid

### 1.1 SEVERE — "240 fields" → **86,995 fields**

**Foundation said** (Part 2.11, Part 7 agent #5): a Dataset Scout on a cheap model
reads "the 240-field catalogue" and returns a shortlist.

**Reality** (measured from `~/Downloads/datasets/_index.csv` + 286 CSVs):
286 datasets, **86,995 fields**. The 240 figure was one region/delay/universe
cache (USA/D1/TOP3000), not the catalogue.

**Why it breaks the design:** 87k fields cannot enter any model's context. A
single-pass LLM scout is impossible, not merely expensive.

**Required change:** the Dataset Scout becomes a **deterministic funnel with a
model only at the end**:

```
86,995 → [CODE] region/delay/universe availability
       → [CODE] tier availability (Gold ≈ 50% of fields — see 1.6)
       → [CODE] type filter (17.6% are VECTOR, need vec_* reduction)
       → [CODE] coverage threshold (6,004 fields are < 0.5)
       → [CODE] pyramid category target
       → [CODE] ranked retrieval vs hypothesis text
       → ~200 candidates
       → [CHEAP MODEL] semantic screen with per-field reasons
       → ~15 shortlist
       → [STRONG MODEL] template design
```

Four of five filters are pure code and each is now *specifiable* because the CSVs
carry `type` and `coverage` columns. At 87k rows the retrieval step is
embedding-index-shaped, not TF-IDF-shaped; `SmartSearchEngine` remains useful for
the final few hundred but should not be the primary index.

### 1.2 SEVERE — submission is a graded 9-step ladder, not a threshold set

**Foundation said** (Part 2.8): a table of thresholds plus a 5-step check order.

**Reality** (`2.md:3308-3335`): a **9-step ordered ladder** where steps 3/4/5 test
`0.75×`, `0.85×`, and `1.0×` of the IS-ladder thresholds, turnover gates activate
conditionally at `>10%` and `>30%`, correlation at `>0.3`, and **the platform emits
a canonical remedy string at each step**.

**Why it matters:** the Submission Board was designed as a verdict producer. It
should be a **gap analyser**. "Clears 0.85×, needs 1.0×; turnover 34% > 30% and
correlation 0.42 > 0.3 → reduce turnover" is actionable; "REJECTED" is not.

And because failure at step *n* means steps *n+1…9* never ran, the board needs a
third result state — **`NOT_EVALUATED`** — which the current UI does not have.

**Bonus:** the failure→remedy mapping is fixed by the platform. The repair agent
needs a **lookup table, not a model.** That removes a whole class of LLM guessing.

### 1.3 SEVERE — "quota" is two independent systems, and submission quota is bucketed

**Foundation said** (Part 2.4, Part 6): one daily simulation quota; 4 alphas/day +
1 SuperAlpha/day.

**Reality:** simulation quota (header-sourced, EST reset, counts every successful
child) and **submission quota** are separate, and submission quota has
**four buckets with an exemption**:

| Bucket | Limit |
|---|---|
| Alphas/day | 4 |
| SuperAlphas/day | 1 |
| **Pure** Power Pool/day | 1 |
| **Pure** Power Pool/calendar month | 10, single scope |

> "Alpha classified as [Power Pool + ATOM] or [Power Pool + Regular] or [Power
> Pool + ATOM + Regular] is **excluded from these two limits**" — `2.md:2790`

**Why it matters:** a hybrid-classified alpha **does not consume the pure-Power-Pool
bucket**. Maximising throughput means targeting hybrid classification. The
Foundation's Part 11 strategy ("Power Pool + ATOM first") turns out to be right for
a reason it did not know.

Also: pure Power Pool caps apply only after 3 months from first Power Pool
submission. This account is pre-3-month, so **4/day applies with no sub-cap yet.**

### 1.4 MODERATE — quarterly payment is a *calendar* constraint

**Foundation said**: nothing. It modelled volume only.

**Reality** (`brain-submission-rules.md:115`): quarterly payment requires
submitting on **20+ distinct days**.

**Why it matters:** 30 alphas on 5 days earns **nothing** quarterly. 20 alphas on
20 days qualifies. The scheduler must model **distinct submission days** as a
first-class objective. No prior plan did.

### 1.5 MODERATE — session dies every 4 hours and needs a *human browser*

**Foundation said**: nothing about session lifecycle.

**Reality:** token expiry max 14,400s; Gold-tier biometric re-sign-in **every
4 hours**; and (`2.md:4583`) biometric auth returns **401 with a `Location`
header requiring a browser**.

**Why it matters:** any long autonomous campaign hits a hard stop every 4 hours
that is **not retryable and not a credential fault**. Treating it as a generic 401
would trigger useless retries and could resemble abuse.

**Required change:** a new state `AUTH_INTERACTION_REQUIRED` that pauses new
submissions, continues monitoring existing ones, and raises a human notification.

### 1.6 MODERATE — half the catalogue is not reachable at Gold

**Reality** (`2.md:4331`): data-field access by tier — Gold **50%**, Expert 61%,
Master 78%, Grandmaster 100%. Operators: 45/63/78/100%.

**Why it matters:** a field present in the CSV may not be simulatable.
"Not available at your Genius tier" is a distinct rejection reason the Dataset
Scout must emit, and tier is an input to field filtering. Also (`2.md:4339`)
*dropping* a tier blocks re-simulating old alphas.

### 1.7 Two of the Foundation's six OPEN items are now RESOLVED

| Item | Resolution |
|---|---|
| **OPEN-3** ATOM 2-year Sharpe | **RESOLVED.** `2.md:4267` (dedicated article) says D1 **2.38** / D0 **3.96**, with the 0.85× discount below 30% turnover. `3.md:86` lists 1.59/2.08 and 2.69/3.50 — those are the *fail/pass pair* format, not the ATOM bar. The dedicated article wins; use **2.38 / 3.96** |
| **OPEN-4** Power Pool region eligibility | **RESOLVED and wider than either source said.** `2.md:2783`: "USA D0 and D1, EUR D0 and D1, ASI D1, GLB D1 and **OTHER (JPN, CHN, HKG, TWN, KOR, AMR, IND) D0 and D1**". So CHN and AMR **are** eligible — the Foundation's Part 11 CHN/AMR recommendation stands |

Still open: `ace_lib.py`, a captured multisim response, real `X-Ratelimit-*`
values, `MULTI_SIMULATION` permission confirmation, first-bucket choice.

---

## 2. Capabilities that were not modelled at all

### 2.1 Nineteen record sets — a whole evidence surface [VERIFIED] `2.md:4940`

`GET /alphas/<id>/recordsets` exposes: `pnl` · `sharpe` · `turnover` ·
`daily-pnl` · `yearly-stats` · `coverage` · `coverage-by-industry` ·
`coverage-by-sector` · `average-size-by-{industry,sector,capitalization}` ·
`pnl-by-{industry,sector,capitalization}` ·
`sharpe-by-{industry,sector,capitalization}` ·
`average-value-by-{industry,sector}`.

The Foundation assumed evidence = metrics + a PnL series. In reality the platform
provides **structured breakdowns**. Consequences:

- `daily-pnl` is the **correct** correlation input; cumulative PnL inflates it
- `yearly-stats` supplies IS-ladder inputs directly — no derivation needed
- `coverage` makes the "<60% of final stock count" rule (`7.md:732`) a
  **computable deterministic check** instead of a visual judgement
- `sharpe-by-capitalization` is a natural **pre-check for the sub-universe test**
  before spending a submission attempt
- The `*-by-*` sets let the **Skeptic perturb along real platform dimensions**
  rather than only re-simulating with tweaked settings

### 2.2 BrainLabs local simulation — possibly the biggest finding [VERIFIED] `2.md:3709-3768`

WorldQuant documents **two** simulation paths and recommends the local one for
sweeps:

> "**Recommended workflow: Develop and iterate using BrainLabs simulation (fast
> feedback), then validate your best Alpha with actual simulation before
> submission.**"

If BrainLabs simulation does not consume daily quota — **[OPEN], must be
confirmed** — then the sweep engine belongs there and the real 8×10 multisim
capacity is **confirmation-only**. That would move the binding constraint from
"daily simulations" to "submissions", make the FWER budget far cheaper to satisfy
honestly, and change the capacity model in Foundation Part 5.

Caveat: it is `language: PYTHON` only, so FASTEXPR templates would need a Python
form too. **Do not build on this until the quota question is answered.**

### 2.3 `WARNING` is a real terminal status, distinct from `COMPLETE`

Platform statuses are `WAITING · SIMULATING · CANCELLED · COMPLETE · WARNING ·
ERROR · TIMEOUT · FAIL`. `WARNING` produces a **usable alpha id** *and* a platform
complaint. The Foundation's state machine collapsed it toward success. It must
never render as a clean pass.

### 2.4 Resource errors are retryable with a **smaller batch** [VERIFIED] `2.md:3021`

> "If the error 'The simulation requires more resources than are available' occurs,
> **reduce the number of Alphas** within a Multi-Simulation and retry."

A distinct failure class needing **adaptive batch shrink** (10 → 5 → 2 → 1).
Not modelled.

### 2.5 Universe may differ across multisim children

Shared settings are type/instrumentType/region/delay/language — **universe is
free**. And `2.md:3480` explicitly recommends sweeping TOP500/1000/2000/3000.

So **the single most-recommended robustness check is also the cheapest possible
batch**: one parent, four children, same region/delay. The Foundation assumed
universe was shared and missed this.

### 2.6 Dataset Usage Management — a throttle that can disable a category [VERIFIED] `7.md:779-806`

Trigger: >50 submitted alphas in a region **and** >30% of them using the
Fundamental category → **Fundamental datafields disabled for simulation *and*
submission** in that region. Re-enabled only when usage drops **below 15%**.

Asymmetric hysteresis, mid-campaign, arriving as a simulation-time warning.
Requires: per-region dataset-category usage share as **tracked state**, a
`PLATFORM_POLICY` error class, and a Pyramid Strategist constraint (chasing a
Fundamental-heavy bucket can lock you out of Fundamental there).

### 2.7 Post-submission lifecycle: `ACTIVE` → `DECOMMISSIONED` [VERIFIED] `7.md:992-1005`

Alphas can be decommissioned for **dataset removal**, **prolonged OS
underperformance**, or WorldQuant's discretion. Reinstatement possible if the
dataset returns.

The Foundation ended at "submitted". It needs a post-submission tracking stage.
And this is a **direct argument against dataset concentration**: three alphas in
one pyramid on one dataset is one decommissioning event from losing the pyramid.

### 2.8 Pyramid multipliers are **daily-dynamic crowding signals** [VERIFIED] `8.md`

> "The multiplier may vary daily." · "determined by the **utilization of data of
> the respective pyramid in all BRAIN Alphas. Lower utilization → higher
> multiplier**." · "lowest multiplier = most utilized: **Yes**"

Two implications: the transcribed table is a **snapshot that drifts**, so
multipliers are live read-model data, not config. And **the multiplier IS a
crowding metric** — the Pyramid Strategist and the crowding estimator measure the
same thing from opposite directions. They should share one signal.

### 2.9 Combined Alpha Performance is **−0.56** and is a third Expert gate [ACCOUNT] `6.md`

Current account state has moved since the Foundation: **5 signals** (not 0),
6-day simulation streak, and **Combined Alpha Performance −0.56, needing +1.06**.

Expert has **three independent gates**: 20 signals, 10 pyramids, **and** combined
performance. The third is currently the failing one, and **no prior plan modelled
it.** Adding more mediocre alphas cannot fix a negative combined score; it needs
alphas that are positive **and** diversifying. Foundation Part 11's objective
function is necessary but **not sufficient**.

### 2.10 Two extra robustness tests: RankSharpe and SuperUniverse [VERIFIED] `2.md:3068-3076`

- **RankSharpe:** Sharpe positive **and** 2-year rank-Sharpe > `max(0.5×Sharpe, 0.15)`
- **SuperUniverse:** Sharpe on the **next larger** universe > `0.7 × alpha Sharpe`

SuperUniverse requires surviving *expansion*, which existing cross-region transfer
does not cover — and it batches into the same parent as a sub-universe sweep.

### 2.11 Three competitions, one with an imminent deadline [VERIFIED] `6.md`

- **GAC 2026** — GLB D1 only, **25% IS / 75% OS**, $25k pool, needs 10
  submissions, **registration ends 23 Aug 2026, submissions 30 Aug**. Restricted
  to consultants who joined on/after 18 Mar 2026 → **[OPEN] does this account
  qualify? Worth checking immediately.**
- **SPC 2026** — a **prompt** competition: submit an LLM prompt (≤10k chars, ≤32k
  tokens), platform runs it daily, PnL leaderboard. Named models include GLM,
  DeepSeek, Claude, Minimax — **all already in AlphaForge's provider chain.**
  ≤50 active prompts. Strikingly adjacent to what AlphaForge already is.
- **DCC 2026** — create data fields via Python; window closed for 2026.

### 2.12 Fifty-seven real alpha records exist locally [ACCOUNT] `5.md`

Each with expression, full settings, per-year stats, and OS summary (Sharpe
60/125/250/500, **OS/IS ratio**, pre-close Sharpe, self-correlation).

A genuine asset no plan accounted for: **few-shot examples** for the Template
Factory, a **calibration set** for `confidence_calibration.py` (validate now
instead of waiting to accumulate outcomes), an **empirical IS→OS decay prior** for
the Family Historian's discount, and better UI fixtures.

---

## 3. The compliance finding — read this before designing autonomy

[VERIFIED] `2.md:3487-3499`:

> "DO use automation for cutting down the redundant task in your Alpha making
> process" · "DO ensure that Alphas make financial sense after automation." ·
> "**DO NOT use automation as a source for generating Alpha ideas.**"

Plus `2.md:3460-3468`: no scraping, no overburdening, no sharing alpha code —
"Failure to follow the above rules would result in severe consequences including
termination and suspension of accounts."

**Read literally: a system where an LLM invents hypotheses and submits survivors
is on the wrong side of that line.** A system where the **human supplies the
hypothesis** and automation handles field screening, template enumeration,
batching, statistical validation, and evidence assembly is squarely on the
permitted side.

AlphaForge's existing design already matches the permitted side. Three rules that
were preferences are now **compliance requirements**:

1. **The human authors the hypothesis.** Agents may critique or vary a human
   hypothesis; none may originate a research idea and carry it to submission.
2. **Economic sense is a required, human-reviewed artifact** before submission —
   not optional narration. ("Ensure Alphas make financial sense after automation.")
3. **Submission stays a human click.** Now also the only *verified* path, since no
   submission endpoint is documented (§2 of `platform/api_surface.md`).

And the overfitting prohibitions are platform rules, not just statistical hygiene:
bounded sweeps, **`testPeriod` frozen** ("DO NOT shorten IS period"), no noise
added to reduce correlation, caps on conditional nesting and field count.

One inversion worth noting: the Foundation's Prosecutor was to flag "suspicious
parameter roundness". `2.md:3481` *requires* roundness — `{5, 20, 60, 120, 252}`.
**Unusual values are the smell, not round ones.**

---

## 4. Where more specialised agents genuinely help — and where they do not

Criterion applied: does it have a **nameable one-line output schema** and does it
**replace guessing with a rule**? If not, it is not an agent.

### 4.1 Worth adding (7)

| Agent | Type | Why it is genuinely needed |
|---|---|---|
| **Field Funnel** (replaces Dataset Scout stage 1) | **D** | 87k fields cannot be read by a model. Four deterministic filters must run first. This is the single most necessary new component |
| **Vector Reduction Validator** | **D** | 15,321 VECTOR fields require a `vec_*` wrapper before any matrix operator. Deterministic pre-sim rule that prevents a guaranteed error class |
| **Coverage Auditor** | **D** | The `coverage` record set + the <60% rule make this computable. 6,004 fields are already <0.5 |
| **Remedy Router** | **D** | The 9-step ladder's failure→remedy mapping is fixed by the platform. A lookup table replaces an LLM |
| **Batch Packer** | **D** | Group by (type,instrumentType,region,delay,language), fill to 10, adaptive shrink on resource error, dual single/multi path |
| **Dataset Usage Monitor** | **D** | Tracks per-region category share against the 30%/15% hysteresis. Prevents a self-inflicted category lockout |
| **Submission Day Planner** | **D** | 20-distinct-days quarterly gate is a calendar-scheduling problem nothing currently owns |

**All seven are deterministic.** The new knowledge did not create demand for more
LLMs — it created demand for more **rules**, because the platform documents its own
semantics precisely enough to encode them.

### 4.2 Worth adding, model-backed (2)

| Agent | Type | Why |
|---|---|---|
| **Semantic Field Screener** | **C** | The final ~200 → ~15 step. Needs meaning, not filtering. Only viable *after* the deterministic funnel |
| **Post-Submission Watcher** | **D + S narration** | `ACTIVE`/`DECOMMISSIONED` tracking, OS decay vs the 57-alpha empirical prior. Deterministic detection, model explanation |

### 4.3 Reject — added AI for its own sake

| Rejected | Why |
|---|---|
| "Multiplier Predictor" model | Multipliers are published daily. Read them |
| "Remedy Suggester" model | The platform *tells* you the remedy. A model here can only be wrong |
| Per-competition strategy agents | Competition rules are static config, not reasoning |
| "Correlation Reducer" agent | `2.md:3492` prohibits reducing correlation by adding noise. The remedy is diversification, which is the Pyramid Strategist's job |
| Prompt-portfolio manager (SPC) | Real and interesting, but a **different product**. Do not fold into v1 |

### 4.4 Redirected

**Prosecutor:** drop the parameter-roundness heuristic (inverted by `2.md:3481`).
Replace with real platform-grounded smells: category count >2 (zero pyramid
credit), single-dataset concentration (decommissioning risk), turnover in a
conditional gate band, unusual lookback values.

---

## 5. UI Parts 1–6: what actually needs revision

**None needs rebuilding.** The architecture — fixtures behind typed DTOs, inert
consequential commands, deterministic-binding display — absorbed every finding.
That is the payoff of having built Contracts before screens.

| Part | Verdict | Required change |
|---|---|---|
| **1** Shell/contracts/components | **Extend** | Add `NOT_EVALUATED` to result states; `AUTH_INTERACTION_REQUIRED` to global states; add `WARNING` as a distinct simulation status; extend `EvidencePacketDTO` for 19 record sets |
| **2** Control Tower/Programs/Workspace | **Small extend** | Surface **Combined Alpha Performance** (−0.56) as a first-class Expert gate beside signals and pyramids; show distinct-submission-days progress |
| **3** Preregistration/Datasets/Templates | **Genuine redesign** | Dataset Intelligence assumes a 240-row table. It must become a **funnel view** showing each filter stage and its survivor count, at 87k scale. This is the one part with real rework |
| **4** Campaigns/Cockpit/Queue/Quartermaster | **Extend** | Two quota systems displayed separately; four submission buckets with the hybrid exemption; `WARNING` state; resource-error adaptive shrink; MINVOL1M universe cap |
| **5** Results/Evidence/Council/Judges | **Extend** | 19 record sets in the evidence drawer; `sharpe-by-*` breakdowns; RankSharpe + SuperUniverse as gate rows; daily-vs-cumulative PnL correlation note |
| **6** Frontier/Pyramid/Submission/Chat/Health | **Extend + one new screen** | Submission Board → **9-step graded ladder with `NOT_EVALUATED`** and platform remedy strings; Pyramid Strategy shows multipliers as **daily-dynamic**; **new screen: Alpha Portfolio** (post-submission `ACTIVE`/`DECOMMISSIONED` tracking) |

Two additions are new surfaces rather than extensions: the **Dataset funnel** view
(Part 3) and the **Alpha Portfolio** screen (Part 6). Everything else is a
contract or label change.

---

## 6. Proposed revised build order

The nine stages in `ARCHITECTURE.md` hold. Three insertions and one reordering:

| Stage | Change |
|---|---|
| **0** Ground Truth | **Expand.** Now also: ingest `docs/worldquant_knowledge/` as the versioned capability bundle; encode the 9-step ladder; encode the two quota systems and four submission buckets; encode tier-based field availability. **And confirm `MULTI_SIMULATION` + the BrainLabs quota question — both are one call each and both can invalidate downstream design** |
| **0c** *(new)* Compliance Gate | Encode `compliance/automation_rules.md` as machine-checkable constraints: human-authored-hypothesis requirement, sweep caps, frozen `testPeriod`, canonical parameter set, no-noise-for-correlation. Sits with the security foundations because it is the same kind of constraint |
| **1** Preparation | Unchanged |
| **2** Contracts | **Expand** with the Part 1 contract extensions in §5 before the UI is revised |
| **3** Control Plane | **Expand.** Quartermaster now owns two quota systems, four submission buckets, the hybrid exemption, `AUTH_INTERACTION_REQUIRED`, and adaptive batch shrink |
| **3b** *(new)* Field Funnel | The deterministic 87k→200 funnel. Its own stage because it is substantial, purely deterministic, testable in isolation, and gates all generation quality |
| **5** Statistical Governance | Unchanged, plus: calibrate against the **57 real alpha records** rather than waiting to accumulate outcomes |
| **6** Research Engine | **Expand:** record-set evidence, RankSharpe/SuperUniverse, remedy routing, resource-error shrink, sub+super-universe sweep in one parent |
| **6b** *(new)* Post-Submission Tracking | `ACTIVE`/`DECOMMISSIONED`, dataset-decommission risk, OS decay vs the empirical prior. New because the Foundation ended at submission |
| **7–9** | Unchanged |

---

## 7. Recommended immediate actions

**Blocking / one call each — do these before more building:**

1. **`GET /authentication`** — is `MULTI_SIMULATION` in `permissions[]`? If not, the
   entire batching design collapses to single submissions.
2. **Does BrainLabs simulation consume daily quota?** If it does not, the sweep
   engine moves there and the capacity model changes fundamentally (§2.2).
3. **GAC 2026 eligibility** — did this account become a consultant on/after
   18 Mar 2026? Registration closes **23 Aug 2026**. $25k pool, GLB D1 only.

**Cheap and high value:**

4. Capture one `X-Ratelimit-*` header triple.
5. Confirm whether the sub-universe formula in production is the
   `0.75×sqrt(...)` form or the `min(Threshold1,Threshold2)` form (`2.md:3073`
   states both).
6. Obtain `ace_lib.py`.

**No longer needed:** the five `knowledge/*.md` placeholders. `docs/worldquant_knowledge/`
supersedes them, sourced from real documentation rather than hand-authored.

---

## 8. What was NOT changed by this proposal

Unmodified, deliberately: `docs/FOUNDATION.md`, `docs/UI_DESIGN_SPECIFICATION.md`,
`docs/UI_IMPLEMENTATION_PARTS.md`, `docs/ARCHITECTURE.md`, all UI code, all tests
(**582 passing**), and every existing miner subsystem.

This document plus `docs/worldquant_knowledge/` are **additive discovery output**.
Applying them requires explicit approval, and the natural order is: revise
Contracts (Stage 2) → revise the affected UI parts → then split the Foundation.
