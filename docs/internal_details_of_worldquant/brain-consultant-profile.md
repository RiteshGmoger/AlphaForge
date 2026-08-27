# WorldQuant BRAIN — Consultant Profile Snapshot
**Captured:** July 1–4, 2026 · **Quarter:** 2026-Q3 (Jul 1 – Sep 30, 2026) · **Genius Level:** Gold

*This is the master status file. Companion files: `brain-submission-rules.md` (alpha-type rules & thresholds), `brain-operators-reference.md` (full operator list), `brain-datasets-catalog.md` (dataset index). All four are self-contained — re-upload whichever ones are relevant in a future chat to restore context.*

## Quick takeaways
- **Consultant status confirmed** by your own uploaded docs (not just self-report) — `3.md` is WorldQuant's own Consultant Tutorial.
- Nothing submitted this quarter yet: Pyramid alpha distribution and Osmosis allocation both **zero** across every scope.
- Highest Pyramid multipliers cluster in **Analyst, Fundamental, Model, Other, Sentiment**, especially CHN/AMR columns (several 1.8–2.0x); **Institutions** peaks at 2.0x in CHN·D1 and AMR·D0.
- Real scale of the new access: **82 operators** found in your export (66 base + 16 genius-tier) and **286 datasets / ~87,000 fields** in your dataset index — see the operators/datasets files for detail.
- Expert tier needs **20 signals** and **10 completed pyramids** this quarter — currently 0 and 0.

## Status & Expert-tier progress (2026-Q3)
| Requirement | Current | Gap to Expert |
|---|---|---|
| Signals | 0 | 20 more |
| Pyramids Completed | 0 | 10 more |
| Combined Alpha Performance | pending computation (monthly refresh) | — |
| Combined Selected Alpha Performance | no matching alphas | — |
| Combined Power Pool Alpha Performance | no matching alphas | — |
| Combined Osmosis Performance | no matching alphas | — |

**Tie-breakers:** Operators/Alpha 0 · Operators used 0 · Fields/Alpha 0 · Fields used 0 · Community activity 0 · Max sim streak 2 days
*(Per official docs: `ts_backfill`/`group_backfill` don't count toward the operator tiebreaker metrics.)*

## BRAIN Genius Program — official tier ladder (from `2.md`)
Four levels: **Gold** (default) → **Expert** → **Master** → **Grand Master**. Re-evaluated quarterly, effective first week of the new quarter.

| | Gold | Expert | Master | Grand Master |
|---|---|---|---|---|
| Data field access | 50% | 61% | 78% | 100% |
| Operator access | 45% | 63% | 78% | 100% |
| SuperAlpha pool | own alphas only | + same university | + same country | + all consultants |
| Biometric re-sign-in | every 4 hrs | every 6 hrs | every 12 hrs | every 24 hrs |
| Slots available (of eligible consultants) | 70% | 20% | 8% | 2% |
| Quarterly payment floor | — | — | $2,000 | $8,000 |

Qualification needs 3 things every quarter: minimum **signals**, minimum **pyramids formulated**, minimum **Combined Alpha Performance** (best of: your combined OS Sharpe, your WQ-selected alphas' OS Sharpe, your Power Pool combo OS Sharpe, or Combined Osmosis Performance). Thresholds are announced a quarter in advance. If more consultants clear a level than there are slots, a tiebreaker (sum of ranks: avg/total distinct operators, avg/total distinct fields, max sim streak, community activity) decides who gets in.
Moving down a level can cost you access to data/operators used in old alphas (blocks re-simulating them, but they still work as SuperAlpha components).

## Region / Delay coverage
| Region | Delays available |
|---|---|
| USA | D0, D1 |
| GLB | D1 only (timezone spread — no D0) |
| EUR | D0, D1 |
| ASI | D1 (Max Trade mandatory On) |
| CHN | D0, D1 |
| AMR | D0, D1 |
| IND | D1 |
| MEA | D1 |

Official Genius doc also lists **CHN and IND** as base research regions with **AMR, JPN, HKG, KOR, TW** as additional pyramid-only regions unlocked progressively at higher levels — exact level-by-level mapping wasn't fully clear from the scraped table, worth a live check on the Genius dashboard if it matters for planning.

## Osmosis allocation
Rule: min 3 qualifying scopes · 100,000 points + 10 Alphas per scope · more scopes/Alphas improve score.
All 12 scopes — USA/D1, USA/D0, GLB/D1, EUR/D1, EUR/D0, ASI/D1, CHN/D0, CHN/D1, AMR/D1, AMR/D0, IND/D1, MEA/D1 — currently sit at **0/100,000 points, 0 Alphas**.

## Pyramid theme multipliers
*Transcribed from your screenshot — the dense/populated rows (Analyst, Fundamental, Model, Price Volume, News, Other, Sentiment, Short Interest) are high-confidence; a couple of cells in the sparse rows (Broker, Imbalance, Insiders, Macro, Option, Social Media) varied slightly across independent re-reads, so treat those as approximate.*

| Category | USA·D0 | USA·D1 | GLB·D1 | EUR·D0 | EUR·D1 | ASI·D1 | CHN·D0 | CHN·D1 | AMR·D0 | AMR·D1 | IND·D1 | MEA·D1 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Analyst | 1.8 | 1.2 | 1.5 | 1.6 | 1.4 | 1.5 | 1.9 | 1.8 | 1.9 | 1.7 | 1.5 | 1.5 |
| Broker | – | – | – | – | – | 1.1 | – | – | – | – | – | – |
| Earnings | 1.4 | 1.3 | 1.1 | 1.4 | 1.2 | 1.1 | – | – | 1.9 | 1.4 | 1.2 | 1 |
| Fundamental | 1.6 | 1.1 | 1.5 | 1.3 | 1.1 | 1.1 | 1.9 | 1.8 | 1.9 | 1.8 | 1.3 | 1.6 |
| Imbalance | – | 1 | – | 1 | 1 | 1 | – | – | – | – | 1.1 | 1 |
| Insiders | 1.6 | 1.2 | 1.6 | 1.4 | 1.2 | – | – | – | – | 1.8 | 1.5 | 1.1 |
| Institutions | 1.4 | 1 | 1.2 | 1.5 | 1.1 | 1.2 | – | 2 | 2 | 1.5 | 1 | – |
| Macro | – | 1.1 | 1.1 | – | – | 1 | – | 1.8 | – | 1.5 | 1 | – |
| Model | 1.7 | 1.4 | 1.4 | 1.7 | 1.4 | 1.3 | 1.9 | 1.7 | 1.9 | 1.7 | 1.3 | 1.3 |
| News | 1.7 | 1.2 | 1.3 | 1.6 | 1.4 | 1.3 | 1.8 | 1.8 | 1.9 | 1.7 | 1.4 | – |
| Option | 1.7 | 1.3 | 1.2 | – | – | 1.2 | – | – | – | 1.6 | 1.3 | – |
| Other | 1.8 | 1.5 | 1.5 | 1.7 | 1.6 | 1.5 | 1.9 | 1.9 | 1.9 | 1.8 | 1.5 | – |
| Price Volume | 1.6 | 1.1 | 1 | 1.4 | 1.1 | 1 | 1.6 | 1.5 | 1.6 | 1.4 | 1.1 | 1.2 |
| Risk | 1.2 | 1.2 | 1 | 1.2 | 1 | 1 | – | 1.6 | 1.9 | 1.5 | 1 | – |
| Sentiment | 1.8 | 1.4 | 1.6 | 1.6 | 1.4 | 1.4 | 1.9 | 1.8 | 1.9 | 1.7 | 1.3 | – |
| Short Interest | 1.5 | 1.1 | 1.1 | 1.6 | 1.1 | 1.3 | 1.3 | 1.3 | 1.8 | 1.4 | 1 | – |
| Social Media | 1.5 | 1.1 | 1.1 | 1.1 | 1.2 | 1.2 | – | 1.1 | – | 1.5 | – | – |

(Pyramid *alpha distribution* table uses the same grid but every count is 0 this quarter. Remember: an alpha only earns credit toward its **first 2** pyramids — see `brain-submission-rules.md`.)

## Simulation settings space (updated — see latest screenshot)
| Setting | Current default | Other options seen |
|---|---|---|
| Language | Fast Expression | Python |
| Instrument Type | Equity | — |
| Region | USA | GLB, EUR, ASI, CHN, AMR, IND, MEA |
| Universe | TOP3000 | — |
| Delay | 1 | — |
| Neutralization | Subindustry | None, RAM, Statistical, Crowding Factors, Fast Factors, Slow Factors, Market, Sector, Industry, Slow+Fast Factors |
| Decay | **10** *(updated from 11)* | — |
| Truncation | 0.08 | — |
| Pasteurization | On | Off |
| Unit Handling | Verify | — |
| NaN Handling | On | — |
| Test Period | 1 year, 0 months | — |
| Max Trade | **Off** *(now explicitly set)* | On |
| Max Position | **Off** *(now explicitly set)* | On |

## Reference alpha — Simulation 32 (USA / D1 / TOP3000)
```
ebi = ts_backfill(anl4_ebit_value / (cap + 1), 63);
q = ts_rank(ts_mean(ebi, 63), 252);
t = rank(-ts_zscore(close, 10));
group_rank(q * 1.6 + 1.4 * t, industry)
```
Logic: 63-day-smoothed EBIT/(market cap) yield → ts-ranked over a trailing year → blended 1.6:1.4 with a 10-day price mean-reversion z-score → group-ranked within industry.

**IS aggregate:** Sharpe 1.57 · Turnover 9.39% · Fitness 1.06 · Returns 5.66% · Drawdown 3.20% · Margin 12.05‰
**Risk-neutralized:** Sharpe 1.01 · Fitness 0.38 · Returns 1.76% · Drawdown 3.31% · Margin 3.74‰
**Investability-constrained:** Sharpe 1.56 · Fitness 1.04 · Returns 5.59% · Drawdown 3.15% · Margin 13.62‰

| Year | Sharpe | Turnover | Fitness | Returns | Drawdown | Margin | Long | Short |
|---|---|---|---|---|---|---|---|---|
| 2014 | -0.08 | 9.02% | -0.01 | -0.20% | 2.93% | -0.45‰ | 1452 | 1582 |
| 2015 | 0.12 | 8.68% | 0.02 | 0.30% | 3.20% | 0.70‰ | 1490 | 1581 |
| 2016 | 1.95 | 8.90% | 1.25 | 5.14% | 1.43% | 11.55‰ | 1489 | 1573 |
| 2017 | 1.91 | 8.86% | 1.06 | 3.83% | 1.25% | 8.65‰ | 1463 | 1564 |
| 2018 | -0.22 | 9.21% | -0.05 | -0.61% | 2.04% | -1.32‰ | 1509 | 1535 |
| 2019 | 2.56 | 9.84% | 2.01 | 7.73% | 2.95% | 15.71‰ | 1501 | 1530 |
| 2020 | 2.09 | 9.91% | 1.97 | 11.05% | 2.47% | 22.29‰ | 1491 | 1521 |
| 2021 | 3.14 | 10.13% | 3.35 | 14.25% | 2.30% | 28.13‰ | 1498 | 1574 |
| 2022 | 2.74 | 9.65% | 2.99 | 14.85% | 2.60% | 30.80‰ | 1545 | 1534 |
| 2023 | 0.15 | 9.80% | 0.03 | 0.52% | 3.19% | 1.06‰ | 1542 | 1548 |

Against the actual submission bar (`brain-submission-rules.md`): needs Sharpe > 1.25 (D1) ✅ 1.57 clears it, Fitness > 1 (D1) ✅ 1.06 clears it, Turnover 1–70% ✅ 9.39% clears it — on paper this one is IS-Ladder territory, not just Power-Pool-sized, though the volatile yearly Sharpe (down to -0.22 in 2018) is exactly what the ladder test would stress.

Other sim tabs open at capture time: **Simulation 3, Simulation 4, Simulation 1** — contents not shared yet. Worth sending if you want them factored in.

## Open items — still outstanding
- [ ] Confirm whether 82 operators is the complete set or a partial export (doesn't match the ~139 estimate)
- [ ] Simulation 3 / 4 / 1 contents, if you want them as additional context
- [ ] Spot-check the sparse-row multiplier cells (Broker, Imbalance, Insiders, Macro, Option, Social Media) against the live page
- [ ] Exact level-by-level breakdown of which regions (AMR/JPN/HKG/KOR/TW) unlock at Expert vs. Master vs. Grandmaster, if it matters for planning

---
**Bottom line:** clean quarter, zero submissions anywhere, Consultant status verified against WorldQuant's own docs (not just the dashboard). You now have real numbers to work with — the exact Sharpe/Fitness bars for Regular/ATOM/Power Pool alphas, the full operator list with base/genius tags, and a 286-dataset map. Not building anything until you say go.
