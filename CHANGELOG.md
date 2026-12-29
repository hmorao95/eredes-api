# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.2.0] - 2026-12-29

### Changed

- Require wrapkit 0.11 (`wrapkit>=0.11,<0.12`), up from 0.7. Responses and
  records are unchanged. The wrapper now takes part in the shared
  reproducibility tools: a build can be recorded with `WRAPKIT_SNAPSHOT=record`
  and replayed offline, and `wrapkit.provenance` records the requests behind a
  file. Files are written through wrapkit's byte-stable writer, so on Windows a
  stored CSV now ends its lines with `\n` and changes once the next time it is
  written.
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
- `--filters "concelho=Lisboa;concelho=Porto"` is refused, with the right form
  (`concelho=Lisboa|Porto`). Only the last value was used, without a message. A
  file made with a repeated field holds only that value: fetch it again.
- An `end` day written in another way than `2026-12-01` (`20261201`,
  `2026/12/01`, `2026-12-1`) is kept, in Python and on the command line. It was
  left out, so a 15-minute dataset lost its last day and a monthly one its whole
  last month. **A file written by `to_file` with such an `end`** stops a day or a
  month early: fetch it again.
- `start` and `end` given as text are refused when they can be read in two ways:
  `01/12/2026` was read as 12 January without a warning, while `13/12/2026` was
  read as 13 December. They raise `ValueError` before any request. Spellings with
  one reading still work: `13/12/2026`, `12/2026`, `1 December 2026`. A year of two
  digits, a weekday and the word `now` are refused too. **A file made with a day
  written before its month** may cover other dates than meant: fetch it again if
  both numbers are 12 or less.
- A `start` after the `end` raises `ValueError` before any request. The portal
  answered with no records, and `to_file` wrote them over an existing file of the
  same name, with exit code 0 on the command line. `start` is compared with the
  end of the period that `end` names, so `start="2026-03", end="2026"` is valid.
  **A file written with exchanged dates holds only the header**: fetch it again.
- `max_records` below 100 works. The number of matches was compared with it only
  before an export, so up to 100 records came back whatever it said: a call with
  `max_records=50` that matches 80 records returned them and now raises
  `ValueError`, as larger guards always did. Use `limit=50` to get the first 50.
  It counts groups in the same way.
- `update_csv` gives a place or code that is new to a file its whole history. A
  municipality added to the filters, or added by the portal with its past months,
  got only the last 31 days, without a message, and later runs never filled the
  gap. Each update now counts the portal's earlier records by month, one more
  small request (two for a file of 100 months or more), and fetches again the
  months in which the file has fewer, never the whole file for a few late records.
  If the count fails, the update is stored all the same, with a warning. More than
  50,000 such records are announced in the log before the download starts. **A
  file with such a gap is completed by its next `update_csv`**, if run with the
  same filters; nothing need be deleted. To recognise one, compare the first date
  of each place. Records that the portal publishes more than 31 days after their
  date are picked up in the same way.
- `update_csv` warns when the portal has replaced a name by another in all its
  records: the file keeps the old name before the look-back. **Delete such a file**
  (one place ends where another begins, 31 days before an update) and run again to
  have the new name throughout.
- `update_csv` stops with a `ValueError`, and leaves the file as it was, when no
  record matches although the file holds some. It removed the last 31 days, and 31
  days more at every further run, so a scheduled job with a spelling mistake in a
  filter (`concelho=lisboa`) ate the file away. **Such a file** ends earlier than
  the portal's data; the next `update_csv` with the right filters restores what the
  portal still has. A dataset that is late, and a query for which the portal has no
  records yet, are not errors. The file stays as it was, with a warning in the log
  and no error, when the portal has withdrawn only the last records (earlier ones
  still match), and for `consumption-forecast`.
- `update_csv` refuses a file whose columns are not the dataset's fields. Another
  dataset dated by a field of the same name (`datahora`, for example) was merged
  into it, and the recent rows of the first were removed. **Such a file has the
  columns of both**: delete it and make it again, one file for each dataset. A field
  that the portal has added since the file was made is filled in for every month,
  at the cost of fetching the records once more.
- `update_csv` refuses a name that ends in `.xlsx`, `.parquet` or `.json` at the
  first run, before any request. It wrote such a file, and the next run failed with
  a `UnicodeDecodeError` or a parser error. Use a `.csv` name, or `to_file`.
- A stored record dated in the future no longer stops `update_csv` from reading
  newer and revised records: the look-back is counted from the last date that is not
  in the future. **A file with such a date** may lack records and revisions: delete
  it and run again.
- `to_file` and `update_csv` replace a file only when the new one is complete. A
  full disk or an interrupted run left half a file and lost the old one. **A CSV
  cut in this way** ends in the middle of a line, or earlier than the portal's data;
  an Excel or Parquet file does not open: fetch it again. A file that is read-only,
  open in Excel or in a missing folder is now refused before anything is fetched.
  The new file is made in a folder beside the old one, so a folder in which files
  may be changed but not added no longer works.
- The command line refuses an option that the command does not have
  (`--filter` for `--filters`) before anything is fetched or written. The mistake
  was reported only at the end, after the file had been replaced by one made
  without the option.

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

[Unreleased]: https://github.com/hmorao95/eredes-api/compare/v0.2.0...HEAD
[0.2.0]: https://github.com/hmorao95/eredes-api/releases/tag/v0.2.0
[0.1.0]: https://github.com/hmorao95/eredes-api/releases/tag/v0.1.0
