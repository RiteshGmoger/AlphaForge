"""`daily-pnl` or nothing: the correlation input, refused at construction (§9.8, `2.md:3077`).

Pure. The platform is explicit — *"Correlation is based on daily PnL over the simulation
period"* (`2.md:3077`) — and it also ships a `pnl` record set that is **cumulative**. Those
two facts together are the whole hazard: the wrong series is one string away, it decodes
cleanly, it produces a correlation number in the right range, and that number is wrong in a
predictable direction. A cumulative series carries a trend, two trending series correlate
with each other, and the figure comes out low-looking or high-looking depending on the pair
rather than on the alphas.

So there is no "convert it later" path and no default. Three refusals:

**A cumulative series is refused at construction**, not checked downstream, because a
`DailyPnLSeries` that exists is meant to be usable by anything that holds one. Downstream
validation means every consumer has to remember, and the one that forgets produces a number.

**An unstated basis is refused too.** Not defaulted to `daily-pnl` — an absent basis is not
an assertion about the basis, exactly as an absent `missing_evidence` is not an assertion
that nothing is missing (§9.7). A packet whose correlation basis was never recorded cannot
support a correlation figure.

**A sample count that disagrees with the series is refused.** The count is the
multiple-comparison denominator B5 divides by; a series of 500 days stored next to a
`sample_count` of 5000 makes every significance figure computed from it too generous.

Every correlation figure therefore travels with its basis (test 138), which is what makes the
refusal auditable after the fact rather than only enforceable before it.
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from ..contracts.dtos import CORRELATION_BASIS_PREFIX
from ..simulation.contracts import DailyPnLSeries, EvidencePacket
from ..simulation.errors import CorrelationBasisError, MalformedResponse
from .packet_schema import RecordSetTable, date_column, numeric_column

#: The record set that *is* the correlation input, and the one that looks like it.
#: `2.md:5090` lists both: `pnl: ... date , pnl , sharpe , ...` is the cumulative curve the
#: UI charts, `daily-pnl` is the per-day series correlation is computed from.
DAILY_PNL_SET_NAME = "daily-pnl"
CUMULATIVE_SET_NAME = "pnl"

#: Column spellings accepted for the value and the date. Names, never positions.
VALUE_COLUMNS: tuple[str, ...] = ("pnl", "dailyPnl", "daily_pnl", "value")
DATE_COLUMNS: tuple[str, ...] = ("date", "series", "datetime")

#: Substrings that name a cumulative series. Matched case-insensitively against an offered
#: basis label so the refusal can *say* what was offered rather than only that it was wrong.
#: The list is not the check — :func:`is_daily_basis` is, and it works by requiring the
#: `daily-pnl` prefix rather than by excluding known-bad words. A blocklist would pass the
#: first cumulative label nobody thought of; the prefix requirement cannot.
CUMULATIVE_MARKERS: tuple[str, ...] = (
    "cumulative", "cum-pnl", "cumpnl", "cum_pnl", "running", "compounded", "equity-curve",
)

#: Where a packet keeps the series and its basis. Two keys rather than one blob because the
#: basis has to be readable without parsing the series — the refusal happens before anyone
#: looks at the values.
SERIES_FACT_KEY = "daily_pnl"
BASIS_FACT_KEY = "correlation_basis"


def is_daily_basis(basis: Any) -> bool:
    """Whether ``basis`` names the daily series.

    A prefix test against B2's `CORRELATION_BASIS_PREFIX`, because the UI stores the longer
    label ``"daily-pnl (not cumulative PnL)"`` and both spellings have to pass the same check.
    """
    return str(basis or "").strip().lower().startswith(CORRELATION_BASIS_PREFIX)


def looks_cumulative(basis: Any) -> bool:
    """Whether ``basis`` names something cumulative — for the refusal's reason, not the check.

    Used to distinguish "you offered the cumulative curve" from "you offered nothing", which
    are different mistakes with different fixes: the first is the wrong record set, the second
    is a packet built before the series was fetched.
    """
    text = str(basis or "").strip().lower()
    if not text:
        return False
    if is_daily_basis(text):
        # The prefix wins. B2's own label is `"daily-pnl (not cumulative PnL)"`, which
        # contains the word and is nonetheless the correct basis — a marker match on a label
        # that already passed the prefix test would put "cumulative offered" on a refusal
        # that never happens, which is worse than useless in an event log.
        return False
    if text == CUMULATIVE_SET_NAME:
        return True
    return any(marker in text for marker in CUMULATIVE_MARKERS)


def require_daily_basis(basis: Any, *, subject: str = "correlation") -> str:
    """Return ``basis`` unchanged, or raise `CorrelationBasisError` saying why not.

    The returned value is the label to store next to the figure (test 138). Returning it
    rather than returning `None` is deliberate: a caller that wants the check has to take the
    label with it, so a correlation figure without a recorded basis takes an extra line of
    code to write than one with it.
    """
    text = str(basis or "").strip()
    if is_daily_basis(text):
        return text
    raise CorrelationBasisError(
        "correlation is computed from daily-pnl only",
        subject=str(subject),
        basis=text or "-",
        cumulative_offered=looks_cumulative(text),
        required_prefix=CORRELATION_BASIS_PREFIX,
    )


def correlation_input(packet: EvidencePacket) -> DailyPnLSeries:
    """§9.8's function: the packet's series as a `DailyPnLSeries`, or a refusal.

    Reads `facts["daily_pnl"]` and `facts["correlation_basis"]`. Both have to be there — a
    series with no recorded basis is refused rather than assumed daily, because the assumption
    is the failure this module exists to prevent.

    The window and the sample count come from the packet's own hashed fields rather than from
    the series blob, so a series that disagrees with the packet is a refusal instead of a
    quiet overwrite. Those fields are inside `packet_hash`; the series blob is inside `facts`,
    which is also hashed — so the disagreement is between two hashed facts and neither one
    gets to win silently.
    """
    facts = packet.facts or {}
    if not isinstance(facts, Mapping):
        raise MalformedResponse("packet facts is not a mapping", kind=type(facts).__name__)

    raw = facts.get(SERIES_FACT_KEY)
    if raw is None:
        raise CorrelationBasisError(
            "packet carries no daily-pnl series",
            packet_id=packet.packet_id,
            fact_key=SERIES_FACT_KEY,
        )
    if not isinstance(raw, Mapping):
        raise MalformedResponse(
            "the daily-pnl fact is not an object",
            packet_id=packet.packet_id,
            kind=type(raw).__name__,
        )

    basis = raw.get("basis", facts.get(BASIS_FACT_KEY))
    if basis is None:
        raise CorrelationBasisError(
            "packet records no correlation basis; an unstated basis is not an assertion",
            packet_id=packet.packet_id,
        )
    label = require_daily_basis(basis, subject=f"packet:{packet.packet_id}")

    dates = tuple(str(item) for item in _sequence(raw.get("dates"), "dates", packet.packet_id))
    values = tuple(
        _as_float(item, packet_id=packet.packet_id, row=index)
        for index, item in enumerate(_sequence(raw.get("values"), "values", packet.packet_id))
    )
    series = DailyPnLSeries(
        alpha_id=str(packet.alpha_id or ""),
        basis=label,
        dates=dates,
        values=values,
        window_start=packet.pnl_window_start,
        window_end=packet.pnl_window_end,
    )
    if series.sample_count != int(packet.sample_count):
        raise MalformedResponse(
            "the packet's sample_count disagrees with its daily-pnl series",
            packet_id=packet.packet_id,
            series=series.sample_count,
            packet=int(packet.sample_count),
        )
    return series


def _sequence(value: Any, name: str, packet_id: str) -> Sequence[Any]:
    """A list-shaped field, refused rather than coerced.

    A string passes `isinstance(x, Sequence)` and would iterate character by character into a
    series of one-character dates, so it is excluded explicitly.
    """
    if value is None:
        raise MalformedResponse(
            "the daily-pnl series is missing a field", packet_id=packet_id, field=name
        )
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise MalformedResponse(
            "the daily-pnl series field is not a list",
            packet_id=packet_id,
            field=name,
            kind=type(value).__name__,
        )
    return value


def _as_float(value: Any, *, packet_id: str = "", row: int | None = None) -> float:
    """A PnL value as a float. A null is refused, not zeroed.

    A missing PnL day is not a zero-PnL day, and a series with zeros substituted for gaps
    reports a lower volatility and therefore a higher Sharpe than the alpha actually had.
    """
    if value is None or isinstance(value, bool):
        raise MalformedResponse(
            "a daily-pnl value is not a number",
            packet_id=packet_id or "-",
            row=row,
            value_kind=type(value).__name__,
        )
    try:
        return float(value)
    except (TypeError, ValueError):
        raise MalformedResponse(
            "a daily-pnl value is not a number",
            packet_id=packet_id or "-",
            row=row,
            value_kind=type(value).__name__,
        ) from None


def series_from_table(
    table: RecordSetTable,
    *,
    alpha_id: str,
    window_start: str | None = None,
    window_end: str | None = None,
) -> DailyPnLSeries:
    """Build the series from a decoded `daily-pnl` record set.

    Refuses a table named `pnl` by name, before looking at a single value. The two sets share
    a `date` column and a `pnl` column, so a cumulative table decodes without complaint and
    the only place the mix-up is still visible is the set's own name.
    """
    if table.name == CUMULATIVE_SET_NAME:
        raise CorrelationBasisError(
            "the pnl record set is cumulative; correlation needs daily-pnl",
            record_set=table.name,
            cumulative_offered=True,
        )
    if table.name and table.name != DAILY_PNL_SET_NAME:
        raise CorrelationBasisError(
            "correlation input must come from the daily-pnl record set",
            record_set=table.name,
            cumulative_offered=looks_cumulative(table.name),
        )
    dates, _ = date_column(table, *DATE_COLUMNS)
    raw_values, _ = numeric_column(table, *VALUE_COLUMNS)
    if any(value is None for value in raw_values):
        raise MalformedResponse(
            "the daily-pnl series has unparsable values",
            record_set=table.name,
            rows=len(raw_values),
            null_rows=sum(1 for value in raw_values if value is None),
        )
    return DailyPnLSeries(
        alpha_id=str(alpha_id),
        basis=DAILY_PNL_SET_NAME,
        dates=tuple(dates),
        values=tuple(float(value) for value in raw_values),  # type: ignore[arg-type]
        window_start=window_start or (dates[0] if dates else None),
        window_end=window_end or (dates[-1] if dates else None),
    )


def as_fact(series: DailyPnLSeries) -> dict[str, Any]:
    """The series in the shape :func:`correlation_input` reads back.

    One writer and one reader of the same shape, in the same module, so the two cannot drift.
    The basis is stored *inside* the blob as well as beside it, because a `facts` mapping
    reshuffled by a future migration would separate them otherwise.
    """
    return {
        "basis": series.basis,
        "dates": list(series.dates),
        "values": list(series.values),
        "window_start": series.window_start,
        "window_end": series.window_end,
        "sample_count": series.sample_count,
    }


def facts_for(series: DailyPnLSeries) -> dict[str, Any]:
    """The two `facts` entries a packet needs to carry a correlation figure."""
    return {SERIES_FACT_KEY: as_fact(series), BASIS_FACT_KEY: series.basis}


def label_correlation(value: float, *, series: DailyPnLSeries) -> dict[str, Any]:
    """A correlation figure with its basis attached (test 138).

    Returned as a mapping rather than a bare float so the basis cannot be dropped on the way
    into `derived`. A float travels alone; a mapping carries its provenance.
    """
    return {
        "value": float(value),
        "basis": require_daily_basis(series.basis, subject="correlation figure"),
        "sample_count": series.sample_count,
        "window_start": series.window_start,
        "window_end": series.window_end,
    }


def describe_refusal(*, packet_id: str, offered_basis: Any) -> dict[str, Any]:
    """The `CORRELATION_BASIS_REFUSED` event payload (§10): `packet_id`, `offered_basis`.

    The offered basis is a schema label the platform or the UI chose — `pnl`, `daily-pnl`,
    `cumulative` — not platform prose and not a value, so it goes in verbatim. That is the
    point of the event: an operator reading it needs to know *which* wrong series was offered.
    """
    text = str(offered_basis or "").strip()
    return {
        "packet_id": packet_id,
        "offered_basis": text or "-",
        "required_prefix": CORRELATION_BASIS_PREFIX,
        "cumulative_offered": looks_cumulative(text),
    }




