import json
from datetime import UTC, datetime
from html import escape

import pytest

from news import NewsError

ROOT = "https://lab.example/news/"
TIME = datetime(2026, 12, 18, 9, tzinfo=UTC)


def test_rss_preserves_dates_and_treats_markup_as_data() -> None:
    from news.readers import decode

    xml = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
    <item><title>Опыты &amp; факты</title><link>https://lab.example/p</link>
    <description><![CDATA[<p>Описание</p><script>send()</script>]]></description>
    <pubDate>Fri, 18 Dec 2026 12:00:00 +0300</pubDate></item>
    <item><title>Empty</title></item>
    <item><title>Unsafe</title><link>javascript:alert(1)</link></item>
    </channel></rss>"""
    rows = decode("feed", xml.encode(), ROOT)
    assert len(rows) == 1
    assert (rows[0].title, rows[0].summary, rows[0].published_at) == (
        "Опыты & факты",
        "Описание",
        TIME,
    )


def test_atom_uses_original_publication_and_resolves_relative_urls() -> None:
    from news.readers import decode

    xml = b"""<feed xmlns="http://www.w3.org/2005/Atom"><entry>
    <title>Research</title><link rel="alternate" href="paper"/>
    <published>2026-12-18T09:00:00Z</published><updated>2026-12-19T08:00:00Z</updated>
    </entry></feed>"""
    (item,) = decode("feed", xml, ROOT)
    assert item.url == "https://lab.example/news/paper" and item.published_at == TIME
    assert decode("feed", b'<rss version="2.0"><channel></channel></rss>', ROOT) == []


@pytest.mark.parametrize(
    ("kind", "blob"),
    [
        ("feed", b"<html><title>Access denied</title></html>"),
        ("feed", b"<rss><channel>"),
        ("feed", b'<!DOCTYPE rss [<!ENTITY ext SYSTEM "file:///etc/passwd">]><rss/>'),
        ("hf-daily", b'{"error":"unavailable"}'),
        ("hf-models", b"[{}]"),
        ("hn", b"{}"),
        ("github", b"<html>blocked</html>"),
        ("anthropic", b"<html>blocked</html>"),
        ("meta", b"<html>blocked</html>"),
        ("hf-trending", b"<html>blocked</html>"),
    ],
)
def test_failed_response_never_looks_like_a_successful_empty_page(kind: str, blob: bytes) -> None:
    from news.readers import decode

    with pytest.raises(NewsError):
        decode(kind, blob, ROOT)


def test_daily_and_trending_use_paper_and_not_generated_summary() -> None:
    from news.readers import decode

    papers = [
        {
            "paper": {
                "id": "2612.00001",
                "title": "Study",
                "summary": "Author abstract",
                "ai_summary": "Generated",
                "publishedAt": "2026-12-18T09:00:00Z",
            }
        }
    ]
    props = escape(json.dumps({"dailyPapers": papers}))
    daily = decode("hf-daily", json.dumps(papers).encode(), ROOT)
    trending = decode("hf-trending", f'<div data-props="{props}"></div>'.encode(), ROOT)
    assert daily == trending
    assert daily[0].url == "https://arxiv.org/abs/2612.00001"
    assert daily[0].published_at == TIME and daily[0].summary == "Author abstract"


def test_models_and_hn_keep_public_original_links() -> None:
    from news.readers import decode

    models = [
        {"id": "lab/Test", "createdAt": "2026-12-18T09:00:00Z"},
        {"id": "lab/Hidden", "private": True},
    ]
    (model,) = decode("hf-models", json.dumps(models).encode(), ROOT)
    assert model.url == "https://huggingface.co/lab/Test" and model.published_at == TIME
    items = {
        "hits": [
            {
                "title": "Study",
                "url": "https://lab.example/1",
                "created_at": "2026-12-18T09:00:00Z",
            },
            {"title": "Discussion", "objectID": "29"},
        ]
    }
    news = decode("hn", json.dumps(items).encode(), ROOT)
    assert news[0].url == "https://lab.example/1" and news[0].published_at == TIME
    assert news[1].url == "https://news.ycombinator.com/item?id=29"


def test_html_lists_ignore_navigation_and_dont_invent_dates() -> None:
    from news.readers import decode

    html = b"""<article class='Box-row'><a href='/login'>Login</a>
    <h2><a href='/lab/repo'>lab / repo</a></h2><p>Fast tool</p></article>"""
    (repo,) = decode("github", html, "https://github.com/trending?since=daily")
    assert repo.url == "https://github.com/lab/repo"
    assert repo.summary == "Fast tool" and repo.published_at is None
    news = b"""<article><header><a href="/news/announcements">All</a>
    <time>Dec 18, 2026</time></header><a href="/news/lab-1"><h2>New Lab</h2>
    <p>Details</p></a></article>"""
    (row,) = decode("anthropic", news, ROOT)
    assert row.url == "https://lab.example/news/lab-1"
    assert row.title == "New Lab" and row.published_at == TIME.replace(hour=0)
    meta = b"""<a href="/blog/banner/">Learn More</a>
    <div><a href="/blog/item-1/">FEATURED</a><div>
    <a href="/blog/item-1/">Another paper</a></div><div>December 18, 2026</div></div>"""
    (row,) = decode("meta", meta, ROOT)
    assert row.title == "Another paper" and row.published_at == TIME.replace(hour=0)


def test_one_bad_public_listing_cannot_poison_the_batch_or_store_url_passwords() -> None:
    from news.readers import decode

    records = [
        {"title": "Valid", "url": "https://example.org/valid"},
        {"title": "Password", "url": "https://:secret@example.org/private"},
        {"title": "Bad port", "url": "https://example.org:99999/invalid"},
        {"title": "Bad address", "url": "https://[broken"},
        {"title": "\ud800", "url": "https://example.org/item"},
        {"title": "Broken", "url": "https://example.org/\udfff"},
    ]
    rows = decode("hn", json.dumps({"hits": records}).encode(), ROOT)
    assert [row.title for row in rows] == ["Valid"]
