"""Tests of the ``eredes`` command line, driven through ``main(argv)``."""

from __future__ import annotations

import sys

import pandas as pd
import pytest
import responses

from eredes import cli as cli_module
from eredes.cli import _filters, _whole, main
from tests.conftest import (
    MUNICIPAL,
    NATIONAL,
    add,
    add_export,
    add_meta,
    add_records,
    meta,
    municipal_rows,
    national_rows,
    params,
)


def test_filters_parsing():
    """--filters takes a dict or ``field=a|b;other=c`` text."""
    assert _filters(None) is None
    assert _filters("  ") is None
    assert _filters({"concelho": ["Lisboa"]}) == {"concelho": ["Lisboa"]}
    assert _filters("concelho=Lisboa|Porto; nivel=Muito Alta, Alta;") == {
        "concelho": ["Lisboa", "Porto"],
        "nivel": "Muito Alta, Alta",
    }
    with pytest.raises(ValueError, match="must look like"):
        _filters("concelho")


def test_whole():
    """Whole-number flags refuse anything else."""
    assert _whole(3, "limit") == 3
    with pytest.raises(ValueError, match="--limit must be a whole number"):
        _whole("three", "limit")


def test_shortcuts(capsys):
    """``shortcuts`` lists the short names as CSV."""
    out = main(["shortcuts"])
    assert out.startswith("name,dataset_id,description\n")
    assert "national-consumption,consumo-total-nacional," in out


@responses.activate
def test_datasets(capsys):
    """``datasets`` prints the catalog without descriptions."""
    add("catalog/datasets", {"total_count": 1, "results": [meta(NATIONAL)]})
    out = main(["datasets", "consumption", "total"])
    assert out.splitlines()[0] == (
        "dataset_id,title,records_count,modified,license,publisher,theme,keyword"
    )
    assert params(0)["where"] == ['"consumption total"']


@responses.activate
def test_info_and_fields(capsys):
    """``info`` summarises a dataset; ``fields`` lists its fields."""
    add_meta(NATIONAL)
    info = main(["info", "national-consumption"])
    assert info["date_field"] == "datahora"
    assert info["fields"]["bt"] == "double: Low Voltage (kWh)"
    assert info["license"] == "CC BY 4.0"
    out = main(["fields", NATIONAL])
    assert out.splitlines()[1].startswith("datahora,Date/Time,datetime,minute")


@responses.activate
def test_info_without_license_or_dates(capsys):
    """``info`` says when no licence is set."""
    bare = {"dataset_id": "bare", "metas": {"default": {}}, "fields": []}
    add("catalog/datasets/bare", bare)
    info = main(["info", "bare"])
    assert info["license"] == "(none set)"
    assert info["date_field"] is None
    assert info["modified"] is None


@responses.activate
def test_data_with_text_filters(capsys):
    """``data`` passes filters, bounds and clauses; codes stay text."""
    add_meta(MUNICIPAL)
    add_records(MUNICIPAL, municipal_rows())
    out = main(
        [
            "data",
            "municipal-consumption",
            "--filters",
            "coddistrito=11|13",
            "--start",
            "2026",
            "--end",
            "2026-02",
            "--where",
            "energia_ativa_kwh > 0",
            "--limit",
            "50",
        ]
    )
    assert out.splitlines()[1] == "2026-01-01,Lisboa,11,101.5,1"
    sent = params(1)
    assert sent["where"] == [
        '`coddistrito` IN ("11", "13")',
        "(`data` >= date'2026-01-01' AND `data` < date'2026-03-01')",
        "(energia_ativa_kwh > 0)",
    ]
    assert sent["limit"] == ["50"]


@responses.activate
def test_data_with_dict_filters_keeps_zeros(capsys):
    """A dict filter keeps leading-zero codes as text."""
    add_meta(MUNICIPAL)
    add_records(MUNICIPAL, municipal_rows())
    main(["data", MUNICIPAL, "--filters", "{coddistrito: [01, 11]}"])
    assert params(1)["where"] == ['`coddistrito` IN ("01", "11")']


@responses.activate
def test_data_guard_and_no_limit(capsys):
    """--max-records guards; --no-limit lifts the guard."""
    add_meta(NATIONAL)
    add_records(NATIONAL, national_rows(100), total=150)
    with pytest.raises(SystemExit) as exit_info:
        main(["data", NATIONAL, "--max-records", "120"])
    assert exit_info.value.code == 1
    assert "max_records=120" in capsys.readouterr().err
    add_records(NATIONAL, national_rows(100), total=150)
    add_export(NATIONAL, national_rows(150))
    out = main(["data", "--no-limit", NATIONAL])
    assert len(out.splitlines()) == 151


@responses.activate
def test_to_file_and_update_csv(tmp_path, capsys):
    """``to-file`` and ``update-csv`` write files and report counts."""
    add_meta(MUNICIPAL)
    add_records(MUNICIPAL, municipal_rows())
    out_file = tmp_path / "m.xlsx"
    assert (
        main(["to-file", str(out_file), MUNICIPAL]) == f"Wrote 4 records to {out_file}"
    )
    assert out_file.exists()
    add_records(MUNICIPAL, municipal_rows())
    csv = tmp_path / "m.csv"
    status = main(
        ["update-csv", str(csv), MUNICIPAL, "--filters", "concelho=Lisboa|Porto"]
    )
    assert status == f"Fetched 4 records into {csv}"
    assert len(pd.read_csv(csv)) == 4


@responses.activate
def test_errors_exit_1(capsys):
    """An expected error prints one line and exits 1."""
    add(
        "catalog/datasets/nope",
        {"error_code": "NotFoundResource", "message": "no"},
        status=404,
    )
    with pytest.raises(SystemExit) as exit_info:
        main(["info", "nope"])
    assert exit_info.value.code == 1
    assert capsys.readouterr().err.startswith("Error: Unknown E-REDES dataset: nope")


def test_bad_number_exits_1(capsys):
    """A bad whole-number flag is an expected error."""
    with pytest.raises(SystemExit) as exit_info:
        main(["update-csv", "x.csv", NATIONAL, "--lookback-days", "soon"])
    assert exit_info.value.code == 1
    assert "--lookback-days must be a whole number" in capsys.readouterr().err


@responses.activate
def test_cache_flags(tmp_path, capsys):
    """--cache-dir caches answers; --no-cache turns it off again."""
    add_meta(NATIONAL)
    main(["--cache-dir", str(tmp_path), "info", NATIONAL])
    main(["--cache-dir", str(tmp_path), "info", NATIONAL])
    assert len(responses.calls) == 1
    main(["--cache-dir", str(tmp_path), "--no-cache", "info", NATIONAL])
    assert len(responses.calls) == 2


def test_cli_entry_point(monkeypatch, capsys):
    """``cli()`` runs the command from sys.argv and returns nothing."""
    monkeypatch.setattr(sys, "argv", ["eredes", "shortcuts"])
    assert cli_module.cli() is None
    assert "national-consumption" in capsys.readouterr().out


def test_module_entry_point(monkeypatch, capsys):
    """``python -m eredes`` runs the same CLI."""
    import runpy

    monkeypatch.setattr(sys, "argv", ["eredes", "shortcuts"])
    runpy.run_module("eredes", run_name="__main__")
    assert "national-consumption" in capsys.readouterr().out
