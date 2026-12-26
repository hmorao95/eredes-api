"""Command-line interface for the :mod:`eredes` package, powered by python-fire.

`Fire <https://github.com/google/python-fire>`_ turns the :class:`EREDESCLI`
class into a CLI: each public method becomes a subcommand and its parameters
become flags. ``--log-level``, ``--log-file``, ``--requests-per-second``,
``--cache-dir`` and ``--no-cache`` are constructor flags shared by every
subcommand.

Examples:
    Find datasets, see the short names, describe one::

        eredes datasets consumption
        eredes shortcuts
        eredes info national-consumption
        eredes fields municipal-consumption

    Records to stdout, or to a CSV / Excel / Parquet / JSON file::

        eredes data national-consumption --start 2026-12-01 --end 2026-12-07
        eredes data municipal-consumption --filters "concelho=Lisboa|Porto" --start 2025
        eredes to-file lisbon.csv municipal-consumption --filters "concelho=Lisboa"

    Keep a CSV up to date::

        eredes update-csv national.csv national-consumption

    Progress on stderr and a full debug log::

        eredes data national-consumption --limit 10 --log-level info --log-file eredes.log
"""

from __future__ import annotations

import inspect
import io
import re
import sys
from typing import TYPE_CHECKING, Any

import pandas as pd
import requests
from wrapkit.cli import as_text, literal_keeping_codes, run, set_parse_fns
from wrapkit.http import QuotaExhausted
from wrapkit.log import configure_logging, package_logger

from eredes.client import DEFAULT_LOOKBACK_DAYS, DEFAULT_MAX_RECORDS, EREDESClient
from eredes.datasets import SHORTCUTS
from eredes.exceptions import EREDESError

if TYPE_CHECKING:
    from wrapkit.cache import CacheDir

# The package logger (the client logs to it); the CLI attaches its handlers here.
_log = package_logger("eredes")

# Marks the handlers the CLI installs, so reconfiguring replaces them instead of
# stacking duplicates.
_CLI_HANDLER_FLAG = "_eredes_cli_handler"

# Boolean flags, pinned to ``True`` so a bare flag works in any position
# (``eredes --no-cache info national-consumption``).
_BOOL_FLAGS = ("no_cache", "no_limit")


def _filters(value: Any) -> dict[str, Any] | None:
    """Read the ``--filters`` flag.

    Two spellings work: a dict, as Fire reads ``{concelho: [Lisboa, Porto]}``,
    and a text ``"concelho=Lisboa|Porto;nivel_de_tensao=Baixa Tensão"``
    (fields joined by ``;``, values by ``|``, so values may hold commas).

    Args:
        value: What Fire parsed, or ``None``.

    Returns:
        Field name to a value or a list of values, or ``None`` for no filter.

    Raises:
        ValueError: If a text part has no ``=``, or names a field a second time.
    """
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if isinstance(value, dict):
        return {str(k): v for k, v in value.items()}
    filters: dict[str, Any] = {}
    for part in str(value).split(";"):
        if not part.strip():
            continue
        key, sep, values = part.partition("=")
        if not sep or not key.strip():
            msg = f"--filters must look like 'field=value1|value2;other=value', got {value!r}."
            raise ValueError(msg)
        if key.strip() in filters:
            msg = (
                f"--filters names {key.strip()} twice; write its values together: "
                f"'{key.strip()}=value1|value2'."
            )
            raise ValueError(msg)
        items = [v.strip() for v in values.split("|")]
        filters[key.strip()] = items[0] if len(items) == 1 else items
    return filters or None


def _whole(value: Any, flag: str) -> int:
    """Validate a flag that takes a whole number.

    Args:
        value: What Fire parsed (an int, or text it could not read as one).
        flag: The flag's name, for the message.

    Returns:
        The number.

    Raises:
        ValueError: If ``value`` is not a whole number.
    """
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    msg = f"--{flag} must be a whole number, got {value!r}."
    raise ValueError(msg)


class EREDESCLI:
    """Query the E-REDES open data portal (Portuguese electricity distribution)."""

    def __init__(
        self,
        log_level: str = "WARNING",
        log_file: str | None = None,
        requests_per_second: float | None = None,
        cache_dir: str | None = None,
        no_cache: bool = False,
    ) -> None:
        """Capture options shared by every subcommand and set up logging.

        Args:
            log_level: Console log threshold: ``DEBUG``, ``INFO``, ``WARNING``
                (default, quiet) or ``ERROR``. Log lines go to stderr, so
                command output on stdout stays clean.
            log_file: Append a full DEBUG log with timestamps to this file.
            requests_per_second: Request rate; by default the most allowed
                (one a second). A slower rate is fine; a faster one is an
                error.
            cache_dir: Cache answers in this directory (off by default).
            no_cache: Do not use a cache, even with ``--cache-dir``.
        """
        configure_logging(
            _log, log_level, str(log_file) if log_file else None, flag=_CLI_HANDLER_FLAG
        )
        # Stored privately so Fire does not expose them as their own subcommands.
        self._requests_per_second = requests_per_second
        self._cache_dir = cache_dir
        self._no_cache = no_cache

    def _client(self) -> EREDESClient:
        """Build a client configured with the shared options.

        Returns:
            A new :class:`EREDESClient`.
        """
        cache_dir: CacheDir = None
        if self._cache_dir and not self._no_cache:
            cache_dir = str(self._cache_dir)
        return EREDESClient(
            requests_per_second=self._requests_per_second, cache_dir=cache_dir
        )

    def datasets(self, *words: str) -> str:
        """List the portal's datasets, or those matching some words, as CSV.

        Args:
            *words: Words to look for; none lists every dataset.

        Returns:
            One CSV row per dataset: id, title, records, last change, licence,
            publisher, themes, keywords (descriptions left out; see ``info``).
        """
        with self._client() as client:
            frame = client.datasets(" ".join(str(w) for w in words) or None)
        return frame.drop(columns=["description"]).to_csv(
            index=False, lineterminator="\n"
        )

    def shortcuts(self) -> str:  # ruff: ignore[unused-self] - a Fire subcommand
        """List the short names that stand for dataset ids, as CSV.

        Returns:
            One CSV row per short name: name, dataset id, description.
        """
        frame = pd.DataFrame(
            [(name, s.dataset_id, s.description) for name, s in SHORTCUTS.items()],
            columns=["name", "dataset_id", "description"],
        )
        return frame.to_csv(index=False, lineterminator="\n")

    def info(self, dataset: str) -> dict[str, Any]:
        """Describe a dataset.

        Args:
            dataset: A dataset id or short name.

        Returns:
            Its id, title, publisher, licence, last change, record count, date
            field, fields (name: type, label) and description.
        """
        with self._client() as client:
            meta = client.dataset(str(dataset))
        time_field = meta.time_field
        return {
            "dataset_id": meta.dataset_id,
            "title": meta.title,
            "publisher": meta.publisher,
            "license": meta.license or "(none set)",
            "modified": meta.modified.isoformat() if meta.modified else None,
            "records": meta.records_count,
            "date_field": time_field.name if time_field else None,
            "fields": {f.name: f"{f.type}: {f.label}" for f in meta.fields},
            "description": meta.description,
        }

    def fields(self, dataset: str) -> str:
        """List a dataset's fields as CSV.

        Args:
            dataset: A dataset id or short name.

        Returns:
            One CSV row per field: name, label, type, precision, description.
        """
        with self._client() as client:
            frame = client.fields(str(dataset))
        return frame.to_csv(index=False, lineterminator="\n")

    def data(  # ruff: ignore[too-many-parameters, too-many-positional-parameters] - one flag per records() option
        self,
        dataset: str,
        filters: Any = None,
        start: str | None = None,
        end: str | None = None,
        where: str | None = None,
        select: str | None = None,
        group_by: str | None = None,
        order_by: str | None = None,
        limit: int | None = None,
        max_records: int = DEFAULT_MAX_RECORDS,
        no_limit: bool = False,
    ) -> str:
        """Fetch a dataset's records and return them as CSV text (stdout).

        Args:
            dataset: A dataset id or short name.
            filters: ``"field=value1|value2;other=value"`` or a dict; each
                field once.
            start: The first day, period or instant kept (``2024``,
                ``2024-06``, ``2024-06-15``, ``2024-06-15T12:00``).
            end: The last day or period kept; a date and time is the first
                instant left out.
            where: An ODSQL condition of your own (``total > 1500000``).
            select: An ODSQL select clause (``datahora, total``).
            group_by: An ODSQL group_by clause, for aggregates in ``select``.
            order_by: An ODSQL order clause; the date field by default.
            limit: The most records to return.
            max_records: Refuse a request matching more records than this.
            no_limit: Lift the ``max_records`` guard.

        Returns:
            The records as CSV text.
        """
        with self._client() as client:
            frame = client.records(
                str(dataset),
                _filters(filters),
                start=as_text(start),
                end=as_text(end),
                where=as_text(where),
                select=as_text(select),
                group_by=as_text(group_by),
                order_by=as_text(order_by),
                limit=None if limit is None else _whole(limit, "limit"),
                max_records=None if no_limit else _whole(max_records, "max-records"),
            )
        return frame.to_csv(index=False, lineterminator="\n")

    def to_file(  # ruff: ignore[too-many-parameters, too-many-positional-parameters] - one flag per records() option
        self,
        output: str,
        dataset: str,
        filters: Any = None,
        start: str | None = None,
        end: str | None = None,
        where: str | None = None,
        select: str | None = None,
        limit: int | None = None,
        max_records: int = DEFAULT_MAX_RECORDS,
        no_limit: bool = False,
    ) -> str:
        """Write a dataset's records to a file (``eredes to-file PATH DATASET``).

        The format follows the extension: ``.csv``, ``.xlsx``, ``.parquet`` or
        ``.json``.

        Args:
            output: The file to write.
            dataset: A dataset id or short name.
            filters: See ``data``.
            start: See ``data``.
            end: See ``data``.
            where: See ``data``.
            select: See ``data``.
            limit: See ``data``.
            max_records: See ``data``.
            no_limit: See ``data``.

        Returns:
            A status line with the number of records written.
        """
        with self._client() as client:
            rows = client.to_file(
                output,
                str(dataset),
                _filters(filters),
                start=as_text(start),
                end=as_text(end),
                where=as_text(where),
                select=as_text(select),
                limit=None if limit is None else _whole(limit, "limit"),
                max_records=None if no_limit else _whole(max_records, "max-records"),
            )
        return f"Wrote {rows} records to {output}"

    def update_csv(
        self,
        path: str,
        dataset: str,
        filters: Any = None,
        lookback_days: int = DEFAULT_LOOKBACK_DAYS,
    ) -> str:
        """Create or bring up to date a CSV of a dataset's records.

        Args:
            path: The CSV to create or update.
            dataset: A dataset id or short name (with a date field).
            filters: The same filters each time (see ``data``).
            lookback_days: Days before the last stored date fetched again,
                to pick up revisions (consumption-forecast is fetched whole).

        Returns:
            A status line with the number of records fetched.
        """
        days = _whole(lookback_days, "lookback-days")
        with self._client() as client:
            fetched = client.update_csv(
                path, str(dataset), _filters(filters), lookback_days=days
            )
        return f"Fetched {fetched} records into {path}"


def _filters_arg(text: str) -> object:
    """Parse the raw ``--filters`` text as Fire would, keeping codes as text.

    A dict (``{coddistrito: [01, 11]}``) is parsed with leading-zero codes
    kept as text; the ``field=values;...`` spelling is passed on untouched.

    Args:
        text: The argument as typed.

    Returns:
        The parsed dict (or list), or the text itself.
    """
    if text.lstrip()[:1] in {"{", "["}:
        return literal_keeping_codes(text)
    return text


def _text_arg(text: str) -> str:
    """Keep a flag's text as typed (Fire would read ``2024`` as a number).

    Args:
        text: The argument as typed.

    Returns:
        The same text.
    """
    return text


# Keep leading-zero codes ("01") as text inside a dict filter, and bounds and
# clauses as typed.
set_parse_fns(
    EREDESCLI,
    {
        "filters": _filters_arg,
        "start": _text_arg,
        "end": _text_arg,
        "where": _text_arg,
        "select": _text_arg,
        "group_by": _text_arg,
        "order_by": _text_arg,
    },
)


def main(argv: list[str] | None = None) -> Any:
    """Entry point for the ``eredes`` console script.

    Args:
        argv: Optional argument list; defaults to ``sys.argv`` when ``None``.
            Passing a list lets tests drive the CLI without touching argv.

    Returns:
        Whatever the invoked subcommand returns (also printed by Fire).

    Raises:
        SystemExit: With code 1 after printing a concise message for an expected
            error (portal failure, network failure, spent quota, unknown
            dataset, invalid arguments, an output path that cannot be written)
            or for an option that the command does not have.
    """
    args = list(sys.argv[1:] if argv is None else argv)
    # Fire reports an option it does not know only after the command has run: by
    # then update-csv --filter (for --filters) would have written its file.
    words = [a.replace("-", "_") for a in args]
    methods = [f for name, f in vars(EREDESCLI).items() if name in words]
    known = {n for f in (EREDESCLI, *methods) for n in inspect.signature(f).parameters}
    # Fire reads -filter like --filter; a single letter it completes itself.
    options = {
        a.lstrip("-").split("=")[0] for a in args if re.match(r"--|-[A-Za-z]{2}", a)
    }
    unknown = {o for o in options if o.replace("-", "_") not in known | {"help"}}
    if methods and unknown and "--" not in args:
        msg = f"Error: this command has no option --{min(unknown)}."
        raise SystemExit(msg)
    return run(
        EREDESCLI,
        name="eredes",
        logger=_log,
        expected=(
            EREDESError,
            QuotaExhausted,
            ValueError,
            requests.RequestException,
            OSError,
        ),
        argv=args,
        bool_flags=_BOOL_FLAGS,
    )


def _utf8_pipes() -> None:
    """Write UTF-8 to stdout and stderr when they are pipes or files.

    On Windows, Python writes to a pipe or a file in the ANSI code page
    (cp1252), so Portuguese text piped to another program or redirected to a
    file could arrive garbled. An interactive console is left alone: Python
    already writes Unicode to it.
    """
    for stream in (sys.__stdout__, sys.__stderr__):
        if isinstance(stream, io.TextIOWrapper) and not stream.isatty():
            stream.reconfigure(encoding="utf-8")


def cli() -> None:
    """Run the ``eredes`` console script (and ``python -m eredes``).

    The console-script wrapper passes the entry point's return value to
    ``sys.exit``, which would print a command's output a second time, to
    stderr, and exit with status 1. Fire has already printed it, so it is
    dropped here and a successful command exits 0. Piped output is UTF-8.
    """
    _utf8_pipes()
    main()
