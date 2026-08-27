"""Read-only, content-addressed ingestion of verified WorldQuant knowledge."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

EXPECTED_KNOWLEDGE_FILES = (
    "INDEX.md", "alpha/lifecycle_and_correlation.md", "compliance/automation_rules.md",
    "data/catalogue_and_usage.md", "errors/is_status_ladder.md",
    "objectives/scoring_and_competitions.md", "operations/quota.md",
    "platform/api_surface.md", "platform/brainlabs_python.md", "platform/brainlabs_sdk.md",
    "settings/operator_and_setting_semantics.md", "simulation/lifecycle.md", "simulation/multisim.md",
)


@dataclass(frozen=True)
class KnowledgeFile:
    path: str
    sha256: str | None
    size: int
    section_titles: tuple[str, ...]
    status: str = "PRESENT"


@dataclass(frozen=True)
class KnowledgeBundle:
    version: str
    files: tuple[KnowledgeFile, ...]
    ingested_at: str


def _default_root() -> Path:
    return Path(__file__).resolve().parents[2] / "docs" / "worldquant_knowledge"


def build_knowledge_bundle(
    root: str | Path | None = None,
    *,
    expected_files: Iterable[str] = EXPECTED_KNOWLEDGE_FILES,
    ingested_at: datetime | None = None,
) -> KnowledgeBundle:
    base = Path(root) if root is not None else _default_root()
    files: list[KnowledgeFile] = []
    aggregate = hashlib.sha256()
    for relative in sorted(str(item).replace("\\", "/") for item in expected_files):
        path = base / relative
        if not path.is_file():
            item = KnowledgeFile(relative, None, 0, (), "MISSING")
        else:
            content = path.read_bytes()
            digest = hashlib.sha256(content).hexdigest()
            text = content.decode("utf-8", errors="replace")
            titles = tuple(match.group(1).strip() for match in re.finditer(r"^#{1,6}\s+(.+)$", text, re.MULTILINE))
            item = KnowledgeFile(relative, digest, len(content), titles)
        files.append(item)
        aggregate.update(f"{item.path}\0{item.status}\0{item.sha256 or 'MISSING'}\0{item.size}\n".encode("utf-8"))
    when = ingested_at or datetime.now(timezone.utc)
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return KnowledgeBundle(aggregate.hexdigest(), tuple(files), when.astimezone(timezone.utc).isoformat())


load_knowledge_bundle = build_knowledge_bundle
