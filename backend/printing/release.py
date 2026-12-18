"""Read a single immutable snapshot of the PDF published by layout."""

import hashlib
import json
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path

import pypdfium2 as pdfium  # type: ignore[import-untyped]

from common.paper import MAX_PAGES, is_a4


class ReleaseError(ValueError):
    """A validation diagnostic without paths, document data or the raw report."""


@dataclass(frozen=True)
class Release:
    number: int
    pages: int
    digest: str
    pdf: bytes = field(repr=False)


def _read(path: Path) -> bytes:
    if path.is_symlink() or not path.is_file():
        raise ReleaseError(f"Missing or linked {path.name}.")
    return path.read_bytes()


def load_release(folder: Path, *, require_checksum: bool = False) -> Release:
    report = json.loads(_read(folder / "report.json"))
    if (
        not isinstance(report, dict)
        or report.get("status") != "ready"
        or report.get("errors") != []
    ):
        raise ReleaseError("Expected a ready layout report without errors.")
    number, pages = report.get("number"), report.get("pages")
    if type(number) is not int or number <= 0:
        raise ReleaseError("Invalid issue number in report.json.")
    if not isinstance(pages, list) or not 1 <= len(pages) <= MAX_PAGES:
        raise ReleaseError(f"Expected 1 to {MAX_PAGES} A4 pages.")

    pdf = _read(folder / "issue.pdf")
    digest = hashlib.sha256(pdf).hexdigest()
    # Older layout reports have no checksum. Still check their PDF and pin
    # its exact bytes on first submission just like a newly rendered issue.
    if require_checksum and "pdf_sha256" not in report:
        raise ReleaseError("Missing PDF checksum in the layout report.")
    if report.get("pdf_sha256", digest) != digest:
        raise ReleaseError("PDF checksum does not match the layout report.")
    if not pdf.startswith(b"%PDF-") or not pdf.rstrip().endswith(b"%%EOF"):
        raise ReleaseError("Incomplete PDF.")
    try:
        with pdfium.PdfDocument(pdf) as paper:
            if len(paper) != len(pages):
                raise ReleaseError("Page count differs from the layout report.")
            for page in paper:
                with closing(page):
                    if not is_a4(page.get_size()):
                        raise ReleaseError("Expected A4 paper.")
    except pdfium.PdfiumError as exc:
        raise ReleaseError("Invalid PDF.") from exc
    return Release(number, len(pages), digest, pdf)
