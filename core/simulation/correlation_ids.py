"""Attribution computed before submission, and recomputable after a crash (§5.2).

The whole module exists because of one platform fact: `children[]` arrives only at parent
completion (`2.md:4835`). A ten-child batch therefore returns ten opaque ids at the end,
and without a mapping written *before* the POST there is nothing to attribute them to. The
templates that produced them are known only to us, and only before we send.

So the id is derived from `(hypothesis_version_id, config_hash, child_index)` rather than
from `uuid4()`. That is not a preference about id aesthetics — it is what makes
reconciliation possible. On an unknown outcome the reconciler has to ask the platform about
ids it may never have received, and a random id cannot be recomputed from state that
survived the crash.

Pure: no clock, no database, no randomness. The transaction that writes the mapping
alongside the journal intent is `submission_journal`'s job (§23.1); this module only
computes.
"""

from __future__ import annotations

from typing import Iterable, Sequence

from .determinism import correlation_id as _correlation_id
from .determinism import fp6
from .errors import MalformedResponse

#: The separator in a correlation id. A colon rather than a dash or an underscore because
#: `hypothesis_version_id` and the fingerprint may both contain those, and an id a human
#: cannot split by eye on the quarantine board is an id they will split wrongly.
SEPARATOR = ":"


def correlation_id(*, hypothesis_version_id: str, config_hash: str, child_index: int) -> str:
    """`{hypothesis_version_id}:{fp6(config_hash)}:{child_index}` (§5.2).

    Readable on purpose. A human triaging a quarantine needs the hypothesis and the child
    index at a glance; only the configuration is compressed, and to a fingerprint rather
    than a full hash so the id stays short enough to read aloud.

    Not a hash overall, which means it is not opaque and not collision-proof by
    construction — :func:`assign` is what guarantees uniqueness within a batch, and
    `UNIQUE(correlation_id)` on `sim_batch_child` is what guarantees it across batches.
    """
    if not str(hypothesis_version_id):
        raise MalformedResponse("a correlation id needs a hypothesis_version_id")
    return _correlation_id(
        hypothesis_version_id=str(hypothesis_version_id),
        config_hash_value=str(config_hash),
        child_index=int(child_index),
    )


def assign(*, hypothesis_version_id: str, config_hashes: Sequence[str]) -> tuple[str, ...]:
    """One id per child, positional with ``config_hashes``.

    Positional is the contract: index *i* of the returned tuple belongs to index *i* of the
    batch, which is how :class:`~core.simulation.contracts.Batch` checks the two line up.

    A duplicate configuration inside one batch is neither refused nor deduplicated (E-7).
    Two identical children are two identical simulations — the platform will run both and
    charge for both, and B5 has to count both trials (I3) — so each gets its own id, which
    stays unique because `child_index` is part of the id. Collapsing them, or refusing the
    second, would make the reservation, the trial count, and the returned `children[]`
    disagree about how many things happened, in the direction that flatters the results.
    """
    hashes = [str(item) for item in config_hashes]
    return tuple(
        correlation_id(
            hypothesis_version_id=hypothesis_version_id,
            config_hash=item,
            child_index=index,
        )
        for index, item in enumerate(hashes)
    )


def parse(value: str) -> tuple[str, str, int]:
    """Split an id back into `(hypothesis_version_id, config_fingerprint, child_index)`.

    Splits from the **right**, twice, because a `hypothesis_version_id` may itself contain a
    colon while the fingerprint and the index cannot. A left-to-right split works on every
    id we generate today and breaks the day an id format upstream gains a prefix.
    """
    text = str(value)
    head, _, index_text = text.rpartition(SEPARATOR)
    hypothesis_version_id, _, fingerprint = head.rpartition(SEPARATOR)
    if not hypothesis_version_id or not fingerprint or not index_text.isdigit():
        raise MalformedResponse("not a correlation id", correlation_fp6=fp6(text))
    return hypothesis_version_id, fingerprint, int(index_text)


def matches_config(value: str, *, config_hash: str) -> bool:
    """Whether ``value`` was generated for ``config_hash``.

    The reconciler's tool: given a stored id and a stored configuration it can confirm the
    pairing without trusting the row's other columns. A fingerprint comparison rather than a
    full-hash one, because the id only ever carried the fingerprint.
    """
    try:
        _, fingerprint, _ = parse(value)
    except MalformedResponse:
        return False
    return fingerprint == fp6(str(config_hash))


def for_hypothesis(value: str, *, hypothesis_version_id: str) -> bool:
    """Whether ``value`` belongs to ``hypothesis_version_id``.

    Used to scope a reconciliation alpha lookup: B7 asks about ids it computed for *this*
    hypothesis and never sweeps the account for anything that looks orphaned.
    """
    try:
        owner, _, _ = parse(value)
    except MalformedResponse:
        return False
    return owner == str(hypothesis_version_id)


def recompute_all(*, hypothesis_version_id: str, config_hashes: Iterable[str]) -> tuple[str, ...]:
    """Rebuild a batch's ids from surviving state, for §24's journal sweep.

    A separate name from :func:`assign` even though the bodies agree, because the intent
    differs and the difference matters at a review: :func:`assign` mints ids for a batch
    about to be sent, while this one reconstructs ids for a batch that may already have
    been. If the two ever need to diverge, the call sites are already separated.
    """
    return assign(hypothesis_version_id=hypothesis_version_id, config_hashes=list(config_hashes))
