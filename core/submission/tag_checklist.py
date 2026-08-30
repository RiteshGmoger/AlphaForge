"""§9.6's `build_tag_checklist`: the text of a human procedure, and no network at all.

Power Pool is not a flag this system can set. §11.3 is explicit that `APPROVE_FINAL_SUBMISSION`
is **inert permanently** — the tag goes on in the platform's own UI, the rationale is typed
there, and the only thing B8 can honestly produce is the list of things a person has to do and
a place to record that they did them. So this module returns strings.

What that buys, and what it costs:

- **Every requirement number is quoted from B1, not typed here.** `REQUIRED_TAG` and
  `RATIONALE_MIN_CHARS` come off `POWER_POOL["requires_tag"]` and
  `POWER_POOL["requires_rationale_chars"]` through `contracts`. A checklist that said "at least
  100 characters" as a literal would keep saying it after the platform moved to 200, and the
  human would be following a procedure this system had quietly invented.
- **The classification is on the checklist and is a thing to confirm, not a thing to trust.**
  `classify_alpha` derives labels from caps; only a person can look at the platform's own
  classification of the same alpha and say the two agree. When the classification is `AMBIGUOUS`
  the item says so and names both labels, because E-34's whole point is that the ambiguity
  reaches the human rather than being resolved on the way.
- **The rationale is checked for length, never for content.** ≥100 characters is B1's
  requirement and is mechanically checkable. Whether the rationale is *good* is not, and a
  module that scored it would be substituting a heuristic for the judgement §11.3 assigns to a
  person. `rationale_ok` returns the count and the shortfall; nothing here rewrites a rationale.
- **Completion names a person or is refused.** `complete_checklist` raises
  `ChecklistIncomplete` when an item is unticked *or* when `completed_by` is blank — §18 pairs
  "mark the tag checklist complete" with "the human who performed it", and `sb_tag_checklist`
  carries the same two `CHECK`s. The duplication is deliberate: the application check is the one
  a refactor removes.

Non-Power-Pool candidates still get a checklist, and it is shorter rather than empty: confirm
the classification, name the alpha, confirm no Power Pool tag is wanted. An empty checklist and
a completed checklist are indistinguishable once stored, and `Checklist.complete` is `False` for
an item-less checklist for exactly that reason.

Pure: no clock, no store, no provider, no randomness, no file I/O. `issued_at`, `completed_at`
and `completed_by` all arrive as arguments.
"""

from __future__ import annotations

from .contracts import (
    RATIONALE_MIN_CHARS,
    REQUIRED_TAG,
    Checklist,
    ChecklistItem,
    Classification,
    ClassLabel,
)
from .errors import ChecklistIncomplete

__all__ = [
    "CHECKLIST_CITATION",
    "ITEM_KEYS",
    "build_tag_checklist",
    "check_item",
    "complete_checklist",
    "rationale_ok",
]

#: Where the procedure comes from. §11.3 is the inert-approval rule, §18 the authorisation row.
CHECKLIST_CITATION = "B8.md:§11.3 (APPROVE_FINAL_SUBMISSION is inert permanently); §18"

#: The keys, in the order a person works through them. Stable strings because they are stored in
#: `sb_tag_checklist` and a renamed key would orphan a half-finished checklist.
ITEM_KEYS: tuple[str, ...] = (
    "confirm_classification",
    "name_alpha",
    "apply_tag",
    "paste_rationale",
    "confirm_no_power_pool",
)


def rationale_ok(rationale: str | None) -> tuple[bool, int, str]:
    """B1's character minimum, checked and explained. Returns `(ok, length, detail)`.

    Length only. Whether a rationale is *convincing* is the reviewer's call and §11.3 assigns it
    to a person; a scorer here would be this system grading a human's argument.
    """
    text = "" if rationale is None else str(rationale).strip()
    length = len(text)
    if length >= RATIONALE_MIN_CHARS:
        return True, length, (
            f"{length} characters, at or above B1's {RATIONALE_MIN_CHARS}-character minimum"
        )
    return False, length, (
        f"{length} characters is short of B1's {RATIONALE_MIN_CHARS}; "
        f"{RATIONALE_MIN_CHARS - length} more are needed"
    )


def _classification_instruction(classification: Classification) -> tuple[str, str]:
    """What the confirm-classification item says, given what the classifier found."""
    if classification.verdict is ClassLabel.AMBIGUOUS:
        return (
            "Confirm the platform's classification of this alpha. This system found more than "
            "one classification holding at once ("
            + ", ".join(classification.label_names)
            + ") and does not pick between them (E-34); read the platform's own label and "
            "record which one it shows.",
            "that the label this system derived from B1's caps matches the platform's",
        )
    if classification.verdict is ClassLabel.UNKNOWN:
        return (
            "Confirm the platform's classification of this alpha. This system could not derive "
            "one — there was not enough evidence to count against Power Pool's caps — so the "
            "platform's label is the only one available.",
            "that a classification exists at all before anything is submitted",
        )
    return (
        f"Confirm the platform shows this alpha as {classification.verdict.value}. This system "
        "derived that from B1's caps, not from the platform.",
        "that the label this system derived from B1's caps matches the platform's",
    )


def build_tag_checklist(
    candidate_id: str,
    classification: Classification | None = None,
    *,
    alpha_name: str | None = None,
    rationale: str | None = None,
    issued_at: str | None = None,
) -> Checklist:
    """§9.6's `build_tag_checklist`: the procedure for this candidate, as text.

    ``classification`` is optional and its absence is honest rather than convenient: with no
    classification the checklist still asks for the platform's label, and the checklist's own
    `classification` field stays `UNKNOWN` so a reader can tell "not classified" from
    "classified Regular".

    ``alpha_name`` and ``rationale`` are the two pieces of text a human may already have typed.
    Supplying them does **not** tick their items — it fills in `detail` so the person can see
    what this system read, and in the rationale's case whether it clears B1's minimum. Ticking
    is `check_item`'s, and it takes a name.
    """
    found = classification or Classification(verdict=ClassLabel.UNKNOWN, labels=())
    power_pool = ClassLabel.POWER_POOL in found.labels
    instruction, verifies = _classification_instruction(found)

    items: list[ChecklistItem] = [
        ChecklistItem(
            key="confirm_classification",
            instruction=instruction,
            verifies=verifies,
            detail="; ".join(found.reasons[:2]) if found.reasons else "",
        ),
        ChecklistItem(
            key="name_alpha",
            instruction=(
                "Give the alpha a name in the platform that identifies the hypothesis, not the "
                "run. The name is what a reviewer sees first and this system does not author it."
            ),
            verifies="that a person authored the hypothesis this alpha states (I4)",
            detail=f"supplied name: {str(alpha_name).strip()}" if str(alpha_name or "").strip()
            else "no name was supplied to this checklist",
        ),
    ]

    if power_pool:
        _ok, _length, rationale_detail = rationale_ok(rationale)
        items.append(
            ChecklistItem(
                key="apply_tag",
                instruction=(
                    f"Apply the {REQUIRED_TAG} tag in the platform's submission UI. Nothing in "
                    "this system can set it — §11.3 keeps APPROVE_FINAL_SUBMISSION inert "
                    "permanently, and the tag is what selects Power Pool."
                ),
                verifies=f"that {REQUIRED_TAG} is set, which B1 records as required",
                detail=(
                    "the classifier found this alpha within Power Pool's caps: "
                    + "; ".join(found.reasons[:1])
                ),
            )
        )
        items.append(
            ChecklistItem(
                key="paste_rationale",
                instruction=(
                    f"Paste a rationale of at least {RATIONALE_MIN_CHARS} characters into the "
                    "platform, in your own words. It is read by a person and this system does "
                    "not draft it."
                ),
                verifies=(
                    f"B1's requires_rationale_chars of {RATIONALE_MIN_CHARS}, which is a length "
                    "and not a quality bar"
                ),
                detail=rationale_detail if rationale is not None else (
                    f"no rationale was supplied to this checklist; {RATIONALE_MIN_CHARS} "
                    "characters are required"
                ),
            )
        )
    else:
        items.append(
            ChecklistItem(
                key="confirm_no_power_pool",
                instruction=(
                    f"Confirm the {REQUIRED_TAG} tag is *not* applied. This alpha is outside "
                    "Power Pool's caps or uses more than one dataset, so tagging it would spend "
                    "a bucket it cannot claim."
                ),
                verifies="that a Regular alpha is not filed against a Power Pool quota (U-10)",
                detail="; ".join(found.reasons[:2]) if found.reasons else "",
            )
        )

    reasons = [
        "produced without touching a network: §11.3 keeps the approval action inert permanently "
        "and what this system can honestly produce is text",
    ]
    if power_pool:
        reasons.append(
            f"Power Pool selected by the caps, so both of B1's requirements are on the list: "
            f"the {REQUIRED_TAG} tag and a {RATIONALE_MIN_CHARS}-character rationale"
        )
    if found.verdict is ClassLabel.AMBIGUOUS:
        reasons.append(
            "the classification is AMBIGUOUS and both labels are on the confirm item; this "
            "system does not pick (F-22)"
        )
    return Checklist(
        candidate_id=str(candidate_id),
        items=tuple(items),
        classification=found.verdict,
        issued_at=None if issued_at is None else str(issued_at),
        reasons=tuple(reasons),
    )


def check_item(
    checklist: Checklist,
    key: str,
    *,
    checked_by: str,
    checked_at: str,
    detail: str | None = None,
) -> Checklist:
    """Tick one item, naming who ticked it and when. Returns a new `Checklist`.

    ``checked_by`` is required and is refused when blank, for the same reason completion is:
    a tick with no name records that something was verified without recording that anyone
    verified it. Two people can split a procedure, which is why the name is per item.

    An unknown ``key`` raises `ChecklistIncomplete` rather than being ignored. A caller that
    ticks `apply_tag` on a Regular alpha's checklist has misunderstood which procedure it is
    holding, and silently returning the checklist unchanged would let it report success.
    """
    who = str(checked_by or "").strip()
    if not who:
        raise ChecklistIncomplete(
            "a checklist item records that a person verified something, so ticking it requires "
            f"a name; {key} was ticked by nobody",
            reason_code="CHECKLIST_INCOMPLETE",
            candidate_id=str(checklist.candidate_id),
            item=str(key),
        )
    if key not in {item.key for item in checklist.items}:
        raise ChecklistIncomplete(
            f"{key} is not an item on this checklist; its items are "
            + ", ".join(item.key for item in checklist.items),
            reason_code="CHECKLIST_INCOMPLETE",
            candidate_id=str(checklist.candidate_id),
            item=str(key),
        )
    items = tuple(
        ChecklistItem(
            key=item.key,
            instruction=item.instruction,
            verifies=item.verifies,
            checked=True,
            checked_by=who,
            checked_at=str(checked_at),
            detail=item.detail if detail is None else str(detail),
        )
        if item.key == key
        else item
        for item in checklist.items
    )
    return Checklist(
        candidate_id=checklist.candidate_id,
        items=items,
        classification=checklist.classification,
        issued_at=checklist.issued_at,
        completed_by=checklist.completed_by,
        completed_at=checklist.completed_at,
        reasons=checklist.reasons,
    )


def complete_checklist(
    checklist: Checklist, *, completed_by: str, completed_at: str
) -> Checklist:
    """Mark the whole procedure complete, or refuse. §18's row, enforced twice.

    Refused when any item is unticked, and refused when ``completed_by`` is blank. Both are also
    `CHECK` constraints on `sb_tag_checklist`; this is the half a refactor can delete, which is
    why the other half exists.
    """
    who = str(completed_by or "").strip()
    if not who:
        raise ChecklistIncomplete(
            "§18 pairs marking the tag checklist complete with the human who performed it; "
            "this completion names nobody",
            reason_code="CHECKLIST_INCOMPLETE",
            candidate_id=str(checklist.candidate_id),
            checklist_id=str(checklist.checklist_id),
        )
    if not checklist.items:
        raise ChecklistIncomplete(
            "a checklist with no items is not a completed procedure; it is an absent one",
            reason_code="CHECKLIST_INCOMPLETE",
            candidate_id=str(checklist.candidate_id),
            checklist_id=str(checklist.checklist_id),
        )
    if checklist.unchecked:
        raise ChecklistIncomplete(
            "a checklist with unchecked items is not complete however it is labelled; "
            + ", ".join(checklist.unchecked)
            + (" is" if checklist.unchecked_count == 1 else " are")
            + " still unchecked",
            reason_code="CHECKLIST_INCOMPLETE",
            candidate_id=str(checklist.candidate_id),
            checklist_id=str(checklist.checklist_id),
            unchecked=",".join(checklist.unchecked),
        )
    return Checklist(
        candidate_id=checklist.candidate_id,
        items=checklist.items,
        classification=checklist.classification,
        issued_at=checklist.issued_at,
        completed_by=who,
        completed_at=str(completed_at),
        reasons=checklist.reasons + (
            f"completed by {who} at {completed_at}; every item was ticked and each carries the "
            "name of whoever ticked it (§18)",
        ),
    )
