# eredes-api

A typed Python wrapper around the open data portal of E-REDES, the operator
of mainland Portugal's electricity distribution grid
([e-redes.opendatasoft.com](https://e-redes.opendatasoft.com/)).

It lists and describes the portal's datasets (consumption every 15 minutes by
voltage level, production by technology, billed consumption by municipality,
parish or postal code, self-consumption, energy communities and more) and
fetches their records, filtered on the server, as typed
[pandas](https://pandas.pydata.org/) or polars DataFrames, with CSV, Excel,
Parquet and JSON export, CSV updates, an opt-in on-disk cache and a
[python-fire](https://github.com/google/python-fire) command line. No API key
is required.

```python
from eredes import EREDESClient

with EREDESClient() as client:
    client.datasets("consumption")
    client.records("national-consumption", start="2026-12-01", end="2026-12-07")
```

The import name is `eredes`; the distribution is `eredes-api`.

```{toctree}
:maxdepth: 2
:caption: Guide

installation
usage
```

```{toctree}
:maxdepth: 2
:caption: Reference

api
changelog
```
