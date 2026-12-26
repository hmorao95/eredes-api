"""Tests of ``update_csv`` on files that exist: what is fetched, kept and refused."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast

import numpy as np
import pandas as pd
import pytest
import requests
import responses

from eredes import EREDESError
from tests.conftest import (
    BASE,
    FORECAST,
    MUNICIPAL,
    NATIONAL,
    add_meta,
    add_records,
    municipal_rows,
    national_rows,
    params,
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


def _sent(first: int) -> list[int]:
    """Return how many records or months each answer from call ``first`` on held."""
    calls = list(responses.calls)[first:]
    answers = [cast("Any", call.response).json() for call in calls]
    return [len(a if isinstance(a, list) else a["results"]) for a in answers]


# --------------------------------------------------------------------------- #
# A series that is new to a file
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("wider", [{"concelho": ["Porto", "Faro"]}, None])
@responses.activate
def test_added_series_gets_its_history(client, tmp_path, wider):
    """A place added to the filters begins with the file, not with the look-back."""
    serve(MUNICIPAL, _in_order(_months("Porto", "2020-01") + _months("Faro", "2020")))
    path, new = tmp_path / "porto.csv", tmp_path / "new.csv"
    client.update_csv(path, MUNICIPAL, {"concelho": "Porto"})
    assert client.update_csv(path, MUNICIPAL, wider) == 162
    client.update_csv(new, MUNICIPAL, wider)
    assert path.read_bytes() == new.read_bytes()


@responses.activate
def test_series_added_by_the_portal(client, tmp_path):
    """A place the portal adds with past months is stored whole, once."""
    path = tmp_path / "all.csv"
    rows = _months("Porto", "2020-01")
    serve(MUNICIPAL, rows)
    client.update_csv(path, MUNICIPAL)
    rows += _months("Faro", "2019-01")
    client.update_csv(path, MUNICIPAL)
    assert _spans(path) == {
        "Faro": (81, "2020-01-01", "2026-09-01"),
        "Porto": (81, "2020-01-01", "2026-09-01"),
    }
    # The file is complete: the next run asks for the look-back and the counts.
    before = len(responses.calls)
    assert client.update_csv(path, MUNICIPAL) == 4
    assert _sent(before) == [4, 79]


@responses.activate
def test_file_with_a_short_series_is_completed(client, tmp_path):
    """A series that an earlier version began at the look-back is completed."""
    path = tmp_path / "all.csv"
    serve(MUNICIPAL, _months("Porto", "2020-01") + _months("Faro", "2020-01"))
    client.update_csv(path, MUNICIPAL)
    stored = pd.read_csv(path, dtype=str)
    short = (stored["concelho"] == "Faro") & (stored["data"] < "2026-08")
    stored[~short].to_csv(path, index=False)
    assert _spans(path)["Faro"][0] == 2
    client.update_csv(path, MUNICIPAL)
    assert _spans(path)["Faro"] == (81, "2020-01-01", "2026-09-01")


@responses.activate
def test_series_that_has_ended_is_added(client, tmp_path):
    """A series without records in the look-back is added too."""
    path = tmp_path / "two.csv"
    serve(MUNICIPAL, _months("Porto", "2020-01") + _months("Old", "2020", "2023-12"))
    client.update_csv(path, MUNICIPAL, {"concelho": "Porto"})
    client.update_csv(path, MUNICIPAL, {"concelho": ["Porto", "Old"]})
    assert _spans(path)["Old"] == (48, "2020-01-01", "2023-12-01")


@pytest.mark.parametrize(
    ("before", "after", "cutoff"),
    [
        ({"concelho": ["Porto", "Beja"]}, {"concelho": ["Porto", "Faro"]}, "2026-08"),
        (
            {"coddistrito": ["05", "06"]},
            {"coddistrito": [None, "05", "07"]},
            "2026-08",
        ),
        ({"mes_int": [1, 2]}, {"mes_int": [2, 3]}, "2026-01-01"),
    ],
)
@responses.activate
def test_replaced_series(client, tmp_path, before, after, cutoff):
    """A series swapped for another of the same length gets its history too.

    The history of the one no longer asked for stays.
    """
    path, new = tmp_path / "file.csv", tmp_path / "new.csv"
    places = ("Porto", "Beja", "Faro", "Coimbra", "Setubal")
    serve(MUNICIPAL, _in_order([r for p in places for r in _months(p, "2020-01")]))
    client.update_csv(path, MUNICIPAL, before)
    old = pd.read_csv(path)
    client.update_csv(path, MUNICIPAL, after)
    client.update_csv(new, MUNICIPAL, after)
    stored, wanted = pd.read_csv(path), pd.read_csv(new)
    assert stored["data"].is_monotonic_increasing
    assert not stored.duplicated().any()
    everything = pd.concat([old[old["data"] < cutoff], wanted]).drop_duplicates()
    keys = ["data", "concelho"]
    pd.testing.assert_frame_equal(
        stored.sort_values(keys, ignore_index=True),
        everything.sort_values(keys, ignore_index=True),
    )


@pytest.mark.parametrize("value", ["", "NA", "001", 'A "B", C', " Porto", None])
@responses.activate
def test_second_update_keeps_the_rows_and_their_order(client, tmp_path, value):
    """A second update adds nothing, whatever a CSV makes of the filter's value."""
    path = tmp_path / "file.csv"
    rows = [{**row, "concelho": value} for row in _months("Porto", "2025-01")]
    serve(MUNICIPAL, rows + _months("Faro", "2025-01"))
    client.update_csv(path, MUNICIPAL, {"concelho": [value, "Faro"]})
    before = pd.read_csv(path, dtype=str)
    assert client.update_csv(path, MUNICIPAL, {"concelho": [value, "Faro"]}) == 4
    recent = before["data"] >= "2026-08"
    after = pd.concat([before[~recent], before[recent]], ignore_index=True)
    pd.testing.assert_frame_equal(pd.read_csv(path, dtype=str), after)


@responses.activate
def test_late_records_do_not_fetch_everything(client, tmp_path):
    """A record that arrives late at each run costs its own month, not the history."""
    path, new = tmp_path / "file.csv", tmp_path / "new.csv"
    rows = _in_order(_months("Porto", "2020-01") + _months("Faro", "2020-01"))
    serve(MUNICIPAL, rows)
    client.update_csv(path, MUNICIPAL)
    for run, month in enumerate(("2021-03", "2021-04", "2024-07")):
        rows[:] = _in_order(rows + _months(f"Late {run}", month, month))
        before = len(responses.calls)
        assert client.update_csv(path, MUNICIPAL) == 4 + 3
        assert _sent(before) == [4, 79, 3]
    client.update_csv(new, MUNICIPAL)
    assert path.read_bytes() == new.read_bytes()


@responses.activate
def test_months_that_lie_apart_are_fetched_apart(client, tmp_path):
    """Months that follow each other are one request, others one each."""
    path, new = tmp_path / "file.csv", tmp_path / "new.csv"
    rows = _months("Porto", "2020-01")
    serve(MUNICIPAL, rows)
    client.update_csv(path, MUNICIPAL)
    late = _months("Faro", "2020-01", "2020-03") + _months("Faro", "2022-12", "2023-01")
    rows[:] = _in_order(rows + late)
    before = len(responses.calls)
    assert client.update_csv(path, MUNICIPAL) == 2 + 2 * 5
    assert _sent(before) == [2, 79, 6, 4]
    assert [params(i)["where"] for i in (-2, -1)] == [
        ["(`data` >= date'2020-01-01' AND `data` < date'2020-04-01')"],
        ["(`data` >= date'2022-12-01' AND `data` < date'2023-02-01')"],
    ]
    client.update_csv(new, MUNICIPAL)
    assert path.read_bytes() == new.read_bytes()


@responses.activate
def test_record_counted_but_not_sent(client, tmp_path, caplog, monkeypatch):
    """A record the portal counts and never sends costs one month at each run."""
    path = tmp_path / "file.csv"
    serve(MUNICIPAL, _months("Porto", "2020-01"))
    client.update_csv(path, MUNICIPAL)
    good = path.read_bytes()

    def one_more(*args):
        counts = count(*args)
        counts.iloc[0] += 1
        return counts

    count = client._count_by_month
    monkeypatch.setattr(client, "_count_by_month", one_more)
    for _ in range(2):
        before = len(responses.calls)
        assert client.update_csv(path, MUNICIPAL) == 2 + 1
        assert _sent(before) == [2, 79, 1]
        assert "counts 2 records" in caplog.records[-1].getMessage()
        assert "sent 1" in caplog.records[-1].getMessage()
    assert path.read_bytes() == good


@responses.activate
def test_large_download_is_announced(client, tmp_path, caplog, monkeypatch):
    """The number of records is in the log before a large download starts."""
    path = tmp_path / "file.csv"
    serve(MUNICIPAL, _months("Porto", "2020-01") + _months("Faro", "2020-01"))
    client.update_csv(path, MUNICIPAL, {"concelho": "Porto"})
    good = path.read_bytes()
    monkeypatch.setattr("eredes.client._LARGE_FILL", 157)

    def stopped(*args):
        msg = "stopped"
        raise EREDESError(msg)

    monkeypatch.setattr(client, "_fetch_months", stopped)
    with pytest.raises(EREDESError, match="stopped"):
        client.update_csv(path, MUNICIPAL)
    assert [r.levelname for r in caplog.records] == ["WARNING"]
    assert "lacks records before 2026-08-01" in caplog.text
    assert "fetching the 158 records of 79 months" in caplog.text
    assert path.read_bytes() == good


@pytest.mark.parametrize("day", ["2026-03-28T18:00:00", "2026-10-24T18:00:00"])
@responses.activate
def test_quarter_hours_over_a_clock_change(client, tmp_path, day):
    """Quarter-hours are completed across both clock changes, and month ends."""
    path, new = tmp_path / "file.csv", tmp_path / "new.csv"
    rows = national_rows(96 * 9, start=day)
    held = [r for i, r in enumerate(rows) if not 20 <= i < 40 and i != 60]
    serve(NATIONAL, sent := list(held))
    client.update_csv(path, NATIONAL)
    sent[:] = rows
    client.update_csv(path, NATIONAL, lookback_days=1)
    client.update_csv(new, NATIONAL)
    assert path.read_bytes() == new.read_bytes()
    before = len(responses.calls)
    assert client.update_csv(path, NATIONAL, lookback_days=1) == 97
    # The look-back and the counts of two months; nothing is missing.
    assert _sent(before) == [97, 2]
    assert path.read_bytes() == new.read_bytes()


@responses.activate
def test_records_the_portal_dropped_stay(client, tmp_path):
    """Filling in a series keeps stored days older than the portal's first one."""
    path = tmp_path / "file.csv"
    rows = [{**r, "dia": "A"} for r in national_rows(96 * 90)[::24]]
    serve(NATIONAL, rows)
    client.update_csv(path, NATIONAL)
    # The portal now begins in the middle of February, with another series.
    recent = rows[4 * 45 :]
    rows[:] = [{**r, "dia": name} for r in recent for name in ("A", "B", "C")]
    client.update_csv(path, NATIONAL)
    stored = pd.read_csv(path)
    counts = stored["dia"].value_counts().to_dict()
    assert counts == {"A": 4 * 90, "B": 4 * 45, "C": 4 * 45}
    assert not stored.duplicated(["datahora", "dia"]).any()
    assert stored["datahora"].is_monotonic_increasing


@responses.activate
def test_portal_that_keeps_only_recent_records(client, tmp_path):
    """Where the portal has dropped every earlier record, the file keeps them."""
    path = tmp_path / "file.csv"
    rows = _months("Porto", "2020-01")
    serve(MUNICIPAL, rows)
    client.update_csv(path, MUNICIPAL)
    good = path.read_bytes()
    del rows[:-2]
    assert client.update_csv(path, MUNICIPAL) == 2
    assert path.read_bytes() == good


@responses.activate
def test_field_with_several_values(client, tmp_path):
    """A record found by one of its values is not fetched again at every run."""
    path = tmp_path / "file.csv"
    rows = [{**r, "concelho": ["Porto", "Faro"]} for r in _months("Porto", "2020-01")]
    serve(MUNICIPAL, rows)
    client.update_csv(path, MUNICIPAL, {"concelho": "Porto"})
    good = path.read_bytes()
    before = len(responses.calls)
    assert client.update_csv(path, MUNICIPAL, {"concelho": "Porto"}) == 2
    assert _sent(before) == [2, 79]
    assert path.read_bytes() == good


@responses.activate
def test_renamed_place_is_reported(client, tmp_path, caplog):
    """A name the portal replaced by another in all its records is reported."""
    path = tmp_path / "file.csv"
    rows = _months("Porto", "2020-01") + _months("Vila Velha", "2020-01")
    serve(MUNICIPAL, rows)
    client.update_csv(path, MUNICIPAL)
    client.update_csv(path, MUNICIPAL)
    assert not caplog.records
    rows[81:] = [{**r, "concelho": "Vila Nova"} for r in rows[81:]]
    client.update_csv(path, MUNICIPAL)
    assert "concelho: Vila Velha / Vila Nova" in caplog.text
    assert _spans(path)["Vila Nova"] == (2, "2026-08-01", "2026-09-01")


@responses.activate
def test_names_that_come_and_go_are_not_reported(client, tmp_path, caplog):
    """In a dataset that drops old records, new names replace others every day."""
    path = tmp_path / "file.csv"
    rows = _months("Porto", "2020-01") + _months("Street A", "2026-06")
    serve(MUNICIPAL, rows)
    client.update_csv(path, MUNICIPAL)
    rows[81:] = _months("Street B", "2026-09")
    client.update_csv(path, MUNICIPAL)
    assert not caplog.records


# --------------------------------------------------------------------------- #
# The count of the earlier records
# --------------------------------------------------------------------------- #
_MONTH = {"on_year": 2020, "on_month": 1, "records": 2}


@pytest.mark.parametrize(
    "answer",
    [
        {"status": 400, "json": {"error_code": "ODSQLSyntaxError", "message": "x"}},
        {"body": requests.ReadTimeout("no answer in time")},
        {"json": {"total_count": 1, "results": [{"n": 1}]}},
        {"json": {"total_count": 1, "results": [_MONTH | {"on_month": "January"}]}},
        {"json": {"total_count": 1, "results": [_MONTH | {"on_year": None}]}},
        {"json": {"total_count": 1, "results": [_MONTH | {"records": None}]}},
    ],
)
@responses.activate
def test_update_without_a_count(client, tmp_path, caplog, answer):
    """Without a count the update is stored, and the log says what may be missing."""
    path = tmp_path / "file.csv"
    rows = _months("Porto", "2020-01")
    add_meta(MUNICIPAL)
    add_records(MUNICIPAL, rows)
    client.update_csv(path, MUNICIPAL)
    responses.reset()
    add_records(MUNICIPAL, [*rows[-2:], *_months("Faro", "2026-08")])
    url = f"{BASE}/catalog/datasets/{MUNICIPAL}/records"
    responses.get(url, **answer)
    assert client.update_csv(path, MUNICIPAL) == 4
    assert _spans(path) == {
        "Faro": (2, "2026-08-01", "2026-09-01"),
        "Porto": (81, "2020-01-01", "2026-09-01"),
    }
    assert "before 2026-08-01 were not counted" in caplog.text
    assert "the next update counts again" in caplog.text


@responses.activate
def test_file_within_the_look_back_needs_no_count(client, tmp_path):
    """A file that the look-back covers whole is replaced without a count."""
    path = tmp_path / "file.csv"
    serve(NATIONAL, national_rows(90))
    client.update_csv(path, NATIONAL)
    before = len(responses.calls)
    assert client.update_csv(path, NATIONAL) == 90
    assert len(responses.calls) == before + 1


# --------------------------------------------------------------------------- #
# Answers without records
# --------------------------------------------------------------------------- #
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
def test_withdrawn_last_record_is_no_error(client, tmp_path, caplog):
    """A place whose last record is withdrawn leaves the file, and later updates it."""
    path, new = tmp_path / "porto.csv", tmp_path / "new.csv"
    rows = _months("Porto", "2020-01", "2026-05") + _months("Porto", "2026-09")
    serve(MUNICIPAL, rows)
    client.update_csv(path, MUNICIPAL, {"concelho": "Porto"})
    good = path.read_bytes()
    late = rows.pop()
    assert client.update_csv(path, MUNICIPAL, {"concelho": "Porto"}) == 0
    assert "has no record since 2026-08-01 that matches" in caplog.text
    assert "it has withdrawn these" in caplog.text
    assert path.read_bytes() == good
    rows.append({**late, "data": "2026-10"})
    assert client.update_csv(path, MUNICIPAL, {"concelho": "Porto"}) == 1
    client.update_csv(new, MUNICIPAL, {"concelho": "Porto"})
    assert path.read_bytes() == new.read_bytes()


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


@pytest.mark.parametrize(
    ("name", "filters"),
    [
        ("mes_int", None),
        ("mes_int", {"mes_int": list(range(1, 13))}),
        ("coddistrito", None),
    ],
)
@responses.activate
def test_added_field_is_filled_in(client, tmp_path, caplog, name, filters):
    """A field the portal has added is filled in for all months, once."""
    path, new = tmp_path / "file.csv", tmp_path / "new.csv"
    rows = _in_order(_months("Porto", "2020-01") + _months("Faro", "2020-01"))
    serve(MUNICIPAL, rows)
    client.update_csv(new, MUNICIPAL)
    before = pd.read_csv(new, dtype=str)
    before.drop(columns=name).to_csv(path, index=False)
    assert client.update_csv(path, MUNICIPAL, filters) == 162
    assert f"lacks the fields ['{name}'] before 2026-08-01" in caplog.text
    pd.testing.assert_frame_equal(pd.read_csv(path, dtype=str), before)
    caplog.clear()
    assert client.update_csv(path, MUNICIPAL, filters) == 4
    assert not caplog.records


@responses.activate
def test_added_field_without_a_count(client, tmp_path):
    """A blank column is not stored: the next update could not tell it from a full one."""
    path = tmp_path / "file.csv"
    rows = _months("Porto", "2020-01")
    add_meta(MUNICIPAL)
    add_records(MUNICIPAL, rows)
    client.update_csv(path, MUNICIPAL)
    pd.read_csv(path, dtype=str).drop(columns="mes_int").to_csv(path, index=False)
    good = path.read_bytes()
    with pytest.raises(EREDESError, match="sent no counts"):
        client.update_csv(path, MUNICIPAL)
    assert path.read_bytes() == good


@responses.activate
def test_renamed_field_has_a_way_out(client, tmp_path):
    """Taking the old column out of the file, as the error says, lets it go on."""
    path, new = tmp_path / "file.csv", tmp_path / "new.csv"
    serve(MUNICIPAL, _months("Porto", "2020-01"))
    client.update_csv(new, MUNICIPAL)
    before = pd.read_csv(new, dtype=str)
    before.rename(columns={"mes_int": "mes"}).to_csv(path, index=False)
    with pytest.raises(ValueError, match=r"\['mes'\].*take them out of the file"):
        client.update_csv(path, MUNICIPAL)
    before.drop(columns="mes_int").to_csv(path, index=False)
    client.update_csv(path, MUNICIPAL)
    pd.testing.assert_frame_equal(pd.read_csv(path, dtype=str), before)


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
