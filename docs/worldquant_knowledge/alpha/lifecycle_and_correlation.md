# Alpha Lifecycle, Correlation, and Post-Submission States

## Post-submission alpha states [VERIFIED] `7.md:992-1005`

The Foundation ended at "submitted". The platform has a **post-submission
lifecycle** with an involuntary terminal state.

| State | Meaning | Source |
|---|---|---|
| `ACTIVE` | Eligible to accrue weight (and therefore payment) | `7.md:992` |
| `DECOMMISSIONED` | No longer active. **Not reversible by the researcher** | `7.md:998` |

> "Alphas can reflect DECOMMISSIONED status:
> - When the **datasets they utilize are no longer available** on the platform.
>   These Alphas can then no longer be simulated on the platform
> - Due to **prolonged underperformance in the OS period**
> - Any other reason that may arise from time to time as determined by
>   WorldQuant, in its sole discretion" — `7.md:998`

> "Should the dataset return to the platform, these Alphas **may be reinstated** to
> active status." — `8.md:200`

**Consequences:**
1. AlphaForge needs a **post-submission tracking stage**. A submitted alpha is not
   a finished artifact; it is a position that can be revoked.
2. **Dataset decommissioning is a real risk to accumulated work.** The existing
   `data_fetcher/dataset_drift_watchdog.py` becomes load-bearing: a dataset
   disappearing retroactively kills every alpha built on it.
3. This is a **direct argument against dataset concentration**. Three alphas in
   one pyramid built on one dataset = one decommissioning event away from losing
   the whole pyramid. The Pyramid Strategist must weigh dataset diversity as risk
   management, not only as multiplier chasing.
4. "Prolonged underperformance in the OS period" means the existing
   `alpha_quality_monitor` / retirement policy should model *platform-initiated*
   retirement, not just self-initiated.

## Correlation — how it is actually computed [VERIFIED] `2.md:3077`

> "Under the Stats tab of Alpha simulation results, there are the buttons
> **Generate Self Correlation** and **Generate Prod Correlation**. Generate Prod
> Correlation is only available to consultants. Clicking it displays both the
> current Alpha's self-correlation (with up to the 5 most and 5 least correlated
> Alphas in your Alpha pool) and a log-scale histogram of the current Alpha's
> correlation with all Alphas in the pool. **Correlation is based on daily PnL over
> the simulation period.**"

Three facts:
1. **Correlation uses `daily PnL`, not cumulative.** The `daily-pnl` record set is
   the correct input. Using cumulative PnL inflates correlation because both
   series carry a trend.
2. **It is a UI-button action with no documented API.** → self/prod correlation
   values cannot be fetched programmatically. **[OPEN].**
3. Self-correlation returns the **5 most and 5 least** correlated alphas — a
   useful shape for the UI.

Thresholds [VERIFIED] `brain-submission-rules.md`, `2.md:3231`:
- Self-correlation `< 0.7` **or** Sharpe ≥10% higher than the correlated alpha
- Prod correlation `< 0.7` vs the **entire BRAIN pool** (consultant-only)
- Power Pool self-correlation `≤ 0.5` **within the Power Pool only**
- Self-correlation window: 4 years

> "Ideas to clear ... Self-correlation 0.9588 is above cutoff of 0.7 and
> performance not better by 10.0% or more ... The best way to resolve this error is
> to **work on different datasets, use a different operator set and work on
> diverse ideas**." — `7.md:1006`

**Note the platform's own remedy is "diversify", not "add noise"** — and
`2.md:3492` explicitly prohibits adding noise to reduce correlation. So
correlation failure must route to the Pyramid/diversity strategist, never to a
sweep.

## Daily PnL definition [VERIFIED] `2.md:311`

```
daily_PnL = Σ over instruments (position size × daily_return)
daily_return = (today's close / yesterday's close) − 1.0
```

## Alpha data available for evidence [VERIFIED] `2.md:4912`

`GET /alphas/<id>` returns type, settings, and the expression bodies
(`regular` / `combo` / `selection`). Combined with the 19 record sets
(`platform/api_surface.md`) this is the complete evidence surface.

## Real alpha corpus available locally [ACCOUNT] `5.md`

`5.md` contains **57 real alpha records**, each with expression, full simulation
settings, per-year stats (Sharpe/turnover/fitness/returns/drawdown/margin/long
count/short count), OS summary (Sharpe 60/125/250/500, OS/IS ratio, pre-close
Sharpe, pre-close ratio, self-correlation), and grade ("Good", "Regular Alpha").

**This is a genuine asset no plan accounted for.** Uses:
1. **Few-shot examples for the Template Factory** — real expressions with known
   outcomes beat any instruction.
2. **A calibration set** — the existing `confidence_calibration.py` can be
   validated against real IS→OS outcomes instead of waiting to accumulate them.
3. **A fixture upgrade** — the UI's mock data can be replaced with real shapes.
4. **An OS/IS-ratio prior** — measured decay from IS to OS across 57 alphas is a
   real empirical input to the Family Historian's discount.

---

## The full OUT-OF-SAMPLE test battery [VERIFIED] `9.md:1500-1535`, `2.md:4540`

**Newly extracted. This is what happens AFTER you press Submit** — the Foundation
and every prior plan stopped at the IS submission checks. Submission starts OS
testing; it does not end the process.

> "The 'Submit Alpha' button ... is used to **start out-of-sample (OS) testing** for
> Alphas meeting the performance and correlation cutoffs. Only submitted Alphas are
> considered for scoring." — `9.md:836`

| Test | Mandatory | Rule |
|---|---|---|
| **Bias** | **YES** | Detects forward bias. Must generate an **identical set of positions** for the previous business day when run twice at different times |
| **Checkpoint** | **YES** | Runs twice with different EndDates; the overlap between the two PnL files must be **identical** |
| **ISSharpe** | **YES** | Compares the IS PnL distribution against a **zero-mean random walk** |
| **CorrAll** | **YES** | Position, PnL **and trade** correlation against the existing PROD pool. Similar alphas must outperform what they correlate with |
| **Memory Usage** | **YES** | **>6 GB resident memory fails**, and the alpha is **skipped for all other OS tests** |
| **Weight** | **YES** | **Max weight in any one stock < 8% in USA** |
| Drawdown | no | Peak-to-trough for the full OS period (Birthday → EndDate) |
| NewHigh | no | Must reach a first new high after Birthday |
| OSSharpe | no | OS PnL distribution vs a zero-mean random walk |
| ProdDate | no | Date the alpha graduates from OS testing to **Production** |
| RankSharpe | no | See `errors/is_status_ladder.md` |
| SubUniverse / SuperUniv | no | See `errors/is_status_ladder.md` |

### Five consequences the Foundation did not model

**1. The OS weight limit is 8%, not 10%.** IS submission allows `< 10%`
(`brain-submission-rules.md`). OS mandates **`< 8%` in USA** (`9.md:1512`). An alpha
at 9% **passes submission and then fails a mandatory OS test.** The Submission
Board must warn at 8%, not 10% — otherwise it green-lights alphas that are already
doomed.

**2. Determinism is a mandatory platform requirement.** Bias and Checkpoint both
demand **byte-identical reproduction**. Any nondeterminism — a random seed, a
time-dependent branch, an unordered iteration — fails a *mandatory* test. This
elevates AlphaForge's reproducibility discipline from good practice to a platform
gate, and it is a hard argument against ever letting a model choose parameters at
simulation time.

**3. Memory is a real resource limit.** `>6 GB` fails **and skips every other OS
test**. Complex expressions over large universes (MINVOL1M ≈ 9,000 instruments) can
plausibly hit this. A complexity/memory heuristic belongs in the pre-sim gate.

**4. CorrAll checks three correlations, not one.** Position, PnL, **and trade**
correlation against the PROD pool. The `< 0.7` prod-correlation figure the
Foundation recorded is the IS-side check; OS applies a broader battery.

**5. There is a lifecycle beyond ACTIVE.** `Birthday` → OS testing → `ProdDate`
(graduation to Production). Combined with `DECOMMISSIONED`, the real post-submission
state machine is:

```
SUBMITTED → OS_TESTING → (fails mandatory test) → rejected
                       → ProdDate reached → PRODUCTION/ACTIVE
                                          → DECOMMISSIONED
                                             (dataset removed | prolonged OS
                                              underperformance | WQ discretion)
                                          → reinstated (if dataset returns)
```

The Alpha Portfolio screen built in UI Part 7 should track these states, not just
`ACTIVE`/`DECOMMISSIONED`.
