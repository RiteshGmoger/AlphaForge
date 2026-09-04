"""Reusable Tk components for the AlphaForge UI.

All components are display-only in Part 1.  They accept dictionaries rather
than repository objects so the shell cannot accidentally read internal state.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Any, Callable, Mapping

from .density import DENSITIES, density


PALETTE = {
    "background": "#101214", "surface": "#1b1f22", "surface_alt": "#252a2e",
    "text": "#edf1f3", "muted": "#a7b0b5", "cyan": "#45d6e8",
    "green": "#71c98a", "amber": "#e0af5b", "red": "#e06c75",
    "violet": "#b294d9", "blue": "#6fb3d2", "border": "#3c454c",
}

STATE_COLORS = {
    "PASS": PALETTE["green"], "COMPLETE": PALETTE["green"], "LIVE": PALETTE["green"],
    "FAIL": PALETTE["red"], "FAILED": PALETTE["red"], "BLOCKED": PALETTE["red"],
    "CRITICAL": PALETTE["red"], "KILLED": PALETTE["violet"],
    "PAUSED": PALETTE["blue"], "UNKNOWN_EXTERNAL_STATE": PALETTE["amber"],
    "INFO": PALETTE["blue"], "NOTICE": PALETTE["cyan"], "WARNING": PALETTE["amber"],
    "STALE": PALETTE["amber"], "UNKNOWN": PALETTE["muted"],
    "UNVERIFIED": PALETTE["amber"], "RUNNING": PALETTE["cyan"], "QUEUED": PALETTE["blue"],
    "RESERVED": PALETTE["blue"], "SUBMITTING": PALETTE["amber"],
    "SUBMITTED": PALETTE["blue"], "MONITORING": PALETTE["cyan"],
    "ERROR": PALETTE["red"], "TIMEOUT": PALETTE["red"],
    "CANCELLED": PALETTE["muted"], "PARTIAL": PALETTE["amber"],
    "PASSED": PALETTE["green"], "NOT_EVALUATED": PALETTE["muted"],
    "AUTH INTERACTION REQUIRED": PALETTE["amber"],
    "FATAL": PALETTE["red"], "SEVERE": PALETTE["red"],
    "ELEVATED": PALETTE["amber"], "ROUTINE": PALETTE["blue"],
}


def density_style(tier: str) -> str:
    """The ttk style name for one named tier, refusing a tier that is not one of the three.

    Goes through `density()` rather than formatting the name straight into a style string: a typo
    would otherwise name a style ttk has never heard of, and ttk answers an unknown style with the
    widget's default rather than an error — the silent wrong tier `density.py` exists to refuse.
    """
    return f"AlphaForge.Treeview.{density(tier).name.capitalize()}"


def configure_style(root: tk.Misc) -> None:
    """Configure restrained, high-contrast ttk widgets once per root."""
    style = ttk.Style(root)
    style.theme_use("clam")
    style.configure("AlphaForge.Treeview", background=PALETTE["surface"], foreground=PALETTE["text"], fieldbackground=PALETTE["surface"], rowheight=26, bordercolor=PALETTE["border"])
    # Built from `density.DENSITIES`, not from numbers repeated here. Two copies of the row heights
    # would let a tier be widened in one place and stay narrow on screen, which is the failure the
    # tokens module was written to prevent.
    base_layout = style.layout("AlphaForge.Treeview")
    for tier in DENSITIES.values():
        name = f"AlphaForge.Treeview.{tier.name.capitalize()}"
        style.configure(name, rowheight=tier.row_height, font=tier.font)
        style.layout(name, base_layout)
    style.configure("AlphaForge.Treeview.Heading", background=PALETTE["surface_alt"], foreground=PALETTE["text"], relief="flat")
    style.map("AlphaForge.Treeview", background=[("selected", "#214b52")], foreground=[("selected", PALETTE["text"])])


def apply_density(widget: tk.Misc, tier: str) -> None:
    """Apply a named density tier to a ttk tree.

    A non-tree widget is left alone rather than refused: the three tiers also carry paddings, and a
    frame or label takes those through its own `pack`/`configure` call rather than through a style.
    The tier name is still validated, so a typo fails at the call site either way.
    """
    name = density_style(tier)
    if isinstance(widget, ttk.Treeview):
        widget.configure(style=name)


def label(parent: tk.Misc, text: str, *, fg: str | None = None, font: tuple = ("TkDefaultFont", 10), **kwargs: Any) -> tk.Label:
    return tk.Label(parent, text=text, bg=kwargs.pop("bg", PALETTE["surface"]), fg=fg or PALETTE["text"], font=font, **kwargs)


class StatusBadge(tk.Label):
    """State badge whose text always conveys the state independently of colour."""

    def __init__(self, parent: tk.Misc, status: str, severity: str = "INFO", source: str = "fixture", timestamp: str = "", unknown: bool = False) -> None:
        self.status = status
        self.source = source
        self.timestamp = timestamp
        self.unknown = unknown
        text = f"{status}{' (UNKNOWN)' if unknown else ''}"
        super().__init__(parent, text=text, bg=PALETTE["surface_alt"], fg=STATE_COLORS.get(status.upper(), PALETTE["muted"]), padx=6, pady=2, relief=tk.SOLID, bd=1, takefocus=True)
        self.configure(highlightthickness=1, highlightbackground=PALETTE["border"], highlightcolor=PALETTE["cyan"])
        self.bind("<Enter>", self._show_tooltip)
        self.bind("<Leave>", self._hide_tooltip)
        self._tooltip: tk.Toplevel | None = None

    def _show_tooltip(self, _event: tk.Event) -> None:
        if self._tooltip is not None:
            return
        popup = tk.Toplevel(self)
        popup.wm_overrideredirect(True)
        popup.configure(bg=PALETTE["surface_alt"])
        popup.geometry(f"+{self.winfo_rootx()}+{self.winfo_rooty() + self.winfo_height() + 2}")
        label(popup, f"State: {self.status}\nSource: {self.source}\nUpdated: {self.timestamp or 'Unverified'}", bg=PALETTE["surface_alt"], justify=tk.LEFT, padx=6, pady=4).pack()
        self._tooltip = popup

    def _hide_tooltip(self, _event: tk.Event) -> None:
        if self._tooltip is not None:
            self._tooltip.destroy()
            self._tooltip = None


class MetricCell(tk.Frame):
    def __init__(self, parent: tk.Misc, value: Any, unit: str = "", evidence_id: str | None = None, availability: str = "Observed", threshold: str | None = None, source: str = "fixture") -> None:
        super().__init__(parent, bg=PALETTE["surface"])
        rendered = f"{value}{(' ' + unit) if unit else ''}" if availability not in {"Unavailable", "Unknown"} else availability.upper()
        label(self, rendered, fg=PALETTE["text"] if availability == "Observed" else PALETTE["amber"], anchor=tk.W).pack(anchor=tk.W)
        detail = f"{availability} | {source}" + (f" | evidence: {evidence_id}" if evidence_id else "") + (f" | threshold: {threshold}" if threshold else "")
        label(self, detail, fg=PALETTE["muted"], font=("TkDefaultFont", 8), anchor=tk.W).pack(anchor=tk.W)


class EvidenceBadge(tk.Button):
    def __init__(self, parent: tk.Misc, packet_hash: str, source_count: int, missing_count: int, command: Callable[[], None] | None = None) -> None:
        super().__init__(parent, text=f"Evidence {packet_hash[:12]} | {source_count} sources | {missing_count} missing", command=command, state=tk.NORMAL if command else tk.DISABLED, bg=PALETTE["surface_alt"], fg=PALETTE["cyan"], disabledforeground=PALETTE["muted"], relief=tk.FLAT, takefocus=True)


class StateTimeline(tk.Frame):
    def __init__(self, parent: tk.Misc, transitions: list[dict[str, Any]]) -> None:
        super().__init__(parent, bg=PALETTE["surface"])
        if not transitions:
            label(self, "No persisted records", fg=PALETTE["muted"]).pack(anchor=tk.W, padx=8, pady=6)
        for item in transitions:
            row = tk.Frame(self, bg=PALETTE["surface"])
            row.pack(fill=tk.X, padx=6, pady=2)
            StatusBadge(row, str(item.get("state", "UNKNOWN")), source=str(item.get("actor", "fixture")), timestamp=str(item.get("timestamp", ""))).pack(side=tk.LEFT)
            label(row, str(item.get("reason", "No reason recorded")), fg=PALETTE["muted"]).pack(side=tk.LEFT, padx=8)


class QueueRow(tk.Frame):
    def __init__(self, parent: tk.Misc, job: Mapping[str, Any] | dict[str, Any]) -> None:
        super().__init__(parent, bg=PALETTE["surface"])
        for key in ("job", "state", "lease", "worker", "retry_count", "capacity_cost", "error"):
            label(self, f"{key.replace('_', ' ')}: {job.get(key, 'Unknown')}", fg=PALETTE["muted"]).pack(side=tk.LEFT, padx=6)


class HypothesisCard(tk.Frame):
    def __init__(self, parent: tk.Misc, hypothesis: Mapping[str, Any] | dict[str, Any]) -> None:
        super().__init__(parent, bg=PALETTE["surface"], highlightthickness=1, highlightbackground=PALETTE["border"])
        label(self, str(hypothesis.get("name", "Unnamed hypothesis")), font=("TkDefaultFont", 10, "bold")).pack(anchor=tk.W, padx=8, pady=(6, 0))
        StatusBadge(self, str(hypothesis.get("state", "UNKNOWN"))).pack(anchor=tk.W, padx=8, pady=6)


class SimulationBatchCard(tk.Frame):
    def __init__(self, parent: tk.Misc, batch: Mapping[str, Any] | dict[str, Any]) -> None:
        super().__init__(parent, bg=PALETTE["surface"], highlightthickness=1, highlightbackground=PALETTE["border"])
        expected = batch.get("expected_child_count", batch.get("child_count", 0))
        discovered = len(batch.get("children", []))
        label(self, f"Parent: {batch.get('parent_id', 'Unknown')} | expected children: {expected} | fetched: {discovered} | SEQUENTIAL", font=("TkFixedFont", 9)).pack(anchor=tk.W, padx=8, pady=(6, 2))
        line = tk.Frame(self, bg=PALETTE["surface"])
        line.pack(fill=tk.X, padx=8, pady=(0, 6))
        StatusBadge(line, str(batch.get("state", "UNKNOWN"))).pack(side=tk.LEFT)
        label(line, f"Shared: {batch.get('shared_settings', 'UNKNOWN')} | child fetch: {batch.get('children_fetch_state', 'UNKNOWN')}", fg=PALETTE["muted"], wraplength=760, justify=tk.LEFT).pack(side=tk.LEFT, padx=8)


class ChildSimulationRow(tk.Frame):
    def __init__(self, parent: tk.Misc, child: Mapping[str, Any] | dict[str, Any]) -> None:
        super().__init__(parent, bg=PALETTE["surface"])
        top = tk.Frame(self, bg=PALETTE["surface"])
        top.pack(fill=tk.X)
        label(top, str(child.get("child_id", "Unknown child")), font=("TkFixedFont", 9)).pack(side=tk.LEFT, padx=6)
        label(top, f"alpha: {child.get('alpha_id') or 'NOT AVAILABLE'} | progress: {child.get('progress', 'UNKNOWN')}", fg=PALETTE["muted"], font=("TkDefaultFont", 8)).pack(side=tk.LEFT, padx=6)
        StatusBadge(top, str(child.get("status", "UNKNOWN"))).pack(side=tk.RIGHT, padx=6)
        label(self, str(child.get("expression", "Expression unavailable")), fg=PALETTE["muted"], font=("TkFixedFont", 9), anchor=tk.W, wraplength=780, justify=tk.LEFT).pack(fill=tk.X, padx=18, pady=(0, 3))


class ModelSeat(tk.Frame):
    def __init__(self, parent: tk.Misc, seat: Mapping[str, Any] | dict[str, Any]) -> None:
        super().__init__(parent, bg=PALETTE["surface"])
        label(self, f"{seat.get('role', 'Unknown role')} | {seat.get('provider', 'Unverified provider')}").pack(side=tk.LEFT, padx=6)
        StatusBadge(self, str(seat.get("status", "UNKNOWN"))).pack(side=tk.RIGHT, padx=6)


class GateResult(tk.Frame):
    def __init__(self, parent: tk.Misc, gate: Mapping[str, Any] | dict[str, Any]) -> None:
        super().__init__(parent, bg=PALETTE["surface"])
        label(self, str(gate.get("name", "Unnamed gate"))).pack(side=tk.LEFT, padx=6)
        StatusBadge(self, str(gate.get("result", "UNKNOWN"))).pack(side=tk.LEFT, padx=6)
        label(self, f"Metric: {gate.get('metric', 'Unavailable')} | Threshold: {gate.get('threshold', 'Unavailable')} | Remedy: {gate.get('remedy', 'UNSPECIFIED')}", fg=PALETTE["muted"], wraplength=760, justify=tk.LEFT).pack(side=tk.LEFT, padx=6)


class EvidenceDrawer(tk.Frame):
    def __init__(self, parent: tk.Misc) -> None:
        super().__init__(parent, bg=PALETTE["surface"], width=300, highlightthickness=1, highlightbackground=PALETTE["border"])
        self.marker = "MOCK DATA — NOT CONNECTED TO CONTROL PLANE"
        self.title = label(self, "Evidence (read-only)", font=("TkDefaultFont", 10, "bold"))
        self.title.pack(anchor=tk.W, padx=8, pady=8)
        self.content = tk.Text(self, bg=PALETTE["surface_alt"], fg=PALETTE["text"], relief=tk.FLAT, height=12, wrap=tk.WORD, state=tk.DISABLED, takefocus=True)
        self.content.pack(fill=tk.BOTH, expand=True, padx=8, pady=(0, 8))

    def show_packet(self, packet: Mapping[str, Any]) -> None:
        self.content.configure(state=tk.NORMAL)
        self.content.delete("1.0", tk.END)
        if self.marker:
            self.content.insert(tk.END, f"{self.marker}\n\n")
        for key, value in packet.items():
            self.content.insert(tk.END, f"{key}: {value}\n")
        self.content.configure(state=tk.DISABLED)


class ConfirmationModal(tk.Toplevel):
    """Focus-trapping command review modal; no command dispatch in Part 1."""

    def __init__(self, parent: tk.Misc, details: Mapping[str, Any] | None = None) -> None:
        super().__init__(parent)
        self.transient(parent.winfo_toplevel())
        self.title("Confirmation required")
        self.configure(bg=PALETTE["surface"])
        self.resizable(False, False)
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.bind("<Escape>", lambda _event: "break")
        label(self, "BACKEND REQUIRED", fg=PALETTE["amber"], font=("TkDefaultFont", 11, "bold")).pack(padx=16, pady=(14, 4))
        for key, value in (details or {}).items():
            label(self, f"{key.replace('_', ' ').title()}: {value}", fg=PALETTE["muted"], anchor=tk.W).pack(fill=tk.X, padx=16, pady=2)
        self.close_button = tk.Button(self, text="Close", command=self.close, bg=PALETTE["surface_alt"], fg=PALETTE["text"], takefocus=True)
        self.close_button.pack(pady=14)
        self.grab_set()
        self.close_button.focus_set()

    def close(self) -> None:
        self.grab_release()
        self.destroy()


class ApprovalConfirmationModal(ConfirmationModal):
    """Read-only final-approval preview bound to the seven security fields."""

    REQUIRED_FIELDS = (
        "user_identity", "candidate_id", "expression_hash",
        "configuration_hash", "rule_version", "evidence_packet_hash",
        "timestamp",
    )

    def __init__(self, parent: tk.Misc, binding: Mapping[str, Any]) -> None:
        missing = [field for field in self.REQUIRED_FIELDS if not binding.get(field)]
        if missing:
            raise ValueError(f"Approval binding missing fields: {', '.join(missing)}")
        self.binding = {field: binding[field] for field in self.REQUIRED_FIELDS}
        super().__init__(parent, {
            "command": "APPROVE_FINAL_SUBMISSION",
            **self.binding,
            "expected_transition": "NOT REQUESTED -> APPROVAL RECORDED FOR EXACT HASHES",
            "quota_impact": "NONE; WorldQuant submission remains a separate human action through Quartermaster",
            "reversibility": "No; changed candidate/config/evidence requires re-approval",
            "audit_consequence": "HumanApprovalRecorded event required",
        })
        self.wm_title("Final submission approval preview")


class UnknownStateBanner(tk.Frame):
    def __init__(self, parent: tk.Misc, what: str = "State is unknown", why: str = "Fixture state selected", blocked: str = "No consequential action can safely happen") -> None:
        super().__init__(parent, bg="#3a2a22", highlightthickness=1, highlightbackground=PALETTE["amber"])
        label(self, f"UNKNOWN: {what}", bg="#3a2a22", fg=PALETTE["amber"], font=("TkDefaultFont", 10, "bold")).pack(anchor=tk.W, padx=8, pady=(6, 0))
        label(self, f"Why: {why}\nBlocked: {blocked}", bg="#3a2a22", fg=PALETTE["text"], justify=tk.LEFT).pack(anchor=tk.W, padx=8, pady=(2, 6))
