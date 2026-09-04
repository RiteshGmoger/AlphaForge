# AlphaForge — Top-Level Build Architecture

**Purpose:** the ordered map of major stages from the current WorldQuant miner to
the finished AlphaForge system. This is the **table of contents for the whole
engineering effort** — nothing more.

**This document is deliberately small.** It contains no module design, no schema,
no class, no API, no agent internals, no UI screens. Those live in the two
canonical specifications and in the per-stage roadmaps that come later.

| Document | Role | Status |
|---|---|---|
| `docs/FOUNDATION.md` | Canonical system specification: verified WorldQuant facts, entities, agents, gates, statistics, security | **Authoritative. Do not rewrite.** |
| `docs/UI_DESIGN_SPECIFICATION.md` | Canonical UI specification: screens, DTOs, events, components, states | **Authoritative. Do not rewrite.** |
| `docs/ARCHITECTURE.md` | **This file.** Build-order map only | Authoritative for sequencing |
| `docs/system_architecture.md` | Describes the *existing* miner as built | Authoritative for the current system; will be superseded stage by stage |
| `docs/archive/**` | History, superseded plans, code backups | Read-only context. Never import or resurrect |

---

## 1. Current system → target system

**What exists today** (verified by reading code, not docs): an authenticated
WorldQuant client; single-simulation submit and poll; a deterministic statistical
battery (DSR, PBO/CSCV, cross-region, regime, fleet correlation, complexity); a
versioned rule engine; Trial Record storage with 8 migrations; a Memory Bank; an
ordered multi-gateway model chain with fallback to local and deterministic paths;
dataset caches and TF-IDF field search; a Tkinter six-step wizard.

**What is missing** (also verified): any Hypothesis entity — `hypothesis_text` is
a free-text column on a trial; multi-simulation; a durable job queue; atomic
capacity reservation; preregistration and statistical gating; evidence packets;
credential pools.

**The transformation is not a rewrite.** The existing miner is the base system.
Roughly: the statistical battery, rule engine, Memory Bank, model chain, and
dataset layer are **kept and wrapped**; the capacity path is **replaced**; the
wizard is **demoted to a legacy route**; the entity model, queue, and governance
are **new**.

---

## 2. Final architecture

```
        ┌────────────────────────────┐    ┌────────────────────────────┐
        │  CLI — one command (§8)    │    │  COCKPIT UI (Stage 4/8)    │
        │  python -m core.runtime    │    │  read models · typed cmds  │
        │  --research … --author …   │    │  START RESEARCH ▶ (§8)     │
        └─────────────┬──────────────┘    └─────────────┬──────────────┘
                      │   one function, two callers     │
        ┌─────────────┴─────────────────────────────────┴─────────────┐
        │            RUNTIME LAYER (§8 · core/runtime/)                │
        │  wiring · intake · controller · pump · council · result      │
        │  ── bounded by construction: rounds, deadlines, budget ──    │
        └──────────────────────────────┬──────────────────────────────┘
                             queries ↕ │ commands
        ┌──────────────────────────────┴──────────────────────────────┐
        │                CONTRACTS LAYER (Stage 2)                     │
        │                DTOs · events · commands                      │
        └──────────────────────────────┬──────────────────────────────┘
                                       │
        ╔══════════════════════════════╧═══════════════════════════════╗
        ║              CONTROL PLANE (Stages 3, 5)                     ║
        ║  Quartermaster · Queue · Entities · Gates · Budget · Audit    ║
        ║  ── owns every irreversible action ──                        ║
        ╚══════════════════════════════╤═══════════════════════════════╝
                                       │
        ┌──────────────────────────────┴──────────────────────────────┐
        │              RESEARCH ENGINE (Stage 6)                       │
        │  Scouts · Template Factory · Council · Judges · Sweep        │
        │  ── may propose, may never act ──                            │
        └──────────────────────────────┬──────────────────────────────┘
                                       │
        ┌──────────────────────────────┴──────────────────────────────┐
        │        PRESERVED MINER CAPABILITIES (Stage 1, wrapped)        │
        │  Defender battery · Rule engine · Memory Bank · Model chain   │
        │  Dataset caches · WQ auth session · Legacy wizard route       │
        └──────────────────────────────┬──────────────────────────────┘
                                       │
                                       ▼
                              WorldQuant BRAIN
                       (reachable ONLY via Quartermaster)

  SECURITY (Stage 0 foundations · every stage · Stage 7 hardening)
  ───────────────────────────────────────────────────────────────────
```

---

## 3. The stages

Nine stages. Stage numbers are dependency order, not calendar order — §4 says
what runs in parallel.

### Stage 0 — Ground Truth & Security Foundations

**What it is.** Encode the verified WorldQuant capability facts as versioned code;
delete the hardcoded daily-simulation limit; read the rate-limit headers; verify
the `MULTI_SIMULATION` permission; ingest the WorldQuant rule bundle with content
hashes. Plus the two security primitives that must exist before any model call:
untrusted-input handling and structural output validation.

**Why it exists.** Every later stage reads these numbers. If they are wrong or
guessed, everything built on them is wrong. And retrofitting injection defence
after fifty call sites exist is invasive; adding it before the first one is cheap.

**Connects.** WorldQuant documentation → a versioned capability module and rule
bundle that every stage consumes.

**Requires first.** Nothing. **This stage can start immediately.**

**Available after.** Authoritative platform limits; a hashed rule bundle; the
guarantee that no later model call is unguarded.

**Depended on by.** Every stage, without exception.

---

### Stage 1 — Repository Preparation & Compatibility Boundary

**What it is.** Decide, per existing subsystem, whether it is preserved, wrapped,
replaced, or demoted — and draw the boundary that lets old and new coexist. The
legacy six-step wizard keeps working behind a `Legacy Workflow` route while the
new cockpit is built. Documentation cleanup (already performed) is the trivial
part; the real work is the **compatibility contract**.

**Why it exists.** Without an explicit boundary, either the old path silently
bypasses the new control plane, or the new work stalls waiting for a big-bang
cutover. Both are worse than an explicit adapter.

**Connects.** Existing miner subsystems ↔ the future control plane.

**Requires first.** Stage 0 (a wrapper cannot enforce limits it does not know).

**Available after.** A written keep/wrap/replace/demote decision per subsystem; a
working legacy route; a clear list of what new code may call.

**Depended on by.** Stages 3, 5, 6 — each wraps something preserved here.

---

### Stage 2 — Contracts

**What it is.** The typed boundary between UI and backend: read-model DTOs,
command definitions, and the event envelope. Types and validation only; no
behaviour, no persistence.

**Why it exists.** **This is the missing middle layer.** The UI cannot be built
against a backend that does not exist, and the backend should not be shaped by
whatever the UI happened to render first. A contract layer lets both proceed
independently and meet without rework. The UI specification already defines
`ControlTowerDTO`, `HypothesisWorkspaceDTO`, `SimulationCampaignDTO`,
`QuartermasterDTO`, `EvidencePacketDTO`, `CouncilDTO`, `SubmissionBoardDTO`, an
event model, and a command matrix — Stage 2 is where those become real types both
sides compile against.

**Connects.** UI ↔ control plane, through one narrow typed surface.

**Requires first.** Stage 0 (types embed real limits and statuses); both canonical
specs, which exist.

**Available after.** The UI can be built against real types with fixture data. The
backend has a fixed target shape.

**Depended on by.** Stage 4 (UI) and Stage 8 (integration) — critically, **both
depend on it, and neither depends on the other.** That is what makes UI-first
safe.

---

### Stage 3 — Control Plane Core

**What it is.** The Foundation's most dangerous half: the Quartermaster (DB-backed
slots, atomic reservation of `len(batch)`, idempotency hash cache, startup
reconciler, header-sourced quota), the durable entity model, and the job queue
with leases, heartbeats, checkpointing, dead-letter, and cooperative stop.

**Why it exists.** Two reasons, both non-negotiable. First, the current capacity
code **burns real quota today** — the counter increments before slots are secured
and the code can then skip submission entirely, and there is a check-then-act race
in slot assignment. Second, nothing durable can be built without an entity model
and a queue; they are the spine.

**Connects.** Every future component's access to WorldQuant capacity and to
persistence.

**Requires first.** Stage 0 (limits), Stage 1 (what it wraps).

**Available after.** No double-spent slot, no burnt quota, no duplicate submission
after a crash. Work survives process death.

**Depended on by.** Stages 5, 6, 8. **Nothing may reach WorldQuant except through
this stage.**

---

### Stage 4 — UI Shell & Screens

**What it is.** Implement the UI specification against Stage 2 contracts with
deterministic fixtures. Full navigation, all screens, all states — every fixture
surface explicitly labelled `MOCK DATA — NOT CONNECTED TO CONTROL PLANE`, and no
consequential command wired to anything real.

**Why it exists.** The UI is the design instrument for this system. Building it
early forces every DTO, state, and label to be specified concretely, and it
surfaces missing backend concepts *before* they are expensive.

**Connects.** Human ↔ Stage 2 contracts.

**Requires first.** Stage 2. **Not Stage 3.**

**Available after.** A complete, navigable, honest cockpit. Every backend gap is
visible as an explicit `BACKEND REQUIRED` state rather than a fake success.

**Depended on by.** Stage 8, which replaces fixtures with live read models.

**The rule that makes this safe:** a fixture may render state; it may never claim
a real submission, real quota, real model completion, real statistical validity,
or real approval. **No non-functional button may look functional.**

---

### Stage 5 — Statistical Governance

**What it is.** Preregistration as a persisted, frozen row; budget **reservation**
rather than observation; every attempt counted including rejects and failures; the
`testPeriod` confirmation firewall; the Experiment Statistician as a binding gate.

**Why it exists.** 20 hypotheses × 100 trials ≈ 2,000 tests. At p<0.05, roughly
**100 will look significant from pure noise.** Without this stage, scaling up does
not find more alphas — it manufactures fake ones, more convincingly the more
compute is spent. The existing budget tracker is read-only and wired to no
decision.

**Connects.** Every research action to a preregistered, reserved statistical
budget.

**Requires first.** Stage 3 (entities to attach budgets to).

**Available after.** Volume becomes safe. Results become interpretable.

**Depended on by.** Stage 6, and by any high-volume operation.

**This stage is a gate, not a phase.** It sits deliberately between the control
plane and the research engine: **no high-volume simulation before it is real.**

---

### Stage 6 — Research Engine

**What it is.** The data plane: multisim adapter (grouped by shared settings,
2..10 children, parent poll, child fan-out, partial failure, unknown external
state); scouts; template factory with code-enumerated variants; the council with
parallel seats on frozen hashed packets; trial and hypothesis judges; the bounded
sweep engine; the Submission Board; the Pyramid Strategist.

**Why it exists.** This is the actual research capability — everything before it
is the safe substrate it runs on.

**Connects.** Hypothesis intake → templates → simulations → evidence → gated
candidates awaiting human approval.

**Requires first.** Stages 3 and 5. Multisim needs atomic reservation; the council
needs preregistered budgets.

**Available after.** Autonomous, bounded, statistically governed research.

**Depended on by.** Stage 8.

---

### Stage 7 — Security Hardening

**What it is.** The security work that can only be done once the surface exists:
credential-pool isolation and fingerprint-only logging; globally coordinated
backoff with jitter; per-gateway and per-credential concurrency caps; approval
integrity bound to expression and evidence hashes; a hard daily ceiling below the
platform limit; leak tests including stack traces; verified read-only allowlisting
for the chat.

**Why it exists.** Security appears in three places, not one: **foundations in
Stage 0**, **per-stage requirements throughout**, and **hardening here.** Treating
it only as a final phase means retrofitting; treating it only as an early phase
means missing everything that depends on the finished surface.

**Connects.** Every boundary where the system touches a credential, a gateway, an
external API, or a human decision.

**Requires first.** Stages 3 and 6 (the surface being hardened).

**Available after.** Auditable, leak-tested, account-safe operation.

**Depended on by.** Stage 9. **Nothing operates at volume before this stage.**

---

### Stage 8 — Integration

**What it is.** Replace UI fixtures with live read models; wire commands through
the control plane; connect the event stream so the UI refreshes from real state
transitions; enable the previously inert consequential buttons; connect the
in-UI assistant to the real read models and audit log.

**Why it exists.** Stages 4 and 6 are deliberately built against the same
contracts without touching each other. **Integration is the stage where that pays
off** — and it is one stage, not several, precisely because Stage 2 made the seam
narrow.

**Connects.** UI ↔ control plane ↔ research engine, for real.

**Requires first.** Stages 4, 6, 7.

**Available after.** A working AlphaForge.

**Depended on by.** Stage 9.

---

### Stage 9 — Validation

**What it is.** Prove the acceptance criteria: crash and restart drills, provider
outage drills, duplicate-identity rejection, slot-leak checks, unknown-state
recovery, replay safety, the first real vertical slice end-to-end, and a real
first submission with a human click.

**Why it exists.** The properties that matter here — crash recovery, idempotency,
no quota leak — are only observable under adversarial conditions. Unit tests do
not demonstrate them.

**Requires first.** Stage 8.

**Available after.** Production AlphaForge.

---

## 4. Ordering, parallelism, and why this is correct

```
Stage 0  Ground Truth & Security Foundations
   │
   ├──────────────┐
   ▼              ▼
Stage 1        Stage 2  Contracts
Preparation       │
   │              ├────────────────┐
   ▼              ▼                ▼
Stage 3  ◄────────┘         Stage 4  UI (fixtures)
Control Plane                       │
   │                                │
   ▼                                │
Stage 5  Statistical Governance     │
   │                                │
   ▼                                │
Stage 6  Research Engine            │
   │                                │
   ▼                                │
Stage 7  Security Hardening         │
   │                                │
   └───────────────┬────────────────┘
                   ▼
            Stage 8  Integration
                   │
                   ▼
            Stage 9  Validation
```

**Genuinely parallel:** Stage 1 ∥ Stage 2 (after 0). Stage 4 ∥ Stages 3→5→6→7
(after 2). That second one is the important parallelism — **the UI track and the
backend track share no dependency between Stage 2 and Stage 8.**

**Strictly sequential:** 0 → everything · 2 → 4 · 3 → 5 → 6 → 7 → 8 → 9.

**Why this ordering and not the obvious alternatives:**

- **Why not UI first, before contracts?** Because a UI built without a typed
  contract *becomes* the contract by accident, and then the backend is shaped by
  rendering decisions. Stage 2 is cheap and prevents rework.
- **Why not the control plane before the UI?** It does not have to be either way —
  they are parallel. But the Quartermaster should *start* early because the quota
  bug is live.
- **Why is statistical governance its own stage rather than part of the research
  engine?** Because if it lives inside the research engine it will be built last
  and enabled never. Making it a gate between the control plane and the engine is
  the only ordering that makes it hard to skip.
- **Why is integration one stage?** Because Stage 2 made the seam narrow. If
  integration needed to be several stages, that would be evidence the contract
  layer had failed.
- **Why is security in three places?** Injection defence and input handling must
  precede the first model call. Credential isolation and backoff can only be
  hardened once pools and workers exist. Neither can be moved to the other.

---

## 5. Specific position questions, answered

**Where does the UI belong?** Stage 4, immediately after Contracts, in parallel
with the backend track. Built inside the existing repository, not as a separate
application. **UI-first is valid — with one condition:** it must be built against
Stage 2 contracts, not against invented behaviour, and it must render fixtures
honestly. UI-first is *not* valid if it means building it before contracts exist.

**What comes immediately after the UI?** For the UI track specifically: **nothing
new — Stage 8 Integration.** The UI's next dependency is a live backend, and that
is produced by the parallel track. There is no additional UI-side stage between
Stage 4 and integration. In wall-clock terms, after finishing Stage 4 the work to
join is Stages 5–7 on the backend track.

**Where does Foundation implementation belong?** Split deliberately across three
stages, because `FOUNDATION.md` describes both a safety substrate and a research
capability, and those have different urgency: **Stage 3** (Quartermaster,
entities, queue), **Stage 5** (statistical governance), **Stage 6** (agents,
multisim, gates, submission board). Attempting Foundation as one stage would put
the quota fix and the Pyramid Strategist in the same milestone.

**Where does security belong?** Three places, as above: Stage 0 foundations,
per-stage requirements in every stage, Stage 7 hardening.

**Where does integration belong?** Stage 8, single stage, after UI + engine +
hardening.

**What happens immediately before implementation begins?** Splitting
`UI_DESIGN_SPECIFICATION.md` into a small number of connected implementation
parts. That is the next planning task, and nothing else should precede it.

**What happens immediately before final validation?** Stage 8 integration —
specifically the moment fixtures are replaced by live read models and the
consequential commands become real.

---

## 6. Cleanup performed

Documentation only. **No source file was deleted.** Everything moved is under
`docs/archive/` with a README explaining why each item was kept; see that file.

Archived: the three superseded `hypothesis_workspace_*` planning docs and
`alphaforge_recommendations.md` (superseded by `FOUNDATION.md`); four July release
docs; the pre-AlphaForge development snapshot; the `track0` audits; five `.bak`
files moved out of `core/` and `gui/` so no coding
agent mistakes them for live source — they were untracked in git and exist nowhere
else, so they were **not** deleted.

Deleted: `project_tree.txt` (regenerable) and one stale `.pyc`.

Verified after cleanup: **532 tests pass**, imports clean.

`development_state.md` is the current AlphaForge restart checkpoint. The older
pre-AlphaForge state remains under `docs/archive/` for historical context; do not
confuse it with the active checkpoint.

---

## 7. Open items that gate specific stages

From `FOUNDATION.md` Part 18. Six items; none blocks Stages 0–2, 4.

| Item | Gates |
|---|---|
| `MULTI_SIMULATION` permission check | **Stage 0 — do this first, one API call.** If absent, Stage 6's batching design collapses to single submissions |
| Real `X-Ratelimit-*` header values | Stage 0 capacity planning (code reads the header regardless) |
| `ace_lib.py` (WorldQuant's own client) | Stage 6 multisim adapter fidelity |
| One captured completed multisim parent + child | Stage 6 multisim adapter |
| ATOM 2-year Sharpe conflict; Power Pool region eligibility | Stage 6 Submission Board thresholds |
| First campaign bucket choice | Stage 9 first real run |

---

## 8. The runtime layer — what drives the stages

B0–B8 were each built to a spec and each verified against it. None of them was
given a caller. The runtime layer is that caller, and nothing else: it is the
composition root plus the controller that walks one research input through the
parts in `core/entities/store.py`'s own `PARENT_TYPES` order.

**It is not a new B-part.** `docs/backend/INDEX.md` has no B9 and no
"orchestration" entry, and inventing a subsystem to hold a wiring job would add a
part the build never asked for. It is named `core/runtime/` rather than
`core/orchestration/` because the latter is taken: generation-one's
`ResearchOrchestrator` (764 lines of post-simulation analysis over `TrialRecord`)
lives there and is untouched.

### Nine modules

| Module | What it does |
|---|---|
| `wiring.py` | Composition root. Builds every store at one anchored root, registers the handlers that exist, runs both startup reconciles, and reports what has no handler |
| `intake.py` | Research text → `ResearchProgram → Hypothesis → HypothesisVersion → Preregistration`, with real hashes and a named human author for the freeze |
| `metrics_adapter.py` | B7 packet → `gates.contracts.Evidence`. A declared alias table; an unrecognised platform column stays `NOT_EVALUATED` and is named in `unmapped` |
| `pump.py` | Bounded queue pump over `QueueWorker.run_once()`. A `for` over `max_steps` with a monotonic deadline — no `while True`, no thread, no daemon |
| `council_plan.py` | The nine seats. Four binding seats are deterministic by invariant I1; three advisory seats may be model-backed through the existing model chain |
| `providers.py` | The model seam: `PooledLink` over B8's key-rotation pool, so a rate-limited key cools and the next is claimed instead of a retry storm |
| `controller.py` | The research controller. One stage per `HypothesisState` transition, `for round_index in range(max_rounds)`, stop conditions read from the frozen preregistration |
| `result.py` | The terminal report. Six terminal states, per-gate verdicts, trials split local vs remote, the unmapped-metric list |
| `status.py` | The live installation's account of itself, for the runtime status view. Read-only; fingerprints, never credentials |

### The two entry points are one function

`python3 -m core.runtime` and the GUI's START RESEARCH control both call
`controller.run(...)`. There is no second orchestration path, so the integration
test drives the same code the button does.

### Terminal states

`QUALIFIED_RESULT`, `BEST_AVAILABLE_RESULT`, `INCONCLUSIVE`, `BUDGET_EXHAUSTED`,
`HUMAN_DECISION_REQUIRED`, `SYSTEM_BLOCKED`. A run ends in exactly one of them.
There is no "perfect alpha" criterion, because the repository defines none.

### What the layer does not do

- **It does not stub a missing handler.** Nine of B4's eighteen declared job kinds
  have no handler anywhere; `ensure_enqueuable` refuses them and
  `WiringReport.unhandled` names them. A composition built without a platform
  boundary registers only B6's three, so its report names fifteen — that figure
  describes the composition, not the repository.
- **`WRITE_TEMPLATES` is one of the nine**, and the runtime does not stand in for
  it. What it does instead is narrower: `core/runtime/proposer.py` composes one
  base expression out of field names the platform's own catalogue listed, so
  `--expression` is optional and a hypothesis alone can start a run. Without a
  session there is no catalogue, and an expression-less run then stops at
  `NO_PLATFORM_BOUNDARY` rather than letting a model guess field names.
- **It does not make a human-only action automatic.** Preregistration freeze
  needs a named author, `REAUTHORISE_FAMILY_BUDGET` calls `require_human_actor`,
  and `APPROVE_FINAL_SUBMISSION` stays inert with no button. The controller
  reaches `HUMAN_DECISION_REQUIRED` and stops.
- **It adds no state machine and no second queue.** Transitions go through
  `EntityStore.transition_hypothesis` against B2's `TRANSITIONS` table; work goes
  through B4's WAL queue.
- **It adds no retry logic.** The model chain's bounded escalation and B8's key
  cooldown pool are the only two, and both already existed.
