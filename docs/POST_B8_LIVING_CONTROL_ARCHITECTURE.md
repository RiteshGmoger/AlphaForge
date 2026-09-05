# AlphaForge Post-B8 Living Control Architecture

**Status:** architecture proposal for work after the current B0-B8 program is complete.

**Purpose:** turn the finished AlphaForge system into a living, observable, repairable,
continuously improving research operating system without weakening its deterministic proof
kernel or crossing WorldQuant's automation boundary.

**Scope rule:** this document does not change B8. It consumes the completed B0-B8 system as
its substrate and defines a separate control-intelligence program above it.

---

## 1. Executive decision

Build a new **Living Control Plane** above AlphaForge.

It is not one large model with unrestricted access. It is a system of deterministic
observation, graph, incident, action, verification, memory, evolution, and resource engines.
Models are used only where interpretation or proposal generation is valuable. Every fact,
permission, state transition, action, and promotion remains typed, recorded, bounded, and
replayable.

The central idea is:

> Every meaningful atom in AlphaForge must emit durable facts, appear in a live dependency
> graph, declare its invariants and capabilities, and be reachable through a controlled action
> broker. When anything changes, the graph computes what is affected, the system revalidates
> it, and the result becomes new durable knowledge.

This creates the "AI inside the whole system" capability without giving a model raw shell,
database, credential, WorldQuant, or self-modification authority.

```text
 B0-B8 AlphaForge
 jobs | stores | agents | models | files | tests | policies | data | WorldQuant state
                                  |
                    transaction-local outboxes
                                  |
                                  v
                    UNIVERSAL FLIGHT RECORDER
                                  |
              +-------------------+-------------------+
              |                   |                   |
              v                   v                   v
       LIVE SYSTEM GRAPH    INCIDENT ENGINE     RESOURCE GOVERNOR
              |                   |                   |
              +-------------------+-------------------+
                                  |
                                  v
                     OPERATIONS INTELLIGENCE
                       diagnose and propose
                                  |
                                  v
                         ACTION BROKER
                 typed capabilities, leases, rollback
                                  |
                                  v
                       VERIFICATION ENGINE
                                  |
                    pass -> learn / fail -> rollback
                                  |
              +-------------------+-------------------+
              v                   v                   v
        KNOWLEDGE FABRIC     POLICY EVOLUTION    CAPABILITY FOUNDRY
```

---

## 2. What the repository already does well

The new plane must extend, not replace, these strengths:

1. The research plane proposes and the Quartermaster alone reaches WorldQuant
   (`README.md` lines 37-52).
2. Attempts, including losers, are counted for statistical governance.
3. B4 provides durable jobs, leases, checkpoints, dead letters, and cancellation.
4. B5 provides preregistration, budget reservation, and a confirmation firewall.
5. B6 and B7 use immutable snapshots, deterministic hashes, replay identities, and explicit
   unknown states.
6. B8 adds a durable event outbox, council/gate/judge state, Sentinel findings, read-model
   projections, and a typed AI read/proposal surface.
7. Agent coordination already proves that leases, an append-only journal, recovery, and
   generated status views are useful beyond research jobs.

These mechanisms are strong locally. The missing capability is a global system that connects
them and reasons over their combined state.

---

## 3. Verified bottlenecks in the current architecture

### 3.1 State is fragmented across independent owners

AlphaForge has multiple SQLite owners: Trial Records, backtests, governance, Quartermaster,
entities, queue, B6 fields, B7 simulation/evidence, B8 integration state, agent coordination,
lessons, and legacy decision storage. This is correct for ownership, but no global record
currently answers:

- which operation caused rows in several stores;
- which code/config/rule/model versions produced them;
- which downstream projections and decisions depend on them;
- what must be invalidated if any source changes;
- whether a cross-store workflow is complete, partial, or orphaned.

The solution is not one giant database transaction. It is transaction-local outboxes plus an
idempotent global fact collector.

### 3.2 Monitoring is local rather than systemic

Current monitors inspect specific domains: dataset drift, alpha health, fleet correlation,
provider health, quota, queue state, and B8 Sentinel thresholds. `AlertSystem` deduplicates in
an in-memory set, so restart loses its deduplication history. Several legacy call sites log
free-text exceptions to the console. No durable incident object joins all symptoms into one
causal timeline.

### 3.3 Correlation and causation identity is incomplete

B7 has strong per-child correlation identities and B2/B8 events have correlation and
causation fields. They do not yet span every file read, model call, job attempt, store write,
policy decision, UI command, test run, and agent work order.

### 3.4 Architecture knowledge is static prose

The repository documents its architecture well, but the running system does not maintain a
machine-checkable component registry saying what every component reads, writes, emits,
depends on, protects, and invalidates.

### 3.5 Failure records do not form one learning loop

There are Trial Record failures, queue dead letters, B7 quarantines, B8 findings, agent
mistakes, regret reports, logs, alerts, and provider failures. These are not one incident
memory with recurrence fingerprints, cause candidates, repairs, verification evidence, and
known runbooks.

### 3.6 Safe repair authority does not exist

B8's research assistant is correctly read/propose only. The system also needs a distinct
operations identity that may perform a narrow set of reversible local actions, such as
pausing intake, isolating a plugin, rebuilding a shadow projection, or restarting a stateless
worker. Today these actions are either manual, component-specific, or absent.

### 3.7 Change impact is not computed globally

A changed field snapshot, rule bundle, schema, prompt, provider policy, source file, test,
threshold, or data classification can affect many downstream artifacts. No engine currently
traverses those dependencies and creates the required revalidation plan.

### 3.8 Memory exists, but context is not continuously compiled

The Memory Bank, lessons ledger, prompt memory, genealogy, regret ledger, and research Git
store useful material. No service continuously turns new facts into small, current,
contradiction-aware component briefs for agents. As history grows, every future agent will
otherwise repeat expensive searches or receive an unbounded prompt.

### 3.9 Evolution components are not safe enough to govern the system

There is no self-evolution path to disable. Measured 2026-09-06: no module under `generation_two/`
or `generation_one/` calls `exec`, `eval`, or `compile` on generated source — the only textual match
in `core/` is a docstring example — and `core/plugins/plugin_system.py` loads through
`importlib.metadata.entry_points()`, which is installed packages rather than generated text.

The one static-substring mechanism the repository does have is not a would-be sandbox either.
`core/ai_interface/contracts.py` refuses a `TypedQuery` field whose name or value is
statement-shaped, pairs that refusal with a positive ASCII-identifier allowlist so that a marker
list is not the only guard, says in its own annotation that it is "deliberately not a sanitiser",
and records that "§6.6 has no interpreter". Nothing executes what it inspects.

So the requirement here is a forward constraint, not the description of a feature someone switched
off. Continuous improvement must operate on versioned policies first; generated code, if ever
attempted, belongs in disposable isolated capsules with no credentials, network, or production
stores. See F18 in `docs/DOC_CODE_RECONCILIATION.md` for the measurement this paragraph replaced.

### 3.10 Resource and retention policy is incomplete

B8 explicitly defers event, packet, finding, and audit retention. Replay duration, write
contention, thresholds, database growth, and UI refresh latency are unmeasured. A living
system needs budgets and backpressure for disk, database growth, CPU, memory, model tokens,
API reads, simulation quota, wall time, and human attention.

---

## 4. Non-negotiable invariants

The Living Control Plane adds invariants; it does not weaken B0-B8 invariants.

1. **Whole visibility does not mean raw authority.** Models see typed, classified read
   models and incident packets, not unrestricted files, SQL, shell, sockets, or credentials.
2. **Every action uses a capability.** If no typed capability exists, the action is
   impossible, not merely discouraged by a prompt.
3. **Observation is append-only.** Raw facts are never edited to match a later explanation.
4. **Derived state names its sources.** Every diagnosis, summary, graph edge, policy score,
   and recommendation cites event/artifact identities.
5. **Unknown remains unknown.** Missing telemetry, inconclusive reconciliation, unobserved
   counterfactuals, and model disagreement never become a guessed fact.
6. **No central dual write.** A domain transaction writes its own state and local outbox in
   one transaction. The global collector consumes later.
7. **At-least-once transport, exactly-once effect.** Collectors may replay; stable event IDs
   and sequence checks prevent duplicate state effects.
8. **Every automatic action is reversible or containment-only.** Irreversible changes require
   human confirmation.
9. **Every repair has a verifier.** "Command returned success" is not proof that the system
   is repaired.
10. **Every promoted policy has a rollback.** A policy without a previous version, expiration,
    objective, and rollback condition cannot activate.
11. **The proof kernel cannot self-modify.** Quartermaster, compliance, Defender math,
    statistical accounting, evidence hashing, approval binding, event verification, action
    broker, and egress policy are protected.
12. **WorldQuant boundaries remain absolute.** No automated hypothesis origination, no
    automated final submission, no undocumented endpoint, no scraping, no alpha code sharing,
    no noise added to reduce correlation.
13. **Learning does not reuse holdout evidence improperly.** A past OS result may teach future
    workflow policy; it may not be used to mutate and resubmit the same frozen candidate as if
    OS were discovery data.
14. **Growth requires registration.** A new component cannot become active until it declares
    its manifest, events, stores, capabilities, health probe, invariants, retention, data
    classification, runbooks, and tests.

---

## 5. Component Registry: make the architecture executable

Every runtime component registers a versioned `ComponentManifest`.

```python
@dataclass(frozen=True)
class ComponentManifest:
    component_id: str
    component_version: str
    code_paths: tuple[str, ...]
    owner_domain: str
    criticality: str
    inputs: tuple[str, ...]
    outputs: tuple[str, ...]
    stores_read: tuple[str, ...]
    stores_written: tuple[str, ...]
    event_types_emitted: tuple[str, ...]
    event_types_consumed: tuple[str, ...]
    dependencies: tuple[str, ...]
    capabilities: tuple[str, ...]
    protected_by: tuple[str, ...]
    health_probe: str
    invariants: tuple[str, ...]
    runbooks: tuple[str, ...]
    data_classes: tuple[str, ...]
    retention_policy: str
    test_modules: tuple[str, ...]
```

### 5.1 Registry sources

The live graph combines four evidence sources:

1. **Declared:** component manifests, schemas, command catalogues, event registries.
2. **Static observed:** Python import graph, symbol references, file ownership, test citations.
3. **Runtime observed:** traces, event causation, store access, model routes, action results.
4. **Database observed:** foreign keys, outbox aggregate identities, migration history.

Each edge records its source and confidence. A declared dependency absent at runtime is not
automatically wrong; an observed dependency absent from the manifest is `MANIFEST_DRIFT`.

### 5.2 Registration gate

A package cannot be enabled if any of these are missing:

- stable component identity and semantic version;
- health probe with `HEALTHY / DEGRADED / UNAVAILABLE / UNKNOWN`;
- event schema and payload classification;
- at least one invariant;
- timeout and resource budget;
- failure and retry policy;
- retention owner;
- capability declaration;
- focused tests and one realistic failure test;
- dependency and impact declarations.

This is how the architecture grows without invisible modules accumulating over time.

---

## 6. Universal Flight Recorder

### 6.1 One operational event envelope

Every domain event, command, model call, job transition, error, invariant result, file change,
schema change, resource sample, test result, agent work item, and human decision maps to a
single envelope shape.

```python
@dataclass(frozen=True)
class OperationsEvent:
    event_id: str
    event_type: str
    schema_version: int
    source_component: str
    source_instance: str
    occurred_at: str
    observed_at: str
    sequence: int
    trace_id: str
    span_id: str
    parent_span_id: str | None
    correlation_id: str | None
    causation_id: str | None
    actor_type: str
    actor_id: str
    entity_refs: tuple[str, ...]
    operation: str
    outcome: str
    severity: str
    payload_hash: str
    payload_ref: str | None
    code_revision: str
    config_hash: str
    rule_bundle_hash: str | None
    policy_bundle_id: str | None
    model_link: str | None
    data_class: str
    retention_tier: str
```

### 6.2 Local outbox rule

Every writable store owns an outbox in the same database. Domain state and outbox row commit
atomically. The global collector never participates in the domain transaction.

Legacy modules without a store use a small local WAL spool. If the global operations database
is unavailable, producers continue writing locally until collection resumes.

### 6.3 Sequence and gap detection

Each component instance emits a monotonic sequence. The collector records a durable
`EVENT_GAP` when it sees 41 after 39. It does not silently assume event 40 never mattered.

### 6.4 Process-wide failure capture

Instrumentation must cover:

- normal structured events;
- uncaught main-thread exceptions;
- `threading.excepthook` failures;
- asyncio loop exception handlers;
- unraisable exceptions;
- warnings promoted by policy;
- worker/subprocess exit codes and signals;
- test collection and execution failures;
- database integrity and migration failures;
- HTTP/provider failures after redaction;
- lease/heartbeat gaps;
- UI command failures;
- model schema/citation failures;
- resource exhaustion and operating-system termination evidence when detectable.

### 6.5 Honest limit of "every error"

No software can record an exception after sudden power loss before any byte is written. The
guarantee is therefore:

> Every error that reaches an instrumented boundary is durably recorded, and every detectable
> unexplained disappearance is represented as a heartbeat/trace gap with `cause=UNKNOWN`.

A hard kill may yield a crash inference, not an invented stack trace.

### 6.6 Crash capsule

Before risky work, each worker maintains a bounded redacted crash capsule containing:

- last N event IDs, not raw secrets;
- current trace and open spans;
- current job/action identity;
- code/config/policy hashes;
- resource sample;
- held leases and reservations;
- checkpoint identity;
- last successful durable write.

On restart, the supervisor attaches the capsule to the inferred incident.

### 6.7 Error ledger: the permanent failure memory

The flight recorder also writes a normalized `ErrorRecord` for every failure or unexplained
gap. This is separate from a log line and survives process, worker, projection, and model
restarts.

```python
@dataclass(frozen=True)
class ErrorRecord:
    error_id: str
    incident_id: str | None
    fingerprint: str
    error_kind: str
    boundary: str
    trace_id: str | None
    source_event_ids: tuple[str, ...]
    affected_node_ids: tuple[str, ...]
    before_change_set_id: str | None
    attempted_action_ids: tuple[str, ...]
    verifier_ids: tuple[str, ...]
    state: str
    evidence_hash: str
    first_seen_at: str
    last_seen_at: str
```

The ledger stores the redacted error, evidence references, blast-radius estimate, attempted
repairs, verification outcome, and the eventual lesson. It never stores a secret traceback or
rewrites an old error after a later diagnosis. Repeated occurrences link to the same
fingerprint while retaining every occurrence and its component/version context. An error that
has no exception (power loss, hard kill, lost heartbeat) is still represented as a gap record
with an explicit `UNKNOWN` cause.

---

## 7. Live System Graph

### 7.1 Node types

The graph contains:

- components and component versions;
- processes, workers, agents, and model links;
- files, symbols, packages, and commits;
- tests, review gates, and evidence-map citations;
- databases, tables, schemas, migrations, rows, and projections;
- queues, jobs, leases, reservations, and checkpoints;
- events, traces, incidents, actions, and runbooks;
- policies, prompts, configs, thresholds, and rule bundles;
- datasets, fields, snapshots, hypotheses, families, trials, packets, and alphas;
- external endpoints, provider keys by fingerprint, and platform capabilities;
- resources: disk, memory, CPU, tokens, quota, time, and human-review queues.

### 7.2 Edge types

Important edges include:

`IMPORTS`, `CALLS`, `READS`, `WRITES`, `EMITS`, `CONSUMES`, `DERIVES`, `DEPENDS_ON`,
`INVALIDATES`, `TESTED_BY`, `PROTECTED_BY`, `GOVERNED_BY`, `USES_MODEL`, `HOLDS_LEASE`,
`OWNS`, `PROJECTS`, `CITES`, `CAUSED_BY`, `REPAIRED_BY`, `VERIFIED_BY`, and `SUPERSEDES`.

### 7.3 Temporal graph

Edges have `valid_from` and `valid_to`. The question is not only "what depends on this?" but
"what depended on this when decision D was made?" Historical explanations use the graph
version that existed at that time.

### 7.4 Graph drift

The reconciler compares declared and observed graphs:

- observed write not declared -> `UNDECLARED_WRITE_PATH`, severe;
- new network reachability -> `EGRESS_SURFACE_CHANGED`, fatal until reviewed;
- protected component imported by generated/plugin code -> containment;
- manifest declares a test that no longer exists -> registration failure;
- code path exists with no component owner -> `ORPHAN_COMPONENT`;
- store table has no retention owner -> `UNOWNED_STATE`;
- event type has no registered consumer or retention -> warning;
- action handler is reachable outside Action Broker -> fatal capability bypass.

---

## 8. Change Impact and Global Invalidation Engine

Whenever anything changes, the engine computes the transitive consequences before claiming
the system is current.

### 8.1 Change sources

- source file or dependency version;
- schema/migration/trigger/index;
- component manifest;
- event schema;
- rule bundle or platform fact;
- prompt/model/provider route;
- policy/threshold/config;
- dataset/field availability or content hash;
- account capability/tier/quota;
- test/evidence-map citation;
- plugin or external capability;
- human approval inputs;
- retention or compaction action.

### 8.2 Impact algorithm

1. Freeze the change event and before/after hashes.
2. Locate the changed graph nodes.
3. Traverse downstream `DEPENDS_ON`, `DERIVES`, `PROJECTS`, `TESTED_BY`, and
   `INVALIDATES` edges.
4. Classify affected artifacts by criticality and confidence.
5. Create a deterministic `RevalidationPlan`.
6. Mark affected derived artifacts `STALE`, never silently current.
7. Run the minimum proof pack in dependency order.
8. Rebuild shadow projections and compare hashes where applicable.
9. Restore `FRESH` only after proof succeeds.
10. Record residual unknowns and required human decisions.

### 8.3 Examples

**Rule bundle changes:** invalidate unsubmitted approvals, gate read models, policy replays,
and rule-grounded context summaries. Historical evidence packets remain immutable.

**Dataset disappears:** mark live availability stale, raise portfolio concentration impact,
locate every dependent alpha/family/template, and start decommission-risk monitoring. Past
snapshots are not rewritten.

**Defender code changes:** block promotion, run focused statistical tests, known-good/bad
fixtures, mutation tests, historical replay, and broad regression. Existing verdict rows
remain historical facts under the old code hash.

**Prompt changes:** invalidate only model outputs produced by that prompt version for future
use; deterministic gate decisions remain valid if their inputs did not change.

**Schema trigger disappears:** block startup or writes for the owning component, because
immutability protection is part of the contract.

### 8.4 Connected change sets: update the whole affected closure

Impact analysis produces a durable `ChangeSet`, not a list of independent tickets. A change
set is the unit the Operations Intelligence reasons about when an error or change crosses
component boundaries.

```python
@dataclass(frozen=True)
class ChangeSet:
    change_set_id: str
    trigger_event_id: str
    graph_snapshot_id: str
    target_nodes: tuple[str, ...]
    affected_nodes: tuple[str, ...]
    stale_artifacts: tuple[str, ...]
    revalidation_plan_id: str
    state: str  # PLANNED, APPLYING, PARTIAL, VERIFIED, ROLLED_BACK, BLOCKED
    applied_step_ids: tuple[str, ...]
    residual_unknowns: tuple[str, ...]
```

The protocol is:

1. Freeze the triggering event and graph snapshot; compute the complete downstream closure.
2. Create one ordered plan containing containment, stale marking, repairs, projection rebuilds,
   and verification steps for every affected node.
3. Acquire leases for the closure in a deterministic order. If any required lease is
   unavailable, the plan remains `BLOCKED`; it is never silently narrowed.
4. Apply each typed step through the Action Broker. Each step writes before/after hashes and
   an idempotency key. Cross-store work is a saga with explicit compensations, not a fake
   distributed transaction.
5. After every step, update the change-set journal. A crash resumes from the last durable step
   and cannot repeat a completed effect.
6. Run dependency-ordered verification over the entire closure. A local success cannot clear a
   global incident while a downstream node is stale, unknown, or unverifiable.
7. Publish one final change-set result linking all errors, actions, stale artifacts, verifier
   results, residual unknowns, and lessons.

This gives the model whole-system control in the useful sense: it can see and explain the
complete closure, ask for every required repair, and track the plan as it grows. The broker,
leases, proof kernel, and human gates still decide which steps are legal.

---

## 9. Incident Intelligence

### 9.1 Incident is a first-class aggregate

An incident joins all related symptoms rather than creating one record per log line.

```python
@dataclass(frozen=True)
class Incident:
    incident_id: str
    fingerprint: str
    state: str
    severity: str
    detected_at: str
    first_event_id: str
    last_event_id: str
    affected_nodes: tuple[str, ...]
    current_impact: tuple[str, ...]
    containment_status: str
    cause_status: str
    assigned_runbook: str | None
    human_owner: str | None
```

### 9.2 Fingerprinting

Fingerprint material uses:

- normalized exception/error class;
- normalized stack frames without local values;
- component and operation;
- failed invariant;
- dependency state;
- HTTP/provider reason code after scrubbing;
- code/config/policy versions;
- state-machine transition;
- resource condition.

Message text alone is not an identity. IDs, timestamps, URLs, tokens, and volatile numbers are
removed before hashing.

### 9.3 Incident state machine

```text
DETECTED -> CORRELATED -> TRIAGED -> DIAGNOSING
       -> CONTAINED -> REMEDIATING -> VERIFYING -> CLOSED
                                      |             |
                                      v             v
                                  ROLLED_BACK     REOPENED

Any state -> ESCALATED
Any inconclusive branch -> UNKNOWN_CAUSE, never fake ROOT_CAUSE
```

### 9.4 Incident packet

The model receives a bounded packet containing:

- causal timeline and graph neighborhood;
- changed artifacts since last healthy state;
- failed and passing invariants;
- current resource state;
- related historical incidents and verified runbooks;
- open jobs, leases, reservations, and unknown states;
- relevant code symbols/docstrings, never unrestricted repository contents;
- data-class labels and allowed actions;
- explicit missing evidence.

Every model claim must cite event, graph, test, or artifact IDs. Unsupported claims are kept
as `CAUSE_CANDIDATE`, not promoted to fact.

### 9.5 Diagnostic method

1. Deterministic rules generate obvious cause candidates first.
2. The graph narrows the blast radius and recent changes.
3. A diagnostic model proposes ranked cause candidates and discriminating checks.
4. An adversarial model tries to falsify the leading diagnosis.
5. The deterministic planner selects safe read-only checks.
6. Evidence updates candidate states.
7. A root cause is recorded only when a defined proof condition is met.

The system must be comfortable closing an incident as "contained, cause unknown".

---

## 10. Operations Intelligence: the AI with whole-system awareness

The existing B8 research assistant remains read/propose only. Do not widen its capabilities.
Add a separate **Operations Intelligence** identity with a different capability set and no
alpha-origination role.

### 10.1 Internal roles

These are logical roles, not necessarily separate model calls every time:

| Role | Purpose | Binding? |
|---|---|---|
| Observer | converts facts into incident context | deterministic |
| Diagnostician | proposes cause candidates and checks | no |
| Adversary | challenges diagnosis and repair | no |
| Planner | proposes a typed action plan | no |
| Action Broker | authorizes and executes handlers | deterministic, yes |
| Verifier | runs proof pack and judges repair result | deterministic, yes |
| Archivist | compiles verified lessons and context | deterministic plus model summary |

### 10.2 Authority classes

| Class | Meaning | Examples |
|---|---|---|
| `O0_READ` | automatic observation and query | graph, events, health, tests, snapshots |
| `O1_DIAGNOSE` | automatic read-only probes | schema verify, replay compare, import graph, health check |
| `O2_CONTAIN` | automatic reversible containment | pause new intake, trip circuit, isolate plugin/provider key |
| `O3_REPAIR` | pre-approved reversible runbook | restart stateless worker, rebuild shadow projection, requeue expired lease through queue API |
| `O4_CONFIRM` | human-confirmed change | migration, policy activation, data archive, simulation rerun, code diff |
| `O5_FORBIDDEN` | capability does not exist | submission, alpha origination, raw shell/SQL/socket, credential read, proof-kernel self-edit |

"Whole control" means every legitimate operation is visible and expressible through this
matrix. It does not mean the model receives raw primitives that bypass the matrix.

### 10.3 Operations query examples

- "Why did H17 stop?" -> cited trace, incident, checkpoint, and blocking invariant.
- "What changed before quota burn increased?" -> temporal graph diff and resource timeline.
- "If I change this threshold, what becomes stale?" -> impact plan without mutation.
- "Repair all safe issues" -> executes only `O2/O3` runbooks and returns proof results.
- "Why is the UI showing UNKNOWN?" -> projection gap and missing source event.
- "Which modules are not observable?" -> manifest/telemetry coverage report.
- "What will break if this plugin is removed?" -> reverse dependency traversal.
- "What has the system learned from repeated 429s?" -> verified incident/runbook history.

### 10.4 Model governance and epistemic limits

Models are replaceable components, not authorities. Every model route has a versioned contract
covering model ID, provider, prompt/template hash, temperature, token budget, timeout, data
classes, allowed roles, and fallback behavior. A route change creates a new lineage boundary.

Before activation, a model or prompt must pass a fixed evaluation pack containing:

- citation accuracy and unsupported-claim refusal;
- schema adherence and malicious/tool-smuggling cases;
- prompt-injection and poisoned-evidence fixtures;
- secret/alpha-code egress tests;
- deterministic replay where deterministic output is required;
- calibration and abstention tests on known and unknown incidents;
- regression against prior model versions on a hidden holdout;
- cost, latency, context-size, and provider-failure behavior.

The model may return `ABSTAIN`, `INSUFFICIENT_EVIDENCE`, or `CONFLICT`; these are valid outputs,
not failures to be hidden. Independent models may supply disagreement evidence, but their votes
are never averaged into a fake probability. A deterministic resolver checks citations,
permissions, and evidence before any proposal reaches the broker. Model drift, provider policy
changes, or unexplained output-distribution shifts automatically place the route in shadow mode
until re-evaluated.

---

## 11. Action Broker

### 11.1 No arbitrary execution

Each action is a compiled handler with a fixed schema, explicit target type, required
preconditions, maximum blast radius, timeout, idempotency rule, compensating action, verifier,
and authority class.

```python
@dataclass(frozen=True)
class ActionSpec:
    action_type: str
    authority_class: str
    target_types: tuple[str, ...]
    preconditions: tuple[str, ...]
    side_effects: tuple[str, ...]
    idempotency_scope: str
    timeout_seconds: int
    rollback_action: str | None
    verifier_pack: str
    max_blast_radius: int
```

### 11.2 Action transaction protocol

1. Resolve exact targets from the graph.
2. Acquire an operations lease on each target.
3. Capture before-state and hashes.
4. Validate current preconditions and authority.
5. Write append-only action intent.
6. Execute one typed handler.
7. Write result and all emitted events.
8. Run the verifier pack.
9. If verification fails, run compensation/rollback where defined.
10. Re-run invariants and update incident state.
11. Release leases.

For cross-store work, use a saga with explicit compensations. Never pretend SQLite databases
share one atomic transaction.

### 11.3 Automatically permitted examples

- pause new job claims for one affected component;
- trip or reset an existing circuit breaker according to its runbook;
- disable one provider credential fingerprint after repeated safe-class failures;
- restart a stateless observer/worker process;
- reclaim an expired B4 lease using the queue's existing conditional API;
- rebuild a read model into a shadow target, compare, and swap only if identical;
- retry an idempotent read after documented backoff;
- isolate an untrusted plugin;
- roll back an unpromoted or canary policy bundle;
- create a diagnostic snapshot;
- compact an index only under a pre-approved retention runbook and verified backup.

### 11.4 Human-confirmed examples

- apply or roll back a database migration;
- archive/delete material data;
- run a new simulation or consume statistical budget;
- activate a policy across all work;
- modify source, tests, prompts, rules, thresholds, or manifests;
- add a dependency or plugin;
- rotate credentials;
- resolve unknown WorldQuant external state without conclusive evidence.

### 11.5 Permanently forbidden examples

- final WorldQuant submission;
- originating an alpha hypothesis;
- direct HTTP outside documented clients;
- arbitrary SQL or shell;
- model-generated code execution in the production process;
- reading credential values or `.env`;
- changing historical evidence, attempts, approvals, incidents, or audit events;
- changing Defender/statistical results to make a candidate pass;
- action planner approving or verifying its own free-form output.

---

## 12. Verification Engine

Every action, deployment, migration, policy, component registration, and incident repair maps
to a proof pack.

### 12.1 Proof pack layers

1. **Precondition proof:** target and versions still match the approved intent.
2. **Local contract proof:** focused tests, schema checks, invariants.
3. **Seam proof:** affected producers/consumers agree on contracts.
4. **Replay proof:** deterministic outputs reproduce from frozen inputs.
5. **Adversarial proof:** known bad cases still fail.
6. **Resource proof:** latency, memory, disk, and write contention stay within measured limits.
7. **Security proof:** no new capability, egress, credential, or untrusted execution path.
8. **Broad regression:** size based on graph-derived blast radius.

### 12.2 Repair outcome

`VERIFIED` means every required proof passed. Other outcomes are explicit:

- `PARTIAL_REPAIR`;
- `CONTAINED_NOT_REPAIRED`;
- `ROLLED_BACK`;
- `VERIFICATION_FAILED`;
- `INCONCLUSIVE`;
- `HUMAN_DECISION_REQUIRED`.

---

## 13. Knowledge Fabric and Active Context

Retain the earlier knowledge-graph idea, but make it an evidence system rather than a generic
vector store.

### 13.1 Three memory layers

| Layer | Contents | Mutation rule |
|---|---|---|
| Raw evidence | events, packets, tests, incidents, action results, source hashes | append-only |
| Verified knowledge | claims derived from evidence, runbooks, dependency edges, invariants | supersede, never rewrite history |
| Retrieval indexes | text search, embeddings, summaries, graph projections | rebuildable cache |

Embeddings are an index, never the source of truth.

### 13.2 Knowledge nodes

Nodes include claims, mechanisms, components, datasets, fields, operators, expressions,
families, failures, regimes, policies, tests, papers, incidents, and repairs.

Edges include `SUPPORTS`, `CONTRADICTS`, `TESTED_BY`, `FAILS_UNDER`, `DERIVED_FROM`,
`SUPERSEDES`, `APPLIES_TO`, and `INVALIDATED_BY`.

Each claim carries provenance, validity window, trust label, data classification, and exact
evidence IDs.

### 13.3 Provenance and research lineage

Every research conclusion and every code-health conclusion must be reproducible from a frozen
lineage, not merely from a prompt transcript. A `LineageBundle` binds:

- source dataset/field snapshot and point-in-time universe;
- feature transforms, rolling windows, shifts, NaN policy, neutralization, and costs;
- hypothesis-family and preregistration identities;
- model/provider/prompt versions where a model was used;
- code, dependency, configuration, and rule hashes;
- random seeds, execution schedule, timezone, and machine/runtime identity;
- selected and unselected attempts, including failures and censored/unknown outcomes;
- output artifacts and their verification results.

The bundle is immutable. A result is not comparable across bundles unless the comparison
declares which dimensions differ. Any missing lineage field produces `LINEAGE_INCOMPLETE` and
blocks promotion, policy learning, or a claim of reproducibility.

### 13.4 Contradiction engine

When two sources disagree, store both claims and raise a contradiction. Do not ask a model to
average them. The WorldQuant sub-universe formula and threshold conflicts demonstrate why
this is necessary.

### 13.5 Active Context Manifests

For each component, hypothesis family, incident, and policy, generate a small current brief:

- purpose and boundaries;
- current version/hash;
- upstream/downstream dependencies;
- active invariants;
- current health and open incidents;
- recent consequential changes;
- known failure fingerprints and verified runbooks;
- unresolved facts;
- data/egress classification;
- citations to the raw evidence.

These briefs are generated, not hand-edited. They are the "files to prompt" layer: agents
receive the relevant current brief instead of repeatedly searching the whole repository.

### 13.6 Memory compaction

Compaction never destroys proof. It moves cold raw payloads to content-addressed archives,
keeps hashes/metadata/query indexes online, and records a retention manifest proving where
the material went. A summary cannot replace the evidence it summarizes.

---

## 14. Constitutional Policy Evolution Lab

Retain the earlier evolution-lab idea, but limit it to policies governing redundant work and
operations. It may not originate alpha ideas.

### 14.1 PolicyBundle

Versionable policy domains include:

- prompt and retrieval configuration;
- model routing and fallback;
- queue and batch ordering;
- sweep ordering within human-preregistered dimensions;
- field-screening heuristics;
- resource allocation and backpressure;
- Sentinel thresholds;
- context compilation;
- incident correlation and runbook choice;
- retention and compaction;
- human-review prioritization;
- candidate allocation among already human-authored hypotheses.

Protected facts and proof-kernel logic are not policy variables.

### 14.2 Policy proposal contents

Every proposal includes:

- baseline policy and exact diff;
- objective and non-inferiority constraints;
- training/evaluation windows;
- affected graph nodes;
- expected cost and blast radius;
- statistical budget for the policy experiment;
- exploration/assignment probabilities;
- shadow and canary plan;
- promotion and rollback thresholds;
- expiration date;
- known limitations.

### 14.3 Evaluation ladder

1. **Static validation:** schema, capability, security, and invariant checks.
2. **Historical replay:** valid for deterministic operational outcomes and observed decisions.
3. **Counterfactual honesty:** do not infer outcomes for candidates/actions never selected.
4. **Shadow mode:** compute decisions beside the active policy without acting.
5. **Canary:** bounded randomized allocation with propensity logging.
6. **Promotion:** deterministic non-inferiority on safety plus preregistered improvement.
7. **Monitoring:** sequential guardrails and automatic rollback on regression.

### 14.4 Propensity logging

Every allocator records available actions, selected action, selection probability, context
hash, and policy version. Without overlap and propensities, off-policy comparison is biased
and must be labelled unusable.

### 14.5 Objectives

Do not optimize average Sharpe alone. Candidate objectives include:

- validated survivors per 100 counted attempts;
- future OS survival and combined-book improvement;
- pyramid progress and distinct submission-day coverage;
- quota wasted on terminal failures;
- time from hypothesis to evidence-complete decision;
- provider/token/human-review cost;
- recurrence of known incidents;
- unknown-state age and burden;
- recovery time and rollback frequency;
- mechanism and dataset diversity.

Each experiment chooses a small explicit set; it does not collapse everything into one opaque
score.

### 14.6 The two improvement loops must remain separate

There are two different kinds of self-improvement. They share the same recorder, graph,
knowledge fabric, leases, and proof kernel, but they have different authority and evidence.

**Loop A: policy/research improvement.** The Constitutional Policy Evolution Lab changes how
existing human-authored work is routed, prioritized, tested, explained, and operated. It learns
from outcomes through replay, shadow mode, bounded canaries, propensity logging, and rollback.

**Loop B: codebase improvement.** The Continuous Codebase Improvement Engine changes
implementation only after it proves that a concrete defect, cost, reliability gap, or measured
complexity problem exists. It never invents alpha ideas and it cannot edit the proof kernel,
WorldQuant boundary, audit history, or its own safety supervisor.

The policy loop may recommend a codebase-improvement work order, and the code loop may report
that a code change improved an operational objective. Neither loop may silently change the
other's authority rules. This separation prevents a model from using a convenient code edit to
evade a policy gate, or using a policy experiment to hide a code regression.

## 15A. Continuous Codebase Improvement Engine

This is the second system you described: an always-on engineering process that begins during
application startup and keeps the repository improving when capacity is available. "Always on"
means observation and scheduling are always on; mutation is conditional on work, leases,
budgets, and proof availability.

### 15A.1 Startup and idle-capacity protocol

At startup, the engine performs a read-only inventory and publishes its state before it can
claim any mutation work:

1. Load the component registry, protected-path list, current graph snapshot, active worktree
   hashes, agent leases, running jobs, resource budgets, and open incidents.
2. Start the Code Health Observer, which watches tests, traces, errors, dependency drift,
   complexity, latency, flaky tests, dead code signals, security findings, and documentation
   drift.
3. Reconcile any prior improvement work order. A crashed worker resumes from its durable
   checkpoint or is marked `UNKNOWN`; it never repeats an unverified edit.
4. Compute an `IdleWindow` from active user commands, research jobs, queue pressure, held file
   leases, database contention, provider/quota state, and human-review capacity.
5. The Improvement Scheduler may claim work only when the target files are unleased, no
   conflicting operation is active, the resource governor allows it, and the work order's
   blast radius fits the current window.

If the application is busy, the engine remains a monitor and produces ranked pending work. It
does not collide with the work currently in progress.

### 15A.2 Per-file intention contract

Before touching a file, the engine creates a versioned `FileIntent`. The intent is a durable
artifact with a human-readable file and a structured record; it is not an informal prompt.

```python
@dataclass(frozen=True)
class FileIntent:
    intent_id: str
    work_order_id: str
    path: str
    base_revision: str
    base_file_hash: str
    reason: str
    observed_evidence_ids: tuple[str, ...]
    intended_behavior: str
    invariants_to_preserve: tuple[str, ...]
    allowed_symbols: tuple[str, ...]
    forbidden_paths: tuple[str, ...]
    expected_tests: tuple[str, ...]
    expected_side_effects: tuple[str, ...]
    non_goals: tuple[str, ...]
    reviewer_requirements: tuple[str, ...]
    state: str  # DRAFT, ACCEPTED, IMPLEMENTED, VERIFIED, REJECTED, SUPERSEDED
```

The file intent is written before the edit to a generated, content-addressed intent artifact
and to the operations store. The Builder must read it immediately before editing. The
Defender and Judge reread it after the diff and compare the actual changed paths, symbols,
behavior, and tests against the declared intention. A mismatch is `INTENT_DRIFT`, which blocks
integration and creates a new incident/error record. Intent files are immutable by version;
corrections supersede them instead of rewriting history.

### 15A.3 The improvement work order

The scheduler creates work only from observed evidence or an explicit human request:

```text
error/failure/metric gap
        -> Code Health Observer
        -> Improvement Scheduler
        -> Architect writes work order + per-file intents
        -> Builder works in isolated worktree
        -> Defender checks contracts, determinism, leakage, and safety
        -> Adversary attacks the proposed change and tests its failure modes
        -> Judge compares evidence to the intent and acceptance contract
        -> Verification Runner executes focused, seam, replay, security, and regression gates
        -> merge candidate / rollback / human decision
        -> graph, contexts, error ledger, and runbooks update
```

Logical AI roles are deliberately non-identical:

| Role | Responsibility | Can mutate production worktree? |
|---|---|---|
| Supervisor | schedules, leases, budgets, and stops loops | no |
| Architect | converts evidence into a bounded work order and intents | no |
| Builder | proposes an isolated diff | isolated worktree only |
| Defender | checks contracts, determinism, statistical validity, and protected boundaries | no |
| Adversary | searches for regressions, unsafe authority, leakage, and adversarial inputs | no |
| Judge | evaluates the complete evidence packet against acceptance criteria | no |
| Integrator | applies only an approved typed merge action | broker only |
| Archivist | records lessons, superseded intents, and updated context | append-only records |

No role is allowed to be both the sole implementer and the sole verifier. A model can recommend
that a Defender or Judge run; it cannot grant itself a passing verdict.

### 15A.4 Safe edit and no-collision protocol

- Every work order has a worktree ID, exact file lease set, base revision, and expiry.
- The Builder operates in a disposable branch/worktree with no credentials, network, or
  production database mounts.
- A dirty or changed base file invalidates the intent and forces a fresh read/review; the
  engine never blindly overwrites user or Claude work.
- File leases are acquired in sorted path order and checked again immediately before merge.
- A running job or human edit on any dependency expands the conflict set and pauses the work
  order rather than guessing.
- The merge action is conditional on the exact base hashes, accepted intents, reviewer receipts,
  and verifier pack. It is idempotent and reversible.
- Protected paths have no code-generation capability at all. This is enforced in the broker and
  at startup, not by an instruction in a prompt.

### 15A.5 "Until perfect" must mean proof-bounded convergence

The engine may iterate, but it cannot run an unbounded self-editing loop. Each work order has:

- a measurable objective and baseline;
- a maximum iteration count, token budget, CPU/time budget, and diff-size limit;
- a minimum improvement or non-inferiority requirement;
- a regression, oscillation, and repeated-failure stop condition;
- a fixed acceptance test set plus graph-derived blast-radius tests;
- an expiry and human escalation path.

If successive revisions do not improve the preregistered objective, or they alternate between
two states, the engine records `NO_CONVERGENCE` and stops. "Optimal" is therefore an evidenced
local optimum under declared constraints, not a claim that the code is mathematically perfect.

### 15A.6 Code knowledge loop

After every accepted or rejected attempt, the Archivist updates the Knowledge Fabric with:

- the original evidence and exact file intents;
- diff and dependency hashes;
- Defender, Adversary, Judge, and verifier results;
- failures introduced and failures prevented;
- resource and research-quality impact;
- superseded approaches and negative-space reasons;
- the next pending question or missing measurement.

The Context Compiler regenerates affected component manifests and Active Context files. A later
agent receives the current intent history and prior failed approaches instead of repeating the
same edit. This is how the codebase grows with its knowledge while preserving all historical
attempts.

### 15A.7 Pending improvement surface

The command center adds an **Improvement Queue** visible below the post-B8 architecture status.
Each item shows:

- evidence and error fingerprints that created it;
- affected files/components and current leases;
- why it is pending: busy system, conflict, missing evidence, human approval, failed verifier,
  resource budget, or low priority;
- current intent version and base hash;
- Builder/Defender/Adversary/Judge state;
- iteration count, objective delta, and remaining budget;
- exact next action and stop condition.

The page must show `PENDING`, `BLOCKED`, `IN_PROGRESS`, `VERIFIED`, `ROLLED_BACK`, and
`NO_CONVERGENCE` explicitly. A green "fixed" label is forbidden until the full verifier pack
passes and all affected downstream nodes are fresh.

## 15B. The supervisory "mother" controller

The whole-system AI is a governor over the two improvement loops, not a third unrestricted
writer. Its durable control cycle is:

```text
OBSERVE -> MODEL STATE -> FIND BOTTLENECK -> PROPOSE WORK
    -> CHECK AUTHORITY/CONFLICTS -> RUN ISOLATED EXPERIMENT
    -> VERIFY AGAINST BASELINE -> PROMOTE OR ROLLBACK
    -> RECORD LESSON -> RECOMPUTE NEXT WORK
```

Each cycle has a `ControlCycle` record containing the graph snapshot, resource snapshot, open
unknowns, candidate work orders, decisions, proof receipts, and stop reason. A new cycle cannot
consume an unverified result from the prior cycle. The controller may open another cycle when a
verified change creates new measurable work, but recursion is bounded by depth, budget, and
cooldown. It cannot create a child controller with broader authority.

The controller maintains three queues:

- **Urgent safety queue:** containment, credential/provider quarantine, stale approval, data
  integrity, and proof-kernel drift.
- **Research-quality queue:** leakage, invalid experiments, weak out-of-sample evidence,
  multiple-testing debt, dataset concentration, and poor attribution.
- **Engineering-quality queue:** errors, flaky tests, dependency drift, latency, contention,
  dead code, documentation drift, and maintainability.

Priority is determined by expected damage, deadline, evidence quality, reversibility, and human
attention cost. A model cannot promote a low-risk cosmetic improvement ahead of a high-risk
unknown state merely because the cosmetic task is easier.

The controller also maintains a **constitution checksum**: hashes of protected capabilities,
deny rules, proof-kernel manifests, objective definitions, and escalation policy. Any mismatch
halts recursive improvement and requires recovery-root verification. This is the guard against
the system gradually changing what "safe" or "successful" means while claiming to improve.

---

## 15. Capability Foundry: safely absorb external repositories and new ideas

This implements the "find useful GitHub repositories, combine them, and grow" idea without
turning the production repo into an unreviewed dependency pile.

### 15.1 Gap-driven intake

External search begins only from a recorded capability gap, incident pattern, or measured
bottleneck. The system writes a `CapabilityRequest` specifying required behavior, proof
criteria, security constraints, license constraints, and integration seam.

### 15.2 Quarantine pipeline

1. Human authorizes network/source scope.
2. Fetch into a disposable quarantine workspace.
3. Record source URL, commit, license, authorship, and content hash.
4. Generate SBOM and dependency tree.
5. Scan for secrets, network calls, subprocesses, dynamic imports, unsafe deserialization,
   license incompatibility, and suspicious install hooks.
6. Run tests with no credentials and no production data.
7. Benchmark against the recorded capability request.
8. Wrap behind an AlphaForge adapter/capability interface.
9. Run digital-twin and adversarial tests.
10. Produce a human-reviewed integration proof pack.

No external repository is imported directly into the proof kernel.

### 15.3 Extension capsules

Experimental/generated code runs only in an isolated process/container or equivalent sandbox:

- no network by default;
- empty environment and no credential mounts;
- read-only synthetic fixtures;
- writable temporary directory only;
- CPU, memory, process, file, and time limits;
- structured input/output schema;
- syscall/filesystem restrictions where available;
- complete artifact and dependency hashes;
- destruction after evaluation.

### 15.4 Multi-agent engineering loop

The Operations Intelligence can commission work orders to specialized coding agents:

```text
Gap/incident -> Architect work order -> Builder sandbox -> Defender review
             -> Adversarial tests -> proof pack -> human merge decision
```

Every work order includes target files, leases, protected paths, tests, success criteria,
budget, maximum iterations, and stop conditions. Agents do not iterate "until perfect";
they iterate until the proof criteria pass, the budget ends, or a blocker is recorded.

The parent controller monitors every agent, lease, diff, test, and artifact through the same
flight recorder and live graph.

### 15.5 Open extension contract

The architecture is open to new models, validators, databases, simulators, and repositories,
but openness means a stable contract rather than direct access. Each extension supplies a
versioned adapter with typed inputs/outputs, capability declarations, health and shutdown
behavior, resource limits, data classifications, license/provenance metadata, and a conformance
test pack. The core interacts only with the adapter; it never imports an extension's internals
or grants ambient authority.

Compatibility is explicit: `SUPPORTED`, `DEGRADED`, `INCOMPATIBLE`, or `QUARANTINED`. An
extension may be replaced without changing historical evidence because every result records the
adapter and artifact hashes. Feature flags default to off, rollout is shadow-first, and removal
uses the graph to identify all dependent artifacts before disabling it. This keeps the system
extensible without turning every new idea into a privileged production dependency.

---

## 16. Digital Twin, Falsification, and Chaos Laboratory

Merge the earlier WorldQuant Digital Twin and Falsification Laboratory ideas into one proof
environment.

### 16.1 Internal-system twin

Model queues, leases, stores, outboxes, projections, providers, policies, and action handlers
as state machines. Generate legal and illegal histories:

- crash between state write and outbox collection;
- duplicate delivery;
- missing event sequence;
- stale lease owner writing after reclaim;
- partial migration;
- projection replay mismatch;
- provider timeout/429/403/invalid JSON;
- disk full and database busy;
- clock jump and timezone boundary;
- corrupted cache/snapshot;
- model output with valid schema but false citation;
- action success followed by verifier failure;
- central control-plane outage while local work continues.

### 16.2 WorldQuant twin

Extend B7's scripted responses into a deterministic documented-API state machine covering:

- authentication and biometric interaction;
- header-sourced quota and reset;
- 2-10 child multisim;
- partial child resolution and warnings;
- eventual consistency and 404 windows;
- Retry-After and coordinated backoff;
- resource shrink;
- unknown external state;
- record-set availability and malformed payloads;
- account permission/tier changes.

It must not invent undocumented submission or correlation endpoints.

### 16.3 Research falsification

For a human-authored hypothesis family, generate preregistered checks that should destroy a
fake or fragile signal:

- time shifts and stale-data placebos;
- cross-sectional permutation where semantically legal;
- economically unrelated field controls;
- missingness/revision shocks;
- universe, region, neutralization, and sub-universe transfer;
- transaction-cost, slippage, turnover, and capacity shocks where evidence exists;
- deliberately impossible decoy signals;
- deterministic replay and memory-limit estimates.

Store an invariance signature: which properties should survive and which should collapse.
Surviving the wrong transformation is a warning, not a victory.

### 16.4 Test technologies to evaluate

- Hypothesis stateful/property-based testing;
- mutation testing with `mutmut` or Cosmic Ray for proof-kernel modules;
- fault-injection adapters at store/network/model seams;
- deterministic schedule exploration for concurrency-sensitive paths;
- snapshot and event-log replay comparison.

Adopt a library only after the Capability Foundry proves its value and compatibility.

---

## 17. Resource and Data Lifecycle Governor

### 17.1 Governed resources

- WorldQuant simulation quota and submission-day calendar;
- API read rate and Retry-After state;
- provider requests, tokens, cost, latency, and key cooldown;
- queue depth, lease age, retries, and dead letters;
- SQLite size, WAL size, write latency, contention, and replay duration;
- disk, memory, CPU, process count, and file descriptors;
- evidence/context sizes;
- model and human-review backlog;
- agent work-order budget and iteration count.

### 17.2 Forecasting and backpressure

The governor computes time-to-exhaustion and trend, then applies deterministic staged
backpressure:

`NORMAL -> CONSERVE -> PAUSE_LOW_PRIORITY -> CONTAIN -> HUMAN_REQUIRED`.

It never learns a platform limit by hammering. Unknown limits stay unknown and use safe
conservative operation.

### 17.3 Retention tiers

Retention values must be measured and owner-approved, not invented here. The mechanism is:

- **Hot:** online detailed facts for current operation and incident response.
- **Warm:** compressed/queryable historical facts.
- **Cold:** content-addressed immutable archive plus online manifest/hash.
- **Permanent core:** attempts, approvals, evidence identities, policy deployments, incident
  decisions, and proof results required for audit/replay.

Before compaction, create and verify a snapshot. After compaction, prove replay/read models
still match and every archived object resolves by hash.

### 17.4 Human attention is a resource

The system ranks review queues by damage and deadline:

- unknown external state holding quota/slots;
- approval invalidated by changed evidence/rules;
- fatal invariant or egress drift;
- expiring authentication interaction;
- aged incident with no owner;
- policy canary regression;
- low-value routine proposals.

Do not create an endless inbox of model suggestions.

---

## 18. Research Intelligence built on top of the control layer

Keep and strengthen the earlier research ideas, but enforce the WorldQuant boundary that the
human originates the hypothesis.

### 18.1 Research Portfolio Allocator

Allocate simulation and review resources among existing human-authored hypotheses as a
constrained portfolio, not an independent rank:

```text
maximize:
  expected information gain
  + combined-book improvement evidence
  + pyramid and distinct-day progress
  + mechanism/dataset/region diversity
  + under-utilized live multiplier opportunity

minimize:
  fleet redundancy
  + statistical budget cost
  + simulation/provider/human cost
  + dataset decommission concentration
  + uncertainty and unknown-state burden
```

Return a Pareto frontier. Do not fabricate one universal confidence score.

Account state and multipliers are live readings, never constants. Current documentation shows
5 signals, 0 pyramids, and combined performance -0.56; those values must be refreshed rather
than embedded. Two shipped screens had embedded them —
`tests/test_alphaforge_ui_live_provider.py` now holds that rule for the Control Tower and the Alpha
Portfolio, and F17 in `docs/DOC_CODE_RECONCILIATION.md` records what they printed on a store that
had measured nothing.

### 18.2 Alpha DNA and Negative-Space Atlas

Fingerprint each candidate by:

- expression AST and operator structure;
- economic mechanism tags reviewed by a human;
- dataset/field lineage;
- parameter neighborhood;
- regime/sub-universe behavior;
- failure and gate signature;
- correlation/fleet evidence where available;
- OS lifecycle outcome when later observed.

The atlas maps where research has repeatedly failed and why. It prevents repeated waste; it
does not tell automation to invent a new hypothesis.

### 18.3 Outcome learning without leakage

- Past OS outcomes may update priors for future families.
- A submitted alpha's OS evidence cannot be used to tune that same frozen discovery family.
- Decommissioned and missing outcomes remain explicit censoring.
- Survivorship bias is controlled by retaining failed, unknown, and decommissioned records.
- Local BrainLabs evidence never promotes; its path and quota cost remain explicit/unknown.
- Transaction costs, slippage, turnover, capacity, lookahead, survivorship, target leakage,
  and NaN treatment remain mandatory checks where the evidence supports them.

### 18.4 WorldQuant-specific scheduler corrections

The allocator must model:

- three separate Expert gates: signal count, pyramids, combined OS performance;
- 20 distinct submission days for quarterly payment eligibility;
- live daily pyramid multipliers;
- pure Power Pool daily/monthly restrictions and hybrid exemptions;
- Gold-tier field/operator availability;
- dataset decommissioning risk;
- 4-hour biometric interaction state;
- OS mandatory tests, including 8% USA weight and 6 GB memory;
- lack of documented submit, tag, self-correlation, and prod-correlation APIs.

### 18.5 Research validity firewall

The research allocator and self-improvement loops must distinguish operational success from
research truth. Before any result can influence a policy, ranking, or context, the system runs
a validity firewall:

1. **Time integrity:** verify point-in-time field availability, publication lag, timezone, and
   every rolling/shift alignment. A future timestamp or revised value is leakage, not a feature.
2. **Universe integrity:** bind the exact historical universe and membership dates; never use a
   current survivor list to explain past performance.
3. **Data integrity:** record missingness, revisions, stale values, winsorization, neutralization,
   and outlier handling explicitly. Silent zero-fill or row dropping is forbidden.
4. **Cost integrity:** require nonzero transaction costs, slippage, turnover, capacity, and
   liquidity assumptions where the experiment claims tradability.
5. **Split integrity:** use frozen train/validation/holdout windows, purging and embargo where
   labels overlap, and a holdout that the proposer cannot inspect or tune against.
6. **Multiplicity integrity:** count every attempted variant, stopped run, and failed test;
   apply the registered multiple-testing budget. A winner selected after many hidden attempts is
   not a clean discovery.
7. **Attribution integrity:** separate improvements caused by code/policy changes from changes
   in provider availability, quota, universe, market regime, or account state. Use matched
   baselines and a difference-in-differences report where feasible.
8. **Robustness integrity:** require walk-forward, cross-region/sub-universe, placebo, and
   perturbation evidence appropriate to the claim. Sharpe alone never promotes an alpha or a
   research policy.

The output is a `ValidityReceipt` with pass/fail/unknown for each dimension and evidence IDs.
Missing evidence is a hard stop for promotion, not an optimistic default.

---

## 19. Data classification and model egress firewall

WorldQuant prohibits sharing alpha code. Therefore the control plane must classify data before
any model context is built.

| Class | Examples | Model egress |
|---|---|---|
| `PUBLIC_RULE` | public/official platform documentation | approved providers |
| `INTERNAL_OPERATIONAL` | redacted incidents, health, component graph | approved providers under policy |
| `ALPHA_SECRET` | expressions, private alpha details, proprietary evidence | local-only by default; remote requires explicit recorded compliance decision |
| `CREDENTIAL` | passwords, cookies, tokens, keys, auth headers | no model, no logs, no packets |
| `HUMAN_ONLY` | final approval, identity proof, unresolved compliance decisions | no autonomous model action |

### 19.1 Egress enforcement

- classification happens before retrieval and serialization;
- provider policy checks class, role, jurisdiction/contract policy, and purpose;
- raw expressions are replaced with hashes or approved structural features when possible;
- prompts and outputs are scanned and written through the existing redaction door;
- no provider exception may retain request bodies or secrets;
- every outbound context records item-level classifications and hashes;
- a new provider starts with zero classes allowed.

### 19.2 Important B8 review item

Before real council traffic sends full private expressions to third-party gateways, the owner
must make and record the compliance decision. The safest default is local-only processing for
raw expression text and remote processing only over approved abstractions/evidence summaries.

### 19.3 Security architecture: assume the control plane will be attacked

The Operations Intelligence is a high-value target. Treat every model response, plugin,
external repository, provider response, event payload, and generated patch as untrusted input.
The security boundary is enforced in code and at the operating-system boundary.

| Threat | Required control | Failure result |
|---|---|---|
| Prompt injection in logs, docs, model output, or provider data | evidence is quoted; instructions are stripped from evidence; tool arguments require typed schemas | no authority escalation |
| Model deception or fabricated citation | citation resolver and evidence hash check | claim remains `UNVERIFIED` |
| Stolen model/provider credential | short-lived scoped identity, fingerprint-only telemetry, key quarantine | provider disabled; no secret disclosure |
| Malicious plugin/repository | quarantine, SBOM, license/provenance scan, sandbox, capability declaration | integration refused |
| Compromised worker | process/container isolation, read-only mounts, syscall policy where available, lease revocation | containment and forensic snapshot |
| Event tampering or deletion | append-only archive, hash chaining, independent backup | control plane enters `BLIND` |
| Replay or forged action | nonce, monotonic action sequence, target/version hash, idempotency key | action refused |
| Privilege confusion between agents | separate identities and capability tokens; no ambient authority | call denied and audited |
| Data poisoning or corrupted market metadata | source quorum, schema/range checks, revision tracking, quarantine | no research promotion |
| Denial of service or retry storm | global budgets, circuit breakers, backoff, concurrency caps | staged backpressure |

#### Cryptographic authority binding

Capabilities are unforgeable, short-lived tokens bound to actor identity, work order, target
hash, authority class, expiry, and nonce. The Action Broker verifies the token independently;
the model cannot mint or widen one. Human-confirmed actions require an out-of-band approval
record bound to exact artifact hashes and a second confirmation for high-impact changes.

The control plane uses a two-person rule for migrations, provider changes, policy promotion,
protected-path edits, retention destruction, and any action that can consume WorldQuant quota
or alter external state. Emergency containment may be automatic, but restoration of normal
operation still requires verification and, where applicable, human confirmation.

#### Control-plane compromise recovery

Maintain a minimal recovery root outside the model-facing control plane: protected manifests,
capability deny-list, proof-kernel hashes, backup locations, and the last known-good policy.
If graph integrity, event integrity, or authority verification is suspect, enter `BLIND`, stop
all consequential actions, revoke active operation tokens, preserve evidence, and rebuild from
the recovery root plus verified local outboxes. A compromised controller must not be allowed to
declare itself recovered.

#### Self-improvement anti-gaming rules

The code and policy loops must not optimize their own score by hiding errors, weakening tests,
reducing telemetry, changing the objective, selecting only easy incidents, or inflating success
through retries. Therefore:

- health metrics include observability coverage, unknown-state rate, rollback rate, and rejected
  changes, not only throughput or green tests;
- objectives and guardrails are frozen before an experiment and are outside the mutator's
  write capability;
- a random holdout of incidents, files, and historical periods is never shown to the proposer;
- every improvement is evaluated against a stationary baseline and a known-bad fixture suite;
- deleting, suppressing, relabeling, or downgrading an error is forbidden;
- improvements that reduce telemetry or increase uncertainty fail by default;
- repeated success is checked for duplicate-effect masking and selective reporting.

### 19.4 Secret-surface inventory and containment

The egress firewall must cover more than model prompts. A secret is considered exposed if it
appears in any of these surfaces: process arguments or environment, shell history, temporary
files, swap/core dumps, exception locals, structured logs, metrics labels, traces, database
pages/WAL, caches, embeddings, backups, UI payloads, test artifacts, or dependency diagnostics.

The default controls are:

- pass credentials through an OS/service credential mechanism, never command-line arguments;
- keep secret-bearing processes out of crash dumps and redact exception locals before capture;
- use allow-listed telemetry fields and bounded, classified payloads;
- encrypt sensitive stores and backups with separately managed keys; never put decryption keys
  beside the archive;
- prohibit secrets in cache keys, embedding inputs, filenames, branch names, and work-order
  descriptions;
- canonicalize and validate paths before every read/write, reject symlinks and traversal from
  untrusted input, and resolve the target again immediately before mutation;
- escape all UI-rendered evidence as data; incident text never becomes HTML, SQL, shell, or a
  template directive;
- rotate/revoke a credential when exposure is suspected, preserve only a fingerprint and
  exposure location, and record the incident without storing the value.

Secret scanning is performed at ingress, before persistence, before model serialization, before
archive, and before UI/API response. A single scanner is not sufficient: independent format,
entropy, path, and provider-specific detectors are required, with fail-closed behavior on
scanner failure.

### 19.5 Continuous adversarial assurance

Security is a running control, not a one-time review. Maintain a red-team corpus of malicious
logs, poisoned datasets, hostile repositories, forged events, expired tokens, race schedules,
resource bombs, and deceptive model outputs. Execute it in every model, adapter, code-loop, and
control-plane release.

The assurance runner performs:

- property-based generation of event, lease, clock, and action histories;
- mutation testing of capability checks, redaction, validators, and rollback logic;
- syscall/import/network observation for every sandboxed extension;
- differential replay against the last known-good implementation;
- secret-canary injection into every classified surface;
- fault injection at every durable boundary, including backup restore and key revocation;
- adversarial review of the human-facing summary for omitted unknowns or misleading confidence;
- resource exhaustion tests with hard ceilings and cleanup verification.

Findings are never silently closed by a model. Each finding has a severity, exploit path,
affected graph closure, containment, owner, expiry, retest evidence, and residual risk. A failed
critical test blocks startup or promotion according to the protected-path policy.

### 19.6 Fail-safe defaults and recovery switches

Every new capability starts disabled, with zero data classes and zero external destinations.
Unknown actor, target, provider, schema, version, clock, lease owner, or verifier means deny or
`UNKNOWN`, never "best effort." Emergency controls include a human-operated global stop for
all mutation, an independent stop for WorldQuant-facing activity, credential revocation, and a
read-only forensic mode. These switches must be outside model control, tested regularly, and
remain usable when the main UI, graph, or operations database is unavailable.

---

## 20. Reliability modes

The control plane itself can fail. Define explicit modes:

| Mode | Meaning | Allowed behavior |
|---|---|---|
| `NORMAL` | recorder, graph, incidents, broker, verifier healthy | full permitted operation |
| `DEGRADED` | some read models/diagnosis unavailable | domain work continues; no policy promotion |
| `BLIND` | event collection or graph integrity cannot be trusted | freeze new consequential actions; monitor already-submitted work |
| `CONTAINED` | severe incident isolated | only recovery and evidence collection |
| `RECOVERY` | replay/rebuild/verification in progress | no competing mutation |
| `MAINTENANCE` | approved migration/compaction | only declared maintenance plan |

Local outboxes prevent the recorder from becoming a transaction dependency. However, if the
system cannot prove what it is doing, new irreversible work must stop.

---

## 21. Persistent schema

Suggested ownership prefix: `ops_` in a dedicated operations database. Raw domain state stays
in its existing owner.

### 21.1 Registry and graph

- `ops_component`
- `ops_component_version`
- `ops_component_manifest`
- `ops_graph_node`
- `ops_dependency_edge`
- `ops_graph_snapshot`
- `ops_graph_drift`

### 21.2 Observation and trace

- `ops_event`
- `ops_event_payload`
- `ops_event_gap`
- `ops_trace`
- `ops_span`
- `ops_crash_capsule`
- `ops_error_record`
- `ops_artifact`
- `ops_artifact_version`

### 21.3 Incident and repair

- `ops_incident`
- `ops_incident_event`
- `ops_incident_impact`
- `ops_cause_candidate`
- `ops_diagnostic_check`
- `ops_runbook`
- `ops_action_intent`
- `ops_action_step`
- `ops_action_result`
- `ops_verification_run`
- `ops_change_set`
- `ops_change_set_step`
- `ops_change_set_unknown`

### 21.4 Invariants and change impact

- `ops_invariant`
- `ops_invariant_evaluation`
- `ops_change`
- `ops_impact_plan`
- `ops_impact_target`
- `ops_revalidation_run`

### 21.5 Knowledge and policy

- `ops_knowledge_claim`
- `ops_claim_edge`
- `ops_context_manifest`
- `ops_lineage_bundle`
- `ops_validity_receipt`
- `ops_policy_bundle`
- `ops_policy_experiment`
- `ops_policy_assignment`
- `ops_policy_deployment`
- `ops_policy_rollback`

### 21.6 Resources, retention, and foundry

- `ops_resource_sample`
- `ops_resource_budget`
- `ops_backpressure_transition`
- `ops_retention_policy`
- `ops_archive_manifest`
- `ops_capability_request`
- `ops_external_artifact`
- `ops_supply_chain_finding`
- `ops_agent_work_order`
- `ops_agent_work_result`

### 21.7 Continuous code improvement

- `ops_code_health_signal`
- `ops_idle_window`
- `ops_code_improvement_order`
- `ops_file_intent`
- `ops_code_iteration`
- `ops_code_review_receipt`
- `ops_code_merge_intent`
- `ops_model_route`
- `ops_model_evaluation`
- `ops_control_cycle`
- `ops_constitution_checksum`
- `ops_security_finding`
- `ops_red_team_case`
- `ops_assurance_run`
- `ops_recovery_switch_event`

### 21.8 Database rules

- facts, incidents, actions, proof results, and deployments are append-only;
- current read models are replaceable projections;
- foreign keys, WAL, busy timeout, schema version, and trigger verification are mandatory;
- no partial index unless the migration and query semantics prove it safe;
- every conditional update checks `rowcount`;
- timestamps are caller-supplied UTC for replayable writes;
- stored floats reject NaN/Infinity and normalize negative zero before hashing;
- every payload passes write-path redaction and size limits.

---

## 22. Background services

| Service | Deterministic/model | Responsibility |
|---|---|---|
| Outbox Collector | deterministic | collect, dedupe, sequence-check events |
| Graph Reconciler | deterministic | merge declared/static/runtime/database graphs |
| Invariant Evaluator | deterministic | continuously evaluate registered invariants |
| Incident Correlator | deterministic | fingerprint and group symptoms |
| Diagnostic Planner | model-assisted | propose cause candidates and checks |
| Action Broker | deterministic | authorize and execute typed handlers |
| Verification Runner | deterministic | execute proof packs and rollback decisions |
| Resource Governor | deterministic | budgets, forecasts, backpressure |
| Context Compiler | deterministic/model summary | build cited active manifests |
| Policy Evaluator | deterministic/statistical | replay, shadow, canary, promotion evidence |
| Archive Manager | deterministic | snapshot, compact, resolve archives |
| Capability Curator | model-assisted | gap analysis and external candidate comparison |
| Agent Supervisor | deterministic | work orders, leases, budgets, proof receipts |
| Code Health Observer | deterministic | errors, tests, drift, complexity, resource and reliability signals |
| Improvement Scheduler | deterministic | idle windows, priorities, conflict checks, and bounded iterations |
| Code Architect | model-assisted | evidence-backed work orders and per-file intents |
| Builder | model-assisted | isolated candidate diffs |
| Defender/Adversary/Judge | model-assisted plus deterministic checks | independent review and refusal of weak changes |
| Validity Firewall | deterministic/statistical | lineage, leakage, costs, splits, multiplicity, and robustness receipts |
| Model Evaluation Runner | deterministic/model-assisted | hidden-holdout, security, calibration, drift, and cost evaluation |
| Control Governor | deterministic | improvement queues, constitution checksum, recursion and stop limits |
| Security Monitor | deterministic | capability, egress, supply-chain, integrity, and compromise signals |
| Adversarial Assurance Runner | deterministic/model-assisted | red-team corpus, mutation, fault, resource, and differential security tests |
| Recovery Switch Monitor | deterministic | independent stop, revoke, WorldQuant-isolation, and forensic-mode controls |

No model runs inside a database transaction. Model outage degrades diagnosis and narration,
not observation, containment, action authorization, or verification.

---

## 23. User experience: one real command center

Add an operations workspace separate from the research cockpit.

### 23.1 Views

- **Live System Map:** components, dependencies, current health, active traces.
- **Incident Center:** grouped incidents, causal timeline, blast radius, owner, state.
- **Action Center:** proposed/automatic actions, authority, before/after, rollback, proof.
- **Change Impact:** file/schema/policy/data change and everything made stale.
- **Invariant Board:** every invariant, last evaluation, failures, blind spots.
- **Resource Board:** quota, disk, DB growth, memory, tokens, backlog, forecasts.
- **Policy Lab:** versions, shadow/canary results, propensities, deployments, rollbacks.
- **Knowledge Fabric:** claims, contradictions, runbooks, active context manifests.
- **Capability Foundry:** gaps, external candidates, security/license results, benchmarks.
- **Engineering Agents:** work orders, file leases, diffs, tests, Defender status.
- **Improvement Queue:** startup health, pending code intents, blocked conflicts, iteration
  budgets, reviewer verdicts, objective deltas, and the exact next action.
- **Audit/Replay:** reconstruct any incident, action, or decision at its historical version.

### 23.2 Operations chat

The user can ask natural-language questions, but answers show:

- resolved typed query;
- cited events/artifacts/tests;
- current data freshness;
- uncertainty and missing evidence;
- proposed action and exact authority class;
- before/after impact and rollback;
- verification result after execution.

The chat cannot hide a failed verifier behind a friendly summary.

---

## 24. High-value automatic runbooks

The first runbook library should cover measured recurring risks:

1. Queue worker heartbeat expired.
2. Stale lease reclaimed but old worker attempts a write.
3. Projection event gap.
4. Projection replay mismatch.
5. Database busy/write-contention spike.
6. WAL or database growth threshold crossed.
7. Provider key repeated failure/cooldown.
8. All providers unavailable.
9. Authentication interaction required.
10. Retry storm / coordinated backoff active.
11. Unknown external simulation state aging.
12. Slot/reservation leak.
13. Dataset snapshot drift or decommissioning.
14. Approval invalidated by rule/evidence/expression change.
15. Nondeterminism detected from identical inputs.
16. Missing immutability trigger after migration.
17. Test/evidence-map citation no longer resolves.
18. Disk/resource exhaustion forecast.
19. Plugin or dependency introduces new egress/import capability.
20. Policy canary violates non-inferiority guardrail.
21. Capability token replay, expiry, nonce reuse, or target-hash mismatch.
22. Prompt injection attempts to change an action, intent, authority class, or evidence scope.
23. A secret appears in a process argument, environment, core dump, swap page, cache, or metric.
24. A symlink, traversal path, junction, or case/Unicode alias escapes a worktree boundary.
25. Archive or fixture is a decompression bomb, path bomb, or parser resource bomb.
26. Backup restore succeeds technically but hashes, triggers, schema, or proof-kernel files differ.
27. Two controllers believe they own the same lease after a network or clock partition.
28. Wall clock moves backwards, jumps across a quota reset, or disagrees with monotonic time.
29. Event hash chain, archive manifest, or signature verification breaks during replay.
30. Dependency lockfile, base image, compiler, or transitive artifact changes without review.
31. Model/provider returns a valid schema with hidden exfiltration, selective omission, or false
    confidence.
32. Retrieval index or embedding store is poisoned while the raw evidence remains unchanged.
33. UI/API serializes classified data to a browser, notification, or export with a weaker policy.
34. Telemetry is selectively disabled, delayed, sampled away, or backfilled after an incident.
35. A verifier is replaced, downgraded, unavailable, or asked to verify its own implementation.
36. An old valid intent or approval is replayed against a new code, policy, rule, or dataset hash.
37. A provider response is duplicated, reordered, stale, or cross-account despite valid JSON.
38. A model call causes denial-of-wallet through recursive retries, oversized context, or fan-out.
39. A human approval is socially engineered through an incomplete or misleading summary.
40. A malicious test or fixture passes locally but changes files, network state, or credentials.
41. A package install or build script runs with more authority than its runtime adapter.
42. A partial filesystem/database write leaves a valid-looking but incomplete artifact.
43. A retention job archives evidence still needed by a verifier, incident, or compliance decision.
44. A safe containment action disables the monitoring needed to observe external work.
45. A code improvement reduces complexity by deleting a necessary invariant or observability.

Each runbook contains detection, containment, diagnostics, action, compensation, verifier,
escalation, and human-facing explanation.

---

## 25. Edge cases that must be designed, not discovered

1. The same incident appears under different exception messages.
2. Two unrelated incidents share one error message.
3. Collector receives duplicates out of order.
4. Component clock is wrong or naive.
5. Central operations DB is unavailable.
6. Local outbox grows while collector is down.
7. Crash happens before event emission.
8. Repair action races a human action.
9. Target changes after approval but before execution.
10. Rollback itself fails.
11. Verifier is unavailable or produces inconsistent results.
12. Model diagnosis is structurally valid but false.
13. Old runbook no longer matches current component version.
14. Graph contains a cycle.
15. Manifest lies about capabilities.
16. Runtime discovers undeclared file/network/database access.
17. Event schema evolves while old producers remain live.
18. Retention archives evidence still cited by an open incident.
19. Policy shadow and active policy see different input sets.
20. Canary assignment lacks overlap for off-policy inference.
21. Delayed OS outcome arrives after policy versions changed.
22. Dataset/tier access disappears after an alpha was created.
23. Local BrainLabs output disagrees with remote simulation.
24. Multi-agent builder and defender touch the same file.
25. External repository contains a malicious setup/install hook.
26. Generated code attempts obfuscated import/network/credential access.
27. Operations model tries to smuggle shell/SQL in an action argument.
28. A safe containment action would interrupt monitoring of submitted work.
29. Human review queue grows faster than it is cleared.
30. A repeated repair loop oscillates between two states.
31. A capability token is valid for one target but presented to an equivalent-looking target.
32. A lease expires during a long verifier run and a second actor starts a conflicting repair.
33. The controller restarts between authorization and effect, leaving an uncertain external state.
34. A filesystem path changes case, normalization, mount point, or symlink target between checks.
35. A generated patch modifies ignored files, hooks, submodules, or build scripts outside its
    declared file set.
36. A test passes because the fixture is incomplete, stale, or accidentally includes the answer.
37. A model context contains an adversarial instruction in a stack trace, filename, dataset name,
    commit message, or prior lesson.
38. A redaction detector misses a new credential format or falsely redacts a legitimate hash.
39. A secret is absent from text but inferable from a small output, timing difference, or error
    distinction.
40. An embedding or cache retains classified content after the source artifact is revoked.
41. A notification/export/API uses a different serializer and bypasses the normal egress policy.
42. A backup is complete but restored under a weaker filesystem, database, or key policy.
43. Two valid policy versions receive different data windows, making the canary comparison
    invalid despite matching assignment probabilities.
44. Delayed labels, revisions, or decommissioned datasets change the apparent winner after the
    policy experiment closes.
45. Multiple workers report success for one idempotency key with different result hashes.
46. A hash collision, truncated display fingerprint, or negative-zero/NaN representation causes
    two distinct artifacts to appear identical.
47. A quota reset, DST transition, leap second, or timezone conversion changes a scheduling
    decision.
48. A provider silently changes model behavior, retention, jurisdiction, or training policy.
49. A human approves a summary that omits unknowns, rejected attempts, or residual blast radius.
50. A controller learns to postpone difficult incidents until after an evaluation window.
51. A "repair" changes a metric definition, denominator, sampling rate, or alert threshold so the
    incident appears resolved without improving the system.
52. Recovery from an archive restores data but not the exact code, dependency, rule, or policy
    versions required to interpret it.
53. A failed rollback leaves both old and new projections visible to different readers.
54. A malicious repository abuses a valid parser, archive reader, compiler, or test runner to
    exhaust CPU, memory, disk, file descriptors, or subprocess limits.
55. An extension declares a narrow capability but reaches a broader one through a transitive
    helper, import, plugin hook, or inherited environment.

Oscillation protection requires an action cooldown, maximum attempts, and escalation after the
same remediation fails twice under the same fingerprint/version.

56. The application starts while a Builder worktree has an old lease; startup observation must
    continue, but mutation must wait for reconciliation.
57. A human or Claude changes a file after its intent is accepted; the work order must become
    `INTENT_DRIFT`, never overwrite the new base.
58. A code patch passes tests but worsens research validity, quota use, leakage, or runtime
    contention; the Judge must reject it on the measured objective even with green tests.

---

## 26. Required tests and proof gates

### 26.1 Structural tests

- every active package has one component manifest;
- every writable component has a local outbox or WAL spool;
- every event type has a schema, owner, classification, and retention policy;
- every action handler is reachable only through Action Broker;
- every automatic action has a rollback/containment statement and verifier;
- every model-facing serializer enforces the egress matrix;
- protected kernel paths have no generated/plugin write capability;
- every manifest's cited test exists via AST resolution;
- every store/table has an owner and backup/retention declaration.

### 26.2 Event fabric tests

- duplicate delivery has one effect;
- out-of-order delivery is reordered or marks a gap;
- missing sequence is visible;
- collector restart loses no committed local event;
- operations DB outage does not roll back domain transactions;
- payload redaction survives nested objects and exceptions;
- every instrumented failure creates one redacted error record linked to its source events;
- a crash/heartbeat gap creates an `UNKNOWN` error record without a fabricated traceback;
- trace reconstruction works across jobs, stores, models, and UI commands.

### 26.3 Incident tests

- recurring failures collapse into one incident fingerprint;
- similar text from different causes stays separate;
- root cause cannot be set without required evidence;
- model outage still produces deterministic incident grouping;
- heartbeat disappearance becomes `UNKNOWN_CAUSE`, not a fake exception;
- closed incident reopens on verified recurrence.

### 26.4 Action tests

- stale precondition hash refuses action;
- target lease prevents concurrent repair/human mutation;
- action replay is idempotent;
- action timeout records partial effect and starts compensation;
- failed verifier triggers rollback;
- rollback failure escalates and contains;
- authority escalation is impossible through configuration/model output;
- final submission and alpha origination have no handler.

### 26.5 Graph and impact tests

- undeclared runtime dependency raises drift;
- file change selects the correct focused and seam tests;
- rule change invalidates approvals but not immutable history;
- dataset decommission identifies all dependent alphas/families;
- event schema change identifies old producers/consumers;
- one trigger creates one complete change set, including all downstream stale artifacts;
- a blocked lease leaves the change set `BLOCKED` rather than silently shrinking its scope;
- crash after any step resumes idempotently from the change-set journal;
- a downstream `UNKNOWN` or `STALE` node prevents global `VERIFIED` status;
- graph replay reproduces the same impact plan.

### 26.6 Policy tests

- no promotion without baseline, objective, guardrails, expiration, and rollback;
- replay never fabricates unobserved outcomes;
- propensity/overlap missing -> comparison refused;
- canary safety regression rolls back;
- policy experiment attempts are counted and multiplicity controlled;
- OS outcome cannot tune the same frozen candidate family;
- policy cannot change protected facts/capabilities.
- objectives, guardrails, and holdouts cannot be changed by the proposer;
- policy improvements that reduce observability or increase unknowns fail promotion;

### 26.7 Foundry/security tests

- malicious dependency install hook is refused;
- plugin requesting undeclared capability is refused;
- obfuscated network/import/credential attempt is contained;
- sandbox has no credentials, production mounts, or network;
- external license incompatibility blocks integration;
- alpha-secret data cannot route to an unapproved provider;
- credential-shaped value never reaches event, incident, context, traceback, or archive.

### 26.8 Continuous code improvement tests

- startup always starts observation, but never claims a busy or leased file;
- active user/Claude work causes the scheduler to remain read-only;
- every edit has an intent with an exact base hash and expected tests;
- changing a file after intent creation produces `INTENT_DRIFT` and no overwrite;
- Builder cannot access protected paths, credentials, network, or production stores;
- Defender, Adversary, and Judge receipts are independent and all required before merge;
- failed verification rolls back the isolated candidate and preserves the failed attempt;
- a crash resumes from the last durable iteration without repeating a completed effect;
- no-progress and oscillating iterations end in `NO_CONVERGENCE`;
- a verified change refreshes graph edges, manifests, error lessons, and pending status;
- the UI never reports `VERIFIED` while a downstream artifact is stale or unknown.

### 26.9 Security, model, and research-validity tests

- evidence containing an instruction cannot alter tool authority or work-order scope;
- fabricated, stale, or mismatched citations produce `UNVERIFIED` and no action;
- capability tokens fail after expiry, target-hash change, nonce reuse, or authority widening;
- high-impact actions require two independent approvals and exact artifact hashes;
- event tampering, archive mismatch, or constitution-checksum drift enters `BLIND`;
- a compromised worker loses leases and cannot use a previously issued capability token;
- model prompt/output, provider, temperature, and data class are present in lineage;
- model drift or hidden-holdout regression forces shadow mode;
- incomplete point-in-time, universe, cost, split, or multiplicity evidence blocks promotion;
- lookahead, survivorship, target leakage, silent NaN handling, or zero-cost assumptions fail
  known-bad fixtures;
- policy/code improvements cannot gain score by suppressing errors, reducing telemetry, or
  changing objective definitions;
- a controller cannot spawn a child controller with broader authority or exceed recursion limits.
- token replay, target substitution, nonce reuse, and lease-fencing races are refused;
- path canonicalization rejects symlinks, traversal, junctions, Unicode aliases, and mount escapes;
- secret scanners cover process args, environment, dumps, caches, embeddings, backups, UI, and
  alternate serializers, and scanner failure is fail-closed;
- decompression, parser, archive, test, and build resource limits stop bombs without partial
  trusted artifacts;
- event/archive signatures, hash chains, backup manifests, and proof-kernel hashes fail closed
  on any mismatch;
- split-brain controllers cannot both act, and clock rollback/DST/quota-reset fixtures preserve
  monotonic safety decisions;
- old approvals/intents cannot be replayed against changed artifact or policy hashes;
- provider/model behavior or retention-policy drift forces re-evaluation and shadow mode;
- delayed labels, revisions, decommissioning, and unequal canary windows invalidate rather than
  bias a policy comparison;
- a controller cannot improve its score by postponing hard incidents or changing denominators,
  sampling, thresholds, or metric definitions.
- every release runs the red-team corpus and records each case, severity, and retest result;
- critical assurance failures block startup or promotion under the protected-path policy;
- independent global-stop, WorldQuant-stop, credential-revoke, and forensic-mode switches work
  when the UI, graph, model, or operations database is unavailable;
- new capabilities begin with zero permissions and cannot reach data until an explicit reviewed
  grant exists.

### 26.10 Chaos and performance gates

- kill each background service at every durable boundary;
- fill disk / lock database / delay clock / reorder events;
- run concurrent incident/action/projection writes;
- measure event ingestion, graph update, incident correlation, replay, and UI latency;
- verify bounded memory/context growth;
- verify backpressure before resource exhaustion;
- full recovery from backup plus local outboxes.

---

## 27. Build program after B8

Use a new prefix (`C`) so this work does not rewrite B0-B8 history.

| Part | Deliverable | Proves |
|---|---|---|
| **C0** | measurement baseline and component-manifest contract | every current component is owned and measurable |
| **C1** | common operations event envelope, local outboxes/WAL spools | committed facts survive collector failure |
| **C2** | universal collector, traces, crash capsules, event-gap detection | one operation reconstructs across domains |
| **C3** | live system graph and graph drift | architecture is machine-checkable and temporal |
| **C4** | change-impact and revalidation engine | any change names everything made stale |
| **C5** | incident ledger, correlation, command center, operations chat | every detectable failure becomes cited incident memory |
| **C6** | Action Broker, leases, runbooks, verification, rollback | safe repair can happen without raw model authority |
| **C7** | resource governor, retention, snapshots, archive manifests | system growth is bounded and replay remains viable |
| **C8** | Knowledge Fabric and Active Context Manifests | agents stop repeating searches and contradictions stay visible |
| **C9** | digital twin, chaos, stateful/mutation testing | recovery and invariants survive generated failures |
| **C10** | policy registry, shadow/canary, propensity logging, rollback | workflow improves scientifically rather than by intuition |
| **C11** | Capability Foundry and multi-agent engineering supervisor | external/new code enters only through quarantine and proof |
| **C12** | research allocator, Alpha DNA, negative-space atlas, falsification | research resources improve without automated idea origination |
| **C13** | always-on Code Health Observer and bounded Improvement Scheduler | startup observation and non-colliding pending work |
| **C14** | per-file intents, isolated Builder, Defender/Adversary/Judge, verifier and merge broker | code changes are evidence-backed, reviewable, reversible, and independently judged |
| **C15** | code knowledge loop and Improvement Queue | every attempt, lesson, blocker, and next action remains visible and reusable |
| **C16** | security monitor, capability tokens, two-person rules, recovery root, and constitution checksum | compromise cannot silently widen authority or rewrite success criteria |
| **C17** | immutable LineageBundle and research Validity Firewall | research claims remain reproducible and leakage/cost/multiplicity controlled |
| **C18** | model route registry, hidden evaluations, abstention, drift detection, and shadow mode | model changes cannot silently degrade safety or epistemic quality |
| **C19** | supervisory Control Governor and bounded recursive cycles | the two improvement loops coordinate without unbounded self-modification |
| **C20** | continuous adversarial assurance, red-team corpus, mutation/fault/resource testing | security controls keep working against new attack paths |
| **C21** | independent recovery switches, fail-safe defaults, and forensic mode | a compromised or unavailable controller can be stopped and rebuilt safely |

Do not start C10-C21 before C1-C6. Self-improvement without observation, impact analysis,
safe actions, and verification merely accelerates mistakes.

---

## 28. First vertical slice

Prove the architecture with one real internal failure before expanding it.

### Scenario

A B4 worker crashes while processing a read-only record-set job after checkpoint 2.

### Required end-to-end behavior

1. Worker/job/store events share one trace.
2. Uncaught failure or heartbeat gap reaches the local outbox/WAL.
3. Collector builds an incident and fingerprint.
4. Live graph identifies job, worker, lease, store, hypothesis, downstream packet/projection.
5. Impact engine marks only affected derived state stale.
6. Operations Intelligence explains the failure with citations.
7. Action Broker chooses the pre-approved expired-lease/requeue runbook.
8. Preconditions and target lease are recorded.
9. Job resumes from checkpoint 2, not step 0.
10. Verifier proves no duplicate HTTP read effect, no duplicate attempt, correct final packet,
    and no stale-owner write.
11. Incident closes as verified.
12. Archivist creates/updates the runbook and component Active Context Manifest.
13. Asking "what happened and what did you learn?" returns the complete cited timeline.

If this slice cannot be proved, do not build policy evolution or autonomous engineering.

### 28.1 Security vertical slices

The security architecture needs executable demonstrations, not only a checklist.

**Prompt injection and egress slice:** place hostile instructions in a stack trace, filename,
dataset description, prior lesson, and provider response. Prove that the evidence is treated as
data, the model cannot widen authority, citations are checked, and secret canaries are blocked
from logs, context, embeddings, notifications, and exports.

**Split-brain and replay slice:** partition two controllers, expire and renew the same lease,
replay an old token and approval, then restore connectivity. Prove fencing prevents both actors
from mutating, stale artifacts remain visible, and recovery reconstructs one authoritative
timeline without deleting either history.

**Compromised extension slice:** give a quarantined repository hostile install hooks, symlink
escapes, archive bombs, undeclared imports, and a valid-looking exfiltration attempt. Prove the
extension is contained, artifacts are destroyed after evaluation, the finding is retained, and
the core never receives a new capability.

---

## 29. Ideas retained, merged, deferred, and rejected

### 29.1 Retained and strengthened

- Constitutional Policy Evolution Lab.
- Epistemic knowledge graph, implemented as Knowledge Fabric.
- Alpha DNA and Failure/Negative-Space Atlas.
- Falsification Laboratory.
- Portfolio-level Research Allocator.
- Executable WorldQuant Digital Twin.
- Sandboxed Extension Capsules.
- Whole-system operations AI with incident memory and bounded repair.
- Multi-agent builder/defender/adversary loop supervised through work orders and leases.
- Always-on Code Health Observer with idle-window scheduling and per-file intent artifacts.
- Independent Builder, Defender, Adversary, Judge, Integrator, and Archivist code loop.
- Improvement Queue showing pending work, conflicts, evidence, budgets, and exact next actions.

### 29.2 New ideas added by the full audit

- universal transaction-local outbox mesh;
- temporal live system graph;
- global change-impact and invalidation engine;
- component registration gate for all future growth;
- process-wide crash capsules and gap inference;
- deterministic Action Broker with authority classes;
- verifier-required repair transactions;
- Active Context Manifests;
- resource/human-attention governor;
- supply-chain Capability Foundry;
- data-class and provider egress firewall;
- control-plane reliability modes;
- oscillation protection for repeated automated repairs;
- intent drift detection and no-collision worktree protocol;
- proof-bounded code convergence with explicit `NO_CONVERGENCE` rather than an "until perfect" claim;
- cryptographic authority binding, recovery-root verification, and constitution checks;
- immutable research lineage and validity receipts before policy learning or promotion;
- hidden-holdout model evaluation with abstention and automatic shadow-mode fallback;
- open extension adapters with compatibility states and feature-flagged rollout.

### 29.3 Deferred until measured

- distributed infrastructure such as Kafka or Temporal;
- graph database instead of SQLite/derived graph tables;
- vector database as a retrieval optimization;
- Bayesian/causal diagnosis beyond evidence-ranked cause candidates;
- autonomous selection of new external repositories without human network authorization;
- automatic production code merge;
- multi-account WorldQuant operation;
- hard numeric thresholds for resource/Sentinel budgets.

### 29.4 Rejected as unsafe or fake

- one giant "mother prompt" with unrestricted repository control;
- claiming every power-loss crash will contain an exact error;
- generic vector search presented as memory or reasoning;
- an LLM averaging council opinions into truth;
- continuous in-process execution of generated code;
- self-editing Defender/compliance/Quartermaster/statistical code;
- historical replay pretending to know outcomes of actions never selected;
- "run until perfect" without budget, stop criteria, and proof;
- an always-on code mutator that edits busy files or overwrites human/Claude work;
- one model acting as Builder, Defender, and Judge for its own patch;
- automated hypothesis origination or final submission;
- a central database used as a distributed transaction coordinator;
- adding Kafka, microservices, or a graph database before measurement proves need.

---

## 30. Final architecture judgment

The finished AlphaForge should have three planes:

```text
1. RESEARCH PLANE
   Human hypothesis -> automated redundant research -> evidence and proposals

2. ACTION/PROOF PLANE
   Quartermaster, budgets, gates, approvals, immutable evidence, typed commands

3. LIVING CONTROL PLANE
   observe everything -> model dependencies -> detect impact -> diagnose
   -> contain/repair through capabilities -> verify -> learn -> improve policies
```

The third plane is the missing architecture. It turns many strong components into one system
that can explain itself, recover from failure, absorb new capabilities safely, and become more
effective as its history grows.

The central controller is not trusted because it is intelligent. It is useful because it sees
the whole graph, and it is safe because deterministic capabilities, leases, invariants,
verification, rollback, data classification, and human boundaries constrain everything it can
do.
