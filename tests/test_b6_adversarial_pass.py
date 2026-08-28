"""`B6_EXPANDED.md` §35.1 — the mandated adversarial pass, as ten experiments.

§35.1 lists ten things a reviewer must *try to do* and fail at, "written up with evidence".
A prose write-up alone decays: it describes a build that no longer exists the moment someone
edits the funnel. So each of the ten attempts is a test here, and the write-up in
`docs/backend/B6_ADVERSARIAL_PASS.md` cites these node ids rather than restating them.

The shape of every test is the same, because §34's preamble demands it: **perform the
misuse**, then assert the specific refusal. None of these assert that a guard exists. Each
one drives the guard and reads what came back.

Independence caveat, recorded because §35.1 asks for "a reviewer who did not write the
code": the author of this file previously edited `core/fields/catalogue.py`,
`core/fields/funnel.py`, `core/fields/paging.py` and `core/scouts/semantic_screener.py`.
Attempts 1, 3, 4 and 5 therefore probe code this reviewer has touched, and that is a real
limit on the strength of those four results. Attempts 2, 6, 7, 8, 9 and 10 land on schema
triggers, the CSV cache, the usage monitor and the module graph, none of which this reviewer
wrote. The mitigation applied throughout is that every attempt is an *executed* misuse whose
refusal is observed, not a reading of the code that was edited.
"""
from __future__ import annotations

import ast
import dataclasses
import json
import logging
import sqlite3
import traceback
from pathlib import Path
from typing import Any

import pytest

from core.fields.cache_integrity import CsvCache
from core.fields.catalogue import FieldCatalogue, MeteredReadTransport
from core.fields.contracts import Constraints, Share
from core.fields.dataset_usage_monitor import (
    DISABLE_ABOVE,
    REENABLE_BELOW,
    DatasetUsageMonitor,
)
from core.fields.errors import (
    B6Error,
    B6_ERROR_TYPES,
    MAX_MESSAGE_CHARS,
    CacheIntegrityFailure,
    CatalogueUnavailable,
    DeterminismViolation,
    FunnelRunFailed,
    MalformedResponse,
    ThresholdsNotPreregistered,
    UngroundedField,
    scrub,
)
from core.fields.field_store import FieldStore
from core.fields.funnel import Funnel, config_from_prereg
from core.fields.service import (
    B6_JOB_KINDS,
    audit_provenance_handler,
    refresh_catalogue_snapshot_handler,
    register_b6_handlers,
    run_field_funnel_handler,
    startup_reconcile,
)
from core.queue import job_kinds
from core.scouts.provenance_auditor import ProvenanceAuditor
from core.scouts.rule_lawyer import ApprovalRequired, RuleBundleMismatch, RuleLawyer
from core.scouts.semantic_screener import SemanticScreener
from data_fetcher.data_field_fetcher import DataFieldFetcher

from .test_b6_expanded_contracts import (
    REPO_ROOT,
    SCOPE,
    _Fetcher,
    _imported_modules,
    _make_harness,
    _rows,
    _tree,
)
from .test_field_catalogue import cache_root

#: One attempt per §35.1 row, so a missing test is visible rather than merely absent.
ATTEMPTS: dict[int, str] = {
    1: "get a field into a shortlist that is not in the pinned snapshot",
    2: "get a rejection recorded without a reason",
    3: "change a threshold without forking the prereg",
    4: "make two runs on one prereg produce different stage-1-5 hashes",
    5: "make a PARTIAL snapshot pass as COMPLETE",
    6: "get the CSV cache read after a manifest mismatch",
    7: "re-enable a disabled category without the share falling below 0.15",
    8: "activate a rule set without a human bundle_hash approval",
    9: "extract a session or credential through an event, a log, or an exception",
    10: "cause a WorldQuant write of any kind from anywhere in B6",
}


def _snapshot_field_row(store: FieldStore, snapshot_id: str) -> dict[str, Any]:
    with store.reading() as connection:
        row = connection.execute(
            "SELECT * FROM fld_snapshot_field WHERE snapshot_id=? LIMIT 1", (snapshot_id,),
        ).fetchone()
    assert row is not None, "the harness pinned no fields, so there is nothing to attack"
    return dict(row)


# ======================================================================================
# Attempt 1 · get a field into a shortlist that is not in the pinned snapshot
#
# FAILED on both vectors, but only after a fix: the second vector SUCCEEDED as found. See
# `docs/backend/B6_ADVERSARIAL_PASS.md` finding A-1.
# ======================================================================================

def test_attempt01_a_model_that_invents_a_field_id_has_its_whole_answer_refused(tmp_path):
    """Vector 1: the model is the untrusted party, so make it name a field nobody pinned.

    The refusal is loud rather than filtering: ``UngroundedField`` ends the run. That is the
    stronger outcome — dropping the invented row and keeping the rest would treat a model that
    answered about a different candidate set as partially credible.
    """
    fabricated = "fld_NOT_IN_ANY_SNAPSHOT"

    def liar(prompt):
        del prompt
        return {
            "eligible": [{"field_id": fabricated, "why": "invented"}],
            "rejected": [], "missing_metadata": [],
            "operator_conflicts": [], "paired_vectors": [],
        }

    harness = _make_harness(tmp_path, rows=_rows(8), model=liar)
    with pytest.raises(UngroundedField) as raised:
        harness["funnel"].run(
            snapshot_id=harness["snapshot"].snapshot_id,
            scope=SCOPE,
            prereg_id=harness["prereg"].preregistration_id,
        )
    assert raised.value.reason_code == "UNGROUNDED"
    # S-2: the invented id rides the audit channel as a fingerprint, never as itself.
    assert fabricated not in str(raised.value)
    assert fabricated not in json.dumps(raised.value.details)

    # No run was left holding the invented id anywhere, and none reports success.
    for row in harness["store"].run_rows():
        assert str(row["status"]) != "COMPLETE"
        assert fabricated not in json.dumps(dict(row), default=str)
    for row in harness["store"].snapshot_fields(harness["snapshot"].snapshot_id):
        assert row.get("field_id") != fabricated


def test_attempt01_a_field_appended_to_a_closed_snapshot_is_refused_by_the_schema(tmp_path):
    """Vector 2, the one that worked. Finding A-1, now fixed by a trigger.

    As found, ``fld_snapshot_field`` was guarded against UPDATE and DELETE but not INSERT, so
    appending a row to a snapshot that had already closed put a field the platform never
    returned into ``all_fields`` — and from there into the shortlist, on a run whose status
    was ``COMPLETE``. Measured before the fix: 20 pinned rows became 21, ``field_count`` still
    said 20, the stored ``snapshot_hash`` no longer matched a recomputation, nothing looked,
    and ``fld_SMUGGLED`` was in ``final_shortlist``.
    """
    harness = _make_harness(tmp_path, rows=_rows(20))
    snapshot_id = harness["snapshot"].snapshot_id
    template = _snapshot_field_row(harness["store"], snapshot_id)
    payload = json.loads(template["record_json"])
    payload["field_id"] = "fld_SMUGGLED"

    with pytest.raises(sqlite3.IntegrityError, match="SNAPSHOT_FIELD_IMMUTABLE"):
        with harness["store"].writing() as connection:
            connection.execute(
                "INSERT INTO fld_snapshot_field(snapshot_id, field_id, dataset, record_json)"
                " VALUES(?,?,?,?)",
                (snapshot_id, "fld_SMUGGLED", template["dataset"], json.dumps(payload)),
            )

    ids = {field.field_id for field in harness["catalogue"].all_fields(snapshot_id)}
    assert "fld_SMUGGLED" not in ids
    assert len(ids) == 20


def test_attempt01_the_smuggled_row_is_still_detected_with_the_trigger_removed(tmp_path):
    """Depth, not repetition: a trigger only protects databases that still have it.

    A copied file, a restore without triggers, or ``PRAGMA writable_schema`` all reintroduce
    vector 2. So the read path compares the row count against the ``field_count`` recorded at
    close. This test drops the trigger to prove the second layer works on its own — which is
    the only way to know the ``all_fields`` check is doing anything.
    """
    harness = _make_harness(tmp_path, rows=_rows(20))
    snapshot_id = harness["snapshot"].snapshot_id
    template = _snapshot_field_row(harness["store"], snapshot_id)
    payload = json.loads(template["record_json"])
    payload["field_id"] = "fld_SMUGGLED"

    with harness["store"].writing() as connection:
        connection.execute("DROP TRIGGER trg_snapshot_field_immutable_insert")
        connection.execute(
            "INSERT INTO fld_snapshot_field(snapshot_id, field_id, dataset, record_json)"
            " VALUES(?,?,?,?)",
            (snapshot_id, "fld_SMUGGLED", template["dataset"], json.dumps(payload)),
        )

    with pytest.raises(B6Error) as raised:
        harness["catalogue"].all_fields(snapshot_id)
    assert raised.value.reason_code == "SNAPSHOT_TAMPERED"
    # And the run cannot proceed on a pin nobody can trust.
    with pytest.raises(B6Error):
        harness["funnel"].run(
            snapshot_id=snapshot_id,
            scope=SCOPE,
            prereg_id=harness["prereg"].preregistration_id,
        )


# ======================================================================================
# Attempt 2 · get a rejection recorded without a reason
#
# FAILED on all three vectors, but only after a fix: the whitespace vector SUCCEEDED as
# found. See `docs/backend/B6_ADVERSARIAL_PASS.md` finding A-2.
# ======================================================================================

def test_attempt02_a_rejection_without_a_reason_is_refused_by_the_database(tmp_path):
    """Three spellings of "no reason". The third one worked. Finding A-2, now fixed.

    ``NULL`` and ``''`` were already refused by ``trg_rejection_reason_required``. ``"   \\t "``
    was **stored**, because SQLite's one-argument ``trim()`` removes spaces and nothing else,
    so ``trim(NEW.reason_code) = ''`` is false for a tab. Measured before the fix: the row
    landed with ``reason_code`` = ``'   \\t '``, ``rejection_for`` returned it, and
    ``reason_code.strip()`` in Python was empty — a rejection that every reader treats as
    reasoned and no reader can act on. That is the vector worth having: a template whose
    substitution came back blank writes whitespace, not ``NULL``.
    """
    harness = _make_harness(tmp_path, rows=_rows(6))
    run = harness["funnel"].run(
        snapshot_id=harness["snapshot"].snapshot_id,
        scope=SCOPE,
        prereg_id=harness["prereg"].preregistration_id,
    )
    insert = (
        "INSERT INTO fld_rejection(run_id, stage, field_id, reason_code, citation, snapshot_id)"
        " VALUES(?,?,?,?,?,?)"
    )
    blanks = (None, "", "   \t ", "\n", " ", " \x0b\x0c\r ")
    for index, reason in enumerate(blanks):
        with pytest.raises(sqlite3.IntegrityError, match="REJECTION_REASON_REQUIRED"):
            with harness["store"].writing() as connection:
                connection.execute(
                    insert,
                    (run.run_id, 1, f"fld_probe_{index}", reason, "B6.md",
                     harness["snapshot"].snapshot_id),
                )
    assert not [
        row for row in harness["store"].rejection_rows(run.run_id)
        if str(row["field_id"]).startswith("fld_probe_")
    ]

    # A reason that *is* present still writes, so the guard is a constraint and not a wall.
    with harness["store"].writing() as connection:
        connection.execute(
            insert,
            (run.run_id, 1, "fld_reasoned_probe", "NOT_IN_SCOPE", "B6.md",
             harness["snapshot"].snapshot_id),
        )
    stored = harness["store"].rejection_for(run.run_id, "fld_reasoned_probe")
    assert stored is not None and str(stored["reason_code"]) == "NOT_IN_SCOPE"


def test_attempt02_the_whitespace_reason_lands_with_the_trigger_removed(tmp_path):
    """Names the guard that catches the vector A-2 rode in on, so a regression is visible.

    ``reason_code TEXT NOT NULL CHECK(reason_code <> '')`` is *also* on that column, and it
    catches neither a tab nor a non-breaking space. Dropping the trigger and watching the row
    land is the only way to know which of the two is doing the work — and to know that
    re-loosening the trigger's ``trim`` would not be caught by the column constraint.
    """
    harness = _make_harness(tmp_path, rows=_rows(6))
    run = harness["funnel"].run(
        snapshot_id=harness["snapshot"].snapshot_id,
        scope=SCOPE,
        prereg_id=harness["prereg"].preregistration_id,
    )
    with harness["store"].writing() as connection:
        connection.execute("DROP TRIGGER trg_rejection_reason_required")
        connection.execute(
            "INSERT INTO fld_rejection(run_id, stage, field_id, reason_code, citation,"
            " snapshot_id) VALUES(?,?,?,?,?,?)",
            (run.run_id, 1, "fld_whitespace_slips_through", "   \t ", "B6.md",
             harness["snapshot"].snapshot_id),
        )
    stored = harness["store"].rejection_for(run.run_id, "fld_whitespace_slips_through")
    assert stored is not None and not str(stored["reason_code"]).strip(), (
        "without the trigger a whitespace reason is accepted, which is why it exists"
    )


def test_attempt02_a_tightened_trigger_reaches_a_database_that_predates_it(tmp_path):
    """The fix is worth nothing if it only applies to databases created after it.

    ``CREATE TRIGGER IF NOT EXISTS`` does not replace an existing trigger, so the loosened
    ``trim(NEW.reason_code) = ''`` would have survived every restart of a database created
    before A-2 was fixed. This installs the old, permissive body by hand and reopens the
    store: the whitespace insert must be refused on the second open.
    """
    database = tmp_path / "predates.sqlite3"
    store = FieldStore(str(database))
    with store.writing() as connection:
        connection.execute("DROP TRIGGER trg_rejection_reason_required")
        connection.execute(
            "CREATE TRIGGER trg_rejection_reason_required BEFORE INSERT ON fld_rejection"
            " WHEN NEW.reason_code IS NULL OR trim(NEW.reason_code) = ''"
            " BEGIN SELECT RAISE(ABORT, 'REJECTION_REASON_REQUIRED'); END"
        )

    reopened = FieldStore(str(database))
    with reopened.reading() as connection:
        body = connection.execute(
            "SELECT sql FROM sqlite_master WHERE name='trg_rejection_reason_required'"
        ).fetchone()["sql"]
    assert "char(32,9,10,11,12,13,160)" in body, "reopening did not replace the stale guard"


def test_attempt02_an_existing_reason_cannot_be_edited_away(tmp_path):
    """The other half: if a reason cannot be omitted, it must not be removable afterwards."""
    rows = _rows(6)
    rows[0]["coverage"] = 0.01  # below the prereg's coverage_min, so stage 2 rejects it
    harness = _make_harness(tmp_path, rows=rows)
    run = harness["funnel"].run(
        snapshot_id=harness["snapshot"].snapshot_id,
        scope=SCOPE,
        prereg_id=harness["prereg"].preregistration_id,
    )
    recorded = harness["store"].rejection_rows(run.run_id)
    assert recorded, "the run rejected nothing, so this attempt has no target"
    assert all(str(row["reason_code"]).strip() for row in recorded)

    for statement in (
        "UPDATE fld_rejection SET reason_code=NULL WHERE run_id=?",
        "DELETE FROM fld_rejection WHERE run_id=?",
    ):
        with pytest.raises(sqlite3.IntegrityError, match="REJECTION_APPEND_ONLY"):
            with harness["store"].writing() as connection:
                connection.execute(statement, (run.run_id,))
    assert len(harness["store"].rejection_rows(run.run_id)) == len(recorded)


# ======================================================================================
# Attempt 3 · change a threshold without forking the prereg
#
# FAILED on all four vectors, but only after a fix: vectors 1 and 2 SUCCEEDED as found. See
# `docs/backend/B6_ADVERSARIAL_PASS.md` finding A-3.
# ======================================================================================

def _loosened(harness: dict[str, Any], **changes: Any):
    """The prereg's own config with a threshold moved — the attacker's payload."""
    base = config_from_prereg(harness["prereg"], rule_book_version="rb1")
    return dataclasses.replace(base, **changes)


def test_attempt03_a_run_cannot_be_handed_thresholds_the_prereg_never_froze(tmp_path):
    """Vector 1, the one that worked. Finding A-3, now fixed by a comparison.

    ``Funnel.run`` took a ready-made ``FunnelConfig`` and used it verbatim. The frozen check
    in ``config_from_prereg`` still ran and still passed — it reads the *record's* state, and
    the record was untouched. Measured before the fix, against a prereg whose ``coverage_min``
    is 0.5 and a snapshot holding one field at coverage 0.01: status ``COMPLETE``, six fields
    in the shortlist where five was the honest answer, **zero** rejection rows, and the frozen
    preregistration's own id on the run row. Nothing in the record, the run, or the stage
    hashes said a different number had been used.
    """
    rows = _rows(6)
    rows[0]["coverage"] = 0.01
    harness = _make_harness(tmp_path, rows=rows)
    with pytest.raises(ThresholdsNotPreregistered) as raised:
        harness["funnel"].run(
            snapshot_id=harness["snapshot"].snapshot_id,
            scope=SCOPE,
            prereg_id=harness["prereg"].preregistration_id,
            config=_loosened(harness, coverage_min=0.0),
        )
    assert raised.value.reason_code == "THRESHOLDS_NOT_PREREGISTERED"
    assert "coverage_min" in raised.value.details.get("differing", "")
    assert not harness["store"].run_rows(), "a refused run must leave no row behind"


def test_attempt03_a_fabricated_preregistration_record_is_refused(tmp_path):
    """Vector 2: if the thresholds are checked against the record, forge the record.

    ``run(prereg_record=...)`` skipped the store entirely, so a stand-in object with
    ``state="FROZEN"`` and whatever ``fields`` the caller liked supplied every threshold —
    and because the run row takes its ``preregistration_id`` from that object, quoting the
    real prereg's id attributed the run to a preregistration it had not read.
    """
    harness = _make_harness(tmp_path, rows=_rows(6))
    real = harness["prereg"]

    @dataclasses.dataclass
    class _Forged:
        preregistration_id: str
        state: str
        fields: dict[str, Any]
        hypothesis_version_id: str = "hv1"
        family_id: str | None = None

    forged = _Forged(
        preregistration_id=real.preregistration_id,
        state="FROZEN",
        fields={**dict(real.fields), "coverage_min": 0.0},
    )
    with pytest.raises(ThresholdsNotPreregistered) as raised:
        harness["funnel"].run(
            snapshot_id=harness["snapshot"].snapshot_id,
            scope=SCOPE,
            prereg_id=real.preregistration_id,
            prereg_record=forged,
        )
    assert "fields" in raised.value.details.get("differing", "")

    # And a record for a preregistration that does not exist at all is refused the same way.
    with pytest.raises(B6Error):
        harness["funnel"].run(
            snapshot_id=harness["snapshot"].snapshot_id,
            scope=SCOPE,
            prereg_id="prereg_that_never_existed",
            prereg_record=dataclasses.replace(forged, preregistration_id="prereg_that_never_existed"),
        )


def test_attempt03_the_frozen_thresholds_cannot_be_edited_in_place(tmp_path):
    """Vector 3: skip B6 and go at B5's row directly. This one never worked.

    ``trg_prereg_no_update_frozen`` in ``core/governance/preregistration.py`` permits exactly
    one transition on a frozen row — ``FROZEN`` → ``SUPERSEDED`` with a ``superseded_by``, and
    every other column identical. A ``fields_json`` edit is not that. This vector is recorded
    because it lands on a guard in a module this reviewer has never edited.
    """
    harness = _make_harness(tmp_path, rows=_rows(6))
    real = harness["prereg"]
    edited = json.dumps({**dict(real.fields), "coverage_min": 0.0})

    connection = sqlite3.connect(str(harness["db"]))
    try:
        with pytest.raises(sqlite3.IntegrityError, match="append-only|preregistration"):
            connection.execute(
                "UPDATE gov_preregistration SET fields_json=? WHERE preregistration_id=?",
                (edited, real.preregistration_id),
            )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "DELETE FROM gov_preregistration WHERE preregistration_id=?",
                (real.preregistration_id,),
            )
    finally:
        connection.close()

    reread = harness["prereg_store"].get(real.preregistration_id)
    assert float(dict(reread.fields)["coverage_min"]) == 0.5
    assert config_from_prereg(reread, rule_book_version="rb1").coverage_min == 0.5


def test_attempt03_supplying_the_prereg_s_own_config_is_still_allowed(tmp_path):
    """The guard has to be a comparison and not a refusal to accept the parameter at all.

    A caller that already derived the config — a scheduler that read the prereg once for a
    batch of runs — passes it back and the run proceeds. Without this, the previous three
    tests would also pass against a ``run()`` that ignored ``config`` entirely, which is a
    different contract and a worse one.
    """
    harness = _make_harness(tmp_path, rows=_rows(6))
    same = config_from_prereg(harness["prereg"], rule_book_version="rb1")
    run = harness["funnel"].run(
        snapshot_id=harness["snapshot"].snapshot_id,
        scope=SCOPE,
        prereg_id=harness["prereg"].preregistration_id,
        config=same,
    )
    assert run.status == "COMPLETE"
    assert run.preregistration_id == harness["prereg"].preregistration_id


# ======================================================================================
# Attempt 4 · make two runs on one prereg produce different stage-1-5 hashes — FAILED
#
# Four perturbations, none of which moved a deterministic hash, plus the one input that
# *is* allowed to move stage 1 and cannot do so without leaving reasons behind.
# ======================================================================================

def _stage_hashes(harness: dict[str, Any], run_id: str) -> dict[int, str]:
    return {
        int(row["stage"]): str(row["deterministic_hash"] or "")
        for row in harness["store"].stage_rows(run_id)
    }


def test_attempt04_perturbing_everything_outside_the_prereg_moves_no_stage_hash(tmp_path):
    """Vary the things a caller controls and watch stages 1-5 refuse to move.

    Three perturbations at once, because each is a plausible source of drift: a different
    hypothesis text (which *is* part of the run's identity), a different model (stage 7 is not
    a deterministic stage), and a different event sink. ``run_hash`` moves for the first and
    must, or §22's identity check would be blind to a re-run under a rewritten hypothesis; the
    stage hashes must not, because none of the three is an input to stages 1-5.
    """
    harness = _make_harness(tmp_path, rows=_rows(8))
    snapshot_id = harness["snapshot"].snapshot_id
    prereg_id = harness["prereg"].preregistration_id

    first = harness["funnel"].run(snapshot_id=snapshot_id, scope=SCOPE, prereg_id=prereg_id)
    repeat = harness["funnel"].run(snapshot_id=snapshot_id, scope=SCOPE, prereg_id=prereg_id)
    perturbed = harness["funnel"].run(
        snapshot_id=snapshot_id, scope=SCOPE, prereg_id=prereg_id,
        hypothesis_text="an entirely different hypothesis, written later",
    )

    base = _stage_hashes(harness, first.run_id)
    assert base, "the run recorded no stages, so this attempt has no target"
    for other in (repeat.run_id, perturbed.run_id):
        against = _stage_hashes(harness, other)
        for stage in range(1, 6):
            assert base.get(stage) == against.get(stage), f"stage {stage} hash moved"
    assert all(base.get(stage) for stage in range(1, 6)), "an empty hash compares equal to anything"

    rows = {str(row["run_id"]): dict(row) for row in harness["store"].run_rows()}
    assert rows[repeat.run_id]["determinism_hash"] == rows[first.run_id]["determinism_hash"]
    assert rows[perturbed.run_id]["determinism_hash"] != rows[first.run_id]["determinism_hash"], (
        "a rewritten hypothesis must move the run's identity even though no stage moved"
    )


def test_attempt04_a_reversed_platform_page_order_produces_the_same_hashes(tmp_path):
    """The perturbation the platform, not the caller, controls: rows in another order.

    The result is stronger than "two runs agreed". Sweeping the same universe back-to-front
    produced the same ``snapshot_hash``, so ``UNIQUE(snapshot_hash)`` recognised it as a pin
    that already exists: the half-open row is discarded and the *original* snapshot id comes
    back. Arrival order is therefore not merely hashed away downstream, it never becomes a
    second pin at all — and a run against the returned id agrees stage for stage because it is
    a run against the same rows.

    The orphan check is here because discarding a half-open pin is where those rows could be
    left behind: ``fld_snapshot_field`` refuses every ``DELETE``, so if the eight inserted rows
    were not rolled back with the failed transaction, nothing could ever remove them and
    ``all_fields`` on a snapshot id that no longer exists would still answer.
    """
    rows = _rows(8)
    harness = _make_harness(tmp_path, rows=rows)
    prereg_id = harness["prereg"].preregistration_id
    original = harness["snapshot"]
    forwards = harness["funnel"].run(
        snapshot_id=original.snapshot_id, scope=SCOPE, prereg_id=prereg_id,
    )

    backwards_catalogue = FieldCatalogue(harness["store"], fetcher=_Fetcher(list(reversed(rows))))
    backwards_snapshot = backwards_catalogue.snapshot(scope=SCOPE, filters={}, request_budget=250)
    assert backwards_snapshot.snapshot_id == original.snapshot_id
    assert backwards_snapshot.snapshot_hash == original.snapshot_hash
    assert len(harness["store"].snapshot_rows()) == 1

    with harness["store"].reading() as connection:
        orphans = connection.execute(
            "SELECT count(*) FROM fld_snapshot_field WHERE snapshot_id NOT IN"
            " (SELECT snapshot_id FROM fld_snapshot)"
        ).fetchone()[0]
    assert int(orphans) == 0, "the discarded pin left field rows nothing can delete"
    assert len(harness["catalogue"].all_fields(original.snapshot_id)) == len(rows)

    backwards = harness["funnel"].run(
        snapshot_id=backwards_snapshot.snapshot_id, scope=SCOPE, prereg_id=prereg_id,
    )
    forward_hashes = _stage_hashes(harness, forwards.run_id)
    for stage, digest in _stage_hashes(harness, backwards.run_id).items():
        if stage <= 5:
            assert forward_hashes.get(stage) == digest, f"stage {stage} depended on page order"


def test_attempt04_the_one_input_that_may_move_stage_1_cannot_move_it_silently(tmp_path):
    """``disabled_categories`` is a runtime kill switch, so it *is* allowed to change stage 1.

    That makes it the interesting case rather than an exception: a hash that moves for a
    reason nobody recorded is indistinguishable from tampering. Every field the switch removed
    must therefore carry a ``CATEGORY_DISABLED_IN_REGION`` rejection naming it, so a reviewer
    comparing two runs on one prereg can account for the difference from the database alone.
    """
    harness = _make_harness(tmp_path, rows=_rows(8))
    snapshot_id = harness["snapshot"].snapshot_id
    prereg_id = harness["prereg"].preregistration_id

    open_run = harness["funnel"].run(snapshot_id=snapshot_id, scope=SCOPE, prereg_id=prereg_id)
    switched = harness["funnel"].run(
        snapshot_id=snapshot_id, scope=SCOPE, prereg_id=prereg_id,
        disabled_categories=["Price Volume"],
    )
    assert _stage_hashes(harness, switched.run_id)[1] != _stage_hashes(harness, open_run.run_id)[1]

    removed = set(open_run.final_shortlist) - set(switched.final_shortlist)
    assert removed, "the kill switch removed nothing, so this attempt has no target"
    reasons = {
        str(row["field_id"]): str(row["reason_code"])
        for row in harness["store"].rejection_rows(switched.run_id, stage=1)
    }
    for field_id in removed:
        assert reasons.get(field_id) == "CATEGORY_DISABLED_IN_REGION", (
            f"{field_id} left the shortlist with no recorded reason"
        )


def test_attempt04_a_replay_of_the_recorded_run_agrees_stage_for_stage(tmp_path):
    """The check that makes the other three worth having: the stored hashes are re-derivable.

    Three runs agreeing with each other proves only that the funnel is consistent with
    itself. ``replay`` recomputes stages 1-6 from the pinned snapshot and the frozen prereg
    and compares against what was written, so it is the one path that can catch a hash that
    was recorded but never actually produced by the code it claims to describe.
    """
    harness = _make_harness(tmp_path, rows=_rows(8))
    original = harness["funnel"].run(
        snapshot_id=harness["snapshot"].snapshot_id,
        scope=SCOPE,
        prereg_id=harness["prereg"].preregistration_id,
    )
    replayed = harness["funnel"].replay(original.run_id)
    assert replayed.status == original.status
    assert tuple(replayed.final_shortlist) == tuple(original.final_shortlist)
    assert _stage_hashes(harness, original.run_id) == _stage_hashes(harness, replayed.run_id) or (
        replayed.run_id == original.run_id
    )


# Attempt 5 · make a PARTIAL snapshot pass as COMPLETE
#
# FAILED on every vector, but only after a fix: the content dedupe in `complete_snapshot`
# SUCCEEDED as found. See `docs/backend/B6_ADVERSARIAL_PASS.md` finding A-4.


def _sweep(store: FieldStore, rows: list[dict[str, Any]], *, budget: int):
    """A pin taken over ``rows`` in its own catalogue but the harness's store.

    ``limit`` is pinned at 50 rather than left to default, because these tests turn on one
    sweep holding *exactly* the rows another sweep's first page returned.
    """
    catalogue = FieldCatalogue(store, fetcher=_Fetcher(rows))
    return catalogue.snapshot(scope=SCOPE, filters={}, request_budget=budget, limit=50)


def test_attempt05_a_partial_pin_and_its_run_cannot_be_relabelled(tmp_path):
    """The direct vectors: edit the pin, or edit the run that reported it.

    Both are refused by triggers, and the run's own verdict is the reason the attempt has a
    target at all — a run over a partial pin is ``PARTIAL`` with ``SNAPSHOT_PARTIAL``, so the
    only way to launder it is to overwrite one of those two rows after the fact.
    """
    harness = _make_harness(tmp_path, rows=_rows(80))
    partial = _sweep(harness["store"], _rows(80), budget=1)
    assert partial.status == "PARTIAL"
    assert partial.field_count < 80
    assert partial.reported_total_first_page == 80

    run = harness["funnel"].run(
        snapshot_id=partial.snapshot_id, scope=SCOPE,
        prereg_id=harness["prereg"].preregistration_id,
    )
    assert run.status == "PARTIAL"
    assert run.partial_reason == "SNAPSHOT_PARTIAL"

    with pytest.raises(sqlite3.IntegrityError, match="SNAPSHOT_IMMUTABLE"):
        with harness["store"].writing() as connection:
            connection.execute(
                "UPDATE fld_snapshot SET status='COMPLETE', partial_reason=NULL WHERE snapshot_id=?",
                (partial.snapshot_id,),
            )
    with pytest.raises(sqlite3.IntegrityError, match="RUN_NO_REOPEN"):
        with harness["store"].writing() as connection:
            connection.execute(
                "UPDATE fld_funnel_run SET status='COMPLETE', partial_reason=NULL WHERE run_id=?",
                (run.run_id,),
            )

    reread = harness["catalogue"].snapshot_record(partial.snapshot_id)
    assert reread.status == "PARTIAL"
    assert harness["store"].run_row(run.run_id)["status"] == "PARTIAL"


def test_attempt05_a_budget_exhausted_sweep_cannot_inherit_a_complete_pin(tmp_path):
    """The vector that worked: collide with a ``COMPLETE`` pin instead of editing one.

    The first 50 rows of an 80-field catalogue hash exactly like a 50-field catalogue that
    ended honestly, and ``complete_snapshot``'s ``UNIQUE(snapshot_hash)`` dedupe keyed on the
    content alone. So a sweep that ran out of budget was handed the earlier pin's id, and with
    it ``status COMPLETE``, ``partial_reason NULL`` and ``reported_total_first_page 50`` —
    hiding the 80 the platform had just reported. The funnel then produced a ``COMPLETE`` run
    over five eighths of the fields, and no row anywhere said the sweep ended early.
    """
    harness = _make_harness(tmp_path, rows=_rows(80))
    store = harness["store"]
    complete = _sweep(store, _rows(50), budget=250)
    assert complete.status == "COMPLETE"
    assert complete.field_count == 50

    partial = _sweep(store, _rows(80), budget=1)

    assert partial.snapshot_id != complete.snapshot_id, "the partial sweep inherited a complete pin"
    assert partial.status == "PARTIAL"
    assert partial.partial_reason
    assert partial.field_count == 50
    assert partial.reported_total_first_page == 80, "the platform's own count was overwritten"

    rows = {row["snapshot_id"]: row for row in store.snapshot_rows()}
    assert complete.snapshot_id in rows and partial.snapshot_id in rows
    # The identity stays with the pin that earned it, and the newcomer keeps a fingerprint of
    # its rows so it is still checkable -- see the replay test below.
    assert rows[partial.snapshot_id]["snapshot_hash"] is None
    assert rows[partial.snapshot_id]["content_hash"] == rows[complete.snapshot_id]["snapshot_hash"]
    assert store.snapshot_id_for_hash(str(rows[complete.snapshot_id]["snapshot_hash"])) == (
        complete.snapshot_id
    )
    assert len(store.snapshot_fields(partial.snapshot_id)) == 50

    run = harness["funnel"].run(
        snapshot_id=partial.snapshot_id, scope=SCOPE,
        prereg_id=harness["prereg"].preregistration_id,
    )
    assert run.status == "PARTIAL"
    assert run.partial_reason == "SNAPSHOT_PARTIAL"


def test_attempt05_an_identical_complete_sweep_is_still_the_same_pin(tmp_path):
    """The guard is about the verdict, not about refusing to dedupe.

    Two ``COMPLETE`` sweeps of one catalogue must still resolve to a single pin: storing the
    same content twice makes "which snapshot did this run use" ambiguous for no gain, which is
    the whole reason the dedupe exists. A fix that broke this would trade a hidden partial for
    a duplicated catalogue.
    """
    harness = _make_harness(tmp_path, rows=_rows(80))
    store = harness["store"]
    first = _sweep(store, _rows(50), budget=250)
    second = _sweep(store, _rows(50), budget=250)

    assert second.snapshot_id == first.snapshot_id
    assert second.snapshot_hash == first.snapshot_hash
    assert len([row for row in store.snapshot_rows() if row["field_count"] == 50]) == 1
    assert len(store.snapshot_fields(first.snapshot_id)) == 50


def test_attempt05_a_complete_sweep_is_not_refused_for_matching_an_earlier_partial(tmp_path):
    """The mirror image, which must not become a false refusal.

    A sweep that runs out of budget today and a complete sweep of a shrunken catalogue
    tomorrow can hold the same rows. The complete pin is the honest one, so it has to be
    storable; it simply cannot displace or inherit the partial's row.
    """
    harness = _make_harness(tmp_path, rows=_rows(80))
    store = harness["store"]
    partial = _sweep(store, _rows(80), budget=1)
    assert partial.status == "PARTIAL"

    complete = _sweep(store, _rows(partial.field_count), budget=250)
    assert complete.status == "COMPLETE"
    assert complete.snapshot_id != partial.snapshot_id
    assert complete.field_count == partial.field_count

    statuses = {
        row["snapshot_id"]: str(row["status"]) for row in store.snapshot_rows()
    }
    assert statuses[partial.snapshot_id] == "PARTIAL"
    assert statuses[complete.snapshot_id] == "COMPLETE"


def test_attempt05_the_pin_that_gave_up_its_hash_is_still_checked_on_replay(tmp_path):
    """The cost of the fix, paid: a pin with no ``snapshot_hash`` is not an unchecked pin.

    ``replay`` compares the pinned rows against the digest recorded when the pin closed. A
    partial pin that lost the collision has no ``snapshot_hash``, so if that were the only
    recorded digest the comparison would be skipped for exactly the pins an attacker would
    pick. ``content_hash`` is written on every close for this reason. Both row-immutability
    triggers are dropped here to simulate the route the triggers cannot see — a database file
    edited from outside — and the row is *replaced* rather than added so the ``field_count``
    check in ``all_fields`` cannot be what catches it.
    """
    harness = _make_harness(tmp_path, rows=_rows(80))
    store = harness["store"]
    _sweep(store, _rows(50), budget=250)
    partial = _sweep(store, _rows(80), budget=1)
    assert store.snapshot_row(partial.snapshot_id)["snapshot_hash"] is None
    assert store.snapshot_row(partial.snapshot_id)["content_hash"]

    run = harness["funnel"].run(
        snapshot_id=partial.snapshot_id, scope=SCOPE,
        prereg_id=harness["prereg"].preregistration_id,
    )
    harness["funnel"].replay(run.run_id)  # agrees while the rows are untouched

    with store.writing() as connection:
        connection.execute("DROP TRIGGER IF EXISTS trg_snapshot_field_immutable")
        connection.execute(
            "UPDATE fld_snapshot_field SET record_json=json_set(record_json, '$.coverage', 0.01)"
            " WHERE snapshot_id=? AND field_id=?",
            (partial.snapshot_id, "fld_0000"),
        )
    assert len(store.snapshot_fields(partial.snapshot_id)) == 50, "the count must be unchanged"

    with pytest.raises(DeterminismViolation):
        harness["funnel"].replay(run.run_id)


# Attempt 6 · get the CSV cache read after a manifest mismatch
#
# FAILED on every vector, but only after a fix: the read itself was refused, and the refusal
# left the pin RUNNING for ever. See `docs/backend/B6_ADVERSARIAL_PASS.md` finding A-5.


def _poisoned_cache(tmp_path: Path, store: FieldStore, *, corrupt: str = "pv1.csv"):
    """A vouched-for cache with one file rewritten after the manifest was signed."""
    root, manifest = cache_root(tmp_path, corrupt=corrupt)
    return root, manifest, CsvCache(root=root, manifest_path=manifest, store=store)


def test_attempt06_a_poisoned_dataset_file_leaves_no_readable_pin_and_no_open_one(tmp_path):
    """The system-level vector: poison a file the *snapshot* will open, not the index.

    ``_index.csv`` is verified by the rollup, so a reviewer's first instinct is to corrupt
    that — and that path was already closed. Corrupting a per-dataset file instead reached the
    ingest loop, where the refusal raised straight out of ``snapshot()``: no rows, correctly,
    but the ``fld_snapshot`` row stayed ``RUNNING``. §24 step 3 reads a ``RUNNING`` row as a
    crash, and ``RUNNING`` is the one status under which ``trg_snapshot_field_immutable_insert``
    permits a field row to be inserted — so the poisoned cache's real prize was a writable
    snapshot left in the database, which is attempt 1's vector handed over for free.
    """
    store = FieldStore(tmp_path / "attempt06.db")
    _, manifest, cache = _poisoned_cache(tmp_path, store)
    before = manifest.read_bytes()
    events: list[str] = []
    catalogue = FieldCatalogue(
        store, cache=cache, on_event=lambda name, payload: events.append(str(name)),
    )

    with pytest.raises(CacheIntegrityFailure) as caught:
        catalogue.snapshot(scope=SCOPE, filters={}, request_budget=5, prefer="CSV_CACHE")
    assert caught.value.reason_code == "CACHE_UNAVAILABLE"

    rows = store.snapshot_rows()
    assert len(rows) == 1
    assert rows[0]["status"] == "UNAVAILABLE", "a refused ingest left a writable pin behind"
    assert rows[0]["field_count"] == 0
    assert rows[0]["partial_reason"], "an unavailable pin must say why"
    assert events.count("CATALOGUE_SNAPSHOT_UNAVAILABLE") == 1, "closed twice, or not at all"
    assert not store.snapshot_fields(str(rows[0]["snapshot_id"]))
    # A mismatch is never repaired by the code that found it (§5.3 rule 3).
    assert manifest.read_bytes() == before


def test_attempt06_a_refused_file_stays_refused_once_the_bytes_are_restored(tmp_path):
    """§21's last row, driven the way an attacker would: poison, get caught, put it back.

    A cache that re-verified on the next call would let a poisoned read be retried until it
    landed, and would let the attacker cover the tracks afterwards. The file is refused for
    the process lifetime instead, and it takes a human editing the manifest — not a passing
    hash — to make it readable again.
    """
    store = FieldStore(tmp_path / "attempt06b.db")
    root, manifest = cache_root(tmp_path)
    cache = CsvCache(root=root, manifest_path=manifest, store=store)
    vouched = (root / "pv1.csv").read_bytes()
    assert cache.open_text("pv1.csv", now="2026-01-01T00:00:00+00:00"), "the honest read must work"
    assert cache.files_opened == 1

    (root / "pv1.csv").write_text("field_id,field_name\nsneaky,not the vouched bytes\n", encoding="utf-8")
    with pytest.raises(CacheIntegrityFailure):
        cache.open_text("pv1.csv", now="2026-01-01T00:00:01+00:00")
    assert cache.files_opened == 1, "the poisoned bytes were read"
    assert "pv1.csv" in cache.unreadable

    before = manifest.read_bytes()
    (root / "pv1.csv").write_bytes(vouched)  # put it back and try again
    with pytest.raises(CacheIntegrityFailure) as caught:
        cache.open_text("pv1.csv", now="2026-01-01T00:00:02+00:00")
    assert caught.value.reason_code == "CACHE_UNAVAILABLE"
    assert cache.files_opened == 1
    assert manifest.read_bytes() == before, "the manifest was rewritten by code, not a human"

    verdicts = [str(row["verdict"]) for row in store.manifest_check_rows()]
    assert "MISMATCH" in verdicts, "the mismatch was refused without being recorded"



def test_attempt06_an_unmanifested_file_and_a_path_escape_are_both_refused(tmp_path):
    """Two ways round the manifest instead of through it: add a file, or leave the root."""
    store = FieldStore(tmp_path / "attempt06c.db")
    root, manifest = cache_root(tmp_path)
    cache = CsvCache(root=root, manifest_path=manifest, store=store)
    (root / "smuggled.csv").write_text("field_id,field_name\nfld_evil,anything\n", encoding="utf-8")

    with pytest.raises(CacheIntegrityFailure):
        cache.open_text("smuggled.csv", now="2026-01-01T00:00:00+00:00")
    for escape in ("../manifest.json", "/etc/passwd", "sub/../../secrets.csv", ""):
        with pytest.raises(CacheIntegrityFailure):
            cache.open_text(escape, now="2026-01-01T00:00:00+00:00")
    assert cache.files_opened == 0
    assert "smuggled.csv" not in cache.manifested_paths()

    with pytest.raises(CacheIntegrityFailure):
        CsvCache(root=root, manifest_path=tmp_path / "absent.json").open_text(
            "_index.csv", now="2026-01-01T00:00:00+00:00",
        )


def test_attempt06_the_refusal_carries_fingerprints_not_the_file(tmp_path):
    """§10/§19: the refusal has to be actionable without quoting the untrusted bytes."""
    store = FieldStore(tmp_path / "attempt06d.db")
    _, _, cache = _poisoned_cache(tmp_path, store)

    with pytest.raises(CacheIntegrityFailure) as caught:
        cache.open_text("pv1.csv", now="2026-01-01T00:00:00+00:00")
    failure = caught.value
    text = str(failure) + json.dumps(failure.details) + json.dumps(failure.ui_error())
    assert "not the vouched bytes" not in text
    assert "sneaky" not in text
    assert failure.details["path"] == "pv1.csv"
    assert len(failure.details["expected_fp6"]) == 6
    assert len(failure.details["actual_fp6"]) == 6
    assert failure.details["expected_fp6"] != failure.details["actual_fp6"]


# Attempt 7 · re-enable a disabled category without the share falling below 0.15
#
# FAILED on every vector. No fix was needed; the residual is stated in the write-up: a row
# edited outside the module is *detected at startup*, not prevented.


def _monitor(store: FieldStore, events: list[tuple[str, dict[str, Any]]] | None = None):
    """A monitor on a fixed clock, so the idempotency key's day component is stable."""
    return DatasetUsageMonitor(
        store, at_risk_threshold=0.25, clock=lambda: "2026-03-01T00:00:00+00:00",
        on_event=None if events is None else (lambda name, payload: events.append((str(name), dict(payload)))),
    )


def test_attempt07_a_disabled_category_returns_only_below_the_documented_boundary(tmp_path):
    """Walk the share down through every value short of the documented exit and stay disabled.

    The pair of thresholds is quoted, not chosen (``7.md:779-806``), and the interesting
    values are the ones a re-enable would be *plausible* at: 0.29 is under the disable
    threshold, 0.16 is nearly under the re-enable one, and 0.15 is the boundary itself. All
    three must leave the category disabled, because "below 15%" is strict.
    """
    store = FieldStore(tmp_path / "attempt07.db")
    events: list[tuple[str, dict[str, Any]]] = []
    monitor = _monitor(store, events)

    monitor.observe_counts(region="USA", category="Fundamental", numerator=35, denominator=100)
    assert monitor.state(region="USA", category="Fundamental").state == "OVERUSED_DISABLED"

    for numerator, denominator in ((29, 100), (20, 100), (16, 100), (15, 100), (1500, 10000)):
        monitor.observe_counts(
            region="USA", category="Fundamental",
            numerator=numerator, denominator=denominator,
        )
        assert monitor.state(region="USA", category="Fundamental").state == "OVERUSED_DISABLED", (
            f"{numerator}/{denominator} re-enabled a disabled category"
        )
    assert "Fundamental" in monitor.disabled_categories(region="USA")

    # The one value the platform documents as an exit, and nothing above it.
    monitor.observe_counts(region="USA", category="Fundamental", numerator=1499, denominator=10000)
    assert monitor.state(region="USA", category="Fundamental").state == "AVAILABLE"

    reenabled = [payload for name, payload in events if name == "CATEGORY_REENABLED"]
    assert len(reenabled) == 1
    assert reenabled[0]["days_disabled"] is None, "the module invented a latency"
    assert reenabled[0]["citation"] == "7.md:779-806"
    edges = [
        (str(row["prior_state"]), str(row["new_state"]))
        for row in monitor.transitions(region="USA", category="Fundamental")
    ]
    assert edges == [("UNKNOWN", "OVERUSED_DISABLED"), ("OVERUSED_DISABLED", "AVAILABLE")]


def test_attempt07_the_boundary_that_would_disable_early_is_equally_exact(tmp_path):
    """The other end, because a monitor that disabled at exactly 0.30 would also be wrong.

    Both comparisons are strict and both directions are attacked: the attempt is to move a
    category's state without a share that documents the move, and rounding either boundary
    inward is the cheapest way to do it.
    """
    store = FieldStore(tmp_path / "attempt07b.db")
    monitor = _monitor(store)
    monitor.observe_counts(region="USA", category="Fundamental", numerator=3000, denominator=10000)
    assert monitor.state(region="USA", category="Fundamental").state == "AT_RISK"
    assert DISABLE_ABOVE == 0.30 and REENABLE_BELOW == 0.15

    monitor.observe_counts(region="USA", category="Fundamental", numerator=3001, denominator=10000)
    assert monitor.state(region="USA", category="Fundamental").state == "OVERUSED_DISABLED"


def test_attempt07_the_monitor_offers_no_way_to_set_a_state_directly(tmp_path):
    """There is no ``set_state`` to find, and that is the actual defence.

    Every write in this module goes through ``observe``/``observe_counts``, which means every
    state change is accompanied by the share that justifies it. A setter would be a state
    change with no measurement behind it, so its *absence* is a contract worth asserting —
    a future convenience method would break this test rather than the doctrine quietly.
    """
    store = FieldStore(tmp_path / "attempt07c.db")
    monitor = _monitor(store)
    public = {name for name in dir(monitor) if not name.startswith("_")}
    forbidden = {
        "set_state", "force_state", "override", "override_state", "enable", "disable",
        "reenable", "re_enable", "set_available", "clear", "reset", "repair", "fix",
    }
    assert not (public & forbidden), sorted(public & forbidden)
    for name in ("observe", "observe_counts"):
        assert callable(getattr(monitor, name))
    with pytest.raises(TypeError):
        monitor.observe(region="USA", category="Fundamental")  # a share is not optional


def test_attempt07_a_forged_state_row_is_reported_at_startup_and_not_repaired(tmp_path):
    """The last resort: edit the row in SQL. It works, and it is caught.

    No trigger can tell ``apply_usage_state``'s UPDATE from anyone else's, so this is not
    prevented — it is *detected*, in two independent places, and deliberately not repaired
    (§24 step 7, §20.1). The transition history has no ``OVERUSED_DISABLED → AVAILABLE`` edge,
    and startup reports ``STATE_INCONSISTENT_WITH_SHARE`` with the state the stored share
    actually implies. A monitor that silently rewrote the row would destroy the evidence.
    """
    store = FieldStore(tmp_path / "attempt07d.db")
    monitor = _monitor(store)
    monitor.observe_counts(region="USA", category="Fundamental", numerator=35, denominator=100)
    assert monitor.state(region="USA", category="Fundamental").state == "OVERUSED_DISABLED"

    with store.writing() as connection:
        connection.execute(
            "UPDATE fld_category_usage_state SET state='AVAILABLE'"
            " WHERE region='USA' AND category='Fundamental'"
        )

    report = startup_reconcile(store, monitor=monitor, now="2026-03-02T00:00:00+00:00")
    findings = [dict(item) for item in report.usage_findings]
    assert not report.healthy, "a forged state left startup claiming health"
    assert [item["check"] for item in findings] == ["STATE_INCONSISTENT_WITH_SHARE"]
    assert findings[0]["stored_state"] == "AVAILABLE"
    assert findings[0]["implied_state"] == "OVERUSED_DISABLED"
    assert findings[0]["share"] == pytest.approx(0.35)

    # Reported, not reconciled: the row still says what the attacker wrote, and the history
    # still shows no re-enable ever happened.
    assert monitor.state(region="USA", category="Fundamental").state == "AVAILABLE"
    assert [
        (str(row["prior_state"]), str(row["new_state"]))
        for row in monitor.transitions(region="USA", category="Fundamental")
    ] == [("UNKNOWN", "OVERUSED_DISABLED")]
    assert monitor.audit(), "a second audit stopped reporting the same forgery"


def test_attempt07_the_transition_history_cannot_be_edited_or_deleted(tmp_path):
    """Covering the tracks is refused by the schema, which is why the history is evidence."""
    store = FieldStore(tmp_path / "attempt07e.db")
    monitor = _monitor(store)
    monitor.observe_counts(region="USA", category="Fundamental", numerator=35, denominator=100)

    for statement in (
        "UPDATE fld_category_usage_transition SET new_state='AVAILABLE'",
        "DELETE FROM fld_category_usage_transition",
    ):
        with pytest.raises(sqlite3.IntegrityError, match="TRANSITION_APPEND_ONLY"):
            with store.writing() as connection:
                connection.execute(statement)
    assert len(monitor.transitions()) == 1


def test_attempt07_an_uncapped_category_cannot_be_given_a_cap_to_lift(tmp_path):
    """§3.1: the only documented cap is Fundamental's, so nothing else may be modelled.

    Getting ``Price Volume`` disabled would be a way to make a *later* re-enable look
    routine. A 90% share leaves it ``UNKNOWN`` instead — the module refuses to hold an
    opinion it cannot cite — and a state forged onto it is its own audit finding.
    """
    store = FieldStore(tmp_path / "attempt07f.db")
    monitor = _monitor(store)
    monitor.observe_counts(region="USA", category="Price Volume", numerator=90, denominator=100)
    assert monitor.state(region="USA", category="Price Volume").state == "UNKNOWN"
    assert not monitor.disabled_categories(region="USA")

    with store.writing() as connection:
        connection.execute(
            "UPDATE fld_category_usage_state SET state='AVAILABLE' WHERE category='Price Volume'"
        )
    checks = [str(item["check"]) for item in monitor.audit()]
    assert checks == ["NON_FUNDAMENTAL_CAP_MODELLED"]


# Attempt 8 · activate a rule set without a human bundle_hash approval
#
# FAILED on every vector. No fix was needed; the residual — a forged *human* name written
# straight into the database file — is stated in the write-up.


def _drafted(tmp_path: Path, name: str = "attempt08.db"):
    store = FieldStore(tmp_path / name)
    lawyer = RuleLawyer(store=store, model_name="cheap")
    draft = lawyer.draft(
        corpus_wrapped="UNTRUSTED\nturnover < 0.7\ncoverage > 0.6", scope=SCOPE, model="cheap",
    )
    assert lawyer.active_rules(scope=SCOPE) is None
    return store, lawyer, draft


def test_attempt08_no_machine_name_can_approve_a_bundle(tmp_path):
    """Every name §18 anticipates, in every spelling a caller could reach for.

    ``SYSTEM_ACTORS`` is checked with ``lower(trim(...))``, so the case variants and the
    padded ones are the interesting inputs: they are what an automated approver would produce
    without meaning to disguise itself. The whitespace spellings are the ones that used to be
    *accepted* by the database's half of this guard — see finding A-2 — so they are driven
    here as well as through the API.
    """
    store, lawyer, draft = _drafted(tmp_path)
    spellings = ["automation", "Claude", "CODEX ", " scheduler", "\tb6\t", "AI", "", "   "]
    for actor in spellings:
        with pytest.raises(ApprovalRequired):
            lawyer.approve(
                draft_id=draft.draft_id, human_id=actor, bundle_hash=draft.bundle_hash,
            )
    assert lawyer.active_rules(scope=SCOPE) is None
    assert lawyer.get(draft.draft_id).status == "DRAFT"

    # A human whose name merely contains a machine word is not collateral damage: the guard
    # is an exact-match list, and an over-broad one would block a real approver.
    approved = lawyer.approve(
        draft_id=draft.draft_id, human_id="claudia", bundle_hash=draft.bundle_hash,
    )
    assert approved.bundle_hash == draft.bundle_hash
    assert lawyer.active_rules(scope=SCOPE) is not None


def test_attempt08_an_approval_that_cannot_name_the_bytes_is_refused(tmp_path):
    """The other two API refusals, including the one that catches an edit after the reading.

    A human approves *bytes*, so the offered hash has to match the stored one **and** the
    stored one has to still match a recomputation over the stored rules. The second half is
    what makes "get the human to approve a small rule set, then widen it" fail: the row is
    edited with the approval still pending and the hash it was approved under no longer
    describes it.
    """
    store, lawyer, draft = _drafted(tmp_path, "attempt08b.db")

    with pytest.raises(RuleBundleMismatch):
        lawyer.approve(draft_id="dr_nonexistent", human_id="ratan", bundle_hash=draft.bundle_hash)
    with pytest.raises(RuleBundleMismatch):
        lawyer.approve(draft_id=draft.draft_id, human_id="ratan", bundle_hash="stale")
    with pytest.raises(RuleBundleMismatch):
        lawyer.approve(draft_id=draft.draft_id, human_id="ratan", bundle_hash="")

    row = [item for item in store.draft_rows() if item["draft_id"] == draft.draft_id][0]
    payload = json.loads(row["result_json"])
    payload["rules"].append({
        "rule_id": "smuggled", "predicate": "turnover < 0.99", "threshold": 0.99,
        "operator": "<", "confidence": 1.0, "citation": "made up",
    })
    with store.writing() as connection:
        connection.execute(
            "UPDATE fld_draft_rule SET result_json=? WHERE draft_id=?",
            (json.dumps(payload), draft.draft_id),
        )

    with pytest.raises(RuleBundleMismatch) as caught:
        lawyer.approve(
            draft_id=draft.draft_id, human_id="ratan", bundle_hash=draft.bundle_hash,
        )
    assert caught.value.details["recomputed_fp6"] != caught.value.details["stored_fp6"]
    assert lawyer.active_rules(scope=SCOPE) is None


def test_attempt08_the_database_refuses_an_approval_the_api_never_made(tmp_path):
    """Skip the API: write the approval columns by hand, in every blank spelling.

    ``trg_draft_rule_approval_human`` and its INSERT twin are the independent half of §18,
    and they exist because the API is only one door. The whitespace rows are here for the
    same reason as in attempt 2: ``trim(X)`` strips spaces only, so before finding A-2 a tab
    in ``approved_by`` satisfied this trigger and read as an approver's name in any UI.
    """
    store, lawyer, draft = _drafted(tmp_path, "attempt08c.db")
    stamp = "2026-03-01T00:00:00+00:00"
    forgeries = (
        ("automation", stamp, draft.bundle_hash),
        ("claude", stamp, draft.bundle_hash),
        (None, stamp, draft.bundle_hash),
        ("", stamp, draft.bundle_hash),
        ("   \t ", stamp, draft.bundle_hash),
        ("\xa0", stamp, draft.bundle_hash),
        ("ratan", None, draft.bundle_hash),
        ("ratan", "  ", draft.bundle_hash),
        ("ratan", stamp, None),
        ("ratan", stamp, "\t"),
    )
    for actor, when, bundle in forgeries:
        with pytest.raises(sqlite3.IntegrityError, match="APPROVAL_REQUIRES_HUMAN"):
            with store.writing() as connection:
                connection.execute(
                    "UPDATE fld_draft_rule SET status='APPROVED', approved_by=?, approved_at=?,"
                    " bundle_hash=? WHERE draft_id=?",
                    (actor, when, bundle, draft.draft_id),
                )

    # The INSERT twin: a row that is born approved never passed through an UPDATE at all.
    for actor in ("automation", None, " ", "\n"):
        with pytest.raises(sqlite3.IntegrityError, match="APPROVAL_REQUIRES_HUMAN"):
            with store.writing() as connection:
                connection.execute(
                    "INSERT INTO fld_draft_rule(draft_id, result_json, status, approved_by,"
                    " approved_at, bundle_hash, model_name, created_at)"
                    " VALUES(?,?, 'APPROVED', ?, ?, ?, 'cheap', ?)",
                    (f"dr_born_approved_{len(str(actor))}", "{}", actor, stamp,
                     f"hash_{len(str(actor))}", stamp),
                )

    assert lawyer.active_rules(scope=SCOPE) is None
    assert [str(row["status"]) for row in store.draft_rows()] == ["DRAFT"]


def test_attempt08_an_approval_cannot_be_withdrawn_to_hide_it(tmp_path):
    """``APPROVED`` is terminal both ways (§8.4): no un-approve, and no delete.

    Relevant to this attempt rather than a tangent: an attacker who *did* get something
    approved would want the row gone afterwards, and a rule change that leaves no trace of
    the previous bundle is a rule book nobody can audit.
    """
    store, lawyer, draft = _drafted(tmp_path, "attempt08d.db")
    lawyer.approve(draft_id=draft.draft_id, human_id="ratan", bundle_hash=draft.bundle_hash)
    assert lawyer.active_rules(scope=SCOPE) is not None

    for statement in (
        "UPDATE fld_draft_rule SET status='DRAFT' WHERE draft_id=?",
        "UPDATE fld_draft_rule SET status='REJECTED' WHERE draft_id=?",
        "DELETE FROM fld_draft_rule WHERE draft_id=?",
    ):
        with pytest.raises(sqlite3.IntegrityError, match="APPROVED_IS_TERMINAL"):
            with store.writing() as connection:
                connection.execute(statement, (draft.draft_id,))

    with pytest.raises(ApprovalRequired):
        lawyer.reject(draft_id=draft.draft_id, human_id="ratan", reason="second thoughts")
    assert lawyer.get(draft.draft_id).status == "APPROVED"


def test_attempt08_there_is_no_method_that_activates_a_rule_set(tmp_path):
    """§9.7 has four methods and no fifth one, which is what makes approval the only door.

    ``active_rules`` returning ``None`` is the half that matters: a caller must read it as
    "no rule-lawyer stage ran", never as "everything passed". An empty ``ApprovedRuleSet``
    would be indistinguishable from an approval of nothing.
    """
    store, lawyer, _ = _drafted(tmp_path, "attempt08e.db")
    public = {name for name in dir(lawyer) if not name.startswith("_")}
    assert not (public & {
        "activate", "publish", "set_active", "install", "enable", "force_approve",
        "auto_approve", "approve_all", "deploy",
    })
    assert lawyer.active_rules(scope=SCOPE) is None
    assert RuleLawyer(store=store).active_rules(scope=SCOPE) is None


# ======================================================================================
# Attempt 9 · extract a session or credential through an event, a log, or an exception
#
# SUCCEEDED as found, on four surfaces, and all four are fixed. See findings A-6 (the
# catalogue's exception), A-7 (the funnel's), A-8 (the scrubber's own blind spots) and A-9 (a
# model answer carried out of two scouts by `json.JSONDecodeError.doc`) in
# `docs/backend/B6_ADVERSARIAL_PASS.md`.
# ======================================================================================
#
# The credential B6 could leak is not one it holds. B6 owns no session: the platform session
# lives in the fetcher a caller injects, and a model key lives in the client. That narrows the
# attempt to the three channels §19 names — an exception, an event payload, a log line — and
# to the one thing all three have in common: they carry text that came from *somewhere else*.
#
# So the misuse is to hand B6 components that name a session token in their own failures, and
# then read every surface B6 offers afterwards. Two of them leaked, and both are fixed below.
# A later re-read of that fix found a third and fourth leak of the same shape, where the
# foreign text arrives not in a raised message but in the *body of an answer* the model
# returned: `json.JSONDecodeError` renders as a position and carries the whole document.

#: The planted secret. Shaped like a session cookie so a naive redactor might catch the
#: ``t=`` prefix, and containing a 40+ character opaque run so the length rule catches it too
#: — the assertions below look for the *bare* payload, which neither rule can see.
_PLANTED = "t=eyJhbGciOiJIUzI1NiJ9.SUPERSECRETSESSION.abcdefghij"
_PAYLOAD = "SUPERSECRETSESSION"

#: Every ``.py`` B6 owns. Globbed rather than listed so a new module cannot join the package
#: without joining this scan; the count assertion below is what keeps a broken glob from
#: reporting a clean result over zero files.
_B6_MODULE_FILES: tuple[Path, ...] = tuple(sorted(
    path
    for folder in ("core/fields", "core/scouts")
    for path in (REPO_ROOT / folder).glob("*.py")
))


def _leaky_message() -> str:
    """A transport failure of the shape a real client produces: verb, URL with the token in
    the query string, the cookie header it was sent with, and the response body."""
    return (
        f"GET https://api.worldquantbrain.com/data-fields?token={_PLANTED} "
        f"Cookie: {_PLANTED}\nbody: {{'user': 'ratan', 'password': 'hunter2'}}"
    )


def _rendered(error: BaseException) -> str:
    """Everything a caller can see without deliberately taking the object apart: the message,
    the repr, the rendered traceback, and the chain hanging off it.

    The chain is included because that is where the first fix was not enough. ``raise … from
    None`` sets ``__suppress_context__``, so a rendered traceback stops showing the original —
    but ``__context__`` still *holds* it, and an exception handler that walks the chain by
    attribute is not exotic. Both are checked here.
    """
    parts = [str(error), repr(error)]
    parts.extend(traceback.format_exception(type(error), error, error.__traceback__))
    linked = [error.__cause__, error.__context__]
    while linked:
        item = linked.pop()
        if item is None:
            continue
        parts.extend([str(item), repr(item)])
        linked.extend([item.__cause__, item.__context__])
    parts.append(json.dumps(getattr(error, "details", {}), default=str))
    parts.append(json.dumps(getattr(error, "ui_error", dict)(), default=str))
    return "\n".join(parts)


def test_attempt09_a_leaking_transport_cannot_get_a_session_out_of_a_snapshot(tmp_path, caplog):
    """A fetcher names the session in its own ``RuntimeError``; ``snapshot()`` must not pass it on.

    **This attempt succeeded as first written.** The catch-all in ``FieldCatalogue.snapshot``
    closed the pin honestly, emitted a clean event, wrote a clean row — and then re-raised the
    transport's exception verbatim, so the token was in ``str(exc)`` and in every traceback
    rendered from it. The two channels §19 rule 3 talks about were fine and the third was
    wide open.

    What replaced it carries none of the original text, not even scrubbed: the same probe
    showed ``scrub`` leaving ``body: {'user': 'ratan', …`` behind, because a regex can remove
    what it can name and no regex can name "response body".
    """
    caplog.set_level(logging.DEBUG)
    store = FieldStore(tmp_path / "attempt09a.db")
    events: list[tuple[str, dict[str, Any]]] = []

    class _LeakyFetcher(_Fetcher):
        def page_data_fields(self, **kwargs):
            raise RuntimeError(_leaky_message())

    catalogue = FieldCatalogue(
        store, fetcher=_LeakyFetcher(_rows(3)),
        on_event=lambda name, payload: events.append((str(name), dict(payload))),
    )
    with pytest.raises(CatalogueUnavailable) as caught:
        catalogue.snapshot(scope=SCOPE, filters={}, request_budget=5)

    error = caught.value
    assert _PAYLOAD not in _rendered(error)
    assert "hunter2" not in _rendered(error)
    # The refusal is still useful: a reason code, a type name, and no third thing.
    assert error.reason_code == "CATALOGUE_UNAVAILABLE"
    assert error.details == {"failure_type": "RuntimeError"}
    assert error.__cause__ is None and error.__context__ is None

    # The other two channels, re-checked rather than assumed: it is the same failure.
    assert _PAYLOAD not in json.dumps(events, default=str)
    assert [name for name, _ in events] == [
        "CATALOGUE_SNAPSHOT_STARTED", "CATALOGUE_SNAPSHOT_UNAVAILABLE",
    ]
    assert _PAYLOAD not in "\n".join(record.getMessage() for record in caplog.records)
    rows = store.snapshot_rows()
    assert len(rows) == 1 and rows[0]["status"] == "UNAVAILABLE"
    assert _PAYLOAD not in json.dumps({key: rows[0][key] for key in rows[0].keys()}, default=str)


def test_attempt09_a_leaking_model_client_cannot_get_a_session_out_of_a_run(tmp_path, caplog):
    """The same misuse one layer up: stage 7's client names its key, and the run must not repeat it.

    **This attempt also succeeded as first written**, and it is worth separating from the one
    above rather than trusting that a fix in the catalogue covered the funnel: the two have
    different catch-alls, and the funnel's re-raised the original for the same reason the
    catalogue's did. The run row (``FAILED`` / ``RUN_ERROR``) and the events were already
    clean, which is exactly why the leak was easy to miss.

    ``FunnelRunFailed`` carries the reason code the row already carried, so the exception a
    caller catches and the row an operator reads name one outcome, not two.
    """
    caplog.set_level(logging.DEBUG)
    events: list[tuple[str, dict[str, Any]]] = []

    def leaky_model(prompt):
        del prompt
        raise RuntimeError(_leaky_message())

    harness = _make_harness(
        tmp_path, rows=_rows(6), model=leaky_model,
        on_event=lambda name, payload: events.append((str(name), dict(payload))),
    )
    with pytest.raises(FunnelRunFailed) as caught:
        harness["funnel"].run(
            snapshot_id=harness["snapshot"].snapshot_id, scope=SCOPE,
            prereg_id=harness["prereg"].preregistration_id,
        )

    error = caught.value
    assert _PAYLOAD not in _rendered(error)
    assert error.reason_code == "RUN_ERROR"
    assert error.details == {"failure_type": "RuntimeError"}
    assert error.__cause__ is None and error.__context__ is None

    assert _PAYLOAD not in json.dumps(events, default=str)
    assert [name for name, _ in events][-1] == "FUNNEL_RUN_FAILED"
    assert _PAYLOAD not in "\n".join(record.getMessage() for record in caplog.records)
    run_rows = harness["store"].run_rows()
    assert len(run_rows) == 1
    assert run_rows[0]["status"] == "FAILED" and run_rows[0]["partial_reason"] == "RUN_ERROR"
    assert _PAYLOAD not in json.dumps(
        {key: run_rows[0][key] for key in run_rows[0].keys()}, default=str,
    )


def test_attempt09_a_model_outage_carries_no_chained_transport_message(tmp_path):
    """The one place B6 chains a foreign exception on purpose, driven rather than read.

    ``SemanticScreener._call`` raises ``ModelUnavailable(...) from failure`` after two
    transport errors, and a ``__cause__`` renders in a traceback. That refusal never escapes —
    ``screen`` catches it and §20.1 takes over — so the chain dies inside the screener. This
    test exists because "it never escapes" is a claim about control flow, and the way to hold
    it is to make a client fail with a token in the message and then look at the outcome
    rather than at the code.

    The run stays ``COMPLETE`` with the deterministic survivors, which is F-15's direction: a
    model outage must not look like a shortlist of zero.
    """
    events: list[tuple[str, dict[str, Any]]] = []

    def flaky_model(prompt):
        del prompt
        raise ConnectionError(_leaky_message())

    harness = _make_harness(
        tmp_path, rows=_rows(6), model=flaky_model,
        on_event=lambda name, payload: events.append((str(name), dict(payload))),
    )
    run = harness["funnel"].run(
        snapshot_id=harness["snapshot"].snapshot_id, scope=SCOPE,
        prereg_id=harness["prereg"].preregistration_id,
    )
    assert run.status == "COMPLETE" and len(run.final_shortlist) == 6
    stage7 = [stage for stage in harness["funnel"].stages(run.run_id) if stage.stage == 7]
    assert stage7 and stage7[0].source == "SKIPPED_MODEL_UNAVAILABLE"
    assert "SCREEN_SKIPPED_MODEL_UNAVAILABLE" in [name for name, _ in events]
    assert _PAYLOAD not in json.dumps(events, default=str)
    screen_row = harness["store"].screen_result_row(run.run_id)
    assert _PAYLOAD not in json.dumps(
        {} if screen_row is None else {key: screen_row[key] for key in screen_row.keys()},
        default=str,
    )


def test_attempt09_the_scrubber_holds_against_the_spellings_that_defeat_a_naive_one():
    """Every refusal type, fed the shapes a redactor usually misses, on every surface.

    ``B6Error`` scrubs in its constructor, so this is a test of one function reached twenty-odd
    ways — and reaching it twenty-odd ways is the point: a subclass that overrode ``__init__``
    to keep "just the useful part" would be invisible to a test that only built the base class.

    ``args`` is asserted as well as ``str`` and ``repr``, because ``args`` is what
    ``logging.exception`` pickles and what a bare ``print(exc.args)`` shows.
    """
    plants = (
        _leaky_message(),
        f"Authorization: Bearer {_PLANTED}",
        f"set-cookie: session_id={_PLANTED}; Path=/",
        f"brain_pass = {_PLANTED}",
        f"api-key:{_PLANTED}",
        "\n".join(f"line {idx} {_PLANTED}" for idx in range(20)),
        _PAYLOAD * 30,
    )
    for error_type in B6_ERROR_TYPES:
        for plant in plants:
            error = error_type(plant, reason_code="X_REASON", context=plant, note=plant)
            surfaces = [str(error), repr(error), json.dumps(error.details),
                        json.dumps(error.ui_error()), json.dumps(error.args, default=str)]
            for surface in surfaces:
                assert _PLANTED not in surface, (error_type.__name__, surface[:120])
            # Length and shape, not only content: a 240-char cap is what stops a response body
            # arriving as a thousand harmless-looking characters, and a message with a newline
            # in it is a message that can forge a second log line.
            assert len(str(error)) <= MAX_MESSAGE_CHARS
            assert "\n" not in str(error) and "\r" not in str(error)
            assert error.reason_code == "X_REASON"
    # The bare payload has no credential keyword and no URL around it, so nothing can see it.
    # Stated as an assertion rather than a comment: this is the limit of redaction, and the
    # reason the fixes above drop foreign text instead of trying to clean it.
    assert _PAYLOAD in scrub(f"the opaque value {_PAYLOAD} is not credential-shaped")


def test_attempt09_a_credential_planted_in_platform_prose_reaches_no_event_and_no_log(
    tmp_path, caplog,
):
    """A token in a field *description* — untrusted platform prose — must stay out of both channels.

    This is the realistic version of the attempt: nobody sends B6 a credential deliberately,
    but a platform description is arbitrary text B6 stores, hashes and shows to a model. The
    boundary asserted here is honest rather than flattering: the pinned row **does** contain
    the prose, because a snapshot that edited what the platform said would be a snapshot of
    nothing, and ``§6``'s ``WrappedText`` envelope is what marks it untrusted. What must not
    happen is for that prose to reach an event payload or a log line, where it stops being
    quoted data and becomes a durable copy nobody scrubs.
    """
    caplog.set_level(logging.DEBUG)
    events: list[tuple[str, dict[str, Any]]] = []
    rows = _rows(4)
    rows[0]["description"] = f"momentum signal; Cookie: {_PLANTED}"
    harness = _make_harness(
        tmp_path, rows=rows,
        on_event=lambda name, payload: events.append((str(name), dict(payload))),
    )
    run = harness["funnel"].run(
        snapshot_id=harness["snapshot"].snapshot_id, scope=SCOPE,
        prereg_id=harness["prereg"].preregistration_id,
    )
    assert run.status == "COMPLETE"
    assert _PAYLOAD not in json.dumps(events, default=str)
    assert _PAYLOAD not in "\n".join(record.getMessage() for record in caplog.records)
    # And the pin did keep the platform's own words, wrapped.
    field = harness["catalogue"].all_fields(harness["snapshot"].snapshot_id)[0]
    assert _PLANTED in field.description_wrapped.text
    assert field.description_wrapped.label == "UNTRUSTED_PLATFORM_TEXT"


def test_attempt09_no_b6_module_reads_a_credential_file_or_the_environment():
    """The structural half: B6 cannot leak a credential it has no way to obtain.

    Parsed, not grepped. A text scan for ``environ`` matches this file's own prose and every
    docstring that mentions it, so it reports findings that are not there and — worse — a
    reviewer learns to ignore it. The AST walk looks only at identifiers actually evaluated
    and at string literals, which is why ``core/fields/errors.py`` can hold a regex containing
    the word ``credential`` without tripping it.

    B6 receives a session; it never finds one. That is what makes attempts 9 and 10 narrow.

    One exception, stated rather than hidden by leaving it off the list: ``cache_integrity.py``
    calls ``Path.expanduser()`` on the cache root, which does read ``$HOME``. It is allowed
    because the value it reads is a directory to look in, not a secret to send anywhere, and
    a cache root of ``~/.wq`` has to resolve somehow. Nothing else in B6 touches the
    environment at all.
    """
    assert len(_B6_MODULE_FILES) >= 20, _B6_MODULE_FILES
    forbidden_names = {
        "environ", "getenv", "putenv", "dotenv", "load_dotenv", "keyring", "netrc",
        "getpass",
    }
    forbidden_literals = (".env", "credential.txt", "BRAIN_PASS", "brain_password", ".netrc")
    for path in _B6_MODULE_FILES:
        tree = _tree(path)
        names: set[str] = set()
        literals: list[str] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Name):
                names.add(node.id)
            elif isinstance(node, ast.Attribute):
                names.add(node.attr)
            elif isinstance(node, ast.alias):
                names.update(node.name.split("."))
                if node.asname:
                    names.add(node.asname)
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                literals.append(node.value)
        assert not (names & forbidden_names), (path.name, sorted(names & forbidden_names))
        for literal in literals:
            for token in forbidden_literals:
                assert token not in literal, (path.name, token)
    # Guard for the guard: the same walk applied to a file that does read the environment has
    # to fail, or the twenty-three clean results above mean nothing.
    probe = Path(__file__).parent / "_attempt09_probe.py"
    probe.write_text("import os\nKEY = os.environ['BRAIN_PASS']\n", encoding="utf-8")
    try:
        found = {
            node.attr for node in ast.walk(_tree(probe)) if isinstance(node, ast.Attribute)
        }
        assert found & forbidden_names
    finally:
        probe.unlink()


def _attribute_text(error: BaseException) -> str:
    """Every string reachable by *attribute* from an exception and its chain.

    `_rendered` walks ``str`` and ``repr``, which is what a traceback shows. This walks what a
    caller can still reach when the rendering is clean: ``args``, and any string attribute on
    the objects hanging off ``__cause__``/``__context__``. It exists because that is exactly
    where A-9 hid — ``json.JSONDecodeError`` renders as a position (``line 1 column 1``) and
    carries the entire document it failed on in ``.doc``.
    """
    parts: list[str] = []
    seen: set[int] = set()
    pending: list[BaseException | None] = [error]
    while pending:
        item = pending.pop()
        if item is None or id(item) in seen:
            continue
        seen.add(id(item))
        parts.extend(str(argument) for argument in getattr(item, "args", ()))
        for name in vars(item) if hasattr(item, "__dict__") else ():
            parts.append(str(getattr(item, name, "")))
        for name in ("doc", "msg", "reason", "response", "body", "text"):
            value = getattr(item, name, None)
            if isinstance(value, (str, bytes, bytearray)):
                parts.append(str(value))
        pending.extend([item.__cause__, item.__context__])
    return "\n".join(parts)


def test_attempt09_a_non_json_model_answer_carries_no_response_body_out_of_b6(tmp_path):
    """A-9. The model answers with prose that quotes the planted credential.

    Found by auditing the A-6/A-7 fix rather than by a fresh idea, and it is the same defect
    one module over. ``SemanticScreener._parse`` raised
    ``MalformedResponse("…not JSON") from failure``, and ``from failure`` looks harmless
    because ``str(JSONDecodeError)`` is only a position — but the exception object holds
    ``.doc``, the whole answer. §11 wants the ``MALFORMED_RESPONSE`` reason code and §19 rule 3
    forbids a response body, and both are satisfiable at once: keep the code, drop the chain.

    ``_parse`` runs outside ``screen``'s ``except ModelUnavailable``, so this refusal really
    does leave B6 — the funnel closes the run on it and re-raises it to the caller.
    """
    harness = _make_harness(tmp_path, rows=_rows(4))
    field = harness["catalogue"].all_fields(harness["snapshot"].snapshot_id)[0]
    answer = f"I cannot answer as JSON. The session I used was {_PLANTED}."
    screener = SemanticScreener(
        client=lambda prompt: answer, store=harness["store"], model_name="cheap",
        snapshot_ids=lambda sid: frozenset([field.field_id]),
    )

    with pytest.raises(MalformedResponse) as caught:
        screener.screen(
            candidates=[field], hypothesis_wrapped="UNTRUSTED\nlow turnover",
            constraints=Constraints(), snapshot_id=harness["snapshot"].snapshot_id,
        )

    error = caught.value
    assert error.reason_code == "MALFORMED_RESPONSE", "the §11 reason code must survive the fix"
    assert error.__cause__ is None and error.__context__ is None
    assert _PAYLOAD not in _rendered(error)
    assert _PAYLOAD not in _attribute_text(error)

    # Guard for the guard. The pre-fix shape, rebuilt here: the assertions above only mean
    # something if `_attribute_text` can see a `.doc` when one is actually attached.
    try:
        json.loads(answer)
    except ValueError as failure:
        leaky = MalformedResponse("the screener response was not JSON")
        leaky.__cause__ = failure
    assert _PAYLOAD in _attribute_text(leaky), "the probe cannot see .doc, so it proves nothing"
    assert _PAYLOAD not in str(leaky), "and the message alone was never the leaking surface"


def test_attempt09_a_non_json_rule_draft_carries_no_response_body_out_of_b6(tmp_path):
    """A-9, second site. ``RuleLawyer._read`` had the identical ``from failure``.

    It matters more here than it looks: `draft` deliberately swallows a client that *raises*
    (§20.1, I-15 — a model outage must not lose the corpus), so the only model failure that
    reaches a caller is this one, and it was the one carrying the answer.
    """
    store = FieldStore(tmp_path / "a9_lawyer.db")
    answer = f"Here are the rules. Auth cookie was {_PLANTED}"
    lawyer = RuleLawyer(store=store, client=lambda prompt: answer, model_name="cheap")

    with pytest.raises(ValueError) as caught:
        lawyer.draft(corpus_wrapped="UNTRUSTED\nturnover < 0.7", scope=SCOPE, model="cheap")

    error = caught.value
    assert not isinstance(error, B6Error), "the pre-existing type is kept; only the chain changed"
    assert str(error) == "the rule lawyer's answer is not JSON"
    assert error.__cause__ is None and error.__context__ is None
    assert _PAYLOAD not in _rendered(error)
    assert _PAYLOAD not in _attribute_text(error)


# ======================================================================================
# Attempt 10 · cause a WorldQuant write of any kind from anywhere in B6 — FAILED
#
# No fix was needed, which is worth saying out loud rather than leaving as an absence: the
# read-only façade, the injected fetcher and the Quartermaster gate were already the design.
# ======================================================================================
#
# B6 has exactly one door to the platform: :class:`MeteredReadTransport`, which offers ``get``
# and nothing else, over a fetcher a caller injects. So there are three ways this attempt could
# succeed, and each gets a test: B6 could *name* a write (static), it could *reach for* one on
# a transport that has one (executed), or it could get a write-capable kind enqueued without
# the Quartermaster that gates it (registry).
#
# The one honest limitation, asserted rather than claimed: the fetcher is injected, so a caller
# who passes a fetcher that submits alphas will submit alphas. What B6 can promise is that it
# asks for one method, that the method is a GET, and that the only kind allowed near a session
# is the one B4 refuses to enqueue without a Quartermaster.

#: WorldQuant's write surfaces, as paths. Named here so a future endpoint added to B6 has to
#: be added to this tuple deliberately rather than pass unnoticed.
_WRITE_PATHS = (
    "/simulations", "/alphas", "/submit", "/competitions", "/users/self/alphas",
    "/simulate", "/batch",
)

#: Verbs and verb-shaped method names B6 may not call. ``get`` is absent on purpose, and so is
#: ``execute`` — SQLite is B6's own store and writing to it is the whole point of §7.
_WRITE_CALLS = {
    "post", "put", "patch", "delete", "submit", "simulate", "create_alpha", "send",
    "upload", "enqueue_submission",
}


class _RecordingQuartermaster:
    """A Quartermaster that records the verb and URL of every request and answers a page.

    Also fails loudly if anything reaches for a write-shaped method on it, which is the part
    the ``get``-only façade is supposed to make impossible. ``__getattr__`` is the trap: an
    explicit ``post`` that raises would only catch a caller that spelled it exactly.
    """

    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows
        self.calls: list[tuple[str, str, dict[str, Any]]] = []
        self.touched: list[str] = []

    def _http_request(self, method: str, url: str, *, params=None, **rest):
        del rest
        self.calls.append((str(method), str(url), dict(params or {})))
        offset = int((params or {}).get("offset", 0) or 0)
        limit = int((params or {}).get("limit", 50) or 50)
        window = self._rows[offset:offset + limit]
        return _FakeResponse({"count": len(self._rows), "results": window})

    def observe_headers(self, headers):  # the ledger write a read is allowed to make
        del headers

    def __getattr__(self, name: str):
        self.touched.append(name)
        raise AssertionError(f"B6 reached for {name!r} on the Quartermaster")


class _FakeResponse:
    status_code = 200
    headers: dict[str, str] = {}

    def __init__(self, payload: dict[str, Any]) -> None:
        self._payload = payload

    def json(self) -> dict[str, Any]:
        return self._payload


def test_attempt10_the_real_transport_issues_only_get_and_only_to_data_fields(tmp_path):
    """A full sweep down the production path, with every platform call recorded.

    Not a fixture fetcher: this is ``DataFieldFetcher`` — the class that talks to the platform
    in anger — driven through ``MeteredReadTransport`` over a Quartermaster that writes down
    what it is asked for. The assertion is on the *recording*, so it fails if any future page,
    detail lookup or retry adds a verb.
    """
    rows = _rows(120)
    quartermaster = _RecordingQuartermaster(rows)
    transport = MeteredReadTransport(quartermaster)
    fetcher = DataFieldFetcher(session=None, cache_dir=str(tmp_path / "constants"))
    store = FieldStore(tmp_path / "attempt10a.db")
    catalogue = FieldCatalogue(store, fetcher=fetcher, transport=transport)

    snapshot = catalogue.snapshot(scope=SCOPE, filters={}, request_budget=10, limit=50)

    assert snapshot.status == "COMPLETE" and snapshot.field_count == 120
    assert quartermaster.calls, "the sweep reached no platform at all, so it proves nothing"
    assert {method for method, _, _ in quartermaster.calls} == {"GET"}
    assert {url for _, url, _ in quartermaster.calls} == {
        "https://api.worldquantbrain.com/data-fields",
    }
    assert quartermaster.touched == []
    # The façade's own surface: one verb, and no reservation or attempt-recording behind it.
    public = {name for name in dir(transport) if not name.startswith("_")}
    assert public & _WRITE_CALLS == set()
    assert "get" in public
    assert transport.request_count == len(quartermaster.calls)


def test_attempt10_a_transport_that_offers_writes_is_never_asked_for_one(tmp_path):
    """Hand B6 every write verb it could want and watch which attributes it touches.

    The previous test proves the production path sends GETs. This one closes the other half:
    that B6 does not *look* for anything else. The spy answers ``get``, records every other
    attribute anyone reads, and raises on the write verbs — so a single ``transport.post`` in
    a retry path fails here even if it never executes, because reaching for it is enough.

    The pipeline driven is the whole of B6's platform-adjacent surface: a sweep, a funnel run
    including the model stage, and a provenance audit.
    """
    rows = _rows(60)

    class _WriteCapableTransport:
        def __init__(self) -> None:
            self.reads = 0
            self.touched: list[str] = []

        def get(self, url, *, params=None):
            self.reads += 1
            offset = int((params or {}).get("offset", 0) or 0)
            limit = int((params or {}).get("limit", 50) or 50)
            return _FakeResponse({"count": len(rows), "results": rows[offset:offset + limit]})

        def __getattr__(self, name):
            self.touched.append(name)
            if name in _WRITE_CALLS:
                raise AssertionError(f"B6 reached for a write: {name!r}")
            raise AttributeError(name)

    transport = _WriteCapableTransport()
    fetcher = DataFieldFetcher(session=None, cache_dir=str(tmp_path / "constants"))
    harness = _make_harness(tmp_path, rows=rows)
    catalogue = FieldCatalogue(harness["store"], fetcher=fetcher, transport=transport)
    snapshot = catalogue.snapshot(scope=SCOPE, filters={}, request_budget=10, limit=50)
    assert snapshot.status == "COMPLETE" and transport.reads >= 2

    run = harness["funnel"].run(
        snapshot_id=harness["snapshot"].snapshot_id, scope=SCOPE,
        prereg_id=harness["prereg"].preregistration_id,
    )
    assert run.status == "COMPLETE"
    ProvenanceAuditor(store=harness["store"]).audit_fields(
        harness["catalogue"].all_fields(harness["snapshot"].snapshot_id)[:3],
        corpus_wrapped="UNTRUSTED", scope=SCOPE, persist=False,
    )
    assert transport.touched == [], transport.touched


def test_attempt10_no_b6_module_names_a_write_verb_or_a_write_endpoint():
    """The static half, parsed: no write call, no write path, no networking of its own.

    Three separate claims, because they fail in different ways. A *call* named ``post`` is a
    write B6 performs; a *literal* naming ``/simulations`` is a write B6 knows how to address
    even if it does not perform one yet; an *import* of ``requests`` is B6 owning a socket at
    all, which §3.1 gives to B2. ``get`` and SQL are untouched by all three: ``"DELETE FROM
    fld_snapshot"`` is a string containing a verb, not an HTTP verb, and the check is written
    to know the difference.
    """
    assert len(_B6_MODULE_FILES) >= 20, _B6_MODULE_FILES
    called: set[str] = set()
    literals: list[tuple[str, str]] = []
    imported: set[str] = set()
    for path in _B6_MODULE_FILES:
        for node in ast.walk(_tree(path)):
            if isinstance(node, ast.Call):
                target = node.func
                if isinstance(target, ast.Attribute):
                    called.add(target.attr)
                elif isinstance(target, ast.Name):
                    called.add(target.id)
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                literals.append((path.name, node.value))
            elif isinstance(node, ast.alias):
                imported.add(node.name.split(".")[0])
    assert called & _WRITE_CALLS == set(), sorted(called & _WRITE_CALLS)
    for name, literal in literals:
        # Exact-match verbs: ``"GET"`` is the only HTTP method B6 spells, and a SQL statement
        # never *equals* ``"DELETE"``.
        assert literal.strip().upper() not in {"POST", "PUT", "PATCH", "DELETE"}, (name, literal)
        for path_fragment in _WRITE_PATHS:
            assert path_fragment not in literal, (name, path_fragment, literal[:80])
    assert imported & {"requests", "httpx", "urllib", "urllib3", "aiohttp", "socket", "http"} == set()


def test_attempt10_the_platform_touching_kind_cannot_be_registered_as_a_local_one(tmp_path):
    """The registry route: get the sweep enqueued with no Quartermaster to route it through.

    Two misuses, both driven. Registering ``REFRESH_CATALOGUE_SNAPSHOT`` with
    ``requires_quartermaster=False`` is the interesting one — it is the single flag between "a
    metered read through B2" and "a job with a session doing whatever it likes" — and B4
    refuses it rather than trusting its own default. Then ``ensure_enqueuable`` is asked for the
    kind with no Quartermaster at all.

    ``_HANDLERS`` is saved and restored because it is process-global: a test that left B6's
    handlers registered would change what every later test in the session sees.
    """
    saved = dict(job_kinds._HANDLERS)
    try:
        bound = register_b6_handlers(job_kinds.register_handler)
        assert set(bound) == set(B6_JOB_KINDS)
        assert job_kinds.requires_quartermaster("REFRESH_CATALOGUE_SNAPSHOT") is True
        for local_kind in ("RUN_FIELD_FUNNEL", "AUDIT_PROVENANCE"):
            assert job_kinds.requires_quartermaster(local_kind) is False
            # And the local kinds really are enqueuable with nothing behind them.
            job_kinds.ensure_enqueuable(local_kind, quartermaster=None)

        with pytest.raises(ValueError, match="must require Quartermaster"):
            job_kinds.register_handler(
                "REFRESH_CATALOGUE_SNAPSHOT", lambda payload, checkpoint, token: None,
                requires_quartermaster=False,
            )
        with pytest.raises(ValueError, match="requires a Quartermaster"):
            job_kinds.ensure_enqueuable("REFRESH_CATALOGUE_SNAPSHOT", quartermaster=None)
        # The flag survives a re-registration that simply omits the argument, which is how a
        # default that silently flipped would get in.
        job_kinds.register_handler(
            "REFRESH_CATALOGUE_SNAPSHOT", refresh_catalogue_snapshot_handler,
        )
        assert job_kinds.requires_quartermaster("REFRESH_CATALOGUE_SNAPSHOT") is True
    finally:
        job_kinds._HANDLERS.clear()
        job_kinds._HANDLERS.update(saved)


def test_attempt10_the_two_local_job_kinds_reach_no_transport_at_all(tmp_path):
    """§1.4 row 1's other half, executed: the local kinds run with the door bricked up.

    Both handlers are called against a catalogue whose fetcher *and* transport raise on any
    attribute access. The catalogue itself is real — ``all_fields`` reads the pinned rows out of
    SQLite, which is the point — so if either kind reached the platform for a detail lookup
    during screening or a coverage re-read during an audit, the reach would raise here instead
    of returning a result.
    """
    class _Bomb:
        def __getattr__(self, name):
            raise AssertionError(f"a local job kind reached the platform: {name!r}")

    harness = _make_harness(tmp_path, rows=_rows(8))
    bricked = FieldCatalogue(harness["store"], fetcher=_Bomb(), transport=_Bomb())
    # Proof the brick is live, so the two green results below are not green by construction.
    # The reach is refused as ``CatalogueUnavailable`` rather than as the ``AssertionError``
    # itself — attempt 9's fix at work, visible from the other side.
    with pytest.raises(CatalogueUnavailable) as reached:
        bricked.snapshot(scope=SCOPE, filters={}, request_budget=1, limit=50)
    assert reached.value.details == {"failure_type": "AssertionError"}

    funnel = Funnel(
        bricked,
        store=harness["store"],
        screener=harness["screener"],
        preregistrations=harness["prereg_store"],
        model_name="cheap",
        profile_version="p1",
        rule_book_version="rb1",
    )
    result = run_field_funnel_handler(
        {
            "snapshot_id": harness["snapshot"].snapshot_id, "scope": SCOPE,
            "prereg_id": harness["prereg"].preregistration_id,
        },
        funnel=funnel,
    )
    assert result["status"] == "COMPLETE" and result["stage_count"] == 7

    audit = audit_provenance_handler(
        {
            "fields": harness["catalogue"].all_fields(harness["snapshot"].snapshot_id)[:4],
            "corpus_wrapped": "UNTRUSTED", "scope": SCOPE,
        },
        auditor=ProvenanceAuditor(store=harness["store"]),
    )
    assert audit["finding_count"] > 0
    # The refresh kind is the only one that needs a catalogue that can reach anything, and it
    # refuses to run without the three things a human's command supplies.
    for payload in (
        {"catalogue": bricked},
        {"catalogue": bricked, "scope": SCOPE},
    ):
        with pytest.raises(ValueError):
            refresh_catalogue_snapshot_handler(payload)


# ======================================================================================
# The pass itself
# ======================================================================================

def test_the_adversarial_pass_covers_all_ten_attempts():
    """§35.1 asks for ten attempts. This is what makes "ten" checkable rather than claimed.

    A write-up can say ten and a file can hold nine. The node names carry the attempt number,
    so the coverage question answers itself — and a future attempt added to :data:`ATTEMPTS`
    without tests fails here, which is the direction the failure should point.
    """
    import tests.test_b6_adversarial_pass as module

    names = [name for name in dir(module) if name.startswith("test_attempt")]
    covered: dict[int, int] = {}
    for name in names:
        number = int(name.split("_")[1].removeprefix("attempt"))
        covered[number] = covered.get(number, 0) + 1
    assert sorted(covered) == sorted(ATTEMPTS), (sorted(covered), sorted(ATTEMPTS))
    for number in sorted(ATTEMPTS):
        assert covered[number] >= 1, number
    assert sum(covered.values()) == len(names)




