"""§7.4: the template family factory — the human names the idea, the code checks the shape.

A family is a *hypothesis plus the dimensions to sweep over it*, and every line of this module
exists to keep those two things separated from a third thing: the finished expression. §9.5 is
blunt about the first — "`design_family` takes a **human** brief. There is no signature that lets
a model originate the idea" — and §3.1's must-not is blunt about the second: never "let the model
emit final expressions unchecked".

So the factory *validates a proposal*; it does not author one. `proposal` is keyword-only with no
default, and a blank one is `FamilyExpressionRefused` rather than an expression this module
invented. A model may write the text (§16.1 makes naming a sweep dimension an advisory model
use), and everything that decides whether the text ships is a check somebody can read:

- **Authorship** — `require_human` refuses B7's `SYSTEM_ACTORS`, read from
  `core.simulation.sim_store` rather than restated, so this check and the database's `CHECK` on
  human columns refuse the same twenty-two names (I4, `2.md:3499`).
- **Dataset categories ≤2** — the strategist *scores* a third category as zero credit because
  that is what the platform pays (U-7); the factory *refuses to design* one, because spending a
  simulation on an alpha whose pyramid credit is known in advance to be zero learns nothing.
- **Power Pool caps** — ≤8 operators **including repeats** and ≤3 data fields (U-9), with
  `ts_backfill` and `group_backfill` excluded outright. `count_operators` returns occurrences in
  the order they appear, never a `set`: `ts_mean(ts_mean(x, 5), 20)` spends two of the eight.
  `GROUPING_FIELDS_FREE` is read from B1 and does not count against the field cap.
- **Canonical lookbacks** — `core.sweep.enumerator.CANONICAL_LOOKBACKS`, imported rather than
  retyped. U-11 records that whether other values are penalised or merely unusual is unconfirmed,
  which is why this constrains a *family design* and never a simulation result.
- **VECTOR rules** — delegated whole to B6's `validate_expression`. An unreduced vector field is
  B6's verdict to give, and a second implementation here would be a second answer to disagree
  with the first.

The few-shot examples are B5's real alphas, chosen by `digest({"seed": ..., "id": ...})` rather
than by `random.sample`. Two consequences, both wanted: the same brief and seed pick the same
examples forever (I6), and there is **no `import random`** anywhere in `core/strategy`, so "no
randomness in the strategy layer" stays a claim a test can check structurally rather than a habit.

`few_shot_examples` takes records the caller parsed. `parse_real_alphas` reads a file, and a file
read is exactly the kind of dependency that makes a pure module impure by degrees — so the read
stays at the boundary and this module never opens anything.

Pure: no clock, no store, no provider, no randomness, no file I/O.
"""

from __future__ import annotations

import re
from dataclasses import replace
from typing import Any, Sequence

from ..b8_hash import digest, strip_prefix
from ..simulation.sim_store import SYSTEM_ACTORS
from ..sweep.contracts import Dimension
from ..sweep.enumerator import CANONICAL_LOOKBACKS
from ..sweep.errors import DimensionNotSweepable
from ..worldquant.capability_profile import GROUPING_FIELDS_FREE
from .contracts import (
    ATOM_MAX_DATASETS,
    CATEGORY_ZERO_CREDIT_ABOVE,
    POWER_POOL_MAX_FIELDS,
    POWER_POOL_MAX_OPERATORS,
    POWER_POOL_OPERATORS_EXCLUDED,
    FamilySpec,
    HumanBrief,
    PowerPoolReport,
)
from .errors import (
    DatasetCategoriesExceeded,
    FamilyBriefNotHuman,
    FamilyExpressionRefused,
    LookbackNotCanonical,
    PowerPoolIneligible,
)

__all__ = [
    "CANONICAL_LOOKBACKS",
    "FACTORY_CITATION",
    "count_operators",
    "counted_fields",
    "design_family",
    "few_shot_examples",
    "human_brief",
    "power_pool_report",
    "require_categories",
    "require_dimensions",
    "require_human",
    "require_lookbacks",
    "require_power_pool",
    "validate_proposal",
]

#: §7.4, and `2.md:3499` for the authorship half of it.
FACTORY_CITATION = "B8.md:§7.4 (authorship: 2.md:3499)"

#: A call, and therefore an operator occurrence. The lookbehind keeps `ts_mean` out of
#: `x.ts_mean(` and stops a bare `(` from counting as a nameless operator.
_CALL = re.compile(r"(?<![\w.])([A-Za-z_][A-Za-z0-9_]*)\s*\(")


def require_human(author: str) -> str:
    """The author, or I4's refusal. Matched the way the database matches: trimmed, lowered.

    `" Claude "` is `"claude"` is a machine. The comparison mirrors `sim_store`'s trigger
    exactly, because a name this module accepted and the database rejected would be a family
    designed and then unrecordable.
    """
    name = str(author).strip()
    if not name:
        raise FamilyBriefNotHuman(
            "a template family is briefed by a person; the author field is empty",
            reason_code="FAMILY_BRIEF_NOT_HUMAN",
            author="(empty)",
            citation=FACTORY_CITATION,
        )
    if name.lower() in SYSTEM_ACTORS:
        raise FamilyBriefNotHuman(
            f"{name!r} names a machine; §9.5 publishes no signature that lets a model originate "
            "the idea, and B7 refuses the same name in any human column (I4)",
            reason_code="FAMILY_BRIEF_NOT_HUMAN",
            author=name,
            citation=FACTORY_CITATION,
        )
    return name


def count_operators(expression: str) -> tuple[str, ...]:
    """Every operator **occurrence**, in the order it appears. Never a set (U-9).

    `ts_mean(ts_mean(close, 5), 20)` returns `("ts_mean", "ts_mean")`. U-9 names "including
    repeats" as the part that gets mis-implemented, and a set of names is what the
    mis-implementation looks like: it reports one operator for an expression that spends two of
    Power Pool's eight.
    """
    return tuple(match.group(1) for match in _CALL.finditer(str(expression)))


def counted_fields(field_ids: Sequence[str]) -> tuple[str, ...]:
    """The fields that count against Power Pool's cap of three.

    `GROUPING_FIELDS_FREE` is read from B1 (`2.md:2787,4267`) and dropped: country, industry,
    subindustry, currency, market, sector and exchange are free in both Power Pool and ATOM, so
    counting them would refuse a legal alpha for using `group_neutralize(x, industry)`.
    """
    free = {name.lower() for name in GROUPING_FIELDS_FREE}
    return tuple(str(item) for item in field_ids if str(item).strip().lower() not in free)


def power_pool_report(expression: str, field_ids: Sequence[str]) -> PowerPoolReport:
    """U-9's two caps, counted from the expression and the declared fields."""
    operators = count_operators(expression)
    excluded = {name.lower() for name in POWER_POOL_OPERATORS_EXCLUDED}
    return PowerPoolReport(
        operators=operators,
        field_ids=counted_fields(field_ids),
        excluded_used=tuple(name for name in operators if name.lower() in excluded),
        max_operators=POWER_POOL_MAX_OPERATORS,
        max_fields=POWER_POOL_MAX_FIELDS,
    )


def require_power_pool(report: PowerPoolReport) -> PowerPoolReport:
    """The report, or `PowerPoolIneligible` carrying the count that broke a cap.

    The count travels with the refusal because "too many operators" is unactionable and "nine
    operators, cap is eight" tells the author which line to cut.
    """
    if report.excluded_used:
        raise PowerPoolIneligible(
            f"Power Pool excludes {', '.join(POWER_POOL_OPERATORS_EXCLUDED)}; this expression "
            f"uses {', '.join(sorted(set(report.excluded_used)))}",
            reason_code="POWER_POOL_INELIGIBLE",
            operators=", ".join(report.excluded_used),
            citation=FACTORY_CITATION,
        )
    if report.operator_count > int(report.max_operators):
        raise PowerPoolIneligible(
            f"{report.operator_count} operator occurrences exceeds Power Pool's "
            f"{report.max_operators}; the cap counts repeats, and this expression uses "
            + ", ".join(report.operators),
            reason_code="POWER_POOL_INELIGIBLE",
            operator_count=str(report.operator_count),
            citation=FACTORY_CITATION,
        )
    if report.field_count > int(report.max_fields):
        raise PowerPoolIneligible(
            f"{report.field_count} data fields exceeds Power Pool's {report.max_fields} "
            f"(grouping fields are free and not counted): {', '.join(report.field_ids)}",
            reason_code="POWER_POOL_INELIGIBLE",
            field_count=str(report.field_count),
            citation=FACTORY_CITATION,
        )
    return report


def require_categories(categories: Sequence[str], *, classification: str = "REGULAR") -> tuple[str, ...]:
    """≤2 dataset categories, and ≤1 dataset for an ATOM family.

    Blank names are dropped rather than counted: `""` is not a category, and a family with one
    real category and an empty string would otherwise read as spanning two.
    """
    distinct = tuple(sorted({str(item).strip() for item in categories if str(item).strip()}))
    if len(distinct) > CATEGORY_ZERO_CREDIT_ABOVE:
        raise DatasetCategoriesExceeded(
            f"{len(distinct)} dataset categories ({', '.join(distinct)}) exceeds "
            f"{CATEGORY_ZERO_CREDIT_ABOVE}; the platform earns zero pyramid credit above two "
            "(U-7), so designing this family spends a simulation to learn nothing",
            reason_code="DATASET_CATEGORIES_EXCEEDED",
            categories=", ".join(distinct),
            citation=FACTORY_CITATION,
        )
    if "ATOM" in str(classification).upper() and len(distinct) > ATOM_MAX_DATASETS:
        raise DatasetCategoriesExceeded(
            f"an ATOM family uses at most {ATOM_MAX_DATASETS} dataset; this one spans "
            + ", ".join(distinct),
            reason_code="DATASET_CATEGORIES_EXCEEDED",
            categories=", ".join(distinct),
            citation=FACTORY_CITATION,
        )
    return distinct


def require_lookbacks(lookbacks: Sequence[int]) -> tuple[int, ...]:
    """`2.md:3481`'s six, applied to a design and never to a result (U-11)."""
    values = tuple(int(item) for item in lookbacks)
    stray = tuple(value for value in values if value not in CANONICAL_LOOKBACKS)
    if stray:
        raise LookbackNotCanonical(
            f"lookbacks {', '.join(str(value) for value in stray)} are not among the canonical "
            + ", ".join(str(value) for value in CANONICAL_LOOKBACKS)
            + " (2.md:3481); U-11 leaves it unconfirmed whether other values are penalised or "
            "merely unusual, so this constrains the design and not the simulation",
            reason_code="LOOKBACK_NOT_CANONICAL",
            lookbacks=", ".join(str(value) for value in stray),
            citation=FACTORY_CITATION,
        )
    return values


def require_dimensions(names: Sequence[str]) -> tuple[Dimension, ...]:
    """Names in, `Dimension` members out, so a `FamilySpec` hands straight to the enumerator.

    An unknown name raises B8's existing `DimensionNotSweepable` rather than a new error of our
    own. §6 already owns the question "is this sweepable", and two errors for one question would
    let a caller catch the wrong one.
    """
    resolved: list[Dimension] = []
    for name in names:
        text = str(name).strip().lower()
        try:
            resolved.append(Dimension(text))
        except ValueError as failure:
            raise DimensionNotSweepable(
                f"{name!r} is not one of B8 §6's sweepable dimensions: "
                + ", ".join(item.value for item in Dimension),
                reason_code="DIMENSION_NOT_SWEEPABLE",
                dimension=str(name),
            ) from failure
    ordered: list[Dimension] = []
    for item in resolved:
        if item not in ordered:
            ordered.append(item)
    return tuple(ordered)


def few_shot_examples(
    records: Sequence[Any], *, seed: int, count: int = 3
) -> tuple[str, ...]:
    """B5's real alphas as examples, ordered by digest rather than sampled at random.

    The order is `digest({"seed": seed, "id": record_id})`, so the same brief and seed choose the
    same examples in March and in September (I6) — which is what makes "why did the factory
    propose this family" answerable later. `random.sample` would give a nicer-looking spread and
    an unreproducible design.

    Records are duck-typed on `record_id` and `expression`, the two fields
    `parse_real_alphas` returns; the parse itself stays with the caller because it reads a file
    and this module opens nothing.
    """
    scored: list[tuple[str, str]] = []
    for record in records:
        expression = str(getattr(record, "expression", "") or "").strip()
        if not expression:
            continue
        identifier = str(getattr(record, "record_id", "") or expression)
        scored.append((strip_prefix(digest({"seed": int(seed), "id": identifier})), expression))
    scored.sort()
    return tuple(expression for _, expression in scored[: max(0, int(count))])


def validate_proposal(proposal: str, fields: Sequence[Any] = (), *, validator: Any = None) -> str:
    """A proposed expression, validated, or `FamilyExpressionRefused`. Never authored here.

    ``validator`` defaults to B6's `validate_expression`, imported inside the call. The lazy
    import is deliberate: `core.fields`' package init pulls the whole field subsystem, and a
    strategy layer that dragged it in at import time would make the factory unusable in a
    process that only wanted to rank buckets.

    An empty ``fields`` sequence is passed through rather than treated as a pass. Whether an
    expression can be judged without its field records is B6's call — §5's VECTOR rules are its
    rules — and answering it here would be the second implementation §3.1 forbids.
    """
    expression = str(proposal).strip()
    if not expression:
        raise FamilyExpressionRefused(
            "a family needs a proposed expression to validate; this module checks proposals and "
            "does not author them (§3.1: the model must not emit final expressions unchecked)",
            reason_code="FAMILY_EXPRESSION_REFUSED",
            expression="(empty)",
            citation=FACTORY_CITATION,
        )
    check = validator
    if check is None:
        from ..fields.vector_validator import validate_expression as check  # noqa: PLC0415
    verdict = check(expression, tuple(fields))
    if not bool(getattr(verdict, "allowed", False)):
        raise FamilyExpressionRefused(
            "the proposed expression did not survive B6's validation: "
            + str(getattr(verdict, "reason", "") or "(no reason given)"),
            reason_code="FAMILY_EXPRESSION_REFUSED",
            expression=expression,
            verdict=str(getattr(verdict, "reason", "")),
            citation=FACTORY_CITATION,
        )
    return expression


def human_brief(author: str, hypothesis: str, dimensions: Sequence[str], **options: Any) -> HumanBrief:
    """A brief, with the author checked at construction as well as at design time.

    Checked twice on purpose. The type cannot refuse a string, so `design_family` has to check —
    and a caller that builds a brief in one place and designs from it in another gets the refusal
    at the place the machine name was typed, which is where it can be fixed.
    """
    return HumanBrief(
        author=require_human(author),
        hypothesis=str(hypothesis),
        dimensions=tuple(str(item) for item in dimensions),
        **options,
    )


def design_family(
    brief: HumanBrief,
    *,
    proposal: str,
    fields: Sequence[Any] = (),
    records: Sequence[Any] = (),
    examples: Sequence[str] = (),
    validator: Any = None,
    example_count: int = 3,
) -> FamilySpec:
    """§9.5's factory: a human brief plus a checked proposal becomes a `FamilySpec`.

    ``proposal`` is keyword-only with no default, which is the signature saying what §3.1 says in
    prose. Every other keyword is evidence the caller supplies — field records for B6, B5 records
    for the examples, a validator for tests — and none of them can substitute for the brief.

    The order of the checks is fixed so the same bad brief always fails the same way: authorship
    first (a machine's brief is refused before its expression is even read), then dimensions,
    then categories, then lookbacks, then the expression, then Power Pool's caps. Authorship
    first because I4 is the invariant, and an author check that ran after a validation failure
    would let a model's brief be rejected for a fixable reason and resubmitted.
    """
    author = require_human(brief.author)
    if not str(brief.hypothesis).strip():
        raise FamilyBriefNotHuman(
            "the brief carries no hypothesis; I4 puts the idea with the person, and a family "
            "with an empty hypothesis has no human idea in it to sweep",
            reason_code="FAMILY_BRIEF_NOT_HUMAN",
            author=author,
            citation=FACTORY_CITATION,
        )
    if not tuple(brief.dimensions):
        raise DimensionNotSweepable(
            "a family names at least one dimension to sweep; with none there is nothing for the "
            "enumerator to vary and the family is a single alpha",
            reason_code="DIMENSION_NOT_SWEEPABLE",
            dimension="(none named)",
        )
    dimensions = require_dimensions(brief.dimensions)
    categories = require_categories(brief.dataset_categories, classification=brief.classification)
    lookbacks = require_lookbacks(brief.lookbacks)
    expression = validate_proposal(proposal, fields, validator=validator)

    classification = str(brief.classification).strip().upper() or "REGULAR"
    reasons: list[str] = [
        f"briefed by {author}; the hypothesis and the dimensions are the human's (I4, "
        f"{FACTORY_CITATION})",
        "the expression was proposed and then validated; §3.1 forbids emitting it unchecked",
    ]
    report: PowerPoolReport | None = None
    if "POWER_POOL" in classification:
        report = require_power_pool(power_pool_report(expression, brief.field_ids))
        reasons.append(
            f"Power Pool caps checked: {report.operator_count} operator occurrences of "
            f"{report.max_operators} (repeats counted, U-9) and {report.field_count} of "
            f"{report.max_fields} data fields (grouping fields free)"
        )
    else:
        reasons.append(
            f"classification {classification} is not Power Pool, so U-9's caps are not applied; "
            "power_pool is left absent rather than attached as if it had been enforced"
        )
    if len(categories) == 1 and "ATOM" not in classification:
        reasons.append(
            f"this family spans one dataset category ({categories[0]}) and is therefore ATOM "
            f"eligible ({ATOM_MAX_DATASETS} dataset); §7.4 prefers ATOM where it fits"
        )
    chosen = few_shot_examples(records, seed=brief.seed, count=example_count) if records else tuple(
        str(item) for item in examples
    )
    if chosen:
        reasons.append(
            f"{len(chosen)} few-shot examples chosen by digest under seed {int(brief.seed)}; the "
            "same brief and seed choose the same examples (I6)"
        )

    spec = FamilySpec(
        family_id="",
        brief_hash=brief.brief_hash,
        dimensions=dimensions,
        expression=expression,
        field_ids=tuple(str(item) for item in brief.field_ids),
        dataset_categories=categories,
        classification=classification,
        seed=int(brief.seed),
        lookbacks=lookbacks,
        examples=chosen,
        power_pool=report,
        reasons=tuple(reasons),
    )
    return replace(spec, family_id="fam-" + strip_prefix(spec.family_hash)[:12])



