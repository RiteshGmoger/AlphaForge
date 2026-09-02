"""Binding each verdict to the packet the seat actually saw, and detecting when they differ.

`B8.md` §14 test 3 — "every verdict cites the packet hash" — is a requirement with no owner
anywhere else in this package. `SeatOutcome` *carries* a `packet_hash`, and `verify_packet_hash`
checks the packet handed to the council against the hash the caller claimed. Neither of those
produces the citation, and neither answers the question this module exists for: **did all nine
seats read the same evidence?**

That question is not rhetorical. `run_seat` receives the packet by reference from
`_dispatch_and_collect`, so today the answer is structurally yes. But the two changes most likely
to be made to this package — a per-seat retry that re-fetches the packet, and a seat adapter that
re-reads B7's artefact from the store rather than using the object it was handed — both break it
silently. Nine outcomes with two distinct `packet_hash` values is a council that looks complete,
assembles cleanly, produces a quorum, and is a comparison of opinions about different evidence.
§6.2's `result_hash` covers one `packet_hash`, so the row would not even record the disagreement.

Two things live here, and they are separate on purpose:

- **The citation** (`citation_for`, `citations_for`). A verdict paired with the hash of the
  evidence behind it, plus a `citation_hash` over the pair. The hash is what makes the citation
  checkable later: "the Skeptic objected" is not a claim anyone can verify, and "the Skeptic
  objected on `sha256:1f2e…`" is.
- **The agreement check** (`assert_one_packet`, `packets_seen`). §31's E-4 wants a
  `PacketHashMismatch`-class refusal when a seat answers about different evidence, and an
  `ABORTED` run rather than a quorum. `PacketDisagreement` derives from `PacketHashMismatch` so a
  caller already handling E-4's family catches this without a second `except`.

Pure. No clock, no store, no provider — a citation is a fact about two strings, and this module
reads nothing else. It deliberately does **not** re-hash the packet: §5.1 rule 1's "compare, never
recompute" applies here for the same reason it applies in `orchestrator.py`, and a citation
validated by recomputation would validate the wrong packet just as happily as the right one.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Sequence

from ..b8_hash import digest
from .contracts import CouncilResult, SeatOutcome, SeatStatus, SeatVerdict
from .errors import PacketDisagreement, PacketHashMismatch

__all__ = [
    "SeatCitation",
    "binding_citations",
    "citation_bundle_hash",
    "citation_for",
    "citations_for",
    "assert_one_packet",
    "cited_packet_hash",
    "is_fully_cited",
    "packets_seen",
    "uncited",
]


@dataclass(frozen=True)
class SeatCitation:
    """One seat's verdict, bound to the evidence hash behind it.

    ``verdict`` is `None` for a seat that did not complete, and the citation still exists. That is
    the point: "the Second Opinion could not answer about `sha256:1f2e…`" is a record, and dropping
    the uncompleted seats from the citation set would leave a bundle that looks like a full council
    whenever a provider was down.

    ``citation_hash`` covers the seat, its status, its verdict and the packet hash together. Not the
    packet hash alone — that would be identical across all nine seats and therefore useless as an
    identifier for *this* seat's claim — and not the verdict alone, which is the thing being bound.
    """

    seat_name: str
    packet_hash: str
    status: SeatStatus
    verdict: SeatVerdict | None
    binding: bool
    citation_hash: str

    @property
    def cited(self) -> bool:
        """Whether this citation actually names evidence.

        A `SeatOutcome` will happily hold an empty `packet_hash` — the dataclass refuses a completed
        seat with no verdict but says nothing about the hash — so "cited" has to be a computed
        property rather than an assumption. An empty string here is a verdict about nothing.
        """
        return bool(str(self.packet_hash or "").strip())

    def as_row(self) -> dict[str, str | bool | None]:
        """A flat mapping for a UI row or an audit line. Enum members become their values here."""
        return {
            "seat_name": self.seat_name,
            "packet_hash": self.packet_hash,
            "status": self.status.value,
            "verdict": None if self.verdict is None else self.verdict.value,
            "binding": bool(self.binding),
            "citation_hash": self.citation_hash,
        }


def _citation_hash(
    *, seat_name: str, packet_hash: str, status: SeatStatus, verdict: SeatVerdict | None
) -> str:
    """The digest behind one citation, over the four fields that identify the claim."""
    return digest(
        {
            "seat_name": seat_name,
            "packet_hash": packet_hash,
            "status": status.value,
            "verdict": None if verdict is None else verdict.value,
        }
    )


def citation_for(outcome: SeatOutcome, *, packet_hash: str | None = None) -> SeatCitation:
    """Bind one outcome's verdict to the packet hash it recorded.

    ``packet_hash``, when given, is the run's hash and is *compared* against the outcome's. A
    mismatch raises rather than being resolved in favour of either — resolving it would mean this
    function picks which of two disagreeing records is true, and the honest answer is that a seat
    which cites evidence the council was not run on is a defect to be surfaced, not reconciled.
    """
    seat_hash = str(outcome.packet_hash or "")
    if packet_hash is not None and seat_hash != str(packet_hash or ""):
        raise PacketHashMismatch(
            "this seat cites evidence the council was not run on",
            reason_code="SEAT_CITES_ANOTHER_PACKET",
            seat=outcome.seat_name,
            claimed=str(packet_hash or "") or "(empty)",
            packet=seat_hash or "(empty)",
        )
    return SeatCitation(
        seat_name=outcome.seat_name,
        packet_hash=seat_hash,
        status=outcome.status,
        verdict=outcome.verdict,
        binding=bool(outcome.binding),
        citation_hash=_citation_hash(
            seat_name=outcome.seat_name,
            packet_hash=seat_hash,
            status=outcome.status,
            verdict=outcome.verdict,
        ),
    )


def citations_for(
    result: CouncilResult | Sequence[SeatOutcome], *, verify: bool = True
) -> tuple[SeatCitation, ...]:
    """Every seat's citation, in the council's canonical order.

    Accepts a whole `CouncilResult` or a bare sequence of outcomes. The result form is the one
    callers want; the sequence form is what makes this testable without constructing nine seats,
    and a helper that can only be exercised through a full council is a helper nobody exercises.

    ``verify=True`` compares each seat against the result's own `packet_hash`. It is the default
    because the silent-disagreement case is the one this module exists to catch, and a default of
    `False` would mean the check happens only where somebody remembered to ask for it.
    """
    if isinstance(result, CouncilResult):
        outcomes: Sequence[SeatOutcome] = result.outcomes
        expected: str | None = result.packet_hash if verify else None
    else:
        outcomes = tuple(result)
        expected = None
    return tuple(citation_for(outcome, packet_hash=expected) for outcome in outcomes)


def binding_citations(result: CouncilResult) -> tuple[SeatCitation, ...]:
    """Only the four binding seats' citations.

    Separated because the binding seats are the ones whose citation has consequences. A model
    seat's verdict is advice and its citation is provenance; a binding seat's verdict feeds the
    judge, and "which evidence was the Defender reading" is the question asked when a judgement is
    reviewed six months later.
    """
    return tuple(found for found in citations_for(result) if found.binding)


def packets_seen(
    result: CouncilResult | Sequence[SeatOutcome],
) -> Mapping[str, tuple[str, ...]]:
    """Each distinct packet hash mapped to the seats that cited it.

    A mapping rather than a `bool`, because "the seats disagreed" is not an actionable report and
    "eight seats read `sha256:1f2e…` and the Explainer read `sha256:99c0…`" is. More than one key
    means the council compared opinions about different evidence.
    """
    outcomes = result.outcomes if isinstance(result, CouncilResult) else tuple(result)
    seen: dict[str, list[str]] = {}
    for outcome in outcomes:
        seen.setdefault(str(outcome.packet_hash or ""), []).append(outcome.seat_name)
    return {key: tuple(value) for key, value in seen.items()}


def _disagreement_details(seen: Mapping[str, tuple[str, ...]]) -> dict[str, str]:
    """The split, rendered so I7's scrubber cannot take the diagnosis with it.

    The obvious spelling — `seats="<hash>=critic,defender; <other>=explainer"` — loses the seat
    names. `scrub`'s `_LONG_OPAQUE` rule matches a forty-character run over a class that includes
    `=`, so a bare sixty-four-hex digest swallows the `=critic` that follows it and the detail
    arrives as `[REDACTED],defender`. Correct behaviour from the scrubber: a digest and a bearer
    token are the same shape, and `b8_errors` exempts only a whole `sha256:`-prefixed hash.

    So the hashes go in one field each, where they are either exempt or wholly redacted, and the
    grouping refers to them by index. `packet_2=explainer` survives scrubbing intact, and "the
    Explainer read a different packet" is the sentence this refusal exists to make available.
    """
    ordered = sorted(seen.items())
    details = {f"packet_{index}": key or "(empty)" for index, (key, _) in enumerate(ordered, 1)}
    details["packets"] = str(len(ordered))
    details["seats"] = "; ".join(
        f"packet_{index}={','.join(sorted(names))}"
        for index, (_, names) in enumerate(ordered, 1)
    )
    return details


def cited_packet_hash(result: CouncilResult | Sequence[SeatOutcome]) -> str:
    """The one packet hash every seat cited, or a refusal.

    There is no "the majority read this one" branch. Eight seats agreeing on evidence is not a
    reason to file the ninth's verdict against it, and a function that returned the modal hash
    would make the disagreement disappear into a value that looks correct.
    """
    seen = packets_seen(result)
    if len(seen) != 1:
        raise PacketDisagreement(
            "the seats of this council did not all read the same evidence",
            reason_code="SEATS_SAW_DIFFERENT_PACKETS",
            **_disagreement_details(seen),
        )
    return next(iter(seen))


def assert_one_packet(
    result: CouncilResult | Sequence[SeatOutcome], *, packet_hash: str | None = None
) -> str:
    """§31 E-4: refuse a council whose seats read different evidence, and say which read what.

    Returns the agreed hash so a caller can use this as the expression that produces the value it
    was going to read anyway — a check whose result is discarded is a check somebody deletes as
    dead code.

    ``packet_hash`` additionally pins the agreed hash to the run's. A council where all nine seats
    agree on evidence that is not the packet the caller froze is a narrower failure than E-4 and a
    worse one: it is internally consistent, so nothing else in the package would notice.
    """
    agreed = cited_packet_hash(result)
    if packet_hash is not None and agreed != str(packet_hash or ""):
        raise PacketHashMismatch(
            "every seat agreed, on a packet that is not the one this council was run on",
            reason_code="COUNCIL_CITES_ANOTHER_PACKET",
            claimed=str(packet_hash or "") or "(empty)",
            packet=agreed or "(empty)",
        )
    if not agreed:
        raise PacketHashMismatch(
            "the seats of this council cited no evidence at all",
            reason_code="COUNCIL_UNCITED",
            claimed=str(packet_hash or "") or "(none given)",
        )
    return agreed


def uncited(result: CouncilResult | Sequence[SeatOutcome]) -> tuple[str, ...]:
    """The seats whose verdict names no evidence.

    `B8.md` test 3 as a computable set. An empty tuple is the passing state, which is why this
    returns the offenders rather than a boolean: a failing assertion then names the seats instead
    of reporting `False`.
    """
    return tuple(found.seat_name for found in citations_for(result, verify=False) if not found.cited)


def is_fully_cited(result: CouncilResult | Sequence[SeatOutcome]) -> bool:
    """Whether every one of the nine verdicts cites evidence.

    Includes the seats that failed. A `FAILED` seat still has a packet hash — it was asked about
    specific evidence and could not answer — and treating the failures as exempt would make a
    council of nine failures trivially "fully cited".
    """
    return not uncited(result)


def citation_bundle_hash(result: CouncilResult | Sequence[SeatOutcome]) -> str:
    """One digest over all nine citations, in canonical order.

    Distinct from `result_hash`, which covers reasons, findings and model links as well. This
    covers exactly the claim "these nine seats said these things about this evidence", so two
    councils whose seats reached identical verdicts on identical evidence share a bundle hash even
    when their prose differs — which is the comparison a reviewer asking "did re-running change
    any verdict" actually wants.
    """
    return digest(
        {
            "citations": [
                {
                    "seat_name": found.seat_name,
                    "packet_hash": found.packet_hash,
                    "status": found.status.value,
                    "verdict": None if found.verdict is None else found.verdict.value,
                    "binding": bool(found.binding),
                }
                for found in citations_for(result, verify=False)
            ]
        }
    )
