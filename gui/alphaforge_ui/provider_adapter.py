"""Compatibility surface for the live AlphaForge UI.

The B8 provider deliberately exposes only the eighteen B2 DTO methods.  Older
screens also have a small, dictionary-shaped compatibility API.  This adapter
translates real DTOs into that API without importing fixture data or inventing
measurements.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .attention import aggregate_attention
from .contracts import GlobalState
from . import contracts as ui_contracts

#: The keys `part2`'s dashboard reads off `control_tower().simulation_capacity` and
#: `.quota_state` with `[...]` rather than `.get(...)`. Listed here because a missing one is a
#: crash on the first screen the app opens, not a blank cell.
_CAPACITY_KEYS = (
    "active_parents", "reserved_parents", "queued_parents", "children_in_flight",
    "platform_max_parents", "project_ceiling", "reconciliation_count",
)
_QUOTA_KEYS = ("limit", "remaining", "reset", "source", "captured_at", "safety_floor", "status")

#: The keys `part6`'s System Health screen reads off each `system_health().components` row with
#: `[...]`. Filled for the same reason as the two above, but this row is the sharper case: the real
#: provider *appends* a `read_models` component describing its own fold, and that row is built from
#: six different keys (`renders_as`, `events_applied`, `not_fresh`, `detail`), so the screen raised
#: `KeyError: 'last_heartbeat'` on every live store rather than only on an empty one. A fold has no
#: heartbeat and never will; UNKNOWN is the true answer for it, not a placeholder for a missing one.
_HEALTH_KEYS = (
    "component", "last_heartbeat", "last_success", "current_error",
    "affected_entities", "recovery_action",
)

#: Per dict field of `HypothesisWorkspaceDTO`, the keys the Hypothesis Workspace screen reads with
#: `[...]`. Measured by walking `part2`–`part6` for `dto.<field>['key']` rather than listed from the
#: contract, because the contract's fields are `dict[str, Any]` and say nothing about their keys.
#:
#: Every one of the nine was missing: on a live store `workspace()` returns the DTO's own defaults,
#: which are empty dicts, so `part2.py:312` raised `KeyError: 'name'` while building the screen
#: *title* — before any panel existed to show a banner in (`docs/REVIEW_PASSES.md` S-6). The three
#: list fields (`pipeline_stages`, `failures`, `audit_summary`) need no entry: they come back empty
#: and every reader loops over them.
_WORKSPACE_KEYS = {
    "hypothesis": ("id", "name", "statement", "economic_mechanism", "alpha_type",
                   "submission_candidates"),
    "version": ("number",),
    "lifecycle": ("state",),
    "preregistration": ("test_period", "test_period_state"),
    "pyramid_target": ("bucket",),
    "budget": ("attempted", "failed", "rejected", "remaining", "interpretability"),
    "template_summary": ("families", "candidates"),
    "evidence_summary": ("state",),
    "judge_summary": ("recommendation", "source"),
}


def _with_unknowns(values: Any, keys: tuple[str, ...]) -> dict[str, Any]:
    """`values` with every missing key set to UNKNOWN. Present values are never overwritten."""
    filled = dict(values or {})
    for key in keys:
        filled.setdefault(key, "UNKNOWN")
    return filled


class LiveReadModelProvider:
    """UI provider backed by :class:`core.readmodels.RealReadModelProvider`."""

    marker = ""

    def __init__(self, real_provider: Any, candidate_id: str | None = None) -> None:
        self.real = real_provider
        #: The candidate this provider is live for, or `""` when nobody named one.
        #:
        #: The B2 signature's default for `submission_board` is a *fixture* identifier, and the
        #: real provider echoes whatever candidate it is asked for. So a no-argument call on a
        #: live store returns a board labelled `candidate-fixture-001` — a candidate that store
        #: has never seen. Naming one here is what lets the board and the results table below
        #: show the candidate the session is actually about.
        self.candidate_id = str(candidate_id or "")
        self._state_override: GlobalState | None = None

    @property
    def state(self) -> GlobalState:
        if self._state_override is not None:
            return self._state_override
        raw = str(getattr(getattr(self.real, "snapshot", None), "state", "")).upper()
        freshness = getattr(getattr(self.real, "snapshot", None), "state", None)
        word = getattr(freshness, "snapshot_state", raw)
        word = str(word).upper()
        # Both words, because two layers name the same condition differently: a single
        # aggregate is FRESH, while ReadModels.snapshot_state deliberately reports LIVE
        # for the all-good case -- it is written for this field. Matching only FRESH made
        # every healthy store render the BACKEND UNAVAILABLE banner.
        if word in {"LIVE", "FRESH"}:
            return GlobalState.LIVE
        if word == "STALE":
            return GlobalState.STALE
        return GlobalState.BACKEND_UNAVAILABLE

    @property
    def last_updated(self) -> str:
        return str(getattr(getattr(self.real, "snapshot", None), "last_updated", "UNKNOWN"))

    def set_state(self, state: GlobalState) -> None:
        self._state_override = GlobalState(state)

    def _dto(self, name: str, *args: Any) -> Any:
        try:
            return getattr(self.real, name)(*args)
        except Exception:
            # A live store may be empty or temporarily unavailable. Preserve the
            # DTO shape and surface UNKNOWN instead of borrowing fixture values.
            dto_name = {
                "control_tower": "ControlTowerDTO", "workspace": "HypothesisWorkspaceDTO",
                "simulation_campaign": "SimulationCampaignDTO", "quartermaster": "QuartermasterDTO",
                "evidence_packet": "EvidencePacketDTO", "council": "CouncilDTO",
                "submission_board": "SubmissionBoardDTO", "experiment_graph": "ExperimentGraphDTO",
                "research_frontier": "ResearchFrontierDTO", "pyramid_strategy": "PyramidStrategyDTO",
                "provider_health": "ProviderHealthDTO", "failure_intelligence": "FailureIntelligenceDTO",
                "system_health": "SystemHealthDTO", "audit_log": "AuditLogDTO",
                "chat_read_model": "ChatReadModelDTO", "dataset_funnel": "DatasetFunnelDTO",
                "alpha_portfolio": "AlphaPortfolioDTO", "compliance": "ComplianceDTO",
            }[name]
            cls = getattr(ui_contracts, dto_name)
            return cls(mock_marker="")

    # B2 methods: explicit forwarding keeps the adapter runtime-checkable.
    def control_tower(self):
        """Forwarded, plus the two dictionaries the dashboard subscripts by name.

        B8 measures no simulation capacity and no quota, so both arrive empty from the
        delegate -- and `part2`'s dashboard reads `simulation['active_parents']` and
        `quota['limit']` directly, which raises `KeyError` on an empty dict. The keys are
        filled with UNKNOWN rather than zeros: a zero here is a measurement nobody took,
        and §15's rule is that the word has to be visible on the screen instead.
        """
        dto = self._dto("control_tower")
        dto.simulation_capacity = _with_unknowns(dto.simulation_capacity, _CAPACITY_KEYS)
        dto.quota_state = _with_unknowns(dto.quota_state, _QUOTA_KEYS)
        return dto

    # The five entity-keyed B2 methods, each defaulting to `""` where the protocol defaults to a
    # *fixture* identifier. The protocol's defaults are right for the fixture provider and are left
    # alone there; on a live store they name an entity the store has never seen, and the real
    # provider echoes whatever it is asked for. Measured (`docs/REVIEW_PASSES.md` S-3): on the app's
    # own delegates over an empty store, `simulation_campaign()` came back
    # `campaign_id="campaign-fixture"` *and* `hypothesis_id="campaign-fixture"`, `evidence_packet()`
    # `packet_id="packet-child-01"`, `council()` a provenance block for `candidate-fixture-001`, and
    # `submission_board()` `candidate_id="candidate-fixture-001"` — which `part6` renders as its
    # panel title and binds its three approval preview buttons to.
    #
    # `""` reaches the real provider unchanged: every one of these is a lookup that finds nothing,
    # which is the honest answer, and the DTO shape is identical either way.
    def workspace(self, hypothesis_id: str = "", state: str | None = None):
        """Forwarded. `state` is accepted and not used, and that is the honest reading.

        `part2.WorkspaceData.workspace` forwards two arguments — the hypothesis and the screen's
        `workspace_state_override` — because the fixture provider builds a *different* fixture DTO
        per state, which is how a fixture previews a lifecycle it cannot reach. B2 has one parameter,
        so the adapter had one, so the Hypothesis Workspace screen raised `TypeError: workspace()
        takes from 1 to 2 positional arguments but 3 were given` before it rendered anything
        (`docs/REVIEW_PASSES.md` S-6). Accepting the argument is the fix; honouring it is not. A live
        workspace's state is folded from the store, and letting a screen ask to be shown a state the
        entity is not in is how a preview becomes a claim.

        The nine dict fields are filled to the shape the screen subscripts; see
        :data:`_WORKSPACE_KEYS`.
        """
        dto = self._dto("workspace", hypothesis_id)
        for field, keys in _WORKSPACE_KEYS.items():
            setattr(dto, field, _with_unknowns(getattr(dto, field, None), keys))
        return dto

    def simulation_campaign(self, campaign_id: str = ""): return self._dto("simulation_campaign", campaign_id)
    def quartermaster(self): return self._dto("quartermaster")
    def evidence_packet(self, packet_id: str = ""): return self._dto("evidence_packet", packet_id)

    def council(self, trial_id: str = ""):
        """Forwarded, with this provider's candidate when the screen names none.

        Unnamed, this does not reach the real provider at all. `RealReadModelProvider.council`
        refuses an empty aggregate id on purpose — "a state with no aggregate is a number with
        nothing to attribute it to" — and letting that refusal fall into :meth:`_dto`'s handler
        would hand the screen a council whose every count is `0`, which is the one reading
        `provider.py` says the counts must never have: zeros that look like no seat having failed.

        So the absence is stated instead. `unavailable_count=1` is the same substitution the real
        provider makes when no `cn_seat_outcome` row was folded, `quorum_state` says which of the
        two silences this is, and `human_review_required` stays `True` because I1 and I4 do not
        depend on data. `SubmissionBoardDTO` needs none of this: its own field defaults are already
        the safe words (`NEEDS HUMAN REVIEW`, `NOT REQUESTED`, `UNKNOWN`).
        """
        named = str(trial_id or self.candidate_id)
        if named:
            return self._dto("council", named)
        return ui_contracts.CouncilDTO(
            unavailable_count=1, quorum_state="NO CANDIDATE SELECTED",
            human_review_required=True, mock_marker="",
        )

    def submission_board(self, candidate_id: str = ""):
        """Forwarded, with this provider's candidate when the screen names none.

        `""` rather than the protocol's `"candidate-fixture-001"` as the default: an unnamed call
        must not resolve to a fixture identifier on a live store. When neither the caller nor the
        constructor names a candidate the empty string is forwarded, so the board comes back with an
        empty `candidate_id` and :meth:`result_rows` drops the row rather than tabling it.

        Forwarding `""` rather than omitting the argument is S-3's correction. Omitting it let the
        real provider apply its own B2 default, so an unnamed call still produced a board labelled
        `candidate-fixture-001`; the guard below never saw it because a fixture identifier is not
        empty. It also makes `part6.approval_binding` refuse this board by name — that function
        rejects an empty `candidate_id`, so a human approval can no longer be offered against a
        candidate nobody named (§13, I4).
        """
        return self._dto("submission_board", str(candidate_id or self.candidate_id))

    def experiment_graph(self): return self._dto("experiment_graph")
    def research_frontier(self): return self._dto("research_frontier")
    def pyramid_strategy(self): return self._dto("pyramid_strategy")
    def provider_health(self): return self._dto("provider_health")
    def failure_intelligence(self): return self._dto("failure_intelligence")

    def system_health(self):
        """Forwarded, with each component row filled to the shape the screen subscripts.

        See :data:`_HEALTH_KEYS`: `part6.system_health` reads six keys off every row by name, and the
        real provider's own `read_models` row carries none of them. Rows are copied rather than
        mutated in place, so filling the shape here cannot write UNKNOWN back into the fold that
        every other row on that screen was read through.
        """
        dto = self._dto("system_health")
        dto.components = [_with_unknowns(row, _HEALTH_KEYS) for row in dto.components]
        return dto

    def audit_log(self): return self._dto("audit_log")
    def chat_read_model(self): return self._dto("chat_read_model")

    def dataset_funnel(self, catalogue_path: str | None = None):
        """Forwarded. `catalogue_path` is accepted and cannot change the answer.

        The fixture provider reads the named CSV, so its signature has the parameter and any screen
        written against it may pass one. `RealReadModelProvider.dataset_funnel` has no parameter and
        one answer — `catalogue_available=False`, because the catalogue is a `data_fetcher/` artefact
        and B8's events say nothing about it. Accepting the argument keeps the two providers
        substitutable (`docs/REVIEW_PASSES.md` S-6); reading it here would be inventing a second
        catalogue reader next to the one that owns the file.
        """
        return self._dto("dataset_funnel")

    def alpha_portfolio(self): return self._dto("alpha_portfolio")
    def compliance(self): return self._dto("compliance")

    @staticmethod
    def _values(dto: Any) -> dict[str, Any]:
        if hasattr(dto, "to_dict"):
            return dict(dto.to_dict())
        return dict(getattr(dto, "__dict__", {}))

    def programs(self) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for row in self.control_tower().programs:
            item = dict(row)
            item.setdefault("id", item.get("entity_id", "UNKNOWN"))
            item.setdefault("name", item["id"])
            item.setdefault("state", item.get("status", "UNKNOWN"))
            item.setdefault("active_hypotheses", "UNKNOWN")
            item.setdefault("trials", "UNKNOWN")
            item.setdefault("simulation_spend", "UNKNOWN")
            item.setdefault("statistical_budget_remaining", "UNKNOWN")
            item.setdefault("submission_candidates", "UNKNOWN")
            item.setdefault("pyramid_progress", "UNKNOWN")
            item.setdefault("last_activity", self.last_updated)
            item.setdefault("attention_state", "UNKNOWN")
            rows.append(item)
        return rows

    def hypotheses(self, state: str | None = None, sort_by: str = "name") -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for row in self.control_tower().active_hypotheses:
            item = dict(row)
            item.setdefault("id", item.get("entity_id", "UNKNOWN"))
            item.setdefault("name", item.get("hypothesis_text", item["id"]))
            item.setdefault("state", item.get("status", "UNKNOWN"))
            item.setdefault("stage", item.get("state", "UNKNOWN"))
            for key in ("trials_attempted", "queued_simulations", "submitted_simulations", "evidence_ready_candidates", "submission_candidates", "attention_count"):
                item.setdefault(key, "UNKNOWN")
            if state and item["state"] != state:
                continue
            rows.append(item)
        return sorted(rows, key=lambda row: str(row.get(sort_by, "")))

    def program_detail(self, program_id: str) -> dict[str, Any]:
        item = next((row for row in self.programs() if row.get("id") == program_id), {"id": program_id, "state": "UNKNOWN"})
        result = dict(item)
        result.setdefault("active_workspaces", self.hypotheses())
        result.setdefault("submission_history", [])
        result.setdefault("audit_history", [])
        return result

    def attention(self) -> list[dict[str, Any]]:
        """The aggregated queue as the compatibility rows `part2` renders.

        `source` is emitted next to `category` because these rows are read back by
        :func:`aggregate_attention` when the *shell* aggregates over this provider: without it the
        outer pass relabels every row `control-plane` and the council, provider and failure
        provenance is lost one hop from where it was computed. `target` is the entity or nothing,
        for the same round trip: the source word is not an entity id, and substituting it made the
        second pass read a different row than the first and list the finding twice.
        """
        return [
            {"id": f"live-attention-{index}", "severity": item.severity, "category": item.source,
             "source": item.source, "label": item.title, "target": item.entity_id,
             "navigation_target": item.route, "state": item.state}
            for index, item in enumerate(aggregate_attention(self.real), 1)
        ]

    def dataset_catalogue(self) -> list[dict[str, Any]]:
        """Read local metadata only; no fixture annotations are added.

        `catalogue_index` is the row's position and nothing more — `part3` uses it as the
        tree `iid` and then looks the row back up by it, so a row without one cannot be
        selected. `decision_reason` is UNKNOWN because no decision was made here either.
        """
        path = Path(__file__).resolve().parents[2] / "constants" / "data_fields_cache_USA_1_TOP3000.json"
        try:
            import json
            rows = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        return [
            dict(row, catalogue_index=index, source=str(path), decision="UNKNOWN",
                 decision_reason="UNKNOWN", provenance_state="UNKNOWN")
            for index, row in enumerate(rows)
        ]

    def template_lab(self) -> dict[str, Any]:
        return {"families": [], "candidates": [], "state": "UNKNOWN", "message": "NO PERSISTED TEMPLATE READ MODEL"}

    def knowledge_bundle(self) -> dict[str, Any]:
        # `open_items` is read with [...] by part3's knowledge screen. Empty is the honest
        # value -- no bundle was ingested, so there is no open question to show -- but the
        # key has to exist for the screen that would show none.
        return {"sources": [], "open_items": [], "availability": "UNKNOWN",
                "state": "UNKNOWN", "message": "KNOWLEDGE BUNDLE NOT INGESTED"}

    def simulation_campaigns(self) -> list[Any]:
        campaign = self.simulation_campaign()
        return [] if not campaign.campaign_id else [campaign]

    def queue_items(self) -> list[dict[str, Any]]:
        return [dict(row) for row in self.quartermaster().reservations]

    def result_rows(self) -> list[dict[str, Any]]:
        """One row for the candidate this provider is live for, or no rows at all.

        The empty list is the honest answer to "which candidates does this store hold?" — a
        question B8's read model cannot answer, because `submission_board` is keyed by a candidate
        the caller supplies and there is no `candidates()` method to enumerate. Returning the
        protocol's default id instead would put `candidate-fixture-001` in the results table of a
        live session, which is the one thing §11.2 forbids: a fixture identifier presented as a
        measurement.
        """
        if not self.candidate_id:
            return []
        board = self.submission_board()
        if not board.candidate_id or board.candidate_id == "UNKNOWN":
            return []
        return [{"candidate_id": board.candidate_id, "expression": board.expression,
                 "expression_hash": board.expression_hash, "configuration_hash": board.configuration_hash,
                 "status": board.eligibility, "gate": board.eligibility,
                 "evidence_packet": board.evidence_packet_hash, "packet_hash": board.evidence_packet_hash,
                 "metric_availability": "UNKNOWN", "metric_source": "B8 read model"}]

    def governance(self) -> dict[str, Any]:
        return {
            "program": {"reserved": "UNKNOWN", "consumed": "UNKNOWN", "remaining": "UNKNOWN", "state": "UNKNOWN"},
            "hypothesis": {"reserved": "UNKNOWN", "consumed": "UNKNOWN", "remaining": "UNKNOWN", "state": "UNKNOWN"},
            "family": {"reserved": "UNKNOWN", "consumed": "UNKNOWN", "remaining": "UNKNOWN", "state": "UNKNOWN"},
            "attempts": {"total": "UNKNOWN", "submitted": "UNKNOWN", "rejected": "UNKNOWN", "failed": "UNKNOWN", "pre_screen_rejected": "UNKNOWN"},
            "confirmation": {"test_period": "UNKNOWN", "state": "UNKNOWN", "sweep_allowed": False},
            "dsr": {"state": "UNKNOWN", "comparables": "UNKNOWN"},
            "pbo": {"state": "UNKNOWN", "cscv_ready": False},
            "selection_adjustment": {"state": "UNKNOWN", "family_size": "UNKNOWN", "discount": "UNKNOWN"},
            "evidence_sufficiency": "UNKNOWN", "failed_attempts": [], "rejected_attempts": [],
        }


__all__ = ["LiveReadModelProvider"]
