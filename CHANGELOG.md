# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Fixed

- `records` returns one row for an aggregate without `group_by` (such as
  `select="min(data) as first, count(*) as n"`). The portal repeats such a
  summary once per matching record, so the client exported every copy and,
  past `max_records` records, refused the query. It now asks for one row.
- `records` with `group_by` returns every group. When there were more than 100
  and no `limit` (or one above 100) was given, such as billed consumption by
  municipality, it returned only the first 100 without a warning: the portal
  reports the number of groups it sent as the total. An answer of exactly 100
  groups is now followed by an export of all of them, and `max_records` counts
  groups. Run such queries again, and rewrite files made from them.
- A `date` field used in `group_by` comes back as a naive timestamp, as in
  every other answer. It came back in UTC, so merging or comparing it with
  ungrouped records failed. Files written from such answers now hold
  `2026-01-01` instead of `2026-01-01 00:00:00+00:00`.
- `update_csv` on `consumption-forecast` replaces stored forecasts with the
  measurements published since. It re-read only the last 31 days of the file,
  which ends on 31 December, so forecasts for earlier months stayed for good.
  The dataset is now fetched whole on every run; run `update_csv` once to
  correct an existing file, as long as the portal still publishes its dates.
- `datasets()` and `eredes datasets` no longer stop with a `TypeError` when one
  listed dataset has no description and another has one (with pandas 3): the
  missing description is an empty text.
- A filter given as a NumPy array, a pandas column, index or `unique()` result, a
  set of another type, dict keys or a generator counts as a list of values. It was
  sent as one text (`"['Lisboa' 'Porto']"`), which matches nothing: `records`
  returned no rows, and `update_csv` removed the last 31 days from the file at
  every run. **A CSV updated with such a filter** ends earlier than the portal's
  data; one `update_csv` with this version completes it. A file written by
  `to_file` holds only the header: fetch it again.
- A filter value of `None`, `NaN` or `pd.NA` keeps the records without a value in
  the field (`is null`). It matched nothing. A file made with one has no record in
  which that field is blank: fetch it again.

## [0.1.0] - 2026-12-17

### Added

- `EREDESClient`, a client of the E-REDES open data portal
  (`https://e-redes.opendatasoft.com`, Opendatasoft Explore API v2.1), built
  on wrapkit's `BaseClient` and `wrapkit.opendatasoft`:
  - `datasets` lists and searches the catalog; `dataset` and `fields`
    describe a dataset (licence, last change, fields and types).
  - `records` fetches records filtered on the server by field values,
    `start` / `end` bounds on the dataset's date field, and ODSQL `where`,
    `select`, `group_by` and `order_by`, as typed pandas or polars frames.
    Up to 100 records come in one request, more in one export; a
    `max_records` guard (250,000 by default) stops larger downloads.
  - `to_file` writes CSV, Excel, Parquet or JSON; `update_csv` creates or
    updates a CSV, fetching again the last `lookback_days` (31) to pick up
    revisions.
  - Short names for 13 datasets (`SHORTCUTS`).
  - One request a second and at most 5000 a day (the portal's quota),
    retries of server errors, an opt-in on-disk cache.
- The `eredes` command line (`datasets`, `shortcuts`, `info`, `fields`,
  `data`, `to-file`, `update-csv`).

[Unreleased]: https://github.com/hmorao95/eredes-api/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/hmorao95/eredes-api/releases/tag/v0.1.0
