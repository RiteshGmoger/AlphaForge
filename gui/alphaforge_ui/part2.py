"""Fixture-backed Part 2 screens: Control Tower, Programs, and Workspace."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Any, Mapping

from .components import PALETTE, StateTimeline, StatusBadge, UnknownStateBanner, label
from .contracts import GlobalState, HypothesisWorkspaceDTO


HYPOTHESIS_STATES = (
    "DRAFT", "SCOUTING", "PLAN_READY", "TEMPLATE_REVIEW",
    "READY_FOR_SIMULATION", "RUNNING", "ANALYZING", "SWEEP_PENDING",
    "PROMOTION_REVIEW", "ALIVE", "PROMOTED", "PAUSED", "KILLED", "FAILED",
)

ALLOWED_RECOMMENDATIONS = (
    "CONTINUE", "NARROW", "SWEEP_PENDING", "CONFIRMATION_READY",
    "PROMOTION_REVIEW", "KILL RECOMMENDED", "PAUSED",
    "INSUFFICIENT EVIDENCE", "UNKNOWN",
)

STATE_CONTROLS = {
    "DRAFT": ("Edit", "Validate", "Delete draft"),
    "SCOUTING": ("Pause", "Stop"),
    "PLAN_READY": ("Open", "Freeze"),
    "TEMPLATE_REVIEW": ("Review", "Approve", "Reject"),
    "READY_FOR_SIMULATION": ("Start campaign",),
    "RUNNING": ("Pause", "Stop"),
    "ANALYZING": ("Open evidence", "Retry failed analysis"),
    "SWEEP_PENDING": ("Authorize sweep", "Pause"),
    "PROMOTION_REVIEW": ("Open board", "Mark review"),
    "ALIVE": ("Pause", "Kill", "Start approved next round"),
    "PROMOTED": ("Open submission/evidence",),
    "PAUSED": ("Resume", "Stop"),
    "KILLED": ("Revive via new version",),
    "FAILED": ("Retry infrastructure", "Inspect failure"),
}

INERT_COMMANDS = {
    "Create program": "CREATE_PROGRAM",
    "Create hypothesis": "CREATE_HYPOTHESIS",
    "Start research": "START_RESEARCH",
    "Pause": "PAUSE_HYPOTHESIS",
    "Resume": "RESUME_HYPOTHESIS",
    "Stop": "STOP_HYPOTHESIS",
    "Acknowledge": "NOTIFICATION_ACKNOWLEDGE",
    "Pause all": "PAUSE_HYPOTHESIS",
    "Resume all": "RESUME_HYPOTHESIS",
}

TIMELINE_FILTER_FIELDS = ("event_type", "actor", "date", "severity", "entity", "evidence_packet")

FIXTURE_NAVIGATION = {
    "Open": "hypothesis_workspaces",
    "Review": "template_lab",
    "Open evidence": "results",
    "Open board": "submission_board",
    "Open submission/evidence": "submission_board",
    "Inspect failure": "failure_intelligence",
}


def controls_for_state(state: str) -> tuple[str, ...]:
    if state not in STATE_CONTROLS:
        raise ValueError(f"Unknown hypothesis state: {state}")
    return STATE_CONTROLS[state]


def filter_timeline(events: list[dict[str, Any]], filters: Mapping[str, str]) -> list[dict[str, Any]]:
    """Return fixture events matching every selected non-ALL timeline filter."""
    rows = events
    for field in TIMELINE_FILTER_FIELDS:
        selected = filters.get(field, "ALL")
        if selected != "ALL":
            rows = [row for row in rows if str(row.get(field, "UNKNOWN")) == selected]
    return rows


def hypothesis_fixture(state: str = "RUNNING", identifier: str = "hyp-fixture", name: str = "Value + quality") -> dict[str, Any]:
    if state not in HYPOTHESIS_STATES:
        raise ValueError(f"Unknown hypothesis state: {state}")
    stage = {
        "DRAFT": "INTAKE", "SCOUTING": "SCOUT", "PLAN_READY": "PLAN",
        "TEMPLATE_REVIEW": "TEMPLATES", "READY_FOR_SIMULATION": "READY",
        "RUNNING": "SIMULATION", "ANALYZING": "ANALYSIS", "SWEEP_PENDING": "SWEEP",
        "PROMOTION_REVIEW": "PROMOTION", "ALIVE": "RESEARCH", "PROMOTED": "SUBMITTED",
        "PAUSED": "PAUSED", "KILLED": "CLOSED", "FAILED": "INFRASTRUCTURE",
    }[state]
    return {
        "id": identifier, "name": name, "state": state, "stage": stage,
        "trials_attempted": 12, "queued_simulations": 2 if state == "RUNNING" else 0,
        "submitted_simulations": 8 if state in {"ANALYZING", "PROMOTION_REVIEW", "ALIVE", "PROMOTED"} else 0,
        "evidence_ready_candidates": 1 if state in {"PROMOTION_REVIEW", "ALIVE", "PROMOTED"} else 0,
        "submission_candidates": 1 if state in {"PROMOTION_REVIEW", "PROMOTED"} else 0,
        "attention_count": 1 if state in {"PAUSED", "KILLED", "FAILED", "SWEEP_PENDING"} else 0,
        "last_event": f"HypothesisStateChanged: {state}",
    }


def workspace_fixture(updated: str, hypothesis_id: str = "hyp-fixture", state: str = "RUNNING") -> HypothesisWorkspaceDTO:
    hypothesis = hypothesis_fixture(state, hypothesis_id)
    stage_names = ("Hypothesis", "Pyramid target", "Scout", "Provenance", "Preregistration", "Template families", "G0 validation", "Human template approval", "Quartermaster", "Simulation", "Council", "Gates", "Hypothesis Judge", "Submission Board")
    stages = [{"name": name, "status": "COMPLETE" if i < 3 else ("CURRENT" if i == 3 else "PENDING"), "started_at": updated, "completed_at": updated if i < 3 else None, "evidence_packet": "packet-fixture" if i < 3 else None, "blocker": None, "retryable": False} for i, name in enumerate(stage_names)]
    date = updated[:10]
    timeline_seed = (
        ("HypothesisCreated", "human", "Fixture hypothesis created | v1", "INFO", hypothesis_id, "packet-intake"),
        ("HypothesisVersionCreated", "human", "Immutable version v1", "INFO", hypothesis_id, "packet-intake"),
        ("PreregistrationFrozen", "human", "Test period frozen for immutable v1", "NOTICE", hypothesis_id, "packet-prereg"),
        ("ScoutStarted", "control-plane", "Fixture scout started | v1", "NOTICE", hypothesis_id, "packet-scout"),
        ("DatasetEligibilityRecorded", "deterministic-validator", "Dataset selected; an ineligible field was rejected", "INFO", hypothesis_id, "packet-scout"),
        ("ScoutCompleted", "control-plane", "Fixture scout completed | v1", "INFO", hypothesis_id, "packet-scout"),
        ("TemplateFamilyCreated", "research-model", "Bounded template family created", "NOTICE", hypothesis_id, "packet-template"),
        ("TemplateCandidateValidated", "deterministic-validator", "Candidate passed fixture G0 validation", "INFO", hypothesis_id, "packet-template"),
        ("TemplateCandidateRejected", "deterministic-validator", "Rejected attempt counted in statistical budget", "WARNING", hypothesis_id, "packet-template"),
        ("TemplateSetApproved", "human", "Fixture template set approved", "NOTICE", hypothesis_id, "packet-template"),
        ("ReservationCreated", "quartermaster", "Fixture parent capacity reserved", "INFO", hypothesis_id, "packet-simulation"),
        ("SimulationQueued", "control-plane", "Fixture simulation queued", "INFO", hypothesis_id, "packet-simulation"),
        ("SimulationSubmitted", "worldquant-fixture", "Fixture simulation accepted externally", "NOTICE", hypothesis_id, "packet-simulation"),
        ("SimulationParentCompleted", "worldquant-fixture", "Parent completed; child results fetched separately", "NOTICE", hypothesis_id, "packet-simulation"),
        ("SimulationChildCompleted", "worldquant-fixture", "Child result recorded independently", "NOTICE", hypothesis_id, "packet-simulation"),
        ("EvidencePacketCreated", "deterministic-evidence", "Evidence packet persisted in fixture read model", "INFO", hypothesis_id, "packet-evidence"),
        ("ReviewCompleted", "model-council", "Fixture model review completed; no binding veto", "NOTICE", hypothesis_id, "packet-evidence"),
        ("CouncilDisagreement", "model-council", "Disagreement requires human review", "WARNING", hypothesis_id, "packet-evidence"),
        ("GateDecisionCreated", "deterministic-gate", "Gate result recorded without model veto", "BLOCKED", hypothesis_id, "packet-gate"),
        ("SweepAuthorized", "human", "Bounded fixture sweep authorized", "NOTICE", hypothesis_id, "packet-gate"),
        ("NotificationRaised", "control-plane", "Human approval notification raised", "CRITICAL", hypothesis_id, "packet-gate"),
        ("HumanApprovalRecorded", "human", "Fixture submission approval recorded", "INFO", hypothesis_id, "packet-gate"),
        ("HypothesisStateChanged", "human", f"Current state {state} | v1", "NOTICE", hypothesis_id, "packet-gate"),
        ("HypothesisStateChanged", "human", "Hypothesis paused then killed with recorded reason", "WARNING", hypothesis_id, "packet-gate"),
        ("HypothesisVersionCreated", "human", "Revival creates new immutable version v2", "INFO", f"{hypothesis_id}-v2", "packet-revival"),
    )
    timeline = [
        {
            "state": event_type, "event_type": event_type, "actor": actor,
            "timestamp": updated, "date": date, "reason": reason, "severity": severity,
            "entity": entity, "evidence_packet": packet,
        }
        for event_type, actor, reason, severity, entity, packet in timeline_seed
    ]
    recommendation = {"RUNNING": "CONTINUE", "PAUSED": "PAUSED", "KILLED": "KILL RECOMMENDED", "FAILED": "UNKNOWN", "PROMOTION_REVIEW": "PROMOTION_REVIEW"}.get(state, "INSUFFICIENT EVIDENCE")
    preregistration_state = "DRAFT" if state in {"DRAFT", "SCOUTING"} else "FROZEN"
    return HypothesisWorkspaceDTO(
        hypothesis={**hypothesis, "statement": "Quality-adjusted value signals persist after neutralization.", "economic_mechanism": "Slow-moving fundamentals can proxy for durable risk compensation.", "alpha_type": "REGULAR"},
        version={"id": f"{hypothesis_id}-v1", "number": 1, "immutable": True},
        lifecycle={"state": state, "allowed_states": list(HYPOTHESIS_STATES)},
        preregistration={
            "status": preregistration_state,
            "hypothesis_version": f"{hypothesis_id}-v1",
            "allowed_datasets": ["analyst4", "fundamental2"],
            "allowed_operators": ["group_rank", "ts_rank", "ts_delta"],
            "allowed_settings": {"decay": [5, 10, 15], "neutralization": ["SUBINDUSTRY"]},
            "region": "USA", "delay": 1, "universe": "TOP3000",
            "test_period": "P1Y6M", "test_period_state": preregistration_state,
            "maximum_templates": 2, "maximum_sweep_variants": 12, "maximum_rounds": 3,
            "statistical_budget": 36,
            "stopping_rule": "Stop after 3 rounds, 36 candidates, or exhausted statistical budget.",
            "discovery_confirmation_boundary": "Discovery uses IS; the final P1Y6M testPeriod is confirmation and may not be swept.",
            "rule_bundle_hash": "fixture-rule-bundle-hash",
            "knowledge_bundle_hash": "fixture-knowledge-hash",
            "created_by": "human fixture",
            "frozen_timestamp": updated if preregistration_state == "FROZEN" else None,
        },
        pyramid_target={"region": "USA", "delay": 1, "category": "Value", "bucket": "USA-D1-Value"},
        budget={"attempted": 12, "failed": 1, "rejected": 2, "remaining": "UNVERIFIED", "interpretability": "UNVERIFIED"},
        pipeline_stages=stages,
        template_summary={"families": 1, "candidates": 2, "approval_state": "AWAITING HUMAN APPROVAL"},
        campaign_summary={"queued": hypothesis["queued_simulations"], "submitted": hypothesis["submitted_simulations"]},
        evidence_summary={"state": "INSUFFICIENT EVIDENCE", "packet_id": "packet-fixture"},
        council_summary={"state": "NOT YET IMPLEMENTED"}, judge_summary={"recommendation": recommendation, "source": "Hypothesis Judge fixture"},
        frontier_summary={"state": "NOT YET IMPLEMENTED"}, failures=[{"label": "Infrastructure failure", "state": "UNVERIFIED"}],
        attention=[{"id": "attention-hypothesis", "severity": "WARNING" if state in {"PAUSED", "FAILED"} else "NOTICE", "label": "Human review required", "target": hypothesis_id}],
        audit_summary=timeline, last_updated=updated,
    )


class Part2FixtureData:
    """Compatibility adapter over the Part 1 fixture provider."""

    def __init__(self, updated: str, provider: Any | None = None) -> None:
        if provider is None:
            from .fixtures import FixtureReadModelProvider
            provider = FixtureReadModelProvider()
            provider._updated = updated
        self.provider = provider
        self.updated = provider.last_updated

    def programs(self) -> list[dict[str, Any]]:
        return self.provider.programs()

    def hypotheses(self, state: str | None = None, sort_by: str = "name") -> list[dict[str, Any]]:
        return self.provider.hypotheses(state, sort_by)

    def program(self, program_id: str) -> dict[str, Any]:
        return self.provider.program_detail(program_id)

    def workspace(self, hypothesis_id: str, state: str | None = None) -> HypothesisWorkspaceDTO:
        return self.provider.workspace(hypothesis_id, state)

    def attention(self) -> list[dict[str, Any]]:
        return self.provider.attention()


class Part2Screens:
    def __init__(self, shell: Any) -> None:
        self.shell = shell
        self.data = Part2FixtureData(shell.provider.last_updated, shell.provider)
        self.selected_program = "program-fixture"
        self.selected_hypothesis = "hyp-fixture"
        self.workspace_tab = "Overview"
        self.filter_state: str | None = None
        self.sort_by = "name"
        self.attention_open = False
        self.workspace_state_override: str | None = None
        self.timeline_filters = {field: "ALL" for field in TIMELINE_FILTER_FIELDS}

    def can_render(self, route: str) -> bool:
        return route in {"control_tower", "programs", "hypothesis_workspaces"}

    def render(self, route: str) -> None:
        if route == "control_tower": self.control_tower()
        elif route == "programs": self.programs()
        elif route == "hypothesis_workspaces": self.workspace()

    def _page(self, title: str) -> tk.Frame:
        main = self.shell.main
        label(main, self.shell.marker, bg=PALETTE["background"], fg=PALETTE["amber"], font=("TkDefaultFont", 9, "bold")).pack(anchor=tk.W, padx=16, pady=(12, 4))
        label(main, title, bg=PALETTE["background"], font=("TkDefaultFont", 15, "bold")).pack(anchor=tk.W, padx=16)
        if self.shell.provider.state is not GlobalState.LIVE:
            UnknownStateBanner(main, what=self.shell.provider.state.value, why="Read model is fixture-backed and not live", blocked="No consequential action can safely happen").pack(fill=tk.X, padx=16, pady=(8, 0))
        content = tk.Frame(main, bg=PALETTE["background"]); content.pack(fill=tk.BOTH, expand=True, padx=16, pady=10)
        return content

    def _inert(self, parent: tk.Misc, text: str) -> tk.Button:
        command = INERT_COMMANDS.get(text, text.upper().replace(" ", "_"))
        return tk.Button(parent, text=f"{text} — BACKEND REQUIRED", state=tk.DISABLED, disabledforeground=PALETTE["muted"], bg=PALETTE["surface_alt"], relief=tk.FLAT, takefocus=True, name=f"inert_{command.lower()}")

    def _panel(self, parent: tk.Misc, title: str) -> tk.Frame:
        frame = tk.Frame(parent, bg=PALETTE["surface"], highlightthickness=1, highlightbackground=PALETTE["border"])
        label(frame, title, font=("TkDefaultFont", 10, "bold"), padx=8, pady=6).pack(anchor=tk.W)
        return frame

    def control_tower(self) -> None:
        content = self._page("Control Tower")
        toolbar = tk.Frame(content, bg=PALETTE["background"]); toolbar.pack(fill=tk.X, pady=(0, 8))
        for text, action in (("Open hypotheses", lambda: self.shell.navigate("hypothesis_workspaces")), ("Open queue", lambda: self.shell.navigate("queue")), ("Open quartermaster", lambda: self.shell.navigate("quartermaster")), ("Open attention", self.toggle_attention)):
            tk.Button(toolbar, text=text, command=action, bg=PALETTE["surface_alt"], fg=PALETTE["cyan"], relief=tk.FLAT, takefocus=True).pack(side=tk.LEFT, padx=(0, 5))
        self._inert(toolbar, "Pause all").pack(side=tk.LEFT, padx=5); self._inert(toolbar, "Resume all").pack(side=tk.LEFT)
        filters = tk.Frame(content, bg=PALETTE["background"]); filters.pack(fill=tk.X, pady=(0, 6))
        label(filters, "Hypotheses", fg=PALETTE["muted"]).pack(side=tk.LEFT, padx=(0, 5))
        state_var = tk.StringVar(value=self.filter_state or "ALL")
        state_box = ttk.Combobox(filters, textvariable=state_var, values=("ALL",) + HYPOTHESIS_STATES, state="readonly", width=23)
        state_box.pack(side=tk.LEFT, padx=3)
        state_box.bind("<<ComboboxSelected>>", lambda _event: self._set_filter(state_var.get()))
        sort_var = tk.StringVar(value=self.sort_by)
        label(filters, "Sort", fg=PALETTE["muted"]).pack(side=tk.LEFT, padx=(12, 5))
        sort_box = ttk.Combobox(filters, textvariable=sort_var, values=("name", "state", "stage", "trials_attempted"), state="readonly", width=18)
        sort_box.pack(side=tk.LEFT, padx=3)
        sort_box.bind("<<ComboboxSelected>>", lambda _event: self._set_sort(sort_var.get()))
        active = self._panel(content, "Active hypotheses"); active.pack(fill=tk.X, pady=4)
        rows = self.data.hypotheses(self.filter_state, self.sort_by)
        for row in rows:
            line = tk.Frame(active, bg=PALETTE["surface"]); line.pack(fill=tk.X, padx=8, pady=3)
            tk.Button(line, text=f"{row['name']} ({row['id']})", command=lambda hid=row["id"]: self.open_workspace(hid), bg=PALETTE["surface"], fg=PALETTE["cyan"], relief=tk.FLAT, anchor=tk.W, takefocus=True).pack(side=tk.LEFT)
            StatusBadge(line, row["state"]).pack(side=tk.LEFT, padx=8)
            label(line, f"Stage {row['stage']} | trials {row['trials_attempted']} | queued {row['queued_simulations']} | candidates {row['submission_candidates']} | attention {row['attention_count']}", fg=PALETTE["muted"]).pack(side=tk.LEFT)
        snapshot = self.shell.provider.control_tower()
        simulation = snapshot.simulation_capacity
        quota = snapshot.quota_state
        capacity = self._panel(content, "Simulation capacity"); capacity.pack(fill=tk.X, pady=4)
        label(capacity, (f"Active parents {simulation['active_parents']} | Reserved {simulation['reserved_parents']} | Queued {simulation['queued_parents']} | Children in flight {simulation['children_in_flight']} | "
                         f"Platform max {simulation['platform_max_parents']} [VERIFIED] | Project ceiling {simulation['project_ceiling']} [PROJECT DEFAULT]\n"
                         f"Daily limit {quota['limit']} | Remaining {quota['remaining']} | Reset {quota['reset']} | Source: {quota['source']} | Captured: {quota['captured_at']} | "
                         f"Safety floor {quota['safety_floor']} | Reconciliation {simulation['reconciliation_count']}"), fg=PALETTE["muted"], justify=tk.LEFT, wraplength=950, padx=8, pady=6).pack(anchor=tk.W)
        portfolio = self.shell.provider.alpha_portfolio()
        gates = self._panel(content, "Expert gates / submission calendar"); gates.pack(fill=tk.X, pady=4)
        label(gates, "Combined Alpha Performance: -0.56 | gap +1.06 | Distinct submission days: 6 / 20", fg=PALETTE["amber"], wraplength=900, padx=8, pady=4).pack(anchor=tk.W)
        lower = tk.Frame(content, bg=PALETTE["background"]); lower.pack(fill=tk.BOTH, expand=True)
        attention = self._panel(lower, "Research attention"); attention.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(0, 4), pady=4)
        for item in self.data.attention():
            row = tk.Frame(attention, bg=PALETTE["surface"]); row.pack(fill=tk.X, padx=8, pady=2); StatusBadge(row, item["severity"]).pack(side=tk.LEFT); label(row, f"{item['category']}: {item['label']}", fg=PALETTE["muted"]).pack(side=tk.LEFT, padx=6)
        pyramid = self._panel(lower, "Pyramid progress"); pyramid.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(4, 0), pady=4)
        label(pyramid, "USA-D1-Value | 0 / 3 submitted | Multiplier UNVERIFIED | Coverage: INSUFFICIENT EVIDENCE\nEvidence source: fixture knowledge bundle. Not ranked by Sharpe.", fg=PALETTE["muted"], justify=tk.LEFT, padx=8, pady=6).pack(anchor=tk.W)
        learning = self._panel(content, "Recent learning"); learning.pack(fill=tk.X, pady=4); label(learning, "NOT AVAILABLE — no persisted Lessons Learned, Failure Intelligence, Notebook, or Digest snapshot.", fg=PALETTE["muted"], padx=8, pady=6).pack(anchor=tk.W)

    def programs(self) -> None:
        content = self._page("Research Programs")
        bar = tk.Frame(content, bg=PALETTE["background"]); bar.pack(fill=tk.X, pady=(0, 8)); self._inert(bar, "Create program").pack(side=tk.LEFT)
        for program in self.data.programs():
            card = self._panel(content, program["name"]); card.pack(fill=tk.X, pady=4)
            label(card, f"State {program['state']} | Active hypotheses {program['active_hypotheses']} | Trials {program['trials']} | Simulation spend {program['simulation_spend']} | Budget {program['statistical_budget_remaining']} | Candidates {program['submission_candidates']} | Pyramid {program['pyramid_progress']} | Attention {program['attention_state']}", fg=PALETTE["muted"], wraplength=900, justify=tk.LEFT, padx=8).pack(anchor=tk.W)
            tk.Button(card, text="Open program detail", command=lambda pid=program["id"]: self.program_detail(pid), bg=PALETTE["surface_alt"], fg=PALETTE["cyan"], relief=tk.FLAT, takefocus=True).pack(anchor=tk.W, padx=8, pady=6)

    def program_detail(self, program_id: str) -> None:
        self.selected_program = program_id
        self.shell._set_context(program_id, None)
        for child in self.shell.main.winfo_children(): child.destroy()
        program = self.data.program(program_id); content = self._page(f"Program · {program.get('name', program_id)}")
        self._inert(content, "Create hypothesis").pack(anchor=tk.W, pady=(0, 8))
        for title, text in (("Objective", program.get("objective", "UNKNOWN")), ("Foundation version", program.get("foundation_version", "UNKNOWN")), ("Knowledge bundle", program.get("knowledge_bundle_hash", "UNKNOWN")), ("Policy versions", ", ".join(program.get("policy_versions", [])) or "UNKNOWN"), ("Global budget", program.get("statistical_budget_remaining", "UNVERIFIED")), ("Submission history", "No persisted records"), ("Audit history", "ProgramCreated — fixture")):
            panel = self._panel(content, title); panel.pack(fill=tk.X, pady=3); label(panel, str(text), fg=PALETTE["muted"], padx=8, pady=5).pack(anchor=tk.W)
        workspaces = self._panel(content, "Active workspaces"); workspaces.pack(fill=tk.X, pady=3)
        for item in program["active_workspaces"]:
            tk.Button(workspaces, text=f"{item['name']} — {item['state']}", command=lambda hid=item["id"]: self.open_workspace(hid), bg=PALETTE["surface"], fg=PALETTE["cyan"], relief=tk.FLAT, takefocus=True).pack(anchor=tk.W, padx=8, pady=2)

    def open_workspace(self, hypothesis_id: str) -> None:
        self.selected_hypothesis = hypothesis_id; self.workspace_state_override = None; self.workspace_tab = "Overview"; self.shell._set_context(self.selected_program, hypothesis_id); self.shell.navigate("hypothesis_workspaces")

    def workspace(self) -> None:
        dto = self.data.workspace(self.selected_hypothesis, self.workspace_state_override); content = self._page(f"Hypothesis Workspace · {dto.hypothesis['name']}")
        header = self._panel(content, "Workspace header"); header.pack(fill=tk.X, pady=(0, 6))
        StatusBadge(header, dto.lifecycle["state"]).pack(side=tk.LEFT, padx=8, pady=6)
        label(header, f"ID {dto.hypothesis['id']} | Immutable v{dto.version['number']} | {dto.pyramid_target['bucket']} | {dto.hypothesis['alpha_type']} | Recommendation {dto.judge_summary['recommendation']} ({dto.judge_summary['source']}) | Evidence {dto.evidence_summary['state']} | Updated {dto.last_updated}", fg=PALETTE["muted"], wraplength=900, justify=tk.LEFT).pack(side=tk.LEFT, padx=6)
        state_var = tk.StringVar(value=dto.lifecycle["state"])
        state_box = ttk.Combobox(header, textvariable=state_var, values=HYPOTHESIS_STATES, state="readonly", width=24)
        state_box.pack(side=tk.RIGHT, padx=8)
        state_box.bind("<<ComboboxSelected>>", lambda _event: self._set_workspace_state(state_var.get()))
        body = tk.Frame(content, bg=PALETTE["background"]); body.pack(fill=tk.BOTH, expand=True)
        lifecycle = self._panel(body, "Lifecycle"); lifecycle.pack(side=tk.LEFT, fill=tk.Y, padx=(0, 5))
        for stage in dto.pipeline_stages: label(lifecycle, f"{stage['name']}: {stage['status']}", fg=PALETTE["muted"], font=("TkDefaultFont", 8), padx=6, pady=1).pack(anchor=tk.W)
        center = tk.Frame(body, bg=PALETTE["background"]); center.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        tabs = tk.Frame(center, bg=PALETTE["background"]); tabs.pack(fill=tk.X)
        for tab in ("Overview", "Timeline", "Preregistration", "Dataset Intelligence", "Template Lab", "Experiment Graph", "Campaigns", "Results", "Council", "Frontier", "Failures", "Audit"):
            tk.Button(tabs, text=tab, command=lambda name=tab: self.set_workspace_tab(name), bg=PALETTE["surface_alt"] if tab == self.workspace_tab else PALETTE["surface"], fg=PALETTE["cyan"] if tab == self.workspace_tab else PALETTE["muted"], relief=tk.FLAT, takefocus=True).pack(side=tk.LEFT, padx=1)
        surface = self._panel(center, self.workspace_tab); surface.pack(fill=tk.BOTH, expand=True, pady=5)
        if self.workspace_tab == "Overview": self._workspace_overview(surface, dto)
        elif self.workspace_tab == "Timeline": self._timeline(surface, dto)
        elif self.workspace_tab in {"Preregistration", "Dataset Intelligence", "Template Lab"}: self.shell.part3.render_workspace_surface(surface, self.workspace_tab, dto)
        elif self.workspace_tab == "Campaigns": self.shell.part4.render_workspace_surface(surface, self.workspace_tab, dto)
        elif self.workspace_tab in {"Results", "Council"}: self.shell.part5.render_workspace_surface(surface, self.workspace_tab, dto)
        elif self.workspace_tab in {"Experiment Graph", "Frontier", "Failures", "Audit"}: self.shell.part6.render_workspace_surface(surface, self.workspace_tab, dto)
        else: label(surface, "NOT YET IMPLEMENTED — belongs to a later UI part.", fg=PALETTE["muted"], padx=8, pady=8).pack(anchor=tk.W)
        rail = self._panel(body, "Attention and next action"); rail.pack(side=tk.RIGHT, fill=tk.Y, padx=(5, 0))
        label(rail, f"Blocker: {dto.evidence_summary['state']}\nHuman action: Review evidence\nNext backend action: BACKEND REQUIRED\nBudget: {dto.budget['remaining']}\nQuota impact: UNKNOWN\nStrong evidence: none claimed", fg=PALETTE["muted"], justify=tk.LEFT, padx=8, pady=6).pack(anchor=tk.W)
        # `controls_for_state` raises on a word it does not know, and a live workspace's word is
        # `UNKNOWN` — the adapter fills the shape the line above subscripts, and an unmeasured
        # lifecycle has no state to fill it with. Naming the reason rather than showing an empty
        # rail: every control below is a consequential action, and "no control is offered" and "this
        # entity has no controls in this state" are different sentences (`docs/REVIEW_PASSES.md` S-6).
        offered = controls_for_state(dto.lifecycle["state"]) if dto.lifecycle["state"] in STATE_CONTROLS else ()
        if not offered:
            label(rail, f"No control is offered: lifecycle state is {dto.lifecycle['state']}", fg=PALETTE["amber"], wraplength=200, justify=tk.LEFT, padx=8, pady=4).pack(anchor=tk.W)
        for control in offered:
            if control in FIXTURE_NAVIGATION:
                tk.Button(rail, text=control, command=lambda route=FIXTURE_NAVIGATION[control]: self.shell.navigate(route), bg=PALETTE["surface_alt"], fg=PALETTE["cyan"], relief=tk.FLAT, takefocus=True).pack(fill=tk.X, padx=8, pady=2)
            else: self._inert(rail, control).pack(fill=tk.X, padx=8, pady=2)
        if dto.lifecycle["state"] == "DRAFT":
            self._inert(rail, "Start research").pack(fill=tk.X, padx=8, pady=2)

    def _workspace_overview(self, parent: tk.Misc, dto: HypothesisWorkspaceDTO) -> None:
        fields = (("Hypothesis statement", dto.hypothesis["statement"]), ("Economic mechanism", dto.hypothesis["economic_mechanism"]), ("Version", f"v{dto.version['number']} immutable"), ("Target", dto.pyramid_target["bucket"]), ("Alpha type", dto.hypothesis["alpha_type"]), ("Test period", f"{dto.preregistration['test_period']} — {dto.preregistration['test_period_state']}"), ("Dataset count", "UNVERIFIED"), ("Operator count", "UNVERIFIED"), ("Template families", dto.template_summary["families"]), ("Candidates", dto.template_summary["candidates"]), ("Trials", dto.budget["attempted"]), ("Failed attempts", dto.budget["failed"]), ("Rejected attempts", dto.budget["rejected"]), ("Current gate", "INSUFFICIENT EVIDENCE"), ("Submission candidates", dto.hypothesis["submission_candidates"]), ("Family size", dto.template_summary["candidates"]), ("Statistical interpretability", dto.budget["interpretability"]), ("Next recommended action", f"{dto.judge_summary['recommendation']} — source: {dto.judge_summary['source']}"))
        for title, value in fields: label(parent, f"{title}: {value}", fg=PALETTE["muted"], anchor=tk.W, padx=8, pady=2, wraplength=750, justify=tk.LEFT).pack(fill=tk.X)

    def _timeline(self, parent: tk.Misc, dto: HypothesisWorkspaceDTO) -> None:
        filters = tk.Frame(parent, bg=PALETTE["surface"]); filters.pack(fill=tk.X, padx=6, pady=4)
        for index, field in enumerate(TIMELINE_FILTER_FIELDS):
            column = index % 3
            row = (index // 3) * 2
            label(filters, field.replace("_", " ").title(), fg=PALETTE["muted"], font=("TkDefaultFont", 8)).grid(row=row, column=column, sticky=tk.W, padx=3)
            var = tk.StringVar(value=self.timeline_filters[field])
            values = ["ALL"] + sorted({str(item.get(field, "UNKNOWN")) for item in dto.audit_summary})
            box = ttk.Combobox(filters, textvariable=var, values=values, state="readonly", width=16)
            box.grid(row=row + 1, column=column, sticky=tk.EW, padx=3, pady=(0, 4))
            box.bind("<<ComboboxSelected>>", lambda _event, name=field, value=var: self._set_timeline_filter(name, value.get()))
        for column in range(3):
            filters.grid_columnconfigure(column, weight=1)
        StateTimeline(parent, filter_timeline(dto.audit_summary, self.timeline_filters)).pack(fill=tk.BOTH, expand=True)

    def set_workspace_tab(self, tab: str) -> None:
        self.workspace_tab = tab; self.shell.navigate("hypothesis_workspaces")

    def _set_filter(self, state: str) -> None:
        self.filter_state = None if state == "ALL" else state
        self.shell.navigate("control_tower")

    def _set_sort(self, sort_by: str) -> None:
        self.sort_by = sort_by
        self.shell.navigate("control_tower")

    def _set_workspace_state(self, state: str) -> None:
        self.workspace_state_override = state
        self.shell.navigate("hypothesis_workspaces")

    def _set_timeline_filter(self, field: str, value: str) -> None:
        self.timeline_filters[field] = value
        self.shell.navigate("hypothesis_workspaces")

    def toggle_attention(self) -> None:
        self.attention_open = not self.attention_open
        rail = self.shell.context_rail
        for child in rail.winfo_children(): child.destroy()
        if not self.attention_open: self.shell._create_context_rail(); return
        label(rail, "ATTENTION", font=("TkDefaultFont", 10, "bold"), padx=10, pady=10).pack(anchor=tk.W)
        for item in self.data.attention():
            frame = tk.Frame(rail, bg=PALETTE["surface"]); frame.pack(fill=tk.X, padx=8, pady=4); StatusBadge(frame, item["severity"]).pack(anchor=tk.W); label(frame, f"{item['category']}\n{item['label']}", fg=PALETTE["muted"], justify=tk.LEFT, wraplength=205).pack(anchor=tk.W)
            actions = tk.Frame(frame, bg=PALETTE["surface"]); actions.pack(fill=tk.X, pady=3)
            tk.Button(actions, text="Open source", command=lambda route=item["navigation_target"]: self.shell.navigate(route), bg=PALETTE["surface_alt"], fg=PALETTE["cyan"], relief=tk.FLAT, takefocus=True).pack(side=tk.LEFT)
            self._inert(actions, "Acknowledge").pack(side=tk.LEFT, padx=3)
        tk.Button(rail, text="Close", command=self.toggle_attention, bg=PALETTE["surface_alt"], fg=PALETTE["cyan"], relief=tk.FLAT, takefocus=True).pack(anchor=tk.W, padx=8, pady=8)
