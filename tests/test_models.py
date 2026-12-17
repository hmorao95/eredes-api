"""Tests of the dataset models and the short names."""

from __future__ import annotations

import pandas as pd
import pytest

from eredes import SHORTCUTS, DatasetInfo, Field, resolve
from eredes.models import plain_text
from tests.conftest import MUNICIPAL, NATIONAL, PLACES, meta


def test_plain_text():
    """HTML descriptions become plain text, one paragraph per line."""
    assert not plain_text(None)
    assert plain_text("<p>A&nbsp;b</p>\n\n<p>c  <b>d</b><br/>e</p>") == "A\xa0b\nc d\ne"


def test_field_from_json():
    """A field keeps its name, label, type and date precision."""
    item = Field.from_json(
        {
            "name": "data",
            "label": " Date ",
            "type": "date",
            "description": "<p>The month</p>",
            "annotations": {"timeserie_precision": "month"},
        }
    )
    assert item == Field("data", "Date", "date", "The month", "month")
    assert not item.numeric
    assert Field.from_json({"name": "x", "type": "int"}).label == "x"
    assert Field.from_json({"name": "x", "type": "int"}).numeric


def test_dataset_info():
    """The description exposes fields, types, the date and value fields."""
    info = DatasetInfo.from_json(meta(NATIONAL))
    assert info.dataset_id == NATIONAL
    assert info.title == f"Made-up {NATIONAL}"
    assert info.description == "Made-up data for the tests.\nOne & two"
    assert info.modified == pd.Timestamp("2026-12-01T10:00:00Z")
    assert info.records_count == 1234
    assert info.keywords == ("made up",)
    assert info.themes == ("Consumption and Energy", "Tests")
    assert info.field_names == ["datahora", "dia", "date", "bt", "total"]
    assert info.types["datahora"] == "datetime"
    # The datetime field wins over the date field.
    time_field = info.time_field
    assert time_field is not None
    assert time_field.name == "datahora"
    assert [f.name for f in info.value_fields] == ["bt", "total"]
    assert info.field("bt").label == "Low Voltage (kWh)"
    with pytest.raises(ValueError, match="has no field 'nope'"):
        info.field("nope")


def test_dataset_info_edges():
    """Missing metadata, naive timestamps and datasets without dates."""
    monthly = DatasetInfo.from_json(meta(MUNICIPAL))
    assert monthly.time_field == monthly.field("data")
    places = DatasetInfo.from_json(meta(PLACES))
    assert places.time_field is None
    bare = DatasetInfo.from_json(
        {
            "dataset_id": "x",
            "metas": {"default": {"modified": "2026-01-02T03:04:05"}},
        }
    )
    assert bare.title == "x"
    assert bare.modified == pd.Timestamp("2026-01-02T03:04:05Z")
    assert bare.records_count is None
    assert bare.fields == ()
    assert DatasetInfo.from_json({"dataset_id": "y"}).modified is None


def test_shortcuts():
    """Short names resolve to dataset ids; other text is used as it is."""
    assert resolve("national-consumption") == "consumo-total-nacional"
    assert resolve(" some-id ") == "some-id"
    with pytest.raises(ValueError, match="Give a dataset id"):
        resolve("  ")
    ids = [s.dataset_id for s in SHORTCUTS.values()]
    assert len(ids) == len(set(ids))
    assert all(s.description for s in SHORTCUTS.values())
