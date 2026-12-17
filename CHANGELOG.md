# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Fixed

- `records` no longer treats an aggregate without `group_by` (such as
  `select="count(*) as n"`) as larger than it is. The portal returns one row
  but reports the number of records summarised as its total, so the client
  sent a needless export request and, past `max_records` records, refused the
  query. A first page shorter than requested is now taken as complete.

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
