"""Official Python client for the Scrapier ``reddit-post-search`` endpoint.

Search Reddit posts across all subreddits by keyword.

Searches Reddit's posts for a keyword and walks the results with the
score, the comment count, the flair and the body text.

Rows here are flatter and more complete than
``scrapier-reddit-subreddit-search`` returns -- no hydration step, no
nesting.

::

    from scrapier_reddit_post_search import RedditPostSearch

    client = RedditPostSearch(api_key="sk_live_...")   # or $SCRAPIER_API_KEY

    for post in client.iter_post_search("programming",
                                        time_filter="all",
                                        sort_by="top",
                                        max_items=100):
        # "comments" is a count, not a list
        print(post["score"], post["comments"],
              post["subreddit"], post["title"][:50])

This endpoint has no bulk-job form on the server, so there is no
``bulk()`` method here.

:class:`AsyncRedditPostSearch` is the same surface, awaited.

One package per endpoint: this one wraps ``reddit-post-search`` and
nothing else. See the README for the other Scrapier endpoint packages.

Create a key at https://app.scrapier.io/dashboard/api-keys.
"""
from ._endpoints import ENDPOINT, ITEMS_KEY, SLUG
from ._http import DEFAULT_BASE_URL, ENV_API_KEY, ENV_BASE_URL
from ._version import __version__
from .async_client import AsyncRedditPostSearch
from .client import RedditPostSearch
from .errors import (
    APIError,
    AuthenticationError,
    BadRequestError,
    ConfigurationError,
    InsufficientCreditsError,
    JobFailedError,
    NotFoundError,
    RateLimitError,
    ScrapeTimeoutError,
    ScrapierError,
    ServerError,
    ServiceUnavailableError,
    TransportError,
)
from .models import Page

__all__ = [
    "__version__",
    "RedditPostSearch",
    "AsyncRedditPostSearch",
    "Page",
    "ScrapierError",
    "ConfigurationError",
    "TransportError",
    "APIError",
    "BadRequestError",
    "AuthenticationError",
    "InsufficientCreditsError",
    "NotFoundError",
    "RateLimitError",
    "ServiceUnavailableError",
    "ScrapeTimeoutError",
    "ServerError",
    "JobFailedError",
    "DEFAULT_BASE_URL",
    "ENV_API_KEY",
    "ENV_BASE_URL",
    "ENDPOINT",
    "SLUG",
    "ITEMS_KEY",
]
