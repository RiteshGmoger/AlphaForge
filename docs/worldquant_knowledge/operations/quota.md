# Quota, Rate Limits, and Capacity

## Two independent quota systems — do not conflate

AlphaForge's Foundation treated "quota" as one number. **There are two, with
different units, sources, and reset behaviour.**

### 1. Simulation quota — the daily compute budget

[VERIFIED] `2.md` — response headers on every `POST /simulations`:

```
X-Ratelimit-Limit      : total daily simulation limit
X-Ratelimit-Remaining  : remaining simulations for the day
X-Ratelimit-Reset      : seconds until the limit resets
```

> "All successful simulations are counted, **including child simulations in
> multi-simulations** and simulations of previously existing Alphas. **Duplicate
> Alphas that you simulate are not removed from the count.**" — `2.md:4458`

> "Simulating the same Alpha on different days consumes your simulation quota,
> even though you do not see Alpha on Alphas page for Today." — `2.md:4461`

> Platform warns "when less than 1,000 simulations remain" — `2.md`

Rules:
- **Read the header. Never hardcode.** The repo's hardcoded 5000 is a guess.
- A 10-child multisim costs **10**, not 1. Reserve `len(batch)`.
- Only **successful** simulations count → release reservation on pre-acceptance
  failure (4xx), keep it after a 201.
- Reset is **EST-midnight based** (`2.md`: "until tomorrow (EST time zone)").
- **[ACCOUNT] MEASURED 2026-08-22: `x-ratelimit-limit: 5000`,
  `x-ratelimit-remaining: 4999` after one simulation, `x-ratelimit-reset: 36652`
  (~10.18h).** So 5000/day for this account, and one simulation costs exactly 1.
  The repo's hardcoded 5000 was a correct guess — but it must still be read from the
  header, because it is per-account and can change. See
  `platform/brainlabs_sdk.md` §1 for the measurement.
- **A local code-validation failure makes no HTTP request** — invalid alphas are
  free. Validate before submitting.
- **Polling GETs showed no rate-limit headers.** No evidence they consume quota; not
  proof they are free.

### 2. Submission quota — the daily output budget

Entirely separate, much smaller, and **bucketed by alpha type**.

| Bucket | Limit | Source |
|---|---|---|
| Alphas per day (standard) | **4** | [VERIFIED] `2.md:424` |
| SuperAlphas per day | **1** | [VERIFIED] `2.md:424` |
| Pure Power Pool per day | **1** | [VERIFIED] `2.md:2789` |
| Pure Power Pool per calendar month | **10**, in one single scope | [VERIFIED] `2.md:2783` |

**Critical exemption** [VERIFIED] `2.md:2790`:

> "Alpha classified as [Power Pool + ATOM] or [Power Pool + Regular] or
> [Power Pool + ATOM + Regular] is **excluded from these two limits**"
>
> "Example of daily submissions: 1 Pure Power Pool Alpha + 1 [Power Pool + ATOM]
> Alpha. **Total: 2 Power Pool-related submissions**"

**This changes the objective function.** A hybrid-classified alpha does not
consume the pure-Power-Pool bucket. Maximising daily submissions means
**targeting hybrid classifications**, which the Foundation did not model at all.

The pure-Power-Pool caps apply only "when consultants cross 3 months since date
of first submitting a Power Pool Alpha" — `2.md:2781`. Before that, standard
4/day applies. This account has **0 submissions this quarter** [ACCOUNT] `6.md`,
so it is pre-3-month: **4/day, no Power Pool sub-cap yet.**

Also: pure Power Pool submissions "must match Power Pool Theme" — `2.md:2793`.

### Quarterly payment gate [VERIFIED] `brain-submission-rules.md:115`

Requires submitting on **20+ distinct days** in the quarter. Range $100–$25,000.

**This is a calendar constraint, not a volume constraint.** 30 alphas on 5 days
earns nothing quarterly; 20 alphas on 20 days qualifies. The scheduler must model
**distinct submission days**, which no prior plan did.

## Concurrency limits [VERIFIED]

| Resource | Limit | Source |
|---|---|---|
| Simultaneous multi-simulations | **8** | `2.md:2982` |
| Children per multisim | **2..10** | `2.md:4826` |
| Children in flight | **80** [DERIVED] | 8 × 10 |
| Concurrent SuperAlpha simulations | **3** | `2.md:204` |
| MINVOL1M concurrency | **fewer than normal, unspecified** | `2.md:379` |

> "Given that the MINVOL1M universe targets 9,000 stocks, each simulation tends to
> take longer. Therefore, **the number of simulations that can be run concurrently
> is less** compared to typical Alpha simulations." — `2.md:379`

MINVOL1M concurrency is unspecified → **[OPEN]**. Treat as a universe-specific
cap discovered by observing `429`/resource errors, never by probing.

## Session and authentication limits [VERIFIED]

| Fact | Value | Source |
|---|---|---|
| Token expiry range | 1–14,400 seconds (max 4h) | `2.md:4708` |
| Biometric re-sign-in, Gold | every **4 hours** | `2.md:4334` |
| Biometric re-sign-in, higher tiers | 6h / 12h / 24h | `2.md:4334` |

> "If you have biometrics sign in enabled, the above request will return with a
> **401** response, as well as a header **location** that you need to access
> through the browser to proceed with the biometric authentication." — `2.md:4583`

**Major operational consequence the Foundation missed:** a long-running
autonomous campaign **will hit a 401 requiring human browser interaction every
4 hours**. This is not a retryable error and not a credential problem.

Requires a distinct state — `AUTH_INTERACTION_REQUIRED` — that pauses new
submissions, keeps monitoring existing ones, and raises a human notification.
Treating it as a generic 401 would trigger useless retries and could look like
abuse.
