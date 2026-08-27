# PF-1 Capability Probe Results

> **SUPERSEDED IN PART — READ THIS FIRST (added 2026-08-22).**
>
> This file records the **Codex-run probe from the local `quant` environment**, where
> the `brain` SDK is not installed. Every Codex result below is therefore
> `UNRESOLVED`/`PARTIAL` for **environmental** reasons — not platform ones.
>
> **The operator subsequently ran the same probe inside the real BRAIN Labs
> environment and got answers.** Those supersede the Codex results here:
>
> | Q | Codex (this file) | **Operator, in BRAIN Labs — authoritative** |
> |---|---|---|
> | Q1 local pipeline quota | UNRESOLVED (no SDK) | **RESOLVED for the observed run: 0 HTTP requests, 0 `POST /simulations`, no quota consumed** |
> | Q2 FASTEXPR string | PARTIAL (could not run) | **STILL UNRESOLVED — the diagnostic hook recursively wrapped itself, so the response is untrustworthy. Not a failed test** |
> | Q3 field metadata | PARTIAL (could not run) | **CONFIRMED live: `GET /data-fields/returns` returns populated `userCount` / `alphaCount` / `pyramidMultiplier`, per universe** |
> | Q4 multisim | not run | **not run — intentionally, costs 2 simulations** |
>
> Full findings, with the runtime signatures, the per-universe crowding numbers, and
> two probe hazards worth avoiding, are in
> **`docs/worldquant_knowledge/platform/brainlabs_sdk.md` §1b, §2b, §2c, §3b.**
>
> **The one durable lesson from this file:** the `brain` SDK exists **only inside the
> BRAIN Labs environment**. It is not importable from the local `quant` env. So any
> AlphaForge component touching the SDK must treat it as an **optional, environment-
> gated dependency** and degrade cleanly when absent — the local dev machine is one of
> those absences.

---

Date: 2026-08-22

Scope: PF-1 questions Q1-Q3 only. Q4 was not run. No Foundation, backend,
control-plane, credential, or `.env` files were modified.

## Execution Guardrails

- The disposable script was created at `tests/_probe_worldquant_capability.py`,
  executed once, and deleted after this report was captured.
- The script installed an `httpx` response hook when the SDK client was
  available. The hook would have recorded method, URL path, status,
  `x-ratelimit-*`, and `Retry-After`, and would have aborted on 403/429.
- The script never called `brain.simulate()`, `brain.simulate_async()`, or any
  multisim endpoint. Q4 was not attempted.
- Credential output was presence/length only. No credential value was printed.

## Q1 — Local Pipeline Quota / HTTP Requests

### What was executed

The probe attempted to import `brain`, construct `Brain(raw=True)`, install the
response hook, and run only the three local calls from PF-1. It did not call
`brain.simulate()`.

### Raw runtime evidence

```text
PF1_PROBE {"python": "/home/ratan/miniconda3/envs/quant/bin/python", ...,
           "q4_called": false}
CREDENTIAL BRAIN_API_KEY {"present": false, "length": 0}
CREDENTIAL WORLDQUANT_API_KEY {"present": false, "length": 0}
CREDENTIAL WQ_API_KEY {"present": false, "length": 0}
CREDENTIAL BRAIN_COOKIE {"present": false, "length": 0}
CREDENTIAL WORLDQUANT_COOKIE {"present": false, "length": 0}
IMPORT_EXCEPTION {"type": "ModuleNotFoundError", "message": "No module named 'brain'"}
```

Requests observed: none. `POST /simulations`, GET paths, rate-limit headers,
and before/after `x-ratelimit-remaining` were not observable because the SDK
could not be imported and the pipeline did not run.

### Conclusion: **UNRESOLVED**

This proves only that the current quant environment cannot execute BrainLabs.
It does not prove that the local pipeline is free or charged. Keep
`quota_cost` as `UNKNOWN`; do not display it as free.

## Q2 — FASTEXPR String Simulation Support

### What was executed

The probe attempted runtime introspection of `Brain.simulate`,
`Brain.simulate_async`, `Brain.get_simulation_async`,
`SimulationSettings.__init__`, the public Brain methods, and construction with
`language="PYTHON"` and `language="FASTEXPR"`. No simulation was submitted.

### Raw runtime evidence

```text
ModuleNotFoundError: No module named 'brain'
```

### Documentation evidence (not runtime proof)

The checked-in reference shows Python decorated-function and raw Python
source-code simulation examples, with `language="PYTHON"`. It does not show a
bare FASTEXPR expression entry point and explicitly leaves expression-based
simulation unknown. Sources: `docs/internal_details_of_worldquant/labs.md`,
`docs/internal_details_of_worldquant/2.md`, and
`docs/worldquant_knowledge/platform/brainlabs_sdk.md`.

### Conclusion: **PARTIAL**

Documentation establishes Python simulation paths only. The requested actual
signatures and FASTEXPR acceptance remain unverified at runtime. Do not decide
whether a FASTEXPR-to-Python translator is required until the SDK is available.

## Q3 — Data-Field Metadata Population

### What was executed

The probe attempted narrow and unfiltered `get_data_fields()` calls, inspected
`turnover`, `user_count`, `alpha_count`, `pyramid_multiplier`, and `themes`,
called `get_data_field_details(field)`, and tested server-side `search=`.

### Raw runtime evidence

```text
ModuleNotFoundError: No module named 'brain'
```

No field request was made. Counts, values, details, and search behavior are
unavailable.

### Documentation evidence (not runtime proof)

The SDK reference documents those five `DataField` attributes as `Unset | value`,
per-configuration details including `brainlabs_url`, and server-side filters,
pagination, and search. Source: `docs/internal_details_of_worldquant/labs.md`
and summary `docs/worldquant_knowledge/platform/brainlabs_sdk.md` §2.

### Conclusion: **PARTIAL**

The schema and query contract are documented, but this run could not establish
whether the account returns populated values or `Unset`. Treat them as unknown
until an authenticated SDK run returns them.

## Q4 Status

**Not run, as required.** No 2-child multisim was submitted, no quota was spent,
and no parent/child JSON was captured.

## Required Follow-Up

Expose the actual BrainLabs SDK and establish its separate authenticated session,
then rerun only Q1-Q3 with the same guardrails. Until then, no Foundation
capability constants should be changed based on these questions.
