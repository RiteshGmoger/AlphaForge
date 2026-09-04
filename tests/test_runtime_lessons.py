"""`core/runtime/lessons.py` — the lessons ledger's caller, and the one thing it may write.

`core/lessons/` was a finished package with no production caller: a WAL-mode ledger with
append-only triggers, a seven-member category enum, a `CHECK` constraint and a fenced recall path,
imported outside itself by exactly one test module. These tests hold two lines at once.

The first is that it is now called: `build_runtime` puts a `LessonsLedger` on the runtime, in the
governance database rather than an eighth file, and the controller writes to it after the council is
recorded.

The second, and the one with teeth, is **what it refuses to write.** An advisory seat that
disagreed with a gate has not made a mistake, and a deterministic seat that had no input to reason
from has not made one either — `missing_input_worker` emits ``"no position: ..."``, the same prefix
the model parser uses, so the naive check files a novelty-less `devils_advocate` as a model breaking
a contract it was never asked to hold. Every negative case below is a row that must not exist.
"""

from __future__ import annotations

import sqlite3
import types

import pytest

from core.council.contracts import SeatOutcome, SeatStatus, SeatTier, SeatVerdict
from core.runtime.council_plan import (
    MODEL_VERDICTS,
    SEAT_SYSTEM_PROMPTS,
    _opinion_from_model,
    missing_input_worker,
)
from core.runtime.controller import Controller
from core.runtime.lessons import (
    AGENT_VERSION,
    EXCERPT_CHARS,
    OFF_TABLE_INFIX,
    SCHEMA_FINDING,
    SEVERITY,
    AdvisoryFault,
    lessons_ledger,
    prompt_config_version,
    record_advisory_faults,
    schema_fault,
)
from core.runtime.wiring import DB_NAMES, build_runtime

PACKET_HASH = "p" * 64


class _Endpoint:
    """A chain link that carries a credential, so a test can prove none of it reaches a row."""

    provider = "openrouter"
    model = "some-model"
    base_url = "https://gateway.example/v1"
    api_key = "sk-do-not-copy-me-anywhere"


class _Chain:
    last_endpoint = _Endpoint()


def _seat(name, *, tier=SeatTier.C, binding=False, status=SeatStatus.COMPLETED, **kw):
    return SeatOutcome(
        seat_name=name, tier=tier, binding=binding, status=status, packet_hash=PACKET_HASH, **kw
    )


def _from_model(name, raw, *, tier=SeatTier.C):
    """A `SeatOutcome` built the way the council builds one: through the real parser."""
    opinion = _opinion_from_model(raw, chain=_Chain())
    return _seat(
        name,
        tier=tier,
        verdict=opinion.verdict,
        model_link=opinion.model_link,
        reason=opinion.reason,
        findings=opinion.findings,
    )


def _deterministic(name, what, *, tier=SeatTier.S, binding=False):
    """What `missing_input_worker` actually produces — no model, and no `model_link`."""
    opinion = missing_input_worker(what)(None, PACKET_HASH)
    return _seat(
        name,
        tier=tier,
        binding=binding,
        verdict=opinion.verdict,
        reason=opinion.reason,
        findings=opinion.findings,
    )


# =============================================================================
# The package is called at all
# =============================================================================


def test_build_runtime_puts_a_real_ledger_on_the_runtime(tmp_path):
    """The gap this module closes: `core/lessons/` had no caller outside `tests/`.

    Asserted against the class name rather than a truthiness check, because the failure this guards
    is a composition root that quietly left the field ``None`` and a controller that then wrote every
    proved mistake to nowhere.
    """
    runtime = build_runtime(root=tmp_path)
    assert runtime.lessons is not None
    assert type(runtime.lessons).__name__ == "LessonsLedger"
    assert runtime.lessons.history() == []


def test_the_rows_live_in_the_governance_database_and_there_is_no_eighth_file(tmp_path):
    """`RuntimePaths` publishes seven names and every one is read from outside this package.

    An eighth would be a schema change to a written contract, and `LessonsLedger._migrate` is
    `CREATE TABLE IF NOT EXISTS` plus two triggers — it composes into a file B5 already owns without
    rewriting a row of it.
    """
    runtime = build_runtime(root=tmp_path)
    assert str(runtime.lessons.db_path) == str(runtime.paths.governance)
    assert len(DB_NAMES) == 7
    assert "lessons" not in DB_NAMES
    with sqlite3.connect(runtime.paths.governance) as connection:
        tables = {
            row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
    assert "agent_mistakes" in tables


def test_a_ledger_that_cannot_be_opened_is_reported_by_absence_and_never_by_raising(tmp_path):
    """A composition root that could not open a ledger of past mistakes still has a system."""
    directory = tmp_path / "not-a-file"
    directory.mkdir()
    assert lessons_ledger(directory) is None


# =============================================================================
# What counts as a fault — the two the parser proves
# =============================================================================


def test_an_answer_that_is_not_json_is_a_schema_fault():
    """The first of `_opinion_from_model`'s two shape failures, built by that function itself."""
    fault = schema_fault(_from_model("critic", "here is some prose, not JSON"))
    assert isinstance(fault, AdvisoryFault)
    assert fault.seat_name == "critic"
    assert fault.truth == "the seat's answer was not a JSON object; a verdict was never read from it"
    assert fault.witness == "core.runtime.council_plan._opinion_from_model"


def test_a_verdict_outside_the_declared_table_is_a_schema_fault():
    """The second. `MODEL_VERDICTS` has no `APPROVE`, and nothing is coerced to the nearest member."""
    outcome = _from_model("explainer", '{"verdict": "APPROVE", "reason": "looks fine"}')
    fault = schema_fault(outcome)
    assert fault is not None
    assert fault.truth.startswith("the seat named a verdict outside the declared table")
    assert OFF_TABLE_INFIX in outcome.reason
    assert "APPROVE" not in MODEL_VERDICTS


def test_the_off_table_sentence_is_rebuilt_from_the_verdict_table_not_pattern_matched():
    """A stale verdict list must not match, so the check fails closed if that sentence changes.

    A missed row is a missed note; a loose match files a deterministic seat's honest ``UNDECIDED``
    as a model's contract breach, which is a fabricated mistake in a durable ledger.
    """
    stale = _seat(
        "critic",
        verdict=SeatVerdict.UNDECIDED,
        model_link="openrouter:some-model",
        reason=f"no position: APPROVE{OFF_TABLE_INFIX}YES, NO, MAYBE",
        findings=(),
    )
    assert schema_fault(stale) is None


def test_an_honest_undecided_is_not_a_fault():
    """`UNDECIDED` is the load-bearing member: "I read it and it does not settle the question"."""
    outcome = _from_model("second_opinion", '{"verdict": "UNDECIDED", "reason": "two absent"}')
    assert outcome.verdict is SeatVerdict.UNDECIDED
    assert schema_fault(outcome) is None


# =============================================================================
# What must never become a fault
# =============================================================================


def test_a_deterministic_seat_with_no_input_is_never_recorded_as_a_models_mistake():
    """The defect this module was written around, named.

    `missing_input_worker` emits ``f"no position: {what}"`` — the same prefix the model parser uses —
    for a seat whose deterministic input was never computed. `devils_advocate` gets one whenever no
    novelty facts were assembled. Matching the prefix alone files that as a model breaking a contract,
    with ``model_identity`` empty because no model was ever called. The named model is what separates
    the two, and every deterministic worker in `council_plan` leaves `model_link` unset.
    """
    outcome = _deterministic("devils_advocate", "no novelty facts were assembled")
    assert outcome.reason.startswith("no position: ")
    assert outcome.model_link is None
    assert schema_fault(outcome) is None


def test_a_binding_seat_is_never_recorded_even_carrying_the_witness_finding():
    """I1 closes binding seats to models, so a fault there would be this repository's own bug.

    Checked ahead of the model condition rather than relying on it: `SeatOutcome.__post_init__`
    already refuses a binding seat that names a model, and a ledger of *model* mistakes should not
    depend on a second class's invariant to stay honest.
    """
    outcome = _seat(
        "skeptic",
        tier=SeatTier.D,
        binding=True,
        verdict=SeatVerdict.UNDECIDED,
        reason="no position: the envelope was never computed",
        findings=(SCHEMA_FINDING,),
    )
    assert schema_fault(outcome) is None


@pytest.mark.parametrize("status", [SeatStatus.FAILED, SeatStatus.TIMEOUT, SeatStatus.SKIPPED_DISABLED])
def test_a_seat_that_did_not_complete_produced_no_answer_to_be_ill_shaped(status):
    """`FAILED` is "I could not read it" and it already carries its own reason (SILENT_FAILURE)."""
    outcome = _seat("critic", status=status, reason="every configured endpoint refused")
    assert schema_fault(outcome) is None


@pytest.mark.parametrize("verdict", [SeatVerdict.SUPPORT, SeatVerdict.CONCERN, SeatVerdict.OBJECT])
def test_a_seat_that_reached_a_position_is_not_a_schema_fault_however_wrong_it_was(verdict):
    """B8 §8: preserve disagreement rather than average it into false certainty.

    A seat that says `SUPPORT` about a candidate a gate later fails disagreed with the gate. Filing
    that as a mistake would manufacture negative knowledge at scale — every `FAIL` would indict every
    seat that did not predict it — and the deterministic gate already wins on its own.
    """
    outcome = _seat(
        "critic",
        verdict=verdict,
        model_link="openrouter:some-model",
        reason="the evidence supports proceeding",
        findings=("sharpe is above the rung",),
    )
    assert schema_fault(outcome) is None


# =============================================================================
# The row that gets written
# =============================================================================


def test_the_row_carries_the_category_the_ledgers_check_constraint_accepts(tmp_path):
    """`agent_mistakes` has ``CHECK(category IN (...))``, so a wrong category is an `IntegrityError`."""
    runtime = build_runtime(root=tmp_path)
    faults = record_advisory_faults(
        runtime.lessons, [_from_model("critic", "prose")], packet_hash=PACKET_HASH
    )
    assert [fault.seat_name for fault in faults] == ["critic"]
    rows = runtime.lessons.history()
    assert len(rows) == 1
    row = rows[0]
    assert row.category == "SCHEMA"
    assert row.severity == SEVERITY
    assert row.agent_name == "critic"
    assert row.agent_version == AGENT_VERSION
    assert row.evidence_packet_hash == PACKET_HASH
    assert row.who_caught_it == "core.runtime.council_plan._opinion_from_model"


def test_no_credential_reaches_a_row(tmp_path):
    """The endpoint object carries an `api_key`; `model_link` is ``provider:model`` and nothing else.

    `base_url` is excluded too, by `council_plan._model_link` — a gateway URL is where an embedded key
    ends up. Asserted over every stored value rather than over the one field, because the interesting
    leak is the one that arrives in prose the model wrote.
    """
    runtime = build_runtime(root=tmp_path)
    record_advisory_faults(
        runtime.lessons, [_from_model("critic", "prose")], packet_hash=PACKET_HASH
    )
    row = runtime.lessons.history()[0]
    assert row.model_identity == "openrouter:some-model"
    assert row.provider == "openrouter"
    stored = " ".join(str(value) for value in row.__dict__.values())
    assert _Endpoint.api_key not in stored
    assert "sk-" not in stored
    assert _Endpoint.base_url not in stored


def test_the_rows_are_append_only(tmp_path):
    """Two triggers, and they are the reason a mistake cannot be tidied away later."""
    runtime = build_runtime(root=tmp_path)
    record_advisory_faults(
        runtime.lessons, [_from_model("critic", "prose")], packet_hash=PACKET_HASH
    )
    with sqlite3.connect(runtime.paths.governance) as connection:
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("UPDATE agent_mistakes SET severity = 'NONE'")
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("DELETE FROM agent_mistakes")


def test_the_ledger_is_told_the_evidence_is_deterministic_because_the_witness_is_a_parser():
    """`LessonsLedger.record` silently drops any row without both flags, returning ``None``.

    Passed as literals because they are true as a matter of code path, and asserted here so a later
    edit cannot leave the call site writing rows the ledger discards without a sound.
    """
    seen = []

    class _Ledger:
        def record(self, **kwargs):
            seen.append(kwargs)
            return "id"

    record_advisory_faults(_Ledger(), [_from_model("critic", "prose")], packet_hash=PACKET_HASH)
    assert len(seen) == 1
    assert seen[0]["deterministic_evidence"] is True
    assert seen[0]["disagreement_source"] == "deterministic"


def test_the_quoted_answer_is_capped():
    """A model's prose does not get to define the size of a stored row."""
    fault = schema_fault(_from_model("critic", "x" * 5000))
    assert fault is not None
    assert len(fault.claimed) <= EXCERPT_CHARS


def test_a_missing_ledger_costs_the_note_and_not_the_research():
    """The caller is a fold over a council that already succeeded; it is a bystander."""
    faults = record_advisory_faults(None, [_from_model("critic", "prose")], packet_hash=PACKET_HASH)
    assert [fault.seat_name for fault in faults] == ["critic"]


def test_a_ledger_that_raises_does_not_propagate():
    """Same reason. A write that failed must not turn a recorded council into a lost one."""

    class _Broken:
        def record(self, **kwargs):
            raise sqlite3.OperationalError("database is locked")

    faults = record_advisory_faults(
        _Broken(), [_from_model("critic", "prose")], packet_hash=PACKET_HASH
    )
    assert [fault.seat_name for fault in faults] == ["critic"]





