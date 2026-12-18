"""Exercise the same offline command that runs on the Pi."""

import hashlib
import json
import os
import shutil
import subprocess
import sys
from contextlib import closing
from pathlib import Path
from typing import Any

import pypdfium2 as pdfium  # type: ignore[import-untyped]
import pytest
import qrcode
from PIL import Image
from pypdf import PdfReader

from common.edition import load_issue
from layout.browser import QRBox
from layout.checks import scan
from layout.renderer import period

EXAMPLE = Path("examples/002/issue.json")


def run_layout(source: Path, output: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "layout", str(source), "--output", str(output)],
        env={**os.environ, "PYTHONPATH": "backend"},
        capture_output=True,
        text=True,
        timeout=90,
        check=False,
    )


def report(output: Path) -> dict[str, Any]:
    [path] = output.glob("*/report.json")
    return dict(json.loads(path.read_bytes()))


def printed_text(output: Path) -> list[str]:
    [pdf] = output.glob("*/issue.pdf")
    pages = []
    with pdfium.PdfDocument(pdf) as doc:
        for page in doc:
            text = page.get_textpage()
            pages.append(" ".join(text.get_text_bounded().replace("\x02", "-").split()))
            text.close()
            page.close()
    return pages


def headline_left(output: Path) -> float:
    [pdf] = output.glob("*/issue.pdf")
    with pdfium.PdfDocument(pdf) as doc:
        page = doc[0]
        text = page.get_textpage()
        match = text.search("Агенты", match_case=True).get_next()
        assert match is not None
        x = float(text.get_charbox(match[0])[0])
        text.close()
        page.close()
        return x


def variant(directory: Path, document: dict[str, Any]) -> Path:
    shutil.copytree(EXAMPLE.parent / "art", directory / "art")
    path = directory / "issue.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


@pytest.fixture(scope="module")
def weekly(tmp_path_factory: pytest.TempPathFactory) -> Path:
    output = tmp_path_factory.mktemp("weekly")
    result = run_layout(EXAMPLE, output)
    assert result.returncode == 0, result.stderr
    return output


def test_toast_matches_both_edges_of_the_capital_i(weekly: Path) -> None:
    # Measure ink, not the CSS image box. SVG whitespace and line boxes can differ.
    [pdf] = weekly.glob("*/issue.pdf")
    with pdfium.PdfDocument(pdf) as paper:
        for page in paper:
            with closing(page), closing(page.get_textpage()) as text:
                match = text.search("Ink on Toast", match_case=True).get_next()
                assert match is not None
                left, baseline, _, cap = text.get_charbox(match[0])
                # Only the toast lies to the left of the I, above the masthead rule.
                width, height = page.get_size()
                crop = (0, height - 64, width - left + 1, 20)
                with closing(page.render(scale=16, crop=crop)) as bitmap:
                    grey = bitmap.to_pil().convert("L")
                    ink = grey.point([255 if v < 160 else 0 for v in range(256)]).getbbox()
                assert ink is not None
                assert 20 + ink[3] / 16 == pytest.approx(height - baseline, abs=1 / 16)
                assert 20 + ink[1] / 16 == pytest.approx(height - cap, abs=1 / 16)


def test_weekly_reserves_room_for_briefs_and_clears_the_illustration(weekly: Path) -> None:
    [pdf] = weekly.glob("*/issue.pdf")
    with pdfium.PdfDocument(pdf) as paper:
        with closing(paper[0]) as front, closing(front.get_textpage()) as text:
            match = text.search("Почта для агента").get_next()
            assert match is not None
            # Keep at least 54 mm for the three brief stories, up to the footer.
            assert text.get_charbox(match[0])[3] - 49 >= 54 * 72 / 25.4
        with closing(paper[1]) as back, closing(back.get_textpage()) as text:
            match = text.search("ТЁМНОСПИННЫЙ").get_next()
            assert match is not None
            top = text.get_charbox(match[0])[3]
            # A clear 4 mm above the caption, including the lowest lines of water.
            crop = (33, top + 2, back.get_width() - 280, back.get_height() - top - 4 * 72 / 25.4)
            with closing(back.render(scale=4, crop=crop)) as bitmap:
                assert bitmap.to_pil().convert("L").getextrema()[0] > 230


def test_002_two_printable_pages_with_all_seven_sources(weekly: Path) -> None:
    info = report(weekly)
    assert info["status"] == "ready"
    assert [page["stories"] for page in info["pages"]] == [
        ["agents", "agent-mail", "copilot", "duplex"],
        ["wisdom", "cyberdecks", "pi-os"],
    ]
    assert [page["qr_verified"] for page in info["pages"]] == [4, 3]
    [pdf] = weekly.glob("*/issue.pdf")
    assert pdf.read_bytes().startswith(b"%PDF-")
    assert info["pdf_sha256"] == hashlib.sha256(pdf.read_bytes()).hexdigest()
    assert len(list(pdf.parent.glob("page-*.png"))) == 2
    data = json.loads(EXAMPLE.read_bytes())
    with PdfReader(pdf) as paper:
        for page, planned in zip(paper.pages, info["pages"], strict=True):
            links = {a.get_object()["/A"]["/URI"] for a in page.annotations or []}
            sources = [data["stories"][key]["source_ids"][0] for key in planned["stories"]]
            assert links == {data["sources"][key]["url"] for key in sources}
    front, back = printed_text(weekly)
    assert headline_left(weekly) < 60  # short headline uses the full measure
    assert "Агенты обошли чат" in front
    assert "76%" in front
    assert "ИЗ 100 ТОКЕНОВ" in front
    assert "Почта для агента" in front
    assert "Уиздом вернулась" in back
    assert "2024" in back and "Tiny Orange Tablet" in back and "3 484" in back


def test_qr_checks_reject_swapped_or_reused_codes() -> None:
    issue = load_issue(EXAMPLE)
    sheet = Image.new("RGB", (800, 400), "white")
    for i, key in enumerate(("agents", "copilot")):
        primary = issue.primary_source(key)
        assert primary
        code = qrcode.make(str(primary.url), box_size=5).get_image()
        sheet.paste(code, (400 * i + 30, 30))
    left = QRBox(key="agents", x=0, y=0, w=0.5, h=1)
    right = QRBox(key="copilot", x=0.5, y=0, w=0.5, h=1)
    assert scan(sheet, [left, right], issue) == 2
    assert scan(sheet, [left, left], issue) == 1
    left["key"], right["key"] = right["key"], left["key"]
    assert scan(sheet, [left, right], issue) == 0


@pytest.mark.parametrize(
    "extra",
    ["", "Как отличить новый ответ программы от очередной попытки исправить ошибку?"],
    ids=["standard", "compact"],
)
def test_long_headline_reflows_instead_of_losing_stories(tmp_path: Path, extra: str) -> None:
    doc = json.loads(EXAMPLE.read_bytes())
    doc["stories"]["agents"]["headline"] += " по объёму ответов"
    if extra:
        doc["stories"]["agents"]["blocks"].insert(-1, {"type": "paragraph", "text": extra})
    result = run_layout(variant(tmp_path, doc), tmp_path)
    assert result.returncode == 0, result.stderr
    pages = report(tmp_path)["pages"]
    assert len(pages) == 2
    assert [key for page in pages for key in page["stories"]] == [
        "agents",
        "agent-mail",
        "copilot",
        "duplex",
        "wisdom",
        "cyberdecks",
        "pi-os",
    ]
    assert sum(page["qr_verified"] for page in pages) == 7
    front = printed_text(tmp_path)[0]
    assert "Агенты обошли чат по объёму ответов" in front
    assert extra in front
    assert headline_left(tmp_path) > 250  # a longer one sits beside the statistic
    [pdf] = tmp_path.glob("*/issue.pdf")
    with PdfReader(pdf) as reader, pdfium.PdfDocument(pdf) as paper:
        url = doc["sources"]["openai-report"]["url"]
        [rect] = [
            link.get_object()["/Rect"]
            for link in reader.pages[0].annotations or []
            if link.get_object()["/A"]["/URI"] == url
        ]
        with closing(paper[0]) as page, closing(page.get_textpage()) as text:
            assert "OPENAI" in text.get_text_bounded(*rect)


@pytest.mark.parametrize(
    ("path", "sources"),
    [
        ("003/issue.json", [4]),
        ("004/issue.json", [1]),
        ("004/issue-extended.json", [1]),
        ("005/issue.json", [1, 3]),
    ],
)
def test_examples_use_full_sheets_without_losing_copy(
    path: str, sources: list[int], tmp_path: Path
) -> None:
    source = Path("examples") / path
    result = run_layout(source, tmp_path)
    assert result.returncode == 0, result.stderr
    info = report(tmp_path)
    assert [page["qr_verified"] for page in info["pages"]] == sources
    assert all(0.9 <= page["fill_ratio"] <= 1 for page in info["pages"])
    assert not info["warnings"]
    text = " ".join(printed_text(tmp_path))
    for story in load_issue(source).stories.values():
        for block in story.blocks:
            if block.type == "paragraph":
                assert " ".join(block.text.split()) in text


def test_an_extra_line_can_borrow_space_from_the_illustration(tmp_path: Path) -> None:
    directory = tmp_path / "source"
    shutil.copytree(Path("examples/004"), directory)
    source = directory / "issue-extended.json"
    data = json.loads(source.read_text())
    extra = "Репетиции можно слушать и на домашнем телевизоре."
    data["stories"]["mixtape"]["blocks"][2]["text"] += f" {extra}"
    source.write_text(json.dumps(data))
    result = run_layout(source, tmp_path)
    assert result.returncode == 0, result.stderr
    [printed] = printed_text(tmp_path)
    assert extra in printed
    assert "100 ч" in printed


def test_personal_analysis_with_extended_blocks_and_no_source(tmp_path: Path) -> None:
    doc = json.loads(EXAMPLE.read_bytes())
    doc.update(
        format="analysis",
        sections=[{"title": "Разбор", "story_ids": ["power"]}],
        stories={
            "power": {
                "role": "lead",
                "origin": "note",
                "headline": "Сколько стоит простой?",
                "blocks": [
                    {"type": "quote", "text": "Измерим расход", "attribution": "Мастерская"},
                    {"type": "list", "ordered": True, "items": ["Загрузить ОС", "Измерить"]},
                    {"type": "code", "language": "python", "text": "if x < 3:\n    print(x)"},
                    {
                        "type": "diagram",
                        "nodes": {"meter": "Ваттметр", "pi": "Плата"},
                        "edges": [{"start": "meter", "end": "pi", "label": "Питание"}],
                    },
                    {"type": "formula", "expression": "E = P × t", "caption": "Энергия за сутки"},
                ],
            }
        },
        datasets={},
        sources={},
    )
    result = run_layout(variant(tmp_path, doc), tmp_path)
    assert result.returncode == 0, result.stderr
    info = report(tmp_path)
    [page] = info["pages"]
    assert page["qr_verified"] == 0
    assert 0 < page["fill_ratio"] < 0.65
    assert info["warnings"] and info["status"] == "ready"
    assert " | WARNING | file: layout | " in result.stderr
    assert " | INFO | file: layout | func: main | Issue 002" in result.stdout
    assert "Измерим расход" not in result.stdout + result.stderr
    [text] = printed_text(tmp_path)
    for phrase in ("Измерим расход", "Загрузить ОС", "x < 3", "Ваттметр", "E = P × t"):
        assert phrase in text


def test_excess_pages_are_a_draft_only(tmp_path: Path) -> None:
    doc = json.loads(EXAMPLE.read_bytes())
    doc["stories"]["agents"]["blocks"] *= 6
    result = run_layout(variant(tmp_path, doc), tmp_path)
    assert result.returncode == 1
    info = report(tmp_path)
    assert info["status"] == "draft"
    assert len(info["pages"]) > 3
    assert any("limit" in error for error in info["errors"])
    assert list(tmp_path.glob("*/draft.pdf"))
    assert not list(tmp_path.glob("*/issue.pdf"))
    assert " | ERROR | file: layout | func: main | Issue 002" in result.stderr
    assert not result.stdout
    assert "Агенты обошли" not in result.stderr


@pytest.mark.parametrize(
    ("start", "end", "label"),
    [
        ("2026-12-17T00:00:00", "2026-12-18T00:00:00", "17 декабря"),
        ("2026-12-17T00:00:00", "2026-12-18T00:00:00.000001", "17–18 декабря"),
        ("2026-12-17T10:00:00", "2026-12-18T10:00:00", "17–18 декабря"),
        ("2026-12-25T10:00:00", "2027-01-01T00:00:00", "25–31 декабря"),
        ("2026-12-31T23:00:00", "2027-01-02T00:00:00", "31 декабря 2026 — 1 января 2027"),
        ("2028-02-28T08:00:00", "2028-03-01T00:00:00", "28–29 февраля"),
    ],
)
def test_footer_excludes_the_end_instant(start: str, end: str, label: str) -> None:
    issue = load_issue(EXAMPLE)
    issue.period = issue.period.model_validate({"start": start + "+03:00", "end": end + "+03:00"})
    assert period(issue) == label


@pytest.mark.parametrize(
    ("count", "with_heading", "page_count"), [(90, False, 3), (60, True, 2), (90, True, 3)]
)
def test_long_table_repeats_headings_and_keeps_each_row_once(
    tmp_path: Path, count: int, with_heading: bool, page_count: int
) -> None:
    doc = json.loads(EXAMPLE.read_bytes())
    table = {
        "type": "table",
        "columns": ["Серия", "Измерение"],
        "rows": [[f"T{i:03}", i] for i in range(count)],
        "caption": "Результаты измерений",
    }
    doc["stories"] = {
        "meter": {
            "role": "lead",
            "headline": "Датчик",
            "source_ids": ["pi-images"],
            "blocks": [table],
        },
    }
    doc["sections"] = [{"title": "Опыты", "story_ids": ["meter"]}]
    if with_heading:
        doc["stories"]["meter"]["blocks"].insert(0, {"type": "heading", "text": "Температура воды"})
    result = run_layout(variant(tmp_path, doc), tmp_path)
    assert result.returncode == 0, result.stderr
    pages = printed_text(tmp_path)
    assert len(pages) == page_count
    assert all("ИЗМЕРЕНИЕ" in text for text in pages)
    copy = " ".join(pages)
    assert copy.count("Температура воды") == int(with_heading)
    assert not with_heading or "Температура воды" in pages[0]
    assert copy.count("Результаты измерений") == 1
    assert "Результаты измерений" in pages[-1]
    assert all(copy.count(f"T{i:03}") == 1 for i in range(count))
    assert [p["qr_verified"] for p in report(tmp_path)["pages"]] == [0] * (page_count - 1) + [1]


def test_fractional_share_and_chart_follow_the_same_point(tmp_path: Path) -> None:
    doc = json.loads(EXAMPLE.read_bytes())
    doc["datasets"]["agent-share"]["points"][-1]["value"] = 74.5
    result = run_layout(variant(tmp_path, doc), tmp_path)
    assert result.returncode == 0, result.stderr
    front = printed_text(tmp_path)[0]
    # PDFium's reading order interleaves the oversized number and its caption.
    # Inspect the display type in PDF drawing order, independently of the chart.
    [pdf] = tmp_path.glob("*/issue.pdf")
    with pdfium.PdfDocument(pdf) as paper:
        page = paper[0]
        text = page.get_textpage()
        objects = page.get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_TEXT], textpage=text)
        display = "".join(obj.extract() for obj in objects if obj.get_font_size() > 90)
        assert display == "74,5%"
        text.close()
        page.close()
    assert "Ноябрь 2026 74,5%" in front
    assert "25,5" in front


def test_invalid_issue_never_publishes_or_echoes_private_content(tmp_path: Path) -> None:
    source = tmp_path / "issue.json"
    source.write_text('{"private": "Мой закрытый пост"}', encoding="utf-8")
    result = run_layout(source, tmp_path)
    assert result.returncode == 1
    assert " | ERROR | file: layout | " in result.stderr
    assert not result.stdout
    assert "invalid issue" in result.stderr.lower()
    assert "Мой закрытый пост" not in result.stderr
    assert "Traceback" not in result.stderr
    assert not list(tmp_path.rglob("*.pdf"))


def test_indivisible_block_keeps_a_readable_draft_and_no_ready_pdf(tmp_path: Path) -> None:
    doc = json.loads(EXAMPLE.read_bytes())
    doc["stories"] = {
        "letter": {
            "role": "lead",
            "origin": "note",
            "headline": "Письмо",
            "blocks": [
                {"type": "quote", "text": "Строка. " * 1800, "attribution": "Конец письма"},
            ],
        }
    }
    doc["sections"] = [{"title": "Почта", "story_ids": ["letter"]}]
    result = run_layout(variant(tmp_path, doc), tmp_path)
    assert result.returncode == 1
    assert "Строка" not in result.stderr
    assert not list(tmp_path.rglob("issue.pdf"))
    assert report(tmp_path)["status"] == "draft"
    [draft] = tmp_path.glob("*/draft.pdf")
    with PdfReader(draft) as pdf:
        content = " ".join(page.extract_text() for page in pdf.pages)
        assert content.count("Строка.") == 1800
        assert "Конец письма" in content
