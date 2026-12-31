"""What the rows of a ``BoxPlot``, a ``RangeBar``, a ``Treemap``, a ``Sankey`` (Phase 3130,
D95) and a ``Choropleth`` (Phase 3131, D96) hold, the twin of the reference host's
``ChartMarks``.

The pre-emit validator reads the rows it can see and the lowering every row it is given, so a
chart is refused in the same words before emission and at the drawing. A refusal's words follow
"the chart". A withheld row's values are read by nothing here: it says that it is there.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace

from ..canonical import format_finite_double
from ..model import Arr, Obj, Value
from . import (
    _SUMMARY_MAX_NAME_CHARS,
    PROMOTED_KINDS,
    ChartSpec,
    _clamp_text,
    _is_withheld_row,
    _literal_text_of,
    _present_value_of,
    _string_of,
    _try_parse_day,
    _try_parse_instant,
    _utf16_key,
    ends_on_time,
    mark_field_problem,
)
from .geometry import ring_box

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


@dataclass(frozen=True, slots=True)
class MarkRegion:
    """One region a map states: its key, its label as it was written, its rings as runs of
    ``x, y`` pairs, and where its label goes."""

    key: str
    label: Value | None
    outline: list[list[float]]
    label_at: tuple[float, float] | None


@dataclass(frozen=True, slots=True)
class MarkPlace:
    """One region of a map, and what its row says of it."""

    region: MarkRegion
    #: The region in words: its label where that is literal text, else its key.
    name: str
    #: The row about it, where there is one.
    row: int | None
    #: The row's value; ``None`` where it holds none or is withheld.
    value: float | None
    withheld: bool


@dataclass(frozen=True, slots=True)
class MarkPlaces:
    """Every region, in the document's order, and how many rows name none of them."""

    places: list[MarkPlace]
    unmatched: int


MarkRows = MarkGroups | MarkLanes | MarkTiles | MarkFlows | MarkPlaces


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


# ── Regions (Phase 3131, D96) ────────────────────────────────────────────────

#: The most regions a map holds, and the most points their outlines hold between them. The two
#: keep a map inside what a drawing may be as text, so that a reader without a script has it too.
MAX_REGIONS = 2_000
MAX_REGION_POINTS = 30_000

#: The most rings one region holds, each of which is looked for inside the others.
MAX_REGION_RINGS = 500


def _number(value: object) -> float:
    return float(value) if isinstance(value, int | float) else math.nan


def _region_of(record: Obj) -> MarkRegion:
    key, outline, at = (record.fields.get(name) for name in ("key", "outline", "labelAt"))
    return MarkRegion(
        key if isinstance(key, str) else "",
        record.fields.get("label"),
        [[_number(v) for v in ring.items] for ring in outline.items if isinstance(ring, Arr)]
        if isinstance(outline, Arr)
        else [],
        (_number(at.fields.get("x")), _number(at.fields.get("y"))) if isinstance(at, Obj) else None,
    )


def _placed(v: float) -> bool:
    """Whether a number is one a map can place: finite, and far enough from the largest a float
    holds that two of them can be subtracted."""
    return abs(v) < 1e100


def _outline_problem(region: MarkRegion) -> str | None:
    """What is wrong with one region's outline."""
    if region.key == "":
        return "has a region with no key, which no row can name"
    named = f"has a region {_quoted(region.key)}"
    if not region.outline:
        return f"{named} with no outline; give it at least one ring"
    if len(region.outline) > MAX_REGION_RINGS:
        return f"{named} with an outline of {len(region.outline)} rings, and a region holds at most {MAX_REGION_RINGS}"
    for ring in region.outline:
        if len(ring) % 2 != 0:
            return f"{named} with a ring of {len(ring)} numbers; a ring is points, so each needs an x and a y"
        if len(ring) < 6:
            return f"{named} with a ring of {len(ring) // 2} points; a ring needs at least 3"
    if not all(_placed(v) for ring in region.outline for v in ring):
        return f"{named} with a coordinate that is no finite number"
    if region.label_at is not None and not all(_placed(v) for v in region.label_at):
        return f"{named} with a place for its label that is no finite number"
    box = ring_box(region.outline)
    return None if box.width > 1e-100 and box.height > 1e-100 else f"{named} whose outline has no area"


def _regions_of(spec: ChartSpec) -> list[MarkRegion]:
    """The regions a ``Choropleth`` states. Raises :class:`RowProblem` with what is wrong with
    them, whatever the rows hold."""
    if not spec.regions:
        raise RowProblem("has no regions; a map colours the outlines it is given, so state them in regions")
    if len(spec.regions) > MAX_REGIONS:
        raise RowProblem(f"has {len(spec.regions)} regions, and a map holds at most {MAX_REGIONS}")
    regions = [_region_of(record) for record in spec.regions]
    points = sum(len(ring) // 2 for region in regions for ring in region.outline)
    if points > MAX_REGION_POINTS:
        raise RowProblem(
            f"has outlines of {points} points between them, and a map holds at most {MAX_REGION_POINTS}; simplify them"
        )
    for region in regions:
        problem = _outline_problem(region)
        if problem is not None:
            raise RowProblem(problem)
    for held in _grouped(regions, [region.key for region in regions]):
        if len(held) > 1:
            raise RowProblem(f"has {len(held)} regions with the key {_quoted(held[0].key)}; each needs its own")
    return regions


def region_problem(spec: ChartSpec) -> str | None:
    """What is wrong with the regions a ``Choropleth`` states, in words that follow "the
    chart", or ``None``."""
    if spec.kind == "Choropleth":
        try:
            _regions_of(spec)
        except RowProblem as problem:
            return str(problem)
    return None


def _places_of(spec: ChartSpec, rows: Sequence[Row]) -> MarkPlaces:
    regions = _regions_of(spec)
    (value_field,) = spec.y_fields
    about: dict[str, list[int]] = {region.key: [] for region in regions}
    unmatched = 0
    twice: dict[str, list[int]] = {}
    for i, row in enumerate(rows):
        key = _string_of(row, spec.x_field)
        if key in about:
            about[key].append(i)
            twice.setdefault(key, about[key])
        else:
            unmatched += 1
    for key, held in twice.items():
        if len(held) > 1:
            raise RowProblem(
                f"has {len(held)} rows for the region {_quoted(key)}; a region has one fill, so give it one row"
            )
    places: list[MarkPlace] = []
    for region in regions:
        row_of = about[region.key][0] if about[region.key] else None
        withheld = row_of is not None and _is_withheld_row(spec.withheld_field, rows[row_of])
        places.append(
            MarkPlace(
                region,
                (None if region.label is None else _literal_text_of(region.label)) or region.key,
                row_of,
                None if row_of is None or withheld else _present_value_of(rows[row_of], value_field),
                withheld,
            )
        )
    return MarkPlaces(places, unmatched)


def read_mark_rows(spec: ChartSpec, rows: Sequence[Row]) -> MarkRows:
    """The rows of one of the five kinds as what the kind draws. Raises :class:`RowProblem`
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
        case "Choropleth":
            return _places_of(spec, rows)
        case _:
            return _flows_of(spec, rows)


def mark_rows_problem(spec: ChartSpec, rows: Sequence[Row]) -> str | None:
    """What is wrong with the rows, in words that follow "the chart", or ``None``. A chart that
    states ``series`` is refused for those, and may name any number of columns: its rows are
    read only where it names what they are read by."""
    if spec.series is not None and mark_field_problem(replace(spec, series=None)) is not None:
        return None
    if spec.kind in PROMOTED_KINDS:
        if mark_field_problem(spec) is not None or promoted_spec_problem(spec) is not None:
            return None
        return _promoted_rows_problem(spec, rows)
    try:
        read_mark_rows(spec, rows)
    except RowProblem as problem:
        return str(problem)
    return None


# ── Six statistical and comparison chart kinds (Phase 2656, D106) ────────────


def promoted_spec_problem(spec: ChartSpec) -> tuple[str, str] | None:
    """``(member, words)`` for a spec-level invariant violated by one of Phase 2656's six kinds."""
    match spec.kind:
        case "Fan":
            if not spec.series2:
                return (
                    "series2",
                    "names no series2; a fan mirrors two share series about its vertical, so name the mirrored "
                    "column in series2",
                )
        case "Dumbbell":
            if not spec.series2:
                return (
                    "series2",
                    "names no series2; a dumbbell joins two series per category, so name the paired column in series2",
                )
        case "Slope":
            if not spec.series2:
                return (
                    "series2",
                    "names no series2; a slope chart compares two periods per entity, so name the second period "
                    "in series2",
                )
            if spec.mover_threshold is not None and (
                not math.isfinite(spec.mover_threshold) or spec.mover_threshold < 0.0
            ):
                return (
                    "moverThreshold",
                    "declares a moverThreshold that is below zero or not a finite number; "
                    "state a finite threshold >= 0",
                )
        case "NestedFunnel":
            if spec.series2 == "":
                return ("series2", "declares an empty series2; name the reference entity's column, or drop series2")
            if spec.stages is not None:
                if len(spec.stages) < 2:
                    noun = "stage" if len(spec.stages) == 1 else "stages"
                    return (
                        "stages",
                        f"states {len(spec.stages)} {noun} in stages; a funnel needs at least 2 nested stages",
                    )
                if any(s == "" for s in spec.stages):
                    return ("stages", "states an empty stage name in stages; give every stage a name")
                counts: dict[str, int] = {}
                for s in spec.stages:
                    counts[s] = counts.get(s, 0) + 1
                dup = next((s for s in spec.stages if counts[s] > 1), None)
                if dup is not None:
                    return (
                        "stages",
                        f"names stage {_quoted(dup)} {counts[dup]} times in stages; each stage appears once",
                    )
        case "Waterfall":
            if spec.steps is not None:
                keys = [k if isinstance(k := step.fields.get("key"), str) else "" for step in spec.steps]
                if any(k == "" for k in keys):
                    return ("steps", "has a step in steps with no key, which no row can name")
                step_counts: dict[str, int] = {}
                for k in keys:
                    step_counts[k] = step_counts.get(k, 0) + 1
                dup_key = next((k for k in keys if step_counts[k] > 1), None)
                if dup_key is not None:
                    return (
                        "steps",
                        f"has {step_counts[dup_key]} entries in steps with the key {_quoted(dup_key)}; "
                        "each step needs at most one role",
                    )
        case "CorrespondenceMap":
            if not spec.row_field:
                return (
                    "rowField",
                    "names no rowField; a correspondence map plots row and column entities together, so name the "
                    "row-entity column in rowField",
                )
            if not spec.column_field:
                return (
                    "columnField",
                    "names no columnField; a correspondence map plots row and column entities together, so name the "
                    "column-entity column in columnField",
                )
            if spec.inertia is not None:
                if len(spec.inertia) != 2:
                    noun = "share" if len(spec.inertia) == 1 else "shares"
                    return (
                        "inertia",
                        f"states {len(spec.inertia)} inertia {noun}; state exactly 2 shares [dim1, dim2]",
                    )
                if any(not math.isfinite(s) or not (0.0 < s <= 1.0) for s in spec.inertia):
                    return (
                        "inertia",
                        "states an inertia share outside (0, 1]; each axis explains a positive share at most 1",
                    )
                if spec.inertia[0] + spec.inertia[1] > 1.0 + 1e-6:
                    return (
                        "inertia",
                        "states two inertia shares whose sum exceeds 1; the two axes together cannot explain more "
                        "than 100% of total inertia",
                    )
    return None


def _duplicate_key_problem(spec: ChartSpec, rows: Sequence[Row], what: str) -> str | None:
    counts: dict[str, int] = {}
    for row in rows:
        key = _string_of(row, spec.x_field)
        counts[key] = counts.get(key, 0) + 1
    dup = next((k for k, n in counts.items() if n > 1), None)
    return None if dup is None else f"has {counts[dup]} rows for {_quoted(dup)}; {what}"


def _canonical_sum_text(value: float) -> str:
    if abs(value) < 1e-12:
        rounded = 0.0
    else:
        mag = math.floor(abs(value) * 1e6 + 0.5) / 1e6
        rounded = -mag if value < 0.0 else mag
    return format_finite_double(rounded)


def _promoted_rows_problem(spec: ChartSpec, rows: Sequence[Row]) -> str | None:  # noqa: C901, PLR0911, PLR0912
    primary_field = spec.y_fields[0] if spec.y_fields else ""
    match spec.kind:
        case "Fan":
            dup = _duplicate_key_problem(spec, rows, "a fan gives each category one mirrored pair")
            if dup is not None:
                return dup
            mirrored = spec.series2 or ""
            for row in rows:
                if _is_withheld_row(spec.withheld_field, row):
                    continue
                name = _string_of(row, spec.x_field)
                for col in (primary_field, mirrored):
                    val = _present_value_of(row, col)
                    if val is not None and val < 0.0:
                        return (
                            f"holds the negative share {_string_of(row, col)} for {_quoted(name)}; "
                            "a fan wedge has no meaning below zero"
                        )
            return None
        case "NestedFunnel":
            if not rows:
                return None
            dup = _duplicate_key_problem(spec, rows, "a funnel gives each stage one row")
            if dup is not None:
                return dup
            indexed = [(_string_of(row, spec.x_field), row) for row in rows]
            by_key = dict(indexed)
            if spec.stages is not None:
                ordered: list[tuple[str, Row]] = []
                for stage in spec.stages:
                    if stage not in by_key:
                        return f"names stage {_quoted(stage)} in stages, which no row holds"
                    ordered.append((stage, by_key[stage]))
            else:
                if len(rows) == 1:
                    return "has 1 stage; a funnel needs at least 2 nested stages"
                ordered = indexed

            def check_ladder(col: str) -> str | None:
                prev: tuple[str, str, float] | None = None
                for name, row in ordered:
                    if _is_withheld_row(spec.withheld_field, row):
                        continue
                    val = _present_value_of(row, col)
                    if val is None:
                        continue
                    if val < 0.0:
                        return (
                            f"holds the negative value {_string_of(row, col)} at stage {_quoted(name)}; "
                            "a funnel stage cannot be below zero"
                        )
                    if prev is not None and val > prev[2] + 1e-9:
                        return (
                            f"is not nested: stage {_quoted(name)} ({_string_of(row, col)}) "
                            f"exceeds earlier stage {_quoted(prev[0])} ({prev[1]})"
                        )
                    prev = (name, _string_of(row, col), val)
                return None

            return check_ladder(primary_field) or (check_ladder(spec.series2) if spec.series2 else None)
        case "Dumbbell":
            return _duplicate_key_problem(spec, rows, "a dumbbell gives each category one pair")
        case "Slope":
            return _duplicate_key_problem(spec, rows, "a slope chart gives each entity one line")
        case "Waterfall":
            dup = _duplicate_key_problem(spec, rows, "a waterfall gives each step one bar")
            if dup is not None:
                return dup
            roles = {
                step.fields["key"]: step.fields["kind"]
                for step in (spec.steps or ())
                if isinstance(step.fields.get("key"), str) and isinstance(step.fields.get("kind"), str)
            }
            running = 0.0
            tainted = False
            for i, row in enumerate(rows):
                name = _string_of(row, spec.x_field)
                role = roles.get(name, "Delta")
                if role == "Start" and i > 0:
                    return f"places Start step {_quoted(name)} after the opening step; Start may appear only first"
                if _is_withheld_row(spec.withheld_field, row):
                    tainted = True
                    continue
                val = _present_value_of(row, primary_field)
                if val is None:
                    tainted = True
                    continue
                if role == "Start":
                    running = val
                    tainted = False
                elif role == "Delta":
                    running += val
                else:
                    tol = 1e-6 * max(1.0, abs(running), abs(val))
                    if not tainted and abs(running - val) > tol:
                        return (
                            f"does not reconcile at {_quoted(name)}: the steps sum to "
                            f"{_canonical_sum_text(running)}, not {_string_of(row, primary_field)}"
                        )
                    running = val
                    tainted = False
            return None
        case "CorrespondenceMap":
            row_col = spec.row_field or ""
            col_col = spec.column_field or ""
            for row in rows:
                if _is_withheld_row(spec.withheld_field, row):
                    continue
                r_name = _string_of(row, row_col)
                c_name = _string_of(row, col_col)
                if r_name and c_name:
                    return (
                        f"names both row {_quoted(r_name)} and column {_quoted(c_name)} on one row; "
                        "give each row either a rowField label or a columnField label"
                    )
            return None
    return None
