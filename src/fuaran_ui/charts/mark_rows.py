"""What the rows of a ``BoxPlot``, a ``RangeBar``, a ``Treemap`` and a ``Sankey`` hold (Phase
3130, D95), the twin of the reference host's ``ChartMarks``.

The pre-emit validator reads the rows it can see and the lowering every row it is given, so a
chart is refused in the same words before emission and at the drawing. A refusal's words follow
"the chart". A withheld row's values are read by nothing here: it says that it is there.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace

from . import (
    _SUMMARY_MAX_NAME_CHARS,
    ChartSpec,
    _clamp_text,
    _is_withheld_row,
    _present_value_of,
    _string_of,
    _try_parse_day,
    _try_parse_instant,
    _utf16_key,
    ends_on_time,
    mark_field_problem,
)

Row = Mapping[str, object]


class RowProblem(Exception):
    """What is wrong with the rows, or with the columns a chart names."""


@dataclass(frozen=True, slots=True)
class MarkGroup:
    """One of a box plot's groups: its five numbers, lowest to highest, and the row that holds
    them; and its outliers, each with the row it stands in."""

    name: str
    box: tuple[list[float], int] | None
    outliers: list[tuple[float, int]]
    #: A row of the group is withheld, so nothing of the group is drawn: what is left of it
    #: would say something of what is not.
    withheld: bool


@dataclass(frozen=True, slots=True)
class MarkSpan:
    start: float
    end: float
    row: int


@dataclass(frozen=True, slots=True)
class MarkLane:
    """One name's spans, in the order the rows give them, and how many of its rows are
    withheld."""

    name: str
    spans: list[MarkSpan]
    withheld: int


@dataclass(frozen=True, slots=True)
class MarkGroups:
    """A box plot's groups, and how many rows hold too little to draw."""

    groups: list[MarkGroup]
    incomplete: int


@dataclass(frozen=True, slots=True)
class MarkLanes:
    """A range bar's lanes, and how many rows are missing an end."""

    lanes: list[MarkLane]
    incomplete: int


@dataclass(frozen=True, slots=True)
class MarkTile:
    group: str
    label: str
    value: float
    row: int


@dataclass(frozen=True, slots=True)
class MarkTiles:
    """A treemap's tiles; its withheld rows; and its rows of zero or of no value, which are
    tiles of no size."""

    tiles: list[MarkTile]
    withheld: int
    empty: int


@dataclass(frozen=True, slots=True)
class MarkFlow:
    """Every row from one node to another, as the one ribbon they are."""

    source: str
    target: str
    value: float
    rows: list[int]


@dataclass(frozen=True, slots=True)
class MarkFlows:
    """A flow diagram's ribbons; the flows a withheld row belongs to, which are not drawn; and
    its rows of no size."""

    flows: list[MarkFlow]
    withheld: list[tuple[str, str]]
    empty: int


MarkRows = MarkGroups | MarkLanes | MarkTiles | MarkFlows


def _quoted(name: str) -> str:
    return f"'{_clamp_text(_SUMMARY_MAX_NAME_CHARS, name)}'"


def _grouped[T](held: Sequence[T], keys: Sequence[object]) -> list[list[T]]:
    """Values under their keys, the keys in the order they first appear."""
    groups: dict[object, list[T]] = {}
    for key, one in zip(keys, held, strict=True):
        groups.setdefault(key, []).append(one)
    return list(groups.values())


def _groups_of(spec: ChartSpec, rows: Sequence[Row]) -> MarkGroups:
    names = [_string_of(row, spec.x_field) for row in rows]
    withheld = [_is_withheld_row(spec.withheld_field, row) for row in rows]
    boxes: list[tuple[list[float], int] | None] = []
    outliers: list[tuple[float, int] | None] = []
    for i, row in enumerate(rows):
        five = [] if withheld[i] else [v for f in spec.y_fields if (v := _present_value_of(row, f)) is not None]
        boxes.append((five, i) if len(five) == len(spec.y_fields) else None)
        far = None if withheld[i] or spec.outlier_field is None else _present_value_of(row, spec.outlier_field)
        outliers.append(None if far is None else (far, i))
    groups: list[MarkGroup] = []
    for held in _grouped(range(len(rows)), names):
        name = names[held[0]]
        own = [box for i in held if (box := boxes[i]) is not None]
        if len(own) > 1:
            raise RowProblem(f"has {len(own)} boxes for {_quoted(name)}; a group has one, so give each its own name")
        if own and any(a > b for a, b in zip(own[0][0], own[0][0][1:], strict=False)):
            raise RowProblem(
                f"has a box for {_quoted(name)} whose five numbers are not in order; they run from lowest to highest"
            )
        gone = any(withheld[i] for i in held)
        groups.append(
            MarkGroup(
                name,
                own[0] if own and not gone else None,
                [] if gone else [own_far for i in held if (own_far := outliers[i]) is not None],
                gone,
            )
        )
    incomplete = sum(not withheld[i] and boxes[i] is None and outliers[i] is None for i in range(len(rows)))
    return MarkGroups(groups, incomplete)


def _end_of(spec: ChartSpec, row: Row, column: str) -> float | None:
    """Where a range bar's end stands on its axis: a number, a day, or a millisecond."""
    match None if spec.y_scale is None else spec.y_scale.get("$type"):
        case "Instant":
            return _try_parse_instant(_string_of(row, column))
        case "Temporal":
            return _try_parse_day(_string_of(row, column))
    return _present_value_of(row, column)


def _lanes_of(spec: ChartSpec, rows: Sequence[Row]) -> MarkLanes:
    start_field, end_field = spec.y_fields
    names = [_string_of(row, spec.x_field) for row in rows]
    withheld = [_is_withheld_row(spec.withheld_field, row) for row in rows]
    spans: list[MarkSpan | None] = []
    for i, row in enumerate(rows):
        if withheld[i]:
            spans.append(None)
            continue
        start, end = _end_of(spec, row, start_field), _end_of(spec, row, end_field)
        for column, at in ((start_field, start), (end_field, end)):
            cell = _string_of(row, column)
            if at is None and cell != "" and ends_on_time(spec):
                example = "a date such as 2026-03-01"
                if spec.y_scale is not None and spec.y_scale.get("$type") == "Instant":
                    example = "a timestamp such as 2026-03-01T09:30Z"
                raise RowProblem(
                    f"has a span for {_quoted(names[i])} with an end at {_quoted(cell)}, which is not {example}"
                )
        if start is not None and end is not None and start > end:
            raise RowProblem(
                f"has a span for {_quoted(names[i])} that ends at {_string_of(row, end_field)}, "
                f"before it starts at {_string_of(row, start_field)}"
            )
        spans.append(None if start is None or end is None else MarkSpan(start, end, i))
    return MarkLanes(
        [
            MarkLane(
                names[held[0]],
                [span for i in held if (span := spans[i]) is not None],
                sum(withheld[i] for i in held),
            )
            for held in _grouped(range(len(rows)), names)
        ],
        sum(span is None and not gone for span, gone in zip(spans, withheld, strict=True)),
    )


def _tiles_of(spec: ChartSpec, rows: Sequence[Row]) -> MarkTiles:
    (value_field,) = spec.y_fields
    withheld = 0
    tiles: list[MarkTile] = []
    for i, row in enumerate(rows):
        if _is_withheld_row(spec.withheld_field, row):
            withheld += 1
            continue
        value = _present_value_of(row, value_field)
        label = _string_of(row, spec.x_field)
        if value is not None and value < 0.0:
            raise RowProblem(
                f"holds the negative value {_string_of(row, value_field)} for {_quoted(label)}; "
                "a tile's area has no meaning below zero"
            )
        if value is not None and value > 0.0:
            tiles.append(
                MarkTile("" if spec.group_field is None else _string_of(row, spec.group_field), label, value, i)
            )
    return MarkTiles(tiles, withheld, len(rows) - withheld - len(tiles))


#: The most nodes of a circle a refusal names.
_CIRCLE_NAMES = 8


def _circle_of(flows: Sequence[MarkFlow]) -> list[str]:
    """The nodes of one circle of flows, in the order they are gone round, or ``[]`` where
    there is none. It is the same circle whatever order the flows come in: of the nodes that lie
    on one or between two, the walk starts at the first by name and takes the first by name at
    every step. In time linear in the flows."""
    onward: dict[str, list[str]] = {}
    back: dict[str, list[str]] = {}
    for flow in flows:
        onward.setdefault(flow.source, []).append(flow.target)
        back.setdefault(flow.target, []).append(flow.source)
    left = dict.fromkeys(node for flow in flows for node in (flow.source, flow.target))

    def peel(out: Mapping[str, list[str]], into: Mapping[str, list[str]]) -> None:
        """Take away every node no flow of what is left enters."""
        enters = {node: sum(n in left for n in into.get(node, ())) for node in left}
        waiting = [node for node in left if enters[node] == 0]
        while waiting:
            node = waiting.pop()
            del left[node]
            for following in out.get(node, ()):
                if following in left:
                    enters[following] -= 1
                    if enters[following] == 0:
                        waiting.append(following)

    peel(onward, back)
    peel(back, onward)
    if not left:
        return []

    def first(names: Sequence[str]) -> str:
        return min((name for name in names if name in left), key=_utf16_key)

    seen: dict[str, int] = {}
    node = first(list(left))
    while node not in seen:
        seen[node] = len(seen)
        node = first(onward[node])
    round_ = list(seen)[seen[node] :]
    at = round_.index(first(round_))
    return round_[at:] + round_[:at]


def flow_nodes(flows: Sequence[MarkFlow]) -> list[str]:
    """The nodes flows run between, in the order the flows first name them."""
    return list(dict.fromkeys(node for flow in flows for node in (flow.source, flow.target)))


def _flows_of(spec: ChartSpec, rows: Sequence[Row]) -> MarkFlows:
    target_field, value_field = spec.y_fields
    ends = [(_string_of(row, spec.x_field), _string_of(row, target_field)) for row in rows]
    gone = [_is_withheld_row(spec.withheld_field, row) for row in rows]
    values = [None if hidden else _present_value_of(row, value_field) for row, hidden in zip(rows, gone, strict=True)]
    for row, (source, target), value in zip(rows, ends, values, strict=True):
        if value is not None and value < 0.0:
            raise RowProblem(
                f"holds the negative value {_string_of(row, value_field)} from {_quoted(source)} to "
                f"{_quoted(target)}; a flow's thickness has no meaning below zero"
            )
    flows: list[MarkFlow] = []
    withheld: list[tuple[str, str]] = []
    empty = 0
    for held in _grouped(range(len(rows)), ends):
        source, target = ends[held[0]]
        if any(gone[i] for i in held):
            withheld.append((source, target))
            continue
        total = 0.0
        drawn: list[int] = []
        for i in held:
            value = values[i]
            if source != "" and target != "" and value is not None and value > 0.0:
                drawn.append(i)
                total += value
        empty += len(held) - len(drawn)
        if drawn:
            flows.append(MarkFlow(source, target, total, drawn))
    circle = _circle_of(flows)
    if circle:
        more = f" and {len(circle) - _CIRCLE_NAMES} more" if len(circle) > _CIRCLE_NAMES else ""
        named = " to ".join(_quoted(name) for name in circle[:_CIRCLE_NAMES])
        raise RowProblem(
            f"flows in a circle, {named}{more} to {_quoted(circle[0])}; "
            "a flow diagram runs one way, so take one of them out"
        )
    return MarkFlows(flows, withheld, empty)


def read_mark_rows(spec: ChartSpec, rows: Sequence[Row]) -> MarkRows:
    """The rows of one of the four kinds as what the kind draws. Raises :class:`RowProblem`
    with what is wrong with them, or with the columns it names."""
    problem = mark_field_problem(spec)
    if problem is not None:
        raise RowProblem(problem)
    match spec.kind:
        case "BoxPlot":
            return _groups_of(spec, rows)
        case "RangeBar":
            return _lanes_of(spec, rows)
        case "Treemap":
            return _tiles_of(spec, rows)
        case _:
            return _flows_of(spec, rows)


def mark_rows_problem(spec: ChartSpec, rows: Sequence[Row]) -> str | None:
    """What is wrong with the rows, in words that follow "the chart", or ``None``. A chart that
    states ``series`` is refused for those, and may name any number of columns: its rows are
    read only where it names what they are read by."""
    if spec.series is not None and mark_field_problem(replace(spec, series=None)) is not None:
        return None
    try:
        read_mark_rows(spec, rows)
    except RowProblem as problem:
        return str(problem)
    return None
