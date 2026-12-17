"""Exception types raised by the :mod:`eredes` package."""

from __future__ import annotations


class EREDESError(Exception):
    """Base class for all errors raised by this package."""


class EREDESHTTPError(EREDESError):
    """Raised when the portal answers with an error status (400 or more)."""

    def __init__(self, status_code: int, url: str, message: str = "") -> None:
        """Store the request's context alongside the readable message.

        Args:
            status_code: HTTP status code returned by the portal.
            url: The URL that failed, without its query.
            message: The portal's explanation, if it gave one (for a bad
                ``where`` clause it names the clause and the position).
        """
        # Kept as attributes so callers can branch on them without parsing
        # the formatted message.
        self.status_code = status_code
        self.url = url
        self.detail = message
        detail = f": {message}" if message else ""
        super().__init__(f"E-REDES request to {url} failed [{status_code}]{detail}")


class QuotaExceededError(EREDESHTTPError):
    """Raised when the portal refuses requests as over quota (HTTP 429).

    The portal gives an anonymous caller 5000 API calls a day, counted per IP
    address and reset at midnight UTC (its ``X-RateLimit-*`` headers). The
    client counts its own requests too and stops before the quota is used up
    (wrapkit's ``QuotaExhausted``); this error means the portal's count ran
    out first, for example because other programs share the address.
    """


class DatasetNotFoundError(EREDESError):
    """Raised when a dataset id is unknown to the portal."""

    def __init__(self, dataset_id: str) -> None:
        """Record the missing dataset id.

        Args:
            dataset_id: The dataset id the portal did not find.
        """
        self.dataset_id = dataset_id
        super().__init__(
            f"Unknown E-REDES dataset: {dataset_id} "
            "(list the datasets with `eredes datasets`)"
        )


class BlockedError(EREDESError):
    """Raised when the portal answers with a web page instead of data.

    That is what a bot challenge, a maintenance page or a firewall block looks
    like. The client does not try to get past it.
    """
