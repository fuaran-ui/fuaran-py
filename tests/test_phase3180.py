"""Tests for Phase 3180 (D81): Password TextFormat, Box.keyBindings, ScrollArea.followEnd, FormFieldKind.Slider."""

from __future__ import annotations

import json

from fuaran_ui import Node, decode_node, decode_op, encode_node
from fuaran_ui.ops import apply
from fuaran_ui.renderer import render_html as render
from fuaran_ui.result import UNKNOWN_DU_CASE, WRONG_TYPE, Err, Ok
from fuaran_ui.schema import types as t
from fuaran_ui.ui import action, binding, fuaran, rule
from fuaran_ui.ui import encode as encode_typed
from fuaran_ui.validator import validate_node


def test_text_format_password_roundtrip_and_render() -> None:
    node = fuaran.form(
        "frm-pw",
        fields=[
            t.FormField(
                "secret",
                t.LiteralText("Secret"),
                t.TextField(value=binding.static("s3cr3t"), on_change=False),
                required=True,
                rule=rule.format("password"),
            ),
            t.FormField(
                "plain",
                t.LiteralText("Plain"),
                t.TextField(value=binding.static("ok"), on_change=False),
            ),
        ],
        on_submit=action.chain([]),
        submit_label="Save",
    )
    wire = encode_typed(node)
    assert '"format":"password"' in wire
    decoded = decode_node(wire)
    assert isinstance(decoded, Ok)
    assert encode_node(decoded.value) == wire

    bad_fmt = decode_node(
        '{"id":"f-bad","kind":{"$type":"Form","fields":[{"id":"p","kind":{"$type":"Text"},'
        '"label":"P","rule":{"format":"pin"}}],"onSubmit":{"$type":"Chain","ops":[]},"submitLabel":"Go"}}'
    )
    assert isinstance(bad_fmt, Err)
    assert bad_fmt.error.code == UNKNOWN_DU_CASE
    assert bad_fmt.error.path == "$.kind.fields[0].rule.format"

    html = render(decoded.value)
    assert 'type="password"' in html
    assert 'autocomplete="off"' in html
    assert 'spellcheck="false"' in html


def test_box_key_bindings_codec_apply_validator_and_render() -> None:
    boxed = fuaran.with_key_bindings(
        [
            t.KeyBinding("Enter", action.notify("go", True)),
            t.KeyBinding("Escape", action.notify("cancel", True)),
        ],
        fuaran.card("kb-card", heading="Shortcuts", children=[fuaran.markdown("m1", "Body")]),
    )
    wire = encode_typed(boxed)
    assert '"keyBindings":[{"action":{"$type":"Notify","channel":"go","payload":true},"key":"Enter"}' in wire
    dec = decode_node(wire)
    assert isinstance(dec, Ok)
    assert encode_node(dec.value) == wire
    assert validate_node(dec.value) == []

    empty_wire = decode_node(
        '{"id":"b-empty","kind":{"$type":"Box","children":[],"keyBindings":[],"layout":{"$type":"Auto"}}}'
    )
    assert isinstance(empty_wire, Ok)
    assert "keyBindings" not in encode_node(empty_wire.value)

    dup = decode_node(
        '{"id":"b-dup","kind":{"$type":"Box","children":[],"keyBindings":['
        '{"action":{"$type":"Chain","ops":[]},"key":"Enter"},'
        '{"action":{"$type":"Notify","channel":"x","payload":1},"key":"Enter"}'
        '],"layout":{"$type":"Auto"}}}'
    )
    assert isinstance(dup, Err)
    assert dup.error.code == WRONG_TYPE
    assert dup.error.path == "$.kind.keyBindings[1].key"

    bad_key = decode_node(
        '{"id":"b-unk","kind":{"$type":"Box","children":[],"keyBindings":['
        '{"action":{"$type":"Chain","ops":[]},"key":"Spacebar"}],"layout":{"$type":"Auto"}}}'
    )
    assert isinstance(bad_key, Err)
    assert bad_key.error.code == UNKNOWN_DU_CASE
    assert bad_key.error.path == "$.kind.keyBindings[0].key"

    op_add = decode_op(
        '{"$type":"UpdateProp","target":"b-empty","path":"KeyBindings","value":'
        '[{"action":{"$type":"Notify","channel":"ok","payload":true},"key":"ArrowDown"}]}'
    )
    assert isinstance(op_add, Ok)
    after_add = apply(op_add.value, empty_wire.value)
    assert isinstance(after_add, Ok)
    assert '"key":"ArrowDown"' in encode_node(after_add.value)

    op_clr = decode_op('{"$type":"UpdateProp","target":"b-empty","path":"KeyBindings","value":[]}')
    assert isinstance(op_clr, Ok)
    after_clr = apply(op_clr.value, after_add.value)
    assert isinstance(after_clr, Ok)
    assert "keyBindings" not in encode_node(after_clr.value)

    dup_ast = t.Box(
        key_bindings=(t.KeyBinding("Enter", t.Chain()), t.KeyBinding("Enter", t.Chain())),
    ).to_wire()
    assert "FUARAN204" in {f.code for f in validate_node(Node("kb-dup", dup_ast))}

    html = render(dec.value)
    assert '<section class="fuaran-box-section" tabindex="0" data-fuaran-key-bindings="Enter,Escape">' in html


def test_scroll_area_follow_end_codec_apply_and_render() -> None:
    sa = fuaran.scroll_area("sa-pin", children=[fuaran.markdown("m", "Line")], follow_end=True)
    wire = encode_typed(sa)
    assert '"followEnd":true' in wire
    dec = decode_node(wire)
    assert isinstance(dec, Ok)
    assert encode_node(dec.value) == wire

    default_sa = decode_node(
        '{"id":"sa-def","kind":{"$type":"ScrollArea","children":[],"followEnd":false,"orientation":"Vertical"}}'
    )
    assert isinstance(default_sa, Ok)
    assert "followEnd" not in encode_node(default_sa.value)

    bad = decode_node(
        '{"id":"sa-bad","kind":{"$type":"ScrollArea","children":[],"followEnd":"yes","orientation":"Vertical"}}'
    )
    assert isinstance(bad, Err)
    assert bad.error.code == WRONG_TYPE
    assert bad.error.path == "$.kind.followEnd"

    op = decode_op('{"$type":"UpdateProp","target":"sa-def","path":"FollowEnd","value":true}')
    assert isinstance(op, Ok)
    updated = apply(op.value, default_sa.value)
    assert isinstance(updated, Ok)
    assert '"followEnd":true' in encode_node(updated.value)

    assert 'data-fuaran-follow-end="true"' in render(dec.value)
    assert "data-fuaran-follow-end" not in render(default_sa.value)


def test_slider_codec_validator_and_render() -> None:
    frm = fuaran.form(
        "frm-sl",
        fields=[
            t.FormField(
                "gain",
                t.LiteralText("Gain"),
                t.SliderField(
                    min=0.0,
                    max=100.0,
                    value=binding.static(150.0),
                    step=5.0,
                    unit="dB",
                    on_change=action.notify("gain", True),
                ),
            )
        ],
        on_submit=action.chain([]),
        submit_label="Apply",
    )
    dec = decode_node(encode_typed(frm))
    assert isinstance(dec, Ok)
    assert {f.code for f in validate_node(dec.value)} == {"FUARAN206"}

    html = render(dec.value)
    assert 'class="fuaran-field-slider"' in html
    assert 'type="range"' in html
    assert 'min="0"' in html
    assert 'max="100"' in html
    assert 'step="5"' in html
    assert 'value="100"' in html
    assert 'aria-valuemin="0"' in html
    assert 'aria-valuemax="100"' in html
    assert 'aria-valuenow="100"' in html
    assert 'aria-valuetext="100 dB"' in html
    assert 'data-fuaran-slider-unit="dB"' in html

    min_ge_max = decode_node(
        '{"id":"f1","kind":{"$type":"Form","fields":[{"id":"s","kind":{"$type":"Slider","max":10,"min":10},'
        '"label":"S"}],"onSubmit":{"$type":"Chain","ops":[]},"submitLabel":"Go"}}'
    )
    assert isinstance(min_ge_max, Err)
    assert min_ge_max.error.code == WRONG_TYPE
    assert min_ge_max.error.path == "$.kind.fields[0].kind"

    bad_step = decode_node(
        '{"id":"f2","kind":{"$type":"Form","fields":[{"id":"s","kind":{"$type":"Slider","max":10,"min":0,"step":0},'
        '"label":"S"}],"onSubmit":{"$type":"Chain","ops":[]},"submitLabel":"Go"}}'
    )
    assert isinstance(bad_step, Err)
    assert bad_step.error.code == WRONG_TYPE
    assert bad_step.error.path == "$.kind.fields[0].kind.step"

    bad_ast = fuaran.filters(
        "fl-bad",
        items=[t.FilterSpec("cutoff", t.LiteralText("Cutoff"), t.SliderField(min=100.0, max=10.0, step=-1.0))],
    ).to_wire()
    assert "FUARAN205" in {f.code for f in validate_node(bad_ast)}
    assert json.loads(encode_node(bad_ast))["id"] == "fl-bad"
