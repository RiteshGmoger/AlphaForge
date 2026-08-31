"""What B8's security layer refuses, spelled as types — and the first one refuses *its own caller*.

§19 is I7 in eleven checkable points, and the point this file exists to make executable is
number 2: "`select_key` returns an **opaque handle**; the key is never returned, logged, or
stored on a model." A handle that could be asked for the key would be a key with an extra step,
so :class:`CredentialWouldLeak` is raised by named methods that exist only to raise — the same
device `core/sentinel/errors.py` uses for checklist item 49, and for the same reason. A reader
adding "just a `.value` property" under time pressure meets a sentence explaining why not;
absence explains nothing.

The rest, and the failure each one prevents:

- :class:`PoolExhausted` — §10.1 rule 4: "the endpoint dies only when **every** key is cooling".
  E-53 and F-38/F-41 make the consequence explicit: `PROVIDER_UNAVAILABLE`, fall back to
  read-only deterministic queries, **not** a retry storm. So exhaustion is a typed refusal a
  caller can catch and answer, never a `None` that reads as "no keys configured".
- :class:`KeyUnknown` — a fingerprint nobody registered. Separate from exhaustion because a typo
  in a gateway name and a gateway under load want opposite responses, and one `None` for both is
  how a misconfiguration spends a week looking like rate limiting.
- :class:`FingerprintMalformed` — anything that is not the six lowercase hex characters
  `fp6` produces. §11.6's column `GLOB` refuses the same shape at the database; this is the
  application half, and it is the half that fires *before* a whole key is passed around in a
  variable named `fingerprint`.
- :class:`LeakDetected` — §19.7's write path found a credential-shaped string in something about
  to be persisted. Raised, not logged: logging it would put the value in the log, which is the
  leak. §19's closing note — "`LEAK_GUARD_TRIGGERED` must not quote the string it found" — is why
  this error carries a location and an `fp6` and never the match.
- :class:`BackoffNotElapsed` — a scope was asked to proceed before its `retry_after`. §21 rule 3
  and S-14: the wait is process-global, so "I personally have not slept" is not the question the
  row answers.
- :class:`ScopeMalformed` — a backoff scope that is blank or not a name. The row's primary key is
  the scope, so a blank one silently merges every gateway's backoff into one.

`B8Error` is the base, so every message and every detail goes through `scrub` in the
constructor — which matters more here than anywhere else in B8: these are the exceptions most
likely to be raised with a key in a local variable, and SEC-06 and SEC-09 are about exactly
that traceback.
"""

from __future__ import annotations

from ..b8_errors import B8Error

__all__ = [
    "BackoffNotElapsed",
    "CredentialWouldLeak",
    "FingerprintMalformed",
    "KeyUnknown",
    "LeakDetected",
    "PoolExhausted",
    "ScopeMalformed",
    "SecurityError",
]


class SecurityError(B8Error):
    """Base for every refusal in `core/security`.

    Its own family rather than a reuse of `StoreRefused`, because the two are read by different
    people: a store refusal is a defect in a writer, and a security refusal is usually a correct
    outcome that a human or the UI has to be told about — an exhausted endpoint, a scope still
    waiting, a value that must not be written.
    """

    code = "SECURITY_ERROR"


class CredentialWouldLeak(SecurityError):
    """Something asked for the key itself. §19 rules 1-3: there is nothing to ask.

    The realistic caller is not malicious. It is a debugger printing a handle, a log line
    formatting one, or a dataclass `repr` doing what dataclass `repr`s do — which is why §19 rule
    5 requires the override and SEC-05 asserts it exists. This error is what the override raises
    instead of returning a string that happens to be safe today.
    """

    code = "CREDENTIAL_WOULD_LEAK"


class PoolExhausted(SecurityError):
    """Every key on this endpoint is cooling, disabled, or at its limit (§10.1 rule 4, E-53).

    Carries the gateway, the model, and how many keys were considered — never a fingerprint list
    long enough to be a fingerprint of the pool. F-41 is the rule this error enforces by being
    raised rather than retried: "every chain link is exhausted → `PROVIDER_UNAVAILABLE`, not a
    retry storm."
    """

    code = "POOL_EXHAUSTED"


class KeyUnknown(SecurityError):
    """A fingerprint that is not in the pool for this endpoint."""

    code = "KEY_UNKNOWN"


class FingerprintMalformed(SecurityError):
    """Not six lowercase hex characters (§11.6, SEC-11).

    Refused rather than normalised. The value a caller most plausibly passes by mistake is the
    whole key, and "truncate it to six characters" would store the first six characters of a
    credential in a column named `fingerprint` and call it compliance.
    """

    code = "FINGERPRINT_MALFORMED"


class LeakDetected(SecurityError):
    """A credential-shaped string reached the write path (§19.7).

    Details are a field name, an offset, and the `fp6` of what was found — the same three things
    `LEAK_GUARD_TRIGGERED` carries. §19's closing paragraph is the whole argument: "an alert that
    reports a leak by including the leaked value copies the secret into the audit log, the alert
    channel, and probably an email."
    """

    code = "LEAK_DETECTED"


class BackoffNotElapsed(SecurityError):
    """This scope may not be called yet; the row says when it may (§21 rule 3, S-14)."""

    code = "BACKOFF_NOT_ELAPSED"


class ScopeMalformed(SecurityError):
    """A backoff scope that is blank, padded, or not a stable name.

    The scope is `sec_backoff`'s primary key, so a blank one merges every gateway's backoff into a
    single row and a padded one splits one gateway's into two. Both failures are invisible until
    the day a backoff does not apply to the worker that needed it.
    """

    code = "SCOPE_MALFORMED"
