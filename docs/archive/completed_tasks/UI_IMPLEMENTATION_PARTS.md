# AlphaForge UI — Implementation Split (6 Parts)

**Status:** Planning only. No code written.

**Read these first:** `docs/UI_DESIGN_SPECIFICATION.md` (the design authority),
`docs/ARCHITECTURE.md` (build-order map), `docs/FOUNDATION.md` (system spec).

This file is **not** a redesign. It is a division of the existing UI
specification into 6 sequential build units for a coding agent. Every part cites
the spec sections it implements; the spec remains the authority on *what* each
screen looks like and *what* it must never claim.

---

## How the split was chosen

Not an arbitrary file split. Four rules drove it:

1. **Vertical before horizontal.** Part 2 delivers one complete working path
   (Control Tower → a Program → a Workspace) before any part goes wide. That
   proves shell, navigation, DTOs, fixtures, and drill-down together.
2. **One data shape per part.** Each part introduces at most one genuinely new
   rendering problem — Part 3 is forms and catalogues, Part 4 is parent/child
   hierarchy and capacity, Part 5 is evidence and multi-seat verdicts, Part 6 is
   graphs and decision surfaces.
3. **Deferred risk last.** Consequential commands, approval binding, and chat all
   land in Part 6, where the confirmation and audit machinery can be built once
   and applied uniformly rather than re-invented per screen.
4. **Nothing depends on a later part.** Strictly forward dependencies, so each
   part can be built, reviewed, and merged before the next begins.

**Why 6 and not 3.** The spec is 2,331 lines: 44 sections, ~20 screens, 12
components, 7 DTOs, 35 events, a 40-row command matrix. Three parts would put
~780 spec lines in each build — too large to review and too coarse to test
independently. Six keeps each part reviewable while each remains a coherent slice.

**Why not more than 6.** Splitting further would separate things that must be
built together — Council seats from Defender/Skeptic/Prosecutor panels, or the
Submission Board from the approval modal — and produce parts that cannot be
tested alone.

---

## Global rules for every part

These apply to all 6 and must not be relaxed:

- **Fixtures only.** No part calls a real backend, real WorldQuant API, or real
  model gateway. Every fixture-backed surface renders
  `MOCK DATA — NOT CONNECTED TO CONTROL PLANE`.
- **No fake functional button.** A control whose backend does not exist is
  visibly disabled with a `BACKEND REQUIRED` reason. It must never appear to work.
  (Spec §42 lists exactly which commands must stay inert.)
- **Forbidden labels.** Never render "100% alpha", "87% probability real",
  "models agree therefore approved", "simulation passed" while children are
  incomplete, or "quota available" from a stale local estimate. (Spec §1.)
- **Allowed labels only:** `Strong evidence`, `Eligible under configured rules`,
  `Needs human review`, `Insufficient evidence`, `Blocked`, `Rejected`,
  `Unknown`, `Unverified`, `Requires configuration`.
- **Never color alone** for state. Text label always present. (Spec §37, §38.)
- **The UI writes nothing.** No SQLite access, no direct file writes, no
  statistics computed in the UI. Read models in, typed commands out. (Spec §1.)
- **Four states per surface:** loading, empty, error, stale. A backend failure
  must never render as a successful empty screen. (Spec §36, acceptance #20.)
- **Accessibility is per-part, not a final pass.** Keyboard navigation, visible
  focus, screen-reader labels, and focus-trapping modals are acceptance criteria
  in every part that adds interactive surface. (Spec §38.)

---

## PART 1 — Shell, Design System, Contracts, Fixtures

**The foundation every other part compiles against. Build this exactly once.**

### Scope
Spec §3 (information architecture), §4 (global shell), §33 (read-model
contracts), §34 (event model), §35 (component library), §36 (error/empty/loading/
stale), §37 (visual design system), §38 (accessibility), §31 (state matrices as
types).

### Screens
No feature screens. Delivers: the application shell (header, primary nav, main
surface, context rail, status bar), full navigation tree with routing, and a
placeholder route per future screen showing `NOT YET IMPLEMENTED`.

### Components (all 12, spec §35)
`StatusBadge` · `MetricCell` · `EvidenceBadge` · `StateTimeline` · `QueueRow` ·
`HypothesisCard` · `SimulationBatchCard` · `ChildSimulationRow` · `ModelSeat` ·
`GateResult` · `EvidenceDrawer` · `ConfirmationModal` · `UnknownStateBanner`.

Build every one now, even those first used in Part 5. Reason: they encode the
labelling and evidence-linking rules, and re-deriving them later produces
inconsistency.

### Buttons / commands
Navigation and drawer toggles only. **No entity command is wired in this part.**

### DTOs / events consumed
All 7 DTOs as **types**: `ControlTowerDTO`, `HypothesisWorkspaceDTO`,
`SimulationCampaignDTO`, `QuartermasterDTO`, `EvidencePacketDTO`, `CouncilDTO`,
`SubmissionBoardDTO`. The common event envelope and all 35 event type names.
The command envelope (`command_id`, `accepted`, `entity_id`, `before_state`,
`after_state`, `audit_event_id`, `message`, `error_code`).

Also: a **fixture read-model provider** — the single source of mock data for all
later parts, plus a fixture event emitter so `LIVE`/`STALE`/`RECONNECTING`/
`BACKEND UNAVAILABLE`/`READ-ONLY`/`PERMISSION LIMITED` are all reachable.

### Existing miner files reused or adapted
- `gui/main_window.py` — the Tkinter shell. **Preserve.** The new shell either
  lives beside it or replaces its content area; the decision belongs to the
  implementing agent, but the legacy application must keep launching.
- `gui/components/workflow_panel.py` and `gui/components/workflow_steps/step1..6`
  — **preserve untouched** behind a `Legacy Workflow` route (spec §2, acceptance
  #21).
- `gui/components/log_terminal.py` — adapt for the status bar / event stream.

### Dependencies
None. First part.

### Tests
1. Every nav route resolves; no dead links.
2. All 6 global states render distinctly and are reachable from the fixture
   emitter.
3. Every component renders in every documented state.
4. Loading / empty / error / stale render distinctly for a representative surface.
5. Full keyboard traversal of nav and shell; focus visible at every stop.
6. Every DTO type round-trips its fixture without loss.
7. `ConfirmationModal` traps focus; Escape closes non-consequential drawers only.
8. Legacy workflow route still launches the existing wizard.

### Acceptance criteria
- Navigation matches spec §3 exactly, including subsection grouping.
- Stale data is never presented as live (acceptance #6-adjacent, spec §4).
- No color-only state anywhere.
- Every fixture surface carries the `MOCK DATA` marker.
- Legacy compatibility route present and working (acceptance #21).
- The UI consumes DTOs, never SQLite (acceptance #22).

---

## PART 2 — Control Tower, Programs, Workspace Overview

**The first complete vertical path. Proves the whole stack end to end.**

### Scope
Spec §5 (Control Tower), §6 (Research Programs), §7 (Hypothesis Workspace —
header, layout, overview, recommendation labels), §8 (Hypothesis Timeline),
§30 (notifications and attention).

### Screens
Control Tower · Programs list · Program detail · Hypothesis Workspace shell with
tab structure · Workspace Overview tab · Hypothesis Timeline tab · Attention
drawer.

### Components
Consumes Part 1's. Adds no new primitives — if a new primitive is needed, that is
a signal Part 1 was incomplete and it belongs there.

### Buttons / commands
Rendered, **inert**, with `BACKEND REQUIRED`: `CREATE_PROGRAM`,
`CREATE_HYPOTHESIS`, `START_RESEARCH`, `PAUSE_HYPOTHESIS`, `RESUME_HYPOTHESIS`,
`STOP_HYPOTHESIS`, `NOTIFICATION_ACKNOWLEDGE`.

Functional: navigation, drill-down, filtering, sorting, drawer open/close.

### DTOs / events consumed
`ControlTowerDTO`, `HypothesisWorkspaceDTO` (overview portion only).
Events: `ProgramCreated`, `HypothesisCreated`, `HypothesisVersionCreated`,
`HypothesisStateChanged`, `NotificationRaised`, `NotificationAcknowledged`.

### Existing miner files reused or adapted
- `gui/components/dashboard.py` — read for layout conventions; the Control Tower
  supersedes it.
- `core/alerts/alert_system.py` — its severity model shapes the attention drawer
  (spec §30). Read-only reference in this part.
- `gui/components/unified_dashboard.py` — **keep accessible** as the legacy trial
  workbench (spec §2). Do not fold it into the Control Tower.

### Dependencies
Part 1 (shell, nav, DTO types, fixtures, components).

### Tests
1. All 14 hypothesis states render with correct enabled/disabled controls per
   spec §31.
2. `KILLED`, `FAILED`, `PAUSED`, `UNKNOWN_EXTERNAL_STATE` are visually distinct
   **and** distinct by text (acceptance #2).
3. All active hypotheses visible without opening a second window (acceptance #1).
4. Control Tower → Program → Workspace → Timeline drill-down works and preserves
   context in the header.
5. Notification severities render distinctly; acknowledge is inert-but-visible.
6. Timeline renders a full lifecycle including a revival producing a **new
   version**.
7. Every inert command shows a reason, not a silent no-op.

### Acceptance criteria
- The state-aware interaction matrix (spec §31) is enforced in the UI, not just
  documented.
- A killed hypothesis offers only revival-via-new-version (acceptance #18 at the
  UI layer).
- `FAILED` (infrastructure) is never presented as research rejection.
- Recommendation labels come only from the allowed list (spec §7).

---

## PART 3 — Preregistration, Dataset Intelligence, Template Lab

**Research inputs. The forms-and-catalogues part.**

### Scope
Spec §9 (Preregistration), §10 (Dataset Intelligence), §11 (Template Lab),
§28 (Knowledge / WorldQuant Rules).

### Screens
Preregistration tab (panels, states, controls) · Dataset Intelligence (research
subsection and workspace tab) · Template Lab: Template Family view and Candidate
view · Knowledge / WorldQuant Rules with open items.

### Components
Part 1's, plus fixture-fed tables at scale. Dataset Intelligence must render a
240-field catalogue without virtualisation stutter.

### Buttons / commands
Rendered, **inert**: `FREEZE_PREREGISTRATION`, `GENERATE_TEMPLATES`,
`APPROVE_TEMPLATE_SET`, `REJECT_TEMPLATE_SET`.

Functional: preregistration draft editing and client-side validation (draft state
only — freezing is a backend command), catalogue filter/sort/search, candidate
comparison.

### DTOs / events consumed
`HypothesisWorkspaceDTO` (preregistration, dataset, template sections).
Events: `PreregistrationFrozen`, `ScoutStarted`, `ScoutCompleted`,
`DatasetEligibilityRecorded`, `TemplateFamilyCreated`,
`TemplateCandidateValidated`, `TemplateCandidateRejected`, `TemplateSetApproved`.

### Existing miner files reused or adapted
- `constants/data_fields_cache_*.json` — real field metadata for realistic
  fixtures (USA/D1/TOP3000 = 240 fields).
- `data_fetcher/smart_search.py` (`SmartSearchEngine`) — adapt for client-side
  catalogue search. Note: **currently no agent calls it**; the UI is its first
  consumer.
- `rule_book/` — read its rule structure for the Knowledge screen. **Read-only:
  the UI must never modify Rule Book files** (spec §39).
- `docs/archive/track0_audits/0.2.md` — existing-module capability map, useful
  context for what the dataset layer can already provide.
- `~/Downloads/rules/brain-*.md` — source of the Knowledge screen's content and
  its open-items list.

### Dependencies
Parts 1, 2 (workspace shell provides the tab host).

### Tests
1. Frozen preregistration is visually immutable; `testPeriod` shows as **FROZEN**
   (acceptance #15).
2. Dataset selections **and rejections** both show reasons (acceptance #17).
3. Template Family and concrete Candidate are visibly distinct concepts
   (acceptance #18).
4. Missing metadata and operator conflicts render as explicit states, not blanks.
5. Knowledge screen shows the 6 open items as unresolved, never guessed
   (spec §44).
6. A 240-row catalogue sorts, filters, and keyboard-navigates without stutter.
7. Long FASTEXPR expressions scroll horizontally, never clip (spec §38).

### Acceptance criteria
- Preregistration cannot be edited after freeze at the UI layer.
- Every dataset decision is traceable to a reason.
- The distinction between a parameterised family and a concrete candidate is
  never blurred.
- Rule Book content is read-only in the UI.

---

## PART 4 — Simulation Campaigns, Cockpit, Queue, Quartermaster

**Parent/child hierarchy and capacity. The most WorldQuant-specific part.**

### Scope
Spec §13 (Simulation Campaigns), §14 (Simulation Cockpit), §15 (Quartermaster
Control Room), plus the Queue view from §3's navigation.

### Screens
Campaigns list · Campaign detail (header, states, panels) · Simulation Cockpit
(parent fields, child fields, child states, capacity labels) · Queue ·
Quartermaster Control Room.

### Components
`SimulationBatchCard`, `ChildSimulationRow`, `QueueRow`, `UnknownStateBanner`,
`StateTimeline` — all from Part 1, first used in earnest here.

### Buttons / commands
Rendered, **inert**: `START_CAMPAIGN`, `CANCEL_QUEUED_JOB`, `RETRY_FAILED_JOB`,
`PAUSE_QUEUE`, `RECONCILE_EXTERNAL_STATE`.

**`RECONCILE_EXTERNAL_STATE` is the highest-risk control in the UI.** It must be
inert here, and when eventually wired it must never offer a blind retry —
inspection and quarantine only.

### DTOs / events consumed
`SimulationCampaignDTO`, `QuartermasterDTO`.
Events: `ReservationCreated`, `ReservationReleased`, `SimulationQueued`,
`SimulationSubmitted`, `SimulationProgressed`, `SimulationParentCompleted`,
`SimulationChildCompleted`, `SimulationFailed`,
`SimulationUnknownExternalState`.

### Existing miner files reused or adapted
- `core/simulator_tester.py` — read the real single-sim submit/poll shape and the
  `Location`-header flow so fixtures are realistic.
- `core/slot_manager.py` — read the 8-slot model. **Do not reuse its logic**; the
  spec's capacity display is Quartermaster-sourced, and this file has a known
  check-then-act race (FOUNDATION Part 4.2).
- `core/simulation_counter.py` — read only to understand what is being replaced.
  Its hardcoded daily limit is wrong; the UI must show quota as
  **header-sourced and timestamped** (acceptance #6).
- `gui/components/workflow_steps/step5_simulation.py` — existing simulation UI;
  read for conventions, superseded by the Cockpit.

### Dependencies
Parts 1, 2. Independent of Part 3.

### Tests
1. A multisim renders as **one parent with independent children** (acceptance #3).
2. Parent `COMPLETE` does **not** imply child evidence is complete (acceptance
   #4) — including the real "parent done, children not yet fetched" state.
3. A partial batch renders correctly: children COMPLETE / COMPLETE / ERROR /
   TIMEOUT, never flattened to one flag.
4. Quota, slots, and safety floor are three separate displays (acceptance #5).
5. Rate-limit values show their source and timestamp (acceptance #6).
6. All 11 simulation states render with correct enabled controls per spec §31.
7. `UNKNOWN_EXTERNAL_STATE` shows `UnknownStateBanner` and offers **no retry
   control** (acceptance #11).
8. All 5 child states are visually and textually distinct.

### Acceptance criteria
- No UI action can appear to bypass the Quartermaster (acceptance #25).
- A parent's success is never conflated with its children's.
- Capacity display distinguishes platform truth from local estimate.
- `SUBMITTING` offers cooperative stop only — never a kill.

---

## PART 5 — Results, Evidence, Model Council, Judges, Governance

**Evidence and multi-seat verdicts. Where the anti-overclaiming rules matter most.**

### Scope
Spec §16 (Results and Evidence), §17 (Model Council), §18 (Defender, Skeptic,
Prosecutor, Explainer), §19 (Trial Judge), §20 (Hypothesis Judge),
§21 (Statistical Governance).

### Screens
Results table · Evidence drawer · Model Council (layout, seats, header, statuses,
binding rules) · Defender / Skeptic / Prosecutor / Explainer contextual tabs ·
Trial Judge panel · Hypothesis Judge panel · Statistical Governance.

### Components
`ModelSeat`, `GateResult`, `EvidenceDrawer`, `EvidenceBadge`, `MetricCell` —
Part 1's, heavily used here.

### Buttons / commands
Rendered, **inert**: `RETRY_MODEL_REVIEW`, `RUN_DEEP_REVIEW`,
`MARK_HUMAN_REVIEW`, `AUTHORIZE_SWEEP`.

Functional: `Open Evidence` (query only — spec §32 marks it adaptable, so it may
read fixture evidence for real).

### DTOs / events consumed
`EvidencePacketDTO`, `CouncilDTO`.
Events: `EvidencePacketCreated`, `ReviewStarted`, `ReviewCompleted`,
`CouncilDisagreement`, `GateDecisionCreated`, `SweepAuthorized`, `BudgetChanged`,
`HumanApprovalRequired`.

### Existing miner files reused or adapted
- `core/defender/` (`dsr_calculator`, `pbo_calculator`, `cross_region_transfer`,
  `regime_breakdown`, `complexity_penalty`, `correlation_to_fleet`) — real
  deterministic output shapes for fixtures. **Display only; the UI computes
  nothing** (spec §1).
- `core/judge/judge_ai.py` — read its existing evidence-hierarchy verdict shape.
  It is already hierarchy-based, not majority-vote.
- `core/skeptic/` — perturbation output shape.
- `core/ensemble/second_opinion.py` — the disagreement contract, which drives the
  Council disagreement display.
- `core/multiple_testing/budget_tracker.py` — read its budget shape. Note it is
  **currently read-only and wired to no decision**; the Governance screen must
  show budget as reserved-vs-consumed regardless.
- `storage/trial_record_storage.py` — the 15-column Trial Record shape plus
  `trial_pnl_series` for PnL charts.
- `gui/components/unified_dashboard.py` — existing trial workbench; read for
  conventions.

### Dependencies
Parts 1, 2, 4 (evidence attaches to simulation children).

### Tests
1. Every consequential metric links to evidence (acceptance #7).
2. No fabricated probability renders anywhere (acceptance #8).
3. Council shows completed / running / failed seats **separately** (acceptance #9).
4. Model agreement is displayed as agreement, never as proof (acceptance #10).
5. A provider failure renders as **incomplete evidence**, never as approval.
6. Judge `UNRESOLVED` is distinct from both KEEP and REJECT.
7. A deterministic gate failure visibly overrides a positive model opinion
   (acceptance #17 at the UI layer).
8. Failed and rejected attempts appear in Statistical Governance (acceptance #14).
9. Family-scope "best of N" discount is visible where applicable.
10. PnL and regime charts show exact data window and sample count; no misleading
    smoothing (spec §37).

### Acceptance criteria
- The binding rules of spec §17 are enforced visually: deterministic evidence
  outranks model opinion, always.
- Losers are visible in governance, never hidden.
- No alpha is presented as validated on Sharpe alone (acceptance #21).
- Evidence packets are shown as immutable and hash-identified.

---

## PART 6 — Frontier, Pyramid, Submission Board, Chat, Health, UI Security

**Decision surfaces and the approval path. All consequential-command machinery.**

### Scope
Spec §12 (Experiment Graph), §22 (Research Frontier), §23 (Pyramid Strategy),
§24 (Submission Board), §25 (Research Chat), §26 (Provider and Credential
Health), §27 (Failure Intelligence), §29 (System Health), §32 (full command
matrix wiring pattern), §39 (UI security), §43 (final acceptance sweep).

### Screens
Experiment Graph · Research Frontier · Pyramid Strategy · Submission Board
(candidate rows, check order, final controls) · Research Chat drawer (read-only
and state-changing paths) · Provider and Credential Health · Failure
Intelligence · System Health · Audit Log.

### Components
Adds the **approval modal** as a specialised `ConfirmationModal`: it must display
and bind user identity, candidate ID, expression hash, configuration hash, rule
version, evidence packet hash, and timestamp (spec §39).

### Buttons / commands
Rendered, **inert but fully specified** — the complete remaining command matrix:
`KILL_HYPOTHESIS`, `REVIVE_HYPOTHESIS`, `PROMOTE_CANDIDATE`,
`APPROVE_FINAL_SUBMISSION`, `REJECT_SUBMISSION_APPROVAL`, plus chat
state-changing commands.

This part establishes the **uniform command-invocation pattern** every future
wired command uses: precondition check → confirmation modal → typed command
envelope → audit event → read-model refresh. Building it once here is why the
consequential commands were deferred to Part 6.

### DTOs / events consumed
`SubmissionBoardDTO`, plus provider/system health read models.
Events: `HumanApprovalRequired`, `HumanApprovalRecorded`,
`ProviderHealthChanged`, `AuditRecorded`.

### Existing miner files reused or adapted
- `core/consultant/consultant_chat.py` — **adapt directly.** It already
  implements the correct grounded-answer contract: retrieve deterministically
  first, then reject any answer whose citations are not in the retrieved packet.
  That contract must be preserved, not reinvented.
- `core/model_chain.py`, `core/provider_policy.py`, `core/model_routing.py` — the
  chain, credential, and health shapes for the Provider Health screen. **Display
  only fingerprints, never key material** (spec §39).
- `core/cost_roi.py` and the `llm_usage_events` table — spend and provider
  reliability data.
- `core/alerts/alert_system.py` — System Health signal shapes.
- `~/Downloads/rules/brain-consultant-profile.md` — the real pyramid multiplier
  table and account state for the Pyramid Strategy screen.
- `memory_bank/1_10_mistake_tracker.py`, `memory_bank/prompt_memory.py` — failure
  clustering shapes for Failure Intelligence.

### Dependencies
Parts 1–5. This part sits on top of everything.

### Tests
1. Submission Board evaluates in the platform's documented check order: weight →
   correlation → fitness → D0-suited-for-D1 → sub-universe (acceptance #12
   context).
2. Approval modal binds **all seven** fields; a modified candidate invalidates a
   prior approval (acceptance #13).
3. Submission requires explicit human action; no auto-path exists (acceptance
   #12).
4. Chat state-changing commands require confirmation (acceptance #19).
5. Chat answers show citations; an uncited answer is rejected in the UI.
6. Provider Health shows credential **fingerprints only** — a key never appears.
7. No screen exposes secrets, executes shell or model-generated code, or accepts
   an arbitrary URL (spec §39).
8. Every destructive command emits an audit event visible in the Audit Log
   (acceptance #24).
9. Pyramid Strategy shows multiplier, progress, and the >2-category zero-credit
   rule.
10. Experiment Graph renders `STRONG` / `PROMISING` / `UNEXPLORED` / `WEAK` /
    `DEAD` branch states distinctly.
11. Full sweep of all 25 acceptance criteria in spec §43 passes.

### Acceptance criteria
- All 25 criteria in spec §43 are satisfied.
- Every UI-security prohibition in spec §39 is enforced and tested.
- Approval binds to exact hashes; changed candidates require re-approval.
- The chat cannot bypass typed commands.
- The uniform command pattern is in place, so wiring a real backend in Stage 8 is
  substitution, not redesign.

---

## Dependency graph

```
Part 1  Shell · Design System · Contracts · Fixtures
   │
   ├──────────────┬────────────────────┐
   ▼              ▼                    │
Part 2         (Part 4 needs only 1+2) │
Control Tower ─────┐                   │
Programs           │                   │
Workspace          │                   │
   │               │                   │
   ▼               ▼                   │
Part 3          Part 4                 │
Preregistration Campaigns              │
Datasets        Cockpit                │
Template Lab    Queue                  │
   │            Quartermaster          │
   │               │                   │
   └───────┬───────┘                   │
           ▼                           │
        Part 5  ◄─────────────────────┘
        Results · Evidence · Council · Judges · Governance
           │
           ▼
        Part 6
        Frontier · Pyramid · Submission Board · Chat · Health · Security
```

**Parts 3 and 4 are independent of each other** — both need only 1 and 2. If two
agents work in parallel, that is the only safe split point.

Everything else is strictly sequential.

---

## Traceability: spec section → part

| Spec § | Topic | Part |
|---|---|---|
| 1–2 | Philosophy, repository reality | all (rules) |
| 3–4 | Information architecture, global shell | 1 |
| 5 | Control Tower | 2 |
| 6 | Research Programs | 2 |
| 7–8 | Hypothesis Workspace, Timeline | 2 |
| 9 | Preregistration | 3 |
| 10 | Dataset Intelligence | 3 |
| 11 | Template Lab | 3 |
| 12 | Experiment Graph | 6 |
| 13–15 | Campaigns, Cockpit, Quartermaster | 4 |
| 16 | Results and Evidence | 5 |
| 17–18 | Council, Defender/Skeptic/Prosecutor/Explainer | 5 |
| 19–20 | Trial Judge, Hypothesis Judge | 5 |
| 21 | Statistical Governance | 5 |
| 22–23 | Research Frontier, Pyramid Strategy | 6 |
| 24 | Submission Board | 6 |
| 25 | Research Chat | 6 |
| 26–27 | Provider Health, Failure Intelligence | 6 |
| 28 | Knowledge / WorldQuant Rules | 3 |
| 29 | System Health | 6 |
| 30 | Notifications and Attention | 2 |
| 31 | State-aware interaction matrix | 1 (types), 2 + 4 (enforcement) |
| 32 | Button and command matrix | per part; pattern established in 6 |
| 33–34 | DTOs, events | 1 |
| 35 | Component library | 1 |
| 36 | Error/empty/loading/stale | 1 |
| 37–38 | Visual design, accessibility | 1 (system), all (compliance) |
| 39 | UI security | 6 (plus rules in all) |
| 40–42 | Build strategy, mockable, must-wait | all (rules) |
| 43 | UI acceptance criteria | 6 (final sweep) |
| 44 | Open questions | 3 (Knowledge screen) |

Every section of the specification is assigned. Nothing is orphaned.
