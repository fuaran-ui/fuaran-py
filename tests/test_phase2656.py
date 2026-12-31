"""Phase 2656 (D106) — six statistical and comparison chart kinds (`Fan`, `NestedFunnel`,
`Dumbbell`, `Waterfall`, `Slope`, `CorrespondenceMap`): authoring, codec round-trip, declared SSR
placeholder rendering, `FUARAN217` handle refusal, `FUARAN089` stacking warning, `FUARAN087`
numeric Dimension 1 check on `CorrespondenceMap`, and `FUARAN218` parity against every `mark-shape`
refusal in `chart-lowering/promoted/`.
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from _corpus import CORPUS_ROOT, corpus_available
from fuaran_ui.renderer.render import render_html
from fuaran_ui.result import Ok
from fuaran_ui.schema import types as t
from fuaran_ui.schema.decode import decode_node
from fuaran_ui.schema.encode import encode_node
from fuaran_ui.ui import binding, encode, fuaran
from fuaran_ui.validator.validate import validate_node


def test_promoted_chart_kinds_author_round_trip_and_render_declared_placeholder() -> None:
    nodes = [
        fuaran.chart(
            "fan",
            source=binding.static([{"seg": "Core", "a": 0.4, "b": 0.35}]),
            kind="Fan",
            x_field="seg",
            y_fields=["a"],
            series2="b",
        ),
        fuaran.chart(
            "funnel",
            source=binding.static([{"stage": "Top", "v": 100}, {"stage": "Mid", "v": 60}]),
            kind="NestedFunnel",
            x_field="stage",
            y_fields=["v"],
            stages=["Top", "Mid"],
            funnel_base="Conversion",
        ),
        fuaran.chart(
            "dumbbell",
            source=binding.static([{"item": "North", "a": 10, "b": 14}]),
            kind="Dumbbell",
            x_field="item",
            y_fields=["a"],
            series2="b",
        ),
        fuaran.chart(
            "waterfall",
            source=binding.static([{"step": "Start", "v": 100}, {"step": "End", "v": 100}]),
            kind="Waterfall",
            x_field="step",
            y_fields=["v"],
            steps=[t.WaterfallStep("Start", "Start"), t.WaterfallStep("End", "Total")],
        ),
        fuaran.chart(
            "slope",
            source=binding.static([{"item": "North", "p1": 10, "p2": 18}]),
            kind="Slope",
            x_field="item",
            y_fields=["p1"],
            series2="p2",
            mover_threshold=5.0,
        ),
        fuaran.chart(
            "biplot",
            source=binding.static([{"item": "North", "d1": 0.4, "d2": 0.2}, {"trait": "Fast", "d1": 0.35, "d2": 0.18}]),
            kind="CorrespondenceMap",
            x_field="d1",
            y_fields=["d2"],
            row_field="item",
            column_field="trait",
            inertia=[0.62, 0.24],
        ),
    ]
    for authored in nodes:
        wire = encode(authored)
        decoded = decode_node(wire)
        assert isinstance(decoded, Ok), wire
        assert encode_node(decoded.value) == wire
        assert validate_node(decoded.value) == []
        html = render_html(decoded.value)
        assert 'data-fuaran-ssr-placeholder="Chart"' in html


def test_promoted_chart_kinds_refuse_handles_stacking_and_non_numeric_biplot_x() -> None:
    handle = t.ChartHandle("T", t.MoveReferenceLine(5, min=0, max=10), "k")
    specs: list[tuple[str, dict[str, Any]]] = [
        ("fan", {"kind": "Fan", "x_field": "seg", "y_fields": ["a"], "series2": "b"}),
        ("funnel", {"kind": "NestedFunnel", "x_field": "s", "y_fields": ["v"], "stages": ["A", "B"]}),
        ("dumbbell", {"kind": "Dumbbell", "x_field": "item", "y_fields": ["a"], "series2": "b"}),
        ("waterfall", {"kind": "Waterfall", "x_field": "step", "y_fields": ["v"]}),
        ("slope chart", {"kind": "Slope", "x_field": "item", "y_fields": ["p1"], "series2": "p2"}),
        (
            "correspondence map",
            {"kind": "CorrespondenceMap", "x_field": "d1", "y_field": None, "row_field": "r", "column_field": "c"},
        ),
    ]
    for noun, kwargs in specs:
        call_kwargs = {k: v for k, v in kwargs.items() if k != "y_field"}
        if "y_fields" not in call_kwargs:
            call_kwargs["y_fields"] = ["d2"]
        with_handle = decode_node(encode(fuaran.chart("c", source=binding.static([]), handles=[handle], **call_kwargs)))
        assert isinstance(with_handle, Ok)
        found = [(f.code, f.message) for f in validate_node(with_handle.value)]
        assert len(found) == 1 and found[0][0] == "FUARAN217"
        assert f"nothing to move on a {noun}" in found[0][1]

        stacked = decode_node(encode(fuaran.chart("c", source=binding.static([]), stacked=True, **call_kwargs)))
        assert isinstance(stacked, Ok)
        assert validate_node(stacked.value)[0].code == "FUARAN089"

    biplot_bad_x = json.dumps(
        {
            "id": "c",
            "kind": {
                "$type": "Chart",
                "kind": "CorrespondenceMap",
                "xField": "d1",
                "yFields": ["d2"],
                "rowField": "r",
                "columnField": "c",
                "source": {
                    "$type": "Transform",
                    "pipeline": [],
                    "source": {
                        "columns": {"d1": [], "d2": [], "r": [], "c": []},
                        "schema": [
                            {"name": "d1", "type": "string"},
                            {"name": "d2", "type": "float"},
                            {"name": "r", "type": "string"},
                            {"name": "c", "type": "string"},
                        ],
                    },
                },
            },
        }
    )
    decoded_bad_x = decode_node(biplot_bad_x)
    assert isinstance(decoded_bad_x, Ok)
    assert [f.code for f in validate_node(decoded_bad_x.value)] == ["FUARAN087"]


@pytest.mark.skipif(not corpus_available(), reason="corpus unavailable")
def test_fuaran218_agrees_with_every_promoted_corpus_drawing() -> None:
    promoted_dir = CORPUS_ROOT / "chart-lowering" / "promoted"
    inputs = sorted(promoted_dir.glob("*.input.json"))
    assert len(inputs) >= 24

    refused = 0
    for inp_path in inputs:
        name = inp_path.name[: -len(".input.json")]
        raw = json.loads(inp_path.read_text(encoding="utf-8"))
        node_obj = dict(raw["node"])
        kind_obj = dict(node_obj["kind"])
        kind_obj["source"] = {"$type": "Static", "value": raw["data"]}
        node_obj["kind"] = kind_obj
        decoded = decode_node(json.dumps(node_obj))
        assert isinstance(decoded, Ok), name
        found = [f for f in validate_node(decoded.value) if f.code == "FUARAN218"]
        diag = (promoted_dir / f"{name}.diagnostics.json").read_text(encoding="utf-8")
        if '"mark-shape"' in diag:
            refused += 1
            assert len(found) == 1, f"{name}: {found}"
            msg = found[0].message
            prefix = f"chart '{decoded.value.id}' "
            suffix = " (Phase 2656)"
            assert msg.startswith(prefix) and msg.endswith(suffix), msg
            words = msg[len(prefix) : -len(suffix)]
            expected = (promoted_dir / f"{name}.expected.json").read_text(encoding="utf-8")
            assert words in expected, f"{name}: {words!r} not in expected drawing"
        else:
            assert found == [], f"{name}: {found}"
    assert refused >= 4
