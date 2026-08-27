# WorldQuant Knowledge Base — Verified Platform Facts

**Purpose.** One structured, citable source of WorldQuant platform truth for every
AlphaForge component and every future AI agent. Replaces ad-hoc re-reading of the
raw corpus.

**Status.** Extracted 2026-08-22 from the raw corpus in
`docs/internal_details_of_worldquant/`. Nothing here is inferred or invented.

## Provenance labels — mandatory on every fact

| Label | Meaning | Use |
|---|---|---|
| `[VERIFIED]` | Quoted from WorldQuant's own docs, with `file:line` | Build on it |
| `[ACCOUNT]` | Observed in this consultant's account. True for us, may change | Build on it, re-verify quarterly |
| `[CONFLICT]` | Two official sources disagree. Both values shown | Use the stated preferred value; verify live |
| `[OPEN]` | Not answered anywhere in the corpus | Ask. **Never guess** |
| `[DERIVED]` | Arithmetic from verified facts, derivation shown | Build on it |

**Rule for every agent and engineer: never promote an `[OPEN]` to an assumption.
If a number is missing, the answer is "ask", not "probably".**

## Raw corpus map

| File | Content | Lines |
|---|---|---|
| `2.md` | **WorldQuant official Learn articles + full API reference.** Highest authority | 5,900+ |
| `3.md` | Official Consultant Tutorial | 582 |
| `4.md` | Five consultant profile snapshots (Jul 2026) | 1,469 |
| `5.md` | **57 real alpha records** with expression, settings, yearly stats, OS summary | 2,811 |
| `6.md` | Live account state (Aug 2026) + GAC/SPC/DCC competition rules | 2,021 |
| `7.md` | Research FAQs: technique, improvement, dataset usage management, lifecycle | 1,234 |
| `8.md` | Operator semantics, data semantics, universe/region, themes | 953 |
| `9.md` | Starter/intermediate packs, **full OS test battery**, **BrainLabs Python API**. ~70% overlaps `2.md`; the unique 30% is the Python/BrainLabs API and the OS battery | 2,851 |
| `brain-*.md` | Four compiled reference sheets | ~35k chars |
| `~/Downloads/datasets/` | `_index.csv` + 286 per-dataset CSVs — **86,995 fields** with type + coverage | — |
| `~/Downloads/gac2026_fields/` | 279 GAC-2026-eligible field files | — |
| `labs.md` | **Official BRAIN Labs SDK API reference** + two official notebooks. The `brain` package: field discovery, models, simulation, async polling | 3,774 |

## Sections

| Path | Contains |
|---|---|
| `platform/` | Auth, session, biometric re-auth, API surface, permissions |
| `platform/brainlabs_python.md` | The second execution path: BrainLabs local sim, Python `@alpha`, async submit, dtype traps |
| `platform/brainlabs_sdk.md` | **The `brain` SDK reference.** Measured quota cost, the field-discovery API with `pyramid_multiplier`/`alpha_count`/`turnover` per field, `aggregate_vector_data`, the single-cell import rule, the async polling contract |
| `simulation/` | Lifecycle, settings, multisim, concurrency, polling, resources |
| `errors/` | The 9-step IS status ladder, error catalogue, canonical remedies |
| `alpha/` | Alpha types, submission tests, OS tests, metrics, correlation, lifecycle |
| `data/` | Matrix vs vector, dataset catalogue scale, coverage, usage management |
| `settings/` | Delay, decay, truncation, neutralization, universe/region |
| `operations/` | Quota buckets, rate limits, capacity |
| `objectives/` | Pyramids, Genius, Osmosis, competitions (GAC/SPC/DCC), account state |
| `compliance/` | **Automation rules — read before designing any autonomous behaviour** |

## Read order for a new agent

1. `compliance/automation_rules.md` — what the platform permits. **Non-negotiable.**
2. `operations/quota.md` — what every action costs.
3. `simulation/multisim.md` + `simulation/lifecycle.md` — how work is submitted.
4. `alpha/submission_tests.md` + `errors/is_status_ladder.md` — what passing means.
5. Then whatever your component needs.
