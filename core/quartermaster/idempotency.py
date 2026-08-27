"""Deterministic full-configuration identities and cache helpers."""

from __future__ import annotations

from typing import Any, Iterable, Sequence

from ..contracts.identifiers import stable_hash


def config_hash(config: Any) -> str:
    return stable_hash(config)


def batch_hash(configs: Iterable[Any]) -> str:
    return stable_hash(list(configs))


def post_body(payloads: Sequence[Any]) -> Any:
    """The exact `POST /simulations` body: a bare object for one child, else an array.

    Shared by `reserve()` and `submit()` so the digest can never describe a body
    shape different from the one actually put on the wire.
    """
    items = list(payloads)
    return items[0] if len(items) == 1 else items


def request_digest(payloads: Sequence[Any]) -> str:
    """sha256 of the exact POST body (B3 §4).

    Distinct from `batch_hash` by construction: a single-child batch hashes the bare
    object here and the one-element array there, so the reservation key and the digest
    carry independent information and the reconciler can compare what we think we sent
    against what the platform shows.
    """
    return stable_hash(post_body(payloads))
