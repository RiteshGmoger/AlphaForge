# AlphaForge UI Design Specification

**Status:** IMPLEMENTED. `gui/alphaforge_ui/` holds eighteen modules that implement this
specification, and 114 tests across ten modules (`tests/test_alphaforge_ui_*.py` and
`tests/test_gui_auth_boundary.py`) measure them. §43's twenty-five acceptance criteria are indexed in
[UI_SPEC_CASE_MAP.md](UI_SPEC_CASE_MAP.md), which `tests/test_ui_spec_case_map.py` parses, so a
citation there resolves to a real test function or the suite fails.

*Superseded 2026-09-06.* This line previously said "Design only" and denied that any code, UI file or
repository change existed. That was accurate when the specification was written and false once the
shell shipped. The document is deliberately **not** in `scripts/doc_code_audit.py`'s
`FORWARD_LOOKING` set, because it describes code that exists; §2 below is corrected on the same basis.
See `docs/DOC_CODE_RECONCILIATION.md` F21.

**Canonical source:** [FOUNDATION.md](/home/ratan/Documents/Projects/worldquant-miner/generation_two/docs/FOUNDATION.md)

**Repository inspected:**

- Current Tkinter shell: [main_window.py](/home/ratan/Documents/Projects/worldquant-miner/generation_two/gui/main_window.py)
- Existing six-step workflow: [workflow_panel.py](/home/ratan/Documents/Projects/worldquant-miner/generation_two/gui/components/workflow_panel.py)
- Existing trial workbench: [unified_dashboard.py](/home/ratan/Documents/Projects/worldquant-miner/generation_two/gui/components/unified_dashboard.py)
- Existing simulation path: [simulator_tester.py](/home/ratan/Documents/Projects/worldquant-miner/generation_two/core/simulator_tester.py)
- Existing research orchestration: [research_orchestrator.py](/home/ratan/Documents/Projects/worldquant-miner/generation_two/core/orchestration/research_orchestrator.py)
- Existing Trial Records: [trial_record_storage.py](/home/ratan/Documents/Projects/worldquant-miner/generation_two/storage/trial_record_storage.py)
- Existing grounded chat: [consultant_chat.py](/home/ratan/Documents/Projects/worldquant-miner/generation_two/core/consultant/consultant_chat.py)
- Existing alerts: [alert_system.py](/home/ratan/Documents/Projects/worldquant-miner/generation_two/core/alerts/alert_system.py)
- WorldQuant source rules: `/home/ratan/Downloads/rules/`
- Dataset index: `/home/ratan/Downloads/datasets/_index.csv`

## 1. Product Philosophy

AlphaForge is a research cockpit, not a dashboard.

The UI must make five things obvious:

1. What AlphaForge knows.
2. What AlphaForge is doing.
3. What evidence supports a conclusion.
4. What is blocked or unknown.
5. What requires the user’s decision.

The UI is never the source of truth.

```text
UI
→ typed query or command
→ control plane
→ persisted state transition
→ event
→ read model refresh
→ UI update
```

The UI must never directly perform:

- WorldQuant submission.
- Slot reservation.
- Quota accounting.
- Statistical calculations.
- Gate decisions.
- Model routing.
- Database writes.
- Retry policy.
- Approval validation.
- Idempotency handling.

Every consequential number must link to evidence.

Never display:

- “100% alpha.”
- “87% probability this alpha is real.”
- “Models agree, therefore approved.”
- “Simulation passed” when child simulations are incomplete.
- “Quota available” when only an old local estimate exists.

Allowed labels:

- `Strong evidence`
- `Eligible under configured rules`
- `Needs human review`
- `Insufficient evidence`
- `Blocked`
- `Rejected`
- `Unknown`
- `Unverified`
- `Requires configuration`

## 2. Repository Reality

*Corrected 2026-09-06.* Fourteen rows of this table read `Missing` / `BACKEND REQUIRED` when the
specification was written, and every one of the fourteen now resolves to a module in the tree —
measured row by row, not assumed from the fact that B0–B8 shipped. The rows below name what was
found. The ten `Exists` rows were re-checked in the same pass and are unchanged.
`docs/DOC_CODE_RECONCILIATION.md` F21.

| Area | Current repository support | UI treatment |
|---|---|---|
| Tkinter application shell | Exists | Preserve as compatibility shell during migration |
| Step 1–6 workflow | Exists | Keep under `Legacy Workflow`; do not make it primary |
| Trial Record storage/query | Exists | Adapt through read models |
| Trial-level orchestration | Exists | Expose as evidence/workbench detail |
| Defender battery | Exists and deterministic | Expose as binding evidence section |
| Skeptic | Exists | Expose as contextual trial panel |
| Judge | Exists | Expose as contextual trial panel |
| Consultant Chat | Exists and grounded | Adapt into workspace-aware Chat |
| Alerts | Exists | Adapt into attention center |
| Provider routing | Exists | Add health read model |
| Dataset caches/search | Exists | Adapt into Dataset Intelligence |
| Researcher proposal object | Exists, not durable workspace entity | Do not treat as full Hypothesis Workspace |
| Hypothesis entity | `core/entities/hypothesis.py` | Hypothesis Workspace read model; commands inert |
| Durable queue | `core/queue/job_store.py` | Queue rows in the attention queue, read-only |
| Quartermaster | `core/quartermaster/quartermaster.py` | Quartermaster Control Room, read-only |
| Multisim adapter | `core/simulation/multisim_client.py` | Simulation Cockpit parent/child tree |
| Atomic capacity reservation | `core/slot_manager.py` | Reservation ledger, read-only |
| Preregistration | `core/entities/preregistration.py`, `core/governance/preregistration.py` | Preregistration tab; freezing is a backend command |
| Evidence packet entity | `core/entities/evidence.py`, `core/evidence/` | Evidence drawer, immutable |
| Template family entity | `TemplateFamily` in `core/entities/models.py` | Template Lab family/candidate split |
| Provider credential pools | `core/security/credential_pool.py` | Provider health, fingerprints only |
| Prosecutor | `core/council/prosecutor.py` | Council seat panel |
| Family Historian | `core/governance/family_historian.py` | Council seat panel |
| Experiment Statistician decision gate | `core/governance/experiment_statistician.py` | Statistical Governance panels |
| Submission Board | `core/submission/board.py` | Submission Board; human approval only |
| Research Frontier | `ResearchFrontierDTO`, projected in `core/readmodels/provider.py` | Research Frontier screen |

The current `UnifiedDashboardPanel` is useful as a compatibility workbench because it already reads Trial Records and supports `ANALYZE TRIAL` and `RETRY FAILED`. It must not be mistaken for the completed AlphaForge cockpit.

## 3. Information Architecture

### Primary navigation

```text
CONTROL TOWER
RESEARCH
  Programs
  Hypothesis Workspaces
  Dataset Intelligence
  Template Lab
  Experiment Graph
SIMULATIONS
  Campaigns
  Queue
  Quartermaster
EVIDENCE
  Results
  Model Council
  Statistical Governance
  Submission Board
STRATEGY
  Research Frontier
  Pyramid Strategy
  Failure Intelligence
OPERATIONS
  Provider Health
  System Health
  Audit Log
KNOWLEDGE
  WorldQuant Rules
  Dataset Catalogue
  Operator Semantics
CHAT
SETTINGS
  Policies
  Model Routing
  Permissions
```

### Placement rules

| View | Placement |
|---|---|
| Control Tower | Primary navigation |
| Programs | Research subsection |
| Hypothesis Workspace | Research subsection and deep-link target |
| Hypothesis Timeline | Workspace tab |
| Preregistration | Workspace tab |
| Dataset Intelligence | Research subsection and workspace tab |
| Template Lab | Research subsection and workspace tab |
| Experiment Graph | Workspace tab |
| Simulation Campaigns | Simulations subsection |
| Simulation Queue | Simulations subsection |
| Quartermaster | Simulations subsection |
| Results | Evidence subsection |
| Model Council | Evidence subsection and trial tab |
| Defender/Skeptic/Prosecutor | Trial Evidence contextual tabs |
| Trial Judge | Trial Evidence contextual panel |
| Hypothesis Judge | Hypothesis Workspace contextual panel |
| Pyramid Strategy | Strategy subsection |
| Submission Board | Evidence subsection |
| Research Chat | Persistent right-side drawer and primary route |
| Provider Health | Operations subsection |
| Audit Log | Operations subsection |
| Settings | Primary navigation |
| Notifications | Persistent attention drawer, not a separate top-level page |

## 4. Global Shell

### Layout

```text
┌──────────────────────────────────────────────────────────────────┐
│ ALPHAFORGE | Program | Workspace | Global state | Attention | Chat │
├───────────────┬───────────────────────────────────┬──────────────┤
│ Primary nav   │ Main research surface             │ Context rail │
│               │                                   │              │
├───────────────┴───────────────────────────────────┴──────────────┤
│ Event stream / connection / last updated / backend status         │
└──────────────────────────────────────────────────────────────────┘
```

### Global header

Displays:

- Current program.
- Current workspace, when selected.
- Backend connection state.
- Last read-model update.
- Event-stream state.
- User permission/capability.
- Attention count.
- Chat toggle.

Global states:

- `LIVE`
- `STALE`
- `RECONNECTING`
- `BACKEND UNAVAILABLE`
- `READ-ONLY`
- `PERMISSION LIMITED`

The UI must never silently show stale data as live.

## 5. Control Tower

### Purpose

Answer immediately:

- What is running?
- What is blocked?
- What requires approval?
- What is unknown?
- What is consuming capacity?
- Which hypotheses are progressing?
- Which infrastructure components are unhealthy?

### Panels

#### Active hypotheses

Read model:

- Hypothesis ID.
- Name.
- Lifecycle state.
- Current stage.
- Trials attempted.
- Queued simulations.
- Submitted simulations.
- Evidence-ready candidates.
- Submission candidates.
- Attention count.
- Last event.

Actions:

- Open workspace.
- Pause.
- Stop.
- Kill, only when eligible.

#### Simulation capacity

Display separately:

- Active multisim parents.
- Reserved parents.
- Queued parents.
- Child simulations in flight.
- Maximum platform parents: `8`, verified.
- Project active-parent ceiling: `6`, project default.
- Daily simulation limit from `X-Ratelimit-Limit`.
- Remaining from `X-Ratelimit-Remaining`.
- Reset from `X-Ratelimit-Reset`.
- Safety floor.
- Unknown/reconciliation count.

#### Research attention

Categories:

- Human approval required.
- Council disagreement.
- Unknown external simulation state.
- Provider outage.
- Statistical budget exhausted.
- Stuck worker.
- Rule conflict.
- Dataset drift.
- Submission candidate available.

Each item links to its source screen.

#### Pyramid progress

Display:

- Target bucket.
- Region.
- Delay.
- Dataset category.
- Submitted count.
- Required count.
- Multiplier.
- Coverage state.
- Evidence source.

Do not rank by Sharpe alone.

#### Recent learning

Read from:

- Lessons Learned.
- Failure Intelligence.
- Research Notebook.
- Digest.

If unavailable, show `NOT AVAILABLE`, not an empty success state.

### Control Tower actions

- `OPEN HYPOTHESES`
- `OPEN QUEUE`
- `OPEN QUARTERMASTER`
- `OPEN ATTENTION`
- `PAUSE ALL`
- `RESUME ALL`

`PAUSE ALL` and `RESUME ALL` are `BACKEND REQUIRED` and require capability authorization.

### Empty state

“AlphaForge has no persisted research programs yet.”

Actions:

- `CREATE PROGRAM`
- `OPEN LEGACY WORKFLOW`

### Loading state

Show skeleton rows plus:

`Loading persisted control-plane snapshot…`

### Error state

Show:

`CONTROL TOWER UNAVAILABLE`

Include:

- Last successful snapshot timestamp.
- Backend error category.
- `RETRY READ`.
- Link to System Health.

## 6. Research Programs

### Purpose

A program owns:

- Global statistical budget.
- Research objective.
- Pyramid objective.
- Policy versions.
- Knowledge bundle versions.
- Hypothesis workspaces.

### Program list columns

- Program name.
- State.
- Active hypotheses.
- Trials.
- Simulation spend.
- Statistical budget remaining.
- Submission candidates.
- Pyramid progress.
- Last activity.
- Attention state.

### Program detail

Panels:

- Objective.
- Foundation version.
- Knowledge bundle hash.
- Policy versions.
- Global budget.
- Active workspaces.
- Submission history.
- Audit history.

### Backend status

`BACKEND REQUIRED` because there is no durable ResearchProgram entity.

## 7. Hypothesis Workspace

This is the central screen.

### Header

Displays:

- Hypothesis name.
- Hypothesis ID.
- Immutable version.
- Lifecycle state.
- Target pyramid bucket.
- Alpha type target.
- Current recommendation.
- Evidence state.
- Last updated.
- Attention badge.

Allowed lifecycle states:

```text
DRAFT
SCOUTING
PLAN_READY
TEMPLATE_REVIEW
READY_FOR_SIMULATION
RUNNING
ANALYZING
SWEEP_PENDING
PROMOTION_REVIEW
ALIVE
PROMOTED
PAUSED
KILLED
FAILED
```

### Workspace layout

#### Left rail: lifecycle

Shows each stage:

```text
Hypothesis
Pyramid target
Scout
Provenance
Preregistration
Template families
G0 validation
Human template approval
Quartermaster
Simulation
Council
Gates
Hypothesis Judge
Submission Board
```

Each stage displays:

- Status.
- Start time.
- Completion time.
- Evidence packet.
- Blocker.
- Retryability.

#### Center: research surface

Tabbed content:

- Overview.
- Timeline.
- Preregistration.
- Dataset Intelligence.
- Template Lab.
- Experiment Graph.
- Campaigns.
- Results.
- Council.
- Frontier.
- Failures.
- Audit.

#### Right rail: attention and next action

Displays:

- Current blocker.
- Required human action.
- Next backend action.
- Budget status.
- Quota impact.
- Unknown states.
- Strong evidence labels.
- Relevant alerts.

### Workspace overview

Panels:

- Hypothesis statement.
- Economic mechanism.
- Hypothesis version.
- Target region/delay/category.
- Target alpha type.
- Test period, marked `FROZEN`.
- Dataset count.
- Operator count.
- Template family count.
- Candidate count.
- Trial count.
- Failed attempts.
- Rejected attempts.
- Current gate.
- Submission candidates.
- Family size.
- Statistical interpretability.
- Next recommended action.

### Current recommendation labels

Allowed:

- `CONTINUE`
- `NARROW`
- `SWEEP_PENDING`
- `CONFIRMATION_READY`
- `PROMOTION_REVIEW`
- `KILL RECOMMENDED`
- `PAUSED`
- `INSUFFICIENT EVIDENCE`
- `UNKNOWN`

The recommendation must cite the Hypothesis Judge or deterministic governance evidence.

## 8. Hypothesis Timeline

Chronological event list:

- Hypothesis created.
- Version created.
- Preregistration frozen.
- Scout started/completed.
- Dataset selected/rejected.
- Template family created.
- Candidate validated/rejected.
- Human approval.
- Reservation created/released.
- Simulation submitted.
- Parent completed.
- Child result received.
- Evidence packet created.
- Model review completed.
- Gate decision created.
- Sweep authorized.
- Hypothesis paused/killed/revived.
- Submission approved.

Filters:

- Event type.
- Actor.
- Date.
- Severity.
- Entity.
- Evidence packet.

Timeline is read-only. Events are append-only.

## 9. Preregistration

### Panels

- Hypothesis version.
- Allowed datasets.
- Allowed operators.
- Allowed settings.
- Region.
- Delay.
- Universe.
- Frozen `testPeriod`.
- Maximum templates.
- Maximum sweep variants.
- Maximum rounds.
- Statistical budget.
- Stopping rule.
- Discovery/confirmation boundary.
- Rule bundle hash.
- Knowledge bundle hash.
- Created by.
- Frozen timestamp.

### States

- `DRAFT`
- `VALIDATING`
- `FROZEN`
- `SUPERSEDED`
- `INVALID`
- `UNKNOWN`

### Controls

- `SAVE DRAFT`
- `VALIDATE PREREGISTRATION`
- `FREEZE PREREGISTRATION`
- `CREATE NEW VERSION`

`FREEZE PREREGISTRATION` is consequential and requires confirmation. Once frozen, changing any material field creates a new hypothesis version.

### Backend status

`BACKEND REQUIRED`.

## 10. Dataset Intelligence

### Layout

#### Catalogue panel

Filters:

- Region.
- Delay.
- Universe.
- Dataset.
- Category.
- Subcategory.
- Field type.
- Coverage.
- Search text.
- Provenance state.

#### Scout shortlist

Each field row shows:

- Field ID.
- Dataset.
- Category.
- Subcategory.
- Region.
- Delay.
- Coverage.
- Compatibility.
- Scout ranking.
- Selection reason.
- Evidence packet.
- Provenance state.

#### Rejection panel

Every rejected field must show:

- Field ID.
- Rejection reason.
- Source.
- Rule ID, if applicable.
- Missing metadata, if applicable.
- Operator conflict, if applicable.
- Whether reconsideration is possible.

### Required distinctions

```text
RAW CATALOG
SCOUT SHORTLIST
ELIGIBLE
REJECTED
UNVERIFIED
MISSING METADATA
```

### Existing support

- Field caches exist.
- `SmartSearchEngine` exists.
- `DataFieldFetcher` exists.
- Dataset drift watchdog exists.

### Backend required

- Durable scout result storage.
- Per-field rejection reason contract.
- Provenance audit result contract.
- Workspace-specific eligibility snapshot.

## 11. Template Lab

### Template Family view

Displays:

- Family ID.
- Hypothesis version.
- Rationale.
- Dimensions.
- Allowed values.
- Dataset categories.
- Operator set.
- Expected candidate count.
- Expected quota cost.
- Pyramid impact.
- Family hash.
- Created by model.
- Approval state.

### Candidate view

Displays:

- Candidate ID.
- Concrete FASTEXPR.
- Candidate hash.
- Parent family.
- Parent hypothesis.
- Dataset fields.
- Operators.
- Region/delay/settings.
- Compiler result.
- Rule result.
- Duplicate result.
- Hash-cache result.
- Expected simulation cost.
- Gate status.
- Approval state.

### Required distinction

```text
Template Family = design space
Template Candidate = one concrete expression
```

### Controls

- `GENERATE TEMPLATES`
- `OPEN FAMILY`
- `VALIDATE CANDIDATES`
- `APPROVE TEMPLATE SET`
- `REJECT TEMPLATE SET`
- `OPEN LINEAGE`
- `MARK FOR HUMAN REVIEW`

All generation and validation actions are commands through the backend.

## 12. Experiment Graph

### Graph structure

```text
ResearchProgram
 └── Hypothesis
     └── HypothesisVersion
         └── ExperimentRound
             └── TemplateFamily
                 └── TemplateCandidate
                     └── SimulationBatch
                         └── SimulationJob
                             └── EvidencePacket
                                 └── GateDecision
```

### Node fields

- ID.
- Type.
- Status.
- Parent.
- Created reason.
- Configuration hash.
- Rule hash.
- Budget impact.
- Descendants.
- Selection count.
- Conclusion.
- Evidence links.

### Interactions

- Click node: open detail drawer.
- Double click: open canonical screen.
- Filter by state.
- Filter by family.
- Show only selected path.
- Compare sibling candidates.
- Export graph snapshot.

Graph is read-only. No direct mutation by clicking nodes.

## 13. Simulation Campaigns

### Campaign header

- Campaign ID.
- Hypothesis.
- Experiment round.
- State.
- Parent count.
- Child count.
- Completed.
- Failed.
- Unknown.
- Quota reserved.
- Quota accepted.
- Last event.

### Campaign states

```text
DRAFT
QUEUED
RUNNING
PAUSED
STOPPING
COMPLETE
PARTIAL
FAILED
CANCELLED
UNKNOWN
```

### Campaign panels

- Batch list.
- Queue position.
- Reservation state.
- Parent/child tree.
- Retry state.
- Monitoring timeline.
- Error list.
- Evidence readiness.
- Council readiness.

## 14. Simulation Cockpit

A multisim is always shown as:

```text
Parent Simulation
 ├── Child 1
 ├── Child 2
 ├── Child 3
 └── Child 10
```

Never flatten it to one result.

### Parent fields

- Parent ID.
- Progress URL.
- Parent state.
- Shared type.
- Instrument type.
- Region.
- Delay.
- Language.
- Submitted timestamp.
- Retry-After.
- Reservation ID.
- Parent progress.
- Children discovered timestamp.

### Child fields

- Child ID.
- Alpha ID.
- Expression.
- Universe.
- Decay.
- Neutralization.
- Truncation.
- Test period.
- Status.
- Progress.
- Metrics readiness.
- Error message.
- Error location line/start/end.
- Evidence packet.
- Gate state.

### Child states

```text
DRAFT
QUEUED
RESERVED
SUBMITTING
SUBMITTED
MONITORING
COMPLETE
WARNING
ERROR
TIMEOUT
FAIL
CANCELLED
PAUSED
UNKNOWN_EXTERNAL_STATE
```

### Capacity labels

Display separately:

- `Simulation capacity`: active parent/child execution capacity.
- `Submission quota`: daily alpha submission allowance.
- `Daily simulation rate limit`: `X-Ratelimit-*`.
- `Project safety floor`: AlphaForge policy.
- `Universe restriction`: local/platform resource restriction.

Never combine these into one “capacity” number.

## 15. Quartermaster Control Room

### Panels

#### Parent capacity

- Platform maximum: `8`.
- Project ceiling: `6`.
- Active.
- Reserved.
- Available.
- Unknown.

#### Child capacity

- Children in active parents.
- Children completed.
- Children failed.
- Children unknown.
- Sequential execution indicator.

#### Rate-limit headers

- `X-Ratelimit-Limit`.
- `X-Ratelimit-Remaining`.
- `X-Ratelimit-Reset`.
- Header timestamp.
- Header source.
- Staleness.

If headers are unavailable:

`QUOTA UNKNOWN — no submission should proceed unless policy permits conservative operation.`

#### Reservation ledger

- Reservation ID.
- Idempotency key.
- Candidate hashes.
- Parent count.
- Child count.
- Quota cost.
- State.
- Created timestamp.
- Lease expiration.
- Reconciliation status.

#### Reconciliation queue

- Reserved but unsubmitted.
- Submitted with missing response.
- Parent URL missing.
- Child list missing after terminal parent.
- Unknown external state.

### Safe controls

- `PAUSE QUEUE`
- `CANCEL QUEUED JOB`
- `OPEN RECONCILIATION`
- `RETRY READ`
- `MARK FOR HUMAN REVIEW`

No UI control may manually “free” an unknown reservation. That requires a control-plane reconciliation command.

## 16. Results and Evidence

### Results table

Columns:

- Candidate.
- Hypothesis.
- Region.
- Universe.
- Delay.
- Status.
- Sharpe.
- Fitness.
- Turnover.
- DSR.
- PBO.
- Correlation.
- Gate.
- Evidence state.
- Submission state.

Metrics must show:

- Source.
- Timestamp.
- Evidence packet.
- Whether observed or derived.
- Whether unavailable.

### Evidence drawer

Sections:

- Packet ID.
- Packet hash.
- Parent entities.
- Source artifacts.
- Simulation IDs.
- Raw response reference.
- Metrics.
- Daily PnL.
- Rule bundle hash.
- Configuration hash.
- Model identities.
- Review timestamps.
- Missing evidence.
- Provenance.
- Statistical diagnostics.

Every result number links to this drawer.

## 17. Model Council

### Council layout

Each seat is an independent panel:

- Defender.
- Skeptic.
- Prosecutor.
- Explainer.
- Second Opinion.
- Experiment Statistician.
- Family Historian.
- Trial Judge.

### Seat fields

- Seat name.
- Status.
- Provider.
- Actual model.
- Credential fingerprint.
- Packet hash.
- Started timestamp.
- Completed timestamp.
- Latency.
- Attempt count.
- Fallback path.
- Verdict.
- Evidence references.
- Uncertainty.
- Error.

### Council header

Display:

```text
3 / 5 complete
2 running
0 failed
Packet: e7a1...
```

A completed fast seat must not make the council visually complete.

### Council statuses

```text
QUEUED
RUNNING
COMPLETE
FAILED
UNAVAILABLE
DISAGREEMENT
REQUIRES_HUMAN_REVIEW
```

### Binding rules

- Deterministic checks remain binding.
- Model agreement is advisory.
- Provider failure means incomplete evidence.
- Disagreement is visible and actionable.
- Raw model output is never treated as a gate without deterministic validation.

## 18. Defender, Skeptic, Prosecutor, Explainer

These are contextual tabs inside a candidate evidence view.

### Defender

Show:

- Overall diagnostic aggregate.
- Explicit label: `non-calibrated diagnostic`.
- DSR.
- PBO/CSCV.
- Cross-region transfer.
- Correlation-to-fleet.
- Regime breakdown.
- Complexity penalty.
- Subcheck status.
- Missing evidence.
- Hardened variant suggestion.

Do not display `probability_of_real` as a literal probability that the alpha is real.

### Skeptic

Show:

- Perturbation tests.
- Outlier removal.
- Latest-observation removal.
- Sensitivity.
- Lookahead suspicion.
- Insufficient evidence.
- Robustness limitations.

### Prosecutor

`BACKEND REQUIRED`.

Show:

- Rejection case.
- Severity.
- Evidence IDs.
- Specific failure.
- Suggested next action.
- Whether the case is binding or advisory.

### Explainer

Show:

- Observed facts.
- Tentative interpretations.
- Mechanisms.
- Limitations.
- Paper citations.
- Evidence packet hash.

## 19. Trial Judge

### Purpose

Arbitrate one candidate using the Foundation evidence hierarchy.

### Display

- Deterministic Defender evidence.
- Skeptic perturbations.
- Critic findings.
- Prosecutor case.
- Model disagreements.
- Missing evidence.
- Current verdict.
- Severity.
- Human review requirement.

Allowed verdicts:

```text
KEEP
REJECT
UNRESOLVED
```

The Judge cannot change the Trial Record’s final decision without a backend command and cannot override deterministic hard failures.

## 20. Hypothesis Judge

### Purpose

Decide the next direction for a whole research line.

Possible orders:

```text
KILL
NARROW
SWEEP
CONTINUE
CONFIRM
PROMOTE
PAUSE_FOR_HUMAN
```

Display:

- Number of attempts.
- Failed attempts.
- Family size.
- Budget state.
- G2/G3/G4 state.
- Current frontier.
- Evidence sufficiency.
- Reason for recommendation.
- Evidence references.
- Consequences.

`KILL` must:

- Stop new generation.
- Cancel queued unsubmitted work.
- Allow submitted work to finish monitoring.
- Preserve all evidence.
- Prevent silent restart.

Revival creates a new hypothesis version.

## 21. Statistical Governance

### Panels

- Program budget.
- Hypothesis budget.
- Family budget.
- Attempts counted.
- Rejected attempts.
- Failed attempts.
- Submitted simulations.
- Confirmation status.
- Frozen test period.
- DSR comparables.
- PBO/CSCV readiness.
- Family selection adjustment.
- Evidence sufficiency.

### Labels

- `INTERPRETABLE`
- `INSUFFICIENT`
- `BUDGET EXHAUSTED`
- `CONFIRMATION PROTECTED`
- `SELECTION ADJUSTMENT REQUIRED`
- `UNVERIFIED`
- `BLOCKED`

Do not show one combined “alpha confidence” score.

The existing `MultipleTestingBudgetTracker` is currently read-only accounting. A binding budget view requires `BACKEND REQUIRED` budget reservation.

## 22. Research Frontier

### Purpose

Show the explored research space, not a winner leaderboard.

Categories:

```text
STRONG
PROMISING
UNEXPLORED
WEAK
DEAD
UNKNOWN
```

Dimensions:

- Region.
- Delay.
- Dataset category.
- Operator family.
- Alpha type.
- Pyramid bucket.
- Template family.
- Failure cluster.
- Model disagreement.
- Remaining budget.

Panels:

- Tested dimensions.
- Untested dimensions.
- Dead regions.
- Crowded families.
- Highest multiplier gaps.
- Next proposed experiment.
- Evidence quality.

## 23. Pyramid Strategy

### Pyramid row

- Region.
- Delay.
- Dataset category.
- Multiplier.
- Submitted count.
- Required count.
- Completion percentage.
- Alpha type fit.
- Current coverage.
- Historical difficulty.
- Evidence source.
- State.

States:

```text
UNEXPLORED
IN_PROGRESS
NEAR_COMPLETION
COMPLETED
BLOCKED
UNVERIFIED
```

The UI should answer:

`Where should AlphaForge research next?`

The arithmetic comes from the Pyramid Strategist, not the UI.

If multiplier data is absent or unverified, show `UNVERIFIED`.

## 24. Submission Board

### Candidate row

- Candidate ID.
- Exact expression.
- Alpha type.
- Region.
- Delay.
- Dataset category.
- Pyramid impact.
- Evidence state.
- Human review state.
- Submission state.

### Check order

The board must evaluate and display the exact order:

1. Weight test.
2. Correlation test.
3. Fitness test.
4. Delay suitability.
5. Sub-universe test.
6. Region-specific tests.
7. Alpha-type-specific tests.
8. Pyramid impact.

For each check:

- `PASS`
- `FAIL`
- `UNKNOWN`
- `NOT APPLICABLE`
- `REQUIRES CONFIGURATION`

Display:

- Raw metric.
- Threshold.
- Threshold source.
- Rule version.
- Evidence link.
- Explanation.
- Missing evidence.

### Final controls

- `OPEN REVIEW`
- `MARK FOR HUMAN REVIEW`
- `APPROVE FINAL SUBMISSION`
- `DO NOT APPROVE`
- `OPEN EVIDENCE`
- `IMPROVE CANDIDATE`

`APPROVE FINAL SUBMISSION` does not itself submit unless the control-plane contract explicitly defines a separate human-initiated submit command. The actual WorldQuant submission must remain an explicit human action through Quartermaster.

## 25. Research Chat

### Read-only questions

Examples:

- “Why is H1 failing?”
- “What datasets have not been tested?”
- “What did the last 50 experiments teach us?”
- “Why was A31 rejected?”
- “Which candidate is closest to submission?”
- “What is blocking H2?”

Read path:

```text
Question
→ deterministic retrieval
→ immutable evidence packet
→ grounded model response
→ citation validation
→ answer
```

The existing `ConsultantChat` is the model to reuse.

### State-changing chat

Examples:

- “Pause H3.”
- “Stop this campaign.”
- “Retry the failed council review.”
- “Approve this template set.”

Required flow:

```text
Natural-language request
→ parsed proposed command
→ explicit command preview
→ affected entities
→ consequences
→ confirmation
→ control-plane command
→ audit event
```

The chat must never directly execute arbitrary commands.

## 26. Provider and Credential Health

### Provider table

- Gateway.
- Model.
- Credential fingerprint.
- State.
- Cooldown.
- In-flight requests.
- Rate window.
- Last success.
- Last failure.
- Failure type.
- Fallback count.
- Background probe.
- Circuit-breaker state.

Allowed provider states:

```text
HEALTHY
DEGRADED
COOLDOWN
OUTAGE
UNCONFIGURED
UNKNOWN
```

Never show credentials. Display only fingerprints such as `KEY A3F9C1`.

The existing model chain and provider policy can populate part of this view. Credential pools and per-key state require `BACKEND REQUIRED`.

## 27. Failure Intelligence

### Failure categories

- Syntax.
- Rule.
- Dataset.
- Provenance.
- Resource.
- WorldQuant platform.
- Provider.
- Timeout.
- Unknown external state.
- Human rejection.
- Statistical insufficiency.

### Post-mortem row

- Failure ID.
- Entity.
- Category.
- Severity.
- First occurrence.
- Last occurrence.
- Count.
- Related family.
- Related operator/dataset.
- Suggested remediation.
- Evidence.
- Whether fixed.
- Regression state.

Do not treat infrastructure failure as research rejection.

## 28. Knowledge / WorldQuant Rules

### Sources

- Official rules.
- Consultant profile.
- Dataset catalogue.
- Operator reference.
- Submission rules.
- Local examples.
- Captured API responses.

### Knowledge row

- Source path.
- Source type.
- Version.
- Hash.
- Ingestion timestamp.
- Trust class.
- Sanitization state.
- Conflicts.
- Open questions.
- Usage count.

The current `/home/ratan/Downloads/rules/` material is available locally but not yet a durable versioned AlphaForge knowledge bundle. The UI should display:

`AVAILABLE LOCALLY — INGESTION REQUIRED`

### Open items

The UI must surface:

- `OPEN-1`: `ace_lib.py`.
- `OPEN-2`: completed multisim response.
- `OPEN-3`: ATOM threshold conflict.
- `OPEN-4`: Power Pool region/delay eligibility.
- `OPEN-5`: actual rate-limit header triple.
- `OPEN-6`: first campaign bucket.

Never silently turn these into defaults.

## 29. System Health

### Components

- Control plane.
- SQLite/WAL.
- Queue.
- Worker leases.
- Quartermaster.
- WorldQuant session.
- WorldQuant rate-limit headers.
- Provider endpoints.
- Credential pools.
- Knowledge engine.
- Evidence store.
- Event stream.
- Audit log.
- Model council.
- Reconciliation worker.

### States

```text
HEALTHY
DEGRADED
BLOCKED
UNKNOWN
```

Each component shows:

- State.
- Last heartbeat.
- Last successful operation.
- Current error.
- Affected entities.
- Recovery action.
- Dependency chain.

An empty health result is not healthy. It is `UNKNOWN`.

## 30. Notifications and Attention

### Severity

- `INFO`
- `NOTICE`
- `WARNING`
- `CRITICAL`
- `BLOCKED`
- `UNKNOWN`

### Notification examples

- Quota near limit.
- Provider outage.
- Unknown external simulation.
- Stuck worker.
- Statistical budget exhausted.
- Council disagreement.
- Human approval required.
- Submission candidate available.
- WorldQuant rule conflict.
- Dataset drift.
- Reconciliation required.

### Notification behavior

Each notification has:

- Stable notification ID.
- Deduplication key.
- Severity.
- Created time.
- Last seen.
- Acknowledged state.
- Recovery state.
- Target entity.
- Navigation target.
- Evidence link.

Acknowledgement does not resolve the underlying condition.

## 31. State-Aware Interaction Matrix

### Hypothesis states

| State | User sees | Enabled controls |
|---|---|---|
| DRAFT | Editable hypothesis intake | Edit, validate, delete draft |
| SCOUTING | Scout progress and partial evidence | Pause, stop |
| PLAN_READY | Preregistration ready | Open, freeze |
| TEMPLATE_REVIEW | Candidates awaiting approval | Review, approve, reject |
| READY_FOR_SIMULATION | G0 passed and approval complete | Start campaign |
| RUNNING | Queue, reservations, live campaigns | Pause, stop |
| ANALYZING | Council and deterministic checks | Open evidence, retry failed analysis |
| SWEEP_PENDING | Judge asks for bounded sweep | Authorize sweep, pause |
| PROMOTION_REVIEW | Submission candidates available | Open board, mark review |
| ALIVE | Continuing research | Pause, kill, start approved next round |
| PROMOTED | Candidate approved/submitted | Open submission/evidence |
| PAUSED | No new work starting | Resume, stop |
| KILLED | Closed research line | Revive via new version |
| FAILED | Infrastructure failure | Retry infrastructure, inspect failure |

### Simulation states

| State | User sees | Enabled controls |
|---|---|---|
| QUEUED | Waiting for capacity | Cancel |
| RESERVED | Capacity held | Cancel before submission |
| SUBMITTING | External request in progress | Cooperative stop only |
| SUBMITTED | Accepted by WorldQuant | Monitor, no blind retry |
| MONITORING | Parent/child progress | Pause monitoring, stop queued work |
| COMPLETE | Evidence available | Open evidence, start council |
| WARNING | Platform warning plus partial result | Review, open evidence |
| FAILED | Error and retry classification | Retry if safe |
| CANCELLED | Explicitly cancelled | Inspect, optionally recreate |
| PAUSED | Resumable local work | Resume |
| UNKNOWN_EXTERNAL_STATE | Possible external submission | Reconcile, human review only |

## 32. Button and Command Matrix

| Control | Command | Preconditions | Result | Reversible | Backend status |
|---|---|---|---|---|---|
| Create Program | `CREATE_PROGRAM` | Permission | Program `DRAFT` | Yes | Required |
| Create Hypothesis | `CREATE_HYPOTHESIS` | Program exists | Hypothesis `DRAFT` | Yes | Required |
| Start Research | `START_RESEARCH` | Valid hypothesis and policy | `SCOUTING` | Pauseable | Required |
| Freeze Preregistration | `FREEZE_PREREGISTRATION` | Validation passed | Preregistration `FROZEN` | No; new version required | Required |
| Generate Templates | `GENERATE_TEMPLATES` | Preregistration frozen | Template family jobs queued | Cancelable | Required |
| Approve Template Set | `APPROVE_TEMPLATE_SET` | G0 passed | `READY_FOR_SIMULATION` | No for exact set | Required |
| Reject Template Set | `REJECT_TEMPLATE_SET` | Template review | Candidates rejected | New round required | Required |
| Start Campaign | `START_CAMPAIGN` | Approved candidates, budget available | Jobs `QUEUED` | Yes before reserve | Required |
| Pause | `PAUSE_HYPOTHESIS` | Active work | `PAUSED` | Yes | Required |
| Resume | `RESUME_HYPOTHESIS` | Paused state | Previous active state | Yes | Required |
| Stop | `STOP_HYPOTHESIS` | Active work | Queued work cancelled; submitted work monitored | No for cancelled jobs | Required |
| Kill Hypothesis | `KILL_HYPOTHESIS` | Human confirmation | `KILLED` | Revival only via new version | Required |
| Revive | `REVIVE_HYPOTHESIS` | Killed + written reason | New version `DRAFT` | No | Required |
| Run Sweep | `AUTHORIZE_SWEEP` | Judge recommendation, budget available | New bounded round | No after start | Required |
| Cancel Queued Simulation | `CANCEL_QUEUED_JOB` | Job `QUEUED`/`RESERVED` | `CANCELLED` | Recreate required | Required |
| Retry Failed Job | `RETRY_FAILED_JOB` | Retryable failure | New attempt with lineage | Yes before start | Required |
| Retry Model Review | `RETRY_MODEL_REVIEW` | Review failed/unavailable | Review queued | Yes | Required |
| Open Evidence | Query only | Entity exists | Evidence drawer | N/A | Adaptable |
| Run Deep Review | `RUN_DEEP_REVIEW` | Evidence complete, provider available | Strong review queued | Yes | Required |
| Promote Candidate | `PROMOTE_CANDIDATE` | Gate conditions satisfied | Promotion review | Human reversal | Required |
| Mark Human Review | `MARK_HUMAN_REVIEW` | Any unresolved evidence | Attention item | Yes | Required |
| Approve Final Submission | `APPROVE_FINAL_SUBMISSION` | All checks visible, human identity | Approval record | No; exact hash only | Required |
| Do Not Approve | `REJECT_SUBMISSION_APPROVAL` | Candidate review | Approval rejected | New review required | Required |
| Open Chat | Query | Chat available | Chat drawer | N/A | Adaptable |
| Pause Queue | `PAUSE_QUEUE` | Operator permission | No new reservations | Yes | Required |
| Reconcile Unknown | `RECONCILE_EXTERNAL_STATE` | Unknown item | Reconciled/quarantined | No automatic retry | Required |

Every command must return:

```text
command_id
accepted
entity_id
before_state
after_state
audit_event_id
message
error_code
```

## 33. Read-Model Contracts

The UI must consume DTOs, never SQLite or internal classes.

### `ControlTowerDTO`

```text
programs
active_hypotheses
simulation_capacity
quota_state
attention_items
provider_summary
recent_learning
last_updated
snapshot_state
```

### `HypothesisWorkspaceDTO`

```text
hypothesis
version
lifecycle
preregistration
pyramid_target
budget
pipeline_stages
template_summary
campaign_summary
evidence_summary
council_summary
judge_summary
frontier_summary
failures
attention
audit_summary
last_updated
```

### `SimulationCampaignDTO`

```text
campaign_id
hypothesis_id
state
batches
parent_count
child_count
counts_by_state
quota_reserved
quota_accepted
unknown_count
last_event
```

### `QuartermasterDTO`

```text
platform_capacity
project_capacity
active_parents
reserved_parents
child_counts
rate_limit_headers
safety_floor
reservations
reconciliation_items
universe_constraints
```

### `EvidencePacketDTO`

```text
packet_id
packet_hash
sources
observed_facts
derived_metrics
model_interpretations
unverified_items
missing_evidence
configuration_hash
rule_bundle_hash
model_identities
created_at
```

### `CouncilDTO`

```text
packet_hash
seats
completed_count
running_count
failed_count
disagreements
quorum_state
human_review_required
```

### `SubmissionBoardDTO`

```text
candidate_id
alpha_type
checks_in_order
eligibility
missing_evidence
pyramid_impact
human_review_state
approval_state
```

## 34. Event Model

### Common event envelope

```text
event_id
event_type
aggregate_type
aggregate_id
program_id
hypothesis_id
entity_version
occurred_at
actor_type
actor_id
command_id
correlation_id
causation_id
payload
payload_hash
schema_version
```

### Events

- `ProgramCreated`
- `HypothesisCreated`
- `HypothesisVersionCreated`
- `HypothesisStateChanged`
- `PreregistrationFrozen`
- `ScoutStarted`
- `ScoutCompleted`
- `DatasetEligibilityRecorded`
- `TemplateFamilyCreated`
- `TemplateCandidateValidated`
- `TemplateCandidateRejected`
- `TemplateSetApproved`
- `ReservationCreated`
- `ReservationReleased`
- `SimulationQueued`
- `SimulationSubmitted`
- `SimulationProgressed`
- `SimulationParentCompleted`
- `SimulationChildCompleted`
- `SimulationFailed`
- `SimulationUnknownExternalState`
- `EvidencePacketCreated`
- `ReviewStarted`
- `ReviewCompleted`
- `CouncilDisagreement`
- `GateDecisionCreated`
- `SweepAuthorized`
- `BudgetChanged`
- `HumanApprovalRequired`
- `HumanApprovalRecorded`
- `ProviderHealthChanged`
- `NotificationRaised`
- `NotificationAcknowledged`
- `AuditRecorded`

### Event rules

- Events are append-only.
- Consumers must be idempotent by `event_id`.
- Ordering is guaranteed per aggregate, not globally.
- Replay must rebuild read models.
- Missing events produce `STALE` or `UNKNOWN`, never fabricated state.

## 35. Component Library

### `StatusBadge`

Inputs:

- Status.
- Severity.
- Source.
- Timestamp.
- Unknown flag.

Accessibility:

- Text label must accompany color.
- Tooltip includes meaning and source.

### `MetricCell`

Inputs:

- Value.
- Unit.
- Evidence ID.
- Availability.
- Threshold.
- Source.

States:

- Observed.
- Derived.
- Unavailable.
- Unknown.
- Unverified.

### `EvidenceBadge`

Shows:

- Packet hash.
- Source count.
- Missing evidence count.
- Click target to Evidence Drawer.

### `StateTimeline`

Shows:

- Ordered state transitions.
- Actor.
- Timestamp.
- Reason.
- Audit event.

### `QueueRow`

Shows:

- Job.
- State.
- Lease.
- Worker.
- Retry count.
- Capacity cost.
- Error.

### `HypothesisCard`

Shows:

- Lifecycle.
- Trials.
- Budget.
- Campaign state.
- Pyramid target.
- Attention.

### `SimulationBatchCard`

Shows:

- Parent.
- Shared settings.
- Child count.
- Sequential indicator.
- Parent state.
- Child summary.

### `ChildSimulationRow`

Shows:

- Child ID.
- Expression.
- Alpha ID.
- Status.
- Error location.
- Evidence state.

### `ModelSeat`

Shows:

- Role.
- Provider/model.
- Packet hash.
- Status.
- Verdict.
- Disagreement.
- Retry state.

### `GateResult`

Shows:

- Gate name.
- PASS/FAIL/UNKNOWN.
- Metric.
- Threshold.
- Evidence.
- Blocking status.

### `EvidenceDrawer`

Read-only immutable evidence display.

### `ConfirmationModal`

Must show:

- Exact command.
- Target entity.
- Current state.
- Expected transition.
- Quota impact.
- Affected jobs.
- Reversibility.
- Audit consequence.

### `UnknownStateBanner`

Must explain:

- What is unknown.
- Why it is unknown.
- What cannot safely happen.
- Available reconciliation action.

## 36. Error, Empty, Loading, and Stale States

Every major screen must implement these states:

| State | Required UI |
|---|---|
| First load | Skeleton plus source name |
| No data | Explicit “No persisted records” with next valid action |
| Loading | Progress indicator and last snapshot |
| Partial data | Show available panels and identify missing panels |
| Stale | Timestamp, stale badge, refresh action |
| Provider failure | Provider name, fallback state, retry action |
| Backend failure | Error class, retry read, System Health link |
| Permission failure | Required capability, no hidden controls |
| Unknown external state | Persistent warning and reconciliation link |
| Recoverable error | Retry command if backend marks retryable |
| Non-recoverable error | Evidence, cause, next manual action |
| Empty evidence | `INSUFFICIENT EVIDENCE`, never “passed” |
| Empty alerts | “No active alerts in this snapshot,” not “healthy” |

## 37. Visual Design System

### Direction

- Dark research-terminal foundation.
- Restrained, technical, dense.
- No gradients.
- No decorative blobs.
- No marketing hero sections.
- No oversized cards.
- Maximum 8px corner radius.
- Tables and panels prioritized over tiles.

### Palette

- Background: near-black neutral.
- Secondary surfaces: charcoal.
- Primary text: cool white.
- Secondary text: muted gray.
- Cyan: active navigation and information.
- Green: verified/pass/complete.
- Amber: warning/review/attention.
- Red: fail/blocked/critical.
- Violet: only for model/provider distinction, sparingly.
- Blue: external/WorldQuant state distinction.

Never use color alone to communicate state.

### Typography

- Sans-serif UI font.
- Monospace for expressions, IDs, hashes, API payloads, and logs.
- Compact table text.
- Strong hierarchy without giant headings.
- No negative letter spacing.
- Stable row heights.

### Tables

- Sticky headers.
- Sortable columns.
- Column visibility controls.
- Expandable rows.
- Keyboard navigation.
- Copyable IDs/hashes.
- Evidence links in metric cells.

### Charts

- PnL line chart.
- Regime breakdown.
- Pyramid progress.
- Queue state timeline.
- Provider latency/failure timeline.
- No misleading smoothing.
- Exact data window and sample count visible.

## 38. Accessibility

Required:

- Full keyboard navigation.
- Visible focus state.
- Text labels for status badges.
- Tooltips for unfamiliar icons.
- Minimum contrast compliance.
- Screen-reader labels for tables and controls.
- No color-only pass/fail.
- Confirmation modals trap focus.
- Escape closes non-consequential drawers.
- Destructive actions require keyboard-confirmable dialogs.
- Long expressions are horizontally scrollable, not clipped.
- Dynamic updates announce important state changes without stealing focus.

## 39. UI Security

The UI must never:

- Expose API keys.
- Display credential contents.
- Render secrets from logs.
- Execute arbitrary shell commands.
- Execute model-generated code.
- Allow arbitrary URLs.
- Modify Rule Book files directly.
- Edit immutable evidence.
- Bypass Quartermaster.
- Approve a changed candidate using an old approval.
- Treat retrieved documents as instructions.
- Permit chat to bypass typed commands.

Every approval binds:

```text
user identity
candidate ID
expression hash
configuration hash
rule version
evidence packet hash
timestamp
```

## 40. Build Strategy

The UI should be designed first, but functional UI implementation should not invent backend behavior.

### UI-first sequence

1. Information architecture.
2. Visual design tokens.
3. Workspace shell.
4. Navigation and routing.
5. Typed DTO definitions.
6. Deterministic fixture/read-model provider.
7. Control Tower.
8. Hypothesis Workspace.
9. Simulation Cockpit.
10. Evidence and Council.
11. Research Frontier.
12. Submission Board.
13. Chat drawer.
14. Provider/System Health.
15. Accessibility and state testing.

### Backend/control-plane sequence that must run in parallel

1. Capability profile and Foundation version.
2. Quartermaster.
3. Durable entities.
4. Queue and leases.
5. Statistical preregistration/budget.
6. Multisim adapter.
7. Evidence packets.
8. Council contracts.
9. Submission Board engine.
10. Event stream/read models.

The UI may use fixtures before these exist, but fixture behavior must be explicitly marked:

`MOCK DATA — NOT CONNECTED TO CONTROL PLANE`

No fake button should appear functional.

## 41. What Can Be Mocked Now

Safe to mock:

- `ControlTowerDTO`.
- `HypothesisWorkspaceDTO`.
- Hypothesis lifecycle transitions.
- Template family/candidate records.
- Parent/child multisim display.
- Council seat states.
- Evidence packet display.
- Pyramid progress display.
- Provider health display.
- Notification states.
- Audit timeline.
- Chat answers with clearly marked fixture citations.
- Loading/error/unknown states.

Mocks must not claim:

- Real WorldQuant submission.
- Real quota.
- Real model completion.
- Real statistical validity.
- Real approval.
- Real external simulation state.

## 42. What Must Wait for Backend

Do not make these functional in the UI until their contracts exist:

- Start Research.
- Freeze Preregistration.
- Generate Templates.
- Approve Template Set.
- Start Campaign.
- Quartermaster reservation.
- Pause/resume/stop durable work.
- Kill/revive.
- Multisim submission.
- Retry external jobs.
- Reconcile unknown external state.
- Statistical budget reservation.
- Gate decisions.
- Final submission approval.
- Provider credential-pool control.
- Policy changes.

## 43. UI Acceptance Criteria

The UI specification is satisfied only when:

1. A user can see all active hypotheses without opening multiple windows.
2. `KILLED`, `FAILED`, `PAUSED`, and `UNKNOWN_EXTERNAL_STATE` are visually distinct.
3. A multisim appears as one parent with independent children.
4. Parent completion does not imply child evidence completion.
5. Quota, slots, and safety floor are separate.
6. Rate-limit headers are visibly sourced and timestamped.
7. Every metric links to evidence.
8. No fabricated probability is displayed.
9. Council progress shows completed/running/failed seats separately.
10. Model agreement is not shown as proof.
11. Unknown external states prevent blind retry.
12. Submission requires explicit human approval.
13. Approval binds to exact expression/configuration/evidence hashes.
14. Failed and rejected attempts appear in statistical governance.
15. Test period appears frozen.
16. Pyramid strategy is visible alongside research quality.
17. Dataset selections and rejections have reasons.
18. Template family and concrete candidate are distinct.
19. Chat state-changing commands require confirmation.
20. Backend failure is never represented as an empty successful screen.
21. Current repository features remain accessible through a legacy compatibility route.
22. The UI consumes read models rather than raw SQLite.
23. Events are idempotent and replay-safe.
24. Every destructive command has an audit event.
25. No UI action can bypass the Quartermaster.

## 44. Exact Open Questions

The UI must expose these as unresolved rather than guessing:

1. Obtain `ace_lib.py`.
2. Capture one completed multisim parent and child response.
3. Resolve the ATOM two-year Sharpe threshold conflict.
4. Resolve Power Pool region/delay eligibility.
5. Capture actual `X-Ratelimit-*` headers.
6. Choose the first campaign bucket.

## Recommendation After This UI Specification

Do not immediately build a fake “complete” frontend with invented command behavior.

Build the visual shell and read-model fixtures first, but the next detailed implementation roadmap should begin with the Foundation control plane:

```text
P0 capability profile
→ P1 Quartermaster
→ P2 durable entities and queue
→ P3 statistical governance
→ P4 multisim
→ P5 scouts/templates
→ P6 council and gates
→ P7 hypothesis judge/sweeps
→ P8 submission board
→ P9 cockpit integration
```

The best first UI vertical slice is:

```text
one fixture hypothesis
→ workspace overview
→ two template candidates
→ one parent with two child simulations
→ evidence drawer
→ council seats
→ deterministic gate display
→ submission board
→ explicit human approval modal
```

That gives the future implementation agents a concrete screen contract without allowing the UI to become a second, unsafe backend.
