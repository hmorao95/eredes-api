"""Two optional smoke tests against the live E-REDES portal.

Deselected by default; run them with ``uv run pytest -m live --no-cov``. They
send eleven requests, spaced one second apart by the client's throttle.
"""

from __future__ import annotations

import pandas as pd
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


@pytest.mark.live
def test_live_update_completes_an_added_municipality(tmp_path, caplog):
    """The portal counts records by month, so an added place gets its history."""
    path = tmp_path / "file.csv"
    with EREDESClient() as client:
        for places in ("Porto", ["Lisboa", "Porto"]):
            client.update_csv(path, "municipal-consumption", {"concelho": places})
    first = pd.read_csv(path).groupby("concelho")["data"].min()
    assert set(first.index) == {"Lisboa", "Porto"}
    assert first["Lisboa"] == first["Porto"]
    assert "were not counted" not in caplog.text
