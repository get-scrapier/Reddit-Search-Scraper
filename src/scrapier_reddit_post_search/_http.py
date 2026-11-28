"""Transport plumbing shared by the sync and async clients.

Everything that does not need to know whether it is awaiting lives here, so
the two clients differ only in their ``send`` call. That includes API-key
resolution, request shaping, the retry policy and the error mapping.
"""
from __future__ import annotations

import os
import random
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

import httpx

from ._version import __dist_name__, __version__
from .errors import APIError, ConfigurationError, TransportError, error_for_status
from .models import Page

__all__ = ["Config", "DEFAULT_BASE_URL", "ENV_API_KEY", "ENV_BASE_URL"]

DEFAULT_BASE_URL = "https://proxy.scrapier.io"
ENV_API_KEY = "SCRAPIER_API_KEY"
ENV_BASE_URL = "SCRAPIER_BASE_URL"

# The API answers 503 with a Retry-After when every scrape slot is taken, and
# 429 when a key's bucket is empty. Both clear on their own, so they are
# retried; anything else in the 4xx range is the caller's mistake and is
# raised straight away. A 402 relayed from the scraped site is transient too,
# but a 402 about your own balance is not — see should_retry.
RETRY_STATUSES = frozenset({402, 429, 500, 502, 503, 504})
_MAX_BACKOFF = 30.0


def _user_agent() -> str:
    return f"{__dist_name__}/{__version__} (+https://pypi.org/project/{__dist_name__}/)"


@dataclass
class Config:
    """Resolved client settings."""

    api_key: str
    base_url: str
    timeout: float
    max_retries: int

    @classmethod
    def build(
        cls,
        api_key: Optional[str],
        base_url: Optional[str],
        timeout: float,
        max_retries: int,
    ) -> "Config":
        key = (api_key or os.environ.get(ENV_API_KEY) or "").strip()
        if not key:
            raise ConfigurationError(
                "A Scrapier API key is required. Pass api_key=... or set the "
                f"{ENV_API_KEY} environment variable. Create one at "
                "https://app.scrapier.io/dashboard/api-keys."
            )
        url = (base_url or os.environ.get(ENV_BASE_URL) or DEFAULT_BASE_URL).rstrip("/")
        if max_retries < 0:
            raise ConfigurationError("max_retries must be >= 0")
        if timeout <= 0:
            raise ConfigurationError("timeout must be > 0")
        return cls(
            api_key=key,
            base_url=url,
            timeout=float(timeout),
            max_retries=int(max_retries),
        )

    def headers(self) -> Dict[str, str]:
        # The key goes in a header and nowhere else: the API refuses to read it
        # from the query string or body so it cannot leak into access logs.
        return {
            "X-API-Key": self.api_key,
            "Accept": "application/json",
            "User-Agent": _user_agent(),
        }

    def http_timeout(self) -> httpx.Timeout:
        """Read budget of ``timeout``, with a short connect.

        Server-side endpoint timeouts run to 90s on v2 and 300s on v1, so the
        read budget is the caller's ``timeout`` while connect stays short — a
        dead host should fail fast rather than burn the whole budget.
        """
        return httpx.Timeout(self.timeout, connect=min(10.0, self.timeout))


def clean_params(params: Dict[str, Any]) -> Dict[str, Any]:
    """Drop empties, reject server-reserved keys, and JSON-ify booleans.

    ``None`` and empty strings are removed so a caller can pass every keyword
    through without branching on which ones they actually set. Keys starting
    with ``_`` are the server's own namespace (``_proxy_url`` and friends) and
    are rejected rather than silently dropped, because sending one means the
    caller expected it to do something.
    """
    out: Dict[str, Any] = {}
    for key, value in params.items():
        if key.startswith("_"):
            raise ConfigurationError(
                f"Parameter {key!r} is reserved by the API and cannot be set by a client."
            )
        if value is None or value == "":
            continue
        if isinstance(value, bool):
            out[key] = "true" if value else "false"
        elif isinstance(value, (list, tuple)):
            out[key] = list(value)
        else:
            out[key] = value
    return out


def v2_request(cfg: Config, slug: str, params: Dict[str, Any], method: str) -> Dict[str, Any]:
    """Keyword arguments for ``httpx.Client.request`` against a v2 endpoint."""
    url = f"{cfg.base_url}/api/v2/{slug}/"
    payload = clean_params(params)
    if method.upper() == "GET":
        # Cursors are opaque and can run to a couple of kilobytes, so POST is
        # the default; GET stays available for proxies that need a plain URL.
        return {"method": "GET", "url": url, "params": payload}
    return {"method": "POST", "url": url, "json": payload}


def v1_request(
    cfg: Config, slug: str, params: Dict[str, Any], idempotency_key: Optional[str]
) -> Dict[str, Any]:
    """Keyword arguments for submitting a v1 bulk job.

    Always POST: only a JSON body can carry the arrays that make a job fan out
    across inputs, and only POST lifts v1's GET-mode single-input cap.
    """
    headers = {}
    if idempotency_key:
        headers["Idempotency-Key"] = idempotency_key
    return {
        "method": "POST",
        "url": f"{cfg.base_url}/api/v1/{slug}/",
        "json": clean_params(params),
        "headers": headers or None,
    }


def job_request(cfg: Config, job_id: str) -> Dict[str, Any]:
    """Keyword arguments for polling a job."""
    return {"method": "GET", "url": f"{cfg.base_url}/api/v1/jobs/{job_id}/"}


def account_request(cfg: Config) -> Dict[str, Any]:
    """Keyword arguments for the free ``/me`` account lookup."""
    return {"method": "GET", "url": f"{cfg.base_url}/api/v2/me"}


def _body(response: httpx.Response) -> Dict[str, Any]:
    try:
        parsed = response.json()
    except ValueError:
        return {}
    return parsed if isinstance(parsed, dict) else {"data": parsed}


def retry_after(response: httpx.Response) -> Optional[float]:
    raw = response.headers.get("Retry-After")
    if not raw:
        return None
    try:
        return max(0.0, float(raw))
    except ValueError:
        return None


def should_retry(response: Optional[httpx.Response], attempt: int, max_retries: int) -> bool:
    """Whether to make attempt ``attempt + 1``.

    ``response is None`` means the request never got an answer (DNS, TLS,
    socket, read timeout), which is always worth one more try.
    """
    if attempt >= max_retries:
        return False
    if response is None:
        return True
    if response.status_code == 402 and "balance" in _body(response):
        return False  # out of credits: waiting changes nothing
    return response.status_code in RETRY_STATUSES


def backoff_delay(attempt: int, response: Optional[httpx.Response]) -> float:
    """Seconds to wait before attempt ``attempt + 1``.

    A server-sent ``Retry-After`` always wins; otherwise exponential backoff
    with full jitter, so a fleet of workers that all hit the limit together do
    not come back in lockstep.
    """
    if response is not None:
        hinted = retry_after(response)
        if hinted is not None:
            return min(hinted, _MAX_BACKOFF)
    return min(_MAX_BACKOFF, (2 ** attempt) * 0.5 * (0.5 + random.random()))


def raise_for_response(response: httpx.Response, endpoint: str) -> Dict[str, Any]:
    """Return the response body, or raise the matching :class:`APIError`."""
    body = _body(response)
    if response.is_success or response.status_code == 202:
        if body.get("success") is False:
            # A 2xx with success=false should not happen, but a proxy or a
            # future server change could produce one; it is an error either way.
            raise APIError(
                str(body.get("error") or "The API reported a failure."),
                status_code=response.status_code,
                endpoint=endpoint,
                body=body,
            )
        return body
    raise error_for_status(
        response.status_code,
        message=str(
            body.get("error") or body.get("detail") or response.reason_phrase or "Request failed."
        ),
        endpoint=endpoint,
        body=body,
        retry_after=retry_after(response),
        request_id=response.headers.get("X-Request-Id"),
    )


def wrap_transport_error(exc: Exception, endpoint: str) -> TransportError:
    return TransportError(f"{endpoint}: could not reach the Scrapier API ({exc}).")


def to_page(body: Dict[str, Any], slug: str, items_key: str) -> Page:
    """Turn a v2 response envelope into a :class:`Page`."""
    data = body.get("data")
    if not isinstance(data, dict):
        data = {"data": data} if data is not None else {}
    raw = data.get("raw_responses")
    # An endpoint's key holds either the row list or, for lookups, one object.
    # A dotted key digs into the envelope: a couple of endpoints nest their
    # rows a level down (``data.items``) rather than putting them beside the
    # cursor, and walking the path here keeps every client's paging identical.
    value: Any = data
    for part in items_key.split("."):
        value = value.get(part) if isinstance(value, dict) else None
    # Most endpoints page by cursor; a few page by number and report
    # `next_page` instead. Reading both here keeps `has_more` honest either way.
    next_page = data.get("next_page")
    return Page(
        items=value if isinstance(value, list) else [],
        next_cursor=data.get("next_cursor") or None,
        endpoint=slug,
        data=data,
        raw_responses=raw if isinstance(raw, list) else None,
        item=value if isinstance(value, dict) else None,
        next_page=next_page if isinstance(next_page, int) else None,
    )


def normalize_inputs(value: Any) -> Optional[List[str]]:
    """Accept a single value or a sequence for v1's array-shaped inputs."""
    if value is None:
        return None
    if isinstance(value, (list, tuple, set)):
        return [str(v) for v in value if v is not None and str(v) != ""]
    return [str(value)]


def truncate(items: List[Any], limit: Optional[int], taken: int) -> Tuple[List[Any], bool]:
    """Trim ``items`` so no more than ``limit`` rows are yielded in total.

    Returns the rows to yield and whether the limit is now reached.
    """
    if limit is None:
        return items, False
    remaining = limit - taken
    if remaining <= 0:
        return [], True
    if len(items) >= remaining:
        return items[:remaining], True
    return items, False
