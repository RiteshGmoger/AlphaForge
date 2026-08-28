"""`B6_EXPANDED.md` §32 numbered cases, for the ones nothing else enforced.

§36 acceptance item 1 asks that "tests 52–129 pass". Most of those cases were already
satisfied by the per-module suites — often under a name that carries the case number, as in
`test_74_coverage_equal_to_the_threshold_passes`. An audit of all 78 against the suite found
a residue that no test anywhere asserted, and this file is that residue:

* **53** what a description edit does and does not move — see the caveat below;
* **63** a zero-field sweep is `COMPLETE`, not an error;
* **67** a replay makes no model call;
* **68** no stage emits more than it was given, over randomised input;
* **96/97** a mismatch never rewrites the manifest, and nothing can rewrite one;
* **101** a free-text rejection reason is refused rather than mapped to an enum;
* **118** a second preregistration may run while another is in flight;
* **120** a stage row and its rejections land together or not at all;
* **123** every guarded UPDATE raises on a stale precondition;
* **125/126** a crash mid-run, and a database whose `foreign_keys` did not take;
* **127/128/129** the three cancellation cases.

Cancellation, a lost compare-and-swap, and a `PRAGMA foreign_keys` that silently did not take
were each implemented on purpose and measured by nothing before this file.

The full 52–129 mapping — which case is enforced where, and the five places the implementation
reads differently from the case as written — is `docs/backend/B6_SPEC_CASE_MAP.md`.
`test_every_spec_case_has_a_named_home` at the bottom of this file parses that document, so
neither the mapping nor its counts can rot into a claim. Four of those five are design choices;
the fifth is case 53, where §5.4's hash material and §32's case text contradict each other and
the test asserts what is built while the map records the open question.

Names carry their case number so a reviewer can go from spec row to node id by eye.
"""
from __future__ import annotations

import ast
import random
import re
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

from core.fields import field_store as field_store_module
from core.fields.cache_integrity import VERDICT_MISMATCH, CsvCache
from core.fields.catalogue import FieldCatalogue
from core.fields.contracts import FunnelStage, Rejection
from core.fields.errors import (
    B6Error,
    CacheIntegrityFailure,
    Cancelled,
    ForeignKeysDisabled,
    MalformedResponse,
    RunInFlight,
)
from core.fields.field_store import RUN_STATES, TERMINAL_RUN_STATES, FieldStore
from core.fields.funnel import STATUS_ABANDONED
from core.fields.reason_codes import ReasonCode
from core.fields.service import startup_reconcile

from .b5_fixtures import prereg_fields
from .test_b6_expanded_contracts import (
    REPO_ROOT,
    SCOPE,
    _Client,
    _Fetcher,
    _make_harness,
    _rows,
    _tree,
    _write_mode_opens,
)
from .test_field_catalogue import cache_root

NOW = "2026-01-01T00:00:00+00:00"


def _run(harness: dict[str, Any], **kwargs: Any):
    return harness["funnel"].run(
        snapshot_id=harness["snapshot"].snapshot_id,
        scope=SCOPE,
        prereg_id=harness["prereg"].preregistration_id,
        **kwargs,
    )


# ---------------------------------------------------------------------------
# Snapshot and paging (52-63)
# ---------------------------------------------------------------------------


def test_53_a_changed_description_moves_the_prompt_hash_not_the_pin_hash(tmp_path):
    """Case 52's other half, and case 53 — where two parts of the spec disagree.

    §5.4 fixes the material `snapshot_hash` is taken over: `(field_id, type, coverage,
    turnover, userCount, alphaCount, pyramidMultiplier, dataset, category, subcategory)`.
    `description` is not in that list. Case 53 asks that changing one description change the
    hash. Both cannot hold, and the implementation follows §5.4 — see divergence 5 in
    `docs/backend/B6_SPEC_CASE_MAP.md`, which is where the conflict is recorded for a human
    to settle rather than quietly resolved here.

    What this asserts is therefore the state of affairs as built, in all three directions:

    * two sweeps over the same rows agree, or a replay could never check itself;
    * a changed *description* does not move the pin's hash — the identity is over the
      measured metadata, and prose is untrusted material that arrives wrapped;
    * a changed *coverage* does move it, so the hash is not inert; and
    * the changed description does move `prompt_hash`, which is the consequence that
      matters: §22's idempotency key covers the description digests, so an edited
      description cannot silently inherit the model answer given for the old one.
    """
    base = _rows(12)
    left = _make_harness(tmp_path, rows=[dict(row) for row in base])
    right = _make_harness(tmp_path, rows=[dict(row) for row in base])
    assert left["snapshot"].snapshot_hash
    assert left["snapshot"].snapshot_hash == right["snapshot"].snapshot_hash

    reworded = [dict(row) for row in base]
    reworded[7]["description"] = str(reworded[7]["description"]) + " (restated)"
    prose = _make_harness(tmp_path, rows=reworded)
    assert prose["snapshot"].snapshot_hash == left["snapshot"].snapshot_hash

    remeasured = [dict(row) for row in base]
    remeasured[7]["coverage"] = float(remeasured[7]["coverage"]) - 0.01
    measured = _make_harness(tmp_path, rows=remeasured)
    assert measured["snapshot"].snapshot_hash != left["snapshot"].snapshot_hash

    original_run = _run(left)
    reworded_run = _run(prose)
    original_prompt = left["store"].screen_result_row(original_run.run_id)["prompt_hash"]
    reworded_prompt = prose["store"].screen_result_row(reworded_run.run_id)["prompt_hash"]
    assert original_prompt and reworded_prompt
    assert original_prompt != reworded_prompt


def test_63_a_zero_field_snapshot_is_complete_not_an_error(tmp_path):
    """E-1. An empty catalogue answer is a fact about the platform, not a failure.

    ``UNAVAILABLE`` would say "we could not read the catalogue", which is false here and
    would send a caller to the cache for rows the platform says do not exist. The pin is
    terminal, complete, and empty.
    """
    harness = _make_harness(tmp_path, rows=[])
    snapshot = harness["snapshot"]
    assert snapshot.status == "COMPLETE"
    assert snapshot.field_count == 0
    assert snapshot.partial_reason in (None, "")
    assert len(harness["catalogue"].all_fields(snapshot.snapshot_id)) == 0
    assert harness["store"].snapshot_fields(snapshot.snapshot_id) == []


# ---------------------------------------------------------------------------
# Deterministic stages (64-75)
# ---------------------------------------------------------------------------


def test_67_a_replay_makes_no_model_call(tmp_path):
    """The model is called once, when the run happens, and never again.

    A replay that re-asked the model would not be a replay: the answer could differ, and
    the comparison it exists to make — recorded hashes against recomputed ones — would be
    measuring the model's mood rather than the funnel's determinism. It would also spend
    money every time a reviewer checked an old run.
    """
    harness = _make_harness(tmp_path, rows=_rows(6))
    run = _run(harness)
    assert harness["client"].calls == 1
    stored = harness["store"].screen_result_row(run.run_id)
    assert stored is not None

    replayed = harness["funnel"].replay(run.run_id)
    assert replayed is not None
    assert harness["client"].calls == 1
    assert harness["funnel"].replayed_screen(run.run_id) is not None


def _random_rows(rng: random.Random, count: int) -> list[dict[str, Any]]:
    """Rows shaped like the platform's, with the stage-relevant values randomised.

    Coverage straddles the frozen 0.5 minimum and the type straddles the vector gate, so
    each trial rejects a different, unpredictable subset. The ids stay dense and sorted so
    a failure is reproducible from the seed alone. The first three rows are pinned above the
    coverage floor: a population where *everything* is rejected would exercise the empty
    shortlist rather than the monotonicity this test is about, and that case has its own
    tests.
    """
    rows: list[dict[str, Any]] = []
    for idx in range(count):
        vector = rng.random() < 0.3
        pinned = idx < 3
        rows.append(
            {
                "id": f"fld_{idx:04d}",
                "description": f"signal {idx} " + "x" * rng.randrange(1, 40),
                "dataset": rng.choice(["pv1", "fnd6"]),
                "type": "MATRIX" if pinned or not vector else "VECTOR",
                "category": "Price Volume" if pinned else rng.choice(
                    ["Price Volume", "Fundamental", "Analyst"]
                ),
                "coverage": 0.95 if pinned else round(rng.random(), 3),
                "turnover": round(rng.random(), 3),
            }
        )
    return rows


@pytest.mark.parametrize("seed", [11, 6829, 40415, 91243, 500009])
def test_68_no_stage_emits_more_than_it_was_given(tmp_path, seed):
    """The funnel's one monotonicity law, over input it did not choose.

    A stage may reject and it may pass through; it may never *add*. A stage whose output
    outgrew its input would mean a field entered the shortlist without passing the gates in
    front of it — which is what the `CHECK` in `fld_funnel_stage` refuses at the row level
    (N-11) and what this asserts at the run level, on five randomised populations rather
    than the one hand-picked fixture the other tests share.

    The chain is asserted too: each stage's input is the previous stage's output, so no
    stage can be handed a set the stage before it never produced.
    """
    rng = random.Random(seed)
    harness = _make_harness(tmp_path, rows=_random_rows(rng, rng.randrange(4, 40)))
    run = _run(harness)
    stage_rows = harness["store"].stage_rows(run.run_id)
    assert len(stage_rows) == 7
    for row in stage_rows:
        assert int(row["output_count"]) <= int(row["input_count"]), row["name"]
        assert int(row["output_count"]) >= 0
    for earlier, later in zip(stage_rows, stage_rows[1:]):
        assert int(earlier["output_count"]) == int(later["input_count"])
    assert len(run.final_shortlist) <= int(stage_rows[0]["input_count"])


# ---------------------------------------------------------------------------
# Cache integrity (93-98)
# ---------------------------------------------------------------------------


def test_96_a_mismatch_never_rewrites_the_manifest(tmp_path):
    """The manifest is the human's signature on the bytes. A mismatch is not permission.

    "The file changed, so update the recorded hash" is the shape of every trust-on-first-use
    failure: the poisoned bytes become the vouched bytes, and the next verification passes.
    So the bytes of the manifest are compared before and after both a `check` and a refused
    read, and the mismatch is recorded in `fld_cache_manifest_check` instead — evidence, in a
    table nobody can edit, rather than a repair.
    """
    root, manifest = cache_root(tmp_path, corrupt="pv1.csv")
    before = manifest.read_bytes()
    store = FieldStore(tmp_path / "manifest-not-updated.db")
    cache = CsvCache(root, manifest_path=manifest, store=store)

    check = cache.check("pv1.csv", now=NOW)
    assert check.verdict == VERDICT_MISMATCH
    assert not check.readable
    assert manifest.read_bytes() == before

    with pytest.raises(CacheIntegrityFailure):
        cache.open_text("pv1.csv", now=NOW)
    assert manifest.read_bytes() == before
    assert "pv1.csv" in cache.unreadable

    recorded = [row for row in store.manifest_check_rows() if row["path"] == "pv1.csv"]
    assert recorded and all(row["verdict"] == VERDICT_MISMATCH for row in recorded)


_MUTATING_METHODS = frozenset(
    {"write_text", "write_bytes", "unlink", "rename", "replace", "touch", "chmod", "mkdir",
     "rmdir", "symlink_to", "hardlink_to", "dump"}
)

#: ``Path.replace`` takes one argument; ``str.replace`` takes two. Only the first mutates a
#: filesystem, and `_safe_relative` legitimately calls the second to normalise separators, so
#: matching on the name alone would report a rewrite that does not exist.
_ARITY_1_ONLY = frozenset({"replace"})


def _mutating_calls(tree: ast.Module) -> list[str]:
    hits: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            continue
        name = node.func.attr
        if name not in _MUTATING_METHODS:
            continue
        if name in _ARITY_1_ONLY and len(node.args) != 1:
            continue
        hits.append(f"{name}:{node.lineno}")
    return hits


def test_97_nothing_in_b6_can_write_a_manifest(tmp_path):
    """Case 97 asks that a programmatic update raise. B6 goes further: there is no update.

    The case is written for a module that *has* an update path and gates it behind a human
    plus an audit row. `core/fields/cache_integrity.py` has no such path — no write-mode
    `open`, no `write_text`, no `json.dump` — so a programmatic update cannot raise for the
    simple reason that it cannot be spelled. That is the stronger property, and it is the one
    asserted here, structurally, so adding a writer later fails this test rather than
    silently acquiring the ability.

    The consequence is recorded in `docs/backend/B6_SPEC_CASE_MAP.md` rather than hidden: the
    audit-row half of case 97 is unimplemented because the operation it audits does not
    exist. A manifest is changed by a human editing the checked-in file and committing it,
    where review and `git` are the audit trail.
    """
    source = REPO_ROOT / "core/fields/cache_integrity.py"
    assert source.is_file()
    assert _write_mode_opens((source,)) == []

    # Guard for the guard: the arity discriminator must still catch a one-argument
    # `replace`, or narrowing it would have quietly disarmed the scan below.
    probe = ast.parse("p.replace(q)\ns.replace('a', 'b')\np.write_text(s)\n")
    assert [hit.split(":")[0] for hit in _mutating_calls(probe)] == ["replace", "write_text"]

    offenders = _mutating_calls(_tree(source))
    assert offenders == [], f"cache_integrity.py mutates the filesystem: {offenders}"

    # Matched on whole `_`-separated words, not substrings: `dataset_fields` contains "set"
    # and is a reader, and a scan that flags it would have to be loosened until it flags
    # nothing.
    _MUTATION_VERBS = frozenset({"update", "write", "rewrite", "refresh", "repair", "set", "save"})
    promised = [
        name
        for name in dir(CsvCache)
        if not name.startswith("_") and _MUTATION_VERBS & set(name.split("_"))
    ]
    assert promised == [], f"CsvCache offers a mutation API: {promised}"


# ---------------------------------------------------------------------------
# Model stages (99-108)
# ---------------------------------------------------------------------------


class _FreeTextReasonClient(_Client):
    """A model that rejects a real candidate for a reason that is not in the enumeration."""

    def __call__(self, prompt):
        answer = super().__call__(prompt)
        eligible = list(answer.get("eligible") or ())
        if not eligible:
            return answer
        first = eligible.pop(0)
        return {
            **answer,
            "eligible": eligible,
            "rejected": [
                {
                    "field_id": first["field_id"],
                    "reason_code": "not selected",
                    "why": "it did not feel right",
                }
            ],
        }


def test_101_a_free_text_rejection_reason_is_refused_and_never_mapped(tmp_path):
    """"not selected" is not a reason code, and guessing which one it meant is worse.

    The tempting repair is a lookup table from prose to enum. It cannot be right: the enum
    members carry citations to the documents that justify them, so mapping invented prose
    onto one attributes a rejection to a rule the model never read. The whole answer is
    refused, the run fails with `MALFORMED_RESPONSE`, and — case 102's rule, asserted here
    again because the two travel together — no second call is made to ask more nicely.
    """
    harness = _make_harness(tmp_path, rows=_rows(4), model=_FreeTextReasonClient())
    with pytest.raises(MalformedResponse):
        _run(harness, run_id="fr_free_text_reason")
    assert harness["client"].calls == 1

    row = harness["store"].run_row("fr_free_text_reason")
    assert row is not None
    assert row["status"] == "FAILED"
    assert row["partial_reason"] == ReasonCode.MALFORMED_RESPONSE.value
    assert row["run_hash"] is None
    assert harness["store"].screen_result_row("fr_free_text_reason") is None


# ---------------------------------------------------------------------------
# Determinism, transactions, crash (116-126)
# ---------------------------------------------------------------------------


def _second_prereg(harness: dict[str, Any]):
    """A second frozen preregistration in the same database, for the E-29 boundary."""
    created = harness["prereg_store"].create(
        hypothesis_version_id="hv2",
        family_id="fam_second",
        program_id="prog1",
        fields=prereg_fields(
            allowed_datasets=["pv1", "fnd6"],
            allowed_fields=["fld_0000"],
            coverage_min=0.5,
            max_categories=2,
            shortlist_target=20,
            retrieval_cutoff=2000,
            retrieval_seed=11,
            max_candidates_per_call=2000,
            max_batches_per_run=2,
            max_rounds=2,
            max_variants=5,
            target_pyramid_bucket=None,
        ),
        rule_bundle_hash="rb1",
    )
    return harness["prereg_store"].freeze(created.preregistration_id, frozen_by="ratan")


def test_118_a_different_preregistration_may_run_while_another_is_in_flight(tmp_path):
    """E-29. The in-flight guard is per preregistration, and that is the whole point.

    F-20 exists so two runs cannot race under one frozen set of thresholds, where the second
    would be indistinguishable from the first in the record. Two *different* preregistrations
    are two different questions; blocking the second would make the guard a global lock and
    serialise unrelated work. The boundary is asserted in both directions: the other prereg's
    run is refused, this one's is not.
    """
    harness = _make_harness(tmp_path, rows=_rows(6))
    other = _second_prereg(harness)
    harness["store"].insert_run(
        run_id="fr_other_in_flight",
        hypothesis_version_id="hv2",
        family_id="fam_second",
        snapshot_id=harness["snapshot"].snapshot_id,
        preregistration_id=other.preregistration_id,
        started_at=NOW,
        rule_book_version="rb1",
        profile_version="p1",
    )
    assert harness["funnel"].in_flight() == {other.preregistration_id: "fr_other_in_flight"}

    run = _run(harness)
    assert run.status in {"COMPLETE", "PARTIAL"}
    assert run.run_id != "fr_other_in_flight"

    with pytest.raises(RunInFlight):
        harness["funnel"].run(
            snapshot_id=harness["snapshot"].snapshot_id,
            scope=SCOPE,
            prereg_id=other.preregistration_id,
        )


def test_120_a_stage_row_and_its_rejections_land_together_or_not_at_all(tmp_path, monkeypatch):
    """§23.1, with the failure injected between the two writes the spec names.

    Two transactions instead of one would let a crash leave a stage row claiming
    `rejection_count=137` with no rejection rows behind it — a funnel that reports it can
    explain 137 fields and then cannot. The injected `RuntimeError` stands in for that crash.
    The second half of the test removes the injection and repeats the call, because a test
    that only ever observes an empty table cannot tell "rolled back" from "never wrote".
    """
    harness = _make_harness(tmp_path, rows=_rows(4))
    store = harness["store"]
    snapshot_id = harness["snapshot"].snapshot_id
    store.insert_run(
        run_id="fr_atomic_stage",
        hypothesis_version_id="hv1",
        family_id="fam_atomic",
        snapshot_id=snapshot_id,
        preregistration_id=harness["prereg"].preregistration_id,
        started_at=NOW,
        rule_book_version="rb1",
        profile_version="p1",
    )
    rejection = Rejection(
        "fld_0001", 1, ReasonCode.LOW_COVERAGE, ReasonCode.LOW_COVERAGE.citation,
        "coverage below the frozen minimum", snapshot_id,
    )
    stage = FunnelStage(
        stage=1, name="filters", kind="DETERMINISTIC_LOCAL", input_count=4, output_count=3,
        rejections=(rejection,), duration_ms=1, source="LOCAL", snapshot_id=snapshot_id,
        request_count=0, rejection_count=1, deterministic_hash="a" * 64,
    )

    def boom(connection, **kwargs):
        raise RuntimeError("crash between the stage row and its rejections")

    monkeypatch.setattr(field_store_module, "_insert_rejection_rows", boom)
    with pytest.raises(RuntimeError):
        store.record_stage(run_id="fr_atomic_stage", stage=stage, rejections=(rejection,))
    assert store.stage_rows("fr_atomic_stage") == []
    assert store.rejection_rows("fr_atomic_stage") == []

    monkeypatch.undo()
    written = store.record_stage(run_id="fr_atomic_stage", stage=stage, rejections=(rejection,))
    assert written == 1
    assert len(store.stage_rows("fr_atomic_stage")) == 1
    assert len(store.rejection_rows("fr_atomic_stage")) == 1


def _functions_with_guarded_updates(path: Path) -> dict[str, bool]:
    """Every function containing an `UPDATE` statement, and whether it checks the rowcount.

    Found by parse rather than by reading: the point of the case is *each* guarded UPDATE, and
    a hand-kept list of them is exactly the thing that goes stale when the eighth is added.
    An `ON CONFLICT ... DO UPDATE` is not in scope — an upsert has no precondition to lose.
    """
    found: dict[str, bool] = {}
    for node in ast.walk(_tree(path)):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        updates = [
            child
            for child in ast.walk(node)
            if isinstance(child, ast.Constant)
            and isinstance(child.value, str)
            and child.value.lstrip().upper().startswith("UPDATE ")
        ]
        if not updates:
            continue
        guarded = any(
            isinstance(child, ast.Call)
            and isinstance(child.func, ast.Name)
            and child.func.id == "_guard"
            for child in ast.walk(node)
        )
        found[node.name] = guarded
    return found


def test_123_every_guarded_update_raises_on_a_stale_precondition(tmp_path):
    """Case 123, both halves: every UPDATE is checked, and the check is observable.

    `sqlite3` reports a `WHERE` clause that matched nothing as a successful statement with
    `rowcount == 0`. Every compare-and-swap in the store therefore ends in `_guard`, because
    the alternative — a closure that silently did nothing — is the failure where a run looks
    closed to the caller and stays `RUNNING` in the database, holding its F-20 slot for ever.

    The structural half asserts that no UPDATE in `field_store.py` skips the guard, so a new
    one cannot arrive unguarded. The behavioural half drives two of them for real: a run that
    is already terminal, and an approval for a draft that does not exist.
    """
    functions = _functions_with_guarded_updates(REPO_ROOT / "core/fields/field_store.py")
    assert len(functions) >= 5, f"the UPDATE scan found too little to be believable: {functions}"
    unguarded = sorted(name for name, guarded in functions.items() if not guarded)
    assert unguarded == [], f"these UPDATEs never check their rowcount: {unguarded}"

    harness = _make_harness(tmp_path, rows=_rows(4))
    run = _run(harness)
    assert harness["store"].run_row(run.run_id)["status"] in TERMINAL_RUN_STATES

    with pytest.raises(B6Error) as closure:
        harness["store"].finish_run(
            run_id=run.run_id, status="COMPLETE", finished_at=NOW, stage_count=7,
            final_shortlist=(), run_hash=None, determinism_hash=None,
        )
    assert closure.value.reason_code == "LOST_COMPARE_AND_SWAP"

    with pytest.raises(B6Error) as approval:
        harness["store"].approve_draft(
            draft_id="drf_does_not_exist", human_id="ratan", bundle_hash="rb1", approved_at=NOW,
        )
    assert approval.value.reason_code == "LOST_COMPARE_AND_SWAP"


def test_125_a_crash_midrun_fails_the_run_and_keeps_its_stage_rows(tmp_path):
    """§24 steps 4-5. The run is closed as failed; the evidence of how far it got stays.

    Deleting the orphan stage rows would be tidier and would destroy the only record of what
    the crashed run had already computed. They are kept and *reported* — `orphan_stage_runs`
    is a finding, not a cleanup queue — and the run gets no `run_hash`, because a run that
    never finished has nothing to be identified by. It is also not resumed: §24 forbids
    continuing a half-swept catalogue or a half-run funnel.
    """
    harness = _make_harness(tmp_path, rows=_rows(4))
    store = harness["store"]
    snapshot_id = harness["snapshot"].snapshot_id
    store.insert_run(
        run_id="fr_crashed",
        hypothesis_version_id="hv1",
        family_id="fam_crashed",
        snapshot_id=snapshot_id,
        preregistration_id=harness["prereg"].preregistration_id,
        started_at=NOW,
        rule_book_version="rb1",
        profile_version="p1",
    )
    for stage_number in (1, 2):
        store.record_stage(
            run_id="fr_crashed",
            stage=FunnelStage(
                stage=stage_number, name=f"stage{stage_number}", kind="DETERMINISTIC_LOCAL",
                input_count=4, output_count=4, rejections=(), duration_ms=1, source="LOCAL",
                snapshot_id=snapshot_id, request_count=0, rejection_count=0,
                deterministic_hash=str(stage_number) * 64,
            ),
        )

    report = startup_reconcile(store, now=NOW)
    assert "fr_crashed" in report.runs_failed
    assert "fr_crashed" in report.orphan_stage_runs
    assert report.in_flight == {}
    assert report.events_replayed == 0
    assert report.foreign_keys_on is True

    row = store.run_row("fr_crashed")
    assert row["status"] == "FAILED"
    assert row["partial_reason"] == "CRASH_DURING_RUN"
    assert row["run_hash"] is None
    assert row["finished_at"] == NOW
    assert int(row["stage_count"]) == 2
    assert [int(item["stage"]) for item in store.stage_rows("fr_crashed")] == [1, 2]


class _LyingCursor:
    """A pragma read-back that answers "off"."""

    def fetchone(self):
        return (0,)


class _LyingConnection:
    """A real connection that lies about one pragma, and forwards everything else."""

    def __init__(self, real: sqlite3.Connection) -> None:
        self._real = real

    def __getattr__(self, name: str) -> Any:
        return getattr(self._real, name)

    def execute(self, sql: str, *args: Any) -> Any:
        if str(sql).strip() == "PRAGMA foreign_keys":
            return _LyingCursor()
        return self._real.execute(sql, *args)


def test_126_a_database_whose_foreign_keys_pragma_did_not_take_is_refused(tmp_path, monkeypatch):
    """§24 step 1. `PRAGMA foreign_keys=ON` is a request, so the answer is read back.

    SQLite defaults foreign keys **off**, applies the pragma per connection, and — the part
    that makes a read-back necessary — ignores it without error inside a transaction. A
    connection that quietly kept them off would make every link decorative: a run could point
    at a preregistration that was never written, and the row would look perfectly valid.

    Both read-backs are exercised, because they are independent: `FieldStore.connect` protects
    every connection the store makes, and `startup_reconcile` repeats the check so a store
    handed in already-built is verified too.
    """
    store = FieldStore(tmp_path / "fk-read-back.db")
    assert startup_reconcile(store, now=NOW).foreign_keys_on is True

    real_connect = sqlite3.connect

    def lying_connect(*args: Any, **kwargs: Any) -> Any:
        return _LyingConnection(real_connect(*args, **kwargs))

    monkeypatch.setattr(field_store_module.sqlite3, "connect", lying_connect)
    with pytest.raises(ForeignKeysDisabled):
        store.connect()
    monkeypatch.undo()
    store.connect().close()

    @contextmanager
    def lying_reading():
        yield _LyingConnection(real_connect(str(store.db_path)))

    monkeypatch.setattr(store, "reading", lying_reading)
    with pytest.raises(ForeignKeysDisabled):
        startup_reconcile(store, now=NOW)


# ---------------------------------------------------------------------------
# Cancellation (127-129)
# ---------------------------------------------------------------------------


def test_127_a_cancel_between_stages_abandons_the_run_without_a_hash(tmp_path):
    """E-27, and the one place the implementation reads differently from the case.

    The case calls the resulting status `CANCELLED`. `RUN_STATES` has no such member and
    deliberately: `ABANDONED` already means "a human stopped this", and a sixth status whose
    only distinction is *who* stopped it would have to be handled by every reader of the
    table. The cause is recorded in `partial_reason='CANCELLED'` instead, so nothing is lost.
    Asserted here in full so the divergence is visible rather than assumed.

    What matters more than the label: no `run_hash`. A hash is an identity claim over a
    completed computation, and half a funnel has no such claim to make — E-27 requires the
    row to carry none, which is why the store writes hashes at closure and not on the way in.
    The stage rows that did complete stay, and each still matches its own rejection rows: the
    cancellation check sits at the stage barrier, so the database never holds a fraction of a
    stage.
    """
    seen = {"barriers": 0}

    def cancelled() -> bool:
        seen["barriers"] += 1
        return seen["barriers"] > 3

    harness = _make_harness(tmp_path, rows=_rows(6))
    with pytest.raises(Cancelled):
        _run(harness, run_id="fr_cancel_between_stages", cancelled=cancelled)

    assert "CANCELLED" not in RUN_STATES
    row = harness["store"].run_row("fr_cancel_between_stages")
    assert row is not None
    assert row["status"] == STATUS_ABANDONED
    assert row["partial_reason"] == "CANCELLED"
    assert row["run_hash"] is None
    assert row["determinism_hash"] is None
    assert harness["client"].calls == 0

    stage_rows = harness["store"].stage_rows("fr_cancel_between_stages")
    assert 0 < len(stage_rows) < 7
    assert int(row["stage_count"]) == len(stage_rows)
    for stage_row in stage_rows:
        stage_number = int(stage_row["stage"])
        rejections = harness["store"].rejection_rows(
            "fr_cancel_between_stages", stage=stage_number
        )
        assert int(stage_row["rejection_count"]) == len(rejections)
    assert harness["funnel"].in_flight() == {}


class _StopsWhileThinking(_Client):
    """A model that answers, but the operator hits stop while it is answering."""

    def __init__(self, latch: dict[str, bool]) -> None:
        super().__init__()
        self._latch = latch

    def __call__(self, prompt):
        self._latch["stopped"] = True
        return super().__call__(prompt)


def test_128_a_cancel_during_the_model_call_discards_the_answer(tmp_path):
    """E-28. The answer arrived after the stop, so it is not recorded at all.

    Stage 7 gets its result with `persist=False`, reads the cancellation flag, and only then
    asks the screener to record it. That ordering is the whole case: storing first and
    deleting after would leave a `fld_screen_result` row in existence for a moment, and the
    table is append-only by trigger, so there would be no way back. A model answer that a
    human paid for and then stopped waiting for is dropped, not filed.
    """
    latch = {"stopped": False}
    harness = _make_harness(tmp_path, rows=_rows(6), model=_StopsWhileThinking(latch))
    with pytest.raises(Cancelled):
        _run(harness, run_id="fr_cancel_in_call", cancelled=lambda: latch["stopped"])

    assert harness["client"].calls == 1
    assert harness["store"].screen_result_row("fr_cancel_in_call") is None
    row = harness["store"].run_row("fr_cancel_in_call")
    assert row["status"] == STATUS_ABANDONED
    assert row["partial_reason"] == "CANCELLED"
    assert row["run_hash"] is None
    stages = [int(item["stage"]) for item in harness["store"].stage_rows("fr_cancel_in_call")]
    assert stages == [1, 2, 3, 4, 5, 6]
    assert 7 not in stages


def test_129_a_cancel_between_pages_never_leaves_a_complete_pin(tmp_path):
    """The sweep stopped early, so the pin says `UNAVAILABLE` and holds no rows.

    A partially swept catalogue marked `COMPLETE` is the worst outcome available here: every
    downstream stage reads the pin and would silently work from a fraction of the platform's
    fields, with nothing in the record to say so. `PARTIAL` would be almost as bad — it means
    "this is as far as the budget got", a claim about the platform, and a human pressing stop
    is not a fact about the platform. The rows fetched so far are discarded rather than pinned.

    The two halves of "why" live in two places on purpose: the row's `partial_reason` carries
    the prose a human reads, and the machine-readable `reason_code` rides the
    `CATALOGUE_SNAPSHOT_UNAVAILABLE` event, so both are checked rather than assuming the
    column holds the enum.
    """
    fetched = {"pages": 0}
    events: list[tuple[str, dict[str, Any]]] = []

    def hook(offset: int) -> None:
        fetched["pages"] += 1

    store = FieldStore(tmp_path / "cancel-between-pages.db")
    catalogue = FieldCatalogue(
        store,
        fetcher=_Fetcher(_rows(300), page_hook=hook),
        on_event=lambda name, payload: events.append((name, dict(payload))),
    )
    with pytest.raises(Cancelled):
        catalogue.snapshot(
            scope=SCOPE, filters={}, request_budget=250, limit=50,
            cancelled=lambda: fetched["pages"] >= 2,
        )

    assert fetched["pages"] == 2
    rows = store.snapshot_rows()
    assert len(rows) == 1
    pinned = rows[0]
    assert pinned["status"] == "UNAVAILABLE"
    assert pinned["status"] != "COMPLETE"
    assert pinned["partial_reason"] == "cancelled between pages"
    assert pinned["snapshot_hash"] is None
    assert store.snapshot_fields(str(pinned["snapshot_id"])) == []
    assert int(pinned["request_count"]) == 2

    unavailable = [payload for name, payload in events if name == "CATALOGUE_SNAPSHOT_UNAVAILABLE"]
    assert len(unavailable) == 1
    assert unavailable[0]["reason_code"] == ReasonCode.CANCELLED.value
    assert unavailable[0]["snapshot_id"] == pinned["snapshot_id"]


# ---------------------------------------------------------------------------
# The map itself
# ---------------------------------------------------------------------------

SPEC_CASE_MAP = REPO_ROOT / "docs" / "backend" / "B6_SPEC_CASE_MAP.md"

#: A row of the mapping table: ``| 96 | ... |``.
_CASE_ROW = re.compile(r"^\|\s*(\d{2,3})\s*\|(.*)$", re.MULTILINE)

#: ``tests/<file>.py::<function>`` as cited in the table.
_NODE_ID = re.compile(r"`tests/([A-Za-z0-9_]+)\.py::(test_[A-Za-z0-9_]+)`")


def test_every_spec_case_has_a_named_home(tmp_path):
    """§36 item 1 is a claim about 78 numbered cases. This is what makes it checkable.

    "Tests 52–129 pass" cannot be verified by running the suite, because nothing in the suite
    knows which node id answers case 96. The mapping lives in a document, and a document is
    exactly where such a claim rots: the coverage map was found citing seven node ids that
    did not exist. So the map is parsed here — every case in 52–129 appears exactly once,
    every row names at least one test, and every node id it names resolves to a function that
    is really defined. A case that is genuinely uncovered has to say so in the row and will
    fail this test, which is the intended outcome: better a red test than a green document.

    The map's four closing counts are recomputed from the table and compared with the prose,
    for the same reason: a tally maintained by hand beside a machine-readable table drifts,
    and the first draft of that paragraph was wrong (it said 52 pre-covered against a table
    that says 62).
    """
    del tmp_path
    assert SPEC_CASE_MAP.is_file(), f"the spec case map is missing: {SPEC_CASE_MAP}"
    text = SPEC_CASE_MAP.read_text(encoding="utf-8")

    rows = {int(number): body for number, body in _CASE_ROW.findall(text)}
    expected = set(range(52, 130))
    assert not expected - set(rows), f"cases with no row in the map: {sorted(expected - set(rows))}"
    assert not set(rows) - expected, f"the map claims cases that do not exist: {sorted(set(rows) - expected)}"

    defined: dict[str, set[str]] = {}
    missing: list[str] = []
    empty: list[int] = []
    for number in sorted(expected):
        citations = _NODE_ID.findall(rows[number])
        if not citations:
            empty.append(number)
            continue
        for module, function in citations:
            path = REPO_ROOT / "tests" / f"{module}.py"
            if not path.is_file():
                missing.append(f"{module}.py (file absent, cited for case {number})")
                continue
            if module not in defined:
                defined[module] = {
                    node.name
                    for node in ast.walk(_tree(path))
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                }
            if function not in defined[module]:
                missing.append(f"case {number}: tests/{module}.py::{function}")
    assert empty == [], f"cases whose row names no test: {empty}"
    assert missing == [], "the map cites node ids that do not exist: " + "; ".join(missing)

    # The map's closing paragraph states four counts. A hand-maintained tally next to a
    # machine-readable table is the same failure mode as a hand-maintained citation, so the
    # counts are recomputed from the table and checked against the prose. The numbers are
    # parsed out of the document rather than pinned here, so this stays a consistency check
    # and not a second place to update.
    stated = {
        label: int(value)
        for label, value in re.findall(
            r"\*\*(pre-covered|newly cited|new-only|divergences):\s*(\d+)\*\*", text
        )
    }
    assert set(stated) == {"pre-covered", "newly cited", "new-only", "divergences"}, (
        f"the map's closing counts are not all stated: {sorted(stated)}"
    )
    this_file = "tests/test_b6_spec_cases.py"
    computed = {
        "pre-covered": sum(1 for body in rows.values() if this_file not in body),
        "newly cited": sum(1 for body in rows.values() if this_file in body),
        "new-only": sum(
            1 for body in rows.values() if this_file in body and body.count("tests/") == 1
        ),
        "divergences": sum(1 for body in rows.values() if "divergence" in body),
    }
    assert computed == stated, f"the map's prose disagrees with its table: {computed} vs {stated}"
    assert computed["pre-covered"] + computed["newly cited"] == len(expected)
