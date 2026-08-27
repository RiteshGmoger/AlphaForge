# WorldQuant BRAIN — Datasets Catalog (Consultant)
*Sourced from `_index.csv` (the master index) plus the 8 individual dataset field-lists you shared as samples.*

## Scale
- **286 datasets** in the index, all `status: ok`.
- **~86,995 total data fields** across all 286 datasets combined. This is almost certainly the "huge" size you meant — it dwarfs the ~139 operator figure, which was about operators, not datasets/fields.
- `1.md` (your first upload, ~200 dataset names) looks like a partial or earlier cut of this same catalog — the 286-row `_index.csv` is the more complete/current source of truth.

## Largest datasets by field count
| Dataset | Fields |
|---|---|
| Aggregated dataset | 6,666 |
| Standardized Analyst Consensus Forecasts | 3,424 |
| Analysts' Factor Model | 3,256 |
| Option Implied Volatility and Greeks | 2,591 |
| Earnings forecasts | 2,567 |
| Performance-Weighted Analyst Estimates | 2,258 |
| Global Fundamental Data | 2,209 |
| Predictive data using Deep Learning models | 2,083 |
| Predictive data using Deep Learning models *(second dataset, same name)* | 2,038 |
| Comprehensive Fundamental Data | 1,852 |
| Deep Learning Technical Indicator Returns | 1,830 |
| Multilingual NLP News Sentiment Signals | 1,650 |
| Fundamental Point in Time Data | 1,637 |
| Daily Spot and Cross Rate Data | 1,552 |
| Relationship enhanced with AI/ML | 1,425 |

## Smallest datasets by field count
| Dataset | Fields |
|---|---|
| Fundamental & Technical Rank Model | 2 |
| Future News Data | 2 |
| Specific Return Dataset | 2 |
| Short Sale Circuit Breaker Data | 1 |
| Universe Dataset | 1 |

## Sample dataset field-lists you've shared (8 of 286)
Format is consistent across all of them: `field_id, field_name, type, coverage` (type is MATRIX or VECTOR; coverage = fraction of the universe with non-null values).

| Dataset | Fields | Type mix | Notes |
|---|---|---|---|
| Board Member Network Analysis | 18 | MATRIX | Board interlock metrics — e.g. `board_member_count`, `count_connected_companies`, `count_external_board_connections` |
| Global Corporate Hiring Trends | 4 | VECTOR | Job-posting counts — `aggregate_open_positions_count`, `fresh_open_positions_count`, `rolling_84d_new_positions_sum` |
| Corporate Patent Innovation Activity Dataset | 15 | VECTOR | `mdl127_` prefix; includes `mdl127_mktcap`, `mdl127_pia2` (patent innovation composite z-score), relevance-vs-history metrics |
| Linked Firms Momentum Data | 5 | VECTOR | `oth545_` prefix; `oth545_mktcap`, `oth545_mpd` (ML-derived price momentum), `oth545_pln_omen` (NLP network momentum) |
| Institutional Network Analysis Dataset | 14 | VECTOR | `oth546_` prefix; shared-analyst-coverage and business-segment-overlap metrics between company pairs |
| Wikipedia Viewing Data | 31 | MATRIX | `oth571_` prefix; rolling page-view windows (14d/1y/time-of-day splits) by USA module |
| Rapid Search Interest Signals | 12 | VECTOR | Google Trends–style scores — `relative_interest_score` and normalized variants |
| US Stock Search Trend Matrix | 13 | MATRIX | Rolling (14d/1y) Google Trends search interest, split by company-name vs. ticker-symbol queries, 0–100 scale |
| Global Workforce Flow and Skills Analytics | 27 | VECTOR | Headcount and workforce-flow metrics — `employee_headcount` and variants |

**Field ID naming pattern observed:** many non-descriptive dataset names get a short code prefix (`mdl127_`, `oth545_`, `oth546_`, `oth571_`) matching the `file` column in the index (e.g. `model127_...`, `other545_...`). Worth checking whether every dataset follows this `<code>_<shortname>` convention when you pull more.

## Not yet shared (278 of 286)
You mentioned you have the rest locally and won't hand them over until asked. Rather than requesting all 278 at once (most would go unused until we settle on a theme/category), the more efficient path once we start building: tell me the category or dataset name from the index and I'll ask for that specific file.

A few categories worth flagging now, given the Pyramid multiplier data (Analyst / Fundamental / Model / Other / Sentiment pay best in CHN/AMR):
- Anything in **Analyst** (Analyst Estimate Daily Data, Analyst Revisions, Broker Estimates, Standardized Analyst Consensus Forecasts — that last one alone has 3,424 fields)
- Anything in **Fundamental** (Global Fundamental Data, Comprehensive Fundamental Data, Fundamental Point in Time Data)
- **Institutions** (your single highest multiplier, 2.0× at CHN·D1/AMR·D0) — datasets like Institutions and Beneficial Stake Ownership, Global Institutional Fund Holdings

---
*See `brain-consultant-profile.md` for account status, `brain-submission-rules.md` for ATOM/Power Pool/Pyramid rules, `brain-operators-reference.md` for the operator list.*
