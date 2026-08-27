"""Unified Dashboard 7.1 plus the persisted Trial Research Workbench."""
from __future__ import annotations

import json
import threading
import tkinter as tk
from dataclasses import dataclass
from tkinter import messagebox, ttk
from typing import Any, Mapping, Optional

try:
    from ...core.dashboard import DashboardFilters, FunnelDataLayer
except ImportError:  # Support the repository's direct ``gui`` test imports.
    from core.dashboard import DashboardFilters, FunnelDataLayer
from ..theme import COLORS, FONTS, STYLES


@dataclass(frozen=True)
class WorkbenchView:
    trial_id: str
    lifecycle_state: str
    overall_evidence_state: str
    pipeline_lines: tuple[str, ...]
    blockers: tuple[str, ...]
    retryable_stages: tuple[str, ...]
    timeline_lines: tuple[str, ...]


def build_workbench_view(row: Mapping[str, Any], analysis: Any = None) -> WorkbenchView:
    """Build a UI-neutral view from persisted Dashboard/Orchestrator data."""
    orchestration = row.get("orchestration")
    if not isinstance(orchestration, Mapping):
        orchestration = {}
    if analysis is not None:
        data = analysis.to_dict() if hasattr(analysis, "to_dict") else dict(analysis)
        lifecycle = str(data.get("lifecycle_state", "CREATED"))
        evidence = str(data.get("overall_evidence_state", "NOT_ANALYZED"))
        stages = data.get("stages", [])
        blockers = tuple(str(item) for item in data.get("blockers", []))
        retryable = tuple(str(item) for item in data.get("retryable_stages", []))
        events = data.get("timeline", [])
    else:
        lifecycle = str(orchestration.get("current_state") or _fallback_lifecycle(row))
        evidence = _fallback_evidence(row)
        stages = [
            {"name": name, **value}
            for name, value in orchestration.get("stages", {}).items()
            if isinstance(value, Mapping)
        ]
        blockers = tuple(
            f"{item.get('name')}: {item.get('reason', '')}"
            for item in stages if item.get("status") == "BLOCKED"
        )
        retryable = tuple(
            str(item.get("name")) for item in stages if item.get("status") == "FAILED"
        )
        events = orchestration.get("events", [])
    symbol = {
        "COMPLETED": "✓",
        "RUNNING": "◐",
        "FAILED": "!",
        "BLOCKED": "○",
        "PENDING": "○",
    }
    pipeline = tuple(
        f"{symbol.get(str(item.get('status')), '○')} {item.get('name', 'stage').replace('_', ' ').title()}: "
        f"{item.get('status', 'PENDING')} — {item.get('reason', '')}"
        for item in stages
    )
    timeline = tuple(
        f"{event.get('timestamp', '')}  {event.get('stage', '')}: "
        f"{event.get('status', '')} — {event.get('detail', '')}"
        for event in events if isinstance(event, Mapping)
    )
    return WorkbenchView(
        trial_id=str(row.get("trial_id", "")),
        lifecycle_state=lifecycle,
        overall_evidence_state=evidence,
        pipeline_lines=pipeline,
        blockers=blockers,
        retryable_stages=retryable,
        timeline_lines=timeline,
    )


class UnifiedDashboardPanel:
    def __init__(
        self,
        parent: Any,
        query_api: Any,
        health_provider: Any = None,
        orchestrator: Any = None,
    ):
        self.frame = tk.Frame(parent, **STYLES["frame"])
        self.layer = FunnelDataLayer(query_api, health_provider=health_provider)
        self.orchestrator = orchestrator
        self._records: dict[str, dict[str, Any]] = {}
        self._analysis_running = False
        self._build()
        self.refresh()

    def _build(self) -> None:
        header = tk.Frame(self.frame, bg=COLORS["bg_panel"])
        header.pack(fill=tk.X, padx=10, pady=8)
        tk.Label(
            header,
            text="ALPHAFORGE RESEARCH WORKBENCH",
            font=FONTS["title"],
            fg=COLORS["accent_cyan"],
            bg=COLORS["bg_panel"],
        ).pack(side=tk.LEFT)
        self.refreshed = tk.Label(
            header,
            text="Snapshot unavailable",
            font=FONTS["default"],
            fg=COLORS["text_secondary"],
            bg=COLORS["bg_panel"],
        )
        self.refreshed.pack(side=tk.RIGHT, padx=8)
        tk.Button(header, text="Refresh", command=self.refresh, **STYLES["button"]).pack(side=tk.RIGHT)

        controls = tk.Frame(self.frame, bg=COLORS["bg_panel"])
        controls.pack(fill=tk.X, padx=10)
        for label, attribute, width in (("Start", "start", 22), ("End", "end", 22)):
            tk.Label(controls, text=label, fg=COLORS["text_secondary"], bg=COLORS["bg_panel"]).pack(side=tk.LEFT)
            entry = tk.Entry(controls, width=width)
            entry.pack(side=tk.LEFT, padx=4)
            setattr(self, attribute, entry)
        tk.Label(controls, text="Region", fg=COLORS["text_secondary"], bg=COLORS["bg_panel"]).pack(side=tk.LEFT)
        self.region = ttk.Combobox(controls, values=("", "USA", "EUR", "GLB", "ASI", "CHN", "IND"), width=8, state="readonly")
        self.region.set(""); self.region.pack(side=tk.LEFT, padx=5)
        tk.Label(controls, text="Status", fg=COLORS["text_secondary"], bg=COLORS["bg_panel"]).pack(side=tk.LEFT, padx=(15, 0))
        self.status = ttk.Combobox(controls, values=("", "pending", "rejected", "kept", "submitted"), width=10, state="readonly")
        self.status.set(""); self.status.pack(side=tk.LEFT, padx=5)
        tk.Button(controls, text="Apply", command=self.refresh, **STYLES["button"]).pack(side=tk.LEFT, padx=8)

        self.metric_frame = tk.Frame(self.frame, bg=COLORS["bg_panel"])
        self.metric_frame.pack(fill=tk.X, padx=10, pady=8)
        self.metric_labels: dict[str, tk.Label] = {}
        for name in ("ideas", "trials", "survivors", "submitted", "accepted", "cost", "cost/survivor"):
            box = tk.Frame(self.metric_frame, bg=COLORS["bg_secondary"], bd=1, relief=tk.RAISED)
            box.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=3)
            tk.Label(box, text=name.upper(), fg=COLORS["text_secondary"], bg=COLORS["bg_secondary"], font=FONTS["default"]).pack(pady=2)
            value = tk.Label(box, text="Unavailable", fg=COLORS["accent_cyan"], bg=COLORS["bg_secondary"], font=FONTS["heading"])
            value.pack(pady=3)
            self.metric_labels[name] = value

        content = tk.PanedWindow(self.frame, orient=tk.HORIZONTAL, bg=COLORS["bg_panel"], sashwidth=5)
        content.pack(fill=tk.BOTH, expand=True, padx=10, pady=4)
        queue_frame = tk.Frame(content, bg=COLORS["bg_panel"])
        workbench = tk.Frame(content, bg=COLORS["bg_panel"])
        content.add(queue_frame, minsize=650)
        content.add(workbench, minsize=550)

        tk.Label(queue_frame, text="TRIALS / NEEDING ATTENTION", font=FONTS["heading"], fg=COLORS["accent_cyan"], bg=COLORS["bg_panel"]).pack(anchor=tk.W)
        columns = ("trial_id", "created_at", "region", "status", "workflow", "expression", "defender", "leakage")
        self.table = ttk.Treeview(queue_frame, columns=columns, show="headings", height=18)
        widths = {"trial_id": 135, "created_at": 155, "region": 55, "status": 75, "workflow": 135, "expression": 230, "defender": 75, "leakage": 70}
        for column in columns:
            self.table.heading(column, text=column.replace("_", " ").title())
            self.table.column(column, width=widths[column], anchor=tk.W)
        self.table.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scroll = ttk.Scrollbar(queue_frame, orient=tk.VERTICAL, command=self.table.yview)
        scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.table.configure(yscrollcommand=scroll.set)
        self.table.bind("<<TreeviewSelect>>", self._show_details)

        self.selected_header = tk.Label(workbench, text="Select a Trial Record", font=FONTS["heading"], fg=COLORS["accent_cyan"], bg=COLORS["bg_panel"], anchor=tk.W)
        self.selected_header.pack(fill=tk.X)
        action_frame = tk.Frame(workbench, bg=COLORS["bg_panel"])
        action_frame.pack(fill=tk.X, pady=5)
        self.analyze_button = tk.Button(action_frame, text="ANALYZE TRIAL", command=lambda: self._analyze_selected(False), **STYLES["button"])
        self.analyze_button.pack(side=tk.LEFT, padx=(0, 5))
        self.retry_button = tk.Button(action_frame, text="RETRY FAILED", command=lambda: self._analyze_selected(True), **STYLES["button"])
        self.retry_button.pack(side=tk.LEFT, padx=5)
        tk.Button(action_frame, text="REFRESH", command=self.refresh, **STYLES["button"]).pack(side=tk.LEFT, padx=5)
        self.action_status = tk.Label(action_frame, text="", fg=COLORS["accent_yellow"], bg=COLORS["bg_panel"])
        self.action_status.pack(side=tk.LEFT, padx=8)

        notebook = ttk.Notebook(workbench)
        notebook.pack(fill=tk.BOTH, expand=True)
        self.pipeline_text = self._text_tab(notebook, "Pipeline")
        self.evidence_text = self._text_tab(notebook, "Evidence")
        self.timeline_text = self._text_tab(notebook, "Timeline")

    def _text_tab(self, notebook: ttk.Notebook, label: str) -> tk.Text:
        frame = tk.Frame(notebook, bg=COLORS["bg_secondary"])
        notebook.add(frame, text=label)
        widget = tk.Text(frame, bg=COLORS["bg_secondary"], fg=COLORS["text_primary"], wrap=tk.WORD, state=tk.DISABLED)
        widget.pack(fill=tk.BOTH, expand=True)
        return widget

    def refresh(self) -> None:
        snapshot = self.layer.build(DashboardFilters(start=self.start.get() or None, end=self.end.get() or None, region=self.region.get() or None, status=self.status.get() or None))
        self.refreshed.config(text=f"Refreshed {snapshot.refreshed_at}")
        for key, label in self.metric_labels.items():
            value: Any = snapshot.funnel.get(key, "Unavailable")
            if key == "cost": value = snapshot.cost.total_monetary_cost if snapshot.cost and snapshot.cost.total_monetary_cost is not None else "Unavailable"
            if key == "cost/survivor": value = snapshot.cost.cost_per_survivor if snapshot.cost and snapshot.cost.cost_per_survivor is not None else "Unavailable"
            label.config(text=str(value))
        selected = self.table.selection()
        selected_id = selected[0] if selected else None
        for item in self.table.get_children(): self.table.delete(item)
        self._records = {row["trial_id"]: dict(row) for row in snapshot.records}
        if snapshot.error:
            self._set_text(self.evidence_text, snapshot.error)
            return
        for row in snapshot.records:
            orchestration = row.get("orchestration") or {}
            workflow = orchestration.get("current_state") or _fallback_lifecycle(row)
            self.table.insert("", tk.END, iid=row["trial_id"], values=(row["trial_id"], row["created_at"], row["region"] or "", row["status"], workflow, row["expression"], "available" if row.get("defender") else "pending", "available" if row.get("leakage") else "pending"))
        if selected_id in self._records:
            self.table.selection_set(selected_id)
            self.table.focus(selected_id)
            self._show_details()

    def _show_details(self, _event: Any = None) -> None:
        selected = self.table.selection()
        if not selected:
            return
        trial_id = selected[0]
        row = self._records.get(trial_id, {})
        analysis = None
        if self.orchestrator is not None:
            try:
                analysis = self.orchestrator.describe_trial(trial_id)
            except Exception as exc:
                self.action_status.config(text=f"Read failed: {exc}")
        view = build_workbench_view(row, analysis)
        self.selected_header.config(text=f"TRIAL {trial_id}  |  {view.lifecycle_state}")
        pipeline = [f"Overall evidence: {view.overall_evidence_state}", ""]
        pipeline.extend(view.pipeline_lines or ("No orchestration stages persisted yet. Click ANALYZE TRIAL.",))
        if view.blockers:
            pipeline.extend(("", "Waiting / ineligible:"),); pipeline.extend(f"- {item}" for item in view.blockers)
        if view.retryable_stages:
            pipeline.extend(("", "Retry available: " + ", ".join(view.retryable_stages),))
        self._set_text(self.pipeline_text, "\n".join(pipeline))
        evidence = {
            key: row.get(key) for key in (
                "trial_id", "created_at", "expression", "hypothesis", "region", "status",
                "metrics", "critic", "defender", "explainer", "leakage", "skeptic", "judge",
            )
        }
        self._set_text(self.evidence_text, json.dumps(evidence, indent=2, sort_keys=True, default=str))
        self._set_text(self.timeline_text, "\n".join(view.timeline_lines or ("No persisted research events yet.",)))
        self.retry_button.config(state=tk.NORMAL if view.retryable_stages else tk.DISABLED)

    def _analyze_selected(self, retry_failed: bool) -> None:
        if self.orchestrator is None:
            messagebox.showwarning("Unavailable", "The research orchestrator is not configured.")
            return
        selected = self.table.selection()
        if not selected or self._analysis_running:
            return
        trial_id = selected[0]
        self._analysis_running = True
        self.analyze_button.config(state=tk.DISABLED)
        self.retry_button.config(state=tk.DISABLED)
        self.action_status.config(text="Analyzing eligible stages...")

        def worker() -> None:
            error: Optional[str] = None
            try:
                self.orchestrator.analyze_trial(trial_id, retry_failed=retry_failed)
            except Exception as exc:
                error = f"{type(exc).__name__}: {exc}"
            self.frame.after(0, lambda: self._analysis_finished(trial_id, error))

        threading.Thread(target=worker, daemon=True).start()

    def _analysis_finished(self, trial_id: str, error: Optional[str]) -> None:
        self._analysis_running = False
        self.analyze_button.config(state=tk.NORMAL)
        self.action_status.config(text=f"Analysis blocked: {error}" if error else "Analysis persisted.")
        self.refresh()
        if trial_id in self._records:
            self.table.selection_set(trial_id)
            self._show_details()

    @staticmethod
    def _set_text(widget: tk.Text, value: str) -> None:
        widget.configure(state=tk.NORMAL)
        widget.delete("1.0", tk.END)
        widget.insert(tk.END, value)
        widget.configure(state=tk.DISABLED)


def _fallback_lifecycle(row: Mapping[str, Any]) -> str:
    metrics = row.get("metrics") if isinstance(row.get("metrics"), Mapping) else {}
    if metrics.get("simulation_status") == "success":
        return "SIMULATION_COMPLETE"
    if row.get("critic"):
        return "VALIDATED"
    return "CREATED"


def _fallback_evidence(row: Mapping[str, Any]) -> str:
    if row.get("judge"):
        return str(row["judge"].get("final_verdict", "RESEARCH_COMPLETE"))
    if row.get("defender"):
        return "DEFENDER_EVIDENCE_READY"
    return "NOT_ANALYZED"
