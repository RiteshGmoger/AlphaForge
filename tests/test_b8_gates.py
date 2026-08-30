"""B8's third state and the IS-status ladder: §32 cases 111-147, E-7…E-23, N-12…N-27.

Every test in this file runs with no store, no clock, no provider and no model. That is not
a convenience — §3.2 puts `not_evaluated.py`, `is_ladder.py`, `remedy_router.py` and
`subuniverse.py` on a purity list, and a test that needed a fixture database to check a
boundary would be evidence that one of them had acquired a dependency it must not have.

Four families of assertion, in the order the spec builds them:

**The third state refuses to be a boolean** (cases 113-114, N-12/N-13). `bool(NOT_EVALUATED)`
raises and `<` raises. §40.2 check A is explicit that if `bool()` ever returns instead of
raising, "R-1 is live" — a `NOT_EVALUATED` that answers a truthiness question will be read as
a pass by the first `if` statement it meets.

**Conditions activate strictly beyond their threshold** (E-10…E-12). Turnover exactly 10.0%,
turnover exactly 30.0% and correlation exactly 0.30 do *not* activate their steps, so each is
tested on both sides of the boundary rather than at one convenient point.

**Masking produces absences, not passes** (case 135, §5.4). After the first failure the
remaining steps are `NOT_EVALUATED`; a report that marked them `PASS` would claim nine
verified properties on the strength of one measurement.

**Remedies are B1's bytes** (case 129). Compared against `capability_profile.IS_STATUS_LADDER`
rather than against a literal typed into this file, because a literal here would agree with a
copy in `remedy_router.py` and both could be wrong together.
"""

from __future__ import annotations

import ast
import math
from pathlib import Path

import pytest

from core.gates import (
    GATE_ORDER,
    LADDER_NAMES,
    LADDER_REMEDIES,
    NOT_EVALUATED,
    Evidence,
    GateChainResult,
    GateEval,
    GateName,
    GateVerdict,
    LadderFailure,
    LadderReport,
    LadderStep,
    LadderStepUnknown,
    LadderVerdict,
    Metrics,
    NotEvaluated,
    NotEvaluatedIsNotABool,
    NotEvaluatedIsNotOrdered,
    RemedyUnmapped,
    SubUniverseAgreement,
    WeightVerdict,
    band_for,
    compute_subuniverse,
    condition_active,
    evaluate_ladder,
    evaluate_robustness,
    graded_requirements,
    insufficient_trials,
    is_not_evaluated,
    ladder_condition,
    ladder_name,
    ladder_remedy,
    not_evaluated,
    route,
    route_report,
)
from core.gates import is_ladder as is_ladder_module
from core.gates import subuniverse as subuniverse_module
from core.worldquant.capability_profile import (
    IS_STATUS_LADDER,
    SUBUNIVERSE_FIXED_RATIOS,
)
from core.worldquant.thresholds import (
    FITNESS_MIN,
    IS_LADDER_GRADES,
    SELF_CORR_MAX,
    SHARPE_MIN,
    WEIGHT_LIMIT_IS_SUBMISSION,
    WEIGHT_LIMIT_OS_MANDATORY,
)

REPO = Path(__file__).resolve().parents[1]


def clean(**overrides: object) -> Metrics:
    """A candidate that clears every step, so a test can break exactly one thing.

    Built from B0's minimums rather than from round numbers: a fixture with a hardcoded
    Sharpe of ``3.0`` silently stops testing anything the day the platform raises its bar.
    """
    base = {
        "sharpe": SHARPE_MIN[1] * 1.5,
        "fitness": FITNESS_MIN[1] * 1.5,
        "turnover": 0.15,
        "correlation": 0.2,
        "max_weight": 0.04,
        "weight_concentrated": False,
        "delay1_sharpe": SHARPE_MIN[1] * 0.5,
        "subuniverse_sharpe": SHARPE_MIN[1],
        "illiquid_after_cost_sharpe": 0.5,
        "rank_sharpe_2y": SHARPE_MIN[1],
        "superuniverse_sharpe": SHARPE_MIN[1] * 1.4,
    }
    base.update(overrides)
    return Metrics(**base)  # type: ignore[arg-type]


# =============================================================================
# The third state — §32 cases 111-114, N-12…N-15, §40.2 check A
# =============================================================================

def test_not_evaluated_is_not_a_bool():
    """Case 113, N-12, §40.2 check A. Raising is the whole point of the type."""
    with pytest.raises(NotEvaluatedIsNotABool):
        bool(NOT_EVALUATED)
    with pytest.raises(NotEvaluatedIsNotABool):
        if NOT_EVALUATED:  # pragma: no cover - the `if` is the assertion
            pass
    with pytest.raises(NotEvaluatedIsNotABool):
        not NOT_EVALUATED


def test_not_evaluated_is_not_ordered():
    """Case 114, N-13. A "worst verdict wins" reducer must not be able to sort it."""
    for operation in (
        lambda: NOT_EVALUATED < NOT_EVALUATED,
        lambda: NOT_EVALUATED > NOT_EVALUATED,
        lambda: NOT_EVALUATED <= NOT_EVALUATED,
        lambda: NOT_EVALUATED >= NOT_EVALUATED,
    ):
        with pytest.raises(NotEvaluatedIsNotOrdered):
            operation()
    with pytest.raises(NotEvaluatedIsNotOrdered):
        sorted([NOT_EVALUATED, NOT_EVALUATED])


def test_not_evaluated_never_equals_a_verdict():
    """N-14. ``==`` returns ``False``, not `NotImplemented`.

    Returning `NotImplemented` would hand the comparison back to `GateVerdict.PASS`, whose
    `str` equality would then compare ``"NOT_EVALUATED"`` against ``"PASS"`` and answer
    correctly by luck. Luck is not a guarantee, so `__eq__` answers `False` itself.
    """
    assert (NOT_EVALUATED == GateVerdict.PASS) is False
    assert (NOT_EVALUATED == LadderVerdict.PASS) is False
    assert (NOT_EVALUATED == "NOT_EVALUATED") is False
    assert (NOT_EVALUATED != GateVerdict.PASS) is True
    assert NOT_EVALUATED == NotEvaluated()


def test_not_evaluated_carries_its_reason_and_prerequisite():
    """Case 111. A third state with no reason is an unexplained gap."""
    value = not_evaluated("no record set", "record_sets.IS")
    assert value.reason == "no record set"
    assert value.prerequisite == "record_sets.IS"
    assert str(value) == "NOT_EVALUATED"
    assert is_not_evaluated(value)
    with pytest.raises(ValueError):
        not_evaluated("")


def test_insufficient_trials_names_the_number_it_wanted():
    """Case 112, N-15. ``INSUFFICIENT_TRIALS`` is a reason, not a fourth state."""
    value = insufficient_trials(1, 2)
    assert is_not_evaluated(value)
    assert value.reason == "INSUFFICIENT_TRIALS"
    assert "2" in (value.prerequisite or "") and "1" in (value.prerequisite or "")


def test_not_evaluated_is_hashable_and_frozen():
    """It ends up in a set of gate outcomes and in a hashed row, so both must work."""
    assert len({NOT_EVALUATED, NotEvaluated()}) == 1
    assert len({not_evaluated("a"), not_evaluated("b")}) == 2
    with pytest.raises(Exception):
        NOT_EVALUATED.reason = "changed"  # type: ignore[misc]


# =============================================================================
# The weight band — §32 case 133, E-13, E-14, N-24, N-25
# =============================================================================

@pytest.mark.parametrize(
    "observed,expected",
    [
        (0.079, WeightVerdict.PASS),
        (WEIGHT_LIMIT_OS_MANDATORY, WeightVerdict.WARN_OS),   # E-13: the lower edge
        (0.091, WeightVerdict.WARN_OS),
        (WEIGHT_LIMIT_IS_SUBMISSION, WeightVerdict.FAIL_IS),  # E-14: 0.10 fails IS
        (0.101, WeightVerdict.FAIL_IS),
    ],
)
def test_weight_band_boundaries(observed, expected):
    """Case 133. Both limits are inclusive lower edges of their band."""
    assert band_for(observed) is expected


def test_unmeasured_weight_is_unknown_not_pass():
    """N-24. `PASS` here would be a claim about a number nobody has."""
    assert band_for(None) is WeightVerdict.UNKNOWN


def test_warn_os_is_not_pass():
    """§4.2's warning: the band that would silently waste a submission."""
    assert band_for(0.09) is not WeightVerdict.PASS
    assert WeightVerdict.WARN_OS is not WeightVerdict.PASS


def test_weight_step_fails_on_concentration_alone():
    """B1 step 1 has two halves joined by OR; a low max weight does not excuse the second."""
    report = evaluate_ladder(clean(weight_concentrated=True), "USA", 1)
    assert report.step(1).verdict is LadderVerdict.FAIL
    assert report.first_failure == 1


# =============================================================================
# Ladder conditions — E-10, E-11, E-12, E-17
# =============================================================================

def test_unconditional_steps_report_condition_none():
    """E-17. ``None`` means "no condition", which is not "condition inactive"."""
    report = evaluate_ladder(clean(), "USA", 1)
    for index in (1, 2, 3, 6, 8):
        assert ladder_condition(index) is None
        assert report.step(index).condition_active is None


@pytest.mark.parametrize("turnover,active", [(0.10, False), (0.1000001, True), (0.09, False)])
def test_turnover_condition_activates_strictly_above_ten_percent(turnover, active):
    """E-10. B1 writes ``turnover_gt``, so 10.0% exactly does not activate step 4."""
    assert condition_active(ladder_condition(4), clean(turnover=turnover), 1) is active


@pytest.mark.parametrize("turnover,active", [(0.30, False), (0.3000001, True)])
def test_turnover_condition_activates_strictly_above_thirty_percent(turnover, active):
    """E-11. Step 5 needs turnover *and* correlation beyond their thresholds."""
    metrics = clean(turnover=turnover, correlation=0.31)
    assert condition_active(ladder_condition(5), metrics, 1) is active


@pytest.mark.parametrize("correlation,active", [(0.30, False), (0.3000001, True)])
def test_correlation_condition_activates_strictly_above_point_three(correlation, active):
    """E-12. 0.30 exactly leaves step 5 inactive."""
    metrics = clean(turnover=0.4, correlation=correlation)
    assert condition_active(ladder_condition(5), metrics, 1) is active


def test_condition_inactive_is_not_a_pass():
    """§5.4/case 134. Bypassing a condition proves nothing about the step."""
    report = evaluate_ladder(clean(turnover=0.05), "USA", 1)
    step = report.step(4)
    assert step.condition_active is False
    assert step.verdict is LadderVerdict.CONDITION_INACTIVE
    assert step.verdict is not LadderVerdict.PASS
    assert step.remedy is None


def test_delay_condition_reads_the_delay_not_a_metric():
    """B1 step 7 activates only at delay 0."""
    assert condition_active(ladder_condition(7), clean(), 0) is True
    assert condition_active(ladder_condition(7), clean(), 1) is False


def test_illiquid_condition_reads_the_universe_flag():
    """B1 step 9 activates only on an illiquid universe."""
    assert condition_active(ladder_condition(9), clean(universe_illiquid=True), 1) is True
    assert condition_active(ladder_condition(9), clean(universe_illiquid=False), 1) is False


def test_condition_with_an_unmeasurable_input_is_inactive_not_a_comparison():
    """E-15's rule applied to conditions: nothing is compared against ``None``."""
    assert condition_active(ladder_condition(4), clean(turnover=None), 1) is False
    assert condition_active(ladder_condition(4), clean(turnover=math.nan), 1) is False


def test_every_b1_condition_key_is_handled():
    """A new key in B1's table must be implemented, not ignored.

    `condition_active` raises `KeyError` on an unknown key rather than skipping it, so this
    test proves the current table is fully covered *and* that a future addition fails loudly.
    """
    keys = {key for _i, _n, condition, _r in IS_STATUS_LADDER if condition for key in condition}
    assert keys <= set(is_ladder_module.CONDITION_READERS)
    with pytest.raises(KeyError):
        condition_active({"unheard_of_gt": 1.0}, clean(), 1)


# =============================================================================
# Graded requirements — §32 cases 125-128, E-18, E-19
# =============================================================================

def test_graded_requirements_are_derived_from_b0_not_typed_in():
    """Case 125. ``SHARPE_MIN[delay] × IS_LADDER_GRADES``, computed here and there."""
    for delay, base in SHARPE_MIN.items():
        requirements = graded_requirements(delay, base)
        assert set(requirements) == {float(grade) for grade in IS_LADDER_GRADES}
        for grade, required in requirements.items():
            assert required == pytest.approx(base * grade)


def test_graded_requirements_are_none_when_the_base_is_unknown():
    """A requirement of ``0.0`` would be a bar every alpha clears."""
    assert set(graded_requirements(None, None).values()) == {None}


def test_no_sharpe_literal_in_the_ladder_module():
    """Case 126. The graded bars must be read from B0, so none may be written here.

    Walks the AST for float constants rather than grepping, so a number inside a docstring
    or a comment does not fail the test and a number inside an expression cannot hide.
    """
    tree = ast.parse((REPO / "core" / "gates" / "is_ladder.py").read_text(encoding="utf-8"))
    platform_numbers = set(SHARPE_MIN.values()) | set(FITNESS_MIN.values())
    found = {
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, float)
    }
    assert not (found & platform_numbers), f"platform Sharpe/fitness literal in is_ladder: {found}"


def test_clears_at_reports_the_highest_grade_cleared():
    """E-18. A candidate that clears 1.00 reports ``"1.00"``, not ``True``."""
    base = SHARPE_MIN[1]
    metrics = clean(sharpe=base * 1.01, turnover=0.4, correlation=0.4)
    report = evaluate_ladder(metrics, "USA", 1, universe=None)
    assert report.step(5).condition_active is True
    assert report.clears_at == "1.00"


def test_clears_nothing_is_none_not_the_lowest_grade():
    """E-19. ``None`` and ``"0.75"`` are different facts and are stored differently."""
    metrics = clean(sharpe=SHARPE_MIN[1] * 0.5)
    report = evaluate_ladder(metrics, "USA", 1)
    assert report.clears_at is None
    assert report.first_failure == 3


def test_clears_at_075_when_only_the_lowest_grade_is_met():
    base = SHARPE_MIN[1]
    metrics = clean(sharpe=base * 0.8, turnover=0.4, correlation=0.4)
    report = evaluate_ladder(metrics, "USA", 1)
    assert report.clears_at == "0.75"
    assert report.step(3).verdict is LadderVerdict.PASS
    assert report.step(4).verdict is LadderVerdict.FAIL


def test_margin_is_reported_on_a_pass_too():
    """§5.4. "clears with margin 0.4" is the number that tells a researcher what to do next."""
    report = evaluate_ladder(clean(), "USA", 1)
    step = report.step(3)
    assert step.verdict is LadderVerdict.PASS
    assert step.margin is not None and step.margin > 0


def test_step_two_uses_b0_self_correlation_limit():
    """B1 step 2's bar is B0's `SELF_CORR_MAX`, not a number chosen here."""
    passing = evaluate_ladder(clean(correlation=SELF_CORR_MAX), "USA", 1)
    assert passing.step(2).verdict is LadderVerdict.PASS
    failing = evaluate_ladder(clean(correlation=SELF_CORR_MAX + 0.01), "USA", 1)
    assert failing.step(2).verdict is LadderVerdict.FAIL


# =============================================================================
# Absent and NaN measurements — E-15, N-22, N-23
# =============================================================================

def test_absent_measurement_is_not_evaluated_not_a_failure():
    """N-22. A gap in the evidence is not a verdict against the alpha."""
    report = evaluate_ladder(clean(sharpe=None), "USA", 1)
    step = report.step(3)
    assert is_not_evaluated(step.verdict)
    assert step.evaluated is False
    assert step.not_evaluated_reason
    assert report.first_failure is None


def test_nan_is_never_compared():
    """E-15. `NaN` is `NOT_EVALUATED`, and no comparison against it happens on the way."""
    report = evaluate_ladder(clean(sharpe=math.nan), "USA", 1)
    assert is_not_evaluated(report.step(3).verdict)
    assert report.step(3).observed is None


def test_unknown_delay_leaves_the_graded_steps_unevaluated():
    """No `SHARPE_MIN` for a delay means no bar, which means no verdict."""
    report = evaluate_ladder(clean(), "USA", 7)
    for index in (3, 4, 5):
        step = report.step(index)
        if step.condition_active is False:
            continue
        assert is_not_evaluated(step.verdict)


# =============================================================================
# Ordering and masking — §32 cases 135-140, N-26
# =============================================================================

def test_report_always_has_nine_steps_in_platform_order():
    """Case 136. Nine rows, indexes 1..9, B1's names."""
    report = evaluate_ladder(clean(), "USA", 1)
    assert len(report.steps) == 9
    assert [step.index for step in report.steps] == list(range(1, 10))
    assert [step.name for step in report.steps] == [LADDER_NAMES[i] for i in range(1, 10)]


def test_failure_masks_every_later_step():
    """Case 135, §5.4. The platform stopped, so later steps have no observation."""
    report = evaluate_ladder(clean(max_weight=0.5), "USA", 1)
    assert report.first_failure == 1
    assert report.step(1).verdict is LadderVerdict.FAIL
    for index in range(2, 10):
        step = report.step(index)
        assert is_not_evaluated(step.verdict), f"step {index} should be masked"
        assert step.observed is None
        assert step.remedy is None


def test_masked_steps_say_which_step_masked_them():
    """An absence that cannot explain itself is indistinguishable from a bug."""
    report = evaluate_ladder(clean(max_weight=0.5), "USA", 1)
    assert "1" in (report.step(4).verdict.prerequisite or "")


def test_report_rejects_a_wrong_step_count_or_order():
    """The invariant is enforced by the type, not by the one function that builds it."""
    report = evaluate_ladder(clean(), "USA", 1)
    with pytest.raises(LadderStepUnknown):
        LadderReport(
            candidate_id="c", region="USA", delay=1,
            steps=report.steps[:8], clears_at=None, first_failure=None,
            weight_band=WeightVerdict.PASS,
        )
    with pytest.raises(LadderStepUnknown):
        LadderReport(
            candidate_id="c", region="USA", delay=1,
            steps=tuple(reversed(report.steps)), clears_at=None, first_failure=None,
            weight_band=WeightVerdict.PASS,
        )


def test_step_index_outside_one_to_nine_raises():
    """N-19. There is no step 0 and no step 10."""
    for index in (0, 10, -1):
        with pytest.raises(LadderStepUnknown):
            ladder_name(index)
        with pytest.raises(LadderStepUnknown):
            ladder_remedy(index)


# =============================================================================
# Remedies — §32 cases 129-132, E-20, E-21, N-20, N-21
# =============================================================================

def test_remedy_text_is_byte_exact_from_b1():
    """Case 129. Compared against B1's table, never against a literal in this file."""
    for index, name, _condition, remedy in IS_STATUS_LADDER:
        routed = route(LadderFailure(step_index=index, step_name=name))
        assert routed.text == remedy
        assert routed.text is LADDER_REMEDIES[index] or routed.text == LADDER_REMEDIES[index]
        assert routed.citation


def test_unmapped_failure_raises_rather_than_inventing_guidance():
    """N-21, §5.5. A sentence B8 composed would be a misquote in the platform's voice."""
    with pytest.raises(LadderStepUnknown):
        LadderFailure(step_index=3, step_name="NotARealStep")
    # E-21's shape: a stored failure whose step B1 has since renamed. The router refuses
    # rather than falling back to the neighbouring row, which is why the table is keyed on
    # the index *and* the name.
    stale = LadderFailure(step_index=3, step_name=LADDER_NAMES[3])
    object.__setattr__(stale, "step_name", "ISLadder_0.70")
    with pytest.raises(RemedyUnmapped):
        route(stale)


def test_step_grades_are_read_from_b1s_step_names():
    """The graded steps' grades come from ``ISLadder_0.75`` and friends, not from literals."""
    assert set(is_ladder_module.STEP_GRADES.values()) == {
        float(grade) for grade in IS_LADDER_GRADES
    }
    assert is_ladder_module.STEP_GRADES == {3: 0.75, 4: 0.85, 5: 1.00}


def test_remedy_router_imports_no_model(monkeypatch):
    """Case 130, §4.1. An LLM here could only be wrong, so it must not be reachable.

    Walks the transitive import graph from the module's AST rather than checking
    `sys.modules`, because an already-imported model chain would make a `sys.modules` check
    pass for the wrong reason.
    """
    forbidden = ("model_chain", "provider_policy", "llm_client", "requests", "httpx")
    seen: set[Path] = set()
    queue = [REPO / "core" / "gates" / "remedy_router.py"]
    offenders: list[str] = []
    while queue:
        path = queue.pop()
        if path in seen or not path.exists():
            continue
        seen.add(path)
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            names: list[str] = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
                if node.level:
                    # A relative import inside `core.gates`; resolve it to a file so the
                    # walk keeps going instead of stopping at the package boundary.
                    parts = (node.module or "").split(".") if node.module else []
                    root = path.parent
                    for _ in range(node.level - 1):
                        root = root.parent
                    candidate = root.joinpath(*parts)
                    for target in (candidate.with_suffix(".py"), candidate / "__init__.py"):
                        if target.exists():
                            queue.append(target)
                    for alias in node.names:
                        for target in (
                            candidate / f"{alias.name}.py",
                            candidate / alias.name / "__init__.py",
                        ):
                            if target.exists():
                                queue.append(target)
                    continue
            for name in names:
                if any(bad in name for bad in forbidden):
                    offenders.append(f"{path.name} imports {name}")
                if name.startswith("core."):
                    candidate = REPO.joinpath(*name.split("."))
                    for target in (candidate.with_suffix(".py"), candidate / "__init__.py"):
                        if target.exists():
                            queue.append(target)
    assert not offenders, offenders


def test_route_report_only_remedies_failures():
    """A remedy on a pass would make a researcher distrust the whole page."""
    report = evaluate_ladder(clean(sharpe=SHARPE_MIN[1] * 0.5), "USA", 1)
    remedies = route_report(report.steps)
    assert [remedy.step_index for remedy in remedies] == [3]
    assert route_report(evaluate_ladder(clean(), "USA", 1).steps) == ()


def test_remedy_with_punctuation_survives_intact():
    """E-20. B1's step 1 text contains a full stop and an OR; nothing reflows it."""
    text = route(LadderFailure(step_index=1, step_name="checkWeight")).text
    assert text.endswith("weight.")
    assert " OR " in text
    assert text == LADDER_REMEDIES[1]


# =============================================================================
# Sub-universe — §32 cases 141-145, E-22, E-23
# =============================================================================

def test_subuniverse_returns_both_formulas_even_when_they_agree():
    """E-23. `AGREE` still shows both, because the agreement is the evidence.

    ``AGREE`` here means form B's ``max(M, …)`` floor was not the binding term, which under
    B1's small ``M``/``N`` happens only at a low base Sharpe — so the fixture uses one.
    """
    metrics = clean(sharpe=0.1, subuniverse_sharpe=0.2)
    result = compute_subuniverse(
        "USA", "ILLIQUID_MINVOL1M", 1, metrics=metrics, universe_is_largest=True
    )
    assert result.agreement is SubUniverseAgreement.AGREE
    assert result.form_a_value == pytest.approx(result.form_b_value)
    assert result.form_a_expression and result.form_b_expression
    assert result.verdict is LadderVerdict.PASS


def test_subuniverse_conflict_is_the_normal_case_at_a_realistic_sharpe():
    """B1's `SUBUNIVERSE_CONFLICT` made concrete rather than hidden.

    Form B takes a ``min`` against a floor of ``0.065``–``0.15``, so at any Sharpe worth
    submitting the two documented forms are far apart. That is the platform's documentation
    disagreeing with itself, and the row says so instead of averaging it away.
    """
    result = compute_subuniverse(
        "USA", "ILLIQUID_MINVOL1M", 1, metrics=clean(), universe_is_largest=True
    )
    assert result.agreement is SubUniverseAgreement.CONFLICT
    assert result.form_b_value < result.form_a_value
    # Clearing the stricter form clears both, so the conclusion is not in dispute.
    assert result.verdict is LadderVerdict.PASS


def test_subuniverse_conflict_is_not_evaluated_not_a_choice():
    """Case 143. Picking the passing formula would resolve a platform ambiguity in B8."""
    ratio = SUBUNIVERSE_FIXED_RATIOS["USA_ILLIQUID_MINVOL1M"]
    metrics = clean(sharpe=4.0)
    probe = compute_subuniverse(
        "USA", "ILLIQUID_MINVOL1M", 1, metrics=metrics, universe_is_largest=True
    )
    # Sit the observation between the two thresholds: form B passes, form A does not.
    between = (probe.form_b_value + probe.form_a_value) / 2.0
    assert probe.form_b_value < between < probe.form_a_value
    conflicted = compute_subuniverse(
        "USA", "ILLIQUID_MINVOL1M", 1,
        metrics=clean(sharpe=4.0, subuniverse_sharpe=between),
        universe_is_largest=True,
    )
    assert conflicted.agreement is SubUniverseAgreement.CONFLICT
    assert is_not_evaluated(conflicted.verdict)
    assert conflicted.form_a_value is not None and conflicted.form_b_value is not None
    assert ratio == conflicted.fixed_ratio


def test_subuniverse_without_a_known_ratio_is_unknown_and_names_the_gap():
    """E-22. No fallback ratio: a plausible threshold with no basis is a fabrication."""
    result = compute_subuniverse("USA", "TOP3000", 1, metrics=clean())
    assert result.agreement is SubUniverseAgreement.UNKNOWN
    assert result.missing_inputs
    assert any("size ratio" in gap for gap in result.missing_inputs)
    assert is_not_evaluated(result.verdict)


def test_subuniverse_carries_b1s_documented_conflict_flag():
    """B1 records that the platform documents this rule twice; B8 does not hide that."""
    result = compute_subuniverse("ASI", "MINVOL1M", 1, metrics=clean(), universe_is_largest=True)
    assert result.documented_conflict is True
    assert result.ratio_source and "SUBUNIVERSE_FIXED_RATIOS" in result.ratio_source


def test_subuniverse_uses_the_delay_keyed_constants():
    """B1's ``M``/``N`` differ by delay, so a delay-0 threshold must differ from delay-1."""
    assert set(subuniverse_module.FORM_B_CONSTANTS) == {0, 1}
    zero = compute_subuniverse(
        "ASI", "MINVOL1M", 0, metrics=clean(sharpe=1.0), universe_is_largest=True
    )
    one = compute_subuniverse(
        "ASI", "MINVOL1M", 1, metrics=clean(sharpe=1.0), universe_is_largest=True
    )
    assert zero.form_b_value != one.form_b_value


def test_ladder_step_eight_defers_to_the_subuniverse_module():
    """Case 145. Step 8 has no arithmetic of its own to disagree with."""
    report = evaluate_ladder(clean(), "USA", 1, universe="TOP3000")
    assert is_not_evaluated(report.step(8).verdict)
    supplied = compute_subuniverse(
        "ASI", "MINVOL1M", 1,
        metrics=clean(sharpe=1.0, subuniverse_sharpe=5.0),
        universe_is_largest=True,
    )
    with_result = evaluate_ladder(clean(), "USA", 1, subuniverse=supplied)
    assert with_result.step(8).verdict is supplied.verdict


# =============================================================================
# Robustness — §32 case 146
# =============================================================================

def test_absent_superuniverse_result_is_not_a_pass():
    """Case 146, §3.1. SuperUniv is optional, so absent is the *normal* case."""
    report = evaluate_robustness(clean(superuniverse_sharpe=None))
    assert is_not_evaluated(report.superuniverse.verdict)
    assert report.superuniverse.verdict is not LadderVerdict.PASS
    assert report.superuniverse.rule and report.superuniverse.citation


def test_superuniverse_rule_is_b1s_seventy_percent():
    metrics = clean(sharpe=2.0)
    assert evaluate_robustness(
        clean(sharpe=2.0, superuniverse_sharpe=1.41)
    ).superuniverse.verdict is LadderVerdict.PASS
    assert evaluate_robustness(
        clean(sharpe=2.0, superuniverse_sharpe=1.39)
    ).superuniverse.verdict is LadderVerdict.FAIL
    assert metrics.sharpe == 2.0


def test_rank_sharpe_floor_applies_at_low_sharpe():
    """B1's ``max(0.5*sharpe, 0.15)``: without the floor, noise would clear the test."""
    low = evaluate_robustness(clean(sharpe=0.05, rank_sharpe_2y=0.03))
    assert low.rank_sharpe.verdict is LadderVerdict.FAIL
    assert low.rank_sharpe.required == pytest.approx(0.15)


def test_rank_sharpe_requires_a_positive_sharpe():
    result = evaluate_robustness(clean(sharpe=-1.0, rank_sharpe_2y=5.0))
    assert result.rank_sharpe.verdict is LadderVerdict.FAIL


def test_robustness_always_returns_both_checks():
    """A shorter list of "the ones we could run" reads as "everything passed"."""
    assert len(evaluate_robustness(Metrics()).checks) == 2


# =============================================================================
# Gate chain shape — §32 cases 115-124 (the parts the chain's types already carry)
# =============================================================================

def test_gate_chain_keeps_all_five_gates_in_order():
    """Case 115. Five entries even when G0 failed; an absence is not a record."""
    evaluations = tuple(
        GateEval(gate=gate, candidate_id="c1", verdict=GateVerdict.PASS) for gate in GATE_ORDER
    )
    chain = GateChainResult(candidate_id="c1", evaluations=evaluations)
    assert [item.gate for item in chain.evaluations] == list(GATE_ORDER)
    assert chain[GateName.G2].verdict is GateVerdict.PASS
    assert chain.passed is True
    with pytest.raises(ValueError):
        GateChainResult(candidate_id="c1", evaluations=evaluations[:3])
    with pytest.raises(ValueError):
        GateChainResult(candidate_id="c1", evaluations=tuple(reversed(evaluations)))


def test_a_not_evaluated_gate_makes_the_chain_not_passed():
    """The most dangerous single wrong line in B8 would make this test pass anyway."""
    evaluations = tuple(
        GateEval(
            gate=gate,
            candidate_id="c1",
            verdict=insufficient_trials(1, 2) if gate is GateName.G2 else GateVerdict.PASS,
        )
        for gate in GATE_ORDER
    )
    chain = GateChainResult(candidate_id="c1", evaluations=evaluations)
    assert chain.passed is False
    assert chain.not_evaluated == (GateName.G2,)
    assert chain[GateName.G2].prerequisite


def test_chain_passed_does_not_call_bool_on_a_verdict():
    """`all()` over verdicts would raise on the third state; `passed` must answer instead."""
    evaluations = tuple(
        GateEval(gate=gate, candidate_id="c1", verdict=NOT_EVALUATED) for gate in GATE_ORDER
    )
    chain = GateChainResult(candidate_id="c1", evaluations=evaluations)
    assert chain.passed is False
    assert len(chain.not_evaluated) == 5


def test_evidence_reports_missing_record_sets_without_defaulting():
    """Case 122's precondition: a missing record set is visible, not inferred."""
    evidence = Evidence(candidate_id="c1", packet_hash="sha256:x", available_record_sets=("IS",))
    assert evidence.has_record_set("IS") is True
    assert evidence.has_record_set("OS") is False
    assert evidence.metrics == Metrics()


def test_gate_eval_records_the_trial_count_on_every_row():
    """Case 121. A row without it cannot be re-read to check its own entitlement."""
    row = GateEval(gate=GateName.G2, candidate_id="c1", verdict=GateVerdict.PASS, trial_count=12)
    assert row.trial_count == 12
    assert row.blocking is False
    assert GateEval(
        gate=GateName.G0, candidate_id="c1", verdict=GateVerdict.FAIL
    ).blocking is True


# =============================================================================
# Purity — §3.2's list, A-6
# =============================================================================

@pytest.mark.parametrize(
    "module",
    [
        "core.gates.not_evaluated",
        "core.gates.contracts",
        "core.gates.is_ladder",
        "core.gates.remedy_router",
        "core.gates.subuniverse",
        "core.gates.robustness",
        "core.judges.severity",
        "core.security.redaction",
    ],
)
def test_pure_modules_import_with_the_network_poisoned(module):
    """§3.2's purity list, enforced by import rather than by inspection.

    Runs in a subprocess with `requests`, `httpx` and the model chain poisoned in
    `sys.modules`, so an import that reaches for one of them fails here instead of failing
    the first time an operator runs offline.
    """
    import subprocess
    import sys

    script = (
        "import sys\n"
        "class Poison:\n"
        "    def __getattr__(self, name):\n"
        "        raise AssertionError('a pure module reached for ' + name)\n"
        "for bad in ('requests', 'httpx', 'urllib3', 'aiohttp', 'openai', 'anthropic'):\n"
        "    sys.modules[bad] = Poison()\n"
        f"import {module}\n"
        "print('ok')\n"
    )
    completed = subprocess.run(
        [sys.executable, "-c", script], cwd=REPO, capture_output=True, text=True
    )
    assert completed.returncode == 0, completed.stderr
    assert "ok" in completed.stdout


def test_no_sha256_call_site_in_the_gates_package():
    """§40 check 3, held tighter: B8 adds zero hash implementations, not one."""
    offenders = []
    for path in sorted((REPO / "core" / "gates").rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        if "sha256(" in text:
            offenders.append(path.name)
    assert not offenders, offenders


def test_no_submit_anywhere_in_the_gates_package():
    """§9's closing line: absent, not disabled. The cheapest way to keep it true."""
    for path in sorted((REPO / "core" / "gates").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                assert "submit" not in node.name.lower(), f"{path.name}:{node.name}"
