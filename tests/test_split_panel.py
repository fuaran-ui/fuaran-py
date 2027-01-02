"""Phase 3342 (D119) — interactive resizable and collapsible SplitPanel tests."""

from __future__ import annotations

import pytest

from fuaran_ui.ops.apply import ApplyErr, apply
from fuaran_ui.ops.decode import decode_op
from fuaran_ui.renderer import render_html
from fuaran_ui.renderer.bindings import BindingSources
from fuaran_ui.result import Err, Ok
from fuaran_ui.schema import decode_node, encode_node
from fuaran_ui.ui import encode, fuaran
from fuaran_ui.validator import validate_node


def test_static_split_panel_byte_identical() -> None:
    node = fuaran.split_panel(
        "sp-static",
        weight=0.6,
        children=[fuaran.text("l", "Left"), fuaran.text("r", "Right")],
    )
    wire = encode(node)
    assert "weightStateKey" not in wire
    assert "collapsedStateKey" not in wire
    assert "minWeight" not in wire
    assert "maxWeight" not in wire

    decoded = decode_node(wire)
    assert isinstance(decoded, Ok)
    html = render_html(decoded.value)
    assert 'role="separator"' not in html
    assert "fuaran-split-interactive" not in html
    assert "fuaran-split-collapse-toggle" not in html


def test_interactive_split_panel_roundtrip_and_ssr() -> None:
    node = fuaran.split_panel(
        "sp-int",
        weight=0.35,
        weight_state_key="wb.weight",
        collapsed_state_key="wb.collapsed",
        min_weight=0.2,
        max_weight=0.8,
        children=[fuaran.text("l", "Explorer"), fuaran.text("r", "Inspector")],
    )
    wire = encode(node)
    decoded_res = decode_node(wire)
    assert isinstance(decoded_res, Ok)
    decoded = decoded_res.value
    assert encode_node(decoded) == wire
    assert validate_node(decoded) == []

    html = render_html(decoded)
    assert "fuaran-layout-split-panel fuaran-split-interactive" in html
    assert 'role="separator"' in html
    assert 'aria-orientation="vertical"' in html
    assert 'aria-valuemin="20"' in html
    assert 'aria-valuemax="80"' in html
    assert 'aria-valuenow="35"' in html
    assert 'tabindex="0"' in html
    assert "fuaran-split-collapse-toggle" in html
    assert 'aria-expanded="true"' in html

    clamped_html = render_html(decoded, sources=BindingSources(values={"wb.weight": 0.95}))
    assert 'aria-valuenow="80"' in clamped_html

    collapsed_html = render_html(decoded, sources=BindingSources(values={"wb.weight": 0.4, "wb.collapsed": True}))
    assert "fuaran-split-collapsed" in collapsed_html
    assert 'data-collapsed="true"' in collapsed_html
    assert 'aria-valuenow="0"' in collapsed_html
    assert 'aria-expanded="false"' in collapsed_html
    assert 'aria-hidden="true"' in collapsed_html
    assert "flex:0.000000 1 0" in collapsed_html
    assert "flex:1.000000 1 0" in collapsed_html


@pytest.mark.parametrize(
    ("payload", "expected_path"),
    [
        (
            '{"id":"r0","kind":{"$type":"SplitPanel","children":[],"weight":0.5,"weightStateKey":"   "}}',
            "$.kind.weightStateKey",
        ),
        (
            '{"id":"r1","kind":{"$type":"SplitPanel","children":[],"weight":0.5,"weightStateKey":"host.split"}}',
            "$.kind.weightStateKey",
        ),
        (
            '{"id":"r2","kind":{"$type":"SplitPanel","children":[],"collapsedStateKey":"host.nav","weight":0.5}}',
            "$.kind.collapsedStateKey",
        ),
        (
            '{"id":"r3","kind":{"$type":"SplitPanel","children":[],"maxWeight":0.3,"minWeight":0.7,"weight":0.5,"weightStateKey":"pane.w"}}',
            "$.kind.maxWeight",
        ),
        (
            '{"id":"r4","kind":{"$type":"SplitPanel","children":[],"minWeight":0.01,"weight":0.5,"weightStateKey":"pane.w"}}',
            "$.kind.minWeight",
        ),
    ],
)
def test_split_panel_decode_refusals(payload: str, expected_path: str) -> None:
    res = decode_node(payload)
    assert isinstance(res, Err)
    assert res.error.code == "WRONG_TYPE"
    assert res.error.path == expected_path


def test_split_panel_validator_and_update_prop() -> None:
    invalid = fuaran.split_panel(
        "sp-bad",
        weight=0.5,
        weight_state_key="host.split",
        collapsed_state_key="   ",
        min_weight=0.7,
        max_weight=0.3,
        children=[],
    )
    codes = [f.code for f in validate_node(invalid.to_wire())]
    assert "FUARAN228" in codes

    valid = fuaran.split_panel(
        "sp-ok",
        weight=0.35,
        weight_state_key="wb.w",
        min_weight=0.2,
        max_weight=0.8,
        children=[],
    )
    decoded_valid = decode_node(encode(valid))
    assert isinstance(decoded_valid, Ok)
    op_res = decode_op('{"$type":"UpdateProp","path":"MinWeight","target":"sp-ok","value":0.9}')
    assert isinstance(op_res, Ok)
    res = apply(op_res.value, decoded_valid.value)
    assert isinstance(res, ApplyErr)
