"""What the sweep engine refuses, spelled as types.

§8.2 calls G1's `THIN_EVIDENCE` "the one place in B8 where 'we don't know' produces *more work*
rather than a stop". Every error here guards that one concession, because an unbounded response to
uncertainty is exactly the search `2.md:3491` prohibits.

The four that matter, and the failure each one prevents:

- `DimensionNotSweepable` — a model naming `testPeriod` or a BrainLabs date (F-18). B5's
  confirmation firewall exists because a moved test window turns a failed hypothesis into a passed
  one with no code change anybody can see in a diff.
- `VariantsNotProposable` — a model supplying the *values* instead of the dimension (F-19). §6 of
  `B8.md` puts it in one line: "The LLM proposes *which dimension* to sweep. Code enumerates the
  exact variants." The signature has no parameter for a list, and this is what a caller gets for
  trying to pass one anyway.
- `ReauthorisationRequired` — the fourth round. §5.8 says re-authorisation is "a recorded human or
  Judge act with an audit row, never a counter reset", and the only way to keep that true is for
  the fourth round to be impossible to obtain without naming an authoriser and a reason.
- `SweepGridCollapsed` — a vocabulary that enumerates the same variant twice. The sweep is then
  narrower than it claims, which is the situation the caps exist to make visible rather than
  something to quietly deduplicate.

`CapExceeded` is **not** defined here. It lives in `core/b8_errors.py` because the database raises
it too, and a cap with two exception types would let a caller catch one layer and miss the other.

`B8Error` is the base, so every one of these scrubs its details the same way (I7).
"""

from __future__ import annotations

from ..b8_errors import B8Error

__all__ = [
    "DimensionNotSweepable",
    "PreregistrationNotFrozen",
    "ReauthorisationRequired",
    "SweepError",
    "SweepGridCollapsed",
    "SweepVocabularyUnknown",
    "VariantsNotProposable",
]


class SweepError(B8Error):
    """Base for everything the sweep engine refuses.

    Separate from `JudgeError` and `GateError` even though all three are `B8Error`s: a bounded
    search declining to widen is a different event for an operator than a gate declining to pass,
    and a single `except` that caught both would report them under one heading.
    """

    code = "SWEEP_ERROR"


class DimensionNotSweepable(SweepError):
    """§5.8's deny-list, checked before the allow-list.

    Carries the dimension as it was asked for — not normalised — because the interesting cases are
    the near-misses (`test_period`, `brainlabs_start_date`), and a refusal that reported the
    canonical spelling would hide which of them a caller actually sent.
    """

    code = "DIMENSION_NOT_SWEEPABLE"


class VariantsNotProposable(SweepError):
    """A caller supplied variant values where a dimension name belongs (F-19).

    The signature already makes this unrepresentable in the ordinary sense — there is no parameter
    for a list of values. This is the refusal for the dynamic route: a list, tuple, dict or set
    arriving in the `dimension` position, which is how a model's JSON reaches a function that
    forgot to validate it.
    """

    code = "VARIANTS_NOT_PROPOSABLE"


class SweepVocabularyUnknown(SweepError):
    """The preregistration declares no values for a dimension it is being swept on.

    Raised rather than defaulted. The only value vocabulary any B8 document transcribes is
    `2.md:3481`'s canonical lookbacks; there is no platform list of universes, neutralizations or
    regions anywhere B8 can read, so inventing six of them would be a fabricated platform fact of
    exactly the kind U-8 forbids elsewhere ("never 1.0").
    """

    code = "SWEEP_VOCABULARY_UNKNOWN"


class SweepGridCollapsed(SweepError):
    """Two declared values produce the same variant.

    Refused rather than deduplicated, and the store refuses it a second time
    (`VARIANT_DUPLICATED`). A silently collapsed grid reports twelve variants and searched fewer,
    which is the same lie a truncated sweep tells.
    """

    code = "SWEEP_GRID_COLLAPSED"


class PreregistrationNotFrozen(SweepError):
    """Variants may only be enumerated against a `FROZEN` preregistration.

    B5's firewall is about the test window; this is the same argument one step earlier. A sweep run
    against a draft prereg can have its declared grid edited after the results are in, and the
    edited grid is indistinguishable from the one the sweep was authorised for.
    """

    code = "PREREGISTRATION_NOT_FROZEN"


class ReauthorisationRequired(SweepError):
    """§5.8's middle cap: three rounds, then somebody signs again.

    Carries the rounds used and the cap, because "you need re-authorisation" is not actionable and
    "3 rounds since the last signature, cap is 3" is. `reauthorisation=True` plus a named
    authoriser and a written rationale is the way past it — never a counter reset.
    """

    code = "REAUTHORISATION_REQUIRED"
