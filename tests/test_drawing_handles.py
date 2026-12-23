"""Phase 3077 — declarative 2D draggable handles on ``Drawing``.

Pins decode, canonical omission, all fourteen cross-host reject classes (R3/R4/R6–R10 +
cross-slot manipulation/handles collision), pre-emit validation (``FUARAN190``–``FUARAN198``),
inert SSR degradation parity, and reference stylesheet sync.
"""

from __future__ import annotations

import hashlib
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


def _drawing_doc(
    handles: object,
    *,
    manipulation: dict[str, object] | None = None,
) -> str:
    kind: dict[str, object] = {
        "$type": "Drawing",
        "handles": handles,
        "shapes": [],
        "style": {},
        "viewBox": {"height": 100, "minX": 0, "minY": 0, "width": 100},
    }
    if manipulation is not None:
        kind["manipulation"] = manipulation
    return json.dumps({"id": "d-handles", "kind": kind})


# ── Decode, canonical omission & existing fixture byte-identity ──────────────


def test_existing_seven_drawing_fixtures_round_trip_byte_identically() -> None:
    existing = (
        "drawing-1.json",
        "drawing-empty.json",
        "drawing-manipulation.json",
        "drawing-manipulation-minimal.json",
        "drawing-nonfinite-sentinels.json",
        "drawing-rotated-labels.json",
        "drawing-tipped-shapes.json",
    )
    for name in existing:
        raw = (CORPUS_ROOT / "nodes" / name).read_text(encoding="utf-8").strip()
        decoded = decode_node(raw)
        assert isinstance(decoded, Ok), f"{name}: {decoded}"
        assert "handles" not in decoded.value.kind.fields
        assert encode_node(decoded.value) == raw


@pytest.mark.parametrize(
    "fixture",
    [
        "drawing-handles.json",
        "drawing-handles-1d.json",
        "drawing-handles-scaled.json",
        "drawing-manipulation-and-handles.json",
    ],
)
def test_new_drawing_handles_fixtures_round_trip_and_validate_cleanly(fixture: str) -> None:
    raw = (CORPUS_ROOT / "nodes" / fixture).read_text(encoding="utf-8").strip()
    decoded = decode_node(raw)
    assert isinstance(decoded, Ok), f"{fixture}: {decoded}"
    assert encode_node(decoded.value) == raw
    assert validate_node(decoded.value) == []


def test_empty_handles_omits_on_encode_and_decode() -> None:
    authored = fuaran.drawing("d-empty-h", view_box=t.ViewBox(0, 0, 100, 100), handles=())
    wire = encode(authored)
    assert '"handles"' not in wire

    decoded = decode_node(_drawing_doc([]))
    assert isinstance(decoded, Ok), decoded
    assert "handles" not in decoded.value.kind.fields
    assert '"handles"' not in encode_node(decoded.value)


def test_minimal_handle_omits_unset_optional_fields() -> None:
    authored = fuaran.drawing(
        "d-min-h",
        view_box=t.ViewBox(0, 0, 100, 100),
        handles=[t.DrawingHandle(id="p0", label="Origin", x_state_key="pt.x")],
    )
    wire = encode(authored)
    assert '"handles":[{"id":"p0","label":"Origin","xStateKey":"pt.x"}]' in wire
    for omitted in ('"hitRadius"', '"step"', '"x":', '"xBounds"', '"y":', '"yBounds"', '"yStateKey"'):
        assert omitted not in wire


# ── Decode rejections (14 corpus vectors + additional edge cases) ────────────


@pytest.mark.parametrize(
    "fixture,expected_path",
    [
        ("reject-3077-drawing-handles-empty-id.json", "$.kind.handles[0].id"),
        ("reject-3077-drawing-handles-duplicate-id.json", "$.kind.handles[1].id"),
        ("reject-3077-drawing-handles-no-bound-axis.json", "$.kind.handles[0]"),
        ("reject-3077-drawing-handles-empty-state-key.json", "$.kind.handles[0].xStateKey"),
        ("reject-3077-drawing-handles-host-state-key.json", "$.kind.handles[0].xStateKey"),
        ("reject-3077-drawing-handles-nonfinite-x.json", "$.kind.handles[0].x"),
        ("reject-3077-drawing-handles-inverted-bounds.json", "$.kind.handles[0].xBounds"),
        ("reject-3077-drawing-handles-coord-out-of-bounds.json", "$.kind.handles[0].x"),
        ("reject-3077-drawing-handles-nonpositive-step.json", "$.kind.handles[0].step"),
        ("reject-3077-drawing-handles-nonpositive-hit-radius.json", "$.kind.handles[0].hitRadius"),
        ("reject-3077-drawing-handles-too-many.json", "$.kind.handles"),
        ("reject-3077-drawing-handles-same-axis-state-key.json", "$.kind.handles[0].yStateKey"),
        ("reject-3077-drawing-handles-duplicate-state-key.json", "$.kind.handles[1].xStateKey"),
        ("reject-3077-drawing-handles-cross-slot-state-key.json", "$.kind.handles[0].xStateKey"),
    ],
)
def test_corpus_reject_3077_vectors_refuse_at_exact_path(fixture: str, expected_path: str) -> None:
    raw = (CORPUS_ROOT / "reject" / fixture).read_text(encoding="utf-8")
    result = decode_node(raw)
    assert isinstance(result, Err), f"{fixture} unexpectedly decoded"
    assert result.error.code == WRONG_TYPE
    assert result.error.path == expected_path


@pytest.mark.parametrize(
    "handles,manipulation,expected_code,expected_path",
    [
        ("not-a-list", None, WRONG_TYPE, "$.kind.handles"),
        ([{"label": "A", "xStateKey": "a.x"}], None, MISSING_FIELD, "$.kind.handles[0].id"),
        ([{"id": "pA", "xStateKey": "a.x"}], None, MISSING_FIELD, "$.kind.handles[0].label"),
        ([{"id": "pA", "label": "A", "yStateKey": ""}], None, WRONG_TYPE, "$.kind.handles[0].yStateKey"),
        ([{"id": "pA", "label": "A", "yStateKey": "host.y"}], None, WRONG_TYPE, "$.kind.handles[0].yStateKey"),
        (
            [{"id": "pA", "label": "A", "y": "Infinity", "yStateKey": "a.y"}],
            None,
            WRONG_TYPE,
            "$.kind.handles[0].y",
        ),
        (
            [{"id": "pA", "label": "A", "xBounds": {"max": 10}, "xStateKey": "a.x"}],
            None,
            MISSING_FIELD,
            "$.kind.handles[0].xBounds.min",
        ),
        (
            [{"id": "pA", "label": "A", "yBounds": {"max": "NaN", "min": 0}, "yStateKey": "a.y"}],
            None,
            WRONG_TYPE,
            "$.kind.handles[0].yBounds.max",
        ),
        (
            [{"id": "pA", "label": "A", "yBounds": {"max": 5, "min": 15}, "yStateKey": "a.y"}],
            None,
            WRONG_TYPE,
            "$.kind.handles[0].yBounds",
        ),
        (
            [{"id": "pA", "label": "A", "y": -5, "yBounds": {"max": 50, "min": 0}, "yStateKey": "a.y"}],
            None,
            WRONG_TYPE,
            "$.kind.handles[0].y",
        ),
        (
            [{"id": "pA", "label": "A", "step": -1, "xStateKey": "a.x"}],
            None,
            WRONG_TYPE,
            "$.kind.handles[0].step",
        ),
        (
            [{"id": "pA", "label": "A", "hitRadius": 0, "xStateKey": "a.x"}],
            None,
            WRONG_TYPE,
            "$.kind.handles[0].hitRadius",
        ),
        (
            [{"id": "pA", "label": "A", "yStateKey": "canvas.zoom"}],
            {"zoom": {"stateKey": "canvas.zoom"}},
            WRONG_TYPE,
            "$.kind.handles[0].yStateKey",
        ),
    ],
)
def test_decode_rejects_additional_handle_edge_cases(
    handles: object,
    manipulation: dict[str, object] | None,
    expected_code: str,
    expected_path: str,
) -> None:
    result = decode_node(_drawing_doc(handles, manipulation=manipulation))
    assert isinstance(result, Err), f"expected Err, got {result}"
    assert result.error.code == expected_code
    assert result.error.path == expected_path


def test_undeclared_members_on_handle_and_bounds_are_kept_and_flagged() -> None:
    decoded = decode_node(
        _drawing_doc(
            [
                {
                    "extraHandle": "kept",
                    "id": "pA",
                    "label": "Point A",
                    "xBounds": {"extraBound": 7, "max": 90, "min": 10},
                    "xStateKey": "pt.a.x",
                }
            ]
        )
    )
    assert isinstance(decoded, Ok), decoded
    encoded = encode_node(decoded.value)
    assert '"extraHandle":"kept"' in encoded
    assert '"extraBound":7' in encoded
    codes = [(f.code, f.path) for f in validate_node(decoded.value)]
    assert ("FUARAN175", "$.kind.handles[0].extraHandle") in codes
    assert ("FUARAN175", "$.kind.handles[0].xBounds.extraBound") in codes


# ── Pre-emit validator (FUARAN190–FUARAN198) ─────────────────────────────────


def _codes(node: t.UiNode) -> list[str]:
    return [f.code for f in validate_node(node.to_wire())]


def test_validator_clean_on_valid_handles_and_combined_manipulation() -> None:
    tree = fuaran.drawing(
        "d-valid-h",
        view_box=t.ViewBox(0, 0, 100, 68),
        manipulation=t.DrawingManipulation(
            x=t.DrawingAxisBinding("canvas.x"),
            zoom=t.DrawingAxisBinding("canvas.zoom"),
            reset=True,
        ),
        handles=[
            t.DrawingHandle(
                id="pA",
                label="Point A",
                x_state_key="pt.a.x",
                y_state_key="pt.a.y",
                x=18,
                y=20,
                x_bounds=(4, 96),
                y_bounds=(4, 60),
                step=1,
                hit_radius=4.5,
            ),
            t.DrawingHandle(
                id="pB",
                label=t.Bound(t.State("pt.b.label", "")),
                x_state_key="pt.b.x",
            ),
        ],
    )
    assert _codes(tree) == []


def test_validator_fuaran190_limit_exceeded() -> None:
    handles = [t.DrawingHandle(id=f"h{i}", label=f"Handle {i}", x_state_key=f"h.{i}.x") for i in range(65)]
    tree = fuaran.drawing("d-too-many", view_box=t.ViewBox(0, 0, 100, 100), handles=handles)
    assert _codes(tree) == ["FUARAN190"]


@pytest.mark.parametrize(
    "handles",
    [
        [t.DrawingHandle(id="", label="Empty", x_state_key="a.x")],
        [t.DrawingHandle(id="   ", label="Space", x_state_key="a.x")],
        [
            t.DrawingHandle(id="dup", label="First", x_state_key="a.x"),
            t.DrawingHandle(id="dup", label="Second", x_state_key="b.x"),
        ],
    ],
)
def test_validator_fuaran191_invalid_handle_id(handles: list[t.DrawingHandle]) -> None:
    tree = fuaran.drawing("d-bad-id", view_box=t.ViewBox(0, 0, 100, 100), handles=handles)
    assert _codes(tree) == ["FUARAN191"]


@pytest.mark.parametrize("bad_label", ["", "   ", t.LiteralText("  \t ")])
def test_validator_fuaran192_empty_literal_label(bad_label: t.TextInput) -> None:
    tree = fuaran.drawing(
        "d-empty-label",
        view_box=t.ViewBox(0, 0, 100, 100),
        handles=[t.DrawingHandle(id="pA", label=bad_label, x_state_key="a.x")],
    )
    assert _codes(tree) == ["FUARAN192"]


@pytest.mark.parametrize(
    "kind,places,values",
    [
        (t.LinearDrawingScale(), (10, 10), (0, 5)),
        (t.LinearDrawingScale(), (90, 10), (5, 5)),
        (t.Log10DrawingScale(), (90, 10), (0, 5)),
        (t.SymLogDrawingScale(0), (90, 10), (0, 5)),
    ],
)
def test_validator_fuaran216_a_scale_with_no_way_back(
    kind: t.DrawingScaleKind, places: tuple[float, float], values: tuple[float, float]
) -> None:
    def codes(scale: t.DrawingScale, y_bounds: tuple[float, float] | None = None) -> list[tuple[str, str]]:
        handle = t.DrawingHandle("h", "H", y_state_key="h", y_bounds=y_bounds, y_scale=scale)
        tree = fuaran.drawing("d", view_box=t.ViewBox(0, 0, 100, 100), handles=[handle])
        return [(f.code, f.message) for f in validate_node(tree.to_wire())]

    said = "drawing 'd' handles[0] ('h') yScale cannot be turned back into a value: "
    assert codes(t.DrawingScale(kind, *places, *values)) == [
        (
            "FUARAN216",
            said + "it needs two different values, each of which it can place, at two different places (Phase 3129)",
        )
    ]
    decades = t.DrawingScale(t.Log10DrawingScale(), 90, 10, 1, 1000)
    assert codes(decades, (1, 10)) == []
    assert codes(decades, (0, 10)) == [
        ("FUARAN216", said + "it has no place for the lower of its yBounds (Phase 3129)")
    ]


def test_validator_fuaran193_no_bound_axis() -> None:
    tree = fuaran.drawing(
        "d-no-axis",
        view_box=t.ViewBox(0, 0, 100, 100),
        handles=[t.DrawingHandle(id="pA", label="Point A", x=10, y=20)],
    )
    assert _codes(tree) == ["FUARAN193"]


@pytest.mark.parametrize(
    "handle",
    [
        t.DrawingHandle(id="pA", label="A", x_state_key=""),
        t.DrawingHandle(id="pA", label="A", x_state_key="   "),
        t.DrawingHandle(id="pA", label="A", x_state_key="host.drag"),
        t.DrawingHandle(id="pA", label="A", y_state_key=""),
        t.DrawingHandle(id="pA", label="A", y_state_key="host.drag"),
    ],
)
def test_validator_fuaran194_invalid_state_key(handle: t.DrawingHandle) -> None:
    tree = fuaran.drawing("d-bad-key", view_box=t.ViewBox(0, 0, 100, 100), handles=[handle])
    assert _codes(tree) == ["FUARAN194"]


@pytest.mark.parametrize(
    "handle",
    [
        t.DrawingHandle(id="pA", label="A", x_state_key="a.x", x=float("nan")),
        t.DrawingHandle(id="pA", label="A", y_state_key="a.y", y=float("inf")),
        t.DrawingHandle(id="pA", label="A", x_state_key="a.x", x_bounds=(float("nan"), 10.0)),
        t.DrawingHandle(id="pA", label="A", y_state_key="a.y", y_bounds=(0.0, float("-inf"))),
        t.DrawingHandle(id="pA", label="A", x_state_key="a.x", x_bounds=(20.0, 10.0)),
        t.DrawingHandle(id="pA", label="A", y_state_key="a.y", y_bounds=(20.0, 10.0)),
        t.DrawingHandle(id="pA", label="A", x_state_key="a.x", x=99.0, x_bounds=(10.0, 50.0)),
        t.DrawingHandle(id="pA", label="A", y_state_key="a.y", y=-1.0, y_bounds=(0.0, 50.0)),
    ],
)
def test_validator_fuaran195_invalid_bounds(handle: t.DrawingHandle) -> None:
    tree = fuaran.drawing("d-bad-bounds", view_box=t.ViewBox(0, 0, 100, 100), handles=[handle])
    assert _codes(tree) == ["FUARAN195"]


@pytest.mark.parametrize(
    "handle",
    [
        t.DrawingHandle(id="pA", label="A", x_state_key="a.x", step=0.0),
        t.DrawingHandle(id="pA", label="A", x_state_key="a.x", step=-1.0),
        t.DrawingHandle(id="pA", label="A", x_state_key="a.x", step=float("nan")),
        t.DrawingHandle(id="pA", label="A", x_state_key="a.x", hit_radius=0.0),
        t.DrawingHandle(id="pA", label="A", x_state_key="a.x", hit_radius=-2.0),
        t.DrawingHandle(id="pA", label="A", x_state_key="a.x", hit_radius=float("inf")),
    ],
)
def test_validator_fuaran196_invalid_param(handle: t.DrawingHandle) -> None:
    tree = fuaran.drawing("d-bad-param", view_box=t.ViewBox(0, 0, 100, 100), handles=[handle])
    assert _codes(tree) == ["FUARAN196"]


@pytest.mark.parametrize(
    "manip,handles",
    [
        (
            None,
            [t.DrawingHandle(id="pA", label="A", x_state_key="shared", y_state_key="shared")],
        ),
        (
            None,
            [
                t.DrawingHandle(id="pA", label="A", x_state_key="shared"),
                t.DrawingHandle(id="pB", label="B", y_state_key="shared"),
            ],
        ),
        (
            t.DrawingManipulation(x=t.DrawingAxisBinding("canvas.x")),
            [t.DrawingHandle(id="pA", label="A", x_state_key="canvas.x")],
        ),
    ],
)
def test_validator_fuaran197_duplicate_and_cross_slot_state_key(
    manip: t.DrawingManipulation | None,
    handles: list[t.DrawingHandle],
) -> None:
    tree = fuaran.drawing("d-dup-key", view_box=t.ViewBox(0, 0, 100, 100), manipulation=manip, handles=handles)
    assert _codes(tree) == ["FUARAN197"]


@pytest.mark.parametrize(
    "vb",
    [
        t.ViewBox(0, 0, 0, 100),
        t.ViewBox(0, 0, 100, -5),
        t.ViewBox(float("nan"), 0, 100, 100),
        t.ViewBox(0, 0, float("inf"), 100),
    ],
)
def test_validator_fuaran198_degenerate_viewbox(vb: t.ViewBox) -> None:
    tree = fuaran.drawing(
        "d-degen-h",
        view_box=vb,
        handles=[t.DrawingHandle(id="pA", label="Point A", x_state_key="pt.a.x")],
    )
    assert _codes(tree) == ["FUARAN198"]


# ── Inert SSR degradation & reference CSS ────────────────────────────────────


def test_ssr_degrades_inert_byte_identically_with_zero_state_key_disclosure() -> None:
    shapes = (t.Line(18, 20, 74, 44, style=t.DrawStyle(stroke=t.Static("#102040"))),)
    plain = fuaran.drawing("d-ssr-h", view_box=t.ViewBox(0, 0, 100, 64), title="Points", shapes=shapes)
    with_handles = fuaran.drawing(
        "d-ssr-h",
        view_box=t.ViewBox(0, 0, 100, 64),
        title="Points",
        shapes=shapes,
        manipulation=t.DrawingManipulation(x=t.DrawingAxisBinding("secret.surface.x"), reset=True),
        handles=[
            t.DrawingHandle(
                id="pA",
                label="Point A",
                x_state_key="secret.handle.ax",
                y_state_key="secret.handle.ay",
                x=18,
                y=20,
                x_bounds=(4, 96),
                y_bounds=(4, 60),
                step=1,
                hit_radius=4.5,
            )
        ],
    )

    plain_html = render_html(plain.to_wire())
    handles_html = render_html(with_handles.to_wire())
    assert handles_html == plain_html

    renderer = Renderer(BindingSources(), {})
    assert renderer.bare_drawing_svg(with_handles.to_wire().kind.fields) == renderer.bare_drawing_svg(
        plain.to_wire().kind.fields
    )

    for forbidden in (
        "tabindex",
        'role="slider"',
        'role="group"',
        "aria-keyshortcuts",
        "data-fuaran-handle-id",
        "fuaran-drawing-handles",
        "fuaran-drawing-handle",
        "secret.surface.x",
        "secret.handle.ax",
        "secret.handle.ay",
    ):
        assert forbidden not in handles_html, f"SSR leaked {forbidden!r}"


def test_reference_css_carries_drawing_handles_rules_fingerprint_and_digest() -> None:
    css_path = Path(reference_css_path())
    raw_bytes = css_path.read_bytes()
    assert hashlib.sha256(raw_bytes).hexdigest().upper() == (
        "573F01408D91BBD0EBF55417B92F35356AED14DEC4E79FBD5070C81299D3AA1D"
    )
    css = raw_bytes.decode("utf-8")
    assert "fv1:787c6c83dac42d77" in css
    for hook in (
        ".fuaran-drawing-handles-overlay",
        ".fuaran-drawing-handles",
        ".fuaran-drawing-handle",
        ".fuaran-drawing-handle--dragging",
        ".fuaran-drawing-handle:focus-visible",
        ".fuaran-drawing-handle-hit",
        ".fuaran-drawing-handle-dot",
        ".fuaran-drawing-handle--dragging .fuaran-drawing-handle-dot",
    ):
        assert hook in css
