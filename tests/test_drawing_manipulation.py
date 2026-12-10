"""Phase 3076 — declarative 2D surface manipulation on ``Drawing``.

Pins decode, canonical omission, all eleven cross-host reject classes (R1–R6 + R10),
pre-emit validation (``FUARAN184``–``FUARAN189``), inert SSR degradation parity, and
reference stylesheet sync.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from _corpus import CORPUS_ROOT
from fuaran_ui import decode_node, encode_node, validate_node
from fuaran_ui.renderer import Renderer, reference_css_path, render_html
from fuaran_ui.renderer.bindings import BindingSources
from fuaran_ui.result import MISSING_FIELD, WRONG_TYPE, Err, Ok
from fuaran_ui.schema import types as t
from fuaran_ui.ui import encode, fuaran


def _drawing_doc(manipulation: dict[str, object]) -> str:
    return json.dumps(
        {
            "id": "d-manip",
            "kind": {
                "$type": "Drawing",
                "manipulation": manipulation,
                "shapes": [],
                "style": {},
                "viewBox": {"height": 100, "minX": 0, "minY": 0, "width": 100},
            },
        }
    )


# ── Decode, canonical omission & existing fixture byte-identity ──────────────


def test_existing_five_drawing_fixtures_round_trip_byte_identically() -> None:
    existing = (
        "drawing-1.json",
        "drawing-empty.json",
        "drawing-nonfinite-sentinels.json",
        "drawing-rotated-labels.json",
        "drawing-tipped-shapes.json",
    )
    for name in existing:
        raw = (CORPUS_ROOT / "nodes" / name).read_text(encoding="utf-8").strip()
        decoded = decode_node(raw)
        assert isinstance(decoded, Ok), f"{name}: {decoded}"
        assert "manipulation" not in decoded.value.kind.fields
        assert encode_node(decoded.value) == raw


def test_minimal_manipulation_omits_optional_fields_and_reset_false() -> None:
    authored = fuaran.drawing(
        "d-min",
        view_box=t.ViewBox(0, 0, 100, 100),
        manipulation=t.DrawingManipulation(x=t.DrawingAxisBinding("canvas.x"), reset=False),
    )
    wire = encode(authored)
    assert '"manipulation":{"x":{"stateKey":"canvas.x"}}' in wire
    assert '"reset"' not in wire

    # Wire input carrying explicit "reset": false normalises by omitting it.
    decoded = decode_node(_drawing_doc({"reset": False, "x": {"stateKey": "canvas.x"}}))
    assert isinstance(decoded, Ok), decoded
    assert '"reset"' not in encode_node(decoded.value)


def test_full_manipulation_round_trips_preserving_negative_sensitivity() -> None:
    raw = (CORPUS_ROOT / "nodes" / "drawing-manipulation.json").read_text(encoding="utf-8").strip()
    decoded = decode_node(raw)
    assert isinstance(decoded, Ok), decoded
    assert encode_node(decoded.value) == raw
    assert validate_node(decoded.value) == []


# ── Decode rejections (R1–R6, R10 + edge cases) ──────────────────────────────


@pytest.mark.parametrize(
    "fixture,expected_path",
    [
        ("reject-3076-drawing-manipulation-empty.json", "$.kind.manipulation"),
        ("reject-3076-drawing-manipulation-empty-state-key.json", "$.kind.manipulation.x.stateKey"),
        ("reject-3076-drawing-manipulation-host-state-key.json", "$.kind.manipulation.x.stateKey"),
        ("reject-3076-drawing-manipulation-nonfinite-min.json", "$.kind.manipulation.x.min"),
        ("reject-3076-drawing-manipulation-inverted-bounds.json", "$.kind.manipulation.x"),
        ("reject-3076-drawing-manipulation-initial-out-of-bounds.json", "$.kind.manipulation.x.initial"),
        ("reject-3076-drawing-manipulation-zoom-nonpositive-min.json", "$.kind.manipulation.zoom.min"),
        ("reject-3076-drawing-manipulation-zoom-effective-inverted.json", "$.kind.manipulation.zoom"),
        ("reject-3076-drawing-manipulation-zero-sensitivity.json", "$.kind.manipulation.x.sensitivity"),
        ("reject-3076-drawing-manipulation-nonpositive-step.json", "$.kind.manipulation.x.step"),
        ("reject-3076-drawing-manipulation-duplicate-state-key.json", "$.kind.manipulation.y.stateKey"),
    ],
)
def test_corpus_reject_3076_vectors_refuse_at_exact_path(fixture: str, expected_path: str) -> None:
    raw = (CORPUS_ROOT / "reject" / fixture).read_text(encoding="utf-8")
    result = decode_node(raw)
    assert isinstance(result, Err), f"{fixture} unexpectedly decoded"
    assert result.error.code == WRONG_TYPE
    assert result.error.path == expected_path


@pytest.mark.parametrize(
    "manipulation,expected_code,expected_path",
    [
        ({}, WRONG_TYPE, "$.kind.manipulation"),
        ({"x": {}}, MISSING_FIELD, "$.kind.manipulation.x.stateKey"),
        ({"x": {"stateKey": ""}}, WRONG_TYPE, "$.kind.manipulation.x.stateKey"),
        ({"x": {"stateKey": "canvas.x", "max": "Infinity"}}, WRONG_TYPE, "$.kind.manipulation.x.max"),
        ({"x": {"stateKey": "canvas.x", "initial": "-Infinity"}}, WRONG_TYPE, "$.kind.manipulation.x.initial"),
        ({"x": {"stateKey": "canvas.x", "sensitivity": "NaN"}}, WRONG_TYPE, "$.kind.manipulation.x.sensitivity"),
        ({"x": {"stateKey": "canvas.x", "step": -0.5}}, WRONG_TYPE, "$.kind.manipulation.x.step"),
        ({"zoom": {"stateKey": "canvas.zoom", "max": 0}}, WRONG_TYPE, "$.kind.manipulation.zoom.max"),
        ({"zoom": {"stateKey": "canvas.zoom", "min": 5}}, WRONG_TYPE, "$.kind.manipulation.zoom"),
        ({"zoom": {"stateKey": "canvas.zoom", "initial": 5}}, WRONG_TYPE, "$.kind.manipulation.zoom.initial"),
        ({"panX": {"stateKey": "k"}, "zoom": {"stateKey": "k"}}, WRONG_TYPE, "$.kind.manipulation.zoom.stateKey"),
        ({"x": {"stateKey": "canvas.x"}, "reset": "yes"}, WRONG_TYPE, "$.kind.manipulation.reset"),
    ],
)
def test_decode_rejects_additional_manipulation_edge_cases(
    manipulation: dict[str, object],
    expected_code: str,
    expected_path: str,
) -> None:
    result = decode_node(_drawing_doc(manipulation))
    assert isinstance(result, Err), f"expected Err, got {result}"
    assert result.error.code == expected_code
    assert result.error.path == expected_path


def test_undeclared_members_on_manipulation_and_axis_are_kept_and_flagged() -> None:
    decoded = decode_node(_drawing_doc({"extraManip": 1, "x": {"extraAxis": "kept", "stateKey": "canvas.x"}}))
    assert isinstance(decoded, Ok), decoded
    encoded = encode_node(decoded.value)
    assert '"extraManip":1' in encoded
    assert '"extraAxis":"kept"' in encoded
    codes = [(f.code, f.path) for f in validate_node(decoded.value)]
    assert ("FUARAN175", "$.kind.manipulation.extraManip") in codes
    assert ("FUARAN175", "$.kind.manipulation.x.extraAxis") in codes


# ── Pre-emit validator (FUARAN184–FUARAN189) ─────────────────────────────────


def _codes(node: t.UiNode) -> list[str]:
    return [f.code for f in validate_node(node.to_wire())]


def test_validator_clean_on_valid_manipulation_tree() -> None:
    tree = fuaran.drawing(
        "d-valid",
        view_box=t.ViewBox(0, 0, 100, 68),
        manipulation=t.DrawingManipulation(
            x=t.DrawingAxisBinding("canvas.x", initial=0.0, sensitivity=0.0314, step=0.05),
            y=t.DrawingAxisBinding("canvas.y", initial=0.4, min=-1.48, max=1.48, sensitivity=-0.0314, step=0.05),
            pan_x=t.DrawingAxisBinding("canvas.panX", initial=0.0, min=-50.0, max=50.0),
            pan_y=t.DrawingAxisBinding("canvas.panY", initial=0.0, min=-50.0, max=50.0),
            zoom=t.DrawingAxisBinding("canvas.zoom", initial=1.0, min=0.25, max=4.0),
            reset=True,
        ),
    )
    assert _codes(tree) == []


def test_validator_fuaran184_empty_manipulation() -> None:
    tree = fuaran.drawing(
        "d-empty",
        view_box=t.ViewBox(0, 0, 100, 100),
        manipulation=t.DrawingManipulation(reset=True),
    )
    assert _codes(tree) == ["FUARAN184"]


@pytest.mark.parametrize("bad_key", ["", "   ", "host.dragX"])
def test_validator_fuaran185_invalid_state_key(bad_key: str) -> None:
    tree = fuaran.drawing(
        "d-bad-key",
        view_box=t.ViewBox(0, 0, 100, 100),
        manipulation=t.DrawingManipulation(x=t.DrawingAxisBinding(bad_key)),
    )
    assert _codes(tree) == ["FUARAN185"]


@pytest.mark.parametrize(
    "manip",
    [
        t.DrawingManipulation(x=t.DrawingAxisBinding("canvas.x", min=float("nan"))),
        t.DrawingManipulation(x=t.DrawingAxisBinding("canvas.x", min=10.0, max=-10.0)),
        t.DrawingManipulation(x=t.DrawingAxisBinding("canvas.x", initial=20.0, min=-10.0, max=10.0)),
        t.DrawingManipulation(zoom=t.DrawingAxisBinding("canvas.zoom", min=0.0)),
        t.DrawingManipulation(zoom=t.DrawingAxisBinding("canvas.zoom", max=-1.0)),
        t.DrawingManipulation(zoom=t.DrawingAxisBinding("canvas.zoom", max=0.1)),
        t.DrawingManipulation(zoom=t.DrawingAxisBinding("canvas.zoom", initial=0.1)),
    ],
)
def test_validator_fuaran186_invalid_bounds(manip: t.DrawingManipulation) -> None:
    tree = fuaran.drawing("d-bad-bounds", view_box=t.ViewBox(0, 0, 100, 100), manipulation=manip)
    assert _codes(tree) == ["FUARAN186"]


@pytest.mark.parametrize(
    "manip",
    [
        t.DrawingManipulation(x=t.DrawingAxisBinding("canvas.x", sensitivity=0.0)),
        t.DrawingManipulation(x=t.DrawingAxisBinding("canvas.x", sensitivity=float("inf"))),
        t.DrawingManipulation(x=t.DrawingAxisBinding("canvas.x", step=0.0)),
        t.DrawingManipulation(x=t.DrawingAxisBinding("canvas.x", step=-1.0)),
        t.DrawingManipulation(x=t.DrawingAxisBinding("canvas.x", step=float("nan"))),
    ],
)
def test_validator_fuaran187_invalid_param(manip: t.DrawingManipulation) -> None:
    tree = fuaran.drawing("d-bad-param", view_box=t.ViewBox(0, 0, 100, 100), manipulation=manip)
    assert _codes(tree) == ["FUARAN187"]


def test_validator_fuaran188_duplicate_state_key() -> None:
    tree = fuaran.drawing(
        "d-dup",
        view_box=t.ViewBox(0, 0, 100, 100),
        manipulation=t.DrawingManipulation(
            x=t.DrawingAxisBinding("canvas.shared"),
            y=t.DrawingAxisBinding("canvas.shared"),
        ),
    )
    assert _codes(tree) == ["FUARAN188"]


@pytest.mark.parametrize(
    "vb",
    [
        t.ViewBox(0, 0, 0, 100),
        t.ViewBox(0, 0, 100, -5),
        t.ViewBox(float("nan"), 0, 100, 100),
        t.ViewBox(0, 0, float("inf"), 100),
    ],
)
def test_validator_fuaran189_degenerate_viewbox(vb: t.ViewBox) -> None:
    tree = fuaran.drawing(
        "d-degen",
        view_box=vb,
        manipulation=t.DrawingManipulation(x=t.DrawingAxisBinding("canvas.x")),
    )
    assert _codes(tree) == ["FUARAN189"]


# ── Inert SSR degradation & reference CSS ────────────────────────────────────


def test_ssr_degrades_inert_byte_identically_with_zero_state_key_disclosure() -> None:
    shapes = (t.Circle(50, 34, 12, style=t.DrawStyle(fill=t.Static("#3366cc"))),)
    plain = fuaran.drawing("d-ssr", view_box=t.ViewBox(0, 0, 100, 68), title="Surface", shapes=shapes)
    interactive = fuaran.drawing(
        "d-ssr",
        view_box=t.ViewBox(0, 0, 100, 68),
        title="Surface",
        shapes=shapes,
        manipulation=t.DrawingManipulation(
            x=t.DrawingAxisBinding("secret.axis.x", initial=0.0, sensitivity=0.0314, step=0.05),
            y=t.DrawingAxisBinding("secret.axis.y", initial=0.4, min=-1.48, max=1.48, sensitivity=-0.0314),
            pan_x=t.DrawingAxisBinding("secret.pan.x", min=-50.0, max=50.0),
            pan_y=t.DrawingAxisBinding("secret.pan.y", min=-50.0, max=50.0),
            zoom=t.DrawingAxisBinding("secret.zoom", initial=1.0, min=0.25, max=4.0),
            reset=True,
        ),
    )

    plain_html = render_html(plain.to_wire())
    interactive_html = render_html(interactive.to_wire())
    assert interactive_html == plain_html

    renderer = Renderer(BindingSources(), {})
    assert renderer.bare_drawing_svg(interactive.to_wire().kind.fields) == renderer.bare_drawing_svg(
        plain.to_wire().kind.fields
    )

    # Zero fake affordances and zero state-key disclosure.
    for forbidden in (
        "tabindex",
        'role="group"',
        'role="slider"',
        "aria-keyshortcuts",
        "fuaran-drawing-interactive",
        "fuaran-drawing-surface",
        "secret.axis.x",
        "secret.axis.y",
        "secret.pan.x",
        "secret.pan.y",
        "secret.zoom",
    ):
        assert forbidden not in interactive_html, f"SSR leaked {forbidden!r}"


def test_reference_css_carries_drawing_manipulation_rules_and_fingerprint() -> None:
    css = Path(reference_css_path()).read_text(encoding="utf-8")
    assert "fuaran-vocabulary-fingerprint: fv1:" in css
    for hook in (
        ".fuaran-drawing-interactive",
        ".fuaran-drawing-surface",
        ".fuaran-drawing-surface--dragging",
        ".fuaran-drawing-surface:focus-visible",
    ):
        assert hook in css
