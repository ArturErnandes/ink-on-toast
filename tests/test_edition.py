import json
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from common.edition import Issue, load_issue

EXAMPLE = Path("examples/002/issue.json")
type Document = dict[str, Any]


@pytest.fixture
def document() -> Document:
    return dict(json.loads(EXAMPLE.read_bytes()))


def test_002_keeps_all_copy_and_one_primary_link_per_story(document: Document) -> None:
    issue = load_issue(EXAMPLE)
    assert issue.model_dump(mode="json", exclude_unset=True) == document
    assert [len(section.story_ids) for section in issue.sections] == [1, 3, 3]
    assert sum(story.role == "brief" for story in issue.stories.values()) == 3
    links = [issue.primary_source(key) for key in issue.stories]
    assert len({source.url for source in links if source}) == 7


def test_a_share_can_name_what_is_counted_without_changing_the_chart_unit(
    document: Document,
) -> None:
    share = document["stories"]["agents"]["blocks"][0]
    share["counted_unit"] = "запросов"
    issue = Issue.model_validate(document)
    assert issue.model_dump(mode="json", exclude_unset=True) == document
    share["counted_unit"] = "  "
    with pytest.raises(ValidationError):
        Issue.model_validate(document)
    del share["counted_unit"]
    assert Issue.model_validate(document).model_dump(mode="json", exclude_unset=True) == document


@pytest.mark.parametrize("format_name", ["analysis", "weekly", "digest"])
def test_one_personal_story_can_fill_any_format(document: Document, format_name: str) -> None:
    document.update(
        format=format_name,
        period={"start": "2026-12-13T18:25:00Z", "end": "2026-12-17T08:00:00+03:00"},
        sections=[{"title": "Наблюдения", "story_ids": ["garden"]}],
        stories={
            "garden": {
                "role": "lead",
                "origin": "note",
                "headline": "Когда на подоконнике появляется первый лист",
                "blocks": [{"type": "paragraph", "text": "Первый лист появился в четверг."}],
            }
        },
    )
    del document["datasets"], document["sources"]
    issue = Issue.model_validate(document)
    assert issue.primary_source("garden") is None
    assert issue.period.end.isoformat() == "2026-12-17T08:00:00+03:00"


def test_collection_can_cite_older_sources_and_choose_its_primary_link(document: Document) -> None:
    document["sources"]["github-xcode"]["published_on"] = "2026-10-17"
    document["stories"]["copilot"].update(
        origin="collection", source_ids=["github-xcode", "openai-report"]
    )
    issue = Issue.model_validate(document)
    assert issue.primary_source("copilot") == issue.sources["github-xcode"]


def test_extended_blocks_round_trip_with_code_indentation(document: Document) -> None:
    blocks = [
        {"type": "quote", "text": "Проверим расход в простое.", "attribution": "Редакция"},
        {"type": "list", "ordered": True, "items": ["Загрузить ОС", "Измерить мощность"]},
        {"type": "code", "language": "python", "text": "if ready:\n    print(power)\n"},
        {
            "type": "diagram",
            "nodes": {"meter": "Ваттметр", "pi": "Плата"},
            "edges": [{"start": "meter", "end": "pi", "label": "Питание"}],
        },
        {"type": "formula", "expression": "E = P × t", "caption": "Энергия за сутки"},
    ]
    document["stories"]["pi-os"]["blocks"] = blocks
    issue = Issue.model_validate(document)
    assert [block.type for block in issue.stories["pi-os"].blocks] == [
        "quote",
        "list",
        "code",
        "diagram",
        "formula",
    ]
    assert issue.model_dump(mode="json", exclude_unset=True) == document


def test_share_and_chart_follow_a_single_value(document: Document) -> None:
    document["datasets"]["agent-share"]["points"][-1]["value"] = 74.5
    issue = Issue.model_validate(document)
    blocks = issue.stories["agents"].blocks
    share, chart = blocks[0], blocks[-1]
    assert share.type == "share" and chart.type == "chart"
    assert share.dataset_id == chart.dataset_id
    assert issue.datasets[chart.dataset_id].point(share.point_id).value == 74.5


@pytest.mark.parametrize(
    "block",
    [
        {"type": "html", "text": "<script></script>"},
        {"type": "paragraph", "text": "Текст", "width": 400},
        {"type": "paragraph", "text": " "},
        {"type": "heading", "text": ""},
        {"type": "table", "columns": ["A", "B"], "rows": [["a"]]},
        {"type": "table", "columns": ["A"], "rows": [[False]]},
        {"type": "timeline", "events": []},
        {"type": "quote", "text": "Нет автора"},
        {"type": "list", "items": []},
        {"type": "code", "language": "python", "text": "\n"},
        {"type": "formula", "expression": ""},
        {
            "type": "diagram",
            "nodes": {"a": "Вход", "b": "Выход"},
            "edges": [{"start": "a", "end": "z"}],
        },
    ],
)
def test_invalid_block_is_rejected(document: Document, block: Document) -> None:
    document["stories"]["duplex"]["blocks"] = [block]
    with pytest.raises(ValidationError, match="stories.duplex.blocks"):
        Issue.model_validate(document)


@pytest.mark.parametrize("path", ["../outside.svg", "/abs.png", r"..\win.svg", "https://a.b/a.jpg"])
def test_image_must_be_local(document: Document, path: str) -> None:
    document["stories"]["wisdom"]["blocks"][0]["path"] = path
    with pytest.raises(ValidationError, match="stories.wisdom.blocks"):
        Issue.model_validate(document)


def test_load_resolves_art_inside_the_issue_directory(tmp_path: Path) -> None:
    root = tmp_path / "002"
    (root / "art").mkdir(parents=True)
    example = root / "issue.json"
    example.write_bytes(EXAMPLE.read_bytes())
    image = root / "art" / "wisdom.svg"
    with pytest.raises(ValueError, match="wisdom.svg"):
        load_issue(example)

    outside = tmp_path / "unrelated.svg"
    outside.write_bytes((EXAMPLE.parent / "art" / "wisdom.svg").read_bytes())
    image.symlink_to(outside)
    with pytest.raises(ValueError, match="wisdom.svg"):
        load_issue(example)


def test_duplicate_json_keys_cannot_overwrite_an_article(tmp_path: Path) -> None:
    path = tmp_path / "issue.json"
    text = EXAMPLE.read_text(encoding="utf-8")
    path.write_text(text.replace('"stories": {', '"stories": {"agents": {},', 1))
    with pytest.raises(ValueError, match="duplicate"):
        load_issue(path)


def test_only_shares_are_bounded_by_one_hundred_percent(document: Document) -> None:
    document["stories"]["agents"]["blocks"].pop(0)
    document["datasets"]["agent-share"]["points"][1]["value"] = 125
    issue = Issue.model_validate(document)
    assert issue.datasets["agent-share"].points[1].value == 125


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("schema_version",), "2.0"),
        (("number",), True),
        (("format",), "daily"),
        (("date",), 0),
        (("period", "start"), 0),
        (("period", "end"), "2026-12-17T10:00:00"),
        (("period", "end"), "2026-12-10T21:00:00Z"),  # Equal to start, different offset
        (("period", "start"), "2026-12-17T05:01:00Z"),  # Later than end
        (("sections", 0, "story_ids"), ["absent"]),
        (("sections", 1, "story_ids"), ["copilot", "copilot", "duplex", "agent-mail"]),
        (("sections", 1, "story_ids"), ["agent-mail", "copilot", "duplex", "agents"]),
        (("sections", 1, "story_ids"), ["agent-mail", "duplex"]),  # Orphaned story
        (("stories", "agents", "role"), "article"),
        (("stories", "duplex", "role"), "lead"),
        (("stories", "agents", "source_ids"), []),
        (("stories", "agents", "source_ids"), ["unknown"]),
        (("stories", "copilot", "source_ids"), ["github-xcode", "github-xcode"]),
        (("stories", "agents", "headline"), " \n"),
        (("stories", "agents", "blocks"), []),
        (("stories", "agents", "page"), 1),
        (("stories", "copilot", "telegram_message_id"), 322),
        (("sources", "pi-images", "url"), "file:///tmp/input"),
        (("sources", "pi-images", "url"), "https://user:pass@example.org/"),
        (("datasets", "agent-share", "source_id"), "unknown"),
        (("datasets", "agent-share", "source_id"), "pi-images"),
        (("datasets", "agent-share", "points", 1, "id"), "nov-2025"),
        (("datasets", "agent-share", "points", 1, "value"), "38"),
        (("datasets", "agent-share", "points", 1, "value"), True),
        (("datasets", "agent-share", "points", 1, "value"), float("nan")),
        (("datasets", "agent-share", "points", 1, "value"), -1),
        (("datasets", "agent-share", "points", 2, "value"), 101),
        (("datasets", "agent-share", "unit"), "МБ"),
        (("stories", "agents", "blocks", 0, "point_id"), "missing"),
        (("stories", "agents", "blocks", 0, "dataset_id"), "missing"),
        (("stories", "agents", "blocks", -1, "dataset_id"), "missing"),
        (("stories", "agents", "blocks", 0, "value"), 71),
    ],
    ids=lambda value: ".".join(map(str, value)) if isinstance(value, tuple) else None,
)
def test_invalid_document_is_rejected(
    document: Document, path: tuple[str | int, ...], value: object
) -> None:
    current: Any = document
    for key in path[:-1]:
        current = current[key]
    current[path[-1]] = value
    with pytest.raises(ValidationError):
        Issue.model_validate(document)
