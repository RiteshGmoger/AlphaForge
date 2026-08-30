"""Turning a platform response into a resource decision (§6.7, §9.6, §20).

Pure. Takes a :class:`~core.simulation.contracts.PlatformResponse` — which has already been
reduced to identifiers and wrapped text, with no body, headers, or URL (S-8) — and returns
one of five :class:`~core.simulation.contracts.Classification` values.

**The default arm is `UNKNOWN`, and that is the whole design.** Every other default is
unsafe in a specific way: `RETRYABLE` retries work that may already have succeeded, and
`VALIDATION` releases a reservation for work that may exist. Only `UNKNOWN` can be wrong
without creating a duplicate alpha, and a duplicate alpha cannot be deleted — it
permanently pollutes the account's correlation structure. So the classifier is written as a
list of *recognitions*, and anything unrecognised falls through to the end.

This asymmetry costs throughput. A wrongly-held reservation wastes some capacity for a
while; §20.1 accepts that trade explicitly, and names the one exception: a **definitive
negative** — a `400`, or a `404` on a `progress_url` we actually hold — is the platform
stating that nothing exists, and holding resources against a proven negative is just waste.

Resource-error detection is a message match (F-2, U-12) against phrases that live in B1.
An *unmatched* message is `UNKNOWN`, never `RESOURCE`: mis-detecting one shrinks a batch
whose size was never the problem, and the real cause goes unrecorded. Every verdict
therefore also reports what it matched on, via :func:`explain`, so the classification input
is recoverable from the row rather than reconstructed by guesswork.
"""

from __future__ import annotations

from typing import Any, Mapping

from ..worldquant.capability_profile import RESOURCE_ERROR_PHRASES
from . import status_map
from .contracts import Classification, PlatformResponse
from .errors import UnknownStatus

#: `429` is deliberately absent from every set below. It is not a validation failure, not a
#: resource failure, and not an unknown: it is the platform asking us to wait, and §21 gives
#: it its own row — coordinated backoff, resources held, same `idempotency_key`.
RATE_LIMITED_STATUS = 429

#: A definitive negative from the platform (§20.1). `400` says the request was wrong, so
#: nothing was created. `404` is only definitive on a `progress_url` **we hold** — see
#: :func:`classify_poll_404`, which is a separate function because the distinction is not
#: visible in the status code alone.
DEFINITIVE_NEGATIVE_STATUSES: tuple[int, ...] = (400, 404, 422)

#: A definitive *refusal* that is not about the request's content: authentication and
#: authorization. §19 is explicit that B7 never authenticates and never refreshes a session,
#: so a `401`/`403` becomes a hold surfaced to the operator rather than a retry loop against
#: a credential B7 does not have.
AUTH_STATUSES: tuple[int, ...] = (401, 403)


def classify(response: PlatformResponse) -> Classification:
    """Classify a submission or read response. Never raises; `UNKNOWN` is the fallback.

    Order matters. Transport failures are checked first because they carry no HTTP status at
    all and a `None` status compared against a number is how "we never heard back" becomes
    "the platform said nothing was wrong". Then rate limiting, then the definitive
    negatives, then resource errors — which are `400`-shaped and would otherwise be
    swallowed by the validation arm — and only then the 5xx band.
    """
    if response.transport != "OK":
        # F-6: a timeout is not a failure. We do not know whether the request landed, and
        # the honest name for that is UNKNOWN.
        return Classification.UNKNOWN

    status = response.http_status

    if status == RATE_LIMITED_STATUS:
        return Classification.RETRYABLE

    if status is not None and status in AUTH_STATUSES:
        # Not VALIDATION: nothing about the batch was wrong, and releasing its reservation
        # on an expired session would throw away work that is still perfectly submittable.
        return Classification.RETRYABLE

    if is_resource_error(response):
        return Classification.RESOURCE

    if status is not None and status in DEFINITIVE_NEGATIVE_STATUSES:
        return Classification.VALIDATION

    if status is not None and 500 <= status < 600:
        # F-5: the request may have landed. Hold, journal UNKNOWN, quarantine.
        return Classification.UNKNOWN

    if status is not None and 200 <= status < 300:
        return _classify_success(response)

    return Classification.UNKNOWN


def _classify_success(response: PlatformResponse) -> Classification:
    """A 2xx: either a platform status we recognise, or news.

    A 2xx with **no** platform status is `UNKNOWN` rather than "accepted": F-9 is exactly
    this case (a `201` with no `Location`), and something may exist that we cannot address.
    """
    raw = response.platform_status
    if raw is None:
        return Classification.UNKNOWN
    try:
        mapped = status_map.map_status(raw)
    except UnknownStatus:
        # F-13 in classification form. The raise belongs to `map_status`; here the ninth
        # status becomes an UNKNOWN so the caller quarantines and a human reads it.
        return Classification.UNKNOWN
    if status_map.is_terminal(mapped):
        return Classification.TERMINAL
    return Classification.RETRYABLE


def is_resource_error(response: PlatformResponse) -> bool:
    """Whether the platform said it lacked resources for this batch (F-2, U-12).

    Matches against `RESOURCE_ERROR_PHRASES` from B1 — case-insensitively and by substring,
    because the phrase arrives inside a longer sentence and inside B1's untrusted-text
    fence. Both the wrapped message and an explicit `reason_code` are searched, so a caller
    that already resolved the platform's own error code does not have to re-supply prose.

    Returns `False` on anything unmatched. That `False` is what makes an unrecognised
    failure `UNKNOWN` instead of a shrink, per U-12's required behaviour.
    """
    haystack = " ".join(
        str(part).lower()
        for part in (response.message_wrapped, response.reason_code, _body_text(response.body_shape))
        if part
    )
    return any(phrase.lower() in haystack for phrase in RESOURCE_ERROR_PHRASES)


def _body_text(body: Mapping[str, Any]) -> str:
    """The scalar leaves of an already-scrubbed body shape, flattened for matching.

    Bounded to the top two levels on purpose: the resource phrase appears in a message
    field, not nested six deep, and an unbounded walk over platform-shaped data on the
    classification path is a denial of service against the classifier.
    """
    parts: list[str] = []
    for value in (body or {}).values():
        if isinstance(value, Mapping):
            parts.extend(str(item) for item in value.values() if not isinstance(item, (Mapping, list)))
        elif not isinstance(value, list):
            parts.append(str(value))
    return " ".join(parts)


def classify_poll_404(*, progress_url_held: bool) -> Classification:
    """A `404` while polling (F-10) — definitive only if we hold the `progress_url`.

    Holding the url means the platform gave it to us, which means the simulation existed at
    some point and is now reported absent. That is the platform saying nothing was created,
    and it is one of the two eager conclusions §20.1 permits.

    Without the url we are asking about an id we may have derived, and a `404` then says
    only that *this lookup* found nothing — which is not the same fact and is not enough to
    release quota against.
    """
    return Classification.VALIDATION if progress_url_held else Classification.UNKNOWN


def classify_status(raw: str) -> Classification:
    """Classify a *status string* from a poll, rather than a whole response.

    `FAIL` and `TIMEOUT` are terminal here. U-11 records that whether they are retryable is
    partly inferred, and the resolution is that retry policy is configuration applied by the
    caller — not something this function decides — so an unclassifiable `FAIL` stays
    `TERMINAL` and any *retry* of it is a separate, recorded decision.
    """
    try:
        mapped = status_map.map_status(raw)
    except UnknownStatus:
        return Classification.UNKNOWN
    return Classification.TERMINAL if status_map.is_terminal(mapped) else Classification.RETRYABLE


def explain(response: PlatformResponse) -> dict[str, Any]:
    """The classification input, recorded next to the verdict (U-12's second half).

    Credential-free by construction: it reports the http status, the platform status, the
    transport outcome, and *whether* a resource phrase matched — never the message text
    itself, which is platform prose and belongs in the wrapped field on the row rather than
    duplicated into a classification record.
    """
    return {
        "http_status": response.http_status,
        "platform_status": response.platform_status,
        "transport": response.transport,
        "resource_phrase_matched": is_resource_error(response),
        "retry_after_present": response.retry_after_seconds is not None,
        "reason_code": response.reason_code,
        "classification": classify(response).value,
    }
