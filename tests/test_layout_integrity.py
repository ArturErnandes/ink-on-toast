"""Protect the boundary between the editorial issue and the printable file."""

import json
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

from common.edition import Issue, load_issue
from layout import __main__ as cli
from layout.browser import Press, chromium
from layout.checks import verify
from layout.compositor import candidates, compose, reading_order
from layout.content import check_copy
from layout.renderer import sheet

ALBUM = Path("examples/004")
EXTENDED = ALBUM / "issue-extended.json"


def test_full_width_lead_fits_a_long_title_without_losing_copy(tmp_path: Path) -> None:
    path = Path("examples/005/issue.json")
    issue = load_issue(path)
    story = issue.stories["puzzle"]
    # Open with the first paragraph so the illustration stays below the title.
    story.blocks = [story.blocks[2], *story.blocks[:2], *story.blocks[3:8], story.blocks[-1]]
    short = next(candidates(issue, reading_order(issue), 0)).html
    story.headline = "Восстановление документов Эпштейна с помощью Astra"
    long = next(candidates(issue, reading_order(issue), 0)).html
    with chromium(issue, path.parent) as press:
        assert [m["lines"] for m in press.measure([short, long])] == [1, 2]
        pdf, plan = press.print_pages(compose(issue, press))
        title = press.page.locator(".lead.plain > h1")
        height = title.evaluate("el => el.getBoundingClientRect().height")
        assert height <= press.height / 8
    assert [page["stories"] for page in plan] == [["puzzle"], ["suit", "voices", "review"]]
    pages, errors = verify(issue, pdf, plan, tmp_path)
    assert not errors
    assert [page["qr_verified"] for page in pages] == [1, 3]


def test_missing_occurrence_of_each_block_type_is_detected() -> None:
    path = Path("examples/002/issue.json")
    doc = json.loads(path.read_bytes())
    doc["stories"]["agents"]["blocks"][-1:-1] = [
        {"type": "quote", "text": "Результат", "attribution": "Автор"},
        {"type": "list", "items": ["Проверить", "Сравнить"]},
        {"type": "code", "language": "python", "text": "if x < 3:\n    print(x)"},
        {
            "type": "diagram",
            "nodes": {"a": "Плата", "b": "Принтер"},
            "edges": [{"start": "a", "end": "b"}],
        },
        {"type": "formula", "expression": "n × n"},
    ]
    issue = Issue.model_validate(doc)
    with chromium(issue, path.parent) as press:
        _, plan = press.print_pages(compose(issue, press))
    assert not check_copy(issue, plan)

    checked: set[str] = set()
    for key, story in issue.stories.items():
        for index, block in enumerate(story.blocks):
            if block.type in checked:
                continue
            # One copy still appears on the page. A substring check would pass.
            expected = issue.model_copy(deep=True)
            expected.stories[key].blocks.insert(index, block)
            assert check_copy(expected, plan), block.type
            checked.add(block.type)
    assert len(checked) == 12


def test_source_check_catches_a_substitution_even_with_the_same_characters(tmp_path: Path) -> None:
    source = load_issue(EXTENDED)
    with chromium(source, ALBUM) as press:
        pdf, plan = press.print_pages(compose(source, press))
    story = source.stories["mixtape"]
    story.headline = "Spotify Сторона Б"
    assert verify(source, pdf, plan, tmp_path)[1]
    story.headline = "Сторона Б Spotify"
    table = next(block for block in story.blocks if block.type == "table")
    table.rows[0][1], table.rows[1][1] = table.rows[1][1], table.rows[0][1]
    assert verify(source, pdf, plan, tmp_path)[1]


def test_a_caption_or_section_introduction_cannot_silently_disappear() -> None:
    source = load_issue(EXTENDED)
    with chromium(source, ALBUM) as press:
        _, plan = press.print_pages(compose(source, press))
    for field in ("intro", "subtitle", "title"):
        changed = source.model_copy(deep=True)
        setattr(changed.sections[0], field, "Недостающий текст")
        assert check_copy(changed, plan)

    image = next(b for b in source.stories["mixtape"].blocks if b.type == "image")
    image.caption = "Недостающая подпись"
    assert check_copy(source, plan)


def test_moving_the_related_chart_does_not_change_the_source_order_in_the_audit() -> None:
    path = Path("examples/002/issue.json")
    doc = json.loads(path.read_bytes())
    story = doc["stories"]["agents"]
    share, *_, chart = story["blocks"]
    story["blocks"] = [share, {**chart, "title": "Сопоставление"}, chart]
    doc["stories"] = {"agents": story}
    doc["sections"] = [{"title": "Цифры", "story_ids": ["agents"]}]
    issue = Issue.model_validate(doc)
    row = next(c for c in candidates(issue, reading_order(issue), 0) if c.mode == "split")
    with chromium(issue, path.parent) as press:
        _, plan = press.print_pages([sheet(issue, "Цифры", 1, 1, row.html)])
    assert not check_copy(issue, plan)


def test_shorter_issue_cannot_pass_as_the_extended_issue(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def shorter(issue: Issue, press: Press) -> list[str]:
        # A consistent HTML/PDF pair with the right story and QR but a missing sentence.
        return compose(load_issue(ALBUM / "issue.json"), press)

    monkeypatch.setattr(cli, "compose", shorter)
    monkeypatch.setattr(sys, "argv", ["layout", str(EXTENDED), "-o", str(tmp_path)])
    assert cli.main() == 1
    [report] = tmp_path.glob("*/report.json")
    data = json.loads(report.read_bytes())
    assert data["status"] == "draft"
    assert data["pages"][0]["qr_verified"] == 1
    assert any("mixtape" in error for error in data["errors"])
    assert "Spotify просит" not in report.read_text() + capsys.readouterr().err
    assert report.with_name("draft.pdf").is_file()
    assert not report.with_name("issue.pdf").exists()


def test_split_paragraph_preserves_all_words_and_prints_its_label_once(tmp_path: Path) -> None:
    issue = load_issue(EXTENDED)
    text = " ".join(f"слово{i:04}" for i in range(740))
    doc = issue.model_dump()
    doc["stories"]["mixtape"]["blocks"] = [{"type": "paragraph", "text": text, "label": "Итог"}]
    issue = Issue.model_validate(doc)
    with chromium(issue, ALBUM) as press:
        pdf, plan = press.print_pages(compose(issue, press))
    reports, errors = verify(issue, pdf, plan, tmp_path)
    assert not errors
    assert len(reports) == 2
    assert sum(pg["text"].count("Итог.") for pg in plan) == 1
    assert sum(pg["text"].count("слово") for pg in plan) == 740


@pytest.mark.parametrize("target", ["issue.pdf", "report.json"])
def test_failed_publication_never_marks_a_draft_as_ready(
    target: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fail = True

    def inject(original: Callable[[Path, Path], Path]) -> Callable[[Path, Path], Path]:
        def move(src: Path, dst: Path) -> Path:
            nonlocal fail
            if fail and src.parent.parent == tmp_path and dst.name == target:
                fail = False
                raise PermissionError("test publish failure")
            return original(src, dst)

        return move

    monkeypatch.setattr(Path, "rename", inject(Path.rename))
    monkeypatch.setattr(Path, "replace", inject(Path.replace))
    monkeypatch.setattr(sys, "argv", ["layout", str(EXTENDED), "-o", str(tmp_path)])
    assert cli.main() == 1
    assert not fail
    [report] = tmp_path.glob("*/report.json")
    data = json.loads(report.read_bytes())
    assert data["status"] == "draft"
    assert data["errors"]
    assert report.with_name("draft.pdf").is_file()
    assert not report.with_name("issue.pdf").exists()
    assert not list(report.parent.glob("*.tmp"))
