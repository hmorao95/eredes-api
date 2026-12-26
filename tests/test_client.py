"""Tests of :class:`eredes.EREDESClient` against made-up portal answers."""

from __future__ import annotations

import datetime as dt

import numpy as np
import pandas as pd
import pytest
import responses

from eredes import (
    BlockedError,
    DatasetNotFoundError,
    EREDESClient,
    EREDESError,
    EREDESHTTPError,
    QuotaExceededError,
)
from tests.conftest import (
    FORECAST,
    MUNICIPAL,
    NATIONAL,
    PLACES,
    add,
    add_counts,
    add_export,
    add_groups,
    add_meta,
    add_records,
    meta,
    municipal_rows,
    national_rows,
    params,
    path_of,
    serve,
)


# --------------------------------------------------------------------------- #
# Catalog and descriptions
# --------------------------------------------------------------------------- #
@responses.activate
def test_datasets_lists_the_catalog(client):
    """The catalog comes back as one row per dataset, text cleaned up."""
    add(
        "catalog/datasets",
        {"total_count": 2, "results": [meta(NATIONAL), meta(PLACES)]},
    )
    frame = client.datasets()
    assert list(frame.columns) == [
        "dataset_id",
        "title",
        "records_count",
        "modified",
        "license",
        "publisher",
        "theme",
        "keyword",
        "description",
    ]
    assert frame["dataset_id"].tolist() == [NATIONAL, PLACES]
    assert frame.loc[0, "theme"] == "Consumption and Energy; Tests"
    assert frame.loc[0, "description"] == "Made-up data for the tests.\nOne & two"
    assert frame.loc[0, "modified"] == pd.Timestamp("2026-12-01T10:00:00Z")
    sent = params(0)
    assert sent["limit"] == ["100"]
    assert sent["order_by"] == ["dataset_id"]
    assert "where" not in sent


@responses.activate
def test_datasets_search_and_pages(client):
    """Search words go in a quoted ``where``; a long catalog is paged."""
    first = [meta(NATIONAL)] * 100
    add("catalog/datasets", {"total_count": 101, "results": first})
    add("catalog/datasets", {"total_count": 101, "results": [meta(PLACES)]})
    frame = client.datasets('solar "PV"')
    assert len(frame) == 101
    assert params(0)["where"] == ['"solar \\"PV\\""']
    assert params(1)["offset"] == ["100"]
    assert params(1)["limit"] == ["1"]


@responses.activate
def test_datasets_fills_missing_metadata(client):
    """A dataset without some metadata still gets every column."""
    bare = {"dataset_id": "bare", "has_records": False, "metas": {"default": {}}}
    add("catalog/datasets", {"total_count": 1, "results": [bare]})
    frame = client.datasets()
    assert frame.loc[0, "dataset_id"] == "bare"
    assert frame.loc[0, "theme"] is None
    assert not frame.loc[0, "description"]


@responses.activate
def test_datasets_with_and_without_description(client):
    """One dataset without a description does not stop the listing."""
    bare = meta(PLACES)
    bare["metas"]["default"]["description"] = None
    add("catalog/datasets", {"total_count": 2, "results": [meta(NATIONAL), bare]})
    frame = client.datasets()
    assert frame["dataset_id"].tolist() == [NATIONAL, PLACES]
    assert frame["description"].tolist() == [
        "Made-up data for the tests.\nOne & two",
        "",
    ]


@responses.activate
def test_dataset_is_read_once(client):
    """A description is fetched once per client, by id or short name."""
    add_meta(NATIONAL)
    info = client.dataset("national-consumption")
    again = client.dataset(NATIONAL)
    assert info is again
    assert len(responses.calls) == 1
    assert info.time_field.name == "datahora"
    assert info.license == "CC BY 4.0"


@responses.activate
def test_fields_lists_the_fields(client):
    """``fields`` gives name, label, type, precision and description."""
    add_meta(MUNICIPAL)
    frame = client.fields("municipal-consumption")
    assert frame["name"].tolist() == [
        "data",
        "concelho",
        "coddistrito",
        "energia_ativa_kwh",
        "mes_int",
    ]
    assert frame.loc[0, "precision"] == "month"


@responses.activate
def test_unknown_dataset(client):
    """The portal's 404 becomes DatasetNotFoundError."""
    add(
        "catalog/datasets/nope",
        {
            "error_code": "NotFoundResource",
            "message": "The requested dataset nope does not exist.",
        },
        status=404,
    )
    with pytest.raises(DatasetNotFoundError, match="nope"):
        client.dataset("nope")


@responses.activate
def test_bad_request_keeps_the_portal_message(client):
    """A 400 keeps the portal's explanation and is not retried."""
    add_meta(NATIONAL)
    add(
        f"catalog/datasets/{NATIONAL}/records",
        {"error_code": "ODSQLSyntaxError", "message": "unexpected end of line"},
        status=400,
    )
    with pytest.raises(EREDESHTTPError, match="unexpected end of line") as info:
        client.records(NATIONAL, where="total >")
    assert info.value.status_code == 400
    assert "?" not in info.value.url
    assert len(responses.calls) == 2


@responses.activate
def test_error_without_json(client):
    """A failure with a text body still raises the package's error."""
    add(
        f"catalog/datasets/{NATIONAL}",
        "upstream failed",
        status=502,
        content_type="text/plain",
    )
    with pytest.raises(EREDESHTTPError, match="upstream failed"):
        EREDESClient(max_retries=0).dataset(NATIONAL)


@responses.activate
def test_error_with_unexpected_json(client):
    """An error status whose JSON is not a portal error is still reported."""
    add(f"catalog/datasets/{NATIONAL}", {"oops": True}, status=500)
    with pytest.raises(EREDESHTTPError, match="oops"):
        EREDESClient(max_retries=0).dataset(NATIONAL)


@responses.activate
def test_quota_is_not_retried(client):
    """A 429 (the daily quota) raises at once."""
    add(
        f"catalog/datasets/{NATIONAL}",
        {
            "errorcode": 10002,
            "error": "Too many requests",
            "call_limit": 5000,
            "limit_time_unit": "day",
        },
        status=429,
    )
    with pytest.raises(QuotaExceededError, match="call limit 5000 per day"):
        client.dataset(NATIONAL)
    assert len(responses.calls) == 1


@responses.activate
def test_web_page_is_blocked(client):
    """An HTML answer is a block, not data."""
    add(
        f"catalog/datasets/{NATIONAL}",
        "<html>Just a moment</html>",
        content_type="text/html",
    )
    with pytest.raises(BlockedError, match="web page"):
        client.dataset(NATIONAL)


@responses.activate
def test_server_errors_are_retried(client, sleeps):
    """A 503 is retried, then the answer is used."""
    add(
        f"catalog/datasets/{NATIONAL}",
        {"error_code": "x", "message": "busy"},
        status=503,
    )
    add_meta(NATIONAL)
    assert client.dataset(NATIONAL).dataset_id == NATIONAL
    assert len(responses.calls) == 2
    assert sleeps


@responses.activate
def test_malformed_description(client):
    """A description without fields is an error."""
    add(f"catalog/datasets/{NATIONAL}", {"dataset_id": NATIONAL})
    with pytest.raises(EREDESError, match="not a dataset with fields"):
        client.dataset(NATIONAL)


# --------------------------------------------------------------------------- #
# Queries
# --------------------------------------------------------------------------- #
@responses.activate
def test_query_filters(client):
    """Filters become quoted conditions; text fields get text values."""
    add_meta(MUNICIPAL)
    query = client.query(
        MUNICIPAL,
        {"concelho": ["Lisboa", 'Vila "Real"'], "coddistrito": 11, "mes_int": 2},
    )
    assert query.where == [
        '`concelho` IN ("Lisboa", "Vila \\"Real\\"")',
        '`coddistrito` = "11"',
        "`mes_int` = 2",
    ]
    assert query.order_by == "`data`"


@pytest.mark.parametrize(
    "collect",
    [
        list,
        tuple,
        frozenset,
        dict.fromkeys,
        np.array,
        pd.Series,
        pd.Index,
        pd.Categorical,
        iter,
        lambda values: pd.Series(values * 3).unique(),
        lambda values: pd.Series(values * 3),
    ],
)
@responses.activate
def test_query_takes_any_collection_of_values(client, collect):
    """Arrays, columns, indexes and iterators count as a list of values."""
    serve(MUNICIPAL, municipal_rows())
    frame = client.records(
        MUNICIPAL, {"concelho": collect(["Lisboa", "Porto"]), "mes_int": collect([2])}
    )
    assert frame["concelho"].tolist() == ["Lisboa", "Porto"]
    for condition in ('"Lisboa"', '"Porto"', "`concelho` IN ("):
        assert condition in params(1)["where"][0]


@responses.activate
def test_query_takes_one_value_from_numpy(client):
    """An array of one value, or without dimensions, is that value."""
    add_meta(MUNICIPAL)
    for value in (np.array(["Porto"]), np.array("Porto"), np.str_("Porto")):
        query = client.query(MUNICIPAL, {"concelho": value})
        assert query.where == ['`concelho` = "Porto"']


@pytest.mark.parametrize("missing", [None, float("nan"), pd.NA, pd.NaT])
@responses.activate
def test_missing_filter_value(client, missing):
    """A missing value keeps the records without a value in the field."""
    bare = {**municipal_rows()[0], "concelho": None, "mes_int": None}
    serve(MUNICIPAL, [*municipal_rows(), bare])
    query = client.query(MUNICIPAL, {"concelho": missing})
    assert query.where == ["`concelho` is null"]
    query = client.query(MUNICIPAL, {"concelho": [missing, "Porto"]})
    assert query.where == ['(`concelho` = "Porto" OR `concelho` is null)']
    alone = client.records(MUNICIPAL, {"concelho": missing})
    assert alone["concelho"].isna().tolist() == [True]
    assert len(client.records(MUNICIPAL, {"mes_int": missing})) == 1
    assert len(client.records(MUNICIPAL, {"concelho": ["Porto", missing]})) == 3


@responses.activate
def test_query_rejects_bad_filters(client):
    """Unknown fields and empty selections are refused with a clear message."""
    add_meta(MUNICIPAL)
    with pytest.raises(ValueError, match="has no field 'nope'; its fields are data"):
        client.query(MUNICIPAL, {"nope": 1})
    for empty in ([], set(), np.array([]), pd.Series(dtype=object), iter([])):
        with pytest.raises(ValueError, match="has no values"):
            client.query(MUNICIPAL, {"concelho": empty})


@pytest.mark.parametrize(
    ("start", "end", "expected"),
    [
        (
            "2024",
            "2024",
            "(`datahora` >= date'2024-01-01' AND `datahora` < date'2025-01-01')",
        ),
        (
            "2024-Q2",
            "2024-06",
            "(`datahora` >= date'2024-04-01' AND `datahora` < date'2024-07-01')",
        ),
        (
            "2024-06-15",
            "2024-06-15",
            "(`datahora` >= date'2024-06-15' AND `datahora` < date'2024-06-16')",
        ),
        (
            "2024-06-15T06:00",
            "2024-06-15T12:00",
            "(`datahora` >= date'2024-06-15T06:00:00' AND `datahora` < date'2024-06-15T12:00:00')",
        ),
        (
            dt.date(2024, 6, 1),
            dt.date(2024, 6, 2),
            "(`datahora` >= date'2024-06-01' AND `datahora` < date'2024-06-03')",
        ),
        (
            None,
            dt.datetime(2024, 6, 2, 3, tzinfo=dt.UTC),
            "`datahora` < date'2024-06-02T03:00:00+00:00'",
        ),
        ("2024-06", None, "`datahora` >= date'2024-06-01'"),
    ],
)
@responses.activate
def test_query_bounds(client, start, end, expected):
    """Bounds cover whole days and periods; a date and time is exact."""
    add_meta(NATIONAL)
    query = client.query(NATIONAL, start=start, end=end)
    assert query.where == [expected]


@responses.activate
def test_query_bad_bound(client):
    """A bound that is not a date or period is refused."""
    add_meta(NATIONAL)
    with pytest.raises(ValueError, match="Cannot parse period"):
        client.query(NATIONAL, start="soon")


_DAYS = [
    "2026-02-01",
    "20260201",
    "2026/02/01",
    "2026.02.01",
    "2026-2-1",
    "1 February 2026",
    "Feb 1, 2026",
    dt.date(2026, 2, 1),
]


@pytest.mark.parametrize("day", _DAYS)
@responses.activate
def test_end_day_is_kept_in_any_spelling(client, day):
    """The day an end names is kept however it is written, so its month is too."""
    serve(MUNICIPAL, municipal_rows())
    assert len(client.records(MUNICIPAL, end=day)) == 4
    same = client.records(MUNICIPAL, start=day, end=day)
    assert same["mes_int"].tolist() == [2, 2]


@pytest.mark.parametrize("day", _DAYS)
@responses.activate
def test_end_day_keeps_its_quarter_hours(client, day):
    """All 96 quarter-hours of the last day are kept however it is written."""
    serve(NATIONAL, national_rows(3 * 96, start="2026-01-31T00:00:00"))
    assert len(client.records(NATIONAL, end=day)) == 2 * 96
    assert len(client.records(NATIONAL, start=day, end=day)) == 96


@responses.activate
def test_end_at_midnight_leaves_the_day_out(client):
    """A datetime at midnight is the first instant left out, as the docs say."""
    serve(MUNICIPAL, municipal_rows())
    for end in (pd.Timestamp("2026-02-01"), "2026-02-01T00:00", "2026-02-01T00:00Z"):
        assert client.records(MUNICIPAL, end=end)["mes_int"].tolist() == [1, 1]


@responses.activate
def test_day_first_date_that_is_clear(client):
    """31/01/2026 has one reading: it is read, and the whole day is kept."""
    serve(MUNICIPAL, municipal_rows())
    assert client.records(MUNICIPAL, end="31/01/2026")["mes_int"].tolist() == [1, 1]
    assert client.records(MUNICIPAL, start="31/01/2026")["mes_int"].tolist() == [2, 2]
    assert client.records(MUNICIPAL, start="02/2026")["mes_int"].tolist() == [2, 2]


@pytest.mark.parametrize("day", ["01/12/2026", "1-12-2026", "01.12.2026", "1/12/26"])
@pytest.mark.parametrize("bound", ["start", "end"])
@responses.activate
def test_day_first_date_is_refused(client, bound, day):
    """01/12/2026 has two readings: it is refused; nothing is asked of the portal."""
    with pytest.raises(ValueError, match=f"Cannot parse period '{day}'"):
        client.records(MUNICIPAL, **{bound: day})
    assert len(responses.calls) == 0


@pytest.mark.parametrize(
    ("start", "end"),
    [
        ("2026-02", "2026-01"),
        ("2026", "2025"),
        ("2026-02-02", "2026-02-01"),
        ("2026-07", "2026-Q2"),
        (dt.date(2026, 2, 2), dt.date(2026, 2, 1)),
        ("2026-02-01T12:00", "2026-02-01T11:00"),
        ("2026-02-01T12:00", "2026-02-01T12:00+01:00"),
    ],
)
@pytest.mark.parametrize("name", ["out.csv", "out.parquet", "out.xlsx", "out.json"])
@responses.activate
def test_start_after_end_keeps_the_file(client, tmp_path, name, start, end):
    """Exchanged dates are refused before any request, and no file is written."""
    path = tmp_path / name
    path.write_bytes(b"an earlier extract")
    with pytest.raises(ValueError, match=r"start \(.*\) is after end \(.*\)"):
        client.to_file(path, MUNICIPAL, start=start, end=end)
    assert path.read_bytes() == b"an earlier extract"
    assert len(responses.calls) == 0


@pytest.mark.parametrize(
    ("start", "end", "months"),
    [
        ("2026-02", "2026", [2, 2]),
        ("2026", "2026-01", [1, 1]),
        ("2026-02-01", "2026-02-01", [2, 2]),
        ("2026-02", "2026-Q1", [2, 2]),
        ("2026-02-01T00:00+00:00", "2026-02-02T00:00", [2, 2]),
        ("2027", None, []),
    ],
)
@responses.activate
def test_start_within_the_period_of_the_end(client, start, end, months):
    """A start is compared with the end of the period that ``end`` names."""
    serve(MUNICIPAL, municipal_rows())
    assert client.records(MUNICIPAL, start=start, end=end)["mes_int"].tolist() == months


@responses.activate
def test_query_without_date_field(client):
    """Bounds need a date field; ordering is left to the portal."""
    add_meta(PLACES)
    with pytest.raises(ValueError, match="has no date field"):
        client.query(PLACES, start="2024")
    query = client.query(PLACES, where="  code = '01'  ", order_by="name")
    assert query.where == ["(code = '01')"]
    assert query.order_by == "name"
    assert client.query(PLACES).order_by is None


# --------------------------------------------------------------------------- #
# Records
# --------------------------------------------------------------------------- #
@responses.activate
def test_records_one_page_typed(client):
    """Up to 100 records come in one request, typed by the fields."""
    add_meta(MUNICIPAL)
    add_records(MUNICIPAL, municipal_rows())
    frame = client.records(
        "municipal-consumption", {"concelho": "Lisboa"}, start="2026"
    )
    assert len(responses.calls) == 2
    assert path_of(1) == f"catalog/datasets/{MUNICIPAL}/records"
    sent = params(1)
    assert sent["limit"] == ["100"]
    assert sent["where"] == ['`concelho` = "Lisboa"', "`data` >= date'2026-01-01'"]
    assert sent["order_by"] == ["`data`"]
    assert frame["data"].dtype == "datetime64[ns]" or str(
        frame["data"].dtype
    ).startswith("datetime64")
    assert frame["data"].iloc[0] == pd.Timestamp("2026-01-01")
    assert frame["coddistrito"].tolist() == ["11", "13", "11", "13"]
    assert str(frame["mes_int"].dtype) == "Int64"
    assert frame["energia_ativa_kwh"].sum() == pytest.approx(608.0)


@responses.activate
def test_records_export_beyond_a_page(client):
    """More than 100 matching records are fetched with one export."""
    rows = national_rows(250)
    add_meta(NATIONAL)
    add_records(NATIONAL, rows[:100], total=250)
    add_export(NATIONAL, rows)
    frame = client.records(NATIONAL, start="2026-01-01", end="2026-01-03")
    assert len(frame) == 250
    assert path_of(2) == f"catalog/datasets/{NATIONAL}/exports/json"
    sent = params(2)
    assert "limit" not in sent
    assert "offset" not in sent
    assert sent["where"] == params(1)["where"]
    assert frame["datahora"].iloc[-1] == pd.Timestamp("2026-01-03T14:15:00Z")
    assert str(frame["datahora"].dtype).endswith("UTC]")
    assert frame["dia"].iloc[0] == "01"


@responses.activate
def test_records_limit(client):
    """A limit caps the page and the export."""
    rows = national_rows(150)
    add_meta(NATIONAL)
    add_records(NATIONAL, rows[:10], total=150)
    assert len(client.records(NATIONAL, limit=10)) == 10
    assert params(1)["limit"] == ["10"]
    add_records(NATIONAL, rows[:100], total=150)
    add_export(NATIONAL, rows[:120])
    assert len(client.records(NATIONAL, limit=120)) == 120
    assert params(3)["limit"] == ["120"]


@responses.activate
def test_records_guard(client):
    """A request matching more than max_records stops before the export."""
    add_meta(NATIONAL)
    add_records(NATIONAL, national_rows(100), total=300_000)
    with pytest.raises(ValueError, match=r"300000 records .* max_records=250000"):
        client.records(NATIONAL)
    assert len(responses.calls) == 2
    add_records(NATIONAL, national_rows(100), total=300)
    add_export(NATIONAL, national_rows(300))
    assert len(client.records(NATIONAL, max_records=None)) == 300


@pytest.mark.parametrize(
    ("matches", "guard", "refused"),
    [(80, 50, True), (5, 0, True), (100, 99, True), (100, 100, False), (0, 0, False)],
)
@responses.activate
def test_records_guard_below_a_page(client, matches, guard, refused):
    """A guard below 100 holds too, although no export would be needed."""
    serve(NATIONAL, national_rows(matches))
    if refused:
        with pytest.raises(ValueError, match=rf"{matches} records .*={guard}\."):
            client.records(NATIONAL, max_records=guard)
    else:
        assert len(client.records(NATIONAL, max_records=guard)) == matches
    # A limit replaces the guard.
    assert len(client.records(NATIONAL, max_records=guard, limit=3)) == min(3, matches)


@responses.activate
def test_records_bad_numbers(client):
    """Limit and max_records must be whole numbers of zero or more."""
    add_meta(NATIONAL)
    with pytest.raises(ValueError, match="limit must be a whole number"):
        client.records(NATIONAL, limit=-1)
    with pytest.raises(ValueError, match="max_records must be a whole number"):
        client.records(NATIONAL, max_records=True)


@responses.activate
def test_records_empty_keeps_typed_columns(client):
    """No match gives an empty frame with every field, typed."""
    add_meta(MUNICIPAL)
    add_records(MUNICIPAL, [])
    frame = client.records(MUNICIPAL, {"concelho": "Nowhere"})
    assert frame.empty
    assert list(frame.columns) == [
        "data",
        "concelho",
        "coddistrito",
        "energia_ativa_kwh",
        "mes_int",
    ]
    assert str(frame["mes_int"].dtype) == "Int64"
    assert str(frame["energia_ativa_kwh"].dtype) == "float64"


@responses.activate
def test_records_missing_and_extra_columns(client):
    """Fields the portal left out are added empty; extra ones are kept last."""
    add_meta(PLACES)
    add_records(PLACES, [{"name": "Lisboa", "geo": {"lat": 1}}])
    frame = client.records(PLACES)
    assert list(frame.columns) == ["name", "code", "geo"]
    assert frame["code"].isna().all()


@responses.activate
def test_records_select_keeps_the_portal_columns(client):
    """With a select clause the columns are the ones the portal sent."""
    add_meta(MUNICIPAL)
    add_records(MUNICIPAL, [{"concelho": "Lisboa", "kwh": 10.0}])
    frame = client.records(MUNICIPAL, select="concelho, sum(energia_ativa_kwh) as kwh")
    assert list(frame.columns) == ["concelho", "kwh"]
    assert params(1)["select"] == ["concelho, sum(energia_ativa_kwh) as kwh"]


@responses.activate
def test_records_malformed_answer(client):
    """An answer that is not a page is an error."""
    add_meta(NATIONAL)
    add(f"catalog/datasets/{NATIONAL}/records", {"results": "nope"})
    with pytest.raises(EREDESError, match="not a page of results"):
        client.records(NATIONAL)


@responses.activate
def test_records_as_polars(client):
    """as_polars returns a polars frame."""
    add_meta(MUNICIPAL)
    add_records(MUNICIPAL, municipal_rows())
    frame = client.records(MUNICIPAL, as_polars=True)
    assert frame.shape == (4, 5)
    assert type(frame).__module__.startswith("polars")


@responses.activate
def test_requests_are_spaced(client, sleeps):
    """The throttle spaces requests one second apart."""
    add_meta(MUNICIPAL)
    add_records(MUNICIPAL, municipal_rows())
    client.records(MUNICIPAL)
    client.records(MUNICIPAL)
    assert len(responses.calls) == 3
    assert sleeps
    assert max(sleeps) <= 1.0


@responses.activate
def test_cache(tmp_path):
    """With a cache folder an identical request is not sent again."""
    add_meta(MUNICIPAL)
    add_records(MUNICIPAL, municipal_rows())
    with EREDESClient(cache_dir=tmp_path) as cached:
        cached.records(MUNICIPAL)
    with EREDESClient(cache_dir=tmp_path) as cached:
        frame = cached.records(MUNICIPAL)
    assert len(frame) == 4
    assert len(responses.calls) == 2


def test_faster_rate_refused():
    """A rate above one request a second is an error."""
    with pytest.raises(ValueError, match="exceeds"):
        EREDESClient(requests_per_second=5)


# --------------------------------------------------------------------------- #
# Files
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("name", ["out.csv", "out.parquet", "out.xlsx", "out.json"])
@responses.activate
def test_to_file(client, tmp_path, name):
    """to_file writes the format the extension names."""
    add_meta(NATIONAL)
    add_records(NATIONAL, national_rows(3))
    path = tmp_path / name
    assert client.to_file(path, NATIONAL) == 3
    assert path.stat().st_size > 0


@responses.activate
def test_update_csv_creates_then_updates(client, tmp_path):
    """A new file gets everything; later runs refetch from the cutoff."""
    path = tmp_path / "national.csv"
    rows = national_rows(200)
    add_meta(NATIONAL)
    add_records(NATIONAL, rows[:100], total=200)
    add_export(NATIONAL, rows)
    assert client.update_csv(path, "national-consumption") == 200
    assert "where" not in params(1)
    stored = pd.read_csv(path, dtype=str)
    assert len(stored) == 200
    assert stored["dia"].iloc[0] == "01"
    # The last stored record is 2026-01-03 01:45; one day back is the cutoff.
    newer = national_rows(100, start="2026-01-02T01:45:00")
    newer[0]["total"] = -1.0  # a revised value
    add_records(NATIONAL, newer)
    add_counts(NATIONAL, "datahora", rows[:103])
    assert client.update_csv(path, NATIONAL, lookback_days=1) == 100
    assert params(3)["where"] == ["`datahora` >= date'2026-01-02T01:45:00+00:00'"]
    updated = pd.read_csv(path, dtype=str)
    assert len(updated) == 103 + 100
    assert not updated["datahora"].duplicated().any()
    assert updated.loc[103, "total"] == "-1.0"
    assert updated["date"].iloc[0] == "2026-01-01"
    assert updated["datahora"].iloc[0] == "2026-01-01 00:00:00+00:00"


@responses.activate
def test_update_csv_monthly_with_filters(client, tmp_path):
    """A monthly table keeps its codes and integer fields through updates."""
    path = tmp_path / "municipal.csv"
    add_meta(MUNICIPAL)
    add_records(MUNICIPAL, municipal_rows())
    assert client.update_csv(path, MUNICIPAL, {"coddistrito": ["11", "13"]}) == 4
    add_records(MUNICIPAL, municipal_rows()[2:])
    add_counts(MUNICIPAL, "data", municipal_rows()[:2])
    assert (
        client.update_csv(
            path, MUNICIPAL, {"coddistrito": ["11", "13"]}, lookback_days=0
        )
        == 2
    )
    assert params(2)["where"] == [
        '`coddistrito` IN ("11", "13")',
        "`data` >= date'2026-02-01'",
    ]
    text = path.read_text("utf-8").splitlines()
    assert text[0] == "data,concelho,coddistrito,energia_ativa_kwh,mes_int"
    assert text[1] == "2026-01-01,Lisboa,11,101.5,1"
    assert len(text) == 5


@responses.activate
def test_update_csv_refusals(client, tmp_path):
    """No date field, a foreign file or a negative lookback is refused."""
    add_meta(PLACES)
    with pytest.raises(ValueError, match="no date field to update by"):
        client.update_csv(tmp_path / "p.csv", PLACES)
    add_meta(NATIONAL)
    other = tmp_path / "other.csv"
    other.write_text("a,b\n1,2\n", "utf-8")
    with pytest.raises(ValueError, match="has no 'datahora' column"):
        client.update_csv(other, NATIONAL)
    with pytest.raises(ValueError, match="lookback_days must be a whole number"):
        client.update_csv(other, NATIONAL, lookback_days=-1)


@responses.activate
def test_records_group_by(client):
    """A group_by is sent as written and leaves the order to the portal."""
    add_meta(MUNICIPAL)
    add_records(MUNICIPAL, [{"concelho": "Lisboa", "kwh": 10.0}])
    frame = client.records(
        MUNICIPAL,
        start="2026",
        select="concelho, sum(energia_ativa_kwh) as kwh",
        group_by="concelho",
    )
    assert list(frame.columns) == ["concelho", "kwh"]
    sent = params(1)
    assert sent["group_by"] == ["concelho"]
    assert "order_by" not in sent


@responses.activate
def test_records_aggregate_without_group_by(client):
    """An aggregate without group_by asks for, and returns, one row."""
    summary = {"n": 300_000, "first": "2023-01-01T00:00:00+00:00"}
    add_meta(NATIONAL)
    # The portal repeats the aggregate once per record, up to the limit.
    add_records(NATIONAL, [summary], total=300_000)
    frame = client.records(NATIONAL, select="COUNT(*) as n, min(datahora) as first")
    assert frame.to_dict("records") == [summary]
    assert params(1)["limit"] == ["1"]
    # No export and no max_records refusal.
    assert len(responses.calls) == 2
    assert len(client.records(NATIONAL, select="count(*) as n", max_records=1)) == 1


@responses.activate
def test_records_plain_select_still_exports(client):
    """A select without aggregates pages and exports as usual."""
    rows = national_rows(101)
    add_meta(NATIONAL)
    add_records(NATIONAL, rows[:100], total=101)
    add_export(NATIONAL, rows)
    frame = client.records(NATIONAL, select="datahora, total")
    assert len(frame) == 101
    assert params(1)["limit"] == ["100"]
    assert len(responses.calls) == 3


def _groups(count: int) -> list[dict[str, object]]:
    """Return ``count`` made-up monthly groups as the portal sends them."""
    months = pd.date_range("2001-01-01", periods=count, freq="MS")
    return [
        {"data": f"{month:%Y-%m-%d}T00:00:00+00:00", "n": i}
        for i, month in enumerate(months)
    ]


_BY_MONTH = {"select": "data, count(*) as n", "group_by": "data"}


@pytest.mark.parametrize(
    ("groups", "options", "rows", "requests"),
    [
        (0, {}, 0, ["records"]),
        (99, {}, 99, ["records"]),
        # A full page may be all there is; only the export can tell.
        (100, {}, 100, ["records", "json"]),
        (101, {}, 101, ["records", "json"]),
        (250, {"max_records": None}, 250, ["records", "json"]),
        (250, {"max_records": 250}, 250, ["records", "json"]),
        (250, {"limit": 0}, 0, ["records"]),
        (250, {"limit": 30}, 30, ["records"]),
        (250, {"limit": 100}, 100, ["records"]),
        (250, {"limit": 120}, 120, ["records", "json"]),
        (110, {"limit": 120}, 110, ["records", "json"]),
        # A limit replaces the guard, as without group_by.
        (250, {"limit": 120, "max_records": 110}, 120, ["records", "json"]),
    ],
)
@responses.activate
def test_records_returns_every_group(client, groups, options, rows, requests):
    """The portal's total for a grouped query counts only the groups sent."""
    add_meta(MUNICIPAL)
    add_groups(MUNICIPAL, _groups(groups))
    frame = client.records(MUNICIPAL, **_BY_MONTH, **options)
    assert frame.get("n", pd.Series(dtype=int)).tolist() == list(range(rows))
    sent = [path_of(i).rsplit("/", 1)[1] for i in range(1, len(responses.calls))]
    assert sent == requests


@pytest.mark.parametrize("guard", [50, 100, 249])
@responses.activate
def test_records_guard_counts_groups(client, guard):
    """Too many groups are refused after one more than max_records."""
    add_meta(MUNICIPAL)
    add_groups(MUNICIPAL, _groups(250))
    with pytest.raises(
        ValueError, match=rf"More than {guard} groups .* max_records={guard}"
    ):
        client.records(MUNICIPAL, **_BY_MONTH, max_records=guard)
    assert params(2)["limit"] == [str(guard + 1)]


@responses.activate
def test_records_guard_counts_few_groups(client):
    """A guard below the number of groups of one page refuses them."""
    add_meta(MUNICIPAL)
    add_groups(MUNICIPAL, _groups(80))
    with pytest.raises(ValueError, match=r"80 groups .* max_records=79"):
        client.records(MUNICIPAL, **_BY_MONTH, max_records=79)
    assert len(client.records(MUNICIPAL, **_BY_MONTH, max_records=80)) == 80


@pytest.mark.parametrize("groups", [2, 150])
@responses.activate
def test_records_grouped_dates_are_naive(client, groups):
    """A grouped date field matches the same field in ungrouped records."""
    add_meta(MUNICIPAL)
    add_groups(MUNICIPAL, _groups(groups))
    grouped = client.records(MUNICIPAL, **_BY_MONTH)
    assert grouped["data"].iloc[1] == pd.Timestamp("2001-02-01")
    responses.reset()
    add_records(MUNICIPAL, [{"data": "2001-02", "energia_ativa_kwh": 5.0}])
    plain = client.records(MUNICIPAL)
    assert plain.merge(grouped, on="data")["n"].tolist() == [1]


def _forecast_rows(measured: int, days: int = 200) -> list[dict[str, object]]:
    """Return one made-up record a day: 2.0 if measured, 1.0 if forecast."""
    return [
        {"datahora": f"{day:%Y-%m-%d}T00:00:00+00:00", "total": 2.0 - (i >= measured)}
        for i, day in enumerate(pd.date_range("2026-06-15", periods=days))
    ]


@responses.activate
def test_update_csv_replaces_forecasts(client, tmp_path):
    """Measurements replace the stored forecasts, however old they are."""
    path = tmp_path / "forecast.csv"
    add_meta(FORECAST)
    for measured in (20, 150):
        rows = _forecast_rows(measured)
        add_records(FORECAST, rows[:100], total=len(rows))
        add_export(FORECAST, rows)
        assert client.update_csv(path, "consumption-forecast") == len(rows)
        assert "where" not in params(-1)
    stored = pd.read_csv(path)
    assert stored["total"].tolist() == [2.0] * 150 + [1.0] * 50


@responses.activate
def test_update_csv_forecasts_keep_earlier_records(client, tmp_path):
    """Records the portal no longer publishes stay in the file."""
    path = tmp_path / "forecast.csv"
    rows = _forecast_rows(measured=10, days=20)
    add_meta(FORECAST)
    add_records(FORECAST, rows)
    client.update_csv(path, FORECAST)
    add_records(FORECAST, _forecast_rows(measured=20, days=20)[5:])
    assert client.update_csv(path, FORECAST, lookback_days=1) == 15
    stored = pd.read_csv(path)
    assert len(stored) == 20
    assert stored["total"].tolist() == [2.0] * 20
    # An empty answer leaves the file as it was.
    before = path.read_bytes()
    add_records(FORECAST, [])
    assert client.update_csv(path, FORECAST) == 0
    assert path.read_bytes() == before
