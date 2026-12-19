import json
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import pytest
from sqlalchemy import Engine

from news import NewsError, registry
from news.registry import SourceSpec
from news.web import Page

END = datetime(2026, 12, 18, 12, tzinfo=UTC)
START = END - timedelta(days=1)


def source(db: Engine, kind: str) -> None:
    registry.add_topic(db, "tech", "Tech")
    url = "https://example.org/list" + ("?tags=story" if kind == "hn" else "")
    registry.add_source(db, SourceSpec("listing", kind, url, ("tech",), kind))


def test_daily_papers_keep_original_dates_even_if_highlighted_later(db: Engine) -> None:
    from news.collect import collect, list_items

    source(db, "hf-daily")
    dates = []

    def get(url: str, **kwargs: object) -> Page:
        date = parse_qs(urlsplit(url).query)["date"][0]
        dates.append(date)
        row = {
            "paper": {"id": "2612.00025", "title": "A paper", "publishedAt": "2026-12-11T07:05:00Z"}
        }
        return Page(json.dumps([row]).encode(), url)

    (report,) = collect(db, now=END, since=START, fetch=get)
    assert dates == ["2026-12-17", "2026-12-18"]
    assert report["added"] == 1 and not report["possible_gap"]
    assert list_items(db, since=START) == []
    (item,) = list_items(db, since=START, by="received")
    assert item["sources"][0]["published_at"] == "2026-12-11T07:05:00+00:00"
    assert item["url"] == "https://arxiv.org/abs/2612.00025"
    assert item["sources"][0]["url"] == "https://huggingface.co/papers/2612.00025"


def test_discussion_and_publisher_share_an_item_and_keep_both_links(db: Engine) -> None:
    from news.collect import collect, list_items

    source(db, "hn")
    registry.add_feed(db, "publisher", "Publisher", "https://lab.example.org/rss", ["tech"])

    def get(url: str, **kwargs: object) -> Page:
        if "numericFilters" in url:
            story = {
                "title": "News",
                "url": "https://lab.example.org/one",
                "objectID": "123",
                "created_at": START.isoformat(),
            }
            return Page(json.dumps({"nbHits": 1, "hits": [story]}).encode(), url)
        return Page(
            b"<rss version='2.0'><channel><item><title>News</title>"
            b"<link>https://lab.example.org/one</link><description>Details</description>"
            b"</item></channel></rss>",
            url,
        )

    first, second = collect(db, since=START, now=END, fetch=get)
    assert [first["added"], second["added"]] == [1, 0]
    (item,) = list_items(db)
    assert item["url"] == "https://lab.example.org/one"
    assert item["summary"] == "Details"
    assert [s["url"] for s in item["sources"]] == [
        "https://news.ycombinator.com/item?id=123",
        item["url"],
    ]


@pytest.mark.parametrize("fail", [False, True])
def test_hn_splits_overflow_and_never_commits_half_a_window(db: Engine, fail: bool) -> None:
    from news.collect import collect, list_items

    source(db, "hn")
    ranges: list[tuple[int, int]] = []

    def get(url: str, **kwargs: object) -> Page:
        query = parse_qs(urlsplit(url).query)
        assert query["tags"] == ["story"]
        lower, upper = query["numericFilters"][0].split(",")
        start = int(lower.removeprefix("created_at_i>="))
        end = int(upper.removeprefix("created_at_i<"))
        ranges.append((start, end))
        if len(ranges) == 3 and fail:
            raise NewsError("timeout")
        stamp = datetime.fromtimestamp(start, UTC).isoformat()
        data = {
            "nbHits": 2 if len(ranges) == 1 else 1,
            "hits": [{"title": "Story", "objectID": str(start), "created_at": stamp}],
        }
        return Page(json.dumps(data).encode(), url)

    (report,) = collect(db, since=START, now=END, fetch=get)
    low, high = int(START.timestamp()), int(END.timestamp())
    middle = (low + high) // 2
    assert ranges == [(low, high), (low, middle), (middle, high)]
    if fail:
        assert report["error"] == "timeout"
        assert registry.sources(db)[0]["last_success_at"] is None
        assert not list_items(db)
    else:
        assert report["added"] == 2 and not report["possible_gap"]
        assert len(list_items(db)) == 2


def test_range_budget_reports_incomplete_without_changing_checkpoint(db: Engine) -> None:
    from news.collect import collect

    source(db, "hf-daily")

    def get(url: str, **kwargs: object) -> Page:
        pytest.fail("Unbounded historical fetch")

    (report,) = collect(db, since=START - timedelta(days=365), now=END, fetch=get)
    assert report["error"] == "range_too_large"
    assert registry.sources(db)[0]["last_success_at"] is None
