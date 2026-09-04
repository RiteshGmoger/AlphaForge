"""The Part 1 AlphaForge shell and complete navigation registry."""

from __future__ import annotations

import tkinter as tk
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from .components import PALETTE, EvidenceDrawer, StatusBadge, UnknownStateBanner, configure_style, label
from .contracts import EventEnvelope, GlobalState
from .fixtures import FixtureEventEmitter, FixtureReadModelProvider
from .layout_state import LayoutState
from .palette import PaletteIndex, PaletteEntry, match
from .attention import aggregate_attention
from .part2 import Part2Screens
from .part3 import Part3Screens
from .part4 import Part4Screens
from .part5 import Part5Screens
from .part6 import Part6Screens


@dataclass(frozen=True)
class Route:
    key: str
    label: str
    group: str | None = None


ROUTES = (
    Route("control_tower", "CONTROL TOWER"),
    Route("programs", "Programs", "RESEARCH"),
    Route("hypothesis_workspaces", "Hypothesis Workspaces", "RESEARCH"),
    Route("dataset_intelligence", "Dataset Intelligence", "RESEARCH"),
    Route("template_lab", "Template Lab", "RESEARCH"),
    Route("experiment_graph", "Experiment Graph", "RESEARCH"),
    Route("campaigns", "Campaigns", "SIMULATIONS"),
    Route("queue", "Queue", "SIMULATIONS"),
    Route("quartermaster", "Quartermaster", "SIMULATIONS"),
    Route("results", "Results", "EVIDENCE"),
    Route("model_council", "Model Council", "EVIDENCE"),
    Route("statistical_governance", "Statistical Governance", "EVIDENCE"),
    Route("submission_board", "Submission Board", "EVIDENCE"),
    Route("research_frontier", "Research Frontier", "STRATEGY"),
    Route("alpha_portfolio", "Alpha Portfolio", "STRATEGY"),
    Route("pyramid_strategy", "Pyramid Strategy", "STRATEGY"),
    Route("failure_intelligence", "Failure Intelligence", "STRATEGY"),
    Route("provider_health", "Provider Health", "OPERATIONS"),
    Route("system_health", "System Health", "OPERATIONS"),
    Route("audit_log", "Audit Log", "OPERATIONS"),
    Route("worldquant_rules", "WorldQuant Rules", "KNOWLEDGE"),
    Route("dataset_catalogue", "Dataset Catalogue", "KNOWLEDGE"),
    Route("operator_semantics", "Operator Semantics", "KNOWLEDGE"),
    Route("compliance", "Compliance", "KNOWLEDGE"),
    Route("chat", "CHAT"),
    Route("settings", "SETTINGS"),
    Route("policies", "Policies", "SETTINGS"),
    Route("model_routing", "Model Routing", "SETTINGS"),
    Route("permissions", "Permissions", "SETTINGS"),
    Route("legacy_workflow", "Legacy Workflow"),
)


class AlphaForgeShell:
    """AlphaForge cockpit surface supporting fixture and live read-model providers."""

    marker = "MOCK DATA — NOT CONNECTED TO CONTROL PLANE"

    #: The repository's knowledge base, indexed into §2.1's fourth palette category. `docs/` rather
    #: than the repository root because that is where the thirteen topic files and their `INDEX.md`
    #: live; `PaletteIndex.knowledge` answers a missing directory with no rows, so a wrong path here
    #: would be an empty category that looks exactly like a category nobody wired.
    KNOWLEDGE_ROOT = Path(__file__).resolve().parents[2] / "docs" / "worldquant_knowledge"

    def __init__(self, parent: tk.Misc, *, provider: Any | None = None, emitter: FixtureEventEmitter | None = None, legacy_callback: Callable[[], None] | None = None, layout_state: LayoutState | None = None) -> None:
        self.provider = provider or FixtureReadModelProvider()
        self.marker = str(getattr(self.provider, "marker", self.__class__.marker))
        self.emitter = emitter or FixtureEventEmitter()
        self.legacy_callback = legacy_callback
        self.layout_state = layout_state or LayoutState()
        # A marker means fixture data, and fixture mode reads no real file: a palette that mixed
        # thirteen genuine platform rules into a surface captioned NOT CONNECTED would be the one
        # place in this UI where a mock screen showed something true, which is the confusion the
        # marker exists to prevent. Live composition gets the real directory.
        self.palette_index = PaletteIndex(self.provider, ROUTES, None if self.marker else self.KNOWLEDGE_ROOT)
        self._palette_window: tk.Toplevel | None = None
        self._palette_query: tk.StringVar | None = None
        self._palette_list: tk.Listbox | None = None
        self._palette_matches: tuple[PaletteEntry, ...] = ()
        self.part2 = Part2Screens(self)
        self.part3 = Part3Screens(self)
        self.part4 = Part4Screens(self)
        self.part5 = Part5Screens(self)
        self.part6 = Part6Screens(self)
        self.selected_program: str | None = None
        self.selected_workspace: str | None = None
        self.current_route = "control_tower"
        self.frame = tk.Frame(parent, bg=PALETTE["background"])
        configure_style(self.frame)
        self._create_shell()
        self.frame.bind_all("<Control-k>", self._open_palette, add="+")
        self.frame.bind_all("<Command-k>", self._open_palette, add="+")
        self.frame.bind_all("<KeyPress-g>", self._remember_g, add="+")
        self.frame.bind_all("<KeyPress-c>", self._navigate_control_tower, add="+")
        self.emitter.subscribe(self._on_event)
        self.navigate("control_tower")

    def _create_shell(self) -> None:
        self.header = tk.Frame(self.frame, bg=PALETTE["surface_alt"], height=42)
        self.header.pack(fill=tk.X)
        self.header.pack_propagate(False)
        label(self.header, "ALPHAFORGE", bg=PALETTE["surface_alt"], fg=PALETTE["cyan"], font=("TkDefaultFont", 13, "bold")).pack(side=tk.LEFT, padx=12)
        self.context_label = label(self.header, "Program: Unselected | Workspace: Unselected", bg=PALETTE["surface_alt"], fg=PALETTE["muted"])
        self.context_label.pack(side=tk.LEFT, padx=8)
        source = "fixture event emitter" if getattr(self.provider, "marker", "") else "B8 read-model provider"
        self.state_badge = StatusBadge(self.header, self.provider.state.value, source=source, timestamp=self.provider.last_updated)
        self.state_badge.pack(side=tk.RIGHT, padx=8, pady=8)
        self.chat_button = tk.Button(self.header, text="Chat", command=self.part6.toggle_chat_drawer, bg=PALETTE["surface_alt"], fg=PALETTE["cyan"], relief=tk.FLAT, takefocus=True)
        self.chat_button.pack(side=tk.RIGHT, padx=4)
        self.attention_button = tk.Button(self.header, text=f"Attention: {len(aggregate_attention(self.provider))}", command=self.part2.toggle_attention, bg=PALETTE["surface_alt"], fg=PALETTE["cyan"], relief=tk.FLAT, takefocus=True)
        self.attention_button.pack(side=tk.RIGHT, padx=4)

        body = tk.Frame(self.frame, bg=PALETTE["background"])
        body.pack(fill=tk.BOTH, expand=True)
        self.nav = tk.Frame(body, bg=PALETTE["surface"], width=210)
        self.nav.pack(side=tk.LEFT, fill=tk.Y)
        self.nav.pack_propagate(False)
        self.main = tk.Frame(body, bg=PALETTE["background"])
        self.main.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.context_rail = tk.Frame(body, bg=PALETTE["surface"], width=240)
        self.context_rail.pack(side=tk.RIGHT, fill=tk.Y)
        self.context_rail.pack_propagate(False)
        self._create_nav()
        self.pinned_bar = tk.Frame(self.frame, bg=PALETTE["surface_alt"], height=30)
        self.pinned_bar.pack(fill=tk.X, before=body)
        self.pinned_bar.pack_propagate(False)
        self._render_pinned()
        self._create_context_rail()
        self.breadcrumb = label(self.header, "Control Tower", bg=PALETTE["surface_alt"], fg=PALETTE["muted"])
        self.breadcrumb.pack(side=tk.LEFT, padx=8)

        self.status = tk.Frame(self.frame, bg=PALETTE["surface_alt"], height=28)
        self.status.pack(fill=tk.X)
        self.status.pack_propagate(False)
        source_text = "Fixture event stream | Backend: NOT CONNECTED" if getattr(self.provider, "marker", "") else "B8 read-model snapshot | Backend: READ-ONLY"
        self.status_label = label(self.status, f"{source_text} | {self.provider.state.value} | Last updated: {self.provider.last_updated}", bg=PALETTE["surface_alt"], fg=PALETTE["muted"], font=("TkDefaultFont", 8), anchor=tk.W)
        self.status_label.pack(fill=tk.X, padx=8)

    def _create_nav(self) -> None:
        previous_group: str | None = None
        self.nav_buttons: dict[str, tk.Button] = {}
        self._group_buttons: dict[str, list[tk.Button]] = {}
        self._group_headers: dict[str, tk.Button] = {}
        for route in ROUTES:
            if route.group != previous_group and route.group is not None:
                group = route.group
                header = tk.Button(self.nav, text="v " + group, command=lambda name=group: self._toggle_group(name), anchor=tk.W, bg=PALETTE["surface"], fg=PALETTE["muted"], relief=tk.FLAT, padx=10, pady=7, takefocus=True)
                header.pack(fill=tk.X)
                self._group_headers[group] = header
                self._group_buttons[group] = []
            previous_group = route.group
            button = tk.Button(self.nav, text=route.label, command=lambda key=route.key: self.navigate(key), anchor=tk.W, bg=PALETTE["surface"], fg=PALETTE["text"], activebackground=PALETTE["surface_alt"], activeforeground=PALETTE["cyan"], relief=tk.FLAT, padx=12, pady=4, takefocus=True)
            button.pack(fill=tk.X)
            button.configure(highlightthickness=1, highlightbackground=PALETTE["surface"], highlightcolor=PALETTE["cyan"])
            self.nav_buttons[route.key] = button
            if route.group is not None:
                self._group_buttons[route.group].append(button)
        tk.Label(self.nav, text="RECENT", bg=PALETTE["surface"], fg=PALETTE["muted"], anchor=tk.W, padx=10, pady=7).pack(side=tk.BOTTOM, fill=tk.X)
        self._recent_frame = tk.Frame(self.nav, bg=PALETTE["surface"])
        self._recent_frame.pack(side=tk.BOTTOM, fill=tk.X)
        self._render_recent()
        for group in self._group_buttons:
            if group in self.layout_state.data.get("collapsed_groups", []):
                self._set_group_visible(group, False)

    def _set_group_visible(self, group: str, visible: bool) -> None:
        for button in self._group_buttons.get(group, []):
            if visible:
                button.pack(fill=tk.X)
            else:
                button.pack_forget()
        header = self._group_headers.get(group)
        if header is not None:
            header.configure(text=("> " if not visible else "v ") + group)

    def _toggle_group(self, group: str) -> None:
        collapsed = set(self.layout_state.data.get("collapsed_groups", []))
        visible = group in collapsed
        if visible:
            collapsed.remove(group)
        else:
            collapsed.add(group)
        self.layout_state.data["collapsed_groups"] = sorted(collapsed)
        self.layout_state.save()
        self._set_group_visible(group, visible)

    def _render_recent(self) -> None:
        for child in self._recent_frame.winfo_children():
            child.destroy()
        by_key = {route.key: route for route in ROUTES}
        for key in self.layout_state.data.get("recent_routes", []):
            route = by_key.get(str(key))
            if route is not None:
                tk.Button(self._recent_frame, text=route.label, command=lambda value=route.key: self.navigate(value), anchor=tk.W, bg=PALETTE["surface"], fg=PALETTE["muted"], relief=tk.FLAT, padx=12, pady=2, takefocus=True).pack(fill=tk.X)

    def pin_entity(self, entity_id: str, route: str, label_text: str) -> None:
        self.layout_state.pin(entity_id, route, label_text)
        self._render_pinned()

    def unpin_entity(self, entity_id: str) -> None:
        self.layout_state.data["pinned_entities"] = [item for item in self.layout_state.data.get("pinned_entities", []) if item.get("entity_id") != entity_id]
        self.layout_state.save()
        self._render_pinned()

    def _render_pinned(self) -> None:
        if not hasattr(self, "pinned_bar"):
            return
        for child in self.pinned_bar.winfo_children():
            child.destroy()
        items = self.layout_state.data.get("pinned_entities", [])
        if not items:
            label(self.pinned_bar, "Pinned entities: none", bg=PALETTE["surface_alt"], fg=PALETTE["muted"], padx=10).pack(side=tk.LEFT)
            return
        label(self.pinned_bar, "Pinned:", bg=PALETTE["surface_alt"], fg=PALETTE["muted"], padx=8).pack(side=tk.LEFT)
        for item in items:
            tk.Button(self.pinned_bar, text=str(item.get("label") or item.get("entity_id")), command=lambda route=item.get("route"): self.navigate(str(route)), bg=PALETTE["surface_alt"], fg=PALETTE["cyan"], relief=tk.FLAT, takefocus=True).pack(side=tk.LEFT, padx=2)

    def _create_context_rail(self) -> None:
        label(self.context_rail, "CONTEXT", font=("TkDefaultFont", 10, "bold"), padx=10, pady=10).pack(anchor=tk.W)
        if self.marker:
            label(self.context_rail, self.marker, fg=PALETTE["amber"], wraplength=210, justify=tk.LEFT, padx=10).pack(anchor=tk.W)
            text = "No program selected\nNo workspace selected\n\nAll information is fixture-only."
        else:
            text = "No program selected\nNo workspace selected\n\nRead-only B8 snapshot. Consequential actions remain backend controlled."
        label(self.context_rail, text, fg=PALETTE["muted"], justify=tk.LEFT, padx=10, pady=10).pack(anchor=tk.W)
        self.evidence_drawer = EvidenceDrawer(self.context_rail)
        self.evidence_drawer.marker = self.marker
        self.evidence_drawer.pack(fill=tk.BOTH, expand=True, padx=8, pady=8)

    def _set_context(self, program_id: str | None, workspace_id: str | None) -> None:
        self.selected_program = program_id
        self.selected_workspace = workspace_id
        self.context_label.configure(text=f"Program: {program_id or 'Unselected'} | Workspace: {workspace_id or 'Unselected'}")

    def navigate(self, key: str) -> None:
        if key not in self.nav_buttons:
            raise KeyError(f"Unknown route: {key}")
        if key == "legacy_workflow" and self.legacy_callback is not None:
            self.legacy_callback()
            return
        self.current_route = key
        self.layout_state.remember_route(key)
        self._render_recent()
        route = next(route for route in ROUTES if route.key == key)
        self.breadcrumb.configure(text=" / ".join(item for item in (route.group, route.label) if item))
        for route_key, button in self.nav_buttons.items():
            button.configure(fg=PALETTE["cyan"] if route_key == key else PALETTE["text"], bg=PALETTE["surface_alt"] if route_key == key else PALETTE["surface"])
        for child in self.main.winfo_children():
            child.destroy()
        if self.part2.can_render(key):
            self.part2.render(key)
            return
        if self.part3.can_render(key):
            self.part3.render(key)
            return
        if self.part4.can_render(key):
            self.part4.render(key)
            return
        if self.part5.can_render(key):
            self.part5.render(key)
            return
        if self.part6.can_render(key):
            self.part6.render(key)
            return
        label(self.main, self.marker, bg=PALETTE["background"], fg=PALETTE["amber"], font=("TkDefaultFont", 9, "bold")).pack(anchor=tk.W, padx=20, pady=(20, 8))
        label(self.main, route.label, bg=PALETTE["background"], font=("TkDefaultFont", 16, "bold")).pack(anchor=tk.W, padx=20)
        if self.provider.state in {GlobalState.STALE, GlobalState.BACKEND_UNAVAILABLE, GlobalState.AUTH_INTERACTION_REQUIRED}:
            state = "STALE DATA" if self.provider.state is GlobalState.STALE else ("AUTH INTERACTION REQUIRED" if self.provider.state is GlobalState.AUTH_INTERACTION_REQUIRED else "BACKEND UNAVAILABLE")
            UnknownStateBanner(self.main, what=state, why="Selected via fixture event emitter", blocked="No control-plane command is available").pack(fill=tk.X, padx=20, pady=16)
        label(self.main, "NOT YET IMPLEMENTED", bg=PALETTE["background"], fg=PALETTE["muted"], font=("TkDefaultFont", 11)).pack(anchor=tk.W, padx=20, pady=(20, 4))
        label(self.main, "Part 1 provides the navigation, state surface, contracts, fixtures, and component library only. This route has no feature screen or backend action.", bg=PALETTE["background"], fg=PALETTE["muted"], wraplength=600, justify=tk.LEFT).pack(anchor=tk.W, padx=20)
        self.evidence_drawer.show_packet({"route": route.key, "state": self.provider.state.value, "source": "fixture provider" if self.marker else "B8 read-model provider", "marker": self.marker})

    def _remember_g(self, _event: tk.Event) -> None:
        self._g_pending = True
        self.frame.after(800, lambda: setattr(self, "_g_pending", False))

    def _navigate_control_tower(self, _event: tk.Event) -> None:
        if getattr(self, "_g_pending", False):
            self.navigate("control_tower")
            self._g_pending = False

    def _open_palette(self, _event: tk.Event | None = None) -> str:
        if self._palette_window is not None and self._palette_window.winfo_exists():
            self._close_palette()
            return "break"
        window = tk.Toplevel(self.frame)
        self._palette_window = window
        window.title("AlphaForge Palette")
        window.transient(self.frame.winfo_toplevel())
        window.geometry("620x430")
        window.configure(bg=PALETTE["surface"])
        query = tk.StringVar()
        self._palette_query = query
        entry = tk.Entry(window, textvariable=query, bg=PALETTE["surface_alt"], fg=PALETTE["text"], insertbackground=PALETTE["cyan"], relief=tk.FLAT)
        entry.pack(fill=tk.X, padx=10, pady=10)
        listing = tk.Listbox(window, bg=PALETTE["surface"], fg=PALETTE["text"], selectbackground="#214b52", relief=tk.FLAT, activestyle="none", takefocus=True)
        listing.pack(fill=tk.BOTH, expand=True, padx=10, pady=(0, 10))
        self._palette_list = listing
        query.trace_add("write", lambda *_: self._refresh_palette())
        listing.bind("<Return>", self._activate_palette)
        listing.bind("<Escape>", lambda _e: self._close_palette())
        window.bind("<Escape>", lambda _e: self._close_palette())
        window.bind("<Return>", self._activate_palette)
        self._refresh_palette()
        entry.focus_set()
        return "break"

    def _refresh_palette(self) -> None:
        if self._palette_list is None:
            return
        self._palette_matches = match(self.palette_index.entries(), self._palette_query.get() if self._palette_query else "", limit=30)
        self._palette_list.delete(0, tk.END)
        for entry in self._palette_matches:
            suffix = f" [{entry.detail}]" if entry.detail else ""
            self._palette_list.insert(tk.END, f"{entry.category}: {entry.label}{suffix}")
        if self._palette_matches:
            self._palette_list.selection_set(0)

    def _activate_palette(self, _event: tk.Event | None = None) -> str:
        if self._palette_list is None or not self._palette_matches:
            return "break"
        index = self._palette_list.curselection()
        entry = self._palette_matches[index[0] if index else 0]
        self._close_palette()
        if entry.actionable:
            self.navigate(entry.route)
        return "break"

    def _close_palette(self) -> None:
        if self._palette_window is not None and self._palette_window.winfo_exists():
            self._palette_window.destroy()
        self._palette_window = None
        self._palette_list = None
        self._palette_query = None

    def _on_event(self, event: EventEnvelope) -> None:
        state = GlobalState(event.payload["state"])
        self.provider.set_state(state)
        self.state_badge.configure(text=state.value, fg=PALETTE["amber"] if state is not GlobalState.LIVE else PALETTE["green"])
        source_text = "Fixture event stream | Backend: NOT CONNECTED" if getattr(self.provider, "marker", "") else "B8 read-model snapshot | Backend: READ-ONLY"
        self.status_label.configure(text=f"{source_text} | {state.value} | Last updated: {self.provider.last_updated}")
        self.navigate(self.current_route)
