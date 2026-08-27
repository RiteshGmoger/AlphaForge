from pathlib import Path

from generation_two.core.worldquant.sdk_probe import brainlabs_available
from generation_two.core.worldquant.thresholds import (
    WEIGHT_LIMIT_IS_SUBMISSION,
    WEIGHT_LIMIT_OS_MANDATORY,
)
from generation_two.gui.alphaforge_ui.fixtures import FixtureReadModelProvider


def test_weight_thresholds_are_distinct_and_visible_in_submission_fixture():
    assert WEIGHT_LIMIT_IS_SUBMISSION == 0.10
    assert WEIGHT_LIMIT_OS_MANDATORY == 0.08
    limits = FixtureReadModelProvider().submission_board().weight_limits
    assert limits["warning_at"] == WEIGHT_LIMIT_OS_MANDATORY
    assert limits["is_submission"]["limit"] == WEIGHT_LIMIT_IS_SUBMISSION
    assert limits["os_mandatory_usa"]["limit"] == WEIGHT_LIMIT_OS_MANDATORY


def test_subuniverse_conflict_preserves_both_official_forms():
    formulas = FixtureReadModelProvider().submission_board().subuniverse_formulas
    assert "0.75 * sqrt" in formulas["form_a"]
    assert "Threshold1=max" in formulas["form_b"]
    assert formulas["warning"].startswith("CONFLICT")


def test_brainlabs_sdk_probe_is_safe_and_false_in_local_environment():
    assert brainlabs_available() is False


def test_deferred_gap_markers_name_the_owning_backend_part():
    """A gap that is still deferred must name the part that will close it."""
    root = Path(__file__).parents[1]
    expected = {
        "core/simulation_counter.py": "B1 REPLACES THIS",
        "core/credential_manager.py": "B1 adds AUTH_INTERACTION_REQUIRED",
        "core/template_generator.py": "B6 owns seed threading",
    }
    for relative_path, marker in expected.items():
        assert marker in (root / relative_path).read_text(encoding="utf-8")


def test_b3_seams_are_delivered_and_no_longer_marked_deferred():
    """B3 landed, so its deferral markers must be gone and the wiring real.

    This is the other half of the marker discipline: a marker is a promise, and the
    part that keeps it has to delete it. Asserting the absence keeps a future edit
    from quietly reintroducing the deferred path.
    """
    root = Path(__file__).parents[1]
    mining_engine = (
        root / "gui/components/workflow_steps/step6_mining_modules/mining_engine.py"
    ).read_text(encoding="utf-8")
    slot_manager = (root / "core/slot_manager.py").read_text(encoding="utf-8")

    assert "B3 replaces this path" not in mining_engine
    assert "B3 moves slot state" not in slot_manager
    assert "B3 DELIVERED" in slot_manager

    # The live quota-burn bug: increment-then-check has no callers left anywhere.
    sources = [
        path for path in root.rglob("*.py")
        if "__pycache__" not in path.parts and "test" not in path.name
    ]
    callers = [
        path.relative_to(root).as_posix()
        for path in sources
        if "increment_count()" in path.read_text(encoding="utf-8", errors="ignore")
        and path.name != "simulation_counter.py"
    ]
    assert callers == [], f"increment_count() must have no callers, found {callers}"
