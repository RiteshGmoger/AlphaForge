# Simulation Lifecycle and Polling

## Submit [VERIFIED] `2.md:4801`

```
POST /simulations
→ 201 Created
  Location: /simulations/<simulation id>

→ 400 Bad Request
  { "type": ["\"X\" is not a valid choice."],
    "settings": {"region": ["This field is required."]} }
```

`400` is **field-scoped**: it names the exact property and message. This makes
validation-error triage deterministic — the Error Triage agent can route by
property path without a model.

## Poll [VERIFIED] `2.md:4865`

In progress:
```
GET /simulations/<id>
→ 200 OK
  Retry-After: <seconds>
  { "progress": 0.0-1.0 }
```

**`Retry-After` is the platform stating its preferred poll interval. Honour it.**
Inventing a shorter interval is exactly the "overburden" prohibition in
`compliance/automation_rules.md`.

Complete:
```json
{
  "id": "<simulation id>",
  "parent": "<parent id, if child>",
  "children": ["<child id>", ...],
  "status": "WAITING|SIMULATING|CANCELLED|COMPLETE|WARNING|ERROR|TIMEOUT|FAIL",
  "message": "<error message when status=ERROR>",
  "location": {"property":"regular","line":N,"start":N,"end":N},
  "progress": 0.0-1.0,
  "alpha": "<alpha id — only when COMPLETE or WARNING>"
}
```

## The 8 platform statuses [VERIFIED]

| Status | Meaning | AlphaForge handling |
|---|---|---|
| `WAITING` | queued platform-side | monitor |
| `SIMULATING` | running | monitor, honour `Retry-After` |
| `COMPLETE` | finished, `alpha` id present | fetch evidence |
| `WARNING` | finished **with a platform warning**, `alpha` id present | fetch evidence **and surface the warning** — this is not a clean pass |
| `ERROR` | code error, `message` + `location` present | deterministic syntax triage |
| `TIMEOUT` | platform gave up | retryable |
| `FAIL` | generic failure | classify, likely retryable |
| `CANCELLED` | cancelled | terminal |

**`WARNING` is a first-class state the Foundation under-modelled.** It produces a
usable alpha *and* a platform complaint. It must never render as a clean
`COMPLETE`.

## Cancellation [VERIFIED] `7.md:986`

> "You can click the cancel simulation button that appears after simulating an
> alpha."

Cancellation exists but **only as a UI action** — no documented API. So
AlphaForge's "cancel a submitted job" can only cancel *locally queued* work, not
recall an accepted platform simulation. **[OPEN]** whether an API cancel exists.

This tightens the Foundation's stop semantics: once a job is `SUBMITTED`, the
only honest options are monitor-to-completion or human cancel in the platform UI.

## Two simulation paths [VERIFIED] `2.md:3709-3768`

The corpus documents a second, previously unmodelled execution path.

**Path 1 — BrainLabs simulation (local, fast):**
> "BrainLabs simulation runs your Alpha function **locally on cached data**...
> This is fast and ideal for development, debugging, and **parameter sweeps** —
> but the PnL may differ slightly from the actual simulation environment."

Pipeline: `generate_alpha_matrix` → `generate_alpha_positions` →
`generate_alpha_stats`.

**Path 2 — Actual simulation (remote, accurate):** the API path above.

> "**Recommended workflow: Develop and iterate using BrainLabs simulation (fast
> feedback), then validate your best Alpha with actual simulation before
> submission.**"

**[ACCOUNT] CONFIRMED 2026-08-22: this account HAS BrainLabs access** (a Python
notebook environment).

**Strategic consequence — potentially the largest single finding in this
knowledge base.** WorldQuant's own recommended workflow is to sweep locally and
only spend real simulation quota on validated candidates. If BrainLabs simulation
does not consume daily quota — **still [OPEN]: access is confirmed, quota cost is
NOT** — then the entire sweep engine should run there first, and the real 8x10
multisim capacity is reserved for confirmation only.

**The exact test** (2 minutes, no guessing): note `X-Ratelimit-Remaining` from any
real `POST /simulations`; run one BrainLabs `generate_alpha_stats` locally; submit
another real simulation and read the header again. If the gap is 1, BrainLabs is
free. If 2, it is charged.

That would change the capacity model from "the binding constraint is daily
simulations" to "the binding constraint is submissions", and make the FWER budget
cheaper to satisfy honestly.

It is Python-language-only (`language: PYTHON`), so it does not apply to FASTEXPR
templates without also generating a Python form. **Do not build on this until the
quota question is answered.**
