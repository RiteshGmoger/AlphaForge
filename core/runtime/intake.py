"""Research text in, a frozen preregistration out — the only stage a human authors.

The pipeline downstream of here refuses to start without four things that do not exist until
somebody writes them down: a program to charge the trials to, a hypothesis with a named human
author (I4), an immutable version of that hypothesis to bind results to, and a **frozen**
preregistration declaring the search *before* any of it runs. B4 and B5 both provide the machinery
and neither provides a caller, which is why one research string cannot currently enter the system.

Two preregistrations get written, and that is not a duplicate. They are different records:

* B4's `Preregistration` **entity** is the lineage row. `PARENT_TYPES` makes it a child of the
  `HypothesisVersion`, `workspace_dto` reads it, and the whole `ExperimentRound → TemplateFamily
  → …` chain hangs off the same version. Without it there is no tree.
* B5's `gov_preregistration` row is the **policy**. `PreregistrationStore.create` registers the
  family's trial budget before inserting, `assert_round_startable` refuses a round without it,
  `core.sweep` reads its declared grid, and B6's `config_from_prereg` reads its thresholds.
  Without it there is no bound.

Writing one and not the other yields a system that either has no lineage or no budget. So intake
writes both, freezes both, and returns both identifiers.

**On defaults.** A preregistration is a claim about what was decided in advance, so a default here
is a decision made on the researcher's behalf and attributed to them. This module therefore takes
one of two positions on every field and never a third:

* Where the repository itself states the value, it is used and cited — `VARIANTS_PER_ROUND`,
  `ROUNDS_WITHOUT_REAUTH`, `CANDIDATES_PER_VERSION`, `CANONICAL_LOOKBACKS`.
* Where the value is a research choice, an absent one is recorded as a **visible non-value**
  (`NOT_DECLARED`) and reported in `Intake.warnings`, never as a plausible substitute. A test
  window of ``"NOT_DECLARED"`` stops a reader; a test window of ``"P5Y0M"`` that nobody chose
  does not, and it is indistinguishable from a real decision six weeks later.

The one thing this module will not do under any argument is name a machine as the author.
`human_author` refuses an `agent:`/`bot:`/`model:`/`ai:`/`system:` prefix, `PreregistrationStore.
freeze` routes through `require_human_actor`, and both refusals are load-bearing: an automation
that can author its own hypothesis and then freeze its own preregistration has preregistered
nothing.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any, Mapping, Sequence

from core.contracts.identifiers import stable_hash
from core.entities.models import (
    Hypothesis,
    HypothesisVersion,
    Preregistration,
    ResearchProgram,
    human_author,
)
from core.simulation.contracts import SimulationConfig
from core.sweep import CANONICAL_LOOKBACKS, CAP_CITATION, ROUNDS_WITHOUT_REAUTH, VARIANTS_PER_ROUND

__all__ = [
    "DEFAULT_SETTINGS",
    "NOT_DECLARED",
    "STOPPING_RULE",
    "Intake",
    "IntakeRefused",
    "ResearchInput",
    "admit",
    "preregistration_fields",
]

#: What an undeclared research choice looks like in a stored preregistration. Deliberately not a
#: date, not a number and not empty: it survives a JSON round trip, it fails `int()` and
#: `date.fromisoformat()`, and a human reading the row sees a question rather than an answer.
NOT_DECLARED = "NOT_DECLARED"

#: The stopping rule `core.runtime.controller` actually implements, written out so the frozen
#: preregistration says what will end the search rather than gesturing at it. B5 requires this
#: field to be non-empty; a placeholder there would make the requirement decorative.
STOPPING_RULE = (
    "the round loop stops at the first of: the preregistered max_rounds; the preregistered "
    "max_variants per round; §5.8's caps of "
    f"{VARIANTS_PER_ROUND} variants per round, {ROUNDS_WITHOUT_REAUTH} rounds without a recorded "
    "re-authorisation and 36 candidates per version "
    f"({CAP_CITATION}); BudgetGate.state(family).exhausted; the run's wall-clock deadline; a "
    "round that produces no candidate whose deciding metric was evaluated; and a human-only "
    "command becoming the next step. No criterion of sufficient quality is defined, because none "
    "is defined anywhere in this repository."
)

#: The thirteen platform settings, with the five a sweep may vary left at the values a caller is
#: most likely to override. Not a research choice smuggled in as a constant: `region`, `universe`,
#: `delay` and `expression` are all overridden from :class:`ResearchInput`, and `admit` refuses a
#: run whose region or universe is still unset.
DEFAULT_SETTINGS: Mapping[str, Any] = {
    "type": "REGULAR",
    "instrumentType": "EQUITY",
    "region": "",
    "universe": "",
    "delay": 1,
    "language": "FASTEXPR",
    "expression": "",
    "neutralization": "SUBINDUSTRY",
    "decay": 0,
    "truncation": 0.08,
    "pasteurization": "ON",
    "nanHandling": "OFF",
    "visualization": False,
}


class IntakeRefused(ValueError):
    """Intake will not write a preregistration that claims something nobody decided."""


@dataclass(frozen=True, slots=True)
class ResearchInput:
    """One research idea, as a human states it, plus the bounds the search runs inside.

    ``hypothesis_text`` and ``author`` are the two fields with no defaults, because they are the
    two the system may not supply. Everything else has either a repository-stated value or a
    visible non-value.

    ``allowed_fields`` empty does not mean "no fields". It means "any field in the declared
    datasets", recorded as such in the stored row under ``allowed_fields_rule`` — a broad bound,
    labelled, which is honest in a way that a narrow bound invented on the researcher's behalf is
    not. `sweep_grid` is the only place variants come from, and `core.sweep.declared_values`
    raises rather than inventing a vocabulary for a dimension the grid omits.
    """

    hypothesis_text: str
    author: str
    economic_rationale: str = ""
    region: str = ""
    universe: str = ""
    delay: int = 1
    neutralization: str = "SUBINDUSTRY"
    truncation: float = 0.08
    decay: int = 0
    expression: str = ""
    datasets: tuple[str, ...] = ()
    allowed_fields: tuple[str, ...] = ()
    allowed_operators: tuple[str, ...] = ()
    sweep_grid: Mapping[str, Sequence[Any]] = field(default_factory=dict)
    max_variants: int = VARIANTS_PER_ROUND
    max_rounds: int = ROUNDS_WITHOUT_REAUTH
    trial_budget: int | None = None
    coverage_min: float = 0.6
    max_categories: int = 2
    shortlist_target: int = 15
    retrieval_cutoff: int = 200
    retrieval_seed: int = 0
    max_candidates_per_call: int = 40
    max_batches_per_run: int = 4
    target_alpha_type: str = "REGULAR"
    target_pyramid_bucket: str = NOT_DECLARED
    test_period: str = NOT_DECLARED
    brainlabs_start_date: str = NOT_DECLARED
    brainlabs_end_date: str = NOT_DECLARED
    quarter_objective: str = ""
    global_fwer_budget: float = 0.05
    program_id: str = ""
    family_id: str = ""

    def __post_init__(self) -> None:
        if not str(self.hypothesis_text).strip():
            raise IntakeRefused(
                "a run starts from a hypothesis; an empty one has no idea in it to test (I4)"
            )
        # Checked here as well as in `Hypothesis.__post_init__` so the refusal lands where the
        # name was typed rather than four constructors later.
        human_author(self.author)
        if int(self.max_variants) < 1 or int(self.max_rounds) < 1:
            raise IntakeRefused("a search of zero rounds or zero variants is not a search")

    @property
    def undeclared(self) -> tuple[str, ...]:
        """Research choices left at a visible non-value, in the order a reader should fix them."""
        names = (
            "target_pyramid_bucket",
            "test_period",
            "brainlabs_start_date",
            "brainlabs_end_date",
        )
        return tuple(name for name in names if str(getattr(self, name)) == NOT_DECLARED)


@dataclass(frozen=True, slots=True)
class Intake:
    """What the pipeline needs to start, and what a reader needs to check it against.

    ``preregistration_record`` is B5's frozen row and the object `core.sweep` and
    `core.fields.funnel.config_from_prereg` both read. ``preregistration_id`` is B4's entity —
    a different identifier for a different record, kept separate rather than reconciled, because
    silently returning one where the other was meant is the bug this docstring exists to prevent.
    """

    program_id: str
    hypothesis_id: str
    hypothesis_version_id: str
    preregistration_id: str
    preregistration_record: Any
    family_id: str
    author: str
    config_hash: str
    rule_bundle_hash: str
    base_config: SimulationConfig
    budget: Any = None
    warnings: tuple[str, ...] = ()

    @property
    def frozen(self) -> bool:
        return str(getattr(self.preregistration_record, "state", "")) == "FROZEN"


def _declared_or_none(value: Any) -> str | None:
    """`NOT_DECLARED` for a human reader, `None` for a threshold reader.

    One sentinel, two audiences. A reader looking at the row wants to see that nobody chose;
    a deterministic filter reading the same key wants a bucket name or nothing at all, and
    `NOT_DECLARED` is not a bucket name. Anything actually declared passes through unchanged.
    """
    text = str(value)
    return None if text == NOT_DECLARED or not text.strip() else text


def preregistration_fields(request: ResearchInput, *, base: SimulationConfig) -> dict[str, Any]:
    """The stored declaration: B5's thirteen, B6's seven, the base config and the sweep grid.

    One function so the two stores hold the *same* declaration. Writing the fields twice at two
    call sites is how a frozen entity and a frozen policy row end up disagreeing about what was
    preregistered, and there is no reconciliation for that afterwards — both are immutable.

    The grid defaults to `decay` over `CANONICAL_LOOKBACKS` and nothing else. That is the one
    dimension `core.sweep.declared_values` will supply a vocabulary for, on the stated grounds
    that `2.md:3481` transcribes the lookbacks and transcribes no universe list; a default grid
    over any other dimension would be this module inventing the search.
    """
    grid = {str(name): list(values) for name, values in dict(request.sweep_grid).items()}
    if not grid:
        grid = {"decay": list(CANONICAL_LOOKBACKS)}
    budget = int(request.trial_budget or int(request.max_variants) * int(request.max_rounds))
    return {
        # B5's thirteen frozen fields, in FROZEN_FIELDS order.
        "allowed_datasets": list(request.datasets),
        "allowed_fields": list(request.allowed_fields),
        "allowed_operators": list(request.allowed_operators),
        "allowed_settings_ranges": grid,
        "max_variants": int(request.max_variants),
        "max_rounds": int(request.max_rounds),
        "stopping_rule": STOPPING_RULE,
        "statistical_budget_allocated": budget,
        "testPeriod": str(request.test_period),
        "brainlabs_start_date": str(request.brainlabs_start_date),
        "brainlabs_end_date": str(request.brainlabs_end_date),
        "target_alpha_type": str(request.target_alpha_type),
        # `NOT_DECLARED` is written as `None` here and at no other key, because this is the one
        # undeclared choice a deterministic filter *reads*. `config_from_prereg` maps this key to
        # `FunnelConfig.target_bucket`, whose docstring gives `None` exactly one meaning — "the
        # preregistration did not say", so stage 5 rejects nobody for being in the wrong bucket —
        # and B6's own harnesses spell that `target_pyramid_bucket=None`
        # (`tests/test_field_funnel.py:58`). Written as the literal string it became a bucket name
        # no field can be in: `stage5_pyramid` compared every field's categories against
        # "NOT_DECLARED" and rejected all of them `WRONG_PYRAMID_CATEGORY`, so a run that declared
        # no bucket got an empty shortlist out of a full snapshot and stages 6 and 7 saw zero
        # fields. Relaxing the comparison would have been the wrong fix: the threshold is right,
        # the value handed to it was not a threshold. Which choices were left undeclared stays on
        # the record under `undeclared_research_choices` below, so the marker is not lost.
        "target_pyramid_bucket": _declared_or_none(request.target_pyramid_bucket),
        # B6's thresholds, read by `config_from_prereg`.
        "coverage_min": float(request.coverage_min),
        "max_categories": int(request.max_categories),
        "shortlist_target": int(request.shortlist_target),
        "retrieval_cutoff": int(request.retrieval_cutoff),
        "retrieval_seed": int(request.retrieval_seed),
        "max_candidates_per_call": int(request.max_candidates_per_call),
        "max_batches_per_run": int(request.max_batches_per_run),
        # The sweep's two inputs. `settings` and `sweep_grid` are the key names
        # `core.sweep.enumerator` looks for; `base_config`/`grid` are its aliases and are not
        # written, because two spellings of one declaration is a place for them to diverge.
        "settings": dict(base.settings),
        "sweep_grid": grid,
        "base_config_hash": base.config_hash,
        # Why the broad bounds are broad, on the record rather than in a commit message.
        "allowed_fields_rule": (
            "any field in allowed_datasets"
            if not request.allowed_fields
            else "the named fields only"
        ),
        "allowed_operators_rule": (
            "any operator the platform accepts and `validate_expression` passes"
            if not request.allowed_operators
            else "the named operators only"
        ),
        "hypothesis_text": str(request.hypothesis_text),
        # The visible non-values, in the frozen row itself. `Intake.warnings` names them too, but
        # only the run that started sees those; a reader opening the preregistration months later
        # needs to tell "nobody declared a bucket" from "this key was written empty by mistake".
        "undeclared_research_choices": list(request.undeclared),
        "schema_version": 1,
    }


def admit(
    runtime: Any,
    request: ResearchInput,
    *,
    freeze: bool = True,
    on_event: Any = None,
) -> Intake:
    """Write the four entities and the policy row, then freeze both preregistrations.

    Order is forced by the stores and not chosen here: `PARENT_TYPES` makes each entity a child of
    the one before it, `EntityStore._validate_parent` reads the parent inside the same
    transaction, and B5's `create` registers the family budget before its insert. The freeze is
    last because everything above it is still editable and nothing below it is.

    ``freeze=False`` exists for one caller — a `--dry-run` that wants to see the declaration it
    *would* freeze. It is not a bypass: an unfrozen preregistration cannot be swept
    (`_require_frozen`), cannot start a round (`assert_round_startable`) and cannot configure the
    funnel (`config_from_prereg`), so a run admitted this way stops at the first of those three
    with a named refusal rather than proceeding unbounded.
    """
    author = human_author(request.author)
    entities = runtime.entities
    budget_gate = getattr(runtime, "budget", None)
    preregistrations = _preregistration_store(runtime)

    base = SimulationConfig(
        **{
            **DEFAULT_SETTINGS,
            "region": str(request.region),
            "universe": str(request.universe),
            "delay": int(request.delay),
            "neutralization": str(request.neutralization),
            "truncation": float(request.truncation),
            "decay": int(request.decay),
            "expression": str(request.expression),
        }
    )
    if not base.region or not base.universe:
        raise IntakeRefused(
            "region and universe are the two settings every downstream gate is read against —"
            " the IS ladder's thresholds are per region and delay, and a blank universe cannot be"
            " screened; neither has a repository-stated default to fall back on"
        )

    fields = preregistration_fields(request, base=base)
    rule_bundle_hash = stable_hash(
        {
            "allowed_datasets": fields["allowed_datasets"],
            "allowed_fields": fields["allowed_fields"],
            "allowed_operators": fields["allowed_operators"],
            "allowed_settings_ranges": fields["allowed_settings_ranges"],
            "stopping_rule": fields["stopping_rule"],
        }
    )
    config_hash = base.config_hash

    program = ResearchProgram(
        entity_id=str(request.program_id or ""),
        global_fwer_budget=float(request.global_fwer_budget),
        quarter_objective=str(request.quarter_objective or request.hypothesis_text[:120]),
        config_hash=config_hash,
        rule_bundle_hash=rule_bundle_hash,
    )
    if request.program_id and entities.get(request.program_id) is not None:
        program = replace(program, entity_id=str(request.program_id))
    else:
        entities.save(program)
    _emit(on_event, "RUNTIME_PROGRAM_READY", {"program_id": program.entity_id})

    hypothesis = Hypothesis(
        parent_id=program.entity_id,
        authored_by=author,
        hypothesis_text=str(request.hypothesis_text),
        economic_rationale=str(request.economic_rationale),
        config_hash=config_hash,
        rule_bundle_hash=rule_bundle_hash,
    )
    entities.save(hypothesis)

    version = HypothesisVersion(
        parent_id=hypothesis.entity_id,
        hypothesis_id=hypothesis.entity_id,
        hypothesis_text=str(request.hypothesis_text),
        authored_by=author,
        budget_allocation=float(fields["statistical_budget_allocated"]),
        config_hash=config_hash,
        rule_bundle_hash=rule_bundle_hash,
    )
    entities.save(version)

    entity_prereg = Preregistration(
        parent_id=version.entity_id,
        hypothesis_version_id=version.entity_id,
        fields=dict(fields),
        config_hash=config_hash,
        rule_bundle_hash=rule_bundle_hash,
    )
    entities.save(entity_prereg)

    # The family id is the budget's key, so it is chosen once and used by both records. Derived
    # from the version rather than random when the caller does not name one, so a re-run of the
    # same declaration is recognisably the same family instead of a second budget.
    family_id = str(request.family_id or f"fam-{stable_hash([version.entity_id, rule_bundle_hash])[:12]}")

    record = None
    if preregistrations is not None:
        record = preregistrations.create(
            hypothesis_version_id=version.entity_id,
            family_id=family_id,
            program_id=program.entity_id,
            fields=dict(fields),
            rule_bundle_hash=rule_bundle_hash,
        )
    _emit(
        on_event,
        "RUNTIME_PREREGISTRATION_DRAFTED",
        {"family_id": family_id, "hypothesis_version_id": version.entity_id},
    )

    warnings: list[str] = []
    if request.undeclared:
        warnings.append(
            "declared as NOT_DECLARED rather than filled in: "
            + ", ".join(request.undeclared)
            + " — a plausible substitute here is indistinguishable from a decision"
        )
    if not request.datasets:
        warnings.append(
            "allowed_datasets is empty, so the preregistration bounds the search to nothing"
            " nameable; B6's funnel will have no scope to narrow"
        )
    if preregistrations is None:
        warnings.append(
            "no B5 preregistration store was wired, so no family budget was registered and no"
            " round is startable; this run can only be a declaration"
        )

    if freeze:
        entities.freeze_preregistration(entity_prereg.entity_id)
        if record is not None:
            record = preregistrations.freeze(record.preregistration_id, actor=author)
        _emit(
            on_event,
            "RUNTIME_PREREGISTRATION_FROZEN",
            {"family_id": family_id, "frozen_by_is_human": True},
        )
    else:
        warnings.append(
            "the preregistration was left DRAFT at the caller's request; sweeping, starting a"
            " round and configuring the funnel all refuse a draft, so the run will stop at the"
            " first of those"
        )

    state = None
    if budget_gate is not None and record is not None:
        state = budget_gate.state(family_id)

    return Intake(
        program_id=program.entity_id,
        hypothesis_id=hypothesis.entity_id,
        hypothesis_version_id=version.entity_id,
        preregistration_id=entity_prereg.entity_id,
        preregistration_record=record,
        family_id=family_id,
        author=author,
        config_hash=config_hash,
        rule_bundle_hash=rule_bundle_hash,
        base_config=base,
        budget=state,
        warnings=tuple(warnings),
    )


def _preregistration_store(runtime: Any) -> Any:
    """B5's store, however the runtime happens to hold it.

    `build_runtime` accepts one from a caller and otherwise builds its own; a funnel built with
    `preregistrations=` keeps it there. Read structurally rather than from one attribute so intake
    does not quietly write no policy row because the wiring moved.
    """
    for holder, name in ((runtime, "preregistrations"), (getattr(runtime, "funnel", None), "_preregistrations")):
        if holder is None:
            continue
        found = getattr(holder, name, None)
        if found is not None and hasattr(found, "create") and hasattr(found, "freeze"):
            return found
    return None


def _emit(sink: Any, name: str, payload: Mapping[str, Any]) -> None:
    if sink is None:
        return
    try:
        sink(name, dict(payload))
    except Exception:  # noqa: BLE001 - an observer must not decide whether intake happened
        pass
