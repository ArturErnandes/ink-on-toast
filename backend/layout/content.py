"""Compare the source issue with the copy Chromium actually laid out."""

from collections import defaultdict
from itertools import groupby
from typing import assert_never

from common.edition import Issue
from common.edition.issue import Section, Story

from .blocks.graphics import number
from .browser import PrintedPage

type Copy = dict[str, list[str]]


def expected_copy(story: Story, issue: Issue, section: Section | None) -> Copy:
    """Group by kind so a related chart can move without changing the article."""
    fields: Copy = defaultdict(list)
    if section:
        title = section.title
        if story.role == "lead" and story.topic:
            title += f" / {story.topic}"
        fields["sectionTitle"].append(title)
        if section.subtitle:
            fields["subtitle"].append(section.subtitle)
        if section.intro:
            fields["intro"].append(section.intro)
    fields["headline"].append(story.headline)
    if story.deck:
        fields["deck"].append(story.deck)
    for block in story.blocks:
        match block.type:
            case "paragraph":
                label = f"{block.label}. " if block.label else ""
                fields["prose"].append(label + block.text)
            case "heading":
                fields["prose"].append(block.text)
            case "image":
                fields["image"].append(block.path)
                if block.caption:
                    fields["imageCaption"].append(block.caption)
            case "table":
                fields["columns"].append("\n".join(block.columns))
                for row in block.rows:
                    fields["cells"].extend(v if isinstance(v, str) else number(v) for v in row)
                if block.caption:
                    fields["tableCaption"].append(block.caption)
            case "share":
                value = issue.datasets[block.dataset_id].point(block.point_id).value
                fields["share"].extend(
                    [
                        f"{number(value)}%",
                        block.caption,
                        f"{number(value)} {block.label}",
                        f"{number(round(100 - value, 10))} {block.remainder_label}",
                        f"из 100 {block.counted_unit or ''}",
                    ]
                )
            case "chart":
                data = issue.datasets[block.dataset_id]
                fields["chart"].extend([block.title, block.subtitle or ""])
                for point in data.points:
                    fields["chart"].extend([point.label, number(point.value) + data.unit])
                if block.caption:
                    fields["chart"].append(block.caption)
            case "timeline":
                for event in block.events:
                    fields["timeline"].extend([event.label, event.text])
            case "quote":
                fields["quote"].append(block.text + block.attribution)
            case "list":
                for index, item in enumerate(block.items, 1):
                    fields["list"].append((f"{index}." if block.ordered else "•") + item)
            case "code":
                fields["language"].append(block.language)
                fields["code"].append(block.text)
            case "diagram":
                linked: set[str] = set()
                for edge in block.edges:
                    linked.update((edge.start, edge.end))
                    fields["diagram"].extend(
                        [block.nodes[edge.start], edge.label or "", block.nodes[edge.end]]
                    )
                fields["diagram"].extend(v for k, v in block.nodes.items() if k not in linked)
                if block.caption:
                    fields["diagram"].append(block.caption)
            case "formula":
                fields["formula"].append(block.expression)
                if block.caption:
                    fields["formula"].append(block.caption)
            case _:
                assert_never(block)
    return fields


def normalized(copy: Copy) -> Copy:
    result: Copy = {}
    for field, values in copy.items():
        if field == "code":
            result[field] = [v.replace("\r\n", "\n").replace("\r", "\n") for v in values]
            continue
        texts = [" ".join(value.split()) for value in values]
        if field == "prose":
            # Pagination may cut a paragraph between words.
            texts = [" ".join(texts)]
        elif field in ("headline", "columns"):
            # Continuations repeat the headline and the table column names.
            texts = [key for key, _ in groupby(texts)]
        result[field] = texts
    return result


def check_copy(issue: Issue, pages: list[PrintedPage]) -> list[str]:
    printed: dict[str, Copy] = defaultdict(lambda: defaultdict(list))
    for page in pages:
        for key, fields in zip(page["stories"], page["copy"], strict=True):
            for name, values in fields.items():
                printed[key][name].extend(values)

    errors = []
    starts = {s.story_ids[0]: s for s in issue.sections}
    for key, story in issue.stories.items():
        expected = normalized(expected_copy(story, issue, starts.get(key)))
        actual = normalized(printed[key])
        # Do not echo private copy into reports, logs or future bot messages.
        for field in sorted(expected.keys() | actual.keys()):
            if expected.get(field) != actual.get(field):
                errors.append(f"{key}: {field} differs from the issue")
    return errors
