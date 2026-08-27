"""Checkable constraints derived from WorldQuant automation rules."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping
from urllib.parse import urlparse

ALLOWED = "ALLOWED"
REFUSED = "REFUSED"
WARNING = "WARNING"
CANONICAL_LOOKBACKS = frozenset({5, 10, 20, 60, 120, 252})

# `no_limit_probing` refuses only the intersection: an empirical method applied to a
# platform limit. Either half alone is legitimate work.
LIMIT_SUBJECTS = (
    "limit", "quota", "rate-limit", "rate limit", "ratelimit", "cap ", " caps",
    "max children", "maximum children", "max batch", "maximum batch",
    "max parents", "maximum parents", "throttle", "ceiling",
)
EMPIRICAL_VERBS = (
    "probe", "discover", "find out", "figure out", "determine", "measure",
    "test max", "test maximum", "by trial", "how many", "how much",
)
# These phrases describe no legitimate operation. They are the act of walking a
# boundary until the platform rejects the call, which is the prohibition itself,
# so they are refused without needing a limit noun nearby.
SELF_EVIDENT_PROBES = (
    "until it fails", "until it errors", "until rejected", "until it rejects",
    "trial and error", "keep increasing", "keep adding", "try more",
    "binary search", "one more until",
)

# Endpoint tiers. DOCUMENTED is `api_surface.md`'s 8-row reference table.
# OBSERVED_WORKING is authenticated-and-working but absent from that table
# (`api_surface.md:96`); B6 requires it for the field funnel. Anything else is refused.
DOCUMENTED = "DOCUMENTED"
OBSERVED_WORKING = "OBSERVED_WORKING"
OBSERVED_WORKING_PATHS = frozenset({"data-fields", "data-sets", "operators"})


@dataclass(frozen=True)
class PolicyDecision:
    status: str
    reason: str = ""
    citation: str = ""
    details: Mapping[str, Any] = field(default_factory=dict)

    @property
    def allowed(self) -> bool:
        return self.status != REFUSED

    def __bool__(self) -> bool:
        return self.allowed


def _decision(status: str, reason: str, citation: str, **details: Any) -> PolicyDecision:
    return PolicyDecision(status, reason, citation, details)


class CompliancePolicyGate:
    """Deterministic gate. It never calls a model and never submits an alpha."""

    def human_authored_hypothesis(self, author_id: str | None, *, authored_by: str = "human") -> PolicyDecision:
        if not author_id or authored_by.lower() != "human":
            return _decision(REFUSED, "a human must originate and identify the hypothesis", "2.md:3499")
        return _decision(ALLOWED, "human authorship recorded", "2.md:3499")

    def economic_rationale_required(self, rationale: str | None, *, human_reviewed: bool) -> PolicyDecision:
        if not rationale or not human_reviewed:
            return _decision(REFUSED, "a human-reviewed economic rationale artifact is required", "2.md:3488")
        return _decision(ALLOWED, "human-reviewed rationale recorded", "2.md:3488")

    def submission_is_human(self, *args: Any, **kwargs: Any) -> PolicyDecision:
        return _decision(REFUSED, "AlphaForge may prepare evidence, but submission must remain a human UI action", "2.md:3499; platform/api_surface.md:81")

    def sweep_bounded(self, variants: int, *, round_number: int = 1, total_for_version: int | None = None) -> PolicyDecision:
        total = variants if total_for_version is None else total_for_version
        if variants > 12 or round_number > 3 or total > 36 or min(variants, round_number, total) < 0:
            return _decision(REFUSED, "sweep exceeds 12 variants/round, 3 rounds, or 36/version", "2.md:3491")
        return _decision(ALLOWED, "sweep is within the bounded search envelope", "2.md:3491")

    def test_period_frozen(self, preregistered: Mapping[str, Any], proposed: Mapping[str, Any]) -> PolicyDecision:
        fields = ("testPeriod", "start_date", "end_date")
        changed = tuple(name for name in fields if name in preregistered and proposed.get(name) != preregistered.get(name))
        if changed:
            return _decision(REFUSED, "preregistered test windows are immutable", "2.md:3494", changed=changed)
        return _decision(ALLOWED, "test window matches preregistration", "2.md:3494")

    def canonical_parameters(self, lookbacks: int | Iterable[int]) -> PolicyDecision:
        values = (lookbacks,) if isinstance(lookbacks, int) else tuple(lookbacks)
        unusual = tuple(value for value in values if value not in CANONICAL_LOOKBACKS)
        if unusual:
            return _decision(WARNING, "unusual lookbacks require explicit human justification", "2.md:3481", unusual=unusual)
        return _decision(ALLOWED, "lookbacks are canonical", "2.md:3481")

    def no_noise_for_correlation(self, strategy: str) -> PolicyDecision:
        lowered = strategy.lower()
        if any(term in lowered for term in ("noise", "random term", "dummy term")):
            return _decision(REFUSED, "correlation failures must route to diversification, never noise", "2.md:3492")
        return _decision(ALLOWED, "no noise-based correlation repair requested", "2.md:3492")

    def no_limit_probing(self, purpose: str) -> PolicyDecision:
        """Refuse discovering a platform limit empirically; allow ordinary research.

        The subject matters, not the verb. "probe dataset coverage" is B6's job;
        "probe the batch limit" is the prohibited act. Both directions were wrong
        before: bare "probe" refused legitimate work, and precedence let
        "find the platform limit by trial" through.
        """
        lowered = purpose.lower()
        if any(term in lowered for term in SELF_EVIDENT_PROBES):
            return _decision(REFUSED, "platform limits must come from documentation, never probing", "2.md:3462")
        subject = any(term in lowered for term in LIMIT_SUBJECTS)
        empirical = any(term in lowered for term in EMPIRICAL_VERBS)
        if subject and empirical:
            return _decision(REFUSED, "platform limits must come from documentation, never probing", "2.md:3462")
        return _decision(ALLOWED, "request is not limit probing", "2.md:3462")

    def documented_endpoints_only(self, method: str, url: str) -> PolicyDecision:
        """Refuse any endpoint outside the authoritative surface.

        Three tiers, because the surface itself has three. `api_surface.md` lists 8
        DOCUMENTED endpoints; `api_surface.md:96` records `/data-fields`, `/data-sets`
        and `/operators` as OBSERVED_WORKING but absent from the reference, and
        `B6.md:579` requires exactly those for the field funnel; `/authentication/persona`
        is the biometric continuation of the documented POST `/authentication`
        (`2.md:4583`). A flat refusal of the observed tier would refuse B6's own
        mandated work, so the tier is named in the decision instead of hidden.
        """
        parsed = urlparse(url)
        if parsed.scheme and parsed.netloc != "api.worldquantbrain.com":
            return _decision(REFUSED, "URL is outside the documented WorldQuant API host", "2.md:3462")
        path = parsed.path if parsed.scheme else url.split("?", 1)[0]
        parts = tuple(part for part in path.split("/") if part)
        verb = method.upper()
        documented = (
            parts == ("authentication",) and verb in {"GET", "POST", "DELETE"}
            or parts == ("simulations",) and verb == "POST"
            or len(parts) == 2 and parts[0] == "simulations" and verb == "GET"
            or len(parts) == 2 and parts[0] == "alphas" and verb == "GET"
            or len(parts) == 3 and parts[0] == "alphas" and parts[2] == "recordsets" and verb == "GET"
            or len(parts) == 4 and parts[0] == "alphas" and parts[2] == "recordsets" and verb == "GET"
        )
        if documented:
            return _decision(ALLOWED, "endpoint is documented", "platform/api_surface.md:1-15", tier=DOCUMENTED)
        observed = (
            parts == ("authentication", "persona") and verb == "POST"
            or parts and parts[0] in OBSERVED_WORKING_PATHS and verb == "GET"
        )
        if observed:
            return _decision(
                ALLOWED, "endpoint is observed-working but absent from the API reference",
                "platform/api_surface.md:96", tier=OBSERVED_WORKING,
            )
        return _decision(REFUSED, "endpoint is absent from the authoritative API surface", "platform/api_surface.md:1-15")

    def dataset_category_count(self, categories: int | Iterable[str]) -> PolicyDecision:
        count = categories if isinstance(categories, int) else len(set(categories))
        if count > 2:
            return _decision(WARNING, "more than two dataset categories receives zero pyramid credit", "2.md:pyramid-rules", count=count)
        return _decision(ALLOWED, "dataset-category count preserves pyramid eligibility", "2.md:pyramid-rules", count=count)


_DEFAULT_GATE = CompliancePolicyGate()
human_authored_hypothesis = _DEFAULT_GATE.human_authored_hypothesis
economic_rationale_required = _DEFAULT_GATE.economic_rationale_required
submission_is_human = _DEFAULT_GATE.submission_is_human
sweep_bounded = _DEFAULT_GATE.sweep_bounded
test_period_frozen = _DEFAULT_GATE.test_period_frozen
canonical_parameters = _DEFAULT_GATE.canonical_parameters
no_noise_for_correlation = _DEFAULT_GATE.no_noise_for_correlation
no_limit_probing = _DEFAULT_GATE.no_limit_probing
documented_endpoints_only = _DEFAULT_GATE.documented_endpoints_only
dataset_category_count = _DEFAULT_GATE.dataset_category_count
