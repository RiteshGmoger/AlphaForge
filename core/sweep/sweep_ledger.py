"""§23.1 boundary 4: a round authorisation and every variant it authorises, in one transaction.

The round and its variants are written together because the alternative has a shape that cannot be
recovered from. A crash between the two writes leaves either an authorisation for twelve variants
that do not exist — which reads as a round somebody cancelled — or twelve variants belonging to no
authorisation, which is the unbounded sweep §5.8 prohibits, recorded as if it had been approved.

What this module holds that `authorisation.py` cannot:

- **The counts come from rows** (§32 case 174). `counts_for` reads `store.rounds(...)` and
  `store.candidate_count(...)` on every call and caches nothing, so a restart mid-round derives the
  same numbers the previous process did. There is no counter to be stale.
- **The authorisation and the variants must agree.** `record_round` refuses a `VariantSet` whose
  count differs from what was authorised (`RoundAuthorisation.covers`), before the store is touched.
  §5.8 has no partial grant, so an eight-variant round under a twelve-variant authorisation is a
  bookkeeping error, not a smaller sweep.
- **Nothing here decides.** There is no judge import, no gate import and no council import. A round
  is authorised by `authorisation.py` from counts, and this module writes what it was handed.

Kept out of `core/sweep/__init__.py` on purpose, exactly as `council_ledger` is kept out of
`core/council` and `decision_journal` out of `core/judges`. A caller that persists a sweep names this
module in its import line, where a reviewer sees it.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Mapping, Sequence

from .authorisation import authorise_round, counts_from_rows
from .contracts import AuthorisationKind, RoundAuthorisation, SweepCounts, VariantSet
from .errors import SweepGridCollapsed

if TYPE_CHECKING:  # pragma: no cover - import cycle avoidance only
    from ..b8_store import B8Store

__all__ = [
    "RoundReceipt",
    "authorise",
    "counts_for",
    "existing_round",
    "record_round",
    "round_history",
    "sweep",
    "variants_of",
]


@dataclass(frozen=True)
class RoundReceipt:
    """What recording one round did.

    ``written`` is `False` on a replay — the same authorisation, from the same counts, hashing to the
    same `round_id`. §22 needs that collapse: a retried commit of an authorised round must not spend
    a second ordinal, because `UNIQUE(hypothesis_version_id, round_ordinal)` would refuse the row and
    the retry would look like a cap violation.
    """

    round_id: str
    written: bool
    round_ordinal: int
    variants: int
    reauthorisation: bool
    counts_before: SweepCounts


def counts_for(store: "B8Store", hypothesis_version_id: str) -> SweepCounts:
    """§7.1's counts, derived from rows on every call.

    Two reads rather than one: the rounds carry the re-authorisation flags the run-length is computed
    from, and the candidate count spans every round of the version — three rounds of twelve *is* the
    thirty-six, not a way around it.
    """
    return counts_from_rows(
        store.rounds(hypothesis_version_id),
        candidates_used=store.candidate_count(hypothesis_version_id),
    )


def authorise(
    store: "B8Store",
    hypothesis_version_id: str,
    requested: int,
    *,
    kind: AuthorisationKind | str = AuthorisationKind.JUDGE,
    authorised_by: str = "judge",
    rationale: str = "bounded sweep round within §5.8's caps",
    reauthorisation: bool = False,
    dimensions: Sequence[Any] = (),
) -> RoundAuthorisation:
    """`authorise_round` with the counts read from the store instead of supplied.

    The one line worth having: every caller that forgets to pass `counts` authorises against a fresh
    line, and a fresh line has three rounds and thirty-six candidates available. This function makes
    the safe call the short one.
    """
    return authorise_round(
        hypothesis_version_id,
        requested,
        counts=counts_for(store, hypothesis_version_id),
        kind=kind,
        authorised_by=authorised_by,
        rationale=rationale,
        reauthorisation=reauthorisation,
        dimensions=dimensions,
    )


def record_round(
    store: "B8Store",
    authorisation: RoundAuthorisation,
    variants: VariantSet,
    *,
    authorised_at: str,
) -> RoundReceipt:
    """Write the round and its variants together. §23.1's fourth transaction boundary.

    Refuses a mismatch between what was authorised and what was enumerated before touching the
    store, and refuses a `VariantSet` belonging to another version — the second because
    `sw_sweep_variant.hypothesis_version_id` is what the thirty-six cap counts, so a variant filed
    under the wrong version is a cap that silently stops applying.
    """
    if authorisation.hypothesis_version_id != variants.hypothesis_version_id:
        raise SweepGridCollapsed(
            "the authorisation and the variants name different hypothesis versions; the candidate "
            "cap counts by version, so the mismatch would retire the cap rather than move a row",
            reason_code="SWEEP_GRID_COLLAPSED",
            authorised=authorisation.hypothesis_version_id,
            enumerated=variants.hypothesis_version_id,
        )
    if not authorisation.covers(variants.variants):
        raise SweepGridCollapsed(
            f"the round was authorised for {authorisation.requested} variants and {variants.count} "
            "were enumerated; §5.8 has no partial grant, so the honest record is a new "
            "authorisation for the number actually searched",
            reason_code="SWEEP_GRID_COLLAPSED",
            authorised=int(authorisation.requested),
            enumerated=variants.count,
        )
    written = store.authorise_round(
        **authorisation.as_row(),
        variants=list(variants.rows()),
        authorised_at=str(authorised_at),
    )
    return RoundReceipt(
        round_id=authorisation.round_id,
        written=bool(written),
        round_ordinal=int(authorisation.round_ordinal),
        variants=variants.count,
        reauthorisation=bool(authorisation.reauthorisation),
        counts_before=authorisation.counts,
    )


def existing_round(store: "B8Store", variants: VariantSet) -> Mapping[str, Any] | None:
    """The round that already holds exactly these variants, if one does.

    §22 says a re-enumeration inserts nothing new, and `UNIQUE(round_id, variant_hash)` delivers that
    *within* a round. Across rounds it cannot: the same twelve variants recorded under a second
    `round_id` are twelve new rows, and they spend twelve of the thirty-six.

    Which is the retry a crash produces. A process that enumerated, wrote, and died before its caller
    saw the receipt retries the whole call, derives a round ordinal one higher, and would burn the
    cap twice for one round of work. So the match is by *content*: the same variant hashes, in the
    same version, is the same round.

    Set comparison rather than ordered, because two enumerations that differ only in ordinal are the
    same search — and equality rather than containment, because a round holding these twelve *and*
    another is a wider round that this set does not describe.
    """
    wanted = set(variants.hashes)
    if not wanted:
        return None
    for row in store.rounds(variants.hypothesis_version_id):
        round_id = str(row["round_id"])
        held = {str(item["variant_hash"]) for item in store.variants(round_id)}
        if held == wanted:
            return row
    return None


def sweep(
    store: "B8Store",
    variants: VariantSet,
    *,
    authorised_at: str,
    kind: AuthorisationKind | str = AuthorisationKind.JUDGE,
    authorised_by: str = "judge",
    rationale: str = "bounded sweep round within §5.8's caps",
    reauthorisation: bool = False,
) -> RoundReceipt:
    """One enumerated set, authorised against the rows and recorded. The ordinary path.

    Authorisation happens *before* the write and from the store's own counts, so the caps are read
    from the same rows the triggers count. A caller that enumerated twelve variants for a version
    with four candidates left gets `CapExceeded` here, with the number and the citation, rather than
    an `IntegrityError` from `trg_sweep_cap_candidates` naming neither.

    A set already recorded for this version returns its existing round with ``written=False`` and no
    write at all — see `existing_round` for why that check is not what `UNIQUE(round_id,
    variant_hash)` already does.
    """
    already = existing_round(store, variants)
    if already is not None:
        return RoundReceipt(
            round_id=str(already["round_id"]),
            written=False,
            round_ordinal=int(already["round_ordinal"]),
            variants=variants.count,
            reauthorisation=bool(int(already["reauthorisation"] or 0)),
            counts_before=counts_for(store, variants.hypothesis_version_id),
        )
    authorisation = authorise_round(
        variants.hypothesis_version_id,
        variants.count,
        counts=counts_for(store, variants.hypothesis_version_id),
        kind=kind,
        authorised_by=authorised_by,
        rationale=rationale,
        reauthorisation=reauthorisation,
        dimensions=(variants.dimension,),
    )
    return record_round(store, authorisation, variants, authorised_at=authorised_at)


def round_history(store: "B8Store", hypothesis_version_id: str) -> list[dict[str, Any]]:
    """One version's rounds, oldest first. Superseded nothing — a round cannot be un-authorised."""
    return store.rounds(hypothesis_version_id)


def variants_of(store: "B8Store", round_id: str) -> list[Mapping[str, Any]]:
    """One round's variants, in enumeration order."""
    return list(store.variants(round_id))
