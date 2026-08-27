# Multi-Simulation

## Contract [VERIFIED] `2.md:4826`

> "Multiple simulations can be run by posting an **array of length 2..10** of the
> above simulation objects. The user requires the **MULTI_SIMULATION** permission
> to allow multiple simulations. See /authentication to get the user's
> permissions. Also the settings for the simulation must be compatible, they must
> have the **same simulation type, instrument type, region, delay and language**."

> "Consultants can execute up to **8 simultaneous Multi-Simulations**. Each
> Multi-Simulation can contain up to **10 Alphas that run sequentially**, each of
> the 10 Alphas with distinct operators, data fields, and settings." — `2.md:2982`

| Property | Value |
|---|---|
| Array length | **2..10** (outside → 400) |
| Concurrent parents | **8** |
| Children in flight | **80** [DERIVED] |
| Execution within a parent | **SEQUENTIAL** |
| Must match across children | type, instrumentType, region, delay, language |
| May differ | expression, operators, fields, **universe**, decay, truncation, neutralization, pasteurization, testPeriod |
| Permission | `MULTI_SIMULATION` |

Payload:
```json
[ {"type":"REGULAR","settings":{...},"regular":"..."},
  {"type":"REGULAR","settings":{...},"regular":"..."} ]
```

## Parent/child retrieval [VERIFIED] `2.md:4835`

> "Progress of multi-simulations is tracked by a parent simulation object. A child
> simulation is created for each of the multi-simulation objects. The list of
> child simulation ids are available **when the parent simulation is complete**."

> "The details of the child simulations are available at
> `GET /simulations/<child simulation id>`" — `2.md:4879`

Three consequences:
1. `children[]` is **empty until the parent is terminal.** "Parent done, children
   not yet fetched" is a real distinct state, not an error.
2. Each child needs an **individual** GET. A 10-child batch = 1 submit + N parent
   polls + 10 child GETs.
3. **Never flatten a parent to one boolean.** A real outcome:
   `COMPLETE, COMPLETE, ERROR(line 3 col 12), TIMEOUT`.

## Batching consequences for the scheduler

**Universe may differ across children** — this was previously assumed to be a
shared setting. It is not. Confirmed by the official example (`2.md:2990`), where
children differ in *delay*… but delay **is** listed as shared. The article's
example is internally inconsistent with its own rule; the **API reference at
`2.md:4826` is the higher authority**: type, instrumentType, region, delay,
language are shared.

That universe is free is a real capability: **a sub-universe sweep
(TOP500/1000/2000/3000) fits inside ONE parent.** `2.md:3480` explicitly
recommends that sweep. So the single most-recommended robustness check is also
the cheapest possible batch — 1 parent, 4 children, same region/delay.

**Group the queue by `(type, instrumentType, region, delay, language)` and only
then fill parents.** A naive FIFO batcher mixing regions produces mostly
1–2-child parents and wastes the 8 slots.

**Sequential children means throughput ≠ latency.** A 10-child parent takes ~10×
one simulation's wall time. For a fast answer on 2 templates use 2 parents of 1 —
except length must be ≥2, so a single template uses the single-object POST path.
**The batcher needs both paths.**

## Resource errors [VERIFIED] `2.md:3021`

> "Resource Error: If the error "The simulation requires more resources than are
> available" occurs, **reduce the number of Alphas within a Multi-Simulation** and
> retry."

So a resource error is **retryable with a smaller batch** — a distinct failure
class from a validation 400. The batcher needs adaptive shrink: 10 → 5 → 2 → 1.
This was not modelled in the Foundation.

## Quota [VERIFIED] `2.md:4458`

Every **successful** child counts. A 10-child multisim costs **10** simulations.
Reserve `len(batch)`.

## Naming [VERIFIED] `2.md:3016`

> "Naming Alphas: To avoid confusion, name each Alpha."

With up to 10 children per parent, a stable client-side name/correlation id per
child is required to map results back to TemplateCandidates.
