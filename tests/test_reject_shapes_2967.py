"""Phase 2967 finding F1 — three object-typed members refuse a value of the wrong JSON shape.

``Custom.props`` (a map), ``Custom.contentHash`` (a record) and ``DataGrid.staticRows`` (a
record) were carried structurally without a shape check, so a string, number, boolean or array
there decoded where every other host refuses it. They are now ``WRONG_TYPE`` at the member's own
path, as the corpus's ``reject-2967-*`` vectors pin for the sibling members, and an ``UpdateProp``
carrying the same value is refused by the same field decoder.
"""

from __future__ import annotations

import json

import pytest

from fuaran_ui import decode_node
from fuaran_ui.ops import apply, decode_op
from fuaran_ui.ops.apply import ApplyErr, Ok

_CUSTOM = {"$type": "Custom", "moduleId": "m", "componentId": "c", "props": {}}
_GRID = {"$type": "DataGrid", "columns": [], "source": {"$type": "Static", "rows": []}}

#: (kind spec, wire member, UpdateProp path)
_MEMBERS = [
    (_CUSTOM, "props", "Props"),
    (_CUSTOM, "contentHash", "ContentHash"),
    (_GRID, "staticRows", "StaticRows"),
]
_WRONG_SHAPES = ["text", 7, True, [1], []]

_CASES = [
    pytest.param(spec, member, op_path, bad, id=f"{spec['$type']}.{member}={json.dumps(bad)}")
    for spec, member, op_path in _MEMBERS
    for bad in _WRONG_SHAPES
]


@pytest.mark.parametrize(("spec", "member", "op_path", "bad"), _CASES)
def test_decode_refuses_the_wrong_shape(spec: dict, member: str, op_path: str, bad: object) -> None:
    result = decode_node(json.dumps({"id": "n", "kind": {**spec, member: bad}}))
    assert not result.ok, f"{member}={bad!r} decoded"
    assert (result.error.code, result.error.path) == ("WRONG_TYPE", f"$.kind.{member}")


@pytest.mark.parametrize(("spec", "member", "op_path", "bad"), _CASES)
def test_update_prop_refuses_the_wrong_shape(spec: dict, member: str, op_path: str, bad: object) -> None:
    tree = decode_node(json.dumps({"id": "n", "kind": spec}))
    assert tree.ok, tree
    op = decode_op(json.dumps({"$type": "UpdateProp", "path": op_path, "target": "n", "value": bad}))
    assert op.ok, op
    result = apply(op.value, tree.value)
    assert isinstance(result, ApplyErr), f"UpdateProp {op_path}={bad!r} applied"


@pytest.mark.parametrize(
    ("spec", "member", "op_path", "good"),
    [
        (_CUSTOM, "props", "Props", {"a": 1}),
        (_CUSTOM, "contentHash", "ContentHash", {"algorithm": "sha256", "hash": "ab", "strictness": "Warn"}),
        (_GRID, "staticRows", "StaticRows", {"headers": ["h"], "rows": [["v"]]}),
    ],
)
def test_the_object_shape_still_decodes_and_applies(spec: dict, member: str, op_path: str, good: dict) -> None:
    assert decode_node(json.dumps({"id": "n", "kind": {**spec, member: good}})).ok
    tree = decode_node(json.dumps({"id": "n", "kind": spec}))
    op = decode_op(json.dumps({"$type": "UpdateProp", "path": op_path, "target": "n", "value": good}))
    assert op.ok, op
    assert isinstance(apply(op.value, tree.value), Ok)
