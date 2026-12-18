"""Vector artwork. No model, remote fonts or raster snapshots of text."""

from functools import lru_cache
from html import escape

import qrcode

from common.edition.blocks import Chart, Diagram, Share
from common.edition.issue import Dataset


def number(value: float | int) -> str:
    return f"{value:,}".replace(",", "\u00a0").replace(".", ",").removesuffix(",0")


@lru_cache(maxsize=64)
def qr_code(url: str) -> str:
    qr = qrcode.QRCode(border=4, error_correction=qrcode.constants.ERROR_CORRECT_M)
    qr.add_data(url)
    cells = qr.get_matrix()
    size = len(cells)
    path = "".join(
        f"M{x} {y}h1v1h-1z" for y, row in enumerate(cells) for x, ink in enumerate(row) if ink
    )
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {size} {size}" '
        'shape-rendering="crispEdges">'
        f'<path d="{path}"/></svg>'
    )


def share(block: Share, data: Dataset) -> tuple[str, str]:
    value = data.point(block.point_id).value
    share_text = number(value)
    stat = (
        f'<div class="stat"><strong data-fit>{share_text}%</strong>'
        f"<p>{escape(block.caption)}</p></div>"
    )
    # Each mark represents one percentage point. Keep the exact figure in the key.
    terminal = (
        '<g fill="var(--blue)"><rect width="17" height="11" rx="2.3"/>'
        '<path d="M3.3 2.8l3.2 2.7-3.2 2.7M8.2 8.2h5" stroke="white" '
        'stroke-width="1.25" fill="none"/></g>'
    )
    chat = (
        '<g fill="white"><path fill="var(--orange)" d="M5 0h7a5 5 0 0 1 0 10H6l-4 2 '
        '1.2-2.5A5 5 0 0 1 5 0Z"/>'
        + "".join(f'<circle cx="{x}" cy="5" r=".9"/>' for x in (5, 8.5, 12))
        + "</g>"
    )
    marks = "".join(
        f'<g transform="translate({i % 10 * 26} {i // 10 * 13})">'
        f"{terminal if i < round(value) else chat}</g>"
        for i in range(100)
    )
    unit = f" {escape(block.counted_unit)}" if block.counted_unit else ""
    matrix = (
        '<div class="matrix"><svg viewBox="0 0 251 129" aria-hidden="true">'
        f'{marks}</svg><div class="key mono">'
        f"<span><b>{share_text}</b> {escape(block.label)}</span>"
        f"<span><b>{number(round(100 - value, 10))}</b> {escape(block.remainder_label)}</span>"
        f"<span>из 100{unit}</span></div></div>"
    )
    return stat, matrix


def chart(block: Chart, data: Dataset) -> str:
    low = min(0, *(p.value for p in data.points))
    high = max(0, *(p.value for p in data.points))
    if data.unit == "%" and low >= 0:
        high = max(high, 100)
    span = high - low or 1
    rows = []
    for p in data.points:
        start = (min(0, p.value) - low) / span * 100
        extent = abs(p.value) / span * 100
        rows.append(
            f'<span>{escape(p.label)}</span><i><i style="left:{start:.5f}%;'
            f'width:{extent:.5f}%"></i></i><b>{number(p.value)}{escape(data.unit)}</b>'
        )
    return (
        '<figure class="chart"><div class="meta mono">'
        f"<span>{escape(block.title)}</span><span>{escape(block.subtitle or '')}</span></div>"
        f'<div class="bars">{"".join(rows)}</div>'
        f"<figcaption>{escape(block.caption or '')}</figcaption></figure>"
    )


def diagram(block: Diagram) -> str:
    # Each edge stays readable even when the graph branches or contains a cycle.
    def node(key: str) -> str:
        return f'<span class="node">{escape(block.nodes[key])}</span>'

    linked = {key for edge in block.edges for key in (edge.start, edge.end)}
    edges = "".join(
        f'<div class="edge">{node(edge.start)}<span class="arrow">'
        f"{escape(edge.label or '')}</span>{node(edge.end)}</div>"
        for edge in block.edges
    )
    others = "".join(node(k) for k in block.nodes if k not in linked)
    return (
        f'<figure class="diagram">{edges}{others}'
        f"<figcaption>{escape(block.caption or '')}</figcaption></figure>"
    )
