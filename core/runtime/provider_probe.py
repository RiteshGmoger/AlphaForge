"""One bounded request per configured link, classified — the check a human runs before a run.

`--show-providers` answers "did my gateways resolve", which is a question about a file. This
module answers the different question the operator actually has: *does this link answer, and if
it does not, whose fault is it.* Live evidence is why it exists as code rather than as a shell
one-liner. A hand-rolled smoke test against four gateways produced, in one sitting:

* a gateway that answered `200` for `claude-opus-5-thinking` and returned `claude-opus-5` —
  a **substitution**, which a report that echoes the requested name would record as the
  requested model confirmed working;
* a gateway that answered `401 unauthorized client detected` for all five of its models, which
  says nothing whatsoever about those five models;
* a gateway that answered `402 Budget pool quota has been exhausted`, which says nothing about
  its models either and is over when someone tops up a balance;
* a gateway that answered `503` with "No available channel for model …", which is one model
  declined and not an outage;
* two models that answered `200` with an **empty** completion, which is not a working model.

So the report never says "working". It says what happened, at whose layer, and — when the
gateway substituted a model — which model actually answered. Anything it did not measure says
:data:`NOT_MEASURED` rather than guessing, for the same reason `Metrics` leaves a figure
`NOT_EVALUATED`.

Three deliberate absences. There is no second HTTP client: the links are built by
`model_chain._default_client`, the same function the chain uses, so the auth, the timeout and
the one-attempt-per-link rule are the ones a real run gets. There is no breaker and no
credential pool: a diagnostic that cooled keys would change the state it was called to measure,
and a diagnostic that honoured a cooldown would report "cooling down" where it was asked for a
measurement. And there is no concurrency — one link at a time, because a probe that opened
twelve sockets at a rate-limited gateway would be the retry storm this codebase keeps refusing
to build.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, replace
from typing import Any, Callable, Sequence
from urllib.parse import urlparse

import requests

from ..evidence.redaction import scrub
from ..model_chain import (
    IN_WALK_ACCOUNT_STOP,
    LinkOutcome,
    ModelEndpoint,
    account_key,
    classify_failure,
    status_of,
)

__all__ = [
    "NOT_MEASURED",
    "PROBE_MAX_TOKENS",
    "PROBE_PROMPT",
    "PROBE_TIMEOUT_SECONDS",
    "LinkProbe",
    "probe_chain",
    "probe_link",
    "probe_summary",
]

#: The absence of a measurement, never a verdict about a model. A link on an account that has
#: already answered `402` is not broken and is not working: nobody asked it anything.
NOT_MEASURED = "NOT_MEASURED"

#: The smallest question that still needs a model to answer it. Deliberately not JSON: asking
#: for `response_format=json_object` would fail on gateways that do not implement it, and a
#: probe that reports a gateway's missing feature as a dead model has measured the wrong thing.
PROBE_PROMPT = "Reply with the single word OK."

#: A ceiling, not a spend. `DeepSeekChatClient` floors it at `min_max_tokens` (1500 by default)
#: and that floor is load-bearing here: a reasoning model spends part of its budget before it
#: emits any content, so a genuinely tight ceiling comes back as `finish_reason=length` — which
#: this module would then have to classify as a failure of a model that was answering fine.
PROBE_MAX_TOKENS = 64

#: Shorter than `DEFAULT_LINK_TIMEOUT_SECONDS`, because a human is watching this one run and a
#: link that needs more than half a minute to say "OK" has told us what we came to find out.
PROBE_TIMEOUT_SECONDS = 30.0


@dataclass(frozen=True)
class LinkProbe:
    """What one link did when it was asked one question.

    ``account`` is the name of the environment variable the credential came from — a name, never
    the key and never a hash of one, which is also what makes it printable next to the answer.

    ``served_model`` is empty unless the gateway named a model in its reply. When it differs from
    :attr:`model`, the requested model was **not** the one that answered.
    """

    gateway: str
    model: str
    account: str
    outcome: str
    status: int | None = None
    served_model: str = ""
    reply_chars: int = 0
    elapsed_seconds: float = 0.0
    detail: str = ""
    note: str = ""

    @property
    def answered(self) -> bool:
        """Did a model actually answer? The only claim this module is willing to make."""
        return self.outcome == LinkOutcome.SUCCESS.value

    @property
    def substituted(self) -> bool:
        """Did the gateway serve a different model than the one asked for?"""
        return bool(self.served_model) and self.served_model != self.model

    def line(self) -> str:
        """One printable row. Contains no key, no URL and no response body."""
        head = f"{self.gateway}/{self.model} [{self.account}]"
        parts = [f"{self.outcome}"]
        if self.status is not None:
            parts.append(f"http={self.status}")
        if self.outcome != NOT_MEASURED:
            parts.append(f"{self.elapsed_seconds:.1f}s")
        if self.answered:
            parts.append(f"reply={self.reply_chars}ch")
        if self.substituted:
            parts.append(f"served={self.served_model}")
        if self.detail:
            parts.append(f"— {self.detail}")
        if self.note:
            parts.append(f"({self.note})")
        return f"{head}: " + "  ".join(parts)


def _account_label(endpoint: Any) -> str:
    tag = str(getattr(endpoint, "credential_tag", "") or "")
    return tag or "primary"


def _base_url_note(base_url: str) -> str:
    """A note about the *configuration*, when the address cannot be what the client will use.

    `DeepSeekChatClient` posts to ``{base_url}/chat/completions``, so a base URL with no path
    segment at all resolves to ``https://host/chat/completions`` — which is not where any
    OpenAI-compatible gateway listens. This is stated rather than corrected: guessing ``/v1``
    onto an operator's declared address would be this module editing a configuration it was
    asked to report on. The URL itself is never printed (§19 rule 6).
    """
    try:
        path = urlparse(str(base_url or "")).path.strip("/")
    except Exception:  # noqa: BLE001 - an unparseable address is reported by the request itself
        return ""
    if path:
        return ""
    return "base URL has no path segment; OpenAI-compatible gateways usually need one, e.g. /v1"


def _detail(failure: BaseException, endpoint: Any) -> str:
    """One printable line about a failure, with the gateway's address taken back out.

    `redaction.scrub` is the shared scrubber and it does the load-bearing work: it drops a URL,
    a query string, anything credential-shaped, and truncates. What it does not catch is a bare
    *hostname*, because a hostname is not a URL — and `requests` volunteers one in the message
    every timeout carries: ``HTTPSConnectionPool(host='api.example.cn', port=443)``. §19 rule 6
    is that a gateway is a name, so the host is replaced by the name this module already prints
    beside it. Replaced rather than regexed away: the substitution is exact because the endpoint
    being probed is the one whose address this is.
    """
    text = scrub(f"{type(failure).__name__}: {failure}")
    host = ""
    try:
        host = urlparse(str(getattr(endpoint, "base_url", "") or "")).hostname or ""
    except Exception:  # noqa: BLE001 - an unparseable address leaves the scrubbed text as it is
        host = ""
    label = str(getattr(endpoint, "provider", "") or "gateway")
    return text.replace(host, label) if host else text


def probe_link(
    endpoint: ModelEndpoint,
    *,
    client_factory: Callable[..., Any] | None = None,
    session: Any = None,
    timeout: float = PROBE_TIMEOUT_SECONDS,
    prompt: str = PROBE_PROMPT,
    max_tokens: int = PROBE_MAX_TOKENS,
    clock: Callable[[], float] = time.monotonic,
) -> LinkProbe:
    """Ask one link one question and classify what came back. Never raises for a link failure.

    An unconfigured link is reported without a request being made: there is no credential to
    present, and presenting none would produce a `401` that reads as a rejection rather than as
    the missing configuration it is.
    """
    account = _account_label(endpoint)
    note = _base_url_note(getattr(endpoint, "base_url", ""))
    if not getattr(endpoint, "api_key", None):
        return LinkProbe(
            gateway=endpoint.provider,
            model=endpoint.model,
            account=account,
            outcome=NOT_MEASURED,
            detail="no credential configured for this link, so nothing was asked",
            note=note,
        )

    from ..model_chain import _default_client

    build = client_factory or _default_client
    client = build(replace(endpoint, timeout=float(timeout)), session, None)
    started = clock()
    try:
        answer = client.complete(
            system_prompt=prompt,
            user_prompt=prompt,
            temperature=0.0,
            max_tokens=max_tokens,
            json_response=False,
        )
    except BaseException as failure:  # noqa: BLE001 - every failure is a result here
        outcome = classify_failure(failure)
        return LinkProbe(
            gateway=endpoint.provider,
            model=endpoint.model,
            account=account,
            outcome=(outcome or LinkOutcome.UNCLASSIFIED).value,
            status=status_of(failure),
            served_model=str(getattr(client, "last_served_model", "") or ""),
            elapsed_seconds=round(clock() - started, 3),
            detail=_detail(failure, endpoint),
            note=note,
        )
    text = answer if isinstance(answer, str) else ""
    return LinkProbe(
        gateway=endpoint.provider,
        model=endpoint.model,
        account=account,
        outcome=LinkOutcome.SUCCESS.value,
        status=200,
        served_model=str(getattr(client, "last_served_model", "") or ""),
        reply_chars=len(text.strip()),
        elapsed_seconds=round(clock() - started, 3),
        detail="",
        note=note,
    )


def probe_chain(
    endpoints: Sequence[ModelEndpoint],
    *,
    client_factory: Callable[..., Any] | None = None,
    session: Any = None,
    timeout: float = PROBE_TIMEOUT_SECONDS,
    clock: Callable[[], float] = time.monotonic,
) -> tuple[LinkProbe, ...]:
    """Probe every link in escalation order, one at a time.

    The one thing that is *not* measured is a model on an account that has already answered
    `402`: a balance is not per-model, so the remaining links there would each spend a request
    to be told the same thing. They are reported as :data:`NOT_MEASURED` with the reason, which
    is the honest shape — the same rule, and the same set, the chain itself uses
    (:data:`model_chain.IN_WALK_ACCOUNT_STOP`).

    A `401` is *not* in that set. Gateways do scope entitlement per model, so every model gets
    its own attempt; what a `401` must never do is turn into a verdict about the model, and it
    does not — it is reported as `AUTH_REJECTED`, at the account.
    """
    shared = session if session is not None else requests.Session()
    stopped: dict[str, str] = {}
    results: list[LinkProbe] = []
    for endpoint in endpoints:
        account = account_key(endpoint)
        if account in stopped:
            results.append(
                LinkProbe(
                    gateway=endpoint.provider,
                    model=endpoint.model,
                    account=_account_label(endpoint),
                    outcome=NOT_MEASURED,
                    detail=(
                        f"not asked: this account already answered {stopped[account]}, which is "
                        "a fact about the account and not about this model"
                    ),
                    note=_base_url_note(getattr(endpoint, "base_url", "")),
                )
            )
            continue
        probe = probe_link(
            endpoint,
            client_factory=client_factory,
            session=shared,
            timeout=timeout,
            clock=clock,
        )
        results.append(probe)
        if probe.outcome in {outcome.value for outcome in IN_WALK_ACCOUNT_STOP}:
            stopped[account] = probe.outcome
    return tuple(results)


def probe_summary(probes: Sequence[LinkProbe]) -> dict[str, Any]:
    """Counts and the two facts a reader needs before drawing a conclusion.

    ``answered`` counts links a model actually replied on. It is not called "working": a reply
    that arrived from a substituted model is counted here *and* listed in ``substituted``, and
    conflating those two is exactly how a health report starts fabricating capability.
    """
    by_outcome: dict[str, int] = {}
    for probe in probes:
        by_outcome[probe.outcome] = by_outcome.get(probe.outcome, 0) + 1
    return {
        "links": len(probes),
        "answered": sum(1 for probe in probes if probe.answered),
        "by_outcome": dict(sorted(by_outcome.items())),
        "substituted": tuple(
            f"{probe.gateway}/{probe.model} served {probe.served_model}"
            for probe in probes
            if probe.substituted
        ),
        "accounts_rejected": tuple(
            sorted(
                {
                    f"{probe.gateway}[{probe.account}]"
                    for probe in probes
                    if probe.outcome
                    in {LinkOutcome.AUTH_REJECTED.value, LinkOutcome.QUOTA_EXHAUSTED.value}
                }
            )
        ),
    }
