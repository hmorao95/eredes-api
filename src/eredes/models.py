"""Typed views of the portal's dataset descriptions."""

from __future__ import annotations

import html
import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import pandas as pd

if TYPE_CHECKING:
    import datetime as dt

__all__ = ["DatasetInfo", "Field", "plain_text"]

# Field types that hold numbers: the values of a dataset.
NUMERIC_TYPES = frozenset({"double", "int"})

# Field types that hold a day or an instant.
TIME_TYPES = frozenset({"date", "datetime"})

# Tags that end a line or a paragraph in the portal's HTML descriptions.
_BREAK = re.compile(r"(?i)<\s*(?:br|/p|/li|/h\d|/div)\s*/?\s*>")
_TAG = re.compile(r"<[^>]+>")
_SPACES = re.compile(r"[ \t\r\f\v]+")
_BLANK_LINES = re.compile(r"\n\s*\n+")


def plain_text(markup: str | float | None) -> str:
    """Turn a description written in HTML into plain text.

    Paragraph and line breaks become new lines, other tags are dropped and
    entities (``&amp;``) are decoded.

    Args:
        markup: The HTML, or ``None`` or ``NaN`` (a missing text in a pandas
            column) for none.

    Returns:
        The text, with runs of spaces and blank lines collapsed.
    """
    if not isinstance(markup, str):
        return ""
    text = html.unescape(_TAG.sub("", _BREAK.sub("\n", markup)))
    lines = (_SPACES.sub(" ", line).strip() for line in text.split("\n"))
    return _BLANK_LINES.sub("\n", "\n".join(lines)).strip()


def _utc(when: str | dt.date) -> pd.Timestamp:
    """Read a timestamp as UTC (a timestamp without an offset is taken as UTC).

    Args:
        when: An ISO 8601 timestamp, a ``date`` or a ``datetime``.

    Returns:
        The timestamp in UTC.
    """
    stamp = pd.Timestamp(when)
    return stamp.tz_localize("UTC") if stamp.tzinfo is None else stamp.tz_convert("UTC")


@dataclass(frozen=True)
class Field:
    """One field (column) of a dataset.

    Attributes:
        name: The field's name, as in the records (``energia_ativa_kwh``).
        label: Its English label (``Active Energy (kWh)``).
        type: The portal's type: ``text``, ``int``, ``double``, ``date``,
            ``datetime``, ``geo_point_2d``, ``geo_shape``...
        description: The field's description, if it has one.
        precision: For a date or datetime, the precision the portal declares
            (``minute``, ``day``, ``month``), else ``None``.
    """

    name: str
    label: str
    type: str
    description: str = ""
    precision: str | None = None

    @property
    def numeric(self) -> bool:
        """Whether the field holds numbers (``int`` or ``double``).

        Returns:
            ``True`` for a numeric field.
        """
        return self.type in NUMERIC_TYPES

    @classmethod
    def from_json(cls, item: dict[str, Any]) -> Field:
        """Read one entry of a dataset's ``fields`` list.

        Args:
            item: The entry, as the portal sends it.

        Returns:
            The field.
        """
        annotations = item.get("annotations") or {}
        return cls(
            name=str(item["name"]),
            label=str(item.get("label") or item["name"]).strip(),
            type=str(item.get("type") or ""),
            description=plain_text(item.get("description")),
            precision=annotations.get("timeserie_precision"),
        )


@dataclass(frozen=True)
class DatasetInfo:
    """What the portal says about one dataset.

    Attributes:
        dataset_id: The dataset id (``consumo-total-nacional``).
        title: The English title.
        description: The description, as plain text.
        license: The licence (``CC BY 4.0``), or ``""`` when none is set.
        publisher: Who publishes it (``E-REDES``).
        modified: When the data last changed, in UTC, if known.
        records_count: The number of records the catalog reports. The
            records endpoint's own count can differ; filtered queries report
            theirs.
        keywords: The dataset's keywords.
        themes: The dataset's themes.
        fields: The fields, in the dataset's order.
        raw: The portal's answer, unaltered.
    """

    dataset_id: str
    title: str
    description: str
    license: str
    publisher: str
    modified: pd.Timestamp | None
    records_count: int | None
    keywords: tuple[str, ...]
    themes: tuple[str, ...]
    fields: tuple[Field, ...]
    raw: dict[str, Any] = field(repr=False, compare=False)

    @property
    def field_names(self) -> list[str]:
        """The field names, in the dataset's order.

        Returns:
            The names.
        """
        return [f.name for f in self.fields]

    @property
    def types(self) -> dict[str, str]:
        """Field name to the portal's type.

        Returns:
            The types, in the dataset's order.
        """
        return {f.name: f.type for f in self.fields}

    @property
    def time_field(self) -> Field | None:
        """The field that dates each record, if the dataset has one.

        A ``datetime`` field wins over a ``date`` field (the 15-minute
        datasets have both: ``datahora`` and its day, ``date``); among fields
        of the same type, the first in the dataset's order wins.

        Returns:
            The field, or ``None`` for a dataset without dates.
        """
        for kind in ("datetime", "date"):
            for item in self.fields:
                if item.type == kind:
                    return item
        return None

    @property
    def value_fields(self) -> list[Field]:
        """The numeric fields: the dataset's values.

        Returns:
            The ``int`` and ``double`` fields, in the dataset's order.
        """
        return [f for f in self.fields if f.numeric]

    def field(self, name: str) -> Field:
        """Return a field by name.

        Args:
            name: The field's name.

        Returns:
            The field.

        Raises:
            ValueError: If the dataset has no such field; the message lists
                the fields it has.
        """
        for item in self.fields:
            if item.name == name:
                return item
        msg = (
            f"Dataset {self.dataset_id} has no field {name!r}; "
            f"its fields are {', '.join(self.field_names)}."
        )
        raise ValueError(msg)

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> DatasetInfo:
        """Read the portal's description of a dataset.

        Args:
            data: The answer of the dataset endpoint, or one item of the
                catalog.

        Returns:
            The dataset's description.
        """
        meta = (data.get("metas") or {}).get("default") or {}
        modified = meta.get("modified")
        count = meta.get("records_count")
        return cls(
            dataset_id=str(data["dataset_id"]),
            title=str(meta.get("title") or data["dataset_id"]).strip(),
            description=plain_text(meta.get("description")),
            license=str(meta.get("license") or ""),
            publisher=str(meta.get("publisher") or ""),
            modified=_utc(modified) if modified else None,
            records_count=int(count) if count is not None else None,
            keywords=tuple(str(k) for k in meta.get("keyword") or ()),
            themes=tuple(str(t) for t in meta.get("theme") or ()),
            fields=tuple(Field.from_json(f) for f in data.get("fields") or ()),
            raw=data,
        )
