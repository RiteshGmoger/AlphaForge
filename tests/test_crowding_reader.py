"""`B6.md` §16 tests 24–28, `B6_EXPANDED.md` §32 tests 83–88, and N-24.

Crowding is a *scoped* quantity. `returns` had 37 users in TOP200 and 92 in TOP500 — the
same field, two different facts — so every assertion here carries a full scope, and the
ones that matter most are the refusals: no scope, no read; no reported multiplier, no
invented `1.0`; no threshold, no invented `False`.
"""
from __future__ import annotations

import pytest

from core.crowding import CrowdingEstimator, StructuralCandidate
from core.fields import crowding_reader as cr
from core.fields.contracts import DataFieldRecord, FieldScope, WrappedText
from core.fields.crowding_reader import (
    BASIS_PLATFORM_REPORTED,
    BASIS_UNKNOWN,
    CITATION,
    CrowdingReader,
    crowded_by_count,
    is_crowded,
    require_full_scope,
)
from core.fields.errors import FieldNotInSnapshot, ScopeRequired
from core.fields.field_store import FieldStore
from memory_bank.query_api import MemoryBankQueryAPI
from storage.trial_record_storage import TrialRecordStorage

TOP200 = FieldScope("EQUITY", "USA", 1, "TOP200")
TOP500 = FieldScope("EQUITY", "USA", 1, "TOP500")
SCOPE = FieldScope("EQUITY", "USA", 1, "TOP3000")
OTHER = FieldScope("EQUITY", "CHN", 1, "TOP2000U")


def rec(field_id, *, users=40, alphas=7, multiplier=1.5, scope=SCOPE, snapshot_id="snap1"):
    return DataFieldRecord(
        field_id=field_id, description_wrapped=WrappedText("d"), type="MATRIX",
        dataset="ds1", category="fundamental", subcategory="sub", coverage=0.9,
        turnover=0.4, user_count=users, alpha_count=alphas, pyramid_multiplier=multiplier,
        themes=(), scope=scope, source="LIVE_API", snapshot_id=snapshot_id,
    )


class FakeCatalogue:
    """The pinned snapshot, and nothing else — a crowding read costs zero requests."""

    def __init__(self, records):
        self.by_id = {record.field_id: record for record in records}
        self.calls = 0

    def field(self, field_id, *, snapshot_id):
        self.calls += 1
        if field_id not in self.by_id:
            raise FieldNotInSnapshot(f"{field_id} not in snapshot",
                                     reason_code="FIELD_NOT_IN_SNAPSHOT")
        return self.by_id[field_id]


@pytest.fixture
def reader(tmp_path):
    store = FieldStore(tmp_path / "crowding.db")
    records = [
        rec("a"), rec("bare", users=None, alphas=None, multiplier=None),
        rec("hot", alphas=300, multiplier=1.0), rec("cool", alphas=3, multiplier=3.0),
        rec("elsewhere", scope=OTHER),
    ]
    store.begin_snapshot(snapshot_id="snap1", taken_at="2026-08-26T00:00:00Z",
                         source="LIVE_API", scope=SCOPE, filters={}, profile_version="p1")
    store.complete_snapshot(snapshot_id="snap1", status="COMPLETE", fields=records,
                            snapshot_hash="h1", dataset_count=1,
                            reported_total_first_page=len(records), drift_detected=False,
                            request_count=1)
    yield CrowdingReader(FakeCatalogue(records), store=store,
                         clock=lambda: "2026-08-26T00:00:00Z")
    store.close()


# --------------------------------------------------------------------------------------
# 24 / 83 / N-24 · all four scope arguments are required
# --------------------------------------------------------------------------------------

@pytest.mark.parametrize("args", [
    ("EQUITY", "USA", 1),          # no universe — N-24
    ("EQUITY", "USA"),             # no delay
    ("EQUITY",),                   # no region
    (),
])
def test_24_a_scope_cannot_be_constructed_with_a_missing_dimension(args):
    """The type itself makes a scope-free read impossible; B6 never has to check."""
    with pytest.raises(TypeError):
        FieldScope(*args)


def test_24_the_reader_will_not_be_called_without_a_scope_at_all(reader):
    with pytest.raises(TypeError):
        reader.crowding("a", snapshot_id="snap1")
    with pytest.raises(ScopeRequired):
        require_full_scope(None)


@pytest.mark.parametrize("scope,missing", [
    (FieldScope("", "USA", 1, "TOP3000"), "instrument_type"),
    (FieldScope("EQUITY", "", 1, "TOP3000"), "region"),
    (FieldScope("EQUITY", "USA", 1, ""), "universe"),
    (FieldScope("EQUITY", "USA", None, "TOP3000"), "delay"),
])
def test_83_a_blank_dimension_is_refused_and_named(reader, scope, missing):
    with pytest.raises(ScopeRequired) as excinfo:
        reader.crowding("a", scope=scope, snapshot_id="snap1")
    assert missing in str(excinfo.value)


def test_24_a_scope_the_snapshot_cannot_answer_for_is_refused_not_substituted(reader):
    """Answering with the other scope's numbers would be wrong and undetectable."""
    with pytest.raises(ScopeRequired):
        reader.crowding("elsewhere", scope=SCOPE, snapshot_id="snap1")


# --------------------------------------------------------------------------------------
# 25 / 84 · the same field in two universes is two different facts
# --------------------------------------------------------------------------------------

def test_25_same_field_different_universe_different_crowding(tmp_path):
    """`returns`: 37 users in TOP200, 92 in TOP500. One field, two reads, no caching."""
    store = FieldStore(tmp_path / "scoped.db")
    small = rec("returns", users=37, alphas=45, scope=TOP200, snapshot_id="s200")
    large = rec("returns", users=92, alphas=131, scope=TOP500, snapshot_id="s500")
    for snapshot_id, record, scope in (("s200", small, TOP200), ("s500", large, TOP500)):
        store.begin_snapshot(snapshot_id=snapshot_id, taken_at="2026-08-26T00:00:00Z",
                             source="LIVE_API", scope=scope, filters={}, profile_version="p1")
        store.complete_snapshot(snapshot_id=snapshot_id, status="COMPLETE", fields=[record],
                                snapshot_hash="h" + snapshot_id, dataset_count=1,
                                reported_total_first_page=1, drift_detected=False,
                                request_count=1)

    class TwoSnapshots:
        def field(self, field_id, *, snapshot_id):
            return {"s200": small, "s500": large}[snapshot_id]

    reader = CrowdingReader(TwoSnapshots(), store=store, clock=lambda: "T")
    in_200 = reader.crowding("returns", scope=TOP200, snapshot_id="s200")
    in_500 = reader.crowding("returns", scope=TOP500, snapshot_id="s500")

    assert (in_200.user_count, in_200.alpha_count) == (37, 45)
    assert (in_500.user_count, in_500.alpha_count) == (92, 131)
    assert in_200.user_count != in_500.user_count
    # Two rows, not one overwritten row: the scope is part of the key.
    rows = reader.stored_reads(field_id="returns")
    assert len(rows) == 2
    assert {row["universe"] for row in rows} == {"TOP200", "TOP500"}
    store.close()


def test_84_a_second_scope_is_not_served_from_the_first_scopes_numbers(reader):
    """No memoisation on field_id alone: the reader consults the snapshot every time."""
    before = reader.catalogue.calls
    reader.crowding("a", scope=SCOPE, snapshot_id="snap1")
    reader.crowding("a", scope=SCOPE, snapshot_id="snap1")
    assert reader.catalogue.calls == before + 2


# --------------------------------------------------------------------------------------
# 26 / 85 · the pyramid multiplier is read per field, and never invented
# --------------------------------------------------------------------------------------

def test_26_multiplier_is_read_per_field(reader):
    assert reader.multiplier("a", scope=SCOPE, snapshot_id="snap1") == 1.5
    assert reader.multiplier("cool", scope=SCOPE, snapshot_id="snap1") == 3.0
    assert reader.crowding("a", scope=SCOPE, snapshot_id="snap1").pyramid_multiplier == 1.5


def test_85_multiplier_absent_returns_none_not_one(reader):
    """F-9: `1.0` would read as "measured, no boost". Nobody measured it."""
    assert reader.multiplier("bare", scope=SCOPE, snapshot_id="snap1") is None
    read = reader.crowding("bare", scope=SCOPE, snapshot_id="snap1")
    assert read.pyramid_multiplier is None
    rows = reader.stored_reads(field_id="bare")
    assert rows[0]["pyramid_multiplier"] is None


def test_26_a_multiplier_lookup_does_not_write_by_default(reader):
    before = len(reader.stored_reads())
    reader.multiplier("a", scope=SCOPE, snapshot_id="snap1")
    assert len(reader.stored_reads()) == before


# --------------------------------------------------------------------------------------
# 27 · high multiplier ⇒ low crowding (`8.md` §8.1)
# --------------------------------------------------------------------------------------

def test_27_high_multiplier_goes_with_low_crowding(reader):
    """"Lower utilization results in a higher multiplier" — the inverse, asserted."""
    hot = reader.crowding("hot", scope=SCOPE, snapshot_id="snap1", threshold=100)
    cool = reader.crowding("cool", scope=SCOPE, snapshot_id="snap1", threshold=100)

    assert cool.pyramid_multiplier > hot.pyramid_multiplier
    assert cool.alpha_count < hot.alpha_count
    assert hot.is_crowded is True and cool.is_crowded is False
    # The relation is a property of the two numbers, not of a sign convention in B6:
    # sorting by multiplier descending orders by alpha_count ascending.
    reads = reader.crowding_many(("cool", "a", "hot"), scope=SCOPE, snapshot_id="snap1")
    by_multiplier = sorted(reads, key=lambda read: -read.pyramid_multiplier)
    assert [read.alpha_count for read in by_multiplier] == sorted(
        read.alpha_count for read in reads)


def test_27_crowding_many_preserves_the_order_it_was_given(reader):
    reads = reader.crowding_many(("hot", "a", "cool"), scope=SCOPE, snapshot_id="snap1")
    assert [read.field_id for read in reads] == ["hot", "a", "cool"]


# --------------------------------------------------------------------------------------
# 28 · the estimator is secondary — consulted, never required, and still works
# --------------------------------------------------------------------------------------

def test_28_the_reader_works_with_no_estimator_at_all(reader):
    read = reader.crowding("a", scope=SCOPE, snapshot_id="snap1")
    assert read.estimator_similarity is None
    assert read.user_count == 40  # the platform's number is the primary signal


def test_28_an_estimator_is_consulted_when_given(reader):
    with_callable = CrowdingReader(reader.catalogue, store=reader.store,
                                   estimator=lambda field_id: 0.42, clock=lambda: "T")
    assert with_callable.crowding("a", scope=SCOPE, snapshot_id="snap1",
                                  persist=False).estimator_similarity == 0.42

    class Estimator:
        def estimate(self, field_id):
            return 0.9

    with_object = CrowdingReader(reader.catalogue, store=reader.store,
                                 estimator=Estimator(), clock=lambda: "T")
    assert with_object.crowding("a", scope=SCOPE, snapshot_id="snap1",
                                persist=False).estimator_similarity == 0.9


def test_28_a_failing_estimator_yields_unknown_not_zero(reader):
    """E-35: `0.0` would claim the field resembles nothing. A crash claims nothing."""

    class Broken:
        def estimate(self, field_id):
            raise RuntimeError("no corpus")

    broken = CrowdingReader(reader.catalogue, store=reader.store, estimator=Broken(),
                            clock=lambda: "T")
    read = broken.crowding("a", scope=SCOPE, snapshot_id="snap1", persist=False)
    assert read.estimator_similarity is None
    # And the primary signal is unaffected by the secondary one's failure.
    assert read.user_count == 40


def test_28_crowding_estimator_still_works_unchanged(tmp_path):
    """§2.4: B6 consults it. It does not replace it, and its own behaviour is intact."""
    storage = TrialRecordStorage(tmp_path / "estimator.db")
    estimator = CrowdingEstimator(query_api=MemoryBankQueryAPI(storage))
    result = estimator.evaluate(
        candidate_id="new",
        expression="rank(ts_delta(close, 5))",
        population=[StructuralCandidate("old", "rank( ts_delta( close, 10 ) )")],
    )
    assert result.evidence_sufficient is True
    assert result.crowding_score is not None
    assert result.strongest_matches
    assert result.compared_count == 1


# --------------------------------------------------------------------------------------
# 86 / 87 / 88 · the tri-state verdict, the recorded basis, and E-33
# --------------------------------------------------------------------------------------

def test_86_is_crowded_with_no_threshold_is_none_not_false(reader):
    read = reader.crowding("hot", scope=SCOPE, snapshot_id="snap1")
    assert read.is_crowded is None
    assert read.threshold_used is None
    assert is_crowded(read, threshold=None) is None
    assert crowded_by_count(300, None) is None
    # NULL in the row, not 0 — "unanswerable" must not read as "not crowded".
    assert reader.stored_reads(field_id="hot")[0]["is_crowded"] is None


def test_86_a_missing_alpha_count_is_unanswerable_even_with_a_threshold(reader):
    read = reader.crowding("bare", scope=SCOPE, snapshot_id="snap1", threshold=100)
    assert read.is_crowded is None
    assert read.threshold_used == 100.0
    assert crowded_by_count(None, 100) is None


def test_86_the_crowding_boundary_is_inclusive():
    assert crowded_by_count(100, 100) is True
    assert crowded_by_count(99, 100) is False


def test_87_count_basis_is_recorded_and_defaults_to_unknown(reader):
    measured = reader.crowding("a", scope=SCOPE, snapshot_id="snap1")
    unmeasured = reader.crowding("bare", scope=SCOPE, snapshot_id="snap1")
    assert measured.count_basis == BASIS_PLATFORM_REPORTED == "PLATFORM_REPORTED_IN_SCOPE"
    assert unmeasured.count_basis == BASIS_UNKNOWN == "UNKNOWN"
    # §1.4 row 8: the default is UNKNOWN on the type as well as in practice.
    from dataclasses import fields as dataclass_fields

    from core.fields.contracts import CrowdingRead

    default = {f.name: f.default for f in dataclass_fields(CrowdingRead)}["count_basis"]
    assert default == "UNKNOWN"
    assert reader.stored_reads(field_id="bare")[0]["count_basis"] == "UNKNOWN"


def test_87_every_read_is_persisted_with_its_scope_and_upserted_not_duplicated(reader):
    reader.crowding("a", scope=SCOPE, snapshot_id="snap1")
    reader.crowding("a", scope=SCOPE, snapshot_id="snap1", threshold=5)
    rows = reader.stored_reads(field_id="a")
    assert len(rows) == 1
    assert (rows[0]["region"], rows[0]["universe"], rows[0]["delay"]) == ("USA", "TOP3000", 1)
    assert rows[0]["is_crowded"] == 1  # the re-read refreshed the verdict
    assert rows[0]["read_at"] == "2026-08-26T00:00:00Z"
    assert CITATION == "8.md:200"


def test_88_a_field_outside_the_snapshot_is_refused(reader):
    """E-33: a shortlist justified by a field that was never in the pin is not explainable."""
    with pytest.raises(FieldNotInSnapshot):
        reader.crowding("ghost", scope=SCOPE, snapshot_id="snap1")


def test_88_a_catalogue_that_answers_none_still_raises_e33(reader):
    class NoneCatalogue:
        def field(self, field_id, *, snapshot_id):
            return None

    with pytest.raises(FieldNotInSnapshot):
        CrowdingReader(NoneCatalogue(), store=reader.store).crowding(
            "x", scope=SCOPE, snapshot_id="snap1")


def test_the_reader_makes_no_network_call(reader):
    """The numbers come from the snapshot the catalogue already paid for."""
    import core.fields.crowding_reader as module

    for forbidden in ("requests", "httpx", "urllib", "socket", "aiohttp"):
        assert not hasattr(module, forbidden)
    assert not hasattr(cr, "fetch")
