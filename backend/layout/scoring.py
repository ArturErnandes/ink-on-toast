"""Bounded search over adjacent, measured rows. No publication-specific layouts."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Row:
    stop: int
    html: str
    height: float
    cost: float


@dataclass(frozen=True)
class Plan:
    pages: tuple[tuple[Row, ...], ...] = ((),)
    height: float = 0
    cost: float = 0

    def append(self, row: Row) -> "Plan":
        return Plan(
            (*self.pages[:-1], (*self.pages[-1], row)),
            self.height + row.height,
            self.cost + row.cost,
        )

    def close_page(self, available: float) -> "Plan":
        # Trading a little space on each sheet is better than a nearly empty last sheet.
        unused = max(0, 1 - self.height / available)
        return Plan((*self.pages, ()), 0, self.cost + 55 * unused**2)


def best_pages(options: list[list[Row]], available: float) -> tuple[tuple[Row, ...], ...]:
    """Retain a few alternatives per reading position, including room for the next row."""
    at: list[list[Plan]] = [[] for _ in range(len(options) + 1)]
    at[0].append(Plan())
    for i, rows in enumerate(options):
        # Rounding heights can discard the only plan that fits the next story.
        keep: dict[tuple[int, float], Plan] = {}
        for plan in at[i]:
            key = len(plan.pages), plan.height
            if key not in keep or plan.cost < keep[key].cost:
                keep[key] = plan
        frontier = sorted(keep.values(), key=lambda p: (len(p.pages), p.cost))[:24]
        if len(keep) > len(frontier):
            frontier.append(min(keep.values(), key=lambda p: (len(p.pages), p.height)))
        # All paths that break here have the same room on their next sheet.
        closed = [p.close_page(available) for p in keep.values() if p.height]
        if closed:
            frontier.append(min(closed, key=lambda p: (len(p.pages), p.cost)))
        for row in rows:
            for prev in frontier:
                if prev.height + row.height <= available:
                    at[row.stop].append(prev.append(row))
        at[i].clear()

    if not at[-1]:
        raise ValueError("No row fits in the printable area")
    best = min(at[-1], key=lambda p: (len(p.pages), p.close_page(available).cost))
    return best.pages
