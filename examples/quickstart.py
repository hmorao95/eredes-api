"""A runnable tour of eredes-api (calls the live E-REDES portal).

Run with ``uv run python examples/quickstart.py``. It sends about eight
requests, one a second.
"""

from __future__ import annotations

from eredes import EREDESClient

with EREDESClient() as client:
    # Which datasets are about self-consumption?
    print(client.datasets("self-consumption")[["dataset_id", "title", "license"]])

    # A week of consumption on the grid, every 15 minutes, by voltage level.
    week = client.records("national-consumption", start="2026-12-01", end="2026-12-07")
    print(week[["datahora", "bt", "mt", "at", "mat", "total"]].tail())

    # Billed low-voltage consumption in Lisbon by parish, this year.
    lisbon = client.records(
        "municipal-consumption",
        {"concelho": "Lisboa", "nivel_de_tensao": "Baixa Tensão"},
        start="2026",
    )
    print(lisbon.groupby("data")["energia_ativa_kwh"].sum())

    # Solar self-consumption capacity by district, summed by the portal.
    print(
        client.records(
            "self-consumption",
            {"tipo_de_tecnologia": "Solar"},
            start="2026-11",
            end="2026-11",
            select="distrito, sum(potencia_instalada_upac_kw) as kw",
            group_by="distrito",
            order_by="kw desc",
        )
    )
