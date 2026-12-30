"""Phase 279 — the tree-op apply engine folds every op with F#/TS-parity semantics.

Base trees are authored with the typed surface (`fuaran_ui.ui`), the op is the
canonical corpus fixture (decoded through the real `decode_op`), and the result is
checked by re-encoding the new tree and comparing to a separately-authored expected
tree — so a pass proves the apply fold produces the same canonical tree the other
hosts produce. Error paths assert the typed `ApplyError` codes (parity with the
F#/TS engines); no apply path throws.
"""

from __future__ import annotations

import json

import pytest

from _corpus import CORPUS_ROOT, corpus_required
from fuaran_ui import decode_node, encode_node
from fuaran_ui.model import Arr, Node, Obj
from fuaran_ui.ops import apply, decode_op
from fuaran_ui.ops.apply import ApplyErr, Ok
from fuaran_ui.schema import types as t
from fuaran_ui.ui import binding, encode, fuaran, node


def _full_metric(node_id: str = "metric-1", *, label: str = "Revenue", source: t.Binding | None = None) -> t.UiNode:
    from fuaran_ui.ui import format

    return node.bare(
        node.with_tone(
            "Brand",
            fuaran.metric(
                node_id,
                label=label,
                value=source if source is not None else 1234.5,  # type: ignore[arg-type]
                format=format.currency("GBP"),
                icon="trending-up",
                subtext="vs last month",
                trend=0.07,
                trend_format=format.percent(1),
            ),
        )
    )


_MARKDOWN_1 = fuaran.markdown("markdown-1", "Updated hourly.")


def _op_text(name: str) -> str:
    return (CORPUS_ROOT / "ops" / f"{name}.json").read_text(encoding="utf-8")


def _decode_tree(tree: t.UiNode) -> Node:
    result = decode_node(encode(tree))
    assert result.ok, result
    return result.value


def _apply_fixture(name: str, base: t.UiNode) -> object:
    op = decode_op(_op_text(name))
    assert op.ok, op
    return apply(op.value, _decode_tree(base))


def _apply_op(op: Obj, base: t.UiNode) -> object:
    return apply(op, _decode_tree(base))


def _assert_tree(result: object, expected: t.UiNode) -> None:
    assert getattr(result, "ok", False), result
    assert encode_node(result.value) == encode(expected)  # type: ignore[attr-defined]


# ── Happy paths — one per op, driven by the corpus fixture ───────────────────


@corpus_required
def test_edit_node() -> None:
    base = node.bare(fuaran.dashboard("root", children=[_full_metric()]))
    expected = node.bare(
        fuaran.dashboard("root", children=[node.with_tone("Brand", fuaran.markdown("metric-1", "Edited"))])
    )
    _assert_tree(_apply_fixture("op-editnode", base), expected)


@corpus_required
def test_update_prop() -> None:
    base = node.bare(fuaran.dashboard("root", children=[_full_metric()]))
    expected = node.bare(fuaran.dashboard("root", children=[_full_metric(label="Updated revenue")]))
    _assert_tree(_apply_fixture("op-updateprop", base), expected)


@corpus_required
def test_replace_binding() -> None:
    # 0.2.0 rename law — the Metric slot is `Value` (the corpus
    # `op-replacebinding` fixture predates the rename and stays a codec-only
    # artefact; the apply surface mirrors the reference slot vocabulary).
    base = node.bare(fuaran.dashboard("root", children=[_full_metric()]))
    expected = node.bare(fuaran.dashboard("root", children=[_full_metric(source=t.Static(99.5))]))
    op = Obj(
        "ReplaceBinding",
        {"binding": Obj("Static", {"value": 99.5}), "slot": "Value", "target": "metric-1"},
    )
    _assert_tree(apply(op, _decode_tree(base)), expected)


@corpus_required
def test_update_style() -> None:
    base = node.bare(fuaran.dashboard("root", children=[_full_metric()]))
    styled = _full_metric().replace(style=t.SemanticStyle(emphasis="Loud", tone="Success", weight="Spacious"))
    expected = node.bare(fuaran.dashboard("root", children=[styled]))
    _assert_tree(_apply_fixture("op-updatestyle", base), expected)


# ── PatchStyle (Phase 2291) — the field-level style edit ────────────────────

_INFO_SPACIOUS = t.SemanticStyle(tone="Info", weight="Spacious")


def _styled_dashboard(style: t.SemanticStyle | None) -> t.UiNode:
    metric = _full_metric().replace(style=style)
    return node.bare(fuaran.dashboard("root", children=[metric]))


def _patch(target: str, **members: str) -> Obj:
    return Obj("PatchStyle", {"style": Obj(None, dict(members)), "target": target})


@corpus_required
def test_patch_style() -> None:
    # The fixture sets tone + voice; the node's weight is carried through unchanged.
    expected = _styled_dashboard(t.SemanticStyle(tone="Success", voice="Display", weight="Spacious"))
    _assert_tree(_apply_fixture("op-patchstyle", _styled_dashboard(_INFO_SPACIOUS)), expected)


@corpus_required
def test_patch_style_default_token_is_an_edit() -> None:
    # `tone: Default` resets the tone; it is not an omission that leaves `Info` in place.
    fixture = "op-patchstyle (phase 2291 tone=default is an edit, not an omission)"
    expected = _styled_dashboard(t.SemanticStyle(weight="Spacious"))
    _assert_tree(_apply_fixture(fixture, _styled_dashboard(_INFO_SPACIOUS)), expected)


def test_patch_style_sets_only_the_named_field() -> None:
    result = _apply_op(_patch("metric-1", tone="Brand"), _styled_dashboard(_INFO_SPACIOUS))
    _assert_tree(result, _styled_dashboard(t.SemanticStyle(tone="Brand", weight="Spacious")))


def test_patch_style_over_an_absent_style_patches_the_default_record() -> None:
    result = _apply_op(_patch("metric-1", weight="Compact"), _styled_dashboard(None))
    _assert_tree(result, _styled_dashboard(t.SemanticStyle(weight="Compact")))


def test_patch_style_to_the_default_record_stores_the_absent_slot() -> None:
    result = _apply_op(_patch("metric-1", tone="Default", weight="Standard"), _styled_dashboard(_INFO_SPACIOUS))
    _assert_tree(result, _styled_dashboard(None))
    assert isinstance(result, Ok)
    children = result.value.kind.fields["children"]
    assert isinstance(children, Arr)
    metric = children.items[0]
    assert isinstance(metric, Node)
    assert "style" not in metric.extras


def test_patch_styles_of_different_fields_commute() -> None:
    base = _decode_tree(_styled_dashboard(_INFO_SPACIOUS))
    tone, emphasis = _patch("metric-1", tone="Brand"), _patch("metric-1", emphasis="Loud")
    first = apply(tone, base)
    assert isinstance(first, Ok), first
    tone_then_emphasis = apply(emphasis, first.value)
    second = apply(emphasis, base)
    assert isinstance(second, Ok), second
    emphasis_then_tone = apply(tone, second.value)
    expected = _styled_dashboard(t.SemanticStyle(emphasis="Loud", tone="Brand", weight="Spacious"))
    _assert_tree(tone_then_emphasis, expected)
    _assert_tree(emphasis_then_tone, expected)


def test_patch_style_moves_no_undeclared_payload_member_onto_the_node() -> None:
    # Phase 2893 (WIRE_FORMAT 15.8, ruled 2026-11-29): an undeclared member of the payload
    # stays on the op; the node's own kept style member stays on the node.
    tree = '{"id":"a","kind":{"$type":"Heading","level":2,"text":"Hi"},"style":{"tone":"Critical","zzz":1}}'
    op = '{"$type":"PatchStyle","style":{"tone":"Success","yyy":2},"target":"a"}'
    decoded_tree, decoded_op = decode_node(tree), decode_op(op)
    assert isinstance(decoded_tree, Ok) and isinstance(decoded_op, Ok)
    result = apply(decoded_op.value, decoded_tree.value)
    assert isinstance(result, Ok), result
    assert encode_node(result.value) == (
        '{"id":"a","kind":{"$type":"Heading","level":2,"text":"Hi"},"style":{"tone":"Success","zzz":1}}'
    )


def test_patch_style_unknown_target_is_node_not_found() -> None:
    base = fuaran.markdown("a", "x")
    assert _err(_apply_op(_patch("ghost", tone="Brand"), base)) == "NodeNotFound"


@corpus_required
def test_update_state() -> None:
    base = node.bare(fuaran.dashboard("root", children=[_full_metric()]))
    with_state = _full_metric().replace(state=t.StateBehaviour(on_loading=fuaran.skeleton("skel-1", 3)))
    expected = node.bare(fuaran.dashboard("root", children=[with_state]))
    _assert_tree(_apply_fixture("op-updatestate", base), expected)


@corpus_required
def test_insert_child() -> None:
    base = node.bare(fuaran.dashboard("dash-empty"))
    expected = node.bare(fuaran.dashboard("dash-empty", children=[_full_metric()]))
    _assert_tree(_apply_fixture("op-insertchild", base), expected)


@corpus_required
def test_remove_node() -> None:
    base = fuaran.stack("stack-1", children=[_full_metric(), _MARKDOWN_1])
    expected = fuaran.stack("stack-1", children=[_MARKDOWN_1])
    _assert_tree(_apply_fixture("op-removenode", base), expected)


@corpus_required
def test_move_node() -> None:
    base = node.bare(
        fuaran.dashboard(
            "root",
            children=[
                fuaran.stack("stack-1", children=[_full_metric(), _MARKDOWN_1]),
                node.bare(fuaran.card("card-1")),
            ],
        )
    )
    expected = node.bare(
        fuaran.dashboard(
            "root",
            children=[
                fuaran.stack("stack-1", children=[_MARKDOWN_1]),
                node.bare(fuaran.card("card-1", children=[_full_metric()])),
            ],
        )
    )
    _assert_tree(_apply_fixture("op-movenode", base), expected)


@corpus_required
def test_reorder_children() -> None:
    base = fuaran.stack("stack-1", children=[_full_metric(), _MARKDOWN_1])
    expected = fuaran.stack("stack-1", children=[_MARKDOWN_1, _full_metric()])
    _assert_tree(_apply_fixture("op-reorderchildren", base), expected)


@corpus_required
def test_replace_root() -> None:
    base = fuaran.markdown("anything", "placeholder")
    result = _apply_fixture("op-replaceroot", base)
    assert getattr(result, "ok", False), result
    composite = (CORPUS_ROOT / "nodes" / "composite-root.json").read_text(encoding="utf-8")
    composite = composite[:-1] if composite.endswith("\n") else composite
    assert encode_node(result.value) == composite  # type: ignore[attr-defined]


@corpus_required
def test_batch() -> None:
    # Batch = UpdateStyle(metric-1) then RemoveNode(metric-1): the style change is
    # discarded with the node, markdown-1 is untouched.
    base = fuaran.stack("stack-1", children=[_full_metric(), _MARKDOWN_1])
    expected = fuaran.stack("stack-1", children=[_MARKDOWN_1])
    _assert_tree(_apply_fixture("op-batch", base), expected)


# ── Error paths — typed ApplyError codes (parity with F#/TS) ─────────────────


def _child_ids(tree: Node) -> list[str]:
    """The ordered child ids of a decoded Box — what the placement tests assert."""
    children = tree.kind.fields["children"]
    assert isinstance(children, Arr), children
    ids: list[str] = []
    for c in children.items:
        assert isinstance(c, Node), c
        ids.append(c.id)
    return ids


def _err(result: object) -> str:
    assert isinstance(result, ApplyErr), result
    return result.error.code


def test_node_not_found() -> None:
    base = fuaran.markdown("a", "x")
    assert _err(_apply_op(Obj("RemoveNode", {"target": "ghost"}), base)) == "NodeNotFound"


def test_remove_root_is_kind_mismatch() -> None:
    base = fuaran.markdown("root", "x")
    assert _err(_apply_op(Obj("RemoveNode", {"target": "root"}), base)) == "KindMismatch"


def test_insert_into_childless_kind() -> None:
    base = fuaran.markdown("md", "x")
    child = _decode_tree(fuaran.markdown("new", "y"))
    op = Obj("InsertChild", {"child": child, "parentId": "md"})
    assert _err(_apply_op(op, base)) == "ChildlessKind"


def test_insert_appends_and_the_apply_engine_has_no_ordinal() -> None:
    """0.4.0: InsertChild appends, so there is no out-of-range case to reject.

    fuaran#687 closed the migration window during which a legacy ``position`` was
    accepted and ignored, so the field cannot reach a decoded op at all — the
    decoder refuses it by name (``tests/test_retired_position.py``). This test
    builds ops DIRECTLY rather than through the codec, so the assertion left to
    make here is the apply engine's: it appends, and it holds no ordinal for a
    stray key to influence.
    """
    base = fuaran.stack("s", children=[fuaran.markdown("a", "x"), fuaran.markdown("b", "y")])
    child = _decode_tree(fuaran.markdown("new", "z"))
    result = _apply_op(Obj("InsertChild", {"child": child, "parentId": "s"}), base)
    assert isinstance(result, Ok), result
    assert _child_ids(result.value) == ["a", "b", "new"]


def test_batch_insert_then_reorder_places_precisely() -> None:
    """The pair that supersedes the ordinal: append, then state the order."""
    base = fuaran.stack("s", children=[fuaran.markdown("a", "x"), fuaran.markdown("b", "y")])
    child = _decode_tree(fuaran.markdown("new", "z"))
    batch = Obj(
        "Batch",
        {
            "ops": Arr(
                [
                    Obj("InsertChild", {"child": child, "parentId": "s"}),
                    Obj("ReorderChildren", {"newOrder": Arr(["new", "a", "b"]), "parentId": "s"}),
                ]
            )
        },
    )
    result = _apply_op(batch, base)
    assert isinstance(result, Ok), result
    assert _child_ids(result.value) == ["new", "a", "b"]


def test_reorder_that_is_not_an_exact_permutation() -> None:
    base = fuaran.stack("s", children=[fuaran.markdown("a", "x"), fuaran.markdown("b", "y")])
    op = Obj("ReorderChildren", {"newOrder": Arr(["a"]), "parentId": "s"})
    assert _err(_apply_op(op, base)) == "OrderingMismatch"


def test_insert_duplicate_id() -> None:
    base = fuaran.stack("s", children=[fuaran.markdown("dup", "x")])
    child = _decode_tree(fuaran.markdown("dup", "y"))
    op = Obj("InsertChild", {"child": child, "parentId": "s"})
    assert _err(_apply_op(op, base)) == "DuplicateNodeId"


def test_unknown_field() -> None:
    base = fuaran.markdown("md", "x")
    op = Obj("UpdateProp", {"path": "Nope", "target": "md", "value": "v"})
    assert _err(_apply_op(op, base)) == "FieldNotFound"


def test_nested_path_without_a_nested_surface_not_supported() -> None:
    base = fuaran.markdown("md", "x")
    op = Obj("UpdateProp", {"path": "Spec.Text", "target": "md", "value": "v"})
    assert _err(_apply_op(op, base)) == "PathNotSupportedYet"


def test_update_prop_type_mismatch() -> None:
    base = fuaran.heading("h", "Title")
    op = Obj("UpdateProp", {"path": "Level", "target": "h", "value": "not-an-int"})
    assert _err(_apply_op(op, base)) == "KindMismatch"


def test_slot_not_found() -> None:
    base = fuaran.markdown("md", "x")
    op = Obj("ReplaceBinding", {"binding": Obj("Static", {"value": 1}), "slot": "Source", "target": "md"})
    assert _err(_apply_op(op, base)) == "SlotNotFound"


# Phase 2955 (findings F1, F2): a ReplaceBinding's Static value is read by the slot's own
# decode rule and the typed value it reads is written, so re-encoding the applied tree
# gives the bytes a decode of the same tree with the value at the member gives.
_STEPS = [
    {"id": "a", "kind": {"$type": "Markdown", "text": "A"}},
    {"id": "b", "kind": {"$type": "Markdown", "text": "B"}},
]
_STATIC_READ_CASES = {
    "stepper-active-step-default": (
        {"$type": "Stepper", "activeStep": {"$type": "Static", "value": 1}, "children": _STEPS},
        "ActiveStep",
        "activeStep",
        0,
    ),
    "tabs-active-index-default": (
        {
            "$type": "Tabs",
            "activeIndex": {"$type": "Static", "value": 1},
            "children": _STEPS,
            "tabHeaders": [{"label": "A"}, {"label": "B"}],
        },
        "ActiveIndex",
        "activeIndex",
        0,
    ),
    "data-grid-nested-cell": (
        {
            "$type": "DataGrid",
            "columns": [{"field": "line", "kind": {"$type": "Text"}, "label": "Line"}],
            "rowKeyField": "line",
            "source": {"$type": "Query", "name": "lines"},
        },
        "Source",
        "source",
        [{"cell": {"deep": [1, 2]}, "line": "x"}],
    ),
    "select-bare-option": (
        {
            "$type": "Select",
            "label": "Region",
            "source": {"$type": "State", "key": "options"},
            "value": {"$type": "State", "key": "region"},
        },
        "Source",
        "source",
        ["a"],
    ),
}


def _replace_static(kind: dict, slot: str, value: object) -> object:
    base = decode_node(json.dumps({"id": "n", "kind": kind}))
    op = decode_op(
        json.dumps(
            {"$type": "ReplaceBinding", "binding": {"$type": "Static", "value": value}, "slot": slot, "target": "n"}
        )
    )
    assert isinstance(base, Ok) and isinstance(op, Ok)
    return apply(op.value, base.value)


@pytest.mark.parametrize("case", list(_STATIC_READ_CASES), ids=str)
def test_replace_binding_static_is_written_as_the_slot_decodes_it(case: str) -> None:
    kind, slot, member, value = _STATIC_READ_CASES[case]
    result = _replace_static(kind, slot, value)
    assert isinstance(result, Ok), f"refused: {result}"
    decoded = decode_node(json.dumps({"id": "n", "kind": {**kind, member: {"$type": "Static", "value": value}}}))
    assert isinstance(decoded, Ok)
    assert encode_node(result.value) == encode_node(decoded.value)


def test_replace_binding_static_default_omits_the_member() -> None:
    kind, slot, member, value = _STATIC_READ_CASES["stepper-active-step-default"]
    result = _replace_static(kind, slot, value)
    assert isinstance(result, Ok)
    assert f'"{member}"' not in encode_node(result.value)


def test_replace_binding_static_cells_and_options_are_normalised() -> None:
    grid_kind, grid_slot, _, grid_value = _STATIC_READ_CASES["data-grid-nested-cell"]
    select_kind, select_slot, _, select_value = _STATIC_READ_CASES["select-bare-option"]
    grid = _replace_static(grid_kind, grid_slot, grid_value)
    select = _replace_static(select_kind, select_slot, select_value)
    assert isinstance(grid, Ok) and isinstance(select, Ok)
    assert '"source":{"$type":"Static","value":[{"cell":"<opaque>","line":"x"}]}' in encode_node(grid.value)
    assert '"source":{"$type":"Static","value":[{"label":"a","value":"a"}]}' in encode_node(select.value)


def test_replace_binding_unreadable_static_is_kind_mismatch() -> None:
    kind, slot, _, _ = _STATIC_READ_CASES["tabs-active-index-default"]
    result = _replace_static(kind, slot, "first")
    assert _err(result) == "KindMismatch"


# fuaran#2956 finding F3: a ReplaceBinding at Switch.On whose State carries no default (null
# or absent) re-encodes in the compact `stateKey` spelling, as the node path does (3.4, 5);
# a State that carries a default is still written at `on`.
_SWITCH = {
    "$type": "Switch",
    "cases": [{"child": {"id": "a", "kind": {"$type": "Markdown", "text": "A"}}, "match": "x"}],
    "default": {"id": "d", "kind": {"$type": "Markdown", "text": "D"}},
    "stateKey": "old",
}


def _replace_switch_on(binding: dict) -> object:
    base = decode_node(json.dumps({"id": "w", "kind": _SWITCH}))
    op = decode_op(json.dumps({"$type": "ReplaceBinding", "binding": binding, "slot": "On", "target": "w"}))
    assert isinstance(base, Ok) and isinstance(op, Ok)
    return apply(op.value, base.value)


@pytest.mark.parametrize(
    "binding",
    [{"$type": "State", "key": "k"}, {"$type": "State", "defaultValue": None, "key": "k"}],
    ids=["absent-default", "null-default"],
)
def test_replace_binding_switch_on_default_free_state_writes_state_key(binding: dict) -> None:
    result = _replace_switch_on(binding)
    assert isinstance(result, Ok), f"refused: {result}"
    decoded = decode_node(json.dumps({"id": "w", "kind": {**_SWITCH, "stateKey": "k"}}))
    assert isinstance(decoded, Ok)
    assert encode_node(result.value) == encode_node(decoded.value)
    assert '"stateKey":"k"' in encode_node(result.value)


def test_replace_binding_switch_on_state_with_default_writes_on() -> None:
    result = _replace_switch_on({"$type": "State", "defaultValue": "a", "key": "k"})
    assert isinstance(result, Ok), f"refused: {result}"
    written = encode_node(result.value)
    assert '"on":{"$type":"State","defaultValue":"a","key":"k"}' in written
    assert '"stateKey"' not in written


def test_reorder_mismatch() -> None:
    base = fuaran.stack("s", children=[fuaran.markdown("a", "x"), fuaran.markdown("b", "y")])
    op = Obj("ReorderChildren", {"newOrder": Arr(["a", "z"]), "parentId": "s"})
    assert _err(_apply_op(op, base)) == "OrderingMismatch"


def test_move_into_own_descendant_is_cycle() -> None:
    base = fuaran.stack("outer", children=[fuaran.stack("inner", children=[fuaran.markdown("leaf", "x")])])
    op = Obj("MoveNode", {"newParentId": "inner", "target": "outer"})
    assert _err(_apply_op(op, base)) == "KindMismatch"


def test_batch_aborts_and_reverts() -> None:
    base = fuaran.stack("s", children=[fuaran.markdown("a", "x")])
    good = Obj("UpdateProp", {"path": "Text", "target": "a", "value": "changed"})
    bad = Obj("RemoveNode", {"target": "ghost"})
    result = _apply_op(Obj("Batch", {"ops": Arr([good, bad])}), base)
    assert isinstance(result, ApplyErr)
    assert result.error.code == "BatchAborted"
    assert result.error.batch_index == 1


@corpus_required
@pytest.mark.parametrize(
    "name",
    [
        "op-editnode",
        "op-updateprop",
        # op-replacebinding is omitted: its `slot":"Source"` predates the 0.2.0
        # rename law (Metric's binding slot is `Value` now) — the fixture stays
        # a codec round-trip artefact, not an appliable op.
        "op-updatestyle",
        "op-updatestate",
        "op-removenode",
        "op-reorderchildren",
        "op-batch",
    ],
)
def test_every_op_fixture_applies_against_a_stack(name: str) -> None:
    """Smoke: each metric-1/stack-1-targeting fixture applies cleanly to a base
    tree carrying the ids it references."""
    base = fuaran.stack("stack-1", children=[_full_metric(), _MARKDOWN_1])
    result = _apply_fixture(name, base)
    assert getattr(result, "ok", False), result


# ── Nested paths (WIRE_FORMAT.md §3.4 — Phase-364 parity) ────────────────────


# fuaran#665 — rows are a typed Static payload, so "a grid with no rows" is the
# empty feed, not the `"<opaque>"` sentinel (which these decode-and-re-encode
# round trips would normalise to `[]` anyway).
def _channel_grid(*, first_label: str = "Channel") -> t.UiNode:
    return node.bare(
        fuaran.grid(
            "grid-1",
            source=binding.static([]),
            columns=[t.Column(first_label), t.Column("Spend")],
        )
    )


def _mix_chart(*, y_fields: list[str]) -> t.UiNode:
    return node.bare(fuaran.chart("chart-1", source=binding.static([]), x_field="month", y_fields=y_fields))


def _signup_form(*, name_required: bool) -> t.UiNode:
    return node.bare(
        fuaran.form(
            "form-1",
            fields=[
                t.FormField("name", t.LiteralText("Name"), t.TextField(t.Static("")), name_required),
                t.FormField("age", t.LiteralText("Age"), t.NumberField(t.Static(0)), False),
            ],
        )
    )


@corpus_required
def test_nested_column_label_renames_a_grid_column() -> None:
    base = _channel_grid()
    expected = _channel_grid(first_label="Channel name")
    _assert_tree(_apply_fixture("op-updateprop-nested-column0-label", base), expected)


@corpus_required
def test_nested_yfield_rewrites_an_indexed_scalar_leaf() -> None:
    base = _mix_chart(y_fields=["revenue", "cost"])
    expected = _mix_chart(y_fields=["revenue", "profit"])
    _assert_tree(_apply_fixture("op-updateprop-nested-yfield1", base), expected)


@corpus_required
def test_nested_field_required_flips_a_form_field_flag() -> None:
    base = _signup_form(name_required=False)
    expected = _signup_form(name_required=True)
    _assert_tree(_apply_fixture("op-updateprop-nested-field0-required", base), expected)


@corpus_required
def test_nested_bad_index_is_position_out_of_range() -> None:
    op = decode_op(_op_text("op-updateprop-nested-badindex"))
    assert op.ok, op
    assert _err(apply(op.value, _decode_tree(_channel_grid()))) == "PositionOutOfRange"


@corpus_required
def test_nested_bad_field_is_field_not_found() -> None:
    op = decode_op(_op_text("op-updateprop-nested-badfield"))
    assert op.ok, op
    assert _err(apply(op.value, _decode_tree(_channel_grid()))) == "FieldNotFound"


@corpus_required
def test_nested_malformed_index_is_path_invalid() -> None:
    op = decode_op(_op_text("op-updateprop-nested-malformed"))
    assert op.ok, op
    assert _err(apply(op.value, _decode_tree(_channel_grid()))) == "PathInvalid"


def test_nested_tab_header_label_renames_the_second_header() -> None:
    def tabs_with(second_label: str) -> t.UiNode:
        return node.bare(
            fuaran.tabs(
                "analysis-tabs",
                children=[fuaran.markdown("tab-a", "A"), fuaran.markdown("tab-b", "B")],
                tab_headers=[
                    t.TabHeader(label=t.LiteralText("Overview")),
                    t.TabHeader(label=t.LiteralText(second_label)),
                ],
            )
        )

    op = Obj(
        "UpdateProp",
        {
            "path": "TabHeaders[1].Label",
            "target": "analysis-tabs",
            "value": Obj("Literal", {"text": "Breakdown"}),
        },
    )
    result = _apply_op(op, tabs_with("Detail"))
    _assert_tree(result, tabs_with("Breakdown"))


def test_nested_tab_headers_absent_is_position_out_of_range() -> None:
    base = fuaran.tabs("bare-tabs", children=[fuaran.markdown("only", "x")])
    op = Obj(
        "UpdateProp",
        {"path": "TabHeaders[0].Label", "target": "bare-tabs", "value": Obj("Literal", {"text": "X"})},
    )
    assert _err(_apply_op(op, node.bare(base))) == "PositionOutOfRange"


def test_nested_list_segment_without_index_is_path_invalid() -> None:
    op = Obj("UpdateProp", {"path": "Columns.Label", "target": "grid-1", "value": "X"})
    assert _err(_apply_op(op, _channel_grid())) == "PathInvalid"


def test_nested_closure_leaf_is_path_not_supported() -> None:
    op = Obj("UpdateProp", {"path": "Columns[0].Kind", "target": "grid-1", "value": "Text"})
    assert _err(_apply_op(op, _channel_grid())) == "PathNotSupportedYet"


# ── the trait ops (Phase 2527) ───────────────────────────────────────────────


@pytest.mark.parametrize(
    ("op", "before", "after"),
    [
        (
            '{"$type":"UpdateAccessibility","accessibility":{"describedBy":"h"},"target":"m"}',
            '{"id":"m","kind":{"$type":"Markdown","text":"x"}}',
            '{"accessibility":{"describedBy":"h"},"id":"m","kind":{"$type":"Markdown","text":"x"}}',
        ),
        (
            '{"$type":"UpdateAccessibility","accessibility":{"labelledBy":"l"},"target":"m"}',
            '{"accessibility":{"describedBy":"h"},"id":"m","kind":{"$type":"Markdown","text":"x"}}',
            '{"accessibility":{"labelledBy":"l"},"id":"m","kind":{"$type":"Markdown","text":"x"}}',
        ),
        (
            '{"$type":"UpdateAccessibility","accessibility":{},"target":"m"}',
            '{"accessibility":{"describedBy":"h"},"id":"m","kind":{"$type":"Markdown","text":"x"}}',
            '{"id":"m","kind":{"$type":"Markdown","text":"x"}}',
        ),
        (
            '{"$type":"UpdateTooltip","target":"m","tooltip":"t"}',
            '{"id":"m","kind":{"$type":"Markdown","text":"x"}}',
            '{"id":"m","kind":{"$type":"Markdown","text":"x"},"tooltip":"t"}',
        ),
        (
            '{"$type":"UpdateTooltip","target":"m"}',
            '{"id":"m","kind":{"$type":"Markdown","text":"x"},"tooltip":"t"}',
            '{"id":"m","kind":{"$type":"Markdown","text":"x"}}',
        ),
    ],
)
def test_a_trait_op_replaces_or_removes_its_slot(op: str, before: str, after: str) -> None:
    decoded_op = decode_op(op)
    decoded_tree = decode_node(before)
    assert isinstance(decoded_op, Ok) and isinstance(decoded_tree, Ok)
    result = apply(decoded_op.value, decoded_tree.value)
    assert isinstance(result, Ok)
    assert encode_node(result.value) == after


@pytest.mark.parametrize(
    ("op", "before", "after"),
    [
        (
            '{"$type":"AppendText","delta":" world","target":"t"}',
            '{"id":"t","kind":{"$type":"Text","text":"Hello"}}',
            '{"id":"t","kind":{"$type":"Text","text":"Hello world"}}',
        ),
        (
            '{"$type":"AppendText","delta":"","target":"t"}',
            '{"id":"t","kind":{"$type":"Text","text":"Hello"}}',
            '{"id":"t","kind":{"$type":"Text","text":"Hello"}}',
        ),
        (
            '{"$type":"AppendText","delta":" **bold**","target":"m"}',
            '{"id":"m","kind":{"$type":"Markdown","text":"Answer"}}',
            '{"id":"m","kind":{"$type":"Markdown","text":"Answer **bold**"}}',
        ),
    ],
)
def test_append_text_applies_to_literal_text_and_markdown(op: str, before: str, after: str) -> None:
    decoded_op = decode_op(op)
    decoded_tree = decode_node(before)
    assert isinstance(decoded_op, Ok) and isinstance(decoded_tree, Ok)
    result = apply(decoded_op.value, decoded_tree.value)
    assert isinstance(result, Ok)
    assert encode_node(result.value) == after


def test_append_text_refuses_non_text_non_literal_and_missing_target() -> None:
    decoded_op = decode_op('{"$type":"AppendText","delta":"x","target":"n"}')
    assert isinstance(decoded_op, Ok)
    for raw in (
        '{"id":"n","kind":{"$type":"Heading","level":2,"text":"Title"}}',
        '{"id":"n","kind":{"$type":"Text","text":{"$type":"I18n","args":{},"key":"k"}}}',
        '{"id":"n","kind":{"$type":"Markdown","text":{"$type":"Bound","binding":{"$type":"State","key":"s"}}}}',
    ):
        decoded_tree = decode_node(raw)
        assert isinstance(decoded_tree, Ok)
        result = apply(decoded_op.value, decoded_tree.value)
        assert isinstance(result, ApplyErr)
        assert result.error.code == "KindMismatch"
    missing = decode_node('{"id":"other","kind":{"$type":"Text","text":"Hi"}}')
    assert isinstance(missing, Ok)
    missing_res = apply(decoded_op.value, missing.value)
    assert isinstance(missing_res, ApplyErr)
    assert missing_res.error.code == "NodeNotFound"
