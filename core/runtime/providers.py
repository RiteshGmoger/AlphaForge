"""The configured model chain, with B8's credential pool wrapped around each link.

An advisory seat asks for a chain; this module is what hands it one. Between the two sits
§10.1's key pool, because the alternative is the retry storm PHASE 6 forbids: a chain that
meets a 429 and immediately re-presents the same credential turns one throttled key into a
loop, and eight workers doing it independently turn it into a ban.

Three things are deliberately *not* here.

There is no second LLM client. `core/model_chain.py` already owns endpoint resolution,
escalation order, the per-link timeout and the request budget, and `core/llm_client.py` owns
the HTTP. What this module adds is accounting: which credential was used, what happened to
it, and whether this gateway is currently serving anyone.

There is no key value anywhere. `select_key` returns a `KeyHandle` — a gateway, a model and
six hex characters — and §19 rule 9 keeps B8 out of the environment entirely, so the chain
resolves the credential and B8 only ever sees `fp6` of it. Nothing in this module logs, stores
or returns an `api_key`, and :func:`link_description` is what a status panel is given instead.

There is no retry. A refusal cools *that key only* (§10.1 rule 3) and offers a jittered wait to
the one shared backoff row (§10.4); the chain's own bounded escalation then tries the next
*provider*, which is a different axis and already implemented. Cooling every key on one key's
403 is what makes an endpoint declare itself dead on the evidence of a single throttled
credential, and `cool_down` has no gateway-wide sibling for exactly that reason.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Callable, Mapping

from ..b8_hash import fp6
from ..security.contracts import CooldownReason, ModelEndpoint
from ..security.security_ledger import (
    clear_backoff,
    cool_down,
    open_backoff,
    pool_for,
    release_key,
    require_ready,
    select_key,
)

__all__ = [
    "COOLDOWN_FOR_STATUS",
    "PooledLink",
    "chain_factory_for",
    "cooldown_reason_for",
    "link_description",
    "pooled_client_factory",
    "retry_after_seconds",
]

#: The statuses §6.8's closed vocabulary has a word for. Anything else that escalates is a
#: transport fault, which is `TIMEOUT`; anything that does not escalate is the model's answer
#: being wrong rather than the credential being in trouble, and gets no cooldown at all —
#: taking a healthy key out of the pool because a model returned bad JSON is a self-inflicted
#: outage.
#:
#: `402` is here because a drained budget *is* a fact about the credential — the one credential
#: failure that used to fall through to `None` and be re-presented on the very next request.
COOLDOWN_FOR_STATUS: Mapping[int, CooldownReason] = {
    401: CooldownReason.HTTP401,
    402: CooldownReason.HTTP402,
    403: CooldownReason.HTTP403,
    429: CooldownReason.HTTP429,
}

#: Which classification each remaining reason follows from. `MODEL_UNAVAILABLE` and
#: `UNCLASSIFIED` are deliberately absent: a gateway declining one model — a 404, or the `503`
#: with "No available channel for model …" observed live — says nothing about the key, and
#: resting it there would take a working credential out of the pool over a routing decision.
_REASON_BY_OUTCOME: Mapping[str, CooldownReason] = {
    "SERVER_ERROR": CooldownReason.HTTP5XX,
    "NETWORK_TIMEOUT": CooldownReason.TIMEOUT,
}



def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _status_of(failure: BaseException) -> int | None:
    """The HTTP status a provider exception carries, or `None` if it carries none.

    Delegates to `model_chain.status_of` — the same place `model_chain.classify_failure` reads
    it — so the two agree about what kind of failure this was. A second way of deciding would
    eventually disagree with the escalation it is supposed to accompany.
    """
    from ..model_chain import status_of

    return status_of(failure)


def cooldown_reason_for(failure: BaseException) -> CooldownReason | None:
    """Why this key should rest, or `None` when the credential is not what went wrong.

    `None` is the important return. A `ValueError` from a parser, a refusal from a validator,
    a model answering prose where JSON was asked for — none of those are facts about a
    credential, and cooling on them removes a working key from the pool every time a model has
    a bad day. §6.8's vocabulary is closed for the same reason: a response body cannot arrive
    here even by accident.

    The decision is `model_chain.classify_failure`'s, not a second opinion about the same
    exception. That function reads the status the chain escalates on, so "was this the
    credential's fault" and "was this the model's fault" cannot answer differently — and a
    `503` that names a missing model reaches `MODEL_UNAVAILABLE` here, which cools nothing.
    """
    from ..model_chain import ACCOUNT_SCOPE_OUTCOMES, classify_failure

    outcome = classify_failure(failure)
    if outcome is None:
        return None
    if outcome in ACCOUNT_SCOPE_OUTCOMES:
        status = _status_of(failure)
        return COOLDOWN_FOR_STATUS.get(status) if status is not None else None
    return _REASON_BY_OUTCOME.get(outcome.value)



def retry_after_seconds(failure: BaseException) -> float | None:
    """The gateway's own ``Retry-After``, in seconds, or `None`.

    A header the gateway volunteered is a measurement, not a probe, so U-2's ban on measuring
    a limit does not reach it — and honouring it is strictly better than the table's figure,
    which is a default standing in for exactly this number. A malformed header is `None`
    rather than zero: "the gateway said nothing usable" must not read as "wait no time".
    """
    headers = getattr(getattr(failure, "response", None), "headers", None)
    if not headers:
        return None
    try:
        raw = headers.get("Retry-After")
    except Exception:  # noqa: BLE001 - a header mapping that will not be read is simply absent
        return None
    if raw is None:
        return None
    try:
        seconds = float(str(raw).strip())
    except (TypeError, ValueError):
        return None
    return seconds if seconds >= 0 else None


def link_description(endpoint: Any) -> dict[str, Any]:
    """One link, as a status panel and an event payload may see it.

    `configured` rather than the key, `fingerprint` rather than the key, and no ``base_url``.
    `ModelEndpoint.describe()` already omits the credential but keeps the address, and §19
    rule 6 is that a gateway is a *name*: an endpoint that carried its URL would put that URL
    in every line about a cooldown, and `redaction.URL_KEY_PARTS` drops URL-valued fields
    wholesale precisely because one of them once carried a key in a query string.
    """
    secret = getattr(endpoint, "api_key", None)
    return {
        "gateway": str(getattr(endpoint, "provider", "") or ""),
        "model": str(getattr(endpoint, "model", "") or ""),
        "configured": bool(secret),
        "fingerprint": fp6(secret) if secret else "",
    }


class PooledLink:
    """One link of the chain, with claim/cool/release around the single call it makes.

    Wraps the client `model_chain._default_client` builds rather than replacing it, so the auth,
    the HTTP, the usage writer and the shrinking per-link timeout stay where they are. The only
    thing added is the four ledger writes §9.10 names, and they are added *here* — at one link —
    because that is the only place the failing credential is known. A wrapper around
    `ChainedChatClient.complete` would see "every link failed" and have to guess which key to
    cool, and guessing wrong takes a healthy credential out of service.

    ``timeout`` is proxied because `ChainedChatClient._call` reads and writes it to fit the
    request budget. A wrapper that swallowed the attribute would silently disable that budget.
    """

    def __init__(
        self,
        client: Any,
        *,
        store: Any,
        endpoint: ModelEndpoint,
        fingerprint: str,
        clock: Callable[[], str] = _utc_now,
        worker: str = "runtime",
        on_event: Callable[[str, Mapping[str, Any]], None] | None = None,
    ) -> None:
        self.client = client
        self.store = store
        self.endpoint = endpoint
        self.fingerprint = str(fingerprint)
        self.clock = clock
        self.worker = str(worker)
        self.on_event = on_event

    # -- the attribute `ChainedChatClient._call` reads and restores -------------------------
    @property
    def timeout(self) -> Any:
        return getattr(self.client, "timeout", None)

    @timeout.setter
    def timeout(self, value: Any) -> None:
        self.client.timeout = value

    def __getattr__(self, name: str) -> Any:
        # Anything else the chain or a caller reads off a link — `model`, `provider_name`,
        # `usage_writer` — belongs to the wrapped client and is forwarded unchanged. `complete`
        # is *not* forwarded: it is defined below, so the pool is not something a caller can
        # step around by holding the link directly.
        if name == "client":  # pragma: no cover - only reachable before __init__ assigns it
            raise AttributeError(name)
        return getattr(self.client, name)

    def _emit(self, name: str, payload: Mapping[str, Any]) -> None:
        if self.on_event is None:
            return
        try:
            self.on_event(name, dict(payload))
        except Exception:  # noqa: BLE001 - an observer must not fail the request it observes
            pass

    def _register(self, now: str) -> None:
        """Put this credential in the pool if it is not already there, and only then.

        Observing unconditionally would be a bug with teeth: `observe_key`'s update clears
        ``cooldown_until`` and ``cooldown_reason`` for any row that is not `DISABLED`, so a
        cooling key observed at the top of the next call is a key returned to service the
        instant it was rested. The membership read is the whole guard, and E-54 — "a key added
        at runtime joins the pool" — is why it is a read per call rather than a registry built
        once at startup.
        """
        pool = pool_for(self.store, self.endpoint, now=now)
        if any(key.fingerprint == self.fingerprint for key in pool.keys):
            return
        self.store.observe_key(
            gateway=self.endpoint.gateway,
            model=self.endpoint.model,
            fingerprint=self.fingerprint,
            updated_at=now,
        )

    def complete(self, **options: Any) -> str:
        """One request, accounted for. Raises what the client raised, never something softer.

        The order is §21 rule 3, then §9.10, then the call: refuse while this gateway's shared
        wait stands, claim a key, ask. Checking the backoff *after* claiming would take a
        concurrency slot on a credential this worker is not allowed to use yet, and the slot is
        released by `release_key` in a `finally` — so a raise on the way in must happen before
        there is anything to release.

        Both refusals on the way in are allowed to propagate. `BackoffNotElapsed` and
        `PoolExhausted` reach `council_plan.run_seat`, which records the seat as `FAILED` with a
        scrubbed reason and lets the council return its nine outcomes; converting either into an
        empty answer here would present "no key was available" as "the model had nothing to say".
        """
        now = self.clock()
        require_ready(self.store, self.endpoint.scope, now=now)
        self._register(now)
        handle = select_key(self.store, self.endpoint, now=now)
        try:
            answer = self.client.complete(**options)
        except BaseException as failure:
            reason = cooldown_reason_for(failure)
            if reason is not None:
                self._refuse(reason, failure)
            raise
        else:
            # Only ever clears a wait this gateway is actually under; `False` means there was
            # none, which is the ordinary case and not a recovery worth announcing.
            clear_backoff(self.store, self.endpoint.scope, now=self.clock())
            return answer
        finally:
            release_key(self.store, handle, updated_at=self.clock())

    def _refuse(self, reason: CooldownReason, failure: BaseException) -> None:
        """Rest this one key and offer the gateway a wait. Never re-raises, never retries.

        Wrapped in its own try/except because it runs inside an `except` block: a store write
        that fails here must not replace the provider's exception with a bookkeeping one, or the
        seat's recorded reason becomes "sqlite3.OperationalError" and the 429 disappears.
        """
        seconds = retry_after_seconds(failure)
        try:
            receipt = cool_down(
                self.store,
                self.endpoint,
                self.fingerprint,
                reason,
                now=self.clock(),
                seconds=seconds,
            )
            wait = open_backoff(
                self.store,
                self.endpoint.scope,
                reason,
                now=self.clock(),
                worker=self.worker,
                retry_after_header=seconds,
            )
        except Exception as bookkeeping:  # noqa: BLE001 - reported, never raised over the cause
            self._emit(
                "PROVIDER_COOLDOWN_NOT_RECORDED",
                {
                    "gateway": self.endpoint.gateway,
                    "model": self.endpoint.model,
                    "fingerprint": self.fingerprint,
                    "reason": reason.value,
                    "error": type(bookkeeping).__name__,
                },
            )
            return
        self._emit(
            "PROVIDER_KEY_COOLED",
            {
                "gateway": self.endpoint.gateway,
                "model": self.endpoint.model,
                "fingerprint": self.fingerprint,
                "reason": reason.value,
                "disabled": bool(receipt.disabled),
                "applied": bool(receipt.applied),
                "retry_after": wait.retry_after,
                "wait_seconds": float(wait.seconds),
                "retry_after_header": seconds,
            },
        )


def pooled_client_factory(
    store: Any,
    *,
    clock: Callable[[], str] = _utc_now,
    worker: str = "runtime",
    on_event: Callable[[str, Mapping[str, Any]], None] | None = None,
    inner: Callable[..., Any] | None = None,
) -> Callable[..., Any]:
    """`ChainedChatClient`'s own ``client_factory``, returning pooled links.

    This is the seam, and it already existed: `ChainedChatClient.__init__` builds one client per
    endpoint through `client_factory(endpoint, session, usage_writer)` and calls it once per
    request. Wrapping there rather than around the chain is what makes the cooldown exact — the
    link that failed is the link that gets rested — and it means escalation, the request budget
    and the per-link timeout keep working untouched.

    An endpoint with no credential is returned unwrapped. There is nothing to fingerprint and
    nothing to claim, and `ChainedChatClient.available` already reports a chain of such links as
    unavailable, which `council_plan` turns into a disabled seat with a stated reason.
    """
    from ..model_chain import _default_client

    build = inner or _default_client

    def factory(endpoint: Any, session: Any, usage_writer: Any) -> Any:
        client = build(endpoint, session, usage_writer)
        secret = getattr(endpoint, "api_key", None)
        gateway = str(getattr(endpoint, "provider", "") or "")
        model = str(getattr(endpoint, "model", "") or "")
        if not secret or not gateway or not model:
            return client
        return PooledLink(
            client,
            store=store,
            endpoint=ModelEndpoint(gateway=gateway, model=model),
            fingerprint=fp6(secret),
            clock=clock,
            worker=worker,
            on_event=on_event,
        )

    return factory


def chain_factory_for(
    store: Any,
    *,
    config: Any = None,
    usage_writer: Any = None,
    env: Mapping[str, str] | None = None,
    clock: Callable[[], str] = _utc_now,
    worker: str = "runtime",
    on_event: Callable[[str, Mapping[str, Any]], None] | None = None,
) -> Callable[[], Any]:
    """The ``chain_factory`` `core.runtime.run` takes: a fresh pooled chain per call.

    Fresh per call and not shared, because `council_plan` gives each advisory seat its own chain
    and reads `last_endpoint` off it to record which model answered. One chain across three seats
    would have one `last_endpoint`, so whichever seat asked last would name the model on all
    three rows — an attribution error in the one field that says where an opinion came from.

    `load_project_env` runs first and is the only credential read in this module's call graph. It
    uses `os.environ.setdefault`, so a real shell environment wins over the file; the file is
    `generation_two/.env`, which is gitignored, and no value from it is returned, logged or
    stored here.

    Raising is a valid outcome and is what happens when nothing is configured: `build_chain`
    raises `ValueError` on an empty endpoint list, `_register_advisory` catches it, and the seat
    is disabled with a scrubbed reason instead of the council quietly running eight seats.
    """
    from ..model_chain import build_chain
    from ..provider_config import load_project_env

    load_project_env()

    def factory() -> Any:
        return build_chain(
            config,
            usage_writer=usage_writer,
            env=dict(env) if env else None,
            client_factory=pooled_client_factory(
                store, clock=clock, worker=worker, on_event=on_event
            ),
        )

    return factory
