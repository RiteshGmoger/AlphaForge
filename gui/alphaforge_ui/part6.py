"""Fixture-only Part 6 decision, approval, chat, health, and security UI.

Consequential controls in this module preview a typed command and its audit
consequence.  They never dispatch to a backend, submit to WorldQuant, mutate a
database, execute code, or change policy.
"""

from __future__ import annotations

from dataclasses import asdict
from hashlib import sha256
import tkinter as tk
from tkinter import ttk
from typing import Any, Iterable, Mapping

from .components import (
    ApprovalConfirmationModal, ConfirmationModal, EvidenceBadge, GateResult,
    PALETTE, StateTimeline, StatusBadge, UnknownStateBanner, apply_density, label,
)
from .contracts import CommandEnvelope, GlobalState, SubmissionBoardDTO
from .portfolio import (
    NO_GATES, NO_GATES_BLOCKED, NO_GATES_WHY, gate_is_failing, gate_text, submission_day_text,
)


SUBMISSION_CHECK_ORDER = (
    "Weight test", "Correlation test", "Fitness test", "D0-suited-for-D1",
    "Sub-universe test", "Region-specific tests", "Alpha-type-specific tests",
    "Pyramid impact",
)

APPROVAL_FIELDS = (
    "user_identity", "candidate_id", "expression_hash", "configuration_hash",
    "rule_version", "evidence_packet_hash", "timestamp",
)

PART6_INERT_COMMANDS = {
    "Kill hypothesis": "KILL_HYPOTHESIS",
    "Revive hypothesis": "REVIVE_HYPOTHESIS",
    "Promote candidate": "PROMOTE_CANDIDATE",
    "Approve final submission": "APPROVE_FINAL_SUBMISSION",
    "Do not approve": "REJECT_SUBMISSION_APPROVAL",
    "Pause from chat": "PAUSE_HYPOTHESIS",
    "Stop from chat": "STOP_HYPOTHESIS",
    "Retry review from chat": "RETRY_MODEL_REVIEW",
    "Approve template from chat": "APPROVE_TEMPLATE_SET",
}

DESTRUCTIVE_COMMANDS = frozenset({
    "KILL_HYPOTHESIS", "REVIVE_HYPOTHESIS", "PROMOTE_CANDIDATE",
    "APPROVE_FINAL_SUBMISSION", "REJECT_SUBMISSION_APPROVAL",
    "PAUSE_HYPOTHESIS", "STOP_HYPOTHESIS", "APPROVE_TEMPLATE_SET",
})

BRANCH_STATES = ("STRONG", "PROMISING", "UNEXPLORED", "WEAK", "DEAD", "UNKNOWN")
PROVIDER_STATES = ("HEALTHY", "DEGRADED", "COOLDOWN", "OUTAGE", "UNCONFIGURED", "UNKNOWN")
SYSTEM_STATES = ("HEALTHY", "DEGRADED", "BLOCKED", "UNKNOWN")

COMMAND_PRECONDITIONS = {
    "KILL_HYPOTHESIS": frozenset({"ALIVE", "PROMOTED"}),
    "REVIVE_HYPOTHESIS": frozenset({"KILLED"}),
    "PROMOTE_CANDIDATE": frozenset({"ANALYSIS", "PROMOTION_REVIEW"}),
    "APPROVE_FINAL_SUBMISSION": frozenset({"NOT REQUESTED", "NEEDS HUMAN REVIEW"}),
    "REJECT_SUBMISSION_APPROVAL": frozenset({"NOT REQUESTED", "NEEDS HUMAN REVIEW"}),
    "PAUSE_HYPOTHESIS": frozenset({"RUNNING", "ALIVE"}),
    "STOP_HYPOTHESIS": frozenset({"RUNNING", "ALIVE", "ANALYZING"}),
    "APPROVE_TEMPLATE_SET": frozenset({"TEMPLATE_REVIEW"}),
}

FORBIDDEN_SECRET_KEYS = frozenset({
    "api_key", "apikey", "password", "secret", "token", "credential",
    "credential_content", "credential_contents", "private_key",
})
FORBIDDEN_URL_PREFIXES = ("http://", "https://", "file://", "ftp://")


def submission_checks_are_ordered(board: SubmissionBoardDTO) -> bool:
    rows = sorted(board.checks_in_order, key=lambda row: int(row.get("order", 0)))
    ladder = tuple(row.get("name") for row in sorted(board.ladder_checks, key=lambda row: int(row.get("order", 0)))) if board.ladder_checks else ()
    return tuple(row.get("name") for row in rows) == SUBMISSION_CHECK_ORDER and (not ladder or len(ladder) == 9)


def approval_binding(board: SubmissionBoardDTO, *, user_identity: str, timestamp: str) -> dict[str, str]:
    values = {
        "user_identity": user_identity.strip(), "candidate_id": board.candidate_id,
        "expression_hash": board.expression_hash,
        "configuration_hash": board.configuration_hash,
        "rule_version": board.rule_version,
        "evidence_packet_hash": board.evidence_packet_hash,
        "timestamp": timestamp,
    }
    missing = [field for field in APPROVAL_FIELDS if not values.get(field)]
    if missing:
        raise ValueError(f"Approval binding missing fields: {', '.join(missing)}")
    return values


def approval_matches(binding: Mapping[str, Any], board: SubmissionBoardDTO) -> bool:
    expected = {
        "candidate_id": board.candidate_id, "expression_hash": board.expression_hash,
        "configuration_hash": board.configuration_hash, "rule_version": board.rule_version,
        "evidence_packet_hash": board.evidence_packet_hash,
    }
    return all(binding.get(key) == value for key, value in expected.items())


def build_inert_command(command: str, *, entity_id: str, before_state: str, after_state: str) -> tuple[CommandEnvelope, dict[str, Any]]:
    """Build the typed preview and audit row without accepting or dispatching it."""
    if command not in PART6_INERT_COMMANDS.values():
        raise ValueError(f"Unsupported Part 6 command: {command}")
    digest = sha256(f"{command}:{entity_id}:{before_state}:{after_state}".encode()).hexdigest()[:12]
    command_id = f"preview-{digest}"
    audit_event_id = f"audit-{digest}"
    envelope = CommandEnvelope(
        command_id=command_id, accepted=False, entity_id=entity_id,
        before_state=before_state, after_state=after_state,
        audit_event_id=audit_event_id,
        message="BACKEND REQUIRED — preview only; no state changed",
        error_code="BACKEND_REQUIRED",
    )
    audit = {
        "event_id": audit_event_id, "event_type": "AuditRecorded",
        "entity": entity_id, "actor": "fixture-ui-user", "timestamp": "SESSION PREVIEW",
        "command_id": command_id, "severity": "NOTICE",
        "payload_hash": sha256(repr(asdict(envelope)).encode()).hexdigest(),
        "command": command, "accepted": False,
    }
    return envelope, audit


def command_precondition(command: str, current_state: str) -> tuple[bool, str]:
    """Check documented command preconditions without changing state."""
    allowed = COMMAND_PRECONDITIONS.get(command)
    if allowed is None:
        return False, "Command is not part of the Part 6 typed preview matrix"
    if current_state not in allowed:
        return False, f"Current state {current_state!r} is not one of {sorted(allowed)}"
    return True, "Preconditions satisfied for preview"


def validate_grounded_chat_answer(answer: Mapping[str, Any], evidence_ids: Iterable[str]) -> dict[str, Any]:
    allowed = set(evidence_ids)
    citations = tuple(str(item) for item in answer.get("citations", []))
    if not str(answer.get("answer", "")).strip() or not citations:
        return {"status": "INVALID_GROUNDED_RESPONSE", "answer": "", "reason": "Answer has no citations"}
    invalid = [citation for citation in citations if citation not in allowed]
    if invalid:
        return {"status": "INVALID_GROUNDED_RESPONSE", "answer": "", "reason": f"Citation outside retrieved packet: {invalid}"}
    return {"status": "ANSWERED", "answer": answer["answer"], "citations": citations}


def chat_command_requires_confirmation(proposal: Mapping[str, Any]) -> bool:
    return bool(proposal.get("command")) and proposal.get("requires_confirmation") is True


def pyramid_credit_multiplier(multiplier: float | int | str, dataset_categories: Iterable[str]) -> float | str:
    categories = {str(item).strip() for item in dataset_categories if str(item).strip()}
    if len(categories) > 2:
        return 0.0
    return multiplier


def security_violations(value: Any, path: str = "root") -> list[str]:
    """Find secret-bearing keys and arbitrary URLs in fixture-facing data."""
    violations: list[str] = []
    if isinstance(value, Mapping):
        for key, child in value.items():
            normalized = str(key).lower().replace("-", "_")
            if normalized in FORBIDDEN_SECRET_KEYS:
                violations.append(f"{path}.{key}: forbidden secret field")
            violations.extend(security_violations(child, f"{path}.{key}"))
    elif isinstance(value, (list, tuple, set)):
        for index, child in enumerate(value):
            violations.extend(security_violations(child, f"{path}[{index}]"))
    elif isinstance(value, str) and value.lower().startswith(FORBIDDEN_URL_PREFIXES):
        violations.append(f"{path}: arbitrary URL")
    return violations


def component_state(component: Mapping[str, Any]) -> str:
    state = str(component.get("state", "UNKNOWN")).upper()
    return state if state in SYSTEM_STATES else "UNKNOWN"


class Part6Screens:
    ROUTES = {
        "experiment_graph", "research_frontier", "pyramid_strategy",
        "submission_board", "chat", "provider_health", "failure_intelligence",
        "system_health", "audit_log", "settings", "policies", "model_routing",
        "permissions", "dataset_catalogue", "operator_semantics", "alpha_portfolio", "compliance",
    }

    def __init__(self, shell: Any) -> None:
        self.shell = shell
        self.provider = shell.provider
        self.session_audit_events: list[dict[str, Any]] = []
        self.chat_drawer_open = False
        self.graph_state_filter = "ALL"

    def can_render(self, route: str) -> bool:
        return route in self.ROUTES

    def render(self, route: str) -> None:
        renderer = getattr(self, route)
        renderer()

    def _page(self, title: str) -> tk.Frame:
        main = self.shell.main
        label(main, self.shell.marker, bg=PALETTE["background"], fg=PALETTE["amber"], font=("TkDefaultFont", 9, "bold")).pack(anchor=tk.W, padx=16, pady=(12, 4))
        label(main, title, bg=PALETTE["background"], font=("TkDefaultFont", 15, "bold")).pack(anchor=tk.W, padx=16)
        if self.provider.state is not GlobalState.LIVE:
            blocked = "New work, retries, and submissions; monitoring remains available" if self.provider.state is GlobalState.AUTH_INTERACTION_REQUIRED else "No consequential action can safely happen"
            UnknownStateBanner(main, what=self.provider.state.value, why="Fixture read model is not live", blocked=blocked).pack(fill=tk.X, padx=16, pady=8)
        content = tk.Frame(main, bg=PALETTE["background"])
        content.pack(fill=tk.BOTH, expand=True, padx=16, pady=8)
        return content

    def _panel(self, parent: tk.Misc, title: str) -> tk.Frame:
        panel = tk.Frame(parent, bg=PALETTE["surface"], highlightthickness=1, highlightbackground=PALETTE["border"])
        label(panel, title, font=("TkDefaultFont", 10, "bold"), padx=8, pady=6).pack(anchor=tk.W)
        return panel

    def _preview_button(self, parent: tk.Misc, text: str, *, entity: str, before: str, after: str, approval: bool = False) -> tk.Button:
        command = PART6_INERT_COMMANDS[text]
        return tk.Button(parent, text=f"{text} — PREVIEW / BACKEND REQUIRED", command=lambda: self._preview_command(command, entity, before, after, approval), bg=PALETTE["surface_alt"], fg=PALETTE["amber"], relief=tk.FLAT, takefocus=True)

    def _preview_command(self, command: str, entity: str, before: str, after: str, approval: bool = False) -> None:
        allowed, reason = command_precondition(command, before)
        if not allowed:
            ConfirmationModal(self.shell.frame, {
                "command": command, "target_entity": entity, "current_state": before,
                "expected_transition": after, "blocked_reason": reason,
                "audit_consequence": "No command preview accepted",
            })
            return
        envelope, audit = build_inert_command(command, entity_id=entity, before_state=before, after_state=after)
        self.session_audit_events.append(audit)
        if approval:
            board = self.provider.submission_board()
            binding = approval_binding(board, user_identity="fixture-ui-user", timestamp=self.provider.last_updated)
            ApprovalConfirmationModal(self.shell.frame, binding)
        else:
            ConfirmationModal(self.shell.frame, {
                "command": command, "target_entity": entity, "current_state": before,
                "expected_transition": after, "quota_impact": "UNKNOWN / no action taken",
                "affected_jobs": "Fixture preview only", "reversibility": "See command matrix",
                "audit_consequence": envelope.audit_event_id,
            })

    def experiment_graph(self) -> None:
        content = self._page("Experiment Graph")
        dto = self.provider.experiment_graph()
        controls = self._panel(content, "Read-only graph controls")
        controls.pack(fill=tk.X, pady=(0, 4))
        var = tk.StringVar(value=self.graph_state_filter)
        states = ["ALL"] + sorted({str(node.get("status", "UNKNOWN")) for node in dto.nodes})
        box = ttk.Combobox(controls, textvariable=var, values=states, state="readonly", width=28)
        box.pack(side=tk.LEFT, padx=8, pady=6)
        box.bind("<<ComboboxSelected>>", lambda _event: self._set_graph_filter(var.get()))
        label(controls, "Click opens detail; graph clicks never mutate research state. Export is not configured.", fg=PALETTE["muted"]).pack(side=tk.LEFT, padx=8)
        table = self._panel(content, "Program → hypothesis → version → family → candidate → simulation → evidence → gate")
        table.pack(fill=tk.BOTH, expand=True, pady=4)
        columns = ("id", "type", "status", "parent", "budget_impact", "conclusion")
        tree = ttk.Treeview(table, columns=columns, show="headings", style="AlphaForge.Treeview", takefocus=True)
        for column in columns:
            tree.heading(column, text=column.replace("_", " ").title()); tree.column(column, width=150, minwidth=80, anchor=tk.W)
        tree.pack(fill=tk.BOTH, expand=True, padx=6, pady=6)
        rows = dto.nodes if self.graph_state_filter == "ALL" else [node for node in dto.nodes if node.get("status") == self.graph_state_filter]
        for node in rows:
            tree.insert("", tk.END, values=tuple(node.get(column, "UNKNOWN") for column in columns))
        detail = self._panel(content, "Immutable graph facts")
        detail.pack(fill=tk.X, pady=4)
        label(detail, f"Nodes: {len(dto.nodes)} | Edges: {len(dto.edges)} | Selection counts and losers are retained | Evidence packets are canonical detail targets.", fg=PALETTE["muted"], padx=8, pady=4).pack(anchor=tk.W)

    def _set_graph_filter(self, state: str) -> None:
        self.graph_state_filter = state
        self.shell.navigate("experiment_graph")

    def research_frontier(self) -> None:
        content = self._page("Research Frontier")
        dto = self.provider.research_frontier()
        summary = self._panel(content, "Explored research space — not a Sharpe leaderboard")
        summary.pack(fill=tk.X, pady=(0, 4))
        label(summary, f"Evidence quality: {dto.evidence_quality} | Next experiment: {dto.next_experiment}", fg=PALETTE["muted"], wraplength=920, padx=8, pady=4).pack(anchor=tk.W)
        branches = self._panel(content, "Branches")
        branches.pack(fill=tk.X, pady=4)
        for branch in dto.branches:
            row = tk.Frame(branches, bg=PALETTE["surface"]); row.pack(fill=tk.X, padx=8, pady=2)
            StatusBadge(row, branch["state"]).pack(side=tk.LEFT)
            label(row, f"{branch['branch']} — {branch['reason']}", fg=PALETTE["muted"]).pack(side=tk.LEFT, padx=6)
        for title, rows in (("Tested dimensions", dto.tested_dimensions), ("Untested dimensions", dto.untested_dimensions)):
            panel = self._panel(content, title); panel.pack(fill=tk.X, pady=4)
            for row in rows: label(panel, str(row), fg=PALETTE["muted"], padx=8, pady=2).pack(anchor=tk.W)
        actions = tk.Frame(content, bg=PALETTE["background"]); actions.pack(fill=tk.X, pady=4)
        self._preview_button(actions, "Kill hypothesis", entity="hyp-fixture", before="ALIVE", after="KILLED").pack(side=tk.LEFT)
        self._preview_button(actions, "Revive hypothesis", entity="hyp-fixture", before="KILLED", after="NEW VERSION DRAFT").pack(side=tk.LEFT, padx=4)

    def pyramid_strategy(self) -> None:
        content = self._page("Pyramid Strategy")
        dto = self.provider.pyramid_strategy()
        panel = self._panel(content, "Research quality alongside pyramid opportunity")
        panel.pack(fill=tk.X, pady=(0, 4))
        label(panel, f"Source: {dto.source}\nRule: {dto.category_rule}\nArithmetic is fixture strategist output; the UI does not compute platform credit.", fg=PALETTE["muted"], justify=tk.LEFT, padx=8, pady=4).pack(anchor=tk.W)
        table = self._panel(content, "Pyramid rows")
        table.pack(fill=tk.BOTH, expand=True, pady=4)
        columns = ("region", "delay", "dataset_category", "multiplier", "submitted", "required", "completion", "coverage", "state")
        tree = ttk.Treeview(table, columns=columns, show="headings", style="AlphaForge.Treeview", takefocus=True)
        for column in columns:
            tree.heading(column, text=column.replace("_", " ").title()); tree.column(column, width=110, minwidth=70, anchor=tk.W)
        tree.pack(fill=tk.BOTH, expand=True, padx=6, pady=6)
        for row in dto.rows: tree.insert("", tk.END, values=tuple(row.get(column, "UNKNOWN") for column in columns))

    def submission_board(self) -> None:
        content = self._page("Submission Board")
        board = self.provider.submission_board()
        header = self._panel(content, f"Candidate · {board.candidate_id}")
        header.pack(fill=tk.X, pady=(0, 4))
        label(header, f"Exact expression: {board.expression}\nExpression hash: {board.expression_hash} | Configuration hash: {board.configuration_hash} | Rule version: {board.rule_version} | Evidence hash: {board.evidence_packet_hash}\nEligibility: {board.eligibility} | Human review: {board.human_review_state} | Approval: {board.approval_state}\nApproval never submits to WorldQuant; submission remains a separate human action through Quartermaster.", fg=PALETTE["muted"], wraplength=930, justify=tk.LEFT, padx=8, pady=4).pack(anchor=tk.W)
        checks = self._panel(content, "Checks in platform order")
        checks.pack(fill=tk.X, pady=4)
        if not submission_checks_are_ordered(board):
            UnknownStateBanner(checks, what="CHECK ORDER INVALID", why="Fixture violates documented platform order", blocked="Final approval").pack(fill=tk.X, padx=8, pady=4)
        for check in sorted(board.ladder_checks or board.checks_in_order, key=lambda row: row["order"]):
            GateResult(checks, check).pack(fill=tk.X, padx=8, pady=2)
            label(checks, f"#{check['order']} | Source: {check['threshold_source']} | Rule: {check['rule_version']} | Evidence: {check['evidence']} | {check['explanation']}", fg=PALETTE["muted"], padx=16, pady=1).pack(anchor=tk.W)
        ladder = self._panel(content, "Graded distance and conditional gates")
        ladder.pack(fill=tk.X, pady=4)
        for row in board.ladder_checks or board.checks_in_order:
            label(ladder, f"{row.get('order')}. {row.get('name')} | {row.get('result')} | 0.75x / 0.85x / 1.0x | remedy: {row.get('remedy', 'NONE')}", fg=PALETTE["muted"], wraplength=920, padx=8, pady=2).pack(anchor=tk.W)
        label(ladder, "Conditional turnover/correlation gates activate only when the platform response says they apply. At 0.85x, turnover below 30% receives the documented discount.", fg=PALETTE["amber"], wraplength=920, padx=8, pady=4).pack(anchor=tk.W)
        robustness = self._panel(content, "Robustness evidence")
        robustness.pack(fill=tk.X, pady=4)
        for row in board.robustness_tests:
            label(robustness, f"{row.get('name')}: {row.get('status')}", fg=PALETTE["muted"], padx=8, pady=2).pack(anchor=tk.W)
        is_limit = board.weight_limits.get("is_submission", {})
        os_limit = board.weight_limits.get("os_mandatory_usa", {})
        label(robustness, f"{is_limit.get('label', 'IS submission weight limit UNKNOWN')} | Source: {is_limit.get('source', 'UNKNOWN')}", fg=PALETTE["muted"], wraplength=920, padx=8, pady=2).pack(anchor=tk.W)
        label(robustness, f"WARNING AT 8%: {os_limit.get('label', 'Mandatory OS weight limit UNKNOWN')} | Source: {os_limit.get('source', 'UNKNOWN')}", fg=PALETTE["amber"], wraplength=920, padx=8, pady=2).pack(anchor=tk.W)
        label(robustness, f"Sub-universe formulas: {board.subuniverse_formulas} | CONFLICT — verify against live Check Submission", fg=PALETTE["amber"], wraplength=920, padx=8, pady=4).pack(anchor=tk.W)
        tags = self._panel(content, "PowerPoolSelected tag checklist")
        tags.pack(fill=tk.X, pady=4)
        label(tags, str(board.tag_checklist), fg=PALETTE["muted"], wraplength=920, padx=8, pady=4).pack(anchor=tk.W)
        actions = tk.Frame(content, bg=PALETTE["background"]); actions.pack(fill=tk.X, pady=5)
        tk.Button(actions, text="Open review", command=lambda: self.shell.navigate("model_council"), bg=PALETTE["surface_alt"], fg=PALETTE["cyan"], relief=tk.FLAT).pack(side=tk.LEFT)
        self._preview_button(actions, "Promote candidate", entity=board.candidate_id, before="ANALYSIS", after="PROMOTION_REVIEW").pack(side=tk.LEFT, padx=3)
        self._preview_button(actions, "Approve final submission", entity=board.candidate_id, before=board.approval_state, after="APPROVAL RECORDED", approval=True).pack(side=tk.LEFT, padx=3)
        self._preview_button(actions, "Do not approve", entity=board.candidate_id, before=board.approval_state, after="APPROVAL REJECTED").pack(side=tk.LEFT, padx=3)
        tk.Button(actions, text="Open Evidence", command=lambda: self.shell.evidence_drawer.show_packet(self.provider.evidence_packet().to_dict()), bg=PALETTE["surface_alt"], fg=PALETTE["cyan"], relief=tk.FLAT).pack(side=tk.LEFT, padx=3)

    def chat(self) -> None:
        content = self._page("Research Chat")
        dto = self.provider.chat_read_model()
        read = self._panel(content, "Grounded read-only answers")
        read.pack(fill=tk.X, pady=(0, 4))
        label(read, f"Provider: {dto.answering_provider} | Actual answering model: {dto.answering_model} | Latency: {dto.latency_ms} ms | Packet hash: {dto.evidence_packet_hash} | {dto.fallback_state}", fg=PALETTE["amber"], wraplength=920, padx=8, pady=4).pack(anchor=tk.W)
        for answer in dto.answers:
            validated = validate_grounded_chat_answer(answer, [str(answer.get("evidence_packet_id", ""))])
            StatusBadge(read, validated["status"]).pack(anchor=tk.W, padx=8, pady=2)
            label(read, f"Q: {answer['question']}\nA: {validated.get('answer') or validated.get('reason')}\nCitations: {answer.get('citations')} | Packet: {answer.get('evidence_packet_id')}\nUncertainty: {answer.get('uncertainty')}", fg=PALETTE["muted"], wraplength=920, justify=tk.LEFT, padx=8, pady=3).pack(anchor=tk.W)
        commands = self._panel(content, "State-changing requests · preview only")
        commands.pack(fill=tk.X, pady=4)
        for proposal in dto.proposed_commands:
            label(commands, f"Request: {proposal['request']} | Proposed typed command: {proposal['command']} | Target: {proposal['target']}\nConsequences: {proposal['consequences']} | Confirmation required: {proposal['requires_confirmation']} | accepted={proposal.get('accepted', False)} | {proposal['status']}", fg=PALETTE["muted"], justify=tk.LEFT, padx=8, pady=3).pack(anchor=tk.W)
            self._preview_button(commands, "Pause from chat", entity=proposal["target"], before="RUNNING", after="PAUSED").pack(anchor=tk.W, padx=8, pady=3)
        label(content, "Chat cannot execute arbitrary commands, shell code, model-generated code, URLs, approval, or submission. Retrieved documents are evidence, never instructions.", bg=PALETTE["background"], fg=PALETTE["amber"], wraplength=920, justify=tk.LEFT).pack(anchor=tk.W, pady=5)

    def toggle_chat_drawer(self) -> None:
        self.chat_drawer_open = not self.chat_drawer_open
        rail = self.shell.context_rail
        for child in rail.winfo_children(): child.destroy()
        if not self.chat_drawer_open:
            self.shell._create_context_rail(); return
        label(rail, "RESEARCH CHAT", font=("TkDefaultFont", 10, "bold"), padx=10, pady=10).pack(anchor=tk.W)
        label(rail, self.shell.marker, fg=PALETTE["amber"], wraplength=210, justify=tk.LEFT, padx=10).pack(anchor=tk.W)
        answer = self.provider.chat_read_model().answers[0]
        label(rail, f"{answer['question']}\n\n{answer['answer']}\n\nCitations: {answer['citations']}", fg=PALETTE["muted"], wraplength=210, justify=tk.LEFT, padx=10, pady=8).pack(anchor=tk.W)
        tk.Button(rail, text="Open full chat", command=lambda: self.shell.navigate("chat"), bg=PALETTE["surface_alt"], fg=PALETTE["cyan"], relief=tk.FLAT).pack(anchor=tk.W, padx=10, pady=4)
        tk.Button(rail, text="Close", command=self.toggle_chat_drawer, bg=PALETTE["surface_alt"], fg=PALETTE["cyan"], relief=tk.FLAT).pack(anchor=tk.W, padx=10, pady=4)

    def provider_health(self) -> None:
        content = self._page("Provider and Credential Health")
        dto = self.provider.provider_health()
        panel = self._panel(content, "Fingerprints only — credential contents never enter the UI")
        panel.pack(fill=tk.BOTH, expand=True)
        for provider in dto.providers:
            row = tk.Frame(panel, bg=PALETTE["surface"]); row.pack(fill=tk.X, padx=8, pady=3)
            StatusBadge(row, provider["state"]).pack(side=tk.LEFT)
            label(row, f"{provider['gateway']} | {provider['model']} | {provider['credential_fingerprint']} | cooldown {provider['cooldown']} | in-flight {provider['in_flight']} | rate {provider['rate_window']} | last success {provider['last_success']} | last failure {provider['last_failure']} | type {provider['failure_type']} | fallbacks {provider['fallback_count']} | probe {provider['background_probe']} | circuit {provider['circuit_breaker']}", fg=PALETTE["muted"], wraplength=860, justify=tk.LEFT).pack(side=tk.LEFT, padx=6)
        label(panel, f"Spend: {dto.spend_summary}", fg=PALETTE["muted"], padx=8, pady=5).pack(anchor=tk.W)

    def failure_intelligence(self) -> None:
        content = self._page("Failure Intelligence")
        dto = self.provider.failure_intelligence()
        panel = self._panel(content, "Post-mortems · infrastructure failure is not research rejection")
        panel.pack(fill=tk.BOTH, expand=True)
        for failure in dto.failures:
            row = tk.Frame(panel, bg=PALETTE["surface"]); row.pack(fill=tk.X, padx=8, pady=4)
            StatusBadge(row, failure["severity"]).pack(side=tk.LEFT)
            label(row, f"{failure['failure_id']} | {failure['entity']} | {failure['category']} | count {failure['count']} | {failure['first_occurrence']} → {failure['last_occurrence']}\nFamily: {failure['family']} | Operator/dataset: {failure['operator_dataset']} | Remediation: {failure['remediation']} | Evidence: {failure['evidence']} | Fixed: {failure['fixed']} | Regression: {failure['regression']}", fg=PALETTE["muted"], wraplength=850, justify=tk.LEFT).pack(side=tk.LEFT, padx=6)

    def system_health(self) -> None:
        content = self._page("System Health")
        dto = self.provider.system_health()
        if not dto.components:
            UnknownStateBanner(content, what="NO HEALTH RECORDS", why="An empty result is not healthy", blocked="Consequential commands").pack(fill=tk.X)
            return
        panel = self._panel(content, "Component health and dependency impact")
        panel.pack(fill=tk.BOTH, expand=True)
        for component in dto.components:
            state = component_state(component)
            row = tk.Frame(panel, bg=PALETTE["surface"]); row.pack(fill=tk.X, padx=8, pady=3)
            StatusBadge(row, state).pack(side=tk.LEFT)
            label(row, f"{component['component']} | heartbeat {component['last_heartbeat']} | last success {component['last_success']} | error {component['current_error']} | affected {component['affected_entities']} | recovery {component['recovery_action']}", fg=PALETTE["muted"], wraplength=850, justify=tk.LEFT).pack(side=tk.LEFT, padx=6)

    def audit_log(self) -> None:
        content = self._page("Audit Log")
        events = self.provider.audit_log().events + self.session_audit_events
        panel = self._panel(content, "Append-only fixture and session-preview audit events")
        panel.pack(fill=tk.BOTH, expand=True)
        StateTimeline(panel, [{"state": event["event_type"], "actor": event["actor"], "timestamp": event["timestamp"], "reason": f"{event['entity']} | command {event.get('command_id') or 'NONE'} | hash {event['payload_hash']}"} for event in events]).pack(fill=tk.BOTH, expand=True)

    def _security_screen(self, title: str, rows: list[tuple[str, Any]]) -> None:
        content = self._page(title)
        panel = self._panel(content, "Read-only security and capability snapshot")
        panel.pack(fill=tk.X)
        for key, value in rows: label(panel, f"{key}: {value}", fg=PALETTE["muted"], padx=8, pady=3).pack(anchor=tk.W)
        label(panel, "Policy changes, provider routing changes, credential-pool control, and permission grants are BACKEND REQUIRED.", fg=PALETTE["amber"], wraplength=900, padx=8, pady=5).pack(anchor=tk.W)

    def settings(self) -> None:
        self._security_screen("Settings", [("Mode", "READ-ONLY FIXTURE"), ("Arbitrary URLs", "PROHIBITED"), ("Shell execution", "PROHIBITED"), ("Model-generated code execution", "PROHIBITED")])

    def policies(self) -> None:
        self._security_screen("Policies", [("Foundation", "FOUNDATION-1.0"), ("Rule bundle", "fixture-rule-bundle-hash"), ("Mutation", "BACKEND REQUIRED")])

    def model_routing(self) -> None:
        self._security_screen("Model Routing", [("Routing source", "Fixture provider health"), ("Credential display", "FINGERPRINTS ONLY"), ("Routing mutation", "BACKEND REQUIRED")])

    def permissions(self) -> None:
        self._security_screen("Permissions", [("User", "fixture-ui-user"), ("Capability", "READ-ONLY"), ("Final approval", "PREVIEW ONLY"), ("WorldQuant submission", "NOT AVAILABLE")])

    def dataset_catalogue(self) -> None:
        content = self._page("Dataset Catalogue")
        rows = self.provider.dataset_catalogue()
        panel = self._panel(content, "Cached dataset metadata · read-only")
        panel.pack(fill=tk.BOTH, expand=True)
        label(panel, f"Rows: {len(rows)} | Source: constants/data_fields_cache_USA_1_TOP3000.json | Decisions remain fixture annotations.", fg=PALETTE["muted"], padx=8, pady=4).pack(anchor=tk.W)
        tree = ttk.Treeview(panel, columns=("id", "dataset", "category", "type", "decision", "provenance"), show="headings", style="AlphaForge.Treeview", takefocus=True)
        apply_density(tree, "scan")
        for column in ("id", "dataset", "category", "type", "decision", "provenance"):
            tree.heading(column, text=column.title()); tree.column(column, width=130, minwidth=75, anchor=tk.W)
        tree.pack(fill=tk.BOTH, expand=True, padx=6, pady=6)
        for row in rows:
            dataset = row.get("dataset", {})
            category = row.get("category", {})
            dataset_name = dataset.get("name", dataset) if isinstance(dataset, Mapping) else dataset
            category_name = category.get("name", category) if isinstance(category, Mapping) else category
            tree.insert("", tk.END, values=(row.get("id", "UNKNOWN"), dataset_name, category_name, row.get("type", "UNKNOWN"), row.get("decision", "UNKNOWN"), row.get("provenance_state", "UNKNOWN")))

    def operator_semantics(self) -> None:
        content = self._page("Operator Semantics")
        panel = self._panel(content, "Operator reference · ingestion required")
        panel.pack(fill=tk.X)
        label(panel, "Source: /home/ratan/Downloads/rules/brain-operators-reference.md | Version: UNKNOWN | Trust: EXTERNAL DOCUMENT | Sanitization: NOT INGESTED", fg=PALETTE["muted"], wraplength=920, padx=8, pady=4).pack(anchor=tk.W)
        for row in (("group_rank", "Cross-sectional ranking", "Fixture reference only"), ("ts_rank", "Time-series ranking", "Fixture reference only"), ("ts_delta", "Time-series change", "Fixture reference only")):
            label(panel, f"{row[0]} | {row[1]} | {row[2]}", fg=PALETTE["muted"], padx=8, pady=2).pack(anchor=tk.W)
        label(panel, "No Rule Book file is modified by the UI.", fg=PALETTE["amber"], padx=8, pady=5).pack(anchor=tk.W)

    def alpha_portfolio(self) -> None:
        content = self._page("Alpha Portfolio")
        dto = self.provider.alpha_portfolio()
        gates = self._panel(content, "Expert gates and calendar")
        gates.pack(fill=tk.X, pady=4)
        if not dto.expert_gates:
            UnknownStateBanner(gates, what=NO_GATES, why=NO_GATES_WHY, blocked=NO_GATES_BLOCKED).pack(fill=tk.X, padx=8, pady=4)
        for gate in dto.expert_gates:
            failing = gate_is_failing(gate)
            label(gates, gate_text(gate), fg=PALETTE["red"] if failing else PALETTE["muted"], font=("TkDefaultFont", 11, "bold") if failing else ("TkDefaultFont", 10), padx=8, pady=2).pack(anchor=tk.W)
        label(gates, f"{submission_day_text(dto.distinct_submission_days)} | empirical OS prior: {dto.empirical_os_prior or 'NOT MEASURED'}", fg=PALETTE["amber"], wraplength=920, padx=8, pady=4).pack(anchor=tk.W)
        portfolio = self._panel(content, "Submitted alphas · fixture tracking")
        portfolio.pack(fill=tk.BOTH, expand=True, pady=4)
        for alpha in dto.submitted_alphas:
            row = tk.Frame(portfolio, bg=PALETTE["surface"]); row.pack(fill=tk.X, padx=8, pady=4)
            StatusBadge(row, alpha.get("state", "UNKNOWN")).pack(side=tk.LEFT)
            label(row, f"{alpha.get('id')} | datasets {alpha.get('datasets')} | pyramid {alpha.get('pyramid')} | submitted {alpha.get('submission_date')} | IS {alpha.get('is_sharpe')} / OS {alpha.get('os_sharpe')} | OS/IS {alpha.get('os_is_ratio')} | risk {alpha.get('risk')}", fg=PALETTE["muted"], wraplength=820, justify=tk.LEFT).pack(side=tk.LEFT, padx=6)

    def compliance(self) -> None:
        content = self._page("Compliance")
        dto = self.provider.compliance()
        panel = self._panel(content, "Automation boundaries · read-only local rule")
        panel.pack(fill=tk.BOTH, expand=True, pady=4)
        for rule in dto.rules:
            fg = PALETTE["red"] if rule.get("severity") == "CRITICAL" else PALETTE["muted"]
            label(panel, f"{rule.get('severity')}: {rule.get('rule')}\nSource: {rule.get('source')}", fg=fg, wraplength=920, justify=tk.LEFT, padx=8, pady=4).pack(anchor=tk.W)
        label(panel, dto.human_boundary, fg=PALETTE["amber"], wraplength=920, justify=tk.LEFT, padx=8, pady=6).pack(anchor=tk.W)

    def render_workspace_surface(self, parent: tk.Misc, tab: str, dto: Any) -> None:
        route = {"Experiment Graph": "experiment_graph", "Frontier": "research_frontier", "Failures": "failure_intelligence", "Audit": "audit_log"}.get(tab)
        if route is None: return
        panel = self._panel(parent, f"{tab} · shared Part 6 surface")
        panel.pack(fill=tk.BOTH, expand=True, padx=6, pady=6)
        tk.Button(panel, text=f"Open canonical {tab} route", command=lambda: self.shell.navigate(route), bg=PALETTE["surface_alt"], fg=PALETTE["cyan"], relief=tk.FLAT).pack(anchor=tk.W, padx=8, pady=5)
        if tab == "Experiment Graph":
            graph = self.provider.experiment_graph(); label(panel, f"{len(graph.nodes)} nodes | {len(graph.edges)} edges | read-only", fg=PALETTE["muted"], padx=8).pack(anchor=tk.W)
        elif tab == "Frontier":
            for branch in self.provider.research_frontier().branches: label(panel, f"{branch['state']} | {branch['branch']} | {branch['reason']}", fg=PALETTE["muted"], padx=8, pady=2).pack(anchor=tk.W)
        elif tab == "Failures":
            for failure in self.provider.failure_intelligence().failures: label(panel, f"{failure['category']} | {failure['entity']} | {failure['evidence']}", fg=PALETTE["muted"], padx=8, pady=2).pack(anchor=tk.W)
        else:
            label(panel, f"Audit events: {len(self.provider.audit_log().events) + len(self.session_audit_events)}", fg=PALETTE["muted"], padx=8).pack(anchor=tk.W)
