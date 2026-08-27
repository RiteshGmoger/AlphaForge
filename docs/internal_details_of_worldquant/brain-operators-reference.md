# WorldQuant BRAIN — Operator Reference (Consultant)
*Extracted from your `Operators.md` export. 82 operators found, tagged as they appear in your export: **base** (available to every consultant) or **genius** (unlocks at higher Genius levels — per the official BRAIN Genius FAQ, Gold currently has access to ~45% of all operators, rising to 63%/78%/100% at Expert/Master/Grandmaster).*

**⚠️ Count check:** you mentioned ~139 operators total — this export only contains 82 (66 base + 16 genius). Either this export is partial, or 139 was an estimate. If you can re-export the full Operators page (or confirm 82 is actually everything currently listed), I'll update this.

## Arithmetic (16: 15 base, 1 genius)
| Operator | Tag | What it does |
|---|---|---|
| `abs(x)` | base | Absolute value |
| `add(x, y, filter=false)` / `x + y` | base | Element-wise add; `filter=true` treats NaN as 0 |
| `densify(x)` | base | Remaps a sparse grouping field to fewer, contiguous bucket values |
| `divide(x, y)` / `x / y` | base | Division |
| `inverse(x)` | base | `1 / x` |
| `log(x)` | base | Natural log |
| `max(x, y, ...)` | base | Max of ≥2 inputs |
| `min(x, y, ...)` | base | Min of ≥2 inputs |
| `multiply(x, y, ..., filter=false)` / `x * y` | base | Element-wise multiply; `filter=true` treats NaN as 0 |
| `power(x, y)` | base | `x ^ y` |
| `reverse(x)` | base | `-x` |
| `sign(x)` | base | +1 / -1 / 0 (NaN stays NaN) |
| `signed_power(x, y)` | base | `sign(x) * (abs(x) ^ y)` — sign-preserving power |
| `sqrt(x)` | base | Non-negative sqrt (`= power(x, 0.5)`); NaN for x<0 — use `signed_power(x,0.5)` for a signed root |
| `subtract(x, y, filter=false)` / `x - y` | base | Left-to-right subtraction across ≥2 inputs |
| `to_nan(x, value=0, reverse=false)` | **genius** | Converts a specific value to NaN, or NaN to that value if `reverse=true` |

## Logical (11: all base)
| Operator | What it does |
|---|---|
| `and(input1, input2)` | 1 if both true, else 0 |
| `if_else(input1, input2, input3)` | Ternary: `input2` if `input1` true, else `input3` |
| `input1 < input2` | 1 if true, else 0 |
| `input1 <= input2` | 1 if true, else 0 |
| `input1 == input2` | 1 if true, else 0 |
| `input1 > input2` | 1 if true, else 0 |
| `input1 >= input2` | 1 if true, else 0 |
| `input1 != input2` | 1 if true, else 0 |
| `is_nan(input)` | 1 if NaN, else 0 |
| `not(x)` | Logical negation |
| `or(input1, input2)` | 1 if either true, else 0 |

## Time Series (29: 24 base, 5 genius)
| Operator | Tag | What it does |
|---|---|---|
| `days_from_last_change(x)` | base | Days since `x` last changed value |
| `hump(x, hump=0.01)` | base | Limits change magnitude to reduce turnover |
| `jump_decay(x, d, sensitivity=0.5, force=0.1)` | **genius** | Dampens sudden jumps vs. recent stddev |
| `kth_element(x, d, k, ignore="NaN")` | base | K-th value looking back over `d` days |
| `last_diff_value(x, d)` | base | Most recent value of `x` (within `d` days) that differs from today's |
| `ts_arg_max(x, d)` | base | Days since the max of `x` in the last `d` days |
| `ts_arg_min(x, d)` | base | Days since the min of `x` in the last `d` days |
| `ts_av_diff(x, d)` | base | `x - ts_mean(x, d)`, NaN-ignoring |
| `ts_backfill(x, lookback=d, k=1)` | base | Fills NaN with the most recent valid value in the lookback window |
| `ts_corr(x, y, d)` | base | Pearson correlation of x,y over `d` days |
| `ts_count_nans(x, d)` | base | Count of NaNs in the last `d` days |
| `ts_covariance(y, x, d)` | base | Covariance of y,x over `d` days |
| `ts_decay_linear(x, d, dense=false)` | base | Linearly-weighted moving average (smoothing) |
| `ts_delay(x, d)` | base | Value of `x` from `d` days ago |
| `ts_delta(x, d)` | base | `x(t) - x(t-d)` |
| `ts_max(x, d)` | **genius** | Max of `x` over last `d` days |
| `ts_mean(x, d)` | base | Mean of `x` over last `d` days |
| `ts_min(x, d)` | **genius** | Min of `x` over last `d` days |
| `ts_product(x, d)` | base | Product of `x` over last `d` days (geometric compounding) |
| `ts_quantile(x, d, driver="gaussian")` | base | ts_rank transformed via inverse CDF of chosen distribution |
| `ts_rank(x, d, constant=0)` | base | Percentile rank of today's `x` vs. the trailing `d` days |
| `ts_regression(y, x, d, lag=0, rettype=0)` | base | Rolling regression of y on x; `rettype` selects which stat is returned (residual/R²/etc.) |
| `ts_scale(x, d, constant=0)` | base | Rescales `x` to 0–1 over the trailing window, +constant |
| `ts_std_dev(x, d)` | base | Rolling standard deviation |
| `ts_step(1)` | base | Day counter (used as the x-variable in `ts_regression`, e.g. trend slope) |
| `ts_sum(x, d)` | base | Rolling sum |
| `ts_target_tvr_decay(x, lambda_min=0, lambda_max=1, target_tvr=0.1)` | **genius** | Tunes `ts_decay` to hit a target turnover |
| `ts_target_tvr_delta_limit(x, y, lambda_min=0, lambda_max=1, target_tvr=0.1)` | **genius** | Tunes `ts_delta_limit` to hit a target turnover |
| `ts_zscore(x, d)` | base | Z-score of today's `x` vs. trailing `d`-day mean/stddev |

## Cross Sectional (8: 6 base, 2 genius)
| Operator | Tag | What it does |
|---|---|---|
| `normalize(x, useStd=false, limit=0.0)` | base | Subtract cross-sectional mean; optionally divide by stddev; clamp to ±limit |
| `quantile(x, driver=gaussian, sigma=1.0)` | base | Rank + reshape into a chosen distribution (gaussian/cauchy/uniform) to tame outliers |
| `rank(x, rate=2)` | base | Cross-sectional percentile rank, 0–1 |
| `scale(x, scale=1, longscale=1, shortscale=1)` | base | Rescales so total absolute weight = book size; separate long/short scaling |
| `scale_down(x, constant=0)` | **genius** | Maps each day's values proportionally into [0,1], then subtracts `constant` |
| `vector_neut(x, y)` | **genius** | Returns x*, the component of x orthogonal to y |
| `winsorize(x, std=4)` | base | Caps values beyond N standard deviations from the mean |
| `zscore(x)` | base | Cross-sectional z-score |

## Vector (7: 2 base, 5 genius)
*Vector fields hold multiple values per instrument/day (e.g. buzz/holdings vectors) — these collapse them to a single matrix value.*
| Operator | Tag | What it does |
|---|---|---|
| `vec_avg(x)` | base | Mean of the vector's elements |
| `vec_count(x)` | **genius** | Number of elements in the vector |
| `vec_max(x)` | **genius** | Max element |
| `vec_min(x)` | **genius** | Min element |
| `vec_range(x)` | **genius** | Max − min |
| `vec_stddev(x)` | **genius** | Standard deviation of elements |
| `vec_sum(x)` | base | Sum of elements |

## Transformational (2: both base)
| Operator | What it does |
|---|---|
| `bucket(rank(x), range="0,1,0.1", ...)` or `bucket(rank(x), buckets="2,5,6,7,10", ...)` | Splits ranked values into discrete groups for use with `group_*` operators |
| `trade_when(x, y, z)` | Updates the alpha value only when condition `x` is true, holds otherwise, can exit to NaN on a separate condition |

## Group (9: 6 base, 3 genius)
| Operator | Tag | What it does |
|---|---|---|
| `group_backfill(x, group, d, std=4.0)` | base | Fills NaN using a winsorized mean of the group's non-NaN values over `d` days |
| `group_cartesian_product(g1, g2)` | **genius** | Merges two group fields into one (len1×len2 combined buckets) |
| `group_max(x, group)` | **genius** | Max of `x` within each group |
| `group_mean(x, weight, group)` | base | Weighted mean of `x` within each group |
| `group_min(x, group)` | **genius** | Min of `x` within each group |
| `group_neutralize(x, group)` | base | Subtracts the group mean from each value |
| `group_rank(x, group)` | base | Rank within group, 0–1 |
| `group_scale(x, group)` | base | Rescales within group to 0–1 |
| `group_zscore(x, group)` | base | Z-score within group |

## Notes for building alphas
- **Power Pool budget:** ≤8 unique operators total, so favor short chains (e.g. `rank`, `ts_rank`, `group_rank`, `ts_zscore`, `group_neutralize` are cheap, high-value building blocks).
- **ATOM constraint:** grouping fields (`country/exchange/market/sector/industry/subindustry`) don't count as a second dataset — safe to use for neutralization even in a single-dataset alpha.
- **Genius tiebreaker (for Genius-level slot competition, not regular submission):** `ts_backfill` and `group_backfill` are excluded when counting "distinct operators used" — worth knowing since lower avg-operators/alpha is one of the tiebreaker metrics.

---
*See `brain-submission-rules.md` for how these interact with Power Pool / ATOM / Regular Alpha limits, and `brain-consultant-profile.md` for account status.*
