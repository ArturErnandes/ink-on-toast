from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from xml.sax.saxutils import escape

import pytest
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from common.archived_edition import Edition, PublicationState
from common.news import Source
from news import NewsError, registry
from news.web import Page

NOW = datetime(2026, 12, 19, 11, tzinfo=UTC)
START = NOW - timedelta(days=1)


def feed(url: str, *items: tuple[str, datetime | None], etag: str | None = None) -> Page:
    body = "<rss version='2.0'><channel><title>Local</title>"
    for link, stamp in items:
        body += f"<item><link>{escape(link)}</link><title>Example</title>"
        if stamp is not None:
            body += f"<pubDate>{format_datetime(stamp)}</pubDate>"
        body += "<description>Short text</description></item>"
    return Page((body + "</channel></rss>").encode(), url, etag)


def register(db: Engine, *keys: str) -> None:
    registry.add_topic(db, "ai", "AI")
    for key in keys:
        registry.add_feed(db, key, key.title(), f"https://{key}.example.org/feed", ["ai"])


def test_same_link_keeps_both_sources_and_distinct_query_ids(db: Engine) -> None:
    from news.collect import collect, list_items

    register(db, "alpha", "beta")
    a = "https://BLOG.example.org/story?id=1&utm_medium=test#top"
    b = "https://blog.example.org/story?id=1"

    def get(url: str, **kwargs: object) -> Page:
        if "alpha" in url:
            return feed(url, (a, START), (b, START), (b + "0", START))
        return feed(url, (b, START + timedelta(hours=2)))

    results = collect(db, since=START, now=NOW, fetch=get)
    assert [(r["added"], r["mentions"]) for r in results] == [(2, 2), (0, 1)]
    assert all(
        r["added"] == r["mentions"] == 0
        for r in collect(db, since=START, now=NOW + timedelta(hours=1), fetch=get)
    )
    assert len(list_items(db)) == 2
    item = next(row for row in list_items(db) if row["url"] == b)
    assert item["summary"] == "Short text"
    assert item["event_at"] is None
    assert item["received_at"] == NOW.isoformat()
    assert [(s["key"], s["url"], s["published_at"]) for s in item["sources"]] == [
        ("alpha", a, START.isoformat()),
        ("beta", b, (START + timedelta(hours=2)).isoformat()),
    ]
    assert len(list_items(db, limit=1)) == 1


def test_dates_are_half_open_and_missing_date_is_explicit(db: Engine) -> None:
    from news.collect import collect, list_items

    register(db, "news")

    def get(url: str, **kwargs: object) -> Page:
        return feed(
            url,
            (url + "/old", START - timedelta(seconds=1)),
            (url + "/start", START),
            (url + "/future", NOW),
            (url + "/undated", None),
            etag='"v1"',
        )

    with pytest.raises(NewsError, match="since"):
        collect(db, now=NOW, fetch=get)
    with pytest.raises(NewsError):
        collect(db, since=START.replace(tzinfo=None), now=NOW, fetch=get)
    with pytest.raises(NewsError):
        list_items(db, since=NOW, until=START)
    (result,) = collect(db, since=START, now=NOW, fetch=get)
    assert result["added"] == 2 and not result["possible_gap"]
    (dated,) = list_items(db, since=START, until=NOW)
    assert dated["url"].endswith("/start")
    (undated,) = list_items(db, since=NOW)
    assert undated["sources"][0]["published_at"] is None
    assert undated["received_at"] == NOW.isoformat()
    # Do not lock future-dated items behind a 304 response.
    with Session(db) as session:
        assert session.scalars(select(Source.etag)).one() is None


def test_failures_and_conditional_reads_are_per_source(db: Engine) -> None:
    from news.collect import collect, list_items

    register(db, "bad", "ok")

    def get(url: str, **kwargs: object) -> Page:
        return feed(url, (url + "/x", START), etag='"v1"')

    collect(db, since=START, now=NOW, fetch=get)
    second = NOW + timedelta(minutes=30)

    def repeat(url: str, **kwargs: object) -> Page:
        assert kwargs["etag"] == '"v1"'
        if "bad" in url:
            return Page(b"<html>upstream error</html>", url)
        return Page(b"", url, '"v1"', unchanged=True)

    bad, ok = collect(db, now=second, fetch=repeat)
    assert bad["status"] == "failed" and bad["error"] == "invalid_feed"
    assert ok["status"] == "unchanged"
    failed, good = registry.sources(db)
    assert failed["last_success_at"] == NOW.isoformat()
    assert failed["last_attempt_at"] == good["last_success_at"] == second.isoformat()

    def recover(url: str, **kwargs: object) -> Page:
        return feed(url, (url + "/new", NOW + timedelta(minutes=1)))

    (report,) = collect(db, now=second + timedelta(minutes=1), keys=["bad"], fetch=recover)
    assert report["possible_gap"] and report["added"] == 1
    assert registry.sources(db, "bad")[0]["last_error"] is None
    assert len(list_items(db)) == 3


def test_disabled_topics_telegram_and_unknown_sources_never_contacted(db: Engine) -> None:
    from news.collect import collect

    register(db, "inactive", "excluded", "active")
    registry.add_topic(db, "it", "IT")
    registry.add_source(db, registry.channel("offline", "it"))
    registry.edit_source(db, "active", topics=["ai", "it"])
    registry.edit_source(db, "excluded", enabled=False, topics=["it"])
    registry.edit_topic(db, "ai", enabled=False)
    calls = []

    def get(url: str, **kwargs: object) -> Page:
        calls.append(url)
        return feed(url)

    with pytest.raises(NewsError):
        collect(db, since=START, now=NOW, keys=["active", "none"], fetch=get)
    results = collect(db, since=START, now=NOW, fetch=get)
    assert calls == ["https://active.example.org/feed"]
    assert {r["key"] for r in results if r["status"] == "skipped"} == {
        "inactive",
        "excluded",
        "tg-offline",
    }


def test_previous_regular_ready_controls_window_not_delivery_or_correction(db: Engine) -> None:
    from news.collect import collect, list_items

    register(db, "feed")
    with Session(db) as session, session.begin():
        for n, status, corrects in [
            (1, PublicationState.READY, None),
            (2, PublicationState.READY, 1),
            (3, PublicationState.FAILED, None),
        ]:
            row = Edition(
                number=n,
                date=NOW.date(),
                format="weekly",
                state=status,
                source_sha256=str(n) * 64,
                corrects=corrects,
            )
            if status == PublicationState.READY:
                row.pdf_sha256 = str(n + 5) * 64
                row.pages = 1
            end = START + timedelta(hours=n - 1)
            row.set_period(end - timedelta(hours=2), end)
            session.add(row)
            session.flush()

    def get(url: str, **kwargs: object) -> Page:
        return feed(url, (url + "/old", START - timedelta(seconds=1)), (url + "/current", START))

    (report,) = collect(db, now=NOW, fetch=get)
    assert report["since"] == START.isoformat() and report["added"] == 1
    assert list_items(db)[0]["url"].endswith("/current")
    with Session(db) as session:
        assert list(session.scalars(select(Edition.number).order_by(Edition.number))) == [1, 2, 3]


def test_source_changed_during_read_discards_stale_result(db: Engine) -> None:
    from news.collect import collect, list_items

    register(db, "feed")

    def get(url: str, **kwargs: object) -> Page:
        registry.edit_source(db, "feed", url="https://replacement.example.org/rss")
        return feed(url, (url + "/x", START))

    (report,) = collect(db, since=START, now=NOW, fetch=get)
    assert report["status"] == "skipped"
    assert registry.sources(db)[0]["last_success_at"] is None
    assert not list_items(db)


def test_retry_first_failed_scan_and_late_entries_before_first_edition(db: Engine) -> None:
    from news.collect import collect, list_items

    register(db, "broken", "healthy")

    def first(url: str, **kwargs: object) -> Page:
        if "broken" in url:
            raise NewsError("timeout")
        return feed(url)

    collect(db, since=START, now=NOW, fetch=first)
    assert registry.sources(db, "broken")[0]["last_success_at"] is None

    def recovered(url: str, **kwargs: object) -> Page:
        return feed(url, (url + "/late", START + timedelta(hours=2)))

    results = collect(db, now=NOW + timedelta(minutes=5), fetch=recovered)
    assert [r["added"] for r in results] == [1, 1]
    assert len(list_items(db)) == 2
    assert registry.sources(db)[0]["possible_gap"] is True
    assert registry.sources(db)[0]["last_error"] is None


def test_new_source_needing_initial_date_does_not_block_the_rest(db: Engine) -> None:
    from news.collect import collect

    register(db, "working")

    def get(url: str, **kwargs: object) -> Page:
        return feed(url)

    collect(db, since=START, now=NOW, fetch=get)
    registry.add_feed(db, "added", "Added", "https://added.example.org/", ["ai"])
    new, ok = collect(db, now=NOW + timedelta(hours=1), fetch=get)
    assert new["error"] == "missing_since" and ok["status"] == "ok"


def test_list_by_source_or_topic_keeps_all_attribution_and_stable_pages(db: Engine) -> None:
    from news.collect import collect, list_items

    register(db, "feed", "wire")
    registry.add_topic(db, "other", "Other")
    registry.edit_source(db, "wire", topics=["other"])

    def get(url: str, **kwargs: object) -> Page:
        items = [("https://lab.example.org/shared", START)]
        if "wire" in url:
            items.append(("https://lab.example.org/other", START))
        return feed(url, *items)

    collect(db, since=START, now=NOW, fetch=get)
    (selected,) = list_items(db, topic="ai")
    assert len(selected["sources"]) == 2
    assert list_items(db, source="feed") == [selected]
    assert list_items(db, source="feed", topic="other") == []
    assert list_items(db, limit=1) + list_items(db, limit=1, offset=1) == list_items(db)
