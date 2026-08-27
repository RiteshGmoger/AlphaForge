"""Read-only empirical calibration seed from the 57-record account corpus.

The parser preserves provenance and never edits or sends the source. Missing
platform OS/IS values remain missing; no synthetic ratio is invented.
"""
from __future__ import annotations
import hashlib
import re
import statistics
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from core.compliance.untrusted_text import sanitise, wrap

@dataclass(frozen=True)
class RealAlphaRecord:
    record_id: str
    expression: str
    annual_sharpes: tuple[float,...]
    os_is_ratio: float|None
    source_hash: str
    source: str
    parse_warnings: tuple[str, ...] = ()
    source_line: int = 0

@dataclass(frozen=True)
class Distribution:
    values: tuple[float,...]
    count: int
    mean: float|None
    median: float|None
    minimum: float|None
    maximum: float|None

@dataclass(frozen=True)
class CalibrationPrior:
    source: str
    record_count: int
    ratio_distribution: Distribution
    os_is_ratio_median: float|None
    limitations: tuple[str,...]
    annual_sharpe_decay: Distribution = Distribution((),0,None,None,None,None)
    annual_sharpe_decay_median: float|None = None
    records_with_annual_sharpes: int = 0

def _blocks(text: str) -> list[tuple[str, str, int]]:
    # The exported document uses inconsistent numeric separators (123, 1234,
    # 12345), while every record has one authoritative ``Simulation Settings``
    # heading. Split on that stable heading so all 57 records are retained.
    matches = list(re.finditer(r"(?m)^Simulation Settings\s*$", text))
    records=[]
    for index, match in enumerate(matches):
        previous = matches[index - 1].start() if index else 0
        following = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        preamble = text[previous:match.start()]
        body = text[match.start():following]
        records.append((preamble, body, text[:match.start()].count("\n") + 1))
    return records

def parse_real_alphas(path: str|Path) -> list[RealAlphaRecord]:
    source=Path(path)
    raw=source.read_text(encoding="utf-8")
    clean=sanitise(raw)
    source_hash=hashlib.sha256(clean.encode()).hexdigest()
    records=[]
    for index,(preamble,block,source_line) in enumerate(_blocks(clean),1):
        expression=""
        for candidate in preamble.splitlines():
            line=candidate.strip()
            if line and not line.startswith(("Simulation Settings","Instrument Type","Chart","PnL","OS Summary","Period","IS","OS","Good","Average","Regular Alpha","Single Data Set Alpha","Start Date","Sharpe","Turnover","Fitness","Returns","Drawdown","Margin","Correlation","Self Correlation","Maximum","Minimum","Year")) and not re.match(r"^\d{4}\\t",line):
                if any(op in line for op in ("=", "rank(", "group_", "ts_")):
                    expression=(expression+" "+line).strip()
        sharpes=tuple(float(match.group(1)) for match in re.finditer(r"^\d{4}\s+(-?\d+(?:\.\d+)?)",block,re.MULTILINE))
        ratio_match=re.search(r"OS/IS Ratio\s*[:=\t]+\s*(-?\d+(?:\.\d+)?)",block,re.IGNORECASE)
        ratio=float(ratio_match.group(1)) if ratio_match else None
        warnings=[]
        if ratio is None:
            warnings.append("OS/IS ratio is not present as a numeric value in the source export")
        if not sharpes:
            warnings.append("annual OS Sharpe rows are missing")
        records.append(RealAlphaRecord(f"real-alpha-{index:03d}",expression,sharpes,ratio,source_hash,str(source),tuple(warnings),source_line))
    return records

def empirical_os_is_ratio(records: Iterable[RealAlphaRecord]) -> Distribution:
    values=tuple(sorted(float(item.os_is_ratio) for item in records if item.os_is_ratio is not None))
    return _distribution(values)

def _distribution(values: tuple[float,...]) -> Distribution:
    if not values:return Distribution((),0,None,None,None,None)
    return Distribution(values,len(values),statistics.fmean(values),statistics.median(values),min(values),max(values))

def annual_sharpe_decay(records: Iterable[RealAlphaRecord]) -> Distribution:
    """Later-period over earlier-period Sharpe, measured per record.

    The platform's own ``OS/IS Ratio`` column exists in the export as a header
    with no numbers, so it cannot be read. This is a *different*, honestly
    labelled quantity computed from data that is present: each record's annual
    Sharpe series split in half, later mean over earlier mean. It measures
    out-of-time degradation within the in-sample window, which is a
    conservative stand-in for out-of-sample decay -- not the same statistic, and
    never presented as one.
    """
    ratios=[]
    for item in records:
        series=tuple(float(value) for value in item.annual_sharpes)
        if len(series)<2:continue
        midpoint=len(series)//2
        earlier=series[:midpoint];later=series[midpoint:]
        if not earlier or not later:continue
        earlier_mean=statistics.fmean(earlier)
        if earlier_mean<=0:continue
        ratios.append(statistics.fmean(later)/earlier_mean)
    return _distribution(tuple(sorted(ratios)))

def seed_calibration(records: Iterable[RealAlphaRecord], *, source: str="docs/internal_details_of_worldquant/5.md") -> CalibrationPrior:
    values=list(records)
    distribution=empirical_os_is_ratio(values)
    decay=annual_sharpe_decay(values)
    with_sharpes=sum(1 for item in values if item.annual_sharpes)
    limitations=["Read-only empirical seed; it is not a calibrated production probability."]
    if distribution.count==0:
        limitations.append("The corpus does not expose numeric OS/IS ratios in its text representation.")
    if decay.count:
        limitations.append(
            "annual_sharpe_decay is a within-IS later/earlier Sharpe ratio computed "
            f"from {decay.count} of {len(values)} records; it is a proxy for, not a "
            "measurement of, the platform OS/IS ratio."
        )
    else:
        limitations.append("No record exposes enough annual Sharpe rows to compute a decay proxy.")
    return CalibrationPrior(
        source,len(values),distribution,distribution.median,tuple(limitations),
        decay,decay.median,with_sharpes,
    )

def untrusted_seed_packet(path: str|Path, *, max_chars: int=200_000) -> str:
    raw=Path(path).read_text(encoding="utf-8")
    return wrap(raw[:max_chars],source=str(path),kind="calibration evidence")
