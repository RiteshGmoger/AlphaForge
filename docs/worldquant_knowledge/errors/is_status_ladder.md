# IS Status Ladder — the 9-step submission check

**This is the single most valuable extraction in the knowledge base.** The
Foundation modelled submission as a set of independent thresholds. The platform
actually runs an **ordered 9-step ladder with graded partial credit** and emits a
**canonical remedy** at each step.

## The exact order and messages [VERIFIED] `2.md:3308-3335`

> "When "Check Submission" or "Submit Alpha" button is pressed, tests are
> performed in the order described below. In case Alpha fails any of the tests,
> respective Test Message is displayed."

| # | Condition | Platform's remedy message |
|---|---|---|
| 1 | Fails `checkWeight` | Maximum weight on an instrument > 10% **OR** weight too strongly concentrated **or too few instruments assigned weight** |
| 2 | Fails `CheckCorr` | **Reduce max correlation** |
| 3 | Fails `0.75 × ISLadder` | **Improve Sharpe** |
| 4 | Clears 0.75, fails `0.85 × ISLadder`, turnover > 10% | **Improve Sharpe or reduce turnover** |
| 5 | Clears 0.85, fails `1.0 × ISLadder`, turnover > 30%, correlation > 0.3 | **Improve Sharpe or reduce turnover or reduce correlation** |
| 6 | Fails fitness | **Improve fitness** |
| 7 | D0 alpha fails `checkDelay1Sharpe` | **Alpha better suited for Delay 1** |
| 8 | Fails SubUniverse | **Improve Sharpe in SubUniverse** |
| 9 | Illiquid universes: most-illiquid-50% after-cost Sharpe below cutoff | **Improve alpha performance in top illiquid quantile** |

> "Example: if an Alpha clears criteria 1, 2 and 3 but fails at criteria 4,
> recommendation would be "Improve Sharpe or reduce turnover"."

## Why this reshapes the design

**1. The IS Ladder is graded, not binary.** Steps 3/4/5 test `0.75×`, `0.85×`, and
`1.0×` of the ladder thresholds. So a candidate is not simply pass/fail — it sits
at a **measurable distance from submittable**, and the platform names which of
{Sharpe, turnover, correlation} is binding.

This makes the Submission Board a **gap analysis**, not a verdict:
`"clears 0.85×, needs 1.0×; turnover 34% > 30%, correlation 0.42 > 0.3 → reduce
turnover"`. That is far more actionable than "REJECTED".

**2. Turnover and correlation gates are conditional.** Turnover only matters at
step 4 if `>10%`, at step 5 if `>30%`. Correlation only matters at step 5 if
`>0.3`. A low-turnover alpha bypasses those conditions entirely — which is why
the `<30%` turnover 0.85× discount is so valuable.

**3. Remedies are deterministic.** The mapping failure → remedy is fixed by the
platform. The repair agent needs **no model** to know what to try; it needs a
lookup table. This removes an entire class of LLM guessing.

**4. Order means early failures mask later ones.** Failing weight (step 1) tells
you nothing about correlation or fitness. So the board must display
`FAILED / PASSED / NOT_EVALUATED` — a third state the UI currently lacks.

## Sub-universe formula — the real one [VERIFIED] `2.md:3073`

The Foundation recorded only the TOPXXX form. There are three.

**TOPXXX universes:**
```
subuniverse_sharpe >= 0.75 * sqrt(subuniverse_size / alpha_universe_size) * alpha_sharpe
```

**Non-TOPXXX universes** — fixed ratios:
| Universe | ratio |
|---|---|
| ASI MINVOL1M | 0.295 |
| USA ILLIQUID_MINVOL1M | 0.41 |
| EUR ILLIQUID_MINVOL1M | 0.355 |

**And a second, stricter formulation also appears** at `2.md:3073`:
```
Threshold1 = max(M, sqrt(subUnivSize/largestUnivSize) * N)
             D1: M = 0.065, N = 0.15
             D0: M = 0.1,   N = 0.25
Threshold2 = 0.75 * OriginalSharpe / sqrt(original_universe_size / smaller_universe_size)
RULE: SubuniverseSharpe >= min(Threshold1, Threshold2)
```
[CONFLICT] between the `0.75 × sqrt(...)` form and the `min(Threshold1,
Threshold2)` form. The second is more specific and names delay-dependent
constants, so it is likely the current implementation. **Implement the
`min(...)` form, display both, and verify against a live Check Submission.**

## Additional OS/robustness tests not in the Foundation [VERIFIED] `2.md:3068-3076`

| Test | Rule |
|---|---|
| **RankSharpe** | Sharpe positive **and** rank-Sharpe over past 2y > `max(0.5 × Sharpe, 0.15)`. Rank-Sharpe = Sharpe after `rank` + `power(exp=3)` applied separately to long and short sides, each rescaled |
| **SuperUniv** | Sharpe on the **next larger** standard universe > `0.7 × alpha Sharpe` |

**Both are new.** SuperUniverse is notable: it requires the alpha to survive
*expansion*, not just contraction. The existing cross-region transfer test does
not cover it, and it is cheap to batch — a super-universe child fits in the same
multisim parent as a sub-universe sweep.

## Weight test detail [VERIFIED] `2.md:3234`

> "Too few stocks are assigned weight for significant number of days in a year.
> Note that assigning zero weights to all stocks at the start of the simulation
> does **not** fail this condition, it only applies after the Alpha starts
> assigning weights. **The exact number of minimum stocks varies with the
> simulation universe.**"

> "Alpha weight is too concentrated in any one stock. For example, if one stock
> has 30 percent of all Alpha weight, it will fail this test."

Minimum stock count per universe is **[OPEN]**. The `coverage` record set makes
this checkable pre-submission.

## SuperAlpha turnover exception [VERIFIED] `2.md:3220`

> "Same submission criteria apply for superalphas as alphas, **except turnover.
> 2% <= turnover < 40%**"

Note `< 40%`, not `< 70%`. Out of v1 scope (needs 100+ submissions) but recorded.
