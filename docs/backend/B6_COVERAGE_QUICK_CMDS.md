# B6 Coverage Quick Commands

Use this as a copy/paste command deck during review.

## 1) Expanded matrix gate

```bash
python -m pytest -q tests/test_b6_expanded_contracts.py
```

## 2) B6-focused functional gate

```bash
python -m pytest -q \
  tests/test_b6_core.py \
  tests/test_field_catalogue.py \
  tests/test_field_funnel.py \
  tests/test_semantic_screener.py \
  tests/test_rule_lawyer.py \
  tests/test_provenance_auditor.py \
  tests/test_vector_validator.py \
  tests/test_coverage_auditor.py \
  tests/test_crowding_reader.py \
  tests/test_dataset_usage_monitor.py \
  tests/test_b6_expanded_contracts.py \
  tests/test_b6_review_gate.py \
  tests/test_b6_adversarial_pass.py \
  tests/test_b6_spec_cases.py
```

## 2b) §35.1 adversarial pass only

```bash
python -m pytest -q tests/test_b6_adversarial_pass.py
```

Ten attempts, one per §35.1 row. Write-up: `docs/backend/B6_ADVERSARIAL_PASS.md`.
Run one attempt with `-k attempt09`.

## 2c) §32 spec cases only

```bash
python -m pytest -q tests/test_b6_spec_cases.py
```

The residue of §32's numbered cases 52-129, plus the guard that parses
`docs/backend/B6_SPEC_CASE_MAP.md` and fails on a citation that resolves to no real test.
Run one case with `-k test_127`.

## 3) Full non-collision gate

```bash
python -m pytest -q
```

## 4) ID inventory guard (drift detector)

```bash
python -m pytest -q tests/test_b6_expanded_contracts.py \
  -k "traceability"
```

## 5) Run one ID class only

### Integration-only

```bash
python -m pytest -q tests/test_b6_expanded_contracts.py -k "test_i"
```

### Negative-only

```bash
python -m pytest -q tests/test_b6_expanded_contracts.py -k "test_n"
```

### Security-only

```bash
python -m pytest -q tests/test_b6_expanded_contracts.py -k "test_sec"
```

## 6) Quick map open points

- Coverage index (I/N/SEC): `docs/backend/B6_EXPANDED_COVERAGE_MAP.md`
- Spec-case index (§32 cases 52-129) and the five divergences: `docs/backend/B6_SPEC_CASE_MAP.md`
- Review workflow: `docs/backend/B6_REVIEW_RUNBOOK.md`
- Adversarial pass (§35.1) findings and residuals: `docs/backend/B6_ADVERSARIAL_PASS.md`
- Results and baselines: `docs/backend/B6_RESULTS.md`

## 7) One-command automated gate (new)

```bash
python scripts/b6_review_gate.py
```

Quick mode (skip full regression):

```bash
python scripts/b6_review_gate.py --quick
```

Writes machine-readable evidence to:

- `docs/backend/b6_review_last_run.json`
