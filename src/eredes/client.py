"""The HTTP and data layer: :class:`EREDESClient`.

E-REDES, the operator of mainland Portugal's electricity distribution grid,
publishes its open data on an Opendatasoft portal
(``https://e-redes.opendatasoft.com``). Every dataset is read through the
portal's Explore API v2.1: the catalog, a dataset's description, its records
endpoint (pages of at most 100 records, no further than the 10,000th) and its
exports endpoint (all matching records in one answer). wrapkit's
:mod:`wrapkit.opendatasoft` builds the URLs and the parameters, quotes the
values put into ODSQL clauses and reads the answers.
"""

from __future__ import annotations

import logging
import re
from itertools import starmap
from typing import (
    TYPE_CHECKING,
    Any,
    ClassVar,
    Literal,
    Unpack,
    cast,
    overload,
    override,
)

import pandas as pd
import requests
from wrapkit import opendatasoft as ods
from wrapkit.client import BaseClient
from wrapkit.frames import as_polars as to_polars
from wrapkit.http import RateLimit, RetryPolicy
from wrapkit.incremental import read_existing
from wrapkit.io import frame_format
from wrapkit.log import package_logger

from eredes.datasets import FORECASTS, resolve
from eredes.exceptions import (
    BlockedError,
    DatasetNotFoundError,
    EREDESError,
    EREDESHTTPError,
    QuotaExceededError,
)
from eredes.files import check_target, write_file
from eredes.models import DatasetInfo, _utc, plain_text
from eredes.periods import bound_span

if TYPE_CHECKING:
    import datetime as dt
    from collections.abc import Iterable, Mapping, Sequence
    from pathlib import Path

    import polars as pl
    from wrapkit.client import ClientOptions

    from eredes.models import Field

__all__ = [
    "DEFAULT_LOOKBACK_DAYS",
    "DEFAULT_MAX_RECORDS",
    "PORTAL",
    "RATE_LIMIT",
    "EREDESClient",
]

#: The portal's address.
PORTAL = "https://e-redes.opendatasoft.com"

#: The request limit the client keeps to. The portal's ``X-RateLimit-Limit``
#: header gives an anonymous caller 5000 API calls a day (reset at midnight
#: UTC); it publishes no per-second limit, so one request a second is chosen.
RATE_LIMIT = RateLimit(
    requests_per_second=1.0,
    per_day=5000,
    source="X-RateLimit-Limit header (5000 a day); one a second chosen",
)

#: The most records :meth:`EREDESClient.records` fetches unless told
#: otherwise. The largest datasets hold over four million records, which one
#: export would send as several hundred megabytes of JSON.
DEFAULT_MAX_RECORDS = 250_000

#: Days before the last stored date that :meth:`EREDESClient.update_csv`
#: fetches again, to pick up revisions (billed consumption is revised when
#: bills are corrected).
DEFAULT_LOOKBACK_DAYS = 31

# ``update_csv`` warns before it fetches more earlier records than this again:
# as JSON, 50,000 records are some tens of megabytes.
_LARGE_FILL = 50_000

# Names the portal in error messages.
_SOURCE = "the E-REDES portal"

# The catalog's columns kept by ``datasets``, in order.
_CATALOG_COLUMNS = (
    "dataset_id",
    "title",
    "records_count",
    "modified",
    "license",
    "publisher",
    "theme",
    "keyword",
    "description",
)

# The pandas dtype of an empty column of each field type.
_EMPTY_DTYPES = {
    "double": "float64",
    "int": "Int64",
    "date": "datetime64[ns]",
    "datetime": "datetime64[ns, UTC]",
    "boolean": "boolean",
}

# Tells days, codes and figures kept as text from names.
_DIGIT = re.compile(r"\d")

# An ODSQL aggregate function call, as in ``count(*)`` or ``sum(total)``.
_AGGREGATE = re.compile(
    r"\b(?:count|sum|avg|min|max|median|percentile|envelope|bbox)\s*\(",
    re.IGNORECASE,
)


def _whole_number(value: object, name: str) -> int:
    """Check an argument that takes a whole number of zero or more.

    Args:
        value: The argument.
        name: Its name, for the message.

    Returns:
        The number.

    Raises:
        ValueError: If it is not a whole number of zero or more.
    """
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    msg = f"{name} must be a whole number of zero or more, got {value!r}."
    raise ValueError(msg)


def _bounds(
    start: dt.date | str | None, end: dt.date | str | None
) -> tuple[dt.date | None, dt.date | None]:
    """Read ``start`` and ``end`` into the first instant kept and the first left out.

    A day or a period is kept whole: as an end, ``2024-06-30`` and ``2024-06``
    both stop before 2024-07-01. A date and time is the first instant left out.

    Args:
        start: The first day, period or instant kept, or ``None``.
        end: The last day or period kept, or the first instant left out, or
            ``None`` (see :func:`eredes.periods.bound_span`).

    Returns:
        Both bounds, ``None`` where not given: a ``date`` for a midnight
        without a time zone, else a ``datetime``.

    Raises:
        ValueError: If a bound cannot be read, or ``start`` lies after ``end``.
            No record could match, and a file written with none would replace
            an earlier one.
    """
    low = None if start is None else _plain(bound_span(start)[0])
    high = None if end is None else _plain(bound_span(end)[1])
    if low is not None and high is not None and _utc(low) >= _utc(high):
        msg = f"start ({start}) is after end ({end}); an end with a time is itself left out."
        raise ValueError(msg)
    return low, high


def _plain(stamp: pd.Timestamp) -> dt.date:
    """Turn a timestamp into a ``date`` when it is a midnight without a zone.

    Args:
        stamp: The timestamp.

    Returns:
        A ``date`` for a naive midnight, else the timestamp itself.
    """
    if stamp.tzinfo is None and stamp == stamp.normalize():
        return stamp.date()
    return stamp


def _selection(
    info: DatasetInfo, filters: Mapping[str, object] | None
) -> dict[str, list[object]]:
    """Read ``filters`` into one list of values per field.

    Any collection counts as a list: a tuple, a set, an iterator, an array or
    a pandas column. Reading the result again changes nothing.

    Args:
        info: The dataset's description.
        filters: Field name to one value or a collection of them, or ``None``.

    Returns:
        Field name to its values, a missing one (``None``, ``NaN``) as
        ``None``. Values of a text field become text, so the code ``1``
        matches ``"1"`` and not the number.

    Raises:
        ValueError: If the dataset lacks a field, or a collection is empty.
    """
    selection: dict[str, list[object]] = {}
    for name, values in (filters or {}).items():
        text = info.field(name).type == "text"
        items: list[Any] = (
            list(cast("Iterable[object]", values))
            if pd.api.types.is_list_like(values)
            else [values]
        )
        if not items:
            msg = f"The filter on {name!r} has no values."
            raise ValueError(msg)
        missing = [pd.api.types.is_scalar(v) and pd.isna(v) for v in items]
        selection[name] = [
            None if gone else str(v) if text else v
            for v, gone in zip(items, missing, strict=True)
        ]
    return selection


def _condition(name: str, values: list[object]) -> str:
    r"""Return the ``where`` condition that keeps some values of a field.

    Args:
        name: The field's name.
        values: The values, from :func:`_selection`; ``None`` keeps the
            records without a value (``= null`` would match none).

    Returns:
        ``\`field\` = value``, ``\`field\` IN (value, ...)`` or
        ``\`field\` is null``, or two of them joined by OR, in parentheses.
    """
    # Each value once: a whole column may be given.
    literals = list(dict.fromkeys(ods.literal(v) for v in values if v is not None))
    parts = []
    if len(literals) == 1:
        parts.append(f"{ods.field(name)} = {literals[0]}")
    elif literals:
        parts.append(f"{ods.field(name)} IN ({', '.join(literals)})")
    if any(v is None for v in values):
        parts.append(f"{ods.field(name)} is null")
    return parts[0] if len(parts) == 1 else f"({' OR '.join(parts)})"


class EREDESClient(BaseClient):
    """Client for the E-REDES open data portal (Opendatasoft Explore API v2.1).

    Every method that takes a dataset accepts its id
    (``consumo-total-nacional``) or one of the short names in
    :data:`eredes.SHORTCUTS` (``national-consumption``).

    The client keeps to :data:`RATE_LIMIT`: one request a second, and at most
    5000 in any 24 hours (wrapkit raises ``QuotaExhausted`` rather than send
    more). Answers can be cached on disk (off by default) for six hours.

    Example:
        >>> from eredes import EREDESClient
        >>> with EREDESClient() as client:  # doctest: +SKIP
        ...     frame = client.records(
        ...         "national-consumption", start="2026-12-01", end="2026-12-07"
        ...     )
    """

    distribution: ClassVar[str] = "eredes-api"
    project_url: ClassVar[str] = "https://github.com/hmorao95/eredes-api"
    default_base_url: ClassVar[str] = ods.api_root(PORTAL)
    # Exports of a few hundred thousand records take a while to arrive.
    default_timeout: ClassVar[float] = 120.0
    rate_limit: ClassVar[RateLimit | None] = RATE_LIMIT
    # 429 means the daily quota is spent until midnight UTC: no retry helps.
    retry_policy: ClassVar[RetryPolicy] = RetryPolicy(
        statuses=frozenset({500, 502, 503, 504}),
        retry_after_statuses=frozenset({503}),
    )
    logger = package_logger("eredes")
    error_class: ClassVar[type[Exception]] = EREDESError
    default_cache_ttl: ClassVar[float] = 6 * 3600.0
    force_user_agent: ClassVar[bool] = True

    def __init__(self, **options: Unpack[ClientOptions]) -> None:
        """Set the client up; performs no network access.

        Args:
            **options: Keyword-only options of wrapkit's ``BaseClient``:
                ``timeout`` (seconds, default 120), ``session`` (a
                ``requests.Session`` to send through), ``requests_per_second``
                (at most 1), ``max_retries``, ``cache_dir`` (a folder, or
                wrapkit's ``DEFAULT_CACHE_DIR`` for ``~/.cache/eredes``;
                ``None``, the default, turns the cache off) and
                ``cache_ttl`` (seconds, default six hours).
        """
        super().__init__(**options)
        # Dataset descriptions already read, by id: each method needs the
        # fields' types, and they do not change within a session.
        self._infos: dict[str, DatasetInfo] = {}

    # ------------------------------------------------------------------ #
    # HTTP
    # ------------------------------------------------------------------ #
    @override
    def _check(self, resp: requests.Response, label: str) -> None:
        """Map a web page or an error status to the package's errors.

        Args:
            resp: The answer.
            label: The request's name, for messages.

        Raises:
            BlockedError: For a web page (the API always answers JSON).
            QuotaExceededError: For HTTP 429.
            EREDESHTTPError: For any other status of 400 or more.
        """  # ruff: ignore[extraneous-docstring-exception] - raised through the `error` variable
        if "html" in resp.headers.get("Content-Type", "").lower():
            msg = (
                f"{_SOURCE} answered {label} with a web page (HTTP "
                f"{resp.status_code}), not data: a block, a challenge or "
                "maintenance."
            )
            raise BlockedError(msg)
        if resp.status_code < 400:  # ruff: ignore[magic-value-comparison] - the first error status
            return
        try:
            body: object = resp.json()
        except ValueError:
            body = resp.text[:200]
        try:
            ods.raise_for_error(body, source=_SOURCE)
            detail = str(body)[:200]
        except ods.OpendatasoftError as exc:
            detail = str(exc).split(": ", 1)[-1]
        url = resp.url.split("?", 1)[0]
        error = QuotaExceededError if resp.status_code == 429 else EREDESHTTPError  # ruff: ignore[magic-value-comparison] - Too Many Requests
        raise error(resp.status_code, url, detail)

    def _get(self, url: str, params: Sequence[tuple[str, str]], label: str) -> Any:
        """Send a GET through the throttle, the retries and the cache.

        Args:
            url: The full URL.
            params: The query parameters.
            label: The request's name, for logs and messages.

        Returns:
            The decoded JSON.
        """
        resp = self._send("GET", url, params=list(params), label=label, cache=True)
        return self._decode_json(resp, label)

    # ------------------------------------------------------------------ #
    # Catalog and descriptions
    # ------------------------------------------------------------------ #
    def datasets(self, search: str | None = None) -> pd.DataFrame:
        """List the portal's datasets.

        Args:
            search: Words to look for in the datasets' metadata (the portal's
                full-text search); ``None`` lists every dataset.

        Returns:
            One row per dataset: ``dataset_id``, ``title``, ``records_count``,
            ``modified`` (UTC), ``license``, ``publisher``, ``theme`` and
            ``keyword`` (joined by ``"; "``) and ``description`` (plain
            text), ordered by id.
        """
        words = (search or "").strip()
        query = ods.Query(
            where=ods.literal(words) if words else None, order_by="dataset_id"
        )
        url = ods.catalog_url(self.base_url)
        data = self._get(url, ods.records_params(query, limit=ods.MAX_LIMIT), "catalog")
        total, frame = ods.parse_catalog(data, source=_SOURCE, error=EREDESError)
        frames = [frame]
        for page in ods.pages(total)[1:]:
            params = ods.records_params(query, limit=page.limit, offset=page.offset)
            data = self._get(url, params, f"catalog from {page.offset}")
            frames.append(ods.parse_catalog(data, source=_SOURCE, error=EREDESError)[1])
        catalog = pd.concat(frames, ignore_index=True)
        for name in _CATALOG_COLUMNS:
            if name not in catalog.columns:
                catalog[name] = pd.Series([None] * len(catalog), dtype=object)
        catalog = catalog.loc[:, list(_CATALOG_COLUMNS)].copy()
        for name in ("theme", "keyword"):
            catalog[name] = catalog[name].map(_joined)
        catalog["description"] = catalog["description"].map(plain_text)
        return catalog.reset_index(drop=True)

    def dataset(self, dataset: str) -> DatasetInfo:
        """Describe a dataset: its metadata and fields.

        Args:
            dataset: A dataset id or short name.

        Returns:
            The description.

        Raises:
            DatasetNotFoundError: If the portal has no such dataset.
            EREDESHTTPError: If the portal answers with another error.
        """
        dataset_id = resolve(dataset)
        if dataset_id not in self._infos:
            url = ods.dataset_url(self.base_url, dataset_id)
            try:
                data = self._get(url, [], dataset_id)
            except EREDESHTTPError as exc:
                if exc.status_code == 404:  # ruff: ignore[magic-value-comparison] - Not Found
                    raise DatasetNotFoundError(dataset_id) from exc
                raise
            ods.field_types(data, source=_SOURCE, error=EREDESError)
            self._infos[dataset_id] = DatasetInfo.from_json(data)
        return self._infos[dataset_id]

    def fields(self, dataset: str) -> pd.DataFrame:
        """List a dataset's fields.

        Args:
            dataset: A dataset id or short name.

        Returns:
            One row per field: ``name``, ``label``, ``type``, ``precision``
            (of a date or datetime) and ``description``.
        """
        info = self.dataset(dataset)
        return pd.DataFrame(
            [
                {
                    "name": f.name,
                    "label": f.label,
                    "type": f.type,
                    "precision": f.precision,
                    "description": f.description,
                }
                for f in info.fields
            ],
            columns=["name", "label", "type", "precision", "description"],
        )

    # ------------------------------------------------------------------ #
    # Records
    # ------------------------------------------------------------------ #
    def query(  # ruff: ignore[too-many-parameters] - keyword-only query options
        self,
        dataset: str,
        filters: Mapping[str, object] | None = None,
        *,
        start: dt.date | str | None = None,
        end: dt.date | str | None = None,
        where: str | None = None,
        select: str | None = None,
        group_by: str | None = None,
        order_by: str | None = None,
    ) -> ods.Query:
        """Build the query :meth:`records` sends, without sending it.

        Args:
            dataset: A dataset id or short name.
            filters: See :meth:`records`.
            start: See :meth:`records`.
            end: See :meth:`records`.
            where: See :meth:`records`.
            select: See :meth:`records`.
            group_by: See :meth:`records`.
            order_by: See :meth:`records`.

        Returns:
            The query: one ``where`` clause per filter, one for the dates and
            the caller's own, ordered by the date field unless ``order_by``
            says otherwise (or ``group_by`` is given: then by the portal's
            choice).

        Raises:
            ValueError: If a filter names a field the dataset lacks or has no
                values, a bound cannot be read, ``start`` lies after ``end``
                (both before any request), or one of them is given for a
                dataset without a date field.
        """
        # Read first, so that a mistake in them costs no request.
        low, high = _bounds(start, end)
        info = self.dataset(dataset)
        clauses = list(starmap(_condition, _selection(info, filters).items()))
        time_field = info.time_field
        if start is not None or end is not None:
            if time_field is None:
                msg = (
                    f"Dataset {info.dataset_id} has no date field, so start and "
                    "end do not apply."
                )
                raise ValueError(msg)
            clauses.append(ods.date_range(time_field.name, low, high))
        if where and where.strip():
            clauses.append(f"({where.strip()})")
        if order_by is None and group_by is None and time_field is not None:
            order_by = ods.field(time_field.name)
        return ods.Query(
            select=select, where=clauses or None, group_by=group_by, order_by=order_by
        )

    @overload
    def records(
        self,
        dataset: str,
        filters: Mapping[str, object] | None = ...,
        *,
        start: dt.date | str | None = ...,
        end: dt.date | str | None = ...,
        where: str | None = ...,
        select: str | None = ...,
        group_by: str | None = ...,
        order_by: str | None = ...,
        limit: int | None = ...,
        max_records: int | None = ...,
        as_polars: Literal[False] = ...,
    ) -> pd.DataFrame: ...

    @overload
    def records(
        self,
        dataset: str,
        filters: Mapping[str, object] | None = ...,
        *,
        start: dt.date | str | None = ...,
        end: dt.date | str | None = ...,
        where: str | None = ...,
        select: str | None = ...,
        group_by: str | None = ...,
        order_by: str | None = ...,
        limit: int | None = ...,
        max_records: int | None = ...,
        as_polars: Literal[True],
    ) -> pl.DataFrame: ...

    def records(  # ruff: ignore[too-many-parameters] - keyword-only query options
        self,
        dataset: str,
        filters: Mapping[str, object] | None = None,
        *,
        start: dt.date | str | None = None,
        end: dt.date | str | None = None,
        where: str | None = None,
        select: str | None = None,
        group_by: str | None = None,
        order_by: str | None = None,
        limit: int | None = None,
        max_records: int | None = DEFAULT_MAX_RECORDS,
        as_polars: bool = False,
    ) -> pd.DataFrame | pl.DataFrame:
        """Fetch a dataset's records, whole or filtered, as a typed frame.

        Up to 100 matching records come in one request to the records
        endpoint; more come in a second request, to the exports endpoint,
        which sends them all at once. With a ``group_by`` the portal does not
        say how many groups there are, so an answer of exactly 100 groups is
        followed by the export too.

        Args:
            dataset: A dataset id or short name.
            filters: Field name to the value, or list of values, to keep:
                ``{"concelho": ["Lisboa", "Porto"], "nivel_de_tensao":
                "Baixa Tensão"}``. An array or a pandas column counts as a
                list, and ``None`` keeps the records without a value. Values
                are compared exactly (case and accents count); see the values
                with ``group_by`` or a small ``limit``.
            start: The first day, period or instant kept, on the dataset's
                date field: ``2024``, ``2024-Q2``, ``2024-06``,
                ``2024-06-15``, ``2024-06-15T12:00``, or a ``date`` or
                ``datetime``. Other spellings work when they have one reading:
                ``15/06/2024`` does, ``01/06/2024`` is refused.
            end: The last day or period kept (``2024-06`` keeps all of June).
                A date and time is the first instant left out, and so is a
                ``datetime`` or ``Timestamp`` at midnight: with
                ``pd.Timestamp("2024-06-01")`` 1 June is left out, with
                ``"2024-06-01"`` or a ``date`` it is kept. Dates without a
                time zone are read in UTC, as the portal stores them.
            where: An ODSQL condition of your own, added with AND (for
                example ``total > 1500000``). It is sent as written: never
                build it from untrusted text.
            select: An ODSQL ``select`` clause (``datahora, total``, or
                ``concelho, sum(energia_ativa_kwh) as kwh``); every field by
                default.
            group_by: An ODSQL ``group_by`` clause (``concelho``), for the
                aggregates in ``select``; one row per group. Aggregates
                without it summarise every matching record in one row.
            order_by: An ODSQL ``order_by`` clause; the date field, oldest
                first, by default.
            limit: The most records to return; all by default.
            max_records: Refuse (``ValueError``) a request that matches more
                records than this and has no ``limit``, after the first
                request (at most 100 records) and before the export; ``None``
                lifts the guard. With a ``group_by`` it counts groups, and the
                export asks for at most ``max_records + 1``.
            as_polars: Return a polars frame (needs the ``polars`` extra).

        Returns:
            One row per record, one column per field in the dataset's order.
            ``date`` fields are naive timestamps, ``datetime`` fields UTC
            timestamps, ``double`` fields floats and ``int`` fields
            ``Int64``; text stays text (codes such as ``"01"`` keep their
            zeros).

        Raises:
            ValueError: For a bad argument (see :meth:`query`), or more
                matching records than ``max_records``.
        """
        query = self.query(
            dataset,
            filters,
            start=start,
            end=end,
            where=where,
            select=select,
            group_by=group_by,
            order_by=order_by,
        )
        info = self.dataset(dataset)
        if limit is not None:
            limit = _whole_number(limit, "limit")
        if max_records is not None:
            max_records = _whole_number(max_records, "max_records")
        page = ods.MAX_LIMIT if limit is None else min(limit, ods.MAX_LIMIT)
        # An aggregate without group_by comes back repeated once per matching
        # record, so one row is the whole answer.
        summary = group_by is None and bool(select and _AGGREGATE.search(select))
        if summary:
            page = min(page, 1)
        data = self._get(
            ods.records_url(self.base_url, info.dataset_id),
            ods.records_params(query, limit=page),
            info.dataset_id,
        )
        total, frame = ods.parse_records(
            data, types=info.types, source=_SOURCE, error=EREDESError
        )
        grouped = group_by is not None
        if grouped:
            # total_count counts the groups in this answer, not all of them, so
            # a full page may have left some out.
            more = len(frame) == page and (limit is None or limit > page)
        else:
            wanted = total if limit is None else min(limit, total)
            more = not summary and wanted > len(frame)
        guard = max_records if limit is None else None
        # Where more groups may follow, the export counts them.
        if guard is not None and not summary and not (grouped and more):
            count = len(frame) if grouped else total
            if count > guard:
                unit = "groups" if grouped else "records"
                raise ValueError(_too_many(f"{count} {unit}", info.dataset_id, guard))
        if more:
            frame = self._export(info, query, limit=limit, guard=guard)
        frame = _shaped(frame.iloc[:limit], info, select or group_by)
        return to_polars(frame, self.distribution) if as_polars else frame

    def _export(
        self,
        info: DatasetInfo,
        query: ods.Query,
        *,
        limit: int | None,
        guard: int | None,
    ) -> pd.DataFrame:
        """Fetch a query's records, or groups, from the exports endpoint.

        Args:
            info: The dataset's description.
            query: The query.
            limit: The most records to ask for, or ``None`` for all.
            guard: The most groups accepted from a query with a ``group_by``,
                whose number is not known beforehand, or ``None`` for any.

        Returns:
            The records, typed.

        Raises:
            ValueError: If there are more groups than ``guard``.
        """
        if query.group_by is None:
            guard = None
        self.logger.info("Exporting the records of %s", info.dataset_id)
        data = self._get(
            ods.export_url(self.base_url, info.dataset_id, "json"),
            # One group past the guard is enough to refuse the request.
            ods.export_params(query, limit=limit if guard is None else guard + 1),
            f"{info.dataset_id} export",
        )
        frame = ods.parse_export(
            data, types=info.types, source=_SOURCE, error=EREDESError
        )
        if guard is not None and len(frame) > guard:
            count = f"More than {guard} groups"
            raise ValueError(_too_many(count, info.dataset_id, guard))
        return frame

    # ------------------------------------------------------------------ #
    # Files
    # ------------------------------------------------------------------ #
    def to_file(
        self,
        output: str | Path,
        dataset: str,
        filters: Mapping[str, object] | None = None,
        **options: Any,
    ) -> int:
        """Write a dataset's records to a CSV, Excel, Parquet or JSON file.

        The format follows the extension (``.csv``, ``.xlsx``, ``.parquet``,
        ``.json``). Excel has no time zones, so UTC datetimes are written
        there without their offset.

        Args:
            output: The file to write; its folder must exist. An earlier file
                of that name stays as it was until the new one is complete.
            dataset: A dataset id or short name.
            filters: See :meth:`records`.
            **options: Any other keyword option of :meth:`records` (not
                ``as_polars``).

        Returns:
            The number of records written.
        """
        check_target(output)
        frame = self.records(dataset, filters, **options, as_polars=False)
        write_file(frame, output)
        return len(frame)

    def update_csv(
        self,
        path: str | Path,
        dataset: str,
        filters: Mapping[str, object] | None = None,
        *,
        lookback_days: int = DEFAULT_LOOKBACK_DAYS,
    ) -> int:
        """Create or bring up to date a CSV of a dataset's records.

        A missing (or empty) file is filled with every matching record. An
        existing one is read, the records from ``lookback_days`` before its
        last date onwards are fetched again, and they replace the stored ones
        from that date: new records are added, revised ones corrected and
        withdrawn ones dropped.

        A small request then counts the portal's earlier records month by
        month. Where the portal has more than the file, because ``filters`` ask
        for a value that is new to the file, or the portal has added a place
        with its past months or a late record, every matching record of those
        months is fetched, and no others. Nothing before the file's first date
        is added. A field that the portal has added since is filled in the same
        way, in every month. Records of values no longer asked for stay in the
        file up to the look-back, so pass the same ``filters`` each time.

        A dataset that ends in forecasts (:data:`eredes.datasets.FORECASTS`:
        ``consumption-forecast``) is fetched whole on every run, whatever
        ``lookback_days`` says, so that measurements replace the forecasts
        stored earlier. Stored records older than the portal's first one are
        kept.

        Args:
            path: The CSV file, one for each dataset.
            dataset: A dataset id or short name; it must have a date field.
            filters: See :meth:`records`.
            lookback_days: Days before the last stored date fetched again (not
                used for a dataset that ends in forecasts). A date in the
                future does not count as the last one.

        Returns:
            The number of records fetched. It is 0 when nothing matches yet and
            the file is new or holds no records. It is 0 too, with a warning in
            the log and the file left as it was, when the portal has withdrawn
            the file's last records but still has earlier ones, and when nothing
            of a dataset that ends in forecasts matches.

        Raises:
            ValueError: If the dataset has no date field, ``lookback_days``
                is negative, the file's name is that of another format, the
                file has columns that are not fields of the dataset, or no
                record matches at all although the file holds some (a mistake
                in ``filters``, most often). The file is left as it was.
        """
        days = _whole_number(lookback_days, "lookback_days")
        if frame_format(path) != "csv":
            msg = (
                f"update_csv keeps CSV files only, and {path} names another format: "
                "use a .csv name, or write the file with to_file."
            )
            raise ValueError(msg)
        check_target(path)
        info = self.dataset(dataset)
        time_field = info.time_field
        if time_field is None:
            msg = f"Dataset {info.dataset_id} has no date field to update by."
            raise ValueError(msg)
        selection = _selection(info, filters)
        stored = read_existing(
            path,
            _shaped(pd.DataFrame(), info, None),
            [f.name for f in info.value_fields],
            text_cols=[f.name for f in info.fields if f.type == "text"],
        )
        if stored.empty:
            fresh = self._fetch_all(info.dataset_id, selection, None)
            write_file(fresh, path)
            return len(fresh)
        if time_field.name not in stored.columns:
            msg = f"{path} has no {time_field.name!r} column: is it {info.dataset_id}?"
            raise ValueError(msg)
        stored = _typed(stored, info)
        when = stored[time_field.name]
        # The last date of these is a forecast, months after the last measurement,
        # so it does not tell which records have changed: read them all again.
        whole = info.dataset_id in FORECASTS
        cutoff = _last_date(when) - pd.Timedelta(days=days)
        fresh = self._fetch_all(info.dataset_id, selection, None if whole else cutoff)
        _check_columns(path, stored, fresh, info)
        if fresh.empty:
            since = "" if whole else f" since {cutoff:%Y-%m-%d}"
            held = len(stored) if whole else (when >= cutoff).sum()
            msg = (
                f"{info.dataset_id} has no record{since} that matches, but {path} "
                f"holds {held}; it was left as it was. "
            )
            # One more small request tells records that the portal has withdrawn
            # (earlier ones still match) from a misspelt filter (none does).
            if not whole and len(
                self.records(info.dataset_id, selection, end=cutoff, limit=1)
            ):
                msg += (
                    "The portal has earlier ones that match: it has withdrawn these, "
                    "or the filters are not the ones of this file. They stay in the "
                    "file until newer ones come."
                )
                self.logger.warning(msg)
                return 0
            msg += (
                "Check the filters (values are compared exactly). If the portal has "
                "renamed or withdrawn these records, keep this file and start another."
            )
            if whole:
                self.logger.warning(msg)
                return 0
            raise ValueError(msg)
        filled = fresh.iloc[:0]
        if whole:
            # Stored records from before the portal's first one are kept.
            kept = stored.loc[(when < fresh[time_field.name].min()).to_numpy()]
        else:
            kept, filled = self._complete(path, info, selection, stored, fresh, cutoff)
        merged = pd.concat(
            [part for part in (kept, filled, fresh) if len(part)], ignore_index=True
        )
        if len(filled):
            # The rows kept lie between the ones filled in.
            merged = merged.sort_values(
                time_field.name, kind="stable", ignore_index=True
            )
        write_file(merged, path)
        return len(filled) + len(fresh)

    def _complete(
        self,
        path: str | Path,
        info: DatasetInfo,
        filters: Mapping[str, list[object]],
        stored: pd.DataFrame,
        fresh: pd.DataFrame,
        cutoff: pd.Timestamp,
    ) -> tuple[pd.DataFrame, pd.DataFrame]:
        """Fetch the earlier records that the portal has and a file lacks.

        The records are counted month by month, and only the months in which
        the file has too few are fetched: a late record, or one that the portal
        counts and does not send, never costs the whole history again. If the
        file lacks a field of the dataset, every month is fetched.

        Args:
            path: The file, for the messages.
            info: The dataset's description (with a date field).
            filters: The filters, from :func:`_selection`.
            stored: The file's records.
            fresh: The records just fetched, from ``cutoff`` on.
            cutoff: The first instant of the look-back.

        Returns:
            The records from before ``cutoff`` that stay, and the ones fetched.

        Raises:
            EREDESError: If the portal does not count the records of a file
                that lacks a field. Otherwise the log says so and the next
                update counts them.
            RequestException: If the connection fails, in the same case.
        """
        name = cast("Field", info.time_field).name
        early = (stored[name] < cutoff).to_numpy()
        kept = stored.loc[early]
        if kept.empty:
            return kept, fresh.iloc[:0]
        added = [n for n in info.field_names if n not in stored.columns]
        asked = _asked_for(kept, info, filters)
        # Where this reading of the filters differs from the portal's, take every
        # stored record as asked for: else its month would be fetched each time.
        if not _asked_for(_as_stored(fresh, info), info, filters).all():
            asked[:] = True
        try:
            counts = self._count_by_month(info, filters, kept[name].min(), cutoff)
        except (EREDESError, requests.RequestException) as exc:
            if added:
                raise
            self.logger.warning(
                "The records of %s before %s were not counted (%s). If the update "
                "has brought new places or codes into %s, they begin there; the next "
                "update counts again.",
                info.dataset_id,
                f"{cutoff:%Y-%m-%d}",
                exc,
                path,
            )
            return kept, fresh.iloc[:0]
        months = kept[name].dt.tz_localize(None).dt.to_period("M")
        held = months[asked].value_counts().reindex(counts.index, fill_value=0)
        # A new name for an old place leaves the numbers of records as they were.
        # Where the file has more, the portal drops old records, and names come
        # and go with them.
        if 0 < (counts == held).sum() == (counts <= held).sum() and (
            renamed := _new_names(info, kept.loc[asked], stored.loc[~early], fresh)
        ):
            self.logger.warning(
                "%s: the portal no longer sends some names and sends others that are "
                "new to the file (%s). If it has renamed them in its earlier records "
                "too, delete the file and run again: before %s the file keeps the old "
                "names.",
                path,
                renamed,
                f"{cutoff:%Y-%m-%d}",
            )
        short = pd.PeriodIndex(counts.index[(counts > held) | bool(added)])
        if short.empty:
            return kept, fresh.iloc[:0]
        wanted = int(counts[short].sum())
        self.logger.log(
            logging.WARNING if added or wanted > _LARGE_FILL else logging.INFO,
            "%s lacks %s before %s: fetching the %d records of %d months again",
            path,
            f"the fields {added}" if added else "records",
            f"{cutoff:%Y-%m-%d}",
            wanted,
            len(short),
        )
        found = self._fetch_months(info, filters, short, kept[name].min(), cutoff)
        if len(found) < wanted:
            self.logger.warning(
                "The portal counts %d records of %s in these months and sent %d; the "
                "next update asks for them again.",
                wanted,
                info.dataset_id,
                len(found),
            )
        # Of a month that the portal has begun to drop, the earlier days stay.
        again = asked & months.isin(short) & (kept[name] >= found[name].min())
        return kept.loc[~again], found

    def _count_by_month(
        self,
        info: DatasetInfo,
        filters: Mapping[str, object],
        start: pd.Timestamp,
        end: pd.Timestamp,
    ) -> pd.Series:
        """Count the portal's records in each month, for ``update_csv``.

        Args:
            info: The dataset's description (with a date field).
            filters: See :meth:`records`.
            start: The first instant counted.
            end: The first instant left out.

        Returns:
            The number of matching records by month (UTC), oldest first.

        Raises:
            EREDESError: If the portal does not answer with these counts.
        """
        name = ods.field(cast("Field", info.time_field).name)
        rows = self.records(
            info.dataset_id,
            filters,
            start=start,
            end=end,
            select="count(*) as records",
            group_by=f"year({name}) as on_year, month({name}) as on_month",
            max_records=None,
        )
        if rows.empty:
            return pd.Series(dtype="int64", index=pd.PeriodIndex([], freq="M"))
        counts = rows.reindex(columns=["on_year", "on_month", "records"])
        counts = counts.apply(pd.to_numeric, errors="coerce")
        if counts.isna().to_numpy().any():
            msg = f"{_SOURCE} sent no counts by month, but {rows.iloc[0].to_dict()}"
            raise EREDESError(msg)
        months = pd.PeriodIndex(
            [
                pd.Period(year=int(year), month=int(month), freq="M")
                for year, month in zip(
                    counts["on_year"], counts["on_month"], strict=True
                )
            ]
        )
        return pd.Series(counts["records"].to_numpy(), index=months).sort_index()

    def _fetch_months(
        self,
        info: DatasetInfo,
        filters: Mapping[str, object],
        months: pd.PeriodIndex,
        start: pd.Timestamp,
        end: pd.Timestamp,
    ) -> pd.DataFrame:
        """Fetch every matching record of some months, for ``update_csv``.

        Args:
            info: The dataset's description (with a date field).
            filters: See :meth:`records`.
            months: The months (UTC), oldest first. Those that follow each other
                are asked for together.
            start: The first instant kept, in the first month or before it.
            end: The first instant left out, in the last month or after it.

        Returns:
            The records (a pandas frame).
        """
        spans: list[tuple[pd.Timestamp, pd.Timestamp]] = []
        for month in months:
            first, after = month.start_time, (month + 1).start_time
            if spans and spans[-1][1] == first:
                first = spans.pop()[0]
            spans.append((first, after))
        # The portal reads a time without a zone in UTC.
        start, end = start.tz_localize(None), end.tz_localize(None)
        frames = [
            self.records(
                info.dataset_id,
                filters,
                start=max(first, start),
                end=min(after, end),
                max_records=None,
            )
            for first, after in spans
        ]
        return pd.concat(frames, ignore_index=True)

    def _fetch_all(
        self,
        dataset_id: str,
        filters: Mapping[str, object] | None,
        start: pd.Timestamp | None,
    ) -> pd.DataFrame:
        """Fetch every matching record from ``start`` on, for ``update_csv``.

        Args:
            dataset_id: The dataset id.
            filters: See :meth:`records`.
            start: The first instant kept, or ``None`` for all.

        Returns:
            The records (a pandas frame).
        """
        return self.records(
            dataset_id,
            filters,
            start=None if start is None else _plain(start),
            max_records=None,
        )


def _too_many(count: str, dataset_id: str, max_records: int) -> str:
    """Say that a request matches more than ``max_records``.

    Args:
        count: What matches, such as ``"300000 records"``.
        dataset_id: The dataset id.
        max_records: The guard.

    Returns:
        The message, with the ways out.
    """
    return (
        f"{count} of {dataset_id} match; that is more than "
        f"max_records={max_records}. Narrow the request (filters, start, end), "
        "set a limit, or raise max_records (None lifts the guard)."
    )


def _check_columns(
    path: str | Path, stored: pd.DataFrame, fresh: pd.DataFrame, info: DatasetInfo
) -> None:
    """Refuse to update a file that has columns the dataset does not.

    A field that the file lacks is no reason to refuse: the portal may have
    added it, and the update fills it in.

    Args:
        path: The file, for the message.
        stored: Its records.
        fresh: Records of the dataset, with a column for every field.
        info: The dataset's description.

    Raises:
        ValueError: If the file has another column.
    """
    other = [name for name in stored.columns if name not in fresh.columns]
    if other:
        msg = (
            f"{path} has the columns {other}, which are not fields of "
            f"{info.dataset_id}; it was left as it was. If it holds another dataset, "
            "use another file: one for each dataset. If the portal has renamed or "
            "removed these fields, or you added the columns, take them out of the "
            "file, or delete it, and run again."
        )
        raise ValueError(msg)


def _asked_for(
    stored: pd.DataFrame, info: DatasetInfo, selection: Mapping[str, list[object]]
) -> pd.Series:
    """Say which stored records the filters of an update ask for.

    Args:
        stored: The records.
        info: The dataset's description.
        selection: The filters, from :func:`_selection`.

    Returns:
        ``True`` for each record whose texts and numbers are among the values
        asked for. A filter on a field of another type, or on one that the
        records lack, is not applied.
    """
    asked = pd.Series(data=True, index=stored.index)
    for name, values in selection.items():
        item = info.field(name)
        # A CSV holds an empty text and a missing value alike, as a blank.
        given = pd.Series([v for v in values if v not in {None, ""}], dtype=object)
        if item.numeric:
            given = pd.to_numeric(given, errors="coerce")
        elif item.type != "text":
            continue
        if name not in stored.columns:
            continue
        found = stored[name].isin(given.tolist())
        if len(given) < len(values):
            found |= stored[name].isna()
        asked &= found
    return asked


def _last_date(when: pd.Series) -> pd.Timestamp:
    """Return the date from which the look-back of an update is counted.

    Args:
        when: The dates of the stored records.

    Returns:
        The last one that is not in the future: a record dated years ahead by
        mistake must not keep later updates from reading anything else. The last
        one of all when every date is in the future.
    """
    now = pd.Timestamp.now(tz="UTC")
    past = when[when <= (now if when.dt.tz else now.tz_localize(None))]
    last: pd.Timestamp = (when if past.empty else past).max()
    return last


def _new_names(
    info: DatasetInfo, kept: pd.DataFrame, recent: pd.DataFrame, fresh: pd.DataFrame
) -> str:
    """Look for names in a file that the portal seems to have replaced by others.

    Args:
        info: The dataset's description.
        kept: The file's records from before the look-back.
        recent: The file's records from the look-back on.
        fresh: The portal's, which take their place.

    Returns:
        The text fields in which a name of both parts of the file is gone while
        another is new, with these names; empty if there are none. Texts with
        digits (days, codes, figures) are not taken for names.
    """
    found = []
    for name in (f.name for f in info.fields if f.type == "text"):
        if name not in kept.columns:
            continue
        old, last, now = (
            {
                t
                for t in part[name].dropna().astype(str).unique()
                if not _DIGIT.search(t)
            }
            for part in (kept, recent, fresh)
        )
        gone, new = sorted((old & last) - now), sorted(now - old - last - {""})
        if gone and new:
            found.append(f"{name}: {', '.join(gone[:5])} / {', '.join(new[:5])}")
    return "; ".join(found)


def _as_stored(frame: pd.DataFrame, info: DatasetInfo) -> pd.DataFrame:
    """Give fetched records the texts that a CSV of them would hold.

    Args:
        frame: The records.
        info: The dataset's description.

    Returns:
        A copy with every text field as text: a list of values, which the portal
        finds by each of them, becomes one text.
    """
    texts = [f.name for f in info.fields if f.type == "text"]
    return read_existing(frame, frame, text_cols=texts)


def _joined(value: object) -> str | None:
    """Join a list of catalog values (themes, keywords) into one text.

    Args:
        value: A list, a single value or ``None``.

    Returns:
        The values joined by ``"; "``, or ``None``.
    """
    if isinstance(value, (list, tuple)):
        return "; ".join(str(v) for v in value) or None
    return None if value is None or pd.isna(value) else str(value)


def _typed(stored: pd.DataFrame, info: DatasetInfo) -> pd.DataFrame:
    """Give the columns of a CSV read back the types :meth:`records` returns.

    Args:
        stored: The CSV's records (text, with numbers parsed).
        info: The dataset's description.

    Returns:
        A copy with ``date`` fields as naive timestamps, ``datetime`` fields
        as UTC timestamps and ``int`` fields as ``Int64``, so stored and
        fresh records are written alike.
    """
    frame = stored.copy()
    for item in info.fields:
        if item.name not in frame.columns:
            continue
        if item.type in {"date", "datetime"}:
            frame[item.name] = pd.to_datetime(
                frame[item.name], format="ISO8601", utc=item.type == "datetime"
            )
        elif item.type == "int":
            frame[item.name] = pd.to_numeric(frame[item.name]).astype("Int64")
    return frame


def _naive_dates(frame: pd.DataFrame, info: DatasetInfo) -> pd.DataFrame:
    """Drop the time zone the portal puts on ``date`` fields in grouped answers.

    A ``date`` field is sent as ``2026-09`` or ``2026-09-01`` in plain records
    but as ``2026-09-01T00:00:00+00:00`` with a ``group_by``.

    Args:
        frame: The records.
        info: The dataset's description.

    Returns:
        The records with every ``date`` field as naive timestamps.
    """
    aware = [
        f.name
        for f in info.fields
        if f.type == "date"
        and f.name in frame.columns
        and isinstance(frame[f.name].dtype, pd.DatetimeTZDtype)
    ]
    return frame.assign(**{name: frame[name].dt.tz_localize(None) for name in aware})


def _shaped(frame: pd.DataFrame, info: DatasetInfo, select: str | None) -> pd.DataFrame:
    """Put a frame's columns in the dataset's order, with typed empty columns.

    Args:
        frame: The records.
        info: The dataset's description.
        select: The ``select`` (or ``group_by``) clause sent, if any: its
            columns are kept as the portal named them.

    Returns:
        A frame with a fresh index. Without a ``select``, every field is a
        column (an empty result keeps them, typed); fields the portal did not
        send are added empty.
    """
    frame = _naive_dates(frame, info)
    if select is not None:
        return frame.reset_index(drop=True)
    columns: dict[str, pd.Series] = {}
    for item in info.fields:
        if item.name in frame.columns:
            columns[item.name] = frame[item.name].reset_index(drop=True)
        else:
            dtype = _EMPTY_DTYPES.get(item.type, "object")
            columns[item.name] = pd.Series([None] * len(frame), dtype=dtype)
    extra = [c for c in frame.columns if c not in columns]
    for name in extra:
        columns[name] = frame[name].reset_index(drop=True)
    return pd.DataFrame(columns, index=pd.RangeIndex(len(frame)))
