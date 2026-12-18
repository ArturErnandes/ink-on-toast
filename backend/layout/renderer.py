"""Build printed matter from the issue, without page coordinates or story IDs in CSS."""

from dataclasses import dataclass
from datetime import date, timedelta
from html import escape

from common.edition import Issue
from common.edition.blocks import Block, Chart, Image, Share, Timeline
from common.edition.issue import Section

from .blocks import prose, render, text_columns
from .blocks.graphics import share

DAYS = ("понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье")
MONTHS = (
    "января",
    "февраля",
    "марта",
    "апреля",
    "мая",
    "июня",
    "июля",
    "августа",
    "сентября",
    "октября",
    "ноября",
    "декабря",
)
FORMATS = {"weekly": "номер недели", "digest": "дайджест", "analysis": "разбор"}


@dataclass(frozen=True)
class Part:
    key: str
    section: Section
    ordinal: int
    blocks: list[Block]
    continued: bool = False
    last: bool = True


def day(d: date) -> str:
    return f"{d.day} {MONTHS[d.month - 1]}"


def period(issue: Issue) -> str:
    # The selection interval is [start, end). Midnight belongs to the next issue.
    a = issue.period.start.date()
    b = (issue.period.end - timedelta.resolution).date()
    if a == b:
        return day(a)
    if a.year != b.year:
        return f"{day(a)} {a.year} — {day(b)} {b.year}"
    if a.month == b.month:
        return f"{a.day}–{day(b)}"
    return f"{day(a)} — {day(b)}"


def sheet(issue: Issue, label: str, index: int, count: int, content: str) -> str:
    marks = '<span class="inks"><i></i><i></i><i></i></span>'
    return (
        '<section class="sheet"><header>'
        '<div class="brand"><img data-file="@toast" alt="">Ink on Toast</div>'
        f'<div class="folio mono">№ {issue.number:03}　/　{DAYS[issue.date.weekday()]}'
        f"　/　{issue.date:%d.%m.%Y}<div>{FORMATS[issue.format]}　　 {index:02} / {count:02}"
        "</div></div></header>"
        f'<main>{content}</main><footer class="mono">Ink on Toast{marks}'
        f"<strong>{escape(label)}</strong><span>{period(issue)}</span>{marks}"
        f"<span>{index:02} из {count:02}</span></footer></section>"
    )


def section_head(issue: Issue, part: Part) -> str:
    if part.ordinal != 1 or part.continued:
        return ""
    section = part.section
    role = issue.stories[part.key].role
    title = escape(section.title)
    sub = escape(section.subtitle or "")
    intro = f"<p>{prose(section.intro)}</p>" if section.intro else ""
    if role == "brief":
        return (
            f'<div class="kicker"><h2>{title}</h2></div>'
            + (f'<p class="mono">{sub}</p>' if sub else "")
            + intro
        )
    if role == "lead":
        return (f'<p class="mono">{sub}</p>' if sub else "") + intro
    return (
        f'<div class="section"><div><h2>{title}</h2><span class="mono">{sub}</span></div>'
        f"{intro}</div>"
    )


def credit(issue: Issue, part: Part, *, timeline: bool = False) -> str:
    primary = issue.primary_source(part.key)
    if not part.last:
        return '<div class="continued mono">Продолжение на следующей полосе</div>'
    if not primary:
        return ""
    label = primary.author or primary.publisher
    detail = primary.published_on.strftime("%d.%m.%Y") if primary.published_on else ""
    if primary.author:
        detail = f"{primary.publisher}   /   {detail}".rstrip(" /")
    if timeline:
        detail = f" / {day(primary.published_on)}" if primary.published_on else ""
    name = f'<span>{escape(label)}<small class="mono">{escape(detail)}</small></span>'
    link = (
        f'<a class="source" data-source="{part.key}" href="{escape(str(primary.url))}" '
        f'aria-label="{escape(label)}"><img class="qr" data-file="@qr-{part.key}" alt="">'
    )
    # A display:contents anchor has no box for Chromium to turn into a PDF link.
    return f"{link}</a>{name}" if timeline else f"{link}{name}</a>"


def metadata(issue: Issue, part: Part) -> str:
    story = issue.stories[part.key]
    main = story.role == "lead"
    name = part.section.title if main else f"{part.ordinal:02}"
    left = [name, story.topic or ""]
    if part.continued:
        left.append("продолжение")
    primary = issue.primary_source(part.key)
    right = [story.location or ""]
    if primary:
        if main:
            right.append(primary.title)
        if primary.published_on:
            right.append(primary.published_on.strftime("%d.%m.%Y" if main else "%d.%m.%y"))
    section_start = (
        " data-section-title" if main and part.ordinal == 1 and not part.continued else ""
    )
    return (
        f'<div class="meta mono"><span{section_start}>'
        + "　　/　　".join(escape(s) for s in left if s)
        + "</span><span>"
        + "　　 ".join(escape(s) for s in right if s)
        + "</span></div>"
    )


def related_chart(part: Part) -> bool:
    blocks = part.blocks
    return (
        isinstance(blocks[0], Share)
        and isinstance(blocks[-1], Chart)
        and blocks[0].dataset_id == blocks[-1].dataset_id
    )


def article(issue: Issue, part: Part, mode: str) -> str:
    story = issue.stories[part.key]
    blocks = list(part.blocks)
    headline = f"<h1>{prose(story.headline)}</h1>"
    deck = f'<p class="deck">{prose(story.deck)}</p>' if story.deck and not part.continued else ""
    opening = headline + deck
    meta = "" if story.role == "brief" else metadata(issue, part)
    ending = credit(issue, part)
    if mode == "split":
        # The share and its chart speak about the same dataset. Move them together.
        first = blocks.pop(0)
        assert isinstance(first, Share)
        stat, matrix = share(first, issue.datasets[first.dataset_id])
        graph = render(blocks.pop(), issue)
        if deck and part.last and ending:
            deck = f'<div class="deck-credit">{deck}{ending}</div>'
            ending = ""
        opening = (
            f'<div class="duo">{stat}{headline}</div>{deck}'
            f'<div class="duo figures">{matrix}{graph}</div>'
        )
    elif blocks and isinstance(blocks[-1], (Timeline, Chart)) and story.role != "brief":
        item = blocks.pop()
        figure = render(item, issue)
        kind = "chronology" if isinstance(item, Timeline) else "trend"
        source = credit(issue, part, timeline=isinstance(item, Timeline))
        ending = f'<div class="end {kind}">{figure}{source}</div>'

    if mode == "feature":
        image = render(blocks.pop(0), issue)
        copy = text_columns(blocks, issue)
        center = (
            f'<div class="feature-body">{image}<div>{opening}<div class="body">{copy}</div>'
            "</div></div>"
        )
    else:
        body = (
            text_columns(blocks, issue)
            if story.role == "lead"
            else "".join(render(b, issue) for b in blocks)
        )
        center = f'{opening}<div class="body">{body}</div>'
    return (
        f'<article class="{story.role} {mode}" data-story="{part.key}">'
        f"{meta}{center}{ending}</article>"
    )


def has_picture(part: Part) -> bool:
    return isinstance(part.blocks[0], Image)
