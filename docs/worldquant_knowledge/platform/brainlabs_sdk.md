# BRAIN Labs SDK — the `brain` Python package

**Source:** `docs/internal_details_of_worldquant/labs.md` (3,774 lines,
reconstructed from the official BRAIN Labs API reference pages plus two official
notebooks). [ACCOUNT] BrainLabs access confirmed 2026-08-22.

**This file resolves the largest open question in the project and adds a whole
field-discovery API the plan did not know existed.**

---

## 1. RESOLVED: `brain.simulate()` costs 1 rate-limit unit

[ACCOUNT] **Measured directly 2026-08-22** by installing an httpx response hook and
running one real simulation.

```
POST https://api.worldquantbrain.com/simulations
  x-ratelimit-limit:      5000
  x-ratelimit-remaining:  4999
  x-ratelimit-reset:      36652
```

**Conclusions that are proven:**

1. `brain.simulate()` is a **REMOTE** call. It hits the same
   `POST /simulations` endpoint as the FASTEXPR path.
2. One successful `brain.simulate()` consumes exactly **1** rate-limit unit
   (5000 → 4999).
3. **The daily limit for this account is 5000.** The Foundation's hardcoded 5000 was
   a guess that happens to be correct — but it must still be read from the header,
   because it is per-account and can change.
4. `x-ratelimit-reset: 36652` ≈ **10.18 hours** from that response. Do not claim
   more than the server said; the reset behaviour was not independently observed.
5. **Polling GETs to `/simulations/<id>` showed no rate-limit headers.** No evidence
   they consume quota. Not proof they are free.
6. A **local code-validation failure never made an HTTP request** — so malformed
   alphas cost nothing. Useful: validate before submitting and invalid candidates
   are free.

**Conclusions that are NOT proven — do not assume:**

> `brain.simulate()` being remote-and-charged says **nothing** about whether the
> three-step local pipeline (`generate_alpha_matrix` → `generate_alpha_positions` →
> `generate_alpha_stats`) consumes quota.

Those are different code paths. The local pipeline is documented as running "locally
on cached data" (`labs.md:3586`), and the official reference states plainly:

> "**QUOTA COST: NOT SPECIFIED IN CAPTURED DOCUMENTATION**" — `labs.md:3749`

---

## 1b. MEASURED: the local pipeline made ZERO HTTP requests

[ACCOUNT] **Measured 2026-08-22** by hooking `brain.client._client.send` and running
only the local pipeline — `simulate()` was never called.

```
generate_alpha_matrix()    -> matrix done
generate_alpha_positions() -> positions done
generate_alpha_stats()     -> stats done
   sharpe: -8.5 · returns: -4.1591 · drawdown: 41.4973 · turnover: 0.0927

TOTAL HTTP REQUESTS: 0
POST /simulations:   0
```

**A complete local simulation consumed no HTTP request and no simulation quota.**

**Qualification, stated by the operator and worth keeping:** this is the observed
behaviour of *that run*, with a cache that was already populated. A cold cache would
be expected to issue `get_data_frame` **data reads** — which are a different question
from simulation quota, and still unmeasured.

**Confirmed runtime signatures** (from live introspection, not documentation):

```python
simulate(alpha, simulation_settings)
simulate_async(alpha, simulation_settings)
get_simulation_async(simulation_id: str)
generate_alpha_matrix(alpha, simulation_settings, cache=...)
generate_alpha_positions(alpha_matrix, simulation_settings, cache=...)
generate_alpha_stats(position_matrix, simulation_settings, cache=...)
```

Note the first parameter is named **`alpha`**, not `alpha_fn` — consistent with the
documented behaviour of accepting either a decorated function or a source string.

### What this does and does not change

**Does:** WorldQuant's own recommended workflow (`2.md:3768` — "iterate using
BrainLabs simulation, then validate your best Alpha with actual simulation") is now
confirmed to be quota-free on the iteration side.

**Does NOT change the binding constraint.** Measured quota is **5000
simulations/day** against a **4 submissions/day** ceiling. At 10 children per parent
that is ~500 parents/day. **Simulation quota was never the scarce resource** —
submissions and wall-clock are. So a free local path is a *useful accelerator*, not
a structural necessity.

**Two hard limits on using it:**

1. **Local results are approximate.** `labs.md:3586` — "the PnL may differ slightly
   from the actual simulation environment." Local output may rank and screen. It may
   **never** serve as submission evidence. Every evidence packet must record
   `simulation_path`, and a gate must refuse to promote a candidate whose only
   evidence is local.

2. **The local pipeline is Python-only.** `generate_alpha_matrix(alpha, ...)` takes a
   decorated function. **This is independent of the FASTEXPR question in §2b** — even
   if `simulate()` accepts a FASTEXPR string, that is the *remote* path. Free local
   sweeps require Python alphas regardless.

**And a statistical warning that matters more than the speedup:** free compute does
**not** make selection bias free. If 10,000 candidates are screened locally and the
best 10 go remote, the true trial count is **10,000**. DSR and the FWER budget
require the true count, so **local trials must consume statistical budget exactly
like remote ones**. Cheap compute raises the multiple-testing danger; it does not
lower it. See `errors/is_status_ladder.md` and `FOUNDATION.md` Part 10.

---

## 2. Field discovery API — this changes the Field Funnel entirely

The plan assumed the funnel filters a static 86,995-row CSV export in Python. **The
SDK does server-side filtered, paginated field discovery** with richer metadata than
the CSVs carry.

```python
def get_data_fields(
    self, instrument_type=Unset, region=Unset, delay=Unset, universe=Unset,
    category=Unset, subcategory=Unset, data_set=Unset,
    search=Unset, limit=Unset, offset=Unset, order=Unset
) -> PaginatedDataFieldList
```
— `labs.md:202`. `limit` defaults to 50; `results` + `count` for paging.

### The `DataField` model — six metadata fields the CSVs do not have

[VERIFIED] `labs.md:793`:

| Field | Type | Why it matters |
|---|---|---|
| `id`, `description` | str | |
| `dataset`, `category`, `subcategory` | `DataSummary` | **server-side pyramid-category filtering** |
| `type` | str | MATRIX / VECTOR / GROUP — the vec_* rule |
| `region`, `delay`, `universe` | | availability, per field |
| `coverage` | float | the coverage gate |
| **`turnover`** | float | **NEW — per-field turnover before you simulate** |
| **`user_count`** | int | **NEW — how many users touch this field** |
| **`alpha_count`** | int | **NEW — how many alphas use it** |
| **`pyramid_multiplier`** | float | **NEW — the live multiplier, per field** |
| **`themes`** | `List[Theme]` | **NEW — `Theme(id, name, multiplier)`** |

### Four consequences, each significant

**1. `pyramid_multiplier` is available per field, live.** The plan treated the
multiplier as a transcribed table that drifts daily (`8.md`) and required a separate
Pyramid Strategist lookup. It is **an attribute of every data field**, fetched with
the field. The Pyramid Strategist becomes a *sort key*, not a subsystem.

**2. `user_count` and `alpha_count` are a direct crowding measurement.** The plan
had a `CrowdingEstimator` inferring crowding from expression similarity. The platform
publishes **how many users and alphas already use each field**. That is a far better
signal than structural similarity, and it is free.

This also confirms the mechanism behind `8.md`: "Lower utilization results in a
higher multiplier." So `pyramid_multiplier` and `alpha_count` are two views of one
quantity — and both are now readable.

**3. `turnover` per field, pre-simulation.** Turnover gates the IS ladder at 10% and
30% (`errors/is_status_ladder.md`) and vector fields are known to run 130–200%
(`8.md:196`). Knowing a field's turnover **before** building on it removes a class of
doomed candidates from the funnel with no simulation spend.

**4. Filtering happens server-side.** `region`/`delay`/`universe`/`category`/
`subcategory`/`data_set`/`search` are query parameters. The funnel's first four
deterministic stages become **API parameters**, not local passes over 87k rows. The
CSVs become an offline cache, not the primary index.

Also: `get_data_field_details(field, ...)` returns `DataFieldDetails` with
per-`(region, delay, universe)` `coverage`, `user_count`, `alpha_count`, `themes`,
`turnover`, `pyramid_multiplier`, **and `brainlabs_url`** (`labs.md:854`).

---

## 3. Vector data: `aggregate_vector_data`

[VERIFIED] `labs.md:3146-3225`. Confirms and operationalises the VECTOR rule.

```python
from brain import operators
operators.aggregate_vector_data(df, operation="mean", exclude_nan=True)
```

Operations: `mean · count · max · min · norm · range · std · sum · ir · powersum ·
percentage · choose`.

Worked example from the docs: `anl14_recvalue` holds **broker recommendation arrays**
(values 1.0–5.0), and `anl14_rec_broker` holds **positionally corresponding broker
IDs**. So vector fields can carry *paired* vectors — the value and its source.

**That is a capability the plan missed entirely:** you can weight recommendations by
broker, or filter to specific brokers, because the correspondence is positional.
A generic `vec_avg` throws that structure away.

---

## 4. Two hard operational constraints on `simulate()`

### 4.1 The single-cell import rule [VERIFIED] `labs.md:3641`

> "`brain.simulate(...)` **reads the entire source cell** that defines the Alpha
> function and ships it to the simulation server. **Only** importing the `alpha`
> module from `brain.alphas` is allowed in the same cell as the `@alpha`-decorated
> function. If other modules such as `from brain import Brain, BrainCache` or
> `from brain.models import SimulationSettings` live in that cell, **the simulation
> will fail.**"

A structural constraint on code generation, not a style note. Any AlphaForge
component that generates a Python alpha for `simulate()` must emit a **cell
containing only** `from brain.alphas import alpha`, the alpha, and its helpers.

**The `.py`-file path avoids this** (`labs.md:3669`): read the file, pass the string.
`brain.simulate(code_str, settings)` accepts a raw source string. **For generated
code, always use the string path** — it sidesteps the cell rule entirely.

### 4.2 The async polling contract [VERIFIED] `labs.md:3697`

```python
simulation_id = await brain.simulate_async(code, settings)
resp, retry_after, alpha_id = await brain.get_simulation_async(simulation_id)
while retry_after:
    await asyncio.sleep(retry_after)
    resp, retry_after, alpha_id = await brain.get_simulation_async(simulation_id)
```

`retry_after` is numeric seconds while running, falsy when complete. **This is the
official polling pattern and it is exactly the contract the Quartermaster needs** —
server-dictated interval, explicit completion signal, `alpha_id` in the same tuple.

The **synchronous** `simulate()`/`get_alpha()` pair hides its polling entirely and
exposes no retry control (`labs.md:3665`). **Prefer the async path** for anything
AlphaForge drives.

---

## 5. The `Client` is plain httpx — injectable and testable

[VERIFIED] `labs.md:303`. `brain.client.Client` wraps `httpx.Client` with
`base_url · cookies · headers · timeout · verify_ssl · follow_redirects · httpx_args`,
plus `with_headers()`, `with_cookies()`, `with_timeout()`, `set_httpx_client()`,
`get_httpx_client()`, and async equivalents.

Three consequences:

1. **`set_httpx_client()` makes the SDK testable offline** — inject a stub transport
   exactly as `tests/test_model_chain.py` already does for the model gateways. No
   AlphaForge test needs to touch the network.
2. **`raise_on_unexpected_status` defaults to `False`** — undocumented status codes
   pass through silently. AlphaForge should set it **`True`** and treat
   `errors.UnexpectedStatus` as a distinct failure class.
3. **`timeout` raises `httpx.TimeoutException`**, not `requests.Timeout`. The
   existing `should_escalate` classifier in `core/model_chain.py` keys on `requests`
   exceptions. **A new httpx-aware classifier is needed** for the WorldQuant path.

---

## 6. Session and re-authentication [ACCOUNT]

The user reports **BRAIN Labs requires a second sign-in**. Consistent with
`2.md:4334` (Gold biometric re-auth every 4 hours) and `2.md:4583` (401 + `Location`
header requiring a browser).

`labs.md:3749` confirms the SDK documents **no** auth flow — only generic httpx
`cookies`/`headers` passthrough. So **session establishment is outside the SDK** and
AlphaForge must own it.

Reinforces `AUTH_INTERACTION_REQUIRED` as a first-class state: a long campaign will
hit a human-browser-required 401 on a predictable ~4-hour cycle, and BrainLabs adds a
second, independent session to manage.

---

## 7. Visualisation helpers

Two naming sets appear and **they do not match** (`labs.md:3749`):

- Reference pages: `plot_descriptive_stats · plot_instruments_values ·
  plot_values_distribution · plot_groups_average_values · plot_non_na_counts`
- Notebooks: `plot_distribution · plot_group_statistics · plot_coverage ·
  plot_instrument_values · plot_statistics`

> "**Do not treat the two naming sets as interchangeable without further
> confirmation.**"

Low priority — AlphaForge renders its own charts. Recorded so nobody wires the wrong
names.

---

## 8. Everything still unknown

Straight from `labs.md:3749`, so no one assumes otherwise:

| Unknown | Impact |
|---|---|
| **Local-pipeline quota cost** | **HIGH** — decides where sweeps run (§1) |
| Whether an **expression-based** (FASTEXPR string) simulate entry point exists in the SDK | MEDIUM — decides whether AlphaForge needs a Python translator at all |
| Formal signatures of `simulate`, `simulate_async`, `get_simulation_async`, `get_alpha`, `generate_alpha_*`, `BrainCache`, `SimulationSettings` | MEDIUM — only example usage captured |
| Shape of `alpha_result` / `simulation_response` | MEDIUM — evidence-packet mapping |
| `alpha_id` concrete type | LOW |
| `raw=True` exact effect | LOW — used in every official example, so use it |
| Rate limits on `brain.api.*` data reads | MEDIUM — the funnel will page heavily |
| Whether high-level `Brain` methods have async variants | LOW |
| Enumerated regions/universes/delays | LOW — `get_regions()` etc. return them |

**The second bullet matters more than its rating suggests.** If the SDK can simulate
a **FASTEXPR expression string**, AlphaForge never needs FASTEXPR→Python translation
and the BrainLabs path opens for the existing Template Factory unchanged. The docs
say only that the captured notebooks all simulate Python functions — an
expression-based entry point "may still exist and be entirely UNKNOWN".

---

## 2b. FASTEXPR string simulation — still UNRESOLVED, and the reason matters

[ACCOUNT] Attempted 2026-08-22. **The test was contaminated, not failed.**

The operator's diagnostic HTTP hook recursively wrapped itself
(`diagnostic_send → capture_send → real_send → capture_send → …`), so no trustworthy
server response was produced.

**What is actually established:**

- `brain.simulate("rank(close)", SimulationSettings(language="FASTEXPR", ...))`
  reached the HTTP request path — the call shape was accepted far enough to attempt a
  request.
- Nothing about whether the **server** accepts a bare FASTEXPR string.

**Do NOT record FASTEXPR as unsupported. Do NOT record it as supported.**

**Before retrying: remove/reset the HTTP hook.** A recursive send-wrapper can emit
unbounded requests, which is precisely the "overburden" prohibition in
`compliance/automation_rules.md`. Re-run only with a fresh interpreter and a
non-reentrant hook (set a flag, or wrap the transport once and assert it is not
already wrapped).

**Why this question decides real work:** if the remote `simulate()` accepts a
FASTEXPR string, AlphaForge's existing Template Factory output submits unchanged
through the SDK. If it does not, the SDK path is Python-only and FASTEXPR templates
must keep going through `POST /simulations` directly.

**It does not affect the local pipeline**, which is Python-only either way (§1b).

---

## 2c. Field metadata — CONFIRMED live on the server

[ACCOUNT] **Measured 2026-08-22.** SDK object introspection hit
`RecursionError: maximum recursion depth exceeded in comparison` — an SDK/attrs
introspection problem, not an API problem. So the operator queried the endpoint
directly:

```
GET /data-fields/returns
```

Populated, per `(region, delay, universe)` scope:

| Scope | userCount | alphaCount | pyramidMultiplier | themes |
|---|---|---|---|---|
| `returns` / TOP200 | **37** | **45** | **1.5** | `[]` |
| `returns` / TOP500 | **92** | **131** | **1.5** | — |

**Three confirmations:**

1. **`userCount`, `alphaCount`, and `pyramidMultiplier` are real and populated.** The
   `DataField` model in `labs.md:793` is not aspirational.
2. **They are per-universe, not per-field.** `returns` has 37 users in TOP200 and 92
   in TOP500. So crowding is **scope-specific** — the same field is more crowded in a
   larger universe. Any crowding read must carry its `(region, delay, universe)`
   scope or it is meaningless.
3. **JSON uses camelCase** (`userCount`, `alphaCount`, `pyramidMultiplier`) while the
   SDK model uses snake_case (`user_count`, `alpha_count`, `pyramid_multiplier`).
   Expected for a generated client, but worth knowing when reading raw responses.

**Consequence for the Field Funnel:** these values are reachable **without the SDK**,
via the same authenticated session the existing miner already uses for
`/data-fields`. So the funnel does not depend on resolving the SDK's
`RecursionError` — it can read the REST endpoint directly, exactly as
`data_fetcher/data_field_fetcher.py` does today.

**Still unresolved:** whether the SDK exposes these cleanly once the introspection
issue is worked around, and whether `search=`/`order=` do genuine server-side
filtering at scale (the funnel will page heavily over 86,995 fields).

---

## 3b. Two probe hazards worth recording

Both encountered live, both avoidable, both worth a note in any future probe.

**1. Recursive HTTP hooks.** Wrapping `client._client.send` without a reentrancy
guard produces `capture_send → real_send → capture_send → …`. It corrupts the
measurement and can emit unbounded requests. **Guard the wrapper, or wrap the
transport instead of the method.**

**2. `RecursionError` on SDK introspection.** `dir()`/`inspect` over the attrs-based
models can recurse without bound. Query the REST endpoint directly instead of
introspecting the client — that is what produced the §2c result.

Neither is a platform limitation. Both are measurement-tooling problems that
temporarily looked like platform findings.
