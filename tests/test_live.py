"""One optional smoke test against the live E-REDES portal.

Deselected by default; run it with ``uv run pytest -m live --no-cov``. It
sends four requests (two descriptions, two record pages), spaced one second
apart by the client's throttle.
"""

from __future__ import annotations

import pytest

from eredes import EREDESClient


@pytest.mark.live
def test_live_national_and_municipal():
    """A day of national consumption and a month of Lisbon come back sensibly."""
    with EREDESClient() as client:
        day = client.records(
            "national-consumption", start="2026-12-01", end="2026-12-01"
        )
        lisbon = client.records(
            "municipal-consumption",
            {"concelho": "Lisboa", "nivel_de_tensao": "Baixa Tensão"},
            start="2026-06",
            end="2026-06",
        )
    # 96 quarter-hours, each with a positive total.
    assert len(day) == 96
    assert (day["total"] > 0).all()
    assert not lisbon.empty
    assert set(lisbon["concelho"]) == {"Lisboa"}
