"""`B7.md` §2.4's packer file: §32 cases 61-72, 155, and negatives N-01…N-07.

The packer is the only B7 module that decides *what gets submitted together*, and every
mistake it can make is expensive in a way that does not look like a bug:

- Splitting a universe sweep into four parents costs four times the concurrency budget for
  the same research (U-5, case 70).
- Dropping a candidate makes the trial count smaller than the truth, which corrupts B5's
  multiple-comparison accounting in the direction that flatters the results (§9.1, case 63).
- Collapsing two identical configurations loses a trial the platform would have run and
  charged for (E-7, case 71).
- Ordering children by anything but `config_hash` makes `batch_hash` unreproducible, and a
  determinism replay that cannot reproduce a hash fails a platform gate (I6, cases 62/155).

Every test here runs with no network, no database, no clock and no SDK. `pack` is pure by
§3.2, so the assertions are all on returned values — there is nothing to mock.
"""

from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

import pytest

from core.simulation import batch_packer, correlation_ids
from core.simulation.contracts import Batch, PackLimits, PackResult, SimulationConfig
from core.simulation.errors import (
    MalformedResponse,
    MultisimSizeError,
    SharedSettingsViolation,
)
from core.worldquant.capability_profile import (
    MULTISIM_MAX_CHILDREN,
    MULTISIM_MIN_CHILDREN,
    MULTISIM_SHARED_SETTINGS,
    PROJECT_MAX_PARENTS_IN_FLIGHT,
)
from tests.b7_support import config

HYP = "hv-1"
REPO = Path(__file__).resolve().parents[1]


def packed(*candidates: object, limits: PackLimits | None = None) -> PackResult:
    """`pack` with the hypothesis id spelled once, since every case needs one (§5.2)."""
    return batch_packer.pack(candidates, limits=limits, hypothesis_version_id=HYP)


def spread(count: int, *, prefix: str = "close") -> tuple[SimulationConfig, ...]:
    """``count`` distinct configs that share all five group settings.

    Distinct by expression, which is not a shared setting, so they are guaranteed to land in
    one group and to have distinct `config_hash` values.
    """
    return tuple(config(f"{prefix}_{index}") for index in range(count))


# =============================================================================
# Purity and determinism (§3.2, cases 61, 62, 155)
# =============================================================================


def test_packer_is_pure():
    """Case 61. Same input, same output — and nothing in the module that could differ.

    Two halves, because either alone is weak. The value half would still pass if the module
    read a clock that happened not to tick between the two calls; the source half would still
    pass if the packer sorted by `id()`. `PackResult` is a frozen dataclass tree, so `==` is a
    real structural comparison and not identity.
    """
    candidates = spread(4)
    first, second = packed(*candidates), packed(*candidates)
    assert first == second
    assert [batch.batch_hash for batch in first.batches] == [
        batch.batch_hash for batch in second.batches
    ]

    source = (REPO / "core/simulation/batch_packer.py").read_text()
    tree = ast.parse(source)
    imported = {
        node.module.split(".")[0]
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.module
    } | {
        alias.name.split(".")[0]
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
    }
    for banned in ("sqlite3", "random", "datetime", "time", "requests", "httpx", "urllib", "os"):
        assert banned not in imported, f"§3.2: batch_packer imported {banned}"
    called = {
        node.func.id
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
    }
    assert "open" not in called
    assert "id" not in called


def test_child_order_is_deterministic():
    """Case 62. Shuffling the input does not move a single child, or the `batch_hash`.

    Reversed rather than randomly shuffled: a random order would make a failure
    unreproducible, which is exactly the property this test exists to defend.
    """
    candidates = spread(6)
    forward = packed(*candidates)
    backward = packed(*tuple(reversed(candidates)))
    assert forward.batches[0].config_hashes == backward.batches[0].config_hashes
    assert forward.batches[0].batch_hash == backward.batches[0].batch_hash
    # And the order really is by `config_hash`, not by arrival.
    assert list(forward.batches[0].config_hashes) == sorted(forward.batches[0].config_hashes)


def test_batch_hash_stable_across_processes():
    """Case 155. A second interpreter agrees, byte for byte.

    In-process equality cannot catch a hash that depends on `PYTHONHASHSEED`, a dict
    iteration order, or a monkeypatched `sha256` (A-10). A subprocess can, and it is the only
    assertion here that would survive someone patching the digest inside the test session.
    """
    here = packed(*spread(3)).batches[0].batch_hash
    script = (
        "from core.simulation import batch_packer\n"
        "from tests.b7_support import config\n"
        "cands = tuple(config(f'close_{i}') for i in range(3))\n"
        "out = batch_packer.pack(cands, limits=None, hypothesis_version_id='hv-1')\n"
        "print(out.batches[0].batch_hash)\n"
    )
    other = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True, cwd=REPO,
    )
    assert other.returncode == 0, other.stderr
    assert other.stdout.strip() == here


# =============================================================================
# Accounting: nothing is lost, and nothing is lost quietly (§9.1, cases 63, 64)
# =============================================================================


def test_packer_loses_no_candidate():
    """Case 63. Every input appears exactly once across `batches` ∪ `unpackable`.

    The mix is deliberate: two candidates that pack, two identical ones that also pack (E-7),
    one with a blank shared setting that cannot be grouped, and one that is not a config at
    all. A packer that silently dropped either of the last two would look like a packer that
    worked, and `accounted` is the property that makes the postcondition checkable rather
    than reviewable.
    """
    good = spread(2)
    twin = config("close")
    blank = config("open", region="")
    junk = {"expression": "close"}
    out = packed(*good, twin, twin, blank, junk)

    assert len(out.accounted) == 6
    assert out.child_count + len(out.unpackable) == 6
    for candidate in good + (twin,):
        assert candidate.config_hash in out.accounted
    assert blank.config_hash in out.accounted


def test_unpackable_has_a_reason_code():
    """Case 64. Never a silent drop: a reason code, and one from the known set.

    Asserted against the module's own constants rather than string literals, so a renamed
    reason breaks here instead of quietly becoming an unrecognised code on a dashboard.
    """
    known = {batch_packer.REASON_NOT_A_CONFIG, batch_packer.REASON_INCOMPLETE_SETTINGS}
    out = packed(config("open", region=""), config("open", language=""), object())
    assert len(out.unpackable) == 3
    for item in out.unpackable:
        assert item.reason_code in known
        assert item.config_hash
    assert not hasattr(batch_packer, "REASON_DUPLICATE_CONFIG"), (
        "E-7: a duplicate is a second child, so there is no duplicate reason code to emit"
    )


# =============================================================================
# Sizes and paths (E-1…E-5, cases 65-68, 98)
# =============================================================================


def test_single_candidate_uses_single_path():
    """Case 65 / E-1. One candidate is a single object, never a one-element array.

    The platform rejects a one-element array, so a packer that always used `ARRAY` would fail
    for a reason that looks like a platform problem rather than ours.
    """
    out = packed(config("close"))
    assert len(out.batches) == 1
    assert out.batches[0].path == "SINGLE"
    assert out.batches[0].size == 1


def test_two_candidates_use_array_path():
    """Case 66 / E-2. Two is the minimum legal array, and it takes the array path."""
    out = packed(*spread(2))
    assert [batch.path for batch in out.batches] == ["ARRAY"]
    assert out.batches[0].size == MULTISIM_MIN_CHILDREN == 2


def test_eleven_split_ten_plus_one_single():
    """Case 67 / E-4 and case 98 / §30.4. Ten and one, and the one goes out as an object.

    Not six and five. Rebalancing sends two array POSTs where one array and one object would
    do, and it changes which children share a parent for reasons that have nothing to do with
    the research — the group is the unit of comparison, so who shares it is a research fact.
    """
    out = packed(*spread(11))
    assert [batch.size for batch in out.batches] == [MULTISIM_MAX_CHILDREN, 1]
    assert [batch.path for batch in out.batches] == ["ARRAY", "SINGLE"]
    assert len({batch.batch_id for batch in out.batches}) == 2
    assert out.child_count == 11
    assert not out.unpackable


def test_zero_candidates_is_not_an_error():
    """Case 68 / E-5. No candidates is an empty answer, not a raise.

    An empty sweep is a legitimate outcome of an upstream filter, and a packer that raised
    would turn "nothing qualified" into an incident.
    """
    out = packed()
    assert out == PackResult()
    assert out.batches == () and out.unpackable == ()
    assert out.child_count == 0


# =============================================================================
# Grouping: what shares a parent, and what never does (cases 69-71, §14 7-13)
# =============================================================================


def test_mixed_delay_never_shares_a_parent():
    """Case 69 / E-9 and §14 test 8's sibling. A shared setting always splits the batch.

    `delay` is checked rather than `region` because it is the one stored as an `int`: the group
    key stringifies, and a packer that compared the raw values would put `1` and `"1"` in
    different groups while looking correct for regions.
    """
    out = packed(config("close", delay=0), config("close", delay=1))
    assert len(out.batches) == 2
    assert all(batch.size == 1 for batch in out.batches)
    assert {batch.group_key for batch in out.batches} == {
        ("REGULAR", "EQUITY", "USA", "0", "FASTEXPR"),
        ("REGULAR", "EQUITY", "USA", "1", "FASTEXPR"),
    }


def test_mixed_regions_never_share_a_parent():
    """§14 test 8 and E-6, stated directly rather than inferred from the delay case.

    Twenty candidates across four regions is the shape §14 asks for, and the assertion is on
    homogeneity per parent rather than on the parent count, because the count would still be
    four if the packer put a stray child in the wrong group.
    """
    candidates = tuple(
        config(f"close_{index}", region=region)
        for region in ("USA", "EUR", "ASI", "GLB")
        for index in range(5)
    )
    out = packed(*candidates)
    assert len(out.batches) == 4
    assert out.child_count == 20
    for batch in out.batches:
        assert len({child.region for child in batch.children}) == 1


def test_universe_sweep_packs_into_one_parent():
    """Case 70 / E-8 / U-5 / §14 tests 9 and 10. Four universes, one parent.

    The platform's own recommended robustness sweep is TOP500/1000/2000/3000, and `universe`
    is deliberately not a shared setting. A key that included it would split this sweep into
    four parents — four times the concurrency budget for the same research — while looking
    more careful than the correct version.
    """
    universes = ("TOP500", "TOP1000", "TOP2000", "TOP3000")
    out = packed(*(config("close", universe=item) for item in universes))
    assert len(out.batches) == 1
    assert out.batches[0].size == 4
    assert {child.universe for child in out.batches[0].children} == set(universes)
    assert "universe" not in MULTISIM_SHARED_SETTINGS


def test_duplicate_config_not_deduped_by_packer():
    """Case 71 / E-7. Two identical configs are two children with two indices.

    The packer used to refuse the second as `DUPLICATE_CONFIG`, which is the same loss as
    deduplicating it. The platform runs both and charges for both, B3 answers the second as a
    cache hit, and B5 has to count both trials (I3) — so dropping either one makes the trial
    count smaller than the truth, in the direction that flatters the results.

    The correlation ids stay distinct because `child_index` is part of the id (§5.2), which is
    what lets `UNIQUE(batch_id, correlation_id)` hold on a batch with a repeated config.
    """
    twin = config("close")
    out = packed(twin, twin)
    assert len(out.batches) == 1
    batch = out.batches[0]
    assert batch.size == 2
    assert batch.path == "ARRAY"
    assert batch.config_hashes == (twin.config_hash, twin.config_hash)
    assert len(set(batch.correlation_ids)) == 2
    assert [correlation_ids.parse(item)[2] for item in batch.correlation_ids] == [0, 1]
    assert out.unpackable == ()


def test_each_child_gets_a_stable_correlation_id():
    """§14 test 13 and case 87's packer half. The ids are derived, so they are recomputable.

    `uuid4()` would be indistinguishable here and fatal in §24: on an unknown outcome the
    reconciler has to ask the platform about ids it may never have received, and a random id
    cannot be recomputed from state that survived the crash.
    """
    candidates = spread(3)
    batch = packed(*candidates).batches[0]
    assert batch.correlation_ids == correlation_ids.recompute_all(
        hypothesis_version_id=HYP, config_hashes=batch.config_hashes
    )
    for index, child in enumerate(batch.children):
        assert correlation_ids.matches_config(
            batch.correlation_ids[index], config_hash=child.config_hash
        )
        assert correlation_ids.for_hypothesis(
            batch.correlation_ids[index], hypothesis_version_id=HYP
        )


# =============================================================================
# The constructor is the last line of defence (case 72, N-01…N-03)
# =============================================================================


def ids_for(count: int) -> tuple[str, ...]:
    return tuple(f"corr-{index}" for index in range(count))


def test_batch_size_invariants_enforced_in_constructor():
    """Case 72. A 0-child and an 11-child `Batch` cannot be constructed at all.

    Enforced in `__post_init__` rather than at the POST, because by the time a batch reaches
    the submitter a reservation has already been taken against it. Eleven is the one that
    could cost the account (U-1); zero would POST an empty array.
    """
    children = spread(11)
    with pytest.raises(MultisimSizeError):
        Batch(batch_id="b0", group_key=children[0].group_key, children=(), correlation_ids=())
    with pytest.raises(MultisimSizeError):
        Batch(
            batch_id="b11", group_key=children[0].group_key,
            children=children, correlation_ids=ids_for(11),
        )
    # And the legal edges really are legal, so the refusal is about size and nothing else.
    for size in (MULTISIM_MIN_CHILDREN, MULTISIM_MAX_CHILDREN):
        legal = Batch(
            batch_id=f"b{size}", group_key=children[0].group_key,
            children=children[:size], correlation_ids=ids_for(size),
        )
        assert legal.size == size


def test_parents_in_flight_are_capped_without_truncating_the_work():
    """§14 test 11. The cap is a scheduling limit, never a reason to lose a candidate.

    Two halves that must both hold. `PackLimits` refuses an in-flight budget above the
    account's own concurrency limit, so the number cannot be raised to see what happens
    (N-47). And `pack` still emits every parent the work needs — the reservation decides how
    many go now, because a candidate dropped for capacity is a candidate that silently never
    ran (§5.1).
    """
    assert PackLimits().max_parents_in_flight == PROJECT_MAX_PARENTS_IN_FLIGHT == 6
    with pytest.raises(MultisimSizeError):
        PackLimits(max_parents_in_flight=99)
    out = packed(*spread(70))
    assert len(out.batches) == 7 > PROJECT_MAX_PARENTS_IN_FLIGHT
    assert out.child_count == 70
    assert out.unpackable == ()


# =============================================================================
# §34 negatives N-01…N-07 — every row asserts a refusal
# =============================================================================


def test_n01_an_eleven_child_parent_is_refused_and_nothing_is_reserved():
    """N-01. `MultisimSizeError`, and the packer never builds one to begin with.

    Both halves matter: the constructor refuses the object, and `pack` — the only thing that
    builds batches on the submit path — splits at ten instead of handing an oversized one
    down. A test on the constructor alone would pass against a packer that emitted eleven and
    crashed at the POST, after the reservation.
    """
    children = spread(11)
    with pytest.raises(MultisimSizeError) as raised:
        Batch(
            batch_id="b", group_key=children[0].group_key,
            children=children, correlation_ids=ids_for(11),
        )
    assert raised.value.reason_code == "MULTISIM_SIZE"
    assert all(batch.size <= MULTISIM_MAX_CHILDREN for batch in packed(*children).batches)


def test_n02_a_one_child_array_is_refused_because_the_single_path_exists():
    """N-02. One child on the array path raises; the single-object path is for this."""
    child = config("close")
    with pytest.raises(MultisimSizeError):
        Batch(
            batch_id="b", group_key=child.group_key, children=(child,),
            correlation_ids=ids_for(1), path="ARRAY",
        )
    assert Batch(
        batch_id="b", group_key=child.group_key, children=(child,),
        correlation_ids=ids_for(1), path="SINGLE",
    ).size == 1


def test_n03_a_zero_child_parent_raises_at_construction():
    """N-03. Zero children on either path, because an empty POST body is not a batch."""
    key = config("close").group_key
    for path in ("ARRAY", "SINGLE"):
        with pytest.raises(MultisimSizeError):
            Batch(batch_id="b", group_key=key, children=(), correlation_ids=(), path=path)


@pytest.mark.parametrize(
    ("setting", "other"),
    [("region", "EUR"), ("delay", 0), ("language", "PYTHON")],
)
def test_n04_n05_n06_a_mixed_shared_setting_is_refused_and_named(setting, other):
    """N-04, N-05, N-06. `SharedSettingsViolation`, naming the setting that diverged.

    Parametrised over the three §34 names, and the assertion is that the error names *that*
    setting and not the whole tuple. The error used to spell all five, which made these three
    rows indistinguishable: a test for the `region` case passed against the `delay` case, so it
    proved only that some setting was wrong somewhere.
    """
    first = config("close")
    second = config("close", **{setting: other})
    with pytest.raises(SharedSettingsViolation) as raised:
        Batch(
            batch_id="b", group_key=first.group_key,
            children=(first, second), correlation_ids=ids_for(2),
        )
    assert raised.value.details["setting"] == setting
    assert raised.value.reason_code == "SHARED_SETTINGS_VIOLATION"


def test_n07_universe_is_not_a_shared_setting():
    """N-07. The claim "`universe` must match" is false, and a sweep is one legal parent.

    Written as the refusal of a claim rather than as an expected raise, which is what N-07
    asks for: the wrong behaviour here is an error that never happens, so the test has to
    assert that constructing the mixed-universe parent *succeeds*.
    """
    universes = ("TOP500", "TOP1000", "TOP2000", "TOP3000")
    children = tuple(config("close", universe=item) for item in universes)
    batch = Batch(
        batch_id="b", group_key=children[0].group_key,
        children=children, correlation_ids=ids_for(4),
    )
    assert batch.size == 4
    assert len({child.universe for child in batch.children}) == 4
    assert len({child.config_hash for child in batch.children}) == 4
    assert len({child.group_key for child in batch.children}) == 1


# =============================================================================
# The rest of the module's surface: one spelling of the key, readable ids
# =============================================================================


def test_the_group_key_has_one_spelling():
    """`group_key_of` delegates to the config (§5.1).

    A second implementation in the packer would be the obvious place for `universe` to get
    added back "for safety", so the test asserts delegation and not just agreement.
    """
    candidate = config("close")
    assert batch_packer.group_key_of(candidate) == candidate.group_key
    assert len(candidate.group_key) == len(MULTISIM_SHARED_SETTINGS) == 5


def test_batch_ids_are_derived_and_distinguish_the_split():
    """`batch_id_for` is a function of its inputs, so §24's sweeps can recognise a batch.

    Derived rather than random for the same reason the correlation id is: after a crash the
    reconciliation sweeps have to recognise the batch they are looking at from surviving
    state, and a `uuid4()` cannot be recomputed from what survived.

    The `config_hashes` dimension is asserted alongside the other three because `sim_batch.batch_id`
    is a primary key. A campaign submits in waves, and two waves of *different* candidates under
    one hypothesis version routinely share a group key — sharing one is what makes them packable
    together in the first place. An id blind to the children would collide across those waves and
    the second one would be refused by the database with a batch nothing was wrong with.
    """
    key = config("close").group_key
    hashes = [config("close").config_hash]
    first = batch_packer.batch_id_for(
        hypothesis_version_id=HYP, group_key=key, ordinal=0, config_hashes=hashes
    )
    assert first == batch_packer.batch_id_for(
        hypothesis_version_id=HYP, group_key=key, ordinal=0, config_hashes=hashes
    ), "a replay of the same wave re-derives the same id"
    assert first != batch_packer.batch_id_for(
        hypothesis_version_id=HYP, group_key=key, ordinal=1, config_hashes=hashes
    )
    assert first.startswith(f"{HYP}:")
    assert first != batch_packer.batch_id_for(
        hypothesis_version_id="hv-2", group_key=key, ordinal=0, config_hashes=hashes
    )
    assert first != batch_packer.batch_id_for(
        hypothesis_version_id=HYP, group_key=key, ordinal=0,
        config_hashes=[config("open").config_hash],
    ), "different children in the same group are a different batch"


def test_two_waves_of_different_candidates_do_not_share_a_batch_id():
    """The collision above, driven through `pack` rather than through the id function.

    `close` and `open` land in the same group — same region, universe, delay, neutralization and
    language — so a packer that keyed the id on the group alone gave both waves the same
    `hv-1:<group>:0`. Asserted through `pack` because that is the call `submit_batch` makes, and
    the property that matters is not "the function is injective" but "two jobs a campaign really
    issues can both be written down".
    """
    first = batch_packer.pack(
        (config("close"),), limits=None, hypothesis_version_id=HYP
    ).batches
    second = batch_packer.pack(
        (config("open"),), limits=None, hypothesis_version_id=HYP
    ).batches
    assert len(first) == len(second) == 1
    assert first[0].group_key == second[0].group_key, "same group -- that is the premise"
    assert first[0].batch_id != second[0].batch_id


def test_the_shared_settings_report_answers_which_setting_split_my_batch():
    """`shared_settings_report` is a diagnostic, and it reports `universe` on purpose.

    The count for `universe` is allowed to exceed one. That asymmetry is the U-5 rule made
    visible, so an operator who sees one parent for four universes can confirm it was intended
    rather than assume the packer lost three.
    """
    candidates = (
        config("close", universe="TOP500"),
        config("close", universe="TOP1000"),
        config("close", region="EUR"),
    )
    report = batch_packer.shared_settings_report(candidates)
    assert report["region"] == 2
    assert report["universe"] == 3
    assert report["language"] == 1
    assert set(report) == set(MULTISIM_SHARED_SETTINGS) | {"universe"}


def test_a_correlation_id_without_a_hypothesis_is_refused():
    """§5.2's precondition: an id that cannot name its hypothesis cannot be reconciled.

    `MalformedResponse` rather than a `ValueError`, so the refusal carries a reason code a UI
    can render and a log line can carry without the configuration attached.
    """
    with pytest.raises(MalformedResponse):
        correlation_ids.correlation_id(
            hypothesis_version_id="", config_hash="abc", child_index=0
        )
