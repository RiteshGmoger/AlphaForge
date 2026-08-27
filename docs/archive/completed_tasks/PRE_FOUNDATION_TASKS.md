# Pre-Foundation Tasks

> **STATUS 2026-08-22: COMPLETE. Both tasks are done. The cut is ready.**
>
> **PF-1** was run twice — by Codex from the local `quant` env (where the `brain` SDK
> is not installed, so everything came back environmental) and by the operator inside
> the real BRAIN Labs environment, which produced the answers.
>
> | Q | Result |
> |---|---|
> | **Q1** local pipeline quota | **RESOLVED** — 0 HTTP requests, 0 `POST /simulations`, no quota for the observed run |
> | **Q2** FASTEXPR string | **UNRESOLVED** — the diagnostic hook recursively wrapped itself. A contaminated measurement, **not** a failed test. Non-blocking |
> | **Q3** field metadata | **CONFIRMED** — `userCount`/`alphaCount`/`pyramidMultiplier` populated live, **per universe** |
> | **Q4** 2-child multisim | **not run, deliberately** — costs 2 of 5000, and B7's first real batch produces the artifact for free |
>
> Findings folded into `worldquant_knowledge/platform/brainlabs_sdk.md` §1b/§2b/§2c/§3b
> and into `CONFIRM.md` §9. Raw Codex report: `docs/PROBE_RESULTS.md` (annotated with
> what superseded it).
>
> **PF-2** is a recorded design decision requiring no work now.
>
> The original task text is kept below for provenance.

---

**Two tasks. Neither is Foundation implementation.** One fetches the last facts that
change B7's design; one records a design addition. After both, the cut is ready.

---

## PF-1 — Capability Probe (task for Codex)

### Why this exists

Four unknowns remain that would otherwise be *guessed* inside B1 and B7. Each is
answerable by a small read-only script. Getting them wrong means building the wrong
capacity model and discovering it after the Quartermaster is written.

The probe is a **throwaway diagnostic**, not a component. It is deleted after it
reports.

### What Codex must produce

`tests/_probe_worldquant_capability.py` — a standalone script, **deleted after the
report is captured**. Modelled on the disposable probes already used in this repo for
the model gateways.

### Rules — non-negotiable

- **Read-only except where explicitly stated.** Exactly **two** real simulations are
  permitted (Q1), and only after the operator confirms.
- **Never print a credential.** Print key length and presence, never the value.
- **Honour `Retry-After`.** Never poll faster than the platform asks.
- **No batch-size probing.** The multisim range is documented as 2..10
  (`2.md:4826`). Do **not** submit 11 to see what happens — that is exactly the
  "overburden" prohibition in `worldquant_knowledge/compliance/automation_rules.md`,
  and it carries account-termination risk.
- **Abort on the first 429 or 403.** Print and stop.
- **Every finding printed with its evidence** — the HTTP status, the header, or the
  exception type. No inference presented as a fact.

### Q1 — Does the BrainLabs *local* pipeline consume quota? **(highest value)**

The measured test on 2026-08-22 proved `brain.simulate()` is remote and costs 1
(5000 → 4999). It proved nothing about the local pipeline — different code path.

```python
# Install an httpx response hook that records EVERY request:
#   method, URL path, status, and any x-ratelimit-* header.
# Then run ONLY the local pipeline. Do NOT call simulate().
alpha_matrix = brain.generate_alpha_matrix(fn, settings, cache)
positions    = brain.generate_alpha_positions(alpha_matrix, settings, cache)
stats        = brain.generate_alpha_stats(positions, settings, cache)
```

**Report:** every request the hook saw. Specifically —
- Did **any** `POST /simulations` occur? (If yes, it is not local.)
- Which `GET` paths occurred? (`get_data_frame` data reads are expected and are a
  *separate* question.)
- Did any response carry `x-ratelimit-*`?

**Then**, to confirm by difference: read `x-ratelimit-remaining` via one cheap
authenticated call, run the local pipeline again, read it again.
**Unchanged → the local pipeline is free.**

**Why it matters:** if free, the sweep engine moves to BrainLabs, real 8×10 multisim
capacity becomes confirmation-only, and the binding constraint shifts from *daily
simulations* to *submissions*. That changes B7's entire capacity model.

### Q2 — Can the SDK simulate a FASTEXPR expression string?

`labs.md:3749` says every captured notebook simulates a Python function, and that an
expression-based entry point "may still exist and be entirely UNKNOWN".

**Do not guess. Introspect:**

```python
import brain, inspect
print(inspect.signature(brain.Brain.simulate))
print(inspect.signature(brain.Brain.simulate_async))
print(inspect.getdoc(brain.Brain.simulate))
print([m for m in dir(brain.Brain) if not m.startswith('_')])
print(inspect.signature(brain.models.SimulationSettings.__init__))
# Does language='FASTEXPR' validate?
```

**Report:** the real signatures, whether `language` accepts `'FASTEXPR'`, and any
method resembling expression simulation.

**Why it matters:** if the SDK can simulate a FASTEXPR string, AlphaForge needs **no
FASTEXPR→Python translator** and the BrainLabs path opens for the existing Template
Factory unchanged. That deletes a large chunk of work — or confirms it is required.

### Q3 — What does the field-discovery API actually return?

`labs.md:793` documents `DataField` with `turnover`, `user_count`, `alpha_count`,
`pyramid_multiplier`, and `themes` — five metadata fields the 286 CSVs do not carry.
**If real, the Field Funnel becomes API-driven and the Pyramid Strategist becomes a
sort key rather than a subsystem.**

```python
page = brain.get_data_fields(region='USA', delay=1, universe='TOP3000',
                             category='analyst', limit=5)
print(page.count)                      # total matching server-side
for f in page.results:
    print(f.id, f.type, f.coverage, f.turnover,
          f.user_count, f.alpha_count, f.pyramid_multiplier,
          [(t.name, t.multiplier) for t in (f.themes or [])])
```

**Report:** whether each attribute is populated or `Unset`; the `count` for a
narrow filter vs no filter; whether `search=` does server-side text matching.

**Also:** `get_data_field_details(field)` — does it return `brainlabs_url`, and are
`coverage`/`alpha_count` per-`(region, delay, universe)`?

### Q4 — Two real simulations, for the artifacts we still lack **(operator must approve)**

Costs **2** of 5000. Only run with explicit approval.

Submit a **2-child multisim** (the documented minimum) via
`POST /simulations` with a JSON array, then:

1. Capture the **full parent JSON** once terminal — especially `children[]`.
2. Capture **one full child JSON**.
3. Capture the complete `x-ratelimit-*` triple from the POST.
4. Confirm remaining drops by **2**, not 1 — proving `worldquant_knowledge/
   operations/quota.md`'s "every successful child counts".
5. Note whether the parent's terminal status is `COMPLETE` or `WARNING`.

**Save the raw JSON** to
`docs/internal_details_of_worldquant/captured_multisim_response.json`.

This closes three long-standing open items at once and gives B7 a real fixture
instead of a hand-written one.

### Deliverable

`docs/PROBE_RESULTS.md` — one section per question, each stating:

- what was executed
- the **raw evidence** (status codes, headers, signatures, exception types)
- the conclusion, labelled `PROVEN` / `PARTIAL` / `UNRESOLVED`
- what remains unknown

Then delete the probe script. Do **not** update `worldquant_knowledge/` — I will fold
the results in, so the provenance chain stays intact.

### What PF-1 is not

Not the Quartermaster. Not the capability profile module. Not a permanent client. No
`core/` file is created or modified. No test is added to the suite. The full suite
must still report **585 passed** afterwards.

---

## PF-2 — Agent Lessons Ledger (design addition, recorded not built)

### The idea, as raised

> "one AI controls every AI and says what was wrong once and why it was wrong —
> like a file for each"

### Verdict: the mechanism is right, the controller is wrong

**Keep:** a per-agent record of *what it got wrong and why*, so the same mistake is
not repeated. That is genuinely valuable and cheap.

**Reject:** an AI that supervises other AIs. That is the Meta-Judge already rejected
in `FOUNDATION.md` Part 7.1 — infinite regress, and it puts a model in a supervisory
position over the deterministic gates that are supposed to be authoritative.

**The good version is deterministic.** A ledger, not a supervisor.

### Most of it already exists

Three modules exist and **nothing drives them**:

| Module | Currently | Under PF-2 |
|---|---|---|
| `memory_bank/1_10_mistake_tracker.py` | failure taxonomy, unused | receives every agent error, classified |
| `memory_bank/lessons_learned.py` | pattern extraction over Trial Records | extended to agent-scope patterns |
| `memory_bank/prompt_memory.py` | tracks which prompts produced winners | closes the loop: lesson → prompt change |

So this is **wiring**, not new machinery — which is why it belongs in B4 (entities
and queue own the record) and B8 (agents emit into it), not as its own part.

### The contract

One append-only ledger, one row per agent mistake:

```
agent_name · agent_version · model_identity (or "deterministic")
evidence_packet_hash            ← what it was looking at
what_it_claimed                 ← its output
what_was_actually_true          ← the deterministic ground truth
who_caught_it                   ← the gate/test that disagreed
category                        ← SCHEMA | UNGROUNDED | WRONG_VALUE
                                  | MISSED_CONSTRAINT | OVERCONFIDENT
                                  | PLATFORM_RULE_VIOLATION
detected_at · prompt_config_version
```

### Two rules that make it honest

**1. A "mistake" is only recorded when deterministic evidence contradicts the
agent.** Not when a human disagrees, not when another model disagrees. Otherwise the
ledger fills with opinion, and disagreement between models is *signal*, not error
(`FOUNDATION.md` Part 8.4).

**2. The ledger is read as context, never as an instruction.** A prior lesson enters
the evidence packet as untrusted data with the same delimiters as any other retrieved
text (`worldquant_knowledge/compliance/automation_rules.md`). Otherwise it becomes a
self-reinforcing injection channel — an agent's own past output steering its future
output with no external check.

### Where it earns its keep

- **The Prosecutor** gets a real corpus: "this agent has claimed novelty 4 times and
  been contradicted by the Devil's Advocate 3 times."
- **`confidence_calibration.py`** gets per-agent Brier scores instead of one global
  number — and can be seeded from the **57 real alpha records** in `5.md`.
- **`prompt_memory.py`** closes the loop: a recurring `SCHEMA` category is a prompt
  bug, not a model failure.
- **The UI already has a home for it** — Failure Intelligence (Part 6) currently
  shows simulation failures; agent mistakes are the same shape.

### Placement

- **B4** — the `AgentMistake` entity and the append-only store
- **B8** — every agent emits on contradiction; Failure Intelligence surfaces it
- **Not its own part.** It is one table plus emit calls at existing gate boundaries.

**Nothing to build now.** Recorded so the cut allocates it correctly.

---

## After PF-1 and PF-2

Say **"cut it"** and I produce `docs/BACKEND_IMPLEMENTATION_PARTS.md` plus eight
`B1…B8` files at the detail level in `CONFIRM.md` §8.

PF-1's answers change **B1** (capability profile constants), **B6** (API-driven vs
CSV-driven funnel), and **B7** (where sweeps execute). Everything else in the cut
holds either way — so if you would rather cut first and fold PF-1 in after, that also
works. It is only B6 and B7 that would need a revision pass.
