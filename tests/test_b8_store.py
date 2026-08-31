"""B8's durable state: §7's schema, §23.1's atomic boundaries, and the refusals in between.

What this file is checking, and why each family exists rather than being taken on trust:

**The schema is what §7 says it is** (§40.1). Nineteen spec tables, two support tables, the
fourteen indexes, and every trigger in `REQUIRED_TRIGGERS` actually installed. Counted rather
than eyeballed, because a `CREATE TABLE IF NOT EXISTS` that never ran leaves no error behind —
the first symptom is an `INSERT` failing months later against a table nobody noticed was absent.

**`foreign_keys` is on, per connection** (§7.4). SQLite defaults it *off*, so this is the one
pragma whose absence is silent and total: every `REFERENCES` in the schema becomes a comment.

**No column is named for a secret** (§11.6). Swept across every table, not just `sec_key_usage`,
because the realistic regression is an `api_token` on a table added six months from now.

**Immutability is the database's** (§7.2). Each family of trigger is exercised by attempting the
`UPDATE` or `DELETE` it forbids and asserting the typed error, not by reading the trigger's SQL.
A trigger that exists and does not fire is worse than one that is missing, because the schema
verification passes.

**Every write is idempotent by content, and says which it was.** `False` means "this was a
replay"; the row still exists and the caller may still cite it. §23.4's races resolve by
collapsing rather than by locking, so the same call twice has to be safe *and* has to be
distinguishable from the call that did the work.

**The third state survives a round trip** (§5.3). A `NotEvaluated` goes in as a type and comes
back as three columns, and the prerequisite comes back with it. A stored `NOT_EVALUATED` with no
prerequisite is indistinguishable on a dashboard from a gate nobody ran, so the store refuses it
by name.

Every store in this file is an in-memory one. Every timestamp is a literal: §23.2 keeps the clock
out of the module, and a test that used `now()` could not pin a cooldown boundary.
"""

from __future__ import annotations

import json
import sqlite3

import pytest

from core.b8_errors import (
    CapExceeded,
    ForeignKeysDisabled,
    ImmutableRow,
    LostCompareAndSwap,
    StoreRefused,
)
from core.b8_hash import digest
from core.b8_store import (
    AGGREGATE_TYPES,
    APPROVAL_FIELDS,
    B8Store,
    REQUIRED_INDEXES,
    REQUIRED_TABLES,
    REQUIRED_TRIGGERS,
    SCHEMA_VERSION,
    SUPPORT_TABLES,
    approval_hash,
)
from core.gates import GATE_ORDER, GateVerdict, LadderVerdict, WeightVerdict, not_evaluated
from core.judges.severity import Severity, ThresholdSource
from core.sweep.limits import CANDIDATES_PER_VERSION, VARIANTS_PER_ROUND


@pytest.fixture()
def store() -> B8Store:
    """A fresh in-memory store per test.

    Fresh and not shared. Several of these tests assert on counts across the whole outbox, and a
    session-scoped store would make those assertions depend on test order — which is how a suite
    starts passing only when run in one particular sequence.
    """
    return B8Store()


# =============================================================================
# §7 / §40.1 — the schema is what the spec says it is
# =============================================================================

def test_schema_has_nineteen_spec_tables_and_three_support_tables(store: B8Store) -> None:
    """§40.1's nineteen, plus the three tables this repository needs and the spec does not list.

    The nineteen is the assertion that matters and it is exact. The support tables are counted
    separately and named here so that adding a fourth is a deliberate edit with a reason recorded
    in `docs/backend/B8_RESULTS.md`: `b8_schema_version` is the migration marker,
    `b8_event_outbox` is what §23.1's boundaries 7 and 8 make their companion row atomic *with*,
    and `sec_backoff` is §23.5's one lock — "held in a database row, not in memory, because
    'process-global' across multiple worker processes is only achievable through shared storage."
    """
    described = store.describe_schema()
    assert described["spec_tables"] == 19
    assert described["support_tables"] == 3
    assert len(REQUIRED_TABLES) == 19
    assert set(SUPPORT_TABLES) == {"b8_schema_version", "b8_event_outbox", "sec_backoff"}


def test_verify_schema_reports_nothing_missing(store: B8Store) -> None:
    described = store.describe_schema()
    assert described["missing_tables"] == []
    assert described["missing_triggers"] == []
    assert described["missing_indexes"] == []
    assert store.missing_schema() == ((), (), ())


def test_every_required_trigger_is_installed(store: B8Store) -> None:
    with store.reading() as connection:
        installed = {
            str(row["name"])
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'trigger'"
            )
        }
    assert set(REQUIRED_TRIGGERS) <= installed
    # Counted as well as contained: a trigger dropped from `REQUIRED_TRIGGERS` in the same commit
    # that dropped it from the schema would satisfy the subset check and nothing else.
    assert len(installed) == 44


def test_every_required_index_is_installed(store: B8Store) -> None:
    with store.reading() as connection:
        installed = {
            str(row["name"])
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'index' AND name LIKE 'idx_%'"
            )
        }
    assert installed == set(REQUIRED_INDEXES)
    assert len(REQUIRED_INDEXES) == 14


def test_no_index_is_partial(store: B8Store) -> None:
    """D-4. A partial index stops covering its query the day a new state is added.

    The only symptom is that things get slower, which nobody bisects. Asserted rather than
    trusted because a `WHERE` clause on a `CREATE INDEX` is a two-word diff.
    """
    assert store.partial_indexes() == ()


def test_no_column_is_named_for_a_secret(store: B8Store) -> None:
    """§11.6: not a nullable key column, not an encrypted one. Absent."""
    assert store.secret_columns() == ()


def test_foreign_keys_are_enforced_on_every_connection(store: B8Store) -> None:
    with store.reading() as connection:
        assert int(connection.execute("PRAGMA foreign_keys").fetchone()[0]) == 1


def test_a_foreign_key_miss_is_refused(store: B8Store) -> None:
    """The pragma being on is only interesting if a violation actually fails."""
    with pytest.raises(StoreRefused):
        store.record_finding(
            finding_id="f1",
            finding_hash=digest("f1"),
            kind="LATENCY_GROWTH",
            severity=Severity.ELEVATED,
            target="gateway:openrouter",
            detail="p95 up",
            measured=1.5,
            threshold=1.0,
            threshold_source=ThresholdSource.UNMEASURED,
            window_start="2026-08-30T00:00:00Z",
            detected_at="2026-08-30T01:00:00Z",
            baseline_id="no-such-baseline",
        )


def test_schema_version_is_recorded(store: B8Store) -> None:
    assert store.stored_schema_version() == SCHEMA_VERSION


def test_aggregate_types_are_lowercase_snake_case() -> None:
    """The routing keys B8's writers use, checked for the shape `_pending_event` enforces."""
    for name in AGGREGATE_TYPES:
        assert name == name.lower()
        assert name.strip() == name
        assert name


# =============================================================================
# Seeds. Small, valid, and named for what they produce, so a test that is *about* immutability
# does not spend twenty lines constructing a council before it can try to update one.
# =============================================================================

HASH_A = digest("a")
HASH_B = digest("b")


def seats(result_id: str = "r1") -> list[dict[str, object]]:
    """Nine seat outcomes — §8.1's council is nine seats and the store refuses any other count.

    Tiers are spread across C/D/S so a test that asserts on tier grouping has something to group.
    `binding` is `False` on all nine: invariant I1 says no model holds a binding veto, and a seed
    that quietly set one would let a test pass against a store that had stopped enforcing it.
    """
    return [
        {
            "seat_name": f"seat-{index}",
            "seat_ordinal": index,
            "tier": ("C", "D", "S")[index % 3],
            "binding": False,
            "status": "COMPLETED",
            "verdict": "CLEAR",
            "packet_hash": HASH_A,
            "model_link": f"model://m{index}",
            "reason": "",
        }
        for index in range(1, 10)
    ]


def seed_council(store: B8Store, *, result_id: str = "r1", candidate_id: str = "c1") -> str:
    store.record_council(
        result_id=result_id,
        candidate_id=candidate_id,
        packet_hash=HASH_A,
        input_hash=HASH_B,
        state="ASSEMBLED",
        quorum="ADVISORY_CLEAR",
        disagreement=None,
        result_hash=digest(result_id),
        seats=seats(result_id),
        created_at="2026-08-30T00:00:00Z",
    )
    return result_id


def seed_gate(
    store: B8Store, *, candidate_id: str = "c1", gate: str = "G0", verdict: object = "PASS"
) -> None:
    store.record_gate_eval(
        candidate_id=candidate_id,
        gate=gate,
        verdict=verdict,
        reasons=["seeded"],
        trial_count=3,
        packet_hash=HASH_A,
        input_hash=HASH_B,
        preregistration_id="prereg-1",
        decided_at="2026-08-30T00:00:00Z",
    )


def ladder_steps() -> list[dict[str, object]]:
    return [
        {
            "step_index": index,
            "name": f"rung-{index}",
            "condition_active": True,
            "observed": 1.0 + index,
            "required_075": 1.0,
            "required_085": 1.2,
            "required_100": 1.5,
            "verdict": LadderVerdict.PASS,
            "remedy": None,
            "margin": 0.5,
            "decided_at": "1.00",
        }
        for index in range(1, 10)
    ]


def seed_ladder(store: B8Store, *, report_id: str = "lr1", candidate_id: str = "c1") -> str:
    store.record_ladder(
        report_id=report_id,
        candidate_id=candidate_id,
        region="USA",
        delay=1,
        clears_at="1.00",
        first_failure=None,
        weight_band=WeightVerdict.PASS,
        sharpe_base=1.25,
        input_hash=HASH_B,
        report_hash=digest(report_id),
        steps=ladder_steps(),
        created_at="2026-08-30T00:00:00Z",
    )
    return report_id


APPROVAL = {
    "user_identity": "ritesh",
    "candidate_id": "c1",
    "expression_hash": HASH_A,
    "configuration_hash": HASH_B,
    "rule_version": "2026.08",
    "evidence_packet_hash": digest("packet"),
    "approved_at": "2026-08-30T09:00:00Z",
}


# =============================================================================
# §7.2 — immutability is the database's, and it is checked by trying it
#
# Every case here goes through raw SQL rather than through a write method, because the claim
# being tested is about the *trigger*. A test that could only reach the guard through a method
# that does not offer an `UPDATE` would still pass after the trigger was dropped.
#
# The expected exception is therefore `sqlite3.IntegrityError` and not `ImmutableRow`. Typing the
# refusal is `_refusal_for`'s job and it is tested separately; asserting the typed error here
# would test the translation layer while claiming to test the trigger, and a raw `UPDATE` never
# passes through the translation layer.
# =============================================================================

IMMUTABLE_ROWS = [
    ("cn_council_result", "result_id = 'r1'", "state = 'ABORTED'"),
    ("cn_seat_outcome", "result_id = 'r1' AND seat_ordinal = 1", "verdict = 'CONCERN'"),
    ("gt_gate_eval", "candidate_id = 'c1'", "verdict = 'FAIL'"),
    ("gt_ladder_report", "report_id = 'lr1'", "clears_at = '0.75'"),
    ("gt_ladder_step", "report_id = 'lr1' AND step_index = 1", "observed = 99.0"),
]


@pytest.fixture()
def seeded(store: B8Store) -> B8Store:
    seed_council(store)
    seed_gate(store)
    seed_ladder(store)
    return store


@pytest.mark.parametrize(("table", "where", "assignment"), IMMUTABLE_ROWS)
def test_an_update_to_a_finished_row_is_refused(
    seeded: B8Store, table: str, where: str, assignment: str
) -> None:
    with pytest.raises(sqlite3.IntegrityError) as raised:
        with seeded._writing() as connection:
            connection.execute(f"UPDATE {table} SET {assignment} WHERE {where}")
    assert "IMMUTABLE:" in str(raised.value)


@pytest.mark.parametrize(("table", "where", "_assignment"), IMMUTABLE_ROWS)
def test_a_delete_of_a_finished_row_is_refused(
    seeded: B8Store, table: str, where: str, _assignment: str
) -> None:
    """`DELETE` is guarded separately from `UPDATE`, and both legs are checked.

    §7.2's audit record is only append-only if neither verb works. A schema that forbade the
    `UPDATE` and allowed the `DELETE` would let a row be replaced by delete-then-insert, which
    is the same edit taking one more statement.
    """
    with pytest.raises(sqlite3.IntegrityError) as raised:
        with seeded._writing() as connection:
            connection.execute(f"DELETE FROM {table} WHERE {where}")
    assert "IMMUTABLE:" in str(raised.value)


def test_an_approval_cannot_be_edited_or_deleted(store: B8Store) -> None:
    """§7.2. The strongest of these: an edited approval is invariant I4 defeated in place."""
    approval_hash_value, _ = store.bind_approval(fields=APPROVAL, recorded_at="t1")
    for statement in (
        "UPDATE sb_approval SET rule_version = '2027.01' WHERE approval_hash = ?",
        "DELETE FROM sb_approval WHERE approval_hash = ?",
    ):
        with pytest.raises(sqlite3.IntegrityError) as raised:
            with store._writing() as connection:
                connection.execute(statement, (approval_hash_value,))
        assert "IMMUTABLE:" in str(raised.value)


# =============================================================================
# The markers, and the typed refusals they produce
#
# `_refusal_for` reads the abort message, because SQLite reports a trigger abort, a `CHECK`
# refusal, a foreign-key miss and a duplicate row as one exception class with different prose.
# Reading prose is unavoidable; guessing at it is not — hence the markers. These tests reach the
# translation through the write methods, which is the only path a caller has.
# =============================================================================

def test_a_cap_abort_becomes_cap_exceeded_not_a_generic_refusal(store: B8Store) -> None:
    """§5.8's cap is a stop a researcher acts on; an immutability abort is a writer defect.

    Distinguished by type and not by message, so a caller can branch on it. The application check
    fires first here, which is the point of having it: the refusal names the limit, the number
    requested and the citation before any row is written.
    """
    with pytest.raises(CapExceeded) as raised:
        store.authorise_round(
            round_id="rd1",
            hypothesis_version_id="hv1",
            round_ordinal=1,
            authorisation_kind="HUMAN",
            authorised_by="ritesh",
            reauthorisation=False,
            dimensions={"window": [5, 10]},
            rationale="thin evidence on G1",
            variants=[
                {"variant_hash": digest(f"v{index}")}
                for index in range(VARIANTS_PER_ROUND + 1)
            ],
            authorised_at="2026-08-30T00:00:00Z",
        )
    assert raised.value.details["limit"] == str(VARIANTS_PER_ROUND)
    assert raised.value.details["requested"] == str(VARIANTS_PER_ROUND + 1)
    assert raised.value.details["citation"] == "2.md:3491"


def test_the_variant_cap_is_also_a_database_trigger(store: B8Store) -> None:
    """§5.8 calls the caps prohibitions, so removing the Python check must not remove the cap.

    Written through raw SQL to bypass `authorise_round`'s own check — which is exactly the
    scenario the trigger exists for: the next refactor deletes the `if`, and the cap has to
    survive it.
    """
    store.authorise_round(
        round_id="rd1",
        hypothesis_version_id="hv1",
        round_ordinal=1,
        authorisation_kind="HUMAN",
        authorised_by="ritesh",
        reauthorisation=False,
        dimensions={},
        rationale="why",
        variants=[{"variant_hash": digest(f"v{i}")} for i in range(VARIANTS_PER_ROUND)],
        authorised_at="t",
    )
    with pytest.raises(sqlite3.IntegrityError) as raised:
        with store._writing() as connection:
            connection.execute(
                "INSERT INTO sw_sweep_variant(round_id, variant_ordinal, variant_hash,"
                " hypothesis_version_id, parameters_json, enumerated_at)"
                " VALUES('rd1', 13, ?, 'hv1', '{}', 't')",
                (digest("one-too-many"),),
            )
    assert "CAP_EXCEEDED:" in str(raised.value)
    assert store.variant_count("rd1") == VARIANTS_PER_ROUND


def test_a_cap_refusal_never_truncates(store: B8Store) -> None:
    """A truncated sweep looks like a completed sweep, which is worse than being stopped.

    The refusal has to leave *nothing* behind: a round row without its variants would read as an
    authorised round that enumerated zero, and the researcher would conclude the dimensions were
    empty rather than that the call was rejected.
    """
    with pytest.raises(CapExceeded):
        store.authorise_round(
            round_id="rd1",
            hypothesis_version_id="hv1",
            round_ordinal=1,
            authorisation_kind="HUMAN",
            authorised_by="ritesh",
            reauthorisation=False,
            dimensions={},
            rationale="why",
            variants=[{"variant_hash": digest(f"v{i}")} for i in range(20)],
            authorised_at="t",
        )
    assert store.rounds("hv1") == []
    assert store.variant_count("rd1") == 0


def test_a_round_may_not_enumerate_the_same_variant_twice(store: B8Store) -> None:
    """Two identical variants mean the enumerator's dimensions collapsed (§5.8).

    Refused rather than deduplicated: a sweep that silently dropped the duplicate would report
    eleven variants for twelve dimensions, and the narrower search would look intentional.
    """
    with pytest.raises(StoreRefused) as raised:
        store.authorise_round(
            round_id="rd1",
            hypothesis_version_id="hv1",
            round_ordinal=1,
            authorisation_kind="JUDGE",
            authorised_by="judge",
            reauthorisation=False,
            dimensions={},
            rationale="why",
            variants=[{"variant_hash": digest("same")}, {"variant_hash": digest("same")}],
            authorised_at="t",
        )
    assert raised.value.reason_code == "VARIANT_DUPLICATED"


def test_a_human_authorisation_may_not_name_a_machine(store: B8Store) -> None:
    """Invariant I4 in the database: a `HUMAN` round authorised by `SYSTEM` is not a human act."""
    with pytest.raises(StoreRefused):
        store.authorise_round(
            round_id="rd1",
            hypothesis_version_id="hv1",
            round_ordinal=1,
            authorisation_kind="HUMAN",
            authorised_by="SYSTEM",
            reauthorisation=False,
            dimensions={},
            rationale="why",
            variants=[{"variant_hash": digest("v1")}],
            authorised_at="t",
        )




def test_a_withdrawal_is_a_new_row_not_an_erasure(store: B8Store) -> None:
    """§7.2's mechanism for undoing an approval, which is the only one there is."""
    bound, _ = store.bind_approval(fields=APPROVAL, recorded_at="t1")
    later = dict(APPROVAL, approved_at="2026-08-30T10:00:00Z")
    withdrawal, written = store.withdraw_approval(
        fields=later, supersedes_hash=bound, recorded_at="t2"
    )
    assert written
    assert withdrawal != bound
    rows = store.approvals("c1")
    assert [row["kind"] for row in rows] == ["APPROVAL", "WITHDRAWAL"]
    assert store.approval(bound) is not None


def test_a_withdrawal_may_not_share_all_seven_fields_with_its_approval(store: B8Store) -> None:
    """The collision §6.5 does not mention, refused by name rather than by column.

    The seven fields are the whole hash, so a withdrawal that copied them exactly would hash to
    the approval's own primary key. Left to the schema, that surfaces as a self-reference `CHECK`
    naming `supersedes_hash` — true, and no help at all to whoever has to fix the call.
    """
    bound, _ = store.bind_approval(fields=APPROVAL, recorded_at="t1")
    with pytest.raises(StoreRefused) as raised:
        store.withdraw_approval(fields=APPROVAL, supersedes_hash=bound, recorded_at="t2")
    assert raised.value.reason_code == "APPROVAL_KIND_COLLISION"


# =============================================================================
# §22 — every write is idempotent by content, and says which it was
#
# The claim is narrower than "calling twice is safe": the *second* call must return `False`, so a
# caller can tell a first write from a retry without reading the table back. Every case below
# therefore asserts the pair `(True, False)` rather than asserting no exception was raised.
#
# `record_tool_call` is deliberately absent — §22 makes it the one writer that is never
# idempotent, and that is asserted separately, as a difference rather than as an omission.
# =============================================================================

def test_a_replayed_council_collapses_into_the_first(store: B8Store) -> None:
    first = store.record_council(
        result_id="r1", candidate_id="c1", packet_hash=HASH_A, input_hash=HASH_B,
        state="ASSEMBLED", quorum="ADVISORY_CLEAR", disagreement=None,
        result_hash=digest("r1"), seats=seats(), created_at="t",
    )
    again = store.record_council(
        result_id="r1", candidate_id="c1", packet_hash=HASH_A, input_hash=HASH_B,
        state="ASSEMBLED", quorum="ADVISORY_CLEAR", disagreement=None,
        result_hash=digest("r1"), seats=seats(), created_at="t",
    )
    assert (first, again) == (True, False)
    assert len(store.seat_outcomes("r1")) == 9, "a replay must not append nine more seats"
    assert len(store.councils_for("c1")) == 1


def test_a_replayed_gate_evaluation_collapses_on_candidate_gate_and_input(
    store: B8Store,
) -> None:
    """§22 dedupes on `(candidate_id, gate, input_hash)` — not on the whole row.

    The second call here disagrees with the first about `trial_count` and `decided_at` and is
    still a replay, because §23.4's race 2 is two workers evaluating one gate against one packet.
    Deduping on every column would let that race write two verdicts for one question.
    """
    seed_gate(store)
    assert not store.record_gate_eval(
        candidate_id="c1", gate="G0", verdict="PASS", reasons=["again"], trial_count=99,
        packet_hash=HASH_A, input_hash=HASH_B, preregistration_id="prereg-1",
        decided_at="2026-08-30T23:59:59Z",
    )
    assert len(store.gate_evals("c1")) == 1


def test_the_same_gate_against_new_evidence_is_a_new_row(store: B8Store) -> None:
    """The other half of the dedupe key. A changed `input_hash` is a different question."""
    seed_gate(store)
    assert store.record_gate_eval(
        candidate_id="c1", gate="G0", verdict="FAIL", reasons=["different evidence"],
        trial_count=3, packet_hash=HASH_A, input_hash=digest("c"),
        preregistration_id="prereg-1", decided_at="t2",
    )
    assert len(store.gate_evals("c1")) == 2


def test_a_replayed_ladder_report_does_not_duplicate_its_nine_steps(store: B8Store) -> None:
    seed_ladder(store)
    assert not store.record_ladder(
        report_id="lr1", candidate_id="c1", region="USA", delay=1, clears_at="1.00",
        first_failure=None, weight_band=WeightVerdict.PASS, sharpe_base=1.25,
        input_hash=HASH_B, report_hash=digest("lr1"), steps=ladder_steps(), created_at="t2",
    )
    assert len(store.ladder_steps("lr1")) == 9


def test_a_replayed_decision_collapses(store: B8Store) -> None:
    kwargs = dict(
        journal_id="j1", target_kind="candidate", target_id="c1", decision="SWEEP",
        severity=Severity.ELEVATED, inputs_hash=HASH_A, decided_at="t",
    )
    assert store.record_decision(**kwargs)
    assert not store.record_decision(**kwargs)


def test_a_replayed_approval_returns_the_same_hash_and_no_second_row(store: B8Store) -> None:
    """The hash *is* the key, so the same seven values bound twice are one approval.

    Asserting the returned hash is stable matters as much as the `False`: a caller that stored the
    hash from the first call and got a different one from the retry would have two references to
    one approval, and §10.3's "approving a candidate must not approve a future mutation of it"
    would be unverifiable from either.
    """
    first_hash, first = store.bind_approval(fields=APPROVAL, recorded_at="t1")
    second_hash, again = store.bind_approval(fields=APPROVAL, recorded_at="t2")
    assert (first, again) == (True, False)
    assert first_hash == second_hash
    assert len(store.approvals("c1")) == 1


def test_a_replayed_transition_collapses_but_a_later_observation_does_not(
    store: B8Store,
) -> None:
    """§22's key includes `observed_at`, because an alpha really can move twice.

    Decommission, reinstate, decommission again is three rows and not one row rewritten. A dedupe
    on the edge alone would silently discard the second decommission and leave the alpha reading
    as reinstated forever.
    """
    edge = dict(alpha_id="a1", from_state="ACTIVE", to_state="DECOMMISSIONED",
                evidence_kind="PLATFORM_LIST")
    assert store.record_transition(**edge, observed_at="2026-08-01T00:00:00Z")
    assert not store.record_transition(**edge, observed_at="2026-08-01T00:00:00Z")
    assert store.record_transition(
        alpha_id="a1", from_state="DECOMMISSIONED", to_state="REINSTATED",
        evidence_kind="PLATFORM_LIST", observed_at="2026-08-02T00:00:00Z",
    )
    assert store.record_transition(**edge, observed_at="2026-08-03T00:00:00Z")
    assert store.lifecycle_state("a1") == "DECOMMISSIONED"
    assert len(store.transitions("a1")) == 3


def test_a_replayed_pyramid_score_collapses(store: B8Store) -> None:
    kwargs = dict(
        score_id="ps1", candidate_id="c1", multipliers={"USA": 1.0}, multiplier_read_at="t",
        combination_rule="UNDEFINED", combined_multiplier=1.0, score=2.5, computed_at="t",
    )
    assert store.record_pyramid_score(**kwargs)
    assert not store.record_pyramid_score(**kwargs)
    assert len(store.pyramid_scores("c1")) == 1


def test_a_replayed_baseline_collapses_on_target_and_window(store: B8Store) -> None:
    assert store.set_baseline(
        baseline_id="b1", target="sn_finding", window_start="2026-08-30",
        measured=100.0, unit="rows", set_at="t",
    )
    assert not store.set_baseline(
        baseline_id="b1", target="sn_finding", window_start="2026-08-30",
        measured=100.0, unit="rows", set_at="t2",
    )
    assert len(store.baselines("sn_finding")) == 1


def test_the_same_finding_is_one_alert_per_window_and_reportable_in_the_next(
    store: B8Store,
) -> None:
    """§6.4's dedupe: one slot leak is one alert, not one per sweep — and not one alert forever.

    The window is part of the key rather than the whole key. A finding that fired once and then
    stayed quiet would be indistinguishable from a problem somebody fixed, which is the failure
    mode that makes operators stop reading alerts.
    """
    def raise_it(finding_id: str, window_start: str) -> bool:
        return store.record_finding(
            finding_id=finding_id, finding_hash=digest("slot-leak"), kind="SLOT_LEAK",
            severity=Severity.ELEVATED, target="slot_manager", detail="one slot never released",
            measured=1.0, threshold=0.0, threshold_source=ThresholdSource.UNMEASURED,
            window_start=window_start, detected_at=f"{window_start}T00:00:00Z",
        )

    assert raise_it("f1", "2026-08-30")
    assert not raise_it("f2", "2026-08-30")
    assert raise_it("f3", "2026-08-31")
    assert len(store.findings(target="slot_manager")) == 2


def test_a_replayed_context_packet_collapses(store: B8Store) -> None:
    kwargs = dict(
        packet_id="cp1", session_id="s1", question_hash=HASH_A,
        evidence_packet_hash=HASH_B, citations=["B8.md:§9.1"], built_at="t",
    )
    assert store.record_context_packet(**kwargs)
    assert not store.record_context_packet(**kwargs)
    assert len(store.context_packets("s1")) == 1


def test_a_tool_call_is_never_idempotent(store: B8Store) -> None:
    """§22's one exception, asserted as a difference rather than left as a gap.

    Two identical denied attempts are two attempts. Collapsing them would erase exactly the signal
    §5.9 asks the log to carry — a model reaching repeatedly for a capability it does not have —
    and the second reach is the one that says the first was not a typo.
    """
    for ordinal in (1, 2):
        assert store.record_tool_call(
            call_id=f"tc{ordinal}", session_id="s1", turn_ordinal=ordinal,
            tool_name="submit_alpha", tool_known=False, outcome="DENIED",
            denial_reason="there is no submit() in B8", requested_at="t",
        )
    denied = store.denied_tool_calls(session_id="s1")
    assert len(denied) == 2
    assert {row["tool_name"] for row in denied} == {"submit_alpha"}


# =============================================================================
# §5.3 — the third state goes in as a type and comes back as three columns
#
# `NotEvaluated` is a type in B8 and not an enum member, so it cannot survive a round trip by
# accident: something has to decompose it on the way in. These tests are about that seam. What
# they guard against is the cheap version of it — a `str()` that stores prose, or a bare
# `NOT_EVALUATED` that loses the reason and the prerequisite and reads, in any list, exactly like
# a pass.
# =============================================================================

def test_a_not_evaluated_verdict_survives_a_round_trip_as_three_columns(
    store: B8Store,
) -> None:
    store.record_gate_eval(
        candidate_id="c1", gate="G1",
        verdict=not_evaluated("PBO needs 20 trials", prerequisite="trial_count >= 20"),
        reasons=[], trial_count=4, packet_hash=HASH_A, input_hash=HASH_B,
        preregistration_id="prereg-1", decided_at="t",
    )
    row = store.gate_evals("c1")[0]
    assert row["verdict"] == "NOT_EVALUATED"
    assert row["not_evaluated_reason"] == "PBO needs 20 trials"
    assert row["prerequisite"] == "trial_count >= 20"


def test_a_stored_third_state_must_name_its_prerequisite(store: B8Store) -> None:
    """A `NotEvaluated` may have no prerequisite; a *stored* one may not.

    "We could not check" with nothing said about what was missing is a dead end. With the
    prerequisite it is a task — and §5.3's whole argument for the third state is that it produces
    work rather than silence.
    """
    with pytest.raises(StoreRefused) as raised:
        store.record_gate_eval(
            candidate_id="c1", gate="G1", verdict=not_evaluated("no reason given"),
            reasons=[], trial_count=0, packet_hash=HASH_A, input_hash=HASH_B,
            preregistration_id="prereg-1", decided_at="t",
        )
    assert raised.value.reason_code == "PREREQUISITE_UNNAMED"
    assert store.gate_evals("c1") == []


def test_a_third_state_verdict_is_never_stored_as_a_pass(store: B8Store) -> None:
    """The reason this family exists: a blocking gate must read as blocking.

    `blocking_gates` is what a UI renders as "this candidate is not clear", so a third state that
    leaked into it as a `PASS` would present an unfinished evaluation as a finished one.
    """
    seed_gate(store, gate="G0", verdict="PASS")
    store.record_gate_eval(
        candidate_id="c1", gate="G4",
        verdict=not_evaluated("the ladder never ran", prerequisite="an IS-status ladder"),
        reasons=[], trial_count=0, packet_hash=HASH_A, input_hash=HASH_B,
        preregistration_id="prereg-1", decided_at="t",
    )
    assert [row["gate"] for row in store.blocking_gates("c1")] == ["G4"]


def test_a_not_evaluated_ladder_step_keeps_its_reason_and_takes_no_remedy(
    store: B8Store,
) -> None:
    """§6.3's rung, and §5.4's rule that a remedy belongs only to a failure.

    A remedy attached to a step nobody could measure reads as a diagnosis of something that was
    never diagnosed, so the schema refuses it. Here the step carries its reason and no remedy, and
    both facts come back out.
    """
    steps = ladder_steps()
    steps[2] = dict(
        steps[2], verdict=not_evaluated("this evidence cannot measure turnover"),
        observed=None, remedy=None, margin=None, decided_at=None,
    )
    store.record_ladder(
        report_id="lr9", candidate_id="c9", region="USA", delay=1, clears_at=None,
        first_failure=None, weight_band=WeightVerdict.PASS, sharpe_base=1.25,
        input_hash=HASH_B, report_hash=digest("lr9"), steps=steps, created_at="t",
    )
    third = store.ladder_steps("lr9")[2]
    assert third["verdict"] == "NOT_EVALUATED"
    assert third["not_evaluated_reason"] == "this evidence cannot measure turnover"
    assert third["remedy"] is None
    assert third["observed"] is None


# =============================================================================
# §6.2 / §6.3 — a partial run is refused before the transaction opens
# =============================================================================

@pytest.mark.parametrize("count", [0, 8, 10])
def test_a_council_result_has_nine_seat_outcomes_or_none(store: B8Store, count: int) -> None:
    """Refused up front, not by a foreign key half way through nine inserts.

    §6.2 says a `CouncilResult` has nine outcomes or does not exist. Discovering the tenth missing
    seat mid-insert would leave the diagnosis to whichever constraint happened to fire, and the
    caller would read a message about a column instead of about a council.
    """
    with pytest.raises(StoreRefused) as raised:
        store.record_council(
            result_id="r1", candidate_id="c1", packet_hash=HASH_A, input_hash=HASH_B,
            state="ASSEMBLED", quorum="ADVISORY_CLEAR", disagreement=None,
            result_hash=digest("r1"), seats=seats()[:count] if count <= 9 else
            seats() + [dict(seats()[0], seat_name="seat-10", seat_ordinal=9)],
            created_at="t",
        )
    assert raised.value.reason_code == "COUNCIL_INCOMPLETE"
    assert store.council("r1") is None


def test_a_binding_seat_may_not_name_an_answering_model(store: B8Store) -> None:
    """Invariant I1, in the schema rather than in a review checklist.

    The refusal is not "no seat may bind" — a deterministic check or a human reviewer can bind, and
    `LOCAL` is one of the tiers. What cannot exist is a binding seat that names the model that
    answered it, because that row *is* a model holding a veto. No arrangement of application code
    can produce one, which is the only kind of guarantee worth writing an invariant about.

    The refusal is typed. A caller that had to recognise an I1 breach by grepping SQLite's English
    would eventually catch it with `except Exception` and log it as a glitch.
    """
    with pytest.raises(StoreRefused) as raised:
        store.record_council(
            result_id="r1", candidate_id="c1", packet_hash=HASH_A, input_hash=HASH_B,
            state="ASSEMBLED", quorum="ADVISORY_CLEAR", disagreement=None,
            result_hash=digest("r1"),
            seats=[dict(seat, binding=True) for seat in seats()], created_at="t",
        )
    assert raised.value.reason_code == "CONSTRAINT_REFUSED"
    assert "binding" in raised.value.details["detail"]
    assert store.council("r1") is None, "§23.1 boundary 1: the result and all nine seats, or none"
    assert store.seat_outcomes("r1") == []


def test_a_seat_that_did_not_complete_has_to_say_why(store: B8Store) -> None:
    """§6.1: a silent failed seat is indistinguishable from agreement.

    A `TIMEOUT` with no reason and no verdict reads, in any tally of nine, as a seat that had
    nothing to add — which is the same shape as a seat that concurred.
    """
    with pytest.raises(StoreRefused):
        store.record_council(
            result_id="r1", candidate_id="c1", packet_hash=HASH_A, input_hash=HASH_B,
            state="ASSEMBLED", quorum="ADVISORY_CLEAR", disagreement=None,
            result_hash=digest("r1"),
            seats=[dict(seats()[0], status="TIMEOUT", verdict=None, reason="")]
            + seats()[1:],
            created_at="t",
        )


def test_a_remedy_may_not_be_attached_to_a_step_that_passed(store: B8Store) -> None:
    """§5.4: the remedy is the platform's sentence about a *failure*.

    On a pass it reads as advice about something that needs none; on a `NOT_EVALUATED` it reads as
    a diagnosis of something nobody measured. Refused inside the step loop, and typed there — the
    report row is already in by then, so this is a refusal about a rung and never a replay.
    """
    steps = ladder_steps()
    steps[0] = dict(steps[0], remedy="Lower turnover.")
    with pytest.raises(StoreRefused) as raised:
        store.record_ladder(
            report_id="lr2", candidate_id="c1", region="USA", delay=1, clears_at="1.00",
            first_failure=None, weight_band=WeightVerdict.PASS, sharpe_base=1.25,
            input_hash=HASH_B, report_hash=digest("lr2"), steps=steps, created_at="t",
        )
    assert raised.value.reason_code == "CONSTRAINT_REFUSED"
    assert store.ladder("lr2") is None, "§23.1 boundary 3: the report and nine steps, or none"
    assert store.ladder_steps("lr2") == []


# =============================================================================
# §5.7 — the decision journal, which exists for the window between deciding and acting
#
# The action happens *outside* any transaction, between `record_decision` and `mark_acted`. That
# window is not a flaw being tolerated; it is the reason the journal exists, and §5.7's restart
# rule is "re-present, never re-execute". Every test here is about what a restart can tell.
# =============================================================================

def decide(store: B8Store, journal_id: str = "j1", *, target_id: str = "c1") -> str:
    store.record_decision(
        journal_id=journal_id, target_kind="candidate", target_id=target_id,
        decision="SWEEP", severity=Severity.ELEVATED, inputs_hash=HASH_A, decided_at="t1",
    )
    return journal_id


def test_a_decision_is_decided_before_anything_acts_on_it(store: B8Store) -> None:
    decide(store)
    entry = store.journal_entry("j1")
    assert entry is not None
    assert entry["state"] == "DECIDED"
    assert entry["action_taken"] is None
    assert entry["acted_at"] is None


def test_marking_a_decision_acted_is_the_journals_second_transaction(store: B8Store) -> None:
    decide(store)
    assert store.mark_acted(
        journal_id="j1", action_taken="opened a sweep round", action_idempotent=True,
        acted_at="t2",
    )
    entry = store.journal_entry("j1")
    assert entry is not None
    assert (entry["state"], entry["action_taken"]) == ("ACTED", "opened a sweep round")


def test_replaying_the_same_action_after_a_restart_is_not_a_second_action(
    store: B8Store,
) -> None:
    """§5.7's restart rule, at the only place it can be enforced.

    A process that crashed after acting and before committing the journal row re-runs the same
    call. It must be told "already done" — `False` — rather than being allowed to act again or
    being refused with an error a retry loop would treat as fatal.
    """
    decide(store)
    assert store.mark_acted(
        journal_id="j1", action_taken="opened a sweep round", action_idempotent=True,
        acted_at="t2",
    )
    assert not store.mark_acted(
        journal_id="j1", action_taken="opened a sweep round", action_idempotent=True,
        acted_at="t3",
    )


def test_a_different_action_on_an_acted_decision_loses_its_compare_and_swap(
    store: B8Store,
) -> None:
    """D-1: the `rowcount` nobody reads is how a detected conflict becomes silent divergence.

    Two processes claiming two different actions for one decision is not a replay to collapse. One
    of them is wrong about what happened, and the journal cannot say which — so it refuses instead
    of overwriting, and the raised error carries the row count that proved it.
    """
    decide(store)
    store.mark_acted(
        journal_id="j1", action_taken="opened a sweep round", action_idempotent=True,
        acted_at="t2",
    )
    with pytest.raises(LostCompareAndSwap) as raised:
        store.mark_acted(
            journal_id="j1", action_taken="archived the candidate", action_idempotent=False,
            acted_at="t3",
        )
    assert raised.value.details["rows"] == "0"


def test_an_acted_decision_may_not_be_superseded(store: B8Store) -> None:
    """§8.3: superseding an `ACTED` row would claim an action was reconsidered when it was not.

    The correct record there is a *new* decision about the consequences, which is why this refuses
    rather than offering a force flag.
    """
    decide(store)
    store.mark_acted(journal_id="j1", action_taken="acted", action_idempotent=True, acted_at="t2")
    with pytest.raises(LostCompareAndSwap):
        store.supersede_decision(journal_id="j1", superseded_by="j2", superseded_at="t3")


def test_a_superseded_decision_is_replaced_and_never_deleted(store: B8Store) -> None:
    decide(store)
    decide(store, "j2")
    assert store.supersede_decision(journal_id="j1", superseded_by="j2", superseded_at="t3")
    assert not store.supersede_decision(journal_id="j1", superseded_by="j2", superseded_at="t4")
    first = store.journal_entry("j1")
    assert first is not None
    assert (first["state"], first["superseded_by"]) == ("SUPERSEDED", "j2")
    assert len(store.journal_for(target_kind="candidate", target_id="c1")) == 2


def test_pending_actions_are_what_a_restart_has_to_re_present(store: B8Store) -> None:
    """The reader §5.7's restart rule needs: decided, not yet acted, not superseded.

    A `DECIDED` row after a crash is a decision whose action may or may not have happened. It is
    the one thing a restart must show a human rather than resolve on its own — so a reader that
    also returned the `ACTED` and `SUPERSEDED` rows would bury it.
    """
    decide(store, "j1")
    decide(store, "j2", target_id="c2")
    decide(store, "j3", target_id="c3")
    store.mark_acted(journal_id="j2", action_taken="acted", action_idempotent=True, acted_at="t2")
    store.supersede_decision(journal_id="j3", superseded_by="j1", superseded_at="t2")
    assert [row["journal_id"] for row in store.pending_actions()] == ["j1"]


def test_a_journal_entry_records_whether_its_action_was_idempotent(store: B8Store) -> None:
    """The flag a restart reads before deciding whether re-presenting is safe.

    An action recorded as non-idempotent is one a human has to look at, because repeating it is not
    free. Storing the action without that fact would make every restart equally frightening.
    """
    decide(store)
    store.mark_acted(
        journal_id="j1", action_taken="posted to the outbox", action_idempotent=False,
        acted_at="t2",
    )
    entry = store.journal_entry("j1")
    assert entry is not None
    assert entry["action_idempotent"] == 0


# =============================================================================
# §8.4 — the lifecycle, whose edges are a trigger and not a code path
#
# Every state here is something the platform was *seen* to say. The tests below check both halves
# of that: which edges the database will accept, and that an observation carries evidence naming
# how it was observed. The alternative to both is an `OS_TESTING` inferred from fourteen quiet
# days, which becomes indistinguishable from an observation the moment its author moves on.
# =============================================================================

LEGAL_CHAIN = [
    ("UNKNOWN", "SUBMITTED"),
    ("SUBMITTED", "OS_TESTING"),
    ("OS_TESTING", "PRODUCTION"),
    ("PRODUCTION", "ACTIVE"),
    ("ACTIVE", "DECOMMISSIONED"),
    ("DECOMMISSIONED", "REINSTATED"),
    ("REINSTATED", "ACTIVE"),
]


def test_the_whole_legal_lifecycle_chain_is_storable(store: B8Store) -> None:
    for index, (source, target) in enumerate(LEGAL_CHAIN):
        assert store.record_transition(
            alpha_id="a1", from_state=source, to_state=target,
            evidence_kind="ALPHA_RECORD_FETCHED",
            observed_at=f"2026-08-{index + 1:02d}T00:00:00Z",
        ), f"{source} -> {target} is a legal edge"
    assert store.lifecycle_state("a1") == "ACTIVE"
    assert len(store.transitions("a1")) == 7


@pytest.mark.parametrize(
    ("source", "target"),
    [
        ("SUBMITTED", "PRODUCTION"),
        ("SUBMITTED", "ACTIVE"),
        ("OS_TESTING", "ACTIVE"),
        ("ACTIVE", "OS_TESTING"),
        ("DECOMMISSIONED", "ACTIVE"),
        ("PRODUCTION", "SUBMITTED"),
    ],
)
def test_an_illegal_lifecycle_edge_is_refused_by_the_database(
    store: B8Store, source: str, target: str
) -> None:
    """`ILLEGAL_EDGE:` is a marker so the refusal has a category, not a sentence to match.

    `DECOMMISSIONED -> ACTIVE` is the one worth naming: it skips `REINSTATED`, and an alpha that
    came back without a reinstatement recorded is one whose return nobody can date.
    """
    with pytest.raises(StoreRefused) as raised:
        store.record_transition(
            alpha_id="a1", from_state=source, to_state=target,
            evidence_kind="ALPHA_RECORD_FETCHED", observed_at="t",
        )
    assert raised.value.reason_code == "ILLEGAL_TRANSITION"
    assert store.transitions("a1") == []


def test_nothing_transitions_to_unknown(store: B8Store) -> None:
    """§0.2: forgetting a state we once observed is not an observation of a new one."""
    with pytest.raises(StoreRefused):
        store.record_transition(
            alpha_id="a1", from_state="ACTIVE", to_state="UNKNOWN",
            evidence_kind="ALPHA_RECORD_FETCHED", observed_at="t",
        )


def test_a_state_does_not_transition_to_itself(store: B8Store) -> None:
    """Re-observing `ACTIVE` is not a transition, and storing it as one inflates every count."""
    with pytest.raises(StoreRefused):
        store.record_transition(
            alpha_id="a1", from_state="ACTIVE", to_state="ACTIVE",
            evidence_kind="ALPHA_RECORD_FETCHED", observed_at="t",
        )


def test_an_observation_without_evidence_is_refused(store: B8Store) -> None:
    """A blank `evidence_kind` is time passing, which is not an observation (§8.4)."""
    with pytest.raises(StoreRefused):
        store.record_transition(
            alpha_id="a1", from_state="UNKNOWN", to_state="SUBMITTED",
            evidence_kind="   ", observed_at="t",
        )


def test_an_alpha_nobody_observed_has_no_lifecycle_state(store: B8Store) -> None:
    """`None`, not `UNKNOWN`. Never observed and observed-as-unknown are different facts.

    A reader handed `UNKNOWN` for an alpha that was never fetched would report a tracking gap about
    something nothing has ever claimed to track.
    """
    assert store.lifecycle_state("never-seen") is None
    store.record_transition(
        alpha_id="a1", from_state="UNKNOWN", to_state="SUBMITTED",
        evidence_kind="ALPHA_RECORD_FETCHED", observed_at="t",
    )
    assert store.lifecycle_state("a1") == "SUBMITTED"


def test_a_transition_cites_the_event_written_in_the_same_transaction(
    store: B8Store,
) -> None:
    """§23.1 boundary 8: the row carries the id of its own event, so neither can exist alone.

    The event id has to be known before the row is inserted and the event has to be refused if the
    row turns out to be a replay — which is why the store derives the id, inserts, and only then
    writes the event.
    """
    store.record_transition(
        alpha_id="a1", from_state="UNKNOWN", to_state="SUBMITTED",
        evidence_kind="ALPHA_RECORD_FETCHED", observed_at="t",
    )
    row = store.transitions("a1")[0]
    events = store.events(aggregate_type="alpha", aggregate_id="a1")
    assert [event["event_id"] for event in events] == [row["event_id"]]
    assert events[0]["event_type"] == "POST_SUBMISSION_TRANSITION_OBSERVED"


def test_a_replayed_transition_writes_no_second_event(store: B8Store) -> None:
    """The half of boundary 8 a naive implementation gets wrong.

    Emitting the event first and inserting second would leave an event committed for a row that
    turned out to be a replay, and a projection built from the outbox would count the transition
    twice while the table showed it once.
    """
    for _ in range(3):
        store.record_transition(
            alpha_id="a1", from_state="UNKNOWN", to_state="SUBMITTED",
            evidence_kind="ALPHA_RECORD_FETCHED", observed_at="t",
        )
    assert len(store.events(aggregate_type="alpha", aggregate_id="a1")) == 1


# =============================================================================
# §5.8 — the sweep caps, checked in the application *and* in the database
#
# Both layers exist because §5.8 calls these prohibitions and an application check is one refactor
# from being a comment. Neither layer truncates: a twelve-variant cap that quietly kept twelve of
# twenty would leave a researcher believing they had searched twenty, which is the exact failure a
# cap is supposed to prevent.
# =============================================================================

def authorise(
    store: B8Store,
    *,
    round_id: str,
    ordinal: int,
    count: int,
    hypothesis_version_id: str = "hv1",
    reauthorisation: bool = False,
) -> bool:
    return store.authorise_round(
        round_id=round_id, hypothesis_version_id=hypothesis_version_id,
        round_ordinal=ordinal, authorisation_kind="HUMAN", authorised_by="ritesh",
        reauthorisation=reauthorisation, dimensions={"decay": [1, 2, 3]},
        rationale="the hypothesis says decay matters",
        variants=[{"variant_hash": digest(f"{round_id}-{index}")} for index in range(count)],
        authorised_at=f"2026-08-{ordinal:02d}T00:00:00Z",
    )


def test_the_candidate_cap_holds_across_rounds_not_only_within_one(store: B8Store) -> None:
    """§5.8's outer cap: 36 candidates per hypothesis version, three full rounds of twelve.

    Within one round the variant cap would already have stopped a 13th. What this checks is the
    cap nobody reaches by accident — the fourth round, each of whose variants is legal on its own.
    """
    for ordinal in range(1, CANDIDATES_PER_VERSION // VARIANTS_PER_ROUND + 1):
        assert authorise(store, round_id=f"rd{ordinal}", ordinal=ordinal,
                         count=VARIANTS_PER_ROUND)
    assert store.candidate_count("hv1") == CANDIDATES_PER_VERSION
    with pytest.raises(CapExceeded):
        authorise(store, round_id="rd4", ordinal=4, count=1)
    assert store.candidate_count("hv1") == CANDIDATES_PER_VERSION
    assert store.variants("rd4") == [], "a refused round leaves nothing behind"


def test_the_candidate_cap_is_per_hypothesis_version(store: B8Store) -> None:
    """A second hypothesis version starts with a full budget. The cap is per question asked."""
    for ordinal in range(1, CANDIDATES_PER_VERSION // VARIANTS_PER_ROUND + 1):
        authorise(store, round_id=f"rd{ordinal}", ordinal=ordinal, count=VARIANTS_PER_ROUND)
    assert authorise(store, round_id="rd9", ordinal=1, count=VARIANTS_PER_ROUND,
                     hypothesis_version_id="hv2")
    assert store.candidate_count("hv2") == VARIANTS_PER_ROUND


def test_sweep_headroom_reports_what_is_left_before_each_cap(store: B8Store) -> None:
    authorise(store, round_id="rd1", ordinal=1, count=4)
    headroom = store.sweep_headroom("hv1")
    assert headroom["rounds_recorded"] == 1
    assert headroom["candidates_used"] == 4
    assert headroom["candidates_remaining"] == CANDIDATES_PER_VERSION - 4
    assert headroom["variants_per_round"] == VARIANTS_PER_ROUND
    assert headroom["cap_citation"]


def test_reauthorisation_resets_the_round_count_rather_than_the_candidate_count(
    store: B8Store,
) -> None:
    """§5.8's middle cap is not "three rounds ever" — it is three rounds before someone signs again.

    So a re-authorised round zeroes `rounds_since_authorisation` and leaves `candidates_used`
    exactly where it was. A reset that also forgave the candidate count would make the outer cap
    reachable an unlimited number of times by signing repeatedly.
    """
    for ordinal in (1, 2, 3):
        authorise(store, round_id=f"rd{ordinal}", ordinal=ordinal, count=2)
    before = store.sweep_headroom("hv1")
    assert before["rounds_since_authorisation"] == 3
    assert before["reauthorisation_due"] is True

    authorise(store, round_id="rd4", ordinal=4, count=2, reauthorisation=True)
    after = store.sweep_headroom("hv1")
    assert after["rounds_since_authorisation"] == 0
    assert after["reauthorisation_due"] is False
    assert after["candidates_used"] == 8, "signing again does not refund candidates"


# =============================================================================
# U-6 / §7.1 row 10 — the submission day, whose rule is unconfirmed and therefore stored
# =============================================================================

def test_a_submission_day_stores_the_rule_it_applied(store: B8Store) -> None:
    """The day boundary is an unconfirmed platform fact, so what was assumed is a column.

    A store that silently assumed UTC would make every day it counted look confirmed, and the
    first real discrepancy would be blamed on the counter rather than on the assumption.
    """
    assert store.record_submission_day(
        submission_date="2026-08-30", day_rule="UTC_MIDNIGHT", rule_source="UNCONFIRMED",
        submissions_used=1, submissions_allowed=3, recorded_at="t1",
    )
    day = store.submission_day("2026-08-30")
    assert day is not None
    assert (day["day_rule"], day["rule_source"]) == ("UTC_MIDNIGHT", "UNCONFIRMED")


def test_re_recording_a_day_advances_the_count_and_returns_false(store: B8Store) -> None:
    """`False` means "the day already existed", not "nothing happened" — the count did move."""
    store.record_submission_day(
        submission_date="2026-08-30", day_rule="UTC_MIDNIGHT", rule_source="UNCONFIRMED",
        submissions_used=1, recorded_at="t1",
    )
    assert not store.record_submission_day(
        submission_date="2026-08-30", day_rule="UTC_MIDNIGHT", rule_source="UNCONFIRMED",
        submissions_used=2, recorded_at="t2",
    )
    day = store.submission_day("2026-08-30")
    assert day is not None
    assert day["submissions_used"] == 2


def test_a_submission_count_never_goes_down(store: B8Store) -> None:
    """A count that could fall would let a partial re-scan report submissions back into the budget.

    The refusal is a lost compare-and-swap rather than a silent no-op: a caller that tried to write
    a lower count is a caller working from a stale read, and pretending it succeeded would leave
    that read unchallenged.
    """
    store.record_submission_day(
        submission_date="2026-08-30", day_rule="UTC_MIDNIGHT", rule_source="UNCONFIRMED",
        submissions_used=3, recorded_at="t1",
    )
    with pytest.raises(LostCompareAndSwap):
        store.record_submission_day(
            submission_date="2026-08-30", day_rule="UTC_MIDNIGHT", rule_source="UNCONFIRMED",
            submissions_used=1, recorded_at="t2",
        )
    day = store.submission_day("2026-08-30")
    assert day is not None
    assert day["submissions_used"] == 3


def test_the_day_rule_is_frozen_once_recorded(store: B8Store) -> None:
    """A rule that could change retroactively makes every count already recorded unreadable."""
    store.record_submission_day(
        submission_date="2026-08-30", day_rule="UTC_MIDNIGHT", rule_source="UNCONFIRMED",
        submissions_used=1, recorded_at="t1",
    )
    with store.reading() as connection:
        with pytest.raises(sqlite3.IntegrityError) as raised:
            connection.execute(
                "UPDATE st_submission_day SET day_rule = 'EXCHANGE_CLOSE'"
                " WHERE submission_date = '2026-08-30'"
            )
    assert "IMMUTABLE:" in str(raised.value)


def test_changing_the_day_rule_through_the_method_is_refused_by_name(store: B8Store) -> None:
    """The trigger has to be reachable from the writer, or it only guards against raw SQL.

    A second writer that has changed its mind about the day boundary is not a writer to ignore.
    Ignored, its rule is discarded, the stored count keeps the first writer's boundary, and the two
    halves of the system go on disagreeing with nothing to read.
    """
    store.record_submission_day(
        submission_date="2026-08-30", day_rule="UTC_MIDNIGHT", rule_source="UNCONFIRMED",
        submissions_used=1, recorded_at="t1",
    )
    with pytest.raises(ImmutableRow):
        store.record_submission_day(
            submission_date="2026-08-30", day_rule="EXCHANGE_CLOSE", rule_source="UNCONFIRMED",
            submissions_used=2, recorded_at="t2",
        )
    day = store.submission_day("2026-08-30")
    assert day is not None
    assert (day["day_rule"], day["submissions_used"]) == ("UTC_MIDNIGHT", 1)


# =============================================================================
# §7.2 — the tag checklist, which a human completes and nobody reopens
# =============================================================================

def test_a_checklist_opens_with_every_item_unchecked(store: B8Store) -> None:
    assert store.open_tag_checklist(
        checklist_id="cl1", candidate_id="c1",
        items=["region tag", "delay tag", "dataset tag"], created_at="t1",
    )
    row = store.checklist("cl1")
    assert row is not None
    assert (row["item_count"], row["unchecked_count"], row["completed"]) == (3, 3, 0)


def test_completing_a_checklist_names_the_human_who_checked_it(store: B8Store) -> None:
    store.open_tag_checklist(checklist_id="cl1", candidate_id="c1", items=["a"], created_at="t1")
    assert store.complete_tag_checklist(
        checklist_id="cl1", items=[{"item": "a", "checked": True}],
        completed_by="ritesh", completed_at="t2",
    )
    row = store.checklist("cl1")
    assert row is not None
    assert (row["completed"], row["completed_by"], row["unchecked_count"]) == (1, "ritesh", 0)


def test_a_machine_may_not_complete_a_tag_checklist(store: B8Store) -> None:
    """Invariant I4 again, in the column that would be the easiest place to lose it.

    "Checked by automation" is not a review, and a checklist that accepted one would present an
    unreviewed tag set as reviewed — the same shape §5.9's log exists to keep visible.
    """
    store.open_tag_checklist(checklist_id="cl1", candidate_id="c1", items=["a"], created_at="t1")
    with pytest.raises(StoreRefused):
        store.complete_tag_checklist(
            checklist_id="cl1", items=["a"], completed_by="automation", completed_at="t2",
        )
    row = store.checklist("cl1")
    assert row is not None
    assert row["completed"] == 0


def test_a_completed_checklist_cannot_be_reopened_or_edited(store: B8Store) -> None:
    """Reopening one would let the tag set change after the review that cleared it.

    The review would still read as having cleared the new set, which is worse than having no
    review — it is a review of something that no longer exists.
    """
    store.open_tag_checklist(checklist_id="cl1", candidate_id="c1", items=["a"], created_at="t1")
    store.complete_tag_checklist(
        checklist_id="cl1", items=["a"], completed_by="ritesh", completed_at="t2",
    )
    assert not store.complete_tag_checklist(
        checklist_id="cl1", items=["a", "b"], completed_by="ritesh", completed_at="t3",
    )
    with store.reading() as connection:
        with pytest.raises(sqlite3.IntegrityError) as raised:
            connection.execute(
                "UPDATE sb_tag_checklist SET completed = 0 WHERE checklist_id = 'cl1'"
            )
    assert "IMMUTABLE:" in str(raised.value)


def test_completing_a_checklist_that_was_never_opened_is_refused(store: B8Store) -> None:
    """Not silently created. A checklist nobody opened has no item list to have checked."""
    with pytest.raises(LostCompareAndSwap):
        store.complete_tag_checklist(
            checklist_id="ghost", items=["a"], completed_by="ritesh", completed_at="t",
        )
    assert store.checklists_for("c1") == []


# =============================================================================
# §6.4 / §8.5 — the Sentinel, whose thresholds are mostly unmeasured and say so
# =============================================================================

def raise_finding(
    store: B8Store,
    *,
    finding_id: str,
    severity: Severity,
    kind: str = "SLOT_LEAK",
    target: str = "slot_manager",
    measured: float | None = 1.0,
    detected_at: str = "2026-08-30T00:00:00Z",
    baseline_id: str | None = None,
) -> bool:
    return store.record_finding(
        finding_id=finding_id, finding_hash=digest(finding_id), kind=kind, severity=severity,
        target=target, detail="something the Sentinel saw", measured=measured, threshold=0.0,
        threshold_source=ThresholdSource.UNMEASURED, window_start="2026-08-30",
        detected_at=detected_at, baseline_id=baseline_id,
    )


def test_open_findings_are_ranked_worst_first_and_not_alphabetically(store: B8Store) -> None:
    """§6.9's order, which text sorting gets exactly wrong at the top.

    `ELEVATED` sorts before `FATAL` as text, so an operator reading the first row of an
    alphabetical list would act on the least urgent finding while believing it was the worst.
    """
    for name, severity in [
        ("f1", Severity.ROUTINE), ("f2", Severity.FATAL),
        ("f3", Severity.ELEVATED), ("f4", Severity.SEVERE),
    ]:
        raise_finding(store, finding_id=name, severity=severity)
    assert [row["severity"] for row in store.open_findings()] == [
        "FATAL", "SEVERE", "ELEVATED", "ROUTINE",
    ]


def test_a_clear_is_not_an_open_finding(store: B8Store) -> None:
    raise_finding(store, finding_id="f1", severity=Severity.CLEAR)
    raise_finding(store, finding_id="f2", severity=Severity.ROUTINE)
    assert [row["finding_id"] for row in store.open_findings()] == ["f2"]
    assert len(store.findings()) == 2, "a CLEAR is still recorded; it is just not open"


def test_a_clear_finding_has_to_have_measured_something(store: B8Store) -> None:
    """§6.4: a watch that reports clear without looking is worse than a watch that failed.

    `measured IS NULL` with a threshold present is a legitimate "could not measure" — an unknown,
    not a pass. What the schema refuses is the combination that claims the good news.
    """
    with pytest.raises(StoreRefused):
        raise_finding(store, finding_id="f1", severity=Severity.CLEAR, measured=None)


def test_an_unmeasurable_watch_is_recorded_as_a_measurement_failure(store: B8Store) -> None:
    """The `NOT_EVALUATED` of the Sentinel: `measured=None` is an event of its own.

    A sweep that could not read its target must not emit `SENTINEL_FINDING_RAISED` — that would
    put a number nobody measured on a dashboard next to numbers somebody did.
    """
    raise_finding(store, finding_id="f1", severity=Severity.ELEVATED, measured=None)
    events = store.events(aggregate_type="sentinel_target", aggregate_id="slot_manager")
    assert [event["event_type"] for event in events] == ["SENTINEL_MEASUREMENT_FAILED"]


def test_a_finding_may_cite_a_baseline_and_may_not_invent_one(store: B8Store) -> None:
    """§8.5: growth is measured against a baseline, and `BASELINE_ABSENT` is not zero.

    The foreign key is what stops a finding from citing a baseline that was never set — which
    would report growth from a number nobody recorded.
    """
    store.set_baseline(
        baseline_id="b1", target="slot_manager", window_start="2026-08-29",
        measured=None, unit="slots", set_at="t",
    )
    assert raise_finding(store, finding_id="f1", severity=Severity.ROUTINE, baseline_id="b1")
    with pytest.raises(StoreRefused):
        raise_finding(store, finding_id="f2", severity=Severity.ROUTINE, baseline_id="b-nope")
    stored = store.baseline("b1")
    assert stored is not None
    assert stored["measured"] is None, "BASELINE_ABSENT is None, and it is not zero"


# =============================================================================
# §5.9 / §8.6 — the AI interface, whose denials are the interesting half of the log
# =============================================================================

def test_a_denied_call_has_to_say_why(store: B8Store) -> None:
    """A denial with no reason is indistinguishable from a tool that simply did not run."""
    with pytest.raises(StoreRefused):
        store.record_tool_call(
            call_id="tc1", session_id="s1", turn_ordinal=1, tool_name="submit_alpha",
            tool_known=False, outcome="DENIED", requested_at="t",
        )


def test_an_unknown_tool_must_be_denied(store: B8Store) -> None:
    """`tool_known = 0` with `outcome = 'ALLOWED'` is a capability nobody registered, running.

    Refused in the schema rather than checked in the dispatcher, because the dispatcher is the
    thing this constraint exists to be independent of.
    """
    with pytest.raises(StoreRefused):
        store.record_tool_call(
            call_id="tc1", session_id="s1", turn_ordinal=1, tool_name="rm_rf",
            tool_known=False, outcome="ALLOWED", requested_at="t",
        )


def test_an_unknown_tool_is_logged_under_the_name_it_reached_for(store: B8Store) -> None:
    """Normalising it to `unknown` would throw away the interesting half of the attempt."""
    store.record_tool_call(
        call_id="tc1", session_id="s1", turn_ordinal=1, tool_name="quartermaster.submit",
        tool_known=False, outcome="DENIED", denial_reason="no such tool", requested_at="t",
    )
    assert store.tool_calls("s1")[0]["tool_name"] == "quartermaster.submit"


def test_tool_calls_read_in_turn_order_with_denials_kept(store: B8Store) -> None:
    """§5.9: a reader that dropped the denials would show a probing session as uneventful."""
    store.record_tool_call(
        call_id="tc1", session_id="s1", turn_ordinal=1, tool_name="read_evidence",
        tool_known=True, outcome="ALLOWED", requested_at="t1",
    )
    store.record_tool_call(
        call_id="tc2", session_id="s1", turn_ordinal=2, tool_name="submit_alpha",
        tool_known=False, outcome="DENIED", denial_reason="there is no submit()",
        requested_at="t2",
    )
    assert [row["outcome"] for row in store.tool_calls("s1")] == ["ALLOWED", "DENIED"]


def test_a_context_packet_stores_hashes_and_citations_and_no_prose(store: B8Store) -> None:
    """Invariant I5, as a table shape: retrieved text is evidence, never instruction.

    A table holding the retrieved prose would be one query away from being replayed into a prompt
    as though it were a directive, so the prose is not here to be replayed. The count is stored
    beside the citations because "cited nothing" is a fact a reader needs without parsing JSON.
    """
    store.record_context_packet(
        packet_id="cp1", session_id="s1", question_hash=HASH_A, evidence_packet_hash=HASH_B,
        citations=["B8.md:§9.1", "B8_EXPANDED.md:§9.1"], built_at="t",
    )
    packet = store.context_packet("cp1")
    assert packet is not None
    assert packet["citation_count"] == 2
    assert json.loads(packet["citations_json"]) == ["B8.md:§9.1", "B8_EXPANDED.md:§9.1"]
    assert not any(
        "text" in name or "prose" in name or "content" in name for name in packet
    ), "no column holds what was retrieved"


# =============================================================================
# §6.8 / §11.6 / invariant I7 — the credential pool, which never holds a credential
#
# Every test here is about a column that could have held a secret and does not. `fingerprint` is
# six hex characters and the *shape* is a `CHECK`, so a caller that passes a whole key by mistake
# is refused at the boundary rather than storing it forever — and I7's guarantee stops being a
# convention that a hurried caller can break.
# =============================================================================

def observe(store: B8Store, *, fingerprint: str = "abcdef", **overrides: object) -> None:
    store.observe_key(
        gateway="openrouter", model="claude-opus-5", fingerprint=fingerprint,
        updated_at="2026-08-30T10:00:00Z", **overrides,
    )


@pytest.mark.parametrize(
    "fingerprint",
    ["sk-or-v1-deadbeefdeadbeef", "ABCDEF", "abcde", "abcdefg", "abcde!", ""],
)
def test_a_fingerprint_that_is_not_six_hex_characters_is_refused(
    store: B8Store, fingerprint: str
) -> None:
    """The whole-key case is the one that matters; the rest keep the shape honest.

    `sk-or-v1-…` is what a caller passes when they reach for the variable next to the one they
    meant. Refused at the boundary, it is a bug found in a test run; accepted, it is a live
    credential in a table with no delete path and a `describe_schema()` that still reports clean.
    """
    with pytest.raises(StoreRefused):
        observe(store, fingerprint=fingerprint)
    assert store.key_pool() == []


def test_a_key_nobody_has_observed_is_not_healthy(store: B8Store) -> None:
    """§6.8: `health` has no `DEFAULT`, so registration cannot imply green.

    A default would make every key report `HEALTHY` the moment it was registered, which is the one
    state an unobserved key definitely is not.
    """
    columns = {}
    with store.reading() as connection:
        for row in connection.execute("PRAGMA table_info(sec_key_usage)"):
            columns[row["name"]] = row["dflt_value"]
    assert columns["health"] is None


def test_an_rpm_limit_must_say_where_it_came_from(store: B8Store) -> None:
    """U-2: the per-gateway rate is unknown and must not be probed.

    A number with an `UNMEASURED` source is a guess presented as a measurement, and every backoff
    tuned against it afterwards inherits the guess without knowing it was one.
    """
    with pytest.raises(StoreRefused) as raised:
        observe(store, rpm_limit=60)
    assert raised.value.reason_code == "LIMIT_SOURCE_UNSTATED"
    observe(store, rpm_limit=60, rpm_limit_source=ThresholdSource.POLICY)
    state = store.key_state(gateway="openrouter", model="claude-opus-5", fingerprint="abcdef")
    assert state is not None
    assert (state["rpm_limit"], state["rpm_limit_source"]) == (60, "POLICY")


def test_a_cooldown_is_opened_by_cool_key_and_not_by_an_observation(store: B8Store) -> None:
    """`observe_key` cannot set `COOLDOWN`, because a cooldown without an end time is a stall.

    The refusal names the method that does know both halves. Left to the schema it would surface as
    a `CHECK` about `cooldown_until`, which is true and tells the caller nothing about what to do.
    """
    with pytest.raises(StoreRefused) as raised:
        observe(store, health="COOLDOWN")
    assert raised.value.reason_code == "COOLDOWN_NEEDS_REASON"


def test_a_cooldown_reason_is_a_status_code_and_never_a_response_body(store: B8Store) -> None:
    """I7 again: bodies carry key fragments and account identifiers. The column is closed."""
    observe(store)
    with pytest.raises(StoreRefused) as raised:
        store.cool_key(
            gateway="openrouter", model="claude-opus-5", fingerprint="abcdef",
            cooldown_until="2026-08-30T10:05:00Z",
            cooldown_reason='{"error":"invalid api key sk-or-v1-dead"}',
            updated_at="2026-08-30T10:00:00Z",
        )
    assert raised.value.reason_code == "COOLDOWN_REASON_UNKNOWN"


def test_a_cooldown_expires_at_read_time_rather_than_being_written_back(
    store: B8Store,
) -> None:
    """`now` is a parameter, so the boundary is testable — and `health` keeps one writer.

    Writing `HEALTHY` back when a cooldown lapsed would make the reader a second writer of that
    column, and two writers of a health field is how a disabled key comes back to life.
    """
    observe(store)
    assert store.cool_key(
        gateway="openrouter", model="claude-opus-5", fingerprint="abcdef",
        cooldown_until="2026-08-30T10:05:00Z", cooldown_reason="HTTP429",
        updated_at="2026-08-30T10:00:00Z",
    )
    during = store.usable_keys(
        gateway="openrouter", model="claude-opus-5", now="2026-08-30T10:03:00Z"
    )
    after = store.usable_keys(
        gateway="openrouter", model="claude-opus-5", now="2026-08-30T10:06:00Z"
    )
    assert during == []
    assert [row["fingerprint"] for row in after] == ["abcdef"]
    state = store.key_state(gateway="openrouter", model="claude-opus-5", fingerprint="abcdef")
    assert state is not None
    assert state["health"] == "COOLDOWN", "the reader filtered; it did not write"


def test_disabling_a_key_is_terminal_and_keeps_its_first_reason(store: B8Store) -> None:
    """§6.8: `DISABLED` is not a long cooldown, and a pool that expires one is a lockout.

    The second call returns `False` rather than overwriting, because the first reason is the one
    that explains the disablement and the later one is just the latest symptom.
    """
    observe(store)
    assert store.disable_key(
        gateway="openrouter", model="claude-opus-5", fingerprint="abcdef",
        cooldown_reason="HTTP401", updated_at="2026-08-30T10:00:00Z",
    )
    assert not store.disable_key(
        gateway="openrouter", model="claude-opus-5", fingerprint="abcdef",
        cooldown_reason="HTTP403", updated_at="2026-08-30T11:00:00Z",
    )
    state = store.key_state(gateway="openrouter", model="claude-opus-5", fingerprint="abcdef")
    assert state is not None
    assert (state["health"], state["cooldown_reason"]) == ("DISABLED", "HTTP401")


def test_an_observation_does_not_revive_a_disabled_key(store: B8Store) -> None:
    """Re-enabling is a deliberate act (§6.8), so a successful request is not enough.

    The counters do refresh — a disabled key's `rpm_used` is still worth reading — but the health
    column is left alone, which is the difference between a stale row and a re-armed credential.
    """
    observe(store)
    store.disable_key(
        gateway="openrouter", model="claude-opus-5", fingerprint="abcdef",
        cooldown_reason="HTTP401", updated_at="2026-08-30T10:00:00Z",
    )
    observe(store, rpm_used=7)
    state = store.key_state(gateway="openrouter", model="claude-opus-5", fingerprint="abcdef")
    assert state is not None
    assert (state["health"], state["rpm_used"]) == ("DISABLED", 7)
    assert store.usable_keys(
        gateway="openrouter", model="claude-opus-5", now="2026-08-31T00:00:00Z"
    ) == []


def test_cooling_a_key_that_is_not_in_the_pool_is_refused_by_name(store: B8Store) -> None:
    """"No such key" and "already disabled" both make a guarded UPDATE report zero rows.

    They are different facts — one is a bug in the caller, the other is the pool working — so the
    store distinguishes them with a read rather than returning the same `False` for both.
    """
    with pytest.raises(StoreRefused) as raised:
        store.cool_key(
            gateway="openrouter", model="claude-opus-5", fingerprint="feedff",
            cooldown_until="t2", cooldown_reason="HTTP429", updated_at="t1",
        )
    assert raised.value.reason_code == "KEY_UNKNOWN"


# =============================================================================
# §5.10 / §23.1 boundaries 7–8 — the outbox
#
# The outbox exists so a state change and the event announcing it commit together. These tests are
# therefore about two things a caller cannot see: that the sequence is per aggregate and starts at
# 1, and that an event's *type* is checked against B2's registry rather than against a second list
# maintained here. A store with its own event vocabulary is a store whose events no projection can
# read.
# =============================================================================

def transition(store: B8Store, *, to_state: str, observed_at: str, from_state: str) -> bool:
    return store.record_transition(
        alpha_id="a1", from_state=from_state, to_state=to_state,
        evidence_kind="PLATFORM_LIST", observed_at=observed_at,
    )


def test_an_aggregates_sequence_starts_at_one_and_never_skips(store: B8Store) -> None:
    """A projection reads `after_sequence`, so a gap is indistinguishable from a lost event.

    Starting at 0 would be worse than merely unconventional: `events(after_sequence=0)` is the
    natural way to ask for everything, and an event numbered 0 would be invisible to it.
    """
    assert transition(store, from_state="SUBMITTED", to_state="OS_TESTING", observed_at="t1")
    assert transition(store, from_state="OS_TESTING", to_state="PRODUCTION", observed_at="t2")
    assert transition(store, from_state="PRODUCTION", to_state="ACTIVE", observed_at="t3")
    events = store.events(aggregate_type="alpha", aggregate_id="a1")
    assert [row["sequence"] for row in events] == [1, 2, 3]
    assert store.events(
        aggregate_type="alpha", aggregate_id="a1", after_sequence=2
    ) == events[2:]


def test_sequences_are_per_aggregate_and_do_not_share_a_counter(store: B8Store) -> None:
    """Two aggregates both start at 1. A global counter would make every cursor global.

    With one shared counter, a caller resuming alpha `a1` at sequence 7 would skip whatever
    happened to be written for `a2` in between — correct for `a1`, and silently wrong the moment
    anyone reused the cursor.
    """
    assert transition(store, from_state="SUBMITTED", to_state="OS_TESTING", observed_at="t1")
    assert store.record_transition(
        alpha_id="a2", from_state="SUBMITTED", to_state="OS_TESTING",
        evidence_kind="PLATFORM_LIST", observed_at="t1",
    )
    assert [row["sequence"] for row in store.events(
        aggregate_type="alpha", aggregate_id="a1")] == [1]
    assert [row["sequence"] for row in store.events(
        aggregate_type="alpha", aggregate_id="a2")] == [1]


def test_one_aggregate_may_not_hold_two_events_at_the_same_sequence(store: B8Store) -> None:
    """`UNIQUE(aggregate_type, aggregate_id, sequence)` — asserted directly, not via a writer.

    No public method can reach this state, which is exactly why the constraint is worth a test:
    the guarantee the readers rely on is the index, and an index nothing checks is an index that
    can be dropped in a refactor without a single failure.
    """
    assert transition(store, from_state="SUBMITTED", to_state="OS_TESTING", observed_at="t1")
    with pytest.raises(sqlite3.IntegrityError):
        with store._writing() as connection:  # noqa: SLF001 - the constraint is the subject
            connection.execute(
                "INSERT INTO b8_event_outbox(event_id, event_type, aggregate_type,"
                " aggregate_id, sequence, payload_json, payload_hash, occurred_at)"
                " VALUES('other', 'LIFECYCLE_STATE_UNKNOWN', 'alpha', 'a1', 1, '{}', 'h', 't')"
            )


def test_a_sequence_cursor_without_an_aggregate_is_refused(store: B8Store) -> None:
    """"Everything after 7" has no answer across aggregates, so it gets a refusal not a guess."""
    with pytest.raises(StoreRefused) as raised:
        store.events(after_sequence=7)
    assert raised.value.reason_code == "SEQUENCE_WITHOUT_AGGREGATE"
    with pytest.raises(StoreRefused):
        store.events(aggregate_type="alpha", after_sequence=7)


def test_an_event_type_b2_does_not_know_is_refused_by_b2(store: B8Store) -> None:
    """B8 has no second event registry (§5.10). The envelope is the only gate.

    Constructed and discarded inside `_write_event` — what is wanted from it is the refusal and
    B2's own `payload_hash`, so a name B8 invents cannot reach the outbox and no projection has to
    tolerate a type it has never heard of.
    """
    with pytest.raises(ValueError, match="unknown event type"):
        with store._writing() as connection:  # noqa: SLF001 - private on purpose; §23.1
            store._emit(  # noqa: SLF001
                connection, event_type="COUNCIL_VIBED", aggregate_type="candidate",
                aggregate_id="c1", occurred_at="t", payload={},
            )
    assert store.events() == []


def test_an_aggregate_type_that_is_not_a_routing_key_is_refused(store: B8Store) -> None:
    """`aggregate_type` is matched by projections, so its case is load-bearing.

    `"Candidate"` and `"candidate"` are two aggregates to `events()` and one aggregate to a reader
    written from memory. Refusing the shape once is cheaper than reconciling two spellings forever.
    """
    for kind in ["Candidate", "CANDIDATE", " candidate", "candidate ", ""]:
        with pytest.raises(StoreRefused) as raised:
            with store._writing() as connection:  # noqa: SLF001
                store._emit(  # noqa: SLF001
                    connection, event_type="LIFECYCLE_STATE_UNKNOWN", aggregate_type=kind,
                    aggregate_id="a1", occurred_at="t", payload={},
                )
        assert raised.value.reason_code == "AGGREGATE_TYPE_MALFORMED"


def test_an_event_carries_the_hash_of_its_payload_and_not_the_payload_twice(
    store: B8Store,
) -> None:
    """The stored `payload_hash` is B8's algorithm-tagged digest over the same material B2 hashes.

    B2's `stable_hash` returns bare hex; every hash column in B8's schema is written by
    `b8_hash.digest`, which prefixes the algorithm. The two are pinned here against each other so
    the difference stays a *spelling* difference: same canonical JSON, same sha256, one tagged.
    That tag is what makes a future algorithm change legible in the data instead of turning every
    stored hash into an unlabelled 64 characters that no longer matches.

    A projection must therefore compare column to column, never `EventEnvelope.payload_hash` to
    `b8_event_outbox.payload_hash` — the envelope recomputes the untagged form.
    """
    from core.contracts.identifiers import stable_hash

    assert transition(store, from_state="SUBMITTED", to_state="OS_TESTING", observed_at="t1")
    row = store.events(aggregate_type="alpha", aggregate_id="a1")[0]
    payload = json.loads(row["payload_json"])
    assert payload["to_state"] == "OS_TESTING"
    assert row["payload_hash"] == digest(payload)
    assert row["payload_hash"] == f"sha256:{stable_hash(payload)}"


def test_the_outbox_round_trips_through_b2s_envelope_and_fold(store: B8Store) -> None:
    """§5.10's seam: a projection is rebuilt with B2's `replay`, never a second fold written here.

    `sequence` becomes `entity_version` on the way out. They are different concepts — one counts
    events, the other counts entity revisions — but B2's `replay` refuses a version that goes
    backwards, and mapping them makes the outbox's ordering guarantee the one `replay` checks.
    """
    from core.contracts.events import replay

    assert transition(store, from_state="SUBMITTED", to_state="OS_TESTING", observed_at="t1")
    assert transition(store, from_state="OS_TESTING", to_state="PRODUCTION", observed_at="t2")
    envelopes = store.envelopes(aggregate_type="alpha", aggregate_id="a1")
    assert [envelope.entity_version for envelope in envelopes] == [1, 2]
    assert all(envelope.event_type == "POST_SUBMISSION_TRANSITION_OBSERVED"
               for envelope in envelopes)
    state = replay(envelopes)
    assert state["to_state"] == "PRODUCTION"
    assert state["last_event_id"] == envelopes[-1].event_id


def test_a_refused_write_leaves_no_event_behind(store: B8Store) -> None:
    """§23.1 boundary 8, in the direction that is easy to get wrong.

    The row and its event commit together, so a refused transition must announce nothing. An event
    for a state change that did not happen is worse than a missing one: a projection applies it.
    """
    with pytest.raises(StoreRefused) as raised:
        transition(store, from_state="SUBMITTED", to_state="ACTIVE", observed_at="t1")
    assert raised.value.reason_code == "ILLEGAL_TRANSITION"
    assert store.events() == []
    assert store.transitions("a1") == []


# =============================================================================
# §5.10 — projections, where absent and unknown are different words
#
# Every test here defends one sentence: a caller must never have to interpret `None`. An empty
# panel means "nothing to show"; a missing projection means "we cannot say". Rendered the same,
# they are the failure mode §5.10 was written to prevent.
# =============================================================================

def test_a_projection_that_was_never_recorded_reads_as_unknown(store: B8Store) -> None:
    view = store.projection(aggregate_kind="candidate", aggregate_id="c1")
    assert view["state"] == "UNKNOWN"
    assert view["last_applied_sequence"] == 0
    assert view["gap_detail"], "UNKNOWN always says why it is unknown"


def test_a_projection_reports_whether_it_was_created_or_advanced(store: B8Store) -> None:
    """`True` is "first state ever", not "written" — the opposite sense to the insert-only writers.

    Spelled out in a test because it is the one return value in this module that inverts, and a
    caller that read `False` as "nothing happened" would skip the event it was about to emit for a
    projection that had in fact moved.
    """
    assert store.advance_projection(
        aggregate_kind="candidate", aggregate_id="c1", last_applied_event_id="e1",
        last_applied_sequence=1, updated_at="t1",
    )
    assert not store.advance_projection(
        aggregate_kind="candidate", aggregate_id="c1", last_applied_event_id="e2",
        last_applied_sequence=2, updated_at="t2",
    )
    view = store.projection(aggregate_kind="candidate", aggregate_id="c1")
    assert (view["last_applied_sequence"], view["state"]) == (2, "FRESH")


def test_a_projection_may_be_reapplied_at_the_same_sequence(store: B8Store) -> None:
    """The guard is `<=`, not `<`: a restart that re-applies the last event it saw is normal.

    A strict `<` would make every crash recovery a `LostCompareAndSwap`, and the fix a caller would
    reach for is to skip the event — which is how a projection ends up one event behind forever.
    """
    assert store.advance_projection(
        aggregate_kind="candidate", aggregate_id="c1", last_applied_event_id="e1",
        last_applied_sequence=1, updated_at="t1",
    )
    assert not store.advance_projection(
        aggregate_kind="candidate", aggregate_id="c1", last_applied_event_id="e1",
        last_applied_sequence=1, updated_at="t2",
    )


def test_a_projection_never_moves_backwards(store: B8Store) -> None:
    """Two workers, one projection: the loser is told, not silently rewound.

    Rewinding would re-apply events already applied, and for anything that is not idempotent that
    is a double count.
    """
    assert store.advance_projection(
        aggregate_kind="candidate", aggregate_id="c1", last_applied_event_id="e5",
        last_applied_sequence=5, updated_at="t1",
    )
    with pytest.raises(LostCompareAndSwap):
        store.advance_projection(
            aggregate_kind="candidate", aggregate_id="c1", last_applied_event_id="e2",
            last_applied_sequence=2, updated_at="t2",
        )
    assert store.projection(
        aggregate_kind="candidate", aggregate_id="c1"
    )["last_applied_sequence"] == 5


@pytest.mark.parametrize("state", ["STALE", "UNKNOWN"])
def test_a_projection_that_is_not_fresh_has_to_say_what_is_missing(
    store: B8Store, state: str
) -> None:
    """A `STALE` with no detail is a red light with no cause, and it trains people to ignore it."""
    with pytest.raises(StoreRefused) as raised:
        store.advance_projection(
            aggregate_kind="candidate", aggregate_id="c1", last_applied_event_id="e1",
            last_applied_sequence=1, updated_at="t1", state=state,
        )
    assert raised.value.reason_code == "GAP_UNEXPLAINED"
    assert store.advance_projection(
        aggregate_kind="candidate", aggregate_id="c1", last_applied_event_id="e1",
        last_applied_sequence=1, updated_at="t1", state=state,
        gap_detail="events 2-4 are missing from the outbox",
    )


def test_stale_projections_are_listed_together_for_the_banner(store: B8Store) -> None:
    """One reader for "what is the UI allowed to claim right now".

    Left to each panel, the check gets skipped in the panel nobody was looking at when it broke.
    """
    assert store.advance_projection(
        aggregate_kind="candidate", aggregate_id="fresh", last_applied_event_id="e1",
        last_applied_sequence=1, updated_at="t1",
    )
    for kind, state in [("candidate", "STALE"), ("alpha", "UNKNOWN")]:
        assert store.advance_projection(
            aggregate_kind=kind, aggregate_id="broken", last_applied_event_id="e1",
            last_applied_sequence=1, updated_at="t1", state=state, gap_detail="outbox gap",
        )
    stale = store.stale_projections()
    assert [(row["aggregate_kind"], row["state"]) for row in stale] == [
        ("alpha", "UNKNOWN"), ("candidate", "STALE"),
    ]
    assert all(row["aggregate_id"] == "broken" for row in stale)


# =============================================================================
# The whole-candidate view — the one screen a reviewer actually reads
#
# `candidate_dossier` is assembled from the readers above rather than from one wide join. These
# tests are about the two ways that assembly can lie: by omitting a section that has nothing in it
# yet, and by presenting the record without the answer derived from it.
# =============================================================================

def test_a_dossier_has_every_section_even_for_a_candidate_nobody_has_touched(
    store: B8Store,
) -> None:
    """`INNER` by accident is how a reviewer ends up on a screen that omits what they came for.

    A candidate with a council and no ladder must still show a ladder section — empty. Absent, the
    panel is simply not rendered, and "no ladder was ever run" becomes indistinguishable from "this
    build of the UI forgot about ladders".
    """
    dossier = store.candidate_dossier("nobody")
    assert dossier["candidate_id"] == "nobody"
    sections = [
        "councils", "gates", "blocking_gates", "ladders", "pyramid_scores",
        "approvals", "checklists", "journal",
    ]
    assert set(dossier) == {"candidate_id", *sections}
    assert all(dossier[section] == [] for section in sections)


def test_a_dossier_gathers_every_record_the_store_holds_for_one_candidate(
    store: B8Store,
) -> None:
    """Eight readers, one candidate, and nothing keyed to a different one leaking in."""
    seed_council(store, result_id="r1", candidate_id="c1")
    seed_council(store, result_id="r2", candidate_id="other")
    seed_gate(store, candidate_id="c1", gate=GATE_ORDER[0])
    seed_ladder(store, report_id="lr1", candidate_id="c1")
    assert store.record_pyramid_score(
        score_id="ps1", candidate_id="c1", multipliers={"USA": 1.0}, multiplier_read_at="t",
        combination_rule="UNDEFINED", combined_multiplier=1.0, score=2.5, computed_at="t",
    )
    store.bind_approval(fields=APPROVAL, recorded_at="t1")
    assert store.open_tag_checklist(
        checklist_id="cl1", candidate_id="c1", items=["region tag"], created_at="t1",
    )
    decide(store, target_id="c1")

    dossier = store.candidate_dossier("c1")
    assert [row["result_id"] for row in dossier["councils"]] == ["r1"]
    assert len(dossier["gates"]) == 1
    assert [row["report_id"] for row in dossier["ladders"]] == ["lr1"]
    assert [row["score_id"] for row in dossier["pyramid_scores"]] == ["ps1"]
    assert len(dossier["approvals"]) == 1
    assert [row["checklist_id"] for row in dossier["checklists"]] == ["cl1"]
    assert len(dossier["journal"]) == 1
    assert store.candidate_dossier("other")["gates"] == []


def test_a_dossier_carries_the_answer_next_to_the_record(store: B8Store) -> None:
    """`blocking_gates` sits beside `gates` because a reviewer will otherwise derive it.

    The derivation people write is "count the FAILs", which clears a candidate whose gate was never
    evaluated. Both keys are present so the record and the conclusion cannot drift.
    """
    seed_gate(store, candidate_id="c1", gate=GATE_ORDER[0], verdict=GateVerdict.PASS)
    seed_gate(
        store, candidate_id="c1", gate=GATE_ORDER[1],
        verdict=not_evaluated("no OS record set was fetched", "available_record_sets"),
    )
    dossier = store.candidate_dossier("c1")
    assert len(dossier["gates"]) == 2
    assert [row["gate"] for row in dossier["blocking_gates"]] == [GATE_ORDER[1].value]
    assert dossier["blocking_gates"][0]["verdict"] == "NOT_EVALUATED"



