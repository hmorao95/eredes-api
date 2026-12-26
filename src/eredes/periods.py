"""How the client reads ``start`` and ``end``: days, periods and instants."""

from __future__ import annotations

import contextlib
import datetime as dt
import re

import pandas as pd
from wrapkit.frames import period_end, period_start

__all__ = ["bound_span"]

# The spellings that wrapkit and pandas read right: the year comes first. They
# take 01/09/2026 for 9 January, 26-09-01 for 26 September 2001, 3T2026 for
# March and 260901 for January 2609.
_YEAR_FIRST = re.compile(
    r"""
    \d{4}                                               # 2024
    (?: -?[Qq][1-4] | -?[Mm]\d\d?                       # 2024-Q2, 2024-M06
      | [-/.]\d\d? (?: [-/.]\d\d? (?: [T ].+ )? )? )?   # 2024-06, 2024-06-15, a time
    | (?:19|20)\d{4} (?: \d\d (?: [T ].+ )? )?          # 202406, 20240615, a time
    """,
    re.VERBOSE,
)

# An offset after a zone's name: pandas reads GMT+2 as two hours behind GMT.
_NAMED_OFFSET = re.compile(r"(?:GMT|UTC)\s*[+-]", re.IGNORECASE)

# The time after a day, as in 30/09/2026 10:00.
_TIME = re.compile(r"[T ]+(\d\d?:\d\d.*)$")

# English month names and their first three letters, to their number.
_MONTHS = {
    spelling: number
    for number, name in enumerate(
        [
            "january",
            "february",
            "march",
            "april",
            "may",
            "june",
            "july",
            "august",
            "september",
            "october",
            "november",
            "december",
        ],
        start=1,
    )
    for spelling in (name, name[:3])
}


def bound_span(value: object) -> tuple[pd.Timestamp, pd.Timestamp]:
    """Read a bound into the first instant it covers and the first one after it.

    Args:
        value: A ``date``, a ``datetime``, or text: a day (``2024-06-15``,
            ``20240615``, ``15/06/2024``, ``15 June 2024``, ``today``), a period
            (``2024``, ``2024-Q2``, ``2024-06``, ``06/2024``) or an instant
            (``2024-06-15T12:00``). A whole number is read like its digits:
            ``2024`` is the year.

    Returns:
        The start of the day or period and the start of the next one; a
        date and time covers nothing, so both are that instant.

    Raises:
        ValueError: If the text is none of these, or can be read in two ways:
            ``01/09/2026`` is a day of January or of September.
    """
    if isinstance(value, dt.datetime) and not pd.isna(value):
        stamp = pd.Timestamp(value)
        return stamp, stamp
    if isinstance(value, dt.date):
        value = value.isoformat()
    text = str(value).strip()
    if text.lower() == "today":
        text = pd.Timestamp.now().date().isoformat()
    # Not a decimal number: the month typed as 2026.10 has become 2026.1.
    clear = None if isinstance(value, float) else _year_first(text)
    span = None
    if clear is not None:
        with contextlib.suppress(ValueError):
            span = period_start(clear), period_end(clear)
    if clear is None or span is None:
        msg = (
            f"Cannot parse period {value!r}: write a day as 2026-09-30, a month as "
            "2026-09, a quarter as 2026-Q3, a year as 2026 and a time as "
            "2026-09-30T12:00."
        )
        raise ValueError(msg)
    first, after = span
    # wrapkit returns a day as it does an instant, and leaves the rest to us.
    if first == after and not re.search(r"[T ]", clear):
        after += pd.Timedelta(days=1)
    return first, after


def _year_first(text: str) -> str | None:
    """Put the year first in a day or month that can be read in one way only.

    Args:
        text: A bound as text.

    Returns:
        ``2026-09-30`` for ``30/09/2026``, ``09/30/2026`` or ``30 Sep 2026``,
        ``2026-09`` for ``09/2026``, text that begins with the year as given,
        and ``None`` for anything else, such as ``01/09/2026`` or ``26-09-01``.
    """
    if _NAMED_OFFSET.search(text):
        return None
    if _YEAR_FIRST.fullmatch(text):
        return text
    time = _TIME.search(text)
    parts = re.split(r"[\s,./-]+", (text[: time.start()] if time else text).lower())
    years = [part for part in parts if re.fullmatch(r"\d{4}", part)]
    months = [_MONTHS[part] for part in parts if part in _MONTHS]
    days = [int(part) for part in parts if re.fullmatch(r"\d\d?", part)]
    if len(years) != 1 or len(years) + len(months) + len(days) != len(parts):
        return None
    if not months:
        if parts[0] != years[0]:
            days.sort()  # The month is the one of the two that can be a month.
            if len(set(days)) > 1 and days[1] <= 12:  # ruff: ignore[magic-value-comparison] - months of a year
                return None
        months, days = days[:1], days[1:]
    if len(months) != 1 or len(days) > 1 or (time and not days):
        return None
    figures = "-".join([years[0], *(f"{number:02}" for number in months + days)])
    return f"{figures}T{time[1]}" if time else figures
