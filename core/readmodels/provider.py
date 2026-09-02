"""The real `ReadModelProvider`: eighteen DTOs built from folded events, and nothing invented.

`B8.md`'s file list calls this row "**the real ReadModelProvider**", and `B8_EXPANDED.md` §3.1 gives
it one must-not — "change B2's protocol". So the protocol is not restated here, it is *read*:
:data:`PROTOCOL_METHODS` and :data:`PROTOCOL_RETURNS` are derived from
`core.contracts.read_models.ReadModelProvider` at import time, which means a method added to B2 makes
:func:`assert_contract` fail rather than quietly leaving a hole in the adapter.

**Two kinds of DTO, one seam.** Five of the eighteen are already produced from real state by the
parts that own that state — `core/entities/store.py` (`control_tower_dto`, `workspace_dto`),
`core/quartermaster/quartermaster.py` (`quartermaster_dto`) and `core/simulation/read_models.py`
(`simulation_campaign`, `evidence_packet`). §11.1 says "integration is substitution", so B8 composes
them instead of writing a second answer to the same question, and it composes them as **callables
handed in** — see :class:`ProviderSnapshot.delegates` — so this module imports no store and stays
pure. `readmodel_ledger` does the wiring. A delegate that is absent is
:class:`~.errors.ProviderContractBroken` at the moment it is needed, never an empty DTO: a screen
showing an empty Quartermaster because nobody connected one is R-8's failure with a nicer surface.

**The other thirteen are folded from `ReadModels`.** Every row a screen shows carries the four fields
§15 rule 4 asks for — the freshness word, the reason, the last-applied event id, the sequence — and
values are read through :meth:`~.contracts.AggregateState.value`, so an aggregate that is `STALE` or
`UNKNOWN` contributes *the word* and no number. That is the whole reason this file has no `or 0`
anywhere: R-8's zero is indistinguishable from a measured zero forever, and the place a fabricated
number gets created is a DTO field with a numeric default and a missing measurement.

**No clock.** `last_updated` is a field on the snapshot, not `datetime.now()`. The DTOs default it to
now via their own factory, which is why every one of them is constructed with it passed explicitly:
a provider that stamped its own time would make two calls with identical data produce different DTOs,
and §5.10's byte-for-byte property would stop at the adapter.

`mock_marker` is `""` on all eighteen. Real data is not mock data, and the fixture provider's marker
is what the UI keys its "NOT CONNECTED" banner off — the precedent is
`tests/test_quartermaster_completion.py` and `tests/test_b7_read_models.py`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from json import loads as _json_loads
from typing import Any, Callable, Mapping

from ..contracts.dtos import (
    READ_MODEL_DTOS, AlphaPortfolioDTO, AuditLogDTO, ChatReadModelDTO, ComplianceDTO,
    ControlTowerDTO, CouncilDTO, DatasetFunnelDTO, DTO, EvidencePacketDTO,
    ExperimentGraphDTO, FailureIntelligenceDTO, HypothesisWorkspaceDTO, Provenance,
    ProviderHealthDTO, PyramidStrategyDTO, QuartermasterDTO, ResearchFrontierDTO,
    SimulationCampaignDTO, SubmissionBoardDTO, SystemHealthDTO,
)
from ..contracts.read_models import ReadModelProvider
from ..worldquant.capability_profile import PROFILE_VERSION
from .contracts import FRESHNESS_STATES, UI_UNKNOWN, AggregateState, Freshness, ReadModels
from .errors import FabricatedNumber, ProviderContractBroken
from .projections import count_of

__all__ = [
    "AGGREGATE_FOR_DTO",
    "BOARD_CHECK_FIELDS",
    "COMPLIANCE_RULES",
    "DELEGATED_METHODS",
    "FOLD_FACTS",
    "HUMAN_BOUNDARY",
    "PROTOCOL_METHODS",
    "PROTOCOL_RETURNS",
    "ProviderSnapshot",
    "RealReadModelProvider",
    "assert_contract",
    "refuse_fabricated",
    "row_for",
    "rows_of_kind",
]

#: The platform's automation rules, with the file they come from. Transcribed rather than read at
#: runtime: this module opens no files (it is imported by a pure package), and a compliance screen
#: that showed fewer rules because a path was misconfigured would be worse than one that cannot be
#: reconfigured at all. The wording and the `source` match `gui/alphaforge_ui/fixtures.py` so the
#: screen reads identically before and after it is connected.
COMPLIANCE_RULES: tuple[Mapping[str, str], ...] = (
    {
        "severity": "CRITICAL",
        "rule": "DO NOT use automation as a source for generating Alpha ideas.",
        "source": "worldquant_knowledge/compliance/automation_rules.md",
    },
    {
        "severity": "REQUIRED",
        "rule": "DO use automation for cutting down the redundant task in your Alpha making "
                "process.",
        "source": "worldquant_knowledge/compliance/automation_rules.md",
    },
    {
        "severity": "REQUIRED",
        "rule": "DO ensure that Alphas make financial sense after automation.",
        "source": "worldquant_knowledge/compliance/automation_rules.md",
    },
    {
        "severity": "PLATFORM RULE",
        "rule": "Bounded sweeps; frozen testPeriod; no noise to reduce correlation; caps on "
                "conditional nesting and field count.",
        "source": "worldquant_knowledge/compliance/automation_rules.md",
    },
)

#: I4, in the sentence the UI already shows.
HUMAN_BOUNDARY = (
    "The human authors the hypothesis; automation does redundant work; economic sense is "
    "human-reviewed; submission stays a human click."
)

#: B2's eighteen method names, read off the protocol rather than retyped. §3.1's must-not for this
#: file is "change B2's protocol"; deriving the list is how a *silent* change becomes impossible —
#: an added method has no implementation here and :func:`assert_contract` says so by name.
PROTOCOL_METHODS: tuple[str, ...] = tuple(
    sorted(
        name for name, value in vars(ReadModelProvider).items()
        if callable(value) and not name.startswith("_")
    )
)

#: `method -> DTO class`, resolved from the protocol's own return annotations. B2 writes them as
#: strings (`from __future__ import annotations`), so they are looked up in `READ_MODEL_DTOS` — which
#: also means a protocol method returning something that is not a read-model DTO is caught here, at
#: import, instead of in a screen.
_DTO_BY_NAME: dict[str, type[DTO]] = {item.__name__: item for item in READ_MODEL_DTOS}
PROTOCOL_RETURNS: dict[str, type[DTO]] = {
    name: _DTO_BY_NAME[str(getattr(ReadModelProvider, name).__annotations__["return"])]
    for name in PROTOCOL_METHODS
}

if len(PROTOCOL_RETURNS) != len(PROTOCOL_METHODS):  # pragma: no cover - import-time guard
    raise ProviderContractBroken(
        "a protocol method returns something that is not a read-model DTO, so this adapter cannot "
        "know what to build for it",
        reason_code="PROTOCOL_RETURN_UNKNOWN",
    )

#: The five DTOs another part already produces from real state (§11.1, "integration is
#: substitution"), as `method -> the delegate key that must be supplied`. Kept as data so
#: :func:`assert_contract` can report a missing wiring by the name of the module that owns it.
DELEGATED_METHODS: Mapping[str, str] = {
    "control_tower": "control_tower",
    "workspace": "workspace",
    "simulation_campaign": "simulation_campaign",
    "quartermaster": "quartermaster",
    "evidence_packet": "evidence_packet",
}

#: Which aggregate kind each folded DTO reads, for the thirteen B8 builds itself. Written down
#: because the alternative is the mapping living implicitly in thirteen method bodies, where a screen
#: reading the wrong aggregate is a bug nobody can see by looking at one method.
AGGREGATE_FOR_DTO: Mapping[str, tuple[str, ...]] = {
    "council": ("candidate",),
    "submission_board": ("candidate", "checklist"),
    "experiment_graph": ("hypothesis_version", "candidate"),
    "research_frontier": ("hypothesis_version",),
    "pyramid_strategy": ("candidate",),
    "provider_health": ("credential_key",),
    "failure_intelligence": ("sentinel_target",),
    "system_health": ("sentinel_target",),
    "audit_log": ("decision",),
    "chat_read_model": ("ai_session",),
    "dataset_funnel": (),
    "alpha_portfolio": ("alpha", "submission_day"),
    "compliance": (),
}


def row_for(found: AggregateState) -> dict[str, Any]:
    """One aggregate as a UI row: §15 rule 4's four fields, plus its values *only if `FRESH`*.

    The freshness fields come first and are always present, so a row cannot be rendered without the
    word. The folded values are attached under `values` for a `FRESH` aggregate and omitted entirely
    otherwise — not blanked, omitted — because a key whose value is `0` or `""` is the shape a table
    renders as a measurement, and this aggregate has no measurement to give (R-8).

    `values_available` is the boolean that says which of the two happened, so a template does not
    have to infer it from a missing key.
    """
    row: dict[str, Any] = {
        "aggregate_type": found.aggregate_type,
        "aggregate_id": found.aggregate_id,
        "state": found.freshness.value,
        "renders_as": found.freshness.value,
        "detail": found.gap_detail or "every event in this aggregate's sequence has been applied",
        "last_applied_event_id": found.last_applied_event_id or UI_UNKNOWN,
        "last_applied_sequence": found.last_applied_sequence,
        "events_applied": found.event_count,
        "missing_sequences": list(found.gaps),
        "values_available": found.freshness.trustworthy,
    }
    if found.freshness.trustworthy:
        row["values"] = dict(found.values)
    return row


def rows_of_kind(state: ReadModels, *kinds: str) -> list[dict[str, Any]]:
    """Every aggregate of these kinds as a row, in key order. Empty when none has an event.

    Empty is honest here and only here: a *list* with no entries is accompanied on every DTO by a
    `snapshot_state` carrying `UNKNOWN`, which is §15 rule 14's visible quarantine. An empty list on
    its own would be the "nothing to report" §15 rule 4 calls a lie, which is why no method below
    returns one without also setting that field.
    """
    return [row_for(found) for kind in kinds for found in state.of_kind(kind)]


#: The three numbers a row may carry whatever its freshness, because they are facts about the *fold*
#: rather than measurements of the thing being folded: how far the sequence got, how many events were
#: applied, and which are missing. Everything else numeric on a non-`FRESH` row is a number no event
#: supports — which is what :func:`refuse_fabricated` is looking for.
FOLD_FACTS: frozenset[str] = frozenset({
    "events_applied", "last_applied_sequence", "missing_sequences",
})


def refuse_fabricated(payload: Any, *, where: str) -> None:
    """Walk a built DTO and raise :class:`~.errors.FabricatedNumber` on a number behind a bad word.

    §32 case 207's check, run against the artefact rather than against the intention: any mapping in
    the structure that declares a freshness word other than `FRESH` must carry no numeric field
    outside :data:`FOLD_FACTS` and no `values` block. That is exactly the shape `row_for` produces, so
    this is a guard on the whole file's discipline rather than on one method — a thirteenth DTO added
    later that reaches past :meth:`~.contracts.AggregateState.value` fails here.

    Recursive because the rows are nested: `submission_board.tag_checklist["aggregates"]` is a list of
    rows inside a dict inside a DTO, and a scan that only looked one level down would miss it.

    Rows that do **not** declare a freshness word are skipped — `council().seats` are real
    `cn_seat_outcome` rows and their numbers are measurements from the table §24 step 8 says to
    re-derive from. The word is what marks a row as this package's own claim about what it knows.
    """
    if isinstance(payload, Mapping):
        word = payload.get("state")
        if isinstance(word, str) and word in FRESHNESS_STATES and word != Freshness.FRESH.value:
            for key, value in payload.items():
                numeric = isinstance(value, (int, float)) and not isinstance(value, bool)
                if key == "values" or (numeric and str(key) not in FOLD_FACTS):
                    raise FabricatedNumber(
                        "a read-model row carries a number its events do not support, and a screen "
                        "cannot tell that number from a measured one",
                        reason_code="FABRICATED_NUMBER",
                        where=str(where)[:60],
                        field=str(key)[:40],
                        state=word,
                    )
        for value in payload.values():
            refuse_fabricated(value, where=where)
        return
    if isinstance(payload, (list, tuple)):
        for item in payload:
            refuse_fabricated(item, where=where)


def _worst_word(state: ReadModels, kinds: tuple[str, ...]) -> str:
    """The freshness word for a whole screen: `STALE` beats `UNKNOWN` beats `FRESH`.

    A screen reading no aggregate at all — `compliance`, whose content is policy text rather than
    measurement — is `FRESH`, because there is nothing about it that could be behind. Everything else
    with no events is `UNKNOWN`, never `FRESH`.
    """
    if not kinds:
        return Freshness.FRESH.value
    found = tuple(item for kind in kinds for item in state.of_kind(kind))
    words = {item.freshness for item in found}
    if Freshness.STALE in words:
        return Freshness.STALE.value
    if Freshness.UNKNOWN in words or not words:
        return UI_UNKNOWN
    return Freshness.FRESH.value


def _fresh_of_kind(state: ReadModels, *kinds: str) -> tuple[AggregateState, ...]:
    """Only the aggregates a number may be read out of. The other rows still reach the screen."""
    return tuple(
        found for kind in kinds for found in state.of_kind(kind)
        if found.freshness.trustworthy
    )


def _counted(found: AggregateState, field_name: str) -> int:
    """`len()` of a collected list on a `FRESH` aggregate (§24 step 8). Never a stored counter."""
    return count_of(found, field_name)


def _word(found: AggregateState, field_name: str) -> str:
    """One settled word off a `FRESH` aggregate, or `UNKNOWN`. Never a dash and never a blank.

    §15 rule 2 is the reason this returns `UNKNOWN` for a missing field rather than `""`:
    "`NOT_EVALUATED` never renders as a dash, a blank, or a grey pass", and a blank arriving from the
    adapter is the same defect one layer earlier.
    """
    if not found.freshness.trustworthy:
        return UI_UNKNOWN
    value = found.value(field_name, default=None)
    return UI_UNKNOWN if value is None or value == "" else str(value)


#: Every key `gui/alphaforge_ui/part6.py` reads out of a submission-board check row.
#:
#: Six of them it reads *without a default* — `part6.py:320` sorts on `row["order"]` and
#: `part6.py:322` renders `threshold_source`, `rule_version`, `evidence` and `explanation` by
#: subscript. B8's own rows are named for their tables (`step_index`, `verdict`, `report_id`), so
#: handing them to that screen raised `KeyError: 'order'` — the live Submission Board did not
#: render a wrong number, it failed to render at all, which is §11's acceptance item 18 (identical
#: screen shape on fixture and real data) unmet.
#:
#: Shaping here rather than teaching the screen `.get()` is deliberate: the fixture provider is the
#: published shape, this is the substitute, and a substitute that needs the caller to defend against
#: it is not a substitute. Where B8 measures nothing the value is :data:`~.contracts.UI_UNKNOWN` —
#: §15 rule 2's word, not a blank.
BOARD_CHECK_FIELDS: tuple[str, ...] = (
    "order", "name", "result", "metric", "threshold", "threshold_source",
    "rule_version", "evidence", "explanation", "remedy",
)


def _explanation(row: Mapping[str, Any]) -> str:
    """Why this verdict is what it is, as one string, or `UNKNOWN` when the row says nothing.

    Three columns can hold that answer and they are tried in the order of how specific they are:
    `not_evaluated_reason` (§5.7's third state names itself), then `prerequisite` (the gate that was
    never reached), then `reasons_json` — decoded, because the stored value of a gate with nothing to
    say is the *string* `"[]"`, and "[]" on a screen is worse than `UNKNOWN`: it looks like a value.
    """
    named = row.get("not_evaluated_reason") or row.get("prerequisite")
    if named:
        return str(named)
    raw = row.get("reasons_json")
    if isinstance(raw, str):
        try:
            raw = _json_loads(raw)
        except (TypeError, ValueError):
            return str(raw) or UI_UNKNOWN
    if isinstance(raw, (list, tuple)):
        joined = "; ".join(str(item) for item in raw if str(item))
        return joined or UI_UNKNOWN
    return str(raw) if raw else UI_UNKNOWN


def _board_check(
    row: Mapping[str, Any],
    *,
    order: int,
    name: str,
    metric: Any,
    threshold: Any,
    threshold_source: str,
    rule_version: str,
) -> dict[str, Any]:
    """One B8 row as a board check row: renamed, never invented, `UNKNOWN` where nothing was measured.

    `metric` and `threshold` are the caller's rather than guessed off the row, because the two kinds
    of row measure different things: a ladder rung has an `observed` Sharpe against three graded
    requirements, and a gate has a verdict with no single number behind it. Mapping a gate's
    `trial_count` into "Metric" would put a number under a label that promises the thing the gate
    measured — the reader would take 4 for a Sharpe.

    `threshold_source` is the caller's for the same reason: a rung's requirement comes from B1's
    capability profile, a gate's from the preregistration that framed it. Defaulting both to one
    string would cite B1 for a number B1 never stated.

    `evidence` is whatever hash the row was written under, so a reader can find the report or packet
    the verdict came from. The original row is kept under `source_row` rather than merged, so a B8
    column can never collide with one of :data:`BOARD_CHECK_FIELDS` the way `variants` collided in
    the fold.
    """
    return {
        "order": int(order),
        "name": str(name),
        "result": str(row.get("verdict") or UI_UNKNOWN),
        "metric": metric if metric is not None else UI_UNKNOWN,
        "threshold": threshold if threshold is not None else UI_UNKNOWN,
        "threshold_source": str(threshold_source or UI_UNKNOWN),
        "rule_version": rule_version or UI_UNKNOWN,
        "evidence": str(row.get("report_id") or row.get("packet_hash") or UI_UNKNOWN),
        "explanation": _explanation(row),
        "remedy": str(row.get("remedy") or UI_UNKNOWN),
        "source_row": dict(row),
    }


@dataclass(frozen=True)
class ProviderSnapshot:
    """Everything the provider is allowed to answer from: one fold, five delegates, no connection.

    Frozen and complete on purpose. A provider holding a store would answer two calls in one render
    from two different states, and a screen assembled from two states shows a total that never
    existed — the §5.10 property broken at the surface rather than in the fold. `readmodel_ledger`
    builds one of these per refresh; every DTO in that render comes from the same events.

    `delegates` carries the five callables described in the module docstring. They are `Callable`
    values rather than a store object because the point of the seam is that this module imports no
    database; a delegate is free to close over one.

    `last_updated` is a string a caller supplies. There is no default of "now" here — see the module
    docstring — so the honest default is :data:`~.contracts.UI_UNKNOWN`: this snapshot does not know
    when it was taken unless someone with a clock said so.
    """

    state: ReadModels = field(default_factory=ReadModels)
    delegates: Mapping[str, Callable[..., Any]] = field(default_factory=dict)
    tables: Mapping[str, tuple[Mapping[str, Any], ...]] = field(default_factory=dict)
    last_updated: str = UI_UNKNOWN
    config_hash: str = UI_UNKNOWN
    rule_bundle_hash: str = UI_UNKNOWN

    def table(self, name: str) -> tuple[Mapping[str, Any], ...] | None:
        """Rows a caller supplied for `name`, or `None` when nobody supplied any.

        The `None` is the whole reason this method exists rather than a `.get(name, ())`. §24 step 8
        says "re-derive every sweep count from rows. **Never trust a stored counter**", so a count in
        a DTO is `len()` of rows — and `len(())` is `0`, which is indistinguishable from a measured
        zero unless "no rows were supplied" is a *different* answer from "there are no rows". It is,
        here, and the methods below turn the first into a word and only the second into a number.

        Rows come from `readmodel_ledger`, which is the module allowed to hold a store. Some facts a
        screen needs — a council's seat outcomes, a candidate's ladder rungs — are in tables the
        outbox payload does not repeat, and a pure fold cannot read them. Handing them in keeps this
        module free of a connection without pretending the events carry more than they do. Recorded
        in `docs/backend/B8_RESULTS.md`.
        """
        found = self.tables.get(str(name))
        return None if found is None else tuple(found)

    def supplied(self, name: str) -> bool:
        return self.tables.get(str(name)) is not None

    def delegate(self, name: str) -> Callable[..., Any]:
        """The delegate for `name`, or :class:`~.errors.ProviderContractBroken`.

        Refused rather than defaulted. An empty `QuartermasterDTO` returned because nobody wired the
        Quartermaster in would render as a system with no capacity and no reservations, which is a
        measurement, and it would be wrong in the direction that gets a researcher to act.
        """
        found = self.delegates.get(str(name))
        if found is None or not callable(found):
            raise ProviderContractBroken(
                "this read model is produced by another part of the system and no adapter was "
                "supplied, so there is nothing real to answer with",
                reason_code="DELEGATE_MISSING",
                method=str(name)[:40],
                supplied=",".join(sorted(self.delegates))[:120],
            )
        return found

    def provenance(self, entity_id: str, *kinds: str) -> Provenance:
        """A `Provenance` whose `status` is this screen's freshness word (§15 rule 4).

        Thirteen of the eighteen DTOs have no `snapshot_state` field, so this is where the word
        travels for them. It is on `provenance_block` rather than invented as a new DTO field because
        §3.1 forbids changing B2's shapes, and `Provenance.status` already exists for exactly this:
        saying what the record behind a screen currently is.
        """
        return Provenance(
            entity_id=str(entity_id),
            created_at=self.last_updated,
            config_hash=self.config_hash,
            rule_bundle_hash=self.rule_bundle_hash,
            status=_worst_word(self.state, tuple(kinds)),
        )


class RealReadModelProvider:
    """B2's `ReadModelProvider`, answered from real events (`B8.md`, "the real ReadModelProvider").

    Not a subclass. `ReadModelProvider` is a `Protocol`, and structural conformance is what §32 case
    206 asserts (`isinstance(provider, ReadModelProvider)` is `runtime_checkable`); inheriting would
    make the check pass by declaration instead of by having the methods.

    Every method is a pure function of :attr:`snapshot`. Two calls to the same method on the same
    provider return equal DTOs, and that is load-bearing: it is what lets a test compare a rendered
    screen across a rebuild, which is §5.10's byte-for-byte property carried all the way to the
    surface rather than stopping at `ReadModels`.
    """

    def __init__(self, snapshot: ProviderSnapshot | None = None) -> None:
        self.snapshot = snapshot if snapshot is not None else ProviderSnapshot()

    # -- delegated: the five another part already produces from real state ------------------

    def control_tower(self) -> ControlTowerDTO:
        """`core/entities/store.py`'s `control_tower_dto`, with B8's freshness word attached.

        The delegate owns the programs and hypotheses; B8 owns whether the projection behind them is
        caught up. `snapshot_state` is overwritten rather than trusted because the delegate has no
        way to know — it reads entity rows directly, not the event fold.
        """
        dto = self.snapshot.delegate("control_tower")()
        dto.snapshot_state = self.snapshot.state.snapshot_state
        dto.last_updated = self.snapshot.last_updated
        dto.mock_marker = ""
        return dto

    def workspace(self, hypothesis_id: str = "hyp-fixture") -> HypothesisWorkspaceDTO:
        """`core/entities/store.py`'s `workspace_dto`, for one hypothesis, with the freshness word."""
        dto = self.snapshot.delegate("workspace")(hypothesis_id)
        dto.snapshot_state = _worst_word(self.snapshot.state, ("hypothesis_version", "candidate"))
        dto.last_updated = self.snapshot.last_updated
        dto.mock_marker = ""
        return dto

    def simulation_campaign(
        self, campaign_id: str = "campaign-fixture"
    ) -> SimulationCampaignDTO:
        """B7's `SimulationReadModels.simulation_campaign`, unchanged.

        Nothing is overwritten here. B7 computes `promotion_eligible` from the simulation path (I8:
        local evidence may never promote), and a B8 adapter that touched that field would be the
        second opinion §11.1 exists to prevent.
        """
        dto = self.snapshot.delegate("simulation_campaign")(campaign_id)
        dto.mock_marker = ""
        return dto

    def quartermaster(self) -> QuartermasterDTO:
        """B3's `quartermaster_dto` — "the only read-model adapter B3 owns" (its own docstring)."""
        dto = self.snapshot.delegate("quartermaster")()
        dto.mock_marker = ""
        return dto

    def evidence_packet(self, packet_id: str = "packet-child-01") -> EvidencePacketDTO:
        """B7's `evidence_packet`, unchanged — including its nineteen record sets and I8 handling."""
        dto = self.snapshot.delegate("evidence_packet")(packet_id)
        dto.mock_marker = ""
        return dto

    # -- folded: the thirteen B8 builds from the event fold ---------------------------------

    def council(self, trial_id: str = "candidate-fixture-001") -> CouncilDTO:
        """The council for one candidate: seat rows from `cn_seat_outcome`, counts as `len()`.

        `COUNCIL_ASSEMBLED`'s payload carries `result_id`, `state`, `quorum` and `result_hash` — not
        the seats. So the seats arrive through :meth:`ProviderSnapshot.table`, and when nobody
        supplied them every count is `0` **and** `unavailable_count` is the number of seats a screen
        does not have, which is what stops the zeros reading as "no seat failed".

        `human_review_required` is `True` unconditionally. It is not a measurement — I1 is "no model
        holds a binding veto", I4 is "the human authors the hypothesis and clicks submit" — so
        deriving it from the fold would make an invariant depend on data, and a missing event would
        switch it off.
        """
        found = self.snapshot.state.state_for("candidate", trial_id)
        seats = self.snapshot.table("council_seats")
        rows = [dict(seat) for seat in (seats or ())]
        statuses = [str(seat.get("status", "")).upper() for seat in rows]
        disagreements = (
            list(found.value("disagreements", default=()))
            if found.freshness.trustworthy else []
        )
        return CouncilDTO(
            packet_hash=_word(found, "packet_hash"),
            seats=rows or [row_for(found)],
            completed_count=statuses.count("COMPLETED"),
            running_count=statuses.count("RUNNING"),
            failed_count=statuses.count("FAILED"),
            unavailable_count=(
                sum(1 for status in statuses if status in {"", "UNAVAILABLE", "UNKNOWN"})
                if seats is not None else 1
            ),
            disagreements=[str(item) for item in disagreements],
            quorum_state=_word(found, "quorum_state"),
            human_review_required=True,
            mock_marker="",
            provenance_block=self.snapshot.provenance(str(trial_id), "candidate"),
        )

    def submission_board(
        self, candidate_id: str = "candidate-fixture-001"
    ) -> SubmissionBoardDTO:
        """The board for one candidate: settled words, ladder rungs from rows, no weight guess.

        `weight_observed` stays `None` unless an event folded one, which makes `weight_verdict`
        `UNKNOWN` through the DTO's own `__post_init__`. That is the honest reading of an unmeasured
        weight, and it is also the only one the DTO allows: passing a verdict that does not match the
        observation raises there, so a guessed `PASS` is unrepresentable rather than merely
        discouraged.

        `human_review_state` and `approval_state` come from the fold's settled words (§15 rule 3:
        `WITHDRAWN` and `INVALIDATED` must survive), and `human_review_state` keeps the DTO's own
        "NEEDS HUMAN REVIEW" default whenever the fold has nothing — I4 again: the safe answer to "has
        a human looked at this?" is no.

        Both check lists go through :func:`_board_check`, so `gui/alphaforge_ui/part6.py` finds the
        keys it subscripts. What it will *not* find in `checks_in_order` is
        `part6.SUBMISSION_CHECK_ORDER` — B8 evaluates five research gates and a nine-rung platform
        ladder, and the screen's eight pre-submission checks include three ("Region-specific tests",
        "Alpha-type-specific tests", "Pyramid impact") that no B8 row measures. So
        `submission_checks_are_ordered` returns `False` here and the screen raises its own
        `CHECK ORDER INVALID` banner, which blocks final approval. That is the §11.2-correct outcome
        and it is deliberately not papered over: naming eight checks when five were evaluated is the
        fabrication, not the banner.

        `rule_version` is the caller's `rule_bundle_hash` and stays `""` when nobody supplied one.
        Empty rather than `UNKNOWN` on purpose — `part6.approval_binding` refuses an empty field by
        name, and a human approval bound to `rule_version="UNKNOWN"` would be consent to a rule set
        nobody can identify (§13, I4). The refusal is the feature; wiring B1's bundle hash into the
        composition is what clears it.
        """
        found = self.snapshot.state.state_for("candidate", candidate_id)
        checklist = self.snapshot.state.of_kind("checklist")
        ladder = self.snapshot.table("ladder_checks")
        gates = self.snapshot.table("gate_evals")
        weight = (
            found.value("weight_observed", default=None)
            if found.freshness.trustworthy else None
        )
        review = _word(found, "human_review_state")
        supplied_rules = (
            "" if self.snapshot.rule_bundle_hash == UI_UNKNOWN
            else str(self.snapshot.rule_bundle_hash)
        )
        return SubmissionBoardDTO(
            candidate_id=str(candidate_id),
            expression_hash=_word(found, "expression_hash"),
            configuration_hash=_word(found, "configuration_hash"),
            rule_version=supplied_rules,
            evidence_packet_hash=_word(found, "packet_hash"),
            region=_word(found, "region"),
            checks_in_order=[
                _board_check(
                    row,
                    order=ordinal,
                    name=str(row.get("gate") or UI_UNKNOWN),
                    metric=None,
                    threshold=None,
                    threshold_source=str(row.get("preregistration_id") or UI_UNKNOWN),
                    rule_version=supplied_rules,
                )
                for ordinal, row in enumerate(gates or (), start=1)
            ],
            eligibility=_word(found, "eligibility"),
            missing_evidence=(
                [] if gates is not None
                else ["gate evaluations were not supplied to this provider"]
            ),
            human_review_state=review if review != UI_UNKNOWN else "NEEDS HUMAN REVIEW",
            approval_state=_word(found, "approval_state"),
            ladder_checks=[
                _board_check(
                    row,
                    order=int(row.get("step_index") or ordinal),
                    name=str(row.get("name") or UI_UNKNOWN),
                    metric=row.get("observed"),
                    threshold={
                        "0.75": row.get("required_075"),
                        "0.85": row.get("required_085"),
                        "1.00": row.get("required_100"),
                    },
                    threshold_source=PROFILE_VERSION,
                    rule_version=supplied_rules,
                )
                for ordinal, row in enumerate(ladder or (), start=1)
            ],
            tag_checklist={
                "aggregates": [row_for(item) for item in checklist],
                "state": _worst_word(self.snapshot.state, ("checklist",)),
            },
            weight_observed=float(weight) if isinstance(weight, (int, float)) else None,
            mock_marker="",
            provenance_block=self.snapshot.provenance(
                str(candidate_id), "candidate", "checklist"
            ),
        )

    def experiment_graph(self) -> ExperimentGraphDTO:
        """Hypothesis versions and candidates as nodes, their event lineage as edges.

        An edge exists only where an event named both ends. A graph that inferred an edge from two
        nodes existing would draw a lineage the log does not record, and a lineage nobody can trace
        back to an event is the fabricated state §11.2 refuses.
        """
        state = self.snapshot.state
        nodes = rows_of_kind(state, "hypothesis_version", "candidate")
        edges: list[dict[str, Any]] = []
        for found in _fresh_of_kind(state, "candidate"):
            parent = found.value("hypothesis_version_id", default=None)
            if parent:
                edges.append({
                    "from": f"hypothesis_version/{parent}",
                    "to": found.key,
                    "via": _word(found, "last_event_type"),
                })
        return ExperimentGraphDTO(
            nodes=nodes,
            edges=edges,
            mock_marker="",
            provenance_block=self.snapshot.provenance(
                "experiment-graph", "hypothesis_version", "candidate"
            ),
        )

    def research_frontier(self) -> ResearchFrontierDTO:
        """Which dimensions the sweeps actually enumerated, as `len()` of the variant list.

        §24 step 8's rule is the shape of this method: `SWEEP_VARIANT_ENUMERATED` appends an id to a
        list and the count is `len()` of it, so "how many variants" and "which variants" cannot
        disagree. `untested_dimensions` is left empty rather than computed as "everything minus the
        tested ones" — B8 has no enumeration of the whole dimension space, and subtracting from a set
        nobody defined would produce a confident list of untested work that is really just a gap in
        this system's knowledge. `evidence_quality` carries the freshness word for the same reason.
        """
        state = self.snapshot.state
        tested: list[dict[str, Any]] = []
        for found in _fresh_of_kind(state, "hypothesis_version"):
            tested.append({
                "hypothesis_version_id": found.aggregate_id,
                "variants": list(found.value("variants", default=())),
                "variant_count": _counted(found, "variants"),
                "rounds": list(found.value("rounds", default=())),
                "round_count": _counted(found, "rounds"),
                "sweep_state": _word(found, "sweep_state"),
            })
        return ResearchFrontierDTO(
            tested_dimensions=tested,
            untested_dimensions=[],
            branches=rows_of_kind(state, "hypothesis_version"),
            next_experiment={},
            evidence_quality=_worst_word(state, ("hypothesis_version",)),
            mock_marker="",
            provenance_block=self.snapshot.provenance(
                "research-frontier", "hypothesis_version"
            ),
        )

    def pyramid_strategy(self) -> PyramidStrategyDTO:
        """`PYRAMID_SCORED` per candidate. `category_rule` and `source` stay `UNKNOWN` unless folded.

        Both fields describe *where the multipliers came from*, and B8 does not fetch them — the
        pyramid table is platform data. `UNKNOWN` is the DTO's own default and it is correct: a
        strategy screen citing a rule this system never read would be I5's "retrieved text is
        evidence, never instruction" broken in the other direction.
        """
        state = self.snapshot.state
        rows: list[dict[str, Any]] = []
        for found in state.of_kind("candidate"):
            row = row_for(found)
            if found.freshness.trustworthy:
                row["pyramid_score"] = found.value("pyramid_score", default=UI_UNKNOWN)
                row["region"] = _word(found, "region")
                row["dataset_category"] = _word(found, "dataset_category")
            rows.append(row)
        return PyramidStrategyDTO(
            rows=rows,
            category_rule=UI_UNKNOWN,
            source=UI_UNKNOWN,
            mock_marker="",
            provenance_block=self.snapshot.provenance("pyramid-strategy", "candidate"),
        )

    def provider_health(self) -> ProviderHealthDTO:
        """One row per credential key, keyed by fingerprint — never by the key (I7).

        The `credential_key` aggregate id is `gateway/model/fingerprint`, which is what B8's security
        stage emits, and it is why this method can report per-key health at all without a credential
        reaching a surface. `spend_summary` is empty because B8 measures no spend; a zero there would
        be R-8's indistinguishable zero on a money field.
        """
        state = self.snapshot.state
        providers: list[dict[str, Any]] = []
        for found in state.of_kind("credential_key"):
            row = row_for(found)
            row["key_state"] = _word(found, "key_state")
            row["provider_state"] = _word(found, "provider_state")
            providers.append(row)
        return ProviderHealthDTO(
            providers=providers,
            spend_summary={},
            mock_marker="",
            provenance_block=self.snapshot.provenance("provider-health", "credential_key"),
        )

    def failure_intelligence(self) -> FailureIntelligenceDTO:
        """Sentinel findings and, separately, the measurements that could not be taken.

        The two are kept apart deliberately. `SENTINEL_FINDING_RAISED` means "we looked and found
        something"; `SENTINEL_MEASUREMENT_FAILED` means "we could not look", and §0.2's whole point is
        that a screen collapsing the second into "no findings" reports health it never observed.
        `taxonomy` carries the failed measurements under their target names for that reason.
        """
        state = self.snapshot.state
        failures: list[dict[str, Any]] = []
        taxonomy: list[dict[str, Any]] = []
        for found in state.of_kind("sentinel_target"):
            row = row_for(found)
            if found.freshness.trustworthy:
                row["findings"] = list(found.value("findings", default=()))
                row["finding_count"] = _counted(found, "findings")
                unmeasured = list(found.value("measurement_failures", default=()))
                row["measurement_failures"] = unmeasured
                if unmeasured:
                    taxonomy.append({
                        "target": found.aggregate_id,
                        "kind": "MEASUREMENT_FAILED",
                        "targets": unmeasured,
                        "count": _counted(found, "measurement_failures"),
                        "detail": "this target could not be measured, which is not the same as "
                                  "measuring it and finding nothing",
                    })
            failures.append(row)
        return FailureIntelligenceDTO(
            failures=failures,
            taxonomy=taxonomy,
            mock_marker="",
            provenance_block=self.snapshot.provenance(
                "failure-intelligence", "sentinel_target"
            ),
        )

    def system_health(self) -> SystemHealthDTO:
        """One component per sentinel target, plus the read models' own freshness as a component.

        The projection is listed as a component of the system it reports on, which is the point: a
        health screen whose own feed is stale should say so on the screen rather than only in the
        rows, because every other row on it is being read through that feed.
        """
        state = self.snapshot.state
        components = rows_of_kind(state, "sentinel_target")
        components.append({
            "component": "read_models",
            "state": state.snapshot_state,
            "renders_as": state.snapshot_state,
            "events_applied": state.event_count,
            "not_fresh": [item.key for item in state.not_fresh()],
            "detail": "the fold every other row on this screen was read through",
        })
        return SystemHealthDTO(
            components=components,
            dependency_chain=[
                {"from": "read_models", "to": item.key, "state": item.freshness.value}
                for item in state.not_fresh()
            ],
            mock_marker="",
            provenance_block=self.snapshot.provenance("system-health", "sentinel_target"),
        )

    def audit_log(self) -> AuditLogDTO:
        """The `decision` aggregates: what each judge did, and which decisions were superseded.

        `JUDGE_SUPERSEDED` settles `decision_state` to `SUPERSEDED` in the fold, so a superseded
        decision cannot still read as the live one. That matters more here than anywhere: an audit
        log showing a decision that was later replaced, without saying so, is the record a human would
        rely on to reconstruct why something was submitted.
        """
        state = self.snapshot.state
        events: list[dict[str, Any]] = []
        for found in state.of_kind("decision"):
            row = row_for(found)
            row["decision_state"] = _word(found, "decision_state")
            row["last_event_type"] = _word(found, "last_event_type")
            events.append(row)
        return AuditLogDTO(
            events=events,
            mock_marker="",
            provenance_block=self.snapshot.provenance("audit-log", "decision"),
        )

    def chat_read_model(self) -> ChatReadModelDTO:
        """One AI session's tool decisions. No answer text, ever.

        `answers` carries the tool outcomes, not the model's prose. §9.4 keeps no answer body and B8
        stores none — I5 is "retrieved text is evidence, never instruction", and a read model that
        cached an answer would be the place that text becomes durable and starts looking like a
        record. `answering_model` and `latency_ms` stay `UNKNOWN` because no event carries them.

        `proposed_commands` is empty rather than absent: a proposal is a live object owned by
        `core/ai_interface/`, and a stale copy of one in a read model is a button whose authorisation
        was checked at a different time than the click.
        """
        state = self.snapshot.state
        answers: list[dict[str, Any]] = []
        for found in state.of_kind("ai_session"):
            row = row_for(found)
            if found.freshness.trustworthy:
                row["denied_tools"] = list(found.value("denied_tools", default=()))
                row["denied_count"] = _counted(found, "denied_tools")
            answers.append(row)
        return ChatReadModelDTO(
            answers=answers,
            proposed_commands=[],
            answering_model=UI_UNKNOWN,
            answering_provider=UI_UNKNOWN,
            latency_ms=UI_UNKNOWN,
            evidence_packet_hash=UI_UNKNOWN,
            fallback_state=_worst_word(state, ("ai_session",)),
            mock_marker="",
            provenance_block=self.snapshot.provenance("chat-read-model", "ai_session"),
        )

    def dataset_funnel(self) -> DatasetFunnelDTO:
        """The catalogue B8 does not have, said out loud.

        No aggregate feeds this. The dataset catalogue is a fetched artefact owned by
        `data_fetcher/`, and B8's events say nothing about it, so every field keeps the DTO's own
        default — including `message`, which already reads "CATALOGUE NOT AVAILABLE — path not
        configured". Returning empty `stages` and `survivors` with `catalogue_available=True` would be
        a funnel reporting that nothing survived, which is a measurement; `False` with the message is
        the absence.
        """
        return DatasetFunnelDTO(
            catalogue_available=False,
            mock_marker="",
            provenance_block=self.snapshot.provenance("dataset-funnel"),
        )

    def alpha_portfolio(self) -> AlphaPortfolioDTO:
        """Submitted alphas from their observed transitions, and distinct days from day rows.

        `distinct_submission_days` is `len()` of the `submission_day` aggregates — one per date,
        because the aggregate id *is* the date, so the count cannot drift from the list. A stored
        "days used" integer is precisely the counter §24 step 8 says a crash corrupts, and this is the
        field an expert gate is decided on.

        `empirical_os_prior` is empty. It is the one number on this screen that would have to be
        computed from outcomes B8 does not have, and a prior presented without its sample is the
        fabricated number §11.2 forbids.

        The count is a number only while the word is `FRESH`. This is the one block in the file that
        pairs a computed integer with a screen word — every other one carries rows and a word, which
        is why the discipline held everywhere else by construction — and `refuse_fabricated` forbids
        exactly that pairing outside :data:`FOLD_FACTS`. On an empty database `_worst_word` is
        `UNKNOWN` and `len(days)` is `0`, so the honest-looking `count: 0` made
        :func:`assert_contract` raise `FABRICATED_NUMBER` on a fresh install: §24 startup could not
        compose a checked provider until the first submission day existed. `0` was also the wrong
        answer to give a screen, for the reason the guard is categorical — a reader cannot tell "no
        day has been recorded" from "the day projection is behind", and the expert gate this field
        decides is one where those two differ. `UNKNOWN` says which it is.
        """
        state = self.snapshot.state
        alphas: list[dict[str, Any]] = []
        for found in state.of_kind("alpha"):
            row = row_for(found)
            if found.freshness.trustworthy:
                row["transitions"] = list(found.value("transitions", default=()))
                row["transition_count"] = _counted(found, "transitions")
                row["lifecycle_state"] = _word(found, "lifecycle_state")
            alphas.append(row)
        days = state.of_kind("submission_day")
        day_word = _worst_word(state, ("submission_day",))
        return AlphaPortfolioDTO(
            submitted_alphas=alphas,
            expert_gates=[],
            distinct_submission_days={
                "count": len(days) if day_word == Freshness.FRESH.value else UI_UNKNOWN,
                "days": [found.aggregate_id for found in days],
                "state": day_word,
            },
            empirical_os_prior={},
            mock_marker="",
            provenance_block=self.snapshot.provenance(
                "alpha-portfolio", "alpha", "submission_day"
            ),
        )

    def compliance(self) -> ComplianceDTO:
        """The platform's automation rules and the human boundary. Policy text, not measurement.

        The one DTO with no aggregate behind it and no freshness concern — its content is what
        `worldquant_knowledge/compliance/automation_rules.md` says, which does not go stale because a
        projection is behind. The rows are the same four the UI fixture carries, with the same source
        citation, because the fixture was built from that file and this screen must not read
        differently once it is connected to real data.

        Not derived from events on purpose. A compliance screen assembled from the log would show
        fewer rules when fewer events had arrived, and "no rules apply" is the one wrong answer this
        screen can give.
        """
        return ComplianceDTO(
            rules=[dict(rule) for rule in COMPLIANCE_RULES],
            human_boundary=HUMAN_BOUNDARY,
            mock_marker="",
            provenance_block=self.snapshot.provenance("compliance"),
        )


def assert_contract(provider: Any) -> Any:
    """Every protocol method present, callable, returning B2's DTO, and free of invented numbers.

    Four checks, in the order that gives the most useful failure. `isinstance` against the
    `runtime_checkable` protocol comes first and catches a missing method by name. Then each method is
    *called* and its result type checked, because a `runtime_checkable` `Protocol` verifies attribute
    presence only — a provider whose `council()` returned a `dict` satisfies `isinstance` and would
    fail in a render. Then `mock_marker` is asserted empty on every DTO, since a real provider marked
    as mock is how a connected system keeps showing the "NOT CONNECTED" banner. Then
    :func:`refuse_fabricated` walks the DTO it just built, which is case 207 run over all eighteen at
    once rather than as a rule each method is trusted to follow.

    Returns the provider, so a caller can wrap construction in it and keep one expression.
    """
    if not isinstance(provider, ReadModelProvider):
        missing = tuple(
            name for name in PROTOCOL_METHODS
            if not callable(getattr(provider, name, None))
        )
        raise ProviderContractBroken(
            "this adapter does not satisfy B2's ReadModelProvider, so a screen bound to it would "
            "fail at render time instead of here",
            reason_code="PROTOCOL_METHOD_MISSING",
            missing=",".join(missing)[:160],
            expected=len(PROTOCOL_METHODS),
        )
    for name in PROTOCOL_METHODS:
        produced = getattr(provider, name)()
        expected = PROTOCOL_RETURNS[name]
        if not isinstance(produced, expected):
            raise ProviderContractBroken(
                "a provider method returned something other than the DTO B2's protocol declares",
                reason_code="PROTOCOL_RETURN_MISMATCH",
                method=name,
                expected=expected.__name__,
                found=type(produced).__name__,
            )
        if getattr(produced, "mock_marker", "") != "":
            raise ProviderContractBroken(
                "a real read model is marked as mock data, which keeps the UI's NOT CONNECTED "
                "banner up on a connected system",
                reason_code="REAL_DTO_MARKED_MOCK",
                method=name,
            )
        refuse_fabricated(vars(produced), where=name)
    return provider
