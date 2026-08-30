"""§14 tests 14-16: the ladder, as arithmetic that cannot be talked out of a step.

The ladder is the one place in B7 where the *platform's* advice ("reduce your batch size",
`2.md:3021`) meets *our* choice of how far to reduce it, and the two must not blur. So these
tests are about the shape of the descent rather than about any single answer:

- it goes down (`test_the_ladder_only_ever_descends`),
- it never reaches zero (`test_a_one_child_resource_error_reclassifies_rather_than_shrinking`),
- and every child that went in comes out exactly once, paired with the same correlation id
  (`test_a_shrink_partitions_the_children` and the re-pairing test below).

`resource_shrink` is pure, so nothing here needs a store, a clock or a gateway. The
end-to-end half of §14's shrink tests — that the shrink is *recorded* (test 17) and that the
replacements are *re-reserved at the new cost* (test 18) — lives in `test_simulation_jobs.py`,
because those are transactions rather than arithmetic.
"""

from __future__ import annotations

import pytest

from core.simulation import resource_shrink
from core.simulation.contracts import Batch, Classification, Reclassify
from core.simulation.determinism import fp6, idempotency_key
from core.simulation.errors import ShrinkLadderViolation
from core.simulation.resource_shrink import (
    LADDER_SEPARATOR, describe, ladder_index, next_rung, shrink, verify_partition,
)
from core.worldquant.capability_profile import SHRINK_LADDER

from .b7_support import batch_of


def resource(batch: Batch) -> tuple[Batch, ...] | Reclassify:
    """One shrink of `batch`, always under the only classification that licenses one."""
    return shrink(batch=batch, classification=Classification.RESOURCE)


def batch(size: int, *, batch_id: str = "b1") -> Batch:
    """A `size`-child batch whose children are distinct expressions.

    Distinct because `verify_partition` compares *sets* of config hashes: ten copies of one
    expression would make a shrink that dropped a child indistinguishable from one that did
    not, which is the exact property being tested.
    """
    return batch_of(*[f"rank(close+{index})" for index in range(size)], batch_id=batch_id)


# -- the rungs ---------------------------------------------------------------


def test_the_ladder_is_b1s_and_not_this_modules() -> None:
    """U-15. The rungs are a capability fact, so they live with the rest of the profile; a
    private copy here would drift from the one B5 reads when it accounts for a shrink."""
    assert SHRINK_LADDER == (10, 5, 2, 1)
    assert resource_shrink.SHRINK_LADDER is SHRINK_LADDER


@pytest.mark.parametrize(
    "size,expected",
    [(10, 5), (5, 2), (2, 1), (1, None), (7, 5), (3, 2), (11, 10), (100, 10)],
)
def test_the_next_rung_is_the_largest_one_strictly_below(size: int, expected: int | None) -> None:
    """Strictly below, so a batch already sitting on a rung still descends -- a 10 that failed
    goes to 5 rather than being handed its own size back and retried unchanged for ever.

    A batch *between* rungs drops to the largest rung under it: seven goes to five, which is one
    step down, not two.
    """
    assert next_rung(size) == expected


def test_the_ladder_only_ever_descends() -> None:
    """§29, R-7: upward exploration is limit probing, and the risk is account termination. The
    property is asserted over the whole ladder rather than at one rung, because "let's try a
    bigger batch now that it is quiet" is a change someone makes at a single call site."""
    for rung in SHRINK_LADDER:
        below = next_rung(rung)
        assert below is None or below < rung


def test_a_rung_below_one_is_refused_rather_than_used() -> None:
    """A ladder of `(2, 0)` would shrink a two-child batch to nothing and the caller's `for`
    loop would read it as "no work", which is how a candidate silently never runs."""
    with pytest.raises(ShrinkLadderViolation):
        next_rung(5, ladder=(5, 2, 0))


def test_the_ladder_index_is_the_position_and_not_the_size() -> None:
    """`sim_shrink_event` is keyed `UNIQUE(batch_id, ladder_index)`, so the index has to be
    stable across a multi-step descent: two rows for the same batch at 5 and at 2 must differ
    in this column, and they do because it counts steps rather than children."""
    assert [ladder_index(rung) for rung in (10, 5, 2, 1)] == [0, 1, 2, 3]
    with pytest.raises(ShrinkLadderViolation):
        ladder_index(7)


# -- §14 test 14: ten to five ------------------------------------------------


def test_a_ten_child_batch_shrinks_to_two_fives() -> None:
    """§14 test 14. Two parents, five children each, and the same ten children."""
    produced = resource(batch(10))
    assert isinstance(produced, tuple)
    assert [part.size for part in produced] == [5, 5]
    assert all(part.path == "ARRAY" for part in produced)
    verify_partition(batch(10), produced)


def test_the_shrunk_batches_are_new_submissions_and_not_retries_of_the_old_one() -> None:
    """N-29. The `batch_hash` is derived from the children, so it changes by construction rather
    than by someone remembering to change it -- and the `idempotency_key` follows, which is what
    keeps the platform from being able to mistake a replacement for the original."""
    original = batch(10)
    produced = resource(original)
    assert isinstance(produced, tuple)
    hashes = {part.batch_hash for part in produced}
    assert original.batch_hash not in hashes
    assert len(hashes) == 2, "the two halves are different submissions from each other, too"
    keys = {
        idempotency_key(
            child_config_hashes=part.config_hashes,
            hypothesis_version_id="hv-1",
            attempt_ordinal=1,
        )
        for part in produced
    }
    original_key = idempotency_key(
        child_config_hashes=original.config_hashes,
        hypothesis_version_id="hv-1",
        attempt_ordinal=1,
    )
    assert original_key not in keys and len(keys) == 2


def test_a_shrunk_batch_id_carries_the_rung_it_was_produced_at() -> None:
    """The `UNIQUE(batch_id, ladder_index)` key needs a `batch_id` that survives the descent:
    `b1#1.0` and `b1#1.1` are the two halves at rung index 1, and the second step's ids are
    derived from those, so the whole path is readable off the id."""
    produced = resource(batch(10, batch_id="b1"))
    assert isinstance(produced, tuple)
    assert [part.batch_id for part in produced] == ["b1#1.0", "b1#1.1"]
    assert all(LADDER_SEPARATOR in part.batch_id for part in produced)


# -- §14 test 15: the full ladder --------------------------------------------


def test_the_full_ladder_walks_ten_five_two_one_and_then_reclassifies() -> None:
    """§14 test 15, driven as a descent rather than as four separate calls: each step's output
    is the next step's input, which is the only way the partition property is checked against
    the *original* ten children at every rung.

    A part already at the floor is carried forward rather than shrunk again, because that is
    what the caller does: `_submit_one` recurses per part, and a one-child part that has not
    itself failed has no reason to descend.
    """
    original = batch(10)
    sizes: list[list[int]] = []
    frontier: list[Batch] = [original]
    for _ in range(3):
        produced_all: list[Batch] = []
        for part in frontier:
            if part.size == 1:
                produced_all.append(part)
                continue
            produced = resource(part)
            assert isinstance(produced, tuple), f"size {part.size} should still divide"
            produced_all.extend(produced)
        sizes.append(sorted(part.size for part in produced_all))
        verify_partition(original, produced_all)
        frontier = produced_all

    assert sizes == [[5, 5], [1, 1, 2, 2, 2, 2], [1] * 10], sizes
    assert all(part.size == 1 for part in frontier)
    assert all(part.path == "SINGLE" for part in frontier)
    floors = [resource(part) for part in frontier]
    assert all(isinstance(item, Reclassify) for item in floors), "the floor is not a fifth rung"
    assert {item.reason_code for item in floors} == {"SHRINK_FLOOR_REACHED"}  # type: ignore[union-attr]


def test_a_five_child_batch_divides_into_two_twos_and_a_one() -> None:
    """The remainder is a batch, not a discard. Five children at rung 2 is 2+2+1, and the odd
    child is submitted as a single object rather than dropped or padded."""
    produced = resource(batch(5))
    assert isinstance(produced, tuple)
    assert [part.size for part in produced] == [2, 2, 1]
    assert [part.path for part in produced] == ["ARRAY", "ARRAY", "SINGLE"]


# -- §14 test 16: the floor --------------------------------------------------


def test_a_one_child_resource_error_reclassifies_rather_than_shrinking() -> None:
    """§14 test 16, F-3. A resource complaint about a batch that cannot be made smaller has
    disproved itself: something else is wrong and we do not know what. `UNKNOWN` is the arm that
    holds the reservation and quarantines for a human, which is what an unexplained failure
    deserves; `RESOURCE` carried forward would loop."""
    produced = resource(batch(1))
    assert isinstance(produced, Reclassify)
    assert produced.size == 1
    assert produced.classification is Classification.UNKNOWN
    assert produced.reason_code
    assert produced.batch_hash == batch(1).batch_hash


def test_the_floor_cannot_be_iterated_past_by_accident() -> None:
    """Why the floor is a `Reclassify` and not an empty tuple: `for part in produced:` over `()`
    is silently a no-op, and the finding -- that the classification was wrong -- would vanish."""
    produced = resource(batch(1))
    with pytest.raises(TypeError):
        list(produced)  # type: ignore[call-overload]


# -- F-1: what does not shrink ----------------------------------------------


@pytest.mark.parametrize(
    "classification",
    [c for c in Classification if c is not Classification.RESOURCE],
)
def test_only_a_resource_classification_shrinks(classification: Classification) -> None:
    """F-1's forbidden column. Shrinking a `400` produces two smaller batches that fail the same
    way, then four, and the expression that was wrong all along never gets looked at -- a loop
    that spends quota and reports nothing."""
    with pytest.raises(ShrinkLadderViolation) as caught:
        shrink(batch=batch(10), classification=classification)
    assert caught.value.details["classification"] == classification.value
    assert caught.value.details["batch_fp6"] == fp6(batch(10).batch_hash), (
        "S-8: the exception names the batch by fingerprint, never by expression"
    )


# -- the partition ----------------------------------------------------------


@pytest.mark.parametrize("size", [2, 3, 5, 7, 9, 10])
def test_a_shrink_partitions_the_children(size: int) -> None:
    """Every child exactly once, in order, across the parts. A lost child is a candidate that
    silently never ran, which makes B5's trial count wrong in the direction that flatters."""
    original = batch(size)
    produced = resource(original)
    assert isinstance(produced, tuple)
    flattened = [child for part in produced for child in part.children]
    assert [child.config_hash for child in flattened] == list(original.config_hashes)
    assert sum(part.size for part in produced) == size


def test_a_shrink_that_re_paired_correlation_ids_is_refused() -> None:
    """The check that costs nothing and catches the worst outcome: a shrink that kept every
    child but swapped two ids preserves the count, passes a naive partition check, and attributes
    every result to the wrong candidate for the rest of the run."""
    original = batch(4)
    produced = resource(original)
    assert isinstance(produced, tuple)
    swapped = Batch(
        batch_id=produced[0].batch_id,
        group_key=produced[0].group_key,
        children=produced[0].children,
        correlation_ids=tuple(reversed(produced[0].correlation_ids)),
        path=produced[0].path,
    )
    with pytest.raises(ShrinkLadderViolation):
        verify_partition(original, (swapped,) + produced[1:])


def test_the_group_key_survives_the_shrink() -> None:
    """U-5: the five shared settings are what make a multisim legal. A shrink divides children
    and touches nothing else, so each part is still a submittable parent."""
    original = batch(10)
    produced = resource(original)
    assert isinstance(produced, tuple)
    assert all(part.group_key == original.group_key for part in produced)


# -- §10: the event payload -------------------------------------------------


def test_the_shrink_payload_shows_the_descent_and_no_alpha_text() -> None:
    """§10's `RESOURCE_SHRINK` row. Sizes rather than expressions: a reader lining two rows up
    needs to see `10 -> 5`, and no part of that needs the candidate's text."""
    original = batch(10)
    produced = resource(original)
    payload = describe(original=original, produced=produced)
    assert payload["from_size"] == 10 and payload["to_size"] == 5
    assert payload["ladder_index"] == 1 and payload["parts"] == 2
    assert payload["reclassified"] is False
    assert payload["batch_id"] == "b1"
    blob = repr(payload)
    assert "rank(" not in blob, blob
    assert original.batch_hash not in blob, "the fingerprint travels, the full hash does not"


def test_the_floor_payload_names_the_new_classification_and_no_size_to_go_to() -> None:
    """§10's `SHRINK_RECLASSIFIED` row. `to_size: None` rather than `0` or `1`: there is no
    smaller batch, and a number here would read as one that was attempted."""
    original = batch(1)
    payload = describe(original=original, produced=resource(original))
    assert payload["to_size"] is None and payload["ladder_index"] is None
    assert payload["reclassified"] is True
    assert payload["new_classification"] == Classification.UNKNOWN.value
    assert payload["from_size"] == 1
