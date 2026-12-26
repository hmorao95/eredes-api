"""Tests of ``update_csv`` on files that exist: what is fetched, kept and refused."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import numpy as np
import pandas as pd
import pytest
import responses

from eredes import EREDESError
from tests.conftest import (
    BASE,
    FORECAST,
    MUNICIPAL,
    NATIONAL,
    municipal_rows,
    national_rows,
    serve,
)

if TYPE_CHECKING:
    from pathlib import Path


def _months(place: str, first: str, last: str = "2026-09") -> list[dict[str, Any]]:
    """Return one made-up record a month for a municipality."""
    return [
        {
            "data": f"{month:%Y-%m}",
            "concelho": place,
            "coddistrito": f"{len(place):02d}",
            "energia_ativa_kwh": float(month.year + month.month),
            "mes_int": month.month,
        }
        for month in pd.date_range(first, last, freq="MS")
    ]


def _in_order(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return records in the order the portal sends them: by date."""
    return sorted(rows, key=lambda row: str(row["data"]))


def _spans(path: Path) -> dict[str, tuple[int, str, str]]:
    """Return the number of rows and the first and last date of each place of a CSV."""
    stored = pd.read_csv(path)
    dates = stored.groupby("concelho")["data"]
    return {str(k): (len(v), v.min(), v.max()) for k, v in dates}


@pytest.mark.parametrize("wrong", ["porto", ["PORTO", "Vila"], None])
@responses.activate
def test_nothing_matches(client, tmp_path, wrong):
    """A filter that matches nothing does not eat the last month of a file."""
    path = tmp_path / "porto.csv"
    serve(MUNICIPAL, _months("Porto", "2020-01"))
    client.update_csv(path, MUNICIPAL, {"concelho": "Porto"})
    good = path.read_bytes()
    for _ in range(3):
        with pytest.raises(ValueError, match=r"no record since 2026-08-01 .* holds 2"):
            client.update_csv(path, MUNICIPAL, {"concelho": wrong})
    assert path.read_bytes() == good


@responses.activate
def test_array_as_filter_keeps_the_file(client, tmp_path):
    """The codes a file was made with, given again as an array, change nothing."""
    path = tmp_path / "file.csv"
    serve(MUNICIPAL, _in_order(_months("Porto", "2020-01") + _months("Faro", "2020")))
    client.update_csv(path, MUNICIPAL, {"concelho": ["Porto", "Faro"]})
    good = path.read_bytes()
    chosen = np.array(["Porto", "Faro"])
    assert client.update_csv(path, MUNICIPAL, {"concelho": chosen}) == 4
    assert path.read_bytes() == good


@responses.activate
def test_forecasts_that_match_nothing(client, tmp_path, caplog):
    """An answer without forecasts leaves the file, and the log says so."""
    path = tmp_path / "forecast.csv"
    rows = [{"datahora": r["datahora"], "total": r["total"]} for r in national_rows(5)]
    serve(FORECAST, rows)
    client.update_csv(path, FORECAST)
    good = path.read_bytes()
    assert client.update_csv(path, FORECAST, {"total": -1}) == 0
    assert "has no record that matches" in caplog.text
    assert path.read_bytes() == good


@responses.activate
def test_late_dataset_is_no_error(client, tmp_path):
    """A dataset that has stood still for months is updated without an error."""
    path = tmp_path / "file.csv"
    serve(MUNICIPAL, _months("Porto", "2020-01", "2025-03"))
    client.update_csv(path, MUNICIPAL)
    good = path.read_bytes()
    assert client.update_csv(path, MUNICIPAL) == 2
    assert path.read_bytes() == good


@responses.activate
def test_outage_keeps_the_file(client, tmp_path):
    """A portal in trouble raises its own error and leaves the file alone."""
    path = tmp_path / "file.csv"
    serve(MUNICIPAL, municipal_rows())
    client.update_csv(path, MUNICIPAL)
    good = path.read_bytes()
    responses.reset()
    responses.get(f"{BASE}/catalog/datasets/{MUNICIPAL}/records", status=503)
    with pytest.raises(EREDESError):
        client.update_csv(path, MUNICIPAL)
    assert path.read_bytes() == good


@responses.activate
def test_before_the_portal_has_records(client, tmp_path):
    """A right query without records yet is no error, and is filled when they come."""
    path = tmp_path / "file.csv"
    rows = _months("Porto", "2020-01")
    serve(MUNICIPAL, rows)
    for _ in range(2):
        assert client.update_csv(path, MUNICIPAL, {"concelho": "Faro"}) == 0
        assert len(pd.read_csv(path)) == 0
    rows.extend(_months("Faro", "2026-08"))
    assert client.update_csv(path, MUNICIPAL, {"concelho": "Faro"}) == 2
    assert client.update_csv(path, MUNICIPAL, {"concelho": "Faro"}) == 2
    assert _spans(path) == {"Faro": (2, "2026-08-01", "2026-09-01")}


@responses.activate
def test_date_in_the_future(client, tmp_path):
    """One record dated 2062 by mistake does not stop revisions from being read."""
    path = tmp_path / "file.csv"
    rows = _months("Porto", "2020-01", "2026-08")
    rows += _months("Porto", "2062-06", "2062-06")
    serve(MUNICIPAL, rows)
    client.update_csv(path, MUNICIPAL)
    rows[-2]["energia_ativa_kwh"] = -1.0
    rows[-1:-1] = _months("Porto", "2026-09")
    assert client.update_csv(path, MUNICIPAL) == 4
    stored = pd.read_csv(path)
    assert stored["data"].tolist()[-3:] == ["2026-08-01", "2026-09-01", "2062-06-01"]
    assert stored["energia_ativa_kwh"].iloc[-3] < 0


# --------------------------------------------------------------------------- #
# Files of another dataset, or of another format
# --------------------------------------------------------------------------- #
@responses.activate
def test_two_datasets_do_not_mix(client, tmp_path):
    """A file of one dataset is refused for another with the same date field."""
    path = tmp_path / "national.csv"
    serve(NATIONAL, national_rows(96 * 60)[::24])
    serve(FORECAST, [{"datahora": "2026-02-28T00:00:00+00:00", "total": 1.0}])
    client.update_csv(path, NATIONAL)
    good = path.read_bytes()
    with pytest.raises(ValueError, match=r"has the columns \['dia', 'date', 'bt'\]"):
        client.update_csv(path, FORECAST)
    assert path.read_bytes() == good


@responses.activate
def test_undeclared_column_of_the_portal(client, tmp_path):
    """A column the portal sends without describing it does not stop an update."""
    path = tmp_path / "file.csv"
    serve(MUNICIPAL, [{**row, "nota": "x"} for row in municipal_rows()])
    client.update_csv(path, MUNICIPAL)
    good = path.read_bytes()
    assert client.update_csv(path, MUNICIPAL, lookback_days=0) == 2
    assert path.read_bytes() == good


@pytest.mark.parametrize("name", ["out.xlsx", "out.parquet", "out.json", "OUT.XLSX"])
@responses.activate
def test_other_formats_are_refused_at_once(client, tmp_path, name):
    """A name of another format is refused at the first run, before any request."""
    with pytest.raises(ValueError, match="keeps CSV files only"):
        client.update_csv(tmp_path / name, NATIONAL)
    assert not (tmp_path / name).exists()
    assert len(responses.calls) == 0


@responses.activate
def test_other_names_are_csv(client, tmp_path):
    """Any other name holds a CSV, at the first run and at the next."""
    path = tmp_path / "national.txt"
    serve(NATIONAL, national_rows(8))
    for _ in range(2):
        assert client.update_csv(path, NATIONAL) == 8
