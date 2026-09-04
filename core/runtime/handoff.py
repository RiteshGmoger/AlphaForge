"""The submission board's caller: the gap analysis and the procedure, computed where the ladder is.

`core/submission/` is finished and, until this module, unreachable from production. `build_board`
(§9.6's `BoardView`) and `build_tag_checklist` (§9.6's procedure) were imported by
`tests/test_b8_submission.py` and `tests/test_b8_integration.py` and by nothing else, so a run that
reached a qualified candidate told the operator *that* `APPROVE_FINAL_SUBMISSION` was theirs and
never *what it consists of* — while the answer sat one pure function call away.

**Why the controller and not the CLI.** `CandidateReport` carries `ladder_clears_at`,
`ladder_first_failure` and `weight_band`, but not the `LadderReport` those were read off, and
`build_board` refuses to exist without the report — deliberately, because an absent nine-step ladder
would read as nine passes. So the board has to be built where the report is still in hand, which is
`Controller._report_for`, and what crosses into `RunResult` is text.

**Text, and not a `BoardView`.** `RunResult.to_dict` feeds ``--json``, and a `BoardView` holds a
`LadderReport`, a `Classification` and three optional B8 dataclasses. Carrying it would put B8's
submission contracts into the runtime's serialisation surface for the sake of lines a human reads.
Two string tuples say the same thing to that reader and keep `result.py` free of the dependency.

**What this does not do.** It does not open a checklist in `sb_tag_checklist` — `open_tag_checklist`
writes a durable row and `check_item` needs the name of the person who performed the step, and
neither is a controller's to supply. It does not pass an `approval` or a `binding`, because this run
holds neither and `build_board`'s own rule is that an unrevalidated approval is not shown as binding.
It ticks nothing. The board reports; §18 keeps the deciding in the platform's own UI, and there is no
``submit()`` in B8 for this module to reach even if it wanted one.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

__all__ = ["Handoff", "submission_handoff"]

#: How many of a checklist item's `instruction` characters reach a report line. The instructions are
#: whole sentences written for a person about to act on the platform; truncating them would leave a
#: half-sentence in the one place the operator is told what to do. Generous, then, and a ceiling only
#: so that one item cannot fill a terminal.
INSTRUCTION_CHARS = 400


@dataclass(frozen=True, slots=True)
class Handoff:
    """One candidate's gap analysis and procedure, as the lines a person reads.

    Separate from `CandidateReport` so the decision "what does the operator still have to do" is
    testable without a controller, and so a caller that has a ladder but no run can ask for it.
    """

    candidate_id: str
    classification: str
    weight_band: str
    clears_at: str | None
    gaps: tuple[str, ...] = ()
    steps: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "candidate_id": self.candidate_id,
            "classification": self.classification,
            "weight_band": self.weight_band,
            "clears_at": self.clears_at,
            "gaps": list(self.gaps),
            "steps": list(self.steps),
            "notes": list(self.notes),
        }


def _label(value: Any) -> str:
    """An enum's ``value`` where there is one, else ``str``. B8's labels are `str` enums, and
    ``str(ClassLabel.REGULAR)`` renders as ``ClassLabel.REGULAR`` on some interpreters."""
    return str(getattr(value, "value", value))


def submission_handoff(
    candidate_id: str,
    ladder: Any,
    *,
    config: Mapping[str, Any] | Any = None,
    fields: Sequence[Any] = (),
    tags: Sequence[str] = (),
    available_record_sets: Sequence[str] = (),
    alpha_name: str | None = None,
    rationale: str | None = None,
) -> Handoff | None:
    """The board and the checklist for one candidate, or ``None`` when there is no ladder to read.

    ``None`` rather than a raise, and rather than an empty `Handoff`: a candidate whose gate chain
    stopped before the platform ladder ran has no board, and both of the alternatives would state
    something false — a raise would fail a completed run over a report it could not produce, and an
    empty board would show nine unmeasured steps as nine unproblematic ones.

    Every exception from `core.submission` is swallowed for the same reason and no other: this is a
    reporting step after the research is over, and the one thing it must never do is turn a finished
    run into a lost one. What it must also never do is *hide* that it failed, so the failure is
    carried as a note on the object rather than dropped.
    """
    if ladder is None:
        return None
    try:
        from ..submission.board import build_board
        from ..submission.tag_checklist import build_tag_checklist
    except Exception as failure:  # noqa: BLE001 - reported as a note, never as a lost run
        return Handoff(
            candidate_id=str(candidate_id),
            classification="UNKNOWN",
            weight_band="NOT_EVALUATED",
            clears_at=None,
            notes=(f"the submission board could not be imported: {failure}",),
        )
    try:
        board = build_board(
            candidate_id,
            ladder,
            config=config,
            fields=fields,
            tags=tags,
            available_record_sets=available_record_sets,
        )
        checklist = build_tag_checklist(
            candidate_id,
            board.classification,
            alpha_name=alpha_name,
            rationale=rationale,
        )
    except Exception as failure:  # noqa: BLE001 - same bystander rule
        return Handoff(
            candidate_id=str(candidate_id),
            classification="UNKNOWN",
            weight_band=_label(getattr(ladder, "weight_band", "NOT_EVALUATED")),
            clears_at=getattr(ladder, "clears_at", None),
            notes=(f"the submission board refused to build: {failure}",),
        )

    gaps = list(board.gaps)
    for item in board.missing:
        gaps.append(f"missing: {item.what}" + (f" — {item.why}" if item.why else ""))
    steps = [
        f"{item.key}: {item.instruction.strip()[:INSTRUCTION_CHARS]}"
        + (f"  [{item.detail.strip()}]" if item.detail.strip() else "")
        for item in checklist.items
    ]
    return Handoff(
        candidate_id=str(candidate_id),
        classification=_label(board.classification.verdict),
        weight_band=_label(board.weight_band),
        clears_at=board.clears_at,
        gaps=tuple(gaps),
        steps=tuple(steps),
        notes=tuple(board.reasons),
    )
