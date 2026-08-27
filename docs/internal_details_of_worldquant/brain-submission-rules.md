# WorldQuant BRAIN — Submission Rules & Alpha Types (Consultant)
*Sourced from your uploaded docs: `2.md` (official Learn articles) and `3.md` (Consultant Tutorial). Where the two disagree, both numbers are shown — flagged.*

## Base submission requirements (Regular Alpha)
| Test | Threshold |
|---|---|
| Fitness | > 1.3 (Delay-0) or > 1 (Delay-1) — "at least Average" |
| Sharpe | > 2 (Delay-0) or > 1.25 (Delay-1) |
| Turnover | 1% – 70% |
| Weight | Max weight in any single stock < 10%; enough stocks must carry weight for enough days (min count scales with universe size) |
| Sub-universe test | `subuniverse_sharpe ≥ 0.75 × sqrt(subuniverse_size / alpha_universe_size) × alpha_sharpe` — e.g. TOP3000→TOP1000 check |
| Self-Correlation | < 0.7 PnL correlation to your own prior submissions, OR Sharpe ≥10% higher than the correlated alpha. Measured on a 4-year window (vs. the intersect of PnL periods for the inner comparison) |
| Prod Correlation (consultants only) | < 0.7 vs **all** Alphas in the BRAIN pool (not just your own), OR Sharpe ≥10% higher than the correlated alpha. Exempt for Power Pool Alphas |
| IS Ladder | See table below — required for Regular Alphas, skipped for ATOM/Power Pool |

**Status message check order** (what fires first when you hit Check Submission / Submit): 1) Weight test → 2) Correlation test → 3) Fitness test → 4) Delay-0 alphas also get checked against Delay-1 ("Alpha better suited for Delay 1") → 5) Sub-universe test.

**Sub-universe tips:** avoid size-based multipliers like `rank(-assets)` or `1-rank(cap)`; consider decaying liquid vs. illiquid portions separately, e.g. `ts_decay_linear(signal,5)*rank(volume*close) + ts_decay_linear(signal,10)*(1-rank(volume*close))`.

## IS Ladder Test (full table)
Checked year-by-year from N=2 to N=10 using trailing-N-year IS Sharpe. Fails immediately if any year's Sharpe < FAIL_THRESHOLD; passes immediately if it clears that year's PASS_THRESHOLD; otherwise continues to the next year.

| Years | FAIL_THRESHOLD (D1 / D0) | PASS_THRESHOLD (D1 / D0) |
|---|---|---|
| (constant, all years) | 1.59 / 2.69 | — |
| 2 | — | 2.38 / 3.96 |
| 3 | — | 2.38 / 3.96 |
| 4 | — | 2.38 / 3.96 |
| 5 | — | 2.38 / 3.96 |
| 6 | — | 2.22 / 3.64 |
| 7 | — | 2.06 / 3.33 |
| 8 | — | 1.90 / 3.17 |
| 9 | — | 1.74 / 2.85 |
| 10 | — | 1.59 / 2.69 |

**Turnover discount:** if turnover < 30%, every PASS_THRESHOLD is multiplied by 0.85 before being applied (FAIL_THRESHOLD is untouched).

## Special Alpha Types

### Power Pool Alpha (easiest — start here)
- Sharpe ≥ 1.0
- ≤ 8 unique operators
- ≤ 3 unique data fields (grouping fields don't count: country, industry, subindustry, currency, market, sector, exchange)
- Turnover 1%–70%
- Self-correlation ≤ 0.5 **among your own Power Pool Alphas only** (once an alpha is tagged Power Pool it stays in this pool for self-corr purposes even if untagged later). If >0.5, needs Sharpe ≥10% above the most-correlated one.
- **Region/delay eligibility — sources disagree:** `2.md` says USA Delay-1 only; `3.md` (newer tutorial) says USA, EUR, ASI, GLB, both Delay 0 and 1. Worth a live check before assuming the wider set applies.
- **Exempt from:** Prod Correlation, Self-Correlation-outside-Power-Pool, Fitness threshold, IS Ladder.
- **Submission requirement:** tag `PowerPoolSelected` + a ≥100-character Idea/Rationale description in the Properties section, or it won't be classified as Power Pool.
- There's a separate "Power Pool Leaderboard" (by region/delay) and a Monthly Power Pool Alpha Competition (merged Power-Pool-Combo performance).

### ATOM (single-dataset alpha)
- Uses fields from exactly **1 dataset**. Grouping fields don't count against this: currency, country, exchange, sector, industry, subindustry, market.
- Using `inst_pnl` counts as using the `pv1` dataset — `inst_pnl(<field_from_other_dataset>)` disqualifies it as an ATOM.
- Skips the IS Ladder test entirely. Instead must pass regular IS tests + a flat 2-year average IS Sharpe bar.
- **2-year Sharpe bar — sources disagree:**
  - `2.md` (dedicated "Submission Tests for Single Dataset Alphas" article): Delay-1 ≥ 2.38, Delay-0 ≥ 3.96 (same 0.85 discount applies if turnover < 30%, i.e. effectively ~2.02 / ~3.37).
  - `3.md` (tutorial): shows Delay-1 fail/pass as 1.59/2.08, Delay-0 as 2.69/3.50.
  - The `2.md` numbers exactly match the general IS-Ladder's 2-year PASS_THRESHOLD, which is internally consistent, so they're the more likely-correct figures — but check the live "Check Submission" panel, which literally prints `"2 year Sharpe of <value> is above/below cutoff of <limit>"`.
- Also must clear Prod Correlation < 0.7.
- Rationale: single-dataset alphas are more homogeneous / less prone to overfitting, and are valued highly as SuperAlpha components.

### Regular Alpha
Must pass IS Ladder + Prod Correlation (the two "hard" consultant-only tests). Tips from the tutorial for clearing these:
- Risk-neutralize via Market/Sector/Industry/Subindustry, or Slow/Fast/Slow+Fast/Crowding/Statistical/RAM factor neutralization, or operators `group_neutralize` / `vector_neut` / `regression_neut`.
- Handle missing data with `ts_backfill` / `group_backfill`; smooth noise with `ts_mean` / `ts_decay_linear`.
- Control outliers with `winsorize`, truncation.
- For Prod Correlation specifically: target less-crowded regions (EUR, GLB over USA/ASI), less-used categories (Risk, Insiders) or high-Value-Score fields, small-but-liquid universes (watch overfitting), D0 for fast-reacting ideas, or risk-neutralization to go orthogonal to common factors.

### Pyramid Alpha
- A "pyramid" = **region × delay × dataset category** (e.g. `USA-D1-Analyst`).
- One alpha can belong to multiple pyramids (if it draws fields from multiple categories), but **only the first 2 count** — an alpha spanning >2 pyramids contributes to **zero** pyramid credit (though it still counts for base payment, signal count, etc.). Grouping fields (country/industry/subindustry/currency/market/sector/exchange) never count toward the pyramid tally.
- "Achieving" a pyramid = **3 or more submitted alphas** in that exact region/delay/category bucket.
- Each pyramid has a **Dynamic Multiplier** (visible on the Dataset page and under sim results) — smaller for easy/saturated pyramids, larger for hard/under-filled ones. This is the multiplier table you already had me transcribe.
- **Themes** are separate from Pyramids — a rotating focus area (region/dataset/delay/alpha-type) announced on the Announcements page. Matching an active Theme also multiplies base payment.
- **Combining multipliers:** if both a Theme and a Pyramid multiplier apply to the same alpha, they do **not** multiply together. Formula: `combined = (sum of all applicable multipliers) − (number of multipliers) + 1`. Example: Theme 1.5× + Pyramid 1.9× → combined = 1.5+1.9−2+1 = **2.4×**, not 2.85×.

### SuperAlpha
- Unlocks once you have **100+ active Alpha submissions** (any Genius level, including Gold).
- Built from **10 or more** of your own Regular Alphas via: a **Selection Expression** (which alphas to include — filterable by category, decay, turnover, neutralization, tags; binary include/exclude) and a **Combo Expression** (how to weight/blend them, via `generate_stats()` for daily drawdown/pnl/turnover/long-short counts as weighting inputs).
- Capped at **8,000 operators total** in a SuperAlpha simulation (excess truncated with a warning, not an error).
- Up to **3 SuperAlpha simulations concurrently**; **1 SuperAlpha submission/day** quota (separate from the 4 regular-alpha/day quota).
- Genius level expands whose alphas you can pull into the selection pool: **Gold** = own alphas only · **Expert** = + same-university consultants · **Master** = + same-country consultants · **Grandmaster** = + all consultants globally.
- Quota quirk: each day you submit a SuperAlpha from your own pool earns you a matching day where you're allowed to instead submit one from the expanded pool — but the daily cap stays at 1 either way.

## Region-specific submission tests
| Region | Extra test | Threshold |
|---|---|---|
| GLB | Sub-Geography Sharpe Cutoff | AMER ≥ 1, APAC ≥ 1, EMEA ≥ 1 (all three, independently) |
| ASI | Japan Robustness Sharpe Test | Japan-only Sharpe ≥ 1 (note: uses a different Japan universe than the Visualization Tool's Japan breakdown, so the two numbers can legitimately differ) |

**GLB tips:** AMER → liquidity + earnings signals; APAC → microstructure/price-volume (shorter hours, different regs); EMEA → macro/geopolitical/FX-driven signals.
**ASI/Japan tips:** favor economically-grounded signals (earnings revision persistence, quality/low-risk, liquidity-aware momentum) over pure size tilts; keep single-instrument weight well below 10%; watch sector/industry concentration; moderate turnover via decay.

## Region notes (from the Consultant Tutorial)
| Region | Universe(s) | Delay | Notes |
|---|---|---|---|
| EUR | TOP2500 (largest) | 0, 1 | Economically stable; industry-level neutralization often beats country-level (except non-euro FX-exposed markets like CH/UK) |
| ASI | — | 1 (mandatory Max Trade **On**) | Country-level neutralization advised; keep turnover < 30% unless returns/margin justify more; watch per-country currency units |
| GLB | MINVOL1M (~9,000 stocks, resource-constrained, fewer concurrent sims) or TOP3000 (no resource limit) | **1 only** (no D0 — timezone spread) | Country-level neutralization advised; avoid Slow/Fast/Slow+Fast neutralization in MINVOL1M (very slow sims) — prototype in TOP3000 first, then port |

## Max Trade
Caps daily position changes to a % of the trailing 20-day average volume — reduces transaction-cost drag, especially in illiquid / GLB / ASI names. Turning it On means your alpha is now judged on **Investability-Constrained PnL** rather than the unconstrained curve (Sharpe typically dips slightly, turnover and margin typically improve).

## PnL Realization Horizon / HTVR
- Short-term component: positions predict returns over 1–5 days. Long-term component: 10–20+ days.
- **HTVR (High Turnover) campaign eligibility:** Turnover > 20% AND (Realization Horizon < 20 days OR High-TVR Returns > 75% of total return).
- Match horizon to thesis: momentum/news → short (<10d); fundamental → longer (20–40d) is fine; anything claiming HTVR status needs <20d.
- To shorten horizon: remove the long-horizon component (e.g. subtract a moving average of positions), or lean on faster-changing data (tick, news, options).

## Daily quotas & payment structure
- **4 Alphas/day, 1 SuperAlpha/day** submission quota.
- Base payment (daily, paid monthly) driven by 4 factors: **Quantity** (submissions/day, up to the quota), **Quality** (lower max-correlation, matching active Themes), **Value** (see below), **Self-growth** (improvement vs. your own past performance/volume).
- **Value Factor:** range [0,1], new consultants start at **0.5**; recalculated monthly from the trailing 3 months of submitted-alpha performance, diversity (region/delay/category spread), and originality (vs. the whole BRAIN pool, not just your own alphas).
- **Weight Factor:** uncapped; reflects how much your alphas are actually used in live WQ trading — boosted by working in the major regions (USA/GLB/ASI/EUR).
- **Quarterly Payment:** requires submitting on **20+ distinct days** in the quarter. Range **$100 (min) – $25,000 (max)**; minimum rises to **$2,000 at Master** and **$8,000 at Grandmaster**.
- **Referral:** $200 per successful referral (referred friend becomes a consultant, submits alphas 10+ days, stays active 1+ month). Counts toward Community Activity (a Genius tie-breaker).

---
*See `brain-consultant-profile.md` for your account status, `brain-operators-reference.md` for the full operator list, and `brain-datasets-catalog.md` for the dataset index.*
