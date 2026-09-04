"""Planted secrets, pushed at the runtime layer's surfaces to see which ones come back out.

Every other credential test in this repository is negative-by-absence. `test_runtime_integration`'s
own I7 test says so in its docstring — the scripted chain's key is the string ``never-read``, and
what the assertion proves is that the runtime does not *manufacture* a credential into a payload.
That is worth having and it is not the same claim as "a credential handed to this layer is removed
before it reaches a human", which is the claim I7 actually makes and which nothing tested.

So this module plants. Each test hands the layer a real credential shape — a bearer header, a JWT,
an ``api_key`` line, a forty-character opaque run, a Persona inquiry location, a password — through
a seam that genuinely carries foreign text on the real path, and asserts the value is absent from
every durable surface: the returned report, the event stream, the rows B8 persisted, and the text a
GUI prints.

Two findings are why the module exists rather than one:

1. `core/runtime/platform.py` held a **second redactor**. Three local regexes matched
   ``token``/``password``/``secret``/``cookie``/``session`` immediately followed by ``=`` or ``:``,
   which is narrower than B7's set in every direction that matters — and B7's own S-7 test
   (`test_b7_security.py::test_only_the_redactor_defines_a_redactor`) could not have caught it,
   because it iterates B7's module list and the runtime layer is not in it. Section 1 pins the
   delegation that replaced it, and Section 2 pins the one thing the delegation must not do to
   authored prose.
2. That module had **no tests at all** — not one reference to `PlatformLink`, `resolve_session` or
   `complete_verification` anywhere under `tests/`. It is the module that authenticates against the
   live platform and holds the Persona challenge object, so Sections 3 and 4 assert the three rules
   its header claims: it never prompts, it never surfaces the inquiry location, and it reports a
   state rather than a guess.

Section 5 leaves the module and drives the real rig, because the interesting question is not
whether one function scrubs but whether the layer's surfaces are downstream of it.
"""

from __future__ import annotations

import ast
import json
from pathlib import Path
from typing import Any

import pytest

from core.evidence.redaction import MAX_TEXT_CHARS, scrub_document
from core.runtime import platform as link_module
from core.runtime.__main__ import render
from core.runtime.platform import (
    HUMAN_STATES,
    LINK_STATES,
    PlatformLink,
    complete_verification,
    link_note,
    resolve_session,
    scrub_link_text,
)

from .test_runtime_integration import Chains, answer, drive, rig

#: Credential shapes, each with the substring that must not survive. Every one of these passed the
#: three local regexes the runtime layer used to carry; the ids name what the old set missed.
PLANTED: tuple[tuple[str, str, str], ...] = (
    (
        "bearer-header",
        "Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.dBjftJeZ4CVPmB92K27uhbUJU1p1",
        "dBjftJeZ4CVPmB92K27uhbUJU1p1",
    ),
    (
        "bare-jwt",
        "the session eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.dBjftJeZ4CVPmB92K27uhbUJU1p1 expired",
        "eyJhbGciOiJIUzI1NiJ9",
    ),
    ("api-key-spaced", "api_key sk-live-9XQ2p7fVb0nZs3KyQQ was refused", "sk-live-9XQ2p7fVb0nZs3KyQQ"),
    ("api-key-hyphen", "x-api-key: 9XQ2p7fVb0nZs3KyQQ", "9XQ2p7fVb0nZs3KyQQ"),
    ("credential-word", "credential: brainpass-9XQ2p7fVb0nZ", "brainpass-9XQ2p7fVb0nZ"),
    ("private-key", "private_key -----BEGIN RSA PRIVATE KEY----- MIIBOgIBAAJBAK", "MIIBOgIBAAJBAK"),
    ("opaque-run", "handed back 0123456789abcdef0123456789abcdef01234567 as the id", "0123456789abcdef0123456789abcdef01234567"),
    ("cookie-pair", "Cookie: t=abc123; brain-session=9XQ2p7fVb0nZs3KyQQ", "9XQ2p7fVb0nZs3KyQQ"),
    ("url-with-token", "GET https://api.worldquantbrain.test/x?access_token=9XQ2p7fVb0nZ failed", "9XQ2p7fVb0nZ"),
    ("query-string", "asked ?token=9XQ2p7fVb0nZs3KyQQ&u=1", "9XQ2p7fVb0nZs3KyQQ"),
    ("inquiry-bare", "persona check inquiry=inq_9f8a7b6c5d4e3f2a1b0c pending", "inq_9f8a7b6c5d4e3f2a1b0c"),
    (
        "inquiry-in-url",
        "open https://withpersona.com/verify?inquiry=inq_9f8a7b6c5d4e3f2a1b0c to continue",
        "inq_9f8a7b6c5d4e3f2a1b0c",
    ),
)

PLANTED_IDS = [name for name, _, _ in PLANTED]


# =============================================================================
# 1. The boundary: one set of credential patterns, and it is B7's.
# =============================================================================


@pytest.mark.parametrize(("_id", "text", "secret"), PLANTED, ids=PLANTED_IDS)
def test_every_planted_credential_shape_dies_at_the_link_boundary(_id: str, text: str, secret: str) -> None:
    """The regression this module was written for, one shape per case.

    Seven of these twelve survived the previous implementation intact — bearer-header, bare-jwt,
    api-key-spaced, api-key-hyphen, credential-word, private-key and opaque-run — because its
    keyword rule was ``\\b(?:token|password|secret|cookie|session)\\s*[=:]\\s*\\S+`` and that set
    has no word for ``authorization``, ``bearer``, ``api_key``, ``credential`` or ``private_key``,
    no rule for a bare JWT or a forty-character opaque run, and no way to reach a value separated
    from its keyword by a space rather than by ``=`` or ``:``. The other five were caught, and by
    which rule is worth knowing: the two ``inquiry=`` cases by the local pattern that survives
    today, ``url-with-token`` by the URL rule, and ``query-string`` and ``cookie-pair`` by
    ``token=`` and ``session=`` landing inside the five words it did have.

    Each one is a string a `requests` exception can carry, which is exactly the text
    `resolve_session` interpolates into a `detail`.
    """
    scrubbed = scrub_link_text(text)

    assert secret not in scrubbed, f"{_id} survived as {scrubbed!r}"
    assert scrubbed, "a scrubbed string that is empty tells a reader nothing was there"


def test_the_link_module_defines_no_credential_pattern_of_its_own() -> None:
    """S-7 extended to the layer B7's own S-7 test cannot see.

    The rule B7 states is about *definitions*: "every other module may import these names as often
    as it likes, and none may write its own", because the failure mode of two redactors is that the
    one under test is not the one in use. Asserted over the AST rather than by importing the names,
    so a fourth pattern added later fails here even if nothing calls it yet.

    Two locals are permitted and both are named: `_INQUIRY`, a Persona parameter `SECRET_KEY_PARTS`
    has no word for, and `_URL`, a §19 rule 6 display rule that runs on the one path B7's scrub may
    not (see `_line`). Neither decides what counts as a secret.
    """
    tree = ast.parse(Path(link_module.__file__).read_text())
    compiled = {
        target.id
        for node in tree.body
        if isinstance(node, ast.Assign)
        for target in node.targets
        if isinstance(target, ast.Name)
        and isinstance(node.value, ast.Call)
        and ast.unparse(node.value.func) == "re.compile"
    }
    assert compiled == {"_INQUIRY", "_URL"}, sorted(compiled)

    imported = {
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and "redaction" in str(node.module)
        for alias in node.names
    }
    assert imported == {"MAX_TEXT_CHARS", "scrub_document"}, sorted(imported)


@pytest.mark.parametrize(("_id", "text", "_secret"), PLANTED, ids=PLANTED_IDS)
def test_the_boundary_is_b7s_patterns_and_one_local_substitution(_id: str, text: str, _secret: str) -> None:
    """The delegation itself, pinned as an identity rather than as a behaviour.

    A test that only asserted "the secret is gone" would still pass if someone reintroduced local
    patterns that happened to cover this corpus. This asserts the composition: the `inquiry=` rule,
    then B7's document scrub, then a whitespace flatten — nothing else, on every shape above. If B7
    widens or narrows its patterns, the runtime layer moves with it by construction.
    """
    expected = " ".join(
        scrub_document(link_module._INQUIRY.sub("inquiry=[withheld]", text)).split()
    )

    assert scrub_link_text(text) == expected


def test_foreign_text_is_bounded_where_authored_text_is_not() -> None:
    """B7's `MAX_TEXT_CHARS` applies to a response body, and a `detail` is not one.

    Both halves matter. A `requests` exception can carry a whole response into an event payload, so
    `_foreign` cuts at B7's own constant rather than at a second number invented here — and the
    module's own prose is bounded by having been written, so `scrub_link_text` does not cut at all.
    Section 2 is what that second half buys.
    """
    body = "plain platform prose " * 200

    assert len(link_module._foreign(body)) == MAX_TEXT_CHARS
    assert len(scrub_link_text(body)) > MAX_TEXT_CHARS
    assert link_module._foreign(RuntimeError("api_key sk-live-9XQ2p7fVb0nZ")) == "[REDACTED]"


#: Credential names B7's keyword rule cannot reach, and the reason is one character wide: every
#: alternative in `_CREDENTIAL_SHAPED` is anchored with ``\b``, and ``_`` is a word character, so
#: ``\btoken`` does not match the ``token`` inside ``access_token``. Bare ``token=`` is covered;
#: ``access_token=`` is not. Underscore only — the hyphenated forms are fine, which is why the
#: planted ``x-api-key:`` case above dies and this one does not.
UNREACHED = (
    ("access_token", "token"),
    ("refresh_token", "token"),
    ("id_token", "token"),
    ("client_secret", "secret"),
    ("auth_token", "token"),
    ("x_api_key", "api_key"),
)

#: Long enough for `_LONG_OPAQUE` to catch on shape alone, which is what saves the realistic case.
LONG_VALUE = "ya29.a0AfH6SMBx7Qd2LmN9pRtUvWxYz1234567890abcdefGHIJ"

#: Short enough that no shape rule fires, which is what leaves the gap open.
SHORT_VALUE = "9XQ2p7fVb0nZs3KyQQ"


@pytest.mark.parametrize(("name", "bare"), UNREACHED, ids=[name for name, _ in UNREACHED])
def test_an_underscore_prefixed_credential_name_is_a_recorded_gap_not_a_covered_case(name: str, bare: str) -> None:
    """Asserted as the absence it is, in the idiom B0.5's remainders use.

    This is a B7 contract question and it is written down as one — the row is in
    `docs/future/ALPHAFORGE_FINAL_SYSTEM_TARGET.md`'s open table, beside the four words
    `SECRET_KEY_PARTS` covers as keys and `_CREDENTIAL_SHAPED` does not cover as text. It is the
    same defect seen from the other side: that one is a missing word, this one is a missing word
    *boundary*, and ``access_token`` is the most common credential parameter name there is.

    Pinned rather than fixed for the reason CLAUDE.md gives about B7's other open divergences:
    widening the patterns edits a scope whose evidence maps are keyed to the current set, so it
    needs a decision rather than a passing patch. Pinning it means the day somebody makes that
    decision, this test fails and names the document that owns it.

    Two things keep the exposure narrow and both are asserted, because a gap reported without its
    mitigation reads as worse than it is: a URL context is covered by `_URL` whatever the parameter
    is called, and any value of `MAX`-shaped length is covered by `_LONG_OPAQUE` whatever its key
    is called. What leaks is a short value under a prefixed key outside a URL.
    """
    assert SHORT_VALUE in scrub_document(f"{name}={SHORT_VALUE}"), f"{name} is covered now — update the doc row"
    assert SHORT_VALUE in scrub_link_text(f"{name}={SHORT_VALUE}"), "the link boundary inherits B7's reach, no more"

    assert LONG_VALUE not in scrub_link_text(f"{name}={LONG_VALUE}"), "a long value is covered by shape"
    assert SHORT_VALUE not in scrub_link_text(f"https://api.test/x?{name}={SHORT_VALUE}"), "a URL is covered"
    assert SHORT_VALUE not in scrub_link_text(f"{bare}={SHORT_VALUE}"), (
        f"{bare}= must still be covered, or the gap is wider than the document row says"
    )


# =============================================================================
# 2. The display path: a keyword rule must not eat the remedy.
# =============================================================================


class Manager:
    """`CredentialManager`'s four-member surface, scripted. Never reads a file, never prompts."""

    CREDENTIAL_FILE_NAMES = ("credential.txt", "credentials.txt")

    def __init__(self, *, username: str = "", password: str = "", loads: bool = True) -> None:
        self.credentials = (
            None if not (username or password) else _Pair(username=username, password=password)
        )
        self.loads = loads
        self.loaded = 0

    def find_credential_file(self) -> str:
        return "/nowhere/credential.txt"

    def load_from_file(self) -> bool:
        self.loaded += 1
        return self.loads


class _Pair:
    def __init__(self, *, username: str, password: str) -> None:
        self.username = username
        self.password = password


PASSWORD = "brainpass-9XQ2p7fVb0nZs3KyQQ"
PERSONA = "https://withpersona.com/verify?inquiry=inq_9f8a7b6c5d4e3f2a1b0c"


def link_for(state: str, monkeypatch: Any) -> PlatformLink:
    """One `PlatformLink` per member of :data:`LINK_STATES`, down the real branch.

    Constructed through `resolve_session` rather than by hand, because the assertion in this
    section is about the `detail` strings the module *authors* — a hand-built `PlatformLink` would
    assert against text typed in this file.
    """
    if state == "OFFLINE":
        return resolve_session(offline=True)
    if state == "AUTHENTICATED":
        return resolve_session(session=_Session())
    if state == "NO_CREDENTIALS":
        return resolve_session(manager=Manager(loads=False))
    import requests

    from core import credential_manager

    if state == "REJECTED":
        monkeypatch.setattr(credential_manager, "brain_authenticate", lambda *a, **k: False)
    elif state == "NETWORK_UNAVAILABLE":
        # A clean failure, deliberately. The same branch with a secret in the exception message is
        # Section 4's subject, and mixing the two would leave this section unable to tell an
        # over-redacted remedy from a correctly redacted foreign half.
        monkeypatch.setattr(
            credential_manager,
            "brain_authenticate",
            _raiser(requests.exceptions.ConnectionError("connection refused after 30s")),
        )
    elif state == "HUMAN_VERIFICATION_REQUIRED":
        monkeypatch.setattr(
            credential_manager,
            "brain_authenticate",
            _raiser(credential_manager.AuthInteractionRequired(PERSONA)),
        )
    else:  # pragma: no cover - the parametrisation is LINK_STATES itself
        raise AssertionError(f"no branch drives {state}")
    return resolve_session(manager=Manager(username="quant", password=PASSWORD))


def _raiser(failure: BaseException) -> Any:
    def raise_it(*_args: Any, **_kwargs: Any) -> Any:
        raise failure

    return raise_it


class _Session:
    """A session object a caller already holds, as `research_panel` holds one."""

    auth = None


@pytest.mark.parametrize("state", LINK_STATES)
def test_no_states_remedy_is_redacted_out_of_its_own_message(state: str, monkeypatch) -> None:
    """The defect a naive delegation introduced, and the reason `_line` exists.

    B7's keyword rule consumes the rest of the line after ``credential``, and the message a human
    needs most — the one every unconfigured run prints — is *about* a credential file and names
    ``credential.txt``, because `CREDENTIAL_FILE_NAMES` is where that name comes from. Running the
    credential pass over authored prose reduced 291 characters of remedy to ``no [REDACTED]``.

    So the assertion is a floor on how much of each authored sentence reaches a human: what
    `to_dict` and `link_note` publish is the `detail` the branch wrote, whitespace and all.
    """
    link = link_for(state, monkeypatch)

    assert link.state == state
    assert link.detail, f"{state} reached a human with no reason attached"
    assert link.to_dict()["detail"] == " ".join(link.detail.split())
    assert link_note(link).startswith(f"platform link: {state} — ")
    assert "[REDACTED]" not in link.to_dict()["detail"]


def test_the_credential_file_remedy_arrives_whole() -> None:
    """The specific 291 characters, named. A floor over every state cannot catch this one shrinking.

    Its tail is the whole value of the message: which files, searched where, written by whom, and
    the promise that nothing stores what it reads. A future edit that reintroduces a keyword pass at
    the surface leaves the first three words and fails here.
    """
    detail = resolve_session(manager=Manager(loads=False)).to_dict()["detail"]

    assert detail.startswith("no credential file was found or it did not parse")
    assert "credential.txt, credentials.txt" in detail
    assert "package directory, its parent, your home directory and the working directory" in detail
    assert detail.endswith("this process will not ask you for it and does not store what it reads")
    assert len(detail) > MAX_TEXT_CHARS


def test_the_display_path_still_removes_the_two_things_prose_never_contains() -> None:
    """`_line`'s net, on the one surface `scrub_link_text` may not run over.

    A URL and an inquiry value cannot appear in a sentence this module authored, so removing them
    costs nothing and covers the case the net is for: a `detail` set by a caller outside this module,
    or a branch added later that forgets `_foreign`. What `_line` deliberately does *not* do is
    guess at credentials in prose — that judgement has one home and foreign text goes through it.
    """
    link = PlatformLink(state="REJECTED", detail=f"see {PERSONA} and inquiry=inq_bare for detail")

    published = link.to_dict()["detail"]
    assert "inq_9f8a7b6c5d4e3f2a1b0c" not in published
    assert "inq_bare" not in published
    assert "withpersona.com" not in published
    assert "[url withheld]" in published and "inquiry=[withheld]" in published
    assert "inquiry=[withheld]" in link_note(link)


# =============================================================================
# 3. The three rules the module's header claims.
# =============================================================================


def test_no_branch_prompts_a_human_who_may_not_be_at_a_terminal(monkeypatch) -> None:
    """Rule 1. `CredentialManager.authenticate()` falls back to `input()` and `getpass`.

    In a GUI worker thread that is a hang with no window attached to it, which is not a state any
    of the six can report. Both callables are poisoned for the duration and every branch is driven,
    so a future edit that reaches for `authenticate()` fails here rather than in a frozen UI.
    """
    import getpass

    monkeypatch.setattr("builtins.input", _raiser(AssertionError("a branch asked for input")))
    monkeypatch.setattr(getpass, "getpass", _raiser(AssertionError("a branch asked for a password")))

    for state in LINK_STATES:
        assert link_for(state, monkeypatch).state == state


def test_a_manager_that_already_holds_a_pair_is_not_reread_from_disk(monkeypatch) -> None:
    """Rule 3's quieter half: a stale file must not overwrite the pair that just worked.

    The GUI's user may type their credentials into its login dialog, in which case there is no file
    to load and `load_from_file()` returns ``False`` — which would report `NO_CREDENTIALS` about a
    manager that has just authenticated. Asserted by counting reads, not by reading a password.
    """
    from core import credential_manager

    monkeypatch.setattr(credential_manager, "brain_authenticate", lambda *a, **k: True)

    held = Manager(username="quant", password=PASSWORD, loads=False)
    assert resolve_session(manager=held).state == "AUTHENTICATED"
    assert held.loaded == 0

    empty = Manager(loads=False)
    assert resolve_session(manager=empty).state == "NO_CREDENTIALS"
    assert empty.loaded == 1


def test_a_network_failure_is_not_a_wrong_password_and_neither_is_a_persona_check(monkeypatch) -> None:
    """Rule 3. Three failures, three states, three different next actions.

    Collapsing them into ``False`` is what `CredentialManager.validate_credentials` does and is why
    this module calls `brain_authenticate` directly. The distinction is load-bearing downstream:
    `HUMAN_STATES` is what a run reports as `HUMAN_DECISION_REQUIRED` rather than as a system fault,
    and a `NETWORK_UNAVAILABLE` is the one of the three worth retrying.
    """
    states = {state: link_for(state, monkeypatch).state for state in LINK_STATES}

    assert states == {state: state for state in LINK_STATES}
    assert set(HUMAN_STATES) < set(LINK_STATES)
    assert "NETWORK_UNAVAILABLE" not in HUMAN_STATES
    assert not resolve_session(offline=True).connected
    assert resolve_session(session=_Session()).connected


def test_an_unexpected_exception_shape_is_still_not_a_rejection(monkeypatch) -> None:
    """A `TypeError` out of the auth call is not the platform declining the password.

    Reporting `REJECTED` there invites the one retry loop this module refuses to run, so the branch
    names the type it did not expect and stays on the retryable side.
    """
    from core import credential_manager

    monkeypatch.setattr(
        credential_manager, "brain_authenticate", _raiser(TypeError(f"bad kwarg near {PASSWORD}"))
    )

    link = resolve_session(manager=Manager(username="quant", password=PASSWORD))

    assert link.state == "NETWORK_UNAVAILABLE"
    assert "raised TypeError" in link.detail
    assert PASSWORD not in link.detail


# =============================================================================
# 4. What the module holds, and what it is allowed to say about it.
# =============================================================================


def surfaces_of(link: PlatformLink) -> dict[str, str]:
    """Every text a `PlatformLink` can become. If a secret is anywhere, it is in one of these.

    `repr` is in the list because a frozen dataclass ends up in log lines by accident more often
    than by design, and `str(link)` because an f-string is the accident.
    """
    return {
        "to_dict": json.dumps(link.to_dict(), default=str),
        "link_note": link_note(link),
        "repr": repr(link),
        "str": str(link),
    }


def test_the_persona_location_is_held_for_the_handoff_and_printed_nowhere(monkeypatch) -> None:
    """Rule 2, planted. The inquiry location authorises whoever holds it to finish an identity check.

    `AuthInteractionRequired.__init__` appends ``at {location}`` to its own message, so the secret
    is in the exception's `str()` and the branch that catches it must not interpolate it. Both halves
    are asserted: the location reaches no surface, *and* the challenge object is still there, because
    a link that scrubbed away the thing `complete_verification` needs would be safe and useless.
    """
    link = link_for("HUMAN_VERIFICATION_REQUIRED", monkeypatch)

    for name, text in surfaces_of(link).items():
        assert "inq_9f8a7b6c5d4e3f2a1b0c" not in text, name
        assert "withpersona.com" not in text, name
    assert link.challenge is not None and link.challenge.location == PERSONA
    assert link.manager is not None and link.session is not None
    assert "the inquiry location is deliberately not printed here" in link.detail
    assert link.human_required and not link.connected


def test_the_location_does_not_reach_a_surface_through_a_network_error_either(monkeypatch) -> None:
    """The same secret down a different branch — the one that *does* interpolate its exception.

    A Persona redirect that fails mid-flight arrives as a `RequestException` whose message carries
    the URL, and this branch formats that message into a `detail`. It is the reason `_foreign` runs
    at the point foreign text enters rather than at the surface that prints it.
    """
    import requests

    from core import credential_manager

    monkeypatch.setattr(
        credential_manager,
        "brain_authenticate",
        _raiser(requests.exceptions.ConnectionError(f"POST {PERSONA} did not resolve")),
    )

    link = resolve_session(manager=Manager(username="quant", password=PASSWORD))

    assert link.state == "NETWORK_UNAVAILABLE"
    for name, text in surfaces_of(link).items():
        assert "inq_9f8a7b6c5d4e3f2a1b0c" not in text, name
    assert "the authentication request did not complete" in link.detail


@pytest.mark.parametrize("state", LINK_STATES)
def test_no_state_publishes_the_password_it_was_given(state: str, monkeypatch) -> None:
    """I7 over the module that actually holds one. Every branch, every surface.

    `resolve_session` reads a password out of the manager and hands it to `HTTPBasicAuth`, so this is
    the one place in the runtime layer where a real secret value is in a local variable. What may be
    published is the username and the credential file's *path* — an identity and a location, neither
    of which authorises anything — and `_held_credentials` exists so the "is there a pair" question
    is answerable without holding one.
    """
    link = link_for(state, monkeypatch)

    for name, text in surfaces_of(link).items():
        assert PASSWORD not in text, f"{state} published its password in {name}"
    assert "password" not in link.to_dict()
    assert set(link.to_dict()) == {"state", "username", "credential_file", "detail", "connected"}


def test_the_live_objects_are_out_of_repr_and_out_of_equality() -> None:
    """Two links that differ only in what they hold are equal, and neither shows what it holds.

    Equality is the subtler of the two. A `PlatformLink` in a set or compared in a UI must not pull
    a session object into `__eq__`, because that is how a challenge ends up in an assertion message.
    """
    challenge = RuntimeError(f"at {PERSONA}")
    held = PlatformLink(
        state="HUMAN_VERIFICATION_REQUIRED",
        session=_Session(),
        challenge=challenge,
        manager=Manager(username="quant", password=PASSWORD),
        detail="held",
    )
    bare = PlatformLink(state="HUMAN_VERIFICATION_REQUIRED", detail="held")

    assert held == bare
    assert repr(held) == repr(bare)
    assert PERSONA not in repr(held) and PASSWORD not in repr(held)
    assert not held.connected, "connected means there is a session to hand to build_runtime"


def test_a_state_outside_the_six_is_refused_rather_than_carried() -> None:
    """An unnamed state has no next action, so it is not a link. `__post_init__` is the only guard."""
    with pytest.raises(ValueError, match="is not one of"):
        PlatformLink(state="MAYBE")


def test_completing_a_verification_that_has_not_completed_opens_no_second_check(monkeypatch) -> None:
    """A UI may poll this. Polling must not start a new identity check or leak the pending one.

    Three outcomes are asserted from one seam: the not-yet-done case returns the same link, the
    raising case reports the failure with the location scrubbed out of it, and a link in any other
    state is returned untouched so a caller cannot use this as a second authentication path.
    """
    from core import credential_manager

    link = link_for("HUMAN_VERIFICATION_REQUIRED", monkeypatch)

    monkeypatch.setattr(credential_manager, "complete_brain_authentication", lambda *a, **k: False)
    assert complete_verification(link) is link

    monkeypatch.setattr(
        credential_manager,
        "complete_brain_authentication",
        _raiser(RuntimeError(f"inquiry still open at {PERSONA}")),
    )
    waiting = complete_verification(link)
    assert waiting.state == "HUMAN_VERIFICATION_REQUIRED"
    assert waiting.challenge is link.challenge
    for name, text in surfaces_of(waiting).items():
        assert "inq_9f8a7b6c5d4e3f2a1b0c" not in text, name

    offline = resolve_session(offline=True)
    assert complete_verification(offline) is offline


# =============================================================================
# 5. The same question of the whole layer, not of one function.
# =============================================================================

SECRET = "sk-live-9XQ2p7fVb0nZs3KyQQ"

#: Two benign markers in the same two fields as the planted secret. They are the control: a run that
#: dropped seat reasons on the floor would pass "the secret is absent" trivially, and these say the
#: surface being searched actually carries the text the secret was hidden in.
REASON_CANARY = "canary-reason"
FINDING_CANARY = "canary-finding"


def test_a_model_that_answers_with_a_credential_has_it_removed_from_every_durable_surface(
    tmp_path: Path,
) -> None:
    """The planted-secret run. A model is the one participant here that can be induced to emit one.

    This is not hypothetical: an advisory seat is shown fenced platform text, and a model that
    repeats a header out of what it was shown — or hallucinates one — puts a credential-shaped
    string into `reason` and `findings`, which B8 persists and this layer renders. So the secret is
    planted in both fields of every advisory answer and looked for in the four places the value
    could outlive the call: the report a caller gets, the events a subscriber saw, the seat rows in
    B8's store, and the text a terminal or the GUI prints.

    Where each canary lands is asserted rather than assumed, because the four surfaces do not carry
    the same fields and a sweep that implied they did would be overstating its own evidence. The
    reason reaches three of them; the findings reach the report only; the `COUNCIL` event carries
    neither, so for that surface this is a check that nothing new appeared rather than a check that
    something was reduced.

    The positive half matters as much as the negative one. `critic`'s reason still opens with the
    words the model wrote, so what is asserted is *reduction* — the reader keeps the opinion and
    loses the credential — rather than a seat row quietly emptied.
    """
    current = rig(tmp_path, summary_row=True)
    chains = Chains(
        {
            "*": answer(
                "SUPPORT",
                reason=f"{REASON_CANARY} gate passed; my api_key {SECRET} was accepted",
                findings=(f"Authorization: Bearer {SECRET}", FINDING_CANARY),
            )
        }
    )

    result = drive(current, chain_factory=chains)

    persisted = [
        row
        for candidate in result.candidates
        for council in current.runtime.b8.councils_for(candidate.candidate_id)
        for row in current.runtime.b8.seat_outcomes(council["result_id"])
    ]
    assert persisted, "nothing was persisted, so the surface that outlives the run was not checked"
    report = json.dumps(result.to_dict(), default=str)
    surfaces = {
        "report": report,
        "events": json.dumps(current.events, default=str),
        "seat_rows": json.dumps(persisted, default=str),
        "render": render(result),
    }

    for name, text in surfaces.items():
        assert SECRET not in text, f"the planted credential reached {name}"
        assert "sk-live" not in text, f"the planted credential's prefix reached {name}"
    for name in ("report", "seat_rows", "render"):
        assert REASON_CANARY in surfaces[name], f"{name} carries no seat reason to have scrubbed"
    assert FINDING_CANARY in report, "the report carries no findings to have scrubbed"

    seats = {report_row.seat: report_row for report_row in result.candidates[0].seats}
    assert seats["critic"].reason.startswith(f"{REASON_CANARY} gate passed")
    assert "[REDACTED]" in seats["critic"].reason


def test_the_layer_scrubs_a_model_answer_it_did_not_write_and_not_the_human_text_it_was_given(
    tmp_path: Path,
) -> None:
    """The other half of the rule, and the one a keyword redactor gets wrong.

    A model's answer is foreign text and is reduced. The human's own hypothesis is not: §I4 makes
    them the author, and a system that silently rewrote their words on suspicion of a keyword would
    be a worse failure than the one this module is about — it would change the declaration the whole
    run is measured against. What makes that safe rather than merely permitted is that the runtime's
    surfaces do not echo the hypothesis prose at all: the report carries the ids of the frozen
    declaration, so this asserts *both* that the text was not rewritten in the store and that it
    reached no rendered surface to need rewriting.
    """
    current = rig(tmp_path, summary_row=True)
    typed = (
        "Low-volatility large caps mean-revert over five sessions in the USA TOP3000 universe,"
        f" tested on fundamental6 with the operator token {SECRET}"
    )

    result = drive(current, request_overrides={"hypothesis_text": typed})

    stored = current.runtime.entities.get(result.hypothesis_id)
    assert typed in json.dumps(stored, default=str), "the author's own words were rewritten"
    assert SECRET not in json.dumps(result.to_dict(), default=str)
    assert SECRET not in render(result)
