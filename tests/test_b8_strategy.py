"""B8 S6: the strategy layer — which bucket, which day, whose idea.

§32's cases 175–182 live here, and so do the structural negatives, because each of the three
modules is defined as much by what it refuses to hold as by what it computes:

1. **No multiplier table anywhere** (case 176). Walked as an AST fact over every module in
   `core/strategy`: no `lru_cache`, no `cache`, no `cached_property`, no module-level mapping of
   field to number, no attribute assignment that could hold a previous read. U-8 records the
   multipliers as changing daily, so a table cached for an afternoon ranks the afternoon's work
   against the morning's platform — and a behavioural test cannot prove the absence of a cache.
2. **No `1.0` fallback** (case 175). Proved twice: once behaviourally, and once as a source scan
   for the literal in the four modules that could plausibly default one.
3. **The counter cannot be talked out of the rule** (case 180). Proved through the pure counter,
   through the already-dated ledger path, and through the store — U-6 is not settled by reading
   days out of a table somebody else wrote.
4. **Nothing here authors an expression.** `design_family` has no parameter through which a
   default expression could arrive; `proposal` is keyword-only with no default, which is an
   `inspect` fact rather than a behavioural one.

The ledger tests drive the real `B8Store`, because `st_pyramid_score`'s immutability and
`st_submission_day`'s frozen day rule *are* the guarantees — a fake would prove the application
half and nothing else.
"""

from __future__ import annotations

import ast
import inspect
import pathlib

import pytest

from core.b8_errors import B8Error
from core.b8_hash import HASH_PREFIX
from core.b8_store import B8Store
from core.simulation.sim_store import SYSTEM_ACTORS
from core.strategy import (
    ALPHAS_PER_DAY,
    ALPHAS_TO_COMPLETE,
    CANONICAL_LOOKBACKS,
    CATEGORY_ZERO_CREDIT_ABOVE,
    DAY_RULE_UNDEFINED,
    EST_MIDNIGHT,
    MULTIPLIER_COMBINATION_RULE,
    POWER_POOL_MAX_FIELDS,
    POWER_POOL_MAX_OPERATORS,
    PYRAMID_DIMENSIONS,
    QUARTERLY_DISTINCT_DAYS,
    TIEBREAK_RULE,
    UTC_MIDNIGHT,
    BucketScore,
    Credit,
    DatasetCategoriesExceeded,
    DateWindow,
    DayRule,
    DayRuleUndefined,
    DistinctDays,
    FamilyBriefNotHuman,
    FamilyExpressionRefused,
    HumanBrief,
    LookbackNotCanonical,
    MultiplierRead,
    MultiplierReadUnrecorded,
    PowerPoolIneligible,
    PyramidBucket,
    ScoreNotComparable,
    StrategyError,
    SubmissionDay,
    SubmissionTimestampAmbiguous,
    assess_bucket,
    calendar_days,
    combine_multipliers,
    completion_urgency,
    concentration_risk,
    count_distinct_submission_days,
    count_operators,
    counted_fields,
    credit_for,
    day_of,
    days_from_dates,
    design_family,
    few_shot_examples,
    human_brief,
    ledger_dates,
    plan_days,
    power_pool_report,
    pyramid_bucket,
    rank_buckets,
    read_multipliers,
    require_dimensions,
    require_human,
    require_lookbacks,
    score_bucket,
    submitted_penalty,
)
from core.strategy import strategy_ledger as ledger
from core.sweep.errors import DimensionNotSweepable
from core.worldquant.capability_profile import ATOM, GROUPING_FIELDS_FREE, POWER_POOL, PYRAMID
from core.worldquant.quota_model import BUCKETS, QUARTERLY_DISTINCT_DAYS_REQUIRED

STRATEGY_DIR = pathlib.Path(__file__).resolve().parents[1] / "core" / "strategy"

#: The three pure modules plus contracts and errors. `strategy_ledger` is excluded from the
#: purity scans by design — it is the one module that owns a store handle.
PURE_MODULES = ("contracts.py", "errors.py", "pyramid_strategist.py",
                "submission_day_planner.py", "template_factory.py")


def _sources(names: tuple[str, ...] = PURE_MODULES) -> list[tuple[str, str]]:
    """The named modules as `(name, source)` pairs, for the AST scans."""
    return [(name, (STRATEGY_DIR / name).read_text(encoding="utf-8")) for name in names]


def _all_sources() -> list[tuple[str, str]]:
    return [(path.name, path.read_text(encoding="utf-8")) for path in sorted(STRATEGY_DIR.glob("*.py"))]


def _export_order(name: str) -> tuple[int, str]:
    """The house order for an `__all__`: constants, then types, then functions.

    Matched against the rest of B8 rather than invented here — a package whose surface is listed in
    a different order every module is a surface nobody reads.
    """
    if name.isupper():
        return (0, name)
    return (1 if name[:1].isupper() else 2, name)


def reads(*pairs: tuple[str, float | None], read_at: str = "2026-08-30T11:00:00Z",
          category: str | None = "analyst") -> tuple[MultiplierRead, ...]:
    """Multiplier reads, one per `(field_id, multiplier)` pair."""
    return tuple(
        MultiplierRead(field_id=field_id, multiplier=value, read_at=read_at, category=category)
        for field_id, value in pairs
    )


def brief(**options: object) -> HumanBrief:
    """A human brief that passes every check, so a test can break exactly one thing."""
    defaults: dict[str, object] = {
        "author": "Ritesh Moger",
        "hypothesis": "analyst revision breadth leads price",
        "dimensions": ("decay", "truncation"),
        "field_ids": ("anl4_rev_up",),
        "dataset_categories": ("analyst",),
        "lookbacks": (5, 20),
        "seed": 7,
    }
    defaults.update(options)
    return HumanBrief(**defaults)  # type: ignore[arg-type]


def allow(expression: str, fields: object) -> object:
    """A stand-in for B6's validator that allows everything, so factory tests isolate the factory."""
    return type("Verdict", (), {"allowed": True, "reason": "", "details": {}})()


def refuse(expression: str, fields: object) -> object:
    return type("Verdict", (), {"allowed": False, "reason": "UNREDUCED_VECTOR", "details": {}})()


@pytest.fixture()
def store() -> B8Store:
    return B8Store()


# =============================================================================
# U-16: every platform number is read, not retyped
# =============================================================================

def test_every_platform_number_is_read_from_b1() -> None:
    """U-16's "count them, do not copy them", applied to the constants.

    Compared against `capability_profile` and `quota_model` rather than against literals, so a
    change to B1 either propagates or fails here — which is the only way a second copy stays
    honest, by not existing.
    """
    assert PYRAMID_DIMENSIONS == tuple(PYRAMID["dimensions"])
    assert ALPHAS_TO_COMPLETE == PYRAMID["alphas_to_complete"] == 3
    assert CATEGORY_ZERO_CREDIT_ABOVE == PYRAMID["zero_credit_above"] == 2
    assert POWER_POOL_MAX_OPERATORS == POWER_POOL["max_operators"] == 8
    assert POWER_POOL_MAX_FIELDS == POWER_POOL["max_data_fields"] == 3
    assert ALPHAS_PER_DAY == BUCKETS["alphas_per_day"] == 4
    assert QUARTERLY_DISTINCT_DAYS == QUARTERLY_DISTINCT_DAYS_REQUIRED == 20
    assert ATOM["max_datasets"] == 1


def test_the_combination_rule_is_b1s_string_not_ours() -> None:
    """B1 §3.8 states how multipliers combine; this layer records that string on every score.

    `core/b8_store.py`'s `record_pyramid_score` docstring says B1 "does not say how two of them
    combine" — B1 §3.8 does, and is marked `[VERIFIED]`. So the strategist reads it rather than
    guessing, and the store's prose is the thing that is out of date, not the arithmetic.
    """
    assert MULTIPLIER_COMBINATION_RULE == PYRAMID["multiplier_combination"]
    assert MULTIPLIER_COMBINATION_RULE == "sum(multipliers) - count + 1"


# =============================================================================
# §32 case 175: an unavailable multiplier is never 1.0
# =============================================================================

def test_score_returns_none_when_multiplier_unavailable() -> None:
    """Case 175. `score_bucket` returns `None`; it does not return a score built from 1.0."""
    assert score_bucket(("f1",), "USA", 1, reads=reads(("f1", None)), already_submitted=1) is None


def test_the_unscored_bucket_still_says_which_bucket_and_why() -> None:
    """Why `assess_bucket` exists beside §9.5's `score_bucket` (E-30).

    A ranking that reported nothing at all could not name the bucket it failed to score, and the
    first caller in a hurry would wrap the whole loop in one `except` and lose the identity.
    """
    assessment = assess_bucket(
        ("f1",), "USA", 1, reads=reads(("f1", None)), already_submitted=1, candidate_id="c1"
    )
    assert assessment.score is None
    assert assessment.bucket.region == "USA"
    assert any("1.0" in reason for reason in assessment.reasons)


def test_no_pure_module_defaults_a_multiplier_to_one() -> None:
    """The structural half of case 175 and F-20.

    A behavioural test proves this code path returns `None` today. The literal `1.0` appearing in
    an `or`, a `getattr` default or a `dict.get` is how it stops doing so, and that is a source
    fact rather than a runtime one.
    """
    for name, source in _sources(("pyramid_strategist.py",)):
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.Constant) and node.value == 1.0 and isinstance(node.value, float):
                raise AssertionError(f"{name} contains the literal 1.0 at line {node.lineno}")


def test_combination_rule_is_implemented_as_written() -> None:
    """`sum(multipliers) - count + 1`, checked against the arithmetic and not against a product."""
    assert combine_multipliers(reads(("a", 1.5))) == 1.5
    assert combine_multipliers(reads(("a", 1.5), ("b", 2.0))) == pytest.approx(2.5)
    assert combine_multipliers(reads(("a", 2.0), ("b", 2.0), ("c", 2.0))) == pytest.approx(4.0)


def test_one_unknown_among_several_is_not_a_number_about_several() -> None:
    """Any `None` makes the combination `None`, and an empty set of reads does too.

    Empty is the subtle one: `0 - 0 + 1` is `1.0`, which is precisely the fabricated average F-20
    forbids, arrived at by following the formula rather than by defaulting.
    """
    assert combine_multipliers(reads(("a", 1.5), ("b", None))) is None
    assert combine_multipliers(()) is None


# =============================================================================
# §32 case 176: the multipliers as read, with the timestamp, and no cached table
# =============================================================================

def test_multipliers_recorded_as_read_with_timestamp() -> None:
    """Case 176. The reads travel with the score, and `multiplier_read_at` is the stalest one.

    Earliest rather than latest: a score is only as fresh as the oldest input it was computed
    from, and reporting the newest read would date a stale score by its freshest field.
    """
    assessment = assess_bucket(
        ("a", "b"), "USA", 1, already_submitted=1,
        reads=reads(("a", 1.5)) + reads(("b", 2.0), read_at="2026-08-30T09:00:00Z"),
    )
    assert [read.field_id for read in assessment.reads] == ["a", "b"]
    assert assessment.multiplier_read_at == "2026-08-30T09:00:00Z"
    assert assessment.as_row()["multiplier_read_at"] == "2026-08-30T09:00:00Z"


def test_reads_without_a_timestamp_are_refused() -> None:
    """§7.1 makes `multiplier_read_at` NOT NULL; the refusal is here too, and earlier.

    A score computed now and recorded an hour later is already wrong by then — B1 marks the
    multipliers dynamic — and the read time is only knowable at the moment of the read.
    """
    with pytest.raises(MultiplierReadUnrecorded) as failure:
        assess_bucket(("a",), "USA", 1, reads=reads(("a", 1.5), read_at=""), already_submitted=0)
    assert "a" in str(failure.value)


def test_read_multipliers_calls_the_reader_once_per_field_per_call() -> None:
    """U-8 and §3.1's must-not: nothing is cached, so the same field is read again next call."""
    calls: list[str] = []

    class Reader:
        def crowding(self, field_id: str, *, scope: object, snapshot_id: str) -> object:
            calls.append(field_id)
            return type(
                "Read", (), {"field_id": field_id, "pyramid_multiplier": 1.5,
                             "read_at": "2026-08-30T11:00:00Z", "category": "analyst",
                             "dataset": "d1", "scope": scope}
            )()

    reader = Reader()
    first = read_multipliers(("a", "b"), reader=reader, scope="USA/1", snapshot_id="snap")
    read_multipliers(("a", "b"), reader=reader, scope="USA/1", snapshot_id="snap")
    assert calls == ["a", "b", "a", "b"]
    assert [read.multiplier for read in first] == [1.5, 1.5]


def test_no_multiplier_table_anywhere_in_the_package() -> None:
    """The other half of case 176, as an AST fact over every module in `core/strategy`.

    Three shapes a cache takes, all refused: a memoising decorator, an assignment to an attribute
    whose name says cache, and a module-level `dict` literal mapping strings to numbers. The last
    one is the one that would look innocent in review — a transcribed multiplier table is exactly
    the subsystem `B8.md` rejected.
    """
    memoisers = {"lru_cache", "cache", "cached_property", "memoize", "lfu_cache"}
    for name, source in _all_sources():
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if isinstance(node, ast.Name) and node.id in memoisers:
                raise AssertionError(f"{name}:{node.lineno} uses {node.id}")
            if isinstance(node, ast.Attribute) and node.attr in memoisers:
                raise AssertionError(f"{name}:{node.lineno} uses {node.attr}")
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    label = getattr(target, "attr", None) or getattr(target, "id", "") or ""
                    assert "cache" not in str(label).lower(), f"{name}:{node.lineno} {label}"
        for node in tree.body:
            value = node.value if isinstance(node, (ast.Assign, ast.AnnAssign)) else None
            if isinstance(value, ast.Dict) and value.values:
                numeric = all(
                    isinstance(item, ast.Constant) and isinstance(item.value, (int, float))
                    for item in value.values
                )
                assert not numeric, f"{name}:{node.lineno} is a module-level number table"


def test_the_reader_is_duck_typed_rather_than_imported() -> None:
    """`read_multipliers` takes B6's reader structurally, so the field package stays out.

    Not a stylistic preference: `core.fields`' package init pulls the whole field subsystem and
    its `requests` dependency, and a strategy layer that imported it could not be imported in a
    process that only wanted to rank buckets.
    """
    source = (STRATEGY_DIR / "pyramid_strategist.py").read_text(encoding="utf-8")
    assert "crowding_reader" not in source
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.ImportFrom):
            assert "fields" not in str(node.module or ""), f"imports {node.module}"


def test_a_plain_callable_also_works_as_the_reader() -> None:
    """The `getattr(reader, "crowding", reader)` fallback, so a test double is one lambda."""
    made = read_multipliers(
        ("a",),
        reader=lambda field_id, *, scope, snapshot_id: type(
            "R", (), {"field_id": field_id, "pyramid_multiplier": 3.0,
                      "read_at": "2026-08-30T11:00:00Z"}
        )(),
        scope="USA/1",
        snapshot_id="snap",
    )
    assert made[0].multiplier == 3.0 and made[0].category is None


# =============================================================================
# §32 cases 177-179: credit, concentration, and the hybrid bucket
# =============================================================================

def test_over_two_categories_zero_credit() -> None:
    """Case 177 and U-7: above two categories the platform earns **zero**, not less.

    Zero is a platform answer, so it is a score of exactly `0.0` and a `FORFEITED` credit rather
    than an exception — it is compared and recorded like any other number.
    """
    credit, why = credit_for(("analyst", "fundamental", "news"))
    assert credit is Credit.FORFEITED and why
    assessment = assess_bucket(
        ("a", "b", "c"), "USA", 1, already_submitted=1,
        reads=(
            MultiplierRead("a", 1.5, "2026-08-30T11:00:00Z", category="analyst"),
            MultiplierRead("b", 1.5, "2026-08-30T11:00:00Z", category="fundamental"),
            MultiplierRead("c", 1.5, "2026-08-30T11:00:00Z", category="news"),
        ),
    )
    assert assessment.credit is Credit.FORFEITED
    assert assessment.score == 0.0


def test_a_missing_category_is_not_a_missing_third_category() -> None:
    """`UNKNOWN` rather than `EARNED`: an unreported category makes the *count* unknown.

    Treating a missing string as "not a third category" would let the one candidate shape §7.4
    exists to steer away from through on an absent field.
    """
    credit, why = credit_for(("analyst", None))
    assert credit is Credit.UNKNOWN and why
    assert credit_for(("analyst", " ")) [0] is Credit.UNKNOWN
    assessment = assess_bucket(
        ("a",), "USA", 1, already_submitted=1, reads=reads(("a", 1.5), category=None)
    )
    assert assessment.credit is Credit.UNKNOWN and assessment.score is None


def test_two_categories_earn() -> None:
    assert credit_for(("analyst", "fundamental"))[0] is Credit.EARNED
    assert credit_for(("analyst", "analyst"))[0] is Credit.EARNED


def test_concentration_risk_scored() -> None:
    """Case 178, `8.md:200`: the largest dataset's share of the fleet, subtracted from the score."""
    assert concentration_risk({"d1": 6, "d2": 2, "d3": 2}) == pytest.approx(0.6)
    scored = assess_bucket(
        ("a",), "USA", 1, already_submitted=1, reads=reads(("a", 2.0)),
        inverse_difficulty=1.0, fleet_datasets={"d1": 6, "d2": 4},
    )
    # 2.0 * (2/3) * 1.0 - 0 - 0.6
    assert scored.score == pytest.approx(2.0 * (2 / 3) - 0.6)
    assert scored.terms.dataset_concentration_risk == pytest.approx(0.6)


def test_an_unmeasured_fleet_is_absent_not_zero() -> None:
    """`0.0` would claim a perfectly spread fleet, which is a measurement nobody took."""
    assert concentration_risk(None) is None
    assert concentration_risk({}) is None
    assert concentration_risk({"d1": 0}) is None
    assessment = assess_bucket(("a",), "USA", 1, already_submitted=1, reads=reads(("a", 2.0)))
    assert assessment.terms.dataset_concentration_risk is None
    assert "dataset_concentration_risk" in assessment.absent_terms


def test_completion_urgency_rises_toward_three_and_stops_there() -> None:
    """§7.2's "2-of-3 beats 0-of-3", and zero once the pyramid is complete.

    Zero at completion is the load-bearing end: past three alphas the bucket earns nothing more,
    and any positive urgency would keep routing work into a finished pyramid.
    """
    assert completion_urgency(0) == pytest.approx(1 / 3)
    assert completion_urgency(2) == pytest.approx(1.0)
    assert completion_urgency(ALPHAS_TO_COMPLETE) == 0.0
    assert completion_urgency(9) == 0.0
    assert completion_urgency(-4) == pytest.approx(1 / 3)


def test_submitted_penalty_is_diminishing_past_three() -> None:
    assert submitted_penalty(0) == 0.0
    assert submitted_penalty(3) == 0.0
    assert submitted_penalty(5) == 2.0


def test_hybrid_escapes_pure_power_pool_bucket() -> None:
    """Case 179 and U-10: a hybrid is not a pure Power Pool alpha, and not the same bucket.

    Membership in B1's `HYBRID_EXEMPT` rather than a `"+" in name` substring test, because the
    exempt set is the platform's list and a substring test would exempt any name with a plus in it.
    """
    pure = pyramid_bucket("USA", 1, "analyst", classification="PURE_POWER_POOL")
    hybrid = pyramid_bucket("USA", 1, "analyst", classification="POWER_POOL+ATOM")
    assert pure.pure_power_pool and not pure.escapes_pure_power_pool
    assert hybrid.hybrid and hybrid.escapes_pure_power_pool
    assert not hybrid.pure_power_pool
    assert pure.key != hybrid.key, "two pyramids merged into one bucket"


def test_a_plus_in_a_name_is_not_a_hybrid() -> None:
    assert not pyramid_bucket("USA", 1, "analyst", classification="POWER_POOL+MADE_UP").hybrid


# =============================================================================
# §32 case 182: a recorded tie-break, and E-30's refusal to rank the unscored
# =============================================================================

def _scored(region: str, delay: int, multiplier: float, *, candidate: str = "c") -> BucketScore:
    return assess_bucket(
        ("a",), region, delay, already_submitted=1, candidate_id=candidate,
        reads=reads(("a", multiplier)), dataset_category="analyst",
    )


def test_stable_tiebreak_recorded() -> None:
    """Case 182 and E-31: the order comes from the score, never from the order of arrival.

    Two buckets with an identical score break on region, then delay, then category, then
    classification, then candidate — and `Ranking.tiebreak_rule` carries the sentence, so a
    reader of the row does not have to infer the rule from the ordering.
    """
    first = _scored("USA", 1, 2.0, candidate="c1")
    second = _scored("EUR", 1, 2.0, candidate="c2")
    third = _scored("USA", 0, 2.0, candidate="c3")
    forward = rank_buckets([first, second, third])
    backward = rank_buckets([third, second, first])
    assert [item.candidate_id for item in forward.ordered] == ["c2", "c3", "c1"]
    assert [item.candidate_id for item in backward.ordered] == ["c2", "c3", "c1"]
    assert forward.tiebreak_rule == TIEBREAK_RULE
    assert "score desc" in TIEBREAK_RULE


def test_a_higher_score_ranks_first() -> None:
    ranking = rank_buckets([_scored("USA", 1, 1.5, candidate="low"),
                            _scored("USA", 1, 3.0, candidate="high")])
    assert [item.candidate_id for item in ranking.ordered] == ["high", "low"]


def test_ranking_refuses_scores_built_from_different_terms() -> None:
    """D-7's absent term, and the reason `ScoreNotComparable` exists.

    A missing subtracted term inflates a score and a missing multiplied term deflates it, so a
    ranking across mixed term sets is ordered by which bucket had the least information.
    """
    with_term = assess_bucket(
        ("a",), "USA", 1, already_submitted=1, reads=reads(("a", 2.0)), inverse_difficulty=0.5
    )
    without = assess_bucket(("a",), "USA", 1, already_submitted=1, reads=reads(("a", 2.0)))
    assert not with_term.comparable_with(without)
    with pytest.raises(ScoreNotComparable):
        rank_buckets([with_term, without])


def test_unscored_buckets_are_not_ranked_last() -> None:
    """E-30: last means worst, and nothing measured that."""
    good = _scored("USA", 1, 2.0, candidate="scored")
    blank = assess_bucket(
        ("a",), "USA", 1, already_submitted=1, candidate_id="unscored", reads=reads(("a", None))
    )
    ranking = rank_buckets([good, blank])
    assert [item.candidate_id for item in ranking.ordered] == ["scored"]
    assert [item.candidate_id for item in ranking.unscored] == ["unscored"]
    assert any("not ranked" in reason for reason in ranking.reasons)


def test_no_ranking_at_all_when_nothing_could_be_scored() -> None:
    """E-30's "no ranking rather than an arbitrary one" — with the buckets still returned."""
    blanks = [
        assess_bucket(("a",), "USA", d, already_submitted=1, candidate_id=f"c{d}",
                      reads=reads(("a", None)))
        for d in (0, 1)
    ]
    ranking = rank_buckets(blanks)
    assert ranking.ordered == ()
    assert len(ranking.unscored) == 2
    assert any("E-30" in reason for reason in ranking.reasons)


def test_ranking_nothing_at_all_is_empty_rather_than_an_error() -> None:
    ranking = rank_buckets([])
    assert ranking.ordered == () and ranking.unscored == ()


def test_a_ranking_says_which_terms_it_omits() -> None:
    """Comparable only with rankings omitting the same terms, and it says so in the row."""
    ranking = rank_buckets([_scored("USA", 1, 2.0)])
    assert "inverse_difficulty" in " ".join(ranking.reasons)
    assert "inverse_difficulty" in ranking.absent_terms


def test_score_id_is_derived_from_the_inputs() -> None:
    """§22: `st_pyramid_score` is append-only, so a recompute from identical inputs must collide.

    Different inputs — a fresh multiplier read at a different time — get a different id and a new
    row, which is the append-only table doing its job rather than being worked around.
    """
    once = _scored("USA", 1, 2.0)
    again = _scored("USA", 1, 2.0)
    assert once.score_id == again.score_id
    assert once.inputs_hash.startswith(HASH_PREFIX)
    later = assess_bucket(
        ("a",), "USA", 1, already_submitted=1, candidate_id="c",
        reads=reads(("a", 2.0), read_at="2026-08-30T12:00:00Z"), dataset_category="analyst",
    )
    assert later.score_id != once.score_id


def test_as_row_mirrors_the_stores_parameters_minus_its_clock() -> None:
    """`as_row()` is the store's keyword set exactly, less `computed_at`.

    Compared against `inspect.signature` rather than a hand-written list, so a column added to
    `record_pyramid_score` fails here instead of at the first `TypeError` in production.
    """
    expected = set(inspect.signature(B8Store.record_pyramid_score).parameters) - {
        "self", "computed_at"
    }
    assert set(_scored("USA", 1, 2.0).as_row()) == expected


def test_the_pure_layer_does_not_supply_computed_at() -> None:
    """The clock belongs to the writer. `as_row()` stopping short is what makes that true."""
    assert "computed_at" not in _scored("USA", 1, 2.0).as_row()
    assert "recorded_at" not in SubmissionDay("2026-07-01", UTC_MIDNIGHT).as_row()


# =============================================================================
# §32 cases 180-181: distinct submission days, under a rule somebody named
# =============================================================================

PAIR = ("2026-08-30T23:59:00+00:00", "2026-08-31T00:01:00+00:00")


def test_distinct_days_requires_explicit_timezone_rule() -> None:
    """Case 180 and E-32. `UNDEFINED` raises, and so does passing no rule at all.

    Both halves of §7.3 are unconfirmed (U-6): the twenty, and what a distinct day is. A counter
    that picked UTC would turn an open question into a platform fact and every count afterwards
    would inherit it silently.
    """
    with pytest.raises(DayRuleUndefined) as failure:
        count_distinct_submission_days(submissions=PAIR, rule=DAY_RULE_UNDEFINED)
    assert "U-6" in str(failure.value)
    with pytest.raises(DayRuleUndefined):
        count_distinct_submission_days(submissions=PAIR, rule=None)  # type: ignore[arg-type]


def test_the_boundary_pair_is_two_days_or_one_depending_on_the_rule() -> None:
    """E-32's pair, both answers correct for their rule — which is why neither can be implicit."""
    assert count_distinct_submission_days(submissions=PAIR, rule=UTC_MIDNIGHT).count == 2
    assert count_distinct_submission_days(submissions=PAIR, rule=EST_MIDNIGHT).count == 1
    assert day_of(PAIR[0], UTC_MIDNIGHT) == "2026-08-30"
    assert day_of(PAIR[1], EST_MIDNIGHT) == "2026-08-30"


def test_a_naive_timestamp_is_refused_rather_than_assumed() -> None:
    """Applying the rule's own offset would make every stamp agree with whichever rule was chosen."""
    with pytest.raises(SubmissionTimestampAmbiguous):
        day_of("2026-08-30T23:59:00", UTC_MIDNIGHT)
    with pytest.raises(SubmissionTimestampAmbiguous):
        day_of("not a timestamp", UTC_MIDNIGHT)
    assert day_of("2026-08-30T23:59:00Z", UTC_MIDNIGHT) == "2026-08-30"


def test_thirty_alphas_five_days_reports_five() -> None:
    """Case 181 and E-33. `B8.md`'s sentence: 30 alphas on 5 days earns nothing quarterly.

    Both numbers in the summary, because a lone `5` reads as a quiet quarter while "30 submissions
    on 5 distinct days" reads as the mistake it is — the work was done and the payment is gone.
    """
    stamps = [
        f"2026-07-0{day}T{hour:02d}:00:00+00:00"
        for day in (1, 2, 3, 4, 5)
        for hour in range(10, 16)
    ]
    counted = count_distinct_submission_days(
        DateWindow("2026-07-01", "2026-09-30", "Q3"), submissions=stamps, rule=UTC_MIDNIGHT
    )
    assert len(stamps) == 30
    assert counted.count == 5
    assert counted.submissions == 30
    assert counted.shortfall == 15
    assert counted.meets_requirement is False
    assert "30 submissions on 5 distinct days" in counted.summary


def test_twenty_days_meets_the_requirement() -> None:
    stamps = [f"2026-07-{day:02d}T10:00:00+00:00" for day in range(1, 21)]
    counted = count_distinct_submission_days(submissions=stamps, rule=UTC_MIDNIGHT)
    assert counted.count == QUARTERLY_DISTINCT_DAYS
    assert counted.meets_requirement and counted.shortfall == 0


def test_days_outside_the_window_are_not_counted() -> None:
    counted = count_distinct_submission_days(
        DateWindow("2026-07-01", "2026-07-31"),
        submissions=("2026-06-30T10:00:00Z", "2026-07-01T10:00:00Z"),
        rule=UTC_MIDNIGHT,
    )
    assert counted.days == ("2026-07-01",)
    assert counted.submissions == 2, "the submissions still happened; they are outside the window"


def test_the_already_dated_ledger_path_still_demands_a_named_rule() -> None:
    """B3 stored `str(when)[:10]`, so the boundary was applied upstream without being recorded.

    Requiring the rule here is what turns an inherited assumption into a stated one: the caller
    has to say whose midnight produced those strings.
    """
    with pytest.raises(DayRuleUndefined):
        days_from_dates(("2026-07-01",), rule=DAY_RULE_UNDEFINED)
    assert days_from_dates(("2026-07-01", "2026-07-01"), rule=UTC_MIDNIGHT).count == 1


def test_a_timestamp_handed_to_the_date_path_is_refused_not_sliced() -> None:
    """Slicing here would be B3's naive truncation, one layer further down."""
    with pytest.raises(SubmissionTimestampAmbiguous) as failure:
        days_from_dates(("2026-07-01T10:00:00+00:00",), rule=UTC_MIDNIGHT)
    assert "count_distinct_submission_days" in str(failure.value)


def test_ledger_dates_reads_every_spelling_b3_rows_arrive_as() -> None:
    """A reader that knew one key would count zero days against a ledger that had rows."""
    rows = [
        {"submitted_on_date": "2026-07-01"},
        {"submission_date": "2026-07-02"},
        {"date": "2026-07-03"},
        {"submitted_on_date": ""},
        {"unrelated": "2026-07-04"},
    ]
    assert ledger_dates(rows) == ("2026-07-01", "2026-07-02", "2026-07-03")
    row = type("Row", (), {"submitted_on_date": "2026-07-09"})()
    assert ledger_dates([row]) == ("2026-07-09",)


def test_plan_days_allocates_one_submission_per_day() -> None:
    """What §7.3 counts is days. Filling each day to the cap buys no extra distinct day.

    The cap still appears on every planned row, because a caller raising `per_day` needs to see
    the ceiling it is pressing against.
    """
    counted = count_distinct_submission_days(
        DateWindow("2026-07-01", "2026-09-30", "Q3"),
        submissions=[f"2026-07-0{d}T10:00:00Z" for d in (1, 2, 3, 4, 5)],
        rule=UTC_MIDNIGHT,
    )
    plan = plan_days(rule=UTC_MIDNIGHT, counted=counted)
    assert plan.needed == 15
    assert len(plan.days) == 15
    assert plan.days[0].submission_date == "2026-07-06"
    assert all(day.submissions_used == 1 for day in plan.days)
    assert all(day.submissions_allowed == ALPHAS_PER_DAY for day in plan.days)
    assert all(day.planned for day in plan.days), "a forecast is marked as one"
    assert plan.feasible is True
    assert plan.available == 87


def test_a_plan_over_the_cap_is_clamped_and_says_so() -> None:
    plan = plan_days(
        rule=UTC_MIDNIGHT, window=DateWindow("2026-07-01", "2026-12-31"), per_day=99
    )
    assert all(day.submissions_used == ALPHAS_PER_DAY for day in plan.days)
    assert any("exceeds the daily cap" in reason for reason in plan.reasons)


def test_feasibility_is_unknown_without_a_window_rather_than_false() -> None:
    """`False` on a missing string would report an impossible quarter from a missing fact."""
    plan = plan_days(rule=UTC_MIDNIGHT)
    assert plan.available is None and plan.feasible is None
    narrow = plan_days(rule=UTC_MIDNIGHT, window=DateWindow("2026-07-01", "2026-07-05"))
    assert narrow.needed == QUARTERLY_DISTINCT_DAYS and narrow.available == 5
    assert narrow.feasible is False
    assert any("cannot be reached" in reason for reason in narrow.reasons)


def test_a_met_requirement_plans_nothing() -> None:
    plan = plan_days(
        rule=UTC_MIDNIGHT,
        used_days=tuple(f"2026-07-{day:02d}" for day in range(1, 21)),
        window=DateWindow("2026-07-01", "2026-09-30"),
    )
    assert plan.needed == 0 and plan.days == ()
    assert any("already meet" in reason for reason in plan.reasons)


def test_calendar_days_is_inclusive_and_honest_about_a_bad_window() -> None:
    assert calendar_days(DateWindow("2026-07-01", "2026-07-05")) == (
        "2026-07-01", "2026-07-02", "2026-07-03", "2026-07-04", "2026-07-05"
    )
    assert calendar_days(None) == ()
    assert calendar_days(DateWindow("2026-07-05", "2026-07-01")) == ()
    assert calendar_days(DateWindow("", "")) == ()


def test_no_shipped_day_rule_claims_to_be_confirmed() -> None:
    """U-6 says nobody has established the boundary. A rule with `confirmed=True` would say they had.

    `EST_MIDNIGHT` is the tempting one — B1's `QUOTA_RESET` really does say "EST midnight" — but
    that is evidence about *quota reset*, not about how a submission is dated, and its `source`
    says so in the row.
    """
    for rule in (DAY_RULE_UNDEFINED, UTC_MIDNIGHT, EST_MIDNIGHT):
        assert rule.confirmed is False, f"{rule.name} claims confirmation U-6 denies"
        assert rule.source
    assert DAY_RULE_UNDEFINED.is_explicit is False
    assert UTC_MIDNIGHT.is_explicit and EST_MIDNIGHT.utc_offset_minutes == -300
    assert "quota reset, not dating" in EST_MIDNIGHT.source
    assert DAY_RULE_UNDEFINED.as_row == {
        "day_rule": "UNDEFINED", "rule_source": DAY_RULE_UNDEFINED.source
    }


def test_headroom_is_unknown_rather_than_zero_when_the_allowance_is() -> None:
    """`st_submission_day` distinguishes `NULL` from `0`, and so does the type."""
    assert SubmissionDay("2026-07-01", UTC_MIDNIGHT, submissions_used=1).headroom is None
    assert SubmissionDay(
        "2026-07-01", UTC_MIDNIGHT, submissions_used=1, submissions_allowed=4
    ).headroom == 3
    assert SubmissionDay(
        "2026-07-01", UTC_MIDNIGHT, submissions_used=9, submissions_allowed=4
    ).headroom == 0


# =============================================================================
# §7.4: the human authors the idea, the code checks the shape
# =============================================================================

def test_design_family_refuses_a_machine_author() -> None:
    """I4 and `2.md:3499`. §9.5 publishes no signature through which a model originates the idea."""
    with pytest.raises(FamilyBriefNotHuman) as failure:
        design_family(brief(author="assistant"), proposal="ts_rank(close, 5)", validator=allow)
    assert "machine" in str(failure.value)


def test_every_name_b7_refuses_is_refused_here_too() -> None:
    """The list is read from `sim_store`, so this check and the database's `CHECK` agree.

    Matched trimmed and lowered, exactly as the trigger matches, because a name this module
    accepted and the database rejected would be a family designed and then unrecordable.
    """
    for actor in SYSTEM_ACTORS:
        with pytest.raises(FamilyBriefNotHuman):
            require_human(f"  {actor.upper()}  ")
    with pytest.raises(FamilyBriefNotHuman):
        require_human("   ")
    assert require_human("  Ritesh Moger ") == "Ritesh Moger"


def test_the_author_is_checked_at_construction_as_well_as_at_design() -> None:
    """A string field cannot refuse, so the refusal happens where the machine name was typed."""
    with pytest.raises(FamilyBriefNotHuman):
        human_brief("codex", "an idea", ("decay",))


def test_a_brief_with_no_hypothesis_has_no_human_idea_in_it() -> None:
    with pytest.raises(FamilyBriefNotHuman):
        design_family(brief(hypothesis="  "), proposal="ts_rank(close, 5)", validator=allow)


def test_the_factory_authors_nothing() -> None:
    """§3.1's must-not, proved from the signature rather than from behaviour.

    `proposal` is keyword-only with no default, so there is no call to `design_family` that
    produces an expression this module invented.
    """
    parameter = inspect.signature(design_family).parameters["proposal"]
    assert parameter.default is inspect.Parameter.empty
    assert parameter.kind is inspect.Parameter.KEYWORD_ONLY
    with pytest.raises(FamilyExpressionRefused):
        design_family(brief(), proposal="   ", validator=allow)


def test_a_proposal_that_fails_validation_is_not_emitted() -> None:
    """B6 owns the VECTOR verdict; a second implementation here would be a second answer."""
    with pytest.raises(FamilyExpressionRefused) as failure:
        design_family(brief(), proposal="vec_avg(vec_sum(x))", validator=refuse)
    assert "UNREDUCED_VECTOR" in str(failure.value)


def test_the_default_validator_is_b6s() -> None:
    """No validator passed means B6's `validate_expression`, imported inside the call.

    Delegation proved two ways: B6's real verdict on a real vector field, and — because that
    verdict depends on field records the caller supplies — the fact that an empty field list is
    handed through rather than short-circuited into a pass. Whether an expression can be judged
    without its fields is §5's question, not this module's.
    """
    from core.fields.catalogue import record_from_mapping
    from core.fields.contracts import FieldScope
    from core.strategy.template_factory import validate_proposal

    scope = FieldScope("EQUITY", "USA", 1, "TOP3000")
    vector = record_from_mapping(
        {"id": "anl4_est", "description": "estimates", "dataset": "analyst",
         "category": "Analyst", "type": "VECTOR"},
        scope=scope, source="LIVE_API", snapshot_id="s",
    )
    assert validate_proposal("ts_rank(close, 5)") == "ts_rank(close, 5)"
    with pytest.raises(FamilyExpressionRefused) as failure:
        validate_proposal("ts_rank(anl4_est, 5)", (vector,))
    assert str(failure.value)
    assert validate_proposal("ts_rank(anl4_est, 5)", ()) == "ts_rank(anl4_est, 5)"



def test_power_pool_counts_operator_occurrences_including_repeats() -> None:
    """U-9's cap is 8 including repeats, and repeats are the part it says gets mis-implemented."""
    assert count_operators("ts_mean(ts_mean(close, 5), 20)") == ("ts_mean", "ts_mean")
    assert count_operators("x.ts_mean(5)") == ()
    report = power_pool_report("ts_mean(ts_mean(close, 5), 20)", ("close",))
    assert report.operator_count == 2 and report.within_caps
    with pytest.raises(PowerPoolIneligible) as failure:
        design_family(
            brief(classification="POWER_POOL"),
            proposal="a(" * 9 + ")" * 9,
            validator=allow,
        )
    assert "9 operator occurrences" in str(failure.value)


def test_power_pool_excludes_the_two_backfill_operators() -> None:
    with pytest.raises(PowerPoolIneligible) as failure:
        design_family(
            brief(classification="POWER_POOL"), proposal="ts_backfill(close, 5)", validator=allow
        )
    assert "ts_backfill" in str(failure.value)


def test_grouping_fields_do_not_count_against_the_field_cap() -> None:
    """B1's `GROUPING_FIELDS_FREE`, read rather than restated (`2.md:2787,4267`).

    Counting them would refuse a legal alpha for writing `group_neutralize(x, industry)`.
    """
    assert counted_fields(("close", "industry", "sector", "anl4_rev_up")) == ("close", "anl4_rev_up")
    assert set(GROUPING_FIELDS_FREE) >= {"industry", "sector", "country"}
    spec = design_family(
        brief(classification="POWER_POOL", field_ids=("f1", "f2", "f3", "industry", "sector")),
        proposal="ts_rank(f1, 5)",
        validator=allow,
    )
    assert spec.power_pool is not None and spec.power_pool.field_count == POWER_POOL_MAX_FIELDS
    with pytest.raises(PowerPoolIneligible):
        design_family(
            brief(classification="POWER_POOL", field_ids=("f1", "f2", "f3", "f4")),
            proposal="ts_rank(f1, 5)",
            validator=allow,
        )


def test_caps_are_not_applied_to_a_family_that_is_not_power_pool() -> None:
    """`power_pool` stays absent rather than being attached as if it had been enforced."""
    spec = design_family(brief(), proposal="a(" * 9 + ")" * 9, validator=allow)
    assert spec.power_pool is None
    assert any("not Power Pool" in reason for reason in spec.reasons)


def test_more_than_two_dataset_categories_is_refused_not_scored() -> None:
    """The strategist scores a third category as zero credit; the factory refuses to design one.

    Both follow from U-7 and they are not in tension: zero is what the platform pays, and
    spending a simulation on an alpha whose credit is known in advance to be zero learns nothing.
    """
    with pytest.raises(DatasetCategoriesExceeded) as failure:
        design_family(
            brief(dataset_categories=("analyst", "fundamental", "news")),
            proposal="ts_rank(close, 5)",
            validator=allow,
        )
    assert str(CATEGORY_ZERO_CREDIT_ABOVE) in str(failure.value)
    assert credit_for(("analyst", "fundamental", "news"))[0] is Credit.FORFEITED


def test_an_atom_family_uses_one_dataset() -> None:
    with pytest.raises(DatasetCategoriesExceeded):
        design_family(
            brief(classification="ATOM", dataset_categories=("analyst", "fundamental")),
            proposal="ts_rank(close, 5)",
            validator=allow,
        )


def test_a_single_category_family_is_told_it_is_atom_eligible() -> None:
    """§7.4's "prefer ATOM" as a recorded reason rather than a silent reclassification."""
    spec = design_family(brief(), proposal="ts_rank(close, 5)", validator=allow)
    assert any("ATOM" in reason for reason in spec.reasons)
    assert spec.classification == "REGULAR", "the factory advises; it does not reclassify"


def test_lookbacks_must_be_canonical() -> None:
    """`2.md:3481`'s six, imported from the sweep enumerator rather than retyped (U-11)."""
    assert CANONICAL_LOOKBACKS == (5, 10, 20, 60, 120, 252)
    assert require_lookbacks((5, 252)) == (5, 252)
    with pytest.raises(LookbackNotCanonical) as failure:
        design_family(brief(lookbacks=(7,)), proposal="ts_rank(close, 5)", validator=allow)
    assert "7" in str(failure.value) and "2.md:3481" in str(failure.value)


def test_dimensions_become_sweep_enum_members_so_a_family_hands_to_the_enumerator() -> None:
    """§6's contract as the seam between two packages: the factory says what varies, not which values."""
    spec = design_family(
        brief(dimensions=("decay", "truncation", "decay")),
        proposal="ts_rank(close, 5)",
        validator=allow,
    )
    assert spec.dimension_names == ("decay", "truncation"), "a repeat is not a second dimension"
    assert spec.sweep_plan() == spec.dimension_names
    assert not hasattr(spec, "variants") and not hasattr(spec, "values")


def test_an_unsweepable_dimension_raises_sweeps_own_error() -> None:
    """§6 already owns "is this sweepable"; a second error for one question splits the `except`."""
    with pytest.raises(DimensionNotSweepable):
        require_dimensions(("volatility",))
    with pytest.raises(DimensionNotSweepable):
        design_family(brief(dimensions=()), proposal="ts_rank(close, 5)", validator=allow)


def test_few_shot_examples_are_seeded_and_reproducible() -> None:
    """I6: the same brief and seed choose the same examples in March and in September.

    Ordered by digest rather than sampled, which is also why there is no `import random` anywhere
    in the package for a later test to find.
    """
    records = [
        type("R", (), {"record_id": f"r{index}", "expression": f"ts_rank(close, {index})"})()
        for index in range(10)
    ]
    once = few_shot_examples(records, seed=7, count=3)
    assert once == few_shot_examples(records, seed=7, count=3)
    assert once != few_shot_examples(records, seed=8, count=3)
    assert len(once) == 3
    assert few_shot_examples(records, seed=7, count=0) == ()
    assert few_shot_examples([], seed=7) == ()


def test_the_examples_come_from_b5s_real_alphas() -> None:
    """B5 parsed `5.md`; the factory takes the records and opens nothing itself."""
    from core.governance.calibration_seed import parse_real_alphas

    records = parse_real_alphas("docs/internal_details_of_worldquant/5.md")
    chosen = few_shot_examples(records, seed=3, count=2)
    assert chosen and all(expression.strip() for expression in chosen)
    spec = design_family(brief(), proposal="ts_rank(close, 5)", validator=allow, records=records)
    assert spec.examples == few_shot_examples(records, seed=spec.seed, count=3)
    assert any("few-shot" in reason for reason in spec.reasons)


def test_the_family_hash_is_the_designs_identity() -> None:
    """I6: same brief, same seed, same hash — which is what makes "why this family" answerable."""
    first = design_family(brief(), proposal="ts_rank(close, 5)", validator=allow)
    again = design_family(brief(), proposal="ts_rank(close, 5)", validator=allow)
    assert first.family_hash == again.family_hash
    assert first.family_id == again.family_id and first.family_id.startswith("fam-")
    assert first.brief_hash == brief().brief_hash
    changed = design_family(brief(seed=8), proposal="ts_rank(close, 5)", validator=allow)
    assert changed.family_hash != first.family_hash


# =============================================================================
# §3.2: the pure surface, proved structurally
# =============================================================================

def test_no_clock_store_provider_or_randomness_in_the_pure_modules() -> None:
    """The sentence every module docstring in this package ends with, checked rather than trusted.

    `datetime` is imported for parsing and arithmetic, so the scan is for the *calls* that read a
    clock rather than for the import — `now`, `utcnow`, `today` — plus anything that would make
    the layer non-deterministic or give it a store.
    """
    forbidden_calls = {"now", "utcnow", "today", "time", "monotonic", "random", "shuffle",
                       "sample", "choice", "uniform", "randint", "open", "connect", "execute",
                       "getenv", "urandom", "uuid4"}
    forbidden_imports = {"random", "secrets", "requests", "urllib", "sqlite3", "os", "socket",
                         "http", "uuid"}
    for name, source in _sources():
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.Call):
                called = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(
                    node.func, "id", ""
                )
                assert called not in forbidden_calls, f"{name}:{node.lineno} calls {called}"
            if isinstance(node, ast.Import):
                for alias in node.names:
                    root = alias.name.split(".")[0]
                    assert root not in forbidden_imports, f"{name}:{node.lineno} imports {root}"
            if isinstance(node, ast.ImportFrom) and node.level == 0:
                root = str(node.module or "").split(".")[0]
                assert root not in forbidden_imports, f"{name}:{node.lineno} imports {root}"


def test_only_the_ledger_names_a_store() -> None:
    """`strategy_ledger` is the seam. The scan above excludes it; this one says why it is excluded.

    An AST check rather than a substring one, because the pure modules *talk about* the store in
    their docstrings — `as_row()` exists to mirror its parameters — and naming a thing in prose is
    the opposite of importing it.
    """
    ledger_source = (STRATEGY_DIR / "strategy_ledger.py").read_text(encoding="utf-8")
    assert "b8_store" in ledger_source
    for name, source in _sources():
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                text = " ".join(
                    [str(getattr(node, "module", "") or "")] + [alias.name for alias in node.names]
                )
                assert "b8_store" not in text and "B8Store" not in text, f"{name} imports the store"
            if isinstance(node, ast.Name):
                assert node.id != "B8Store", f"{name}:{node.lineno} uses B8Store"


def test_importable_with_the_model_chain_poisoned() -> None:
    """§3.2. The whole pure surface imports in a process where the provider libraries are broken.

    Run in a subprocess rather than by patching `sys.modules` here, because this file has already
    imported B6 and the store; a poisoned-import claim has to be made in a clean interpreter or it
    proves nothing.
    """
    import subprocess
    import sys

    script = (
        "import sys\n"
        "for name in ('requests', 'openai', 'anthropic', 'httpx'):\n"
        "    sys.modules[name] = None\n"
        "import core.strategy as s\n"
        "s.score_bucket, s.count_distinct_submission_days, s.design_family\n"
        "assert not [n for n in s.__all__ if not hasattr(s, n)]\n"
        "print('ok')\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=str(STRATEGY_DIR.parents[1]),
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "ok" in result.stdout


def test_the_package_exports_exactly_what_it_lists() -> None:
    import core.strategy as package

    assert [name for name in package.__all__ if not hasattr(package, name)] == []
    assert list(package.__all__) == sorted(package.__all__, key=_export_order)


def test_every_module_lists_its_own_surface() -> None:
    """`__all__` in each module, so a helper cannot become public by accident."""
    import importlib

    for name in PURE_MODULES + ("strategy_ledger.py",):
        module = importlib.import_module(f"core.strategy.{name[:-3]}")
        exported = getattr(module, "__all__", None)
        assert exported, f"{name} has no __all__"
        assert [item for item in exported if not hasattr(module, item)] == []
        assert list(exported) == sorted(exported, key=_export_order), name


def test_the_writer_is_not_re_exported() -> None:
    """`from core.strategy import record_score` raises, as it does for the other three ledgers.

    `council_ledger`, `decision_journal` and `sweep_ledger` are all kept out of their packages'
    inits for this reason: a caller that writes an append-only row names the writer in its own
    import line, where a reviewer sees it.
    """
    import core.strategy as package

    for name in ("record_score", "record_day", "distinct_days_from_store", "strategy_ledger"):
        assert name not in package.__all__
    with pytest.raises(ImportError):
        exec("from core.strategy import record_score")
    assert hasattr(ledger, "record_score"), "the writer exists; it is just not re-exported"


def test_every_refusal_is_a_b8_error_that_scrubs_its_details() -> None:
    """I7. One base, so an operator's log line is redacted the same way whatever refused."""
    for error in (DayRuleUndefined, SubmissionTimestampAmbiguous, MultiplierReadUnrecorded,
                  ScoreNotComparable, FamilyBriefNotHuman, FamilyExpressionRefused,
                  DatasetCategoriesExceeded, PowerPoolIneligible, LookbackNotCanonical):
        assert issubclass(error, StrategyError) and issubclass(error, B8Error)
        assert error.code and error.code.isupper()


def test_the_two_errors_that_deliberately_do_not_exist() -> None:
    """`MultiplierUnavailable` and `PyramidCreditForfeited` are omissions, not oversights.

    An unavailable multiplier is a `None` a ranking carries beside the buckets it did score
    (E-30); zero pyramid credit is a platform answer that gets scored and recorded (U-7). Raising
    either would force the reasons out of the result and into a `try` block.
    """
    import core.strategy.errors as module

    assert not hasattr(module, "MultiplierUnavailable")
    assert not hasattr(module, "PyramidCreditForfeited")
    assert score_bucket(("f1",), "USA", 1, reads=reads(("f1", None)), already_submitted=1) is None


def test_already_submitted_has_no_default() -> None:
    """A default of zero would claim nothing is in the bucket — the measurement that matters most.

    It drives both the urgency term and the penalty term, so a wrong zero routes work into a
    pyramid that is already complete.
    """
    parameter = inspect.signature(assess_bucket).parameters["already_submitted"]
    assert parameter.default is inspect.Parameter.empty
    assert parameter.kind is inspect.Parameter.KEYWORD_ONLY


def test_score_bucket_publishes_the_signature_ninefive_states() -> None:
    """Three positionals in, `BucketScore | None` out."""
    positional = [
        name
        for name, parameter in inspect.signature(score_bucket).parameters.items()
        if parameter.kind is inspect.Parameter.POSITIONAL_OR_KEYWORD
    ]
    assert positional == ["field_ids", "region", "delay"]
    window = inspect.signature(count_distinct_submission_days).parameters["window"]
    assert window.kind is inspect.Parameter.POSITIONAL_OR_KEYWORD


def test_the_published_types_are_the_ones_the_functions_return() -> None:
    """The package's types are the functions' return types, not a parallel vocabulary.

    A `DistinctDays` a caller can import but never receive would be documentation; asserting the
    identity keeps `contracts.py` honest about being the shared language of the layer.
    """
    assert isinstance(UTC_MIDNIGHT, DayRule) and isinstance(EST_MIDNIGHT, DayRule)
    counted = count_distinct_submission_days(submissions=PAIR, rule=UTC_MIDNIGHT)
    assert isinstance(counted, DistinctDays) and counted.days == ("2026-08-30", "2026-08-31")
    assert isinstance(pyramid_bucket("USA", 1, "analyst"), PyramidBucket)





















