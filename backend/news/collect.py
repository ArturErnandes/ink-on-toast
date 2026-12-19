"""One explicit pre-edition run. Never schedule, render, publish or deliver."""

from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from typing import TypedDict

from sqlalchemy import Engine, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from common.news import Source, SourceTopic, Topic

from . import NewsError, web
from .items import instant, period_start, save
from .items import list_items as list_items
from .ranges import Fetch, read_range
from .readers import Entry, decode


class Report(TypedDict):
    key: str
    status: str
    since: str | None
    added: int
    mentions: int
    possible_gap: bool
    error: str | None


def _available(session: Session, source: Source) -> bool:
    if not source.enabled or source.kind == "telegram":
        return False
    return (
        session.scalar(
            select(SourceTopic.topic_key)
            .join(Topic)
            .where(SourceTopic.source_key == source.key, Topic.enabled)
            .limit(1)
        )
        is not None
    )


def _read(
    source: Source, start: datetime, now: datetime, fetch: Fetch, *, refresh: bool
) -> tuple[web.Page, list[Entry], bool]:
    checkpoint = source.last_success_at
    coverage = start if refresh or checkpoint is None else max(start, instant(checkpoint))
    if source.kind in ("hn", "hf-daily"):
        entries = read_range(source.kind, source.url, coverage, now, fetch)
        return web.Page(b"", source.url), entries, False
    page = fetch(
        source.url,
        etag=None if refresh else source.etag,
        modified=None if refresh else source.last_modified,
    )
    if page.unchanged:
        return page, [], bool(source.possible_gap)
    entries = decode(source.kind, page.body, page.url)
    dates = [e.published_at for e in entries if e.published_at is not None]
    # A finite snapshot may no longer reach back to the last successful read.
    gap = bool(entries) and (not dates or min(dates) > coverage)
    if dates and max(dates) >= now:
        page = web.Page(b"", page.url)
    return (
        page,
        [
            e
            for e in entries
            if e.published_at is None
            or (
                e.published_at < now
                and (e.published_at >= start or source.kind in ("hf-trending", "hf-models"))
            )
        ],
        gap,
    )


def _run(
    db: Engine, key: str, begin: datetime | None, now: datetime, fetch: Fetch, *, refresh: bool
) -> Report:
    report = Report(
        key=key, status="skipped", since=None, added=0, mentions=0, possible_gap=False, error=None
    )
    with Session(db) as session:
        source = session.get(Source, key)
        if source is None or not _available(session, source):
            return report
        # Retain the owner's first window until the archive supplies a boundary.
        # If a source was offline, recover from its own checkpoint even across editions.
        checkpoint = source.last_success_at or source.last_since
        start = begin or source.last_since or checkpoint
        if not refresh and checkpoint is not None and begin is not None:
            start = min(checkpoint, begin)
    if start is None:
        report["status"] = "failed"
        report["error"] = "missing_since"
        return report
    start = instant(start)
    if source.last_since is not None and start < source.last_since:
        refresh = True
    report["since"] = start.isoformat()
    if start >= now:
        return report
    # No open DB transaction during DNS, network I/O or parsing.
    try:
        page, entries, gap = _read(source, start, now, fetch, refresh=refresh)
    except NewsError as error:
        report["error"] = str(error)
    except Exception:
        # A malformed public response must not leak payloads or abort the remaining sources.
        report["error"] = "source_error"
    with Session(db) as session, session.begin():
        current = session.get(Source, key, with_for_update=True)
        if (
            current is None
            or current.url != source.url
            or not _available(session, current)
            or (current.last_attempt_at is not None and current.last_attempt_at > now)
        ):
            return report
        current.last_attempt_at = now
        current.last_since = start
        current.last_error = report["error"]
        if report["error"] is not None:
            report["status"] = "failed"
        else:
            report["added"], report["mentions"] = save(session, key, entries, now)
            current.last_success_at = now
            current.etag = page.etag
            current.last_modified = page.modified
            current.possible_gap = gap
            report["status"] = "unchanged" if page.unchanged else "ok"
            report["possible_gap"] = gap
    return report


def collect(
    db: Engine,
    *,
    since: datetime | None = None,
    keys: Sequence[str] = (),
    now: datetime | None = None,
    fetch: Fetch = web.fetch,
    progress: Callable[[Report], None] | None = None,
) -> list[Report]:
    now = instant(now) if now is not None else datetime.now(UTC)
    begin = instant(since) if since is not None else period_start(db)
    if begin is not None and begin >= now:
        raise NewsError("Expected since before the collection time.")
    with Session(db) as session:
        query = select(Source.key).order_by(Source.priority.desc(), Source.key)
        if keys:
            query = query.where(Source.key.in_(keys))
        selected = session.scalars(query).all()
        if keys and set(selected) != set(keys):
            raise NewsError("Unknown source.")
    reports = []
    for key in selected:
        try:
            report = _run(db, key, begin, now, fetch, refresh=since is not None)
        except SQLAlchemyError:
            report = Report(
                key=key,
                status="failed",
                since=None,
                added=0,
                mentions=0,
                possible_gap=False,
                error="storage_error",
            )
        reports.append(report)
        if progress:
            progress(report)
    attempted = [r for r in reports if r["status"] != "skipped"]
    if attempted and all(r["error"] == "missing_since" for r in attempted):
        raise NewsError("Specify --since for the first collection before a regular edition.")
    return reports
