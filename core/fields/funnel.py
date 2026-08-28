"""The orchestrator: seven stages, one durable record, one replay (§9.9).

This module runs the funnel and **owns its tables** (``fld_funnel_run``, ``fld_funnel_stage``,
``fld_rejection``). Two boundaries from §3.1 shape everything here:

* it **may not call a model directly** — stage 7 goes through
  ``core.scouts.semantic_screener``, which owns ``fld_screen_result``;
* it **supplies no thresholds of its own** — every number comes from a frozen B5
  preregistration, and ``None`` always means "the preregistration did not say".

The stages themselves live in :mod:`core.fields.filters` and are pure. This file adds the
three things purity cannot provide: a clock, a store, and a decision about what each
outcome means. It is deliberately thin over :func:`deterministic_stages`, which is also
pure — that is what lets :meth:`Funnel.replay` re-execute stages 1–6 and compare hashes
rather than trusting them.

Failure direction (§20.1): a run that cannot screen still produces the deterministic
survivors. A model outage must never look like a shortlist of zero, so ``F-15`` keeps the
run ``COMPLETE`` and marks the *stage* ``SKIPPED_MODEL_UNAVAILABLE``.

Cancellation is checked at the stage barrier and once more around the model call, because
those are the only two places where stopping is both safe and meaningful: E-27 keeps the
stage rows already written and refuses to stamp a ``run_hash``, and E-28 discards a model
answer that arrived after the human said stop.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, fields as dataclass_fields
from datetime import datetime, timezone
from time import perf_counter
from typing import Any, Callable, Iterable, Mapping, Sequence
from uuid import uuid4

from . import filters, vector_validator
from .contracts import (
    Constraints, DataFieldRecord, FieldScope, FunnelRun, FunnelStage,
    Rejection, ScreenResult, StageOutput, Survival,
)
from .errors import (
    B6Error, Cancelled, CatalogueUnavailable, CategoryDisabled, DeterminismViolation,
    FieldNotInSnapshot, FunnelRunFailed, PreregistrationNotFrozen, RunInFlight,
    ThresholdsNotPreregistered,
)
from .field_store import FieldStore
from .reason_codes import ReasonCode
from .snapshot import content_hash, fp6, snapshot_hash, stage_hash, text_hash
from .snapshot import run_hash as compute_run_hash

#: Stage 7's number. B6.md §3 is the canonical order: six deterministic stages, then the
#: model. (B6_EXPANDED §9.9 calls the model stage "stage 6"; the two documents disagree
#: only in numbering, and the implemented order is B6.md's.)
MODEL_STAGE = 7

#: How many candidates stage 6 keeps when the preregistration names no cutoff (§30.1's
#: "~200 candidates"). A cutoff of 0 is legitimate and is not overridden.
DEFAULT_RETRIEVAL_CUTOFF = 200
DEFAULT_SHORTLIST_TARGET = 15
DEFAULT_MAX_CATEGORIES = 2

FROZEN_STATE = "FROZEN"

STATUS_RUNNING = "RUNNING"
STATUS_COMPLETE = "COMPLETE"
STATUS_PARTIAL = "PARTIAL"
STATUS_FAILED = "FAILED"
#: E-27's cancelled run. ``RUN_STATES`` has no ``CANCELLED`` member, so a cancelled run is
#: ``ABANDONED`` — the human-stopped terminal state — with ``partial_reason='CANCELLED'``.
STATUS_ABANDONED = "ABANDONED"

SKIPPED_MODEL = "SKIPPED_MODEL_UNAVAILABLE"

KIND_API = "DETERMINISTIC_API"
KIND_LOCAL = "DETERMINISTIC_LOCAL"
KIND_MODEL = "MODEL"


@dataclass(frozen=True, slots=True)
class StagePlan:
    """One row of B6.md §3's table: the stage's number, name and cost class."""

    stage: int
    name: str
    kind: str


#: B6.md §3, in order. The names are the ones ``explain()`` and the UI render, so they are
#: fixed here rather than spelled at each call site.
STAGE_PLANS: tuple[StagePlan, ...] = (
    StagePlan(1, "availability", KIND_API),
    StagePlan(2, "genius_tier", KIND_LOCAL),
    StagePlan(3, "type", KIND_LOCAL),
    StagePlan(4, "coverage", KIND_API),
    StagePlan(5, "pyramid_category", KIND_API),
    StagePlan(6, "ranked_retrieval", KIND_LOCAL),
    StagePlan(MODEL_STAGE, "semantic_screen", KIND_MODEL),
)

DETERMINISTIC_PLANS: tuple[StagePlan, ...] = STAGE_PLANS[:-1]


@dataclass(frozen=True, slots=True)
class FunnelConfig:
    """Every threshold one run uses, all of it read from a frozen preregistration.

    ``None`` is load-bearing in three places and means the same thing each time — *the
    preregistration did not say*:

    * ``coverage_min=None`` → stage 4 applies no threshold and annotates every field
      ``COVERAGE_UNKNOWN`` (§30.6). The operator's fix is to fork the prereg in B5 with a
      threshold, not to type a number into B6.
    * ``tier=None`` → stage 2 is a pass-through. Screening against an empty tier name would
      reject every field that *has* tier metadata, which is the opposite of the truth.
    * ``target_bucket=None`` → stage 5 rejects nobody for being in the wrong bucket.
    """

    preregistration_id: str
    hypothesis_version_id: str = ""
    family_id: str | None = None
    tier: str | None = None
    coverage_min: float | None = None
    max_categories: int = DEFAULT_MAX_CATEGORIES
    target_bucket: str | None = None
    retrieval_cutoff: int | None = DEFAULT_RETRIEVAL_CUTOFF
    retrieval_seed: int = 0
    shortlist_target: int = DEFAULT_SHORTLIST_TARGET
    max_candidates_per_call: int = 40
    max_batches_per_run: int = 4
    hypothesis_text: str = ""
    rule_book_version: str = ""
    schema_version: int = 1

    @property
    def config_hash(self) -> str:
        """The thresholds' identity, for ``run_hash``.

        The hypothesis text is excluded on purpose: ``run_hash`` already covers it as
        ``hypothesis_text_hash``, and hashing it twice would make the two components
        indistinguishable when one of them changes.
        """
        return content_hash({
            "tier": self.tier,
            "coverage_min": self.coverage_min,
            "max_categories": int(self.max_categories),
            "target_bucket": self.target_bucket,
            "retrieval_cutoff": self.retrieval_cutoff,
            "retrieval_seed": int(self.retrieval_seed),
            "shortlist_target": int(self.shortlist_target),
            "max_candidates_per_call": int(self.max_candidates_per_call),
            "max_batches_per_run": int(self.max_batches_per_run),
        })

    @property
    def constraints(self) -> Constraints:
        """What stage 7 is told. Every value here originated in the preregistration."""
        return Constraints(
            max_candidates_per_call=int(self.max_candidates_per_call),
            max_batches_per_run=int(self.max_batches_per_run),
            shortlist_target=int(self.shortlist_target),
            target_bucket=self.target_bucket,
            max_categories=int(self.max_categories),
            coverage_threshold=self.coverage_min,
            hypothesis_version_id=str(self.hypothesis_version_id),
        )


#: Where each threshold lives in a preregistration's frozen ``fields`` mapping. B5's
#: ``FROZEN_FIELDS`` names ``target_pyramid_bucket`` but not the coverage or category
#: numbers, so those are read optionally — absent means "not preregistered", never a
#: default (§30.6).
PREREG_KEYS: Mapping[str, tuple[str, ...]] = {
    "coverage_min": ("coverage_min", "coverage_threshold", "min_coverage"),
    "max_categories": ("max_categories", "max_pyramid_categories"),
    "target_bucket": ("target_pyramid_bucket", "target_bucket"),
    "tier": ("genius_tier", "tier", "target_tier"),
    "retrieval_cutoff": ("retrieval_cutoff", "candidate_cutoff"),
    "retrieval_seed": ("retrieval_seed", "seed"),
    "shortlist_target": ("shortlist_target",),
    "hypothesis_text": ("hypothesis_text", "hypothesis"),
    "max_candidates_per_call": ("max_candidates_per_call",),
    "max_batches_per_run": ("max_batches_per_run",),
}


def _first(fields: Mapping[str, Any], names: Sequence[str]) -> Any:
    for name in names:
        if name in fields and fields[name] not in (None, ""):
            return fields[name]
    return None


def config_from_prereg(
    record: Any, *, rule_book_version: str = "", require_frozen: bool = True,
    hypothesis_text: str | None = None,
) -> FunnelConfig:
    """Read a run's thresholds out of a B5 record, refusing anything not frozen.

    ``require_frozen=False`` exists for :meth:`Funnel.replay` alone: E-30 lets a prereg be
    forked mid-run, so by the time a completed run is replayed its prereg may be
    ``SUPERSEDED``. Replaying the run that actually happened is still legitimate; *starting*
    a new one against a superseded prereg is not.
    """
    state = str(getattr(record, "state", "") or "")
    if require_frozen and state != FROZEN_STATE:
        raise PreregistrationNotFrozen(
            f"preregistration is {state or 'unknown'}, not {FROZEN_STATE}",
            preregistration_state=state or "UNKNOWN",
        )
    fields: Mapping[str, Any] = dict(getattr(record, "fields", {}) or {})
    coverage = _first(fields, PREREG_KEYS["coverage_min"])
    cutoff = _first(fields, PREREG_KEYS["retrieval_cutoff"])
    text = hypothesis_text if hypothesis_text is not None else _first(fields, PREREG_KEYS["hypothesis_text"])
    return FunnelConfig(
        preregistration_id=str(getattr(record, "preregistration_id", "")),
        hypothesis_version_id=str(getattr(record, "hypothesis_version_id", "") or ""),
        family_id=getattr(record, "family_id", None) or None,
        tier=_none_or_str(_first(fields, PREREG_KEYS["tier"])),
        coverage_min=None if coverage is None else float(coverage),
        max_categories=int(_first(fields, PREREG_KEYS["max_categories"]) or DEFAULT_MAX_CATEGORIES),
        target_bucket=_none_or_str(_first(fields, PREREG_KEYS["target_bucket"])),
        retrieval_cutoff=DEFAULT_RETRIEVAL_CUTOFF if cutoff is None else int(cutoff),
        retrieval_seed=int(_first(fields, PREREG_KEYS["retrieval_seed"]) or 0),
        shortlist_target=int(_first(fields, PREREG_KEYS["shortlist_target"]) or DEFAULT_SHORTLIST_TARGET),
        max_candidates_per_call=int(
            _first(fields, PREREG_KEYS["max_candidates_per_call"]) or Constraints().max_candidates_per_call
        ),
        max_batches_per_run=int(
            _first(fields, PREREG_KEYS["max_batches_per_run"]) or Constraints().max_batches_per_run
        ),
        hypothesis_text="" if text is None else str(text),
        rule_book_version=str(rule_book_version),
    )


def _none_or_str(value: Any) -> str | None:
    return None if value in (None, "") else str(value)


def _config_differences(expected: FunnelConfig, supplied: FunnelConfig) -> tuple[str, ...]:
    """Which thresholds disagree, named rather than dumped.

    The names alone localise the fault, and a caller that wants the numbers has both configs
    in hand. ``hypothesis_text`` is reported as a name only for the same reason the hash
    excludes it: it is free text from a researcher and does not belong in an error string.
    """
    differing: list[str] = []
    for field in dataclass_fields(expected):
        if getattr(expected, field.name) != getattr(supplied, field.name, None):
            differing.append(field.name)
    return tuple(differing)


def _record_differences(stored: Any, supplied: Any) -> tuple[str, ...]:
    """Which parts of a caller-supplied preregistration disagree with the stored row.

    Only the three attributes a run's legitimacy rests on: which prereg it is, whether that
    prereg is frozen, and the thresholds it froze. An absent stored row is the strongest
    difference there is — a record for a preregistration that does not exist is a record
    somebody made up.
    """
    if stored is None:
        return ("preregistration_id",)
    differing: list[str] = []
    for name in ("preregistration_id", "state"):
        if str(getattr(stored, name, "") or "") != str(getattr(supplied, name, "") or ""):
            differing.append(name)
    if dict(getattr(stored, "fields", {}) or {}) != dict(getattr(supplied, "fields", {}) or {}):
        differing.append("fields")
    return tuple(differing)


def _passthrough(fields: Sequence[DataFieldRecord]) -> StageOutput:
    """A stage the preregistration did not configure: everyone through, nobody blamed.

    The hash is still taken, over an unchanged set, so a replay of a pass-through stage is
    compared like any other rather than skipped — and so a *later* prereg that does
    configure the stage produces a visibly different hash instead of a silent difference.
    """
    ids = [field.field_id for field in fields]
    return StageOutput(
        survivors=tuple(fields), rejections=(), deterministic_hash=stage_hash(ids, ids),
    )


def _stage_iter(
    fields: Sequence[DataFieldRecord],
    *,
    scope: FieldScope,
    config: FunnelConfig,
    disabled_categories: frozenset[str] = frozenset(),
    availability_table: Mapping[str, Iterable[str]] | None = None,
    scorer: object | None = None,
) -> Iterable[tuple[StagePlan, StageOutput]]:
    """Stages 1–6, one at a time, so a caller can stop between them (E-27).

    Pure: it reads no clock, opens no connection and calls no model. Everything variable
    arrives as an argument, which is what lets :meth:`Funnel.replay` re-run it years later
    and compare hashes instead of trusting the ones on file.

    Two stages become pass-throughs when the preregistration is silent, and for the same
    reason in both cases — acting on a number nobody preregistered would make the funnel's
    output depend on B6 rather than on B5:

    * ``tier is None``: screening against an empty tier name would mark every field that
      *has* tier metadata ``UNAVAILABLE`` (see ``tier_availability.availability``), which
      inverts the truth.
    * an empty hypothesis text: ``lexical_score`` scores every field 0.0, so a cutoff would
      keep whichever fields the tiebreaker happened to favour. Deterministic, but arbitrary
      — and an arbitrary 200 fields presented as "the most relevant" is worse than a full
      candidate set that later makes the run ``PARTIAL`` at the batch cap.
    """
    current = tuple(fields)
    for plan in DETERMINISTIC_PLANS:
        if plan.stage == 1:
            output = filters.stage1_availability(
                current, scope=scope, disabled_categories=disabled_categories,
            )
        elif plan.stage == 2:
            output = (
                _passthrough(current) if config.tier is None
                else filters.stage2_tier(
                    current, tier=config.tier, availability_table=availability_table,
                )
            )
        elif plan.stage == 3:
            output = filters.stage3_type(current)
        elif plan.stage == 4:
            output = filters.stage4_coverage(current, threshold=config.coverage_min)
        elif plan.stage == 5:
            output = filters.stage5_pyramid(
                current, target_bucket=config.target_bucket,
                max_categories=config.max_categories,
            )
        else:
            if not config.hypothesis_text.strip() or config.retrieval_cutoff is None:
                cutoff = len(current)
            else:
                cutoff = int(config.retrieval_cutoff)
            output = filters.stage6_retrieval(
                current, hypothesis_text=config.hypothesis_text, seed=config.retrieval_seed,
                cutoff=cutoff, scorer=scorer,
            )
        yield plan, output
        current = output.survivors


def deterministic_stages(
    fields: Sequence[DataFieldRecord],
    *,
    scope: FieldScope,
    config: FunnelConfig,
    disabled_categories: frozenset[str] = frozenset(),
    availability_table: Mapping[str, Iterable[str]] | None = None,
    scorer: object | None = None,
) -> tuple[tuple[StagePlan, StageOutput], ...]:
    """All six deterministic stages at once — the whole funnel minus the model.

    Exposed separately from :class:`Funnel` because it is the part that is reproducible:
    tests, ``replay`` and any future dry-run surface can call it without a database, a
    clock or a model client.
    """
    return tuple(_stage_iter(
        fields, scope=scope, config=config, disabled_categories=disabled_categories,
        availability_table=availability_table, scorer=scorer,
    ))


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Funnel:
    """Stages 1–7 against one pinned snapshot, recorded so the answer can be defended.

    The collaborators are all injected because each one is a boundary this module is not
    allowed to cross by itself: ``screener`` owns the model call and ``fld_screen_result``,
    ``preregistrations`` owns the thresholds, ``usage_monitor`` owns the category
    kill-switch, and ``store`` owns everything durable. A ``Funnel`` with none of them
    still type-checks and refuses to run, which is the intended failure — an unconfigured
    funnel must not fall back to defaults of its own.
    """

    def __init__(
        self,
        catalogue: Any,
        *,
        store: FieldStore,
        screener: Any = None,
        preregistrations: Any = None,
        usage_monitor: Any = None,
        clock: Callable[[], str] | None = None,
        on_event: Callable[[str, Mapping[str, Any]], None] | None = None,
        profile_version: str = "",
        rule_book_version: str = "",
        model_name: str | None = None,
        availability_table: Mapping[str, Iterable[str]] | None = None,
        scorer: object | None = None,
    ) -> None:
        self.catalogue = catalogue
        self.store = store
        self.screener = screener
        self.preregistrations = preregistrations
        self.usage_monitor = usage_monitor
        self.profile_version = str(profile_version)
        self.rule_book_version = str(rule_book_version)
        self.model_name = model_name
        self.availability_table = availability_table
        self.scorer = scorer
        self._clock = clock
        self._on_event = on_event

    # -- small services ----------------------------------------------------

    def _now(self) -> str:
        return _utc_now() if self._clock is None else str(self._clock())

    def _emit(self, name: str, payload: Mapping[str, Any]) -> None:
        if self._on_event is not None:
            self._on_event(name, dict(payload))

    def _announce(self, run_id: str, stage: FunnelStage) -> None:
        """B6_EXPANDED §10's per-stage and per-rejection events, in stage order.

        These are emitted **after** ``record_stage`` returns, never before: an event that
        announced a rejection the database had not accepted would be an audit channel
        disagreeing with the audit record. The loop is skipped entirely when nobody is
        listening, because ``FIELD_REJECTED`` is per-field and stage 1 can reject tens of
        thousands of them.
        """
        if self._on_event is None:
            return
        self._emit("FUNNEL_STAGE_COMPLETED", {
            "run_id": run_id, "stage": stage.stage, "name": stage.name,
            "input_count": stage.input_count, "output_count": stage.output_count,
            "deterministic_hash": stage.deterministic_hash,
        })
        for item in stage.rejections:
            self._emit("FIELD_REJECTED", {
                "run_id": run_id, "field_id": item.field_id, "stage": item.stage,
                "reason_code": item.reason_code.value, "citation": item.citation,
            })
        for note in stage.annotations:
            if note.reason_code is ReasonCode.VECTOR_REQUIRES_REDUCTION:
                # §5's guaranteed-error class: the field survives, and the event is the
                # standing warning that an expression using it needs a ``vec_*`` wrapper.
                self._emit("VECTOR_REDUCTION_MISSING", {
                    "run_id": run_id, "field_id": note.field_id,
                    "required_wrapper": "vec_*", "citation": note.citation,
                })

    def _announce_hazards(self, run_id: str, survivors: Sequence[DataFieldRecord]) -> None:
        """§5.1's turnover bands, for the fields that actually reached the shortlist gate.

        Only ``LOW`` and ``HIGH`` are announced. ``UNKNOWN`` means the platform reported no
        turnover at all, which is the ordinary case for most of the catalogue and is carried
        by the survivor record itself; raising it as a hazard event would drown the two
        readings a human can act on.
        """
        if self._on_event is None:
            return
        for field in survivors:
            hazard = vector_validator.turnover_hazard(field)
            if hazard is None or hazard.kind == "UNKNOWN":
                continue
            self._emit("TURNOVER_HAZARD_FLAGGED", {
                "run_id": run_id, "field_id": hazard.field_id, "band": list(hazard.band or ()),
                "observed": hazard.observed, "remedy": list(hazard.remedy),
                "citation": hazard.citation,
            })

    def in_flight(self) -> dict[str, str]:
        """Which preregistrations hold a ``RUNNING`` run, **read from the database**.

        §24 step 8 says the in-flight guard is rebuilt from the store at startup. Keeping it
        only in memory would let a restart start a second concurrent run for a
        preregistration whose first run is still open, so there is no in-memory copy to get
        out of date: F-20's check is a query.
        """
        return {
            str(row["preregistration_id"]): str(row["run_id"])
            for row in self.store.run_rows(status=STATUS_RUNNING)
        }

    def _guard_cancel(self, cancelled: Callable[[], bool] | None, run_id: str) -> None:
        if cancelled is not None and bool(cancelled()):
            raise Cancelled("the operator stopped this run", run_id=str(run_id))

    def _stored_prereg(self, prereg_id: str) -> Any | None:
        """The preregistration on file, or ``None`` — never a ``KeyError``.

        B5's ``PreregistrationStore.get`` raises ``KeyError`` for an id it does not hold. A
        bare ``KeyError`` escaping a B6 entry point violates §19 rule 1 (every refusal is a
        typed B6 error with a reason code), and it reaches a UI as a traceback rather than as
        ``PREREGISTRATION_NOT_FROZEN``. Absence is turned into ``None`` here so the caller can
        say what it means.
        """
        if self.preregistrations is None:
            return None
        try:
            return self.preregistrations.get(str(prereg_id))
        except KeyError:
            return None

    def _config_for(
        self, prereg_id: str, *, record: Any = None, config: FunnelConfig | None = None,
        hypothesis_text: str | None = None, require_frozen: bool = True,
    ) -> tuple[Any, FunnelConfig]:
        """The record and the thresholds, in that order — neither is optional.

        A run without a record cannot happen even when the caller supplies a ready-made
        ``config``: the frozen check lives in :func:`config_from_prereg`, and skipping the
        record to skip the check is exactly the bypass §9.2 forbids.

        A supplied ``config`` is checked *against* the record rather than used in place of the
        derived one, and a supplied ``record`` is checked against the stored one. Those are the
        §35.1 adversarial pass's third finding: the frozen check passing says nothing about
        where the numbers came from, and a caller that kept a ``FROZEN`` prereg while passing
        ``coverage_min=0.0`` got a ``COMPLETE`` run, zero rejections, and the untouched
        preregistration's id on the run row. Both parameters are kept rather than removed
        because supplying what you already read is legitimate and cheaper; supplying something
        *different* is the thing that must refuse.
        """
        if self.preregistrations is not None:
            stored = self._stored_prereg(prereg_id)
            if record is None:
                record = stored
            else:
                differing = _record_differences(stored, record)
                if differing:
                    raise ThresholdsNotPreregistered(
                        "the supplied preregistration is not the one on file",
                        reason_code=ReasonCode.THRESHOLDS_NOT_PREREGISTERED.value,
                        preregistration_id=str(prereg_id),
                        differing=", ".join(differing),
                    )
        if record is None:
            raise PreregistrationNotFrozen(
                "no preregistration to run against", preregistration_id=str(prereg_id),
            )
        derived = config_from_prereg(
            record, rule_book_version=self.rule_book_version,
            require_frozen=require_frozen, hypothesis_text=hypothesis_text,
        )
        if config is None or config == derived:
            return record, derived
        raise ThresholdsNotPreregistered(
            "the supplied thresholds are not the ones this preregistration froze",
            reason_code=ReasonCode.THRESHOLDS_NOT_PREREGISTERED.value,
            preregistration_id=str(getattr(record, "preregistration_id", "") or prereg_id),
            differing=", ".join(_config_differences(derived, config)),
        )

    def _snapshot(self, snapshot_id: str) -> Any:
        snapshot = self.catalogue.snapshot_record(str(snapshot_id))
        if str(snapshot.status) == "UNAVAILABLE":
            raise CatalogueUnavailable(
                "the pinned snapshot is UNAVAILABLE", snapshot_id=str(snapshot_id),
            )
        return snapshot

    def _disabled_categories(self, scope: FieldScope) -> frozenset[str]:
        """Stage 1's kill-switch input, asked for at the top of the run and then frozen.

        Re-reading it per stage would let a category disabled halfway through a run reject
        fields at stage 5 that stage 1 admitted — the same run applying two different rules.
        A replay reconstructs this set from the stage-1 rejections for the same reason.
        """
        if self.usage_monitor is None:
            return frozenset()
        return frozenset(
            str(name) for name in self.usage_monitor.disabled_categories(region=str(scope.region))
        )

    # -- the run -----------------------------------------------------------

    def run(
        self,
        *,
        snapshot_id: str,
        scope: FieldScope,
        prereg_id: str,
        budget: Any = None,
        cancelled: Callable[[], bool] | None = None,
        config: FunnelConfig | None = None,
        prereg_record: Any = None,
        run_id: str | None = None,
        hypothesis_text: str | None = None,
        disabled_categories: Iterable[str] | None = None,
    ) -> FunnelRun:
        """One funnel, start to finish, durable at every stage boundary.

        ``budget`` is accepted because §9.9 names it, and deliberately not spent: every
        stage reads the **pinned snapshot**, so the requests were billed to the snapshot row
        when the catalogue swept, and charging them again here would double-count the same
        HTTP traffic. The run's ``request_count`` is therefore 0, which is the truth about
        what this call cost.

        The order of the first three steps is not arbitrary. The preregistration is read
        first because a run against unfrozen thresholds must not even take the in-flight
        slot; the in-flight check comes next because F-20 is about *starting*; the snapshot
        is read last because it is the only step that can be expensive.
        """
        started = self._now()
        record, config = self._config_for(
            prereg_id, record=prereg_record, config=config, hypothesis_text=hypothesis_text,
        )
        preregistration_id = str(getattr(record, "preregistration_id", "") or prereg_id)
        held = self.in_flight().get(preregistration_id)
        if held is not None:
            raise RunInFlight(
                "a funnel run for this preregistration is already RUNNING",
                preregistration_id=preregistration_id, run_id=held,
            )
        snapshot = self._snapshot(snapshot_id)
        fields = self.catalogue.all_fields(str(snapshot_id))
        digest = str(snapshot.snapshot_hash or "") or snapshot_hash(fields)
        identity = compute_run_hash(
            digest, config.rule_book_version, text_hash(config.hypothesis_text),
            config.config_hash,
        )
        disabled = (
            self._disabled_categories(scope) if disabled_categories is None
            else frozenset(str(name) for name in disabled_categories)
        )
        run_id = str(run_id or f"fr_{fp6(identity)}_{uuid4().hex[:10]}")
        self.store.insert_run(
            run_id=run_id, hypothesis_version_id=config.hypothesis_version_id,
            family_id=config.family_id, snapshot_id=str(snapshot_id),
            preregistration_id=preregistration_id, started_at=started,
            rule_book_version=config.rule_book_version,
            profile_version=self.profile_version or str(snapshot.profile_version or ""),
        )
        self._emit("FUNNEL_RUN_STARTED", {
            "run_id": run_id, "snapshot_id": str(snapshot_id),
            "preregistration_id": preregistration_id, "field_count": len(fields),
            "run_hash_fp6": fp6(identity),
        })
        return self._execute(
            fields, run_id=run_id, scope=scope, config=config, snapshot=snapshot,
            disabled=disabled, identity=identity, cancelled=cancelled,
        )

    def _execute(
        self,
        fields: Sequence[DataFieldRecord],
        *,
        run_id: str,
        scope: FieldScope,
        config: FunnelConfig,
        snapshot: Any,
        disabled: frozenset[str],
        identity: str,
        cancelled: Callable[[], bool] | None,
    ) -> FunnelRun:
        """The stages, with the run closed exactly once on every path out of here.

        Every exit closes the run because an open ``RUNNING`` row is not a neutral state: it
        holds the F-20 slot for its preregistration, so a run that raised without closing
        would lock out every later run until §24's reconciliation swept it.
        """
        stages: list[FunnelStage] = []
        survivors: tuple[DataFieldRecord, ...] = tuple(fields)
        refusal: B6Error | None = None
        try:
            survivors, incoming = self._deterministic(
                fields, run_id=run_id, scope=scope, config=config, snapshot=snapshot,
                disabled=disabled, cancelled=cancelled, stages=stages,
            )
            result, screen_stage = self._screen(
                survivors, run_id=run_id, config=config, snapshot=snapshot,
                cancelled=cancelled, incoming=incoming,
            )
            stages.append(screen_stage)
            rejected = {item.field_id for item in screen_stage.rejections}
            shortlist = tuple(
                field.field_id for field in survivors if field.field_id not in rejected
            )
            self._assert_no_disabled_category(shortlist, survivors, disabled, scope)
            status, reason = self._verdict(snapshot, config, len(survivors))
            self.store.finish_run(
                run_id=run_id, status=status, finished_at=self._now(),
                stage_count=len(stages), final_shortlist=shortlist, request_count=0,
                model_name=(result.model_name or None) if result is not None else None,
                model_hash=(result.prompt_hash or None) if result is not None else None,
                partial_reason=reason, run_hash=identity, determinism_hash=identity,
            )
        except Cancelled:
            # E-27: the stage rows already written stay, and no ``run_hash`` is stamped.
            self._close(run_id, status=STATUS_ABANDONED, reason="CANCELLED",
                        stage_count=len(stages))
            self._emit("FUNNEL_RUN_CANCELLED", {"run_id": run_id, "stages_written": len(stages)})
            raise
        except B6Error as failure:
            self._close(run_id, status=STATUS_FAILED, reason=failure.reason_code,
                        stage_count=len(stages))
            self._emit("FUNNEL_RUN_FAILED", {
                "run_id": run_id, "reason_code": failure.reason_code,
                "stages_written": len(stages),
            })
            raise
        except Exception as failure:
            self._close(run_id, status=STATUS_FAILED, reason="RUN_ERROR",
                        stage_count=len(stages))
            self._emit("FUNNEL_RUN_FAILED", {
                "run_id": run_id, "reason_code": "RUN_ERROR",
                "stages_written": len(stages), "failure_type": type(failure).__name__,
            })
            # §19 rule 3, SEC-05/07/18. A stage or a model client that raises its own
            # exception has never been through ``scrub``: the §35.1 pass got a session token
            # out of here by having the model client name it in a ``RuntimeError``, while the
            # event above and the ``fld_funnel_run`` row stayed clean. Re-raising the original
            # is what leaked it, so it does not leave this frame — and none of its text is
            # carried either, for the reason ``FieldCatalogue.snapshot`` states: a scrubber
            # removes what it can name, and a response body is not nameable.
            refusal = FunnelRunFailed(
                "the funnel run failed",
                reason_code="RUN_ERROR", failure_type=type(failure).__name__,
            )
        if refusal is not None:
            # Raised outside the handler, as in ``FieldCatalogue.snapshot``: ``from None``
            # hides the original from a rendered traceback but leaves ``__context__`` holding
            # it, and an unscrubbed message reachable by attribute is still reachable.
            raise refusal
        self._emit("FUNNEL_RUN_COMPLETED", {
            "run_id": run_id, "status": status, "shortlist_size": len(shortlist),
            "survivor_count": len(shortlist), "partial_reason": reason,
            "run_hash_fp6": fp6(identity),
            "stage_hashes": [item.deterministic_hash for item in stages],
        })
        return self.load(run_id)

    def _deterministic(
        self,
        fields: Sequence[DataFieldRecord],
        *,
        run_id: str,
        scope: FieldScope,
        config: FunnelConfig,
        snapshot: Any,
        disabled: frozenset[str],
        cancelled: Callable[[], bool] | None,
        stages: list[FunnelStage],
    ) -> tuple[tuple[DataFieldRecord, ...], int]:
        """Stages 1–6, each written with its rejections in one transaction.

        The cancellation check sits **before** each ``next()``, which is the stage barrier
        §23.1 describes: stopping here leaves the database holding whole stages only, never a
        stage whose ``rejection_count`` outnumbers its rejection rows.
        """
        survivors = tuple(fields)
        incoming = len(fields)
        iterator = iter(_stage_iter(
            fields, scope=scope, config=config, disabled_categories=disabled,
            availability_table=self.availability_table, scorer=self.scorer,
        ))
        while True:
            self._guard_cancel(cancelled, run_id)
            begun = perf_counter()
            try:
                plan, output = next(iterator)
            except StopIteration:
                break
            stage = FunnelStage(
                stage=plan.stage, name=plan.name, kind=plan.kind, input_count=incoming,
                output_count=len(output.survivors), rejections=output.rejections,
                duration_ms=int((perf_counter() - begun) * 1000),
                source=(str(snapshot.source) if plan.kind == KIND_API else "LOCAL"),
                snapshot_id=str(snapshot.snapshot_id), request_count=0,
                rejection_count=len(output.rejections),
                deterministic_hash=output.deterministic_hash, annotations=output.annotations,
            )
            self.store.record_stage(run_id=run_id, stage=stage, rejections=output.rejections)
            stages.append(stage)
            self._announce(run_id, stage)
            survivors = output.survivors
            incoming = len(survivors)
        self._announce_hazards(run_id, survivors)
        return survivors, incoming

    def _screen(
        self,
        candidates: Sequence[DataFieldRecord],
        *,
        run_id: str,
        config: FunnelConfig,
        snapshot: Any,
        cancelled: Callable[[], bool] | None,
        incoming: int,
    ) -> tuple[ScreenResult | None, FunnelStage]:
        """Stage 7, through ``semantic_screener`` — the only model call in the funnel.

        §3.1 forbids this module from calling a model, so the screener owns both the call and
        ``fld_screen_result``. What stays here is the decision E-28 turns on: the result is
        obtained with ``persist=False``, the cancellation flag is read, and only then is the
        screener asked to record it. A model answer that arrived after the human said stop is
        therefore dropped without a row, while an uncancelled run stores exactly one.

        The model's verdicts are also written into ``fld_rejection`` at stage 7. That table
        belongs to the funnel, and without those rows ``explain()`` could not say why a field
        that reached the shortlist gate did not clear it — test 71's partition would have a
        hole exactly where the interesting answers are.
        """
        plan = STAGE_PLANS[-1]
        if self.screener is None:
            # §20.1 / F-15: no model is a *stage* outcome, never a shortlist of zero.
            stage = FunnelStage(
                stage=plan.stage, name=plan.name, kind=plan.kind, input_count=incoming,
                output_count=len(candidates), rejections=(), duration_ms=0,
                source=SKIPPED_MODEL, snapshot_id=str(snapshot.snapshot_id),
                request_count=0, rejection_count=0, deterministic_hash="",
            )
            self.store.record_stage(run_id=run_id, stage=stage)
            self._emit("FUNNEL_SCREEN_SKIPPED", {
                "run_id": run_id, "reason_code": SKIPPED_MODEL,
                "survivors": len(candidates),
            })
            self._announce(run_id, stage)
            return None, stage
        begun = perf_counter()
        result = self.screener.screen_all(
            candidates=candidates, hypothesis_wrapped=config.hypothesis_text,
            constraints=config.constraints, snapshot_id=str(snapshot.snapshot_id),
            run_id=run_id, model_name=self.model_name, persist=False,
        )
        elapsed = int((perf_counter() - begun) * 1000)
        self._guard_cancel(cancelled, run_id)
        self.screener.record(result, run_id=run_id)
        rejections = tuple(
            Rejection(
                item.field_id, plan.stage, item.reason_code, item.reason_code.citation,
                item.why, str(snapshot.snapshot_id),
            )
            for item in result.rejected
        )
        stage = FunnelStage(
            stage=plan.stage, name=plan.name, kind=plan.kind, input_count=incoming,
            output_count=max(0, len(candidates) - len(rejections)), rejections=rejections,
            duration_ms=elapsed, source=str(result.status),
            snapshot_id=str(snapshot.snapshot_id), request_count=1,
            rejection_count=len(rejections), deterministic_hash="",
        )
        self.store.record_stage(run_id=run_id, stage=stage, rejections=rejections)
        self._announce(run_id, stage)
        return result, stage

    # -- verdicts and closure ----------------------------------------------

    def _verdict(
        self, snapshot: Any, config: FunnelConfig, candidate_count: int,
    ) -> tuple[str, str | None]:
        """§8.2's terminal state for a run that finished its stages.

        The screen's own status is deliberately **not** consulted. F-15 settles it: a model
        outage leaves the run ``COMPLETE`` with the *stage* marked
        ``SKIPPED_MODEL_UNAVAILABLE``, because the deterministic survivors are a real answer
        and downgrading the run would make an outage look like a data problem.

        A capped stage is different — the candidates past the batch cap were never looked at,
        so the run genuinely did less than it was asked to and says so.
        """
        status = str(snapshot.status)
        if status != "COMPLETE":
            return STATUS_PARTIAL, f"SNAPSHOT_{status}"
        if self.screener is not None and self._capped(candidate_count, config):
            return STATUS_PARTIAL, "SCREEN_BATCH_CAP_REACHED"
        return STATUS_COMPLETE, None

    @staticmethod
    def _capped(candidate_count: int, config: FunnelConfig) -> bool:
        """Whether stage 7 could not reach every candidate within its batch budget."""
        per_call = max(1, int(config.max_candidates_per_call))
        needed = -(-int(candidate_count) // per_call)
        return needed > max(0, int(config.max_batches_per_run))

    def _assert_no_disabled_category(
        self, shortlist: Sequence[str], survivors: Sequence[DataFieldRecord],
        disabled: frozenset[str], scope: FieldScope,
    ) -> None:
        """F-23: a disabled category in a shortlist fails the run.

        Stage 1 already removed those fields, so one reaching here means the funnel's own
        result contradicts the kill-switch — a bypassed stage, a hand-edited row, or a
        shortlist assembled from somewhere other than stage 6. None of those are safe to hand
        to a generator, and none should be repaired quietly: the run fails.
        """
        if not disabled:
            return
        by_id = {field.field_id: field for field in survivors}
        for field_id in shortlist:
            found = by_id.get(field_id)
            if found is None:
                continue
            if set(filters.field_categories(found)) & set(disabled):
                raise CategoryDisabled(
                    "a disabled category reached the final shortlist",
                    field_id=str(field_id), region=str(scope.region),
                )

    def _close(self, run_id: str, *, status: str, reason: str | None, stage_count: int) -> None:
        """Close a run that did not finish, without a ``run_hash`` (E-27).

        Guarded by a re-read: a run already terminal — reconciled by §24 while this call was
        in flight, say — must not be closed twice, and ``trg_run_no_reopen`` would refuse the
        UPDATE anyway. Reading first turns that into a no-op instead of an exception raised
        while another exception is already propagating.
        """
        row = self.store.run_row(str(run_id))
        if row is None or str(row["status"]) != STATUS_RUNNING:
            return
        self.store.finish_run(
            run_id=str(run_id), status=status, finished_at=self._now(),
            stage_count=int(stage_count), final_shortlist=(), partial_reason=reason,
        )

    # -- reading a run back ------------------------------------------------

    def load(self, run_id: str) -> FunnelRun:
        """The run as the database has it — never as local variables remember it."""
        row = self.store.run_row(str(run_id))
        if row is None:
            raise B6Error("no such run", reason_code="RUN_NOT_FOUND", run_id=str(run_id))
        return funnel_run_from_row(row)

    def stages(self, run_id: str) -> tuple[FunnelStage, ...]:
        """The stage table for one run, in stage order, for the UI and for ``explain``.

        Each stage carries the rejections that stage recorded. §3.1 makes
        ``FunnelStage.rejections`` the funnel view's display contract, so a stage read back
        with ``rejection_count=1`` and an empty tuple is exactly the reason-free rejection
        §3.1 calls a bug — the reasons are in ``fld_rejection``, and dropping them on the way
        out is indistinguishable to a caller from never having recorded them. One query for
        the whole run, grouped in memory, rather than one query per stage.
        """
        key = str(run_id)
        by_stage: dict[int, list[Rejection]] = {}
        for row in self.store.rejection_rows(key):
            by_stage.setdefault(int(row["stage"]), []).append(rejection_from_row(row))
        return tuple(
            funnel_stage_from_row(row, rejections=tuple(by_stage.get(int(row["stage"]), ())))
            for row in self.store.stage_rows(key)
        )

    def rejections(self, run_id: str) -> tuple[Rejection, ...]:
        return tuple(rejection_from_row(row) for row in self.store.rejection_rows(str(run_id)))

    def explain(self, field_id: str, run_id: str) -> tuple[Rejection, ...] | Survival:
        """Why this field is not in the shortlist — or the fact that it is.

        The two answers **partition** the snapshot (test 71): every pinned field either
        collected at least one rejection or survived every stage that ran. A field that
        matches neither is not an edge case to be smoothed over with an empty tuple — it
        means a stage dropped a field without recording a reason, so this raises
        ``FieldNotInSnapshot`` rather than inventing a third outcome.
        """
        run = self.load(run_id)
        found = tuple(
            rejection_from_row(row)
            for row in self.store.rejection_rows(str(run_id))
            if str(row["field_id"]) == str(field_id)
        )
        if found:
            return found
        if self.store.snapshot_field(run.snapshot_id, str(field_id)) is None:
            raise FieldNotInSnapshot(
                "field is not in the snapshot this run used",
                field_id=str(field_id), snapshot_id=run.snapshot_id,
            )
        return Survival(
            field_id=str(field_id), run_id=str(run_id),
            stages_passed=tuple(int(row["stage"]) for row in self.store.stage_rows(str(run_id))),
            in_final_shortlist=str(field_id) in run.final_shortlist,
        )

    # -- replay ------------------------------------------------------------

    def _quarantine(self, run_id: str, *, stage: int, stored: str, found: str) -> None:
        """F-21/E-16: report the divergence, never reconcile it.

        The stored hash is left exactly as it was. Overwriting it would destroy the only
        evidence that the two executions disagreed, and a funnel that silently agrees with
        its latest self cannot be audited at all. The hashes travel as ``fp6`` because
        ``B6Error.scrub`` redacts any opaque string of 40 characters or more — a full sha256
        in a detail would arrive at the UI as ``[redacted]``.
        """
        self._emit("FUNNEL_RUN_QUARANTINED", {
            "run_id": str(run_id), "stage": int(stage),
            "stored_hash_fp6": fp6(stored), "replayed_hash_fp6": fp6(found),
            "reason_code": DeterminismViolation.code,
        })
        raise DeterminismViolation(
            "replay produced a different hash from the recorded run",
            run_id=str(run_id), stage=str(stage),
            stored_hash_fp6=fp6(stored), replayed_hash_fp6=fp6(found),
        )

    def replay(
        self, run_id: str, *, hypothesis_text: str | None = None, scorer: object | None = None,
        prereg_record: Any = None,
    ) -> FunnelRun:
        """Re-execute stages 1–6 against the same snapshot and check every hash.

        Stage 7 is **not** re-called. A model is not a function of its prompt, so calling it
        again would produce a second opinion rather than a verification, and would spend a
        request to learn nothing about the run being replayed. Its answer is read back from
        ``fld_screen_result`` instead, and its absence is itself a finding.

        Three things are compared, in the order that localises a fault fastest: the snapshot's
        own hash (did the pinned rows change under us?), the run's identity hash (are we
        replaying with the same thresholds and hypothesis?), and then each stage. A mismatch
        at any of them raises rather than returning a run object, because a replay that cannot
        confirm the record has nothing to hand back.

        ``require_frozen=False`` on the preregistration read is E-30: the prereg may have been
        forked into a successor since, which leaves this record ``SUPERSEDED``. Replaying the
        run that actually happened stays legitimate; starting a new one against it does not.
        """
        row = self.store.run_row(str(run_id))
        if row is None:
            raise B6Error("no such run", reason_code="RUN_NOT_FOUND", run_id=str(run_id))
        snapshot_id = str(row["snapshot_id"])
        snapshot = self.catalogue.snapshot_record(snapshot_id)
        fields = self.catalogue.all_fields(snapshot_id)
        recomputed = snapshot_hash(fields)
        # ``snapshot_hash`` is the pin's *identity* and a pin that lost a content collision to a
        # pin of a different status gives that identity up (see ``complete_snapshot``), so it is
        # NULL for exactly the pins whose rows most want checking. ``content_hash`` is written on
        # every close and is the same digest, so falling back to it keeps drift detection alive
        # for a partial pin instead of silently skipping the comparison.
        snapshot_row = self.store.snapshot_row(snapshot_id) or {}
        stored_digest = str(snapshot.snapshot_hash or snapshot_row.get("content_hash") or "")

        if stored_digest and stored_digest != recomputed:
            self._quarantine(run_id, stage=0, stored=stored_digest, found=recomputed)
        record = prereg_record
        if record is None and self.preregistrations is not None:
            record = self.preregistrations.get(str(row["preregistration_id"]))
        if record is None:
            raise B6Error(
                "the run's preregistration is unavailable; there is nothing to replay against",
                reason_code="PREREGISTRATION_NOT_FROZEN",
                preregistration_id=str(row["preregistration_id"]),
            )
        config = config_from_prereg(
            record, rule_book_version=str(row["rule_book_version"] or ""),
            require_frozen=False, hypothesis_text=hypothesis_text,
        )
        return self._compare(
            run_id, row=row, snapshot=snapshot, fields=fields, config=config,
            digest=stored_digest or recomputed, scorer=scorer,
        )

    def _replayed_disabled_categories(self, run_id: str, fields: Sequence[DataFieldRecord]) -> frozenset[str]:
        """Stage 1's kill-switch input, reconstructed from what stage 1 actually rejected.

        Asking the usage monitor again would compare two different questions: the categories
        disabled *now* against a run that saw the categories disabled *then*. A category
        disabled after the run finished would make an honest run look like a determinism
        violation, which is the one thing this check must never do. The stage-1 rejection rows
        are the run's own record of the set it was given.
        """
        by_id = {field.field_id: field for field in fields}
        names: set[str] = set()
        for row in self.store.rejection_rows(str(run_id), stage=1):
            if str(row["reason_code"]) != ReasonCode.CATEGORY_DISABLED_IN_REGION.value:
                continue
            found = by_id.get(str(row["field_id"]))
            if found is not None:
                names.update(filters.field_categories(found))
        return frozenset(names)

    def _compare(
        self,
        run_id: str,
        *,
        row: Mapping[str, Any],
        snapshot: Any,
        fields: Sequence[DataFieldRecord],
        config: FunnelConfig,
        digest: str,
        scorer: object | None,
    ) -> FunnelRun:
        identity = compute_run_hash(
            digest, str(row["rule_book_version"] or ""), text_hash(config.hypothesis_text),
            config.config_hash,
        )
        witness = str(row["determinism_hash"] or row["run_hash"] or "")
        if witness and witness != identity:
            self._quarantine(run_id, stage=0, stored=witness, found=identity)
        disabled = self._replayed_disabled_categories(run_id, fields)
        stored_stages = {int(item["stage"]): item for item in self.store.stage_rows(str(run_id))}
        for plan, output in _stage_iter(
            fields, scope=snapshot.scope, config=config, disabled_categories=disabled,
            availability_table=self.availability_table,
            scorer=self.scorer if scorer is None else scorer,
        ):
            stored = stored_stages.get(plan.stage)
            if stored is None:
                # The run stopped before this stage (E-27's cancellation, or a failure).
                # There is no recorded hash to disagree with, so there is nothing to check.
                continue
            expected = str(stored["deterministic_hash"] or "")
            if expected and expected != output.deterministic_hash:
                self._quarantine(
                    run_id, stage=plan.stage, stored=expected, found=output.deterministic_hash,
                )
        self._emit("FUNNEL_RUN_REPLAYED", {
            "run_id": str(run_id), "stages_checked": len(stored_stages),
            "model_stage_reused": self.store.screen_result_row(str(run_id)) is not None,
        })
        return funnel_run_from_row(row)

    def replayed_screen(self, run_id: str) -> ScreenResult | None:
        """Stage 7's stored answer, for a replay that wants to inspect it.

        ``None`` means no row: either the model was never reached (F-15) or E-28 discarded an
        answer that arrived after cancellation. Both are legitimate, and neither is a reason
        to call the model now.
        """
        from ..scouts.semantic_screener import result_from_row

        row = self.store.screen_result_row(str(run_id))
        return None if row is None else result_from_row(row)


def funnel_run_from_row(row: Mapping[str, Any]) -> FunnelRun:
    """One ``fld_funnel_run`` row as the contract type callers are given.

    ``run_hash`` stays ``None`` when the column is: an unfinished run has no hash, and a
    repeat of an earlier identical run gave the unique column up to the first one (its
    agreement is recorded in ``determinism_hash``). Substituting a value here would make
    both of those look like something they are not.
    """
    shortlist = row["final_shortlist_json"]
    return FunnelRun(
        run_id=str(row["run_id"]),
        hypothesis_version_id=str(row["hypothesis_version_id"] or ""),
        family_id=_none_or_str(row["family_id"]),
        snapshot_id=str(row["snapshot_id"]),
        preregistration_id=str(row["preregistration_id"]),
        started_at=str(row["started_at"]),
        finished_at=_none_or_str(row["finished_at"]),
        status=str(row["status"]),
        stage_count=int(row["stage_count"] or 0),
        final_shortlist=tuple(str(item) for item in json.loads(shortlist or "[]")),
        run_hash=_none_or_str(row["run_hash"]),
        rule_book_version=str(row["rule_book_version"] or ""),
        profile_version=str(row["profile_version"] or ""),
        model_name=_none_or_str(row["model_name"]),
        model_hash=_none_or_str(row["model_hash"]),
        request_count=int(row["request_count"] or 0),
        partial_reason=_none_or_str(row["partial_reason"]),
    )


def funnel_stage_from_row(
    row: Mapping[str, Any], *, rejections: Sequence[Rejection] = (),
) -> FunnelStage:
    """One ``fld_funnel_stage`` row. ``annotations`` are absent by design — §7.1 gives the
    table no column for them, so they live only in the in-memory ``StageOutput`` and in what
    ``explain()`` renders from it."""
    return FunnelStage(
        stage=int(row["stage"]), name=str(row["name"]), kind=str(row["kind"]),
        input_count=int(row["input_count"] or 0), output_count=int(row["output_count"] or 0),
        rejections=tuple(rejections), duration_ms=int(row["duration_ms"] or 0),
        source=str(row["source"] or ""), snapshot_id=str(row["snapshot_id"] or ""),
        request_count=int(row["request_count"] or 0),
        rejection_count=int(row["rejection_count"] or 0),
        deterministic_hash=str(row["deterministic_hash"] or ""),
    )


def rejection_from_row(row: Mapping[str, Any]) -> Rejection:
    """One ``fld_rejection`` row, with its reason back in the enum.

    ``ReasonCode(...)`` rather than the raw string: §40 keeps reason codes typed everywhere,
    and a value that is no longer a member should raise here — at the boundary — rather than
    travel onward as a string that happens to look like a code.
    """
    return Rejection(
        field_id=str(row["field_id"]), stage=int(row["stage"]),
        reason_code=ReasonCode(str(row["reason_code"])),
        citation=_none_or_str(row["citation"]), detail=_none_or_str(row["detail"]),
        snapshot_id=str(row["snapshot_id"] or ""),
    )


__all__ = [
    "DEFAULT_MAX_CATEGORIES", "DEFAULT_RETRIEVAL_CUTOFF", "DEFAULT_SHORTLIST_TARGET",
    "DETERMINISTIC_PLANS", "FROZEN_STATE", "Funnel", "FunnelConfig", "KIND_API",
    "KIND_LOCAL", "KIND_MODEL", "MODEL_STAGE", "PREREG_KEYS", "SKIPPED_MODEL",
    "STAGE_PLANS", "STATUS_ABANDONED", "STATUS_COMPLETE", "STATUS_FAILED",
    "STATUS_PARTIAL", "STATUS_RUNNING", "StagePlan", "config_from_prereg",
    "deterministic_stages", "funnel_run_from_row", "funnel_stage_from_row",
    "rejection_from_row",
]














