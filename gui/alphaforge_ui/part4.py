"""Fixture-backed Part 4 simulation and capacity surfaces.

Part 4 deliberately renders read models only.  It never reserves capacity,
submits a simulation, retries a job, or reconciles an external state.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Any, Iterable, Mapping

from .components import (
    PALETTE,
    ChildSimulationRow,
    SimulationBatchCard,
    StateTimeline,
    StatusBadge,
    UnknownStateBanner,
    apply_density,
    label,
)
from .contracts import GlobalState, QuartermasterDTO, SimulationCampaignDTO


CAMPAIGN_STATES = (
    "DRAFT", "QUEUED", "RUNNING", "PAUSED", "STOPPING", "COMPLETE",
    "PARTIAL", "FAILED", "CANCELLED", "UNKNOWN",
)

CHILD_STATES = (
    "DRAFT", "QUEUED", "RESERVED", "SUBMITTING", "SUBMITTED", "MONITORING",
    "COMPLETE", "WARNING", "ERROR", "TIMEOUT", "FAIL", "CANCELLED", "PAUSED",
    "UNKNOWN_EXTERNAL_STATE",
)

SIMULATION_STATES = (
    "QUEUED", "RESERVED", "SUBMITTING", "SUBMITTED", "MONITORING",
    "COMPLETE", "WARNING", "FAILED", "CANCELLED", "PAUSED",
    "UNKNOWN_EXTERNAL_STATE",
)

SIMULATION_STATE_CONTROLS = {
    "QUEUED": ("Cancel queued job",),
    "RESERVED": ("Cancel queued job",),
    "SUBMITTING": ("Cooperative stop",),
    "SUBMITTED": ("Monitor",),
    "MONITORING": ("Pause monitoring", "Stop queued work"),
    "COMPLETE": ("Open evidence",),
    "WARNING": ("Review", "Open evidence"),
    "FAILED": ("Retry failed job",),
    "CANCELLED": ("Inspect",),
    "PAUSED": ("Resume monitoring",),
    "UNKNOWN_EXTERNAL_STATE": ("Reconcile external state", "Human review only"),
}

PART4_INERT_COMMANDS = {
    "Start campaign": "START_CAMPAIGN",
    "Cancel queued job": "CANCEL_QUEUED_JOB",
    "Retry failed job": "RETRY_FAILED_JOB",
    "Pause queue": "PAUSE_QUEUE",
    "Reconcile external state": "RECONCILE_EXTERNAL_STATE",
    "Cooperative stop": "STOP_HYPOTHESIS",
    "Pause monitoring": "PAUSE_HYPOTHESIS",
    "Stop queued work": "STOP_HYPOTHESIS",
    "Resume monitoring": "RESUME_HYPOTHESIS",
}


def controls_for_simulation_state(state: str) -> tuple[str, ...]:
    """Return the documented controls for one of the 11 interaction states."""
    if state not in SIMULATION_STATE_CONTROLS:
        raise ValueError(f"Unknown simulation state: {state}")
    return SIMULATION_STATE_CONTROLS[state]


def campaign_state_from_children(children: Iterable[Mapping[str, Any]], parent_state: str) -> str:
    """Derive a display-only campaign state without flattening child results."""
    statuses = [str(child.get("status", "UNKNOWN")) for child in children]
    if parent_state == "UNKNOWN_EXTERNAL_STATE":
        return "UNKNOWN"
    if not statuses:
        return parent_state
    if any(status in {"ERROR", "TIMEOUT", "FAIL"} for status in statuses):
        return "PARTIAL" if any(status == "COMPLETE" for status in statuses) else "FAILED"
    if all(status in {"COMPLETE", "WARNING"} for status in statuses):
        return "COMPLETE"
    return parent_state


def campaign_counts(campaign: Mapping[str, Any] | SimulationCampaignDTO) -> dict[str, int]:
    """Count independent child states for campaign summaries."""
    data = campaign.to_dict() if isinstance(campaign, SimulationCampaignDTO) else campaign
    counts = {state: 0 for state in CHILD_STATES}
    for batch in data.get("batches", []):
        for child in batch.get("children", []):
            status = str(child.get("status", "UNKNOWN_EXTERNAL_STATE"))
            counts[status] = counts.get(status, 0) + 1
    return {key: value for key, value in counts.items() if value}


def quartermaster_capacity_summary(dto: QuartermasterDTO | Mapping[str, Any]) -> dict[str, Any]:
    """Return separately labelled capacity values for tests and read-only views."""
    data = dto.to_dict() if isinstance(dto, QuartermasterDTO) else dict(dto)
    headers = data.get("rate_limit_headers", {})
    project = data.get("project_capacity", {})
    platform = data.get("platform_capacity", {})
    return {
        "platform_max_parents": platform.get("max_parents", 8),
        "project_parent_ceiling": project.get("parent_ceiling", 6),
        "active_parents": data.get("active_parents", 0),
        "reserved_parents": data.get("reserved_parents", 0),
        "available_parents": max(0, project.get("parent_ceiling", 6) - data.get("active_parents", 0) - data.get("reserved_parents", 0)),
        "children_in_active_parents": data.get("child_counts", {}).get("ACTIVE", 0),
        "children_completed": data.get("child_counts", {}).get("COMPLETE", 0),
        "children_failed": data.get("child_counts", {}).get("FAILED", 0),
        "children_unknown": data.get("child_counts", {}).get("UNKNOWN_EXTERNAL_STATE", 0),
        "rate_limit": headers.get("X-Ratelimit-Limit", "UNKNOWN"),
        "rate_remaining": headers.get("X-Ratelimit-Remaining", "UNKNOWN"),
        "rate_reset": headers.get("X-Ratelimit-Reset", "UNKNOWN"),
        "rate_source": headers.get("source", "UNKNOWN"),
        "rate_captured_at": headers.get("captured_at", "UNKNOWN"),
        "safety_floor": data.get("safety_floor", "UNKNOWN"),
    }


class Part4Screens:
    """Simulation Campaigns, Cockpit, Queue, and Quartermaster read models."""

    def __init__(self, shell: Any) -> None:
        self.shell = shell
        self.provider = shell.provider
        self.selected_campaign = "campaign-fixture"
        self.queue_state_override = "QUEUED"

    def can_render(self, route: str) -> bool:
        return route in {"campaigns", "queue", "quartermaster"}

    def render(self, route: str) -> None:
        if route == "campaigns":
            self.campaigns()
        elif route == "queue":
            self.queue()
        elif route == "quartermaster":
            self.quartermaster()

    def _page(self, title: str) -> tk.Frame:
        main = self.shell.main
        label(main, self.shell.marker, bg=PALETTE["background"], fg=PALETTE["amber"], font=("TkDefaultFont", 9, "bold")).pack(anchor=tk.W, padx=16, pady=(12, 4))
        label(main, title, bg=PALETTE["background"], font=("TkDefaultFont", 15, "bold")).pack(anchor=tk.W, padx=16)
        if self.provider.state is not GlobalState.LIVE:
            UnknownStateBanner(main, what=self.provider.state.value, why="Fixture read model is not live", blocked="No consequential simulation action can safely happen").pack(fill=tk.X, padx=16, pady=(8, 0))
        content = tk.Frame(main, bg=PALETTE["background"])
        content.pack(fill=tk.BOTH, expand=True, padx=16, pady=10)
        return content

    def _panel(self, parent: tk.Misc, title: str) -> tk.Frame:
        frame = tk.Frame(parent, bg=PALETTE["surface"], highlightthickness=1, highlightbackground=PALETTE["border"])
        label(frame, title, font=("TkDefaultFont", 10, "bold"), padx=8, pady=6).pack(anchor=tk.W)
        return frame

    def _inert(self, parent: tk.Misc, text: str) -> tk.Button:
        command = PART4_INERT_COMMANDS.get(text, text.upper().replace(" ", "_"))
        return tk.Button(parent, text=f"{text} — BACKEND REQUIRED", state=tk.DISABLED,
                         disabledforeground=PALETTE["muted"], bg=PALETTE["surface_alt"],
                         relief=tk.FLAT, takefocus=True, name=f"inert_{command.lower()}")

    def _campaign_dto(self, campaign_id: str | None = None) -> SimulationCampaignDTO:
        return self.provider.simulation_campaign(campaign_id or self.selected_campaign)

    def campaigns(self) -> None:
        content = self._page("Simulation Campaigns")
        toolbar = tk.Frame(content, bg=PALETTE["background"])
        toolbar.pack(fill=tk.X, pady=(0, 8))
        self._inert(toolbar, "Start campaign").pack(side=tk.LEFT, padx=(0, 4))
        self._inert(toolbar, "Cancel queued job").pack(side=tk.LEFT, padx=4)
        for campaign in self.provider.simulation_campaigns():
            row = self._panel(content, f"{campaign.campaign_id} · {campaign.state}")
            row.pack(fill=tk.X, pady=4)
            counts = campaign.counts_by_state
            summary = (f"Hypothesis {campaign.hypothesis_id} | round {campaign.batches[0].get('experiment_round', 'UNKNOWN') if campaign.batches else 'UNKNOWN'} | "
                       f"parents {campaign.parent_count} | children {campaign.child_count} | complete {counts.get('COMPLETE', 0)} | "
                       f"failed {counts.get('ERROR', 0) + counts.get('TIMEOUT', 0) + counts.get('FAIL', 0)} | unknown {campaign.unknown_count} | "
                       f"quota reserved {campaign.quota_reserved} | quota accepted {campaign.quota_accepted} | path {campaign.simulation_path} | quota cost {campaign.quota_cost} | last event {campaign.last_event}")
            label(row, summary, fg=PALETTE["muted"], wraplength=950, justify=tk.LEFT, padx=8, pady=4).pack(anchor=tk.W)
            tk.Button(row, text="Open campaign detail", command=lambda cid=campaign.campaign_id: self.open_campaign(cid), bg=PALETTE["surface_alt"], fg=PALETTE["cyan"], relief=tk.FLAT, takefocus=True).pack(anchor=tk.W, padx=8, pady=(2, 6))

    def open_campaign(self, campaign_id: str) -> None:
        self.selected_campaign = campaign_id
        self.shell.navigate("campaigns")
        self._campaign_detail(self._campaign_dto(campaign_id))

    def _campaign_detail(self, campaign: SimulationCampaignDTO) -> None:
        for child in self.shell.main.winfo_children():
            child.destroy()
        content = self._page(f"Campaign · {campaign.campaign_id}")
        header = self._panel(content, "Campaign header")
        header.pack(fill=tk.X, pady=(0, 6))
        StatusBadge(header, campaign.state, source="fixture campaign read model", timestamp=self.provider.last_updated).pack(side=tk.LEFT, padx=8, pady=6)
        label(header, f"Hypothesis {campaign.hypothesis_id} | parents {campaign.parent_count} | children {campaign.child_count} | quota reserved {campaign.quota_reserved} | quota accepted {campaign.quota_accepted} | unknown {campaign.unknown_count} | path {campaign.simulation_path} | quota cost {campaign.quota_cost}", fg=PALETTE["muted"], wraplength=850, justify=tk.LEFT).pack(side=tk.LEFT, padx=6)
        actions = tk.Frame(content, bg=PALETTE["background"])
        actions.pack(fill=tk.X, pady=(0, 6))
        unknown_external = campaign.state == "UNKNOWN" or any(child.get("status") == "UNKNOWN_EXTERNAL_STATE" for batch in campaign.batches for child in batch.get("children", []))
        if unknown_external:
            UnknownStateBanner(actions, what="UNKNOWN_EXTERNAL_STATE", why="The fixture represents a possible external submission without a safe reconciliation result", blocked="Blind retry and manual slot release").pack(fill=tk.X)
            self._inert(actions, "Reconcile external state").pack(side=tk.LEFT, padx=3)
        else:
            self._inert(actions, "Retry failed job").pack(side=tk.LEFT, padx=3)
        for batch in campaign.batches:
            panel = self._panel(content, f"Parent Simulation · {batch.get('parent_id', 'UNKNOWN')}")
            panel.pack(fill=tk.X, pady=5)
            SimulationBatchCard(panel, batch).pack(fill=tk.X, padx=8, pady=4)
            parent_info = (f"Progress URL: {batch.get('progress_url', 'UNKNOWN')} | Shared settings: {batch.get('shared_settings', {})} | "
                           f"Submitted: {batch.get('submitted_at', 'UNKNOWN')} | Retry-After: {batch.get('retry_after', 'UNKNOWN')} | "
                           f"Reservation: {batch.get('reservation_id', 'UNKNOWN')} | Parent progress: {batch.get('progress', 'UNKNOWN')} | "
                           f"Children discovered: {batch.get('children_discovered_at', 'NOT YET FETCHED')}")
            label(panel, parent_info, fg=PALETTE["muted"], wraplength=950, justify=tk.LEFT, padx=8, pady=3).pack(anchor=tk.W)
            for child in batch.get("children", []):
                ChildSimulationRow(panel, child).pack(fill=tk.X, padx=12, pady=2)
                detail = (f"Universe {child.get('universe', 'UNKNOWN')} | decay {child.get('decay', 'UNKNOWN')} | neutralization {child.get('neutralization', 'UNKNOWN')} | "
                          f"truncation {child.get('truncation', 'UNKNOWN')} | testPeriod {child.get('test_period', 'UNKNOWN')} | progress {child.get('progress', 'UNKNOWN')} | "
                          f"metrics {child.get('metrics_readiness', 'UNKNOWN')} | evidence {child.get('evidence_packet', 'UNKNOWN')} | gate {child.get('gate_state', 'UNKNOWN')}")
                label(panel, detail, fg=PALETTE["muted"], font=("TkDefaultFont", 8), wraplength=920, justify=tk.LEFT, padx=32).pack(anchor=tk.W)
                if child.get("warning_text"):
                    label(panel, f"{child.get('alpha_id') or 'UNKNOWN ALPHA'} | {child['warning_text']}", fg=PALETTE["amber"], wraplength=900, justify=tk.LEFT, padx=32).pack(anchor=tk.W)
                if child.get("error_message") or child.get("error_location"):
                    label(panel, f"Error: {child.get('error_message', 'UNKNOWN')} | Location: {child.get('error_location', 'UNKNOWN')}", fg=PALETTE["amber"], wraplength=900, justify=tk.LEFT, padx=32).pack(anchor=tk.W)
        timeline = self._panel(content, "Monitoring timeline")
        timeline.pack(fill=tk.X, pady=5)
        StateTimeline(timeline, campaign.last_event_timeline if hasattr(campaign, "last_event_timeline") else campaign.batches[0].get("timeline", []) if campaign.batches else []).pack(fill=tk.X, padx=6, pady=4)

    def queue(self) -> None:
        content = self._page("Simulation Queue")
        toolbar = tk.Frame(content, bg=PALETTE["background"])
        toolbar.pack(fill=tk.X, pady=(0, 6))
        self._inert(toolbar, "Pause queue").pack(side=tk.LEFT, padx=3)
        self._inert(toolbar, "Cancel queued job").pack(side=tk.LEFT, padx=3)
        label(toolbar, "Fixture state preview", fg=PALETTE["muted"]).pack(side=tk.LEFT, padx=(12, 3))
        state_var = tk.StringVar(value=self.queue_state_override)
        state_box = ttk.Combobox(toolbar, textvariable=state_var, values=SIMULATION_STATES, state="readonly", width=24, takefocus=True)
        state_box.pack(side=tk.LEFT, padx=3)
        state_box.bind("<<ComboboxSelected>>", lambda _event: self._set_queue_state(state_var.get()))
        rows = self.provider.queue_items()
        if not rows:
            self._panel(content, "Queue").pack(fill=tk.X, pady=4)
            label(content, "No persisted records — queue read model is empty.", fg=PALETTE["muted"]).pack(anchor=tk.W, padx=8)
            return
        panel = self._panel(content, "Queue rows · read-only")
        panel.pack(fill=tk.BOTH, expand=True, pady=4)
        columns = ("position", "job_id", "parent", "child", "state", "lease", "worker", "retry_count", "capacity_cost", "error")
        tree = ttk.Treeview(panel, columns=columns, show="headings", style="AlphaForge.Treeview", takefocus=True)
        apply_density(tree, "scan")
        for column in columns:
            tree.heading(column, text=column.replace("_", " ").title())
            tree.column(column, width=110, minwidth=75, anchor=tk.W)
        tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=6, pady=6)
        scrollbar = ttk.Scrollbar(panel, orient=tk.VERTICAL, command=tree.yview)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y, pady=6)
        tree.configure(yscrollcommand=scrollbar.set)
        for row in rows:
            tree.insert("", tk.END, values=tuple(row.get(column, "UNKNOWN") for column in columns))
        controls = self._panel(content, f"State-aware controls · {self.queue_state_override}")
        controls.pack(fill=tk.X, pady=4)
        StatusBadge(controls, self.queue_state_override, source="fixture interaction matrix", timestamp=self.provider.last_updated).pack(side=tk.LEFT, padx=8, pady=6)
        if self.queue_state_override == "UNKNOWN_EXTERNAL_STATE":
            UnknownStateBanner(controls, what="Possible external submission", why="Local state cannot prove whether WorldQuant accepted the request", blocked="Blind retry").pack(side=tk.LEFT, fill=tk.X, expand=True, padx=6, pady=4)
        for action in controls_for_simulation_state(self.queue_state_override):
            if action == "Open evidence":
                tk.Button(controls, text=action, command=lambda: self.shell.navigate("results"), bg=PALETTE["surface_alt"], fg=PALETTE["cyan"], relief=tk.FLAT, takefocus=True).pack(side=tk.RIGHT, padx=3)
            elif action in {"Monitor", "Review", "Inspect", "Human review only"}:
                label(controls, action, fg=PALETTE["muted"], padx=6).pack(side=tk.RIGHT)
            else:
                self._inert(controls, action).pack(side=tk.RIGHT, padx=3)

    def _set_queue_state(self, state: str) -> None:
        self.queue_state_override = state
        self.shell.navigate("queue")

    def quartermaster(self) -> None:
        content = self._page("Quartermaster Control Room")
        dto = self.provider.quartermaster()
        summary = quartermaster_capacity_summary(dto)
        panel = self._panel(content, "Parent and child capacity")
        panel.pack(fill=tk.X, pady=4)
        label(panel, (f"Platform maximum parents: {summary['platform_max_parents']} [VERIFIED] | Project parent ceiling: {summary['project_parent_ceiling']} [PROJECT DEFAULT]\n"
                      f"Active parents: {summary['active_parents']} | Reserved parents: {summary['reserved_parents']} | Available project parents: {summary['available_parents']}\n"
                      f"Children in active parents: {summary['children_in_active_parents']} | Completed: {summary['children_completed']} | Failed: {summary['children_failed']} | Unknown: {summary['children_unknown']}\n"
                      "Children execute sequentially inside each parent; parent capacity and child capacity are separate."), fg=PALETTE["muted"], justify=tk.LEFT, padx=8, pady=6).pack(anchor=tk.W)
        rate = self._panel(content, "Daily simulation rate-limit headers")
        rate.pack(fill=tk.X, pady=4)
        label(rate, (f"X-Ratelimit-Limit: {summary['rate_limit']} | X-Ratelimit-Remaining: {summary['rate_remaining']} | X-Ratelimit-Reset: {summary['rate_reset']}\n"
                     f"Source: {summary['rate_source']} | Captured: {summary['rate_captured_at']} | Header staleness: {dto.rate_limit_headers.get('staleness', 'UNKNOWN')}\n"
                     f"Project safety floor: {summary['safety_floor']} | Quota state: {'QUOTA UNKNOWN — no submission should proceed unless policy permits conservative operation.' if summary['rate_remaining'] == 'UNKNOWN' else 'HEADER-SOURCED'}"), fg=PALETTE["muted"], justify=tk.LEFT, padx=8, pady=6).pack(anchor=tk.W)
        quota = self._panel(content, "Separate quotas and submission buckets")
        quota.pack(fill=tk.X, pady=4)
        label(quota, f"Simulation quota: {dto.simulation_quota} | Submission quota: {dto.submission_quota}", fg=PALETTE["muted"], wraplength=920, padx=8, pady=4).pack(anchor=tk.W)
        for bucket in dto.submission_buckets:
            label(quota, f"{bucket.get('bucket')}: used {bucket.get('used')} / limit {bucket.get('limit')} | {bucket.get('status')}", fg=PALETTE["muted"], padx=8, pady=2).pack(anchor=tk.W)
        actions = tk.Frame(content, bg=PALETTE["background"])
        actions.pack(fill=tk.X, pady=4)
        self._inert(actions, "Pause queue").pack(side=tk.LEFT, padx=3)
        self._inert(actions, "Reconcile external state").pack(side=tk.LEFT, padx=3)
        reservations = self._panel(content, "Reservation ledger")
        reservations.pack(fill=tk.X, pady=4)
        for item in dto.reservations:
            label(reservations, (f"{item.get('reservation_id', 'UNKNOWN')} | idempotency {item.get('idempotency_key', 'UNKNOWN')} | candidates {item.get('candidate_hashes', [])} | "
                                 f"parents {item.get('parent_count', 'UNKNOWN')} | children {item.get('child_count', 'UNKNOWN')} | quota cost {item.get('quota_cost', 'UNKNOWN')} | "
                                 f"state {item.get('state', 'UNKNOWN')} | created {item.get('created_at', 'UNKNOWN')} | lease {item.get('lease_expires_at', 'UNKNOWN')} | reconciliation {item.get('reconciliation_status', 'UNKNOWN')}"), fg=PALETTE["muted"], wraplength=950, justify=tk.LEFT, padx=8, pady=3).pack(anchor=tk.W)
        reconcile = self._panel(content, "Reconciliation queue")
        reconcile.pack(fill=tk.X, pady=4)
        for item in dto.reconciliation_items:
            row = tk.Frame(reconcile, bg=PALETTE["surface"])
            row.pack(fill=tk.X, padx=8, pady=3)
            StatusBadge(row, item.get("state", "UNKNOWN_EXTERNAL_STATE"), unknown=True).pack(side=tk.LEFT)
            label(row, f"{item.get('item_id', 'UNKNOWN')} | {item.get('reason', 'UNKNOWN')} | action: {item.get('action', 'HUMAN REVIEW ONLY')}", fg=PALETTE["muted"], wraplength=760, justify=tk.LEFT).pack(side=tk.LEFT, padx=6)
            self._inert(row, "Reconcile external state").pack(side=tk.RIGHT)
        constraints = self._panel(content, "Universe restrictions")
        constraints.pack(fill=tk.X, pady=4)
        for item in dto.universe_constraints:
            label(constraints, f"{item.get('universe', 'UNKNOWN')}: {item.get('restriction', 'UNKNOWN')} | source: {item.get('source', 'UNKNOWN')}", fg=PALETTE["muted"], padx=8, pady=2).pack(anchor=tk.W)

    def render_workspace_surface(self, parent: tk.Misc, tab: str, dto: Any) -> None:
        if tab != "Campaigns":
            return
        campaign = self._campaign_dto()
        header = self._panel(parent, f"Campaigns · {campaign.campaign_id}")
        header.pack(fill=tk.BOTH, expand=True, padx=6, pady=6)
        label(header, "Parent/child campaign view is shared with the SIMULATIONS → Campaigns route.", fg=PALETTE["muted"], wraplength=760, padx=8, pady=4).pack(anchor=tk.W)
        self._render_campaign_into(header, campaign)

    def _render_campaign_into(self, parent: tk.Misc, campaign: SimulationCampaignDTO) -> None:
        for batch in campaign.batches:
            SimulationBatchCard(parent, batch).pack(fill=tk.X, padx=8, pady=4)
            for child in batch.get("children", []):
                ChildSimulationRow(parent, child).pack(fill=tk.X, padx=18, pady=2)
        actions = tk.Frame(parent, bg=PALETTE["surface"])
        actions.pack(fill=tk.X, padx=8, pady=6)
        self._inert(actions, "Start campaign").pack(side=tk.LEFT, padx=3)
        self._inert(actions, "Cancel queued job").pack(side=tk.LEFT, padx=3)
