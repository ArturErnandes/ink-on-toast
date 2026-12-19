"""Build small sets of local compositions and paginate measured results."""

from collections.abc import Iterator
from dataclasses import dataclass, replace

from common.edition import Issue
from common.edition.blocks import Heading, Image, Paragraph, Table

from .browser import Press
from .renderer import Part, article, has_picture, related_chart, section_head, sheet
from .scoring import Row, best_pages


class OversizedBlock(Exception):
    """The material can be proofread, but cannot be placed on a printable sheet."""


@dataclass(frozen=True)
class Candidate:
    start: int
    stop: int
    html: str
    cost: float
    mode: str


def candidates(issue: Issue, parts: list[Part], i: int) -> Iterator[Candidate]:
    part = parts[i]
    role = issue.stories[part.key].role
    title = section_head(issue, part)

    def variants(
        group: list[Part], mode: str, widths: tuple[int, ...], cost: float
    ) -> Iterator[Candidate]:
        tracks = " ".join(f"minmax(0,{width}fr)" for width in widths)
        style = (
            "--picture:" + tracks + ";--tracks:100%" if mode == "feature" else "--tracks:" + tracks
        )
        stories = "".join(article(issue, item, mode) for item in group)
        rhythms = [("", 0), (" dense", 2)]
        if role == "lead" and mode == "plain" and can_reflow(part):
            # Give spare room to the copy if a more compact title frees up space.
            rhythms.append((" roomy", 1))
            # Try redistributing copy and borrowing space from art before splitting.
            rhythms.extend([(" fit", 3), (" fit dense", 4)])
        for rhythm, price in rhythms:
            html = (
                f'<div class="strip{rhythm}" style="{style}">{title}'
                f'<div class="grid">{stories}</div></div>'
            )
            yield Candidate(i, i + len(group), html, cost + price, mode)

    if role == "lead":
        yield from variants([part], "plain", (1,), 0)
        if related_chart(part):
            yield from variants([part], "split", (1,), 3)
    else:
        yield from variants([part], "plain", (1,), 10 if role == "brief" else 7)

    if role != "brief" and has_picture(part):
        for left in (50, 45, 54):
            yield from variants([part], "feature", (left, 100 - left), abs(left - 50) / 5)

    if role == "lead" or part.continued or not part.last:
        return
    for size in range(2, (3 if role == "brief" else 2) + 1):
        group = parts[i : i + size]
        if len(group) < size or any(
            x.section is not part.section
            or issue.stories[x.key].role != role
            or not x.last
            or x.continued
            for x in group
        ):
            break
        if size == 3:
            yield from variants(group, "plain", (1, 1, 1), 0)
        else:
            for left in (50, 49, 51, 46, 54):
                cost = (2 if role == "brief" else 0) + abs(left - 50) / 4
                yield from variants(group, "plain", (left, 100 - left), cost)


def can_reflow(part: Part) -> bool:
    return (
        any(isinstance(b, Image) for b in part.blocks)
        or sum(isinstance(b, Heading) for b in part.blocks) >= 2
    )


def split_table(table: Table, part: Part, issue: Issue, press: Press) -> tuple[Part, Part] | None:
    """Keep the subheading on the first sheet and the column names on every sheet."""

    def first_rows(count: int) -> Part:
        prefix = table.model_copy(update={"rows": table.rows[:count], "caption": None})
        return replace(part, blocks=[*part.blocks[:-1], prefix], last=False)

    low, high = 0, len(table.rows)
    while high - low > 1:
        cut = (low + high) // 2
        forms = [c.html for c in candidates(issue, [first_rows(cut)], 0)]
        if any(m["height"] <= press.height - 1 for m in press.measure(forms)):
            low = cut
        else:
            high = cut
    if not low:
        return None
    after = table.model_copy(update={"rows": table.rows[low:]})
    return first_rows(low), replace(part, blocks=[after], continued=True)


def divide(part: Part, issue: Issue, press: Press) -> tuple[Part, Part] | None:
    """Break a long story between units; keep subheads attached to their first paragraph."""
    blocks = part.blocks
    cuts = [i for i in range(1, len(blocks)) if not isinstance(blocks[i - 1], Heading)]
    if cuts:
        cut = min(cuts, key=lambda x: abs(2 * x - len(blocks)))
        left, right = blocks[:cut], blocks[cut:]
    elif isinstance(blocks[-1], Table):
        # With no legal cut, any preceding blocks are its attached subheadings.
        return split_table(blocks[-1], part, issue, press)
    elif isinstance(blocks[-1], Paragraph) and len(blocks[-1].text.split()) > 1:
        paragraph = blocks[-1]
        words = paragraph.text.split()
        middle = len(words) // 2
        left = [*blocks[:-1], paragraph.model_copy(update={"text": " ".join(words[:middle])})]
        right = [Paragraph(type="paragraph", text=" ".join(words[middle:]))]
    else:
        return None
    return replace(part, blocks=left, last=False), replace(part, blocks=right, continued=True)


def reading_order(issue: Issue) -> list[Part]:
    return [
        Part(key, section, n, issue.stories[key].blocks)
        for section in issue.sections
        for n, key in enumerate(section.story_ids, 1)
    ]


def proof(issue: Issue) -> str:
    """Let Chromium flow the original copy for diagnosis only."""
    stories = "".join(
        section_head(issue, part) + article(issue, part, "plain") for part in reading_order(issue)
    )
    return f'<div class="proof"><h2>Черновик · № {issue.number:03}</h2>{stories}</div>'


def compose(issue: Issue, press: Press) -> list[str]:
    parts = reading_order(issue)
    available = press.height - 1  # allow for sub-pixel rounding at CSS page breaks
    while True:
        choices = [c for i in range(len(parts)) for c in candidates(issue, parts, i)]
        metrics = press.measure([c.html for c in choices])
        rows: list[list[Row]] = [[] for _ in parts]
        for c, m in zip(choices, metrics, strict=True):
            if m["height"] > available:
                continue
            # A large number and headline side by side can save a second headline line.
            cost = c.cost + m["imbalance"] / 48
            if c.mode == "plain" and m["lines"] > 1:
                cost += 5
            rows[c.start].append(Row(c.stop, c.html, m["height"], cost))

        # Resolve oversized material before searching across sheets. No cut article is
        # ever silently dropped. Its QR belongs to the final fragment only.
        too_tall = [i for i, group in enumerate(rows) if not group]
        if not too_tall:
            break
        for i in reversed(too_tall):
            pair = divide(parts[i], issue, press)
            if not pair:
                raise OversizedBlock(f"{parts[i].key}: indivisible block exceeds one page")
            parts[i : i + 1] = pair

    plans = best_pages(rows, available)
    pages = []
    start = 0
    for index, plan in enumerate(plans, 1):
        label = parts[start].section.title
        content = "".join(row.html for row in plan)
        pages.append(sheet(issue, label, index, len(plans), content))
        start = plan[-1].stop
    return pages
