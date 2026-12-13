"""Phase 3159 (D78) — orthogonal landmark BoxRole, leaf Divider, §16 lenient lowering, and FUARAN199."""

from __future__ import annotations

import json

import pytest

from fuaran_ui import decode_node, encode_node
from fuaran_ui.model import Obj
from fuaran_ui.ops import apply, decode_op
from fuaran_ui.ops.apply import KIND_MISMATCH, ApplyErr
from fuaran_ui.renderer import render_html
from fuaran_ui.renderer.document import render_markdown
from fuaran_ui.renderer.email import render_email
from fuaran_ui.renderer.speech import project as project_speech
from fuaran_ui.result import WRONG_TYPE, Err, Ok
from fuaran_ui.schema import types as t
from fuaran_ui.ui import Accessibility, SemanticStyle, encode, fuaran, node
from fuaran_ui.validator import validate_node


def test_decode_rejects_unknown_box_role() -> None:
    res = decode_node('{"id":"b","kind":{"$type":"Box","children":[],"layout":{"$type":"Auto"},"role":"Banner"}}')
    assert isinstance(res, Err)
    assert res.error.path == "$.kind.role"


def test_legacy_dashboard_lowering_does_not_mint_main() -> None:
    res = decode_node(
        '{"id":"d","kind":{"$type":"Box","children":[],"layout":{"$type":"Flex","direction":"Vertical"},"role":"Dashboard"}}'
    )
    assert isinstance(res, Ok)
    assert res.value.kind.tag == "Box"
    assert res.value.kind.fields.get("role") == "Section"
    layout = res.value.kind.fields.get("layout")
    assert isinstance(layout, Obj) and layout.tag == "Auto"
    assert '"layout":{"$type":"Auto"}' in encode_node(res.value)
    assert '"role":"Main"' not in encode_node(res.value)


def test_legacy_card_lowering_defaults_surface_and_appearance_and_preserves_explicit() -> None:
    res = decode_node(
        '{"id":"c","kind":{"$type":"Box","children":[],"layout":{"$type":"Flex","direction":"Vertical"},"role":"Card"}}'
    )
    assert isinstance(res, Ok)
    assert res.value.kind.fields.get("role") == "Section"
    style = res.value.extras.get("style")
    assert isinstance(style, Obj)
    assert style.fields.get("surface") == "Region"
    assert style.fields.get("appearance") == "Outline"

    explicit = decode_node(
        '{"id":"c2","kind":{"$type":"Box","children":[],"layout":{"$type":"Auto"},"role":"Card"},'
        '"style":{"surface":"Canvas","appearance":"Subtle"}}'
    )
    assert isinstance(explicit, Ok)
    ex_style = explicit.value.extras.get("style")
    assert isinstance(ex_style, Obj)
    assert ex_style.fields.get("surface") == "Canvas"
    assert ex_style.fields.get("appearance") == "Subtle"


def test_legacy_separator_lowering_and_nonempty_refusal() -> None:
    res = decode_node(
        '{"id":"sep","kind":{"$type":"Box","children":[],"heading":"Or","layout":{"$type":"Flex","direction":"Vertical"},"role":"Separator"}}'
    )
    assert isinstance(res, Ok)
    assert res.value.kind.tag == "Divider"
    assert res.value.kind.fields.get("label") == "Or"
    assert res.value.kind.fields.get("orientation") == "Vertical"

    bad = decode_node(
        '{"id":"sep-bad","kind":{"$type":"Box","children":[{"id":"k","kind":{"$type":"Text","text":"x"}}],'
        '"layout":{"$type":"Flex","direction":"Vertical"},"role":"Separator"}}'
    )
    assert isinstance(bad, Err)
    assert bad.error.code == WRONG_TYPE
    assert bad.error.path == "$.kind.children"


def test_update_prop_box_role_and_divider_are_strict() -> None:
    base = decode_node('{"id":"b","kind":{"$type":"Box","children":[],"layout":{"$type":"Auto"}}}')
    assert isinstance(base, Ok)

    for legacy in ("Card", "Dashboard", "Separator"):
        op = decode_op(json.dumps({"$type": "UpdateProp", "target": "b", "path": "Role", "value": legacy}))
        assert isinstance(op, Ok)
        applied = apply(op.value, base.value)
        assert isinstance(applied, ApplyErr)
        assert applied.error.code == KIND_MISMATCH

    nav = decode_op('{"$type":"UpdateProp","target":"b","path":"Role","value":"Navigation"}')
    assert isinstance(nav, Ok)
    ok_nav = apply(nav.value, base.value)
    assert isinstance(ok_nav, Ok)
    assert '"role":"Navigation"' in encode_node(ok_nav.value)

    grp = decode_op('{"$type":"UpdateProp","target":"b","path":"Role","value":"Group"}')
    assert isinstance(grp, Ok)
    ok_grp = apply(grp.value, ok_nav.value)
    assert isinstance(ok_grp, Ok)
    assert '"role"' not in encode_node(ok_grp.value)

    div_base = decode_node(encode(fuaran.divider("dv")))
    assert isinstance(div_base, Ok)
    set_vert = decode_op('{"$type":"UpdateProp","target":"dv","path":"Orientation","value":"Vertical"}')
    assert isinstance(set_vert, Ok)
    ok_div = apply(set_vert.value, div_base.value)
    assert isinstance(ok_div, Ok)
    assert '"orientation":"Vertical"' in encode_node(ok_div.value)


@pytest.mark.parametrize(
    ("role", "expected_tag", "expected_cls"),
    [
        ("Group", "<div ", "fuaran-box-group"),
        ("Section", "<section ", "fuaran-box-section"),
        ("Main", "<main ", "fuaran-box-main"),
        ("Navigation", "<nav ", "fuaran-box-navigation"),
        ("Aside", "<aside ", "fuaran-box-aside"),
        ("Header", "<header ", "fuaran-box-header"),
        ("Footer", "<footer ", "fuaran-box-footer"),
    ],
)
def test_render_all_box_landmarks_with_grid_and_heading(role: t.BoxRole, expected_tag: str, expected_cls: str) -> None:
    tree = fuaran.box(
        "bx",
        role=role,
        layout=t.GridTemplate(cols=2),
        heading="Zone",
        children=[fuaran.text("t1", "Hello")],
    )
    html = render_html(tree.to_wire())
    assert expected_tag in html
    assert expected_cls in html
    assert "fuaran-card-heading" in html
    assert "fuaran-layout-grid" in html


def test_render_divider_html_document_email_and_speech() -> None:
    plain = fuaran.divider("d1").to_wire()
    labelled = fuaran.divider("d2", orientation="Vertical", label="Then").to_wire()

    assert '<hr class="fuaran-divider fuaran-divider-horizontal" />' in render_html(plain)
    labelled_html = render_html(labelled)
    assert "fuaran-divider-labelled" in labelled_html
    assert "fuaran-divider-vertical" in labelled_html
    assert 'role="separator"' in labelled_html
    assert 'aria-orientation="vertical"' in labelled_html
    assert "fuaran-divider-label" in labelled_html

    assert render_markdown(plain).strip() == "---"
    assert "Then" in render_markdown(labelled)
    assert "<table " in render_email(plain)
    assert "Then" in render_email(labelled)

    script_plain, _ = project_speech(plain)
    assert script_plain.utterances == ()
    script_lbl, _ = project_speech(labelled)
    assert [u.text for u in script_lbl.utterances] == ["Then"]


def test_fuaran199_single_main_landmark_validation() -> None:
    dup_tree = fuaran.box(
        "root",
        role="Section",
        children=[
            fuaran.box("m1", role="Main", children=[fuaran.text("t1", "One")]),
            fuaran.box("m2", role="Main", children=[fuaran.text("t2", "Two")]),
        ],
    ).to_wire()
    assert [f.code for f in validate_node(dup_tree)] == ["FUARAN199"]

    nested_tree = fuaran.box(
        "m1",
        role="Main",
        children=[fuaran.box("m2", role="Main", children=[fuaran.text("t1", "Nested")])],
    ).to_wire()
    assert [f.code for f in validate_node(nested_tree)] == ["FUARAN199"]

    # Hidden duplicates/ancestors are exempted from blocking active <main>
    hidden_ok = fuaran.box(
        "root",
        role="Section",
        children=[
            node.bare(fuaran.box("m1", role="Main", children=[fuaran.text("t1", "Hidden")])).replace(visible=False),
            fuaran.box("m2", role="Main", children=[fuaran.text("t2", "Live")]),
        ],
    ).to_wire()
    assert [f.code for f in validate_node(hidden_ok)] == []

    # Separate Mount scope gets its own <main> budget
    mount_ok = fuaran.box(
        "root",
        role="Main",
        children=[
            fuaran.mount(
                "mnt",
                scope_id="guest",
                inputs={"body": t.SlotArg(fuaran.box("gm", role="Main", children=[fuaran.text("gt", "Guest")]))},
            )
        ],
    ).to_wire()
    assert [f.code for f in validate_node(mount_ok)] == []

    # Legacy card author shape emits Section + Region + Outline and dashboard accessibility is region
    assert fuaran.dashboard("dash").accessibility == Accessibility(role="region")
    assert fuaran.card("crd").style == SemanticStyle(surface="Region", appearance="Outline")
    assert encode(fuaran.box("g")) == '{"id":"g","kind":{"$type":"Box","children":[],"layout":{"$type":"Auto"}}}'
