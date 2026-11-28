"""Reddit Search Scraper: quickstart.

    export SCRAPIER_API_KEY=sk_live_...
    python examples/quickstart.py
"""
from scrapier_reddit_post_search import RedditPostSearch

client = RedditPostSearch()  # reads SCRAPIER_API_KEY

for post in client.iter_post_search("programming",
                                    time_filter="all",
                                    sort_by="top",
                                    max_items=100):
    # "comments" is a count, not a list
    print(post["score"], post["comments"],
          post["subreddit"], post["title"][:50])
