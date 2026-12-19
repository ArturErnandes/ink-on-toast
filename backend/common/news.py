"""Registry, evidence and private requests. No connection to delivery or CUPS."""

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    SmallInteger,
    String,
    Text,
    func,
    true,
)
from sqlalchemy.orm import Mapped, mapped_column

from .database import Base


class Topic(Base):
    __tablename__ = "news_topics"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(160))
    enabled: Mapped[bool] = mapped_column(Boolean, server_default=true())


class Source(Base):
    __tablename__ = "news_sources"
    __table_args__ = (CheckConstraint("priority BETWEEN 0 AND 100", name="source_priority"),)

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(160))
    url: Mapped[str] = mapped_column(String(2048), unique=True)
    kind: Mapped[str] = mapped_column(String(32))
    priority: Mapped[int] = mapped_column(SmallInteger, server_default="0")
    enabled: Mapped[bool] = mapped_column(Boolean, server_default=true())
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    possible_gap: Mapped[bool | None] = mapped_column(Boolean)
    last_error: Mapped[str | None] = mapped_column(String(80))
    etag: Mapped[str | None] = mapped_column(String(512))
    last_modified: Mapped[str | None] = mapped_column(String(128))


class SourceTopic(Base):
    __tablename__ = "news_source_topics"

    source_key: Mapped[str] = mapped_column(ForeignKey("news_sources.key"), primary_key=True)
    topic_key: Mapped[str] = mapped_column(ForeignKey("news_topics.key"), primary_key=True)


class Item(Base):
    """One story per normalized address. Event time stays unknown unless substantiated."""

    __tablename__ = "news_items"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    identity: Mapped[str] = mapped_column(String(64), unique=True)
    url: Mapped[str] = mapped_column(Text)
    title: Mapped[str] = mapped_column(String(512))
    summary: Mapped[str] = mapped_column(String(1600))
    event_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class Mention(Base):
    """A source's original citation survives even if another feed carried the same work."""

    __tablename__ = "news_mentions"

    source_key: Mapped[str] = mapped_column(ForeignKey("news_sources.key"), primary_key=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("news_items.id"), primary_key=True, index=True)
    url: Mapped[str] = mapped_column(Text)
    title: Mapped[str] = mapped_column(String(512))
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class ResearchRequest(Base):
    __tablename__ = "research_requests"
    __table_args__ = (
        CheckConstraint(
            "state IN ('unconfirmed', 'queued', 'ready', 'cancelled', 'published')",
            name="research_state",
        ),
        CheckConstraint("length(trim(prompt)) > 0", name="research_has_prompt"),
        Index("ix_research_queue", "state", "id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    request_key: Mapped[str] = mapped_column(String(128), unique=True)
    prompt: Mapped[str] = mapped_column(Text)
    state: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
