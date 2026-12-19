"""Store short, attributed candidates. Only the archive can close an editorial period."""

from datetime import UTC, datetime
from hashlib import sha256
from itertools import batched
from typing import TypedDict
from urllib.parse import unquote_plus, urlsplit, urlunsplit

from sqlalchemy import Engine, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from common.archived_edition import Edition, PublicationState
from common.news import Item, Mention, Source, SourceTopic

from . import NewsError
from .readers import Entry


def instant(value: datetime) -> datetime:
    if value.utcoffset() is None:
        raise NewsError("Include a UTC offset or Z in each timestamp.")
    return value.astimezone(UTC)


def period_start(db: Engine) -> datetime | None:
    with Session(db) as session:
        return session.scalar(
            select(func.max(Edition.period_end)).where(
                Edition.state == PublicationState.READY, Edition.corrects.is_(None)
            )
        )


def _canonical(url: str) -> str:
    parts = urlsplit(url)
    host = parts.netloc.lower()
    host = host.removesuffix(":443" if parts.scheme == "https" else ":80")
    # Keep the original escaping, order and repeated keys of meaningful query parameters.
    params = []
    for pair in parts.query.split("&"):
        key = unquote_plus(pair.partition("=")[0]).lower()
        if pair and not key.startswith("utm_") and key not in {"fbclid", "gclid", "msclkid"}:
            params.append(pair)
    return urlunsplit((parts.scheme, host, parts.path or "/", "&".join(params), ""))


def save(session: Session, key: str, entries: list[Entry], now: datetime) -> tuple[int, int]:
    """Deduplicate both within a listing and across simultaneous source transactions."""
    unique: dict[str, tuple[str, Entry]] = {}
    for entry in entries:
        address = _canonical(entry.url)
        identity = sha256(address.encode()).hexdigest()
        unique.setdefault(identity, (address, entry))
    added = mentions = 0
    for batch in batched(sorted(unique), 500, strict=False):
        rows = [
            dict(
                identity=ident,
                url=unique[ident][0],
                title=unique[ident][1].title,
                summary=unique[ident][1].summary,
                received_at=now,
            )
            for ident in batch
        ]
        created = session.scalars(
            insert(Item)
            .values(rows)
            .on_conflict_do_nothing(index_elements=[Item.identity])
            .returning(Item.id)
        ).all()
        added += len(created)
        ids: dict[str, int] = {}
        saved = (
            select(Item.identity, Item.id, Item.summary == "")
            .where(Item.identity.in_(batch))
            .order_by(Item.identity)
        )
        for identity, item_id, empty in session.execute(saved):
            ids[identity] = item_id
            # The original publisher may arrive after a headline-only aggregator.
            if empty and (summary := unique[identity][1].summary):
                session.execute(
                    update(Item)
                    .where(Item.id == item_id, Item.summary == "")
                    .values(summary=summary)
                )
        evidence = [
            dict(
                source_key=key,
                item_id=ids[ident],
                url=unique[ident][1].citation or unique[ident][1].url,
                title=unique[ident][1].title,
                published_at=unique[ident][1].published_at,
                received_at=now,
            )
            for ident in batch
        ]
        mentions += len(
            session.scalars(
                insert(Mention)
                .values(evidence)
                .on_conflict_do_nothing(index_elements=[Mention.source_key, Mention.item_id])
                .returning(Mention.item_id)
            ).all()
        )
    return added, mentions


class Candidate(TypedDict):
    id: int
    url: str
    title: str
    summary: str
    event_at: str | None
    received_at: str
    sources: list[dict[str, str | None]]


def list_items(
    db: Engine,
    *,
    since: datetime | None = None,
    until: datetime | None = None,
    by: str = "published",
    source: str | None = None,
    topic: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[Candidate]:
    """Use the earliest known publication, falling back to first receipt only if undated."""
    if not 1 <= limit <= 500 or offset < 0:
        raise NewsError("Use a limit of 1 to 500 and a non-negative offset.")
    if since is not None:
        since = instant(since)
    if until is not None:
        until = instant(until)
        if since is not None and since >= until:
            raise NewsError("Expected since before until.")
    if by not in {"published", "received"}:
        raise NewsError("Choose published or received.")
    effective = (
        func.coalesce(func.min(Mention.published_at), Item.received_at)
        if by == "published"
        else Item.received_at
    )
    query = select(Item.id, effective.label("stamp")).join(Mention).group_by(Item.id)
    if source is not None or topic is not None:
        matching = select(Mention.item_id)
        if source is not None:
            matching = matching.where(Mention.source_key == source)
        if topic is not None:
            matching = matching.join(
                SourceTopic, SourceTopic.source_key == Mention.source_key
            ).where(SourceTopic.topic_key == topic)
        query = query.where(Item.id.in_(matching))
    if since is not None:
        query = query.having(effective >= since)
    if until is not None:
        query = query.having(effective < until)
    # Limit items before joining their sources so that pagination never loses citations.
    page = query.order_by(effective.desc(), Item.id.desc()).limit(limit).offset(offset).subquery()
    stmt = (
        select(Item, Mention, Source.name)
        .join(page, page.c.id == Item.id)
        .join(Mention, Item.id == Mention.item_id)
        .join(Source, Source.key == Mention.source_key)
        .order_by(page.c.stamp.desc(), Item.id.desc(), Source.key)
    )
    result: dict[int, Candidate] = {}
    with Session(db) as session:
        for item, ref, name in session.execute(stmt):
            if item.id not in result:
                result[item.id] = Candidate(
                    id=item.id,
                    url=item.url,
                    title=item.title,
                    summary=item.summary,
                    event_at=instant(item.event_at).isoformat() if item.event_at else None,
                    received_at=instant(item.received_at).isoformat(),
                    sources=[],
                )
            result[item.id]["sources"].append(
                {
                    "key": ref.source_key,
                    "name": name,
                    "url": ref.url,
                    "title": ref.title,
                    "published_at": instant(ref.published_at).isoformat()
                    if ref.published_at
                    else None,
                    "received_at": instant(ref.received_at).isoformat(),
                }
            )
    return list(result.values())
