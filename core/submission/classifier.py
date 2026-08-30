"""§9.6's `classify_alpha`: Power Pool, ATOM, Regular, hybrid — and it does not pick.

The classification decides which quota bucket a submission spends (U-10), whether the IS ladder
applies at all (`POWER_POOL["exempt_from"]` and `ATOM["skips"]` both name it), and what the tag
checklist asks a human to confirm. It is therefore the one place in the submission layer where
guessing has a cost that is invisible at the time: a Regular alpha misfiled as pure Power Pool
spends a bucket that allows one per day and ten per month.

So this module is a set of *tests against B1's caps*, and where more than one label survives it
returns all of them:

- **`AMBIGUOUS` carries both labels** (E-34, F-22). A single-dataset alpha inside Power Pool's
  eight-operator and three-field caps genuinely is both `POWER_POOL` and `ATOM`; `2.md:2790`
  names the hybrid, and the platform's own vocabulary has a name for the pair
  (`POWER_POOL+ATOM` in B1's `HYBRID_EXEMPT`). Picking one would be this module inventing a
  platform decision.
- **The hybrid escape is recorded, not applied.** U-10 says a hybrid escapes the pure-Power-Pool
  bucket; `Classification.quota_bucket` is `None` for a hybrid and the pure bucket for a pure
  Power Pool alpha, with `hybrid_escape` true so a reader can tell the escape from an absence.
  The daily alpha bucket still applies and the Quartermaster still owns it — this module names
  which bucket, never spends one.
- **Operator and field counting is `template_factory`'s, imported.** `count_operators` counts
  occurrences including repeats (U-9) and `counted_fields` drops B1's free grouping fields.
  Two implementations of "how many operators" would eventually disagree, and the disagreement
  would show up as a family the factory refused to design being classified as eligible.
- **`UNKNOWN` is a real answer.** An expression nobody supplied is not a Regular alpha. §0.2's
  rule against substituting ignorance for knowledge applies most sharply here, because
  `REGULAR` is the label with no caps to fail and would absorb every unclassifiable input.

Pure: no clock, no store, no provider, no randomness, no file I/O. Nothing here calls the
platform to ask what it thinks a candidate is — no such endpoint is documented, and a
classification is derived from the configuration a human is about to confirm.
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

#: `POWER_POOL_OPERATORS_EXCLUDED` is read from B1 by `core.strategy.contracts`, so the excluded
#: pair is spelled once in B8. `ts_backfill` and `group_backfill` make an alpha Power-Pool
#: ineligible outright, whatever the counts say.
from ..strategy.contracts import POWER_POOL_OPERATORS_EXCLUDED as POWER_POOL_EXCLUDED_OPERATORS
from ..strategy.template_factory import count_operators, counted_fields
from .contracts import (
    ATOM_MAX_DATASETS,
    CLASSIFICATION_CITATION,
    HYBRID_EXEMPT_BUCKETS,
    POWER_POOL_MAX_FIELDS,
    POWER_POOL_MAX_OPERATORS,
    REQUIRED_TAG,
    Classification,
    ClassLabel,
)

__all__ = [
    "POWER_POOL_EXCLUDED_OPERATORS",
    "PURE_POWER_POOL_BUCKET",
    "atom_eligible",
    "classify_alpha",
    "power_pool_eligible",
    "quota_bucket_for",
]

#: The bucket a *pure* Power Pool submission spends. B1 has two — per day and per month — and
#: the day bucket is the one a single submission consumes, so it is the one named on the
#: classification. `quota_model.buckets_for` still owns applying both.
PURE_POWER_POOL_BUCKET = "pure_power_pool_per_day"


def _categories(values: Sequence[str] | None) -> tuple[str, ...]:
    """Distinct, non-blank dataset categories, sorted. A blank is not a category."""
    return tuple(sorted({str(item).strip() for item in (values or ()) if str(item).strip()}))


def power_pool_eligible(
    expression: str, field_ids: Sequence[str]
) -> tuple[bool, tuple[str, ...]]:
    """U-9's two caps, plus the excluded operators. Returns `(eligible, reasons)`.

    Reasons are returned in both directions — a pass says which counts it passed with — because
    the classification is shown to a human who is about to confirm it, and "eligible" with no
    numbers is a claim they cannot check against the platform's own caps.
    """
    operators = count_operators(expression)
    fields = counted_fields(field_ids)
    excluded = tuple(
        name for name in operators
        if name.lower() in {item.lower() for item in POWER_POOL_EXCLUDED_OPERATORS}
    )
    reasons: list[str] = []
    if excluded:
        reasons.append(
            "Power Pool excludes " + ", ".join(POWER_POOL_EXCLUDED_OPERATORS)
            + f"; this expression uses {', '.join(sorted(set(excluded)))}"
        )
    if len(operators) > POWER_POOL_MAX_OPERATORS:
        reasons.append(
            f"{len(operators)} operator occurrences exceeds Power Pool's "
            f"{POWER_POOL_MAX_OPERATORS} (repeats counted, U-9)"
        )
    if len(fields) > POWER_POOL_MAX_FIELDS:
        reasons.append(
            f"{len(fields)} data fields exceeds Power Pool's {POWER_POOL_MAX_FIELDS} "
            "(grouping fields are free and not counted)"
        )
    if reasons:
        return False, tuple(reasons)
    return True, (
        f"within Power Pool's caps: {len(operators)} of {POWER_POOL_MAX_OPERATORS} operator "
        f"occurrences and {len(fields)} of {POWER_POOL_MAX_FIELDS} data fields",
    )


def atom_eligible(categories: Sequence[str]) -> tuple[bool, tuple[str, ...]]:
    """`ATOM["max_datasets"]` — one dataset, read from B1.

    An alpha with *no* declared category is not ATOM eligible. ATOM is a positive claim about
    using exactly one dataset, and an empty tuple is an absent declaration rather than a small
    one; treating it as eligible would classify every unconfigured candidate as ATOM.
    """
    distinct = _categories(categories)
    if not distinct:
        return False, ("no dataset category was declared, so ATOM eligibility is unknown "
                       "rather than satisfied",)
    if len(distinct) > ATOM_MAX_DATASETS:
        return False, (
            f"{len(distinct)} dataset categories ({', '.join(distinct)}) exceeds ATOM's "
            f"{ATOM_MAX_DATASETS}",
        )
    return True, (f"one dataset category ({distinct[0]}), within ATOM's {ATOM_MAX_DATASETS}",)


def quota_bucket_for(labels: Sequence[ClassLabel]) -> tuple[str | None, bool]:
    """Which bucket the classification spends, and whether U-10's hybrid escape applied.

    `(PURE_POWER_POOL_BUCKET, False)` only for a lone `POWER_POOL`. A hybrid returns
    `(None, True)`: `2.md:2790` records that it escapes the pure bucket, and the `True` is what
    keeps that escape distinguishable from a classification that simply has no bucket.
    """
    names = tuple(label.value for label in labels)
    if names == ("POWER_POOL",):
        return PURE_POWER_POOL_BUCKET, False
    if "POWER_POOL" in names and len(names) > 1:
        order = ("POWER_POOL", "ATOM", "REGULAR")
        hybrid = "+".join(name for name in order if name in names)
        return None, hybrid in HYBRID_EXEMPT_BUCKETS
    return None, False


def classify_alpha(
    config: Mapping[str, Any] | Any = None,
    fields: Sequence[Any] = (),
    *,
    expression: str | None = None,
    field_ids: Sequence[str] | None = None,
    dataset_categories: Sequence[str] | None = None,
    tags: Sequence[str] = (),
) -> Classification:
    """§9.6's classifier: every label the evidence supports, and `AMBIGUOUS` when more than one.

    ``config`` and ``fields`` are §9.6's published positionals. `config` is read by attribute or
    by key — B7's `SimulationConfig` is a dataclass and a stored row is a mapping, and a
    classifier that only understood one would silently classify the other as `UNKNOWN`. The
    keyword arguments are the same three facts supplied directly, for a caller that has them
    without a config object.

    The `PowerPoolSelected` tag is treated as **evidence, not authority**. A tagged alpha that
    breaks a cap is not Power Pool — the platform's caps decide, and the tag records what a
    human selected. But a tag on an alpha that *is* within the caps is what distinguishes an
    intended Power Pool submission from a Regular alpha that happens to be small, so it is
    recorded in the reasons either way.
    """
    resolved_expression = str(
        expression
        if expression is not None
        else _read(config, "expression", "regular", "code", default="")
    ).strip()
    resolved_fields = tuple(
        str(item) for item in (
            field_ids
            if field_ids is not None
            else _field_ids(config, fields)
        )
    )
    categories = _categories(
        dataset_categories
        if dataset_categories is not None
        else _read(config, "dataset_categories", "categories", default=())
    )
    tag_names = {str(item).strip().lower() for item in tags if str(item).strip()}
    tagged = REQUIRED_TAG.lower() in tag_names

    if not resolved_expression:
        return Classification(
            verdict=ClassLabel.UNKNOWN,
            labels=(),
            reasons=(
                "no expression was supplied, so nothing can be counted against Power Pool's "
                "caps; UNKNOWN rather than REGULAR, because REGULAR is a finding and this is "
                "an absence",
            ),
            dataset_categories=categories,
            field_ids=resolved_fields,
            citation=CLASSIFICATION_CITATION,
        )

    reasons: list[str] = []
    labels: list[ClassLabel] = []
    power_pool_ok, power_pool_reasons = power_pool_eligible(resolved_expression, resolved_fields)
    reasons.extend(power_pool_reasons)
    if power_pool_ok:
        labels.append(ClassLabel.POWER_POOL)
        reasons.append(
            f"tagged {REQUIRED_TAG}, so a human has selected Power Pool" if tagged
            else f"not tagged {REQUIRED_TAG}; the caps are met but the selection is the human's "
                 "to make in the platform's UI (§11.3)"
        )
    elif tagged:
        reasons.append(
            f"tagged {REQUIRED_TAG} but outside the caps; the platform's caps decide and the "
            "tag records what a human selected, so this is not classified Power Pool"
        )

    atom_ok, atom_reasons = atom_eligible(categories)
    reasons.extend(atom_reasons)
    if atom_ok:
        labels.append(ClassLabel.ATOM)

    if not labels:
        labels.append(ClassLabel.REGULAR)
        reasons.append(
            "no special classification's conditions are met, which is a positive finding: "
            "REGULAR is what an alpha is when it uses more than one dataset or exceeds Power "
            "Pool's caps"
        )

    operators = count_operators(resolved_expression)
    bucket, escaped = quota_bucket_for(labels)
    if escaped:
        reasons.append(
            "a hybrid classification escapes the pure-Power-Pool bucket (U-10, 2.md:2790); the "
            "daily alpha bucket still applies and the Quartermaster owns it"
        )
    elif bucket is not None:
        reasons.append(f"a pure Power Pool submission spends {bucket} (B1 quota_model)")

    verdict = labels[0] if len(labels) == 1 else ClassLabel.AMBIGUOUS
    if verdict is ClassLabel.AMBIGUOUS:
        reasons.append(
            "more than one classification holds ("
            + ", ".join(label.value for label in labels)
            + "); E-34 asks for both labels and F-22 says this module does not pick"
        )
    return Classification(
        verdict=verdict,
        labels=tuple(labels),
        reasons=tuple(reasons),
        quota_bucket=bucket,
        hybrid_escape=escaped,
        dataset_categories=categories,
        operators=operators,
        field_ids=counted_fields(resolved_fields),
        citation=CLASSIFICATION_CITATION,
    )


def _read(source: Any, *names: str, default: Any = None) -> Any:
    """The first of ``names`` present on ``source``, by key or by attribute.

    Mappings and objects both, for the reason §9.6's signature implies: `config` is B7's
    `SimulationConfig` in the live path and a stored row in a replay, and a reader that only
    understood one would return the default for the other — which here means classifying a
    real alpha as `UNKNOWN`.
    """
    if source is None:
        return default
    for name in names:
        if isinstance(source, Mapping):
            if name in source and source[name] is not None:
                return source[name]
            continue
        value = getattr(source, name, None)
        if value is not None:
            return value
    return default


def _field_ids(config: Any, fields: Sequence[Any]) -> tuple[str, ...]:
    """Field ids off the config if it carries them, else off the field records.

    Records are duck-typed on `field_id` — B6's `FieldRecord` shape — because importing
    `core.fields` here would pull the whole field subsystem into a module that only needs a
    list of names.
    """
    declared = _read(config, "field_ids", "fields", default=None)
    if declared is not None and not isinstance(declared, (str, bytes)):
        try:
            return tuple(str(item) for item in declared)
        except TypeError:  # pragma: no cover - a non-iterable declaration
            return ()
    collected: list[str] = []
    for record in fields:
        identifier = getattr(record, "field_id", None)
        if identifier is None and isinstance(record, Mapping):
            identifier = record.get("field_id") or record.get("id")
        if identifier is None:
            identifier = record if isinstance(record, str) else None
        if identifier is not None and str(identifier).strip():
            collected.append(str(identifier).strip())
    return tuple(collected)
