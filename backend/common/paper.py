"""Physical constraints shared by layout and delivery."""

MAX_PAGES = 3
A4_POINTS = (210 * 72 / 25.4, 297 * 72 / 25.4)


def is_a4(size: tuple[float, float]) -> bool:
    return all(abs(a - b) <= 1 for a, b in zip(size, A4_POINTS, strict=True))
