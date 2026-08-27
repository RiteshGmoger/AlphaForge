# Data: Catalogue Scale, Types, Coverage, and Usage Management

## The real catalogue [ACCOUNT] `~/Downloads/datasets/_index.csv` + 286 CSVs

Measured directly, not estimated:

| Metric | Value |
|---|---|
| Datasets | **286** |
| Total fields | **86,995** |
| Field types | MATRIX 69,607 · VECTOR 15,321 · GROUP 2,052 · SYMBOL 8 · UNIVERSE 7 |
| Coverage | min 0.000 · median 0.892 · max 1.000 |
| Fields with coverage < 0.5 | **6,004** |

Largest datasets: `pv87` (6,666 fields), `analyst_consensus` (3,424), `model77`
(3,256), `option23` (2,591), `analyst15` (2,567), `analyst10` (2,258),
`fundamental28` (2,209), `model264` (2,083).

Per-field CSV schema: `field_id, field_name, type, coverage`.

Also available: `~/Downloads/gac2026_fields/` — 279 GAC-2026-eligible field files.

### Why this breaks the current Dataset Scout design

The Foundation and UI assumed a **240-field** catalogue (the USA/D1/TOP3000
cache) that a cheap model could read in one context window. The real catalogue is
**86,995 fields — roughly 360× larger.**

A single-pass LLM scout over 87k fields is impossible. This is the largest
concrete redesign forced by the new material. The scout must become a
**funnel**:

```
86,995 fields
  → [DETERMINISTIC] filter by region/delay/universe availability
  → [DETERMINISTIC] filter by type (VECTOR needs vec_* reduction first)
  → [DETERMINISTIC] filter by coverage threshold
  → [DETERMINISTIC] filter by pyramid category target
  → [DETERMINISTIC] TF-IDF / embedding rank against hypothesis text  ← SmartSearchEngine
  → ~200 candidate fields
  → [CHEAP MODEL] semantic screen with reasons
  → ~15 shortlist
  → [STRONG MODEL] template design
```

Only the last two steps involve a model. Four of the five filters are pure code,
and each is now specifiable because the CSVs carry `type` and `coverage`.

**86,995 fields is also an embedding-index-sized problem, not a grep-sized one.**
Worth a real vector index over field names/descriptions rather than TF-IDF alone.

## MATRIX vs VECTOR — a hard correctness rule [VERIFIED] `8.md:190`

> "Vector Data are a distinct type of data fields that do not have a fixed size...
> the number of events recorded per day per instrument varies... **all the
> operators on platform are made for matrix input, hence use the matrix operator
> only after using the `vec_` operators to convert the vector data field to matrix
> field.**"

**15,321 of 86,995 fields (17.6%) are VECTOR.** Using one without a `vec_*`
reduction is a guaranteed error. This is a **deterministic pre-simulation
validation rule** the current validator does not have.

Reduction operators: `vec_avg`, `vec_count`, `vec_median`, `vec_sum`, and others.

Worked guidance [VERIFIED] `8.md:196-198`:
- `vec_count(nws12_afterhsz_120_min)` gives news count; **raw turnover can touch
  200%** and "it tends to be necessary to reduce its turnover using decay
  operators before combining"
- `vec_avg(scl15_d1_sentiment)` for sentiment; "turnover around 130%... you need to
  reduce turnover by using `ts_rank` or `ts_decay`"

So: **vector fields carry a known high-turnover hazard**, and the canonical remedy
is a decay/rank wrapper. That is a template-generation rule, not a discovery.

## Coverage as a first-class gate [VERIFIED] `7.md:732`

> "Use visualization to detect abnormal changes in the coverage. Pay attention to
> any low coverage at the beginning of your simulation; it could be better to
> **remove the beginning period with coverage lower than 60% of your final stock
> count**."

With the `coverage` record set (`platform/api_surface.md`) this is now a
**computable deterministic check**, not a visual judgement. 6,004 fields already
have coverage < 0.5 in the catalogue, so pre-filtering on coverage removes a large
class of doomed candidates before any simulation is spent.

Canonical coverage remedies [VERIFIED] `2.md:3484`: `ts_backfill`,
`group_backfill`, `group_extra`.

## Dataset Usage Management — a throttle nobody modelled [VERIFIED] `7.md:806`

> "Dataset Usage Management is a new feature introduced to encourage consultants to
> diversify their use of datasets."

Trigger conditions [VERIFIED] `7.md:797`:
> "The feature applies to consultants who meet **both**:
> - Consultants who have submitted **over 50 Alphas in a specific region**
> - Those whose Alphas in that region use datafields from the **Fundamental
>   dataset category for more than 30% of their submissions**"

Effect [VERIFIED] `7.md:789`:
> "**Temporary disabling of Fundamental datafields for both simulation and
> submission** purposes in the targeted region. A warning message appears during
> simulation and submission stages, indicating that the dataset category is
> "Overused" in that region."

Recovery [VERIFIED] `7.md:779`:
> "Submit more Alphas in the targeted region that don't use the Fundamental dataset
> category. Once their usage of Fundamental datasets **drops below the 15%
> threshold** in that region, the datasets will be automatically re-enabled."

Tracking: `https://platform.worldquantbrain.com/alphas/distribution`

**This is a real platform state that can disable a whole dataset category
mid-campaign.** Consequences:
1. Dataset-category usage share per region becomes **tracked state**, not
   statistics. A new entity.
2. It creates an **asymmetric hysteresis**: disabled at >30%, re-enabled only
   below 15%. Crossing the line costs a long recovery.
3. The Pyramid Strategist must respect it: chasing a Fundamental-heavy
   high-multiplier bucket can lock you out of Fundamental in that region.
4. The warning arrives **during simulation**, so it is a `WARNING`-status signal
   the Error Triage must classify as `PLATFORM_POLICY`, not a code error.
5. Thresholds are stated only for the Fundamental category. Whether other
   categories have limits is **[OPEN]**.

## Dataset decommissioning [VERIFIED] `8.md:200`

> "If you are unable to find Dataset XYZ, it may have been decommissioned...
> Associated Alphas that had utilized this dataset would also show as
> decommissioned... Should the dataset return to the platform, these Alphas may be
> reinstated to active status."

See `alpha/lifecycle_and_correlation.md` — this is why dataset diversity is risk
management.

## Data access constraints [VERIFIED] `8.md:203`

> "BRAIN does not allow the access of the underlying data. You can view the results
> of your simulations that run on the data. But you cannot access the day-wise data
> for each instrument."

Except via BrainLabs, which explicitly provides cached data access
(`2.md:3710`). So local data access exists **only** inside BrainLabs, and any
design that assumes raw field values outside it is wrong.
