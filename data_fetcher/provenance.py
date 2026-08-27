"""Read-only provenance view over existing DataFieldFetcher metadata."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

from .data_field_fetcher import DataFieldFetcher


@dataclass(frozen=True)
class DatasetProvenance:
    dataset: str
    field_id: str
    available_at: str | None
    effective_at: str | None
    revised_at: str | None
    is_revised: bool | None
    point_in_time: bool | None
    survivorship_free: bool | None
    universe_construction: str | None
    source_version: str | None
    raw_metadata: dict[str, Any]

    @property
    def has_assessable_evidence(self) -> bool:
        return any(
            value is not None
            for value in (
                self.available_at,
                self.effective_at,
                self.revised_at,
                self.is_revised,
                self.point_in_time,
                self.survivorship_free,
                self.universe_construction,
            )
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class DataFieldProvenanceCatalog:
    """Extract explicit provenance fields without guessing missing metadata."""

    def __init__(self, fetcher: DataFieldFetcher) -> None:
        self.fetcher = fetcher

    def for_datasets(
        self, *, region: str, datasets: list[str]
    ) -> tuple[DatasetProvenance, ...]:
        results: list[DatasetProvenance] = []
        for dataset in datasets:
            for field in self.fetcher.get_fields_by_dataset(region, dataset):
                results.append(self._extract(dataset, field))
        return tuple(results)

    @staticmethod
    def _extract(dataset: str, field: dict[str, Any]) -> DatasetProvenance:
        return DatasetProvenance(
            dataset=dataset,
            field_id=str(field.get("id", "")),
            available_at=_first_string(
                field, "availableAt", "availabilityDate", "publishedAt"
            ),
            effective_at=_first_string(field, "effectiveAt", "effectiveDate"),
            revised_at=_first_string(field, "revisedAt", "lastRevisedAt"),
            is_revised=_first_bool(field, "isRevised"),
            point_in_time=_first_bool(field, "pointInTime", "isPointInTime"),
            survivorship_free=_first_bool(field, "survivorshipFree", "isSurvivorshipFree"),
            universe_construction=_first_string(field, "universeConstruction"),
            source_version=_first_string(field, "sourceVersion", "version"),
            raw_metadata=dict(field),
        )


def _first_string(value: dict[str, Any], *keys: str) -> str | None:
    for key in keys:
        item = value.get(key)
        if isinstance(item, str) and item.strip():
            return item.strip()
    return None


def _first_bool(value: dict[str, Any], *keys: str) -> bool | None:
    for key in keys:
        item = value.get(key)
        if isinstance(item, bool):
            return item
    return None
