"""§5.8: the three caps, and the one act that gets past the middle one.

```
variants_per_round      <= 12
rounds_without_reauth   <= 3
candidates_per_version  <= 36
```

`2.md:3491` calls these **overfitting prohibitions**, and that word decides four things about this
module:

1. **There is no configuration path to any of them.** The numbers live in
   :mod:`core.sweep.limits` as module constants — not a settings key, not a constructor default, not
   an argument with a default value that a caller could raise (§32 case 171). A `sweep.max_variants`
   setting would be read by somebody in a hurry on a day the sweep felt too small, and a platform
   rule would quietly become a preference.
2. **Exceeding one raises; it never truncates** (F-17, case 172). `authorise_round` has no partial
   grant and `RoundAuthorisation` has no `granted` field that could differ from `requested`. A round
   authorised for twelve out of a requested twenty looks, afterwards, exactly like a round that
   searched twenty.
3. **Re-authorisation is a recorded act, never a counter reset** (case 170). Getting past the
   fourth round needs `reauthorisation=True` *and* a named authoriser *and* a written rationale, and
   the store's `CHECK` refuses a `HUMAN` authorisation signed `"automation"`.
4. **The counts are derived from rows** (case 174). `SweepCounts` is computed from
   `store.rounds(...)` and `store.candidate_count(...)`, so a crash mid-round cannot leave a counter
   at a number the rows disagree with. Nothing here caches.

The functions are pure and take the counts as an argument; :mod:`core.sweep.sweep_ledger` is the
module that reads them from a store and writes the row. That split is `decision_journal`'s split,
for the same reason: a caller that persists an authorisation names the writer in its own import
line, where a reviewer sees it.
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from ..b8_errors import CapExceeded
from .contracts import (
    AuthorisationKind,
    RoundAuthorisation,
    SweepCounts,
    VariantSet,
)
from .enumerator import sweepable
from .errors import ReauthorisationRequired
from .limits import (
    CANDIDATES_PER_VERSION,
    CAP_CITATION,
    ROUNDS_WITHOUT_REAUTH,
    VARIANTS_PER_ROUND,
)

__all__ = [
    "authorise_round",
    "authorise_variants",
    "counts_from_rows",
    "headroom",
    "refuse_a_machine_signing_as_a_human",
]


def counts_from_rows(rows: Sequence[Mapping[str, Any]], *, candidates_used: int = 0) -> SweepCounts:
    """§7.1's derived counts, from `store.rounds(version_id)` and `store.candidate_count(...)`.

    ``rounds_since_authorisation`` is a run-length, not a total: it counts forward from the last row
    whose `reauthorisation` flag was set, because §5.8's middle cap is three rounds *before somebody
    signs again* rather than three rounds ever. A row that *is* the re-authorisation resets the run
    to zero and is not itself counted against the next three — signing and then immediately being
    told to sign again would make the signature meaningless.

    Pure, and takes rows rather than a store, so the arithmetic is testable without a database and
    identical to `B8Store.sweep_headroom`'s.
    """
    since = 0
    for row in rows:
        since = 0 if int(row.get("reauthorisation") or 0) else since + 1
    return SweepCounts(
        rounds_recorded=len(rows),
        rounds_since_authorisation=since,
        candidates_used=int(candidates_used),
    )


def headroom(counts: SweepCounts) -> dict[str, Any]:
    """What is left before each cap, as data a report renders without a fourth copy of the numbers.

    Deliberately the same keys `B8Store.sweep_headroom` returns, so a UI reading one can read the
    other. The store's version is the one with the rows; this one is the one a caller already
    holding counts can use without a second read.
    """
    return {
        "rounds_recorded": counts.rounds_recorded,
        "rounds_since_authorisation": counts.rounds_since_authorisation,
        "reauthorisation_due": counts.reauthorisation_due,
        "rounds_remaining": counts.rounds_remaining,
        "candidates_used": counts.candidates_used,
        "candidates_remaining": counts.candidates_remaining,
        "variants_per_round": VARIANTS_PER_ROUND,
        "variants_allowed_now": counts.variants_allowed,
        "cap_citation": CAP_CITATION,
    }


def refuse_a_machine_signing_as_a_human(kind: AuthorisationKind, authorised_by: str) -> None:
    """A `HUMAN` authorisation may not be signed by automation (I4).

    The database refuses this too — `CHECK(authorisation_kind <> 'HUMAN' OR ...)` — and the check is
    here as well so the refusal happens before a row is attempted and names the actor. Both layers,
    for §5.8's reason: an application check is one refactor from being a comment.

    `SYSTEM_ACTORS` is imported lazily and from B7's store, which is the list the trigger is built
    from. Read rather than retyped (U-5): a second copy of that tuple would drift, and the drift
    would show up as a row the application accepted and the database rejected. Lazy because
    importing a store module at import time would make this package's purity claim false.
    """
    if kind is not AuthorisationKind.HUMAN:
        return
    from ..simulation.sim_store import SYSTEM_ACTORS

    if str(authorised_by).strip().lower() in set(SYSTEM_ACTORS):
        raise ValueError(
            f"a HUMAN authorisation may not be signed {authorised_by!r}; a machine signing as a "
            "human is the forgery §5.8's CHECK refuses (I4)"
        )


def authorise_round(
    version_id: str,
    requested: int,
    *,
    counts: SweepCounts | None = None,
    kind: AuthorisationKind | str = AuthorisationKind.JUDGE,
    authorised_by: str = "judge",
    rationale: str = "bounded sweep round within §5.8's caps",
    reauthorisation: bool = False,
    dimensions: Sequence[Any] = (),
) -> RoundAuthorisation:
    """§9.4's signature: `authorise_round(version_id, requested) -> RoundAuthorisation`.

    Raises on the 13th variant, the 4th unauthorised round, and the 37th candidate — the three
    refusals case 169, 170 and 172 name, in that order of checking. The order is chosen so the
    refusal a caller sees is the one they can act on: a request for twenty variants is a bad request
    whatever the round history says, while a request for eight on a line that has used thirty-four
    candidates is a fine request at the wrong time.

    ``counts`` defaults to a fresh line rather than to a store read, which is what makes the
    two-argument call in §9.4 honest. A caller with history passes it; `sweep_ledger.authorise` is
    the one that derives it from rows.

    ``dimensions`` are the dimension *names* this round searches, recorded on the row. Validated
    through `sweepable`, so an authorisation cannot be granted for `testPeriod` even though the
    enumerator is the module that would have refused to enumerate it — the audit row would otherwise
    claim a search nobody could have run.
    """
    history = counts if counts is not None else SweepCounts()
    asked = int(requested)
    if asked < 1:
        raise ValueError("a round of zero variants is not a round")
    named = tuple(sweepable(item).value for item in dimensions)

    if asked > VARIANTS_PER_ROUND:
        raise CapExceeded(
            f"at most {VARIANTS_PER_ROUND} variants per round; {asked} were requested and a sweep "
            "is refused rather than truncated (§5.8)",
            cap="variants_per_round",
            limit=VARIANTS_PER_ROUND,
            requested=asked,
            citation=CAP_CITATION,
            hypothesis_version_id=str(version_id),
        )

    if history.reauthorisation_due and not reauthorisation:
        raise ReauthorisationRequired(
            f"{history.rounds_since_authorisation} rounds since the last authorisation reaches "
            f"§5.8's cap of {ROUNDS_WITHOUT_REAUTH}; the next round is a recorded re-authorisation, "
            "not a counter reset",
            reason_code="REAUTHORISATION_REQUIRED",
            rounds_since_authorisation=history.rounds_since_authorisation,
            limit=ROUNDS_WITHOUT_REAUTH,
            citation=CAP_CITATION,
            hypothesis_version_id=str(version_id),
        )

    if history.candidates_used + asked > CANDIDATES_PER_VERSION:
        raise CapExceeded(
            f"{history.candidates_used} candidates already exist for this version and {asked} more "
            f"would pass §5.8's cap of {CANDIDATES_PER_VERSION}",
            cap="candidates_per_version",
            limit=CANDIDATES_PER_VERSION,
            requested=history.candidates_used + asked,
            used=history.candidates_used,
            citation=CAP_CITATION,
            hypothesis_version_id=str(version_id),
        )

    resolved = AuthorisationKind(kind)
    refuse_a_machine_signing_as_a_human(resolved, authorised_by)
    reasons = [
        f"round {history.next_ordinal} for {asked} variants, within {VARIANTS_PER_ROUND} per round",
        f"{history.candidates_used + asked} of {CANDIDATES_PER_VERSION} candidates after this round",
    ]
    if reauthorisation:
        reasons.append(
            f"re-authorised by {authorised_by} after "
            f"{history.rounds_since_authorisation} rounds; the run-length resets, the total does not"
        )
    else:
        reasons.append(
            f"{history.rounds_remaining} rounds remain before re-authorisation is required"
        )
    return RoundAuthorisation(
        hypothesis_version_id=str(version_id),
        round_ordinal=history.next_ordinal,
        requested=asked,
        kind=resolved,
        authorised_by=str(authorised_by),
        rationale=str(rationale),
        reauthorisation=bool(reauthorisation),
        dimensions=named,
        reasons=tuple(reasons),
        counts=history,
    )


def authorise_variants(
    variants: VariantSet,
    *,
    counts: SweepCounts | None = None,
    kind: AuthorisationKind | str = AuthorisationKind.JUDGE,
    authorised_by: str = "judge",
    rationale: str = "bounded sweep round within §5.8's caps",
    reauthorisation: bool = False,
) -> RoundAuthorisation:
    """`authorise_round` for a set the enumerator already produced.

    Derives the request *from the variants* rather than taking a number, which closes the one gap
    the two-argument form leaves open: an authorisation for twelve travelling alongside eight
    variants. `RoundAuthorisation.covers` asserts the same equality at the writer, so a mismatch is
    refused twice.
    """
    return authorise_round(
        variants.hypothesis_version_id,
        variants.count,
        counts=counts,
        kind=kind,
        authorised_by=authorised_by,
        rationale=rationale,
        reauthorisation=reauthorisation,
        dimensions=(variants.dimension,),
    )
