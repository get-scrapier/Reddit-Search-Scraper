"""Lightweight result wrappers.

The API's item payloads are deep, platform-shaped dicts that change as Airbnb
changes, so they are deliberately left as plain ``dict`` rather than frozen
into dataclasses that would go stale. What *is* modelled is the envelope: the
page, its cursor, and the echoed request options.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Iterator, List, Optional

__all__ = ["Page"]


@dataclass
class Page:
    """One page of a paginated v2 endpoint.

    Most endpoints page with an opaque cursor, which locks the search options
    in on the first call. A few page by number instead — the caller asks for
    page N and resends the options each time — and those report
    :attr:`next_page` rather than :attr:`next_cursor`. :attr:`has_more` covers
    both, so walking a page does not depend on knowing which kind it is.

    Attributes:
        items: The page's rows, already pulled out of the envelope. Empty when
            the endpoint returned a single object (see :attr:`item`) or when
            ``raw_data=True`` was requested.
        item: The single object, when the endpoint's key holds one instead of
            a list. ``None`` otherwise.
        next_cursor: Token for the following page, or ``None`` on the last page
            and on page-numbered endpoints.
        next_page: The following page number, or ``None`` on the last page and
            on cursor-paginated endpoints.
        endpoint: The API slug this page came from, e.g. ``airbnb-listings``.
        data: The full ``data`` object from the response, including echoed
            request options such as ``checkin``, ``currency`` or ``page_size``.
        raw_responses: Upstream payloads, present only when the call was made
            with ``raw_data=True``.
    """

    items: List[Dict[str, Any]] = field(default_factory=list)
    next_cursor: Optional[str] = None
    endpoint: str = ""
    data: Dict[str, Any] = field(default_factory=dict)
    raw_responses: Optional[List[Dict[str, Any]]] = None
    #: The single object, for lookup endpoints whose key holds an object
    #: rather than a list. ``None`` on list-shaped endpoints.
    item: Optional[Dict[str, Any]] = None
    #: The next page number, for endpoints that page by number instead of by
    #: cursor. ``None`` on cursor-paginated endpoints and on the last page.
    next_page: Optional[int] = None

    @property
    def has_more(self) -> bool:
        """Whether another page exists, whichever way this endpoint pages."""
        return self.next_cursor is not None or self.next_page is not None

    @property
    def warning(self) -> Optional[str]:
        """A non-fatal note from the scraper, e.g. a partially enriched page."""
        return self.data.get("warning")

    def __iter__(self) -> Iterator[Dict[str, Any]]:
        return iter(self.items)

    def __len__(self) -> int:
        return len(self.items)
