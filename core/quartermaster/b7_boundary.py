"""The B3 side of B7's boundary: a narrow submission handle and a read-only gateway (S-3, S-4).

This module lives in `core/quartermaster/` rather than in `core/simulation/` for one reason: it
is the only object in the wiring that is *allowed* to hold a session and build a URL. B7 bans
both — S-1 forbids an HTTP library anywhere under `core/simulation/` or `core/evidence/`, and
S-4 forbids URL construction — so an adapter living on B7's side would have to break the rules
it exists to enforce. B7 declares two Protocols, `SubmissionHandle` (multisim_client.py:93) and
`PlatformGateway` (contracts.py:949); this file supplies both from the credentialed side.

    `B7SubmissionHandle`   the wide `Quartermaster` reduced to four methods, on `_client`
    `ReadOnlyGateway`      §29's four documented reads, each returning a `PlatformResponse`
    `release_sink`         §24 step 10's `(key, reason)` release, as a closure

What is deliberately absent: any method on either class that submits from a read path, any
parameter named `session`, `headers`, `token` or `auth`, and any return value carrying a URL.
`read_progress` takes a `progress_url` the platform gave us and B7 only ever stored — that is
the single URL crossing the boundary, and it crosses *inward*.

`assert_narrow` runs B7's own `refuse_session_shaped` against a handle, so the boundary is
checked by the module that defines the rule rather than by a second copy of it that could drift
away from it (SEC-03).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any
from urllib.parse import quote, urlsplit

from ..credential_manager import AuthInteractionRequired, raise_for_auth_interaction
from ..evidence.redaction import wrap_platform_text
from ..simulation.contracts import ErrorLocation, PlatformResponse
from ..simulation.errors import AuthRequired
from ..worldquant.rate_limit import retry_after_seconds

#: The transport, in the shape B3 already uses: `(method, url, **kwargs) -> response-like`.
#: `Quartermaster._http_request` has exactly this signature, so a caller with a Quartermaster
#: already has one of these.
Transport = Callable[..., Any]

#: An optional hook so a read's response headers reach B3's quota model. Reads count against
#: the same rate limits submissions do, and the Quartermaster already owns that arithmetic —
#: `on_headers=quartermaster.observe_headers` wires it. B7 never sees this seam or its data.
HeaderSink = Callable[[Mapping[str, Any]], Any]

#: The platform's root, and the host a `progress_url` must be on. Both live here, on the one
#: side of the boundary that is allowed to know them.
API_ROOT = "https://api.worldquantbrain.com"
PLATFORM_HOST = "api.worldquantbrain.com"

#: Endpoint *names*, which is all §19 rule 6 permits in a log line or an exception.
SIMULATIONS = "simulations"
ALPHAS = "alphas"
RECORDSETS = "recordsets"

#: S-9/A-9: the cap is on the decompressed body, because a bound on the compressed size is a
#: bound an attacker chooses. `requests` has already decompressed by the time we measure.
MAX_RESPONSE_BYTES = 8 * 1024 * 1024

#: Reason codes this module can produce. All of them are codes, never prose from a body.
AUTH_INTERACTION = "AUTH_INTERACTION_REQUIRED"
AUTH_STATUS = "AUTH_REQUIRED"
MALFORMED = "MALFORMED_RESPONSE"
TOO_LARGE = "RESPONSE_TOO_LARGE"
OFF_PLATFORM = "PROGRESS_URL_OFF_PLATFORM"

#: A-8: the platform answered with a redirect. Refused rather than followed — a `3xx` names a URL
#: nobody held, and following one is how a session cookie reaches a host the platform merely
#: pointed at. Recorded as its own code so the operator sees "we were sent elsewhere" rather than
#: a bare unknown.
REDIRECT_REFUSED = "REDIRECT_REFUSED"

#: The 3xx band, and the one kwarg that keeps `requests` from walking it for us.
REDIRECT_MIN = 300
REDIRECT_MAX = 400

DEFAULT_TIMEOUT = 30


# -- the submission side ------------------------------------------------------


class B7SubmissionHandle:
    """`Quartermaster` narrowed to the four calls §9.3 makes (S-3, §19 rule 2).

    The wide object sits on `_client`, private, and `__slots__` closes the instance so nothing
    can attach a session to it after construction. B7's `refuse_session_shaped` permits exactly
    that private attribute — an adapter has to hold *something* — and refuses every **public**
    name containing `session`, `auth`, `token`, `headers`, `cookies`, `credential` or `bearer`.

    So the naming rule for anything added here is the check itself, not taste: a method called
    `authorize` or a property called `auth_state` would make this class fail
    `assert_narrow` at runtime, which is the intended outcome rather than a nuisance.

    The four members are the whole surface. Notably absent is `record_simulation_result`, which
    B7 does not need because it keeps its own authoritative rows, and `observe_headers`, which
    is B3's arithmetic over data B7 must never hold.
    """

    __slots__ = ("_client",)

    def __init__(self, client: Any) -> None:
        """Wrap a Quartermaster-shaped client, refusing one that cannot do the job.

        The three-method check is duck-typed on purpose: the real `Quartermaster` is one
        implementation and a test double is another, and importing the class here to
        `isinstance` against it would make every B7 test that wants a handle drag in a
        database, a session and a quota model.
        """
        for name in ("reserve", "submit", "release"):
            if not callable(getattr(client, name, None)):
                raise TypeError(f"a submission client must be able to {name}")
        object.__setattr__(self, "_client", client)

    def reserve(
        self,
        batch: Any,
        *,
        hypothesis_version_id: str = "UNKNOWN",
        family_id: str = "UNKNOWN",
    ) -> Any:
        """B3's reserve, unchanged, returning `Reservation | Refusal | CacheHit`.

        All three are read through `bool()` by the caller and never by type, which is what lets
        this signature stay this narrow.
        """
        return self._client.reserve(
            batch,
            hypothesis_version_id=str(hypothesis_version_id),
            family_id=str(family_id),
        )

    def submit(self, reservation: Any) -> Any:
        """The one member `SubmissionHandle` requires (multisim_client.py:93)."""
        return self._client.submit(reservation)

    def release(self, key: str, *, reason: str) -> Any:
        """Give a reservation back. §24 step 10's write, and `release_sink` wraps it."""
        return self._client.release(str(key), reason=str(reason))

    def capacity(self) -> Any:
        """Free parent slots, for the batcher. Read-only, and absent from the Protocol."""
        reader = getattr(self._client, "capacity", None)
        return None if reader is None else reader()


def narrow(client: Any) -> B7SubmissionHandle:
    """Wrap `client` for B7, or return an already-narrowed handle unchanged.

    Idempotent so that a pipeline which narrows at construction and a job handler which
    narrows defensively cannot end up with a handle wrapping a handle — two layers would still
    pass the session-shape check and would quietly double every call's indirection.
    """
    if isinstance(client, B7SubmissionHandle):
        return client
    return B7SubmissionHandle(client)


def release_sink(client: Any) -> Callable[[str, str], None]:
    """§24 step 10's `ReleaseSink`: `(key, reason) -> None`, and nothing else.

    A closure rather than a method because the reconciler's seam is a *function*, and handing
    it a bound method of a wide object would put the wide object one `__self__` away from a
    module whose entire purpose is that a crash there cannot cause a submission.
    """
    handle = narrow(client)

    def release(key: str, reason: str) -> None:
        handle.release(str(key), reason=str(reason))

    return release


def assert_narrow(handle: Any) -> None:
    """Run B7's own session-shape check against `handle`, raising `QuartermasterBypass`.

    Imported lazily and from B7 on purpose. SEC-03 is B7's rule, so B7 owns the predicate; a
    second implementation here would be a second thing to keep in step, and the failure mode of
    two copies of a security check is that the one being tested is not the one being used.
    """
    from ..simulation.multisim_client import refuse_session_shaped

    refuse_session_shaped(handle)


# -- the read side ------------------------------------------------------------


class ReadOnlyGateway:
    """§29's four documented reads, and no fifth (S-1, S-4, I2).

    Every method takes identifiers and returns a `PlatformResponse`: five facts, a body shape,
    and a reason code. No headers, no cookies, no URL, no `requests.Response`. The URLs are
    built here from `API_ROOT` and `quote`d path segments, which is the whole reason this class
    is on B3's side of the line.

    Three behaviours are worth reading before using it:

    *   **A 401 or 403 is returned, not raised.** `classify` already maps `AUTH_STATUSES` to a
        `RETRYABLE` hold and `record_sets._read` already emits its own `AUTH_REQUIRED` event
        before raising, so raising here would jump over the callers' own bookkeeping. The one
        auth case that *cannot* be represented as a status — B2's biometric interaction, which
        arrives as a 401 carrying a `Location` — becomes an `AuthRequired` raise, because
        §19 rule 7 says B7 never fixes that and a human must.
    *   **An unparsable body is only `MALFORMED_RESPONSE` on a 2xx.** A 404 or a 502 with an
        HTML error page is not a malformed answer; it is a clear answer whose body is noise, and
        overwriting its status with a parse complaint would hide the status from `classify`.
    *   **Nothing is ever truncated.** Over the byte cap, the body is dropped entirely and the
        response carries `RESPONSE_TOO_LARGE` (S-9). A half-read record set that decoded
        cleanly would be the worst possible outcome: a packet hash over partial evidence.
    *   **A redirect is refused, not followed** (A-8). Every GET asks for `allow_redirects=False`,
        and a `3xx` — or a `2xx` whose own URL says it came from another host — returns
        `REDIRECT_REFUSED` with no body read. Only held urls and documented paths (N-45).

    There is no submission method. `POST /simulations` lives on the Quartermaster, behind the
    reservation it is required to hold, and §36.16's read-verification is only satisfiable if a
    reviewer can grep this file and find nothing that writes.
    """

    def __init__(
        self,
        transport: Transport,
        *,
        on_headers: HeaderSink | None = None,
        timeout: int = DEFAULT_TIMEOUT,
        max_bytes: int = MAX_RESPONSE_BYTES,
        api_root: str = API_ROOT,
    ) -> None:
        self._transport = transport
        self._on_headers = on_headers
        self._timeout = int(timeout)
        self._max_bytes = int(max_bytes)
        self._api_root = str(api_root).rstrip("/")

    # -- the four reads ------------------------------------------------------

    def read_progress(self, *, progress_url: str) -> PlatformResponse:
        """GET the `Location` the platform gave us at submission (`2.md:4884`, S-4).

        The URL is used as given and never edited, but it *is* checked: a stored value pointing
        somewhere other than the platform's own host is refused before a request is made. That
        refusal is returned as a transport failure rather than raised, because `classify` reads
        a non-`OK` transport as `UNKNOWN` — which is the honest verdict about a parent whose
        only address we no longer trust — while a raise would take down the whole polling lap
        for every other parent in it.
        """
        url = str(progress_url)
        if not _on_platform(url):
            return PlatformResponse(transport="CRASH", reason_code=OFF_PLATFORM)
        return self._get(url, endpoint=SIMULATIONS)

    def read_simulation(self, *, simulation_id: str) -> PlatformResponse:
        """GET /simulations/<id> — the documented read for a parent or a child."""
        return self._get(
            f"{self._api_root}/{SIMULATIONS}/{_segment(simulation_id)}",
            endpoint=SIMULATIONS,
        )

    def read_alpha(self, *, alpha_id: str) -> PlatformResponse:
        """GET /alphas/<id>."""
        return self._get(f"{self._api_root}/{ALPHAS}/{_segment(alpha_id)}", endpoint=ALPHAS)

    def read_record_set_index(self, *, alpha_id: str) -> PlatformResponse:
        """GET /alphas/<id>/recordsets — `{"count", "results":[{"name","title"}]}`."""
        return self._get(
            f"{self._api_root}/{ALPHAS}/{_segment(alpha_id)}/{RECORDSETS}",
            endpoint=RECORDSETS,
        )

    def read_record_set(self, *, alpha_id: str, name: str) -> PlatformResponse:
        """GET /alphas/<id>/recordsets/<name> — `{"schema", "records"}` (`2.md:5077`)."""
        return self._get(
            f"{self._api_root}/{ALPHAS}/{_segment(alpha_id)}/{RECORDSETS}/{_segment(name)}",
            endpoint=RECORDSETS,
        )

    # -- the one place a response is reduced ---------------------------------

    def _get(self, url: str, *, endpoint: str) -> PlatformResponse:
        """One GET, reduced to a `PlatformResponse`. The only I/O in this module.

        Every read goes through here so that the credential-free reduction happens exactly once.
        A second copy of this method — say a faster path for record sets — is how a header or a
        URL eventually reaches a B7 event payload, because the second copy is the one nobody
        re-reads when §19 changes.
        """
        try:
            response = self._transport(
                "GET", url, timeout=self._timeout, allow_redirects=False
            )
        except AuthInteractionRequired:
            # B2 can raise this from inside the transport as well as from the status check
            # below. Re-raised as B7's own code, with no `from` clause: the original message
            # carries the persona URL (credential_manager.py:29) and §19 rule 4 keeps a URL out
            # of a B7 exception even in a chained traceback.
            raise AuthRequired(
                "platform authentication needs a human",
                reason_code=AUTH_INTERACTION,
                endpoint=endpoint,
            ) from None
        except Exception as exc:  # noqa: BLE001 - every transport failure is one PlatformResponse
            # F-6: we do not know whether the read landed, and the honest name for that is a
            # non-`OK` transport. The reason code is the exception's *class name* — no message,
            # because a `requests` message contains the URL (S-8).
            return PlatformResponse(
                transport=_transport_kind(exc), reason_code=type(exc).__name__
            )

        headers = getattr(response, "headers", None) or {}
        self._observe(headers)
        status = _status_code(response)
        retry = retry_after_seconds(headers)

        if _redirected(response, status):
            # A-8. Two shapes of the same refusal: a `3xx` we did not follow, and a `2xx` that
            # landed on a host other than the platform because something below us followed one
            # anyway. Neither body is read — a body from a host we did not address is not evidence
            # about our simulation, and parsing it is how it becomes one.
            return PlatformResponse(
                transport="CRASH", reason_code=REDIRECT_REFUSED, retry_after_seconds=retry
            )

        try:
            raise_for_auth_interaction(response)
        except AuthInteractionRequired:
            raise AuthRequired(
                "platform authentication needs a human",
                reason_code=AUTH_INTERACTION,
                endpoint=endpoint,
                http_status=status,
            ) from None

        size = _body_size(response)
        if size is not None and size > self._max_bytes:
            # S-9: refuse, never truncate. The body is dropped rather than clipped, so no
            # decoder downstream can mistake a prefix for the evidence.
            return PlatformResponse(
                http_status=status, retry_after_seconds=retry, reason_code=TOO_LARGE
            )

        body = _body(response)
        if body is None:
            reason = MALFORMED if status is not None and 200 <= status < 300 else None
            if reason is None and status in (401, 403):
                reason = AUTH_STATUS
            return PlatformResponse(
                http_status=status, retry_after_seconds=retry, reason_code=reason
            )

        return PlatformResponse(
            http_status=status,
            platform_status=_platform_status(body),
            retry_after_seconds=retry,
            message_wrapped=_message(body, endpoint=endpoint),
            location=_location(body, endpoint=endpoint),
            body_shape=body,
            reason_code=AUTH_STATUS if status in (401, 403) else None,
        )

    def _observe(self, headers: Mapping[str, Any]) -> None:
        """Hand response headers to B3's quota model, and never fail a read over it.

        A quota model that raises is a B3 defect; a read that dies because of one would turn a
        successful platform answer into an `UNKNOWN` and, for a poll, into a quarantine. The
        exception is swallowed here and nowhere else in this module.
        """
        if self._on_headers is None:
            return
        try:
            self._on_headers(headers)
        except Exception:  # noqa: BLE001 - see the docstring
            pass


# -- helpers, all pure --------------------------------------------------------


def _segment(value: Any) -> str:
    """One path segment, percent-encoded with nothing left safe.

    `safe=""` is the point: a platform id is data, and an id containing a `/` or a `..` must
    become `%2F` and `%2E%2E` rather than a different endpoint. S-13's sibling rule for URLs.
    """
    return quote(str(value), safe="")


def _on_platform(url: str) -> bool:
    """Whether a stored `progress_url` still points at the platform over TLS.

    Checked rather than trusted because the value has been through a database, and the failure
    this prevents is a poller reading a parent's status from somewhere else entirely. Host
    equality, not a suffix test: `api.worldquantbrain.com.example.org` ends with the domain.
    """
    try:
        parts = urlsplit(str(url))
    except ValueError:
        return False
    return parts.scheme == "https" and parts.hostname == PLATFORM_HOST


def _redirected(response: Any, status: int | None) -> bool:
    """Whether this answer came from somewhere we did not address (A-8).

    Two independent tests, because the transport is injected and only one of them is under this
    module's control. `allow_redirects=False` is asked for on every GET, so a `3xx` arriving here
    is the platform pointing elsewhere and is refused on its status alone. But a transport that
    ignores the kwarg — a wrapper, a session with its own policy — would deliver a `200` from the
    far end instead, and the only trace of that is the URL the response says it came from. Host
    equality against `_on_platform`, so the same suffix trick it rejects is rejected here.

    A response that will not say where it came from is trusted: every test double in the suite is
    one, and treating silence as a redirect would refuse every read in the system.
    """
    if status is not None and REDIRECT_MIN <= status < REDIRECT_MAX:
        return True
    landed = getattr(response, "url", None)
    if isinstance(landed, str) and landed and not _on_platform(landed):
        return True
    return bool(getattr(response, "history", None))


def _transport_kind(exc: BaseException) -> str:
    """A transport failure's name, by exception class name rather than by type.

    Matching on the name keeps this module from importing `requests` just to name its
    exceptions, and keeps an injected transport — a test double, an `httpx` adapter — working
    without a translation table. Anything unrecognised is `CRASH`, which classifies as
    `UNKNOWN`, so a new exception class fails conservatively rather than invisibly.
    """
    name = type(exc).__name__.lower()
    if "timeout" in name or "timedout" in name:
        return "TIMEOUT"
    if "connect" in name or "ssl" in name or "proxy" in name:
        return "CONNECTION"
    return "CRASH"


def _status_code(response: Any) -> int | None:
    """The HTTP status, or `None` when the transport did not give us one.

    `None` rather than `0`: `classify` guards every status comparison with `is not None`, and a
    zero would slip past those guards into a numeric branch.
    """
    raw = getattr(response, "status_code", None)
    try:
        return None if raw is None else int(raw)
    except (TypeError, ValueError):
        return None


def _body_size(response: Any) -> int | None:
    """The decompressed body size, or `None` if the response will not say.

    `content` first because it is bytes and already decompressed. `text` second, measured as
    UTF-8, so the cap is in bytes on both paths rather than in characters on one of them.
    """
    content = getattr(response, "content", None)
    if isinstance(content, (bytes, bytearray, memoryview)):
        return len(content)
    text = getattr(response, "text", None)
    if isinstance(text, str):
        return len(text.encode("utf-8", "replace"))
    return None


def _body(response: Any) -> dict[str, Any] | None:
    """The JSON body as a plain dict, or `None` when there is not one.

    All four documented reads return an object (`2.md:4884`, `2.md:5077`), so a list or a scalar
    is `None` — not an empty dict. The difference matters upstream: `record_sets` treats an
    unparsable index as *unread* and keeps every set `UNKNOWN`, where an empty dict would read
    as "the platform listed no record sets" and write `MISSING` into an immutable packet.

    A copy, not the parsed object, so nothing downstream can mutate a shared body.
    """
    reader = getattr(response, "json", None)
    if not callable(reader):
        return None
    try:
        parsed = reader()
    except Exception:  # noqa: BLE001 - any decode failure is one absent body
        return None
    if not isinstance(parsed, Mapping):
        return None
    return dict(parsed)


def _platform_status(body: Mapping[str, Any]) -> str | None:
    """`status` when it is a non-empty string, and `None` otherwise.

    A missing `status` is the documented in-progress shape, not an error, and `_classify_success`
    depends on the distinction: `None` there means `UNKNOWN`, and a coerced `"None"` would reach
    `map_status` and raise `UnknownStatus` at every poll of a healthy simulation.
    """
    raw = body.get("status")
    if isinstance(raw, str) and raw.strip():
        return raw.strip()
    return None


def _message(body: Mapping[str, Any], *, endpoint: str) -> str | None:
    """The platform's `message`, scrubbed and fenced at the boundary (S-5, I5).

    Wrapped *here*, on the credentialed side, rather than by the B7 module that reads it. That
    is what S-5 means by "wrapped at the B2 boundary": by the time platform prose is inside a
    `PlatformResponse` it is already data-not-instructions, so no B7 code path can be the one
    that forgot.
    """
    raw = body.get("message")
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return None
    return wrap_platform_text(raw, source=endpoint, kind="message")


def _location(body: Mapping[str, Any], *, endpoint: str) -> ErrorLocation | None:
    """`location` as an `ErrorLocation` — wrapped text, bare integers (`2.md:4886`).

    `None` when the platform gave nothing, so `ErrorLocation.is_empty()` never has to stand in
    for absence. The three integers are stored as they came because they are integers; only
    `property` is prose, and prose is wrapped.
    """
    raw = body.get("location")
    if not isinstance(raw, Mapping):
        return None
    prop = raw.get("property")
    location = ErrorLocation(
        property=(
            None
            if prop is None
            else wrap_platform_text(prop, source=endpoint, kind="error_location")
        ),
        line=_as_int(raw.get("line")),
        start=_as_int(raw.get("start")),
        end=_as_int(raw.get("end")),
    )
    return None if location.is_empty() else location


def _as_int(value: Any) -> int | None:
    """An integer, or `None`. Never a coerced zero — a zero reads as "column 0"."""
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


# -- the one call a pipeline makes --------------------------------------------


def transport_for(client: Any) -> Transport:
    """The `(method, url, **kwargs)` callable behind a Quartermaster.

    `_http_request` is private and this module reaches for it anyway, which is a deliberate
    same-package liberty: it already resolves the three transport shapes B3 supports (an
    injected `request`, a session with `.request`, a session with `.get`/`.post`), and
    re-deriving that here would give the read path a fourth resolution order to drift from the
    write path's.
    """
    for name in ("_http_request", "request"):
        candidate = getattr(client, name, None)
        if callable(candidate):
            return candidate
    session = getattr(client, "session", None)
    request = getattr(session, "request", None)
    if callable(request):
        return request
    raise TypeError("no HTTP transport is reachable from this client")


def gateway_for(client: Any, **options: Any) -> ReadOnlyGateway:
    """A `ReadOnlyGateway` over a Quartermaster's transport, wired to its quota model.

    `on_headers` defaults to `client.observe_headers` because a read costs rate-limit budget
    whether or not anyone counts it, and the Quartermaster is where the counting lives. Pass
    `on_headers=None` explicitly to opt out.
    """
    if "on_headers" not in options:
        observer = getattr(client, "observe_headers", None)
        options["on_headers"] = observer if callable(observer) else None
    return ReadOnlyGateway(transport_for(client), **options)


def boundary_for(client: Any, **options: Any) -> tuple[B7SubmissionHandle, ReadOnlyGateway, Callable[[str, str], None]]:
    """Everything B7 may hold, built from the one object it may not, and checked.

    The `assert_narrow` call is inside the factory rather than left to the caller so that the
    happy path is the verified path: any future widening of `B7SubmissionHandle` fails here, at
    construction, in every test that wires a pipeline — not later, in the one SEC test someone
    remembers to write.
    """
    handle = narrow(client)
    assert_narrow(handle)
    return handle, gateway_for(client, **options), release_sink(handle)
