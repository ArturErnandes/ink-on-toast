"""A deterministic layout double for testing interrupted publications."""

import hashlib
import json
from pathlib import Path

from pypdf import PdfWriter

from common.edition import load_issue
from layout.__main__ import LayoutRun


class Press:
    def __init__(self) -> None:
        self.calls: list[int] = []
        self.failure: str | None = None

    def __call__(self, path: Path, output: Path) -> LayoutRun:
        number = load_issue(path).number
        self.calls.append(number)
        folder = output / "result"
        folder.mkdir(parents=True)
        if self.failure == "draft":
            (folder / "draft.pdf").write_bytes(b"unfinished")
            return LayoutRun(folder, number, 4, [], ["Too many pages"])
        pdf = folder / "issue.pdf"
        with PdfWriter() as writer:
            writer.add_blank_page(width=400 if self.failure == "size" else 595, height=842)
            writer.add_metadata({"/Title": f"{number:03d} run {len(self.calls)}"})
            writer.write(pdf)
        report = {
            "number": number + int(self.failure == "number"),
            "status": "ready",
            "pages": [{}],
            "errors": [],
            "pdf_sha256": hashlib.sha256(pdf.read_bytes()).hexdigest(),
        }
        if self.failure == "missing_checksum":
            del report["pdf_sha256"]
        (folder / "report.json").write_text(json.dumps(report))
        (folder / "page-1.png").write_bytes(b"preview")
        if self.failure == "digest":
            pdf.write_bytes(b"changed")
        return LayoutRun(folder, number, 1, [], [])
