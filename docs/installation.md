# Installation

Requires Python 3.12 or newer.

```bash
uv add git+https://github.com/hmorao95/eredes-api
# or
pip install git+https://github.com/hmorao95/eredes-api
```

To work on the package itself, clone it and let uv create the environment:

```bash
git clone https://github.com/hmorao95/eredes-api.git
cd eredes-api
uv sync
uv run eredes datasets consumption
```

## Optional extras

`as_polars=True` needs [polars](https://pola.rs/), an optional extra:

```bash
uv add "eredes-api[polars] @ git+https://github.com/hmorao95/eredes-api"
# or
pip install "eredes-api[polars] @ git+https://github.com/hmorao95/eredes-api"
```

`pyarrow` (Parquet export) is a regular dependency; Excel export uses
`openpyxl`, which comes with `wrapkit`.

## No API key

The E-REDES portal is public: no key or other secret is needed, for live use
or for the test suite.

## Building these docs

```bash
uv run --group docs sphinx-build docs docs/_build/html
```

Then open `docs/_build/html/index.html`.
