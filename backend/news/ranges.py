"""Fetch complete date windows from the two public APIs that support them."""

import json
from collections.abc import Callable
from datetime import datetime, timedelta
from math import ceil, floor
from urllib.parse import urlencode

from . import NewsError
from .readers import Entry, decode
from .web import Page

type Fetch = Callable[..., Page]


def _stories(base: str, start: datetime, end: datetime, fetch: Fetch) -> list[Entry]:
    # A full Algolia page can still have nbPages=1 when nbHits exceeds the search cap.
    windows = [(floor(start.timestamp()), ceil(end.timestamp()))]
    results = []
    requests = 0
    while windows:
        lower, upper = windows.pop()
        requests += 1
        if requests > 127:
            raise NewsError("range_too_large")
        params = urlencode(
            {"hitsPerPage": 1000, "numericFilters": f"created_at_i>={lower},created_at_i<{upper}"}
        )
        page = fetch(f"{base}&{params}")
        try:
            data = json.loads(page.body)
            total = data["nbHits"]
            if not isinstance(total, int) or not isinstance(data["hits"], list):
                raise NewsError("invalid_listing")
        except (ValueError, TypeError, KeyError) as exc:
            raise NewsError("invalid_listing") from exc
        if total > len(data["hits"]):
            if upper - lower <= 1:
                raise NewsError("truncated_listing")
            middle = (lower + upper) // 2
            windows.extend([(middle, upper), (lower, middle)])
        else:
            results.extend(decode("hn", page.body, page.url))
    return [row for row in results if row.published_at is None or start <= row.published_at < end]


def read_range(kind: str, base: str, start: datetime, end: datetime, fetch: Fetch) -> list[Entry]:
    if end - start > timedelta(days=31):
        raise NewsError("range_too_large")
    if kind == "hn":
        return _stories(base, start, end, fetch)
    # A daily selection can contain earlier work. Do not invent new publication dates.
    day = start.date()
    last = (end - timedelta(microseconds=1)).date()
    papers = []
    while day <= last:
        page = fetch(f"{base}?date={day.isoformat()}")
        papers.extend(decode("hf-daily", page.body, page.url))
        day += timedelta(days=1)
    return papers
