# Agent guide

Instructions for AI coding agents working in this repository. Human contributors
may find it useful too.

## What this is

`eredes-api` (import name `eredes`, command `eredes`) is a small, typed Python
wrapper around the open data portal of E-REDES, the operator of mainland
Portugal's electricity distribution grid (`https://e-redes.opendatasoft.com`,
an Opendatasoft portal; the Explore API v2.1 is documented at
<https://help.opendatasoft.com/apis/ods-explore-v2/>). It lists and describes
the datasets and fetches their records, filtered on the server, as typed
pandas or polars frames, with file export, CSV updates, an opt-in on-disk
cache and a python-fire CLI.

Layout:

- `src/eredes/`: the package.
  - `client.py`: `EREDESClient`, the whole HTTP and data layer (`datasets`,
    `dataset`, `fields`, `query`, `records`, `to_file`, `update_csv`), built
    on wrapkit's `BaseClient`, which owns the session (`close`, `with`), the
    User-Agent, the base URL, the timeout, the retries, the disk cache and
    the throttle.
  - `periods.py`: `bound_span`, the reading of `start` and `end`: it refuses
    text with two readings and returns the first instant of the period and the
    first one after it.
  - `files.py`: `check_target`, which refuses a file that cannot be written
    before anything is fetched, and `write_file`, which replaces a file only
    when the new one is complete.
  - `models.py`: frozen dataclasses `DatasetInfo` and `Field`, and
    `plain_text` (the portal's HTML descriptions to text).
  - `datasets.py`: `SHORTCUTS`, short names for 13 datasets, and `resolve`.
  - `exceptions.py`: `EREDESError` and its subclasses.
  - `cli.py`: the Fire CLI (`EREDESCLI`; `main`, which returns the command's
    value for callers and tests; `cli`, the console-script entry point
    (`eredes.cli:cli`), which returns `None` so a successful command exits 0
    and switches redirected stdout/stderr to UTF-8).
  - `__main__.py`: only runs `cli()`, for `python -m eredes`.
  - `__init__.py`: re-exports the public API and defines `__version__`;
    `py.typed` marks the package typed.
- `tests/`: network-mocked pytest suite. `tests/conftest.py` builds every
  answer from **made-up** data in the portal's format (no recorded answers are
  stored). `test_live.py` holds the two optional live smoke tests (marker
  `live`, deselected by default).
- `docs/`: the Sphinx site (built in CI, published to GitHub Pages once the
  repository is public).
- `examples/`: runnable examples (they call the live portal).

Shared plumbing comes from [`wrapkit`](https://github.com/hmorao95/wrapkit),
from PyPI (`wrapkit>=0.11,<0.12` in `pyproject.toml`): the client base class
(`wrapkit.client.BaseClient`), `wrapkit.opendatasoft` (endpoint URLs, the
records and exports parameters and their limits, ODSQL quoting with `field`,
`literal` and `date_range`, paging, the answer parsers), the package logger
and CLI logging, the CLI runner (`wrapkit.cli.run`) with `as_text`,
`literal_keeping_codes` and `set_parse_fns`, the disk cache, retries, the
throttle and the User-Agent, period bounds (`period_start`/`period_end`),
polars conversion, `read_existing` and the file formats
(`wrapkit.io.write_frame`, called only by `write_file` in `files.py`: write
files only through that). Fix shared bugs there, release it to PyPI, then
raise the bound here. These stay here: the portal's address and quota, the
shortcuts, the choice between the records and exports endpoints, the
`max_records` guard, filter and bound handling, the CSV update, and the
replacement of files.

Since 0.10, `write_frame` writes through a private temporary folder of its own,
so on Windows only the writer may read the file it makes, wherever it is moved
later (`test_written_file_has_the_rights_of_its_folder` shows it), and CSV lines
end in `\n` on Windows too. `write_frame` replaces its target, so it cannot
write to a device or a pipe such as `/dev/stdout`: `files._write_device` makes
the CSV in a temporary folder and sends its bytes on.

## Setup

Managed with [uv](https://docs.astral.sh/uv/). One command:

```bash
uv sync
```

`.python-version` pins the local environment to Python 3.12, the minimum
supported version. CI sets `UV_PYTHON` for each job (3.12 for the checks,
3.12 and 3.13 for the tests). Keep that variable.

On Windows, deep checkout paths break mypy and deptry ("filename too long"):
run `git config core.longpaths true`, and if needed point uv at a short
environment path with `UV_PROJECT_ENVIRONMENT`.

Run anything through `uv run`:

```bash
uv run eredes datasets consumption
uv run python -m eredes --help
```

The portal is public: no API key or other secret is needed, for live use or
for the tests.

## Quality gate (must pass before every commit)

CI runs exactly these; run them locally first:

```bash
uv run ruff check .
uv run ruff format --check .
uv run codespell src tests docs README.md CHANGELOG.md
uv run deptry src
uv run interrogate -c pyproject.toml src tests         # docstring coverage >= 95%
uv run mypy                                             # strict
uv run ty check
uv run pytest                                           # also checks pyproject == CITATION == README
uv run --group docs sphinx-build -W --keep-going -b html docs docs/_build/html   # docs build, warnings are errors
uv lock --check
```

`uv run pytest` also enforces test coverage >= 95% (`fail_under` in
`[tool.coverage.report]`) and deselects the live tests (`-m 'not live'` in
`addopts`; run them with `uv run pytest -m live --no-cov`, eleven requests, some
seconds). The docs build runs in its own workflow
(`.github/workflows/docs.yml`). `docs/usage.md` mirrors the README from
"Usage" to "Errors": keep them in step when a feature changes.

`uvx pre-commit run --all-files` runs the hooks in `.pre-commit-config.yaml`
(install them once with `uvx pre-commit install`). Besides ruff, codespell,
mypy, ty and the whitespace checks, they validate `pyproject.toml`
(validate-pyproject), keep `uv.lock` in step with it (uv-lock), and check the
workflows with zizmor, actionlint and check-github-workflows. Every hook is
pinned to a commit SHA; the ruff and codespell hooks match the versions in
`uv.lock`.

Do not weaken the gate to make it pass. Fix the code, or if a rule is genuinely
wrong for a case, add a narrowly-scoped ignore with a comment explaining why.

## The API, as found

Checked live on 17 December 2026 with about 40 small requests.

### Limits and terms

- **Quota:** every answer carries `X-RateLimit-Limit: 5000`,
  `X-RateLimit-Remaining` and `X-RateLimit-Reset: <next midnight UTC>`: 5000
  calls a day for an anonymous caller, counted per IP address. No per-second
  limit is published.
- `RATE_LIMIT = RateLimit(requests_per_second=1.0, per_day=5000)`: one
  request a second (chosen) and wrapkit's rolling 24-hour count, which raises
  `QuotaExhausted` at 5000 instead of sending more. Keep every request behind
  the throttle and never raise either number.
- **429** (quota spent): `{"errorcode": ..., "error": ..., "call_limit": ...,
  "limit_time_unit": ..., "reset_time": ...}`. Not retried (waiting does not
  help before midnight UTC): `QuotaExceededError`. 500, 502, 503 and 504 are
  retried with backoff. 429 was not hit while probing.
- No bot challenge or CDN challenge was seen. `BlockedError` is raised for
  any HTML answer; never add code that tries to pass a challenge.
- `robots.txt` is Opendatasoft's stock file: it disallows `/api/` (and the
  download pages) for every crawler (`User-agent: *`). The client is not a
  crawler: it sends only the requests a user asks for, throttled, and the
  portal documents the API on every dataset's "API" tab. Do not add crawling
  (walking every dataset or page unprompted).
- **Licences:** each dataset states its licence in `metas.default.license`.
  On 17 December 2026: 65 datasets `CC BY 4.0`, three `Public domain`
  (`districts-portugal`, `municipalities-portugal`, `civil-parishes-portugal`),
  two with none (`news-events`, `articles`, the portal's own pages). The
  portal's "Terms" link (`/terms/terms-and-conditions/`) redirects to the
  general terms of www.e-redes.pt, which govern that website and its
  "Materials"; the datasets' own licences are the grant for the data. Keep
  the README "Data and terms" section in step with both.

### Endpoints (Explore API v2.1, root `https://e-redes.opendatasoft.com/api/explore/v2.1`)

- **`catalog/datasets`**: `{"total_count": 70, "results": [...]}`; each item
  has `dataset_id`, `has_records`, `features`, `metas.default` (`title`,
  `description` in HTML, `license`, `publisher` = `E-REDES`, `modified`,
  `records_count`, `theme`, `keyword`) and `fields`. A string literal as
  `where` (`where="solar"`) is a full-text search.
- **`catalog/datasets/{id}`**: one such item. `fields[]`: `name`, `label`
  (English), `type` (`text`, `int`, `double`, `date`, `datetime`,
  `geo_point_2d`, `geo_shape`...), `description`, `annotations` (`facet`,
  `timeserie_precision`: `minute`, `day`, `month`).
- **`.../records`**: `limit` at most 100, `offset + limit` at most 10,000
  (400 beyond: checked with `offset=9950&limit=100`). `{"total_count": n,
  "results": [...]}`. `limit=0` returns only the count. Note that a
  dataset's `records_count` in the catalog can differ from the records
  endpoint's `total_count` (`consumo-total-nacional`: 454,224 against
  138,637 records since 2023-01-01).
- **`.../exports/json`**: every matching record in one JSON list, no window;
  takes the same `select`, `where`, `group_by`, `order_by` and `limit`.
- Several `where` parameters are combined with AND. `IN ("a", "b")` works on
  text fields. `date'2026-12-15T01:00:00'` literals compare with datetime
  fields; datetimes are stored and sent in UTC (`+00:00`).
- With `group_by`, a grouped `date` field comes back as a datetime with an
  offset (`2026-07-01T00:00:00+00:00`); `_naive_dates` drops it.
- With `group_by`, `total_count` is the number of groups **sent**, not of all
  groups (23 December 2026: municipal consumption by `concelho` gives 100 with
  `limit=100` and 296 with `limit=1000`). `records` therefore takes a full page
  as a sign of more groups and goes to the export. wrapkit's
  `opendatasoft` helpers `pages` and `needs_export` rely on the total: do not
  use them for grouped queries.
- An aggregate in `select` without `group_by` (`select=count(*) as n`) is
  **not** collapsed: the summary row is repeated once per matching record (up
  to the limit, and in exports for all of them), and `total_count` is the
  number of records. `records` spots such a select (`_AGGREGATE`) and asks for
  one row. `group_by` needs a field or function (`year(data)`); a constant
  (`"all"`, `1`) is a syntax error.
- `update_csv` counts the stored months with `select=count(*) as records` and
  ``group_by=year(`data`) as on_year, month(`data`) as on_month``. The form is
  that of the Explore API documentation (functions and labels in `group_by`).
  Checked live on 26 December 2026, on a `datetime` and on a `date` field: the
  numbers are whole, the months are those of UTC, the groups are not in the order
  of their dates, and they add up to the number of records that the same `where`
  gives without `group_by`. If the portal refuses the count, sends it in another
  form or does not answer, the update still works, logs a warning and leaves the
  history of a new place out. The count is by month and not by date because a
  15-minute dataset would answer with a row for every record.
- A comparison with `null` (`field = null`) is never true: missing values are
  asked for with `field is null`. Checked live the same day, alone and in
  `(field IN ("a", "b") OR field is null)`; with `group_by` they form one group,
  sent as `null`.

### The datasets behind the shortcuts (fields, 17 December 2026)

- `consumo-total-nacional`: `datahora` (datetime, 15 minutes), `dia`, `mes`,
  `ano`, `date`, `time` (text and date parts), `bt`, `mt`, `at`, `mat`,
  `total` (double, kWh by voltage level). From 2023-01-01, updated daily.
- `energia-produzida-total-nacional`: `datahora`, ..., `dgm` (market
  production, from REN), `pre` (special regime), `total`.
- `energia-injetada-na-rede-de-distribuicao`: `datahora`, ..., `cogeracao`,
  `eolica`, `fotovoltaica`, `hidrica`, `outras_tecnologias`, `rede_dist`.
- `previsao-de-consumo`: like `consumo-total-nacional` (`data`, `hora`),
  measured so far and forecast to the end of the year (`FORECASTS`:
  `update_csv` fetches it whole, since its last date is always 31 December).
- `3-consumos-faturados-por-municipio-ultimos-10-anos`: `data` (date, month),
  `ano`, `mes`, `distrito`, `concelho`, `freguesia` (upper case),
  `nivel_de_tensao` (`Baixa Tensão`; `Muito Alta, Alta e Média Tensões`),
  `energia_ativa_kwh`, the codes `coddistrito`, `coddistritoconcelho`,
  `coddistritoconcelhofreguesia` (text) and `mes_int`. Since November 2020;
  consumption the GDPR keeps from a parish is grouped as "OUTROS <district>".
- `02-consumos-faturados-por-codigo-postal-ultimos-5-anos`: `date`,
  `codigopostal` (four digits), `energiaativa` (double) and
  `energia_ativa_kwh` (the same value as text, `"36172.709 kWh"`).
- `8-total-upac-mensal`: `data`, place names and codes, `codigo_postal`,
  `tipo_de_tecnologia`, `nivel_de_tensao`, `escalao_de_potencia_instalada`,
  `numero_de_instalacoes`, `potencia_instalada_upac_kw`.

### Errors

- **Unknown dataset:** 404 `{"error_code": "NotFoundResource", "message":
  "The requested dataset <id> does not exist."}` → `DatasetNotFoundError`.
- **Bad ODSQL:** 400 `{"error_code": "ODSQLSyntaxError", "message": "ODSQL
  syntax exception: ... Clause(s) containing the error(s): where."}` →
  `EREDESHTTPError` with the message as `detail`.
- **Past the records window:** 400 (use the export).

## Conventions

- **Docstrings**: Google style: a summary line, an explanatory paragraph where
  useful, then `Args:` / `Returns:` / `Raises:`. `interrogate` and the ruff
  `D`/`DOC` rules enforce this. Comment non-obvious lines.
- **Typing**: `mypy --strict` and `ty check` must pass; annotate everything.
  `from __future__ import annotations` is on. `records` is overloaded on
  `as_polars` so callers get `pd.DataFrame` or `pl.DataFrame`.
- **Exceptions**: assign the message to a `msg` variable, then `raise` (ruff
  `EM`). Package errors derive from `EREDESError`; bad arguments (unknown
  field, unreadable bound, too many records) are `ValueError`. Check arguments
  before the first request, and never write a file after a mistake.
- **Files**: a file that replaces the user's is made in a folder beside it
  (`.eredes-...`) and moved into its place. Never use `tempfile` for it: its
  folders are private on Windows, and so are the files made in them.
- **HTTP**: every request goes through `EREDESClient._get`, which hands it to
  `BaseClient._send` with `cache=True`: cache lookup, retries, UTF-8 and the
  throttle. `_check` maps a web page or an error status to the package's
  errors (reading the portal's message with `ods.raise_for_error`). The
  User-Agent is `BaseClient`'s (`distribution = "eredes-api"` and its
  installed version), sent even through a caller's session
  (`force_user_agent`).
- **ODSQL**: user values go into clauses only through `ods.literal`, field
  names only through `ods.field` (after checking the dataset has the field),
  dates only through `ods.date_range`. The caller's own `where`, `select`,
  `group_by` and `order_by` are passed as written and documented as such.
- **Cache**: off by default (`cache_dir=None`). A caller opts in with a folder
  or wrapkit's `DEFAULT_CACHE_DIR` (`~/.cache/eredes`); six-hour TTL. Keep
  the default off.
- **Secrets**: none are needed. If an Opendatasoft API key is ever supported
  (it raises the quota), read it from an environment variable, send it in
  the `Authorization: Apikey ...` header and never commit, log or cache it.
- **Line length**: formatter targets 88; `E501` allows up to 150.
- **Imports**: fire is imported lazily (inside wrapkit's `run`) on purpose.

## Writing for human readers

Code comments, docstrings, docs, changelog entries, commit messages and PR
descriptions are read later by people who were not in the session that wrote
them. Write for those readers.

- Base public text on the final code and on facts you have checked. Describe
  the behaviour a user sees, or the problem being fixed, before the
  implementation, and use the real names of functions, files and parameters.
- Leave out abandoned approaches, intermediate edits, tool use, the local
  commands you ran, branch or draft status and the history of the session,
  unless the reader needs them to understand the change.
- A PR description says what changed and why. Do not list the checks CI
  already runs; do mention what CI cannot show, such as a run against the live
  service or a decision about the data terms.
- Keep existing comments that are still useful; change them only when the
  change makes them wrong.
- Before finishing, reread every text you changed as someone who has none of
  the session's context.

## Code review

- Be thorough: report bugs, regressions, weak or missing tests, unclear code,
  needless complexity and departures from this guide.
- Number the findings and order them by severity. Give the file and line for
  each, and mark it blocking or non-blocking.
- Review the change, not the codebase: do not report unrelated issues that
  were there before it. Do not hold human authors to rules meant only for
  agent sessions.

## Tests

- Never hit the network. HTTP is stubbed with `responses`. Register answers
  through `tests/conftest.py` (`add`, `add_meta`, `add_records`,
  `add_export`, `add_counts`), or let `serve` stand in for the portal: it filters
  and counts made-up records itself. Unregistered requests fail the test.
  `params(i)` and `path_of(i)` decode what call `i` sent.
- **Test data must be made up.** `conftest.py` builds three datasets modelled
  on the portal's (`meta`, `national_rows`, `municipal_rows`) with values
  from simple formulas. Never store or paste real E-REDES answers or values
  in the repository, even trimmed: the package ships no data, and a fixture
  must not need the portal's licence to be shared.
- CLI tests drive `eredes.cli.main([...])` with an argv list.
- `tests/conftest.py` loads `wrapkit.testing` (`pytest_plugins`); its autouse
  fixtures turn on `wrapkit_sleeps` (sleeps recorded, not slept; the
  `sleeps` fixture returns them), `wrapkit_fresh_throttles` and
  `isolated_home` (the default cache lands in a temporary folder), and reset
  the CLI's log handlers after each test. Never patch `wrapkit.http`
  internals.
- Add tests for every new behaviour; keep coverage healthy.

## Dependencies

- Add runtime deps with `uv add <pkg>`; dev/typing deps go in the `dev`/`typing`
  groups in `pyproject.toml`.
- A dependency used only at runtime by pandas (e.g. `pyarrow`) must be added to
  `[tool.deptry.per_rule_ignores] DEP002`, since it is not imported directly.

## Citation and data terms

Keep `CITATION.cff` and the README citation in step with each release (the
author e-mail is the GitHub no-reply address), and keep the README "Data and
terms" section true: the MIT License covers the code only; each dataset's own
licence applies to its data (mostly CC BY 4.0: credit E-REDES); no data is
shipped in the package, and the tests use made-up values only.

## Git and releases

- Work on a branch (`feature/…`, `fix/…`, `chore/…`), open a PR, and squash-merge
  once CI is green. Reference issues with `Closes #N`.
- **Commit as the repo owner.** Do not skip hooks or bypass signing.
- **Releasing** (SemVer): after merging to `main`,
  1. move the `[Unreleased]` changelog items under a new `## [X.Y.Z] - <date>`
     section and update the compare links at the bottom;
  2. bump the version in **`pyproject.toml`**, **`CITATION.cff`** (`version` and
     `date-released`), **`src/eredes/__init__.py`** (`__version__`), the README
     citation line, and **`uv.lock`** (`uv lock`);
  3. commit, push, wait for CI;
  4. `git tag -a vX.Y.Z` and `gh release create vX.Y.Z`.
- Releases publish to PyPI as `eredes-api`: publishing a GitHub release runs
  `.github/workflows/publish.yml` (there is no manual trigger), which checks
  that the tag, `pyproject`, `CITATION` and `__version__` agree, then runs
  `uv build` and `uv publish` through PyPI Trusted Publishing (needs the
  Trusted Publisher and the `pypi` environment, not set up yet). Actions are
  pinned to commit SHAs; Dependabot keeps them current.
