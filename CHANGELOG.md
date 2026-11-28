# Changelog

All notable changes to `scrapier-reddit-post-search` are recorded here.
This project follows [Semantic
Versioning](https://semver.org/spec/v2.0.0.html).

## [0.1.0] - 2026-10-28

First release. Wraps the `reddit-post-search` endpoint.

### Added

- `RedditPostSearch` and `AsyncRedditPostSearch`, with identical surfaces.
- `post_search`, `iter_post_search` and `post_search_page`, bounded by `max_items` and `max_pages`, with a repeated-cursor guard so a server that re-serves a cursor cannot bill an endless loop.
- No `bulk()` method: this endpoint has no job form on the server.
- A typed error hierarchy under `ScrapierError`, including `InsufficientCreditsError` carrying `.balance` and `.required`, and `RateLimitError` carrying `.retry_after`. 429/503/5xx and transport failures retry with jittered backoff; 400/401/404 and a 402 about the balance do not.
- `scrapier-reddit-post-search` command-line tool, JSON-only on stdout.
- `fetch()` as an escape hatch for parameters not yet wrapped.
- `py.typed`, so type checkers see the annotations.

### Renamed parameters

The wire name is kept in `_params.py` and nowhere else:

- `query` for the wire's `queries`.

### Notes on the API

Measured against the live endpoint and documented in the README rather
than smoothed over:

- **``comments`` is a number, not the comments.** It is the comment
count; iterating it will not do what you expect. For the actual comments
use ``scrapier-reddit-comments`` with the post's URL.

- **``time_filter`` defaults to ``year``.** A search without it silently
excludes anything older, which matters when you are looking for a
historical discussion.

- **``sort_by`` defaults to ``comments``**, not relevance or score -- so
the default results are the most-discussed rather than the
best-matching.

- **``locked`` and ``archived`` matter for sentiment work**: a locked
thread stopped accepting comments, and Reddit archives old posts, so
neither will have grown since.

- **This endpoint has no bulk-job form** -- no Celery task behind it --
so there is no ``bulk()`` method here.

[0.1.0]: https://github.com/devscraper-007/scrapier-reddit-post-search/releases/tag/v0.1.0
