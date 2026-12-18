"""Reserve editions, close regular selection periods, and recover interrupted work."""

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session

from common.archived_edition import Edition, EditionEvent
from common.archived_edition import PublicationState as State
from printing.release import Release

from . import storage
from .files import ArchiveError, Manuscript


@dataclass(frozen=True)
class Slot:
    number: int
    start: datetime | None
    reserved: bool = False


def _get(session: Session, number: int) -> Edition:
    edition = session.get(Edition, number)
    if edition is None:
        raise ArchiveError("Unknown edition.")
    return edition


def _slot(session: Session) -> Slot:
    # Read the boundary and the latest number from the same database snapshot.
    latest = select(func.max(Edition.number)).correlate(None).scalar_subquery()
    row = session.execute(
        select(Edition, latest)
        .where(Edition.corrects.is_(None))
        .order_by(Edition.number.desc())
        .limit(1)
    ).one_or_none()
    if row is None:
        return Slot(1, None)
    previous, last_number = row
    if previous.state != State.READY:
        return Slot(previous.number, previous.local_start, reserved=True)
    return Slot(last_number + 1, previous.local_end)


def _record(session: Session, edition: Edition, state: State) -> None:
    edition.state = state
    session.add(edition)
    session.flush()
    session.add(
        EditionEvent(
            edition_number=edition.number, state=state, source_sha256=edition.source_sha256
        )
    )
    session.commit()


@dataclass(frozen=True)
class Archive:
    db: Engine
    root: Path

    def next_issue(self) -> Slot:
        """Preview the next regular issue without reserving it."""
        with Session(self.db) as session:
            return _slot(session)

    def publish(self, path: Path, *, corrects: int | None = None) -> Edition:
        source = Manuscript.read(path)
        with storage.writer(self.root), Session(self.db, expire_on_commit=False) as session:
            edition = self._reserve(session, source, corrects)
            return self._resume(session, edition)

    def retry(self, number: int, path: Path | None = None) -> Edition:
        """An amendment is explicit and allowed only before the PDF is sealed."""
        with storage.writer(self.root), Session(self.db, expire_on_commit=False) as session:
            edition = _get(session, number)
            if path is not None:
                if edition.state in (State.READY, State.STAGED):
                    raise ArchiveError("Sealed edition. Use correct to publish a new number.")
                edition = self._reserve(
                    session, Manuscript.read(path), edition.corrects, draft=edition
                )
            return self._resume(session, edition)

    def _reserve(
        self,
        session: Session,
        source: Manuscript,
        corrects: int | None,
        *,
        draft: Edition | None = None,
    ) -> Edition:
        digest = source.digest
        existing = session.scalar(select(Edition).where(Edition.source_sha256 == digest))
        if existing is not None and existing is not draft:
            if draft is not None or existing.corrects != corrects:
                raise ArchiveError("This source already belongs to a different edition.")
            return existing
        issue = source.issue
        if corrects is None:
            slot = _slot(session)
            if slot.reserved and draft is None:
                raise ArchiveError(f"Unfinished issue. Use retry {slot.number:03d}.")
            if slot.start is not None and issue.period.start != slot.start:
                raise ArchiveError(f"Expected period.start at {slot.start.isoformat()}.")
            number = slot.number
        else:
            parent = _get(session, corrects)
            if parent.state != State.READY:
                raise ArchiveError("Only a ready issue can be corrected.")
            if (issue.period.start, issue.period.end) != (parent.period_start, parent.period_end):
                raise ArchiveError("A correction must keep the original period.")
            number = (
                draft.number
                if draft
                else (session.scalar(select(func.max(Edition.number))) or 0) + 1
            )

        edition = draft or Edition(number=number, corrects=corrects, state=State.BUILDING)
        edition.date = issue.date
        edition.format = issue.format
        edition.set_period(issue.period.start, issue.period.end)
        edition.source_sha256 = digest
        storage.reserve(self.root, edition, source)
        return edition

    def _resume(self, session: Session, edition: Edition) -> Edition:
        if edition.state == State.READY:
            storage.read(self.root, edition)
            return edition
        if edition.state != State.STAGED:
            _record(session, edition, State.BUILDING)
            try:
                release = storage.stage(self.root, edition)
            except (ArchiveError, OSError):
                _record(session, edition, State.FAILED)
                raise
            edition.pdf_sha256 = release.digest
            edition.pages = release.pages
            _record(session, edition, State.STAGED)
        storage.finish(self.root, edition)
        _record(session, edition, State.READY)
        return edition

    def release(self, number: int) -> Release:
        with Session(self.db) as session:
            edition = _get(session, number)
            if edition.state != State.READY:
                raise ArchiveError("This edition is not ready.")
            return storage.read(self.root, edition)
