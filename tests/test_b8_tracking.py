"""B8 S7b: post-submission tracking — six observed states, pre-checks, and a prior or nothing.

§32's cases 193–197 live here. Every one of them is a test about an *absence* being preserved,
which is why the assertions are shaped the way they are:

1. **All six states are reachable** (case 193). Walked as one alpha through §8.4's whole path
   into the `ACTIVE ↔ DECOMMISSIONED ↔ REINSTATED` cycle, against the real store, because a
   reachability claim proved over a mapping literal would still hold after the schema's `CHECK`
   stopped agreeing with it.
2. **Transitions are appended, never updated** (case 194). Raw SQL, for the reason
   `test_b8_store.py` gives: the claim is about `trg_post_submission_append_only`, and a test that
   could only reach the guard through a method offering no `UPDATE` would still pass after the
   trigger was dropped.
3. **An unread status is `UNKNOWN`, not `ACTIVE`** (case 195, E-38). Asserted three ways — the
   store's answer, the timeline's, and `staleness_note` returning *text* — because the fabrication
   §3.1 forbids has three plausible entry points and only one of them is a return value.
4. **A double decommission/reinstate is four rows** (case 196, E-37). Counted, in order, with the
   repeats intact; a timeline that collapsed them would report one bad month instead of two.
5. **OS decay needs the empirical prior** (case 197). Absent prior → `comparable=False` and
   `worse_than_prior is None`, never `False`, so a caller cannot read the absence as good news.

The battery tests are all pre-check tests. §3.1's must-not row for `os_battery.py` is "claim an OS
test *result*; it pre-checks, the platform decides", so what is asserted here is naming as much as
arithmetic: no `passed` on the report, no `result` on a pre-check, two of the six mandatory tests
permanently `NotEvaluated`, and `refuse_an_os_result` raising from every call site.
"""

from __future__ import annotations

import ast
import inspect
import pathlib
import sqlite3

import pytest

from core.b8_errors import B8Error
from core.b8_store import (
    LIFECYCLE_STATES,
    LIFECYCLE_TRANSITIONS,
    POST_SUBMISSION_STATES,
    UNKNOWN_LIFECYCLE,
    B8Store,
)
from core.gates.contracts import LadderVerdict
from core.gates.not_evaluated import is_not_evaluated
from core.governance.calibration_seed import (
    CalibrationPrior,
    Distribution,
    RealAlphaRecord,
    seed_calibration,
)
from core.tracking import (
    DECAY_CITATION,
    DECOMMISSION_CAUSES,
    LIFECYCLE_CITATION,
    MANDATORY_OS_TESTS,
    OPTIONAL_OS_TESTS,
    OS_BATTERY_CITATION,
    OS_MEMORY_LIMIT_GB,
    UNOBSERVABLE_OS_TESTS,
    DecayComparison,
    DecayPriorMissing,
    EvidenceKind,
    LifecycleState,
    OSBatteryReport,
    OSPreCheck,
    OSResultNotLocal,
    Timeline,
    TrackingError,
    Transition,
    TransitionIllegal,
    TransitionUnobserved,
    build_battery,
    build_timeline,
    compare,
    concentration_argument,
    decommission_note,
    is_legal,
    legal_transitions,
    observe,
    observed_ratio,
    percentile_of,
    precheck_correlation,
    precheck_is_sharpe,
    precheck_memory,
    precheck_unobservable,
    precheck_weight,
    prior_note,
    refuse_an_os_result,
    remaining_path,
    require_comparison,
    staleness_note,
    state_of,
)
from core.tracking import tracking_ledger as ledger
from core.worldquant.capability_profile import (
    PROD_CORR_MAX,
    SHARPE_MIN,
    WEIGHT_LIMIT_OS_MANDATORY,
)

REPO = pathlib.Path(__file__).resolve().parents[1]
TRACKING_DIR = REPO / "core" / "tracking"

#: The modules that must stay pure: no clock, no store, no HTTP client. `tracking_ledger` is
#: excluded on purpose — it is the seam, and the whole reason it is a separate file.
PURE_MODULES = (
    "contracts.py",
    "decay.py",
    "errors.py",
    "os_battery.py",
    "post_submission.py",
)

HTTP_MODULES = ("requests", "httpx", "aiohttp", "urllib3", "urllib.request", "http.client")

#: §8.4's whole path, once through the cycle. The first edge starts from `UNKNOWN` because that
#: is where every alpha begins from this system's point of view.
FULL_PATH = (
    "SUBMITTED",
    "OS_TESTING",
    "PRODUCTION",
    "ACTIVE",
    "DECOMMISSIONED",
    "REINSTATED",
)


def _sources(names: tuple[str, ...] = PURE_MODULES) -> list[tuple[str, str]]:
    return [(name, (TRACKING_DIR / name).read_text(encoding="utf-8")) for name in names]


def _all_sources() -> list[tuple[str, str]]:
    return [
        (path.name, path.read_text(encoding="utf-8"))
        for path in sorted(TRACKING_DIR.glob("*.py"))
    ]


def _export_order(name: str) -> tuple[int, str]:
    """B8's house `__all__` order: constants, then types, then functions."""
    if name.isupper():
        return (0, name)
    return (1 if name[:1].isupper() else 2, name)


def _identifiers(source: str) -> set[str]:
    """Every name a module *defines or touches*, prose excluded.

    An AST scan rather than a text scan, so a docstring may discuss the thing the module refuses
    to do while the assertion still catches an identifier that does it.
    """
    tree = ast.parse(source)
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            found.add(node.name)
        elif isinstance(node, ast.Name):
            found.add(node.id)
        elif isinstance(node, ast.Attribute):
            found.add(node.attr)
        elif isinstance(node, ast.arg):
            found.add(node.arg)
    return found


def prior(ratios: tuple[float, ...] = (0.4, 0.5, 0.6, 0.7, 0.8)) -> CalibrationPrior:
    """B5's prior over a handful of records, built through B5's own `seed_calibration`.

    Five ratios rather than the real 57, and built by the real function rather than hand-filled,
    so the median under test is the one `calibration_seed` computes and not one this file chose.
    """
    records = [
        RealAlphaRecord(f"real-alpha-{index:03d}", "", (), ratio, "sha", "5.md")
        for index, ratio in enumerate(ratios, 1)
    ]
    return seed_calibration(records, source="docs/internal_details_of_worldquant/5.md")


def prior_without_median() -> CalibrationPrior:
    """A prior that exists and has no OS/IS median — `5.md`'s actual case.

    `calibration_seed` records that the export's `OS/IS Ratio` column is a header with no numbers,
    so this is not a hypothetical: 57 records parse and the median is `None`.
    """
    return CalibrationPrior(
        source="docs/internal_details_of_worldquant/5.md",
        record_count=57,
        ratio_distribution=Distribution((), 0, None, None, None, None),
        os_is_ratio_median=None,
        limitations=("Read-only empirical seed; it is not a calibrated production probability.",),
    )


@pytest.fixture()
def store() -> B8Store:
    return B8Store()


def walk(store: B8Store, alpha_id: str, states: tuple[str, ...], *, day: int = 1) -> list:
    """Observe ``states`` in order, one per day, and return the receipts.

    Each observation gets its own `observed_at`, because §22's uniqueness is over
    `(alpha_id, from_state, to_state, observed_at)` and a repeated edge at a repeated timestamp is
    a replay by definition — which is a different fact from the one E-37 is about.
    """
    receipts = []
    for offset, state in enumerate(states):
        receipts.append(
            ledger.observe_and_record(
                store,
                alpha_id,
                state,
                observed_at=f"2026-08-{day + offset:02d}T00:00:00Z",
                evidence_kind=EvidenceKind.PLATFORM_RECORD,
                evidence_ref=f"alpha-record-{day + offset}",
            )
        )
    return receipts


# --- §32 case 193 ------------------------------------------------------------------------------


def test_all_six_states_reachable(store: B8Store) -> None:
    """Case 193. §8.4's six states, walked end to end against the real schema.

    Against the store rather than over `LIFECYCLE_TRANSITIONS` alone, because
    `tr_post_submission`'s `CHECK`s are generated from that mapping and the interesting failure is
    the one where the two stop agreeing. Six observations, six appended rows, every state visited.
    """
    receipts = walk(store, "alpha-193", FULL_PATH)

    assert [receipt.edge for receipt in receipts] == [
        "UNKNOWN->SUBMITTED",
        "SUBMITTED->OS_TESTING",
        "OS_TESTING->PRODUCTION",
        "PRODUCTION->ACTIVE",
        "ACTIVE->DECOMMISSIONED",
        "DECOMMISSIONED->REINSTATED",
    ]
    assert all(receipt.written for receipt in receipts)
    visited = tuple(receipt.state.value for receipt in receipts)
    assert visited == tuple(POST_SUBMISSION_STATES)
    assert set(visited) == set(LIFECYCLE_STATES) - {UNKNOWN_LIFECYCLE}
    assert ledger.state_now(store, "alpha-193") is LifecycleState.REINSTATED


def test_the_cycle_closes_back_to_active(store: B8Store) -> None:
    """§8.4's loop: `REINSTATED → ACTIVE` is an edge, so the path does not dead-end."""
    walk(store, "alpha-cycle", FULL_PATH)
    receipt = ledger.observe_and_record(
        store,
        "alpha-cycle",
        LifecycleState.ACTIVE,
        observed_at="2026-08-07T00:00:00Z",
        evidence_kind=EvidenceKind.PLATFORM_NOTICE,
    )

    assert receipt.edge == "REINSTATED->ACTIVE"
    assert receipt.written
    assert is_legal(LifecycleState.REINSTATED, LifecycleState.ACTIVE)


def test_the_first_observation_can_find_an_alpha_anywhere() -> None:
    """B8 may start watching an alpha that has been live a month, so `UNKNOWN` reaches all six.

    A first observation of `ACTIVE` is not a claim that `SUBMITTED` and `OS_TESTING` never
    happened; it is a claim that this system did not see them.
    """
    reachable = tuple(state.value for state in legal_transitions(LifecycleState.UNKNOWN))

    assert reachable == tuple(POST_SUBMISSION_STATES)
    first = observe(
        "alpha-late",
        LifecycleState.ACTIVE,
        observed_at="2026-08-01T00:00:00Z",
        evidence_kind=EvidenceKind.HUMAN_READ,
    )
    assert first.first_observation
    assert first.edge == "UNKNOWN->ACTIVE"


def test_a_skipped_observation_is_refused_rather_than_filled_in() -> None:
    """An alpha last seen `SUBMITTED` and now read `ACTIVE` has two missing observations.

    Refused, with the edges `SUBMITTED` does have named — because inventing the intermediate rows
    would be inventing the timeline this table exists to preserve.
    """
    with pytest.raises(TransitionIllegal) as raised:
        observe(
            "alpha-skip",
            LifecycleState.ACTIVE,
            observed_at="2026-08-01T00:00:00Z",
            evidence_kind=EvidenceKind.PLATFORM_RECORD,
            current=LifecycleState.SUBMITTED,
        )

    assert raised.value.details["edge"] == "SUBMITTED->ACTIVE"
    assert raised.value.details["allowed"] == "OS_TESTING"
    assert "OS_TESTING" in str(raised.value)


def test_nothing_transitions_to_unknown() -> None:
    """Forgetting a state once observed is not an observation of a new one (§0.2, §8.4)."""
    with pytest.raises(TransitionIllegal) as raised:
        observe(
            "alpha-forget",
            LifecycleState.UNKNOWN,
            observed_at="2026-08-01T00:00:00Z",
            evidence_kind=EvidenceKind.PLATFORM_RECORD,
            current=LifecycleState.ACTIVE,
        )

    assert "UNKNOWN" in raised.value.details["edge"]
    assert not is_legal(LifecycleState.ACTIVE, LifecycleState.UNKNOWN)
    for state in LifecycleState:
        assert LifecycleState.UNKNOWN not in legal_transitions(state)


def test_re_reading_the_same_state_is_not_a_transition(store: B8Store) -> None:
    """A confirmation is not an edge, and `tr_post_submission` refuses the self-row too."""
    walk(store, "alpha-same", ("SUBMITTED",))

    with pytest.raises(TransitionIllegal) as raised:
        ledger.observe_and_record(
            store,
            "alpha-same",
            LifecycleState.SUBMITTED,
            observed_at="2026-08-02T00:00:00Z",
            evidence_kind=EvidenceKind.PLATFORM_RECORD,
        )

    assert raised.value.details["edge"] == "SUBMITTED->SUBMITTED"
    assert len(ledger.transitions_for(store, "alpha-same")) == 1


def test_the_states_are_b1s_and_the_edges_are_the_stores() -> None:
    """U-16: nothing here retypes a platform fact, so a drift cannot survive an import."""
    assert tuple(state.value for state in LifecycleState) == tuple(LIFECYCLE_STATES)
    assert tuple(state.value for state in LifecycleState)[1:] == tuple(POST_SUBMISSION_STATES)
    for state in LifecycleState:
        expected = tuple(LIFECYCLE_TRANSITIONS.get(state.value, ()))
        assert tuple(target.value for target in legal_transitions(state)) == expected


def test_the_remaining_path_stops_rather_than_predicting() -> None:
    """`remaining_path` walks forward and stops at the cycle, because a loop is not a forecast."""
    assert [state.value for state in remaining_path(LifecycleState.SUBMITTED)] == [
        "OS_TESTING",
        "PRODUCTION",
        "ACTIVE",
        "DECOMMISSIONED",
        "REINSTATED",
    ]
    tail = [state.value for state in remaining_path(LifecycleState.ACTIVE)]
    assert tail == ["DECOMMISSIONED", "REINSTATED", "ACTIVE"]
    assert tail.count("ACTIVE") == 1, "a path that looped would be a prediction, not a path"


# --- §32 case 194 ------------------------------------------------------------------------------


def test_transitions_are_appended_never_updated(store: B8Store) -> None:
    """Case 194. `trg_post_submission_append_only` refuses an `UPDATE`, proved through raw SQL.

    Through raw SQL for `test_b8_store.py`'s stated reason: no method here offers an `UPDATE`, so
    a test that went through the API would still pass on the day the trigger was dropped. §8.4:
    "Every transition is an appended row, never an in-place state update."
    """
    walk(store, "alpha-194", FULL_PATH[:4])
    before = ledger.transitions_for(store, "alpha-194")

    with pytest.raises(sqlite3.IntegrityError) as updated:
        with store._writing() as connection:
            connection.execute(
                "UPDATE tr_post_submission SET to_state = 'DECOMMISSIONED' "
                "WHERE alpha_id = 'alpha-194'"
            )
    assert "IMMUTABLE:" in str(updated.value)

    with pytest.raises(sqlite3.IntegrityError) as deleted:
        with store._writing() as connection:
            connection.execute("DELETE FROM tr_post_submission WHERE alpha_id = 'alpha-194'")
    assert "IMMUTABLE:" in str(deleted.value)

    assert ledger.transitions_for(store, "alpha-194") == before


def test_a_state_change_is_a_new_row_not_a_changed_one(store: B8Store) -> None:
    """The application half of the same rule: every observation adds a row and edits none."""
    walk(store, "alpha-append", FULL_PATH)
    rows = ledger.transitions_for(store, "alpha-append")

    assert len(rows) == 6
    assert [row["to_state"] for row in rows] == list(FULL_PATH)
    assert not hasattr(store, "set_lifecycle_state")
    assert not hasattr(store, "update_transition")
    for name in ("set_state", "refresh", "update_state", "mark_active"):
        assert not hasattr(ledger, name), f"{name} would be the in-place update §8.4 refuses"


def test_the_writers_clock_and_the_platforms_clock_are_both_kept(store: B8Store) -> None:
    """A state observed at 09:00 and recorded at 12:00 is visible as exactly that.

    Both timestamps in the row is what makes a late-*recorded* observation distinguishable from a
    late-*happening* one, which is the difference between a slow watcher and a slow platform.
    """
    ledger.observe_and_record(
        store,
        "alpha-clocks",
        LifecycleState.SUBMITTED,
        observed_at="2026-08-01T09:00:00Z",
        evidence_kind=EvidenceKind.HUMAN_READ,
        recorded_at="2026-08-01T12:00:00Z",
    )
    row = ledger.transitions_for(store, "alpha-clocks")[0]

    assert row["observed_at"] == "2026-08-01T09:00:00Z"
    assert row["recorded_at"] == "2026-08-01T12:00:00Z"


def test_a_replayed_observation_collapses_and_says_so(store: B8Store) -> None:
    """§22's `UNIQUE(alpha_id, from_state, to_state, observed_at)`: a retry is not a new fact."""
    first = walk(store, "alpha-replay", ("SUBMITTED",))[0]
    second = ledger.record_observation(store, first.transition)

    assert first.written and not first.replayed
    assert second.replayed and not second.written
    assert second.transition == first.transition
    assert len(ledger.transitions_for(store, "alpha-replay")) == 1


def test_the_from_state_comes_from_the_store_not_the_caller(store: B8Store) -> None:
    """`observe_and_record` asks what was last observed; a caller cannot supply its own guess."""
    walk(store, "alpha-fromstate", ("SUBMITTED", "OS_TESTING"))
    signature = inspect.signature(ledger.observe_and_record)

    assert "from_state" not in signature.parameters
    assert "current" not in signature.parameters
    receipt = ledger.observe_and_record(
        store,
        "alpha-fromstate",
        LifecycleState.PRODUCTION,
        observed_at="2026-08-03T00:00:00Z",
        evidence_kind=EvidenceKind.PLATFORM_RECORD,
    )
    assert receipt.edge == "OS_TESTING->PRODUCTION"


def test_an_unparseable_stored_row_is_a_named_gap_not_a_rendered_edge() -> None:
    """A row written before a transition-table change reads as a gap, with the reason kept.

    `build_timeline` re-validates on the way through, so the board says "row 0 could not be read"
    rather than rendering an edge §8.4 does not have.
    """
    timeline = build_timeline(
        "alpha-gap",
        [
            {
                "alpha_id": "alpha-gap",
                "from_state": "SUBMITTED",
                "to_state": "ACTIVE",
                "observed_at": "2026-08-01T00:00:00Z",
                "evidence_kind": "PLATFORM_RECORD",
                "transition_id": 7,
            }
        ],
    )

    assert timeline.transitions == ()
    assert timeline.state is LifecycleState.UNKNOWN
    assert any("could not be read" in reason for reason in timeline.reasons)
    assert any("row 0" in reason for reason in timeline.reasons)


# --- §32 case 195 ------------------------------------------------------------------------------


def test_unread_status_is_unknown_not_active(store: B8Store) -> None:
    """Case 195, E-38. An alpha nobody has read is `UNKNOWN`, and time passing is not a read.

    Three ways, because the fabrication has three plausible entry points: the store's answer, the
    timeline's, and the one function in the package that mentions elapsed time at all.
    """
    assert ledger.state_now(store, "never-looked") is LifecycleState.UNKNOWN
    assert ledger.ever_observed(store, "never-looked") is False

    timeline = ledger.timeline_for(store, "never-looked")
    assert timeline.state is LifecycleState.UNKNOWN
    assert timeline.observed is False
    assert timeline.transitions == ()
    assert any("UNKNOWN" in reason for reason in timeline.reasons)

    note = staleness_note("never-looked")
    assert isinstance(note, str)
    assert "UNKNOWN" in note
    assert "ACTIVE" not in note.replace("low-confidence ACTIVE", "")


def test_a_stale_state_is_still_the_last_state_observed(store: B8Store) -> None:
    """Eight months of silence does not move an `ACTIVE` alpha anywhere (E-38)."""
    walk(store, "alpha-stale", FULL_PATH[:4], day=1)

    assert ledger.state_now(store, "alpha-stale") is LifecycleState.ACTIVE
    note = staleness_note(
        "alpha-stale", last_observed_at="2026-01-04T00:00:00Z", as_of="2026-08-30T00:00:00Z"
    )
    assert isinstance(note, str)
    assert "2026-01-04T00:00:00Z" in note and "2026-08-30T00:00:00Z" in note
    assert "time passing is not an observation" in note
    assert "read the platform" in note


def test_no_function_here_turns_a_duration_into_a_state() -> None:
    """The structural version of E-38: there is nothing to call.

    `staleness_note` returns a `str` by annotation, and no name in the package suggests a state
    derived from elapsed time. A single such function would make the fabrication §3.1 forbids
    `post_submission.py` into a one-word argument.
    """
    assert inspect.signature(staleness_note).return_annotation == "str"
    forbidden = {
        "assume_active",
        "assume_state",
        "presume_active",
        "infer_state",
        "state_after",
        "state_from_elapsed",
        "decay_state",
        "expire_state",
        "set_state",
    }
    for name, source in _all_sources():
        clashing = forbidden & _identifiers(source)
        assert not clashing, f"{name} defines or calls {sorted(clashing)}"


def test_evidence_kind_has_no_member_for_time_passing() -> None:
    """§8.4's sentence, enforced on the vocabulary: there is no `ELAPSED_TIME`.

    The three members are all readings of something the platform said. A fourth for inference
    would write rows indistinguishable from real observations forever afterwards.
    """
    members = {member.name for member in EvidenceKind}

    assert members == {"PLATFORM_RECORD", "PLATFORM_NOTICE", "HUMAN_READ"}
    for absent in ("ELAPSED_TIME", "INFERRED", "ASSUMED", "PRESUMED", "TIMEOUT", "DEFAULT"):
        assert absent not in members
        assert not hasattr(EvidenceKind, absent)


def test_a_transition_naming_no_evidence_is_refused() -> None:
    """`evidence_kind` is what makes the row a record rather than an assumption (§8.4)."""
    with pytest.raises(TransitionUnobserved) as raised:
        observe(
            "alpha-noev",
            LifecycleState.SUBMITTED,
            observed_at="2026-08-01T00:00:00Z",
            evidence_kind="   ",
        )

    assert raised.value.details["missing"] == "evidence_kind"
    assert "time passing is not an observation" in str(raised.value)

    with pytest.raises(TransitionUnobserved) as undated:
        observe(
            "alpha-noev",
            LifecycleState.SUBMITTED,
            observed_at="  ",
            evidence_kind=EvidenceKind.PLATFORM_RECORD,
        )
    assert undated.value.details["missing"] == "observed_at"


def test_the_store_refuses_a_row_with_no_evidence_kind(store: B8Store) -> None:
    """§7.2's duplicated check: the schema holds the same refusal the value type does.

    Through raw SQL, because `Transition` will not build the offending value — which is the point.
    The application half is the one a refactor deletes; this is the half that survives it.
    """
    with pytest.raises(sqlite3.IntegrityError):
        with store._writing() as connection:
            connection.execute(
                "INSERT INTO tr_post_submission "
                "(alpha_id, from_state, to_state, observed_at, evidence_kind, recorded_at) "
                "VALUES ('alpha-raw', 'UNKNOWN', 'ACTIVE', '2026-08-01T00:00:00Z', '  ', "
                "'2026-08-01T00:00:00Z')"
            )


def test_state_of_reads_the_rows_and_defaults_to_unknown() -> None:
    """An empty history is `UNKNOWN`, not `SUBMITTED`; `state_of` invents no starting point."""
    assert state_of([]) is LifecycleState.UNKNOWN
    assert state_of(()) is LifecycleState.UNKNOWN
    rows = [
        {"from_state": "UNKNOWN", "to_state": "SUBMITTED"},
        {"from_state": "SUBMITTED", "to_state": "OS_TESTING"},
    ]
    assert state_of(rows) is LifecycleState.OS_TESTING


def test_unknown_is_an_answer_and_not_an_error() -> None:
    """F-25: there is no `LifecycleUnknown`, because a raise pushes callers into substituting."""
    for absent in ("LifecycleUnknown", "StateUnknown", "OSTestFailed", "AlphaDecommissioned"):
        assert not hasattr(
            __import__("core.tracking.errors", fromlist=["errors"]), absent
        ), f"{absent} would make a normal lifecycle answer look like a malfunction"
    assert LifecycleState.UNKNOWN.observed is False
    assert LifecycleState.ACTIVE.observed is True


# --- §32 case 196 ------------------------------------------------------------------------------


def test_double_decommission_reinstate_timeline_preserved(store: B8Store) -> None:
    """Case 196, E-37. Decommissioned, reinstated, decommissioned, reinstated — **four rows**.

    Counted rather than described, and read back out of the store rather than off the values that
    went in, because the failure this guards against is a de-duplication somewhere in between: a
    timeline that collapsed the pair would report one bad month instead of two, and §12's argument
    against dataset concentration rests on "this happened twice".
    """
    walk(store, "alpha-196", FULL_PATH[:4])
    walk(
        store,
        "alpha-196",
        ("DECOMMISSIONED", "REINSTATED", "ACTIVE", "DECOMMISSIONED", "REINSTATED"),
        day=5,
    )

    timeline = ledger.timeline_for(store, "alpha-196")
    cycle = [
        step for step in timeline.transitions if step.decommission or step.reinstatement
    ]

    assert len(cycle) == 4
    assert [step.edge for step in cycle] == [
        "ACTIVE->DECOMMISSIONED",
        "DECOMMISSIONED->REINSTATED",
        "ACTIVE->DECOMMISSIONED",
        "DECOMMISSIONED->REINSTATED",
    ]
    assert timeline.decommission_count == 2
    assert timeline.reinstatement_count == 2
    assert timeline.state is LifecycleState.REINSTATED
    assert len(timeline.transitions) == 9
    assert any("E-37" in reason for reason in timeline.reasons)


def test_the_second_active_is_not_the_first_one(store: B8Store) -> None:
    """`states_seen` keeps repeats, so five observations read as five (E-37)."""
    walk(store, "alpha-repeat", FULL_PATH)
    walk(store, "alpha-repeat", ("ACTIVE", "DECOMMISSIONED"), day=7)

    timeline = ledger.timeline_for(store, "alpha-repeat")
    seen = [state.value for state in timeline.states_seen]

    assert seen.count("ACTIVE") == 2
    assert seen.count("DECOMMISSIONED") == 2
    assert len(seen) == len(timeline.transitions) == 8
    assert timeline.edges.count("ACTIVE->DECOMMISSIONED") == 2


def test_two_separate_observations_of_one_edge_are_both_kept(store: B8Store) -> None:
    """The same edge at two different `observed_at` values is two facts, not one replay.

    This is exactly the distinction §22's uniqueness draws, and it is the reason E-37 works: the
    second decommissioning is the same edge as the first and is not collapsed onto it.
    """
    walk(store, "alpha-twice", FULL_PATH)
    again = walk(store, "alpha-twice", ("ACTIVE", "DECOMMISSIONED"), day=7)

    assert all(receipt.written for receipt in again)
    rows = ledger.transitions_for(store, "alpha-twice")
    decommissions = [row for row in rows if row["to_state"] == "DECOMMISSIONED"]
    assert len(decommissions) == 2
    assert decommissions[0]["observed_at"] != decommissions[1]["observed_at"]


def test_a_decommission_cause_is_one_of_the_three_or_none() -> None:
    """§12's three causes, and `None` for an unstated one rather than the discretionary one."""
    stated = observe(
        "alpha-cause",
        LifecycleState.DECOMMISSIONED,
        observed_at="2026-08-01T00:00:00Z",
        evidence_kind=EvidenceKind.PLATFORM_NOTICE,
        cause="dataset_removed",
        current=LifecycleState.ACTIVE,
    )
    assert stated.cause == "DATASET_REMOVED"
    assert stated.decommission

    unstated = observe(
        "alpha-cause",
        LifecycleState.DECOMMISSIONED,
        observed_at="2026-08-02T00:00:00Z",
        evidence_kind=EvidenceKind.PLATFORM_NOTICE,
        current=LifecycleState.ACTIVE,
    )
    assert unstated.cause is None

    with pytest.raises(TransitionIllegal) as invented:
        observe(
            "alpha-cause",
            LifecycleState.DECOMMISSIONED,
            observed_at="2026-08-03T00:00:00Z",
            evidence_kind=EvidenceKind.PLATFORM_NOTICE,
            cause="THEY_FELT_LIKE_IT",
            current=LifecycleState.ACTIVE,
        )
    assert invented.value.details["cause"] == "THEY_FELT_LIKE_IT"
    assert invented.value.details["causes"] == ",".join(DECOMMISSION_CAUSES)


def test_a_cause_on_another_edge_is_refused() -> None:
    """A decommissioning cause on a `REINSTATED` edge explains something it does not explain."""
    with pytest.raises(TransitionIllegal) as raised:
        observe(
            "alpha-misplaced",
            LifecycleState.REINSTATED,
            observed_at="2026-08-01T00:00:00Z",
            evidence_kind=EvidenceKind.PLATFORM_NOTICE,
            cause="DATASET_REMOVED",
            current=LifecycleState.DECOMMISSIONED,
        )

    assert raised.value.details["cause"] == "DATASET_REMOVED"
    assert raised.value.details["edge"] == "DECOMMISSIONED->REINSTATED"


def test_a_cause_does_not_round_trip_because_there_is_no_column(store: B8Store) -> None:
    """`tr_post_submission` has no `cause` column, and the timeline says `UNSTATED` rather than lie.

    Recorded as a divergence rather than fixed in passing: adding a column belongs in a schema
    change with its own migration, not in a tracking module. What matters here is that the
    placeholder is visible — a reader of a timeline with two decommissionings and one known cause
    can see which one went unexplained.
    """
    walk(store, "alpha-nocause", FULL_PATH[:4])
    receipt = ledger.observe_and_record(
        store,
        "alpha-nocause",
        LifecycleState.DECOMMISSIONED,
        observed_at="2026-08-05T00:00:00Z",
        evidence_kind=EvidenceKind.PLATFORM_NOTICE,
        cause="DATASET_REMOVED",
    )

    assert receipt.transition.cause == "DATASET_REMOVED"
    assert "cause" not in receipt.transition.fields
    row = ledger.transitions_for(store, "alpha-nocause")[-1]
    assert "cause" not in row
    assert ledger.timeline_for(store, "alpha-nocause").causes == ("UNSTATED",)


def test_the_decommission_note_names_the_cause_or_its_absence() -> None:
    """Four sentences for three causes and one absence, and none of them is the same sentence."""
    notes = [decommission_note(cause) for cause in DECOMMISSION_CAUSES] + [decommission_note()]

    assert len(set(notes)) == 4
    assert "dataset was removed" in notes[0]
    assert "reinstatement is possible" in notes[0]
    assert "decay.compare" in notes[1]
    assert "discretion" in notes[2]
    assert "no cause stated" in notes[3]
    assert "not the discretionary one" in notes[3]


def test_the_concentration_argument_is_absent_when_the_fleet_was_never_counted() -> None:
    """§12's argument over B5/B7's number, or nothing at all — never a number-free alarm."""
    assert concentration_argument(None) is None
    assert concentration_argument({}) is None

    argument = concentration_argument({"dataset-a": 3, "dataset-b": 1})
    assert argument is not None
    assert "75%" in argument
    assert "dataset removed" in argument
    assert "Pyramid Strategist" in argument


# --- §32 case 197 ------------------------------------------------------------------------------


def test_os_decay_needs_the_empirical_prior() -> None:
    """Case 197. Absent prior → **no comparison**, not a fabricated one.

    The shape is what makes the refusal survivable: `comparable` is `False` and
    `worse_than_prior` is `None` rather than `False`, so a caller cannot read the absence as good
    news. §3.1's row for `alpha_quality_monitor.py` names the alternative — "comparing against a
    fabricated prior when the empirical one is absent" — and this is the assertion that it cannot.
    """
    comparison = compare("alpha-197", is_sharpe=2.0, os_sharpe=0.8, prior=None)

    assert isinstance(comparison, DecayComparison)
    assert comparison.comparable is False
    assert comparison.worse_than_prior is None
    assert comparison.percentile is None
    assert comparison.prior_median is None
    assert comparison.prior_source is None
    assert comparison.prior_record_count == 0
    assert comparison.missing_inputs == ("prior_median",)
    assert comparison.observed_ratio == pytest.approx(0.4)
    assert any("§32 case 197" in reason for reason in comparison.reasons)
    assert "B5" in comparison.citation and "calibration_seed" in DECAY_CITATION


def test_a_prior_with_no_median_is_not_a_comparison_either() -> None:
    """`5.md`'s real case: 57 records parse and the OS/IS column carries no numbers.

    The prior *exists*, so `prior_record_count` is 57 and the source is named — and there is still
    no comparison, because `calibration_seed` leaves a missing value missing.
    """
    comparison = compare("alpha-nomedian", is_sharpe=2.0, os_sharpe=1.0, prior=prior_without_median())

    assert comparison.comparable is False
    assert comparison.worse_than_prior is None
    assert comparison.prior_record_count == 57
    assert comparison.prior_source is not None
    assert comparison.missing_inputs == ("prior_median",)
    assert any("no OS/IS median" in reason for reason in comparison.reasons)


def test_require_comparison_refuses_at_the_call_site() -> None:
    """Two shapes for two callers: a board renders `compare`, code that needs the number raises."""
    with pytest.raises(DecayPriorMissing) as raised:
        require_comparison("alpha-need", is_sharpe=2.0, os_sharpe=1.0, prior=None)

    assert raised.value.details["missing"] == "prior_median"
    assert raised.value.details["alpha_id"] == "alpha-need"
    assert "57 real alphas" in str(raised.value)
    assert "rather than a fabricated one" in str(raised.value)


def test_a_present_prior_produces_a_comparison_that_carries_its_own_source() -> None:
    """The number and where it came from travel together, limitations included."""
    comparison = compare("alpha-ok", is_sharpe=2.0, os_sharpe=0.8, prior=prior())

    assert comparison.comparable is True
    assert comparison.observed_ratio == pytest.approx(0.4)
    assert comparison.prior_median == pytest.approx(0.6)
    assert comparison.worse_than_prior is True
    assert comparison.percentile == pytest.approx(0.2)
    assert comparison.prior_record_count == 5
    assert "5.md" in str(comparison.prior_source)
    assert comparison.limitations
    assert any("Read-only empirical seed" in item for item in comparison.limitations)
    assert require_comparison("alpha-ok", is_sharpe=2.0, os_sharpe=0.8, prior=prior()) == comparison


def test_an_alpha_that_held_up_is_not_reported_as_decay() -> None:
    """`worse_than_prior` is a comparison, not a verdict on the alpha."""
    comparison = compare("alpha-held", is_sharpe=2.0, os_sharpe=1.6, prior=prior())

    assert comparison.worse_than_prior is False
    assert comparison.percentile == pytest.approx(1.0)
    assert any("held up at least as well" in reason for reason in comparison.reasons)


def test_a_missing_sharpe_is_not_a_zero() -> None:
    """§5.4's third state again: an absent measurement is not a measurement of zero."""
    for absent, name in ((dict(os_sharpe=0.8), "is_sharpe"), (dict(is_sharpe=2.0), "os_sharpe")):
        comparison = compare("alpha-missing", prior=prior(), **absent)
        assert comparison.comparable is False
        assert comparison.worse_than_prior is None
        assert name in comparison.missing_inputs
        assert any("not a zero" in reason for reason in comparison.reasons)


def test_a_non_positive_is_sharpe_has_no_ratio() -> None:
    """`os/0` and `os/-0.4` are numbers whose sign says nothing about decay."""
    assert observed_ratio(0.0, 1.0) is None
    assert observed_ratio(-0.4, 1.0) is None
    assert observed_ratio(None, 1.0) is None
    assert observed_ratio(1.0, None) is None
    assert observed_ratio(2.0, 1.0) == pytest.approx(0.5)

    comparison = compare("alpha-zero", is_sharpe=0.0, os_sharpe=1.0, prior=prior())
    assert comparison.comparable is False
    assert any("not a denominator" in reason for reason in comparison.reasons)


def test_the_percentile_is_over_the_priors_own_values_or_absent() -> None:
    """A percentile against a median alone would assume a shape nobody measured."""
    assert percentile_of(0.5, ()) is None
    assert percentile_of(0.5, None) is None
    assert percentile_of(None, (0.1, 0.2)) is None
    assert percentile_of(0.6, (0.4, 0.5, 0.6, 0.7, 0.8)) == pytest.approx(0.6)

    hand_built = CalibrationPrior(
        source="hand",
        record_count=1,
        ratio_distribution=Distribution((), 0, None, None, None, None),
        os_is_ratio_median=0.6,
        limitations=(),
    )
    comparison = compare("alpha-nopct", is_sharpe=2.0, os_sharpe=0.8, prior=hand_built)
    assert comparison.comparable is True
    assert comparison.percentile is None
    assert any("no percentile" in reason for reason in comparison.reasons)


def test_the_prior_note_says_how_many_records_and_from_where() -> None:
    """"the median is 0.6" and "the median of 57 alphas from 5.md is 0.6" invite different trust."""
    absent = prior_note(None)
    assert "absent" in absent and "§32 case 197" in absent

    present = prior_note(prior())
    assert "0.6" in present and "5 real alpha" in present and "5.md" in present

    unmedianed = prior_note(prior_without_median())
    assert "no OS/IS median" in unmedianed and "57 record" in unmedianed


def test_the_decay_module_has_no_fallback_median() -> None:
    """The structural half of case 197: there is no number here to fall back to.

    A hard-coded median would produce a figure indistinguishable from a measured one, which is
    precisely what §3.1's row for `alpha_quality_monitor.py` forbids. So `prior` is an argument
    with no default value other than `None`, and no float literal in the module is a ratio.
    """
    source = (TRACKING_DIR / "decay.py").read_text(encoding="utf-8")
    tree = ast.parse(source)

    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for name, default in zip(
                [arg.arg for arg in node.args.kwonlyargs], node.args.kw_defaults
            ):
                if name == "prior":
                    assert isinstance(default, ast.Constant) and default.value is None
    ratios = [
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, float)
    ]
    assert ratios == [], f"a float literal in decay.py would be a fabricated ratio: {ratios}"
    for name in ("DEFAULT_MEDIAN", "ASSUMED_DECAY", "TYPICAL_RATIO", "FALLBACK_PRIOR"):
        assert name not in _identifiers(source)


# --- §4.4's OS pre-checks ----------------------------------------------------------------------


def test_the_battery_is_b1s_six_mandatory_tests_in_b1s_order() -> None:
    """U-16: the test names are read, not retyped, so the battery cannot drift from B1's."""
    report = build_battery("cand-1")

    assert isinstance(report, OSBatteryReport)
    assert tuple(check.test for check in report.checks) == MANDATORY_OS_TESTS
    assert len(report.checks) == 6
    assert all(check.mandatory for check in report.checks)
    assert len(OPTIONAL_OS_TESTS) == 7
    assert not set(MANDATORY_OS_TESTS) & set(OPTIONAL_OS_TESTS)


def test_the_report_has_no_aggregate_verdict() -> None:
    """§3.1: the battery pre-checks, the platform decides. There is nothing to read as a pass."""
    report = build_battery("cand-1", delay=1, sharpe=2.0, correlation=0.1, max_weight=0.01)

    for absent in ("passed", "pass", "submittable", "verdict", "ok", "result", "eligible"):
        assert not hasattr(report, absent), f"OSBatteryReport.{absent} would be a claimed result"
    for check in report.checks:
        assert not hasattr(check, "passed")
        assert not hasattr(check, "failed")
        assert not hasattr(check, "result")
    assert isinstance(report.would_fail, tuple)


def test_two_of_the_six_are_never_pre_checkable() -> None:
    """`Bias` and `Checkpoint` are decided entirely on the platform's side, always."""
    report = build_battery("cand-1", delay=1, sharpe=2.0, correlation=0.1, max_weight=0.01,
                           memory_gb=1.0)

    assert report.not_measurable == UNOBSERVABLE_OS_TESTS
    for name in UNOBSERVABLE_OS_TESTS:
        check = report.check(name)
        assert check is not None
        assert is_not_evaluated(check.verdict)
        assert check.would_fail is False
        assert check.clears is False
        assert check.mandatory
    assert "Bias" in report.not_measurable and "Bias" not in report.clears


def test_an_unobservable_pre_check_names_what_it_would_need() -> None:
    """A `NotEvaluated` with a prerequisite is the honest output and also the useful one."""
    bias = precheck_unobservable("Bias")
    checkpoint = precheck_unobservable("Checkpoint")

    assert "submission history" in bias.verdict.prerequisite
    assert "re-run" in checkpoint.verdict.prerequisite
    assert "no evidence" in bias.note
    assert bias.reason.startswith("Bias was not pre-checked")


def test_refuse_an_os_result_always_raises() -> None:
    """I8 as a callable. No passing branch, so every call site gets the same answer."""
    with pytest.raises(OSResultNotLocal) as raised:
        refuse_an_os_result("Bias", claimed_by="a board that wanted a green tick")

    assert raised.value.details["test"] == "Bias"
    assert "only WorldQuant runs it" in str(raised.value)
    assert raised.value.code == "OS_RESULT_NOT_LOCAL"

    for test in MANDATORY_OS_TESTS:
        with pytest.raises(OSResultNotLocal):
            refuse_an_os_result(test)

    body = ast.parse(inspect.getsource(refuse_an_os_result).lstrip()).body[0]
    assert isinstance(body, ast.FunctionDef)
    assert not [node for node in ast.walk(body) if isinstance(node, ast.Return)]
    assert not [node for node in ast.walk(body) if isinstance(node, (ast.If, ast.Try))]
    assert isinstance(body.body[-1], ast.Raise), "the last statement is the raise, unguarded"


@pytest.mark.parametrize(
    "weight,expected",
    [
        (0.01, LadderVerdict.PASS),
        (WEIGHT_LIMIT_OS_MANDATORY, LadderVerdict.FAIL),
        (0.09, LadderVerdict.FAIL),
    ],
)
def test_the_weight_pre_check_uses_the_lower_of_the_two_limits(weight, expected) -> None:
    """§4.2's mandatory-OS limit, which is the one B0's G1 correction is about (§30.4, U-4)."""
    check = precheck_weight(weight)

    assert check.verdict is expected
    assert check.required == WEIGHT_LIMIT_OS_MANDATORY
    assert check.observed == pytest.approx(float(weight))
    if expected is LadderVerdict.FAIL:
        assert "submission gate uses the higher limit" in check.note


def test_an_unmeasured_weight_is_not_a_pass() -> None:
    """§5.4's third state: absent evidence produces a pre-check that did not run."""
    check = precheck_weight(None)

    assert is_not_evaluated(check.verdict)
    assert check.measurable is False
    assert check.would_fail is False
    assert check.clears is False
    assert check.verdict.prerequisite == "metrics.max_weight"


def test_the_memory_pre_check_carries_u3_as_documentation() -> None:
    """The 6 GB figure and the skip behaviour are both from `9.md` and both unverified here."""
    over = precheck_memory(float(OS_MEMORY_LIMIT_GB) + 1)
    under = precheck_memory(float(OS_MEMORY_LIMIT_GB))

    assert over.verdict is LadderVerdict.FAIL
    assert over.would_fail
    assert "documentation" in over.note and "unverified" in over.note
    assert under.verdict is LadderVerdict.PASS
    assert under.required == float(OS_MEMORY_LIMIT_GB)
    assert is_not_evaluated(precheck_memory(None).verdict)


def test_a_memory_figure_over_the_limit_flags_the_skip_without_asserting_it() -> None:
    """U-3's skip is reported as documented behaviour, and the other five are still shown."""
    report = build_battery("cand-mem", memory_gb=float(OS_MEMORY_LIMIT_GB) + 1, delay=1,
                           sharpe=2.0, correlation=0.1, max_weight=0.01)

    assert report.skips_remaining is True
    assert len(report.checks) == 6
    assert any("documentation-only" in reason for reason in report.reasons)
    assert any("U-3" in reason for reason in report.reasons)
    assert build_battery("cand-mem2", memory_gb=1.0).skips_remaining is False


def test_the_sharpe_pre_check_will_not_substitute_a_delay() -> None:
    """`SHARPE_MIN` is indexed by delay; delay 1's 1.25 would pass an alpha that needed 2.0."""
    unknown = precheck_is_sharpe(1.5, None)

    assert is_not_evaluated(unknown.verdict)
    assert unknown.verdict.prerequisite == "delay"
    assert unknown.observed == pytest.approx(1.5)

    for delay, minimum in SHARPE_MIN.items():
        assert precheck_is_sharpe(float(minimum), delay).verdict is LadderVerdict.PASS
        assert precheck_is_sharpe(float(minimum) - 0.01, delay).verdict is LadderVerdict.FAIL
    assert is_not_evaluated(precheck_is_sharpe(None, 1).verdict)


def test_the_correlation_pre_check_says_what_a_local_pass_covers() -> None:
    """The platform computes `CorrAll` against its own full set; a local pass is narrower."""
    clear = precheck_correlation(PROD_CORR_MAX)
    over = precheck_correlation(PROD_CORR_MAX + 0.01)

    assert clear.verdict is LadderVerdict.PASS
    assert over.verdict is LadderVerdict.FAIL
    assert "only the correlations this system can see" in clear.note
    assert clear.required == PROD_CORR_MAX
    assert is_not_evaluated(precheck_correlation(None).verdict)


def test_the_battery_reads_metrics_and_lets_keywords_win() -> None:
    """`Metrics` has no memory field, so the keyword arguments are how that figure arrives."""
    metrics = {"max_weight": 0.5, "sharpe": 0.1, "correlation": 0.99, "delay": 1}
    report = build_battery("cand-mixed", metrics, max_weight=0.01, sharpe=2.0, correlation=0.1)

    assert report.check("Weight").verdict is LadderVerdict.PASS
    assert report.check("ISSharpe").verdict is LadderVerdict.PASS
    assert report.check("CorrAll").verdict is LadderVerdict.PASS
    assert is_not_evaluated(report.check("MemoryUsage").verdict)

    from_metrics = build_battery("cand-metrics", metrics)
    assert from_metrics.would_fail == ("CorrAll", "ISSharpe", "Weight")


def test_the_battery_says_it_is_pre_checking_and_where_the_other_seven_live() -> None:
    """A reader of the report learns the battery is the mandatory six, and why (§3.1)."""
    report = build_battery("cand-reasons")

    assert any("not OS test results" in reason for reason in report.reasons)
    assert any("I8" in reason for reason in report.reasons)
    assert any("core.gates.robustness" in reason for reason in report.reasons)
    assert any("SubUniverse" in reason for reason in report.reasons)
    assert "pre-checks" in OS_BATTERY_CITATION
    assert report.citation == OS_BATTERY_CITATION
    assert all(check.citation == OS_BATTERY_CITATION for check in report.checks)


def test_an_empty_battery_is_six_not_evaluated_pre_checks_and_no_pass() -> None:
    """Nothing measured is six `NotEvaluated`s — not a clean report (E-5's shape)."""
    report = build_battery("cand-empty")

    assert report.not_measurable == MANDATORY_OS_TESTS
    assert report.would_fail == ()
    assert report.clears == ()
    assert any("could not be pre-checked" in reason for reason in report.reasons)


def test_the_would_fail_list_puts_mandatory_tests_first_and_is_not_a_boolean() -> None:
    """"two mandatory pre-checks would fail" and "one would" are different positions to be in."""
    report = build_battery(
        "cand-fail", delay=1, sharpe=0.1, correlation=0.99, max_weight=0.5, memory_gb=99.0
    )

    assert isinstance(report.would_fail, tuple)
    assert report.would_fail == ("CorrAll", "ISSharpe", "MemoryUsage", "Weight")
    assert len(report.would_fail) == 4
    assert report.clears == ()


# --- structure ---------------------------------------------------------------------------------


def test_the_pure_modules_read_no_clock_and_open_no_socket() -> None:
    """Every timestamp arrives as an argument; `tracking_ledger` is the only seam."""
    for name, source in _sources():
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name not in HTTP_MODULES, f"{name} imports {alias.name}"
                    assert alias.name != "datetime", f"{name} imports datetime"
            elif isinstance(node, ast.ImportFrom):
                module = node.module or ""
                assert module not in HTTP_MODULES, f"{name} imports from {module}"
                assert module != "datetime", f"{name} imports from datetime"
        assert "time.time" not in source, f"{name} reads a clock"
        assert "utcnow" not in source, f"{name} reads a clock"


def test_the_ledger_is_the_only_module_that_takes_a_store() -> None:
    """A reviewer reading an import line can tell a timeline was built from a row being written."""
    for name, source in _sources():
        assert "B8Store" not in _identifiers(source), f"{name} touches a store"
    assert "B8Store" in inspect.getsource(ledger)
    for function in (ledger.record_observation, ledger.observe_and_record, ledger.state_now):
        assert "store" in inspect.signature(function).parameters


def test_the_writer_is_not_re_exported() -> None:
    """`tracking_ledger` follows `submission_ledger`, `gate_ledger`, `sweep_ledger` and the rest.

    A caller that appends a lifecycle row says `core.tracking.tracking_ledger` in its import line,
    where a reviewer sees it.
    """
    import core.tracking as package

    for name in ("record_observation", "observe_and_record", "state_now", "timeline_for"):
        assert name not in package.__all__
        assert not hasattr(package, name), f"{name} is reachable from core.tracking"
    assert "tracking_ledger" not in package.__all__
    for name in ledger.__all__:
        assert name not in package.__all__, f"{name} leaked into the package surface"
    with pytest.raises(ImportError):
        exec("from core.tracking import record_observation")
    assert hasattr(ledger, "record_observation"), "the writer exists; it is just not re-exported"


def test_the_ledger_takes_no_http_client_and_offers_no_fetch() -> None:
    """A transition arrives because something read the platform and said so."""
    source = inspect.getsource(ledger)
    names = _identifiers(source)

    for absent in ("fetch", "poll", "refresh", "sync", "session", "client", "get_status"):
        assert absent not in names, f"tracking_ledger.{absent} would make this module a provider"
    for module in HTTP_MODULES:
        assert module not in source


def test_every_module_lists_its_surface_in_house_order() -> None:
    """Constants, then types, then functions — the same order as the rest of B8."""
    import importlib

    for path in sorted(TRACKING_DIR.glob("*.py")):
        if path.name == "__init__.py":
            continue
        module = importlib.import_module(f"core.tracking.{path.stem}")
        exported = list(module.__all__)
        assert exported == sorted(exported, key=_export_order), path.name
        for name in exported:
            assert hasattr(module, name), f"core.tracking.{path.stem}.{name} is missing"


def test_the_package_surface_matches_the_modules_it_re_exports() -> None:
    """`core/tracking/__init__.py` re-exports exactly the four pure modules' surfaces."""
    import importlib

    import core.tracking as package

    expected: set[str] = set()
    for stem in ("contracts", "decay", "errors", "os_battery", "post_submission"):
        expected |= set(importlib.import_module(f"core.tracking.{stem}").__all__)

    assert set(package.__all__) == expected
    assert package.__all__ == sorted(package.__all__, key=_export_order)
    for name in package.__all__:
        assert hasattr(package, name)


def test_the_errors_are_one_family_under_b8error() -> None:
    """One `except B8Error` catches the lot, and each carries its own reason code (I7)."""
    for error in (TransitionUnobserved, TransitionIllegal, OSResultNotLocal, DecayPriorMissing):
        assert issubclass(error, TrackingError)
        assert issubclass(error, B8Error)
    assert TrackingError.code == "TRACKING_ERROR"
    assert TransitionUnobserved.code == "TRANSITION_UNOBSERVED"
    assert TransitionIllegal.code == "TRANSITION_ILLEGAL"
    assert OSResultNotLocal.code == "OS_RESULT_NOT_LOCAL"
    assert DecayPriorMissing.code == "DECAY_PRIOR_MISSING"


def test_the_values_are_frozen() -> None:
    """A transition that could be edited after validation would not have been validated."""
    transition = observe(
        "alpha-frozen",
        LifecycleState.SUBMITTED,
        observed_at="2026-08-01T00:00:00Z",
        evidence_kind=EvidenceKind.PLATFORM_RECORD,
    )

    for value, field, replacement in (
        (transition, "to_state", LifecycleState.ACTIVE),
        (build_timeline("z"), "alpha_id", "y"),
        (precheck_weight(0.01), "verdict", LadderVerdict.PASS),
        (compare("z", prior=None), "comparable", True),
    ):
        with pytest.raises(Exception):
            setattr(value, field, replacement)


def test_a_timeline_has_no_stored_state_field() -> None:
    """§8.4 makes the current state a consequence of the rows, so a second copy cannot drift."""
    assert "state" not in Timeline.__dataclass_fields__
    assert isinstance(Timeline.state, property)
    fields = set(Timeline.__dataclass_fields__)
    assert fields == {"alpha_id", "transitions", "reasons", "citation"}
    assert isinstance(Transition.edge, property)
    assert "cause" in Transition.__dataclass_fields__
    assert "cause" not in OSPreCheck.__dataclass_fields__


def test_the_citations_name_the_sections_and_the_platform_source() -> None:
    """A string beside a number has to say where the number came from."""
    assert "§8.4" in LIFECYCLE_CITATION
    assert "time passing is not an observation" in LIFECYCLE_CITATION
    assert "§12" in DECAY_CITATION
    assert "§3.1" in OS_BATTERY_CITATION
    assert build_timeline("z").citation == LIFECYCLE_CITATION
    assert compare("z", prior=None).citation == DECAY_CITATION
