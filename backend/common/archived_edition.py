"""Publication metadata. The archive owns files, CUPS owns delivery state."""

from datetime import date, datetime, timedelta, timezone
from enum import StrEnum

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    SmallInteger,
    String,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from .database import Base


class PublicationState(StrEnum):
    BUILDING = "building"
    FAILED = "failed"
    STAGED = "staged"
    READY = "ready"


def _state() -> Enum:
    return Enum(
        PublicationState,
        values_callable=lambda states: [state.value for state in states],
        native_enum=False,
        create_constraint=True,
        name="publication_state",
    )


def _offset(instant: datetime) -> int:
    offset = instant.utcoffset()
    if offset is None:
        raise ValueError("An edition boundary requires a UTC offset.")
    return offset // timedelta(minutes=1)


class Edition(Base):
    __tablename__ = "editions"
    __table_args__ = (
        CheckConstraint("number > 0", name="positive_number"),
        CheckConstraint("corrects < number", name="corrects_earlier"),
        CheckConstraint("period_start < period_end", name="ordered_period"),
        CheckConstraint(
            "(state IN ('building', 'failed') AND pdf_sha256 IS NULL AND pages IS NULL) OR "
            "(state IN ('staged', 'ready') AND pdf_sha256 IS NOT NULL AND pages IS NOT NULL "
            "AND pages BETWEEN 1 AND 3)",
            name="verified_pages",
        ),
        Index(
            "uq_regular_period_start",
            "period_start",
            unique=True,
            postgresql_where=text("corrects IS NULL"),
        ),
    )

    number: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    date: Mapped[date]
    format: Mapped[str] = mapped_column(String(16))
    period_start: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    period_end: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # PostgreSQL keeps the instant, but discards the editorial calendar offset.
    # The footer uses local dates, including when a period ends at midnight.
    start_offset_minutes: Mapped[int] = mapped_column(SmallInteger)
    end_offset_minutes: Mapped[int] = mapped_column(SmallInteger)
    corrects: Mapped[int | None] = mapped_column(ForeignKey("editions.number"))
    source_sha256: Mapped[str] = mapped_column(String(64), unique=True)
    state: Mapped[PublicationState] = mapped_column(_state())
    pdf_sha256: Mapped[str | None] = mapped_column(String(64), unique=True)
    pages: Mapped[int | None]

    def set_period(self, start: datetime, end: datetime) -> None:
        self.period_start, self.period_end = start, end
        self.start_offset_minutes, self.end_offset_minutes = _offset(start), _offset(end)

    @property
    def local_start(self) -> datetime:
        return self.period_start.astimezone(timezone(timedelta(minutes=self.start_offset_minutes)))

    @property
    def local_end(self) -> datetime:
        return self.period_end.astimezone(timezone(timedelta(minutes=self.end_offset_minutes)))


class EditionEvent(Base):
    __tablename__ = "edition_events"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    edition_number: Mapped[int] = mapped_column(ForeignKey("editions.number"), index=True)
    state: Mapped[PublicationState] = mapped_column(_state())
    source_sha256: Mapped[str] = mapped_column(String(64))
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
