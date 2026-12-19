"""Turn fixed public listings into short source records. Decoders never make requests."""

import io
import json
import re
import time
from calendar import timegm
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urljoin, urlsplit

import feedparser  # type: ignore[import-untyped]
from bs4 import BeautifulSoup, Tag

from . import NewsError


@dataclass(frozen=True)
class Entry:
    url: str
    title: str
    published_at: datetime | None = None
    summary: str = ""
    citation: str | None = None


def _text(value: str, limit: int) -> str:
    return " ".join(value.replace("\x00", " ").split())[:limit]


def _plain(value: str) -> str:
    if "<" not in value:
        return value
    return BeautifulSoup(value[:16000], "html.parser").get_text(" ", strip=True)


def _date(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        instant = datetime.fromisoformat(value)
    except ValueError:
        for fmt in ("%b %d, %Y", "%B %d, %Y"):
            try:
                return datetime.strptime(value, fmt).replace(tzinfo=UTC)
            except ValueError:
                continue
        return None
    if instant.tzinfo is None:
        return instant.replace(tzinfo=UTC)
    return instant.astimezone(UTC)


def _feed(raw: bytes, base: str) -> list[Entry]:
    if b"<!entity" in raw.lower():
        raise NewsError("unsafe_xml")
    headers = {"content-location": base, "content-type": "application/xml"}
    doc = feedparser.parse(io.BytesIO(raw), response_headers=headers)
    if not doc.version.startswith(("rss", "atom")) or doc.bozo:
        raise NewsError("invalid_feed")
    rows = []
    for item in doc.entries:
        dt: time.struct_time | None = item.get("published_parsed") or item.get("updated_parsed")
        instant = datetime.fromtimestamp(timegm(dt), UTC) if dt else None
        link = item.get("link", "")
        if not link:
            continue
        rows.append(
            Entry(
                urljoin(base, link),
                _plain(item.get("title", "")),
                instant,
                _plain(item.get("summary", "")),
            )
        )
    if doc.entries and not rows:
        raise NewsError("missing_links")
    return rows


def _paper(row: dict[str, Any]) -> Entry:
    paper = row["paper"]
    code = paper["id"]
    if not re.fullmatch(r"\d{4}\.\d{4,5}(?:v\d+)?", code):
        raise NewsError("invalid_paper_id")
    return Entry(
        "https://arxiv.org/abs/" + code,
        paper["title"],
        _date(paper.get("publishedAt") or row.get("publishedAt")),
        paper.get("summary") or "",
        "https://huggingface.co/papers/" + code,
    )


def _api(kind: str, raw: bytes) -> list[Entry]:
    data = json.loads(raw)
    if kind == "hn":
        data = data["hits"]
    if not isinstance(data, list):
        raise NewsError("invalid_listing")
    rows = []
    for row in data:
        if kind == "hf-daily":
            rows.append(_paper(row))
        elif kind == "hf-models":
            if not row.get("private"):
                rows.append(
                    Entry(
                        "https://huggingface.co/" + row["id"],
                        row["id"],
                        _date(row.get("createdAt")),
                        row.get("pipeline_tag") or "",
                    )
                )
        else:
            thread = str(row.get("objectID", ""))
            citation = (
                "https://news.ycombinator.com/item?id=" + thread
                if re.fullmatch("[0-9]{1,20}", thread)
                else None
            )
            url = row.get("url") or citation
            if not url:
                raise NewsError("missing_links")
            rows.append(Entry(url, row["title"], _date(row.get("created_at")), citation=citation))
    return rows


def _listing_date(link: Tag) -> datetime | None:
    # Anthropic puts the date in the enclosing tile. Meta uses a sibling below the title.
    parent = link.find_parent(["li", "article"])
    if parent and (stamp := parent.find("time")):
        return _date(str(stamp.get("datetime") or stamp.get_text(strip=True)))
    for container in list(link.parents)[:2]:
        texts = container.stripped_strings
        dates = [s for s in texts if re.fullmatch(r"[A-Z][a-z]+ \d{1,2}, \d{4}", s)]
        if len(dates) == 1:
            return _date(dates[0])
    return None


def _page(kind: str, raw: bytes, base: str) -> list[Entry]:
    html = BeautifulSoup(raw.decode("utf-8"), "html.parser")
    if kind == "hf-trending":
        for node in html.select("[data-props]"):
            props = str(node["data-props"])
            if "dailyPapers" in props:
                data = json.loads(props)
                if isinstance(data, dict) and isinstance(data.get("dailyPapers"), list):
                    return [_paper(row) for row in data["dailyPapers"]]
        raise NewsError("missing_paper_list")
    rows = []
    if kind == "github":
        for tile in html.select("article.Box-row"):
            anchor = tile.select_one("h2 a[href]")
            if anchor is None:
                continue
            path = str(anchor["href"])
            if re.fullmatch(r"/[\w.-]+/[\w.-]+", path):
                summary = tile.find("p")
                rows.append(
                    Entry(
                        urljoin(base, path),
                        path[1:],
                        summary=summary.get_text(" ", strip=True) if summary else "",
                    )
                )
    else:
        prefix = "/news/" if kind == "anthropic" else "/blog/"
        for a in html.select("a[href]"):
            target = urljoin(base, str(a["href"]))
            parsed = urlsplit(target)
            if parsed.hostname != urlsplit(base).hostname or not re.fullmatch(
                prefix + r"[\w-]+/?", parsed.path
            ):
                continue
            label = a.select_one("h2,h3,h4")
            if kind == "anthropic" and label is None:
                continue
            title = (label or a).get_text(" ", strip=True)
            if title and title.casefold() not in ("featured", "read more", "learn more"):
                intro = a.find("p")
                rows.append(
                    Entry(
                        target,
                        title,
                        _listing_date(a),
                        intro.get_text(" ", strip=True) if intro else "",
                    )
                )
    if not rows:
        raise NewsError("missing_article_list")
    return rows


def _clean(row: Entry) -> Entry | None:
    if not isinstance(row.url, str) or not isinstance(row.title, str):
        return None
    if len(row.url) > 4096 or re.search(r"[\s\\\x00-\x1f\x7f]", row.url):
        return None
    try:
        url = urlsplit(row.url)
        if (
            url.scheme not in {"https", "http"}
            or not url.hostname
            or url.username is not None
            or url.port == 0
        ):
            return None
    except ValueError:
        return None
    title = _text(row.title, 512)
    summary = _text(row.summary, 1600)
    # JSON can contain isolated UTF-16 surrogates which cannot be stored in PostgreSQL.
    if not title or re.search(r"[\ud800-\udfff]", row.url + title + summary):
        return None
    return Entry(row.url, title, row.published_at, summary, row.citation)


def decode(kind: str, raw: bytes, base: str) -> list[Entry]:
    """Fail closed on a changed site or corrupted response, not on an empty RSS channel."""
    try:
        if kind == "feed":
            rows = _feed(raw, base)
        elif kind in ("hf-daily", "hf-models", "hn"):
            rows = _api(kind, raw)
        elif kind in ("github", "hf-trending", "anthropic", "meta"):
            rows = _page(kind, raw, base)
        else:
            raise NewsError("unsupported_source")
        result: dict[str, Entry] = {}
        for row in rows:
            if entry := _clean(row):
                result.setdefault(entry.url, entry)
        if rows and not result:
            raise NewsError("no_valid_items")
        return list(result.values())
    except (
        ValueError,
        TypeError,
        KeyError,
        AttributeError,
        OverflowError,
        RecursionError,
    ) as error:
        raise NewsError("invalid_response") from error
