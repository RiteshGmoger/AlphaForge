"""8.4 deterministic academic paper/PDF ingestion and seed extraction.

This module extracts candidate research seeds and provenance. It does not
evaluate papers, validate factors, generate expressions, or claim causality.
Seeds retain short exact source excerpts so paraphrasing cannot silently add
meaning. Any downstream paraphrase must remain a separate, explicitly labeled
operation.
"""
from __future__ import annotations

import hashlib
import io
import re
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Optional

import pdfplumber


_TOPIC_TERMS = frozenset({
    "factor", "return", "returns", "predict", "predicts", "premium", "momentum",
    "value", "quality", "liquidity", "volatility", "risk", "anomaly", "cross-section",
    "portfolio", "asset pricing", "expected", "equity", "bond", "market",
})
_SIGNAL_TERMS = frozenset({"we find", "we show", "results", "evidence", "associated", "significant", "forecast"})


@dataclass(frozen=True)
class PaperDocument:
    source_id: str
    source_path: Optional[str]
    title: str
    authors: tuple[str, ...]
    page_count: int
    content_digest: str
    extracted_at: str
    extraction_method: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class PaperSeed:
    seed_id: str
    source_id: str
    page: int
    location: str
    seed_text: str
    source_excerpt: str
    topic_terms: tuple[str, ...]
    provenance: str
    paraphrase_status: str = "EXTRACTED_VERBATIM"
    evaluation_status: str = "NOT_EVALUATED"
    limitations: tuple[str, ...] = (
        "Extracted from source text; not a validated factor or causal claim.",
        "Topical relevance is lexical screening, not semantic proof.",
    )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
    def to_researcher_input(self) -> dict[str, Any]:
        """Return a seed packet for Researcher 2.11, not an evaluated Hypothesis."""
        return {"seed_id": self.seed_id, "hypothesis_text": self.seed_text, "source": self.provenance, "evidence_reference": self.source_excerpt, "topic_terms": list(self.topic_terms), "evaluation_status": self.evaluation_status, "lineage_type": "NEW"}


@dataclass(frozen=True)
class PaperIngestionResult:
    status: str
    document: Optional[PaperDocument]
    seeds: tuple[PaperSeed, ...]
    warnings: tuple[str, ...] = ()
    errors: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class PaperIngestor:
    """Read PDFs/text and emit provenance-preserving research seeds."""

    def __init__(self, *, max_seeds: int = 20, max_excerpt_chars: int = 500,
                 min_sentence_chars: int = 35) -> None:
        if max_seeds <= 0 or max_excerpt_chars <= 0 or min_sentence_chars <= 0:
            raise ValueError("seed and sentence limits must be positive")
        self.max_seeds = max_seeds
        self.max_excerpt_chars = max_excerpt_chars
        self.min_sentence_chars = min_sentence_chars

    def ingest_file(self, path: str | Path, *, extracted_at: Optional[datetime] = None) -> PaperIngestionResult:
        source = Path(path)
        try:
            raw = source.read_bytes()
        except OSError as exc:
            return PaperIngestionResult("FAILED", None, (), errors=(f"unable to read source: {exc}",))
        return self.ingest_bytes(raw, source_path=str(source), extracted_at=extracted_at)

    def ingest_bytes(self, raw: bytes, *, source_path: Optional[str] = None,
                     extracted_at: Optional[datetime] = None) -> PaperIngestionResult:
        if not isinstance(raw, (bytes, bytearray)) or not raw:
            return PaperIngestionResult("FAILED", None, (), errors=("source is empty",))
        digest = hashlib.sha256(bytes(raw)).hexdigest()
        suffix = Path(source_path or "source.pdf").suffix.lower()
        try:
            pages, title, authors, method = self._extract(bytes(raw), suffix)
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            return PaperIngestionResult("FAILED", None, (), errors=(f"extraction failed: {type(exc).__name__}: {exc}",))
        timestamp = _iso(extracted_at or datetime.now(timezone.utc))
        document = PaperDocument("paper:" + digest[:20], source_path, title, authors, len(pages), digest, timestamp, method)
        seeds = self._seeds(document, pages)
        warnings = () if seeds else ("No research-oriented sentences met the topical extraction threshold.",)
        return PaperIngestionResult("INGESTED" if seeds else "INGESTED_NO_SEEDS", document, tuple(seeds), warnings=warnings)

    def ingest_text(self, text: str, *, source_path: Optional[str] = None,
                    extracted_at: Optional[datetime] = None) -> PaperIngestionResult:
        if not isinstance(text, str):
            raise TypeError("text must be a string")
        return self.ingest_bytes(text.encode("utf-8"), source_path=source_path or "source.txt", extracted_at=extracted_at)

    def _extract(self, raw: bytes, suffix: str) -> tuple[list[str], str, tuple[str, ...], str]:
        if suffix == ".pdf" or raw.startswith(b"%PDF"):
            pages: list[str] = []
            with pdfplumber.open(io.BytesIO(raw)) as pdf:
                metadata = pdf.metadata or {}
                for page in pdf.pages:
                    pages.append((page.extract_text() or "").strip())
                title = _clean_metadata(metadata.get("Title")) or _first_line(pages)
                authors = _authors(metadata.get("Author"))
            return pages, title, authors, "pdfplumber:text"
        text = raw.decode("utf-8")
        pages = [text]
        return pages, _first_line(pages), (), "utf-8:text"

    def _seeds(self, document: PaperDocument, pages: Iterable[str]) -> list[PaperSeed]:
        candidates: list[tuple[int, int, str, tuple[str, ...], int]] = []
        for page_no, page_text in enumerate(pages, 1):
            for index, sentence in enumerate(_sentences(page_text)):
                normalized = " ".join(sentence.split())
                if len(normalized) < self.min_sentence_chars:
                    continue
                lower = normalized.lower()
                terms = tuple(sorted({term for term in _TOPIC_TERMS if term in lower}))
                signal_count = sum(signal in lower for signal in _SIGNAL_TERMS)
                score = len(terms) * 2 + signal_count
                if not terms or score < 2:
                    continue
                candidates.append((score, page_no, normalized, terms, index))
        candidates.sort(key=lambda item: (-item[0], item[1], item[4], item[2]))
        seeds: list[PaperSeed] = []
        seen: set[str] = set()
        for _, page, sentence, terms, index in candidates:
            excerpt = sentence[: self.max_excerpt_chars].rstrip()
            identity = hashlib.sha256((document.source_id + "|" + excerpt.lower()).encode()).hexdigest()[:20]
            if identity in seen:
                continue
            seen.add(identity)
            seeds.append(PaperSeed(
                seed_id="paper-seed:" + identity,
                source_id=document.source_id,
                page=page,
                location=f"page {page}, sentence {index + 1}",
                seed_text=excerpt,
                source_excerpt=excerpt,
                topic_terms=terms,
                provenance=f"{document.source_id}#page={page}",
            ))
            if len(seeds) >= self.max_seeds:
                break
        return seeds


def _sentences(text: str) -> list[str]:
    text = re.sub(r"-\s*\n", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    return [item.strip() for item in re.split(r"(?<=[.!?])\s+", text) if item.strip()]


def _first_line(pages: Iterable[str]) -> str:
    for page in pages:
        for line in page.splitlines():
            line = " ".join(line.split())
            if line:
                return line[:300]
    return "Untitled paper"


def _clean_metadata(value: Any) -> str:
    return " ".join(value.split())[:300] if isinstance(value, str) and value.strip() else ""


def _authors(value: Any) -> tuple[str, ...]:
    cleaned = _clean_metadata(value)
    return tuple(item.strip() for item in re.split(r"[,;]", cleaned) if item.strip())


def _iso(value: datetime) -> str:
    if value.tzinfo is None:
        raise ValueError("timestamps must be timezone-aware")
    return value.astimezone(timezone.utc).isoformat()
