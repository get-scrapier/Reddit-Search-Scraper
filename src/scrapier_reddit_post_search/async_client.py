"""Asynchronous client for ``reddit-post-search``.

A mirror of :mod:`scrapier_reddit_post_search.client`: same method
names, same arguments, same return shapes, awaited. The two send
byte-identical payloads because both build them through
:mod:`scrapier_reddit_post_search._params`, and a test asserts the two
surfaces stay in step.
"""
from __future__ import annotations

import asyncio
from typing import Any, AsyncIterator, Dict, List, Optional, Sequence

import httpx

from . import _endpoints as ep
from . import _http
from . import _params as p
from .models import Page
from .client import _UNLOCKED

__all__ = ["AsyncRedditPostSearch"]


class AsyncRedditPostSearch:
    """Search Reddit posts across all subreddits by keyword.

    Searches Reddit's posts for a keyword and walks the results with the
    score, the comment count, the flair and the body text.

    Rows here are flatter and more complete than
    ``scrapier-reddit-subreddit-search`` returns -- no hydration step, no
    nesting.

    Every call is authenticated with your Scrapier API key, sent in the
    ``X-API-Key`` header. The key is read from the ``api_key`` argument
    or, failing that, the ``SCRAPIER_API_KEY`` environment variable.

    ::

        async with AsyncRedditPostSearch() as client:
            for post in await client.iter_post_search("programming",
                                                time_filter="all",
                                                sort_by="top",
                                                max_items=100):
                # "comments" is a count, not a list
                print(post["score"], post["comments"],
                      post["subreddit"], post["title"][:50])

    Worth knowing before you parse the output:

    * **``comments`` is a number, not the comments.** It is the comment count;
      iterating it will not do what you expect. For the actual comments use
      ``scrapier-reddit-comments`` with the post's URL.

    * **``time_filter`` defaults to ``year``.** A search without it silently
      excludes anything older, which matters when you are looking for a
      historical discussion.

    * **``sort_by`` defaults to ``comments``**, not relevance or score -- so
      the default results are the most-discussed rather than the best-matching.

    * **``locked`` and ``archived`` matter for sentiment work**: a locked
      thread stopped accepting comments, and Reddit archives old posts, so
      neither will have grown since.

    * **This endpoint has no bulk-job form** -- no Celery task behind it -- so
      there is no ``bulk()`` method here.

    Args:
        api_key: Your Scrapier key. Defaults to ``$SCRAPIER_API_KEY``.
        base_url: API root. Defaults to ``$SCRAPIER_BASE_URL`` or
            ``https://proxy.scrapier.io``.
        timeout: Per-request read timeout in seconds. The server allows
            itself 90s for this endpoint.
        max_retries: Retries for 429/503/5xx and transport failures, with
            jittered backoff that honours ``Retry-After``.
        http_client: An ``httpx.AsyncClient`` to reuse.
            When given, the caller owns closing it; otherwise this client
            manages its own.

    Raises:
        ConfigurationError: No API key was found.
    """

    def __init__(
        self,
        api_key: Optional[str] = None,
        *,
        base_url: Optional[str] = None,
        timeout: float = 150.0,
        max_retries: int = 3,
        http_client: Optional[httpx.AsyncClient] = None,
    ) -> None:
        self._config = _http.Config.build(api_key, base_url, timeout, max_retries)
        self._owns_client = http_client is None
        self._client = http_client or httpx.AsyncClient(
            timeout=self._config.http_timeout()
        )

    # ── lifecycle ─────────────────────────────────────────────────────────
    @property
    def base_url(self) -> str:
        return self._config.base_url

    async def aclose(self) -> None:
        """Close the underlying connection pool, if this client owns it."""
        if self._owns_client:
            await self._client.aclose()

    async def __aenter__(self) -> "AsyncRedditPostSearch":
        return self

    async def __aexit__(self, *exc_info: Any) -> None:
        await self.aclose()

    def __repr__(self) -> str:  # pragma: no cover - cosmetic
        return f"<AsyncRedditPostSearch base_url={self._config.base_url!r}>"

    # ── transport ─────────────────────────────────────────────────────────
    async def _send(self, endpoint: str, request: Dict[str, Any]) -> Dict[str, Any]:
        """Send one request, retrying what is worth retrying."""
        headers = dict(self._config.headers())
        headers.update(request.pop("headers", None) or {})
        attempt = 0
        while True:
            response: Optional[httpx.Response] = None
            try:
                response = await self._client.request(
                    headers=headers, timeout=self._config.http_timeout(), **request
                )
            except httpx.HTTPError as exc:
                if not _http.should_retry(None, attempt, self._config.max_retries):
                    raise _http.wrap_transport_error(exc, endpoint) from exc
            else:
                if not _http.should_retry(response, attempt, self._config.max_retries):
                    return _http.raise_for_response(response, endpoint)
            await asyncio.sleep(_http.backoff_delay(attempt, response))
            attempt += 1

    # ── account ───────────────────────────────────────────────────────────
    async def account(self) -> Dict[str, Any]:
        """Who your Scrapier key belongs to, and what it has left. Free."""
        return await self._send("me", _http.account_request(self._config))

    async def credits(self) -> Optional[int]:
        """Credit balance on this key, or ``None`` if the API did not report one."""
        return ((await self.account()).get("credits") or {}).get("balance")

    # ── generic access ────────────────────────────────────────────────────
    async def fetch(
        self,
        params: Optional[Dict[str, Any]] = None,
        *,
        method: str = "POST",
    ) -> Page:
        """Call the endpoint with a raw payload and return one :class:`Page`."""
        body = await self._send(
            ep.SLUG, _http.v2_request(self._config, ep.SLUG, params or {}, method)
        )
        return _http.to_page(body, ep.SLUG, ep.ITEMS_KEY)

    async def _page(
        self, params: Dict[str, Any], method: str, items_key: Optional[str] = None
    ) -> Page:
        body = await self._send(
            ep.SLUG, _http.v2_request(self._config, ep.SLUG, params, method)
        )
        return _http.to_page(body, ep.SLUG, items_key or ep.ITEMS_KEY)

    async def _walk(
        self,
        params: Dict[str, Any],
        *,
        max_items: Optional[int],
        max_pages: Optional[int],
        method: str,
        items_key: Optional[str] = None,
        carry: Sequence[str] = (),
    ) -> AsyncIterator[Dict[str, Any]]:
        """Yield rows across pages until the cursor runs out."""
        if max_items is not None and max_items <= 0:
            return
        keep = tuple(_UNLOCKED) + tuple(carry)
        carried = {k: params[k] for k in keep if params.get(k) is not None}
        taken, pages, seen_cursors = 0, 0, set()
        while True:
            page = await self._page(params, method, items_key)
            pages += 1
            rows, hit_limit = _http.truncate(page.items, max_items, taken)
            for row in rows:
                yield row
            taken += len(rows)
            if hit_limit or not page.has_more:
                return
            if max_pages is not None and pages >= max_pages:
                return
            cursor = page.next_cursor
            if cursor in seen_cursors:
                return
            seen_cursors.add(cursor)
            params = dict(carried, cursor=cursor)

    @staticmethod
    async def _collect(rows: AsyncIterator[Dict[str, Any]]) -> List[Dict[str, Any]]:
        return [row async for row in rows]

    async def post_search_page(
        self,
        query: Optional[str] = None,
        *,
        sort_by: Optional[str] = None,
        time_filter: Optional[str] = None,
        subreddit: Optional[str] = None,
        page_size: Optional[int] = None,
        cursor: Optional[str] = None,
        use_proxy: Optional[bool] = None,
        raw_data: Optional[bool] = None,
        method: str = "POST",
    ) -> Page:
        """One page from ``reddit-post-search`` - 25 rows, envelope included.

        The envelope is on :class:`Page`, so you can hold the cursor
        yourself and resume later.

        Args:
            query: The search terms. Required unless ``cursor`` is given.
            sort_by: How to order the matches. Defaults to ``comments``,
                    which surfaces discussion rather than upvotes.
            time_filter: The window to search. Defaults to ``year``, so
                    recent results unless you widen it.
            subreddit: Limit the search to one subreddit. Omit it to search
                    all of Reddit.
            page_size: Posts per request, 1 to 100. Defaults to 25.
            cursor: ``next_cursor`` from the previous page.
        """
        p.require(query, cursor, "post_search_page")
        return await self._page(
            p.build(
                query,
                sort_by,
                time_filter,
                subreddit,
                page_size,
                cursor,
                use_proxy,
                raw_data,
            ),
            method,
        )

    def iter_post_search(
        self,
        query: Any,
        *,
        sort_by: Optional[str] = None,
        time_filter: Optional[str] = None,
        subreddit: Optional[str] = None,
        page_size: Optional[int] = None,
        max_items: Optional[int] = None,
        max_pages: Optional[int] = None,
        use_proxy: Optional[bool] = None,
        method: str = "POST",
    ) -> AsyncIterator[Dict[str, Any]]:
        """Walk ``reddit-post-search``, yielding one row at a time.

        Streaming, so you can stop early and stop paying. Bound it with
        ``max_items`` or ``max_pages``: every page is a billable
        request.

        Args:
            query: The search terms.
            sort_by: How to order the matches. Defaults to ``comments``,
                    which surfaces discussion rather than upvotes.
            time_filter: The window to search. Defaults to ``year``, so
                    recent results unless you widen it.
            subreddit: Limit the search to one subreddit. Omit it to search
                    all of Reddit.
            page_size: Posts per request, 1 to 100. Defaults to 25.
            max_items: Stop after this many rows. Each page is a billable
                request, so this is the main control on what a walk costs.
            max_pages: Stop after this many requests.
        """
        return self._walk(
            p.build(query, sort_by, time_filter, subreddit, page_size, None, use_proxy),
            max_items=max_items,
            max_pages=max_pages,
            method=method,
        )

    async def post_search(
        self,
        query: Any,
        **kwargs: Any,
    ) -> List[Dict[str, Any]]:
        """:meth:`iter_post_search` collected into a list."""
        return await self._collect(self.iter_post_search(query, **kwargs))
