"""Whether the counted advisory opinions came from different models, measured and said out loud.

§5.2 row 3 will not let a council clear on fewer than `MINIMUM_MODEL_OPINIONS`, and that constant's
own docstring says why the floor is two: "the Second Opinion seat exists precisely so that agreement
can be agreement *between providers*". `second_opinion`'s declared purpose in
`core/council/contracts.py` is stronger still — "independent providers, so agreement is not one
model twice". Three separate mechanisms aim at that property: `SEAT_ROLES` gives each advisory seat
its own routing role, `PINNED_SINGLE_MODEL_ROLES` stops the Second Opinion escalating off its model,
and `--seat-model SEAT=MODEL` lets a human pin each seat by hand.

Nothing checked whether any of it worked. `quorum_report` counts *opinions*: three seats that
completed with a position are three opinions whether three models answered or one model answered
three times.

One model is the default. `_register_advisory` calls the same `chain_factory` once per advisory seat
and each chain runs the same bounded escalation over the same configured links, so an environment
holding one usable credential resolves all three seats to one endpoint. The Second Opinion's pin is
no protection there either: `ChainedChatClient.pinned_endpoint` falls back to ``self.endpoints[0]``
when its preferred model is not configured — the first link of the same chain the other two seats
escalate through — directly under a docstring warning that escalating this seat "would make its 'two
independent providers' contract false without anyone noticing". This module is the thing that
notices.

**What it does.** Names the model link that answered each counted advisory seat, and says so when
two or more of them were the same link, or different models at one provider. That is the whole
scope: a fact, on the record, in the surface a human reads.

**What it does not do, and why the not-doing is the design.** It does not raise the floor to "two
*distinct* models". Three reasons, in order of weight:

1. That floor is B8's, specified in §5.2, and a stricter reducer here would be a second answer to a
   question `core/council/quorum.py` already answers — the failure mode the runtime layer exists to
   avoid.
2. It would change what the system *does* rather than what it reports: every candidate in a
   single-credential environment would come back `INCOMPLETE_EVIDENCE`. Whether that is the right
   research policy is a decision for a human with the credential budget in front of them, not a
   consequence of wiring.
3. It would be aimed at the wrong target. Advisory seats hold no veto (I1) and the deterministic
   gate chain decides every candidate, so a duplicated advisory opinion cannot corrupt a verdict. It
   corrupts a *reading* — "two model opinions agreed" over one model answering twice — so the fix
   belongs where the reading happens.

Nor does it write a lessons row. `core/lessons/`' seven categories are all mistakes a model made,
and one model sitting in two seats is not the model's mistake; it is this environment's composition.
See [[core.runtime.lessons]] for the rows that do get written.

No credential passes through here. The only value this module handles is `SeatOutcome.model_link`,
which `council_plan._model_link` builds as ``provider:model`` with `base_url` deliberately left out
— the same string `SeatReport.model` already renders and the lessons ledger already stores, so I7's
surface is not widened by naming it once more.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from ..council.contracts import ADVERSARIAL_SEATS
from ..council.quorum import MINIMUM_MODEL_OPINIONS, took_a_side

__all__ = [
    "MINIMUM_MODEL_OPINIONS",
    "UNNAMED_LINK",
    "OpinionSources",
    "advisory_sources",
    "independence_note",
]

#: The link recorded for a counted advisory seat that named no model. Empty string rather than
#: ``None`` so `links` is a tuple of one type and a reader of an event line sees a blank instead of
#: the word "null" where a provider belongs.
#:
#: On the real path this does not occur: `_register_advisory` registers only model-backed workers for
#: the three advisory seats and disables the seat outright when no chain is available, and a disabled
#: seat is `SKIPPED_DISABLED`, which `took_a_side` excludes. It is carried anyway because the
#: alternative is an assumption — and if a later deterministic advisory worker ever does count toward
#: the floor, "a counted opinion with no model behind it" is the first thing a reader must be told.
UNNAMED_LINK = ""


@dataclass(frozen=True, slots=True)
class OpinionSources:
    """Which model answered each counted advisory seat, as two parallel tuples.

    Parallel tuples rather than a mapping because the order is the council's order — `SEAT_ORDINALS`
    — and a reader comparing this against the seat rows in a report is reading down the same list.
    :meth:`pairs` is the mapping, for the one caller that wants a JSON object.
    """

    seats: tuple[str, ...] = ()
    links: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        # Every derived property indexes one tuple by the other's position. A mismatch would not
        # raise, it would silently attribute one seat's model to another seat — which is the exact
        # class of error this module exists to catch, so it fails here instead.
        if len(self.seats) != len(self.links):
            raise ValueError(
                f"{len(self.seats)} counted seat(s) against {len(self.links)} link(s):"
                " a source list that does not line up cannot say which model answered which seat"
            )

    @property
    def counted(self) -> int:
        """How many opinions §5.2 row 3 counted — the same number as `QuorumReport.opinions_counted`."""
        return len(self.seats)

    @property
    def model_backed(self) -> tuple[str, ...]:
        """The counted seats a model actually answered for."""
        return tuple(
            seat for seat, link in zip(self.seats, self.links) if link != UNNAMED_LINK
        )

    @property
    def distinct_models(self) -> int:
        return len({link for link in self.links if link != UNNAMED_LINK})

    @property
    def distinct_providers(self) -> int:
        """Distinct values before the first colon of ``provider:model``.

        Split rather than looked up, exactly as `AdvisoryFault.as_row` splits it: the chain that
        answered is gone by the time a council is being folded, and `model_link` is the one
        credential-free identity B8 publishes for the link.
        """
        return len({_provider(link) for link in self.links if link != UNNAMED_LINK})

    @property
    def shared_links(self) -> tuple[str, ...]:
        """Links that answered for more than one counted seat, sorted for a stable line."""
        return tuple(
            sorted(
                {
                    link
                    for link in self.links
                    if link != UNNAMED_LINK and self.links.count(link) > 1
                }
            )
        )

    @property
    def pairs(self) -> dict[str, str]:
        return dict(zip(self.seats, self.links))

    def seats_for(self, link: str) -> tuple[str, ...]:
        return tuple(seat for seat, found in zip(self.seats, self.links) if found == link)

    def to_dict(self) -> dict[str, Any]:
        return {
            "counted": self.counted,
            "sources": self.pairs,
            "distinct_models": self.distinct_models,
            "distinct_providers": self.distinct_providers,
            "shared_links": list(self.shared_links),
        }


def _provider(link: str) -> str:
    return link.split(":", 1)[0] if ":" in link else link


def advisory_sources(outcomes: Iterable[Any]) -> OpinionSources:
    """The model behind each seat `quorum_report` counted toward the opinion floor.

    The predicate is `quorum_report`'s, rebuilt from the two public names that function reads:
    `took_a_side`, and `ADVERSARIAL_SEATS` — which is the same tuple its private `_is_adversarial`
    tests against. Rebuilding rather than importing the private helper keeps `core/council/` unedited;
    what stops the two definitions drifting apart is a test, not a comment, and it asserts
    ``sources.counted == quorum_report(council).opinions_counted`` over a real council. If B8 ever
    changes which seats count, that test fails rather than this module quietly measuring a different
    set from the one the floor was applied to.
    """
    seats: list[str] = []
    links: list[str] = []
    for outcome in outcomes:
        if bool(getattr(outcome, "binding", False)):
            continue
        name = str(getattr(outcome, "seat_name", "") or "")
        if name in ADVERSARIAL_SEATS:
            continue
        if not took_a_side(outcome):
            continue
        seats.append(name)
        links.append(str(getattr(outcome, "model_link", "") or "").strip() or UNNAMED_LINK)
    return OpinionSources(seats=tuple(seats), links=tuple(links))


def independence_note(sources: OpinionSources) -> str | None:
    """The sentence a reader needs about these sources, or ``None`` when there is nothing to say.

    Four branches, strongest first, and they are exhaustive over the shapes that matter: one link for
    everything, one provider for everything, one link shared by some, and a genuinely mixed set.
    Below the floor it returns ``None`` — a single opinion is already `INCOMPLETE_EVIDENCE` and
    saying "your one opinion was not independent" adds nothing to a council that has not cleared.
    """
    if len(sources.model_backed) < MINIMUM_MODEL_OPINIONS:
        return None
    counted = sources.counted
    if sources.distinct_models == 1:
        link = next(item for item in sources.links if item != UNNAMED_LINK)
        return (
            f"{counted} advisory opinions were counted and one model link answered every one of"
            f" them ({link}): {', '.join(sources.seats)}. §5.2's floor of"
            f" {MINIMUM_MODEL_OPINIONS} model opinions was met by asking one model {counted} times,"
            " so their agreement is one voice and not corroboration. No verdict is affected — the"
            " four binding seats hold no model and the deterministic gate chain decides — but the"
            " seat rows must not be read as separate providers agreeing. Give the seats different"
            " models with --seat-model SEAT=MODEL, or configure a second provider's credential"
        )
    if sources.distinct_providers == 1:
        provider = _provider(next(item for item in sources.links if item != UNNAMED_LINK))
        return (
            f"the {counted} counted advisory opinions came from {sources.distinct_models} models at"
            f" one provider ({provider}): {_described(sources)}. Two models from one lab share"
            " training lineage, so this is not the independent providers §5.2's floor assumes and"
            " `second_opinion` was specified for — its seat purpose is \"independent providers, so"
            ' agreement is not one model twice"'
        )
    if sources.shared_links:
        shared = "; ".join(
            f"{', '.join(sources.seats_for(link))} = {link}" for link in sources.shared_links
        )
        return (
            f"{counted} advisory opinions were counted from {sources.distinct_models} distinct"
            f" models, and one link answered more than one seat ({shared}), so agreement between"
            " those seats is one voice rather than two"
        )
    return None


def _described(sources: OpinionSources) -> str:
    return ", ".join(f"{seat}={link}" for seat, link in zip(sources.seats, sources.links))
