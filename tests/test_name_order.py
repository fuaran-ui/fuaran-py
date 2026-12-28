"""Phase 3288: the names of a ``params`` map, and the option values a ``Select`` refusal lists, stand in the order of
their UTF-16 units. A character above U+FFFF is two units, the first below U+E000, so it stands before U+E000 and
U+FF21."""

from __future__ import annotations

import json

import pytest

from fuaran_ui import decode_node
from fuaran_ui.result import Ok
from fuaran_ui.schema import encode_node

_ORDERS = [
    pytest.param(["a", "\U0001f600", "\ue000", "\uff21"], id="alone"),
    pytest.param(["col", "col\U0001f600", "col\ue000", "col\uff21"], id="after-a-shared-prefix"),
    pytest.param(["B", "a", "a!", "é", "\ue000", "\uff21"], id="inside-the-bmp"),
]
_STATE = {"$type": "State", "key": "k"}


def _metric(binding: dict[str, object]) -> str:
    return json.dumps({"id": "m", "kind": {"$type": "Metric", "label": "L", "value": binding}}, ensure_ascii=False)


def _transform(params: dict[str, object]) -> str:
    source = {"columns": {"x": [1]}}
    return _metric({"$type": "Transform", "params": params, "pipeline": [], "source": source})


def _expr(params: dict[str, object]) -> str:
    return _metric({"$type": "Expr", "params": params, "expr": {"$type": "lit", "cell": {"$type": "Int", "value": 1}}})


@pytest.mark.parametrize("document", [_transform, _expr])
@pytest.mark.parametrize("want", _ORDERS)
def test_a_params_map_is_read_in_unit_order(document, want: list[str]) -> None:
    result = decode_node(document({name: _STATE for name in reversed(want)}))
    assert isinstance(result, Ok), result
    params = json.loads(encode_node(result.value))["kind"]["value"]["params"]
    assert [p["name"] for p in params] == want


def test_the_first_refused_param_is_the_first_in_unit_order() -> None:
    result = decode_node(_transform({"\uff21": {"$type": "Nope"}, "\U0001f600": {"$type": "Nope"}}))
    assert not isinstance(result, Ok)
    assert "\U0001f600" in result.error.path


@pytest.mark.parametrize("want", [*_ORDERS, pytest.param([], id="no-option")])
def test_a_select_refusal_lists_its_options_in_unit_order(want: list[str]) -> None:
    options = [{"label": "l", "value": v} for v in [*reversed(want), *want[:1]]]  # one value is given twice
    kind = {
        "$type": "Select",
        "groups": [{"label": "g", "values": ["none"]}],
        "label": "c",
        "source": {"$type": "Static", "value": options},
        "value": {"$type": "Static", "value": "a"},
    }
    result = decode_node(json.dumps({"id": "s", "kind": kind}))
    assert not isinstance(result, Ok)
    listed = ", ".join(f"'{v}'" for v in want)
    assert result.error.expected_shape == f"the value of one of this Select's options: {listed}"
