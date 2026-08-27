"""Deterministic change-history to research-outcome association reports.

Read-only: this module never writes git, prompts, configuration, or Trial Records.
"""
from __future__ import annotations

import subprocess
from dataclasses import dataclass, asdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable, Optional


@dataclass(frozen=True)
class ChangeEvent:
    change_id: str
    timestamp: str
    author: str
    summary: str
    changed_files: tuple[str, ...]
    category: str
    provenance: str
    prompt_config_version: Optional[str] = None


@dataclass(frozen=True)
class Correlation:
    change_id: str
    timestamp: str
    category: str
    observation_window: tuple[str, str]
    sample_size: int
    before_metric: Optional[float]
    after_metric: Optional[float]
    delta: Optional[float]
    status: str
    supporting_evidence: tuple[str, ...]
    possible_confounders: tuple[str, ...]
    limitations: tuple[str, ...]
    causality_disclaimer: str = "Temporal association only; this report does not establish causality."

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _category(paths: Iterable[str], summary: str) -> str:
    text = " ".join(paths).lower() + " " + summary.lower()
    if "prompt" in text:
        return "prompt"
    if "config" in text or "pyproject" in text:
        return "configuration"
    if "model_routing" in text or "router" in text or "llm" in text:
        return "model/router"
    if "data_fetcher" in text or "market_data" in text:
        return "data/fetcher"
    if "rule_book" in text or "policy" in text:
        return "research-policy"
    return "code"


class ResearchGit:
    def __init__(self, repo_root: str | Path = ".", prompt_memory: Any = None) -> None:
        self.repo_root = Path(repo_root).resolve()
        self.prompt_memory = prompt_memory

    def changes(self, limit: int = 100) -> list[ChangeEvent]:
        fmt = "%H%x1f%aI%x1f%an%x1f%s"
        result = subprocess.run(["git", "-C", str(self.repo_root), "log", f"-{limit}", "--pretty=format:" + fmt, "--name-only"], capture_output=True, text=True, check=True)
        lines = result.stdout.splitlines(); events = []; i = 0
        while i < len(lines):
            if not lines[i].strip(): i += 1; continue
            parts = lines[i].split("\x1f", 3)
            if len(parts) != 4: i += 1; continue
            files = []; i += 1
            while i < len(lines) and lines[i].strip(): files.append(lines[i].strip()); i += 1
            events.append(ChangeEvent(parts[0], parts[1], parts[2], parts[3], tuple(files), _category(files, parts[3]), "git"))
        return events

    def prompt_changes(self, prompt_memory: Any = None) -> list[ChangeEvent]:
        """Expose real 1.11 prompt identities without inventing activation time.

        PromptMemory owns prompt history. Its current contract exposes aggregate
        version statistics, not activation timestamps, so these events remain
        auditable but intentionally cannot receive a temporal outcome link.
        """
        source = prompt_memory or self.prompt_memory
        if source is None:
            return []
        stats = source.rank_prompts()
        events: list[ChangeEvent] = []
        for item in stats:
            version = getattr(item, "prompt_config_version", None)
            if not isinstance(version, str) or not version:
                continue
            total = getattr(item, "total", 0)
            events.append(ChangeEvent(
                change_id=f"prompt:{version}",
                timestamp="",
                author="PromptMemory",
                summary=f"Prompt/config version {version} ({total} Trial Records)",
                changed_files=(),
                category="prompt",
                provenance="memory_bank.prompt_memory",
                prompt_config_version=version,
            ))
        return events

    def correlate_events(self, events: Iterable[ChangeEvent], records: Iterable[Any], *, window_days: int = 7, min_samples: int = 2) -> list[Correlation]:
        records = list(records)
        out = []
        for event in sorted(events, key=lambda e: (e.timestamp, e.change_id)):
            if not event.timestamp:
                out.append(Correlation(event.change_id, event.timestamp, event.category, ("", ""), 0, None, None, None, "NO_OUTCOME_LINK", (event.summary,), (), ("PromptMemory has no activation timestamp.",)))
                continue
            t = datetime.fromisoformat(event.timestamp.replace("Z", "+00:00"))
            before = [r for r in records if t-timedelta(days=window_days) <= datetime.fromisoformat(r.created_at.replace("Z", "+00:00")) < t]
            after = [r for r in records if t <= datetime.fromisoformat(r.created_at.replace("Z", "+00:00")) <= t+timedelta(days=window_days)]
            def rate(rs):
                decided = [r for r in rs if r.final_decision in ("kept", "submitted", "rejected")]
                return sum(r.final_decision in ("kept", "submitted") for r in decided) / len(decided) if decided else None
            b, a = rate(before), rate(after)
            nearby = [e for e in events if e.change_id != event.change_id and e.timestamp and abs((datetime.fromisoformat(e.timestamp.replace("Z", "+00:00")) - t).total_seconds()) <= window_days * 86400]
            status = "INSUFFICIENT_DATA" if len(before) < min_samples or len(after) < min_samples else ("CONFOUNDED" if nearby else ("NO_MEASURED_EFFECT" if abs(a-b) < 1e-12 else "ASSOCIATED_CHANGE"))
            out.append(Correlation(event.change_id, event.timestamp, event.category, ((t-timedelta(days=window_days)).isoformat(), (t+timedelta(days=window_days)).isoformat()), len(before)+len(after), b, a, None if b is None or a is None else a-b, status, (event.summary, *event.changed_files), tuple(e.change_id for e in nearby), (f"Window is {window_days} days before/after change.",)))
        return out


    def correlate(self, query_api: Any, *, limit: int = 100, window_days: int = 7, min_samples: int = 2) -> list[Correlation]:
        records = list(query_api.query())
        prompt_memory = self.prompt_memory
        if prompt_memory is None:
            from memory_bank.prompt_memory import PromptMemory
            prompt_memory = PromptMemory(query_api=query_api)
        events = [*self.changes(limit), *self.prompt_changes(prompt_memory)]
        return self.correlate_events(events, records, window_days=window_days, min_samples=min_samples)
