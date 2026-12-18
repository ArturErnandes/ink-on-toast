"""Commit intent before each irreversible CUPS operation."""

import logging

from sqlalchemy import Connection, Engine
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from common.print_job import PrintJob, State

from .release import Release
from .spool import CupsQueue, QueueError

logger = logging.getLogger("printing")
TERMINAL = {
    State.ABORTED,
    State.CANCELED,
    State.COMPLETED,
    State.COMPLETED_WITH_WARNINGS,
    State.COMPLETED_WITH_ERRORS,
}


class DeliveryError(Exception):
    """A missing or conflicting record requires operator review."""


def _reserve(session: Session, issue: Release, queue: CupsQueue) -> PrintJob | None:
    """Only the transaction that inserted the row may upload a document."""
    previous = session.get(PrintJob, issue.number)
    if previous is None:
        queue.check()
        job = session.scalar(
            insert(PrintJob)
            .values(issue_number=issue.number, pdf_sha256=issue.digest, printer=queue.name)
            .on_conflict_do_nothing()
            .returning(PrintJob)
        )
        session.commit()
        if job is not None:
            return job
        previous = session.get(PrintJob, issue.number)
    if previous is None or previous.pdf_sha256 != issue.digest or previous.printer != queue.name:
        raise DeliveryError("Issue, PDF or queue conflicts with a previous delivery.")
    return None


def _observe(session: Session, number: int, queue: CupsQueue) -> tuple[PrintJob, bool]:
    # Serialize reconciliation and the decision to release. Never infer that
    # a disappeared job failed: CUPS can purge its history after completion.
    job = session.get(PrintJob, number, with_for_update=True, populate_existing=True)
    if job is None or job.printer != queue.name:
        raise DeliveryError("No matching delivery on this queue.")
    if job.state in TERMINAL:
        return job, False
    try:
        seen = queue.lookup(job.title, job.cups_job_id)
    except QueueError:
        seen = None
    if seen is None:
        job.state = State.UNKNOWN
        return job, False
    job.cups_job_id = seen.job_id
    job.state = seen.state
    if job.state not in (State.HELD, State.UNKNOWN):
        job.release_pending = False
    return job, job.release_pending and seen.held_documents == 1


def status(db: Engine | Connection, number: int, queue: CupsQueue) -> PrintJob:
    """Reconcile the existing record without changing anything in CUPS."""
    with Session(db, expire_on_commit=False) as session, session.begin():
        job, _ = _observe(session, number, queue)
        return job


def submit(db: Engine | Connection, issue: Release, queue: CupsQueue) -> PrintJob:
    with Session(db, expire_on_commit=False) as session:
        reserved = _reserve(session, issue, queue)
        if reserved is not None:
            try:
                job_id = queue.create_held(reserved.title)
                reserved.cups_job_id = job_id
                session.commit()
                queue.upload(reserved.title, job_id, issue.pdf)
            except QueueError:
                logger.warning("Issue %03d: upload unconfirmed. Checking CUPS.", issue.number)
                return status(db, issue.number, queue)
            # Only a successfully finished upload grants permission to release.
            # A matching title alone cannot prove all the bytes arrived.
            reserved.state = State.HELD
            reserved.release_pending = True
            session.commit()

        job, releasable = _observe(session, issue.number, queue)
        if not releasable or job.cups_job_id is None:
            session.commit()
            return job
        try:
            queue.check()
        except QueueError as exc:
            logger.warning("Issue %03d: CUPS job %d held. %s", issue.number, job.cups_job_id, exc)
            session.commit()
            return job
        # Consume this permission once, even if the release response gets lost
        # or an operator subsequently puts the job back on hold.
        job.release_pending = False
        job.state = State.UNKNOWN
        session.commit()
        try:
            queue.release(job.cups_job_id)
        except QueueError:
            logger.warning("Issue %03d: release unconfirmed. Checking CUPS.", issue.number)
    return status(db, issue.number, queue)
