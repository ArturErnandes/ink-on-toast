"""Turn typed editorial blocks into safe, self-contained pieces of a page."""

import re
from html import escape
from typing import assert_never

from common.edition import Issue
from common.edition.blocks import Block, Heading, Paragraph, Table

from .graphics import chart, diagram, number, share


def prose(text: str) -> str:
    """Keep short Russian words on the line with the following word."""
    return re.sub(
        r"(?<!\w)([авикосуя]|во|со|по|на|из|от|за|до|не|но|об|их|кто|что) ",
        r"\1" + "\u00a0",
        escape(text),
        flags=re.I,
    )


def table(block: Table) -> str:
    def cell(value: str | float) -> str:
        return escape(value) if isinstance(value, str) else number(value)

    headings = "".join(f"<th>{escape(title)}</th>" for title in block.columns)
    rows = "".join(
        "<tr>" + "".join(f"<td>{cell(value)}</td>" for value in row) + "</tr>" for row in block.rows
    )
    return (
        f'<figure class="data"><table><thead class="mono"><tr>{headings}</tr></thead>'
        f"<tbody>{rows}</tbody></table><figcaption>{prose(block.caption or '')}"
        "</figcaption></figure>"
    )


def render(block: Block, issue: Issue) -> str:
    match block.type:
        case "paragraph":
            label = f"<strong>{escape(block.label)}.</strong> " if block.label else ""
            return f'<p class="{"aside" if label else "copy"}">{label}{prose(block.text)}</p>'
        case "heading":
            return f"<h3>{prose(block.text)}</h3>"
        case "chart":
            return chart(block, issue.datasets[block.dataset_id])
        case "share":
            stat, matrix = share(block, issue.datasets[block.dataset_id])
            return f'<div class="share">{stat}{matrix}</div>'
        case "image":
            return (
                f'<figure class="art"><img data-file="{escape(block.path)}" '
                f'alt="{escape(block.alt)}"><figcaption class="mono">'
                f"{escape(block.caption or '')}</figcaption></figure>"
            )
        case "table":
            return table(block)
        case "timeline":
            events = "".join(
                f"<div><b>{escape(e.label)}</b><span>{prose(e.text)}</span></div>"
                for e in block.events
            )
            return f'<div class="timeline">{events}</div>'
        case "quote":
            return (
                f"<blockquote>{prose(block.text)}"
                f"<cite>{escape(block.attribution)}</cite></blockquote>"
            )
        case "list":
            tag = "ol" if block.ordered else "ul"
            items = []
            for index, item in enumerate(block.items, 1):
                mark = f"{index}." if block.ordered else "•"
                items.append(f"<li><span>{mark}</span>{prose(item)}</li>")
            return f"<{tag}>{''.join(items)}</{tag}>"
        case "code":
            return (
                f'<div class="code"><div class="mono">{escape(block.language)}</div>'
                f"<pre>{escape(block.text)}</pre></div>"
            )
        case "diagram":
            return diagram(block)
        case "formula":
            return (
                f'<figure class="formula"><div>{escape(block.expression)}</div>'
                f"<figcaption>{prose(block.caption or '')}</figcaption></figure>"
            )
    assert_never(block)


def text_columns(blocks: list[Block], issue: Issue) -> str:
    """Pair adjacent paragraphs with their subheading; give each group a column."""
    parts: list[str] = []
    i = 0
    while i < len(blocks):
        if not isinstance(blocks[i], Heading):
            parts.append(render(blocks[i], issue))
            i += 1
            continue
        groups: list[str] = []
        while i < len(blocks) and isinstance(blocks[i], Heading) and len(groups) < 2:
            start = i
            i += 1
            while i < len(blocks) and isinstance(blocks[i], Paragraph):
                i += 1
            group = "".join(render(b, issue) for b in blocks[start:i])
            groups.append(f'<div class="body">{group}</div>')
        parts.append(f'<div class="columns">{"".join(groups)}</div>')
    return "".join(parts)
