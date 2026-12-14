"""Tests for Phase 3179 (D80): sandboxed inline-document Embed (srcDoc) and container-scoped Box.themeScope."""

from __future__ import annotations

import json

from fuaran_ui import Node, Obj, decode_node, decode_op, encode_node
from fuaran_ui.limits import MAX_STRING_LENGTH
from fuaran_ui.ops import apply
from fuaran_ui.renderer import render_html as render
from fuaran_ui.result import LIMIT_EXCEEDED, MISSING_FIELD, WRONG_TYPE, Err, Ok
from fuaran_ui.schema import types as t
from fuaran_ui.ui import encode as encode_typed
from fuaran_ui.ui import fuaran
from fuaran_ui.validator import validate_node


def test_embed_src_doc_roundtrip_and_xor_refusals() -> None:
    wire = '{"id":"e1","kind":{"$type":"Embed","srcDoc":"<p>Hello</p>","title":"Inline"}}'
    decoded = decode_node(wire)
    assert isinstance(decoded, Ok)
    assert "src" not in decoded.value.kind.fields
    assert decoded.value.kind.fields["srcDoc"] == "<p>Hello</p>"
    reencoded = encode_node(decoded.value)
    assert '"srcDoc":"<p>Hello</p>"' in reencoded
    assert '"src"' not in reencoded

    both = decode_node(
        '{"id":"e2","kind":{"$type":"Embed","src":"https://example.com","srcDoc":"<p>x</p>","title":"Both"}}'
    )
    assert isinstance(both, Err)
    assert both.error.code == WRONG_TYPE
    assert both.error.path == "$.kind.srcDoc"

    neither = decode_node('{"id":"e3","kind":{"$type":"Embed","title":"Neither"}}')
    assert isinstance(neither, Err)
    assert neither.error.code == MISSING_FIELD
    assert neither.error.path == "$.kind.src"

    too_long = "a" * (MAX_STRING_LENGTH + 1)
    long_res = decode_node(json.dumps({"id": "e4", "kind": {"$type": "Embed", "srcDoc": too_long, "title": "Long"}}))
    assert isinstance(long_res, Err)
    assert long_res.error.code == LIMIT_EXCEEDED


def test_box_theme_scope_codec_and_validation() -> None:
    ok_res = decode_node(
        '{"id":"b1","kind":{"$type":"Box","children":[],"layout":{"$type":"Auto"},'
        '"themeScope":{"--fuaran-accent":"#1d4ed8","--fuaran-surface-region":"#f8fafc"}}}'
    )
    assert isinstance(ok_res, Ok)
    encoded = encode_node(ok_res.value)
    assert '"--fuaran-accent":"#1d4ed8"' in encoded
    assert '"--fuaran-surface-region":"#f8fafc"' in encoded

    bad_key = decode_node(
        '{"id":"b2","kind":{"$type":"Box","children":[],"layout":{"$type":"Auto"},"themeScope":{"--evil":"red"}}}'
    )
    assert isinstance(bad_key, Err)
    assert bad_key.error.code == WRONG_TYPE
    assert bad_key.error.path == "$.kind.themeScope.--evil"

    bad_val = decode_node(
        '{"id":"b3","kind":{"$type":"Box","children":[],"layout":{"$type":"Auto"},'
        '"themeScope":{"--fuaran-accent":"red;background:url(https://evil.example)"}}}'
    )
    assert isinstance(bad_val, Err)
    assert bad_val.error.code == WRONG_TYPE
    assert bad_val.error.path == "$.kind.themeScope.--fuaran-accent"


def test_apply_embed_toggle_and_box_theme_scope() -> None:
    base = decode_node('{"id":"e","kind":{"$type":"Embed","src":"https://example.com","title":"Frame"}}')
    assert isinstance(base, Ok)

    op_doc = decode_op('{"$type":"UpdateProp","target":"e","path":"SrcDoc","value":"<p>Inline</p>"}')
    assert isinstance(op_doc, Ok)
    after_doc = apply(op_doc.value, base.value)
    assert isinstance(after_doc, Ok)
    doc_wire = encode_node(after_doc.value)
    assert '"srcDoc":"<p>Inline</p>"' in doc_wire
    assert '"src"' not in doc_wire

    op_src = decode_op('{"$type":"UpdateProp","target":"e","path":"Src","value":"https://example.org"}')
    assert isinstance(op_src, Ok)
    after_src = apply(op_src.value, after_doc.value)
    assert isinstance(after_src, Ok)
    src_wire = encode_node(after_src.value)
    assert '"value":"https://example.org"' in src_wire
    assert '"srcDoc"' not in src_wire

    box_res = decode_node('{"id":"b","kind":{"$type":"Box","children":[],"layout":{"$type":"Auto"}}}')
    assert isinstance(box_res, Ok)
    op_theme = decode_op(
        '{"$type":"UpdateProp","target":"b","path":"ThemeScope","value":{"--fuaran-accent":"#0f766e"}}'
    )
    assert isinstance(op_theme, Ok)
    after_theme = apply(op_theme.value, box_res.value)
    assert isinstance(after_theme, Ok)
    assert '"--fuaran-accent":"#0f766e"' in encode_node(after_theme.value)


def test_smart_ctors_and_validator_fuaran200_to_203() -> None:
    inline = fuaran.embed_html("e1", src_doc="<p>Hello &mdash; world</p>", title="Inline")
    wire_inline = decode_node(encode_typed(inline))
    assert isinstance(wire_inline, Ok)
    assert validate_node(wire_inline.value) == []

    scoped = fuaran.with_theme_scope(
        {"--fuaran-accent": "#1d4ed8"},
        fuaran.card("c1", heading="Title", children=[fuaran.markdown("m1", "Body")]),
    )
    wire_scoped = decode_node(encode_typed(scoped))
    assert isinstance(wire_scoped, Ok)
    assert validate_node(wire_scoped.value) == []

    both_node = Node(
        "e-both",
        Obj("Embed", {"src": Obj("Static", {"value": "https://example.com"}), "srcDoc": "<p>x</p>", "title": "Both"}),
    )
    assert {f.code for f in validate_node(both_node)} >= {"FUARAN200"}

    neither_node = Node("e-none", Obj("Embed", {"title": "Neither"}))
    assert {f.code for f in validate_node(neither_node)} >= {"FUARAN200"}

    bad_perm = fuaran.embed("e-perm", src_doc="<p>Hi</p>", title="BadPerms", permissions=["AllowScripts"]).to_wire()
    assert {f.code for f in validate_node(bad_perm)} >= {"FUARAN201"}

    for payload in (
        "<script>alert(1)</script>",
        '<div onclick="alert(1)">x</div>',
        '<a href="javascript:alert(1)">x</a>',
        '<a href="vbscript:msgbox(1)">x</a>',
    ):
        unsafe = fuaran.embed_html("e-bad", src_doc=payload, title="Unsafe").to_wire()
        assert "FUARAN202" in {f.code for f in validate_node(unsafe)}, payload

    bad_key_box = fuaran.with_theme_scope({"--evil": "red"}, fuaran.box("b1")).to_wire()
    assert "FUARAN203" in {f.code for f in validate_node(bad_key_box)}

    bad_val_box = fuaran.with_theme_scope({"--fuaran-a": "1px;color:red"}, fuaran.box("b2")).to_wire()
    assert "FUARAN203" in {f.code for f in validate_node(bad_val_box)}


def test_render_inline_embed_and_box_theme_scope() -> None:
    # Defence-in-depth: pre-render populated permissions are forced to sandbox="" and allow is omitted.
    raw_embed = Node(
        "e1",
        t.Embed(
            src=None,
            src_doc='<p onclick="evil()">Hi</p><scr<script>ipt>bad()</script>',
            title="Preview",
            permissions=("AllowScripts", "AllowSameOrigin", "AllowFullscreen"),
        ).to_wire(),
    )
    embed_html = render(raw_embed)
    assert 'sandbox=""' in embed_html
    assert 'loading="lazy"' in embed_html
    assert 'referrerpolicy="strict-origin-when-cross-origin"' in embed_html
    assert 'srcdoc="' in embed_html
    assert "src=" not in embed_html
    assert "allow=" not in embed_html
    assert "onclick" not in embed_html
    assert "&lt;script" not in embed_html
    assert "Hi" in embed_html

    unheaded = fuaran.with_theme_scope(
        {"--fuaran-z": "2px", "--fuaran-a": "#114488"},
        fuaran.box("u1", layout=t.FlexLayout(gap=8), children=[fuaran.markdown("m1", "A")]),
    ).to_wire()
    unheaded_html = render(unheaded)
    assert 'style="--fuaran-a:#114488;--fuaran-z:2px;gap:8px"' in unheaded_html

    tree = fuaran.dashboard(
        "root",
        children=[
            fuaran.with_theme_scope(
                {"--fuaran-accent": "#1d4ed8"},
                fuaran.card("c1", heading="Head", children=[fuaran.markdown("m2", "Body")]),
            ),
            fuaran.markdown("sibling", "Outside"),
        ],
    ).to_wire()
    tree_html = render(tree)
    assert '<section class="fuaran-box-section" style="--fuaran-accent:#1d4ed8">' in tree_html
    sibling_part = tree_html[tree_html.index('data-fuaran-node-id="sibling"') :]
    assert "--fuaran-accent" not in sibling_part

    tampered_box = fuaran.with_theme_scope({"--evil": "red", "--fuaran-ok": "#0f766e"}, fuaran.box("b-bad")).to_wire()
    bad_html = render(tampered_box)
    assert 'data-fuaran-css-refused="themeScope"' in bad_html
    assert "--evil" not in bad_html
    assert "--fuaran-ok:#0f766e" in bad_html
