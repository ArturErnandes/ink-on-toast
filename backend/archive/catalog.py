"""Read the publication ledger without contacting CUPS or exposing article text."""

from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from common.archived_edition import Edition, EditionEvent, PublicationState
from common.print_job import PrintJob

from .files import ArchiveError


def _entry(edition: Edition, job: PrintJob | None) -> dict[str, object]:
    delivery = None
    if (
        job is not None
        and edition.state == PublicationState.READY
        and job.pdf_sha256 == edition.pdf_sha256
    ):
        delivery = {
            "state": job.state.value,
            "printer": job.printer,
            "cups_job_id": job.cups_job_id,
            "updated_at": job.updated_at.isoformat(),
        }
    return {
        "number": edition.number,
        "state": edition.state.value,
        "date": edition.date.isoformat(),
        "format": edition.format,
        "period": {
            "start": edition.local_start.isoformat(),
            "end": edition.local_end.isoformat(),
        },
        "corrects": edition.corrects,
        "pages": edition.pages,
        "source_sha256": edition.source_sha256,
        "pdf_sha256": edition.pdf_sha256,
        "print_job": delivery,
        "print_conflict": job is not None and delivery is None,
    }


_entries = select(Edition, PrintJob).outerjoin(PrintJob, PrintJob.issue_number == Edition.number)


def recent(db: Engine, limit: int, before: int | None) -> list[dict[str, object]]:
    query = _entries.order_by(Edition.number.desc()).limit(limit)
    if before is not None:
        query = query.where(Edition.number < before)
    with Session(db) as session:
        return [_entry(edition, job) for edition, job in session.execute(query)]


def details(db: Engine, number: int) -> dict[str, object]:
    with Session(db) as session:
        row = session.execute(_entries.where(Edition.number == number)).one_or_none()
        if row is None:
            raise ArchiveError("Unknown edition.")
        result = _entry(row[0], row[1])
        if row[0].state == PublicationState.READY:
            result["folder"] = f"data/archive/{number:03d}"
        result["corrections"] = list(
            session.scalars(
                select(Edition.number).where(Edition.corrects == number).order_by(Edition.number)
            )
        )
        events = select(EditionEvent).where(EditionEvent.edition_number == number)
        result["history"] = [
            {
                "state": event.state.value,
                "at": event.occurred_at.isoformat(),
                "source_sha256": event.source_sha256,
            }
            for event in session.scalars(events.order_by(EditionEvent.id))
        ]
        return result
