"""Boxes, spans, tiles, flows (Phase 3130, D95) and regions (Phase 3131, D96): what the shared
goldens do not say.

``tests/test_chart_lowering.py`` certifies every ``chart-lowering/marks/`` vector byte for byte.
These are the rules those pictures follow, on inputs chosen to break them.
"""

from __future__ import annotations

import random
from dataclasses import replace
from typing import Any

import pytest

from fuaran_ui.charts import (
    _PALETTE,
    MARK_KINDS,
    ChartRefusal,
    ChartSpec,
    RefusedChart,
    ink_on,
    lower,
    table_model,
    try_lower_with_diagnostics,
)
from fuaran_ui.charts.geometry import Box, Link, flow_in, hatch, inside_rings, tiles_in, wound
from fuaran_ui.charts.mark_rows import MAX_REGION_POINTS, MAX_REGIONS, mark_rows_problem
from fuaran_ui.model import Arr, Obj
from fuaran_ui.renderer import render_html
from fuaran_ui.renderer.document import MarkdownOptions, render_markdown
from fuaran_ui.schema import types as t
from fuaran_ui.ui import fuaran
from fuaran_ui.validator.validate import validate_node

Row = dict[str, Any]

BOX = ChartSpec("BoxPlot", "team", ("a", "b", "c", "d", "e"))
SPAN = ChartSpec("RangeBar", "task", ("start", "end"))
DATED = replace(SPAN, y_scale={"$type": "Temporal"})
TILE = ChartSpec("Treemap", "product", ("sales",))
FLOW = ChartSpec("Sankey", "from", ("to", "amount"))

SQUARE = [0.0, 0.0, 4.0, 0.0, 4.0, 4.0, 0.0, 4.0]


def _region(key: str, *rings: list[float], **members: Any) -> Obj:
    return Obj(None, {"key": key, "outline": Arr([Arr(list(ring)) for ring in rings or (SQUARE,)]), **members})


MAP = ChartSpec("Choropleth", "ward", ("rate",), regions=(_region("A"), _region("B", [v + 4 for v in SQUARE])))


def _regions(*regions: Obj) -> ChartSpec:
    return replace(MAP, regions=regions)


def _flows(*links: tuple[str, str, float]) -> list[Row]:
    return [{"from": a, "to": b, "amount": v} for a, b, v in links]


def _refusal(spec: ChartSpec, rows: list[Row]) -> ChartRefusal:
    answer = try_lower_with_diagnostics(spec, rows)
    assert isinstance(answer, RefusedChart)
    return answer.refusal


# ── What is refused, and in what words ───────────────────────────────────────


@pytest.mark.parametrize(
    "words,spec,rows",
    [
        ("not in order", BOX, [{"team": "A", "a": 1, "b": 3, "c": 2, "d": 4, "e": 5}]),
        ("has 2 boxes for 'A'", BOX, [{"team": "A", "a": 1, "b": 2, "c": 3, "d": 4, "e": 5}] * 2),
        ("ends at 2, before it starts at 5", SPAN, [{"task": "A", "start": 5, "end": 2}]),
        ("'soon', which is not a date", DATED, [{"task": "A", "start": "soon", "end": "2026-03-01"}]),
        ("negative value -1 for 'A'", TILE, [{"product": "A", "sales": -1}]),
        ("negative value -1 from 'A' to 'B'", FLOW, _flows(("A", "B", -1))),
        ("in a circle, 'A' to 'A'", FLOW, _flows(("A", "A", 1))),
        ("names 1 value column;", replace(FLOW, y_fields=("to",)), _flows(("A", "B", 1))),
        ("names 2 value columns;", replace(MAP, y_fields=("rate", "n")), [{"ward": "A", "rate": 1}]),
        ("has no regions", _regions(), [{"ward": "A", "rate": 1}]),
        ("no key", _regions(_region("")), [{"ward": "A", "rate": 1}]),
        (
            "a region 'A' with no outline",
            _regions(Obj(None, {"key": "A", "outline": Arr([])})),
            [{"ward": "A", "rate": 1}],
        ),
        ("a ring of 3 numbers", _regions(_region("A", [0.0, 0.0, 1.0])), [{"ward": "A", "rate": 1}]),
        ("a ring of 2 points", _regions(_region("A", [0.0, 0.0, 1.0, 1.0])), [{"ward": "A", "rate": 1}]),
        (
            "a coordinate that is no finite",
            _regions(_region("A", [0.0, 0.0, 1.0, float("nan"), 2.0, 2.0])),
            [{"ward": "A", "rate": 1}],
        ),
        (
            "whose outline has no area",
            _regions(_region("A", [0.0, 0.0, 1.0, 0.0, 2.0, 0.0])),
            [{"ward": "A", "rate": 1}],
        ),
        ("2 regions with the key 'A'", _regions(_region("A"), _region("B"), _region("A")), [{"ward": "A", "rate": 1}]),
        ("2 rows for the region 'A'", MAP, [{"ward": "A", "rate": 1}] * 2),
        (
            "a map holds at most 2000",
            _regions(*(_region(str(i)) for i in range(MAX_REGIONS + 1))),
            [{"ward": "A", "rate": 1}],
        ),
        (
            "30001 points",
            _regions(_region("A", [float(i) for i in range(2 * MAX_REGION_POINTS + 2)])),
            [{"ward": "A", "rate": 1}],
        ),
    ],
)
def test_rows_that_cannot_be_drawn_are_refused_by_name_and_keep_their_table(
    words: str, spec: ChartSpec, rows: list[Row]
) -> None:
    problem = mark_rows_problem(spec, rows)
    assert problem is not None and words in problem
    assert _refusal(spec, rows).code == "mark-shape"
    table = table_model(spec, rows)
    assert table is not None and table.row_count == len(rows)


def test_a_circle_is_named_the_same_whatever_order_the_rows_come_in() -> None:
    rows = _flows(
        ("X", "B", 1), ("B", "C", 1), ("C", "D", 1), ("D", "B", 1), ("D", "Y", 1), ("C", "B", 1), ("Y", "Z", 1)
    )
    named = {mark_rows_problem(FLOW, random.Random(seed).sample(rows, len(rows))) for seed in range(40)}
    assert named == {
        "flows in a circle, 'B' to 'C' to 'B'; a flow diagram runs one way, so take one of them out",
    }


def test_the_first_by_name_is_the_first_by_utf_16_code_unit() -> None:
    # The second name is above the first by code point and below it by code unit, which is how
    # the other hosts compare.
    low, high = "\U0001f600", "\ufb01"
    problem = mark_rows_problem(FLOW, _flows((high, low, 1), (low, high, 1)))
    assert problem is not None and problem.startswith(f"flows in a circle, '{low}' to '{high}'")


def test_each_kind_has_a_bound_and_says_the_number() -> None:
    over = [{"product": str(i), "sales": 1} for i in range(10_001)]
    assert _refusal(TILE, over) == ChartRefusal("too-many-points", 10_000, 10_001)
    # A thousand and one flows between few enough nodes, and one node too many.
    dense = _flows(*((f"a{i % 40}", f"b{i // 40}", 1.0) for i in range(1_001)))
    assert _refusal(FLOW, dense) == ChartRefusal("too-many-flows", 1_000, 1_001)
    wide = _flows(*((f"a{i}", "b", 1.0) for i in range(200)))
    assert _refusal(FLOW, wide) == ChartRefusal("too-many-flow-nodes", 200, 201)


# ── What a withheld row may not tell ─────────────────────────────────────────


@pytest.mark.parametrize(
    "spec,row",
    [
        (BOX, {"team": "B", "a": 1, "b": 2, "c": 3, "d": 4, "e": 5}),
        (SPAN, {"task": "B", "start": 1, "end": 2}),
        (TILE, {"product": "B", "sales": 3}),
        (FLOW, {"from": "B", "to": "C", "amount": 3}),
        (MAP, {"ward": "B", "rate": 3}),
    ],
    ids=lambda v: v.kind if isinstance(v, ChartSpec) else "",
)
def test_a_withheld_value_changes_nothing_that_is_drawn(spec: ChartSpec, row: Row) -> None:
    spec = replace(spec, withheld_field="gone")
    values = [f for f in spec.y_fields if f != "to"]
    names = {f: v for f, v in row.items() if f not in values}
    shown = {**names, **{f: 10 * (i + 1) for i, f in enumerate(values)}, spec.x_field: "A"}
    hidden = [{**row, **{f: held for f in values}, "gone": True} for held in (7_001, -7_001, "x", None)]
    pictures = [str(lower(spec, [shown, one])) for one in hidden]
    assert len(set(pictures)) == 1
    assert "7001" not in pictures[0] and "7,001" not in pictures[0]
    assert "withheld" in pictures[0]
    tables = [table_model(spec, [shown, one]) for one in hidden]
    assert all(table == tables[0] for table in tables)


# ── The layout ───────────────────────────────────────────────────────────────


def test_tiles_fill_their_box_each_with_its_share() -> None:
    rng = random.Random(3130)
    for _ in range(200):
        values = [rng.choice((rng.random(), rng.random() * 1e6, 1.0)) for _ in range(rng.randint(1, 60))]
        box = Box(16, 32, 16 + rng.uniform(1, 700), 32 + rng.uniform(1, 400))
        placed = tiles_in(box, values)
        area = box.width * box.height
        total = sum(values)
        for value, tile in zip(values, placed, strict=True):
            assert tile.width * tile.height == pytest.approx(value / total * area, rel=1e-6, abs=1e-6 * area)
            assert box.x0 <= tile.x0 <= tile.x1 <= box.x1 + 1e-9
            assert box.y0 <= tile.y0 <= tile.y1 <= box.y1 + 1e-9


@pytest.mark.parametrize("values", [[5e-324, 1e308, 1e308], [1e-200] * 3, [1e308] * 3, [1.0, 1e-300, 1e-300]])
def test_values_too_far_apart_to_square_are_still_placed(values: list[float]) -> None:
    for box in (Box(0, 0, 600, 300), Box(0, 0, 1e-200, 1e-200), Box(0, 0, 0, 0)):
        assert len(tiles_in(box, values)) == len(values)
    lower(TILE, [{"product": str(i), "sales": v} for i, v in enumerate(values)])
    lower(FLOW, _flows(*((f"s{i}", "t", v) for i, v in enumerate(values))))


def test_flows_run_one_way_and_nothing_overlaps() -> None:
    rng = random.Random(95)
    for _ in range(100):
        count = rng.randint(2, 40)
        links = [
            Link(a, b, rng.uniform(0.01, 100))
            for a in range(count)
            for b in range(a + 1, count)
            if rng.random() < 0.15 or b == a + 1
        ]
        layout = flow_in(32.0, 330.0, 12.0, count, links)
        assert all(layout.nodes[link.source].column < layout.nodes[link.target].column for link in links)
        for column in range(layout.columns):
            stacked = sorted((n.y0, n.y1) for n in layout.nodes if n.column == column)
            assert stacked[0][0] >= 32.0 - 1e-6 and stacked[-1][1] <= 330.0 + 1e-6
            assert all(b[0] >= a[1] - 1e-6 for a, b in zip(stacked, stacked[1:], strict=False))


def test_rings_are_turned_so_that_winding_fills_what_is_inside() -> None:
    rng = random.Random(3131)
    outer, hole, island = ([v * s + 50 * (1 - s) for v in (0, 0, 100, 0, 100, 100, 0, 100)] for s in (1, 0.6, 0.2))
    for _ in range(20):
        rings = [
            ring if rng.random() < 0.5 else [*ring[6:], *ring[4:6], *ring[2:4], *ring[:2]]
            for ring in (outer, hole, island)
        ]
        rng.shuffle(rings)
        turned = wound(rings)

        def winds(x: float, y: float, turned: Any = turned) -> bool:
            total = 0
            for ring in turned:
                for i in range(0, len(ring), 2):
                    (x0, y0), (x1, y1) = (ring[i : i + 2], ring[(i + 2) % len(ring) :][:2])
                    if (y0 > y) != (y1 > y) and x < (x1 - x0) * (y - y0) / (y1 - y0) + x0:
                        total += 1 if y1 > y0 else -1
            return total != 0

        for x in range(1, 100, 7):
            for y in range(2, 100, 7):
                assert winds(x, y) == inside_rings(rings, x, y)


def test_a_hatch_stays_inside_its_region_and_off_its_words() -> None:
    rings = [[0.0, 0.0, 100.0, 0.0, 100.0, 100.0, 0.0, 100.0], [30.0, 30.0, 50.0, 30.0, 50.0, 50.0, 30.0, 50.0]]
    gap = Box(60, 60, 90, 75)
    lines = hatch(6.0, gap, rings)
    assert len(lines) > 30
    for x0, y0, x1, y1 in lines:
        for part in (0.01, 0.25, 0.5, 0.75, 0.99):
            x, y = x0 + (x1 - x0) * part, y0 + (y1 - y0) * part
            assert inside_rings(rings, x, y)
            assert not (gap.x0 < x < gap.x1 and gap.y0 < y < gap.y1)


def test_words_on_every_palette_colour_can_be_read() -> None:
    def luminance(colour: str) -> float:
        channels = [int(colour[i : i + 2], 16) / 255 for i in (1, 3, 5)]
        r, g, b = (c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels)
        return float(0.2126 * r + 0.7152 * g + 0.0722 * b)

    for colour in _PALETTE:
        light, dark = sorted((luminance(colour), luminance(ink_on(colour))), reverse=True)
        assert (light + 0.05) / (dark + 0.05) >= 4.5, colour


# ── The page, the document and the authoring surface ─────────────────────────


def _chart(kind: str, rows: list[Row], x_field: str, y_fields: list[str], **members: Any) -> Any:
    return fuaran.chart("c", source=t.Static(rows), kind=kind, x_field=x_field, y_fields=y_fields, **members).to_wire()  # type: ignore[arg-type]


def test_each_kind_is_drawn_on_the_page() -> None:
    span = {"task": "Build", "start": "2026-03-01", "end": "2026-03-09"}
    pages = {
        "median|A": _chart(
            "BoxPlot", [{"team": "A", "a": 1, "b": 2, "c": 3, "d": 4, "e": 5}], "team", ["a", "b", "c", "d", "e"]
        ),
        "start|Build|2026-03-01|2026-03-09": _chart(
            "RangeBar", [span], "task", ["start", "end"], y_scale=t.TemporalScale(), orientation="Horizontal"
        ),
        "sales|North|Tea": _chart(
            "Treemap", [{"product": "Tea", "area": "North", "sales": 3}], "product", ["sales"], group_field="area"
        ),
        "amount|A|B": _chart("Sankey", _flows(("A", "B", 2)), "from", ["to", "amount"]),
        "rate|A": _chart(
            "Choropleth",
            [{"ward": "A", "rate": 2}],
            "ward",
            ["rate"],
            regions=[t.ChartRegion("A", [[0, 0, 4, 0, 4, 4, 0, 4]], "Ash", (2, 2))],
        ),
    }
    for mark, chart in pages.items():
        assert validate_node(chart) == []
        html = render_html(chart)
        assert f'data-fuaran-mark="{mark.replace("median", "c")}"' in html
        assert "fuaran-chart-ssr-placeholder" not in html


def test_a_document_tabulates_every_column_that_says_something_and_no_withheld_value() -> None:
    rows = [
        {"team": "A", "a": 1, "b": 2, "c": 3, "d": 4, "e": 5, "far": 9, "gone": False},
        {"team": "B", "a": 7001, "b": 7002, "c": 7003, "d": 7004, "e": 7005, "far": 7009, "gone": True},
    ]
    chart = _chart("BoxPlot", rows, "team", ["a", "b", "c", "d", "e"], outlier_field="far", withheld_field="gone")
    text = render_markdown(chart, options=MarkdownOptions(charts="table"))
    assert "| team | a | b | c | d | e | far |" in text
    assert "| A | 1 | 2 | 3 | 4 | 5 | 9 |" in text
    assert "| B |" in text and "700" not in text
    flows = _chart(
        "Sankey", [{**_flows(("A", "B", 7001))[0], "gone": True}], "from", ["to", "amount"], withheld_field="gone"
    )
    assert "| A | B | withheld |" in render_markdown(flows, options=MarkdownOptions(charts="table"))


def _findings(chart: Any) -> list[tuple[str, str]]:
    return [(f.code, f.path) for f in validate_node(chart)]


def test_the_validator_refuses_the_columns_and_the_rows_in_the_tree() -> None:
    assert _findings(_chart("Sankey", [], "from", ["to"])) == [("FUARAN218", "$.kind.yFields")]
    inverted = [{"task": "A", "start": "2026-03-09", "end": "2026-03-01"}]
    dated = {"y_scale": t.TemporalScale()}
    assert _findings(_chart("RangeBar", inverted, "task", ["start", "end"], **dated)) == [
        ("FUARAN218", "$.kind.source")
    ]
    named = _chart("RangeBar", [], "task", ["start", "end"], value_format=t.FmtPercent(), **dated)
    assert _findings(named) == [("FUARAN218", "$.kind.valueFormat")]
    # Stated series are another rule's finding, and leave the columns to be any number.
    stated = _chart("Treemap", [{"product": "A", "sales": 2}], "product", [], series=[t.ChartSeriesSpec(field="sales")])
    assert "FUARAN218" not in [code for code, _ in _findings(stated)]
    # A map's regions are looked at whether or not its rows are in the tree.
    assert _findings(_chart("Choropleth", [], "ward", ["rate"])) == [("FUARAN218", "$.kind.regions")]
    assert _findings(_chart("Treemap", [], "product", ["sales"], stacked=True)) == [("FUARAN089", "$.kind.stacked")]


@pytest.mark.parametrize("kind", sorted(MARK_KINDS))
def test_a_member_none_of_the_five_reads_draws_nothing(kind: str) -> None:
    spec, rows = {
        "BoxPlot": (BOX, [{"team": "A", "a": 1, "b": 2, "c": 3, "d": 4, "e": 5}]),
        "RangeBar": (SPAN, [{"task": "A", "start": 1, "end": 2}]),
        "Treemap": (TILE, [{"product": "A", "sales": 2}]),
        "Sankey": (FLOW, _flows(("A", "B", 2))),
        "Choropleth": (MAP, [{"ward": "A", "rate": 2}]),
    }[kind]
    unread = replace(
        spec, stacked=True, normalized=True, facet_field=spec.x_field, x_scale="Temporal", legend_position="Top"
    )
    assert lower(unread, rows) == lower(spec, rows)
