"""A single offline Chromium page for both measuring and PDF production."""

from base64 import b64encode
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from mimetypes import guess_type
from pathlib import Path
from typing import TypedDict

from playwright.sync_api import Page, sync_playwright

from common.edition import Issue
from common.edition.blocks import Image

from .blocks.graphics import qr_code
from .renderer import sheet

HERE = Path(__file__).parent
ASSETS = HERE / "assets"
FACES = (
    ("Onest", "100 900", "Onest.ttf"),
    ("Literata", "200 900", "Literata.ttf"),
    ("Plex", "400", "IBMPlexMono-Regular.ttf"),
    ("Plex", "500", "IBMPlexMono-Medium.ttf"),
)


class Metrics(TypedDict):
    height: float
    imbalance: float
    lines: int


class QRBox(TypedDict):
    key: str
    x: float
    y: float
    w: float
    h: float


class PrintedPage(TypedDict):
    text: str
    errors: list[str]
    qr: list[QRBox]
    stories: list[str]
    copy: list[dict[str, list[str]]]
    fill_ratio: float


def uri(data: bytes, mime: str) -> str:
    return f"data:{mime};base64,{b64encode(data).decode('ascii')}"


def sources(issue: Issue, root: Path) -> dict[str, str]:
    images = {"@toast": uri((ASSETS / "toast.svg").read_bytes(), "image/svg+xml")}
    for key, story in issue.stories.items():
        source = issue.primary_source(key)
        if source:
            images[f"@qr-{key}"] = uri(qr_code(str(source.url)).encode(), "image/svg+xml")
        for block in story.blocks:
            if isinstance(block, Image) and block.path not in images:
                # The issue loader has resolved and checked these paths against its root.
                mime = guess_type(block.path)[0] or "application/octet-stream"
                images[block.path] = uri((root / block.path).read_bytes(), mime)
    return images


def document(issue: Issue) -> str:
    styles = (HERE / "styles/print.css").read_text(encoding="utf-8")
    fonts = []
    for family, weight, filename in FACES:
        src = uri((ASSETS / "fonts" / filename).read_bytes(), "font/ttf")
        fonts.append(f"@font-face{{font-family:{family};font-weight:{weight};src:url({src})}}")
    return (
        '<!doctype html><html lang="ru"><head><meta charset="utf-8">'
        '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; '
        "style-src 'unsafe-inline'; img-src data:; font-src data:\">"
        f"<title>Ink on Toast · № {issue.number:03}</title>"
        f"<style>{''.join(fonts)}{styles}</style></head>"
        f'<body class="measuring">{sheet(issue, "", 1, 1, "")}</body></html>'
    )


@dataclass
class Press:
    page: Page
    height: float

    def measure(self, items: list[str]) -> list[Metrics]:
        measured: list[Metrics] = []
        for i in range(0, len(items), 32):
            batch = items[i : i + 32]
            measured.extend(self.page.evaluate("rows => window.press.measure(rows)", batch))
        return measured

    def print_pages(self, pages: list[str]) -> tuple[bytes, list[PrintedPage]]:
        checks: list[PrintedPage] = self.page.evaluate("pages => window.press.finish(pages)", pages)
        pdf = self.page.pdf(prefer_css_page_size=True, print_background=True)
        return pdf, checks


@contextmanager
def chromium(issue: Issue, root: Path) -> Iterator[Press]:
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        try:
            page = browser.new_page(offline=True, locale="ru-RU", service_workers="block")
            page.emulate_media(media="print")
            page.set_content(document(issue))
            script = (HERE / "web/press.js").read_text(encoding="utf-8")
            yield Press(page, page.evaluate(script, sources(issue, root)))
        finally:
            browser.close()
