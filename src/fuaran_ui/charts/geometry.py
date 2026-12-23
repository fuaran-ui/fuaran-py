"""Where a treemap's tiles and a flow diagram's nodes and ribbons stand (Phase 3130, D95), and
what the rings of a map's region hold (Phase 3131, D96): the twin of the reference host's
``ChartGeometry``.

Every host draws these to the byte, so nothing here but adds, subtracts, multiplies and
divides, in the order it is written, and every sort is stable: what is equal keeps the order
it came in. Nothing is rounded here; the lowering rounds once, as it draws.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass

# ── Tiles ────────────────────────────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class Box:
    """A rectangle by its edges, so that two that touch share one number."""

    x0: float
    y0: float
    x1: float
    y1: float

    @property
    def width(self) -> float:
        return self.x1 - self.x0

    @property
    def height(self) -> float:
        return self.y1 - self.y0


def sum_of(values: Sequence[float]) -> float:
    """Values added up in the order they come. The built-in ``sum`` keeps what each addition
    loses, which no other host's does."""
    total = 0.0
    for v in values:
        total += v
    return total


def _worst(length: float, total: float, least: float, greatest: float) -> float:
    """The worst of a strip's shapes: the greater of the long side over the short, over its
    tiles, given the strip's areas' sum, least and greatest, and its length."""
    side = length * length

    def over(a: float, b: float) -> float:
        # Areas too small to square leave nothing to divide by.
        return a / b if b != 0.0 else math.inf

    return max(over(side * greatest, total * total), over(total * total, side * least))


def tiles_in(box: Box, values: Sequence[float]) -> list[Box]:
    """Tiles filling a box, each with its share of the area. ``values`` are above zero; the
    answer is in their order. The largest is laid first, in strips along the box's shorter
    side, and a strip takes the next tile while its worst shape is no worse for it. The last
    strip takes what is left of the box and the last tile what is left of its strip, so the
    tiles leave no gap and never overlap."""
    count = len(values)
    placed = [box] * count
    order = sorted(range(count), key=lambda i: -values[i])
    total = sum_of(values)
    area = max(0.0, box.width) * max(0.0, box.height)
    areas = [values[i] / total * area for i in order]
    left = box
    first = 0
    while first < count:
        across = left.width >= left.height
        length = left.height if across else left.width
        last = first
        held = areas[first]
        while length > 0.0 and last + 1 < count:
            following = areas[last + 1]
            now = _worst(length, held, areas[last], areas[first])
            if not (following > 0.0 and _worst(length, held + following, following, areas[first]) <= now):
                break
            last += 1
            held += following
        if last == count - 1:
            thickness = left.width if across else left.height
        else:
            thickness = held / length if length > 0.0 else 0.0
        at = left.y0 if across else left.x0
        ends = left.y1 if across else left.x1
        for k in range(first, last + 1):
            if k == last:
                till = ends
            else:
                till = min(ends, at + areas[k] / held * length) if held > 0.0 else at
            placed[order[k]] = (
                Box(left.x0, at, left.x0 + thickness, till) if across else Box(at, left.y0, till, left.y0 + thickness)
            )
            at = till
        left = (
            Box(left.x0 + thickness, left.y0, left.x1, left.y1)
            if across
            else Box(left.x0, left.y0 + thickness, left.x1, left.y1)
        )
        first = last + 1
    return placed


# ── Flows ────────────────────────────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class Link:
    """A flow between two nodes, by their places in the list of nodes."""

    source: int
    target: int
    value: float


@dataclass(frozen=True, slots=True)
class FlowNode:
    #: Its column, from 0 at the left.
    column: int
    #: The greater of what enters and what leaves: what it is drawn at.
    size: float
    entering: float
    leaving: float
    y0: float
    y1: float


@dataclass(frozen=True, slots=True)
class FlowRibbon:
    """Where a ribbon's upper edge leaves one node and enters the other, and how thick it is."""

    from_y: float
    into_y: float
    thickness: float


@dataclass(frozen=True, slots=True)
class FlowLayout:
    columns: int
    nodes: list[FlowNode]
    ribbons: list[FlowRibbon]


#: How many times the columns are gone over, left to right and back, to bring what is joined
#: level.
_FLOW_PASSES = 6

#: The most of a column's height its gaps may take.
_FLOW_GAP_SHARE = 0.4


def _columns_of(entering: list[list[int]], leaving: list[list[int]], links: Sequence[Link]) -> list[int]:
    """Each node's column: one after the furthest that flows into it, and the last where
    nothing leaves it."""
    column = [0] * len(entering)
    waits = [len(held) for held in entering]
    ready = [node for node, count in enumerate(waits) if count == 0]
    # The list grows as it is gone along.
    for node in ready:
        for k in leaving[node]:
            following = links[k].target
            column[following] = max(column[following], column[node] + 1)
            waits[following] -= 1
            if waits[following] == 0:
                ready.append(following)
    last = max(column)
    return [c if leaving[node] else last for node, c in enumerate(column)]


def flow_in(top: float, bottom: float, gap: float, node_count: int, links: Sequence[Link]) -> FlowLayout:  # noqa: C901
    """Nodes in columns and ribbons between them, in a height from ``top`` to ``bottom``. The
    links hold no circle and no value at or below zero, and every node is an end of one.

    Thickness is one scale throughout: the largest at which every column fits with its gaps.
    The columns start in the order the nodes came, and each pass brings every node level with
    the middle of what it is joined to on one side, the thicker counting for more, and then
    moves apart what overlaps."""
    if node_count == 0:
        return FlowLayout(0, [], [])
    entering: list[list[int]] = [[] for _ in range(node_count)]
    leaving: list[list[int]] = [[] for _ in range(node_count)]
    for k, link in enumerate(links):
        leaving[link.source].append(k)
        entering[link.target].append(k)
    ins = [sum_of([links[k].value for k in ks]) for ks in entering]
    outs = [sum_of([links[k].value for k in ks]) for ks in leaving]
    sizes = [max(a, b) for a, b in zip(ins, outs, strict=True)]

    column = _columns_of(entering, leaving, links)
    columns = max(column) + 1
    held: list[list[int]] = [[] for _ in range(columns)]
    for node, c in enumerate(column):
        held[c].append(node)

    # ── One scale ──
    height = bottom - top

    def gap_in(count: int) -> float:
        return min(gap, height * _FLOW_GAP_SHARE / (count - 1)) if count > 1 else 0.0

    scale = min(
        (height - gap_in(len(nodes)) * (len(nodes) - 1)) / sum_of([sizes[node] for node in nodes]) for nodes in held
    )
    y0 = [top] * node_count
    tall = [size * scale for size in sizes]

    def middle(node: int) -> float:
        return y0[node] + tall[node] / 2.0

    def settle(nodes: list[int]) -> None:
        """Set a column's nodes in the order given, none over another and none outside: down
        from the top, then up from the bottom."""
        apart = gap_in(len(nodes))
        least = top
        for node in nodes:
            y0[node] = max(least, y0[node])
            least = y0[node] + tall[node] + apart
        most = bottom
        for node in reversed(nodes):
            y0[node] = min(most, y0[node] + tall[node]) - tall[node]
            most = y0[node] - apart

    for nodes in held:
        settle(nodes)

    def level(c: int, joined: list[list[int]], other: Callable[[Link], int]) -> None:
        """Bring a column level with what it is joined to on one side."""
        for node in held[c]:
            if not joined[node]:
                continue
            pulled = weight = 0.0
            for k in joined[node]:
                pulled += links[k].value * middle(other(links[k]))
                weight += links[k].value
            y0[node] = pulled / weight - tall[node] / 2.0
        held[c].sort(key=middle)
        settle(held[c])

    def source(link: Link) -> int:
        return link.source

    def target(link: Link) -> int:
        return link.target

    for _ in range(_FLOW_PASSES):
        for c in range(1, columns):
            level(c, entering, source)
        for c in range(columns - 2, -1, -1):
            level(c, leaving, target)

    # ── Ribbons: at each end in the order of what they lead to ──
    def stacked(edge: list[list[int]], other: Callable[[Link], int]) -> list[float]:
        at = [0.0] * len(links)
        for node, ks in enumerate(edge):
            y = y0[node]
            for k in sorted(ks, key=lambda k: middle(other(links[k]))):
                at[k] = y
                y += links[k].value * scale
        return at

    from_y = stacked(leaving, target)
    into_y = stacked(entering, source)
    return FlowLayout(
        columns,
        [
            FlowNode(c, sizes[node], ins[node], outs[node], y0[node], y0[node] + tall[node])
            for node, c in enumerate(column)
        ],
        [FlowRibbon(from_y[k], into_y[k], link.value * scale) for k, link in enumerate(links)],
    )


# ── Rings (Phase 3131, D96) ──────────────────────────────────────────────────

#: A ring's points in turn, as ``x, y, x, y``; it is joined back to its first.
Ring = Sequence[float]


def ring_box(rings: Sequence[Ring]) -> Box:
    """The least box round some rings."""
    xs = [x for ring in rings for x in ring[::2]]
    ys = [y for ring in rings for y in ring[1::2]]
    return Box(min(xs), min(ys), max(xs), max(ys))


def _edges(rings: Sequence[Ring]) -> Iterator[tuple[float, float, float, float]]:
    """Every edge of some rings, from each point back to the one before it."""
    for ring in rings:
        xj, yj = ring[-2], ring[-1]
        for i in range(0, len(ring), 2):
            xi, yi = ring[i], ring[i + 1]
            yield xi, yi, xj, yj
            xj, yj = xi, yi


def inside_rings(rings: Sequence[Ring], x: float, y: float) -> bool:
    """Whether a point is inside some rings: in an odd number of them, so that a ring within a
    ring is a hole."""
    inside = False
    for xi, yi, xj, yj in _edges(rings):
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi) + xi:
            inside = not inside
    return inside


def _holds(outer: Ring, inner: Ring, box: Box, within: Box) -> bool:
    """Whether one ring is inside another. No two rings cross, so one point says; three are
    asked and two believed, for one may stand on an edge that both share."""
    if box.x0 > within.x0 or box.y0 > within.y0 or box.x1 < within.x1 or box.y1 < within.y1:
        return False
    count = len(inner) // 2
    asked = (0, count // 3, 2 * count // 3)
    return sum(inside_rings([outer], inner[2 * i], inner[2 * i + 1]) for i in asked) >= 2


def wound(rings: Sequence[Ring]) -> list[Ring]:
    """Rings turned so that a surface that fills by the way a path winds, as every one here
    does, fills what :func:`inside_rings` calls inside: a ring within an odd number of the
    others runs against those that are not."""
    if len(rings) < 2:
        return list(rings)
    boxes = [ring_box([ring]) for ring in rings]
    turned: list[Ring] = []
    for i, ring in enumerate(rings):
        depth = sum(other != i and _holds(outer, ring, boxes[other], boxes[i]) for other, outer in enumerate(rings))
        area = 0.0
        for xi, yi, xj, yj in _edges([ring]):
            area += xj * yi - xi * yj
        if (area > 0.0) == (depth % 2 == 0):
            turned.append(ring)
        else:
            turned.append([v for k in range(len(ring) - 2, -1, -2) for v in ring[k : k + 2]])
    return turned


def hatch(step: float, gap: Box | None, rings: Sequence[Ring]) -> list[tuple[float, float, float, float]]:
    """Lines at 45 degrees across what is inside some rings, each by its two ends, ``step``
    apart along either axis and in the same places whatever the rings, less what falls in
    ``gap``. A line shorter than ``step / 6`` is left out."""
    box = ring_box(rings)
    first = math.floor((box.x0 + box.y0) / step)
    last = math.ceil((box.x1 + box.y1) / step)
    # Where each line crosses an edge, as ``x - y``: along the line itself ``x + y`` holds.
    crossings: list[list[float]] = [[] for _ in range(first, last + 1)]
    for xi, yi, xj, yj in _edges(rings):
        a, b = xi + yi, xj + yj
        low, high = min(a, b), max(a, b)
        line = math.ceil(low / step)
        while line * step < high:
            t = (line * step - a) / (b - a)
            crossings[line - first].append(xi - yi + t * (xj - yj - (xi - yi)))
            line += 1
    lines: list[tuple[float, float, float, float]] = []

    def stretch(total: float, start: float, till: float) -> None:
        if till - start >= step / 3.0:
            lines.append(((total + start) / 2.0, (total - start) / 2.0, (total + till) / 2.0, (total - till) / 2.0))

    for k, held in enumerate(crossings):
        total = (first + k) * step
        held.sort()
        for start, till in zip(held[::2], held[1::2], strict=False):
            out = back = 0.0
            if gap is not None:
                out = max(2.0 * gap.x0 - total, total - 2.0 * gap.y1)
                back = min(2.0 * gap.x1 - total, total - 2.0 * gap.y0)
            if out < back:
                stretch(total, start, min(till, out))
                stretch(total, max(start, back), till)
            else:
                stretch(total, start, till)
    return lines
