"""What B8's assistant refuses, spelled as types — and one of them cannot be caught at runtime.

B2 built the typed surface: `permissions.py` has the matrix, `tools.py` has the inert catalogue.
B8 wires it, and wiring is where the interesting failures are. Every class here is one row of
§18's authorisation table or one rule of §17 turned into something a caller can catch, with the
deliberate exception noted below.

The family, and the failure each one prevents:

- :class:`CapabilityDenied` — `B8.md` test 56: "every denied tool refuses with `TOOL_DENIED`",
  so that is the `code`, not a prettier one. Carries the tool name **as it was asked for**,
  including a name that does not exist: §5.9's last line is "every denial is audited, including
  denials of tools that do not exist — an attempt to call an unknown tool is itself signal."
- :class:`CapabilityWallBreached` — the import-time assertion in `capability_wall.py` failed. Not
  really catchable in the normal sense, and that is the point: §5.9 wants a poisoned capability set
  to *prevent startup*, and §24 step 12 says "a failed assertion prevents startup". Raised during
  module import, so the only handler is a human.
- :class:`ExecutionRefused` — something asked the assistant to *do* the thing rather than propose
  it. §9.1: "Execute: nothing. Ever." There is no branch in `tool_router` that could reach an
  executor, so this exists for the named refusals — the same device `core/security` uses for
  `refuse_to_read_a_key`, and for the same reason: absence explains nothing to the next reader.
- :class:`HypothesisOrigination` — `2.md:3499` is the one compliance line with account termination
  attached, and §9.4 states it as prose: the assistant "may critique, vary, or refine a **human**
  hypothesis. It may not invent one and carry it forward." A separate class rather than a
  `CapabilityDenied` with a special reason, because the two are read by different people: a denied
  tool is a routing fact, and this is a compliance boundary someone will have to explain.
- :class:`QueryNotTyped` — S-10: "no SQL string, no code, no free-text predicate reaches the
  database". Raised at *construction* of the query, not at execution, so an untyped predicate never
  becomes a value that something later might run.
- :class:`UnknownQueryField` — E-49. Its details list the fields that *are* valid, because a
  refusal that does not is a refusal the model answers by guessing again.
- :class:`QueryUnbounded` — S-11: the limit is applied "in the query, not after". An unbounded
  spec is refused rather than silently capped, since a spec the engine quietly rewrote is not the
  spec §9.2 shows back to the user.
- :class:`AnswerUncited` — F-34 and S-13: "an uncited answer is **rejected**, not annotated". The
  `code` is `REJECTED_UNCITED` because that is the string `B8.md` §9.8 names for the outcome.
- :class:`CitationMismatch` — F-35: "the AI cites a hash that is not the packet's". Distinct from
  the above because the two say different things about the model: no citation is a model that did
  not try, and a wrong hash is a model that cited something it was not given.
- :class:`PacketDominated` — S-12 and SEC-22. One retrieved document over its share of a context
  packet is "the cheapest defence against a stuffed document", and the defence only works if
  building the packet fails rather than truncating quietly.
- :class:`ResponseTooLarge` — S-21: refused "**before** parsing, on the decompressed size".
- :class:`SchemaLoosened` — §16.3 rule 2: "a schema failure is never re-sampled with a looser
  schema. Retry the same schema, or fail." Raised when a retry is offered a different schema than
  the attempt it is retrying, which is the mechanical form of that rule.
- :class:`RetrievalOutOfOrder` — §9.5 and test 225: "deterministic retrieval **first**, model
  second". A question that reaches a model before retrieval has run is an injection channel with
  the evidence step skipped.
- :class:`AuthorizationDenied` — SEC-19: one of §18's "nobody" rows, refused "for every caller,
  **including an admin-shaped one**". `authorization.py` raises it without reading the caller, which
  is the only version of that rule that survives the next feature request.
- :class:`OverrideNotAudited` — SEC-20: an override with no reference to the row recording it.
  §18 grants two capabilities "with an audit row", and the clause is not decorative.

Two things that are deliberately **not** errors here.

`PROVIDER_UNAVAILABLE` is a *status on an answer*, not an exception. `B8.md` §9.6 is explicit —
"no gateway reachable → `PROVIDER UNAVAILABLE`, fall back to read-only deterministic queries. **A
model outage must never break the UI**" — and an exception is how a model outage becomes a blank
screen. `contracts.AnswerStatus` carries it instead.

A tool that is *known and permitted* but has no resolver is also not an error: B2's `ToolSurface`
answers `NOT_FOUND` on a `ToolResult`, and turning that into an exception here would make a missing
wiring look like a policy refusal.

`B8Error` is the base, so every message and detail is scrubbed by B7's redactor in the constructor
(SEC-09) and truncated at `MAX_TEXT_CHARS`. That matters for this family in one specific way:
these are the errors most likely to be raised with a *model's own words* in a detail, and a model
that has been fed a poisoned document is a model that may repeat it.
"""

from __future__ import annotations

from ..b8_errors import B8Error

__all__ = [
    "AIInterfaceError",
    "AnswerUncited",
    "AuthorizationDenied",
    "CapabilityDenied",
    "CapabilityWallBreached",
    "CitationMismatch",
    "ExecutionRefused",
    "HypothesisOrigination",
    "OverrideNotAudited",
    "PacketDominated",
    "QueryNotTyped",
    "QueryUnbounded",
    "ResponseTooLarge",
    "RetrievalOutOfOrder",
    "SchemaLoosened",
    "UnknownQueryField",
]


class AIInterfaceError(B8Error):
    """Base for every refusal in `core/ai_interface`.

    Its own family rather than a reuse of `SecurityError`, because these refusals are mostly
    *correct outcomes* that the UI has to render to a researcher — a denied tool, an uncited
    answer — while a security refusal is usually something an operator has to act on.
    """

    code = "AI_INTERFACE_ERROR"


class CapabilityDenied(AIInterfaceError):
    """A tool outside the wall was reached for (`B8.md` test 56, §5.9, SEC-21).

    The tool name travels in the details exactly as it arrived. A name nobody defined is the most
    interesting kind of denial and the one a normaliser would erase.
    """

    code = "TOOL_DENIED"


class CapabilityWallBreached(AIInterfaceError):
    """`capability_wall.py`'s import-time assertion failed (§5.9, §24 step 12).

    Raised while the module is being imported, so it surfaces as an `ImportError` chain and the
    process does not start. That is the requirement: a capability set that has drifted from B2's
    matrix must not be a warning in a log that a running system ignores.
    """

    code = "CAPABILITY_WALL_BREACHED"


class ExecutionRefused(AIInterfaceError):
    """Something asked the assistant to execute rather than propose (§9.1, invariants I1/I2).

    "The model proposes. The human confirms. The control plane executes. Three parties, and the
    model is never two of them." (§9.3.)
    """

    code = "EXECUTION_REFUSED"


class HypothesisOrigination(AIInterfaceError):
    """The assistant was asked to originate a hypothesis (`2.md:3499`, §9.4, §29.1).

    The compliance line, not a capability question: "automation for redundant tasks" is permitted
    and "automation as a source of alpha ideas" is prohibited with account termination attached.
    Refining a human's hypothesis stays allowed; that is what makes this checkable.
    """

    code = "HYPOTHESIS_ORIGINATION_DENIED"


class QueryNotTyped(AIInterfaceError):
    """A predicate that is not a typed filter (S-10, §6.6, `B8.md` test 51).

    Raised at construction. A raw string predicate that survives construction is a string
    something downstream may one day interpolate, and the whole point of §6.6 is that no such
    string exists.
    """

    code = "QUERY_NOT_TYPED"


class UnknownQueryField(AIInterfaceError):
    """A field name the read-model schema does not have (E-49).

    Details include the valid names for the entity. A model told only "unknown field" retries with
    another guess; a model told the schema stops guessing.
    """

    code = "QUERY_FIELD_UNKNOWN"


class QueryUnbounded(AIInterfaceError):
    """A query without a bound, or past the hard maximum (S-11).

    Refused rather than capped. §9.2 shows the resolved query back to the user, and a spec the
    engine silently rewrote is not the spec that ran.
    """

    code = "QUERY_LIMIT_UNBOUNDED"


class AnswerUncited(AIInterfaceError):
    """An answer with no citation into the packet (F-34, S-13, `B8.md` §9.8).

    Rejected, not annotated. An annotation is a footnote a researcher can overlook; a rejection is
    a thing they have to deal with, which is the correct weight for "the model said something the
    evidence does not support".
    """

    code = "REJECTED_UNCITED"


class CitationMismatch(AIInterfaceError):
    """A citation naming a hash that is not this packet's (F-35).

    Audited as a citation failure, per F-35's second half. Kept distinct from
    :class:`AnswerUncited` because a wrong hash is a different kind of wrong from no hash.
    """

    code = "CITATION_PACKET_MISMATCH"


class PacketDominated(AIInterfaceError):
    """One document over its share of a context packet (S-12, SEC-22).

    Raised rather than truncated: a packet that silently dropped the tail of a stuffed document
    still gave the model the head of it, and the head is where an instruction would be.
    """

    code = "PACKET_DOCUMENT_DOMINATES"


class ResponseTooLarge(AIInterfaceError):
    """An oversized response, refused before parsing (S-21).

    On the **decompressed** size, because a small compressed body that expands to hundreds of
    megabytes is the shape this rule exists for.
    """

    code = "RESPONSE_TOO_LARGE"


class SchemaLoosened(AIInterfaceError):
    """A retry was offered a looser schema than the attempt it retries (§16.3 rule 2).

    "Loosening on retry is how an unparseable answer becomes an accepted one." The check is
    mechanical — the retry's schema fingerprint must equal the original's — so the rule survives
    the good intentions of whoever adds the retry.
    """

    code = "SCHEMA_LOOSENED"


class RetrievalOutOfOrder(AIInterfaceError):
    """A model was reached before deterministic retrieval ran (§9.5, test 225).

    §9.5 says to copy `consultant_chat.py`, "which already gets this right". The ordering is the
    defence: a question that goes straight to a model has no evidence to be checked against, so
    every later citation check becomes unfalsifiable.
    """

    code = "RETRIEVAL_AFTER_MODEL"


class AuthorizationDenied(AIInterfaceError):
    """One of §18's "nobody" rows was reached for (SEC-19).

    Raised without consulting the caller. §18's closing note is that changing a `NOT_EVALUATED` to a
    pass and promoting a denied tool are "the kind of thing a future admin override feature would
    casually add", and the defence against that is a refusal with no caller branch in it — an
    `is_admin` check cannot be added to code that never reads who asked.
    """

    code = "AUTHORIZATION_DENIED"


class OverrideNotAudited(AIInterfaceError):
    """A human override with no audit row behind it (SEC-20).

    §18 grants two rows *"with an audit row"*, and the phrase is one clause rather than two: an
    authorised sweep round nobody can trace back to whoever authorised it is the same unreviewable
    state as an unauthorised one, discovered later and harder.
    """

    code = "OVERRIDE_NOT_AUDITED"
