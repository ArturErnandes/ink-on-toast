"""Independently inspect what survived Chromium's print pass."""

import unicodedata
from collections import Counter
from contextlib import closing
from pathlib import Path
from typing import TypedDict

import pypdfium2 as pdfium  # type: ignore[import-untyped]
import zxingcpp
from PIL import Image

from common.edition import Issue

from .browser import PrintedPage, QRBox
from .content import check_copy

MAX_PAGES = 3
MIN_FILL = 0.65
A4_POINTS = (210 * 72 / 25.4, 297 * 72 / 25.4)


class PageReport(TypedDict):
    stories: list[str]
    qr_verified: int
    fill_ratio: float | None


def characters(text: str) -> Counter[str]:
    # PDFium returns U+0002 for a hyphen at a line break. Columns can extract
    # in a different order from the HTML, so compare character multiplicities.
    normalized = unicodedata.normalize("NFKC", text.replace("\x02", "-"))
    return Counter("".join(normalized.split()))


def scan(image: Image.Image, boxes: list[QRBox], issue: Issue) -> int:
    """Check each QR at its printed position, so swapped links cannot pass."""
    formats = zxingcpp.BarcodeFormats(zxingcpp.BarcodeFormat.QRCode)
    found = zxingcpp.read_barcodes(image, formats=formats)
    verified = 0
    for box in boxes:
        source = issue.primary_source(box["key"])
        for index, code in enumerate(found):
            tl, br = code.position.top_left, code.position.bottom_right
            x = (tl.x + br.x) / (2 * image.width)
            y = (tl.y + br.y) / (2 * image.height)
            inside = box["x"] <= x <= box["x"] + box["w"] and box["y"] <= y <= box["y"] + box["h"]
            if inside and source and code.text == str(source.url):
                found.pop(index)
                verified += 1
                break
    return verified


def verify(
    issue: Issue, pdf: bytes, pages: list[PrintedPage], destination: Path
) -> tuple[list[PageReport], list[str]]:
    errors: list[str] = []
    results: list[PageReport] = []
    order = [key for section in issue.sections for key in section.story_ids]
    reading = [key for pg in pages for key in pg["stories"]]
    if pages and [k for i, k in enumerate(reading) if not i or k != reading[i - 1]] != order:
        errors.append("Unexpected story order or missing material")
    expected = [k for k in order if issue.primary_source(k)]
    if pages and [qr["key"] for pg in pages for qr in pg["qr"]] != expected:
        errors.append("Missing or repeated source")
    if pages:
        errors.extend(check_copy(issue, pages))

    with pdfium.PdfDocument(pdf) as doc:
        if len(doc) > MAX_PAGES:
            errors.append(f"{len(doc)} pages exceed the {MAX_PAGES}-page limit")
        if not pages:
            errors.append("Unpaginated proof, no printable composition")
        elif len(doc) != len(pages):
            errors.append("PDF page count differs from the composition")
        for i, page in enumerate(doc):
            label = f"Page {i + 1}"
            try:
                if any(abs(a - b) > 1 for a, b in zip(page.get_size(), A4_POINTS, strict=True)):
                    errors.append(f"{label}: expected A4")
                with closing(page.get_textpage()) as text:
                    printed = text.get_text_bounded()
                with closing(page.render(scale=300 / 72)) as bitmap:
                    image = bitmap.to_pil()
                    if i < len(pages):
                        planned = pages[i]
                        errors.extend(f"{label}: {error}" for error in planned["errors"])
                        if characters(printed) != characters(planned["text"]):
                            errors.append(f"{label}: PDF text differs from composed text")
                        count = scan(image, planned["qr"], issue)
                        if count != len(planned["qr"]):
                            errors.append(f"{label}: unreadable QR or incorrect source")
                        results.append(
                            PageReport(
                                stories=planned["stories"],
                                qr_verified=count,
                                fill_ratio=round(planned["fill_ratio"], 3),
                            )
                        )
                    else:
                        results.append(PageReport(stories=[], qr_verified=0, fill_ratio=None))
                    image.thumbnail((1400, 1980), Image.Resampling.LANCZOS)
                    image.save(destination / f"page-{i + 1:02}.png")
            finally:
                page.close()
    return results, errors
