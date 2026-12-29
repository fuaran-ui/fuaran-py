"""Phase 3297 — a unit conversion and a transform over host state answer past the range of a float.

A conversion whose factor no float holds reads each side of it as an infinity, as the reference does.
A host state value no float holds is refused where evaluating it used to raise, and nowhere else: a
transform that never needs the number as a float, or as text, answers as it did."""

from __future__ import annotations

import json
import math
from typing import Any

import pytest

from fuaran_ui import decode_node
from fuaran_ui.compute import ComputeErr, ComputeOk, ComputeResult, evaluate_tree
from fuaran_ui.compute import evaluate as compute_evaluate
from fuaran_ui.dataframe import cell_float, decode_pipeline_json, decode_source_json, eval_pipeline
from fuaran_ui.model import Arr, Node, Obj
from fuaran_ui.renderer import render_html
from fuaran_ui.runtime import BrowserDeps, FuaranRuntime

PAST = (10**309, -(10**309), 2**1024, 10**5000)
RANGE = "a whole number past the range of a float"
COLUMN = {"$type": "col", "name": "x"}
PARAM = {"$type": "param", "name": "p"}


# ── the conversion ───────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("source", "target", "values", "expected"),
    [
        ("Ym13", "m13", [1.5, -2.0, 0.0], [math.inf, -math.inf, math.nan]),  # 10**312 over 1
        ("m13", "Ym13", [1.5, -2.0, 0.0], [0.0, -0.0, 0.0]),  # 1 over 10**312
        ("Ym13.[ft_i]", "m13.[mi_i]", [1.0], [math.inf]),  # 10**312 over 5280, in lowest terms
        ("[in_i]200", "m200", [1.5], [math.nan]),  # both sides past the range
        ("km", "m", [1.5], [1500.0]),
    ],
)
def test_a_conversion_past_the_range_of_a_float_answers(
    source: str, target: str, values: list[float], expected: list[float]
) -> None:
    table = decode_source_json(
        {
            "columns": {"x": {"values": values, "validity": [True] * len(values)}},
            "schema": [{"name": "x", "type": "float", "unit": source}],
        }
    )
    pipeline = decode_pipeline_json(
        [{"$type": "derive", "name": "y", "expr": {"$type": "convert", "expr": COLUMN, "unit": target}}]
    )
    assert table.ok, table
    assert pipeline.ok, pipeline
    result = eval_pipeline(pipeline.value, table.value.table)  # type: ignore[union-attr]
    assert result.ok, result
    cells = next(c.cells for c in result.value.columns if c.name == "y")
    assert [repr(c.value) for c in cells] == [repr(cell_float(v).value) for v in expected]


# ── a parameter ──────────────────────────────────────────────────────────────


def _tree(pipeline: list[Any], *, source: Any = None, field: str | None = None) -> Node:
    param: dict[str, Any] = {"name": "p", "from": {"$type": "State", "key": "k"}}
    if field is not None:
        param["field"] = field
    embedded = {
        "columns": {"x": {"values": [1.5], "validity": [True]}},
        "schema": [{"name": "x", "type": "float"}],
    }
    transform = {"$type": "Transform", "source": source or embedded, "pipeline": pipeline, "params": [param]}
    column = {"field": "x", "label": "X", "kind": {"$type": "Text"}}
    decoded = decode_node(
        json.dumps({"id": "n", "kind": {"$type": "DataGrid", "columns": [column], "source": transform}})
    )
    assert decoded.ok, decoded
    return decoded.value


def _filter(predicate: Any) -> list[Any]:
    return [{"$type": "filter", "pred": predicate}]


def _derive(expr: Any) -> dict[str, Any]:
    return {"$type": "derive", "name": "y", "expr": expr}


LESS = _filter({"$type": "lt", "left": COLUMN, "right": PARAM})
AMONG = _filter({"$type": "in", "expr": COLUMN, "param": "p"})
LIVE = {"$type": "State", "key": "k"}


def _evaluate(tree: Node, held: object) -> ComputeResult:
    return evaluate_tree(tree, {"k": held})["n"]


def _refused(result: ComputeResult, code: str, detail: str) -> None:
    assert isinstance(result, ComputeErr)
    assert (result.error.code, result.error.detail) == (code, detail)


@pytest.mark.parametrize("number", PAST, ids=["10^309", "-10^309", "2^1024", "10^5000"])
def test_a_parameter_no_float_holds_is_refused(number: int) -> None:
    words = f"Transform param 'p' holds {RANGE}"
    _refused(_evaluate(_tree(LESS), number), "TYPE_ERROR", words)
    _refused(_evaluate(_tree(AMONG), [2.5, number]), "TYPE_ERROR", words)
    field_words = f"Transform param 'p' field 'v' holds {RANGE}"
    _refused(_evaluate(_tree(LESS, field="v"), {"v": number}), "TYPE_ERROR", field_words)


@pytest.mark.parametrize(
    "pipeline",
    [[_derive({"$type": "cast", "type": "string", "expr": PARAM})], [_derive(PARAM), {"$type": "distinct"}]],
    ids=["cast to string", "distinct"],
)
def test_a_parameter_too_long_to_print_is_refused_where_it_is_printed(pipeline: list[Any]) -> None:
    _refused(_evaluate(_tree(pipeline), 10**5000), "TYPE_ERROR", f"Transform param 'p' holds {RANGE}")


@pytest.mark.parametrize("number", [10**309, 10**5000], ids=["10^309", "10^5000"])
def test_a_transform_that_never_needs_the_number_answers_as_it_did(number: int) -> None:
    present = _filter({"$type": "not", "expr": {"$type": "isNull", "expr": PARAM}})
    for pipeline in ([], present):
        result = _evaluate(_tree(pipeline), number)
        assert isinstance(result, ComputeOk)
        assert result.rows == [{"x": 1.5}]
    result = _evaluate(_tree([_derive(PARAM)]), number)
    assert isinstance(result, ComputeOk)
    assert result.rows[0]["y"] == number


def test_a_whole_number_a_float_holds_and_a_bool_answer_as_they_did() -> None:
    result = _evaluate(_tree(LESS), 10**308)
    assert isinstance(result, ComputeOk)
    assert result.rows == [{"x": 1.5}]
    _refused(_evaluate(_tree(LESS), True), "TYPE_ERROR", "comparison between incompatible types")


@pytest.mark.parametrize(
    ("fault", "pipeline", "held"),
    [
        (OverflowError, LESS, 1.5),  # no such number
        (OverflowError, [], 10**309),  # one the pipeline does not read
        (ValueError, LESS, 1.5),
        (ValueError, LESS, 10**309),  # one Python can print
    ],
)
def test_a_fault_no_such_number_explains_still_raises(
    monkeypatch: pytest.MonkeyPatch, fault: type[Exception], pipeline: list[Any], held: object
) -> None:
    def broken(*_: object) -> None:
        raise fault("unrelated")

    monkeypatch.setattr(compute_evaluate, "eval_pipeline", broken)
    with pytest.raises(fault, match="unrelated"):
        _evaluate(_tree(pipeline), held)


# ── the live table ───────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "held",
    [
        [{"x": 1.5}, {"x": 10**5000}],
        {"columns": {"x": {"values": [10**5000], "validity": [True]}}, "schema": [{"name": "x", "type": "float"}]},
        Arr([Obj(None, {"x": 10**309})]),
    ],
    ids=["rows", "columns", "structural rows"],
)
def test_a_live_table_no_writer_takes_is_refused(held: object) -> None:
    _refused(_evaluate(_tree([], source=LIVE), held), "NOT_JSON", f"the live source holds {RANGE}")


def test_a_live_table_that_is_not_json_for_another_reason_still_raises() -> None:
    circular: list[Any] = [1.5]
    circular.append(circular)
    with pytest.raises(ValueError, match="Circular"):
        _evaluate(_tree([], source=LIVE), circular)


# ── the callers ──────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("tree", "held"),
    [(_tree(LESS), 10**309), (_tree([], source=LIVE), [{"x": 10**5000}])],
    ids=["parameter", "live table"],
)
def test_the_renderer_and_the_runtime_show_the_refusal(tree: Node, held: object) -> None:
    # The placeholder a grid shows for any refused transform: here, a bool compared with a number.
    assert render_html(tree, {"k": held}) == render_html(_tree(LESS), {"k": True})
    deps = BrowserDeps(lambda _id: None, lambda _el, _html: None, lambda _el, _event, _handler: lambda: None)
    assert isinstance(FuaranRuntime(tree, deps=deps, compute_state={"k": held}).derived["n"], ComputeErr)
