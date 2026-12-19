"""Manage the user's topics and sources in PostgreSQL."""

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import Engine, delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from common.news import Source, SourceTopic, Topic

from . import NewsError, transaction
from .web import endpoint


@dataclass(frozen=True)
class SourceSpec:
    key: str
    name: str
    url: str
    topics: tuple[str, ...]
    kind: str = "feed"
    priority: int = 0


def _key(key: str) -> str:
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", key):
        raise NewsError("Expected a short lowercase key.")
    return key


def _name(name: str) -> str:
    if not 1 <= len(name.strip()) <= 160 or not name.isprintable():
        raise NewsError("Invalid display name.")
    return name.strip()


def _priority(n: int) -> int:
    if isinstance(n, bool) or not 0 <= n <= 100:
        raise NewsError("Priority must be between 0 and 100.")
    return n


def _feed_url(url: str) -> str:
    endpoint(url)
    if len(url.encode()) > 2048 or "#" in url:
        raise NewsError("Use a short public feed URL without a fragment.")
    return url


def channel(username: str, topic: str, priority: int = 0) -> SourceSpec:
    name = username.removeprefix("@")
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{4,31}", name):
        raise NewsError("Expected a public channel username.")
    return SourceSpec(
        "tg-" + name.lower(),
        "@" + name,
        "https://t.me/" + name.lower(),
        (_key(topic),),
        "telegram",
        _priority(priority),
    )


def _tags(session: Session, key: str, topics: Sequence[str]) -> None:
    requested = {_key(topic) for topic in topics}
    if not requested or requested != set(
        session.scalars(select(Topic.key).where(Topic.key.in_(requested)))
    ):
        raise NewsError("Select at least one registered topic.")
    session.execute(delete(SourceTopic).where(SourceTopic.source_key == key))
    session.add_all(SourceTopic(source_key=key, topic_key=t) for t in sorted(requested))


def _create(session: Session, spec: SourceSpec) -> bool:
    if spec.kind != "telegram":
        _feed_url(spec.url)
    stmt = (
        insert(Source)
        .values(
            key=_key(spec.key),
            name=_name(spec.name),
            url=spec.url,
            kind=spec.kind,
            priority=_priority(spec.priority),
        )
        .on_conflict_do_nothing()
        .returning(Source.key)
    )
    if session.scalar(stmt) is None:
        return False
    _tags(session, spec.key, spec.topics)
    return True


def initialize(
    db: Engine, sources: Iterable[SourceSpec] = (), *, topics: Mapping[str, str] | None = None
) -> int:
    """Add only explicitly supplied records, preserving edits and collection history."""
    with Session(db) as session, session.begin():
        if topics:
            session.execute(
                insert(Topic)
                .values([{"key": _key(k), "name": _name(v)} for k, v in topics.items()])
                .on_conflict_do_nothing()
            )
        return sum(_create(session, spec) for spec in sources)


def add_topic(db: Engine | Session, key: str, name: str) -> None:
    with transaction(db) as session:
        if session.get(Topic, _key(key)) is not None:
            raise NewsError("Topic already exists.")
        session.add(Topic(key=key, name=_name(name)))


def edit_topic(
    db: Engine | Session, key: str, *, name: str | None = None, enabled: bool | None = None
) -> None:
    with transaction(db) as session:
        topic = session.get(Topic, key, with_for_update=True)
        if not topic:
            raise NewsError("Unknown topic.")
        if enabled is not None:
            topic.enabled = enabled
        if name is not None:
            topic.name = _name(name)


def topics(db: Engine) -> list[dict[str, object]]:
    with Session(db) as session:
        return [
            {"key": t.key, "name": t.name, "enabled": t.enabled}
            for t in session.scalars(select(Topic).order_by(Topic.key))
        ]


def add_source(db: Engine | Session, spec: SourceSpec) -> None:
    with transaction(db) as session:
        if not _create(session, spec):
            raise NewsError("Source key or URL already exists.")


def add_feed(db: Engine, key: str, name: str, url: str, topics: Sequence[str]) -> None:
    add_source(db, SourceSpec(key, name, url, tuple(topics)))


def edit_source(
    db: Engine | Session,
    key: str,
    *,
    name: str | None = None,
    enabled: bool | None = None,
    priority: int | None = None,
    topics: Sequence[str] | None = None,
    url: str | None = None,
) -> None:
    with transaction(db) as session:
        src = session.get(Source, key, with_for_update=True)
        if src is None:
            raise NewsError("Unknown source.")
        if name is not None:
            src.name = _name(name)
        if enabled is not None:
            src.enabled = enabled
        if priority is not None:
            src.priority = _priority(priority)
        if topics is not None:
            _tags(session, key, topics)
        if url is not None and src.url != url:
            if src.kind != "feed":
                raise NewsError("Only RSS and Atom feeds have an editable URL.")
            if session.scalar(select(Source.key).where(Source.url == url)):
                raise NewsError("Source URL already exists.")
            src.url = _feed_url(url)
            src.last_attempt_at = src.last_success_at = src.last_since = None
            src.possible_gap = None
            src.etag = src.last_modified = src.last_error = None


def _iso(value: datetime | None) -> str | None:
    return value.astimezone(UTC).isoformat() if value is not None else None


def sources(db: Engine, key: str | None = None) -> list[dict[str, object]]:
    with Session(db) as session:
        tags: dict[str, list[str]] = {}
        for pair in session.scalars(select(SourceTopic).order_by(SourceTopic.topic_key)):
            tags.setdefault(pair.source_key, []).append(pair.topic_key)
        query = select(Source).order_by(Source.priority.desc(), Source.key)
        if key is not None:
            query = query.where(Source.key == key)
        return [
            {
                "key": s.key,
                "name": s.name,
                "kind": s.kind,
                "url": s.url,
                "enabled": s.enabled,
                "priority": s.priority,
                "topics": tags.get(s.key, []),
                "last_success_at": _iso(s.last_success_at),
                "last_attempt_at": _iso(s.last_attempt_at),
                "last_since": _iso(s.last_since),
                "possible_gap": s.possible_gap,
                "last_error": s.last_error,
            }
            for s in session.scalars(query)
        ]
