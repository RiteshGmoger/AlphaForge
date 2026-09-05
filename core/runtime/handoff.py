"""The submission board's caller: the gap analysis, the procedure, and B1's OS pre-checks.

`core/submission/` is finished and, until this module, unreachable from production. `build_board`
(§9.6's `BoardView`) and `build_tag_checklist` (§9.6's procedure) were imported by
`tests/test_b8_submission.py` and `tests/test_b8_integration.py` and by nothing else, so a run that
reached a qualified candidate told the operator *that* `APPROVE_FINAL_SUBMISSION` was theirs and
never *what it consists of* — while the answer sat one pure function call away.

`core/tracking/os_battery.py` was the same measurement one stage later, and it stayed unreachable
after this module existed. §4.4 pre-checks B1's six **mandatory** OS tests — the tests that decide
whether a submitted alpha survives — and three of the six read figures this run already holds:
`Metrics.max_weight`, `Metrics.sharpe` against `SHARPE_MIN[delay]`, and `Metrics.correlation`. So a
checklist that told a person to submit was printed beside a `Weight` figure that would have failed
the platform's own gate, and nothing said so. `build_battery` is pure, and the report is in hand at
the same point `build_board`'s is, so the pre-checks cost one call and no new measurement.

**Pre-checks, and the naming is the contract.** I8 — local evidence may never promote — is why
`OSPreCheck.would_fail` is conditional, why `OSBatteryReport` has no `passed` and no aggregate
verdict, and why `MemoryUsage`, `Bias` and `Checkpoint` come back `NotEvaluated`: no local
simulation produces a memory figure, a comparison against the account's own submission history, or
a platform re-run at a later date. Three measured, three not, and a report that says which is which
is the only honest shape — `os_prechecks` therefore carries every one of the six, including the
three that measured nothing.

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
It does not claim an OS test *result*: `refuse_an_os_result` exists for anything tempted to, and
nothing here calls the platform. It ticks nothing. The board reports; §18 keeps the deciding in the
platform's own UI, and there is no ``submit()`` in B8 for this module to reach even if it wanted one.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

__all__ = ["Handoff", "os_prechecks", "submission_handoff"]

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
    #: All six of B1's mandatory OS tests as ``test: what the pre-check found``, including the
    #: three that measured nothing. A report holding only the measured three would read as a
    #: complete battery, which is the one thing §4.4's pre-checks must not do.
    os_prechecks: tuple[str, ...] = ()
    #: The subset whose pre-check *would* fail on the platform. A tuple rather than a boolean,
    #: because "two mandatory pre-checks would fail" and "one would" are different positions to
    #: be in and I8 forbids flattening either into a verdict.
    os_would_fail: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "candidate_id": self.candidate_id,
            "classification": self.classification,
            "weight_band": self.weight_band,
            "clears_at": self.clears_at,
            "gaps": list(self.gaps),
            "steps": list(self.steps),
            "notes": list(self.notes),
            "os_prechecks": list(self.os_prechecks),
            "os_would_fail": list(self.os_would_fail),
        }


def _label(value: Any) -> str:
    """An enum's ``value`` where there is one, else ``str``. B8's labels are `str` enums, and
    ``str(ClassLabel.REGULAR)`` renders as ``ClassLabel.REGULAR`` on some interpreters."""
    return str(getattr(value, "value", value))


def os_prechecks(
    candidate_id: str,
    metrics: Any = None,
    *,
    delay: int | None = None,
    memory_gb: float | None = None,
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """§4.4's six mandatory pre-checks as lines, and the subset that would fail.

    Split out from :func:`submission_handoff` so the pre-checks can be asked for from a `Metrics`
    alone — a caller with figures and no ladder has no board and still has a battery — and so the
    I8 property that matters can be tested without building one: **every one of the six appears,
    including the three that measured nothing.** A battery rendered as only its measurable checks
    is three `NotEvaluated`s deleted, and a reader counting three lines under a heading that says
    six would draw the one conclusion §4.4 exists to prevent.

    ``memory_gb`` has no local source in this system and is threaded through anyway rather than
    dropped: `precheck_memory(None)` is the `NotEvaluated` that names its own prerequisite, and a
    caller that acquires a memory figure later passes it here instead of reimplementing U-3's
    skip note.

    Returns ``((), ())`` when `core.tracking` cannot be imported. A silent empty battery would be
    indistinguishable from six passes, so the caller pairs this with a note.
    """
    try:
        from ..tracking.os_battery import build_battery
    except Exception:  # noqa: BLE001 - the caller turns this into a visible note
        return (), ()
    report = build_battery(
        candidate_id,
        metrics,
        delay=None if delay is None else int(delay),
        memory_gb=memory_gb,
    )
    lines: list[str] = []
    for check in report.checks:
        verdict = _label(check.verdict) if check.measurable else "NOT_EVALUATED"
        detail = check.reason.strip()
        line = f"{check.test}: {verdict}"
        if check.observed is not None:
            line += f" (observed {check.observed}"
            line += f", B1 requires {check.required})" if check.required is not None else ")"
        lines.append(f"{line} — {detail}" if detail else line)
    if report.skips_remaining:
        lines.append(
            "U-3 (documentation-only, unverified here): a memory figure above B1's limit is"
            " documented to fail the OS Memory test and skip every other OS test, so the"
            " pre-checks above may never be reached on the platform"
        )
    return tuple(lines), tuple(report.would_fail)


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
    metrics: Any = None,
    delay: int | None = None,
    memory_gb: float | None = None,
) -> Handoff | None:
    """The board, the checklist and B1's OS pre-checks for one candidate, or ``None`` with no ladder.

    ``None`` rather than a raise, and rather than an empty `Handoff`: a candidate whose gate chain
    stopped before the platform ladder ran has no board, and both of the alternatives would state
    something false — a raise would fail a completed run over a report it could not produce, and an
    empty board would show nine unmeasured steps as nine unproblematic ones.

    The battery is computed **after** the board and only on the success path, because a candidate
    whose board refused to build is one whose figures a reader should not be reading past: pairing
    "the board refused" with three green pre-checks invites exactly the wrong conclusion. It is also
    computed independently of ``ladder`` — `build_battery` reads `Metrics`, not the ladder — so the
    two halves fail separately and say which failed.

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
    notes = list(board.reasons)
    try:
        prechecks, would_fail = os_prechecks(
            candidate_id, metrics, delay=delay, memory_gb=memory_gb
        )
    except Exception as failure:  # noqa: BLE001 - same bystander rule, third time
        prechecks, would_fail = (), ()
        notes.append(f"B1's OS pre-checks refused to build: {failure}")
    if not prechecks:
        notes.append(
            "B1's six mandatory OS tests were not pre-checked, so nothing here says whether"
            " the platform's own battery would fail (§4.4)"
        )
    return Handoff(
        candidate_id=str(candidate_id),
        classification=_label(board.classification.verdict),
        weight_band=_label(board.weight_band),
        clears_at=board.clears_at,
        gaps=tuple(gaps),
        steps=tuple(steps),
        notes=tuple(notes),
        os_prechecks=prechecks,
        os_would_fail=would_fail,
    )
