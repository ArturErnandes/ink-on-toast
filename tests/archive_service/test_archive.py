import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

import pytest
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from archive import storage
from archive.catalog import details
from archive.files import ArchiveError
from archive.service import Archive
from common.archived_edition import Edition, EditionEvent
from common.print_job import PrintJob
from printing.release import load_release

from .press import Press

START = "2026-12-12T00:00:00+03:00"
END = "2026-12-18T10:00:00+03:00"
WEEK = "2026-12-25T10:00:00+03:00"


def change(path: Path, start: str = START, end: str = END, title: str = "Правка") -> Path:
    doc = json.loads(path.read_bytes())
    doc["period"] = {"start": start, "end": end}
    doc["date"] = end[:10]
    doc["stories"]["lynx"]["headline"] = title
    path.write_text(json.dumps(doc, ensure_ascii=False))
    return path


@pytest.fixture
def press(monkeypatch: pytest.MonkeyPatch) -> Press:
    layout = Press()
    monkeypatch.setattr(storage, "render", layout)
    return layout


@pytest.fixture
def archive(db: Engine, tmp_path: Path, press: Press) -> Archive:
    return Archive(db, tmp_path / "archive")


def history(db: Engine, number: int) -> list[str]:
    with Session(db) as session:
        return list(
            session.scalars(
                select(EditionEvent.state)
                .where(EditionEvent.edition_number == number)
                .order_by(EditionEvent.id)
            )
        )


def test_archive_starts_empty_and_keeps_one_exact_pdf(
    archive: Archive, manuscript: Path, press: Press, db: Engine
) -> None:
    assert archive.next_issue().number == 1
    assert archive.next_issue().start is None
    with pytest.raises(ArchiveError):
        archive.publish(Path("examples/003/issue.json"))
    with pytest.raises(ArchiveError):
        archive.release(5)
    assert archive.next_issue().number == 1
    raw = manuscript.read_bytes()
    item = archive.publish(manuscript)
    assert (item.number, item.state, item.pages) == (1, "ready", 1)
    assert archive.publish(manuscript).number == 1
    folder = archive.root / "001"
    assert (folder / "source/original.json").read_bytes() == raw
    assert not (folder / "page-1.png").exists()
    manuscript.unlink()
    assert archive.retry(1).pdf_sha256 == item.pdf_sha256
    assert archive.release(1) == load_release(folder)
    assert press.calls == [1]
    assert history(db, 1) == ["building", "staged", "ready"]
    assert archive.next_issue().start == datetime.fromisoformat(END)
    with Session(db) as session:
        assert session.scalar(select(PrintJob)) is None


def test_period_follows_last_regular_even_after_schedule_change(
    archive: Archive, manuscript: Path
) -> None:
    archive.publish(manuscript)
    for start in [START, "2026-12-18T10:00:01+03:00", "2026-12-18T09:59:59+03:00"]:
        with pytest.raises(ArchiveError):
            archive.publish(change(manuscript, start, WEEK))
    assert archive.next_issue().number == 2
    assert archive.publish(change(manuscript, "2026-12-18T07:00:00Z", WEEK)).number == 2
    assert archive.next_issue().start == datetime.fromisoformat(WEEK)


def test_next_preserves_the_local_day_at_midnight_even_with_different_offsets(
    archive: Archive, manuscript: Path, db: Engine
) -> None:
    start = "2026-12-12T00:00:00+02:00"
    midnight = "2026-12-19T00:00:00+03:00"
    archive.publish(change(manuscript, start, midnight))
    slot = archive.next_issue()
    assert slot.start is not None
    assert slot.start.isoformat() == midnight
    assert details(db, 1)["period"] == {"start": start, "end": midnight}


def test_process_killed_during_layout_preserves_source_and_number(
    archive: Archive, manuscript: Path, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    def interrupt(path: Path, output: Path) -> None:
        raise KeyboardInterrupt

    with monkeypatch.context() as monkey:
        monkey.setattr(storage, "render", interrupt)
        with pytest.raises(KeyboardInterrupt):
            archive.publish(manuscript)
    assert history(db, 1) == ["building"]
    assert archive.next_issue().reserved
    manuscript.unlink()
    (manuscript.parent / "art/lynx.svg").unlink()
    assert archive.retry(1).number == 1
    assert history(db, 1) == ["building", "building", "staged", "ready"]


def test_correction_has_own_number_and_does_not_reopen_the_period(
    archive: Archive, manuscript: Path, press: Press
) -> None:
    with pytest.raises(ArchiveError):
        archive.publish(manuscript, corrects=7)
    archive.publish(manuscript)
    first = archive.release(1)
    with pytest.raises(ArchiveError):
        archive.publish(manuscript, corrects=1)
    with pytest.raises(ArchiveError):
        archive.publish(change(manuscript, END, WEEK), corrects=1)
    archive.publish(manuscript)
    with pytest.raises(ArchiveError):
        archive.retry(1, change(manuscript))
    correction = archive.publish(manuscript, corrects=1)
    assert (correction.number, correction.corrects) == (3, 1)
    assert archive.publish(manuscript, corrects=1).number == 3
    assert archive.release(1) == first
    assert archive.release(3).digest != first.digest
    assert press.calls == [1, 2, 3]
    assert archive.next_issue().number == 4
    assert archive.next_issue().start == datetime.fromisoformat(WEEK)


@pytest.mark.parametrize("reason", ["draft", "digest", "missing_checksum", "number", "size"])
def test_failed_build_preserves_the_number_and_allows_explicit_amendment(
    archive: Archive, db: Engine, manuscript: Path, press: Press, reason: str
) -> None:
    archive.publish(manuscript)
    press.failure = reason
    with pytest.raises(ArchiveError):
        archive.publish(change(manuscript, END, WEEK))
    assert not (archive.root / "002").exists()
    assert history(db, 2) == ["building", "failed"]
    assert archive.next_issue().number == 2
    assert archive.next_issue().start == datetime.fromisoformat(END)
    with pytest.raises(ArchiveError):
        archive.release(2)
    with pytest.raises(ArchiveError):
        archive.publish(change(manuscript, END, WEEK, "Другая статья"))
    with pytest.raises(ArchiveError):
        archive.retry(2, change(manuscript, START, WEEK))
    press.failure = None
    assert archive.retry(2, change(manuscript, END, WEEK, "Исправлено")).number == 2
    assert archive.next_issue().start == datetime.fromisoformat(WEEK)
    assert press.calls == [1, 2, 2]
    assert history(db, 2) == ["building", "failed", "building", "staged", "ready"]


def test_failed_correction_does_not_hold_up_regular_publication(
    archive: Archive, manuscript: Path, press: Press
) -> None:
    archive.publish(manuscript)
    press.failure = "draft"
    with pytest.raises(ArchiveError):
        archive.publish(change(manuscript), corrects=1)
    press.failure = None
    assert archive.publish(change(manuscript, END, WEEK)).number == 3
    manuscript.unlink()
    assert archive.retry(2).corrects == 1
    assert archive.next_issue().start == datetime.fromisoformat(WEEK)


def test_two_writers_reserve_and_render_once(
    archive: Archive, manuscript: Path, press: Press
) -> None:
    with ThreadPoolExecutor(max_workers=2) as writers:
        items = list(writers.map(archive.publish, (manuscript, manuscript)))
    assert [item.number for item in items] == [1, 1]
    assert press.calls == [1]


@pytest.mark.parametrize("renamed", [False, True])
def test_interrupted_commit_resumes_the_verified_bytes_even_if_the_input_is_gone(
    archive: Archive,
    db: Engine,
    manuscript: Path,
    press: Press,
    monkeypatch: pytest.MonkeyPatch,
    renamed: bool,
) -> None:
    finish = storage.finish

    def interrupt(root: Path, edition: Edition) -> None:
        if renamed:
            finish(root, edition)
        raise OSError("disk unavailable")

    with monkeypatch.context() as monkey:
        monkey.setattr(storage, "finish", interrupt)
        with pytest.raises((ArchiveError, OSError)):
            archive.publish(manuscript)
    assert history(db, 1) == ["building", "staged"]
    assert (archive.root / "001").exists() is renamed
    assert archive.next_issue().start != datetime.fromisoformat(END)
    with pytest.raises(ArchiveError):
        archive.retry(1, change(manuscript))
    manuscript.unlink()
    assert archive.retry(1).state == "ready"
    assert history(db, 1) == ["building", "staged", "ready"]
    assert press.calls == [1]


def test_forged_pdf_with_a_matching_local_report_is_detected(
    archive: Archive, manuscript: Path, press: Press
) -> None:
    archive.publish(manuscript)
    folder = archive.root / "001"
    forged = press(folder / "source/issue.json", folder).folder
    for name in ["issue.pdf", "report.json"]:
        (forged / name).replace(folder / name)
    with pytest.raises(ArchiveError):
        archive.release(1)
    with pytest.raises(ArchiveError):
        archive.publish(manuscript)
    assert press.calls == [1, 1]
