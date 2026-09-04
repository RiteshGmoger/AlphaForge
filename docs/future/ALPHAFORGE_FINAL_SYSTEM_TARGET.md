# AlphaForge — Final System Target

> **THIS FILE IS A FUTURE TARGET / OPERATING MAP. THE AUTHORITATIVE B0-B8
> SPECIFICATIONS OVERRIDE IT ON SCOPE.**
>
> Where this document and a `docs/backend/B*.md` disagree about what a part does, what it
> must refuse, or what counts as done, the numbered specification wins and this file is
> wrong. Nothing here is copied from those specifications; this is the map you read *before*
> them, to know which one to open.

Last measured: 2026-09-04. Every figure below was produced on this tree by the command named
beside it, not carried forward from an earlier run.

## What this file is

An operating map: what happens between pressing start and getting an answer, which parts are
reached in what order, where a human is genuinely required, and what is still open. It exists
because the specifications are organised by *part* and an operator's questions are organised
by *run* — "what did it just do", "why did it stop", "what do I do now" — and no numbered
document answers those, because none of them is about the run as a whole.

## What this file is not

It is not a specification. It adds no requirement, relaxes none, and grants nothing. It is
not a roadmap either: the open items listed below are open because somebody has to decide
something, not because they are scheduled. And it is not a substitute for
`docs/backend/INDEX.md`, which remains the index of what exists and what each part had to
prove.

## The map: one run, start to finish

`core/runtime/` is the caller B0–B8 never had. It is not a numbered part — `INDEX.md` stops
at B8 and names no orchestration part — and it owns ordering, lifecycle and composition and
nothing else. It computes no statistic, decides no gate, and reaches no network: each of
those already lives in a part that specified it.

Both surfaces reach the same function. `python3 -m core.runtime` and the cockpit's Research
panel both call `core.runtime.run`, and the panel builds everything inside its worker thread
because SQLite connections do not cross threads.

```
  declaration  →  a hypothesis, a named author, a region. Nothing else is required.
        │
        ├─ region_defaults      the universe and the neutralization the region publishes,
        │                       derived and printed, never guessed
        ├─ resolve_session      one login attempt, or a stated offline run
        ├─ pin_catalogue        the platform's own field list — the one read an expression
        │                       may be composed from, and the reason an offline run without
        │                       --expression stops here instead of inventing a field name
        ├─ proposer_for         one expression, composed once, before anything freezes
        └─ admit                the preregistration: frozen, hashed, authored by a person
        │
  round │  (bounded: --max-rounds, and it stops early at GRID_EXHAUSTED)
        ├─ enumerate_sweep      variants from the declared grid only, one dimension per round
        ├─ budget reservation   the family's B5 budget, charged before any POST
        ├─ batch pack + send    through the Quartermaster, the single egress point
        ├─ poll + fan out       parents to children, honouring Retry-After
        ├─ record sets          all 19, with what was missing recorded as missing
        ├─ evidence packet      immutable, deterministically hashed
        ├─ coverage verdict     against the preregistered minimum
        ├─ gate chain           five research gates, then the nine-rung platform ladder
        ├─ council              nine seats; four binding and deterministic, three advisory
        │                       and model-backed, and which model answered is now on record
        └─ trial verdict        a deterministic reducer, never a model
        │
  end   →  one of six terminal states, each with its own shell exit code
        └─ per candidate: the gate rows, the ladder rung, the weight band, the quorum,
           and B8 §9.6's gap board with the human procedure that closes it
```

## Where a human is genuinely required

These are the interruptions that are supposed to happen. Removing any of them would be
removing the reason the system is trustworthy, not removing friction.

1. **Authoring the hypothesis.** A run needs a named human author and refuses an `agent:` or
   `bot:` prefix. The preregistration freeze records that name.
2. **Approving a final submission.** `APPROVE_FINAL_SUBMISSION` is inert, has no button, and
   `core/submission/` contains no call that submits an alpha. The only `submit()` in the
   repository is the Quartermaster's, which posts a *simulation* through the single gated
   egress point and cannot approve anything. A qualified candidate is not an approved one.
   What the run hands over instead is the gap board and the numbered checklist.
3. **Performing the platform steps.** Naming the alpha, applying the tag, pasting a rationale
   in your own words, confirming the platform's own classification. Nothing on that checklist
   arrives ticked — ticking one records that a named person did it, and this system has no
   name to record.
4. **Re-authorising a family budget.** `REAUTHORISE_FAMILY_BUDGET` calls
   `require_human_actor`. A loop may not grant itself more trials.
5. **Reviving a killed hypothesis.** A named human, a reason, and fresh positive budget.
6. **Declaring another search dimension.** When the declared grid is exhausted the run stops
   at `GRID_EXHAUSTED` rather than re-enumerating a variant set B8 has already recorded.
   More search means a new preregistration, which means a signature.
7. **Resolving a quarantine.** An attempt whose outcome was never observed is quarantined for
   a named human rather than retried blind.

## Where a human is not required, and no longer is

Each of these was a manual step that the machine can legitimately do, and each is now done —
which is a different claim from "was always automated". The specifications never asked for
these; they were gaps between parts that each did their own job correctly.

- **Composing a base expression.** From field names the platform's own catalogue listed. The
  refusal that remains is composing one *without* that catalogue.
- **Deriving the universe and the neutralization** from the region, in the real run and in the
  dry-run preview alike.
- **Building the submission gap board.** B8 §9.6's analysis reached no screen for the whole of
  B8: `build_board` and `build_tag_checklist` were imported by tests and by nothing else.
- **Sweeping the declared grid**, reserving budget, packing, sending, polling, fanning out,
  fetching record sets, building packets, running the gate chain and convening the council.
- **Recording which model answered each advisory seat** — the model the gateway *served*, not the
  one the chain asked for — and warning when two seats shared one link.
- **Noticing that this exact search has been declared before.** Same hypothesis text, same base
  settings, same bounds: `intake.prior_declarations` names every earlier frozen version and says
  whether the trials are charged to a pool those attempts already drew from. It notices; it does not
  refuse, and the row above says why that is a person's call.
- **Sweeping the Sentinel** once per round, and writing what it found.

## The model links, as measured on this tree

`python3 -m core.runtime --check-providers` sends one bounded request per configured link, through
the chain's own client factory, and prints the result by the credential's *environment-variable
name* — never a value, never a URL. Run here it found **17 configured links, of which 2 answered**.
That is not a failure: three advisory seats need a model and one usable link fills all three, which
is exactly the reading `core/runtime/independence.py` exists to warn about.

Two things in that report are worth an operator's attention because both were mistaken for
something else at first:

- **12 of the 15 non-answers were `401`, and the probe attributes them to four accounts rather than
  to twelve models.** A credential the gateway rejects says nothing about the models behind it, so
  marking twelve models broken on four account refusals would be the wrong record. `--check-providers`
  exits 0 while one link answers.
- **One link answered under a different name than it was asked for.** `deepseek/DeepSeek-V4-Pro` was
  served by `nvidia/nemotron-3-ultra-550b-a55b`. The client had always parsed the served name and the
  probe had always reported it, but the council's provenance recorded the *requested* one — and
  `independence.py` compares exactly those strings, so two seats asking for two different models and
  both served one substitute compared as two independent opinions. `ChainedChatClient` now carries
  the served name and `council_plan._model_link` prefers it, which is what makes the shared-link
  warning true under substitution rather than only under honest routing. Pinned by three tests in
  `tests/test_runtime_governance.py`.

One gateway in the configured set is known to be down and is not a defect in this tree.

## The six endings, and what each obliges

| State | Exit | What it obliges of the operator |
|---|---|---|
| `QUALIFIED_RESULT` | 0 | perform the checklist in the platform; the approval is yours |
| `BEST_AVAILABLE_RESULT` | 0 | decide whether the best of a bounded search is worth anything |
| `INCONCLUSIVE` | 2 | nothing. The evidence did not decide it, and neither should you |
| `BUDGET_EXHAUSTED` | 3 | re-authorise the family, or stop. A loop may not do this |
| `HUMAN_DECISION_REQUIRED` | 4 | read the unresolved candidates and decide |
| `SYSTEM_BLOCKED` | 5 | fix what it names. It names one thing, not a category |

There is no seventh state, no "keep looking" mode, and no perfect-alpha criterion, because
the repository defines none. Every bound is a ceiling and a run that reaches one stops and
says which one.

## What is open, and who owns it

Open means a person has to decide something. None of it is closed by a green test suite, and
a green suite is exactly what an unclosed item looks like from the inside.

| Item | Owner | Why it is open |
|---|---|---|
| `B8.md` §36 items 13–17 | **unassigned** | five acceptance items with no owner, listed in `docs/backend/B8_RESULTS.md` |
| B7's six acceptance items | **unassigned** | listed in `docs/backend/B7_RESULTS.md` |
| B7 divergence 10 — the duplicate-alpha check's scope | human | whether it should be scoped wider than one parent is a contract question |
| B7 §30.2's fifth reconciliation rung | human | it has no documented platform endpoint to stand on |
| B6 divergence 5 — §5.4's `snapshot_hash` material | human | the implementation and case 53 read differently |
| B0.5's seven remaindered navigation rows | human | named in `docs/backend/B0_5_RESULTS.md`, asserted as absences in tests |
| Whether two advisory opinions may come from one model | human | `core/runtime/independence.py` names the link that answered each counted advisory seat — by the name the gateway *served*, since a substitution measured on this tree would otherwise read as two providers — and says so when two were the same one. It stops at saying so. Raising §5.2's floor from two *opinions* to two *distinct models* would return `INCOMPLETE_EVIDENCE` for every candidate in a single-credential environment, which is a research-policy call for whoever holds the credential budget, and the floor itself is B8's to move |
| Whether B7's text scrub should cover the four words its key scrub does | human | `SECRET_KEY_PARTS` redacts `auth`, `session`, `signature` and `private` when they are dictionary *keys*; `_CREDENTIAL_SHAPED` has no name for any of the four as free text, so `signature: <hex>` survives `scrub()`. Measured on this tree, not inferred. Widening the patterns is a B7 contract change and B7's evidence maps are keyed to the current set, so it is a decision rather than a patch |
| Whether B7's keyword rule should reach past an underscore | human | the same defect from the other side, and a wider one: every alternative in `_CREDENTIAL_SHAPED` is `\b`-anchored, and `_` is a word character, so `\btoken` does not match the `token` in `access_token`. `token=` is covered and `access_token=`, `refresh_token=`, `id_token=`, `client_secret=`, `auth_token=`, `x_api_key=` are not — the standard OAuth vocabulary. Two things keep it narrow and both were measured: a URL context is covered by `_URL` whatever the parameter is called, and a value of 40 characters or more is covered by `_LONG_OPAQUE` whatever its key is called, which covers most real tokens. What leaks is a **short** value under a prefixed key **outside** a URL. Pinned as an absence in `tests/test_runtime_security.py`, so the day this is decided the test fails and names this row |
| What a repeated declaration should cost | human | every id in `core/entities/models.py` is a `uuid4`, so admitting one declaration twice writes two `HypothesisVersion`s, two families and — unless the caller names a program — two `ResearchProgram`s. `BudgetGate._reserve_locked` is the only cross-family bound in the repository and it bounds *per program*, so a re-run gets a fresh full ceiling and nothing adds the attempts up. Measured both ways in `tests/test_runtime_research_quality.py`: under one program the second family's 80-trial reservation is refused with `program_remaining` at 20, and under two — the default before `--program-id` existed — the identical pair is allowed, 160 trials against a declaration budgeted for 80. `intake.prior_declarations` now names every earlier frozen version of the same search and the warning names `--program-id` as the remedy, and it stops there. Three answers are defensible and they are not the same research position: refuse the repeat, inherit the earlier family's remaining budget, or treat it as legitimate replication that should be charged to one program. Choosing is a multiple-testing policy call, and DSR and FWER are computed from the counts the choice decides |

## Known disconnections, recorded rather than wired blind

Each of these is a capability that exists, is tested, and has no production caller. Wiring
one without deciding what should call it would be inventing a requirement, so each is written
down here instead.

- **`core/tracking/`** — post-submission tracking has no production importer. It cannot have
  one: it needs an alpha a human has already submitted on the platform, and there is no
  submission path here to produce that. A caller would be a *human-initiated* command
  ("track this alpha I submitted"), not part of the automated loop.
- **`core/consultant/consultant_chat.py`** — Module 7.2's read-only research-history
  consultation, referenced by `core/model_routing.py` as a role and by no caller. B8's
  `core/ai_interface/` covers the same ground under the newer contracts. Whether 7.2 is
  superseded or complementary is a decision, not a defect; it is 524 lines with its own
  tests and deleting it on suspicion would be worse than leaving it named here.
- **`core/submission/submission_ledger.py`'s checklist writers** — `open_checklist` and
  `record_checklist_completion` are deliberately not called: `check_item` needs the name of
  the person who performed the step, and a controller has none to supply. This one is a
  design decision rather than a gap, and it is listed here so that it stays one.
- **`PreregistrationStore.fork` and `EntityStore.revive`** — the two continuation seams. Both
  are implemented and tested; neither has a caller outside `tests/`. They are the surface
  human-required items 5 and 6 above would act through: `fork` supersedes a frozen record with
  a new family, `revive` brings back a killed hypothesis, and each takes a named human and a
  reason precisely so a loop cannot do it. What is missing is the command a person invokes,
  and `_proposal_request` in `core/runtime/controller.py` already says what it would unlock —
  `ProposalRequest.prior_expressions` and `prior_failures` are documented, read by
  `core/runtime/proposer.py`, and left empty by the single-proposal run, because a populated
  `prior_expressions` under a closed declaration would be one round of search after the fact.
  A continuation surface is the caller they were written for. Building one is not wiring: it
  has to decide what a forked family inherits and what the operator sees before signing.

## What "done" would mean

Not "finds a good alpha" — the repository defines no such criterion and offering one would be
this layer doing research instead of running it. Done means:

1. Every item in the open table above has an owner, and the unassigned ones have an answer.
2. Every capability in the disconnections list is either called by something a human invokes,
   or removed with its reason recorded.
3. A run with a live platform session reaches a terminal state other than `SYSTEM_BLOCKED`
   without a person touching anything between start and the checklist. This has been measured
   on the integration rig — real stores, queue, funnel, gates and council, only the two
   credentialed seams scripted — and **not** against the live platform, which is the single
   largest gap between what is verified and what is claimed.
4. The seven human-required interruptions above are still exactly seven.
