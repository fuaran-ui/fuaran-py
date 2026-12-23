"""Boxes, spans, tiles, flows (Phase 3130, D95, WIRE_FORMAT §3.6.51) and regions (Phase 3131,
D96, §3.6.52).

Five kinds whose marks are not a value a category: ``BoxPlot``, ``RangeBar``, ``Treemap``,
``Sankey`` and ``Choropleth``. :mod:`.mark_rows` reads the rows and says what is wrong with
them, :mod:`.geometry` places tiles, nodes, ribbons and rings, and this module draws them.

A box plot and a range bar are drawn in the frame a ``Bar`` has, either way up, over one band a
group (:class:`_LaneFrame`), so their margins, labels, ticks and titles are its own. A treemap,
a flow diagram and a map have no axis and take the whole width (:func:`_plain_frame`).

D95 and D96 state every constant below, and ``chart-lowering/marks/`` pins them for every host.
"""

from __future__ import annotations

import dataclasses
import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

from ..model import Arr, Obj, Value
from . import (
    _AXIS_OPACITY,
    _BAR_GROUP_WIDTH_FRACTION,
    _DATA_LABEL_FONT_SIZE,
    _DATA_LABEL_PADDING,
    _H,
    _HEATMAP_CELL_GAP,
    _INK,
    _INTERVAL_DASH,
    _LABEL_OPACITY,
    _LEGEND_SWATCH_SIZE,
    _MARGIN_RIGHT,
    _MARGIN_TOP,
    _MAX_POINTS,
    _MISSING_WORDS,
    _RAMP_KEY_DROP,
    _RAMP_KEY_LINE,
    _RAMP_LABEL_INK,
    _STACK_SEGMENT_GAP,
    _SUBTITLE_FONT_SIZE,
    _SUMMARY_MAX_NAME_CHARS,
    _TARGET_TICK_COUNT,
    _TEXT_LINE_HEIGHT_FACTOR,
    _TICK_FONT_SIZE,
    _TICK_LABEL_BASELINE_DY,
    _TIP_SEPARATOR,
    _W,
    _WITHHELD_WORD,
    ChartRefusal,
    ChartSpec,
    RefusedChart,
    _and_others,
    _axis_chrome,
    _axis_over,
    _bar_thickness,
    _bound_text,
    _category_axis,
    _choose_instant_step,
    _choose_temporal_step,
    _circle,
    _clamp_text,
    _colour_for,
    _colour_scale,
    _curve,
    _day_text,
    _exact_instant_text,
    _exact_value_text,
    _fact_of,
    _format_value,
    _frame,
    _horizontal_frame,
    _instant_day_text,
    _instant_domain,
    _instant_label,
    _instant_ticks,
    _instant_time_text,
    _is_withheld_row,
    _label,
    _LayoutMeasures,
    _legend_and_titles,
    _legend_layout,
    _line,
    _literal,
    _Lowered,
    _nice_domain,
    _on_canvas,
    _plot_area,
    _plot_units,
    _polygon,
    _present_value_of,
    _pt,
    _r2,
    _ramp_column,
    _ramp_reserve,
    _ramp_words,
    _RampKey,
    _rectangle,
    _Refusal,
    _refused,
    _scale_clauses,
    _series_data,
    _shared_measures,
    _sorted_rows,
    _square_swatch,
    _static,
    _string_of,
    _style_fill,
    _style_fill_opacity,
    _style_stroke,
    _style_stroke_ink,
    _summary_kind_words,
    _summary_of,
    _temporal_domain,
    _temporal_label,
    _temporal_ticks,
    _TemporalStep,
    _text_line_height,
    _text_style,
    _text_width,
    _title_block,
    _too_many_points,
    _transpose,
    _truncate_to_width,
    _truncated_count,
    _utf16_key,
    _value_axis,
    _ValueAxis,
    _vertical_measures,
    _with_fact,
    _with_mark,
    _with_tip,
    _withheld_clause,
    _withheld_style,
    ends_on_time,
    ink_on,
    mark_values,
)
from .geometry import Box, FlowNode, Link, Ring, flow_in, hatch, ring_box, sum_of, tiles_in, wound
from .mark_rows import (
    MarkFlows,
    MarkGroup,
    MarkGroups,
    MarkLanes,
    MarkPlace,
    MarkPlaces,
    MarkRows,
    MarkSpan,
    MarkTile,
    MarkTiles,
    Row,
    RowProblem,
    flow_nodes,
    read_mark_rows,
)


def _mark_of(*parts: str) -> str:
    """The parts of a mark's identity (``data-fuaran-mark``), joined as every mark's are: the
    column first, then what tells its marks apart."""
    return "|".join(parts)


def _said(name: str) -> str:
    """A name as a summary says it."""
    return _clamp_text(_SUMMARY_MAX_NAME_CHARS, name)


def _counted(count: int, one: str, many: str) -> str:
    """ "1 box", "2 boxes"."""
    return f"{count} {one if count == 1 else many}"


def _filled(paint: Obj, fill: str) -> Obj:
    """A stroke's paint with a fill inside it."""
    return Obj(paint.tag, {**paint.fields, **_style_fill(fill).fields})


# ── Whether the chart is drawn ───────────────────────────────────────────────

#: The ribbons of a flow diagram and the nodes they run between, past which its height can tell
#: none apart: the reference host's ``ChartLimits.defaults``.
MAX_FLOWS = 1_000
MAX_FLOW_NODES = 200


def _off_logarithm(spec: ChartSpec, rows: Sequence[Row]) -> _Refusal | None:
    if spec.y_scale is None or spec.y_scale.get("$type") != "Log10":
        return None
    released = [r for r in rows if not _is_withheld_row(spec.withheld_field, r)]
    unplaced = [
        (column, r, v)
        for column in mark_values(spec)
        for r in released
        if (v := _present_value_of(r, column)) is not None and v <= 0.0
    ]
    if not unplaced:
        return None
    column, row, v = unplaced[0]
    why = (
        f"'{_said(column)}' holds {_exact_value_text(spec.value_format, v)} at "
        f"'{_said(_string_of(row, spec.x_field))}', and a logarithmic axis has no place for a value at or below "
        f"zero{_and_others(len(unplaced))}."
    )
    return ChartRefusal("non-positive-on-log", 0, len(unplaced)), why


def _too_many_flows(read: MarkRows) -> _Refusal | None:
    if not isinstance(read, MarkFlows):
        return None
    flows, nodes = len(read.flows), len(flow_nodes(read.flows))
    if flows > MAX_FLOWS:
        return ChartRefusal("too-many-flows", MAX_FLOWS, flows), f"{flows} flows exceeds the limit of {MAX_FLOWS}."
    if nodes > MAX_FLOW_NODES:
        why = f"flows between {nodes} nodes exceeds the limit of {MAX_FLOW_NODES}."
        return ChartRefusal("too-many-flow-nodes", MAX_FLOW_NODES, nodes), why
    return None


def lower_marks(spec: ChartSpec, rows: list[Mapping[str, object]]) -> _Lowered | RefusedChart:
    """One of the five kinds, drawn from what its rows hold. What is wrong with them is said of
    the rows as they came, as the validator reads them."""
    if len(rows) > _MAX_POINTS:
        return _refused(spec, _too_many_points(_MAX_POINTS + 1, _MAX_POINTS))
    ordered = _sorted_rows(spec, rows)
    try:
        refusal = _too_many_flows(read_mark_rows(spec, rows)) or _off_logarithm(spec, ordered)
        if refusal is not None:
            return _refused(spec, refusal)
        read = read_mark_rows(spec, ordered)
    except RowProblem as problem:
        return _refused(spec, (ChartRefusal("mark-shape", 0, 1), f"the chart {problem}."))
    match read:
        case MarkGroups():
            return _lower_boxes(spec, ordered, read)
        case MarkLanes():
            return _lower_spans(spec, ordered, read)
        case MarkTiles():
            return _lower_tiles(spec, ordered, read)
        case MarkFlows():
            return _lower_flows(spec, ordered, read)
        case MarkPlaces():
            return _lower_regions(spec, ordered, read)


# ── The frame a box plot and a range bar are drawn in ────────────────────────

#: How far the ends of an axis of dates stand beyond its first and last date, as a share of the
#: time between them: room for a milestone's mark at either.
_DATED_AXIS_ROOM = 0.025

#: The least length of a span along its axis, in drawing units.
_SPAN_LEAST = 2.0

#: How strongly a span is filled, so that two that overlap show that they do.
_SPAN_OPACITY = 0.8

#: A milestone's mark: a square on its corner, this far across.
_MILESTONE_SIZE = 12.0

#: How strongly a box is filled: its outline, its median and its whiskers are the ink's.
_BOX_OPACITY = 0.35

#: An outlier's radius.
_OUTLIER_RADIUS = 3.0

#: The most groups whose medians a summary names one by one.
_MEDIANS_NAMED = 4


def _dated_axis(spec: ChartSpec, instants: bool, places: Sequence[int]) -> _ValueAxis:
    """A value axis of dates or instants: the calendar's ticks over the time the rows hold, and
    a little room beyond each end that no tick stands in."""
    lo, hi = _instant_domain(places) if instants else _temporal_domain(places)
    # The step an x axis of time would take, or the next finer that ticks twice: one date alone
    # tells nobody how long anything is.
    max_ticks = int(_TARGET_TICK_COUNT) + 1
    while True:
        step = _choose_instant_step(max_ticks, lo, hi) if instants else _choose_temporal_step(max_ticks, lo, hi)
        if instants:
            ticks = _instant_ticks(step, lo, hi)
        else:
            assert isinstance(step, _TemporalStep)
            ticks = _temporal_ticks(step, lo, hi)
        if len(ticks) >= 2:
            break
        max_ticks += 1

    def text(v: float) -> str:
        if instants or not isinstance(step, _TemporalStep):
            return _instant_label(step, int(v))
        return _temporal_label(step, int(v))

    def exact(v: float) -> str:
        return _exact_instant_text(int(v)) if instants else _day_text(int(v))

    dated: tuple[Callable[[float], str], Callable[[float], str] | None] = (text, None)
    if not isinstance(step, _TemporalStep):
        clock = step
        dated = (lambda v: _instant_time_text(clock, int(v)), lambda v: _instant_day_text(int(v)))
    room = (hi - lo) * _DATED_AXIS_ROOM
    domain = (lo - room, hi + room, 1.0, [float(t) for t in ticks])
    return dataclasses.replace(
        _axis_over(dataclasses.replace(spec, axis_unit_mode="Off"), None, False, None, domain),
        y_tick_text=text,
        tip_value_text=exact,
        dated=dated,
        shared_zero=False,
    )


@dataclass(frozen=True, slots=True)
class _LaneFrame:
    """One band a name in the frame of a ``Bar``, upright or across."""

    #: A value as every readout writes it.
    words: Callable[[float], str]
    #: Where a value stands along the axis, and the axis's two ends.
    along: Callable[[float], float]
    ends: tuple[float, float]
    centre_of: Callable[[int], float]
    #: How thick a mark is across its band.
    thickness: float
    #: The marks, laid out upright, in the frame.
    painted_over: Callable[[list[Value]], list[Value]]
    measure: Callable[[], _LayoutMeasures]


def _lane_frame(spec: ChartSpec, names: Sequence[str], values: Sequence[float]) -> _LaneFrame:
    """Its text, its axes and where its marks stand."""
    instants = spec.y_scale is not None and spec.y_scale.get("$type") == "Instant"
    horizontal = spec.orientation == "Horizontal"
    y_title = spec.y_title if spec.y_title is not None or not instants else _literal("UTC")
    # A ``Bar`` over the names with one series that has no column, and so no title of its own
    # and nothing to draw: the stages lay its axes out and draw no mark. It is given only what
    # these kinds read.
    bar = ChartSpec(
        kind="Bar",
        x_field=spec.x_field,
        y_fields=("",),
        title=spec.title,
        subtitle=spec.subtitle,
        x_title=spec.x_title,
        y_title=y_title,
        value_format=spec.value_format,
        y_scale=spec.y_scale,
        axis_unit_mode=spec.axis_unit_mode,
        display_unit_min_exponent=spec.display_unit_min_exponent,
    )
    data = _series_data(bar, [{spec.x_field: name} for name in names])
    if values:
        data = dataclasses.replace(data, data_min=min(values), data_max=max(values))
    v_axis = _dated_axis(bar, instants, [int(v) for v in values]) if ends_on_time(spec) else _value_axis(bar, data)
    x_axis = _category_axis(bar, data)
    frm = _frame(bar, data, v_axis, x_axis)
    if instants and spec.y_title is not None:
        frm = dataclasses.replace(frm, y_title_suffix=" (UTC)")
    if horizontal:
        frm, legend_box, plot, chrome = _horizontal_frame(bar, data, v_axis, frm)
        # Names down the side stand clear of one another: every one, or every second, third...
        stride = max(1, math.ceil(frm.line_height / plot.band_w))
        chrome = dataclasses.replace(chrome, x_labels=chrome.x_labels[::stride])
    else:
        stride = 1
        legend_box = _legend_layout(bar, data, frm)
        plot = _plot_area(bar, data, v_axis, x_axis, frm, legend_box)
        chrome = _axis_chrome(bar, data, v_axis, x_axis, frm, legend_box, plot)
    titles = _legend_and_titles(bar, frm, legend_box, plot)

    def measure() -> _LayoutMeasures:
        if not horizontal:
            return _vertical_measures(bar, data, v_axis, x_axis, frm, legend_box, plot, [], [], [])
        return dataclasses.replace(
            _shared_measures(bar, data, x_axis, frm, legend_box, plot, [], []),
            x_label_degrees=0.0 if names else None,
            x_label_stride=min(stride, len(names)),
            truncated_category_labels=_truncated_count(names, plot.x_label_texts),
        )

    return _LaneFrame(
        words=v_axis.tip_value_text,
        along=plot.y_scale,
        ends=(v_axis.nice_lo, v_axis.nice_hi),
        centre_of=plot.centre_x,
        thickness=_bar_thickness(plot.band_w * _BAR_GROUP_WIDTH_FRACTION),
        painted_over=lambda marks: (
            chrome.painted()
            + ([_transpose(sh) for sh in marks] if horizontal else marks)
            + titles.title_shapes
            + titles.subtitle_shapes
        ),
        measure=measure,
    )


def _withheld_lane(frame: _LaneFrame, mark_id: str, name: str, centre: float) -> Value:
    """A lane something is withheld in (D38): the placeholder's outline over the whole axis,
    which is the same whatever is behind it."""
    a, b = (frame.along(end) for end in frame.ends)
    style = _with_tip(_with_mark(_withheld_style(), mark_id), f"{name}{_TIP_SEPARATOR}{_WITHHELD_WORD}")
    return _rectangle(_r2(centre - frame.thickness / 2.0), min(a, b), frame.thickness, _r2(abs(a - b)), None, style)


def _lower_boxes(spec: ChartSpec, rows: Sequence[Row], read: MarkGroups) -> _Lowered:
    groups = read.groups
    median = spec.y_fields[2]
    outlier_field = spec.outlier_field or ""
    frame = _lane_frame(
        spec,
        [g.name for g in groups],
        [
            v
            for g in groups
            for v in [*([] if g.box is None else [g.box[0][0], g.box[0][4]]), *(far for far, _ in g.outliers)]
        ],
    )
    words, along, thickness = frame.words, frame.along, frame.thickness
    half = thickness / 2.0
    colour = _colour_for(0)
    ink = _style_stroke_ink(_AXIS_OPACITY, 1.0)

    def box_of(name: str, centre: float, five: list[float], row: int) -> Value:
        least, q1, middle, q3, most = five

        def level(v: float, reach: float, paint: Obj) -> Obj:
            return _line(_r2(centre - reach), along(v), _r2(centre + reach), along(v), paint)

        upper = min(along(q1), along(q3))
        lower = max(along(q1), along(q3))

        def outline(paint: Obj) -> Obj:
            return _rectangle(_r2(centre - half), upper, thickness, max(1.0, _r2(lower - upper)), None, paint)

        tip = _TIP_SEPARATOR.join(
            [
                name,
                f"median {words(middle)}",
                f"quartiles {words(q1)}{_INTERVAL_DASH}{words(q3)}",
                f"range {words(least)}{_INTERVAL_DASH}{words(most)}",
            ]
        )
        style = _with_tip(_with_mark(Obj(None, {}), _mark_of(median, name)), tip)
        return Obj(
            "Group",
            {
                "children": Arr(
                    [
                        _line(centre, along(least), centre, along(q1), ink),
                        _line(centre, along(q3), centre, along(most), ink),
                        level(least, half / 2.0, ink),
                        level(most, half / 2.0, ink),
                        outline(_style_fill_opacity(colour, _BOX_OPACITY)),
                        outline(_filled(ink, "none")),
                        level(middle, half, _style_stroke(_INK, 2.0)),
                    ]
                ),
                "style": _with_fact(style, _fact_of(spec.fact_field, rows[row])),
            },
        )

    def outlier_of(group: MarkGroup, centre: float, v: float, row: int) -> Value:
        mark_id = _mark_of(outlier_field, group.name, _string_of(rows[row], outlier_field))
        paint = _with_tip(_with_mark(_style_fill(colour), mark_id), f"{group.name}{_TIP_SEPARATOR}outlier {words(v)}")
        if group.box is None or group.box[1] != row:
            paint = _with_fact(paint, _fact_of(spec.fact_field, rows[row]))
        return _circle(centre, along(v), _OUTLIER_RADIUS, paint)

    marks: list[Value] = []
    for i, g in enumerate(groups):
        centre = frame.centre_of(i)
        if g.withheld:
            marks.append(_withheld_lane(frame, _mark_of(median, g.name), g.name, centre))
        if g.box is not None:
            marks.append(box_of(g.name, centre, *g.box))
        marks += [outlier_of(g, centre, v, row) for v, row in sorted(g.outliers, key=lambda far: far[0])]

    medians = [(g.name, g.box[0][2]) for g in groups if g.box is not None]
    outliers = sum(len(g.outliers) for g in groups)
    if not medians:
        median_words = "No values" if outliers == 0 else "No boxes"
    elif len(medians) <= _MEDIANS_NAMED:
        median_words = f"Medians {', '.join(f'{_said(name)} {words(v)}' for name, v in medians)}"
    else:
        low, high = min(medians, key=lambda m: m[1]), max(medians, key=lambda m: m[1])
        median_words = f"Medians from {words(low[1])} ({_said(low[0])}) to {words(high[1])} ({_said(high[0])})"
    clauses = [
        f"{_summary_kind_words(spec.kind, False, [])} by {_said(spec.x_field)}",
        _counted(len(groups), "group", "groups"),
        *_scale_clauses("Value axis", spec.y_scale),
        median_words,
        *([_counted(outliers, "outlier", "outliers")] if outliers > 0 else []),
        *([_counted(read.incomplete, "row without a box", "rows without a box")] if read.incomplete > 0 else []),
        *_withheld_clause(sum(g.withheld for g in groups)),
    ]
    return _Lowered(_on_canvas(spec.title, _summary_of(clauses), frame.painted_over(marks)), frame.measure)


def _lower_spans(spec: ChartSpec, rows: Sequence[Row], read: MarkLanes) -> _Lowered:
    lanes = read.lanes
    from_field, till_field = spec.y_fields
    spans = [(lane.name, span) for lane in lanes for span in lane.spans]
    frame = _lane_frame(spec, [lane.name for lane in lanes], [v for _, span in spans for v in (span.start, span.end)])
    words, along, thickness = frame.words, frame.along, frame.thickness
    colour = _colour_for(0)

    def span_of(name: str, centre: float, span: MarkSpan) -> Value:
        row = rows[span.row]
        mark_id = _mark_of(from_field, name, _string_of(row, from_field), _string_of(row, till_field))
        start, till = words(span.start), words(span.end)
        moment = span.start == span.end
        a, b = along(span.start), along(span.end)

        def paint(style: Obj) -> Obj:
            said = start if moment else start + _INTERVAL_DASH + till
            tipped = _with_tip(_with_mark(style, mark_id), f"{name}{_TIP_SEPARATOR}{said}")
            return _with_fact(tipped, _fact_of(spec.fact_field, row))

        if moment:
            half = min(_MILESTONE_SIZE / 2.0, max(_SPAN_LEAST / 2.0, thickness / 2.0))
            corners = [
                (centre, _r2(a - half)),
                (_r2(centre + half), a),
                (centre, _r2(a + half)),
                (_r2(centre - half), a),
            ]
            return _polygon(corners, paint(_filled(_style_stroke_ink(1.0, 1.0), colour)))
        # Two that meet are a gap apart, which each gives half of.
        length = max(_SPAN_LEAST, abs(a - b) - _STACK_SEGMENT_GAP)
        return _rectangle(
            _r2(centre - thickness / 2.0),
            _r2((a + b) / 2.0 - length / 2.0),
            thickness,
            _r2(length),
            None,
            paint(_style_fill_opacity(colour, _SPAN_OPACITY)),
        )

    marks: list[Value] = []
    for i, lane in enumerate(lanes):
        centre = frame.centre_of(i)
        if lane.withheld > 0:
            marks.append(_withheld_lane(frame, _mark_of(from_field, lane.name), lane.name, centre))
        marks += [span_of(lane.name, centre, span) for span in sorted(lane.spans, key=lambda span: span.start)]

    moments = sum(span.start == span.end for _, span in spans)
    counts = [_counted(len(lanes), "group", "groups")]
    if len(spans) > moments:
        counts.append(_counted(len(spans) - moments, "span", "spans"))
    if moments > 0:
        counts.append(_counted(moments, "milestone", "milestones"))
    extent = "No values"
    if spans:
        first, last = min(spans, key=lambda s: s[1].start), max(spans, key=lambda s: s[1].end)
        extent = f"From {words(first[1].start)} ({_said(first[0])}) to {words(last[1].end)} ({_said(last[0])})"
    fitted = spec.y_scale is not None and spec.y_scale.get("$type") == "FitData"
    clauses = [
        f"{_summary_kind_words(spec.kind, False, [])} by {_said(spec.x_field)}",
        ", ".join(counts),
        *([] if fitted else _scale_clauses("Value axis", spec.y_scale)),
        extent,
        *([_counted(read.incomplete, "row without a span", "rows without a span")] if read.incomplete > 0 else []),
        *_withheld_clause(sum(lane.withheld for lane in lanes)),
    ]
    return _Lowered(_on_canvas(spec.title, _summary_of(clauses), frame.painted_over(marks)), frame.measure)


# ── The frame a treemap and a flow diagram are drawn in ──────────────────────


def _plain_frame(spec: ChartSpec, note: Sequence[str]) -> tuple[Box, list[Value]]:
    """The canvas under the title, and over the marks the titles and a line at its foot for what
    the picture leaves out."""
    x0, x1 = _MARGIN_RIGHT, _W - _MARGIN_RIGHT
    foot = _H - _MARGIN_RIGHT
    top = _MARGIN_TOP
    if spec.subtitle is not None:
        top += _text_line_height(_SUBTITLE_FONT_SIZE, _TEXT_LINE_HEIGHT_FACTOR)
    title_shapes, subtitle_shapes = _title_block(spec.title, spec.subtitle, x0, x1)
    line = _text_line_height(_TICK_FONT_SIZE, _TEXT_LINE_HEIGHT_FACTOR)
    noted: list[Value] = [
        _label(
            _r2(x0),
            _r2(foot + _TICK_LABEL_BASELINE_DY),
            _bound_text(_TICK_FONT_SIZE, x1 - x0, _literal(", ".join(note))),
            _text_style(_LABEL_OPACITY, "Start", _TICK_FONT_SIZE, "Normal"),
        )
    ]
    box = Box(x0, _r2(top), x1, _r2(foot - line if note else foot))
    return box, [*(noted if note else []), *title_shapes, *subtitle_shapes]


#: The space between a tile's edge and its words.
_TILE_PADDING = 5.0

#: The least of a tile, a node or a ribbon that is drawn, in drawing units: a value too small to
#: see is still there.
_LEAST_DRAWN = 1.0

#: The type size of a tile's and a node's words, and the height of a line of them.
_WORD_SIZE = _DATA_LABEL_FONT_SIZE
_WORD_LINE = _text_line_height(_WORD_SIZE, _TEXT_LINE_HEIGHT_FACTOR)


def _meet(a: Box, b: Box) -> bool:
    """Whether two boxes overlap."""
    return a.x0 < b.x1 and b.x0 < a.x1 and a.y0 < b.y1 and b.y0 < a.y1


def _share_words(share: float) -> str:
    return _exact_value_text({"$type": "Percent", "decimals": 1}, share)


@dataclass(frozen=True, slots=True)
class _TileGroup:
    """A treemap's group, or all of it where it has none; and, once it is laid out, the box its
    tiles fill and the name drawn over them."""

    name: str
    colour: str
    tiles: list[MarkTile]
    total: float


def _drawn_box(plot: Box, box: Box) -> Box:
    """A box drawn in from its neighbours by half the gap, and never away to nothing nor out of
    the ``plot``."""

    def inset(edge: float, a: float, b: float) -> tuple[float, float]:
        half = min(_HEATMAP_CELL_GAP / 2.0, max(0.0, (b - a - _LEAST_DRAWN) / 2.0))
        start = min(a + half, edge - _LEAST_DRAWN)
        return _r2(start), _r2(max(start + _LEAST_DRAWN, b - half))

    x0, x1 = inset(plot.x1, box.x0, box.x1)
    y0, y1 = inset(plot.y1, box.y0, box.y1)
    return Box(x0, y0, x1, y1)


def _lower_tiles(spec: ChartSpec, rows: Sequence[Row], read: MarkTiles) -> _Lowered:  # noqa: PLR0914
    held, withheld = read.tiles, read.withheld
    (value_field,) = spec.y_fields
    group_field = spec.group_field
    total = sum_of([tile.value for tile in held])
    # What a mark's words call a share of, where something is withheld from the total.
    of_total = "of total shown" if withheld > 0 else "of total"
    plot, above = _plain_frame(spec, [*(["no values"] if not held else []), *_withheld_clause(withheld)])

    def words(v: float) -> str:
        return _exact_value_text(spec.value_format, v)

    # One tile a group, and in it one a member; a treemap without groups is one group that says
    # nothing of itself.
    members: dict[str, list[MarkTile]] = {}
    for tile in held:
        members.setdefault(tile.group, []).append(tile)
    groups = [
        _TileGroup(name, _colour_for(g), tiles, sum_of([tile.value for tile in tiles]))
        for g, (name, tiles) in enumerate(members.items())
    ]
    strip = _WORD_LINE + 2.0 * _DATA_LABEL_PADDING

    # Each group's box, and its name and the box it stands in, where it is named.
    laid: list[tuple[_TileGroup, Box, tuple[str, Box] | None]] = []
    for group, box in zip(groups, tiles_in(plot, [g.total for g in groups]), strict=True):
        if group_field is None:
            laid.append((group, box, None))
            continue
        inner = _drawn_box(plot, box)
        name = _truncate_to_width(_WORD_SIZE, inner.width - 2.0 * _TILE_PADDING, group.name)
        # The name takes a strip of the group's own, where that leaves its tiles the greater
        # part, and is cut to it; else the group goes unnamed.
        if inner.height >= 3.0 * strip and (name == group.name or len(_utf16_key(name)) > 6):
            laid.append((group, Box(inner.x0, _r2(inner.y0 + strip), inner.x1, inner.y1), (name, inner)))
        else:
            laid.append((group, inner, None))
    laid.sort(key=lambda each: -each[0].total)
    named = [(group, header) for group, _, header in laid if header is not None]
    headers: list[Value] = [
        _label(
            _r2(inner.x0 + _TILE_PADDING),
            _r2(inner.y0 + _DATA_LABEL_PADDING + _WORD_LINE - _text_line_height(_WORD_SIZE, 0.25)),
            _literal(name),
            _text_style(None, "Start", _WORD_SIZE, "Loud"),
        )
        for _, (name, inner) in named
    ]

    wants_value = spec.data_labels == "Ends"

    def tile_of(group: _TileGroup, tile: MarkTile, box: Box) -> tuple[Value, int]:
        """A tile, and how many lines of words it has."""
        value = words(tile.value)
        own = [] if group_field is None else [group.name]

        def fits(lines: int, text: str) -> bool:
            return (
                _text_width(_WORD_SIZE, text) <= box.width - 2.0 * _TILE_PADDING
                and _WORD_LINE * lines <= box.height - 2.0 * _TILE_PADDING
            )

        drawn = [tile.label] if fits(1, tile.label) else []
        if drawn and wants_value and fits(2, value):
            drawn.append(value)
        paint = _text_style(None, "Start", _WORD_SIZE, "Normal")
        inked = Obj(paint.tag, {**paint.fields, **_style_fill(ink_on(group.colour)).fields})
        labels = [
            _label(
                _r2(box.x0 + _TILE_PADDING),
                _r2(box.y0 + _TILE_PADDING + _WORD_LINE * (k + 1) - _text_line_height(_WORD_SIZE, 0.25)),
                _literal(text),
                inked,
            )
            for k, text in enumerate(drawn)
        ]
        tip = _TIP_SEPARATOR.join([*own, tile.label, value, f"{_share_words(tile.value / total)} {of_total}"])
        style = _with_tip(_with_mark(Obj(None, {}), _mark_of(value_field, *own, tile.label)), tip)
        face = _rectangle(box.x0, box.y0, _r2(box.width), _r2(box.height), None, _style_fill(group.colour))
        return (
            Obj(
                "Group",
                {
                    "children": Arr([face, *labels]),
                    "style": _with_fact(style, _fact_of(spec.fact_field, rows[tile.row])),
                },
            ),
            len(labels),
        )

    tiles: list[tuple[Value, int]] = []
    for group, box, _ in laid:
        placed = zip(group.tiles, tiles_in(box, [tile.value for tile in group.tiles]), strict=True)
        tiles += [
            tile_of(group, tile, _drawn_box(plot, own)) for tile, own in sorted(placed, key=lambda each: -each[0].value)
        ]

    totals = ["No values"]
    if held:
        largest = max(held, key=lambda tile: tile.value)
        totals = [
            f"{'Total shown' if withheld > 0 else 'Total'} {words(total)}",
            f"Largest {_said(largest.label)}, {_share_words(largest.value / total)} {of_total}",
        ]
    clauses = [
        f"{_summary_kind_words(spec.kind, False, [])} of {_said(value_field)} by {_said(spec.x_field)}",
        _counted(len(held), "tile", "tiles")
        + ("" if group_field is None else f" in {_counted(len(groups), 'group', 'groups')}"),
        *totals,
        *([_counted(read.empty, "row of no size", "rows of no size")] if read.empty > 0 else []),
        *_withheld_clause(withheld),
    ]
    unnamed = 0 if group_field is None else len(groups) - len(named)
    return _Lowered(
        _on_canvas(spec.title, _summary_of(clauses), [*(shape for shape, _ in tiles), *headers, *above]),
        lambda: _LayoutMeasures(
            truncated_category_labels=sum(name != group.name for group, (name, _) in named),
            suppressed_data_labels=len(tiles) * (2 if wants_value else 1) - sum(lines for _, lines in tiles) + unnamed,
            plot_units=_plot_units(plot.width, plot.height),
        ),
    )


#: How wide a node is.
_FLOW_NODE_WIDTH = 14.0

#: The gap between two nodes of a column, where there is room for it.
_FLOW_NODE_GAP = 12.0

#: How strongly a ribbon is filled, so that one shows through another.
_RIBBON_OPACITY = 0.35


def _withheld_flows_clause(k: int) -> list[str]:
    """As :func:`_withheld_clause`, for a chart that draws no withheld flow at all."""
    return [] if k == 0 else [f"{_counted(k, 'flow', 'flows')} {_WITHHELD_WORD}"]


def _lower_flows(spec: ChartSpec, rows: Sequence[Row], read: MarkFlows) -> _Lowered:  # noqa: PLR0914, PLR0915
    flows, withheld = read.flows, read.withheld
    target_field, value_field = spec.y_fields
    names = flow_nodes(flows)
    place_of = {name: i for i, name in enumerate(names)}
    box, above = _plain_frame(spec, [*(["no values"] if not flows else []), *_withheld_flows_clause(len(withheld))])
    links = [Link(place_of[flow.source], place_of[flow.target], flow.value) for flow in flows]
    layout = flow_in(box.y0, box.y1, _FLOW_NODE_GAP, len(names), links)
    pitch = (box.width - _FLOW_NODE_WIDTH) / (layout.columns - 1) if layout.columns > 1 else 0.0

    def words(v: float) -> str:
        return _exact_value_text(spec.value_format, v)

    def left(node: int) -> float:
        return _r2(box.x0 + pitch * layout.nodes[node].column)

    def right(node: int) -> float:
        return _r2(left(node) + _FLOW_NODE_WIDTH)

    ribbons: list[Value] = []
    for flow, link, ribbon in zip(flows, links, layout.ribbons, strict=True):
        x0, x1 = right(link.source), left(link.target)
        middle = _r2((x0 + x1) / 2.0)
        thick = max(_LEAST_DRAWN, ribbon.thickness)
        y0, y1 = _r2(ribbon.from_y), _r2(ribbon.into_y)
        y2, y3 = _r2(ribbon.from_y + thick), _r2(ribbon.into_y + thick)
        style = _with_tip(
            _with_mark(
                _style_fill_opacity(_colour_for(link.source), _RIBBON_OPACITY),
                _mark_of(value_field, flow.source, flow.target),
            ),
            f"{flow.source} to {flow.target}{_TIP_SEPARATOR}{words(flow.value)}",
        )
        if len(flow.rows) == 1:
            style = _with_fact(style, _fact_of(spec.fact_field, rows[flow.rows[0]]))
        ribbons.append(
            _curve(
                [
                    Obj("MoveTo", {"to": _pt(x0, y0)}),
                    Obj("CubicTo", {"control1": _pt(middle, y0), "control2": _pt(middle, y1), "to": _pt(x1, y1)}),
                    Obj("LineTo", {"to": _pt(x1, y3)}),
                    Obj("CubicTo", {"control1": _pt(middle, y3), "control2": _pt(middle, y2), "to": _pt(x0, y2)}),
                    Obj("Close", {}),
                ],
                style,
            )
        )

    def through(node: FlowNode) -> list[str]:
        """A node's two totals in words: one where nothing enters or nothing leaves, or where
        they are the same."""
        into, out = words(node.entering), words(node.leaving)
        if node.entering <= 0.0:
            return [f"out {out}"]
        if node.leaving <= 0.0:
            return [f"in {into}"]
        return [f"through {into}"] if into == out else [f"in {into}", f"out {out}"]

    nodes: list[Value] = []
    # The names, each beside its node, on the side the picture has more of: the thicker first,
    # and one that would meet a node or a name already there is left out.
    taken: list[Box] = []
    for i, (name, node) in enumerate(zip(names, layout.nodes, strict=True)):
        y = _r2(node.y0)
        tall = _r2(max(_LEAST_DRAWN, node.y1 - node.y0))
        style = _with_tip(
            _with_mark(_style_fill(_colour_for(i)), _mark_of(spec.x_field, name)),
            _TIP_SEPARATOR.join([name, *through(node)]),
        )
        nodes.append(_rectangle(left(i), y, _FLOW_NODE_WIDTH, tall, None, style))
        taken.append(Box(left(i), y, right(i), _r2(y + tall)))

    wants_value = spec.data_labels == "Ends"
    labels: list[Value] = []
    lines = 0
    for i in sorted(range(len(names)), key=lambda i: -layout.nodes[i].size):
        node = layout.nodes[i]
        on_right = 2 * node.column < layout.columns - 1
        across = (node.y0 + node.y1) / 2.0
        attempts = [(1, names[i])]
        if wants_value:
            attempts.insert(0, (2, f"{names[i]}{_TIP_SEPARATOR}{words(node.size)}"))
        for held, text in attempts:
            wide = _text_width(_WORD_SIZE, text)
            x0 = right(i) + _TILE_PADDING if on_right else left(i) - _TILE_PADDING - wide
            y0 = across - _WORD_LINE / 2.0
            own = Box(x0, y0, x0 + wide, y0 + _WORD_LINE)
            if own.x0 < box.x0 or own.x1 > box.x1:
                continue
            if any(_meet(own, o) for o in taken):
                continue
            taken.append(own)
            labels.append(
                _label(
                    _r2(own.x0 if on_right else own.x1),
                    _r2(across + _TICK_LABEL_BASELINE_DY),
                    _literal(text),
                    _text_style(None, "Start" if on_right else "End", _WORD_SIZE, "Normal"),
                )
            )
            lines += held
            break

    touched = {name for pair in withheld for name in pair}
    uneven = [
        f"{_said(name)} takes in {words(node.entering)} and gives out {words(node.leaving)}"
        for name, node in zip(names, layout.nodes, strict=True)
        if node.entering > 0.0
        and node.leaving > 0.0
        and words(node.entering) != words(node.leaving)
        and name not in touched
    ]
    totals = ["No values"]
    if flows:
        largest = max(flows, key=lambda flow: flow.value)
        total = sum_of([max(0.0, node.leaving - node.entering) for node in layout.nodes])
        totals = [
            f"Largest {_said(largest.source)} to {_said(largest.target)}, {words(largest.value)}",
            f"{'Total shown' if withheld else 'Total'} {words(total)}",
        ]
    clauses = [
        f"{_summary_kind_words(spec.kind, False, [])} of {_said(value_field)} from {_said(spec.x_field)} "
        f"to {_said(target_field)}",
        f"{_counted(len(names), 'node', 'nodes')}, {_counted(len(flows), 'flow', 'flows')}",
        *totals,
        *([uneven[0] + (f", and {len(uneven) - 1} more do not balance" if len(uneven) > 1 else "")] if uneven else []),
        *([_counted(read.empty, "row of no size", "rows of no size")] if read.empty > 0 else []),
        *_withheld_flows_clause(len(withheld)),
    ]
    thickest_first = sorted(range(len(flows)), key=lambda k: -flows[k].value)
    return _Lowered(
        _on_canvas(spec.title, _summary_of(clauses), [*(ribbons[k] for k in thickest_first), *nodes, *labels, *above]),
        lambda: _LayoutMeasures(
            suppressed_data_labels=len(names) * (2 if wants_value else 1) - lines,
            plot_units=_plot_units(box.width, box.height),
        ),
    )


# ── Regions (Phase 3131, D96) ────────────────────────────────────────────────

#: How thick a region's border is, by the shorter side of its box: a hair where it is small, so
#: that a border never fills the region it is around.
_BORDER_LEAST = 0.25
_BORDER_MOST = 0.75

#: How many borders a region's shorter side holds before its border thins.
_BORDER_SHARE = 30.0

#: How far apart a withheld region's lines stand, along either axis.
_HATCH_STEP = 6.0


def _ring_path(rings: Sequence[Ring]) -> list[Obj]:
    """A path round some rings, each joined back to its start."""
    path: list[Obj] = []
    for ring in rings:
        points = [_pt(ring[i], ring[i + 1]) for i in range(0, len(ring), 2)]
        path.append(Obj("MoveTo", {"to": points[0]}))
        path += [Obj("LineTo", {"to": point}) for point in (*points[1:], points[0])]
    return path


def _bordered(width: float, dash: Sequence[float] | None = None) -> Obj:
    """The withheld paint with a border of its own."""
    fields: dict[str, Value] = {**_withheld_style().fields, "strokeWidth": _static(width)}
    return Obj(None, fields if dash is None else {**fields, "strokeDash": Arr(list(dash))})


def _bare_style(width: float) -> Obj:
    """The look of a region that has no value: an outline in dashes."""
    return _bordered(width, (3.0, 2.0))


def _hatched(width: float, step: float, gap: Box | None, rings: Sequence[Ring]) -> list[Value]:
    """The withheld look: an outline, and lines across it but for a gap where words stand."""
    lines: list[Obj] = []
    for x0, y0, x1, y1 in hatch(step, gap, rings):
        lines += [Obj("MoveTo", {"to": _pt(_r2(x0), _r2(y0))}), Obj("LineTo", {"to": _pt(_r2(x1), _r2(y1))})]
    look = _bordered(width)
    return [_curve(_ring_path(rings), look), *([_curve(lines, look)] if lines else [])]


def _withheld_swatch(x: float, y: float) -> list[Value]:
    half = _LEGEND_SWATCH_SIZE / 2.0
    x1, y0, y1 = _r2(x + _LEGEND_SWATCH_SIZE), _r2(y - half), _r2(y + half)
    return _hatched(_BORDER_MOST, _HATCH_STEP / 2.0, None, [[x, y0, x1, y0, x1, y1, x, y1]])


@dataclass(frozen=True, slots=True)
class _DrawnRegion:
    """A region as it is drawn: in the canvas's units, rounded as every host rounds."""

    place: MarkPlace
    rings: list[Ring]
    border: float
    #: Where its words stand and what they are, where they fit: their middle, their box, and a
    #: line of them a line.
    label: tuple[float, Box, list[Value]] | None


def _lower_regions(spec: ChartSpec, rows: Sequence[Row], read: MarkPlaces) -> _Lowered:  # noqa: C901, PLR0914, PLR0915
    (value_field,) = spec.y_fields
    valued = [(place, place.value) for place in read.places if place.value is not None]
    values = [v for _, v in valued]
    scale = _colour_scale(spec.scale, values)
    _, _, step, _ = _nice_domain(scale.low, scale.high)

    def words(v: float) -> str:
        return _exact_value_text(spec.value_format, v)

    def value_text(v: float) -> str:
        return _format_value(spec.value_format, 1.0, False, step, v)

    withheld = sum(place.withheld for place in read.places)
    bare = len(read.places) - withheld - len(values)
    astray = [_counted(read.unmatched, "row matches no region", "rows match no region")] if read.unmatched else []
    frame, above = _plain_frame(spec, [*([] if values else ["no values"]), *astray])

    # ── The key: the ramp where a region is coloured, and the looks that are no bin ──
    keys: list[_RampKey] = []
    if bare > 0:
        keys.append(_RampKey(_MISSING_WORDS, lambda x, y: [_square_swatch(_bare_style(_BORDER_MOST), x, y)]))
    if withheld > 0:
        keys.append(_RampKey(_WITHHELD_WORD, _withheld_swatch))
    shown = scale if values else dataclasses.replace(scale, ramp=())
    reserve = _ramp_reserve([*_ramp_words(shown, value_text), *(key.word for key in keys)])
    plot = Box(frame.x0, frame.y0, _r2(frame.x1 - reserve), frame.y1)
    ramp_foot = plot.y1
    if keys:
        ramp_foot = plot.y1 - _RAMP_KEY_DROP - _RAMP_KEY_LINE * (len(keys) - 1) - _LEGEND_SWATCH_SIZE / 2.0

    # ── The regions, fitted by one factor and centred ──
    extent = ring_box([ring for place in read.places for ring in place.region.outline])
    factor = min(plot.width / extent.width, plot.height / extent.height)
    left = plot.x0 + (plot.width - extent.width * factor) / 2.0
    top = plot.y0 + (plot.height - extent.height * factor) / 2.0

    def drawn_at(x: float, y: float) -> tuple[float, float]:
        return _r2(left + (x - extent.x0) * factor), _r2(top + (y - extent.y0) * factor)

    def drawn_ring(ring: Ring) -> Ring:
        """A ring in the canvas's units, without the points that fall on the one before, nor a
        last that is the first again."""
        kept: list[tuple[float, float]] = []
        for i in range(0, len(ring), 2):
            point = drawn_at(ring[i], ring[i + 1])
            if not kept or point != kept[-1]:
                kept.append(point)
        if len(kept) > 1 and kept[-1] == kept[0]:
            kept.pop()
        return [v for point in kept for v in point]

    # ── The names, each where its author put it, if it fits its region there ──
    wants_value = spec.data_labels == "Ends"
    taken: list[Box] = []

    def label_of(place: MarkPlace, own: Box) -> tuple[float, Box, list[Value]] | None:
        if place.region.label_at is None:
            return None
        x, y = drawn_at(*place.region.label_at)
        name = _literal(place.name) if place.region.label is None else place.region.label
        for rest in [*([[words(place.value)]] if wants_value and place.value is not None else []), []]:
            lines = [place.name, *rest]
            half = max(_text_width(_WORD_SIZE, text) for text in lines) / 2.0
            tall = _WORD_LINE * len(lines) / 2.0
            box = Box(x - half, y - tall, x + half, y + tall)
            inside = box.x0 >= own.x0 and box.x1 <= own.x1 and box.y0 >= own.y0 and box.y1 <= own.y1
            if inside and not any(_meet(box, other) for other in taken):
                taken.append(box)
                return x, box, [name, *(_literal(text) for text in rest)]
        return None

    regions: list[_DrawnRegion] = []
    for place in read.places:
        rings = wound([drawn_ring(ring) for ring in place.region.outline])
        box = ring_box(rings)
        border = _r2(max(_BORDER_LEAST, min(_BORDER_MOST, min(box.width, box.height) / _BORDER_SHARE)))
        regions.append(_DrawnRegion(place, rings, border, label_of(place, box)))

    def words_of(place: MarkPlace) -> str:
        if place.withheld:
            return _WITHHELD_WORD
        return _MISSING_WORDS if place.value is None else words(place.value)

    # A coloured region first and one without a colour after, so that no neighbour's border
    # hides the look that says why it has none.
    coloured: list[Value] = []
    bared: list[Value] = []
    labels: list[Value] = []
    for region in regions:
        place = region.place
        key = place.region.key

        def identity(look: Obj, place: MarkPlace = place, key: str = key) -> Obj:
            told = [place.name, *([] if place.name == key else [key]), words_of(place)]
            return _with_tip(_with_mark(look, _mark_of(value_field, key)), _TIP_SEPARATOR.join(told))

        if place.value is not None:
            fill = scale.ramp[scale.bin_of(place.value)] if scale.ramp else _INK
            look = identity(
                Obj(
                    None,
                    {
                        **_style_fill(fill).fields,
                        "stroke": _static(_RAMP_LABEL_INK),
                        "strokeWidth": _static(region.border),
                    },
                )
            )
            if place.row is not None:
                look = _with_fact(look, _fact_of(spec.fact_field, rows[place.row]))
            coloured.append(_curve(_ring_path(region.rings), look))
        elif place.withheld:
            gap = None if region.label is None else region.label[1]
            children = _hatched(region.border, _HATCH_STEP, gap, region.rings)
            bared.append(Obj("Group", {"children": Arr(children), "style": identity(Obj(None, {}))}))
        else:
            bared.append(_curve(_ring_path(region.rings), identity(_bare_style(region.border))))
        if region.label is not None:
            x, box, lines = region.label
            ink = _INK if place.value is None else _RAMP_LABEL_INK
            look = _filled(_text_style(None, "Middle", _WORD_SIZE, "Normal"), ink)
            for k, text in enumerate(lines):
                y = _r2(box.y0 + _WORD_LINE * (k + 1) - _text_line_height(_WORD_SIZE, 0.25))
                labels.append(_label(x, y, text, look))

    extremes = ["No values"]
    if valued:
        least, most = min(valued, key=lambda held: held[1]), max(valued, key=lambda held: held[1])
        if len(valued) > 1 and least[1] == most[1]:
            extremes = [f"Every value {words(least[1])}"]
        else:
            extremes = [f"Highest {_said(most[0].name)}, {words(most[1])}"]
            if len(valued) > 1:
                extremes.insert(0, f"Lowest {_said(least[0].name)}, {words(least[1])}")
    clauses = [
        f"{_summary_kind_words(spec.kind, False, [])} of {_said(value_field)} by {_said(spec.x_field)}",
        _counted(len(regions), "region", "regions"),
        *extremes,
        *([_counted(bare, "region without a value", "regions without a value")] if bare > 0 else []),
        *_withheld_clause(withheld),
        *astray,
    ]
    key_shapes = _ramp_column(shown, value_text, keys, plot.x1, plot.y0, ramp_foot)
    wanted = sum(
        (place.region.label_at is not None) + (wants_value and place.value is not None) for place in read.places
    )
    return _Lowered(
        _on_canvas(spec.title, _summary_of(clauses), [*coloured, *bared, *labels, *key_shapes, *above]),
        lambda: _LayoutMeasures(
            suppressed_data_labels=wanted - len(labels),
            unmatched_rows=read.unmatched,
            legend_placement="Right",
            plot_units=_plot_units(plot.width, plot.height),
        ),
    )
