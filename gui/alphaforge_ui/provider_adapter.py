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

    def workspace(self, hypothesis_id: str = "hyp-fixture"): return self._dto("workspace", hypothesis_id)
    def simulation_campaign(self, campaign_id: str = "campaign-fixture"): return self._dto("simulation_campaign", campaign_id)
    def quartermaster(self): return self._dto("quartermaster")
    def evidence_packet(self, packet_id: str = "packet-child-01"): return self._dto("evidence_packet", packet_id)
    def council(self, trial_id: str = "candidate-fixture-001"): return self._dto("council", trial_id)
    def submission_board(self, candidate_id: str = ""):
        """Forwarded, with this provider's candidate when the screen names none.

        `""` rather than the protocol's `"candidate-fixture-001"` as the default: an unnamed call
        must not resolve to a fixture identifier on a live store. When neither the caller nor the
        constructor names a candidate, the protocol default is used unchanged — the DTO shape is
        the contract — and :meth:`result_rows` drops the row rather than tabling it.
        """
        named = str(candidate_id or self.candidate_id)
        return self._dto("submission_board", named) if named else self._dto("submission_board")

    def experiment_graph(self): return self._dto("experiment_graph")
    def research_frontier(self): return self._dto("research_frontier")
    def pyramid_strategy(self): return self._dto("pyramid_strategy")
    def provider_health(self): return self._dto("provider_health")
    def failure_intelligence(self): return self._dto("failure_intelligence")
    def system_health(self): return self._dto("system_health")
    def audit_log(self): return self._dto("audit_log")
    def chat_read_model(self): return self._dto("chat_read_model")
    def dataset_funnel(self): return self._dto("dataset_funnel")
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
