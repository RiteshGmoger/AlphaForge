"""Global read-model search using the repository's existing SmartSearchEngine."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

try:
    from ...data_fetcher.smart_search import SmartSearchEngine
except ImportError:  # top-level legacy import
    from data_fetcher.smart_search import SmartSearchEngine

from .palette import PaletteEntry


@dataclass(frozen=True)
class SearchResult:
    entry: PaletteEntry
    score: float
    parent_context: str


class GlobalSearch:
    """Adapt palette records into SmartSearchEngine's generic data-field document shape."""

    def __init__(self, entries: Iterable[PaletteEntry]) -> None:
        self._entries = {entry.key: entry for entry in entries}
        documents = [
            {
                "id": entry.key,
                "description": " ".join((entry.label, entry.detail, entry.state)),
                "category": {"id": entry.category, "name": entry.category},
                "dataset": {"name": entry.route},
            }
            for entry in self._entries.values()
        ]
        self._engine = SmartSearchEngine(data_fields={"GLOBAL": documents})

    def search(self, query: str, limit: int = 20) -> tuple[SearchResult, ...]:
        found = self._engine.search_data_fields(str(query), "GLOBAL", limit=limit)
        return tuple(
            SearchResult(self._entries[str(row["id"])], float(score), self._entries[str(row["id"])].detail)
            for row, score in found if score > 0.0
        )


__all__ = ["GlobalSearch", "SearchResult"]
