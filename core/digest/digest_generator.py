"""7.3 content-only daily/weekly research digest generator."""
from __future__ import annotations

from dataclasses import dataclass, asdict
from datetime import datetime
from typing import Any, Optional, Sequence

try:
    from ...memory_bank.query_api import MemoryBankQueryAPI
    from ...memory_bank.research_notebook import render_journal_entry
except ImportError:  # Support legacy top-level ``core`` imports.
    from memory_bank.query_api import MemoryBankQueryAPI
    from memory_bank.research_notebook import render_journal_entry


@dataclass(frozen=True)
class DigestResult:
    period_kind: str
    period_start: str
    period_end: str
    generated_at: str
    content: str
    trial_count: int
    survivor_count: int
    submitted_count: int
    shown_count: int = 0
    total_count: int = 0
    error: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class DigestGenerator:
    """Read-only formatter reusable by Dashboard/Alert delivery later."""

    def __init__(self, query_api: MemoryBankQueryAPI):
        self.query_api = query_api

    def daily(self, start: str, end: str, *, max_items: int = 100) -> DigestResult:
        return self.generate("daily", start, end, max_items=max_items)

    def weekly(self, start: str, end: str, *, max_items: int = 100) -> DigestResult:
        return self.generate("weekly", start, end, max_items=max_items)

    def generate(self, period_kind: str, start: str, end: str, *, max_items: int = 100) -> DigestResult:
        if period_kind not in {"daily", "weekly"}:
            raise ValueError("period_kind must be daily or weekly")
        _validate_window(start, end)
        if max_items <= 0:
            raise ValueError("max_items must be positive")
        generated = datetime.now().astimezone().isoformat()
        try:
            records = self.query_api.query(created_after=start, created_before=end, include_archived=True)
            records = [record for record in records if record.created_at <= end]
        except Exception as exc:
            content = _error_content(period_kind, start, end, str(exc))
            return DigestResult(period_kind, start, end, generated, content, 0, 0, 0, 0, 0, f"Trial data unavailable: {exc}")
        try:
            content = _render_digest(period_kind, start, end, records, max_items=max_items)
        except (AttributeError, TypeError, ValueError) as exc:
            content = _error_content(period_kind, start, end, f"malformed Trial Record data: {exc}")
            return DigestResult(period_kind, start, end, generated, content, 0, 0, 0, 0, 0, f"Malformed Trial Record data: {exc}")
        survivors = sum(record.final_decision in {"kept", "submitted"} for record in records)
        submitted = sum(record.final_decision == "submitted" for record in records)
        return DigestResult(period_kind, start, end, generated, content, len(records), survivors, submitted, min(len(records), max_items), len(records))


def _render_digest(kind: str, start: str, end: str, records: Sequence[Any], *, max_items: int) -> str:
    counts = {"pending": 0, "rejected": 0, "kept": 0, "submitted": 0}
    for record in records:
        state = record.final_decision or "pending"
        if state in counts:
            counts[state] += 1
    survivors = [r for r in records if r.final_decision in {"kept", "submitted"}]
    survivors.sort(key=lambda r: (-_defender_priority(r), r.created_at, r.trial_id))
    shown = survivors[:max_items]
    if len(shown) < max_items:
        remainder = [r for r in sorted(records, key=lambda r: (r.created_at, r.trial_id), reverse=True) if r not in shown]
        shown.extend(remainder[: max_items - len(shown)])
    lines = [f"# {kind.title()} AlphaForge Digest", "", f"**Period:** {start} to {end}", ""]
    lines.extend(["## Funnel", f"- Trials: {len(records)}", f"- Survivors (kept + submitted): {len(survivors)}", f"- Submitted: {counts['submitted']}", f"- Pending: {counts['pending']}", f"- Rejected: {counts['rejected']}", ""])
    lines.extend([f"- Detail records shown: {len(shown)} / {len(records)}", "", "## Top Survivors"])
    if shown:
        for record in survivors[:max_items]:
            score = record.defender_verdict.get("probability_of_real") if record.defender_verdict else None
            suffix = f"; Defender probability-of-real {score}" if score is not None else "; ordered by recorded timestamp (no canonical score)"
            lines.append(f"- `{record.trial_id}` — `{record.expression_text}` ({record.final_decision}){suffix}")
    else:
        lines.append("- None in this period.")
    lines.append("")
    lines.append("## Important Failures / Rule Violations")
    violations = []
    for record in shown:
        critic = record.critic_verdict or {}
        if critic.get("verdict") in {"fail", "warn", "reject", "rejected"} or (record.final_decision == "rejected" and not record.defender_verdict):
            reason = critic.get("reasoning") or "Rejected without a persisted Critic/Defender reason; inspect Trial Record."
            violations.append(f"- `{record.trial_id}` — {critic.get('verdict', 'rejected')}: {reason}")
    lines.extend(violations or ["- None recorded."])
    lines.extend(["", "## Defender / Validation Highlights"])
    highlights = []
    for record in shown:
        if record.defender_verdict:
            verdict = record.defender_verdict
            score = verdict.get("probability_of_real", "unavailable")
            reason = verdict.get("reasoning", "")
            highlights.append(f"- `{record.trial_id}` — probability-of-real: {score}" + (f"; {reason}" if reason else ""))
    lines.extend(highlights or ["- No persisted Defender outcomes in this period."])
    lines.extend(["", "## Research Notes", "", render_journal_entry(shown, session_label=f"{kind} period {start} to {end}").rstrip(), ""])
    lines.extend(["## Needs Attention", "- WorldQuant accepted state is unavailable in the current Trial Record contract.", "- 3.1 budget status is not persisted as a Trial Record field."])
    if not records:
        lines.append("- Empty period: no Trial Records matched the selected window.")
    lines.extend(["", "## Data Limitations", "- This digest reports persisted evidence only; it computes no new validation, health, cost, or ranking statistics.", ""])
    return "\n".join(lines)


def _defender_priority(record: Any) -> float:
    value = (record.defender_verdict or {}).get("probability_of_real")
    try:
        return float(value) if value is not None else float("-inf")
    except (TypeError, ValueError):
        return float("-inf")


def _validate_window(start: str, end: str) -> None:
    begin = datetime.fromisoformat(start.replace("Z", "+00:00"))
    finish = datetime.fromisoformat(end.replace("Z", "+00:00"))
    if begin.tzinfo is None or finish.tzinfo is None:
        raise ValueError("digest boundaries must include a timezone")
    if begin > finish:
        raise ValueError("digest start must not be after end")


def _error_content(kind: str, start: str, end: str, error: str) -> str:
    return f"# {kind.title()} AlphaForge Digest\n\n**Period:** {start} to {end}\n\n## Data Unavailable\n- Trial data unavailable — {error}\n"
