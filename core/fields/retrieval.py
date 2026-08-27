"""Ranked retrieval over the reduced set — pure given a seed (§3.1).

Stage 6 runs on a few thousand fields, not 87k, and its only job is to order them against
the hypothesis text so the one model call sees the most plausible candidates. Three
properties make it replayable:

* **No network, no clock, no store.** The ranking is a function of the fields, the text
  and the seed.
* **Total order.** Ties are broken by ``(-score, tiebreak, field_id)`` where ``tiebreak``
  is derived from the seed and the id, so an equal-scoring pair orders the same way on
  every replay instead of inheriting dict order.
* **No usage boost.** ``SmartSearchEngine._calculate_usage_boost`` raises a field's score
  with its ``userCount``/``alphaCount``, which for B6 is backwards: a high ``alphaCount``
  means the field is *crowded* (``8.md``), and boosting it would rank the most-mined
  fields first. It also reads missing metadata as ``0``, and B6 never defaults a metadata
  value. So the default scorer here is lexical only.

``smart_search.py`` is deliberately **not modified**. A caller who wants its behaviour
passes an adapter as ``scorer``; the engine's own logic stays exactly as it is for the code
that already depends on it.
"""
from __future__ import annotations

import re
from typing import Any, Callable, Sequence

from .contracts import DataFieldRecord, ScoredField
from .snapshot import text_hash

_TOKEN = re.compile(r"[a-z0-9]+")

#: Words that match everything and therefore rank nothing.
STOP_WORDS: frozenset[str] = frozenset({
    "a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "has", "in", "is",
    "it", "its", "of", "on", "or", "that", "the", "this", "to", "was", "were", "will",
    "with",
})


def tokenise(text: str) -> tuple[str, ...]:
    """Lower-cased alphanumeric tokens, stop words dropped, order preserved."""
    return tuple(
        token for token in _TOKEN.findall(str(text).lower()) if token not in STOP_WORDS
    )


def field_text(field: DataFieldRecord) -> str:
    """What stage 6 matches against.

    The description is the wrapped text, envelope included. That is intentional: the
    envelope is a fixed string, so it contributes the same constant to every field and
    changes no ordering, while stripping it would mean two different texts existed for one
    field — one for ranking and one for the model — and only one of them hashed.
    """
    parts = [
        field.field_id,
        field.description_wrapped.text,
        field.dataset,
        field.category or "",
        field.subcategory or "",
    ]
    return " ".join(str(part) for part in parts)


def lexical_score(field: DataFieldRecord, *, query: Sequence[str]) -> float:
    """Overlap between the hypothesis terms and the field's own text.

    A term is counted once however often it appears: a description that repeats "revenue"
    forty times is not forty times more relevant, and rewarding repetition is exactly the
    lever an injected description would pull.
    """
    if not query:
        return 0.0
    haystack = set(tokenise(field_text(field)))
    if not haystack:
        return 0.0
    matched = sum(1 for term in set(query) if term in haystack)
    return matched / float(len(set(query)))


def _tiebreak(field_id: str, seed: int) -> str:
    """A deterministic, seed-dependent tiebreaker.

    Hashing ``(seed, field_id)`` gives a stable order for equal scores that does not
    silently favour alphabetically-early ids, while remaining identical on replay because
    the seed is stored with the run.
    """
    return text_hash(f"{int(seed)}:{field_id}")


def rank(
    fields: Sequence[DataFieldRecord],
    *,
    hypothesis_text: str,
    seed: int = 0,
    scorer: Any | None = None,
) -> tuple[ScoredField, ...]:
    """Order the reduced set, best first, with a dense 1-based rank.

    ``scorer`` may be any object with ``score(field, query=...) -> float`` (or a plain
    callable) for callers who want a different ranking; a scorer that raises or returns a
    non-number is treated as a score of 0 rather than failing the run, because a ranking
    fault must not be able to destroy a funnel that has already spent requests.
    """
    query = tokenise(hypothesis_text)
    scored: list[tuple[float, str, str]] = []
    for field in fields:
        scored.append((
            _score_one(field, query=query, scorer=scorer),
            _tiebreak(field.field_id, seed),
            field.field_id,
        ))
    scored.sort(key=lambda row: (-row[0], row[1], row[2]))
    return tuple(
        ScoredField(field_id=row[2], score=row[0], rank=index)
        for index, row in enumerate(scored, start=1)
    )


def _score_one(field: DataFieldRecord, *, query: Sequence[str], scorer: Any | None) -> float:
    if scorer is None:
        return lexical_score(field, query=query)
    method: Callable[..., Any] | None = getattr(scorer, "score", None)
    if method is None and callable(scorer):
        method = scorer  # type: ignore[assignment]
    if method is None:
        return lexical_score(field, query=query)
    try:
        value = method(field, query=tuple(query))
        return float(value)
    except Exception:
        return 0.0


def top(
    fields: Sequence[DataFieldRecord], *, hypothesis_text: str, seed: int = 0, cutoff: int,
) -> tuple[str, ...]:
    """The ids stage 6 keeps, in rank order."""
    return tuple(
        item.field_id
        for item in rank(fields, hypothesis_text=hypothesis_text, seed=seed)[: max(0, int(cutoff))]
    )


__all__ = ["STOP_WORDS", "field_text", "lexical_score", "rank", "tokenise", "top"]
