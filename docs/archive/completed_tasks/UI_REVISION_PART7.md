# UI Revision Instructions — Part 7 (single connected task)

**Status:** Instruction document for a coding agent. Nothing here is implemented.

**Read before starting, in this order:**

1. `docs/development_state.md` — the restart checkpoint; Parts 1–6 are complete
2. `docs/FOUNDATION_REVISION_PROPOSAL.md` — **why** this revision exists
3. `docs/worldquant_knowledge/` — the new verified platform facts (**this is the
   authority for every number in this task**)
4. `docs/UI_DESIGN_SPECIFICATION.md` — still the authority on screen shape
5. `docs/UI_IMPLEMENTATION_PARTS.md` — Parts 1–6 scope
6. The actual code: `gui/alphaforge_ui/*.py` (3,251 lines), `tests/test_alphaforge_ui_part*.py`

---

## 0. What this task is and is not

**Is:** one connected revision pass that brings the finished fixture UI in line
with newly verified WorldQuant facts, adds two new screens, and connects the
Research Chat to a real model gateway as the **only** live-backend surface.

**Is not:** a rebuild. Parts 1–6 architecture was validated by this discovery and
absorbed nearly every finding. Most changes are contract extensions and label
corrections.

**Absolute constraints — unchanged from Parts 1–6:**

- Every non-chat surface stays **fixture-backed** and marked
  `MOCK DATA — NOT CONNECTED TO CONTROL PLANE`.
- Every consequential command stays **inert** with a visible `BACKEND REQUIRED`
  reason. No exceptions, including in chat.
- **No** WorldQuant API call. **No** SQLite write. **No** statistics computed in the
  UI. **No** Quartermaster bypass.
- Forbidden labels remain forbidden: no fabricated probability, no "models agree
  therefore approved", no "quota available" from a stale local estimate.
- Preserve all 25 acceptance criteria from spec §43 and every Part 1–6 invariant.
  `tests/test_alphaforge_ui_part6.py::test_full_25_acceptance_criteria_have_direct_evidence`
  must still pass.
- Legacy Workflow route must keep working.
- Do not delete or rewrite Parts 1–6. **Extend.**

**Verification bar:** full suite must end at **≥582 passed** (582 is the current
count; this task adds tests, so the number must go up, never down).

---

## 1. Newly confirmed facts that drive this task

Three previously-open questions are now answered. They are recorded in
`docs/worldquant_knowledge/`.

| Fact | Status | Consequence for the UI |
|---|---|---|
| Multi-simulation permission | **CONFIRMED present** | 8 parents × 10 children is real. Capacity displays are valid, not speculative |
| BrainLabs access | **CONFIRMED present** (Python notebook env) | A second simulation path exists. **Quota cost still unknown** — must display as `UNKNOWN`, never assumed free |
| Competitions | **OUT OF SCOPE** (~1 month horizon) | Build no GAC/SPC/DCC surface. Do not add competition screens |

---

## 2. Section A — Contract extensions (`contracts.py`)

These are additive. Do not remove or rename existing fields; Parts 2–6 depend on
them.

### A1. Add `NOT_EVALUATED` as a gate/check result state

**Why:** the platform's submission check is an **ordered 9-step ladder**
(`worldquant_knowledge/errors/is_status_ladder.md`, from `2.md:3308`). Failure at
step *n* means steps *n+1…9* **never ran**. Rendering those as `PASSED` is a lie;
rendering them as `FAILED` is also a lie.

**Do:** add `NOT_EVALUATED` to the check-result vocabulary used by
`GateResult` and the Submission Board. Distinct label **and** distinct colour from
both pass and fail — muted grey, never green or red.

### A2. Add `WARNING` as a distinct terminal simulation status

**Why:** platform statuses are `WAITING · SIMULATING · CANCELLED · COMPLETE ·
WARNING · ERROR · TIMEOUT · FAIL` (`2.md:4886`). **`WARNING` produces a usable
`alpha` id AND a platform complaint.** Part 4 currently treats the 11 documented
simulation states but must not let `WARNING` collapse toward `COMPLETE`.

**Do:** `WARNING` renders with the alpha id present, the warning text shown, and an
explicit `NOT A CLEAN PASS` marker. Evidence is fetchable; approval is not implied.

### A3. Add `AUTH_INTERACTION_REQUIRED` as a global shell state

**Why:** `2.md:4583` — biometric sign-in returns **401 with a `Location` header
requiring a browser**, and Gold tier re-authenticates **every 4 hours**
(`2.md:4334`). This is not retryable and not a credential fault. A long campaign
hits it predictably.

**Do:** add to the global state enum beside `LIVE`/`STALE`/`RECONNECTING`/
`BACKEND UNAVAILABLE`/`READ-ONLY`/`PERMISSION LIMITED`. When set, the header must
say a human browser action is required, and new-work controls must disable while
monitoring-only controls stay enabled.

### A4. Split quota into two independent systems

**Why:** `worldquant_knowledge/operations/quota.md`. Simulation quota
(header-sourced, EST reset, counts **every successful child**) and submission quota
are **different units with different resets**. The current
`QuartermasterDTO` conflates them.

**Do:** represent both, separately labelled, never summed:

```
simulation_quota:  limit · remaining · reset_seconds · source · header_timestamp · staleness
submission_quota:  alphas_per_day(4) · superalphas_per_day(1)
                   pure_power_pool_per_day(1) · pure_power_pool_per_month(10, single scope)
                   hybrid_exemption_note
                   pre_three_month_status
```

### A5. Add the four submission buckets and the hybrid exemption

**Why:** `2.md:2790` —

> "Alpha classified as [Power Pool + ATOM] or [Power Pool + Regular] or
> [Power Pool + ATOM + Regular] is **excluded from these two limits**"

with the platform's own example: 1 pure Power Pool + 1 [Power Pool + ATOM] = **2
submissions in one day**.

Also `2.md:2781`: the pure-Power-Pool caps apply only **after 3 months from first
Power Pool submission**. This account is **pre-3-month** → 4/day, no sub-cap yet.

**Do:** model the buckets, the exemption, and the pre-3-month status. The UI must
be able to show "this hybrid classification does not consume the pure bucket".

### A6. Extend `EvidencePacketDTO` for 19 record sets

**Why:** `2.md:4940` documents 19 record sets:

```
pnl · sharpe · turnover · daily-pnl · yearly-stats · coverage
coverage-by-industry · coverage-by-sector
average-size-by-{industry,sector,capitalization}
pnl-by-{industry,sector,capitalization}
sharpe-by-{industry,sector,capitalization}
average-value-by-{industry,sector}
```

**Do:** each record set is an independently-available evidence item with
`name · title · availability · source · fetched_at`. Availability is per-record-set,
not per-packet — some may be absent.

**Must state explicitly in the drawer:** correlation is computed on **`daily-pnl`,
not cumulative PnL** (`2.md:3077`), because cumulative series carry a trend that
inflates correlation.

### A7. Add `simulation_path` to campaign/child models

**Why:** two paths exist (`2.md:3709`): remote API simulation, and BrainLabs local.
Access is confirmed; **quota cost is not.**

**Do:** `simulation_path: "REMOTE_API" | "BRAINLABS_LOCAL" | "UNKNOWN"` and
`quota_cost: "COUNTED" | "UNKNOWN"`. For BrainLabs, `quota_cost` **must render
`UNKNOWN`** with the note that it is unverified. **Never display BrainLabs as
free.**

### A8. Add tier-based field availability

**Why:** `2.md:4331` — Gold gets **50%** of data fields, 45% of operators.
So a field present in the catalogue may be **unsimulatable**.

**Do:** add `tier_available: bool` and a `NOT_AVAILABLE_AT_TIER` rejection reason to
the dataset field model.

---

## 3. Section B — Part 3 redesign: Dataset Intelligence becomes a funnel

**This is the only genuine redesign in the task.** Read
`worldquant_knowledge/data/catalogue_and_usage.md` first.

### B1. The problem

Part 3 renders a flat 240-row table from
`constants/data_fields_cache_USA_1_TOP3000.json`. The **real catalogue is 286
datasets and 86,995 fields** — measured from `~/Downloads/datasets/_index.csv` plus
286 per-dataset CSVs. The 240 was one region/delay/universe cache.

A flat table at 87k rows is neither usable nor honest about how selection works.

### B2. What to build instead

A **funnel view** showing each stage and its survivor count:

```
  86,995  all catalogued fields
       ↓  [DETERMINISTIC] region / delay / universe availability
       ↓  [DETERMINISTIC] Genius-tier availability        (Gold ≈ 50%)
       ↓  [DETERMINISTIC] type filter                     (15,321 VECTOR need vec_*)
       ↓  [DETERMINISTIC] coverage threshold              (6,004 fields < 0.5)
       ↓  [DETERMINISTIC] pyramid category target
       ↓  [DETERMINISTIC] ranked retrieval vs hypothesis
   ~200  candidates
       ↓  [BACKEND REQUIRED] semantic screen (cheap model)
    ~15  shortlist
```

Requirements:

- Every stage shows **input count → output count** and its filter reason
- Every stage labelled `DETERMINISTIC` or `BACKEND REQUIRED`
- The final two stages are `BACKEND REQUIRED` — **inert**
- The user can inspect the survivors at any stage
- Only the surviving set is rendered as a table, never 87k rows
- The existing `SmartSearchEngine` reuse is preserved for the ranked-retrieval
  stage on the reduced set. **Do not** attempt to index 87k rows in the UI

### B3. Real data source

Read `~/Downloads/datasets/_index.csv` (schema: `dataset_id, dataset_name,
field_count, file, status`) for the dataset roll-up, and per-dataset CSVs (schema:
`field_id, field_name, type, coverage`) on demand for a **selected** dataset only.

**Never load all 286 CSVs at UI startup.** Roll-up from `_index.csv`; load a
dataset's fields lazily when opened.

If the path is absent, render `CATALOGUE NOT AVAILABLE — path not configured`.
**Never fall back to pretending 240 is the catalogue.**

### B4. Two new deterministic display rules

**VECTOR reduction:** a `VECTOR` field used without a `vec_*` reduction is a
**guaranteed error** (`8.md:190`). Mark every VECTOR field with
`REQUIRES vec_* REDUCTION` and list the reduction operators
(`vec_avg`, `vec_count`, `vec_median`, `vec_sum`).

Also surface the known hazard (`8.md:196`): vector fields carry **high turnover**
(observed 130–200%), canonical remedy is a `ts_decay`/`ts_rank` wrapper.

**Coverage:** display each field's coverage. Mark `< 0.5` as `LOW COVERAGE`.
Show the platform's own rule (`7.md:732`): consider removing an initial period
where coverage is below **60% of final stock count**. Canonical coverage remedies:
`ts_backfill`, `group_backfill`, `group_extra` (`2.md:3484`).

### B5. Dataset Usage Management panel — new

**Why:** `7.md:779-806`. If >50 alphas submitted in a region **and** >30% use the
Fundamental category, **Fundamental datafields are disabled for simulation AND
submission** in that region. Re-enabled only below **15%**.

**Do:** a panel showing per-region category usage share, the 30% disable
threshold, the 15% re-enable threshold, and current state
`AVAILABLE | AT_RISK | OVERUSED_DISABLED`. Make the asymmetric hysteresis visible —
crossing 30% costs a long recovery. All fixture, clearly marked.

---

## 4. Section C — Part 6: Submission Board becomes a graded ladder

Read `worldquant_knowledge/errors/is_status_ladder.md` first.

### C1. The problem

Part 6 renders an 8-check pass/fail list. The platform runs an **ordered 9-step
ladder with graded thresholds and conditional gates**, and **emits a canonical
remedy string at each step**.

### C2. The exact ladder to render [VERIFIED] `2.md:3308-3335`

| # | Condition | Platform remedy message |
|---|---|---|
| 1 | fails `checkWeight` | Max weight on an instrument > 10% **OR** weight too concentrated **or too few instruments assigned weight** |
| 2 | fails `CheckCorr` | **Reduce max correlation** |
| 3 | fails `0.75 × ISLadder` | **Improve Sharpe** |
| 4 | clears 0.75, fails `0.85 ×`, turnover > 10% | **Improve Sharpe or reduce turnover** |
| 5 | clears 0.85, fails `1.0 ×`, turnover > 30%, correlation > 0.3 | **Improve Sharpe or reduce turnover or reduce correlation** |
| 6 | fails fitness | **Improve fitness** |
| 7 | D0 fails `checkDelay1Sharpe` | **Alpha better suited for Delay 1** |
| 8 | fails SubUniverse | **Improve Sharpe in SubUniverse** |
| 9 | illiquid: most-illiquid-50% after-cost Sharpe below cutoff | **Improve alpha performance in top illiquid quantile** |

### C3. Required display behaviour

- Render as an **ordered ladder**, not an unordered checklist
- Three states per step: `PASSED` · `FAILED` · **`NOT_EVALUATED`**
- **Steps after the first failure are `NOT_EVALUATED`** — the platform stopped
- Show the graded distance: e.g. `clears 0.85×, needs 1.0×`
- Show which conditional gates are **active**: turnover only matters at step 4 if
  `>10%`, at step 5 if `>30%`; correlation at step 5 if `>0.3`
- Show the platform's **exact remedy string**, not a paraphrase
- Show the 0.85× turnover discount when turnover `< 30%`

**Frame the whole board as gap analysis, not a verdict.** "Clears 0.85×, needs
1.0×; turnover 34% > 30%, correlation 0.42 > 0.3 → reduce turnover" is the goal.

### C4. Add the two missing robustness tests [VERIFIED] `2.md:3068-3076`

- **RankSharpe** — Sharpe positive **and** 2-year rank-Sharpe > `max(0.5 × Sharpe,
  0.15)`. Rank-Sharpe = Sharpe after `rank` + `power(exp=3)` applied separately to
  long and short sides, each rescaled to original size
- **SuperUniverse** — Sharpe on the **next larger** standard universe >
  `0.7 × alpha Sharpe`

Display as evidence rows with source citations. Note SuperUniverse tests survival
under **expansion**, which cross-region transfer does not cover.

### C5. Show both sub-universe formulas [CONFLICT] `2.md:3073` vs `2.md:3244`

Two forms appear in official docs:

```
Form A:  subuniverse_sharpe >= 0.75 * sqrt(subuniverse_size / alpha_universe_size) * alpha_sharpe

Form B:  Threshold1 = max(M, sqrt(subUnivSize/largestUnivSize) * N)
                      D1: M=0.065, N=0.15   D0: M=0.1, N=0.25
         Threshold2 = 0.75 * OriginalSharpe / sqrt(original_universe_size / smaller_universe_size)
         RULE: SubuniverseSharpe >= min(Threshold1, Threshold2)
```

Plus fixed ratios for non-TOPXXX: ASI MINVOL1M **0.295**, USA ILLIQUID_MINVOL1M
**0.41**, EUR ILLIQUID_MINVOL1M **0.355**.

**Display Form B as primary (more specific, delay-dependent constants), show
Form A alongside, and mark the discrepancy `CONFLICT — verify against live Check
Submission`.** Do not silently pick one.

### C6. Resolve two former open items in the Knowledge screen

| Item | New state |
|---|---|
| ATOM 2-year Sharpe | **RESOLVED: D1 = 2.38, D0 = 3.96** (`2.md:4267`, the dedicated article). The `3.md:86` values 1.59/2.08 and 2.69/3.50 are a fail/pass pair, not the ATOM bar. Show resolved with both citations |
| Power Pool region eligibility | **RESOLVED and wider than assumed:** `2.md:2783` — "USA D0 and D1, EUR D0 and D1, ASI D1, GLB D1 and **OTHER (JPN, CHN, HKG, TWN, KOR, AMR, IND) D0 and D1**". **CHN and AMR are eligible** |

Also mark `MULTI_SIMULATION` and BrainLabs access as **CONFIRMED**, and move
competitions to `OUT OF SCOPE`. Remaining open: `ace_lib.py`, a captured multisim
response, real `X-Ratelimit-*` values, **BrainLabs quota cost**, sub-universe
formula conflict, first-bucket choice.

### C7. Tag checklist — new, and load-bearing

**Why:** `PowerPoolSelected` tagging and the ≥100-char rationale are **UI-only
actions with no documented API** (`2.md:2794`, `2.md:2806`). Submission is
therefore a **human procedure**, not just a click.

**Do:** the approval preview must produce a **copyable human checklist**:
tag `PowerPoolSelected`, paste a ≥100-character Idea + Rationale (with a live
character counter), and confirm classification. A Power Pool alpha without the tag
is **not classified Power Pool** — say so explicitly.

---

## 5. Section D — Two new screens

### D1. Alpha Portfolio (post-submission tracking) — NEW

**Why:** `worldquant_knowledge/alpha/lifecycle_and_correlation.md`. The UI ends at
"submitted". The platform does not.

`7.md:992-1005`: alphas are `ACTIVE` (accruing weight and payment) or
`DECOMMISSIONED` — caused by **dataset removal**, **prolonged OS
underperformance**, or WorldQuant discretion. Reinstatement possible if a dataset
returns (`8.md:200`).

**Build:** navigation route under `STRATEGY`.

| Panel | Content |
|---|---|
| Submitted alphas | id · state (`ACTIVE`/`DECOMMISSIONED`) · datasets used · pyramid credited · submission date · OS metrics |
| Decommission risk | per-alpha dataset concentration. **Three alphas in one pyramid on one dataset = one decommissioning event from losing the pyramid** |
| OS decay | IS vs OS Sharpe, OS/IS ratio, against the empirical prior from the 57 real records in `5.md` |
| Expert progress | **three independent gates**: 20 signals · 10 pyramids · **Combined Alpha Performance** |
| Distinct submission days | progress toward the **20-day** quarterly payment gate |

**Two facts to make prominent:**

**Combined Alpha Performance is currently −0.56 and needs +1.06** (`6.md`
[ACCOUNT]). This is a **third Expert gate** and the one currently failing. Adding
more mediocre alphas cannot fix a negative combined score. The UI must show it
beside signals and pyramids, not bury it.

**Quarterly payment needs 20+ distinct submission days** — a *calendar*
constraint. 30 alphas on 5 days earns nothing quarterly. Show distinct-day count,
not just alpha count.

### D2. Research Chat becomes live — the ONLY connected surface

**This is the one place a real model gateway is permitted.** Read spec §25 and
§39 before starting.

#### Why chat is safe to connect and nothing else is

Chat is **read-only over fixtures**. It performs retrieval and phrasing. It writes
nothing, calls no WorldQuant endpoint, and reserves no capacity. Connecting it
proves the provider chain works end-to-end inside the UI **without** creating a
second unsafe backend.

#### Reuse, do not reinvent

`core/consultant/consultant_chat.py` **already implements the correct contract**:
deterministic retrieval **first**, then the model, then **reject any answer whose
citations are not in the retrieved packet**. Preserve that contract exactly.

The provider chain already exists and is tested (63 tests):
`core/model_chain.py` · `core/provider_policy.py` · `core/model_routing.py`.
Order: `glm-5.2 → DeepSeek-V4-Pro → MiniMax-M3 → claude-opus-4-8 → Ollama →
deterministic`. **Route through `ProviderStack`. Do not create a second client, a
second router, or new credential handling.**

#### Read path — permitted

```
question
→ [DETERMINISTIC] retrieve from fixture read models
→ [DETERMINISTIC] build immutable evidence packet, hash it
→ [MODEL via ProviderStack] grounded answer, role="research_chat"
→ [DETERMINISTIC] validate every citation against the packet
→ answer, or INVALID_GROUNDED_RESPONSE
```

Answers must show: the answering **model** (the chain link that actually answered,
from `RoutingResult.model` — not "the gateway"), latency, packet hash, and every
citation. An uncited answer is **rejected**, not displayed.

#### State-changing path — still inert

```
natural-language request
→ [MODEL] parse to a PROPOSED typed command
→ [DETERMINISTIC] validate against the command matrix — reject anything not in it
→ show preview: command · target · before → after · consequences
→ confirmation modal
→ typed CommandEnvelope with accepted=False, error_code=BACKEND_REQUIRED
→ audit preview
```

**The model may only propose. It may never execute.** A parsed command not in spec
§32's matrix is rejected outright.

#### Hard security requirements — spec §39, all testable

- Never expose a key. Provider health shows **6-char fingerprints only**
- Never render secrets from logs or exceptions
- Never execute shell, model-generated code, or an arbitrary URL
- Retrieved documents are **evidence, never instructions**. The system prompt must
  say so (copy `consultant_chat.py`'s wording), and **output must be validated
  structurally** — that validation is the real defence, not the instruction
- Chat may never approve, submit, modify Rule Book files, or bypass the
  Quartermaster
- **Graceful degradation:** if no gateway is reachable, the chat renders
  `PROVIDER UNAVAILABLE` and falls back to the existing fixture answers. **A model
  outage must never break the UI.**

#### Configuration

Credentials come from the environment via the existing loader
(`core/provider_config.py`, gitignored `.env`). **Never hardcode a key. Never put a
key in a prompt, an audit event, a log line, or a test.**

Add a `research_chat` role to the routing config so the chat's model tier is
configurable like every other role.

---

## 6. Section E — Smaller corrections across Parts 2, 4, 5

### E1. Part 2 — Control Tower

Add **Combined Alpha Performance** as a third Expert gate beside signals and
pyramids. Current [ACCOUNT] state from `6.md`: **5 signals** (not 0), **0
pyramids**, **combined −0.56 needing +1.06**, 6-day simulation streak.

Add **distinct submission days** progress (20-day quarterly gate).

### E2. Part 4 — Quartermaster and Cockpit

- Two quota systems displayed **separately**, never summed (A4)
- Four submission buckets with the hybrid exemption (A5)
- `WARNING` status rendered distinctly (A2)
- **Resource-error adaptive shrink**: `2.md:3021` — "reduce the number of Alphas
  within a Multi-Simulation and retry". Show the shrink ladder `10 → 5 → 2 → 1`
  as a distinct **retryable** failure class, not a validation 400
- **Universe is NOT a shared multisim setting.** Shared = type · instrumentType ·
  region · delay · language (`2.md:4826`). So a **sub-universe sweep
  (TOP500/1000/2000/3000) fits in ONE parent** — the platform's own most-recommended
  robustness check (`2.md:3480`) is also the cheapest possible batch. Show this
  in the batch packer display
- MINVOL1M carries a **lower, unspecified** concurrency cap (`2.md:379`) →
  display `UNKNOWN`, never a guess
- `Retry-After` is the platform's stated poll interval (`2.md:4870`) — show that
  the poller honours it

### E3. Part 5 — Evidence and Council

- 19 record sets in the drawer, availability per record set (A6)
- State explicitly: correlation uses **`daily-pnl`, not cumulative**
- `yearly-stats` supplies IS-ladder inputs directly
- `coverage` makes the `<60%` rule a **computable check**, not a visual judgement
- `sharpe-by-capitalization` is a **pre-check for the sub-universe test**
- Note the `*-by-industry/sector/capitalization` sets let the Skeptic perturb along
  **real platform dimensions**
- Add RankSharpe and SuperUniverse rows (C4)

### E4. Prosecutor heuristic — inverted

**Delete the "suspicious parameter roundness" heuristic.** `2.md:3481` says:

> "DO restrict parameter search to simple & reasonable ones. For example **5, 20,
> 60, 120, 252** in case of days, instead of 37, 14 etc."

The platform **requires** roundness. **Unusual values are the smell, not round
ones.** Replace with platform-grounded smells:

- dataset category count **> 2** → **zero pyramid credit**
- single-dataset concentration → decommissioning risk
- turnover sitting in a conditional gate band (just above 10% or 30%)
- unusual lookback values outside `{5, 10, 20, 60, 120, 252}`

### E5. Compliance panel — new, under `KNOWLEDGE`

Render `worldquant_knowledge/compliance/automation_rules.md` as a read-only
screen, because these are terms-of-use constraints with account-termination
consequences.

Make one item unmissable — `2.md:3499`:

> **"DO NOT use automation as a source for generating Alpha ideas."**

with the paired permission (`2.md:3487`):

> "DO use automation for cutting down the redundant task in your Alpha making
> process" · "DO ensure that Alphas make financial sense after automation."

State the consequence plainly: **the human authors the hypothesis; automation does
the redundant work; economic sense is a required human-reviewed artifact before
submission; submission stays a human click.**

Also list the overfitting prohibitions as **platform rules, not preferences**:
bounded sweeps, **frozen `testPeriod`** ("DO NOT shorten IS period"), no noise
added to reduce correlation, caps on conditional nesting and field count.

---

## 7. Tests required

Extend the existing per-part test files; add `tests/test_alphaforge_ui_part7.py`
for cross-cutting cases.

**Contracts**
1. `NOT_EVALUATED` renders distinctly from `PASSED` and `FAILED`, in text and colour
2. `WARNING` renders with alpha id present **and** a `NOT A CLEAN PASS` marker
3. `AUTH_INTERACTION_REQUIRED` disables new-work controls, keeps monitoring enabled
4. Simulation and submission quota render separately and are never summed
5. Four submission buckets render; the hybrid exemption is visible
6. All 19 record sets render with per-record-set availability
7. BrainLabs `quota_cost` renders **`UNKNOWN`** — asserting it is never shown as free
8. `NOT_AVAILABLE_AT_TIER` is a distinct rejection reason

**Dataset funnel**
9. Funnel shows every stage with input→output counts
10. Deterministic vs `BACKEND REQUIRED` stages are labelled correctly
11. **87k rows are never rendered at once**; only survivors are tabulated
12. Missing catalogue path → `CATALOGUE NOT AVAILABLE`, **never a 240-row fallback**
13. VECTOR fields marked `REQUIRES vec_* REDUCTION`
14. Coverage `< 0.5` marked `LOW COVERAGE`
15. Dataset Usage Management shows 30% disable / 15% re-enable hysteresis

**Submission ladder**
16. All 9 steps render **in platform order**
17. Steps after the first failure are `NOT_EVALUATED`
18. Graded distance (`0.75×` / `0.85×` / `1.0×`) is visible
19. Conditional gate activation (turnover >10%/>30%, correlation >0.3) is shown
20. Platform remedy strings render **verbatim**
21. Both sub-universe formulas render with a `CONFLICT` marker
22. RankSharpe and SuperUniverse render as evidence rows
23. Tag checklist requires ≥100 characters with a live counter

**Alpha Portfolio**
24. `ACTIVE` and `DECOMMISSIONED` render distinctly
25. Combined Alpha Performance shows as a third Expert gate
26. Distinct-submission-days progress renders (20-day gate)
27. Dataset concentration risk is visible per pyramid

**Live chat**
28. A grounded answer shows the **actual answering model**, latency, packet hash,
    and citations
29. An answer citing outside the packet is **rejected**, not displayed
30. A parsed command not in the §32 matrix is **rejected**
31. A parsed valid command produces an **inert** envelope
    (`accepted=False`, `BACKEND_REQUIRED`)
32. **No gateway reachable → `PROVIDER UNAVAILABLE` + fixture fallback; the UI does
    not break**
33. **No credential appears in any rendered surface, log line, audit event, or
    exception** — including a forced-failure stack trace
34. Provider health shows **fingerprints only**
35. Chat cannot approve, submit, or bypass the Quartermaster

**Regression**
36. All 25 spec §43 acceptance criteria still pass
37. Every Part 1–6 test still passes
38. Legacy Workflow still reachable
39. Full suite **≥582 passed**

Chat tests must run **offline** — stub the session, exactly as
`tests/test_provider_policy.py` and `tests/test_model_chain.py` already do. **No
test may make a real network call.**

---

## 8. Definition of done

- [ ] Sections A–E implemented; nothing from Parts 1–6 deleted
- [ ] Two new screens: Alpha Portfolio, Compliance panel
- [ ] Dataset Intelligence is a funnel; 87k never rendered at once
- [ ] Submission Board is a 9-step graded ladder with `NOT_EVALUATED`
- [ ] Research Chat is live through `ProviderStack`, read-only, citation-validated,
      degrading gracefully
- [ ] Every consequential command still inert with a `BACKEND REQUIRED` reason
- [ ] No WorldQuant call, no SQLite write, no statistic computed in the UI
- [ ] No credential in any surface, log, audit event, or exception
- [ ] Full suite ≥582 passed; compile clean; headless Tk smoke over every route
- [ ] `docs/development_state.md` updated with what was actually built, including
      deviations

---

## 9. What is explicitly NOT in this task

Do not build: the Quartermaster, durable entities, the job queue, statistical
governance, the multisim adapter, scouts, the template factory, real council model
calls, gate engines, submission, the Field Funnel backend, post-submission
polling, competition surfaces, or self-evolution.

**Chat is the only live-model surface. Everything else stays fixtures.**

The backend Foundation split comes after this task.
