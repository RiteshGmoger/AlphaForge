"""`B6.md` §16 tests 7–12 — the funnel itself, over a real B5→B6 seam.

Every assertion here is made against what the **database** hands back, not against the
`FunnelRun` the call returned, because those are two different code paths and only one of
them feeds the UI. `funnel.stages()` used to read its rows back with `rejections=()`
hard-coded, so a stage that had recorded `rejection_count=1` reported an empty tuple to
every caller — the reason-free rejection §3.1 calls a bug, produced on the way *out* of the
store rather than on the way in. `test_read_back_stage_carries_its_rejections` is that
regression, and it is the reason this file drives a whole run instead of unit-testing
`filters.py` a second time.

Population figures are never asserted as equalities (N-23): `B6.md` documents 86,995 fields
reducing to ~15, and this fixture reduces 7 to 4. What is asserted is the *shape* of the
reduction — monotone counts, a reason for every drop, a fixed stage order, one model call —
which is what a change from 86,995 to 90,000 would leave untouched.
"""
from __future__ import annotations

import re

import pytest

from core.fields.catalogue import FieldCatalogue
from core.fields.contracts import FieldScope
from core.fields.field_store import FieldStore
from core.fields.funnel import Funnel
from core.governance.preregistration import PreregistrationStore
from core.scouts.semantic_screener import SemanticScreener

from .b5_fixtures import prereg_fields

SCOPE = FieldScope("EQUITY", "USA", 1, "TOP3000")
KINDS = frozenset({"DETERMINISTIC_API", "DETERMINISTIC_LOCAL", "MODEL"})

ROWS = [
    {"id": "close", "type": "MATRIX", "coverage": 0.95, "category": "Price Volume",
     "dataset": "pv1", "description": "daily close price momentum"},
    {"id": "vec_sent", "type": "VECTOR", "coverage": 0.80, "category": "Sentiment",
     "dataset": "scl15", "description": "sentiment vector momentum", "turnover": 1.3},
    {"id": "lowcov", "type": "MATRIX", "coverage": 0.10, "category": "Fundamental",
     "dataset": "fnd6", "description": "sparse fundamental momentum"},
    {"id": "multicat", "type": "MATRIX", "coverage": 0.90, "category": "A,B,C",
     "dataset": "mix", "description": "three category field momentum"},
    {"id": "unrelated", "type": "MATRIX", "coverage": 0.99, "category": "Price Volume",
     "dataset": "pv1", "description": "zzz nothing at all"},
    {"id": "anl14_recvalue", "type": "VECTOR", "coverage": 0.7, "category": "Analyst",
     "dataset": "anl14", "description": "broker recommendation values momentum"},
    {"id": "anl14_rec_broker", "type": "VECTOR", "coverage": 0.7, "category": "Analyst",
     "dataset": "anl14", "description": "broker ids momentum"},
]

#: The 13 frozen B5 fields from the shared helper, plus the six thresholds B6 reads out of
#: a preregistration. Nothing here is a B6 default: §9.2 forbids the funnel from supplying
#: its own, so a threshold this fixture omits is a threshold the run must not apply.
FROZEN = prereg_fields(
    allowed_datasets=["pv1", "scl15", "anl14"], allowed_fields=["close"],
    allowed_operators=["rank"], allowed_settings_ranges={}, max_variants=5, max_rounds=2,
    stopping_rule="budget", target_pyramid_bucket=None,
    coverage_min=0.5, max_categories=2, retrieval_cutoff=10, retrieval_seed=7,
    shortlist_target=3, hypothesis_text="momentum in price and sentiment",
)


class Fetcher:
    """The catalogue's transport. Pages `ROWS` so no HTTP happens (§19: no live endpoint)."""

    def page_data_fields(self, *, region, delay, universe, instrument_type,
                         offset=0, limit=50, transport=None, **filters):
        del region, delay, universe, instrument_type, transport, filters
        return {"count": len(ROWS), "results": ROWS[offset:offset + limit]}

    def field_details(self, field_id, **kwargs):
        del field_id, kwargs
        return {}


class CountingClient:
    """The cheap-tier model, counted.

    `B6.md` test 42 — "it is the only model call in B6" — is asserted here by *counting
    calls* rather than by grepping for `LLMClient`. The screener takes an injected callable,
    so a grep over `core/fields core/scouts` returns zero hits whether the rule holds or not.
    """

    def __init__(self) -> None:
        self.calls = 0
        self.prompts: list[str] = []

    def __call__(self, prompt):
        self.calls += 1
        self.prompts.append(str(prompt))
        text = str(prompt)
        ids = re.findall(r'"field_id":\s*"([^"]+)"', text) or \
            re.findall(r"'field_id':\s*'([^']+)'", text)
        eligible, rejected = [], []
        for field_id in dict.fromkeys(ids):
            block = text.split(field_id, 1)[1][:400] if field_id in text else ""
            if "momentum" in block:
                eligible.append({"field_id": field_id, "dataset": "", "category": "",
                                 "why": "description states momentum"})
            else:
                rejected.append({"field_id": field_id,
                                 "reason_code": "SEMANTIC_NOT_RELEVANT",
                                 "why": "no momentum semantics in the description"})
        return {"eligible": eligible, "rejected": rejected, "missing_metadata": [],
                "operator_conflicts": [], "paired_vectors": []}


class Seam:
    """One frozen preregistration, one pinned snapshot, one funnel, in one database."""

    def __init__(self, db_path) -> None:
        self.events: list[tuple[str, dict]] = []
        self.client = CountingClient()
        self.prereg_store = PreregistrationStore(db_path=db_path)
        record = self.prereg_store.create(
            hypothesis_version_id="hv1", family_id="fam1", program_id="prog1",
            fields=dict(FROZEN), rule_bundle_hash="rb1",
        )
        self.prereg = self.prereg_store.freeze(record.preregistration_id, frozen_by="tests")
        self.store = FieldStore(db_path)
        self.catalogue = FieldCatalogue(self.store, fetcher=Fetcher())
        self.snapshot = self.catalogue.snapshot(scope=SCOPE, filters={}, request_budget=5)
        self.screener = SemanticScreener(
            client=self.client, store=self.store, model_name="cheap",
            snapshot_ids=lambda sid: frozenset(
                field.field_id for field in self.catalogue.all_fields(sid)),
            on_event=lambda name, payload: self.events.append((name, dict(payload))),
        )
        self.funnel = Funnel(
            self.catalogue, store=self.store, screener=self.screener,
            preregistrations=self.prereg_store, model_name="cheap", profile_version="p1",
            rule_book_version="rb1",
            on_event=lambda name, payload: self.events.append((name, dict(payload))),
        )

    def run(self):
        return self.funnel.run(snapshot_id=self.snapshot.snapshot_id, scope=SCOPE,
                               prereg_id=self.prereg.preregistration_id)


@pytest.fixture()
def seam(tmp_path):
    return Seam(tmp_path / "funnel.db")


@pytest.fixture()
def completed(seam):
    """A finished run plus the stages **as the database has them**."""
    run = seam.run()
    assert run.status == "COMPLETE", run.partial_reason
    return seam, run, seam.funnel.stages(run.run_id)


def test_all_seven_stages_run_with_input_and_output_counts(completed):
    """§16 test 7. Seven rows, and each one's output is its successor's input."""
    _, run, stages = completed
    assert len(stages) == 7
    assert run.stage_count == 7
    for stage in stages:
        assert stage.input_count >= stage.output_count >= 0
        assert stage.name
    for earlier, later in zip(stages, stages[1:]):
        assert earlier.output_count == later.input_count


def test_every_stage_is_labelled_with_a_known_kind(completed):
    """§16 test 8, and §17's "six of seven stages deterministic; exactly one model call"."""
    _, _, stages = completed
    assert {stage.kind for stage in stages} <= KINDS
    model_stages = [stage for stage in stages if stage.kind == "MODEL"]
    assert len(model_stages) == 1
    assert model_stages[0].stage == 7
    assert sum(1 for stage in stages if stage.kind.startswith("DETERMINISTIC")) == 6


def test_exactly_one_model_call_is_made(completed):
    """§16 test 42 / §17, measured on the injected client rather than grepped."""
    seam, _, _ = completed
    assert seam.client.calls == 1


def test_every_rejection_carries_a_reason(completed):
    """§16 test 9. A reason-free rejection fails this test — §3.1: it is a bug, not a gap."""
    seam, run, _ = completed
    rejections = seam.funnel.rejections(run.run_id)
    assert rejections
    for rejection in rejections:
        assert rejection.reason_code is not None
        assert str(rejection.reason_code.value).strip()
        assert rejection.field_id
        assert 1 <= rejection.stage <= 7


def test_read_back_stage_carries_its_rejections(completed):
    """The regression: `stages()` once returned `rejections=()` for every row.

    A stage claiming `rejection_count=1` while handing back an empty tuple is
    indistinguishable, to the UI that renders it, from a stage that dropped a field without
    a reason. Asserted per stage, and cross-checked against `fld_rejection` so the two
    read paths cannot drift apart.
    """
    seam, run, stages = completed
    assert sum(stage.rejection_count for stage in stages) > 0
    for stage in stages:
        assert len(stage.rejections) == stage.rejection_count
        assert all(item.stage == stage.stage for item in stage.rejections)
    from_stages = sorted((item.stage, item.field_id) for stage in stages
                         for item in stage.rejections)
    from_table = sorted((item.stage, item.field_id)
                        for item in seam.funnel.rejections(run.run_id))
    assert from_stages == from_table


def test_the_funnel_reduces_and_the_shortlist_honours_its_target(completed):
    """§16 test 10, as a shape rather than as 86,995 → 15 (N-23).

    What must hold at any catalogue size: the last stage's output is the shortlist, the
    shortlist is a subset of what went in, and it is smaller than the snapshot.
    """
    seam, run, stages = completed
    assert stages[0].input_count == seam.snapshot.field_count
    assert stages[-1].output_count == len(run.final_shortlist)
    assert 0 < len(run.final_shortlist) < seam.snapshot.field_count
    catalogued = {field.field_id for field in seam.catalogue.all_fields(seam.snapshot.snapshot_id)}
    assert set(run.final_shortlist) <= catalogued


def test_stage_order_is_fixed_and_recorded(completed):
    """§16 test 11. The order is spelled here so a reshuffle in `funnel.py` fails a test."""
    _, _, stages = completed
    expected = (
        (1, "availability", "DETERMINISTIC_API"),
        (2, "genius_tier", "DETERMINISTIC_LOCAL"),
        (3, "type", "DETERMINISTIC_LOCAL"),
        (4, "coverage", "DETERMINISTIC_API"),
        (5, "pyramid_category", "DETERMINISTIC_API"),
        (6, "ranked_retrieval", "DETERMINISTIC_LOCAL"),
        (7, "semantic_screen", "MODEL"),
    )
    assert tuple((s.stage, s.name, s.kind) for s in stages) == expected


def test_the_same_input_produces_the_same_output(seam):
    """§16 test 12 / invariant I6. Two runs over one pinned snapshot, compared on the
    determinism hash the store computes — not on the object graph, which carries timings."""
    first = seam.run()
    second = seam.run()
    assert first.run_id != second.run_id
    assert first.final_shortlist == second.final_shortlist
    first_hash = seam.store.determinism_hash(first.run_id)
    assert first_hash
    assert first_hash == seam.store.determinism_hash(second.run_id)
    # `run_hash` is UNIQUE, so the replay deliberately gives it up rather than colliding:
    # the agreement between two identical runs lives in `determinism_hash` instead.
    assert first.run_hash == first_hash
    assert second.run_hash is None
    assert seam.store.run_id_for_hash(first_hash) == first.run_id
    assert [(s.stage, s.input_count, s.output_count, s.deterministic_hash)
            for s in seam.funnel.stages(first.run_id)] == \
           [(s.stage, s.input_count, s.output_count, s.deterministic_hash)
            for s in seam.funnel.stages(second.run_id)]


def test_explain_partitions_the_snapshot(completed):
    """Every field in the snapshot either collected a rejection or survived — never both,
    never neither. `explain()` raising a third answer is the point: a field that matches
    neither means a stage dropped it silently."""
    seam, run, _ = completed
    rejected = {item.field_id for item in seam.funnel.rejections(run.run_id)}
    survived = set()
    for field in seam.catalogue.all_fields(seam.snapshot.snapshot_id):
        answer = seam.funnel.explain(field.field_id, run.run_id)
        if isinstance(answer, tuple):
            assert answer
            assert field.field_id in rejected
        else:
            assert answer.field_id == field.field_id
            survived.add(field.field_id)
    catalogued = {f.field_id for f in seam.catalogue.all_fields(seam.snapshot.snapshot_id)}
    assert rejected | survived == catalogued
    assert not (rejected & survived)
    assert set(run.final_shortlist) <= survived


def test_a_field_outside_the_snapshot_is_not_explained_away(completed):
    """The same partition from the other side: `explain()` must not answer for a field the
    run never saw, because an empty tuple there reads as "rejected for no reason"."""
    from core.fields.errors import FieldNotInSnapshot

    seam, run, _ = completed
    with pytest.raises(FieldNotInSnapshot):
        seam.funnel.explain("no_such_field", run.run_id)


def test_a_second_run_is_refused_while_the_first_is_open(seam):
    """F-20. One preregistration holds one in-flight slot, so the guard is on *starting*:
    an open `RUNNING` row for this prereg must stop the next run before it takes a slot."""
    from core.fields.errors import RunInFlight

    seam.store.insert_run(
        run_id="fr_open_0000000000", hypothesis_version_id="hv1", family_id="fam1",
        snapshot_id=seam.snapshot.snapshot_id,
        preregistration_id=seam.prereg.preregistration_id,
        started_at="2026-01-01T00:00:00Z", rule_book_version="rb1", profile_version="p1",
    )
    assert seam.funnel.in_flight().get(seam.prereg.preregistration_id) == "fr_open_0000000000"
    with pytest.raises(RunInFlight):
        seam.run()
