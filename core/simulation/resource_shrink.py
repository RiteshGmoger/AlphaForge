"""The shrink ladder: one step down, never up, never to zero (§8.4, §9.5).

Pure. Given a batch the platform said it lacked resources for, return the smaller batches
that cover the same children — or a :class:`~core.simulation.contracts.Reclassify` when
there is nothing left to divide.

The ladder is `(10, 5, 2, 1)` and lives in B1 (U-15: the rungs are our choice, the advice to
reduce the batch is the platform's, `2.md:3021`). Three properties are enforced here rather
than trusted to call sites:

**It never moves upward.** Not after a success, not after a quiet period, not by
configuration at runtime. Upward exploration is limit probing, which carries an
account-termination risk (§29, R-7), and "let's try a bigger batch now that it's quiet" is
exactly how a well-meaning refactor gets there.

**It never reaches zero.** A resource error on a one-child batch is not a resource problem —
returning an empty tuple would flow through the caller's `for` loop as "nothing to retry" and
the real finding, that the classification was wrong, would vanish. So size 1 returns a
`Reclassify`, which a caller cannot iterate past by accident.

**Every child survives the shrink.** The returned batches partition the original children;
:func:`verify_partition` makes that checkable, and §32 checks it.

The new batches get new `batch_hash`es for free — the hash is derived from the children, and
they now have different children. That is the point: a shrunk submission is a *different*
submission, and reusing the pre-shrink `idempotency_key` would make the retry
indistinguishable from the original (N-29). The key is derived from the child hashes in
`determinism.idempotency_key`, so it changes by construction rather than by remembering to
change it.
"""

from __future__ import annotations

from typing import Sequence

from ..worldquant.capability_profile import SHRINK_LADDER
from .contracts import Batch, Classification, Reclassify
from .determinism import fp6
from .errors import ShrinkLadderViolation

#: Appended to a shrunk batch's id so the `UNIQUE(batch_id, ladder_index)` on
#: `sim_shrink_event` (§22) has something stable to key on across a multi-step descent.
LADDER_SEPARATOR = "#"


def next_rung(size: int, ladder: Sequence[int] = SHRINK_LADDER) -> int | None:
    """The largest rung strictly below ``size``, or ``None`` at the floor.

    Strictly below, so a batch already sitting on a rung still descends: a size-10 batch that
    failed goes to 5, not back to 10. A batch *between* rungs (a group of seven, say) drops to
    the largest rung under it rather than to the next rung under the nearest one — seven goes
    to five, which is one step, not two.
    """
    rungs = sorted({int(item) for item in ladder}, reverse=True)
    if any(rung < 1 for rung in rungs):
        raise ShrinkLadderViolation("a ladder rung below 1 would shrink to nothing", rungs=str(rungs))
    for rung in rungs:
        if rung < int(size):
            return rung
    return None


def ladder_index(rung: int, ladder: Sequence[int] = SHRINK_LADDER) -> int:
    """Where ``rung`` sits in the ladder, largest first. Part of the shrink event's key."""
    rungs = sorted({int(item) for item in ladder}, reverse=True)
    try:
        return rungs.index(int(rung))
    except ValueError:
        raise ShrinkLadderViolation("size is not a ladder rung", size=int(rung)) from None


def shrink(
    *,
    batch: Batch,
    classification: Classification,
    ladder: Sequence[int] = SHRINK_LADDER,
) -> tuple[Batch, ...] | Reclassify:
    """One ladder step down, or a `Reclassify` at the floor (§9.5).

    Refuses outright on any classification but `RESOURCE`. F-1's forbidden column says a
    `400` must not be treated as a resource problem, and the failure mode is quiet: shrinking
    a validation failure produces two smaller batches that fail the same way, then four, and
    the expression that was wrong all along never gets looked at.
    """
    if classification is not Classification.RESOURCE:
        raise ShrinkLadderViolation(
            "only a resource classification shrinks a batch",
            classification=classification.value,
            batch_fp6=fp6(batch.batch_hash),
        )

    rung = next_rung(batch.size, ladder)
    if rung is None:
        # §8.4's floor. Not an error and not a failure — a finding: the platform reported a
        # resource problem for a batch that cannot be made smaller, so the classification
        # itself is what needs revisiting.
        #
        # `Reclassify.classification` is the *new* verdict, not the one that got us here, and
        # it is `UNKNOWN` by default rather than `RESOURCE` carried forward. F-3's whole
        # point is that at the floor the resource reading has been disproved: something else
        # is wrong and we do not know what. `UNKNOWN` is the arm that holds the reservation
        # and quarantines for a human, which is the right behaviour for a failure nobody has
        # explained yet.
        return Reclassify(batch_hash=batch.batch_hash, size=batch.size)

    index = ladder_index(rung, ladder)
    children = list(batch.children)
    correlations = list(batch.correlation_ids)
    produced: list[Batch] = []
    offset = 0
    ordinal = 0
    while offset < len(children):
        run = min(rung, len(children) - offset)
        slice_children = tuple(children[offset : offset + run])
        slice_ids = tuple(correlations[offset : offset + run])
        produced.append(
            Batch(
                batch_id=f"{batch.batch_id}{LADDER_SEPARATOR}{index}.{ordinal}",
                group_key=batch.group_key,
                children=slice_children,
                correlation_ids=slice_ids,
                path="SINGLE" if run == 1 else "ARRAY",
            )
        )
        offset += run
        ordinal += 1

    result = tuple(produced)
    verify_partition(batch, result)
    return result


def verify_partition(original: Batch, produced: Sequence[Batch]) -> None:
    """Assert the shrink lost nothing and invented nothing.

    Called on the way out of :func:`shrink` rather than left to a test, because the property
    is cheap to check and the consequence of losing a child is a candidate that silently
    never ran — which makes the trial count wrong and corrupts B5's accounting in the
    direction that flatters the results.

    Correlation ids are checked alongside the configurations: a shrink that kept every child
    but re-paired the ids would preserve the count and destroy the attribution.
    """
    before = list(original.config_hashes)
    after = [item for child in produced for item in child.config_hashes]
    if sorted(before) != sorted(after):
        raise ShrinkLadderViolation(
            "a shrink changed the set of children",
            before=len(before),
            after=len(after),
        )
    pairs_before = set(zip(original.config_hashes, original.correlation_ids))
    pairs_after = {
        pair for child in produced for pair in zip(child.config_hashes, child.correlation_ids)
    }
    if pairs_before != pairs_after:
        raise ShrinkLadderViolation("a shrink re-paired children with correlation ids")


def describe(
    *,
    original: Batch,
    produced: Sequence[Batch] | Reclassify,
    ladder: Sequence[int] = SHRINK_LADDER,
) -> dict[str, object]:
    """The `RESOURCE_SHRINK` / `SHRINK_RECLASSIFIED` payload, credential-free (§10).

    §10's two rows name the fields: a shrink emits `batch_id`, `from_size`, `to_size` and
    `ladder_index`; a floor emits `batch_id` and `new_classification`. `batch_id` is ours —
    derived in `batch_packer.batch_id_for` from a hypothesis id and a group fingerprint — so
    it carries no platform text and no credential, and it is the column `sim_shrink_event`
    keys on. Sizes rather than expressions: a reader of the event log needs to see the
    descent (10 → 5 → 2) and to line two rows up, and neither needs the alpha text.
    """
    if isinstance(produced, Reclassify):
        return {
            "batch_id": original.batch_id,
            "batch_fp6": fp6(original.batch_hash),
            "from_size": original.size,
            "to_size": None,
            "ladder_index": None,
            "reclassified": True,
            "new_classification": produced.classification.value,
            "reason_code": produced.reason_code,
        }
    to_size = max((child.size for child in produced), default=0)
    return {
        "batch_id": original.batch_id,
        "batch_fp6": fp6(original.batch_hash),
        "from_size": original.size,
        "to_size": to_size,
        "ladder_index": ladder_index(to_size, ladder),
        "parts": len(produced),
        "reclassified": False,
        "new_batch_ids": [child.batch_id for child in produced],
        "new_batch_fp6": [fp6(child.batch_hash) for child in produced],
    }
