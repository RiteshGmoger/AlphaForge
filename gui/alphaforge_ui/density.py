"""Shared information-density tokens for AlphaForge inventory and decision surfaces."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Density:
    name: str
    row_height: int
    padx: int
    pady: int
    font: tuple[str, int]


SCAN = Density("scan", row_height=22, padx=5, pady=2, font=("TkFixedFont", 8))
READ = Density("read", row_height=28, padx=8, pady=4, font=("TkDefaultFont", 9))
FOCUS = Density("focus", row_height=36, padx=12, pady=7, font=("TkDefaultFont", 10))

DENSITIES = {density.name: density for density in (SCAN, READ, FOCUS)}


def density(name: str) -> Density:
    """Return one named density, refusing silent fallback to the wrong surface type."""
    try:
        return DENSITIES[str(name).lower()]
    except KeyError as exc:
        raise KeyError(f"unknown density {name!r}") from exc


__all__ = ["DENSITIES", "FOCUS", "READ", "SCAN", "Density", "density"]
