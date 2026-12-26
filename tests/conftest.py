"""Shared pytest fixtures for the eredes test-suite.

The portal is never called. Its answers are built here, in the shape the
Explore API v2.1 sends them, from made-up data: two datasets modelled on the
portal's (a 15-minute national series and a monthly table by place), with
values that follow simple formulas, not E-REDES's figures.
"""

from __future__ import annotations

import datetime as dt
import json
import re
from collections import Counter
from functools import cache
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qs, urlsplit

import pandas as pd
import pytest
import responses
from wrapkit.testing import cli_logger_fixture

from eredes import EREDESClient
from eredes.cli import _CLI_HANDLER_FLAG

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

# wrapkit's fixtures: fake sleeps, fresh throttles, an isolated home folder.
pytest_plugins = ["wrapkit.testing"]

# The API root every mocked route is registered under.
BASE = "https://e-redes.opendatasoft.com/api/explore/v2.1"

NATIONAL = "consumo-total-nacional"
MUNICIPAL = "3-consumos-faturados-por-municipio-ultimos-10-anos"
FORECAST = "previsao-de-consumo"
PLACES = "districts-portugal"


def _field(
    name: str, kind: str, label: str, precision: str | None = None
) -> dict[str, Any]:
    """Return one entry of a dataset's ``fields`` list."""
    annotations = {"timeserie_precision": precision} if precision else {}
    return {
        "name": name,
        "label": label,
        "type": kind,
        "description": None,
        "annotations": annotations,
    }


def meta(dataset_id: str) -> dict[str, Any]:
    """Return the description of one of the made-up datasets."""
    fields = {
        NATIONAL: [
            _field("datahora", "datetime", "Date/Time", "minute"),
            _field("dia", "text", "Day"),
            _field("date", "date", "Date", "day"),
            _field("bt", "double", "Low Voltage (kWh)"),
            _field("total", "double", "Total (kWh)"),
        ],
        FORECAST: [
            _field("datahora", "datetime", "Date/Time", "minute"),
            _field("total", "double", "Total (kWh)"),
        ],
        MUNICIPAL: [
            _field("data", "date", "Date", "month"),
            _field("concelho", "text", "Municipality"),
            _field("coddistrito", "text", "District Code"),
            _field("energia_ativa_kwh", "double", "Active Energy (kWh)"),
            _field("mes_int", "int", "month_int"),
        ],
        PLACES: [
            _field("name", "text", "Name"),
            _field("code", "text", "Code"),
        ],
    }[dataset_id]
    return {
        "dataset_id": dataset_id,
        "has_records": True,
        "features": ["analyze"],
        "metas": {
            "default": {
                "title": f"Made-up {dataset_id}",
                "description": "<p>Made-up data for the tests.</p><ul><li>One &amp; two</li></ul>",
                "license": "CC BY 4.0",
                "publisher": "E-REDES",
                "modified": "2026-12-01T10:00:00+00:00",
                "records_count": 1234,
                "keyword": ["made up"],
                "theme": ["Consumption and Energy", "Tests"],
            }
        },
        "fields": fields,
    }


def national_rows(
    count: int, start: str = "2026-01-01T00:00:00"
) -> list[dict[str, Any]]:
    """Return ``count`` made-up 15-minute records from ``start`` (UTC)."""
    first = dt.datetime.fromisoformat(start)
    rows = []
    for i in range(count):
        when = first + dt.timedelta(minutes=15 * i)
        rows.append(
            {
                "datahora": when.isoformat() + "+00:00",
                "dia": f"{when.day:02d}",
                "date": when.date().isoformat(),
                "bt": 1000.0 + i,
                "total": 2000.0 + 2 * i,
            }
        )
    return rows


def municipal_rows() -> list[dict[str, Any]]:
    """Return made-up monthly records for two places and two months."""
    return [
        {
            "data": f"2026-0{month}",
            "concelho": place,
            "coddistrito": code,
            "energia_ativa_kwh": 100.0 * month + offset,
            "mes_int": month,
        }
        for month in (1, 2)
        for place, code, offset in (("Lisboa", "11", 1.5), ("Porto", "13", 2.5))
    ]


def page(rows: list[dict[str, Any]], total: int | None = None) -> dict[str, Any]:
    """Return a records page as the portal sends it."""
    return {"total_count": len(rows) if total is None else total, "results": rows}


def add(
    path: str,
    payload: Any,
    *,
    status: int = 200,
    content_type: str = "application/json; charset=utf-8",
) -> None:
    """Register an answer for a path below the API root (any query)."""
    body = payload if isinstance(payload, str) else json.dumps(payload)
    responses.add(
        responses.GET,
        f"{BASE}/{path}",
        body=body.encode("utf-8"),
        status=status,
        content_type=content_type,
    )


def add_meta(dataset_id: str) -> None:
    """Register a made-up dataset's description."""
    add(f"catalog/datasets/{dataset_id}", meta(dataset_id))


def add_records(
    dataset_id: str, rows: list[dict[str, Any]], total: int | None = None
) -> None:
    """Register a made-up records page."""
    add(f"catalog/datasets/{dataset_id}/records", page(rows, total))


def add_export(dataset_id: str, rows: list[dict[str, Any]]) -> None:
    """Register a made-up JSON export."""
    add(f"catalog/datasets/{dataset_id}/exports/json", rows)


def add_counts(dataset_id: str, name: str, rows: list[dict[str, Any]]) -> None:
    """Register the answer to the count by month that ``update_csv`` asks for."""
    add_records(dataset_id, _by_month(rows, name))


def add_groups(dataset_id: str, rows: list[dict[str, Any]]) -> None:
    """Register the answers to a grouped query, from the records and the export.

    Both honour ``limit``, and as on the portal ``total_count`` is the number
    of groups sent, not of all groups.
    """

    def cut(request: Any) -> list[dict[str, Any]]:
        sent = parse_qs(urlsplit(str(request.url)).query)
        return rows[: int(sent["limit"][0])] if "limit" in sent else rows

    root = f"{BASE}/catalog/datasets/{dataset_id}"
    responses.add_callback(
        responses.GET,
        f"{root}/records",
        callback=lambda r: (200, {}, json.dumps(page(cut(r)))),
        content_type="application/json",
    )
    responses.add_callback(
        responses.GET,
        f"{root}/exports/json",
        callback=lambda r: (200, {}, json.dumps(cut(r))),
        content_type="application/json",
    )


def serve(dataset_id: str, rows: list[dict[str, Any]]) -> None:
    """Register a dataset whose records are filtered as the portal filters them.

    The description, the records and the export answer any number of requests;
    ``where`` holds the conditions the client writes itself, and a ``group_by``
    is the count by month of ``update_csv``.
    """

    def kept(request: Any) -> tuple[list[dict[str, Any]], int]:
        sent = parse_qs(urlsplit(str(request.url)).query)
        found = [r for r in rows if all(_holds(r, w) for w in sent.get("where", []))]
        limit = int(sent["limit"][0]) if "limit" in sent else None
        if "group_by" in sent:
            count = re.fullmatch(
                r"year\(`(\w+)`\) as on_year, month\(`\1`\) as on_month",
                sent["group_by"][0],
            )
            assert count is not None
            assert sent["select"] == ["count(*) as records"]
            groups = _by_month(found, count[1])[:limit]
            return groups, len(groups)
        return found[:limit], len(found)

    add_meta(dataset_id)
    root = f"{BASE}/catalog/datasets/{dataset_id}"
    responses.add_callback(
        responses.GET,
        f"{root}/records",
        callback=lambda r: (200, {}, json.dumps(page(*kept(r)))),
        content_type="application/json",
    )
    responses.add_callback(
        responses.GET,
        f"{root}/exports/json",
        callback=lambda r: (200, {}, json.dumps(kept(r)[0])),
        content_type="application/json",
    )


@cache
def _instant(text: str) -> dt.datetime:
    """Read a date or time as the portal does: in UTC if it has no time zone."""
    return pd.to_datetime(text, utc=True).to_pydatetime()


def _by_month(rows: list[dict[str, Any]], name: str) -> list[dict[str, Any]]:
    """Count records by the month of their date, in UTC."""
    dates = [_instant(row[name]) for row in rows]
    counts = Counter((date.year, date.month) for date in dates)
    return [
        {"on_year": year, "on_month": month, "records": counts[year, month]}
        for year, month in sorted(counts)
    ]


def _holds(row: dict[str, Any], clause: str) -> bool:
    """Say whether a record meets a condition the client writes.

    That is a comparison, or some joined by AND or by OR in parentheses.
    """
    either = " OR `" in clause
    clause = clause[1:-1] if clause.startswith("(") else clause
    parts = re.split(r" (?:AND|OR) (?=`)", clause)
    return (any if either else all)(_compares(row, part) for part in parts)


def _compares(row: dict[str, Any], comparison: str) -> bool:
    """Say whether a record meets one comparison; one with a missing value is false."""
    match = re.fullmatch(r"`(\w+)` (>=|<|=|IN|is) (.*)", comparison, re.DOTALL)
    assert match is not None
    name, operator, value = match.groups()
    cell = row[name]
    if operator == "is":
        return cell is None
    if cell is None:
        return False
    if value.startswith("date'"):
        when, bound = _instant(cell), _instant(value[5:-1])
        return when >= bound if operator == ">=" else when < bound
    values = json.loads(f"[{value[1:-1] if operator == 'IN' else value}]")
    # A field with several values is found by each of them.
    return any(v in values for v in (cell if isinstance(cell, list) else [cell]))


def params(call_index: int) -> dict[str, list[str]]:
    """Return the query parameters of a recorded call."""
    return parse_qs(urlsplit(str(responses.calls[call_index].request.url)).query)


def path_of(call_index: int) -> str:
    """Return the path of a recorded call below the API root."""
    return urlsplit(str(responses.calls[call_index].request.url)).path.split(
        "/v2.1/", 1
    )[1]


@pytest.fixture
def client() -> Iterator[EREDESClient]:
    """Return a client without an on-disk cache."""
    with EREDESClient(cache_dir=None) as instance:
        yield instance


@pytest.fixture(autouse=True)
def _home(isolated_home: Path) -> None:
    """Point the home directory at a temporary folder.

    ``DEFAULT_CACHE_DIR`` means ``~/.cache/eredes``; a test that opts in to it
    must not touch the real home directory.
    """


# Undo any CLI logging setup a test made, so tests stay independent.
_reset_package_logger = cli_logger_fixture("eredes", _CLI_HANDLER_FLAG)


@pytest.fixture(autouse=True)
def sleeps(wrapkit_fresh_throttles: None, wrapkit_sleeps: list[float]) -> list[float]:
    """Record wrapkit's throttle and retry sleeps instead of sleeping.

    Returns:
        The seconds each sleep asked for, in order.
    """
    return wrapkit_sleeps
