"""Fixture-only Part 5 evidence, council, judge, and governance surfaces.

This module deliberately contains presentation helpers only.  It never calls a
model, computes a statistical test, writes a trial record, or dispatches a
control-plane command.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Any, Iterable, Mapping

from .components import EvidenceBadge, GateResult, MetricCell, ModelSeat, PALETTE, StatusBadge, UnknownStateBanner, apply_density, label
from .contracts import CouncilDTO, EvidencePacketDTO, GlobalState


PART5_INERT_COMMANDS = {
    "Retry model review": "RETRY_MODEL_REVIEW",
    "Run deep review": "RUN_DEEP_REVIEW",
    "Mark human review": "MARK_HUMAN_REVIEW",
    "Authorize sweep": "AUTHORIZE_SWEEP",
}

RESULT_COLUMNS = (
    ("candidate_id", "Candidate", 150), ("hypothesis_id", "Hypothesis", 110),
    ("status", "Status", 95),
    ("region", "Region", 65), ("universe", "Universe", 90),
    ("delay", "Delay", 55),
    ("sharpe", "Sharpe", 75), ("fitness", "Fitness", 75),
    ("turnover", "Turnover", 80), ("dsr", "DSR", 65),
    ("pbo", "PBO", 65), ("correlation", "Correlation", 85),
    ("gate", "Gate", 115), ("evidence_state", "Evidence", 145),
    ("submission_state", "Submission", 120),
)

JUDGE_VERDICTS = ("KEEP", "REJECT", "UNRESOLVED")

#: The evidence-sufficiency words that let :func:`hypothesis_judge_summary` order `CONTINUE`.
#:
#: An allow-list rather than a deny-list, and empty of anything a read model emits today on
#: purpose. No module in `core/` or `gui/` writes the word `SUFFICIENT` — the vocabulary is
#: `INSUFFICIENT` (fixtures), `UNVERIFIED` (this module's own default for a missing key) and
#: `UNKNOWN` (`provider_adapter.governance`, which measures nothing). Listing the two negatives
#: and continuing on everything else made `UNKNOWN` — the honest word for "nobody measured this"
#: — the one value that ordered a research line to keep spending. `docs/REVIEW_PASSES.md` S-2 is
#: the measurement: the fixture screen paused and the live screen continued, from the same helper.
CONTINUE_ON_EVIDENCE = frozenset({"SUFFICIENT"})


def metric_rows_with_evidence(rows: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Expand consequential result metrics with their immutable evidence link."""
    metric_names = ("sharpe", "fitness", "turnover", "dsr", "pbo", "correlation")
    expanded: list[dict[str, Any]] = []
    for row in rows:
        evidence = {
            "packet_id": row.get("evidence_packet", "UNKNOWN"),
            "packet_hash": row.get("packet_hash", "UNKNOWN"),
            "source": row.get("metric_source", "UNKNOWN"),
            "timestamp": row.get("metric_timestamp", "UNKNOWN"),
        }
        for name in metric_names:
            expanded.append({"candidate_id": row.get("candidate_id", "UNKNOWN"), "metric": name,
                             "value": row.get(name, "UNAVAILABLE"), "availability": row.get("metric_availability", "UNKNOWN"),
                             "evidence": evidence})
    return expanded


def council_counts(seats: Iterable[Mapping[str, Any]]) -> dict[str, int]:
    counts = {"completed": 0, "running": 0, "failed": 0, "unavailable": 0, "disagreement": 0, "human_review": 0}
    for seat in seats:
        status = str(seat.get("status", "UNKNOWN")).upper()
        if status == "COMPLETE":
            counts["completed"] += 1
        elif status in {"QUEUED", "RUNNING"}:
            counts["running"] += 1
        elif status == "FAILED":
            counts["failed"] += 1
        elif status in {"UNAVAILABLE", "REQUIRES_HUMAN_REVIEW"}:
            counts["unavailable"] += 1
        if status == "DISAGREEMENT" or "DISAGREEMENT" in str(seat.get("verdict", "")).upper():
            counts["disagreement"] += 1
        if status == "REQUIRES_HUMAN_REVIEW" or "HUMAN_REVIEW" in str(seat.get("verdict", "")).upper():
            counts["human_review"] += 1
    return counts


def deterministic_precedence(row: Mapping[str, Any], model_opinion: str | None = None) -> dict[str, Any]:
    """Return the binding display outcome without allowing an opinion to approve it."""
    status = str(row.get("status", "UNKNOWN")).upper()
    gate = str(row.get("gate", "UNKNOWN")).upper()
    evidence = str(row.get("evidence_state", "UNKNOWN")).upper()
    hard_failure = status in {"ERROR", "FAILED", "TIMEOUT"} or gate in {"FAIL", "BLOCKED", "REJECT"} or "INCOMPLETE" in evidence
    if hard_failure:
        return {"outcome": "BLOCKED", "binding": True, "reason": "Deterministic evidence blocks approval", "model_opinion": model_opinion or "ADVISORY"}
    return {"outcome": "UNRESOLVED" if evidence in {"UNKNOWN", "UNVERIFIED"} else "ADVISORY", "binding": False,
            "reason": "Model opinion cannot establish approval", "model_opinion": model_opinion or "ADVISORY"}


def governance_labels(governance: Mapping[str, Any]) -> list[tuple[str, Any]]:
    """Flatten the governance read model into explicit, non-combined labels."""
    attempts = governance.get("attempts", {})
    confirmation = governance.get("confirmation", {})
    selection = governance.get("selection_adjustment", {})
    return [
        ("Program budget", governance.get("program", {}).get("state", "UNVERIFIED")),
        ("Hypothesis budget", governance.get("hypothesis", {}).get("state", "UNVERIFIED")),
        ("Family budget", governance.get("family", {}).get("state", "UNVERIFIED")),
        ("Attempts counted", attempts.get("total", "UNVERIFIED")),
        ("Submitted simulations", attempts.get("submitted", "UNVERIFIED")),
        ("Rejected attempts", attempts.get("rejected", "UNVERIFIED")),
        ("Failed attempts", attempts.get("failed", "UNVERIFIED")),
        ("Pre-screen rejected", attempts.get("pre_screen_rejected", "UNVERIFIED")),
        ("Confirmation", confirmation.get("state", "UNVERIFIED")),
        ("Frozen test period", confirmation.get("test_period", "UNVERIFIED")),
        ("DSR comparables", governance.get("dsr", {}).get("state", "UNVERIFIED")),
        ("PBO/CSCV readiness", governance.get("pbo", {}).get("state", "UNVERIFIED")),
        ("Family selection adjustment", selection.get("state", "UNVERIFIED")),
        ("Evidence sufficiency", governance.get("evidence_sufficiency", "UNVERIFIED")),
    ]


def contextual_evidence_views(packet: EvidencePacketDTO, council: CouncilDTO) -> dict[str, dict[str, Any]]:
    """Build the documented contextual views strictly from fixture read models."""
    seats = {str(seat.get("role")): seat for seat in council.seats}
    diagnostics = {str(item.get("name")): item.get("status", "UNKNOWN") for item in packet.statistical_diagnostics}
    return {
        "Defender": {
            "label": "non-calibrated diagnostic", "dsr": diagnostics.get("DSR", "UNAVAILABLE"),
            "pbo_cscv": diagnostics.get("PBO/CSCV", "UNAVAILABLE"), "cross_region_transfer": "MISSING EVIDENCE",
            "correlation_to_fleet": "DERIVED METRIC IN PACKET", "regime_breakdown": "MISSING EVIDENCE",
            "complexity_penalty": "MISSING EVIDENCE", "subcheck_status": seats.get("Defender", {}).get("verdict", "UNAVAILABLE"),
            "missing_evidence": packet.missing_evidence, "hardened_variant": "ADVISORY ONLY — backend review required",
        },
        "Skeptic": {
            "perturbation_tests": "Fixture perturbation review", "outlier_removal": "UNVERIFIED",
            "latest_observation_removal": "SENSITIVE TO PERTURBATION", "sensitivity": seats.get("Skeptic", {}).get("verdict", "UNAVAILABLE"),
            "lookahead_suspicion": "UNVERIFIED", "insufficient_evidence": bool(packet.missing_evidence),
            "robustness_limitations": seats.get("Skeptic", {}).get("uncertainty", "UNKNOWN"),
        },
        "Prosecutor": {
            "state": "BACKEND REQUIRED", "rejection_case": seats.get("Prosecutor", {}).get("verdict", "UNAVAILABLE"),
            "severity": "UNRESOLVED", "evidence_ids": seats.get("Prosecutor", {}).get("evidence_references", []),
            "specific_failure": "No backend prosecutor seat", "next_action": "MARK HUMAN REVIEW",
            "binding": "ADVISORY — deterministic evidence remains binding",
        },
        "Explainer": {
            "observed_facts": packet.observed_facts, "tentative_interpretations": packet.model_interpretations,
            "mechanisms": ["Fixture mechanism only"], "limitations": packet.missing_evidence + packet.unverified_items,
            "paper_citations": [], "packet_hash": packet.packet_hash,
            "state": seats.get("Explainer", {}).get("verdict", "INCOMPLETE EVIDENCE"),
        },
    }


def hypothesis_judge_summary(governance: Mapping[str, Any]) -> dict[str, Any]:
    """The research-line order, which pauses for a human on anything short of measured sufficiency.

    `order` is computed from :data:`CONTINUE_ON_EVIDENCE` rather than from a set of negatives. The
    negatives were `INSUFFICIENT` and `UNVERIFIED`, and the live provider's word is neither: it is
    `UNKNOWN`, so an unmeasured research line was ordered to `CONTINUE` on the live path while the
    fixture path paused. :func:`deterministic_precedence` in this same module already treats
    `UNKNOWN` and `UNVERIFIED` as one thing; this is that reading applied here.

    `evidence_references` comes from `governance` and is empty when nothing supplied one. It used
    to be the literal `["packet-child-01"]` — a fixture packet identifier printed by
    `_render_hypothesis_judge` on a live screen next to the order, which is §11.2's fixture
    identifier presented as a real one.
    """
    attempts = governance.get("attempts", {})
    family = governance.get("selection_adjustment", {})
    evidence = str(governance.get("evidence_sufficiency", "UNVERIFIED"))
    order = "CONTINUE" if evidence.upper() in CONTINUE_ON_EVIDENCE else "PAUSE_FOR_HUMAN"
    return {
        "order": order, "attempts": attempts.get("total", "UNVERIFIED"),
        "failed_attempts": attempts.get("failed", "UNVERIFIED"), "family_size": family.get("family_size", "UNVERIFIED"),
        "budget_state": governance.get("family", {}).get("state", "UNVERIFIED"),
        "gates": "G2/G3/G4 INSUFFICIENT", "current_frontier": "PART 6 — NOT IMPLEMENTED",
        "evidence_sufficiency": evidence, "reason": "Incomplete council and statistical evidence require human review",
        "evidence_references": [str(item) for item in governance.get("evidence_references", ())],
        "consequences": "No new sweep or promotion; submitted work may remain monitored; evidence is preserved.",
    }


def trial_judge_seat(council: CouncilDTO) -> Mapping[str, Any]:
    """The Trial Judge seat, or an empty mapping when the council has no such seat.

    A default rather than `next()`'s `StopIteration`. Every other seat lookup in this module goes
    through `seats.get(role, {})` — :func:`contextual_evidence_views` does it four times — and this
    one did not, so a live council raised before the Model Council screen rendered anything.
    `RealReadModelProvider.council` supplies `[row_for(found)]` when no `cn_seat_outcome` row was
    folded, and that row is a projection-state record with no `role` key at all, so the miss is the
    normal state of an empty store rather than a corner case. `docs/REVIEW_PASSES.md` S-4.

    An absent seat reads as `UNRESOLVED` through the caller's own `seat.get("verdict", ...)`, which
    is the same word :data:`JUDGE_VERDICTS` already reserves for "no judgement", so nothing has to
    invent a verdict to render the panel.
    """
    for seat in council.seats:
        if str(seat.get("role", "")) == "Trial Judge":
            return seat
    return {}


class Part5Screens:
    def __init__(self, shell: Any) -> None:
        self.shell = shell
        self.provider = shell.provider
        self.selected_packet = "packet-child-01"

    def can_render(self, route: str) -> bool:
        return route in {"results", "model_council", "statistical_governance"}

    def render(self, route: str) -> None:
        if route == "results":
            self.results()
        elif route == "model_council":
            self.model_council()
        else:
            self.statistical_governance()

    def _page(self, title: str) -> tk.Frame:
        main = self.shell.main
        label(main, self.shell.marker, bg=PALETTE["background"], fg=PALETTE["amber"], font=("TkDefaultFont", 9, "bold")).pack(anchor=tk.W, padx=16, pady=(12, 4))
        label(main, title, bg=PALETTE["background"], font=("TkDefaultFont", 15, "bold")).pack(anchor=tk.W, padx=16)
        if self.provider.state is not GlobalState.LIVE:
            UnknownStateBanner(main, what=self.provider.state.value, why="Fixture read model is not live", blocked="No consequential action can safely happen").pack(fill=tk.X, padx=16, pady=8)
        content = tk.Frame(main, bg=PALETTE["background"])
        content.pack(fill=tk.BOTH, expand=True, padx=16, pady=8)
        return content

    def _panel(self, parent: tk.Misc, title: str) -> tk.Frame:
        panel = tk.Frame(parent, bg=PALETTE["surface"], highlightthickness=1, highlightbackground=PALETTE["border"])
        label(panel, title, font=("TkDefaultFont", 10, "bold"), padx=8, pady=6).pack(anchor=tk.W)
        return panel

    def _inert(self, parent: tk.Misc, text: str) -> tk.Button:
        command = PART5_INERT_COMMANDS.get(text, text.upper().replace(" ", "_"))
        return tk.Button(parent, text=f"{text} — BACKEND REQUIRED", state=tk.DISABLED, disabledforeground=PALETTE["muted"], bg=PALETTE["surface_alt"], relief=tk.FLAT, takefocus=True, name=f"inert_{command.lower()}")

    def _open_evidence(self, packet_id: str) -> None:
        packet = self.provider.evidence_packet(packet_id)
        self.selected_packet = packet_id
        self.shell.evidence_drawer.show_packet(packet.to_dict())

    def results(self) -> None:
        content = self._page("Results and Evidence")
        rows = self.provider.result_rows()
        header = self._panel(content, "Immutable result read model")
        header.pack(fill=tk.X, pady=(0, 5))
        label(header, "Every metric links to an immutable packet. Deterministic failures remain binding; fixture values are not platform truth.", fg=PALETTE["muted"], wraplength=950, padx=8, pady=4).pack(anchor=tk.W)
        table_panel = self._panel(content, "Results table")
        table_panel.pack(fill=tk.BOTH, expand=True, pady=4)
        tree = ttk.Treeview(table_panel, columns=[key for key, _, _ in RESULT_COLUMNS], show="headings", style="AlphaForge.Treeview", takefocus=True)
        apply_density(tree, "scan")
        for key, heading, width in RESULT_COLUMNS:
            tree.heading(key, text=heading)
            tree.column(key, width=width, minwidth=65, anchor=tk.W)
        tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=6, pady=6)
        scroll = ttk.Scrollbar(table_panel, orient=tk.VERTICAL, command=tree.yview); scroll.pack(side=tk.RIGHT, fill=tk.Y, pady=6); tree.configure(yscrollcommand=scroll.set)
        for row in rows:
            tree.insert("", tk.END, iid=row["candidate_id"], values=tuple(row.get(key, "UNAVAILABLE") for key, _, _ in RESULT_COLUMNS))
        if not rows:
            # The empty table above is the answer; what follows it is not. `_render_result_detail`
            # and `_selected_packet` both index `rows[0]`, so this screen raised `IndexError` on a
            # store with no candidate — the first state the target UX passes through
            # (`docs/REVIEW_PASSES.md` S-6). The two controls go with the detail panel on purpose:
            # "Open Evidence" has no packet to open, and offering it would be a button whose only
            # possible outcome is the same crash one click later.
            UnknownStateBanner(
                content, what="NO RESULT ROWS", why="No candidate has produced an evidence packet",
                blocked="Evidence links, metric cells and binding precedence",
            ).pack(fill=tk.X, pady=6)
            return
        controls = tk.Frame(content, bg=PALETTE["background"]); controls.pack(fill=tk.X, pady=4)
        tk.Button(controls, text="Open Evidence", command=lambda: self._open_evidence(self._selected_packet(tree, rows)), bg=PALETTE["surface_alt"], fg=PALETTE["cyan"], relief=tk.FLAT, takefocus=True).pack(side=tk.LEFT)
        self._inert(controls, "Retry model review").pack(side=tk.LEFT, padx=4)
        self._render_result_detail(content, rows[0])

    @staticmethod
    def _selected_packet(tree: ttk.Treeview, rows: list[dict[str, Any]]) -> str:
        selected = tree.selection()
        candidate = selected[0] if selected else rows[0]["candidate_id"]
        return next((row["evidence_packet"] for row in rows if row["candidate_id"] == candidate), rows[0]["evidence_packet"])

    def _render_result_detail(self, parent: tk.Misc, row: Mapping[str, Any]) -> None:
        panel = self._panel(parent, f"Evidence links · {row.get('candidate_id', 'UNKNOWN')}"); panel.pack(fill=tk.X, pady=4)
        badge = EvidenceBadge(panel, str(row.get("packet_hash", "UNKNOWN")), 1, 0 if row.get("status") == "COMPLETE" else 1, command=lambda: self._open_evidence(str(row.get("evidence_packet", "packet-child-01"))))
        badge.pack(anchor=tk.W, padx=8, pady=4)
        metrics = tk.Frame(panel, bg=PALETTE["surface"]); metrics.pack(fill=tk.X, padx=8, pady=3)
        for name in ("sharpe", "fitness", "turnover", "dsr", "pbo", "correlation"):
            MetricCell(metrics, row.get(name, "UNAVAILABLE"), evidence_id=str(row.get("evidence_packet", "UNKNOWN")), availability="Observed" if row.get(name) != "UNAVAILABLE" else "Unavailable", source=str(row.get("metric_source", "fixture"))).pack(side=tk.LEFT, padx=4)
        precedence = deterministic_precedence(row, "DEFENDER POSITIVE (ADVISORY)")
        label(panel, f"Binding precedence: {precedence['outcome']} | {precedence['reason']} | model opinion: {precedence['model_opinion']}", fg=PALETTE["amber"], padx=8, pady=4).pack(anchor=tk.W)
        packet = self.provider.evidence_packet(str(row.get("evidence_packet", "packet-child-01")))
        records = self._panel(parent, "Evidence packet record sets · 19-contract availability")
        records.pack(fill=tk.X, pady=4)
        label(records, f"Packet hash: {packet.packet_hash} | Correlation basis: {packet.correlation_basis}", fg=PALETTE["muted"], padx=8, pady=4).pack(anchor=tk.W)
        for record in packet.record_sets:
            label(records, f"{record.get('name')}: {record.get('availability')} | {record.get('source')}", fg=PALETTE["muted"], padx=8, pady=1).pack(anchor=tk.W)
        label(records, "RankSharpe: BACKEND REQUIRED | SuperUniverse: BACKEND REQUIRED | correlation must use daily PnL, never cumulative PnL.", fg=PALETTE["amber"], wraplength=920, padx=8, pady=4).pack(anchor=tk.W)

    def model_council(self) -> None:
        content = self._page("Model Council")
        council = self.provider.council()
        packet = self.provider.evidence_packet()
        counts = council_counts(council.seats)
        summary = self._panel(content, "Council header"); summary.pack(fill=tk.X, pady=(0, 5))
        label(summary, f"{counts['completed']} complete | {counts['running']} running | {counts['failed']} failed | {counts['unavailable']} unavailable | Packet: {council.packet_hash}", fg=PALETTE["muted"], padx=8, pady=4).pack(anchor=tk.W)
        label(summary, f"Quorum: {council.quorum_state} | Disagreements: {len(council.disagreements)} | Human review: {'REQUIRED' if council.human_review_required else 'NOT REQUIRED'}", fg=PALETTE["amber"], padx=8, pady=4).pack(anchor=tk.W)
        for seat in council.seats:
            panel = self._panel(content, str(seat.get("role", "Unknown seat"))); panel.pack(fill=tk.X, pady=2)
            ModelSeat(panel, seat).pack(fill=tk.X, padx=6, pady=4)
            label(panel, f"Model: {seat.get('model', 'UNAVAILABLE')} | Credential: {seat.get('credential_fingerprint', 'NOT EXPOSED')} | Packet: {seat.get('packet_hash', 'UNKNOWN')}\nStarted: {seat.get('started_at', 'UNKNOWN')} | Completed: {seat.get('completed_at') or 'NOT COMPLETE'} | Latency: {seat.get('latency_ms', 'UNAVAILABLE')} ms | Attempt: {seat.get('attempt_count', 'UNKNOWN')} | Fallback: {seat.get('fallback_path', 'UNKNOWN')}\nVerdict: {seat.get('verdict', 'UNKNOWN')} | Uncertainty: {seat.get('uncertainty', 'UNKNOWN')} | Error: {seat.get('error') or 'NONE'}", fg=PALETTE["muted"], wraplength=930, justify=tk.LEFT, padx=8, pady=2).pack(anchor=tk.W)
            if seat.get("evidence_references"):
                tk.Button(panel, text="Open Evidence", command=lambda packet=seat["evidence_references"][0]: self._open_evidence(packet), bg=PALETTE["surface_alt"], fg=PALETTE["cyan"], relief=tk.FLAT, takefocus=True).pack(anchor=tk.W, padx=8, pady=3)
        self._render_contextual_views(content, contextual_evidence_views(packet, council))
        self._render_trial_judge(content, council, packet)
        self._render_hypothesis_judge(content, hypothesis_judge_summary(self.provider.governance()))
        actions = tk.Frame(content, bg=PALETTE["background"]); actions.pack(fill=tk.X, pady=5)
        self._inert(actions, "Run deep review").pack(side=tk.LEFT); self._inert(actions, "Mark human review").pack(side=tk.LEFT, padx=4)

    def _render_contextual_views(self, parent: tk.Misc, views: Mapping[str, Mapping[str, Any]]) -> None:
        panel = self._panel(parent, "Contextual evidence views"); panel.pack(fill=tk.X, pady=4)
        for role in ("Defender", "Skeptic", "Prosecutor", "Explainer"):
            section = tk.Frame(panel, bg=PALETTE["surface"]); section.pack(fill=tk.X, padx=8, pady=3)
            label(section, role, font=("TkDefaultFont", 9, "bold")).pack(anchor=tk.W)
            label(section, " | ".join(f"{key.replace('_', ' ')}: {value}" for key, value in views[role].items()), fg=PALETTE["muted"], wraplength=900, justify=tk.LEFT).pack(anchor=tk.W)

    def _render_trial_judge(self, parent: tk.Misc, council: CouncilDTO, packet: EvidencePacketDTO) -> None:
        seat = trial_judge_seat(council)
        verdict = str(seat.get("verdict", "UNRESOLVED"))
        panel = self._panel(parent, "Trial Judge · one candidate"); panel.pack(fill=tk.X, pady=4)
        StatusBadge(panel, verdict).pack(anchor=tk.W, padx=8, pady=3)
        GateResult(panel, {"name": "Deterministic evidence hierarchy", "result": "BLOCKED" if packet.missing_evidence else "UNRESOLVED", "metric": "Evidence sufficiency", "threshold": "Complete deterministic packet"}).pack(fill=tk.X, padx=8, pady=2)
        label(panel, f"Allowed verdicts: {', '.join(JUDGE_VERDICTS)} | Current: {verdict} | Severity: WARNING | Human review: REQUIRED\nDefender: diagnostic only | Skeptic: counterevidence present | Prosecutor: backend required | Disagreements: {council.disagreements} | Missing: {packet.missing_evidence}\nThe judge cannot mutate the Trial Record or override deterministic hard failures.", fg=PALETTE["muted"], wraplength=930, justify=tk.LEFT, padx=8, pady=3).pack(anchor=tk.W)

    def _render_hypothesis_judge(self, parent: tk.Misc, summary: Mapping[str, Any]) -> None:
        panel = self._panel(parent, "Hypothesis Judge · research line"); panel.pack(fill=tk.X, pady=4)
        StatusBadge(panel, str(summary.get("order", "PAUSE_FOR_HUMAN"))).pack(anchor=tk.W, padx=8, pady=3)
        label(panel, " | ".join(f"{key.replace('_', ' ')}: {value}" for key, value in summary.items()), fg=PALETTE["muted"], wraplength=930, justify=tk.LEFT, padx=8, pady=3).pack(anchor=tk.W)
        label(panel, "KILL semantics are display-only in Part 5: stop new generation, cancel queued unsubmitted work, allow submitted monitoring, preserve evidence, and require a new hypothesis version for revival.", fg=PALETTE["amber"], wraplength=930, justify=tk.LEFT, padx=8, pady=3).pack(anchor=tk.W)

    def statistical_governance(self) -> None:
        content = self._page("Statistical Governance")
        governance = self.provider.governance()
        panel = self._panel(content, "Governance accounting · fixture read model"); panel.pack(fill=tk.X, pady=(0, 5))
        for title, value in governance_labels(governance):
            label(panel, f"{title}: {value}", fg=PALETTE["muted"], padx=8, pady=2).pack(anchor=tk.W)
        attempts = self._panel(content, "Failed and rejected attempts remain counted"); attempts.pack(fill=tk.X, pady=4)
        for key in ("failed_attempts", "rejected_attempts"):
            for item in governance.get(key, []):
                label(attempts, f"{key.replace('_', ' ').title()} · {item.get('id', 'UNKNOWN')} · {item.get('reason', 'UNKNOWN')} · counted={item.get('counted', 'UNKNOWN')}", fg=PALETTE["muted"], padx=8, pady=2).pack(anchor=tk.W)
        pnl = self._panel(content, "PnL evidence window"); pnl.pack(fill=tk.X, pady=4)
        packet = self.provider.evidence_packet()
        window = packet.data_window
        label(pnl, f"Window: {window.get('start', 'UNKNOWN')} → {window.get('end', 'UNKNOWN')} | observations: {window.get('observations', 'UNKNOWN')} | smoothing: {window.get('smoothing', 'UNKNOWN')} | source packet: {packet.packet_hash}", fg=PALETTE["muted"], padx=8, pady=4).pack(anchor=tk.W)
        label(pnl, f"Daily PnL points: {packet.daily_pnl} | No chart interpolation or UI statistical calculation is performed.", fg=PALETTE["muted"], wraplength=920, padx=8, pady=4).pack(anchor=tk.W)
        actions = tk.Frame(content, bg=PALETTE["background"]); actions.pack(fill=tk.X, pady=5)
        self._inert(actions, "Authorize sweep").pack(side=tk.LEFT)

    def render_workspace_surface(self, parent: tk.Misc, tab: str, dto: Any) -> None:
        if tab == "Results":
            self._workspace_results(parent)
        elif tab == "Council":
            self._workspace_council(parent)

    def _workspace_results(self, parent: tk.Misc) -> None:
        rows = self.provider.result_rows()
        panel = self._panel(parent, "Results · hypothesis workspace"); panel.pack(fill=tk.BOTH, expand=True, padx=6, pady=6)
        label(panel, "Fixture results are attached to child evidence packets; incomplete children are not passed.", fg=PALETTE["muted"], padx=8, pady=4).pack(anchor=tk.W)
        for row in rows:
            state = deterministic_precedence(row)
            line = tk.Frame(panel, bg=PALETTE["surface"]); line.pack(fill=tk.X, padx=8, pady=3)
            StatusBadge(line, str(row.get("status", "UNKNOWN"))).pack(side=tk.LEFT)
            label(line, f"{row.get('candidate_id')} | gate {row.get('gate')} | {state['outcome']} | packet {row.get('packet_hash')}", fg=PALETTE["muted"]).pack(side=tk.LEFT, padx=6)
            tk.Button(line, text="Open Evidence", command=lambda packet=row.get("evidence_packet", "packet-child-01"): self._open_evidence(packet), bg=PALETTE["surface_alt"], fg=PALETTE["cyan"], relief=tk.FLAT).pack(side=tk.RIGHT)

    def _workspace_council(self, parent: tk.Misc) -> None:
        council = self.provider.council()
        panel = self._panel(parent, "Council · hypothesis workspace"); panel.pack(fill=tk.BOTH, expand=True, padx=6, pady=6)
        counts = council_counts(council.seats)
        label(panel, f"Complete {counts['completed']} | Running {counts['running']} | Failed {counts['failed']} | Unavailable {counts['unavailable']} | {council.quorum_state}", fg=PALETTE["muted"], padx=8, pady=4).pack(anchor=tk.W)
        for seat in council.seats:
            ModelSeat(panel, seat).pack(fill=tk.X, padx=8, pady=2)
        self._inert(panel, "Mark human review").pack(anchor=tk.W, padx=8, pady=5)
