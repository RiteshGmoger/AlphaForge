"""What the submission layer refuses, spelled as types.

Every error here guards invariant I4 — the human authors the hypothesis and clicks submit —
at the one place in the system where a wrong default becomes a submission nobody chose:

- **A partial approval.** §6.5's seven fields are all required, and six is not "mostly
  approved" (F-24). `ApprovalIncomplete` names the missing field rather than reporting a
  generic invalidity, because the caller that forgot `evidence_packet_hash` and the caller
  that forgot `user_identity` have made very different mistakes.
- **An approval that outlived what it approved.** A changed expression, configuration or
  rule version invalidates a prior binding (§10.3, E-35, F-23), and `ApprovalInvalidated`
  carries the field that moved. "This approval is invalid" is unactionable; "rule_version
  changed from 2026.08.1 to 2026.08.2" tells the human what to re-read before re-approving.
- **A checklist marked complete by nobody.** §18 puts "mark the tag checklist complete"
  with "the human who performed it", so a completion without a human name is refused here
  and by `sb_tag_checklist`'s `CHECK` — the same refusal in two places because the
  application check is the one a refactor removes.

Three errors do **not** exist here, and each omission is load-bearing:

- There is no `ClassificationAmbiguous`. E-34 and F-22 both say an ambiguous classification
  returns `AMBIGUOUS` **with both labels**, and a raise would force the caller to either
  swallow it or pick — which is the one behaviour `classifier.py` must not have.
- There is no `WeightBandWarning`. `WARN_OS` is a verdict a board renders (§30.4), not a
  refusal: it passes the submission gate and fails a mandatory OS test, and the whole point
  of B0's G1 correction is that the human sees both facts and decides.
- There is no `SubmissionRefused`, because **there is no submission**. §9.6's closing line
  is "There is no `submit()` in B8. Not disabled, not gated, not behind a flag. Absent." An
  error type named for refusing a submission would imply a code path that attempts one.

`B8Error` is the base, so every one of these scrubs its details the same way (I7).
"""

from __future__ import annotations

from ..b8_errors import B8Error

__all__ = [
    "ApprovalIncomplete",
    "ApprovalInvalidated",
    "ApprovalNotHuman",
    "ChecklistIncomplete",
    "SubmissionError",
]


class SubmissionError(B8Error):
    """Base for everything the submission layer refuses.

    Separate from `GateError` and `StrategyError` even though all three are `B8Error`s: a
    gate declining to pass is a measurement, and an approval declining to bind is a person's
    authority being withheld. An operator triaging a morning's refusals needs to tell those
    apart at a glance, and one `except B8Error` that caught both would file them together.
    """

    code = "SUBMISSION_ERROR"


class ApprovalIncomplete(SubmissionError):
    """Fewer than §6.5's seven fields resolved, or one of them was blank.

    "There is no partial approval." A `None` or a whitespace-only value in any of the seven
    raises at construction rather than being stored, because an approval is a hash over
    exactly those seven values — and a hash over six of them plus an empty string is a
    binding that appears to cover something it does not.
    """

    code = "APPROVAL_INCOMPLETE"


class ApprovalInvalidated(SubmissionError):
    """The artefact changed after it was approved (§10.3, E-35, F-23).

    Carries the field that moved, its approved value and its current one. §10.3's rule is
    that "approving a candidate must not approve future mutations of it", and the mutation
    is only actionable if the human can see which of the seven it was: an expression edit is
    a re-review, and a `rule_version` bump may be a re-read of one paragraph.
    """

    code = "APPROVAL_INVALIDATED"


class ApprovalNotHuman(SubmissionError):
    """The identity binding the approval names a machine.

    Invariant I4's most consequential instance. `sb_approval.user_identity` carries a
    `CHECK` against B7's `SYSTEM_ACTORS` and this error is the application half of the same
    refusal — matched against the same twenty-two names, read from B7 rather than retyped,
    so an approval this layer accepts is never one the database will reject.
    """

    code = "APPROVAL_NOT_HUMAN"


class ChecklistIncomplete(SubmissionError):
    """A tag checklist was reported complete while items were still unchecked, or by nobody.

    §18: "mark the tag checklist complete — the human who performed it". Completion is a
    claim about a person's attention, so it names the person; and a checklist with an
    unchecked item is not complete however it is labelled. Both halves are also `CHECK`
    constraints on `sb_tag_checklist`, and the duplication is deliberate: application checks
    are removed by refactors, triggers survive them (§7.2).
    """

    code = "CHECKLIST_INCOMPLETE"
