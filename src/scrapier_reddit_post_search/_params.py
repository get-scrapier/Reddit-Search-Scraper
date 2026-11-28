"""Request payload builders, shared by the sync and async clients.

The method signatures are duplicated between the two clients on purpose
- that is the public surface, and editors need it spelled out - but the
payload each one sends is built here exactly once, so the two can never
drift apart.

Every client-argument to wire-parameter rename lives in this module and
nowhere else:

* ``query`` -> ``queries``
"""
from __future__ import annotations

from typing import Any, Dict, Optional

from .errors import ScrapierError

__all__ = ["require", "build"]


def require(value: Any, cursor: Optional[str], method_name: str) -> None:
    """Fail early when the input is missing and there is no cursor.

    Raising beats sending a request that is certain to come back 400: a
    rejected request still costs a round trip and reads like a server
    fault.
    """
    if not value and not cursor:
        raise ScrapierError(
            f"{method_name}() needs query (or a cursor)."
        )


def build(
    query: Any = None,
    sort_by: Optional[str] = None,
    time_filter: Optional[str] = None,
    subreddit: Optional[str] = None,
    page_size: Optional[int] = None,
    cursor: Optional[str] = None,
    use_proxy: Optional[bool] = None,
    raw_data: Optional[bool] = None,
) -> Dict[str, Any]:
    """The payload for one page."""
    return {
        "queries": query,
        "sort_by": sort_by,
        "time_filter": time_filter,
        "subreddit": subreddit,
        "page_size": page_size,
        "cursor": cursor,
        "use_proxy": use_proxy,
        "raw_data": raw_data,
    }
