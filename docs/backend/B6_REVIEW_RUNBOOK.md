# B6 Review Runbook (Fast + Safe)

## Purpose

This is a **review execution guide** for B6 contract verification.

Use this when you want to validate B6 quickly without touching implementation code.

## What this gives you

- A stable review order (quick confidence -> deep confidence).
- Exact command sequence with expected outcomes.
- A fail-triage map to jump from failed ID class to likely module.
- No mutation workflow: read/verify/report only.

## Review order

1. **Coverage map sanity**
   - Open `docs/backend/B6_EXPANDED_COVERAGE_MAP.md` for I/N/SEC ids.
   - Open `docs/backend/B6_SPEC_CASE_MAP.md` for §32's numbered cases 52–129.
   - Confirm your target IDs are listed. Both maps are parsed by tests, so a citation in them
     resolves to a real test function or the focused pack fails.

2. **Expanded suite only (fast gate)**
   - Run `python -m pytest -q tests/test_b6_expanded_contracts.py`.
   - Expected baseline: `62 passed`.

3. **B6-focused pack (functional gate)**
   - Run:
     `python -m pytest -q tests/test_b6_core.py tests/test_field_catalogue.py tests/test_field_funnel.py tests/test_semantic_screener.py tests/test_rule_lawyer.py tests/test_provenance_auditor.py tests/test_vector_validator.py tests/test_coverage_auditor.py tests/test_crowding_reader.py tests/test_dataset_usage_monitor.py tests/test_b6_expanded_contracts.py tests/test_b6_review_gate.py tests/test_b6_adversarial_pass.py tests/test_b6_spec_cases.py`
   - Expected baseline: `344 passed`.

4. **Full regression (non-collision gate)**
   - Run `python -m pytest -q`.
   - Expected baseline: `5086 passed, 5 warnings`. This floor tracks the whole repository, not
     B6: it was `1326` when B6 shipped and was raised as B7 and B8 landed. It is the same
     constant in all three review gates, and `tests/test_doc_code_reconciliation.py` fails if they
     diverge or if this line stops naming it. Raise it when the suite grows; never lower it to make
     a run go green.

Steps 2–4 are also what `python scripts/b6_review_gate.py` runs, with these baselines
enforced (`--quick` skips step 4 only). Prefer the gate: it writes machine-readable evidence
to `docs/backend/b6_review_last_run.json`, and its own parser is tested by
`tests/test_b6_review_gate.py` in the focused pack.

## The adversarial pass

`tests/test_b6_adversarial_pass.py` is §35.1's ten-attempt pass, and it is the suite that
asserts the *absence* of a leak — a credential in a traceback, a write verb reaching the
platform, a row appended to a closed pin. It is `49 passed` on its own. Read
[`B6_ADVERSARIAL_PASS.md`](B6_ADVERSARIAL_PASS.md) alongside it: the write-up names the nine
findings (A-1…A-9), the residuals that are detected rather than prevented, and the
independence caveat. A failure there is a security regression, not a flake.

## The §32 spec-case pack

`tests/test_b6_spec_cases.py` is the residue of §32's 78 numbered cases (52–129): the 15 that
no other suite enforced, plus `test_every_spec_case_has_a_named_home`, which parses
[`B6_SPEC_CASE_MAP.md`](B6_SPEC_CASE_MAP.md) and fails if any case is unmapped or any cited node
id resolves to nothing. It is `20 passed` on its own. It is the only place cancellation
(E-27/E-28), a lost compare-and-swap, and a `PRAGMA foreign_keys` that did not take are
measured. Read the map's Divergences section alongside it: five cases describe behaviour B6
deliberately does not have, and divergence 5 is an open contract question, not a choice.

## Failure triage (ID class -> likely module)

- **I-xx failures**
  - First look: `core/fields/catalogue.py`, `core/fields/funnel.py`, `core/fields/service.py`.
- **N-xx failures**
  - First look: guards/immutability in `core/fields/field_store.py`, parser/validation in `core/scouts/semantic_screener.py`, scrubbing in `core/fields/errors.py`.
- **SEC-xx failures**
  - First look: `core/fields/errors.py`, `core/fields/snapshot.py`, `core/scouts/*.py` imports and string-handling boundaries.

## Strict no-mutation review mode

If you want pure audit mode:

1. Do **not** run any formatter or refactor tool.
2. Run only read + test commands.
3. Report using:
   - failing ID(s)
   - failing test function
   - impacted module path
   - observed vs expected behavior

## Known open non-blocking facts (B6)

- Platform ambiguity still documented: B6_EXPANDED §1.4 row 1 (`/data-fields` read routing via Quartermaster).
- `register_b6_handlers` wiring remains integration plumbing in this checkout, not a B6 contract-completeness gap.
- **Spec-internal conflict, open for a human:** §5.4's `snapshot_hash` material excludes
  `description`; §32 case 53 asks a description edit to move the hash. The implementation follows
  §5.4. See divergence 5 in [`B6_SPEC_CASE_MAP.md`](B6_SPEC_CASE_MAP.md) for what changing it
  would move. A reviewer should not treat
  `test_53_a_changed_description_moves_the_prompt_hash_not_the_pin_hash` as a weakened assertion:
  it asserts the built behaviour in four directions and names the conflict.
- Four further §32 divergences (cases 62, 97, 105, 127) are deliberate design choices, each
  stated in that same section.

