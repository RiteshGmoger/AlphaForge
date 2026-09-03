"""The empirical decay prior, loaded on request and reported either way.

`FamilyHistorian.__init__` has taken ``calibration_prior=`` since B5, `_decay` has known how to
read it, and `FamilyAdjustment` has carried `decay_factor` and `decay_source` — and **nothing in
this repository ever passed one**. So a binding council seat has been multiplying every candidate's
Sharpe by exactly ``1.0`` and reporting ``decay_source="none"``, while the corpus the discount was
designed around sat parsed and tested in `core/governance/calibration_seed.py`. That is not a
missing feature; it is a wired argument with no caller, and this module is the caller.

**Off by default, and that is a governance decision rather than caution.** Turning it on changes
the number a *binding* seat reports — `historian_worker` compares `selection_adjusted_sharpe`
against the ladder's own rung, so a 0.90 multiplier can cost a candidate a grade. The figure it
would apply is honest but it is a **proxy**: the export carries the platform's ``OS/IS Ratio``
column as a header with no numbers, so what is available is
`calibration_seed.annual_sharpe_decay` — a within-in-sample later/earlier Sharpe ratio, which that
function's own docstring refuses to call the same statistic. Applying a proxy to a binding seat is
a choice about how conservative this account's research is, and a choice like that belongs to the
person whose account it is. `--empirical-decay` is how they make it, and every report says which
of the two they got: `decay_source` is never blank.

What this module will not do:

* **Not a default path.** No hard-coded median, no fallback figure. An absent or unreadable corpus
  is a named state with a reason, and a state that carries no prior applies no discount — the same
  rule `core/tracking/decay.py` states for the same prior: *"a module that fell back to a
  hard-coded median when the file was missing would produce a number indistinguishable from a
  measured one"*.
* **Not a second implementation of the choice.** Which of the prior's two medians wins is
  `governance.family_historian.empirical_decay`, the function the seat itself calls. This module
  reports what that returns; it does not decide it.
* **Not a claim about the corpus.** `parse_real_alphas` runs the text through
  `compliance.untrusted_text.sanitise` and this module passes the resulting `limitations` straight
  through to the report, unedited and untruncated. A prior shown without the sentence that says it
  is a proxy is the fabricated measurement §11.2 forbids.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

__all__ = [
    "CALIBRATION_STATES",
    "CORPUS_RELATIVE",
    "CalibrationReport",
    "calibration_note",
    "load_calibration",
]

#: The account corpus `calibration_seed` was written against, relative to the package root.
#: Anchored rather than resolved from the working directory for the reason `RuntimePaths.anchored`
#: exists: a process launched from elsewhere would otherwise report "no corpus" while the file sits
#: beside the code.
CORPUS_RELATIVE = "docs/internal_details_of_worldquant/5.md"

#: Every way this can end. Five rather than a boolean because each has a different next action, and
#: three of them look identical from the outside if collapsed: ``NOT_REQUESTED`` needs a flag,
#: ``SOURCE_ABSENT`` needs a file, ``UNREADABLE`` needs a look at the exception, and
#: ``NO_USABLE_FIGURE`` needs nothing at all — the corpus parsed and simply carries no median, which
#: is the honest outcome the parser is designed to produce rather than a fault.
CALIBRATION_STATES = (
    "APPLIED",
    "NOT_REQUESTED",
    "SOURCE_ABSENT",
    "UNREADABLE",
    "NO_USABLE_FIGURE",
)


@dataclass(frozen=True)
class CalibrationReport:
    """What was loaded, what it will do to a binding seat, and where it came from.

    ``prior`` is the live `CalibrationPrior` and is excluded from ``repr`` and equality: this
    object ends up in event payloads and a status panel, and the prior holds the whole parsed
    distribution. Everything a reader needs is already flattened into the scalar fields beside it.
    """

    state: str
    source: str = ""
    record_count: int = 0
    records_with_series: int = 0
    decay_factor: float = 1.0
    decay_source: str = "none"
    limitations: tuple[str, ...] = ()
    detail: str = ""
    prior: Any = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        if self.state not in CALIBRATION_STATES:
            raise ValueError(f"{self.state!r} is not one of {CALIBRATION_STATES}")

    @property
    def applied(self) -> bool:
        """Whether a seat will actually discount anything.

        Both halves are required. A prior that parsed but yielded ``1.0`` multiplies nothing, and
        calling that "applied" would tell a reviewer a discount is in force when the arithmetic is
        an identity — which is the same misreport as claiming one that is not there.
        """
        return self.state == "APPLIED" and self.prior is not None and self.decay_factor < 1.0

    def to_dict(self) -> dict[str, Any]:
        """The flat form, for an event payload or a status line. No prior, no distribution."""
        return {
            "state": str(self.state),
            "source": str(self.source),
            "record_count": int(self.record_count),
            "records_with_series": int(self.records_with_series),
            "decay_factor": float(self.decay_factor),
            "decay_source": str(self.decay_source),
            "applied": bool(self.applied),
            "limitations": list(self.limitations),
            "detail": str(self.detail),
        }


def load_calibration(
    *, requested: bool = False, source: Any = None, root: Any = None
) -> CalibrationReport:
    """Parse the corpus and report the multiplier, or report exactly why there is not one.

    Never raises and never returns ``None``: a caller always gets a report, because "no prior" is
    a fact a run has to be able to state. ``requested=False`` — the default, and what every caller
    that has not been told otherwise passes — does not even look at the disk, so the ordinary path
    reads no file and the report says which flag would change that.

    ``source`` names a different corpus for a caller that has one; ``root`` moves the anchor, which
    is what a test with a temporary directory needs.
    """
    if not requested:
        return CalibrationReport(
            state="NOT_REQUESTED",
            source="",
            detail=(
                "no empirical decay prior was requested, so the family historian applies no"
                " discount beyond its own family-size penalty and reports decay_source='none'."
                " --empirical-decay loads it; it is off by default because the figure available is"
                " a within-sample proxy and applying a proxy to a binding seat is the account"
                " owner's decision"
            ),
        )

    path = _corpus_path(source, root)
    if not path.is_file():
        return CalibrationReport(
            state="SOURCE_ABSENT",
            source=str(path),
            detail=(
                "the empirical decay prior was asked for and the corpus is not at this path, so"
                " no discount is applied. Nothing substitutes a median here — one invented to fill"
                " the gap would be indistinguishable from a measured one"
            ),
        )

    try:
        from ..governance.calibration_seed import parse_real_alphas, seed_calibration

        records = parse_real_alphas(path)
        prior = seed_calibration(records, source=str(path))
    except Exception as failure:  # noqa: BLE001 - an unparseable corpus is a state, not a crash
        return CalibrationReport(
            state="UNREADABLE",
            source=str(path),
            detail=(
                f"the corpus did not parse: {type(failure).__name__}: {failure}."
                " No discount is applied and no figure is substituted"
            ),
        )

    from ..governance.family_historian import empirical_decay

    factor, decay_source = empirical_decay(prior)
    limitations = tuple(str(item) for item in getattr(prior, "limitations", ()) or ())
    counted = int(getattr(prior, "record_count", 0) or 0)
    with_series = int(getattr(prior, "records_with_annual_sharpes", 0) or 0)

    if decay_source == "none":
        return CalibrationReport(
            state="NO_USABLE_FIGURE",
            source=str(path),
            record_count=counted,
            records_with_series=with_series,
            limitations=limitations,
            prior=prior,
            detail=(
                f"the corpus parsed to {counted} record(s) and carries neither an OS/IS median nor"
                " an annual-Sharpe decay median, so there is no multiplier to apply. That is the"
                " parser working as designed: a missing platform value stays missing"
            ),
        )

    return CalibrationReport(
        state="APPLIED",
        source=str(path),
        record_count=counted,
        records_with_series=with_series,
        decay_factor=float(factor),
        decay_source=str(decay_source),
        limitations=limitations,
        prior=prior,
        detail=(
            f"{decay_source} = {factor:.4f}, from {counted} record(s)"
            f" ({with_series} with an annual Sharpe series). Every candidate's"
            " selection-adjusted Sharpe is multiplied by this, and the family historian is a"
            " binding seat — read the limitations below before trusting the grade it reports"
        ),
    )


def calibration_note(report: CalibrationReport) -> str:
    """One line for an operator, and it always names the source of the number.

    ``decay_source`` is in the line even when it is ``none``. A reviewer reading an adjusted Sharpe
    has to be able to tell a family-size penalty from a family-size penalty *plus* an empirical
    proxy, and the two produce different numbers from the same candidate.
    """
    return (
        f"empirical decay: {report.state} — factor {report.decay_factor:.4f}"
        f" from {report.decay_source}"
        + (f" ({report.record_count} record(s))" if report.record_count else "")
    )


def _corpus_path(source: Any, root: Any) -> Path:
    """The corpus path: what was named, or :data:`CORPUS_RELATIVE` under the package root."""
    if source is not None:
        return Path(str(source)).expanduser()
    from .wiring import PACKAGE_ROOT

    base = Path(str(root)).expanduser() if root is not None else PACKAGE_ROOT
    return base / CORPUS_RELATIVE
