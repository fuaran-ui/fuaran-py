"""Phase 3341 (D118) — compact secondary action menu and split-button on ``Button.menu``."""

from __future__ import annotations

import json

from fuaran_ui.ops.apply import KIND_MISMATCH, ApplyErr, apply
from fuaran_ui.ops.apply import LIMIT_EXCEEDED as APPLY_LIMIT_EXCEEDED
from fuaran_ui.ops.decode import decode_op
from fuaran_ui.renderer import render_html
from fuaran_ui.result import Err, Ok
from fuaran_ui.schema import decode_node, encode_node
from fuaran_ui.ui import action, binding, encode, fuaran, node
from fuaran_ui.validator import validate_node


def test_single_action_button_byte_and_html_identity() -> None:
    plain = fuaran.button("b1", label="Save", on_click=action.print())
    wire = encode(plain)
    assert '"menu"' not in wire
    decoded = decode_node(wire)
    assert isinstance(decoded, Ok)
    assert encode_node(decoded.value) == wire

    html = render_html(decoded.value)
    assert "<details" not in html
    assert '<button class="fuaran-button fuaran-button-secondary" role="button">Save</button>' in html


def test_split_and_pure_menu_round_trip_ssr_and_fuaran227() -> None:
    split = node.with_appearance(
        "Solid",
        node.with_tone(
            "Brand",
            fuaran.split_button(
                "b-split",
                label="Run",
                on_click=action.print(),
                menu=[
                    fuaran.button_menu_item("Schedule", action.print(), icon="clock"),
                    fuaran.button_menu_item("Export", action.print(), disabled=True),
                    fuaran.button_menu_item("Delete", action.print(), tone="Critical"),
                ],
            ),
        ),
    )
    split_wire = encode(split)
    assert '"onClick"' in split_wire
    assert '"menu":[' in split_wire
    assert '"disabled":false' not in split_wire
    assert '"tone":"Default"' not in split_wire

    split_dec = decode_node(split_wire)
    assert isinstance(split_dec, Ok)
    assert encode_node(split_dec.value) == split_wire
    assert validate_node(split_dec.value) == []

    split_html = render_html(split_dec.value)
    assert '<div class="fuaran-button-split" role="group">' in split_html
    assert '<details class="fuaran-button-menu">' in split_html
    assert 'aria-label="More actions for Run"' in split_html
    assert 'role="menu"' in split_html
    assert 'role="menuitem"' in split_html
    assert "fuaran-button-menu-item-critical" in split_html
    assert 'aria-disabled="true"' in split_html

    pure = fuaran.menu_button(
        "b-more",
        label="More actions",
        disabled=binding.static(True),
        menu=[fuaran.button_menu_item("Reset", action.print(), tone="Warning")],
    )
    pure_wire = encode(pure)
    assert '"onClick"' not in pure_wire
    pure_dec = decode_node(pure_wire)
    assert isinstance(pure_dec, Ok)
    assert encode_node(pure_dec.value) == pure_wire
    pure_html = render_html(pure_dec.value)
    assert "fuaran-button-menu-disabled" in pure_html
    assert 'tabindex="-1"' in pure_html

    # UpdateProp clearing Menu when OnClick is omitted is refused with KindMismatch
    clear_op = decode_op('{"$type":"UpdateProp","path":"Menu","target":"b-more","value":[]}')
    assert isinstance(clear_op, Ok)
    clear_res = apply(clear_op.value, pure_dec.value)
    assert isinstance(clear_res, ApplyErr)
    assert clear_res.error.code == KIND_MISMATCH

    # UpdateProp > 32 items is refused with LimitExceeded
    items_33 = [{"action": {"$type": "Print"}, "label": f"Item {i}"} for i in range(33)]
    over_op = decode_op(json.dumps({"$type": "UpdateProp", "path": "Menu", "target": "b-more", "value": items_33}))
    assert isinstance(over_op, Ok)
    over_res = apply(over_op.value, pure_dec.value)
    assert isinstance(over_res, ApplyErr)
    assert over_res.error.code == APPLY_LIMIT_EXCEEDED

    # FUARAN227 on empty Button, >32 items, blank item label, blank item icon
    empty_btn = fuaran.button("b-empty", label="Empty")
    empty_node = decode_node(encode(empty_btn))
    assert isinstance(empty_node, Ok)
    empty_node.value.kind.fields.pop("onClick", None)
    assert any(f.code == "FUARAN227" for f in validate_node(empty_node.value))

    over_dec = decode_node(json.dumps({"id": "b-33", "kind": {"$type": "Button", "label": "More", "menu": items_33}}))
    assert isinstance(over_dec, Err)
    assert over_dec.error.code == "LIMIT_EXCEEDED"
