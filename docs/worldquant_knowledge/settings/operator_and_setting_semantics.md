# Operator and Setting Semantics

Everything here is a **deterministic template-generation or validation rule**, not
advice. Extracted from `8.md` (operator FAQs) and `2.md`.

## Decay — exact formula [VERIFIED] `8.md:35`

```
Decay = 5:
alpha_modified = (5*alpha[t] + 4*alpha[t-1] + 3*alpha[t-2] + 2*alpha[t-3] + 1*alpha[t-4]) / 15
```
Linearly weighted, denominator = `n(n+1)/2`.

> "Large decays smooth the signal. But **all smoothing leads to some information
> loss** from the signal." — `8.md:40`

Canonical use: **reduce turnover**. This makes decay the first-choice remedy when
the IS ladder reports "reduce turnover" (`errors/is_status_ladder.md` steps 4–5).

## Delay — exact mechanics [VERIFIED] `8.md:28`

- `delay=1`: positions taken **just before market open**; may use data up to the
  previous day
- `delay=0`: positions taken **just before market close**; may use same-day data
- `delay` is in **trading days**, not calendar days [VERIFIED] `8.md:17`
- D0 usually performs better but costs more in transaction cost; D1 has lower cost

## Truncation [VERIFIED] `8.md:65`

> "Say truncate is settled at 10%, when a stock's position moves over 10%, this
> operation would cut its position to 10%."

**Truncation is the direct remedy for the weight test** (IS ladder step 1, 10%
single-stock cap). `7.md:724`: "Use lower truncation value in the settings...
The value 0.1 means the cut off limit is 10% of the book size."

So: weight-test failure → lower truncation. Deterministic, no model needed.

## Pasteurization — two distinct effects [VERIFIED] `8.md:44`, `2.md:3086`

1. Replaces `INF` with `NaN`. `NaN` means **no weight**; `0` still participates in
   decay/neutralization and can become non-zero. **`NaN ≠ 0`** — a real trap.
2. Sets `NaN` for instruments **not in the configured universe**.

> "When Pasteurize = 'On', inputs will be converted to NaN for instruments not in
> the universe... The default Pasteurize setting is 'On'."

> "This feature might be very useful when you are working with **group operators
> that don't imply pasteurization**." — `8.md:50`

## Neutralization [VERIFIED] `brain-consultant-profile.md`, `2.md:1899`

Available: None · RAM · Statistical · Crowding Factors · Fast Factors · Slow
Factors · Slow+Fast Factors · Market · Sector · Industry · Subindustry

> "the turnover of the output alpha is **likely to increase** versus the input one,
> and **more so when neutralizing to the Fast Factors**... using 'Fast Factors' or
> 'Slow + Fast Factors' neutralization would be beneficial in cases where the
> increase in turnover comes with a corresponding increase in Sharpe." — `2.md:1899`

**Neutralization and turnover trade off against each other**, and turnover is
itself gated (1–70%, with conditional gates at 10%/30%). So neutralization choice
is not free — the sweep engine must treat `(neutralization, decay)` as a coupled
pair, not two independent dimensions.

Region guidance [VERIFIED] `brain-submission-rules.md`:
- EUR: industry-level usually beats country-level, except non-euro FX-exposed
  (CH/UK)
- ASI, GLB: country-level advised
- **GLB MINVOL1M: avoid Slow/Fast/Slow+Fast — "very slow sims"**
- Double neutralization via `group_cartesian_product` is possible in multi-country
  regions (EUR/ASI/GLB) [VERIFIED] `2.md:1800`

## Canonical parameter set [VERIFIED] `2.md:3481`

> "DO restrict parameter search to simple & reasonable ones. For example
> **5, 20, 60, 120, 252** in case of days, instead of 37, 14 etc."

**The sweep engine enumerates from `{5, 10, 20, 60, 120, 252}`.** And note this
inverts a heuristic from the Foundation: the Prosecutor was to flag "suspicious
parameter roundness". The platform *requires* roundness. **Unusual values are the
smell, not round ones.**

## Operator facts worth encoding [VERIFIED] `8.md`

| Fact | Rule |
|---|---|
| `adv20 = ts_delay(ts_mean(volume,20),1)` | already delayed; don't re-delay |
| `rank(x)` → uniform 0..1 | removes outliers, prevents weight concentration → a weight-test remedy |
| `ts_moment(x,d,k)`: k=2 variance, k=3 skewness | |
| `ts_delay(close,5)` vs `ts_decay_linear(close,5)` | point-in-past vs time-average — commonly confused |
| `min(x,y)` is **parallel** min across vectors | not a scalar min |
| Conditional `cond ? a : b`, nestable | but `2.md:3493` prohibits "too many if else" |
| `^` is exponentiation | `2.71828 ^ x` for e^x |
| `ts_backfill` / `group_backfill` **don't count** toward operator tie-breaker metrics | free for coverage repair |
| Power Pool operator count **includes repeats**, excludes the two backfills | `2.md:2760` |

## Region-specific correctness trap [VERIFIED] `8.md:242`

> "In CHN region, **-1 × Alpha may not be equal to -Alpha**"

Because of China's 10% symmetric price-limit system. Worked example: `ts_returns(close,5)`
gives Sharpe −6.56, while `-ts_returns(close,5)` gives **+2.71** — not the mirror.

**So sign-flipping as a cheap sweep variant is invalid in CHN.** A generic
"try the negation" mutation would produce a nonsense result there. Region-specific
mutation validity is a real constraint.

## Universe semantics [VERIFIED] `8.md:266`

> "The TOP-N universes are comprised of N stocks of the region with the **highest
> average dollar volume over the past 3 months**."

- TOPSP500 (USA): ~650 instruments, TOP500 + additional S&P500 members → higher
  industry diversification, tolerates higher turnover
- CHN TOP2000U: 2000 instruments, more index-oriented than TOP2000
- GLB MINVOL1M: >9,000 instruments, resource-constrained, slower
- ILLIQUID_MINVOL1M: extra after-cost Sharpe test, ~52.5% of original universe

> "**No single-stock alphas.**" — `8.md:280`. Statistical arbitrage only.

## Turnover [VERIFIED] `7.md:81`

The submission range is 1–70%, but guidance repeatedly targets **<40%**, and
`8.md:40` states "Your final turnover must be <= 40%". [CONFLICT] with the 70%
submission bound — 70% is the hard gate, 40% the practical target, and the 0.85×
IS-ladder discount applies below 30%. Treat 30% as the real optimisation target.

## HTVR / realization horizon [VERIFIED] `brain-submission-rules.md:106`

HTVR eligibility: turnover > 20% **AND** (realization horizon < 20 days OR
high-TVR returns > 75% of total). Match horizon to thesis: momentum/news < 10d;
fundamental 20–40d.
