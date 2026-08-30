"""§9.6's `build_board`: the gap analysis a human reads, with nothing collapsed.

A board is the last screen before a person decides whether to go to the platform and submit. Its
whole job is to be *honest about what is not known*, because every convenience a board takes is
a convenience a human then acts on:

- **`WARN_OS` is never collapsed into `PASS`** (§3.1's must-not column, §30.4). The band on the
  board is B2's three-valued `WeightVerdict`, read straight off the `LadderReport`. §30.4's
  candidate at max weight 0.091 passes the submission gate and fails a mandatory OS test; a
  boolean `weight_ok` would render it as clean and spend a submission on a test it was always
  going to fail. `BoardView` has no such boolean, and no `submittable` either.
- **Missing evidence is enumerated, not summarised** (E-5). "Step 8 failed" and "step 8 was
  never evaluated because the SubUniverse record set is absent" are the difference between
  tuning an alpha and fetching a file. `missing_evidence` walks the not-evaluated steps and the
  absent record sets and names each one with what it blocks.
- **Nothing on the board is computed twice.** The band, `clears_at`, the first failure, the gaps
  and the not-evaluated indexes are all properties on `BoardView` reading the report it holds. A
  board that re-derived `clears_at` would eventually disagree with the report displayed beside
  it, and the human would have no way to tell which one was wrong.
- **An approval is shown as binding only when it still binds.** `build_board` takes both the
  approval and the `BindingCheck` from `approval.revalidate`; `BoardView.approved` requires both
  and requires the check to be valid. A stale approval is shown *with* its invalidation reason
  rather than hidden, because "you approved this before the configuration changed" is the useful
  sentence (F-23).
- **`clears_at=None` and `"0.75"` stay different** (E-19). The board carries the report's value
  unchanged; a UI that renders both as "—" has thrown away the distinction between clearing the
  lowest grade and clearing nothing.

There is no `submit` here and no client of any kind. §9.6: "There is no `submit()` in B8. Not
disabled, not gated, not behind a flag. Absent." What this module produces is a description.

Pure: no clock, no store, no provider, no randomness, no file I/O. The ladder report, the
classification, the approval and the binding check all arrive as arguments; `submission_ledger`
is the module that reads them out of a store.
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from ..gates.contracts import LadderReport, LadderVerdict, WeightVerdict
from ..gates.is_ladder import STEP_OBSERVATIONS
from .classifier import classify_alpha
from .contracts import (
    BOARD_CITATION,
    MANDATORY_OS_TESTS,
    Approval,
    BindingCheck,
    BoardView,
    Checklist,
    Classification,
    ClassLabel,
    MissingEvidence,
)

__all__ = [
    "BOARD_CITATION",
    "build_board",
    "missing_evidence",
    "missing_record_sets",
    "weight_note",
]


def missing_record_sets(available: Sequence[str]) -> tuple[str, ...]:
    """Which of B2's nineteen platform record sets the packet does not carry.

    Compared against `RECORD_SET_NAMES` — the platform's own nineteen, read from B2's DTOs
    rather than listed here. An **empty** ``available`` returns an empty tuple, not nineteen
    names: an undescribed packet is a caller that did not say, and reporting all nineteen as
    absent would bury the gaps that were actually measured (E-5's enumeration is meant to be
    read).

    Names outside the nineteen are ignored rather than reported. §2's recorded seam divergence
    is that two different nineteen-item concepts were both called `record_sets`, and the
    evidence-section spelling arriving here is a naming collision, not a missing record set.
    """
    from ..contracts.dtos import RECORD_SET_NAMES

    declared = {str(name).strip() for name in available if str(name).strip()}
    if not declared:
        return ()
    return tuple(name for name in RECORD_SET_NAMES if name not in declared)


def weight_note(band: WeightVerdict, report: LadderReport) -> str:
    """One sentence naming which of §4.2's two limits the weight is between.

    Written from the band and the two limits the report echoes, so it cannot say "under 8%"
    about a limit that moved. The `WARN_OS` sentence states both consequences in one breath —
    passes the submission gate, fails a mandatory OS test — because a reader who takes only half
    of it away has taken away the wrong half either way.
    """
    submission = report.weight_limit_is_submission
    mandatory = report.weight_limit_os_mandatory
    if band is WeightVerdict.WARN_OS:
        return (
            f"max weight is between {mandatory} and {submission}: it passes the submission gate "
            f"and fails the mandatory OS Weight test. Both are true at once (§4.2, U-4) and "
            "neither cancels the other."
        )
    if band is WeightVerdict.FAIL_IS:
        return (
            f"max weight is at or above the {submission} submission limit, so the IS gate fails "
            "before any OS test is reached"
        )
    if band is WeightVerdict.PASS:
        return (
            f"max weight is below {mandatory}, which clears both §4.2 limits — the submission "
            "gate and the mandatory OS Weight test"
        )
    return (
        "max weight was not measurable, so neither of §4.2's limits was applied; this is not a "
        "pass"
    )


def missing_evidence(
    report: LadderReport,
    *,
    available_record_sets: Sequence[str] = (),
    classification: Classification | None = None,
    extra: Sequence[MissingEvidence] = (),
) -> tuple[MissingEvidence, ...]:
    """E-5's enumeration: every thing this board could not read, named, with what it blocks.

    Three sources, kept apart because the remedies differ. A not-evaluated ladder step names the
    *metric* it observes — B1's `STEP_OBSERVATIONS`, imported rather than re-tabulated — because
    "step 8 has no verdict" is a symptom and "subuniverse_sharpe was not measurable" is the thing
    to go and fetch. An absent platform record set is named separately by `missing_record_sets`.
    A `None` delay or an unmeasured weight is its own entry, because each blocks more than one
    step.

    Steps masked by an earlier failure are not reported. The platform stopped; nothing is absent,
    and listing nine gaps for one failure is the summary this function exists to avoid.
    """
    found: list[MissingEvidence] = []

    for step in report.steps:
        if step.evaluated:
            continue
        reason = str(getattr(step.verdict, "reason", "") or "")
        if "masked" in reason.lower():
            continue
        metric = STEP_OBSERVATIONS.get(step.index)
        why = reason or (
            "the evidence could not measure this step, so it has no verdict — not a pass "
            "(§5.4's third state)"
        )
        if metric:
            why = f"{why}; the step observes {metric}"
        found.append(
            MissingEvidence(
                what=f"step {step.index} {step.name}",
                why=why,
                blocks=(f"ladder step {step.index}",),
            )
        )

    absent = missing_record_sets(available_record_sets)
    if absent:
        found.append(
            MissingEvidence(
                what=f"{len(absent)} platform record set(s): " + ", ".join(absent),
                why=(
                    "the packet declares which of B2's nineteen record sets it carries and these "
                    "are not among them; this is a fetch, not a tuning problem"
                ),
                blocks=("evidence completeness", "§4.4 OS pre-checks"),
            )
        )

    if report.delay is None:
        found.append(
            MissingEvidence(
                what="delay",
                why=(
                    "B0's SHARPE_MIN is indexed by delay, so an unknown delay leaves every "
                    "graded step with no requirement to clear"
                ),
                blocks=tuple(f"ladder step {step.index}" for step in report.steps),
            )
        )
    if report.weight_band is WeightVerdict.UNKNOWN:
        found.append(
            MissingEvidence(
                what="max_weight",
                why=(
                    "§4.2's two limits are comparisons against a measured maximum weight, and "
                    "an unmeasured weight is not under either of them"
                ),
                blocks=("§4.2 weight band", "OS Weight pre-check"),
            )
        )
    if classification is not None and classification.verdict is ClassLabel.UNKNOWN:
        found.append(
            MissingEvidence(
                what="classification",
                why=(
                    "nothing was supplied to count against Power Pool's caps, so which quota "
                    "bucket a submission would spend is unknown"
                ),
                blocks=("quota bucket", "tag checklist"),
            )
        )
    return tuple(found) + tuple(extra)


def build_board(
    candidate_id: str,
    ladder: LadderReport | None = None,
    *,
    classification: Classification | None = None,
    config: Mapping[str, Any] | Any = None,
    fields: Sequence[Any] = (),
    tags: Sequence[str] = (),
    available_record_sets: Sequence[str] = (),
    checklist: Checklist | None = None,
    approval: Approval | None = None,
    binding: BindingCheck | None = None,
    missing: Sequence[MissingEvidence] = (),
) -> BoardView:
    """§9.6's `build_board(candidate_id) -> BoardView`. A description, never a decision.

    ``ladder`` is required in substance: a board with no ladder report cannot show a band or a
    grade, and `LadderReport` refuses to exist with fewer than nine steps, so there is no honest
    empty board to synthesise. Passing `None` raises `ValueError` rather than producing a board
    whose absent ladder a caller might read as nine passes.

    ``classification`` is used when given; otherwise it is derived with `classify_alpha` from
    ``config``, ``fields`` and ``tags``. Deriving it here rather than requiring it means the
    board and the checklist agree by construction — both read the same classifier — and a caller
    that has already classified can pass its own and get the same board.

    ``approval`` and ``binding`` are shown together or the approval is not shown as binding.
    `BoardView.approved` requires both and requires `binding.valid`; a stale approval still
    appears on the board, with the reason it stopped binding in `reasons`.
    """
    if ladder is None:
        raise ValueError(
            "a board without a ladder report cannot show §4.2's band or §6.3's grade, and an "
            "empty ladder would read as nine passes; pass the report from evaluate_ladder"
        )
    found = classification if classification is not None else classify_alpha(
        config, fields, tags=tags
    )
    gaps = missing_evidence(
        ladder,
        available_record_sets=available_record_sets,
        classification=found,
        extra=missing,
    )

    reasons: list[str] = [weight_note(ladder.weight_band, ladder)]
    if ladder.clears_at is None:
        reasons.append(
            "clears no grade; that is a different fact from clearing 0.75 and is carried as "
            "None rather than as a dash (E-19)"
        )
    else:
        reasons.append(f"clears at grade {ladder.clears_at}")
    if ladder.first_failure is not None:
        step = ladder.step(ladder.first_failure)
        reasons.append(
            f"first failure is step {step.index} {step.name}; the platform stops there, so the "
            "steps after it have no verdict rather than a passing one"
        )
    exempt = _ladder_exemption(found)
    if exempt:
        reasons.append(exempt)
    if gaps:
        reasons.append(
            f"{len(gaps)} thing(s) this board could not read are enumerated rather than folded "
            "into a shorter ladder (E-5)"
        )
    for test in _os_precheck_notes(ladder):
        reasons.append(test)
    if checklist is not None:
        reasons.append(
            f"tag checklist {checklist.checklist_id}: "
            + (
                f"complete, marked by {checklist.completed_by}"
                if checklist.complete and checklist.completed_by
                else f"{checklist.unchecked_count} of {checklist.item_count} items unchecked"
            )
        )
    if approval is not None and binding is None:
        reasons.append(
            "an approval exists but has not been revalidated against the candidate as it is "
            "now; §10.3 makes an unrevalidated approval yesterday's, so this board does not "
            "show it as binding"
        )
    if approval is not None and binding is not None and not binding.valid:
        reasons.extend(binding.reasons)
    reasons.append(
        "this board reports; deciding to submit is a human act in the platform's own UI (§18), "
        "and there is no submit() in B8"
    )
    return BoardView(
        candidate_id=str(candidate_id),
        ladder=ladder,
        classification=found,
        missing=gaps,
        checklist=checklist,
        approval=approval,
        binding=binding,
        reasons=tuple(reasons),
        citation=BOARD_CITATION,
    )


def _ladder_exemption(classification: Classification) -> str | None:
    """Whether B1 says the IS ladder does not apply to this classification at all.

    Read from the classification's labels against B1's `POWER_POOL["exempt_from"]` and
    `ATOM["skips"]`, both of which name `is_ladder`. Stated on the board as a *note*, not
    applied: the ladder was still evaluated and is still shown, because a human confirming a
    Power Pool classification needs to see what the ladder said in case the classification is
    wrong.
    """
    from ..worldquant.capability_profile import ATOM, POWER_POOL

    names: list[str] = []
    if ClassLabel.POWER_POOL in classification.labels and "is_ladder" in tuple(
        POWER_POOL.get("exempt_from", ())
    ):
        names.append("Power Pool is exempt from it (POWER_POOL['exempt_from'])")
    if ClassLabel.ATOM in classification.labels and "is_ladder" in tuple(ATOM.get("skips", ())):
        names.append("ATOM skips it (ATOM['skips'])")
    if not names:
        return None
    return (
        "B1 says the IS ladder may not apply to this classification — "
        + " and ".join(names)
        + " — and the ladder is shown anyway, because the classification is the thing a human is "
        "about to confirm"
    )


def _os_precheck_notes(ladder: LadderReport) -> tuple[str, ...]:
    """§4.4's pre-checks the board can speak to, phrased as pre-checks.

    Only the Weight one is derivable from a ladder report, and it is phrased as "the mandatory
    OS Weight test would fail" rather than as a result. §3.1: the battery pre-checks, the
    platform decides — so a board that reported an OS test *result* would be claiming an
    outcome no local run can produce (I8).
    """
    notes: list[str] = []
    if ladder.weight_band is WeightVerdict.WARN_OS:
        notes.append(
            "OS pre-check: the mandatory Weight test would fail on this alpha. This is a "
            "pre-check, not a result — the platform runs "
            + ", ".join(MANDATORY_OS_TESTS)
            + " and only the platform reports them (§3.1, I8)"
        )
    step_one = ladder.step(1)
    if step_one.evaluated and step_one.verdict is LadderVerdict.FAIL:
        notes.append(
            "step 1 Weight/Concentration failed, so §4.4's OS pre-checks are moot until the "
            "weight is fixed"
        )
    return tuple(notes)
