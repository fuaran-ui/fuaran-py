"""Phase 3287 — a whole number past int32 is refused wherever a 32-bit integer is meant.

Every place is read at both bounds, which are kept, and past each, which is refused with the
error the place already gave for a value of the wrong kind."""

from __future__ import annotations

import json
import sys

import pytest

from fuaran_ui._core.dataframe.codec import decode_pipeline_json
from fuaran_ui._core.dataframe.grid_edit import decode_grid_edit, decode_grid_edit_json, decode_op_json, encode_op
from fuaran_ui.dataframe import Embedded, decode_pipeline, decode_source, eval_pipeline
from fuaran_ui.dataframe.codec import encode_pipeline
from fuaran_ui.elicitation import decode_elicitation, encode_elicitation
from fuaran_ui.result import Err, Ok
from fuaran_ui.schema import decode_node, encode_node
from fuaran_ui.ui import col, frame, lit

KEPT = ["-2147483648", "0", "2147483647"]
PAST = ["-2147483649", "2147483648", "4294967301", "-9007199254740992", "10000000000000000"]

INT = '{"$type":"lit","cell":{"$type":"Int","value":#}}'
DECIMAL = '{"$type":"lit","cell":{"$type":"Decimal","value":#}}'
STEPS = {
    "Int literal": (f'{{"$type":"derive","name":"y","expr":{INT}}}', "TYPE_MISMATCH"),
    "in-list item": (
        f'{{"$type":"filter","pred":{{"$type":"in","expr":{{"$type":"col","name":"x"}},"items":[{INT}]}}}}',
        "TYPE_MISMATCH",
    ),
    "Decimal literal": (f'{{"$type":"derive","name":"y","expr":{DECIMAL}}}', "TYPE_MISMATCH"),
    "limit n": ('{"$type":"limit","n":#}', "MALFORMED_SHAPE"),
    "limit count": ('{"$type":"limit","count":#}', "MALFORMED_SHAPE"),
    "limit offset": ('{"$type":"limit","n":1,"offset":#}', "MALFORMED_SHAPE"),
    "rounding scale": (
        '{"$type":"derive","name":"y","expr":{"$type":"rounded","expr":{"$type":"col","name":"x"},'
        '"rounding":{"mode":"half-even","scale":#}}}',
        "MALFORMED_SHAPE",
    ),
    "quotient scale": (
        '{"$type":"derive","name":"y","expr":{"$type":"quotient","dividend":{"$type":"col","name":"x"},'
        '"divisor":{"$type":"col","name":"x"},"rounding":{"mode":"half-even","scale":#}}}',
        "MALFORMED_SHAPE",
    ),
}


@pytest.mark.parametrize("place", STEPS)
def test_a_pipeline_keeps_the_bounds_and_refuses_past_them(place: str) -> None:
    step, code = STEPS[place]
    for n in KEPT:
        r = decode_pipeline(f"[{step.replace('#', n)}]")
        assert r.ok, (n, r)
        assert n in encode_pipeline(r.value)
    for n in PAST:
        r = decode_pipeline(f"[{step.replace('#', n)}]")
        assert not r.ok and r.error.code == code, (n, r)


def _metric(value: str) -> str:
    return f'{{"id":"m","kind":{{"$type":"Metric","label":"L","value":{value}}}}}'


def _transform(step: str) -> str:
    return _metric(f'{{"$type":"Transform","pipeline":[{step}],"source":{{"columns":{{"x":[1]}}}}}}')


@pytest.mark.parametrize("place", [*STEPS, "Expr literal"])
def test_a_wire_document_keeps_the_bounds_and_refuses_past_them(place: str) -> None:
    if place == "Expr literal":
        document, path = _metric(f'{{"$type":"Expr","expr":{INT}}}'), "$.kind.value.expr"
    else:
        document, path = _transform(STEPS[place][0]), "$.kind.value.pipeline"
    for n in KEPT:
        r = decode_node(document.replace("#", n))
        assert isinstance(r, Ok), (n, r)
        assert n in encode_node(r.value)
    for n in PAST:
        r = decode_node(document.replace("#", n))
        assert isinstance(r, Err) and (r.error.code, r.error.path) == ("WRONG_TYPE", path), (n, r)


@pytest.mark.parametrize(
    ("n", "kind"),
    [(n, "Int") for n in KEPT] + [(n, "Float") for n in PAST],
)
def test_a_flat_filter_value_past_int32_is_a_float_and_reads_back(n: str, kind: str) -> None:
    step = f'{{"$type":"filter","column":"x","op":"lt","value":{n}}}'
    literal = f'"cell":{{"$type":"{kind}","value":{n}}}'
    pipeline = decode_pipeline(f"[{step}]")
    assert pipeline.ok
    text = encode_pipeline(pipeline.value)
    assert literal in text
    again = decode_pipeline(text)
    assert again.ok and again.value == pipeline.value
    node = decode_node(_transform(step))
    assert isinstance(node, Ok)
    assert literal in encode_node(node.value)
    assert decode_node(encode_node(node.value)) == node


def test_a_flat_filter_value_past_int32_compares_as_it_did() -> None:
    source = decode_source('{"columns":{"x":[1,2147483647],"y":[1.5,4294967296.0]}}')
    assert source.ok and isinstance(source.value, Embedded)
    for column, op, kept in (("x", "lt", 2), ("x", "gt", 0), ("y", "lt", 1), ("y", "eq", 1)):
        step = f'[{{"$type":"filter","column":"{column}","op":"{op}","value":4294967296}}]'
        pipeline = decode_pipeline(step)
        assert pipeline.ok
        out = eval_pipeline(pipeline.value, source.value.table)
        assert out.ok
        assert {len(c.cells) for c in out.value.columns} == {kept}, (column, op)


COLUMN = '{"name":"y","type":"decimal","cells":[{"$type":"Decimal","v":"1"}]}'
OPS = {
    "Decimal cell": '{"$type":"setCell","col":"x","row":0,"value":{"$type":"Decimal","v":#}}',
    "Int cell": '{"$type":"setCell","col":"x","row":0,"value":{"$type":"Int","v":#}}',
    "setCell row": '{"$type":"setCell","col":"x","row":#,"value":{"$type":"Null"}}',
    "insertColumn index": f'{{"$type":"insertColumn","index":#,"column":{COLUMN}}}',
}
REFUSALS = {
    "Decimal cell": "cell: not decimal text",
    "Int cell": "cell: expected int",
    "setCell row": "setCell: expected {col, row, value}",
    "insertColumn index": "insertColumn: expected an int index",
}


@pytest.mark.parametrize("place", OPS)
def test_a_grid_edit_keeps_the_bounds_and_refuses_past_them(place: str) -> None:
    for n in KEPT:
        r = decode_op_json(json.loads(OPS[place].replace("#", n)))
        assert r.ok, (n, r)
        assert n in encode_op(r.value)
    for n in PAST:
        r = decode_op_json(json.loads(OPS[place].replace("#", n)))
        assert not r.ok and r.error == REFUSALS[place], (n, r)


def _elicitation(space: str, timeout: str = "1") -> str:
    return (
        '{"$elicitation":"1","contract":{"fields":[{"name":"a","nodeId":"m","required":false,"space":'
        + space
        + ',"stateKey":"a"}]},"id":"e","timeoutMs":'
        + timeout
        + ',"tree":'
        + _metric('{"$type":"Static","value":1}')
        + "}"
    )


def _range(kind: str, lo: str, hi: str) -> str:
    return f'{{"$type":"{kind}","max":{hi},"min":{lo}}}'


@pytest.mark.parametrize(
    "text",
    [
        _elicitation(_range("intRange", "-2147483648", "2147483647"), "2147483647"),
        _elicitation(_range("stringLen", "-2147483648", "2147483647")),
        _elicitation(_range("floatRange", "-2147483649", "2147483648")),
    ],
)
def test_an_elicitation_keeps_the_bounds(text: str) -> None:
    r = decode_elicitation(text)
    assert isinstance(r, Ok), r
    assert encode_elicitation(r.value) == text


SPACE = "$.contract.fields[0].space"


@pytest.mark.parametrize(
    ("text", "path"),
    [
        (_elicitation(_range("intRange", "0", "2147483648")), f"{SPACE}.max"),
        (_elicitation(_range("intRange", "-2147483649", "0")), f"{SPACE}.min"),
        (_elicitation(_range("stringLen", "0", "2147483648")), f"{SPACE}.max"),
        (_elicitation(_range("stringLen", "-2147483649", "0")), f"{SPACE}.min"),
        (_elicitation(_range("intRange", "0", "1"), "2147483648"), "$.timeoutMs"),
    ],
)
def test_an_elicitation_refuses_past_the_bounds(text: str, path: str) -> None:
    r = decode_elicitation(text)
    assert isinstance(r, Err) and (r.error.code, r.error.path) == ("WRONG_TYPE", path), r


SLOTS = {
    "a format's decimals": (
        '{"id":"m","kind":{"$type":"Metric","format":{"$type":"Percent","decimals":#},"label":"L",'
        '"value":{"$type":"Static","value":1}}}',
        "$.kind.format.decimals",
    ),
    "a format's significant digits": (
        '{"id":"m","kind":{"$type":"Metric","format":{"$type":"SignificantDigits","digits":#},"label":"L",'
        '"value":{"$type":"Static","value":1}}}',
        "$.kind.format.digits",
    ),
    "a chart value format's decimals": (
        '{"id":"c","kind":{"$type":"Chart","kind":"Bar","source":{"$type":"Static","value":[]},'
        '"valueFormat":{"$type":"Number","decimals":#},"xField":"x","yFields":["y"]}}',
        "$.kind.valueFormat.decimals",
    ),
    "a column's width": (
        '{"id":"g","kind":{"$type":"DataGrid","columns":[{"field":"x","kind":{"$type":"Text"},"label":"x",'
        '"width":{"$type":"Fixed","pixels":#}}],"rowKeyField":"x","source":{"$type":"Static","value":[]}}}',
        "$.kind.columns[0].width.pixels",
    ),
    "a debounce": (
        '{"id":"f","kind":{"$type":"Form","fields":[{"id":"e","kind":{"$type":"Text","value":{"$type":"Local",'
        '"flushOn":{"$type":"OnDebounce","milliseconds":#},"format":"<closure>",'
        '"initialFrom":{"$type":"Static","value":""},"onCommit":"<closure>","parse":"<closure>"}},"label":"E"}],'
        '"onSubmit":{"$type":"Chain","ops":[]},"submitLabel":"S"}}',
        "$.kind.fields[0].kind.value.flushOn.milliseconds",
    ),
    "the end of a hole's int range": (
        '{"id":"d","kind":{"$type":"FragmentDecl","body":{"id":"b","kind":{"$type":"Markdown","text":"t"}},'
        '"holes":[{"$type":"Value","name":"h","space":{"$type":"IntRange","max":#,"min":-2147483648}}],"name":"n"}}',
        "$.kind.holes[0].space.max",
    ),
    "the end of a hole's string length": (
        '{"id":"d","kind":{"$type":"FragmentDecl","body":{"id":"b","kind":{"$type":"Markdown","text":"t"}},'
        '"holes":[{"$type":"Value","name":"h","space":{"$type":"StringLen","maxLen":9,"minLen":#}}],"name":"n"}}',
        "$.kind.holes[0].space.minLen",
    ),
    "a hole's default": (
        '{"id":"d","kind":{"$type":"FragmentDecl","body":{"id":"b","kind":{"$type":"Markdown","text":"t"}},'
        '"holes":[{"$type":"Value","default":{"$type":"Int","value":#},"name":"h",'
        '"space":{"$type":"IntRange","max":9,"min":0}}],"name":"n"}}',
        "$.kind.holes[0].default.value",
    ),
    "a fragment's argument": (
        '{"id":"r","kind":{"$type":"FragmentRef","args":{"rows":{"$type":"Int","value":#}},"name":"n"}}',
        "$.kind.args.rows.value",
    ),
}


@pytest.mark.parametrize("place", SLOTS)
def test_an_integer_slot_carried_structurally_keeps_the_bounds_and_refuses_past_them(place: str) -> None:
    document, path = SLOTS[place]
    for n in KEPT:
        r = decode_node(document.replace("#", n))
        assert isinstance(r, Ok), (n, r)
        assert n in encode_node(r.value)
    for n in PAST:
        r = decode_node(document.replace("#", n))
        assert isinstance(r, Err) and (r.error.code, r.error.path) == ("WRONG_TYPE", path), (n, r)


def test_a_rating_scale_past_int32_is_refused() -> None:
    document = (
        '{"id":"f","kind":{"$type":"Form","fields":[{"id":"s","kind":{"$type":"Rating","max":#,'
        '"value":{"$type":"Static","value":4}},"label":"H"}],"onSubmit":{"$type":"Chain","ops":[]},"submitLabel":"S"}}'
    )
    assert isinstance(decode_node(document.replace("#", "2147483647")), Ok)
    for n in ("2147483648", "4294967301", "10000000000000000"):
        r = decode_node(document.replace("#", n))
        assert isinstance(r, Err) and (r.error.code, r.error.path) == ("WRONG_TYPE", "$.kind.fields[0].kind.max"), n


def test_authoring_lifts_a_whole_number_past_int32_to_a_float() -> None:
    for value, kind in ((2**31 - 1, "Int"), (-(2**31), "Int"), (2**31, "Float"), (-(2**31) - 1, "Float")):
        literal = f'"cell":{{"$type":"{kind}","value":{value}}}'
        for predicate in (col("x") > value, col("x").is_in([value]), col("x").eq(lit(value))):
            text = frame({"x": [1]}).filter(predicate).to_pipeline_json()
            assert literal in text
            assert decode_pipeline(text).ok


FLOAT_MAX = int(sys.float_info.max)
PAST_FLOAT = (10**400, -(10**400), 2**1024)


def test_a_flat_filter_value_past_the_range_of_a_float_is_refused_and_never_raises() -> None:
    def step(value: int) -> list[object]:
        return [{"$type": "filter", "column": "x", "op": "gt", "value": value}]

    def edit(value: int) -> dict[str, object]:
        op = {"$type": "applyTransform", "pipeline": step(value)}
        return {"$type": "GridEdit", "key": "k", "op": op}

    for n in (FLOAT_MAX, -FLOAT_MAX):
        assert decode_pipeline_json(step(n)).ok
        assert decode_grid_edit_json(edit(n)).ok
    for n in PAST_FLOAT:
        r = decode_pipeline_json(step(n))
        assert not r.ok and r.error.code == "MALFORMED_SHAPE"
        refused = decode_grid_edit_json(edit(n))
        assert refused.error == 'GridEdit: op: flat filter step: "value" is past the range of a float'
    # As text, a whole number past 2^53 is no number the wire carries (Phase 3291).
    for n in (FLOAT_MAX, -FLOAT_MAX, *PAST_FLOAT):
        assert decode_grid_edit(json.dumps(edit(n))).error.startswith("GridEdit: not json: ")


def test_a_grid_edit_float_cell_past_the_range_of_a_float_is_refused_and_never_raises() -> None:
    def edit(value: int) -> dict[str, object]:
        op = {"$type": "setCell", "col": "x", "row": 0, "value": {"$type": "Float", "v": value}}
        return {"$type": "GridEdit", "key": "k", "op": op}

    for n in (FLOAT_MAX, -FLOAT_MAX):
        assert decode_grid_edit_json(edit(n)).ok
    for n in PAST_FLOAT:
        assert decode_grid_edit_json(edit(n)).error == "GridEdit: op: cell: expected float"
    for n in (FLOAT_MAX, -FLOAT_MAX, *PAST_FLOAT):
        assert decode_grid_edit(json.dumps(edit(n))).error.startswith("GridEdit: not json: ")
