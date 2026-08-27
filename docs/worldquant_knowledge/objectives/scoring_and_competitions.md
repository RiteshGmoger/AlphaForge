# Objectives: Pyramids, Genius, Osmosis, Competitions

## Current account state [ACCOUNT] `6.md` (Aug 2026) — changed since the Foundation

The Foundation was written against a July snapshot showing 0 signals. Current:

| Metric | Foundation assumed | **Actual now** |
|---|---|---|
| Genius level | Gold | Gold |
| Signals | 0 | **5** (15 more to Expert) |
| Pyramids completed | 0 | **0** (10 more to Expert) |
| Combined Alpha Performance | pending | **−0.56** (needs +1.06 to Expert) |
| Max simulation streak | 2 days | **6 days** |
| Operators per Alpha | 0 | 5 |
| Operators used | 0 | 10 |
| Fields per Alpha | 0 | 2.2 |
| Fields used | 0 | 11 |
| Community activity | 0 | 0.3 |

**Two findings that change strategy:**

1. **Combined Alpha Performance is −0.56.** Expert requires +1.06 improvement.
   This is not merely "submit more" — the *quality* of the combined book is
   negative, meaning existing submitted alphas are collectively losing OS. Adding
   more mediocre alphas cannot fix a negative combined score; it needs alphas that
   are **positive and diversifying**.

   The Foundation's objective function ("complete pyramids") is necessary but
   **not sufficient**. There are three independent Expert gates: 20 signals,
   10 pyramids, **and** combined performance. The third is currently the failing
   one and no prior plan modelled it.

2. **Osmosis scope list is larger than documented elsewhere** [ACCOUNT] `6.md`:
   16 scopes including **DEU/D1, DEU/D0, GBR/D1, GBR/D0** — regions absent from
   the Foundation's region table (which listed 8). All at 0/100,000 points.

## Pyramid mechanics [VERIFIED]

- Pyramid = **region × delay × dataset category**
- Completing one = **3+ submitted alphas** in that exact bucket
- An alpha credits only its **first 2** pyramids; spanning >2 categories → **zero**
- Grouping fields never count toward the tally
- Multiplier is **dynamic and updates daily** [VERIFIED] `8.md`:
  > "The multiplier may vary daily, providing you the opportunity to further
  > refine your research."
  > "The multiplier is determined by the **utilization of data of the respective
  > pyramid in all BRAIN Alphas. Lower utilization results in a higher
  > multiplier.**"
  > "Does a pyramid with the lowest multiplier mean it is the most utilized? **Yes**"

**The multiplier is a crowding signal.** High multiplier = under-utilised data =
less crowded = also better for prod correlation. The Pyramid Strategist and the
crowding estimator are measuring the same underlying thing from two directions.

- Multiplier is visible on the Dataset page and per-alpha after simulation
- Theme + Pyramid multipliers combine **additively**:
  `combined = Σ multipliers − count + 1`. 1.5 + 1.9 → **2.4×**, not 2.85×
- **Multipliers change daily → they are live read-model data, not static config.**
  The Foundation's transcribed table is a snapshot and will drift.

## Competitions — OUT OF SCOPE for this project [DECIDED 2026-08-22]

**The user has scoped competitions out.** The project horizon is ~1 month; GAC 2026
submissions close 30 Aug 2026 and the account's consultant start date (a few days
after IQC 2026 ended) makes the "on/after 18 Mar 2026" eligibility ambiguous.
Chasing a competition inside a 1-month build is scope noise.

Recorded below for reference only. **Do not build competition-specific behaviour.**
SPC 2026 (the prompt competition) remains the most architecturally adjacent to
AlphaForge and is worth revisiting after the core system works.

## Competitions — reference only [VERIFIED] `6.md`

### GAC 2026 — Global Alpha Competition
| Fact | Value |
|---|---|
| Eligible alphas | **GLB D1 only** |
| Also eligible until 9 Aug | pure Power Pool in GLB D1 |
| Scoring | **25% IS + 75% OS**, merged performance |
| Tie-breaker | Avg OS Fitness |
| Semi-OS period | fixed **1 year** |
| Stipend minimum | **10 competition submissions** |
| Quota during | unchanged, still 4 |
| Prize pool | $25,000; 1st $3,000 |
| Registration end | 23 Aug 2026 · submissions end 30 Aug 2026 |
| Eligibility | **new consultants only** (consultant on/after 18 Mar 2026) |

> "Since OS carries 75% of the weight and Avg OS Fitness is the tie-breaker,
> **prioritize genuine out-of-sample robustness over IS overfitting.**"
> "it is necessary to diversify... various Datasets and Dataset Categories, Risk
> Neutralizations, Universes. **Avoid using similar expressions across multiple
> Alphas.**"

**Time-sensitive: registration ends 23 Aug 2026, submissions 30 Aug.** Whether
this account qualifies as a "new consultant" is **[OPEN]** and worth checking
immediately — it is a $25k pool with an imminent deadline.

### SPC 2026 — Systematic Prediction Challenge
A **prompt-based** competition. Submit an LLM prompt; the platform runs it daily
and tracks PnL.

| Fact | Value |
|---|---|
| Submit | prompt name, prompt text (≤10,000 chars), model, version, update frequency, weight (0–1), sample output |
| Named models | Claude, GPT, Gemini, DeepSeek, Kimi, Qwen3, GLM, Llama, Minimax, Mistral |
| Output | strict JSON `{"ISIN|MIC": confidence}` , weights −1..1 |
| Token limit | **32k** — exceeding it = "Failed Validation" |
| Limits | ≤50 active prompts; ≤50 prompts/day |
| Coverage advice | ~50 equities per prompt, 500 distinct stocks overall, minimise intersection |
| Temperature | "use the lowest temperature or equivalent reproducibility setting" |

**This is directly adjacent to what AlphaForge already is.** It runs the exact
models already in the provider chain (GLM, DeepSeek, Claude, Minimax all present).
A prompt-portfolio manager is a genuinely new capability worth considering: 50
prompts, versioned, with PnL attribution per prompt. Out of v1 scope but it should
not be discovered late.

### DCC 2026 — Data Creation Challenge
Create **new data fields** via Python + BRAIN API, then build alphas on them.
Requires ≥10 tagged simulations, ≥1 created data field, a Jupyter notebook with
`create_dataframe()`, and a ≤10-slide PDF. **Window 23 Feb – 5 Apr — already
closed for 2026.** Recorded for future editions.

## Alpha tagging [VERIFIED] `2.md:2806`, `6.md`

Tags matter mechanically:
- `PowerPoolSelected` — required or the alpha is not classified Power Pool
- `DCC2026` — competition tagging; "Competition Alphas don't need to be
  submitted, they only need to be tagged"
- Tags are managed in the **Properties section of the UI**, no documented API

**Tags are load-bearing state with no API.** So the Submission Board must produce
a **human checklist** ("tag `PowerPoolSelected`, paste this ≥100-char rationale"),
not just a verdict.

## Region coverage [ACCOUNT] `brain-consultant-profile.md` + `6.md`

USA(D0,D1) · GLB(D1) · EUR(D0,D1) · ASI(D1) · CHN(D0,D1) · AMR(D0,D1) ·
IND(D1) · MEA(D1) — plus **DEU(D0,D1) and GBR(D0,D1)** appearing in the Osmosis
scope list.

Genius level gates access: Gold = 50% data fields / 45% operators; Expert 61%/63%;
Master 78%/78%; Grandmaster 100%/100% [VERIFIED] `2.md:4331`.

**So the 86,995-field catalogue is not all reachable at Gold.** Roughly half.
Field availability is **tier-dependent state**, and a field present in the CSV may
not be simulatable. The Dataset Scout must filter on actual availability, and
"field not available at your tier" is a distinct rejection reason.

Also [VERIFIED] `2.md:4339`: moving *down* a level "can cost you access to
data/operators used in old alphas (blocks re-simulating them, but they still work
as SuperAlpha components)".
