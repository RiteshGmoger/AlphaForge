"""Fixture-backed Part 3 screens: preregistration, datasets, templates, rules."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Any, Iterable, Mapping

try:  # Supports both ``generation_two.gui`` and legacy top-level ``gui`` imports.
    from ...data_fetcher.smart_search import SmartSearchEngine
except ImportError:  # pragma: no cover - exercised by legacy top-level imports
    from generation_two.data_fetcher.smart_search import SmartSearchEngine
from .components import PALETTE, StatusBadge, UnknownStateBanner, apply_density, label


PART3_INERT_COMMANDS = {
    "Freeze preregistration": "FREEZE_PREREGISTRATION",
    "Generate templates": "GENERATE_TEMPLATES",
    "Approve template set": "APPROVE_TEMPLATE_SET",
    "Reject template set": "REJECT_TEMPLATE_SET",
    "Create new version": "CREATE_NEW_VERSION",
    "Validate candidates": "VALIDATE_CANDIDATES",
    "Open lineage": "OPEN_LINEAGE",
    "Mark for human review": "MARK_HUMAN_REVIEW",
}

DATASET_COLUMNS = (
    ("id", "Field ID", 28), ("dataset", "Dataset", 18), ("category", "Category", 13),
    ("subcategory", "Subcategory", 18), ("type", "Type", 10), ("coverage", "Coverage", 10),
    ("decision", "Decision", 16), ("provenance_state", "Provenance", 18),
)


def _nested(row: Mapping[str, Any], key: str) -> Any:
    value = row.get(key, "UNKNOWN")
    return value.get("name", "UNKNOWN") if isinstance(value, Mapping) else value


def catalogue_rows(
    rows: Iterable[Mapping[str, Any]],
    *,
    query: str = "",
    dataset: str = "ALL",
    category: str = "ALL",
    subcategory: str = "ALL",
    region: str = "ALL",
    delay: str = "ALL",
    universe: str = "ALL",
    field_type: str = "ALL",
    decision: str = "ALL",
    provenance_state: str = "ALL",
    minimum_coverage: float = 0.0,
    sort_by: str = "id",
    descending: bool = False,
) -> list[dict[str, Any]]:
    """Filter and sort catalogue read-model rows without mutating the provider."""
    query_lower = query.strip().lower()
    result: list[dict[str, Any]] = []
    for original in rows:
        row = dict(original)
        row["dataset"] = _nested(row, "dataset")
        row["category"] = _nested(row, "category")
        row["subcategory"] = _nested(row, "subcategory")
        haystack = " ".join(str(row.get(key, "")) for key in ("id", "description", "dataset", "category", "subcategory", "type"))
        if query_lower and query_lower not in haystack.lower():
            continue
        if dataset != "ALL" and row["dataset"] != dataset:
            continue
        if category != "ALL" and row["category"] != category:
            continue
        if subcategory != "ALL" and row["subcategory"] != subcategory:
            continue
        if region != "ALL" and str(row.get("region", "UNKNOWN")) != region:
            continue
        if delay != "ALL" and str(row.get("delay", "UNKNOWN")) != delay:
            continue
        if universe != "ALL" and str(row.get("universe", "UNKNOWN")) != universe:
            continue
        if field_type != "ALL" and str(row.get("type", "UNKNOWN")) != field_type:
            continue
        if decision != "ALL" and row.get("decision") != decision:
            continue
        if provenance_state != "ALL" and row.get("provenance_state") != provenance_state:
            continue
        if float(row.get("coverage", 0.0)) < minimum_coverage:
            continue
        result.append(row)
    def sort_value(item: Mapping[str, Any]) -> tuple[bool, Any]:
        value = item.get(sort_by)
        if isinstance(value, (int, float)):
            return value is None, float(value)
        return value is None, str(value or "").lower()

    result.sort(key=sort_value, reverse=descending)
    return result


def validate_preregistration(draft: Mapping[str, Any]) -> list[str]:
    """Validate only draft fields; frozen records are never edited by this function."""
    errors: list[str] = []
    if not str(draft.get("hypothesis_version", "")).strip():
        errors.append("Hypothesis version is required")
    if not draft.get("allowed_datasets"):
        errors.append("At least one allowed dataset is required")
    if not draft.get("allowed_operators"):
        errors.append("At least one allowed operator is required")
    for key in ("region", "universe", "test_period", "stopping_rule"):
        if not str(draft.get(key, "")).strip():
            errors.append(f"{key.replace('_', ' ').title()} is required")
    try:
        if int(draft.get("maximum_templates", 0)) < 1:
            errors.append("Maximum templates must be at least 1")
        if int(draft.get("maximum_sweep_variants", 0)) < 1:
            errors.append("Maximum sweep variants must be at least 1")
        if int(draft.get("maximum_rounds", 0)) < 1:
            errors.append("Maximum rounds must be at least 1")
        if int(draft.get("statistical_budget", 0)) < 1:
            errors.append("Statistical budget must be at least 1")
    except (TypeError, ValueError):
        errors.append("Numeric preregistration limits must be integers")
    if str(draft.get("test_period_state", "")) == "FROZEN" and draft.get("frozen_timestamp") is None:
        errors.append("Frozen preregistration requires a frozen timestamp")
    return errors


def compare_candidates(candidates: list[Mapping[str, Any]], indexes: tuple[int, ...]) -> dict[str, Any]:
    """Build a read-only comparison summary for two or more fixture candidates."""
    selected = [candidates[index] for index in indexes if 0 <= index < len(candidates)]
    if len(selected) < 2:
        return {"status": "SELECT AT LEAST TWO CANDIDATES", "rows": []}
    keys = ("candidate_id", "expression", "dataset_fields", "operators", "settings", "compiler_result", "rule_result", "gate_status")
    rows = [{key: [candidate.get(key, "UNKNOWN") for candidate in selected] for key in keys}]
    return {"status": f"COMPARING {len(selected)} CONCRETE CANDIDATES", "rows": rows}


class Part3Screens:
    """Part 3 renderer over the Part 1 fixture provider and Part 2 workspace."""

    def __init__(self, shell: Any) -> None:
        self.shell = shell
        self.provider = shell.provider
        self.catalogue = self.provider.dataset_catalogue()
        self.search_engine = SmartSearchEngine(data_fields={"USA": self.catalogue})
        self.catalogue_query = ""
        self.catalogue_filters = {
            "dataset": "ALL", "category": "ALL", "subcategory": "ALL",
            "region": "ALL", "delay": "ALL", "universe": "ALL",
            "field_type": "ALL", "decision": "ALL", "provenance_state": "ALL",
            "minimum_coverage": 0.0,
        }
        self.catalogue_sort = "id"
        self.catalogue_descending = False
        self.selected_candidate_indexes: tuple[int, ...] = ()
        self.draft_values: dict[str, Any] = {}
        self.draft_status = ""

    def can_render(self, route: str) -> bool:
        return route in {"dataset_intelligence", "template_lab", "worldquant_rules"}

    def render(self, route: str) -> None:
        if route == "dataset_intelligence":
            self.dataset_intelligence()
        elif route == "template_lab":
            self.template_lab()
        elif route == "worldquant_rules":
            self.knowledge_rules()

    def _page(self, title: str) -> tk.Frame:
        main = self.shell.main
        label(main, self.shell.marker, bg=PALETTE["background"], fg=PALETTE["amber"], font=("TkDefaultFont", 9, "bold")).pack(anchor=tk.W, padx=16, pady=(12, 4))
        label(main, title, bg=PALETTE["background"], font=("TkDefaultFont", 15, "bold")).pack(anchor=tk.W, padx=16)
        if self.provider.state.value != "LIVE":
            UnknownStateBanner(main, what=self.provider.state.value, why="Fixture read model is not live", blocked="No consequential action can safely happen").pack(fill=tk.X, padx=16, pady=(8, 0))
        content = tk.Frame(main, bg=PALETTE["background"])
        content.pack(fill=tk.BOTH, expand=True, padx=16, pady=10)
        return content

    def _panel(self, parent: tk.Misc, title: str) -> tk.Frame:
        frame = tk.Frame(parent, bg=PALETTE["surface"], highlightthickness=1, highlightbackground=PALETTE["border"])
        label(frame, title, font=("TkDefaultFont", 10, "bold"), padx=8, pady=6).pack(anchor=tk.W)
        return frame

    def _inert(self, parent: tk.Misc, text: str) -> tk.Button:
        command = PART3_INERT_COMMANDS.get(text, text.upper().replace(" ", "_"))
        return tk.Button(parent, text=f"{text} — BACKEND REQUIRED", state=tk.DISABLED, disabledforeground=PALETTE["muted"], bg=PALETTE["surface_alt"], relief=tk.FLAT, takefocus=True, name=f"inert_{command.lower()}")

    def _tree(self, parent: tk.Misc, columns: tuple[tuple[str, str, int], ...]) -> ttk.Treeview:
        tree = ttk.Treeview(parent, columns=[key for key, _, _ in columns], show="headings", style="AlphaForge.Treeview", selectmode="browse", takefocus=True)
        apply_density(tree, "scan")
        for key, heading, width in columns:
            tree.heading(key, text=heading)
            tree.column(key, width=width * 8, minwidth=70, anchor=tk.W)
        tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scrollbar = ttk.Scrollbar(parent, orient=tk.VERTICAL, command=tree.yview)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        tree.configure(yscrollcommand=scrollbar.set)
        return tree

    def render_workspace_surface(self, parent: tk.Misc, tab: str, dto: Any) -> None:
        if tab == "Preregistration":
            self.preregistration_surface(parent, dto)
        elif tab == "Dataset Intelligence":
            self.dataset_surface(parent)
        elif tab == "Template Lab":
            self.template_surface(parent)

    def _set_workspace_tab(self, tab: str) -> None:
        self.shell.part2.workspace_tab = tab
        self.shell.navigate("hypothesis_workspaces")

    def preregistration_surface(self, parent: tk.Misc, dto: Any) -> None:
        prereg = dict(dto.preregistration)
        frozen = prereg.get("test_period_state") == "FROZEN"
        panel = self._panel(parent, f"Preregistration · {prereg.get('status', 'UNKNOWN')}")
        panel.pack(fill=tk.BOTH, expand=True, padx=6, pady=6)
        state = "FROZEN — fields are immutable" if frozen else "DRAFT — edits are session-only until a backend exists"
        label(panel, state, fg=PALETTE["amber"] if frozen else PALETTE["cyan"], padx=8, pady=4).pack(anchor=tk.W)
        form = tk.Frame(panel, bg=PALETTE["surface"])
        form.pack(fill=tk.X, padx=8, pady=4)
        fields = (
            ("hypothesis_version", "Hypothesis version"), ("region", "Region"), ("delay", "Delay"),
            ("universe", "Universe"), ("test_period", "testPeriod"), ("maximum_templates", "Maximum templates"),
            ("maximum_sweep_variants", "Maximum sweep variants"), ("maximum_rounds", "Maximum rounds"),
            ("statistical_budget", "Statistical budget"),
        )
        entries: dict[str, tk.Entry] = {}
        for index, (key, title) in enumerate(fields):
            label(form, title, fg=PALETTE["muted"]).grid(row=index // 3 * 2, column=index % 3, sticky=tk.W, padx=4, pady=(3, 0))
            value = str(self.draft_values.get(key, prereg.get(key, "")))
            entry = tk.Entry(form, bg=PALETTE["surface_alt"], fg=PALETTE["text"], insertbackground=PALETTE["text"], width=22, takefocus=True)
            entry.insert(0, value)
            entry.configure(state=tk.DISABLED if frozen else tk.NORMAL)
            entry.grid(row=index // 3 * 2 + 1, column=index % 3, sticky=tk.EW, padx=4, pady=(0, 4))
            entries[key] = entry
        for column in range(3):
            form.grid_columnconfigure(column, weight=1)
        material = tk.Frame(panel, bg=PALETTE["surface"])
        material.pack(fill=tk.X, padx=8, pady=4)
        material_entries: dict[str, tk.Entry] = {}
        for column, (key, title, value) in enumerate((
            ("allowed_datasets", "Allowed datasets", ", ".join(prereg.get("allowed_datasets", []))),
            ("allowed_operators", "Allowed operators", ", ".join(prereg.get("allowed_operators", []))),
            ("stopping_rule", "Stopping rule", str(prereg.get("stopping_rule", ""))),
        )):
            label(material, title, fg=PALETTE["muted"]).grid(row=0, column=column, sticky=tk.W, padx=4)
            entry = tk.Entry(material, bg=PALETTE["surface_alt"], fg=PALETTE["text"], insertbackground=PALETTE["text"], width=28, takefocus=True)
            entry.insert(0, str(self.draft_values.get(key, value)))
            entry.configure(state=tk.DISABLED if frozen else tk.NORMAL)
            entry.grid(row=1, column=column, sticky=tk.EW, padx=4, pady=(0, 4))
            material.grid_columnconfigure(column, weight=1)
            material_entries[key] = entry
        text_panel = self._panel(panel, "Allowed datasets, operators, settings, and stopping rule")
        text_panel.pack(fill=tk.X, padx=8, pady=4)
        details = (
            f"Allowed datasets: {', '.join(prereg.get('allowed_datasets', []))}\n"
            f"Allowed operators: {', '.join(prereg.get('allowed_operators', []))}\n"
            f"Allowed settings: {prereg.get('allowed_settings', {})}\n"
            f"Stopping rule: {prereg.get('stopping_rule', 'UNKNOWN')}\n"
            f"Discovery/confirmation boundary: {prereg.get('discovery_confirmation_boundary', 'UNKNOWN')}\n"
            f"Rule bundle: {prereg.get('rule_bundle_hash', 'UNKNOWN')} | Knowledge bundle: {prereg.get('knowledge_bundle_hash', 'UNKNOWN')}"
        )
        label(text_panel, details, fg=PALETTE["muted"], justify=tk.LEFT, padx=8, pady=6, wraplength=760).pack(anchor=tk.W)
        actions = tk.Frame(panel, bg=PALETTE["surface"])
        actions.pack(fill=tk.X, padx=8, pady=6)
        status_label = label(actions, self.draft_status, fg=PALETTE["amber"], wraplength=500)
        status_label.pack(side=tk.LEFT, padx=4)

        def read_draft() -> dict[str, Any]:
            draft = dict(prereg)
            for key, entry in entries.items():
                draft[key] = entry.get()
            draft["allowed_datasets"] = [item.strip() for item in material_entries["allowed_datasets"].get().split(",") if item.strip()]
            draft["allowed_operators"] = [item.strip() for item in material_entries["allowed_operators"].get().split(",") if item.strip()]
            draft["stopping_rule"] = material_entries["stopping_rule"].get()
            draft["test_period_state"] = prereg.get("test_period_state")
            draft["frozen_timestamp"] = prereg.get("frozen_timestamp")
            return draft

        def save_draft() -> None:
            self.draft_values = read_draft()
            status_label.configure(text="DRAFT STORED IN THIS SESSION ONLY — no backend write")

        def validate() -> None:
            errors = validate_preregistration(read_draft())
            status_label.configure(text="VALID — client-side draft checks passed" if not errors else "INVALID DRAFT: " + "; ".join(errors), fg=PALETTE["green"] if not errors else PALETTE["amber"])

        if not frozen:
            tk.Button(actions, text="SAVE DRAFT (SESSION ONLY)", command=save_draft, bg=PALETTE["surface_alt"], fg=PALETTE["cyan"], relief=tk.FLAT, takefocus=True).pack(side=tk.LEFT, padx=3)
            tk.Button(actions, text="VALIDATE PREREGISTRATION", command=validate, bg=PALETTE["surface_alt"], fg=PALETTE["cyan"], relief=tk.FLAT, takefocus=True).pack(side=tk.LEFT, padx=3)
        self._inert(actions, "Freeze preregistration").pack(side=tk.LEFT, padx=3)
        if frozen:
            self._inert(actions, "Create new version").pack(side=tk.LEFT, padx=3)

    def dataset_surface(self, parent: tk.Misc) -> None:
        toolbar = tk.Frame(parent, bg=PALETTE["surface"])
        toolbar.pack(fill=tk.X, padx=6, pady=6)
        query = tk.StringVar(value=self.catalogue_query)
        label(toolbar, "Search", fg=PALETTE["muted"]).pack(side=tk.LEFT, padx=3)
        search = tk.Entry(toolbar, textvariable=query, bg=PALETTE["surface_alt"], fg=PALETTE["text"], insertbackground=PALETTE["text"], width=28, takefocus=True)
        search.pack(side=tk.LEFT, padx=3)
        values_by_key = {
            "dataset": ["ALL"] + sorted({_nested(row, "dataset") for row in self.catalogue}),
            "category": ["ALL"] + sorted({_nested(row, "category") for row in self.catalogue}),
            "subcategory": ["ALL"] + sorted({_nested(row, "subcategory") for row in self.catalogue}),
            "region": ["ALL"] + sorted({str(row.get("region", "UNKNOWN")) for row in self.catalogue}),
            "delay": ["ALL"] + sorted({str(row.get("delay", "UNKNOWN")) for row in self.catalogue}),
            "universe": ["ALL"] + sorted({str(row.get("universe", "UNKNOWN")) for row in self.catalogue}),
            "field_type": ["ALL"] + sorted({str(row.get("type", "UNKNOWN")) for row in self.catalogue}),
            "decision": ["ALL", "ELIGIBLE", "REJECTED", "UNVERIFIED", "MISSING METADATA"],
            "provenance_state": ["ALL", "UNVERIFIED", "MISSING METADATA"],
        }
        variables: dict[str, tk.StringVar] = {}
        primary_filters = tk.Frame(parent, bg=PALETTE["surface"])
        primary_filters.pack(fill=tk.X, padx=6, pady=(0, 3))
        secondary_filters = tk.Frame(parent, bg=PALETTE["surface"])
        secondary_filters.pack(fill=tk.X, padx=6, pady=(0, 3))
        for index, key in enumerate(("region", "delay", "universe", "dataset", "category", "subcategory", "field_type", "decision", "provenance_state")):
            variable = tk.StringVar(value=self.catalogue_filters[key])
            variables[key] = variable
            host = primary_filters if index < 5 else secondary_filters
            label(host, key.replace("_", " ").title(), fg=PALETTE["muted"], font=("TkDefaultFont", 8)).pack(side=tk.LEFT, padx=(3, 1))
            box = ttk.Combobox(host, textvariable=variable, values=values_by_key[key], state="readonly", width=14, takefocus=True)
            box.pack(side=tk.LEFT, padx=2)
            box.bind("<<ComboboxSelected>>", lambda _event, name=key, value=variable: self._update_catalogue(name, value.get(), query.get()))
        coverage = tk.StringVar(value=str(self.catalogue_filters["minimum_coverage"]))
        label(secondary_filters, "Min coverage", fg=PALETTE["muted"], font=("TkDefaultFont", 8)).pack(side=tk.LEFT, padx=(3, 1))
        coverage_box = ttk.Combobox(secondary_filters, textvariable=coverage, values=("0.0", "0.25", "0.5", "0.75", "0.9"), state="readonly", width=7, takefocus=True)
        coverage_box.pack(side=tk.LEFT, padx=2)
        coverage_box.bind("<<ComboboxSelected>>", lambda _event: self._update_catalogue("minimum_coverage", coverage.get(), query.get()))
        sort = tk.StringVar(value=self.catalogue_sort)
        sort_box = ttk.Combobox(toolbar, textvariable=sort, values=("id", "dataset", "category", "coverage", "decision"), state="readonly", width=12, takefocus=True)
        sort_box.pack(side=tk.LEFT, padx=2)
        sort_box.bind("<<ComboboxSelected>>", lambda _event: self._update_catalogue("sort", sort.get(), query.get()))
        tk.Button(toolbar, text="Search", command=lambda: self._update_catalogue("query", query.get(), query.get()), bg=PALETTE["surface_alt"], fg=PALETTE["cyan"], relief=tk.FLAT, takefocus=True).pack(side=tk.LEFT, padx=3)

        body = tk.Frame(parent, bg=PALETTE["background"])
        body.pack(fill=tk.BOTH, expand=True, padx=6, pady=4)
        table_panel = self._panel(body, f"RAW CATALOG · {len(self.catalogue)} fields · keyboard navigable")
        table_panel.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(0, 4))
        tree_host = tk.Frame(table_panel, bg=PALETTE["surface"])
        tree_host.pack(fill=tk.BOTH, expand=True, padx=6, pady=4)
        tree = self._tree(tree_host, DATASET_COLUMNS)
        source_rows = self.catalogue
        if self.catalogue_query.strip():
            ranked = self.search_engine.search_data_fields(self.catalogue_query, "USA", limit=len(self.catalogue))
            score_by_id = {field["id"]: score for field, score in ranked if score > 0}
            source_rows = [row for row in self.catalogue if row["id"] in score_by_id]
            source_rows.sort(key=lambda row: score_by_id[row["id"]], reverse=True)
        rows = catalogue_rows(source_rows, query="", **self.catalogue_filters, sort_by=self.catalogue_sort, descending=self.catalogue_descending)
        for row in rows:
            tree.insert("", tk.END, iid=str(row["catalogue_index"]), values=(row["id"], row["dataset"], row["category"], row["subcategory"], row["type"], f"{float(row.get('coverage', 0)):.3f}", row["decision"], row["provenance_state"]))
        tree.bind("<<TreeviewSelect>>", lambda _event: self._show_dataset_detail(tree, detail))
        detail = self._panel(body, "Decision and provenance")
        detail.pack(side=tk.RIGHT, fill=tk.Y, padx=(4, 0))
        label(detail, "Select a field row", fg=PALETTE["muted"], wraplength=240, justify=tk.LEFT, padx=8, pady=8).pack(anchor=tk.W)
        shortlist = self._panel(parent, "SCOUT SHORTLIST / ELIGIBLE")
        shortlist.pack(fill=tk.X, padx=6, pady=3)
        eligible = [row for row in self.catalogue if row["decision"] == "ELIGIBLE"]
        label(shortlist, "\n".join(f"{row['id']} — {row['decision_reason']}" for row in eligible[:6]), fg=PALETTE["muted"], justify=tk.LEFT, wraplength=900, padx=8, pady=5).pack(anchor=tk.W)
        rejected_panel = self._panel(parent, "REJECTED / MISSING METADATA")
        rejected_panel.pack(fill=tk.X, padx=6, pady=3)
        rejected = [row for row in self.catalogue if row["decision"] in {"REJECTED", "MISSING METADATA"}]
        label(rejected_panel, "\n".join(f"{row['id']} [{row['decision']}] — {row['decision_reason']}" for row in rejected[:6]), fg=PALETTE["muted"], justify=tk.LEFT, wraplength=900, padx=8, pady=5).pack(anchor=tk.W)

    def _show_dataset_detail(self, tree: ttk.Treeview, detail: tk.Frame) -> None:
        selection = tree.selection()
        if not selection:
            return
        index = int(selection[0])
        row = next((item for item in self.catalogue if item["catalogue_index"] == index), None)
        if row is None:
            return
        for child in detail.winfo_children():
            child.destroy()
        label(detail, row["id"], fg=PALETTE["cyan"], font=("TkFixedFont", 9, "bold"), wraplength=240, padx=8, pady=8).pack(anchor=tk.W)
        StatusBadge(detail, row["decision"]).pack(anchor=tk.W, padx=8)
        text = (
            f"Description: {row.get('description', 'UNKNOWN')}\n\n"
            f"Reason: {row.get('decision_reason', 'UNKNOWN')}\n"
            f"Source: {row.get('source', 'UNKNOWN')}\n"
            f"Rule ID: {row.get('rule_id') or 'NONE'}\n"
            f"Operator conflict: {row.get('operator_conflict') or 'NONE'}\n"
            f"Provenance: {row.get('provenance_state', 'UNKNOWN')}\n"
            f"Reconsideration: {row.get('reconsideration', 'UNKNOWN')}\n"
            f"Evidence packet: {row.get('evidence_packet', 'UNKNOWN')}"
        )
        label(detail, text, fg=PALETTE["muted"], wraplength=240, justify=tk.LEFT, padx=8, pady=8).pack(anchor=tk.W)

    def _update_catalogue(self, name: str, value: str, query: str) -> None:
        if name == "query":
            self.catalogue_query = value
        elif name == "sort":
            self.catalogue_sort = value
        elif name == "minimum_coverage":
            self.catalogue_filters[name] = float(value)
        else:
            self.catalogue_filters[name] = value
        self.catalogue_query = query if name != "query" else value
        self.shell.navigate("dataset_intelligence")

    def template_surface(self, parent: tk.Misc) -> None:
        data = self.provider.template_lab()
        if not data["families"]:
            # `template_lab()` already answers with `state` and `message` for exactly this case, and
            # nothing read either: the next line took `families[0]` and raised `IndexError` on any
            # provider that has no template read model — which is every live one, since B8 persists
            # no template family (`docs/REVIEW_PASSES.md` S-6). Banner rather than an empty panel,
            # because "no design space has been generated" is a state a human acts on.
            UnknownStateBanner(
                parent, what=str(data.get("message", "NO TEMPLATE READ MODEL")),
                why=f"Template state is {data.get('state', 'UNKNOWN')}",
                blocked="No family, candidate or comparison can be shown",
            ).pack(fill=tk.X, padx=6, pady=6)
            return
        family = data["families"][0]
        left = self._panel(parent, "Template Family — design space")
        left.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(6, 3), pady=6)
        family_text = (
            f"Family ID: {family['family_id']}\nHypothesis version: {family['hypothesis_version']}\n"
            f"Rationale: {family['rationale']}\nDimensions: {family['dimensions']}\nAllowed values: {family['allowed_values']}\n"
            f"Dataset categories: {family['dataset_categories']}\nOperators: {family['operator_set']}\n"
            f"Expected candidates: {family['expected_candidate_count']}\nExpected quota cost: {family['expected_quota_cost']}\n"
            f"Pyramid impact: {family['pyramid_impact']}\nFamily hash: {family['family_hash']}\n"
            f"Created by: {family['created_by_model']}\nApproval: {family['approval_state']}"
        )
        label(left, family_text, fg=PALETTE["muted"], justify=tk.LEFT, wraplength=470, padx=8, pady=8).pack(anchor=tk.W)
        self._inert(left, "Generate templates").pack(anchor=tk.W, padx=8, pady=2)
        self._inert(left, "Approve template set").pack(anchor=tk.W, padx=8, pady=2)
        self._inert(left, "Reject template set").pack(anchor=tk.W, padx=8, pady=2)
        right = self._panel(parent, "Template Candidates — concrete expressions")
        right.pack(side=tk.RIGHT, fill=tk.BOTH, expand=True, padx=(3, 6), pady=6)
        listbox = tk.Listbox(right, selectmode=tk.EXTENDED, bg=PALETTE["surface_alt"], fg=PALETTE["text"], height=5, exportselection=False, takefocus=True)
        listbox.pack(fill=tk.X, padx=8, pady=6)
        for candidate in data["candidates"]:
            listbox.insert(tk.END, f"{candidate['candidate_id']} · {candidate['candidate_hash']}")
        detail = tk.Frame(right, bg=PALETTE["surface"])
        detail.pack(fill=tk.BOTH, expand=True, padx=8, pady=4)
        expression_frame = tk.Frame(detail, bg=PALETTE["surface"])
        expression_frame.pack(fill=tk.X)
        expression_scroll = tk.Scrollbar(expression_frame, orient=tk.HORIZONTAL)
        expression = tk.Text(expression_frame, height=3, wrap=tk.NONE, xscrollcommand=expression_scroll.set, bg=PALETTE["surface_alt"], fg=PALETTE["text"], insertbackground=PALETTE["text"], state=tk.DISABLED, takefocus=True)
        expression.pack(fill=tk.X, expand=True)
        expression_scroll.configure(command=expression.xview)
        expression_scroll.pack(fill=tk.X)
        comparison = label(detail, "Select candidates to compare.", fg=PALETTE["muted"], wraplength=460, justify=tk.LEFT)
        comparison.pack(anchor=tk.W, pady=6)

        def show_selection() -> None:
            indexes = tuple(int(index) for index in listbox.curselection())
            self.selected_candidate_indexes = indexes
            selected = [data["candidates"][index] for index in indexes]
            expression.configure(state=tk.NORMAL)
            expression.delete("1.0", tk.END)
            expression.insert(tk.END, "\n---\n".join(candidate["expression"] for candidate in selected))
            expression.configure(state=tk.DISABLED)
            summary = compare_candidates(data["candidates"], indexes)
            comparison.configure(text=f"{summary['status']}\n{summary.get('rows', [])}")

        tk.Button(right, text="COMPARE SELECTED CANDIDATES", command=show_selection, bg=PALETTE["surface_alt"], fg=PALETTE["cyan"], relief=tk.FLAT, takefocus=True).pack(anchor=tk.W, padx=8, pady=3)
        self._inert(right, "Validate candidates").pack(anchor=tk.W, padx=8, pady=2)
        self._inert(right, "Open lineage").pack(anchor=tk.W, padx=8, pady=2)
        self._inert(right, "Mark for human review").pack(anchor=tk.W, padx=8, pady=2)

    def knowledge_rules(self) -> None:
        content = self._page("Knowledge / WorldQuant Rules")
        label(content, "AVAILABLE LOCALLY — INGESTION REQUIRED", fg=PALETTE["amber"], font=("TkDefaultFont", 10, "bold")).pack(anchor=tk.W, pady=(0, 6))
        sources = self._panel(content, "Read-only knowledge sources")
        sources.pack(fill=tk.BOTH, expand=True, pady=4)
        host = tk.Frame(sources, bg=PALETTE["surface"])
        host.pack(fill=tk.BOTH, expand=True, padx=6, pady=4)
        source_tree = self._tree(host, (("source_path", "Source path", 40), ("source_type", "Source type", 25), ("version", "Version", 12), ("trust_class", "Trust", 18), ("availability", "State", 28)))
        bundle = self.provider.knowledge_bundle()
        for index, row in enumerate(bundle["sources"]):
            source_tree.insert("", tk.END, iid=str(index), values=(row["source_path"], row["source_type"], row["version"], row["trust_class"], row["availability"]))
        open_panel = self._panel(content, "Unresolved open items — never guessed")
        open_panel.pack(fill=tk.X, pady=4)
        for item in bundle["open_items"]:
            label(open_panel, f"{item['id']} · {item['question']} · {item['status']}\nReason: {item['reason']}", fg=PALETTE["muted"], justify=tk.LEFT, wraplength=860, padx=8, pady=3).pack(anchor=tk.W)

    def dataset_intelligence(self) -> None:
        content = self._page("Dataset Intelligence")
        funnel = self.provider.dataset_funnel()
        label(content, "Funnel counts are read-model fixtures; semantic stages are inert until backend ingestion exists.", fg=PALETTE["muted"], wraplength=900).pack(anchor=tk.W, pady=(0, 6))
        if not funnel.catalogue_available:
            UnknownStateBanner(content, what="CATALOGUE NOT AVAILABLE — path not configured", why="Expected ~/Downloads/datasets/_index.csv is missing or unreadable", blocked="No fallback catalogue is shown").pack(fill=tk.X, pady=6)
        else:
            panel = self._panel(content, f"Catalogue roll-up · {funnel.catalogue_path}"); panel.pack(fill=tk.X, pady=4)
            label(panel, funnel.message, fg=PALETTE["cyan"], padx=8, pady=4).pack(anchor=tk.W)
            for stage in funnel.stages:
                label(panel, f"{stage['name']}: {stage['input']:,} -> {stage['output']:,} | {stage['kind']} | {stage['reason']}", fg=PALETTE["muted"], wraplength=900, padx=8, pady=2).pack(anchor=tk.W)
            survivors = self._panel(content, "Lazy-loaded survivors and field constraints"); survivors.pack(fill=tk.BOTH, expand=True, pady=4)
            for row in funnel.survivors:
                status = "LOW COVERAGE" if str(row.get("rejection_reason", "")).upper() == "LOW COVERAGE" else ("NOT_AVAILABLE_AT_TIER" if not row.get("tier_available", True) else "AVAILABLE")
                line = tk.Frame(survivors, bg=PALETTE["surface"]); line.pack(fill=tk.X, padx=8, pady=3)
                StatusBadge(line, status).pack(side=tk.LEFT)
                label(line, f"{row.get('field_name')} | type={row.get('field_type')} | coverage={row.get('coverage')} | {row.get('reduction_note') or 'No reduction required'}", fg=PALETTE["muted"], wraplength=820, justify=tk.LEFT).pack(side=tk.LEFT, padx=6)
        usage = self._panel(content, "Dataset Usage Management · fixture policy"); usage.pack(fill=tk.X, pady=4)
        label(usage, "Disable at 30% usage; re-enable only below 15% (hysteresis).", fg=PALETTE["amber"], padx=8, pady=4).pack(anchor=tk.W)
        for row in funnel.usage_management:
            label(usage, f"{row['region']} / {row['category']}: {row['usage_share']:.0%} | {row['state']} | disable {row['disable_threshold']:.0%} | re-enable {row['reenable_threshold']:.0%}", fg=PALETTE["muted"], padx=8, pady=2).pack(anchor=tk.W)

    def template_lab(self) -> None:
        content = self._page("Template Lab")
        label(content, "Template Family = design space · Template Candidate = one concrete expression", fg=PALETTE["muted"]).pack(anchor=tk.W, pady=(0, 6))
        self.template_surface(content)
