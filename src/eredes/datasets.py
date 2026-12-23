"""Short names for the portal's most used datasets.

The portal's dataset ids are long and mix Portuguese words, numbers and
separators (``3-consumos-faturados-por-municipio-ultimos-10-anos``). Every
method of :class:`~eredes.EREDESClient` that takes a dataset also accepts one
of the short names below; any other text is used as a dataset id as it is.
"""

from __future__ import annotations

from typing import NamedTuple

__all__ = ["FORECASTS", "SHORTCUTS", "Shortcut", "resolve"]


class Shortcut(NamedTuple):
    """A short name for one dataset.

    Attributes:
        dataset_id: The portal's dataset id.
        description: What the dataset holds, in a line.
    """

    dataset_id: str
    description: str


#: Short name to dataset. Checked against the portal's catalog on 2026-12-17.
SHORTCUTS: dict[str, Shortcut] = {
    "national-consumption": Shortcut(
        "consumo-total-nacional",
        "Consumption on the distribution grid every 15 minutes, by voltage level (kWh)",
    ),
    "national-production": Shortcut(
        "energia-produzida-total-nacional",
        "National production every 15 minutes: market producers (DGM, data "
        "from REN), special-regime producers (PRE) and their total (kWh)",
    ),
    "injected-energy": Shortcut(
        "energia-injetada-na-rede-de-distribuicao",
        "Special-regime production injected into the distribution grid every "
        "15 minutes, by technology (kWh)",
    ),
    "consumption-forecast": Shortcut(
        "previsao-de-consumo",
        "Consumption every 15 minutes, by voltage level, measured so far and "
        "forecast to the end of the year (kWh)",
    ),
    "municipal-consumption": Shortcut(
        "3-consumos-faturados-por-municipio-ultimos-10-anos",
        "Billed consumption by month, parish and voltage level, since November "
        "2020 (kWh)",
    ),
    "postcode-consumption": Shortcut(
        "02-consumos-faturados-por-codigo-postal-ultimos-5-anos",
        "Billed consumption by month and four-digit postal code, since "
        "November 2020 (kWh)",
    ),
    "tariff-period-consumption": Shortcut(
        "consumos-faturados-por-periodo-tarifario",
        "Billed consumption by month, municipality and tariff period",
    ),
    "sector-consumption": Shortcut(
        "consumos-faturados-por-periodo-de-consumo-ea-por-setor-atividade",
        "Billed consumption by economic activity",
    ),
    "self-consumption": Shortcut(
        "8-total-upac-mensal",
        "Self-consumption production units in service by month, place, "
        "technology and power band",
    ),
    "energy-communities": Shortcut(
        "comunidades-de-energia",
        "Collective self-consumption schemes and renewable energy communities "
        "by month and place",
    ),
    "contracted-power": Shortcut(
        "potencia-contratada-contratos-ativos-municipio",
        "Contracted power of active contracts by municipality",
    ),
    "ev-charging-points": Shortcut(
        "postos_carregamento_ves",
        "Grid connection points of electric vehicle charging stations",
    ),
    "service-continuity": Shortcut(
        "12-continuidade-de-servico-indicadores-gerais-de-continuidade-de-servico",
        "Service continuity indicators by municipality",
    ),
}


#: Ids of the datasets that hold forecasts, which the portal later replaces with
#: measurements: their last date does not tell how far the measurements go.
FORECASTS = frozenset({"previsao-de-consumo"})


def resolve(name: str) -> str:
    """Return the dataset id a short name stands for.

    Args:
        name: A short name from :data:`SHORTCUTS` or a dataset id.

    Returns:
        The dataset id: the shortcut's, or ``name`` itself.

    Raises:
        ValueError: If ``name`` is empty.
    """
    text = str(name).strip()
    if not text:
        msg = "Give a dataset id or one of the short names (`eredes shortcuts`)."
        raise ValueError(msg)
    shortcut = SHORTCUTS.get(text)
    return shortcut.dataset_id if shortcut else text
