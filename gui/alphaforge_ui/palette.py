"""Command-palette indexing and matching, independent of fixture or real providers."""

from __future__ import annotations

from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Iterable, Protocol, Sequence


@dataclass(frozen=True)
class PaletteEntry:
    category: str
    key: str
    label: str
    route: str
    detail: str = ""
    state: str = ""
    actionable: bool = True


class EntityIndex(Protocol):
    def entities(self) -> Sequence[PaletteEntry]: ...


class PaletteIndex:
    """Build the palette from stable routes plus whatever entities the provider exposes."""

    def __init__(self, provider: Any, routes: Iterable[Any], knowledge_root: str | Path | None = None) -> None:
        self.provider = provider
        self.routes = tuple(routes)
        self.knowledge_root = Path(knowledge_root) if knowledge_root is not None else None

    def route_entries(self) -> tuple[PaletteEntry, ...]:
        return tuple(PaletteEntry("ROUTES", route.key, route.label, route.key, detail=route.group or "") for route in self.routes)

    def entities(self) -> tuple[PaletteEntry, ...]:
        found: list[PaletteEntry] = []
        try:
            tower = self.provider.control_tower()
        except Exception:
            return ()
        for row in list(getattr(tower, "programs", ())) + list(getattr(tower, "active_hypotheses", ())):
            identifier = str(row.get("id") or row.get("entity_id") or "")
            if not identifier:
                continue
            is_program = "objective" in row or str(row.get("entity_type", "")).lower() == "researchprogram"
            found.append(PaletteEntry(
                "ENTITIES", identifier, str(row.get("name") or identifier),
                "programs" if is_program else "hypothesis_workspaces",
                detail=str(row.get("objective") or row.get("reason") or ""),
                state=str(row.get("state") or row.get("status") or "UNKNOWN"),
            ))
        return tuple(found)

    def actions(self) -> tuple[PaletteEntry, ...]:
        actions = (
            ("START_RESEARCH", "Start research", "hypothesis_workspaces"),
            ("PAUSE_HYPOTHESIS", "Pause hypothesis", "hypothesis_workspaces"),
            ("AUTHORIZE_SWEEP", "Authorize sweep", "statistical_governance"),
            ("APPROVE_FINAL_SUBMISSION", "Final submission checklist", "submission_board"),
        )
        return tuple(PaletteEntry("ACTIONS", key, label, route, detail="BACKEND REQUIRED", actionable=False) for key, label, route in actions)

    def knowledge(self) -> tuple[PaletteEntry, ...]:
        if self.knowledge_root is None or not self.knowledge_root.exists():
            return ()
        return tuple(
            PaletteEntry("KNOWLEDGE", str(path), path.stem.replace("_", " ").title(), "worldquant_rules", detail=str(path.relative_to(self.knowledge_root)))
            for path in sorted(self.knowledge_root.rglob("*.md"))
        )

    def entries(self) -> tuple[PaletteEntry, ...]:
        return self.route_entries() + self.entities() + self.actions() + self.knowledge()


def match(entries: Iterable[PaletteEntry], query: str, limit: int = 20) -> tuple[PaletteEntry, ...]:
    """Deterministic fuzzy match with exact token/substring matches ranked first."""
    wanted = " ".join(str(query).lower().split())
    if not wanted:
        return tuple(entries)[:limit]
    scored: list[tuple[float, str, PaletteEntry]] = []
    for entry in entries:
        text = " ".join((entry.label, entry.key, entry.detail, entry.category)).lower()
        substring = 2.0 if wanted in text else 0.0
        token_hits = sum(1 for token in wanted.split() if token in text)
        ratio = SequenceMatcher(None, wanted, text).ratio()
        score = substring + token_hits + ratio
        if substring or token_hits or ratio >= 0.28:
            scored.append((score, entry.label.lower(), entry))
    scored.sort(key=lambda item: (-item[0], item[1], item[2].key))
    return tuple(item[2] for item in scored[:limit])


__all__ = ["EntityIndex", "PaletteEntry", "PaletteIndex", "match"]
