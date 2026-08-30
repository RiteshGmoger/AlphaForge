"""§4.1/§5.5 — the Remedy Router: a **lookup**, and deliberately nothing more.

`B8.md` §4.1 records a rejected design here, and the rejection is the most important
sentence in this file: a "Remedy Suggester" agent was considered and refused, because
"**An LLM here could only be wrong**". The platform's remedies are not advice to be
improved on. They are the exact sentences WorldQuant shows a researcher, and anything B8
renders in their place is a misquote wearing the platform's voice.

So this module has three properties that a test can check without reading it:

1. **No model, anywhere in its import graph.** §40 greps for ``model_chain`` and
   ``provider_policy`` here and expects nothing; test 130 walks the transitive imports.
2. **No composition.** Remedy text is copied out of B1's table by reference. Nothing here
   formats, reflows, truncates or appends to it — a remedy containing a newline or a quote
   is stored exactly as it arrived (E-20).
3. **An unmapped failure raises.** Returning a generic "review your alpha" would be B8
   inventing platform guidance, so :func:`route` raises `RemedyUnmapped` (N-21). A
   refusal a human sees beats a sentence a human trusts.

Pure: no clock, no network, no provider, no randomness, no model.
"""

from __future__ import annotations

from ..worldquant.capability_profile import CITATIONS, IS_STATUS_LADDER, PROFILE_VERSION
from .contracts import LadderFailure, LadderStep, LadderVerdict, Remedy, ladder_name
from .errors import RemedyUnmapped
from .not_evaluated import is_not_evaluated

__all__ = [
    "REMEDY_CITATION",
    "REMEDY_TABLE",
    "REMEDY_TABLE_VERSION",
    "route",
    "route_remedy",
    "route_report",
]

#: ``{(index, name): remedy}``. Keyed on both halves so a step index that has drifted
#: away from its name cannot silently pick up the neighbouring row's sentence.
REMEDY_TABLE: dict[tuple[int, str], str] = {
    (int(index), str(name)): str(remedy)
    for index, name, _condition, remedy in IS_STATUS_LADDER
}

#: B1's own citation for the table. Travels on every `Remedy` so the UI can show where
#: the sentence came from — "the platform says" should survive being challenged.
REMEDY_CITATION: str = str(CITATIONS.get("IS_STATUS_LADDER", "UNVERIFIED"))

#: B1's profile version. E-21: when the platform changes a remedy string, that is a new
#: table version, and reports written against the old one keep the string they cited.
REMEDY_TABLE_VERSION: str = str(PROFILE_VERSION)


def route(failure: LadderFailure) -> Remedy:
    """B1's remedy for ``failure``, or `RemedyUnmapped` (§9.2, N-21).

    The lookup is total over B1's table and partial over everything else, which is the
    intended asymmetry: B8 can answer for the nine failures the platform documents and
    must refuse to answer for anything else.
    """
    key = (int(failure.step_index), str(failure.step_name))
    try:
        text = REMEDY_TABLE[key]
    except KeyError as exc:
        raise RemedyUnmapped(
            "no platform remedy for this ladder failure",
            step_index=failure.step_index,
            step_name=failure.step_name,
            table_version=REMEDY_TABLE_VERSION,
        ) from exc
    return Remedy(
        step_index=int(failure.step_index),
        step_name=str(failure.step_name),
        text=text,
        citation=REMEDY_CITATION,
    )


def route_remedy(failure: LadderFailure) -> Remedy:
    """§9.2's spelling of :func:`route`. Same function, both names supported."""
    return route(failure)


def route_report(steps: tuple[LadderStep, ...] | list[LadderStep]) -> tuple[Remedy, ...]:
    """Remedies for the failing steps of a report, in ladder order.

    Only *failures* get remedies. A `NOT_EVALUATED` step has no remedy because there is
    nothing to remedy yet — the fix is to obtain the measurement, and B1's table does not
    speak to that. A `CONDITION_INACTIVE` step has none for the same reason.
    """
    remedies: list[Remedy] = []
    for step in steps:
        if is_not_evaluated(step.verdict) or step.verdict is not LadderVerdict.FAIL:
            continue
        remedies.append(
            route(
                LadderFailure(
                    step_index=step.index,
                    step_name=ladder_name(step.index),
                    grade=step.decided_at,
                    observed=step.observed,
                    required=step.required_100 if step.decided_at == "1.00" else None,
                )
            )
        )
    return tuple(remedies)
