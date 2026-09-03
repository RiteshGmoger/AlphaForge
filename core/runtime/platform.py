"""Is there a live WorldQuant link, and if not, exactly why not.

`build_runtime(session=…)` is the one keyword that decides whether a process can reach the
platform at all: it builds the `Quartermaster`, which `boundary_for` narrows into a
`B7SubmissionHandle` and a `ReadOnlyGateway`, which is what registers B7's six job kinds and
what gives B6's `FieldCatalogue` a live source. Without it the runtime is complete and inert —
`platform_boundary=False`, nine of eighteen kinds registered, and every real run stopping at
`_preflight` with `NO_PLATFORM_BOUNDARY`.

Nothing in the repository was passing it. The GUI authenticated a session for the
generation-one miner and never handed it to the runtime; the CLI had no way to get one. This
module is that missing step and nothing more. It **owns no credential mechanism**: it calls
`core.credential_manager`, which is the mechanism this repository already has, and it adds no
file, no environment variable and no endpoint of its own.

Three rules it does not bend:

* **It never prompts.** `CredentialManager.authenticate()` will fall back to `input()` and
  `getpass`, which in a GUI worker thread is a hang with no window attached to it. Only
  `load_from_file` and `validate_credentials` are used, so an absent credential file is a
  returned state rather than a blocked process.
* **It never surfaces the Persona URL.** `AuthInteractionRequired` carries the inquiry
  location, and that location is a credential-shaped secret: it authorises whoever holds it to
  complete somebody's identity check. The object is held so `complete_auth_interaction` can be
  called with it, is excluded from `repr` and equality, and every text this module produces
  goes through `scrub` — which strips URLs and `inquiry=` values even out of the exception
  messages it did not write.
* **It reports a state, never a guess.** A network error is not a wrong password, and a wrong
  password is not a Persona challenge. Each is a named member of :data:`LINK_STATES`, because
  the three have different next actions and collapsing them into ``False`` is what made this
  failure invisible in the first place.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

__all__ = [
    "HUMAN_STATES",
    "LINK_STATES",
    "PlatformLink",
    "complete_verification",
    "link_note",
    "resolve_session",
    "scrub",
]

#: What a link attempt can conclude. Every value is a different next action, which is the whole
#: reason there are six of them rather than a boolean: ``NO_CREDENTIALS`` wants a file written,
#: ``REJECTED`` wants a password changed, ``HUMAN_VERIFICATION_REQUIRED`` wants a browser,
#: ``NETWORK_UNAVAILABLE`` wants a retry, ``OFFLINE`` was asked for, and ``AUTHENTICATED`` wants
#: nothing.
LINK_STATES = (
    "AUTHENTICATED",
    "NO_CREDENTIALS",
    "REJECTED",
    "HUMAN_VERIFICATION_REQUIRED",
    "NETWORK_UNAVAILABLE",
    "OFFLINE",
)

#: The states no amount of retrying resolves, because a person has to do something. These are
#: the ones a run reports as `HUMAN_DECISION_REQUIRED` rather than as a system fault.
HUMAN_STATES = ("NO_CREDENTIALS", "REJECTED", "HUMAN_VERIFICATION_REQUIRED")

_URL = re.compile(r"\bhttps?://\S+", re.IGNORECASE)
_INQUIRY = re.compile(r"\binquiry=[^\s&)\"']+", re.IGNORECASE)
_TOKENISH = re.compile(r"\b(?:token|password|secret|cookie|session)\s*[=:]\s*\S+", re.IGNORECASE)


def scrub(text: Any) -> str:
    """Any text this module is about to surface, with the parts that authorise removed.

    Applied to exception text rather than only to text written here, because the exception
    messages are the ones carrying the inquiry location and they were written by a module with
    no reason to think about where they would be printed. Replacing rather than deleting, so a
    reader can see that something was removed instead of reading a sentence with a hole in it.
    """
    out = str(text or "")
    out = _INQUIRY.sub("inquiry=[withheld]", out)
    out = _URL.sub("[url withheld]", out)
    out = _TOKENISH.sub("[withheld]", out)
    return " ".join(out.split())


@dataclass(frozen=True)
class PlatformLink:
    """The answer to "can this process reach the platform", with the reason attached.

    ``session`` is the object `build_runtime(session=…)` wants and is present on exactly one
    state. ``challenge`` and ``manager`` are live objects the caller may need to finish a Persona
    handoff; both are excluded from ``repr`` and from equality, because a `PlatformLink` ends up
    in log lines and event payloads and the challenge's own ``str()`` is the inquiry location.
    """

    state: str
    session: Any = field(default=None, repr=False, compare=False)
    username: str = ""
    detail: str = ""
    credential_file: str = ""
    challenge: Any = field(default=None, repr=False, compare=False)
    manager: Any = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        if self.state not in LINK_STATES:
            raise ValueError(f"{self.state!r} is not one of {LINK_STATES}")

    @property
    def connected(self) -> bool:
        """True only when there is an object to hand to `build_runtime`."""
        return self.state == "AUTHENTICATED" and self.session is not None

    @property
    def human_required(self) -> bool:
        return self.state in HUMAN_STATES

    def to_dict(self) -> dict[str, str]:
        """The scrubbed form, for an event payload or a status panel.

        No session, no challenge and no password — only the state, the username the credential
        file named, the file's *path*, and a scrubbed sentence. §11's rule is that nothing
        durable holds a secret value, and this is the object most likely to become durable.
        """
        return {
            "state": str(self.state),
            "username": str(self.username),
            "credential_file": str(self.credential_file),
            "detail": scrub(self.detail),
            "connected": "true" if self.connected else "false",
        }


def _credential_root(root: Any = None) -> str:
    """Where to look for the credential file, defaulting to the package directory.

    The same anchoring `RuntimePaths.anchored` uses, for the same reason: a process started from
    a different working directory otherwise reports "no credentials" while the file sits next to
    the code. `CredentialManager.find_credential_file` searches the base path, its parent, the
    home directory and the CWD, so anchoring here widens the search rather than narrowing it.
    """
    if root is not None:
        return str(Path(root).expanduser())
    from .wiring import PACKAGE_ROOT

    return str(PACKAGE_ROOT)


def resolve_session(
    *,
    root: Any = None,
    manager: Any = None,
    offline: bool = False,
    session: Any = None,
) -> PlatformLink:
    """One authentication attempt against the platform, classified.

    ``session`` short-circuits everything: a caller that already holds an authenticated session
    — the GUI, which authenticates one for the generation-one miner before the RESEARCH tab
    exists — passes it and gets a link back without a second login. Re-authenticating a live
    session is a wasted request against the same rate limit the rest of the run spends.

    The authentication itself is `core.credential_manager.brain_authenticate`, called directly
    rather than through `CredentialManager.validate_credentials`, and the reason is
    classification: that method catches `RequestException` and returns ``False``, which makes a
    down network indistinguishable from a wrong password. §9 requires those to be different
    answers, so the call is made where the exception is still visible. Nothing else about the
    mechanism changes — same function, same endpoint, same credential file.
    """
    if offline:
        return PlatformLink(
            state="OFFLINE",
            detail=(
                "an offline run was requested, so no platform link was attempted; B7's six job"
                " kinds stay unregistered and no simulation can be submitted"
            ),
        )
    if session is not None:
        return PlatformLink(
            state="AUTHENTICATED",
            session=session,
            username=_username_of(session),
            detail="reusing the session this process had already authenticated",
        )

    from ..credential_manager import AuthInteractionRequired, CredentialManager, brain_authenticate

    mgr = manager if manager is not None else CredentialManager(base_path=_credential_root(root))
    found = _try(lambda: mgr.find_credential_file())
    # A manager that already holds a pair is not re-read from disk. The GUI's user may have typed
    # their credentials into the login dialog, in which case there is no file to load and
    # `load_from_file()` returns `False` — which would report `NO_CREDENTIALS` about a manager that
    # has just authenticated successfully. Worse, a *stale* file would overwrite the pair that
    # worked. Only a manager with nothing in hand reads the disk, which is every CLI invocation.
    if not _held_credentials(mgr) and not _try(lambda: mgr.load_from_file(), default=False):
        return PlatformLink(
            state="NO_CREDENTIALS",
            credential_file=str(found or ""),
            detail=(
                "no credential file was found or it did not parse; CredentialManager looks for"
                f" {', '.join(getattr(mgr, 'CREDENTIAL_FILE_NAMES', ('credential.txt',)))} in the"
                " package directory, its parent, your home directory and the working directory."
                " Write one there yourself — this process will not ask you for it and does not"
                " store what it reads"
            ),
        )

    credentials = getattr(mgr, "credentials", None)
    username = str(getattr(credentials, "username", "") or "")
    password = str(getattr(credentials, "password", "") or "")
    if not username or not password:
        return PlatformLink(
            state="NO_CREDENTIALS",
            credential_file=str(found or ""),
            detail="the credential file parsed but carried no username/password pair",
        )

    import requests
    from requests.auth import HTTPBasicAuth

    live = requests.Session()
    try:
        accepted = bool(brain_authenticate(live, username, password))
    except AuthInteractionRequired as challenge:
        # Held, not printed. The caller finishes this with `complete_verification`, which is the
        # only thing that ever touches the object again.
        return PlatformLink(
            state="HUMAN_VERIFICATION_REQUIRED",
            session=live,
            username=username,
            credential_file=str(found or ""),
            challenge=challenge,
            manager=mgr,
            detail=(
                "the platform opened a Persona identity check for this account. That is a person"
                " in a browser and there is no automated substitute for it; the inquiry location"
                " is deliberately not printed here. Complete the check in the miner's own login"
                " flow, then start the run again"
            ),
        )
    except requests.exceptions.RequestException as failure:
        return PlatformLink(
            state="NETWORK_UNAVAILABLE",
            username=username,
            credential_file=str(found or ""),
            detail=f"the authentication request did not complete: {scrub(failure)}",
        )
    except Exception as failure:  # noqa: BLE001 - an unexpected shape is still not a rejection
        return PlatformLink(
            state="NETWORK_UNAVAILABLE",
            username=username,
            credential_file=str(found or ""),
            detail=f"the authentication attempt raised {type(failure).__name__}: {scrub(failure)}",
        )

    if not accepted:
        return PlatformLink(
            state="REJECTED",
            username=username,
            credential_file=str(found or ""),
            detail=(
                "the platform declined these credentials. Nothing here retries: a repeated login"
                " with a password the platform has already refused is how an account gets locked"
            ),
        )

    live.auth = HTTPBasicAuth(username, password)
    return PlatformLink(
        state="AUTHENTICATED",
        session=live,
        username=username,
        credential_file=str(found or ""),
        manager=mgr,
        detail="the platform accepted these credentials",
    )


def complete_verification(link: PlatformLink) -> PlatformLink:
    """Finish a Persona handoff a human has completed in their browser.

    Uses `complete_brain_authentication`, which posts the *pending* inquiry rather than starting
    a new one. Calling this before the person has finished returns the same
    ``HUMAN_VERIFICATION_REQUIRED`` link, so a UI may poll it without opening a second check.
    """
    if link.state != "HUMAN_VERIFICATION_REQUIRED" or link.session is None or link.challenge is None:
        return link
    from ..credential_manager import complete_brain_authentication

    try:
        done = bool(complete_brain_authentication(link.session, link.challenge))
    except Exception as failure:  # noqa: BLE001
        return PlatformLink(
            state="HUMAN_VERIFICATION_REQUIRED",
            session=link.session,
            username=link.username,
            credential_file=link.credential_file,
            challenge=link.challenge,
            manager=link.manager,
            detail=f"the identity check has not completed: {scrub(failure)}",
        )
    if not done:
        return link
    credentials = getattr(link.manager, "credentials", None)
    password = str(getattr(credentials, "password", "") or "")
    if link.username and password:
        from requests.auth import HTTPBasicAuth

        link.session.auth = HTTPBasicAuth(link.username, password)
    return PlatformLink(
        state="AUTHENTICATED",
        session=link.session,
        username=link.username,
        credential_file=link.credential_file,
        manager=link.manager,
        detail="the identity check completed and the platform accepted the session",
    )


def link_note(link: PlatformLink) -> str:
    """One line for an operator, safe to print anywhere. Never a URL, never a secret."""
    return f"platform link: {link.state} — {scrub(link.detail)}"


def _username_of(session: Any) -> str:
    """The username a live session already carries, without asking the platform again."""
    auth = getattr(session, "auth", None)
    for name in ("username", "user"):
        value = getattr(auth, name, None)
        if value:
            return str(value)
    if isinstance(auth, (tuple, list)) and auth:
        return str(auth[0])
    return ""


def _held_credentials(manager: Any) -> bool:
    """Whether this manager already has a usable pair, without reading either value out.

    Truthiness only — the two strings are never returned, compared, logged or put in a
    `PlatformLink`. The one thing a caller needs to know here is whether going to the disk would
    add anything, and that question is answerable without holding a password.
    """
    credentials = getattr(manager, "credentials", None)
    return bool(
        str(getattr(credentials, "username", "") or "").strip()
        and str(getattr(credentials, "password", "") or "").strip()
    )


def _try(call: Any, *, default: Any = None) -> Any:
    """A collaborator's optional method, called without letting it decide the outcome."""
    try:
        return call()
    except Exception:  # noqa: BLE001
        return default
