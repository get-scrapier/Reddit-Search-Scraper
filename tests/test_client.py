"""Tests against a mocked API, so nothing here spends a credit."""
from __future__ import annotations

import inspect
import json

import httpx
import pytest
import respx

from scrapier_reddit_post_search import (
    AsyncRedditPostSearch,
    AuthenticationError,
    RedditPostSearch,
    ConfigurationError,
    InsufficientCreditsError,
    Page,
    RateLimitError,
)

BASE = "https://api.example.test"
URL = f"{BASE}/api/v2/reddit-post-search/"
V1 = f"{BASE}/api/v1/reddit-post-search/"
POLL = f"{BASE}/api/v1/jobs/job-1/"
INPUT = "test-input"
ARGS = (INPUT,)


def client(**kwargs) -> RedditPostSearch:
    kwargs.setdefault("max_retries", 0)
    return RedditPostSearch("test-key", base_url=BASE, **kwargs)


def ok(data: dict) -> httpx.Response:
    return httpx.Response(200, json={"success": True, "data": data})


def rows(n: int, cursor=None, **envelope) -> httpx.Response:
    body = {"posts": [{"position": i, "id": f"row{i}"} for i in range(n)]}
    body["next_cursor"] = cursor
    body.update(envelope)
    return ok(body)


# ── configuration ─────────────────────────────────────────────────────────
def test_api_key_is_required(monkeypatch):
    monkeypatch.delenv("SCRAPIER_API_KEY", raising=False)
    with pytest.raises(ConfigurationError, match="API key is required"):
        RedditPostSearch()


def test_default_base_url_is_the_customer_gateway():
    from scrapier_reddit_post_search import DEFAULT_BASE_URL

    assert DEFAULT_BASE_URL == "https://proxy.scrapier.io"
    assert RedditPostSearch("k").base_url == "https://proxy.scrapier.io"


def test_reserved_parameters_are_rejected():
    with pytest.raises(ConfigurationError, match="reserved"):
        client().fetch({"_proxy_url": "http://evil"})


def test_the_package_names_its_one_endpoint():
    from scrapier_reddit_post_search import ITEMS_KEY, SLUG

    assert SLUG == "reddit-post-search"
    assert ITEMS_KEY == "posts"


@respx.mock
def test_key_is_sent_as_a_header_only():
    route = respx.post(URL).mock(return_value=rows(1))
    client().post_search_page(*ARGS)
    request = route.calls.last.request
    assert request.headers["x-api-key"] == "test-key"
    assert "test-key" not in str(request.url)
    assert "api_key" not in json.loads(request.content)


# ── the sync and async surfaces must stay in step ─────────────────────────
def test_async_client_mirrors_every_sync_method():
    public = lambda cls: {m for m in dir(cls) if not m.startswith("_")}
    assert public(RedditPostSearch) - public(AsyncRedditPostSearch) == {"close"}
    assert public(AsyncRedditPostSearch) - public(RedditPostSearch) == {"aclose"}


def test_every_shared_method_takes_the_same_arguments_in_both_clients():
    public = lambda cls: {m for m in dir(cls) if not m.startswith("_")}
    mismatched = []
    for name in sorted(public(RedditPostSearch) & public(AsyncRedditPostSearch)):
        sync_attr, async_attr = getattr(RedditPostSearch, name), getattr(AsyncRedditPostSearch, name)
        if not callable(sync_attr):
            continue
        try:
            a = list(inspect.signature(sync_attr).parameters)
            b = list(inspect.signature(async_attr).parameters)
        except (TypeError, ValueError):  # pragma: no cover - properties
            continue
        if a != b:
            mismatched.append(name)
    assert mismatched == []


def test_there_is_no_bulk_form_for_this_endpoint():
    # Sync-only on the server: no Celery task behind it.
    assert not hasattr(client(), "bulk")
    assert not hasattr(client(), "job")


# ── the endpoint ──────────────────────────────────────────────────────────
@respx.mock
def test_the_rows_key_is_read_from_the_envelope():
    respx.post(URL).mock(return_value=rows(3))
    page = client().post_search_page(*ARGS)
    assert isinstance(page, Page)
    assert len(page) == 3 and page.items[0]["id"] == "row0"


@respx.mock
def test_the_input_reaches_the_wire_under_its_own_name():
    route = respx.post(URL).mock(return_value=rows(1))
    client().post_search_page(*ARGS)
    assert json.loads(route.calls.last.request.content) == {
        "queries": INPUT,
    }


def test_a_call_without_an_input_raises_before_spending_a_request():
    with pytest.raises(Exception, match="needs"):
        client().post_search_page()


@respx.mock
def test_every_option_reaches_the_wire_under_its_wire_name():
    route = respx.post(URL).mock(return_value=rows(1))
    client().post_search_page(
        INPUT,
        sort_by="sort_by-value",
        time_filter="time_filter-value",
        subreddit="subreddit-value",
        page_size=7,
    )
    assert json.loads(route.calls.last.request.content) == {
        "queries": INPUT,
        "sort_by": "sort_by-value",
        "time_filter": "time_filter-value",
        "subreddit": "subreddit-value",
        "page_size": 7,
    }


# ── pagination mechanics ──────────────────────────────────────────────────
@respx.mock
def test_walk_sends_only_the_cursor_and_unlocked_options_on_later_pages():
    route = respx.post(URL).mock(side_effect=[rows(2, "cur-1"), rows(1)])
    client().post_search(*ARGS, use_proxy=True)
    first, second = (json.loads(call.request.content)
                     for call in route.calls)
    assert first["queries"] == INPUT
    # The input and every filter are locked into the cursor.
    assert second == {"cursor": "cur-1", "use_proxy": "true"}


@respx.mock
def test_max_items_truncates_mid_page():
    route = respx.post(URL).mock(return_value=rows(20, "cur-1"))
    assert len(client().post_search(*ARGS, max_items=5)) == 5
    assert route.call_count == 1  # stopped without buying another page


@respx.mock
def test_max_pages_caps_the_number_of_requests():
    route = respx.post(URL).mock(
        side_effect=[rows(2, f"cur-{i}") for i in range(5)]
    )
    assert len(client().post_search(*ARGS, max_pages=3)) == 6
    assert route.call_count == 3


@respx.mock
def test_a_repeated_cursor_does_not_loop_forever():
    route = respx.post(URL).mock(return_value=rows(1, "same"))
    assert len(client().post_search(*ARGS)) == 2
    assert route.call_count == 2


@respx.mock
def test_max_items_of_zero_buys_nothing():
    route = respx.post(URL).mock(return_value=rows(5))
    assert client().post_search(*ARGS, max_items=0) == []
    assert route.call_count == 0


@respx.mock
def test_raw_data_exposes_upstream_payloads_and_no_rows():
    respx.post(URL).mock(
        return_value=ok({"next_cursor": None,
                         "raw_responses": [{"label": "upstream", "status": 200}]})
    )
    page = client().post_search_page(*ARGS, raw_data=True)
    assert len(page) == 0 and page.raw_responses[0]["label"] == "upstream"


@respx.mock
def test_get_mode_sends_a_query_string():
    route = respx.get(URL).mock(return_value=rows(1))
    client().post_search_page(*ARGS, method="GET")
    assert "queries=" in str(route.calls.last.request.url)


# ── errors ────────────────────────────────────────────────────────────────
@respx.mock
def test_401_becomes_authentication_error():
    respx.post(URL).mock(
        return_value=httpx.Response(401, json={"success": False,
                                               "error": "Invalid key."})
    )
    with pytest.raises(AuthenticationError) as caught:
        client().post_search_page(*ARGS)
    assert caught.value.status_code == 401


@respx.mock
def test_429_carries_retry_after():
    respx.post(URL).mock(
        return_value=httpx.Response(429, headers={"Retry-After": "12"},
                                    json={"success": False, "error": "slow down"})
    )
    with pytest.raises(RateLimitError) as caught:
        client().post_search_page(*ARGS)
    assert caught.value.retry_after == 12.0


@respx.mock
def test_402_about_the_balance_is_not_retried():
    route = respx.post(URL).mock(
        return_value=httpx.Response(402, json={"error": "Out of credits",
                                               "balance": 0, "required": 1})
    )
    with pytest.raises(InsufficientCreditsError) as caught:
        RedditPostSearch("k", base_url=BASE, max_retries=3).post_search_page(*ARGS)
    assert caught.value.balance == 0 and caught.value.required == 1
    assert route.call_count == 1


@respx.mock
def test_a_non_json_5xx_body_still_becomes_a_typed_error():
    # A gateway error page is HTML, not JSON. It must not break parsing.
    respx.post(URL).mock(
        return_value=httpx.Response(
            502, headers={"content-type": "text/html"},
            text="<!DOCTYPE html><html><body>Bad gateway</body></html>",
        )
    )
    from scrapier_reddit_post_search import ServerError

    with pytest.raises(ServerError) as caught:
        client().post_search_page(*ARGS)
    assert caught.value.status_code == 502
    assert "<html>" not in str(caught.value)


@respx.mock
def test_retries_then_succeeds():
    route = respx.post(URL).mock(
        side_effect=[
            httpx.Response(503, headers={"Retry-After": "0"},
                           json={"success": False, "error": "busy"}),
            rows(1),
        ]
    )
    RedditPostSearch("k", base_url=BASE, max_retries=2).post_search_page(*ARGS)
    assert route.call_count == 2


@respx.mock
def test_account_and_credits():
    respx.get(f"{BASE}/api/v2/me").mock(
        return_value=httpx.Response(200, json={"plan": "Enterprise",
                                               "credits": {"balance": 1234}})
    )
    assert client().account()["plan"] == "Enterprise"
    assert client().credits() == 1234


# ── async client ──────────────────────────────────────────────────────────
@respx.mock
async def test_async_matches_the_sync_client():
    respx.post(URL).mock(side_effect=[rows(2, "cur-1"), rows(1)])
    async with AsyncRedditPostSearch("k", base_url=BASE, max_retries=0) as client_:
        assert len(await client_.post_search(*ARGS)) == 3


@respx.mock
async def test_async_iteration_yields_rows_lazily():
    respx.post(URL).mock(return_value=rows(20, "cur-1"))
    seen = []
    async with AsyncRedditPostSearch("k", base_url=BASE, max_retries=0) as client_:
        async for row in client_.iter_post_search(*ARGS, max_items=4):
            seen.append(row)
    assert len(seen) == 4


# ── command line ──────────────────────────────────────────────────────────
@respx.mock
def test_cli_prints_json(capsys, monkeypatch):
    from scrapier_reddit_post_search.cli import EXIT_OK, main

    monkeypatch.setenv("SCRAPIER_API_KEY", "k")
    monkeypatch.setenv("SCRAPIER_BASE_URL", BASE)
    respx.post(URL).mock(return_value=rows(2))

    assert main([*ARGS]) == EXIT_OK
    out = json.loads(capsys.readouterr().out)
    assert len(out) == 2


@respx.mock
def test_cli_jsonl_writes_one_object_per_line(capsys, monkeypatch):
    from scrapier_reddit_post_search.cli import EXIT_OK, main

    monkeypatch.setenv("SCRAPIER_API_KEY", "k")
    monkeypatch.setenv("SCRAPIER_BASE_URL", BASE)
    respx.post(URL).mock(return_value=rows(2))

    assert main([*ARGS, "--jsonl"]) == EXIT_OK
    lines = [l for l in capsys.readouterr().out.splitlines() if l.strip()]
    assert len(lines) == 2 and json.loads(lines[0])["id"] == "row0"


@respx.mock
def test_cli_writes_non_ascii_without_escaping(capsys, monkeypatch):
    from scrapier_reddit_post_search.cli import EXIT_OK, main

    monkeypatch.setenv("SCRAPIER_API_KEY", "k")
    monkeypatch.setenv("SCRAPIER_BASE_URL", BASE)
    respx.post(URL).mock(
        return_value=ok(dict({"posts": [{"text": "Zürich — 東京 ✨"}]}, next_cursor=None)),
    )
    assert main([*ARGS]) == EXIT_OK
    assert "Zürich" in capsys.readouterr().out


def test_cli_without_a_key_exits_usage(capsys, monkeypatch):
    from scrapier_reddit_post_search.cli import EXIT_USAGE, main

    monkeypatch.delenv("SCRAPIER_API_KEY", raising=False)
    assert main([*ARGS]) == EXIT_USAGE
    assert "api-keys" in capsys.readouterr().err


@respx.mock
def test_cli_reports_an_api_error_as_exit_3(capsys, monkeypatch):
    from scrapier_reddit_post_search.cli import EXIT_API, main

    monkeypatch.setenv("SCRAPIER_API_KEY", "k")
    monkeypatch.setenv("SCRAPIER_BASE_URL", BASE)
    respx.post(URL).mock(
        return_value=httpx.Response(400, json={"success": False,
                                               "error": "bad input"})
    )
    assert main([*ARGS]) == EXIT_API
    assert "bad input" in capsys.readouterr().err

