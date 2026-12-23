# Usage

## Getting started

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

`filters` maps a field to a value or a list of values, compared exactly (case
and accents count). `start` is the first day, period or instant kept and `end`
the last day or period kept: `start="2026-Q1", end="2026-03"` keeps January to
March. A date and time is exact (`end="2026-12-01T12:00"` is the first instant
left out). Bounds without a time zone are read in UTC, as the portal stores
the times.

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
with a `ValueError` before the export: narrow it, set `limit`, or pass
`max_records=None`. The largest datasets (hourly consumption by postal code,
substation load diagrams) hold millions of records.

## Files and updates

```python
with EREDESClient() as client:
    # CSV, Excel, Parquet or JSON, by extension.
    client.to_file("lisbon.parquet", "municipal-consumption", {"concelho": "Lisboa"})

    # Create, then later bring up to date, a CSV of a dataset.
    client.update_csv("national.csv", "national-consumption")
```

`update_csv` fills a new file with every matching record. On later runs it
reads the file, fetches the records from `lookback_days` (31 by default) before
its last date, and replaces the stored ones from that date: new records are
added and revised ones corrected (billed consumption is revised when bills are
corrected). Pass the same filters each time.

`consumption-forecast` ends in forecasts that the portal later replaces with
measurements, so `update_csv` fetches that dataset whole on every run, whatever
`lookback_days` says. Stored records older than the portal's first one are kept.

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
(`nivel_de_tensao=Muito Alta, Alta e Média Tensões`). `--no-limit` lifts the
`--max-records` guard. `python -m eredes` works too.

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

Bad arguments (an unknown field, an unreadable bound, too many records) raise
`ValueError`; network failures raise `requests` exceptions.
