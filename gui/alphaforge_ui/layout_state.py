"""Non-sensitive local UI layout memory for navigation, pins, density and table preferences."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping


DEFAULT_LAYOUT: dict[str, Any] = {
    "recent_routes": [],
    "pinned_entities": [],
    "collapsed_groups": [],
    "routes": {},
}


def _defaults() -> dict[str, Any]:
    """A fresh copy of the default layout, containers included.

    `dict(DEFAULT_LAYOUT)` copies the mapping but shares its four containers, so a single
    `collapsed_groups.append` -- which is exactly what §2.6's per-group collapse needs -- would
    edit the module constant and hand the same list to every instance built afterwards.
    """
    return {key: list(value) if isinstance(value, list) else dict(value) for key, value in DEFAULT_LAYOUT.items()}


class LayoutState:
    """Persist presentation choices only; never DTO contents, expressions, or credentials."""

    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path is not None else Path.home() / ".alphaforge" / "layout.json"
        self.data = self._read()

    def _read(self) -> dict[str, Any]:
        try:
            value = json.loads(self.path.read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError, OSError):
            return _defaults()
        if not isinstance(value, Mapping):
            return _defaults()
        return {
            "recent_routes": list(value.get("recent_routes", []))[:5],
            "pinned_entities": list(value.get("pinned_entities", []))[:3],
            "collapsed_groups": list(value.get("collapsed_groups", [])),
            "routes": dict(value.get("routes", {})),
        }

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(self.path.suffix + ".tmp")
        temporary.write_text(
            json.dumps(self.data, sort_keys=True, separators=(",", ":")), encoding="utf-8"
        )
        temporary.replace(self.path)

    def remember_route(self, route: str) -> None:
        recent = [str(route)] + [item for item in self.data["recent_routes"] if item != route]
        self.data["recent_routes"] = recent[:5]
        self.save()

    def pin(self, entity_id: str, route: str, label: str) -> None:
        row = {"entity_id": str(entity_id), "route": str(route), "label": str(label)}
        current = [item for item in self.data["pinned_entities"] if item.get("entity_id") != entity_id]
        self.data["pinned_entities"] = ([row] + current)[:3]
        self.save()

    def set_route(self, route: str, **preferences: Any) -> None:
        rows = dict(self.data["routes"])
        rows[str(route)] = {**dict(rows.get(str(route), {})), **preferences}
        self.data["routes"] = rows
        self.save()


__all__ = ["DEFAULT_LAYOUT", "LayoutState"]
