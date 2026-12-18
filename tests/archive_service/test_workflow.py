"""Exercise the actual layout and delivery code with only an in-memory printer."""

import json
from pathlib import Path

import pytest
from pypdf import PdfReader
from sqlalchemy import Engine

from archive import storage
from archive.catalog import details
from archive.files import ArchiveError
from archive.service import Archive
from common.print_job import State
from printing.delivery import status, submit
from printing.spool import CupsQueue, QueueError

from ..print_service.fixtures import VirtualCups


def test_verified_archive_can_feed_delivery_without_rendering_again(
    db: Engine, tmp_path: Path, manuscript: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    archive = Archive(db, tmp_path / "archive")
    edition = archive.publish(manuscript)
    folder = archive.root / "001"
    report = json.loads((folder / "report.json").read_bytes())
    assert report["status"] == "ready" and report["pdf_sha256"] == edition.pdf_sha256
    assert [page["qr_verified"] for page in report["pages"]] == [4]
    with PdfReader(folder / "issue.pdf") as reader:
        assert len(reader.pages) == 1
        assert "001" in reader.pages[0].extract_text()

    def unexpected_render(*args: object) -> None:
        pytest.fail("A sealed edition must never be rendered again")

    monkeypatch.setattr(storage, "render", unexpected_render)
    server = VirtualCups()
    queue = CupsQueue("EPSON_L18050", server)
    server.accepting = False
    with pytest.raises(QueueError):
        submit(db, archive.release(1), queue)
    assert archive.next_issue().number == 2
    assert details(db, 1)["print_job"] is None
    server.accepting = True
    assert submit(db, archive.release(1), queue).state == State.PENDING
    assert server.payload == (folder / "issue.pdf").read_bytes()
    server.jobs[77]["job-state"] = 9
    assert status(db, 1, queue).state == State.COMPLETED
    assert archive.publish(manuscript).number == 1
    assert submit(db, archive.release(1), queue).state == State.COMPLETED
    assert server.releases == [77]
    delivery = details(db, 1)["print_job"]
    assert isinstance(delivery, dict) and delivery["state"] == "completed"


def test_rejected_layout_keeps_a_readable_draft_and_open_period(
    db: Engine, tmp_path: Path, manuscript: Path
) -> None:
    archive = Archive(db, tmp_path / "archive")
    raw = manuscript.read_bytes()
    doc = json.loads(raw)
    doc["stories"]["lynx"]["blocks"] *= 8
    manuscript.write_text(json.dumps(doc))
    with pytest.raises(ArchiveError, match="failed layout checks"):
        archive.publish(manuscript)
    [draft] = archive.root.glob(".draft-001-*")
    assert (draft / "draft.pdf").is_file()
    assert json.loads((draft / "report.json").read_bytes())["status"] == "draft"
    assert not (archive.root / "001").exists()
    assert archive.next_issue().reserved and archive.next_issue().number == 1
    manuscript.write_bytes(raw)
    assert archive.retry(1, manuscript).state == "ready"
    assert (draft / "draft.pdf").is_file()
