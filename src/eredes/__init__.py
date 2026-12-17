"""A typed Python wrapper for the E-REDES open data portal (Opendatasoft API)."""

from __future__ import annotations

# Re-export the public surface so callers can do `from eredes import EREDESClient`
# without reaching into the submodules.
from eredes.client import (
    DEFAULT_LOOKBACK_DAYS,
    DEFAULT_MAX_RECORDS,
    PORTAL,
    RATE_LIMIT,
    EREDESClient,
)
from eredes.datasets import SHORTCUTS, Shortcut, resolve
from eredes.exceptions import (
    BlockedError,
    DatasetNotFoundError,
    EREDESError,
    EREDESHTTPError,
    QuotaExceededError,
)
from eredes.models import DatasetInfo, Field

# Keep in sync with [project.version] in pyproject.toml and CITATION.cff.
__version__ = "0.1.0"

# __all__ defines the supported API and what `from eredes import *` exposes.
__all__ = [
    "DEFAULT_LOOKBACK_DAYS",
    "DEFAULT_MAX_RECORDS",
    "PORTAL",
    "RATE_LIMIT",
    "SHORTCUTS",
    "BlockedError",
    "DatasetInfo",
    "DatasetNotFoundError",
    "EREDESClient",
    "EREDESError",
    "EREDESHTTPError",
    "Field",
    "QuotaExceededError",
    "Shortcut",
    "__version__",
    "resolve",
]
