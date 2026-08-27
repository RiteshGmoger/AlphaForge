# API Surface — every documented endpoint

All 8 endpoints documented in `2.md`. **Anything outside this list is undocumented;
using it risks the anti-scraping prohibition** (`compliance/automation_rules.md`).

| Method | Path | Purpose | Source |
|---|---|---|---|
| GET | `/authentication` | Session state, user id, token expiry, **permissions[]** | `2.md:4674` |
| POST | `/authentication` | Basic auth → JWT cookie. May require reCAPTCHA or biometric | `2.md:4708` |
| DELETE | `/authentication` | Invalidate session | `2.md:4752` |
| POST | `/simulations` | Submit one object, or an array of 2..10 | `2.md:4801` |
| GET | `/simulations/<id>` | Poll parent or child | `2.md:4865` |
| GET | `/alphas/<alpha id>` | Alpha detail: type, settings, regular/combo/selection | `2.md:4912` |
| GET | `/alphas/<alpha id>/recordsets` | List available record sets | `2.md:4940` |
| GET | `/alphas/<alpha id>/recordsets/<name>` | Fetch one record set | `2.md:5048` |

## Authentication contract [VERIFIED] `2.md:4674`

```
GET /authentication
→ 204 No Content            (not authenticated)
→ 200 OK {
    "user":  {"id": "<user id>"},
    "token": {"expiry": <seconds>},
    "permissions": ["PERMISSION", "..."]
  }
```

```
POST /authentication
Authorization: Basic <Base64(email:password)>
{ "recaptcha": "<if required>", "expiry": <1..14400> }
→ 201 Created  Set-Cookie: t=<JWT>; httponly; secure
→ 401 Unauthorized {"detail": "<code>"}
→ 401 + {"recaptcha": ["This field is required."]}
→ 401 + Location header   ← biometric flow, needs a browser
```

**`MULTI_SIMULATION` must appear in `permissions[]`** or array submission is
rejected (`2.md:4826`).

**[ACCOUNT] CONFIRMED 2026-08-22: this account HAS multi-simulation.** The user has
run multisims successfully. The 8-parent x 10-child batching design is valid and
unblocked. Startup should still assert the permission and fail loudly if it
disappears (tier changes can revoke access — `2.md:4339`).

## Record sets — 19 available [VERIFIED] `2.md:4940`

```
pnl · sharpe · turnover · daily-pnl · yearly-stats
coverage · coverage-by-industry · coverage-by-sector
average-size-by-industry · average-size-by-sector · average-size-by-capitalization
pnl-by-industry · pnl-by-sector · pnl-by-capitalization
sharpe-by-industry · sharpe-by-sector · sharpe-by-capitalization
average-value-by-industry · average-value-by-sector
```

**This is a significant capability the Foundation did not model.** It assumed
evidence came from simulation metrics plus a PnL series. In reality the platform
provides structured breakdowns by industry, sector, and capitalization.

Direct consequences:
- `daily-pnl` is the **correct** input for correlation work — see
  `alpha/correlation.md`. Cumulative PnL inflates correlation.
- `yearly-stats` supplies the IS Ladder inputs directly; no need to derive them.
- `coverage` and `coverage-by-*` enable a **deterministic** coverage check.
  `7.md:732` recommends removing periods where coverage < 60% of final stock
  count — that is now a computable rule, not a judgement.
- The `*-by-industry`/`sector`/`capitalization` sets let the Skeptic perturb along
  **real platform dimensions** instead of only re-simulating with tweaked
  settings.
- `sharpe-by-capitalization` is the natural pre-check for the sub-universe test
  before spending a submission attempt.

**Cost model:** each record set is a separate GET. A full evidence packet for one
alpha is 1 alpha GET + N record-set GETs. Not free, not quota-charged
(quota counts simulations, not reads) — but rate-limit relevant.

## Not in the API [VERIFIED]

- **No submission endpoint is documented in `2.md`.** Submission is described only
  as a platform-UI action ("Check Submission"/"Submit Alpha" buttons,
  `2.md:3308`). A third-party library references
  `/alphas/{id}/submit`, but that is **not** in the official reference → **[OPEN]**.
  Until verified, AlphaForge prepares a submission packet and the human submits in
  the UI. This makes "submission stays a human click" the *only* verified path,
  not merely a policy choice.
- **No self/prod correlation endpoint.** `2.md:3077` describes "Generate Self
  Correlation" and "Generate Prod Correlation" **buttons** in the Stats tab.
  Prod correlation is consultant-only. → correlation numbers must be
  human-entered or scraped, and scraping is prohibited. **[OPEN]**
- **No properties/tags endpoint.** `PowerPoolSelected` tagging and the ≥100-char
  rationale are UI actions (`2.md:2794`, `2.md:2806`).
- **No dataset/field discovery endpoint in `2.md`.** The existing miner calls
  `/data-fields`, `/data-sets`, `/operators` — those work but are not in this
  reference section. Treat as observed-working, not officially documented.
