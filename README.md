# eredes-api

[![Tests](https://github.com/hmorao95/eredes-api/actions/workflows/ci.yml/badge.svg)](https://github.com/hmorao95/eredes-api/actions/workflows/ci.yml)
[![Docs](https://github.com/hmorao95/eredes-api/actions/workflows/docs.yml/badge.svg)](https://github.com/hmorao95/eredes-api/actions/workflows/docs.yml)
[![Python](https://img.shields.io/badge/python-3.12%2B-blue.svg)](https://www.python.org/downloads/)
[![uv](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/uv/main/assets/badge/v0.json)](https://github.com/astral-sh/uv)
[![Ruff](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json)](https://github.com/astral-sh/ruff)
[![Checked with mypy](https://img.shields.io/badge/mypy-checked-2a6db2.svg)](https://mypy-lang.org/)
[![pre-commit](https://img.shields.io/badge/pre--commit-enabled-brightgreen?logo=pre-commit)](https://github.com/pre-commit/pre-commit)
[![zizmor](https://img.shields.io/badge/%F0%9F%8C%88-zizmor-white?labelColor=white)](https://zizmor.sh/)
![Keep a Changelog](https://img.shields.io/badge/changelog-Keep%20a%20Changelog-orange.svg)
![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)

A typed Python wrapper around the open data portal of E-REDES, the operator
of mainland Portugal's electricity distribution grid
([e-redes.opendatasoft.com](https://e-redes.opendatasoft.com/)).

The portal publishes about 70 datasets: consumption on the grid every 15
minutes by voltage level, production and injection by technology, billed
consumption by month and municipality, parish or postal code, self-consumption
units, energy communities, contracted power, electric-vehicle charging points,
service continuity and more. It runs on Opendatasoft, whose Explore API v2.1
this wrapper reads. It:

- Lists and searches the datasets (`datasets`), and describes one: its
  licence, last change, fields and their types (`dataset`, `fields`).
- Accepts short names for the most used datasets (`national-consumption`,
  `municipal-consumption`, `self-consumption`...; see `SHORTCUTS`).
- Fetches records **filtered on the server** (`records(dataset, filters)`),
  by field values, `start` / `end` bounds on the dataset's date field (a
  year, quarter, month, day or instant), or your own ODSQL `where`, `select`,
  `group_by` and `order_by` (sums and counts computed by the portal).
- Returns typed pandas (or polars) frames: dates as timestamps, 15-minute
  times in UTC, numbers as numbers, codes such as `"01"` kept as text.
- Fetches up to 100 records in one request and anything larger in one
  export, with a guard (`max_records`) against downloading millions of rows
  by mistake.
- Writes CSV, Excel, Parquet or JSON, and keeps a CSV up to date, fetching
  again the last weeks to pick up revisions.
- Keeps to the portal's quota (5000 calls a day) with one request a second,
  retries transient failures and can cache answers on disk (off by default).
- Is fully typed (strict `mypy` and `ty`, PEP 561 `py.typed`).

No API key required. Most datasets are CC BY 4.0: see
[Data and terms](#data-and-terms).

## Installation

Python 3.12 or newer is required.

```bash
uv add git+https://github.com/hmorao95/eredes-api
# or
pip install git+https://github.com/hmorao95/eredes-api
```

Try it: a week of national consumption, then Lisbon's billed consumption.

```bash
eredes data national-consumption --start 2026-12-01 --end 2026-12-07
eredes data municipal-consumption --filters "concelho=Lisboa" --start 2026
```

## Usage

```python
from eredes import EREDESClient

# Use as a context manager so the HTTP session is closed for you.
with EREDESClient() as client:
    # What is there: one row per dataset, or those matching some words.
    client.datasets()
    client.datasets("self-consumption")

    # What a dataset holds: licence, last change, fields and types.
    info = client.dataset("national-consumption")
    info.license, info.modified, info.time_field
    client.fields("municipal-consumption")

    # Consumption every 15 minutes, by voltage level, for one week (UTC).
    client.records("national-consumption", start="2026-12-01", end="2026-12-07")

    # Billed low-voltage consumption in Lisbon and Porto since 2025.
    client.records(
        "municipal-consumption",
        {"concelho": ["Lisboa", "Porto"], "nivel_de_tensao": "Baixa Tensão"},
        start="2025",
    )

    # Your own ODSQL: monthly totals by municipality, computed by the portal.
    client.records(
        "municipal-consumption",
        {"distrito": "Faro"},
        start="2026",
        select="data, concelho, sum(energia_ativa_kwh) as kwh",
        group_by="data, concelho",
        order_by="data, concelho",
    )
```

`filters` maps a field to a value or to any collection of values (a list, a
set, a NumPy array, a pandas column), compared exactly (case and accents
count). `None` or `NaN` keeps the records without a value in the field; an empty
collection is an error.

`start` is the first day, period or instant kept and `end` the last day or
period kept: `start="2026-Q1", end="2026-03"` keeps January to March. A date and
time is exact (`end="2026-12-01T12:00"` is the first instant left out). Bounds
without a time zone are read in UTC, as the portal stores the times. Write a day
as `2026-12-01`: a text that can be read in two ways, such as `01/12/2026`, and a
`start` after the `end` are refused before any request.

### Short names

| Short name | Dataset id | What it holds |
| --- | --- | --- |
| `national-consumption` | `consumo-total-nacional` | Consumption every 15 minutes by voltage level |
| `national-production` | `energia-produzida-total-nacional` | Market (DGM) and special-regime (PRE) production every 15 minutes |
| `injected-energy` | `energia-injetada-na-rede-de-distribuicao` | Special-regime production injected, by technology, every 15 minutes |
| `consumption-forecast` | `previsao-de-consumo` | Consumption so far and forecast to the end of the year |
| `municipal-consumption` | `3-consumos-faturados-por-municipio-ultimos-10-anos` | Billed consumption by month, parish and voltage level |
| `postcode-consumption` | `02-consumos-faturados-por-codigo-postal-ultimos-5-anos` | Billed consumption by month and postal code |
| `tariff-period-consumption` | `consumos-faturados-por-periodo-tarifario` | Billed consumption by month, municipality and tariff period |
| `sector-consumption` | `consumos-faturados-por-periodo-de-consumo-ea-por-setor-atividade` | Billed consumption by economic activity |
| `self-consumption` | `8-total-upac-mensal` | Self-consumption units by month, place, technology and power band |
| `energy-communities` | `comunidades-de-energia` | Collective self-consumption and energy communities |
| `contracted-power` | `potencia-contratada-contratos-ativos-municipio` | Contracted power of active contracts by municipality |
| `ev-charging-points` | `postos_carregamento_ves` | Grid connection points of EV charging stations |
| `service-continuity` | `12-continuidade-de-servico-indicadores-gerais-de-continuidade-de-servico` | Service continuity indicators by municipality |

Any other dataset is reached by its id (`client.datasets()` lists them).

## Output

`records` returns one row per record and one column per field, in the
dataset's order, as the portal names them (mostly Portuguese: `concelho` is
the municipality, `freguesia` the parish, `nivel_de_tensao` the voltage
level). `client.fields(dataset)` gives each field's English label and type.

- `datetime` fields (the 15-minute `datahora`) are UTC timestamps; convert
  with `frame["datahora"].dt.tz_convert("Europe/Lisbon")`.
- `date` fields are naive timestamps; a monthly date is the month's first day.
- `double` fields are floats, `int` fields `Int64`; text stays text, so codes
  keep their leading zeros.
- With `select` or `group_by`, the columns are the ones the portal sends
  back. Aggregates without `group_by` (`select="min(data) as first, count(*)
  as n"`) give one row summarising every matching record.
- `as_polars=True` returns a polars frame (needs the `polars` extra).

### Requests per call

The first description of a dataset costs one request (it is kept for the
client's life). Then up to 100 matching records come in one request; more come
in a second request to the export endpoint, which sends every match at once.
With `group_by` the portal does not say how many groups there are, so an
answer of exactly 100 groups is followed by the export too, and `max_records`
counts groups.
A request matching more than `max_records` (250,000 by default) records stops
with a `ValueError` after the first request: narrow it, set `limit`, or pass
`max_records=None`. `update_csv` has no such guard. The largest datasets (hourly
consumption by postal code, substation load diagrams) hold millions of records.

## Files and updates

```python
with EREDESClient() as client:
    # CSV, Excel, Parquet or JSON, by extension.
    client.to_file("lisbon.parquet", "municipal-consumption", {"concelho": "Lisboa"})

    # Create, then later bring up to date, a CSV of a dataset.
    client.update_csv("national.csv", "national-consumption")
```

`to_file` replaces an existing file, and only once the new one is complete: a
full disk or an interrupted run leaves the old file as it was. A file that is
open in Excel, read-only or in a missing folder is refused before anything is
fetched. This holds for `update_csv` too. The new file is made in a folder named
`.eredes-...` beside the old one, so the folder must take new entries; a program
that is killed while it writes may leave it behind: delete it. A device such as
`/dev/stdout` is written directly.

`update_csv` fills a new file with every matching record. On later runs it
reads the file, fetches the records from `lookback_days` (31 by default) before
its last date, and replaces the stored ones from that date: new records are
added and revised ones corrected (billed consumption is revised when bills are
corrected). Pass the same filters each time. It keeps CSV files only, one for
each dataset; use `to_file` for the other formats.

- **New places and late records.** It then asks the portal how many earlier
  records there are in each month, and fetches again the months in which the
  file has too few. A municipality added to the filters, or by the portal, so
  gets its whole history. More than 50,000 such records are announced in the
  log before the download starts.
- **New fields.** A field that the portal has added is filled in for every month
  (every record is fetched once more). A field that it has renamed or removed
  stops the update with a `ValueError`, which says how to go on.
- **No match.** If no record matches at all although the file holds some,
  `update_csv` raises a `ValueError` and leaves the file as it was: most often a
  filter is misspelt. If the portal has withdrawn only the last records, the file
  stays as it was too, with a warning in the log and no error. A dataset that is
  merely late is no error, and neither is a filter that has no records yet (the
  file holds only the header until they come).

An update usually takes three to five requests, and one or two more for each run
of months that it fetches again.

`consumption-forecast` ends in forecasts that the portal later replaces with
measurements, so `update_csv` fetches that dataset whole on every run, whatever
`lookback_days` says. Stored records older than the portal's first one are kept.
If no record matches, the file stays as it was and the log has a warning.

## Cache

Off by default. `EREDESClient(cache_dir="...")`, or wrapkit's
`DEFAULT_CACHE_DIR` for `~/.cache/eredes`, stores the answers on disk for six
hours (`cache_ttl` changes that); an identical request within that time is not
sent again.

## Request limits

The portal gives an anonymous caller 5000 API calls a day, counted per IP
address and reset at midnight UTC (its `X-RateLimit-*` headers); it publishes
no per-second limit. The client sends at most one request a second
(`requests_per_second` may lower that) and counts its requests over 24 hours:
at 5000 it raises wrapkit's `QuotaExhausted` instead of sending more. Server
errors (500, 502, 503, 504) are retried with backoff; a 429 from the portal
means the day's quota is spent and raises `QuotaExceededError` at once.

## Command line

```bash
# What is there
eredes datasets
eredes datasets solar
eredes shortcuts
eredes info national-consumption
eredes fields municipal-consumption

# Records to stdout as CSV: filters (field=a|b;other=c), bounds, ODSQL
eredes data national-consumption --start 2026-12-01 --end 2026-12-07
eredes data municipal-consumption --filters "concelho=Lisboa|Porto;nivel_de_tensao=Baixa Tensão" --start 2026
eredes data municipal-consumption --start 2026 --select "concelho, sum(energia_ativa_kwh) as kwh" --group-by concelho
eredes data self-consumption --filters "{coddistrito: [01, 11]}" --limit 20

# Files (path first, then the dataset); keep a CSV up to date
eredes to-file faro.xlsx municipal-consumption --filters "distrito=Faro"
eredes update-csv national.csv national-consumption

# Progress on stderr, a full debug log, a cache
eredes --log-level info --log-file eredes.log --cache-dir .eredes-cache info national-consumption
```

Values in `--filters` are separated by `|`, so they may contain commas
(`nivel_de_tensao=Muito Alta, Alta e Média Tensões`). Name a field once: a second
`concelho=...` is refused, and so is an option the command does not have, before
anything is fetched or written. `--no-limit` lifts the `--max-records` guard.
`python -m eredes` works too.

## Logging

The package logs to the `eredes` logger: each request at DEBUG, exports and
retries at INFO and WARNING. The command line prints WARNING and above to
stderr; `--log-level` and `--log-file` change that.

## Errors

All errors derive from `EREDESError`:

- `DatasetNotFoundError`: unknown dataset id.
- `EREDESHTTPError`: the portal answered with an error status; `detail`
  holds its explanation (for a bad ODSQL clause, the clause and position).
- `QuotaExceededError` (an `EREDESHTTPError`): HTTP 429, the daily quota.
- `BlockedError`: a web page instead of data (a block or maintenance).

Bad arguments (an unknown field, a bound that is unreadable or can be read in two
ways, a `start` after the `end`, too many records, an update that matches nothing)
raise `ValueError`; a file that cannot be written raises `OSError`; network
failures raise `requests` exceptions.

## Documentation

The full documentation (this guide and the API reference) is built with
Sphinx from `docs/`:

```bash
uv run --group docs sphinx-build docs docs/_build/html
```

## Development

```bash
git clone https://github.com/hmorao95/eredes-api.git
cd eredes-api
uv sync
uv run pytest                      # never calls the portal
uv run pytest -m live --no-cov     # two smoke tests against the portal
```

The tests serve made-up answers in the portal's format; see `AGENTS.md` for
the quality gate and the conventions.

## Citation

If you use this package, please cite it (see CITATION.cff):

> Morão, H. (2026). *eredes-api* (version 0.1.0). https://github.com/hmorao95/eredes-api

Please also credit the data source, E-REDES.

## Data and terms

The MIT License covers this code only, not the data. The data come from
E-REDES – Distribuição de Eletricidade, S.A. and each dataset states its own
licence in its metadata (`DatasetInfo.license`, the `license` column of
`datasets()`). On 17 December 2026, 65 of the portal's 70 datasets were
licensed under [Creative Commons Attribution 4.0](https://creativecommons.org/licenses/by/4.0/)
(CC BY 4.0): you may copy, redistribute and adapt them, including
commercially, provided you credit E-REDES, link to the licence and indicate
changes. Three (the district, municipality and parish boundaries) were marked
public domain, and two (the portal's news and articles pages) had no licence:
check a dataset's licence before reusing it. The portal's "Terms" link leads
to the general terms of the E-REDES website (www.e-redes.pt), which govern the
website and its materials; the datasets' licences are the specific grant for
the data.

For example: "Source: E-REDES open data portal, Total National Consumption
(consumo-total-nacional), CC BY 4.0". E-REDES notes that its figures are
approximations taken from its systems at the moment of collection, and that
billed consumption is revised.

The package ships no data, and its tests use made-up values only. Not
affiliated with or endorsed by E-REDES.
