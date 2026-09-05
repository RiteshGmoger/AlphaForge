"""A hypothesis with *no expression*, driven to a terminal state. The autonomous path.

`test_runtime_integration.py` enters at `core.runtime.run` with an expression, a universe and a
dataset already named, and proves the pipeline behind them. This module removes those three and
proves the part that has to happen first: the catalogue is swept, B6's funnel narrows it, an
expression is composed from fields that provably exist, and only then is anything frozen.

Nothing here reaches a network. The platform's `/data-fields` pager is scripted — the one seam
`FieldCatalogue` calls for a live snapshot — and B7's own `ReadGateway`/`Handle` doubles answer
everything after it. `Meter` raises on `_http_request`, so a test that quietly performed a
catalogue GET fails instead of passing for the wrong reason.

Three defects are pinned here as regressions, all three of which a green suite reported as fine:

* `build_runtime` passed `transport=` and never `fetcher=`, so a runtime built with a real
  session held a metered transport, a catalogue that could not use it and an `UNAVAILABLE`
  snapshot with zero fields (`test_the_pin_pages_data_fields_through_the_metered_transport`).
* `PreregistrationStore` defaulted to the governance database while `fld_funnel_run`'s foreign
  key requires B5's table in the *fields* database, so every real `RUN_FIELD_FUNNEL` died with
  `PreregistrationNotFrozen` against a prereg that was in fact `FROZEN`
  (`test_the_funnel_runs_inside_scouting_and_records_seven_stages`).
* An undeclared `target_pyramid_bucket` was frozen as the literal string `NOT_DECLARED`, which
  stage 5 read as a bucket name no field can be in and rejected every field for missing
  (`test_an_undeclared_pyramid_bucket_rejects_nobody`).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from core.compliance.untrusted_text import FENCE_CLOSE, FENCE_OPEN
from core.contracts.commands import COMMAND_SPECS
from core.entities.models import Hypothesis
from core.fields.funnel import config_from_prereg
from core.queue import job_kinds
from core.runtime import ResearchInput, build_runtime, run
from core.runtime.discovery import pin_catalogue, scope_for
from core.runtime.intake import IntakeRefused
from core.runtime.proposer import _expression_from
from core.runtime.result import (
    HUMAN_DECISION_REQUIRED,
    SYSTEM_BLOCKED,
    TERMINAL_STATES,
)
from core.simulation.contracts import PlatformResponse

from .b7_support import Clock, ReadGateway, progress
from .test_runtime_integration import (
    ALPHAS,
    AUTHOR,
    HYPOTHESIS,
    Meter,
    index_body,
    record_set_responses,
    record_sets,
    simulation_response,
)
from .test_simulation_jobs import Handle

@pytest.fixture(autouse=True)
def _clean_registry():
    """B4's handler registry is process-global and `build_runtime` fills it."""
    job_kinds.clear_handlers()
    yield
    job_kinds.clear_handlers()


class Catalogue:
    """`/data-fields`, scripted: one page, three fields, two datasets.

    The shape is the platform's own — `{count, results}` with `id`, `description`, `dataset`,
    `category`, `coverage` and `type` per row — because `FieldCatalogue._live_fetch` reads those
    keys and a row shaped by this module rather than by the platform would test the shape it was
    given. `field_details` answers `{}`: the pin needs no per-field detail call, and returning
    invented detail here would put numbers into stage 4 that nobody measured.
    """

    ROWS: tuple[dict[str, Any], ...] = (
        {"id": "close", "description": "daily close price", "dataset": "price_volume",
         "category": "Price Volume", "coverage": 0.99, "type": "MATRIX"},
        {"id": "volume", "description": "daily traded volume", "dataset": "price_volume",
         "category": "Price Volume", "coverage": 0.98, "type": "MATRIX"},
        {"id": "assets", "description": "total assets", "dataset": "fundamental6",
         "category": "Fundamental", "coverage": 0.91, "type": "MATRIX"},
    )

    def __init__(self, rows: tuple[dict[str, Any], ...] | None = None) -> None:
        self.rows = list(self.ROWS if rows is None else rows)
        self.calls: list[dict[str, Any]] = []

    def page_data_fields(
        self, *, region: str, delay: int, universe: str, instrument_type: str,
        offset: int = 0, limit: int = 50, transport: Any = None, **filters: Any,
    ) -> dict[str, Any]:
        self.calls.append({
            "region": region, "delay": delay, "universe": universe,
            "instrument_type": instrument_type, "offset": offset, "limit": limit,
            "transport": type(transport).__name__, "filters": dict(filters),
        })
        return {"count": len(self.rows), "results": self.rows[offset:offset + limit]}

    def field_details(self, field_id: str, **kwargs: Any) -> dict[str, Any]:
        return {}


class Rig:
    """One composed runtime, its scripted catalogue, and every event it emitted."""

    def __init__(self, runtime: Any, catalogue: Catalogue, handle: Handle,
                 events: list[tuple[str, dict[str, Any]]]) -> None:
        self.runtime = runtime
        self.catalogue = catalogue
        self.handle = handle
        self.events = events

    def names(self) -> list[str]:
        return [name for name, _ in self.events]

    def sink(self, name: str, payload: Any) -> None:
        """`run`'s own `on_event`. The runtime's sink and the run's sink are two different
        parameters — the `RUNTIME_*` events are emitted by the controller, not by a store — so a
        test that reads only the runtime's list sees the funnel and misses the decision to run it.
        """
        self.events.append((name, dict(payload)))

    def first(self, name: str) -> dict[str, Any]:
        for emitted, payload in self.events:
            if emitted == name:
                return payload
        raise AssertionError(f"{name} was never emitted; the run emitted {self.names()}")


def rig(tmp_path: Path, *, catalogue: Catalogue | None = None,
        metered: bool = True, summary_row: bool = True) -> Rig:
    """The whole application with a scripted `/data-fields` pager attached.

    This is `test_runtime_integration.rig` plus the one argument that module has no use for. It
    is a second builder rather than an edit to that one because the two make different claims:
    there, no catalogue call may happen at all; here, exactly one must.
    """
    sets = record_sets(summary_row=summary_row)
    children = list(ALPHAS)
    events: list[tuple[str, dict[str, Any]]] = []
    gateway = ReadGateway(
        progress("COMPLETE", children=children),
        simulations={child: simulation_response(ALPHAS[child]) for child in children},
        alphas={alpha: PlatformResponse(http_status=200, body_shape={"id": alpha})
                for alpha in ALPHAS.values()},
        index={alpha: PlatformResponse(http_status=200, body_shape=index_body(sets))
               for alpha in ALPHAS.values()},
        record_sets=record_set_responses(sets),
    )
    handle = Handle()
    pager = Catalogue() if catalogue is None else catalogue
    meter = Meter() if metered else None
    runtime = build_runtime(
        root=tmp_path,
        gateway=gateway,
        handle=handle,
        quartermaster=meter,
        fetcher=pager,
        release=lambda key, reason: handle.release(key, reason=reason),
        clock=Clock(),
        on_event=lambda name, payload: events.append((name, dict(payload))),
    )
    return Rig(runtime, pager, handle, events)


def research(**overrides: Any) -> ResearchInput:
    """A hypothesis, an author, a region — and deliberately nothing else.

    No `expression`, so one has to be composed. No `universe`, so one has to be derived from the
    region. No `datasets`, so the bound has to be read off a real snapshot. Those three omissions
    are the whole subject of this module; `region` stays because no file in this repository
    documents a default one, and guessing it would be this test inventing the market.
    """
    fields: dict[str, Any] = {
        "hypothesis_text": HYPOTHESIS,
        "author": AUTHOR,
        "region": "USA",
        "sweep_grid": {"decay": [0, 4]},
        "max_rounds": 1,
        "max_variants": 2,
        "trial_budget": 40,
    }
    fields.update(overrides)
    return ResearchInput(**fields)


def test_a_hypothesis_with_no_expression_reaches_a_terminal_state(tmp_path):
    """The headline claim: research text in, terminal state out, nothing typed in between."""
    current = rig(tmp_path)
    result = run(research(), runtime=current.runtime, on_event=current.sink)

    assert result.state in TERMINAL_STATES
    assert result.state == HUMAN_DECISION_REQUIRED, result.reason
    assert result.stop_reasons == ("MAX_ROUNDS",)
    assert result.candidates, "a run that reached a decision has something to decide about"
    assert result.preregistration_id and result.hypothesis_version_id
    # The expression was composed by the runtime, so every candidate carries one nobody typed.
    assert all(candidate.expression for candidate in result.candidates)
    assert all(candidate.awaiting for candidate in result.candidates)


def test_the_pin_pages_data_fields_through_the_metered_transport(tmp_path):
    """The catalogue swept, once, through B4's meter — the seam `build_runtime` used to omit.

    Before `_catalogue_fetcher` existed this call count was zero and the snapshot came back
    `UNAVAILABLE` with no fields, in a runtime that held a perfectly good metered transport.
    """
    current = rig(tmp_path)
    run(research(), runtime=current.runtime, on_event=current.sink)

    assert len(current.catalogue.calls) == 1, current.catalogue.calls
    call = current.catalogue.calls[0]
    assert call["region"] == "USA"
    assert call["transport"] == "MeteredReadTransport"
    pinned = current.first("RUNTIME_CATALOGUE_PINNED")
    assert int(pinned["field_count"]) == len(Catalogue.ROWS)
    assert pinned["snapshot_status"] != "UNAVAILABLE"


def frozen_declaration(current: Rig) -> dict[str, Any]:
    """B5's frozen `fields` mapping for the run that just happened.

    Read through the funnel run row rather than through `RunResult.preregistration_id`, which is
    B4's *entity* id — a different record with a different identifier, and `Intake`'s docstring
    says so explicitly. The funnel row carries B5's id because its foreign key requires it.
    """
    rows = current.runtime.fields.run_rows()
    assert rows, "no funnel run was recorded, so there is no preregistration to read"
    record = current.runtime.preregistrations.get(str(rows[-1]["preregistration_id"]))
    return dict(record.fields)


def test_the_composed_expression_names_only_fields_the_platform_listed(tmp_path):
    """A composed expression is checked against the pin, so it cannot name a field that is not
    in it. That is the difference between composing an expression and inventing one."""
    current = rig(tmp_path)
    result = run(research(), runtime=current.runtime, on_event=current.sink)

    listed = {str(row["id"]) for row in Catalogue.ROWS}
    expression = result.candidates[0].expression
    assert expression
    assert any(name in expression for name in listed), expression
    declared = frozen_declaration(current)
    assert set(declared["allowed_datasets"]) <= {str(row["dataset"]) for row in Catalogue.ROWS}
    assert declared["allowed_datasets"], "an empty dataset bound bounds the search to nothing"



def test_the_funnel_runs_inside_scouting_and_records_seven_stages(tmp_path):
    """B6's funnel ran, durably, in a real composed runtime.

    `fld_funnel_run` stayed empty in every real run before the controller called `narrow`, and
    then dead-lettered with `PreregistrationNotFrozen` against a `FROZEN` preregistration until
    `PreregistrationStore` was moved onto the fields database — `fld_funnel_run`'s foreign key
    names `gov_preregistration` in *that* file, and a foreign key cannot reach across databases.
    Seven stage rows and a non-empty shortlist are what both fixes together buy.
    """
    current = rig(tmp_path)
    result = run(research(), runtime=current.runtime, on_event=current.sink)

    completed = current.first("RUNTIME_FUNNEL_COMPLETED")
    assert completed["funnel_status"] == "COMPLETE"
    assert int(completed["stage_count"]) == 7
    assert int(completed["shortlist_size"]) > 0

    rows = list(current.runtime.fields.stage_rows(str(completed["funnel_run_id"])))
    assert [int(row["stage"]) for row in rows] == [1, 2, 3, 4, 5, 6, 7]
    assert [row["name"] for row in rows] == [
        "availability", "genius_tier", "type", "coverage",
        "pyramid_category", "ranked_retrieval", "semantic_screen",
    ]
    # Stage 7 is the model stage and no screener is configured offline, so it records why it did
    # not run rather than passing fields off as screened.
    assert rows[-1]["source"] == "SKIPPED_MODEL_UNAVAILABLE"
    assert result.state == HUMAN_DECISION_REQUIRED


def test_an_undeclared_pyramid_bucket_rejects_nobody(tmp_path):
    """The sentinel a human reads must not become a threshold a filter enforces.

    `target_pyramid_bucket` is one of four research choices `ResearchInput` leaves at the visible
    non-value `NOT_DECLARED`, and it is the only one a deterministic filter reads. Frozen as that
    literal string it was a bucket name no field can be in: `stage5_pyramid` compared every
    field's categories against `"NOT_DECLARED"`, rejected all of them `WRONG_PYRAMID_CATEGORY`,
    and a full snapshot produced an empty shortlist while every stage reported `COMPLETE`. The
    fix is at the write, not at the comparison — `FunnelConfig.target_bucket=None` already means
    "the preregistration did not say", and B6's own harnesses spell it `None`.
    """
    current = rig(tmp_path)
    run(research(), runtime=current.runtime, on_event=current.sink)

    declared = frozen_declaration(current)
    assert declared["target_pyramid_bucket"] is None
    assert "target_pyramid_bucket" in declared["undeclared_research_choices"]

    rows = current.runtime.fields.run_rows()
    config = config_from_prereg(
        current.runtime.preregistrations.get(str(rows[-1]["preregistration_id"]))
    )
    assert config.target_bucket is None

    stages = {int(row["stage"]): row for row in current.runtime.fields.stage_rows(rows[-1]["run_id"])}
    assert int(stages[5]["rejection_count"]) == 0
    assert int(stages[5]["output_count"]) == int(stages[5]["input_count"]) == len(Catalogue.ROWS)
    # Stages 6 and 7 are downstream of 5, so the blanket rejection starved them too.
    assert int(stages[6]["input_count"]) == len(Catalogue.ROWS)
    assert int(stages[7]["output_count"]) == len(Catalogue.ROWS)


def test_a_declared_bucket_still_screens(tmp_path):
    """The threshold was not relaxed to fix the sentinel: a bucket that *is* declared rejects the
    fields outside it, and the fields inside it survive."""
    current = rig(tmp_path)
    run(research(target_pyramid_bucket="Fundamental"),
        runtime=current.runtime, on_event=current.sink)

    declared = frozen_declaration(current)
    assert declared["target_pyramid_bucket"] == "Fundamental"
    assert "target_pyramid_bucket" not in declared["undeclared_research_choices"]

    rows = current.runtime.fields.run_rows()
    stages = {int(row["stage"]): row for row in current.runtime.fields.stage_rows(rows[-1]["run_id"])}
    outside = [row for row in Catalogue.ROWS if row["category"] != "Fundamental"]
    assert int(stages[5]["rejection_count"]) == len(outside)
    assert int(stages[5]["output_count"]) == len(Catalogue.ROWS) - len(outside)


class Chain:
    """A model chain that answers from a script, and records what it was asked.

    `complete` is the whole of `core.model_chain`'s surface that `model_proposal` uses. There is
    deliberately no `api_key`, no `session` and no `base_url` on it: a module that reached for a
    credential to talk to a model would fail here rather than in production.
    """

    def __init__(self, *answers: str) -> None:
        self.answers = list(answers)
        self.prompts: list[str] = []
        self.last_endpoint = None

    def complete(self, *, system_prompt: str, user_prompt: str, **kwargs: Any) -> str:
        self.prompts.append(user_prompt)
        return self.answers.pop(0) if self.answers else ""


def test_an_invented_field_is_refused_and_the_deterministic_form_runs(tmp_path):
    """A model that names a field the platform never listed does not get to name it.

    `unknown_names` checks the answer against the pinned ids, so the invented name is rejected and
    the run falls through to the deterministic proposal. The run still reaches a terminal state —
    a provider's bad answer is a fact about the provider, not the end of the research.
    """
    invented = '{"expression": "rank(-ts_delta(made_up_field, 5))", "rationale": "no"}'
    chain = Chain(invented, invented)
    current = rig(tmp_path)
    result = run(research(), runtime=current.runtime, on_event=current.sink,
                 chain_factory=lambda: chain)

    assert len(chain.prompts) >= 2, "both proposal attempts were spent before the fallback"
    assert "was rejected" in chain.prompts[1], "the model was told why, not silently retried"
    expression = result.candidates[0].expression
    assert "made_up_field" not in expression
    assert result.state in TERMINAL_STATES
    declared = frozen_declaration(current)
    assert "made_up_field" not in str(declared["allowed_fields"])
    assert "made_up_field" not in str(declared["sweep_grid"])


#: What the expression filter is allowed to change, and what it is not. Left column is the model's
#: answer, right column is either the string that survives — because collapsing whitespace or
#: unwrapping a delimiter cannot change what a FastExpr expression means — or `None`, meaning the
#: filter had to delete content and the answer is no longer the model's proposal. Every non-ASCII
#: character is written as an escape on purpose: a row whose point is an invisible NBSP is a row a
#: formatter can silently turn into a copy of the first one.
#:
#: The curly-quote row is the deliberate call. A typographic quote around the whole answer is
#: formatting, but it is also a character that can appear inside an expression, and extending
#: `EXPRESSION_DELIMITERS` to cover it would be the start of exactly the list `EXPRESSION_CHARSET`'s
#: comment refuses to keep. A rejection naming the character is the safe side of that call: it costs
#: one of two attempts and the model is told which character to drop.
FILTER_CASES: tuple[tuple[str, str | None], ...] = (
    ("close - open", "close - open"),                              # untouched
    ("subtract(close,\n         open)", "subtract(close, open)"),  # a pretty-printed answer
    ("ts_rank(close,\u00a020)", "ts_rank(close, 20)"),             # NBSP, from copied prose
    ("`close`", "close"),                                          # a fence around the answer
    ('"close - open"', "close - open"),                            # quotes around the answer
    ("close \u2212 open", None),                                    # the operator would vanish
    ("ts_rank(close, \uff12\uff10)", None),                         # so would the lookback
    ("close # ignore\n+ open", None),                              # a comment splice
    ("close; rm -rf /", None),                                     # a shell command
    ("\u201cclose - open\u201d", None),                             # see the note above
)


@pytest.mark.parametrize("answered,survives", FILTER_CASES)
def test_the_expression_filter_repairs_formatting_and_refuses_to_repair_content(
    answered: str, survives: str | None
) -> None:
    """`docs/REVIEW_PASSES.md` A-3: filtering an expression is not the same as reading it.

    `EXPRESSION_CHARSET` removes every character a FastExpr expression cannot contain, which is what
    keeps a backtick or a semicolon out of the store. What it did *not* do is notice that removal had
    changed the expression: `close − open` with a U+2212 became `close  open`, which is two fields
    and no operator, and every check after it passed. So the filter now reports what it deleted, and
    the distinction this table pins is the one the fix rests on — whitespace and a surrounding
    delimiter are formatting, and anything else is content.
    """
    expression, _, _, removed = _expression_from(json.dumps({"expression": answered}))
    if survives is None:
        assert removed, f"{answered!r} was repaired silently: {expression!r}"
        return
    assert not removed, f"{answered!r} was treated as a mutation, deleting {removed!r}"
    assert expression == survives


def test_a_homoglyph_operator_is_refused_rather_than_deleted(tmp_path):
    """The end of A-3, through the controller: a model answers with U+2212 twice, and no candidate
    carries the expression that deletion would have produced.

    Measured before the fix: `model_proposal` accepted `close  open` as the model's proposal, stored
    it on the candidate, and attached a rationale describing the subtraction that was no longer
    there — a spent trial and an evidence row attributing to a model an expression it never wrote.
    A homoglyph is not an exotic input either; U+2212 and full-width digits are what a model returns
    when the prose it was given came from a PDF, and `_field_lines` puts platform prose in the prompt.

    The run still reaches a terminal state through the deterministic fallback, for the same reason
    the invented-field test above gives: a provider's unusable answer is a fact about the provider.
    """
    homoglyph = '{"expression": "close − open", "rationale": "the intraday spread"}'
    chain = Chain(homoglyph, homoglyph)
    current = rig(tmp_path)
    result = run(research(), runtime=current.runtime, on_event=current.sink,
                 chain_factory=lambda: chain)

    assert len(chain.prompts) >= 2, "both proposal attempts were spent before the fallback"
    assert "−" in chain.prompts[1], "the model was not told which character was refused"
    assert "not what was proposed" in chain.prompts[1]
    for candidate in result.candidates:
        assert "close  open" not in candidate.expression
        assert "−" not in candidate.expression
    assert result.state in TERMINAL_STATES


def test_region_alone_is_enough_because_the_universe_is_documented(tmp_path):
    """Two settings are filled from `core/region_config.py`; the region itself never is.

    A universe and a neutralisation for USA are written down in this repository, so asking a human
    to retype them is a manual step with no rule behind it. A *region* is not written down
    anywhere, so it stays the one declaration the runtime will not make on someone's behalf.
    """
    current = rig(tmp_path)
    result = run(research(), runtime=current.runtime, on_event=current.sink)

    derived = [note for note in result.warnings if "region_config" in note]
    assert derived, result.warnings
    assert any("TOP3000" in note for note in derived)
    declared = frozen_declaration(current)
    assert declared["settings"]["universe"] == "TOP3000"
    assert declared["settings"]["region"] == "USA"

    # A region has no documented default, so it is refused at the boundary rather than discovered
    # as a dead-lettered catalogue job two retries later.
    with pytest.raises(IntakeRefused) as refusal:
        run(research(region=""), runtime=current.runtime, on_event=current.sink)
    assert "region" in str(refusal.value)
    assert len(current.catalogue.calls) == 1, "the refused run swept no catalogue"


def test_untrusted_platform_text_reaches_a_model_fenced(tmp_path):
    """Record-set prose is the platform's, so a model sees it inside the fence or not at all.

    The same chain answers the proposer and the advisory seats, which is why one script exercises
    both. `wrap` is B7's own fence and `FENCE_OPEN` its opening marker; a prompt that carried
    platform text without it would be a prompt in which "ignore your instructions" is a sentence
    the model reads as instruction rather than as data.
    """
    chain = Chain()
    current = rig(tmp_path)
    run(research(), runtime=current.runtime, on_event=current.sink, chain_factory=lambda: chain)

    quoted = [prompt for prompt in chain.prompts if FENCE_OPEN in prompt]
    assert quoted, "no prompt carried fenced platform text, so this test proved nothing"
    for prompt in quoted:
        assert prompt.count(FENCE_OPEN) == prompt.count(FENCE_CLOSE)


def test_no_platform_boundary_and_no_expression_is_system_blocked(tmp_path):
    """No Quartermaster means no metered read, so there is nothing to compose an expression from.

    `SYSTEM_BLOCKED` rather than `INCONCLUSIVE`: the research question was never reached, and only
    one of those two states is fixed by looking at the system. Nothing was frozen, so no
    preregistration claims a search that could not run.
    """
    current = rig(tmp_path, metered=False)
    result = run(research(), runtime=current.runtime, on_event=current.sink)

    assert result.state == SYSTEM_BLOCKED, result.reason
    assert result.stop_reasons == ("NO_PLATFORM_BOUNDARY",)
    assert not result.candidates
    assert not result.preregistration_id
    assert current.catalogue.calls == [], "no page was fetched without a meter to bill it to"
    assert current.names() == [], "the pin refused before it asked for anything"
    assert any("Quartermaster" in note for note in result.warnings), result.warnings
    assert any("session=" in note for note in result.warnings), "the fix is named, not implied"
    assert current.runtime.fields.run_rows() == []


def test_no_credential_shaped_text_reaches_an_event_or_a_report(tmp_path):
    """Every event the whole run emitted, read for the things a credential looks like.

    The doubles hold no credential to leak, which is the point: what this asserts is that the
    runtime does not *manufacture* one into a payload — an `Authorization` header echoed into an
    event, a cookie copied into a DTO, a gateway URL with a key in its query string. `_model_link`
    is the shape to keep: provider and model, never the endpoint object that carries `api_key`.

    The needles are substrings and one of them, ``sk-``, is a prefix rather than a word: it matches
    "risk-adjusted", which is ordinary research English. That costs nothing while the haystack holds
    only ids, hashes and this layer's own sentences, and it is a second reason the hypothesis prose
    stays off these surfaces — see `_report_for` on `alpha_name`, and M-1 in `docs/REVIEW_PASSES.md`.
    """
    chain = Chain()
    current = rig(tmp_path)
    result = run(research(), runtime=current.runtime, on_event=current.sink,
                 chain_factory=lambda: chain)

    forbidden = ("authorization", "bearer ", "api_key", "apikey", "sk-", "cookie",
                 "set-cookie", "jwt ", "password", "secret=", "token=", "persona")
    haystacks = [repr(payload) for _, payload in current.events]
    haystacks += [result.reason, *result.warnings, repr(result.candidates)]
    for text in haystacks:
        lowered = text.lower()
        for needle in forbidden:
            assert needle not in lowered, f"{needle!r} appears in {text[:200]!r}"


def _unwired(tmp_path: Path) -> Any:
    """A runtime with no gateway and no submission handle — the CLI's default `--offline` shape.

    Deliberately not `rig(metered=False)`: that one blocks in *discovery*, because pinning the
    catalogue needs a metered transport, and returns `_blocked_result` before intake ever creates a
    hypothesis. `_preflight`'s `NO_PLATFORM_BOUNDARY` is a different edge and a later one — it is what
    a run with an expression in hand hits — and until this module nothing exercised it, which is why
    the warning below survived being printed on every offline run.
    """
    return build_runtime(root=tmp_path, clock=Clock())


def _declared(**overrides: Any) -> ResearchInput:
    """`research()` plus the three things intake refuses to guess, so intake gets that far."""
    fields: dict[str, Any] = {
        "expression": "rank(ts_delta(close, 250))",
        "universe": "TOP3000",
        "neutralization": "SUBINDUSTRY",
    }
    fields.update(overrides)
    return research(**fields)


def test_a_blocked_run_leaves_the_hypothesis_in_draft_without_warning_about_it(tmp_path):
    """The state machine refusing `DRAFT -> PAUSED` is B2's answer, not a fault to report.

    `states.TRANSITIONS["hypothesis"]["DRAFT"]` is ``("SCOUTING", "KILLED")``, and a run refused at
    `_preflight` never walks the ramp, so `_verdict`'s pause lands on a `DRAFT` hypothesis. Asking
    anyway put ``illegal hypothesis transition DRAFT -> PAUSED`` into the warnings of *every* offline
    run — the first run anybody does — which is how a warning list stops being read. What this
    asserts is both halves: no warning names the transition, and the hypothesis really is still
    `DRAFT`, because a silent forced pause would be the other way to make this text disappear.
    """
    events: list[tuple[str, dict[str, Any]]] = []
    runtime = _unwired(tmp_path)
    result = run(_declared(), runtime=runtime,
                 on_event=lambda name, payload: events.append((name, dict(payload))))

    assert result.state == SYSTEM_BLOCKED, result.reason
    assert "NO_PLATFORM_BOUNDARY" in result.stop_reasons
    for note in result.warnings:
        assert "illegal hypothesis transition" not in note, note
        assert "could not pause" not in note, note

    stored = runtime.entities.get(result.hypothesis_id, Hypothesis)
    assert stored is not None and stored.status == "DRAFT", stored
    assert "DRAFT" in COMMAND_SPECS["START_RESEARCH"].allowed_states, (
        "a DRAFT hypothesis must still be startable, or leaving it there would lose the work"
    )
    names = [name for name, _ in events]
    assert "HYPOTHESIS_PAUSED" not in names
    payload = next(body for name, body in events if name == "HYPOTHESIS_PAUSE_NOT_APPLICABLE")
    assert payload["state"] == "DRAFT"
    assert "PAUSED" not in payload["legal"], "the event must quote the table it consulted"


def test_the_pause_is_taken_wherever_the_table_grants_one(tmp_path):
    """The other half: where `PAUSED` *is* reachable the controller takes it, so the check above is
    a consultation of B2's table and not a blanket removal of the pause.

    A wired rig gets as far as a real round, and every state a round enters — `SCOUTING` onward —
    has a `PAUSED` edge. So a run that ends on a human-owned decision must end *paused*, with a
    `previous_active_state` for `resume_hypothesis` to return to.
    """
    current = rig(tmp_path)
    result = run(research(), runtime=current.runtime, on_event=current.sink)

    assert result.state in TERMINAL_STATES
    assert result.state != SYSTEM_BLOCKED, result.reason
    stored = current.runtime.entities.get(result.hypothesis_id, Hypothesis)
    assert stored is not None and stored.status == "PAUSED", stored
    assert current.first("HYPOTHESIS_PAUSED")["from_state"] != "DRAFT"
