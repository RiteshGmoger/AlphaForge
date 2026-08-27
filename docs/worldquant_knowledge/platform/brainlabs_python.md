# BrainLabs and Python Alphas — the second execution path

[ACCOUNT] **CONFIRMED 2026-08-22: this account has BrainLabs access.**

Source: `9.md:2180-2700` (the fullest treatment in the corpus), plus `2.md:3495`.

## Why this matters more than it looks

WorldQuant documents **two** ways to run an alpha, and **recommends the local one
for parameter sweeps**:

> "**Recommended workflow: Develop and iterate using BrainLabs simulation (fast
> feedback), then validate your best Alpha with actual simulation before
> submission.**" — `9.md:2470`

| | Path 1 — BrainLabs | Path 2 — Actual |
|---|---|---|
| Where | **local**, on cached data | remote API |
| Speed | fast | slower (poll) |
| Accuracy | **approximate** — "PnL may differ slightly" | accurate |
| Use for | "Development, debugging, **parameter sweeps**" | "Final validation, submission" |
| Pipeline | `generate_alpha_matrix` → `generate_alpha_positions` → `generate_alpha_stats` | `brain.simulate(fn, settings)` |
| Daily quota cost | **[OPEN] — UNCONFIRMED** | counted, every successful child |

**The single unanswered question that most affects AlphaForge's architecture:**
does a BrainLabs local simulation consume daily simulation quota?

If it does **not**, the sweep engine belongs there, the real 8×10 multisim capacity
becomes confirmation-only, the binding constraint moves from *daily simulations* to
*submissions*, and the FWER budget gets much cheaper to satisfy honestly.

**PARTIALLY ANSWERED [ACCOUNT] 2026-08-22.** A measured test proved
`brain.simulate()` is **remote and costs exactly 1** rate-limit unit (5000 → 4999).
It proved **nothing** about the local `generate_alpha_*` pipeline, which is a
different code path.

Full measurement and the remaining test are in **`platform/brainlabs_sdk.md` §1**.

**Until the local pipeline is measured, display `quota_cost: UNKNOWN`. Never display
BrainLabs local simulation as free.**

## The Python API [VERIFIED] `9.md:2216-2260`

```python
from brain import Brain, BrainCache
from brain.models import SimulationSettings
from brain.alphas import alpha
import numpy as np, numpy.typing as npt

brain = Brain(raw=True)      # raw=True → native dtypes (float32/int32), as in real sim
cache = BrainCache(brain)    # caches field lookups; pass to every simulation call
```

- `Brain()` defaults: `instrument_type='EQUITY'`, `region='USA'`, `delay=1`,
  `universe='TOP3000'`
- **`raw=True` matters:** without it everything is coerced to float64, which is *not*
  what the real simulation environment uses
- **`BrainCache` must be recreated** when region, delay, or date range changes —
  cached data is tied to those parameters
- **`BrainCache` is simulation-only.** To inspect data use
  `brain.get_data_frame(field)` → shape `(n_dates, n_instruments)`

### The `@alpha` decorator

```python
@alpha(data=["returns", "close"], store=[{"name": "running_mean",
                                          "dims": "i",
                                          "extend": np.float64(0)}])
def my_alpha(data, store) -> npt.NDArray[np.float32]:
    ...
```

`data` declares fields to load; `store` declares state persisted across time steps.

### Four hard correctness rules [VERIFIED] `9.md:2290-2310`

**1. Data arrays are read-only.**
> "The engine marks them as non-writable — attempting to modify them in-place will
> raise a `ValueError`. Always `.copy()` before modifying"

**2. Integer fields cannot hold NaN.** Missing values are the type's **minimum**
(`np.iinfo(np.int32).min` = −2147483648). Correct handling:
```python
from brain import get_missing_value
missing = get_missing_value(data.dtype)
data_float = data.astype(np.float32)
data_float[data == missing] = np.nan
```
**A field like `pv96_acquisition_c_flag` is int32. Treating −2147483648 as a real
value silently corrupts the alpha.**

**3. `store` `extend` values must match dtype exactly.**
> "**Never use bare `np.nan`** — it is Python's float, not `numpy.float64`, and will
> fail the type check. **Never use bare Python literals** like `0` or `0.0`"

Use explicit constructors: `np.float64(0)`, `np.float32(np.nan)`.

**4. When simulating through the platform UI, remove unused imports.**
> "you should remove `from brain import Brain, BrainCache` and
> `from brain.models import SimulationSettings` when simulating through UI" — `9.md:2547`

## Four submission options [VERIFIED] `9.md:2477-2540`

| Option | Call | Note |
|---|---|---|
| A — decorated function | `brain.simulate(fn, settings)` | source extracted automatically; **all helpers/imports must be in the same notebook cell** |
| B — code string | `brain.simulate(code_str, settings)` | for alphas with helper functions that must travel as one unit |
| C — **async** | `await brain.simulate_async(...)` then `await brain.get_simulation_async(id)` | returns `(response, retry_after, alpha_id)`; `retry_after` non-zero while running, `None` when complete |
| D — platform UI | select `Python` in the LANGUAGE dropdown | |

**Option C is directly relevant to AlphaForge**: it is an official async
submit-and-poll API that returns `retry_after` explicitly, which is exactly the
polling contract the Quartermaster needs. If BrainLabs is quota-free, this is also
the cheapest possible sweep executor.

## `SimulationSettings` reference [VERIFIED] `9.md:2560-2600`

| Field | Values | Applies to |
|---|---|---|
| `instrument_type` | `'EQUITY'` | both |
| `region` | `'USA'`, `'EUR'`, `'ASI'` | both |
| `delay` | `0`, `1` | both |
| `universe` | `'TOP3000'`, `'TOP2000'`, `'TOP500'` | both |
| `lookback` | `0, 5, 21, 63…` — **window = lookback + 1** | both |
| `start_date` / `end_date` | `'2020-01-01'` | **BrainLabs only** |
| `neutralization` | `'NONE'`, `'MARKET'`, `'SECTOR'` | both |
| `truncation` | `0.01`, `0.05` | both |
| `decay` | `0, 3, 6, 10` | both |
| `pasteurization` | `'ON'`, `'OFF'` | both |
| `language` | `'PYTHON'` | **actual sim only** |
| `visualization` | `True/False` | **BrainLabs only** |
| `max_position` / `max_trade` | `'ON'`, `'OFF'` | **actual sim only** |

**Two findings:**

1. **`lookback` is a Python-alpha setting with no FASTEXPR equivalent** in the
   documented settings dict, and `window = lookback + 1` — an off-by-one waiting to
   happen.
2. **`start_date`/`end_date` are BrainLabs-only.** So a local sweep can restrict the
   date range, which the remote path cannot. Combined with the prohibition on
   "shortening IS period" (`2.md:3494`), this is a **compliance hazard**: using
   BrainLabs date windows to find a favourable period would be exactly the
   prohibited behaviour. If the sweep engine moves to BrainLabs,
   `start_date`/`end_date` must be **frozen at preregistration** alongside
   `testPeriod`.

## Corporate-action adjustment [VERIFIED] `9.md:2386`

> "The **`returns` field is already split-adjusted.** This adjustment step is needed
> for any **per-share** field — prices (close, open, high, low), per-share
> fundamentals (eps, book_value_ps), and similar."

A raw price series shows a discontinuity at a split date. **Python alphas must
split-adjust per-share fields themselves.** FASTEXPR handles it; Python does not.
This is a real correctness trap for any Python path and belongs in the pre-sim
validator.

## Language parity constraint

BrainLabs is **Python-only**. AlphaForge's Template Factory generates **FASTEXPR**.
So routing sweeps to BrainLabs requires either a FASTEXPR→Python translator (`9.md`
has a section titled "How to translate Fast Expression Alpha into Python Alpha") or
dual generation.

**That is real work, and it should not be undertaken until the quota question is
answered.** If BrainLabs is quota-charged, the whole idea is moot.
