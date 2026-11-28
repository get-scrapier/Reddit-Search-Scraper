"""Exception hierarchy mapped onto the Scrapier API's HTTP contract.

Every error response from the API has the shape::

    {"success": false, "error": "<human readable message>"}

so each exception carries that message plus the status code and the parsed
body, when there was one.
"""
from __future__ import annotations

from typing import Any, Dict, Optional

__all__ = [
    "ScrapierError",
    "ConfigurationError",
    "APIError",
    "BadRequestError",
    "AuthenticationError",
    "InsufficientCreditsError",
    "NotFoundError",
    "RateLimitError",
    "ServiceUnavailableError",
    "ScrapeTimeoutError",
    "ServerError",
    "TransportError",
    "JobFailedError",
]


class ScrapierError(Exception):
    """Base class for everything this library raises."""


class ConfigurationError(ScrapierError):
    """The client was constructed wrong (e.g. no API key)."""


class TransportError(ScrapierError):
    """The request never produced an HTTP response (DNS, TLS, socket, read timeout)."""


class APIError(ScrapierError):
    """The API answered with a non-2xx status."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int,
        endpoint: Optional[str] = None,
        body: Optional[Dict[str, Any]] = None,
        retry_after: Optional[float] = None,
        request_id: Optional[str] = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.endpoint = endpoint
        self.body = body or {}
        self.retry_after = retry_after
        self.request_id = request_id

    def __str__(self) -> str:  # pragma: no cover - cosmetic
        parts = [f"HTTP {self.status_code}"]
        if self.endpoint:
            parts.append(self.endpoint)
        return f"[{' '.join(parts)}] {self.message}"


class BadRequestError(APIError):
    """400 — invalid or missing parameters. Retrying will not help."""


class AuthenticationError(APIError):
    """401 — the ``X-API-Key`` header is missing or wrong."""


class InsufficientCreditsError(APIError):
    """402 — the account is out of credits.

    ``balance`` and ``required`` come straight from the API when it sent them.
    Top up at https://app.scrapier.io/dashboard/billing. Retrying will not
    help, so this one is never retried.
    """

    @property
    def balance(self) -> Optional[int]:
        return self.body.get("balance")

    @property
    def required(self) -> Optional[int]:
        return self.body.get("required")


class NotFoundError(APIError):
    """404 — unknown endpoint, or a job that expired / belongs to someone else."""


class RateLimitError(APIError):
    """429 — the key's rate limit is used up. ``retry_after`` is in seconds."""


class ServiceUnavailableError(APIError):
    """503 — every scrape slot is taken, or the job queue is down. Safe to retry."""


class ScrapeTimeoutError(APIError):
    """504 — the scrape exceeded the endpoint's server-side timeout.

    For cursor endpoints the previous ``next_cursor`` is still valid, so a
    retry resumes rather than restarts.
    """


class ServerError(APIError):
    """500 and other 5xx responses."""


class JobFailedError(ScrapierError):
    """A v1 bulk job reached a terminal ``failed`` state."""

    def __init__(self, message: str, *, job: Optional[Dict[str, Any]] = None) -> None:
        super().__init__(message)
        self.job = job or {}
        self.errors = list(self.job.get("errors") or [])


_BY_STATUS = {
    400: BadRequestError,
    401: AuthenticationError,
    403: AuthenticationError,
    404: NotFoundError,
    # 402 is the account's own balance only when the API says so; otherwise it
    # was relayed from the site being scraped and is a plain upstream error.
    402: InsufficientCreditsError,
    429: RateLimitError,
    503: ServiceUnavailableError,
    504: ScrapeTimeoutError,
}


def error_for_status(status_code: int, **kwargs: Any) -> APIError:
    """Build the most specific :class:`APIError` subclass for ``status_code``."""
    cls = _BY_STATUS.get(status_code)
    if status_code == 402 and "balance" not in (kwargs.get("body") or {}):
        cls = APIError  # relayed from the scraped site, not a billing problem
    if cls is None:
        cls = ServerError if status_code >= 500 else APIError
    return cls(status_code=status_code, **kwargs)
