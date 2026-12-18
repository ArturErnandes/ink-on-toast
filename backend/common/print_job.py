"""Persistent delivery record. No PDF, source path or article text goes into the row."""

from datetime import datetime
from enum import StrEnum
from uuid import UUID, uuid4

from sqlalchemy import BigInteger, CheckConstraint, DateTime, Enum, String, func
from sqlalchemy.orm import Mapped, mapped_column

from .database import Base


class State(StrEnum):
    SUBMITTING = "submitting"
    UNKNOWN = "unknown"
    PENDING = "pending"
    HELD = "held"
    PROCESSING = "processing"
    STOPPED = "stopped"
    CANCELED = "canceled"
    ABORTED = "aborted"
    COMPLETED = "completed"
    COMPLETED_WITH_WARNINGS = "completed_with_warnings"
    COMPLETED_WITH_ERRORS = "completed_with_errors"


class PrintJob(Base):
    __tablename__ = "print_jobs"
    __table_args__ = (
        CheckConstraint("issue_number > 0", name="positive_issue"),
        CheckConstraint("cups_job_id > 0", name="positive_job"),
        CheckConstraint("NOT release_pending OR cups_job_id IS NOT NULL", name="known_job"),
    )

    issue_number: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    pdf_sha256: Mapped[str] = mapped_column(String(64), unique=True)
    printer: Mapped[str] = mapped_column(String(127))
    token: Mapped[UUID] = mapped_column(default=uuid4)
    cups_job_id: Mapped[int | None]
    state: Mapped[State] = mapped_column(
        Enum(
            State,
            values_callable=lambda states: [item.value for item in states],
            native_enum=False,
            create_constraint=True,
            name="print_state",
        ),
        default=State.SUBMITTING,
    )
    release_pending: Mapped[bool] = mapped_column(default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    @property
    def title(self) -> str:
        return f"Ink on Toast {self.issue_number:03d} {self.token.hex}"
