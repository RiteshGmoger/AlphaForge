# Automation Rules and Platform Compliance

**Read this before designing any autonomous behaviour. These are terms-of-use
constraints, not preferences. Violation risks account termination.**

## Explicit prohibitions [VERIFIED] `2.md:3460-3468`

> "DO NOT engage in spidering, "screen scraping", "database scraping", or any
> other automatic or unauthorized means of accessing, logging-in or registering
> on BRAIN."

> "DO NOT use BRAIN in any manner that could interrupt, damage, disable,
> overburden or impair BRAIN or interfere with any other party's use and
> enjoyment of BRAIN"

> "DO NOT share your Alpha code with any other person."

> "Failure to follow the above rules would result in severe consequences
> including termination and suspension of accounts."

**Consequences for AlphaForge design:**

1. **Use the documented API only.** Never scrape the web platform UI. Every
   AlphaForge call must map to an endpoint in `platform/api_surface.md`.
2. **Never overburden.** Global coordinated backoff, per-gateway concurrency caps,
   and a hard ceiling below `X-Ratelimit-Limit`. Never discover a limit by
   probing it — the limits are documented.
3. **Never send alpha expressions to a third-party service** that could be
   construed as sharing. This directly constrains the LLM design: expressions are
   sent to model gateways as research input. Keep the audit trail; treat gateway
   choice as a compliance decision, not just a cost one.

## Automation IS permitted, with a stated boundary [VERIFIED] `2.md:3487-3499`

> "DO use automation for cutting down the redundant task in your Alpha making
> process"

> "DO ensure that Alphas make financial sense after automation."

> "**DO NOT use automation as a source for generating Alpha ideas.**"

**This is the most important sentence in the corpus for AlphaForge's design.**

WorldQuant explicitly endorses automating *redundant work* and explicitly
prohibits automation as the *source of ideas*.

Read literally, a system where an LLM invents hypotheses and submits the
survivors is on the wrong side of this line. A system where **the human supplies
the hypothesis** and automation handles field screening, template enumeration,
simulation batching, statistical validation, and evidence assembly is squarely on
the permitted side.

**AlphaForge's existing architecture already matches the permitted side** — the
human types the hypothesis, and every gate is deterministic. Three design rules
follow, and they are now compliance requirements rather than preferences:

1. **The human authors the hypothesis.** The Devil's Advocate may critique it and
   the Researcher may propose *variants of a human hypothesis*, but no agent may
   originate a research idea and carry it to submission unsupervised.
2. **Economic sense is a required gate, not advisory.** "Ensure Alphas make
   financial sense after automation" means the Explainer's economic rationale
   must be a **recorded human-reviewed artifact** before submission, not an
   optional narration.
3. **Submission stays a human click.** Already the design. Now also a compliance
   position.

## Overfitting prohibitions [VERIFIED] `2.md:3491-3496`

> "DO NOT over fit your Alpha to enhance performance or to reduce correlation by:
> Trying many different parameters or using too many data fields · Using too many
> if else · Shortening IS period · Filtering or presetting signals"

Direct constraints on the sweep engine:

| Prohibition | AlphaForge constraint |
|---|---|
| "Trying many different parameters" | **Bounded sweep is a platform requirement, not just statistical hygiene.** Caps: ≤12 variants/round, ≤3 rounds, ≤36 per version |
| "Shortening IS period" | **`testPeriod` must be frozen at preregistration.** Varying it to improve results is explicitly prohibited |
| "Using too many data fields" | Reinforces the Power Pool ≤3-field and ATOM 1-dataset targets |
| "Using too many if else" | Template Factory should cap conditional-operator nesting |
| "Filtering or presetting signals" | No post-hoc instrument filtering to rescue a failing alpha |

> "DO NOT incorporate noise in the Alpha to reduce production correlation."

The system must never treat "reduce prod correlation" as an optimisation target
that permits adding meaningless terms.

## Recommended practices worth encoding [VERIFIED] `2.md:3474-3486`

Each of these is a mechanical rule an agent can apply:

- "check if you could explain your Alpha to someone within a minute" → the
  Explainer's rationale has a **length/complexity ceiling**, not a floor
- "restrict parameter search to simple & reasonable ones. For example 5, 20, 60,
  120, 252 in case of days, instead of 37, 14" → **the sweep engine enumerates
  from a canonical lookback set**: `{5, 10, 20, 60, 120, 252}`. Parameter
  roundness is a platform expectation; the Prosecutor's "suspicious roundness"
  heuristic must be inverted — *unusual* values are the smell
- "run simulations with different sub-universe (TOP 500/1000/2000/3000) while
  tuning" → sub-universe sweep is endorsed and reduces universe-fitting
- "check performance stability across sub-universe, super-universe and across
  other regions" → cross-region transfer (already implemented) is a platform
  recommendation
- "ensure coverage by backfilling ... ts_backfill, group_backfill, group_extra"
  → the repair agent has a canonical coverage remedy
- "follow theme in your Alpha research for higher payout" → the Pyramid
  Strategist is doing what the platform recommends
