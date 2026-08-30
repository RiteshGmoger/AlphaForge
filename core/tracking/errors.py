"""What the tracking layer refuses, spelled as types.

Every error here guards the same sentence in §8.4 — "a state is only entered on **observed
evidence** … time passing is not an observation" — at the one place where a convenient default
turns into a fact the system will later cite about a real alpha:

- **A state nobody saw.** `TransitionUnobserved` is raised when an edge arrives with no
  `evidence_kind` naming what was read. `tr_post_submission` carries the same refusal as a
  `CHECK`, and the duplication is deliberate (§7.2): the application check is the one a refactor
  removes, the constraint is the one that survives it. An `OS_TESTING` inferred from fourteen
  quiet days is a guess, and a guess in that table is indistinguishable from an observation the
  moment the person who made it stops working on the project.
- **An edge §8.4 does not have.** `TransitionIllegal` names both states and the edges the
  from-state does have, because the caller that wrote `SUBMITTED → ACTIVE` has either skipped an
  observation or found a platform behaviour the transition table does not model — and those need
  different responses.
- **An OS test result claimed locally.** `OSResultNotLocal` is invariant I8 as a type: the
  battery pre-checks, the platform decides (§3.1). Nothing in this package can run `Bias` or
  `Checkpoint`, and a caller asking it to is asking for a number that would look exactly like
  the platform's.
- **A decay comparison with no prior to compare against.** `DecayPriorMissing` exists because
  §32 case 197 requires "absent prior → no comparison, not a fabricated one". B5's prior comes
  from 57 real alphas; when it is absent the honest output is a `DecayComparison` that says so,
  and a caller that insists on a number gets this instead.

Three errors do **not** exist here, and each omission carries weight:

- There is no `LifecycleUnknown`. `UNKNOWN` is an answer, not a failure (F-25, E-38). An alpha
  whose status has not been read is `UNKNOWN`, and a raise would push every caller into either
  swallowing it or substituting `ACTIVE` — the exact fabrication §3.1 forbids `post_submission.py`.
- There is no `OSTestFailed`. A local pre-check that fails is a *pre-check* that failed; the OS
  test itself has not run. An error type named for the test failing would let a log line claim an
  outcome only WorldQuant can report.
- There is no `AlphaDecommissioned`. A `DECOMMISSIONED` alpha is a state on a timeline, not a
  refusal of anything, and B8.md §12 records reinstatement as possible. Raising on it would make
  a normal lifecycle step look like a malfunction.

`B8Error` is the base, so every one of these scrubs its details the same way (I7).
"""

from __future__ import annotations

from ..b8_errors import B8Error

__all__ = [
    "DecayPriorMissing",
    "OSResultNotLocal",
    "TrackingError",
    "TransitionIllegal",
    "TransitionUnobserved",
]


class TrackingError(B8Error):
    """Base for everything the post-submission tracking layer refuses.

    Separate from `SubmissionError` even though both are `B8Error`s, and the split follows the
    clock: everything under `core/submission` happens before a human acts, everything here
    happens after and describes an alpha that is already live. An operator reading a morning's
    refusals needs to tell "nobody could approve this" from "nobody has looked at this since
    Tuesday", and one `except B8Error` catching both would file them together.
    """

    code = "TRACKING_ERROR"


class TransitionUnobserved(TrackingError):
    """A lifecycle edge arrived without naming the observation behind it (§8.4).

    Carries the alpha, the edge and what was missing. §8.4's rule is that a state is entered on
    observed evidence, so `evidence_kind` is not metadata — it is the thing that makes the row a
    record rather than an assumption. `tr_post_submission` has `CHECK(present(evidence_kind))`
    for the same reason, and this is the half that can name the alpha in the message.
    """

    code = "TRANSITION_UNOBSERVED"


class TransitionIllegal(TrackingError):
    """An edge that is not in §8.4's transition table.

    The message names the from-state, the to-state and the edges that state does have, because
    the fix differs: a caller that skipped `OS_TESTING` needs the intermediate observation, and a
    caller that saw a genuine `REINSTATED → DECOMMISSIONED` has found platform behaviour U-15
    records as unconfirmed and the table needs to change — with the append-only property intact.

    Also raised for an edge *to* `UNKNOWN`. Forgetting a state that was once observed is not an
    observation of a new one, and the schema refuses it too.
    """

    code = "TRANSITION_ILLEGAL"


class OSResultNotLocal(TrackingError):
    """Something asked this package for an OS test result. Invariant I8, as a type.

    §3.1's must-not row for `os_battery.py` is "claim an OS test *result*; it pre-checks, the
    platform decides". Six of B1's OS tests are mandatory and not one of them can be run here:
    `Bias` and `Checkpoint` have no local equivalent at all, and `Weight`, `ISSharpe`, `CorrAll`
    and `MemoryUsage` have local *pre-checks* whose numbers come from a local simulation. A
    pre-check that called itself a result would be local evidence promoting itself, which is the
    one thing I8 names.
    """

    code = "OS_RESULT_NOT_LOCAL"


class DecayPriorMissing(TrackingError):
    """A decay comparison was demanded and B5's empirical prior is absent (§32 case 197).

    §12 tracks OS decay "against the **empirical IS→OS prior from the 57 real alphas**". That
    prior is parsed from real records by `core.governance.calibration_seed`, whose own docstring
    promises that "missing platform OS/IS values remain missing; no synthetic ratio is invented".
    A median invented here would be a number with a source that does not exist, and every
    comparison drawn against it afterwards would inherit the invention silently.

    `decay.compare` returns a `DecayComparison` with `comparable=False` instead of raising. This
    error is for `decay.require_comparison`, the form a caller uses when it genuinely cannot
    proceed without the prior — so the refusal is explicit at the call site rather than a
    `None` that gets treated as a zero somewhere downstream.
    """

    code = "DECAY_PRIOR_MISSING"
