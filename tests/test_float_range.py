"""Phase 3291 — a whole number past the range of a float is refused wherever a float is meant.

Text and parsed values are read apart: the text readers refuse such a number while parsing, and a
value that is already a Python ``int`` meets the refusal of the place that wanted a float. The last
tests pin what stands beside each refusal and did not move."""

from __future__ import annotations

import json
from collections.abc import Callable

import pytest

from fuaran_ui import ui
from fuaran_ui.dataframe import Embedded, Err, Ok, cell_float
from fuaran_ui.dataframe.codec import (
    decode_expr,
    decode_pipeline_json,
    decode_source,
    decode_source_json,
    decode_transform,
)
from fuaran_ui.dataframe.grid_edit import decode_grid_edit, decode_grid_edit_json, encode_grid_edit
from fuaran_ui.limits import MAX_ARRAY_LENGTH, MAX_DOCUMENT_BYTES, MAX_JSON_DEPTH, MAX_STRING_LENGTH

PAST = (10**309, -(10**309), 2**1024, 10**5000)
RANGE = "past the range of a float"


def _edit(op: str) -> str:
    return f'{{"$type":"GridEdit","key":"k","op":{op}}}'


def _set_cell(cell: str) -> str:
    return _edit(f'{{"$type":"setCell","col":"x","row":0,"value":{cell}}}')


def _float_cell(token: str) -> str:
    return _set_cell(f'{{"$type":"Float","v":{token}}}')


def _filter(literal: str) -> str:
    return (
        '{"$type":"filter","predicate":{"$type":"binary","op":"gt","left":{"$type":"col","name":"x"},'
        f'"right":{{"$type":"lit","cell":{{"$type":"Float","value":{literal}}}}}}}}}'
    )


def _float_literal(token: str) -> str:
    return _edit(f'{{"$type":"applyTransform","pipeline":[{_filter(token)}]}}')


def _nested(levels: int) -> str:
    """An edit whose text nests exactly ``levels`` deep."""
    # The edit, its op, the pipeline, the step, and the isNull with the column inside it are six.
    nots = levels - 6
    inner = '{"$type":"isNull","expr":{"$type":"col","name":"x"}}'
    predicate = '{"$type":"not","expr":' * nots + inner + "}" * nots
    return _edit(f'{{"$type":"applyTransform","pipeline":[{{"$type":"filter","predicate":{predicate}}}]}}')


# ── a grid edit's text ───────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "token", ["1" + "0" * 309, "-1" + "0" * 400, "1" + "0" * 5000], ids=["309 zeros", "-400 zeros", "5000 zeros"]
)
def test_a_grid_edit_refuses_a_float_literal_no_float_holds(token: str) -> None:
    r = decode_grid_edit(_float_literal(token))
    assert isinstance(r, Err) and r.error.startswith("GridEdit: not json: integer literal"), r


@pytest.mark.parametrize(
    "token",
    ["9007199254740993", "-9007199254740993", "1" + "0" * 17, "1" + "0" * 308],
    ids=["2^53+1", "-2^53-1", "17 zeros", "308 zeros"],
)
@pytest.mark.parametrize("place", [_float_cell, _float_literal])
def test_a_grid_edit_refuses_a_whole_number_past_2_to_the_53(place: Callable[[str], str], token: str) -> None:
    r = decode_grid_edit(place(token))
    assert isinstance(r, Err) and r.error.startswith("GridEdit: not json: integer literal"), r


@pytest.mark.parametrize(
    "text",
    [
        _float_cell("1e400"),
        _float_cell("NaN"),
        _float_cell("Infinity"),
        _float_cell("-Infinity"),
        _set_cell('{"$type":"Str","v":"\\ud800"}'),
        '{"$type":"GridEdit","key":"k","key":"j","op":{"$type":"removeColumn","name":"x"}}',
        _edit('{"$type":"removeColumn","name":"x","name":"y"}'),
    ],
    ids=["1e400", "NaN", "Infinity", "-Infinity", "half a surrogate pair", "key twice", "name twice"],
)
def test_a_grid_edit_refuses_text_every_other_reader_refuses(text: str) -> None:
    r = decode_grid_edit(text)
    assert isinstance(r, Err) and r.error.startswith("GridEdit: not json: "), r


def _string_edit(length: int) -> str:
    return _set_cell(f'{{"$type":"Str","v":"{"s" * length}"}}')


def _wide_edit(cells: int) -> str:
    column = f'{{"name":"y","type":"int","cells":[{",".join(["""{"$type":"Null"}"""] * cells)}]}}'
    return _edit(f'{{"$type":"setColumn","column":{column}}}')


def _heavy_edit(size: int) -> str:
    """An edit of exactly ``size`` UTF-8 bytes, no string of it past its own limit."""
    head, tail = '{"$type":"GridEdit","key":"k","op":{"$type":"appendRows","rows":[', "]}}"
    row = '[{"col":"x","value":{"$type":"Str","v":"%s"}}]'
    full = row % ("\U0001f600" * MAX_STRING_LENGTH)
    left = size - len(head) - len(tail) - 7 * (len(full.encode()) + 1) - len(row % "")
    text = head + (full + ",") * 7 + row % ("\U0001f600" * (left // 4) + "s" * (left % 4)) + tail
    assert len(text.encode()) == size
    return text


@pytest.mark.parametrize(
    ("make", "limit", "name"),
    [
        (_nested, MAX_JSON_DEPTH, "MAX_JSON_DEPTH"),
        (_string_edit, MAX_STRING_LENGTH, "MAX_STRING_LENGTH"),
        (_wide_edit, MAX_ARRAY_LENGTH, "MAX_ARRAY_LENGTH"),
        (_heavy_edit, MAX_DOCUMENT_BYTES, "MAX_DOCUMENT_BYTES"),
    ],
    ids=["depth", "string", "array", "document"],
)
def test_a_grid_edit_is_read_at_each_wire_limit_and_refused_past_it(
    make: Callable[[int], str], limit: int, name: str
) -> None:
    assert isinstance(decode_grid_edit(make(limit)), Ok)
    r = decode_grid_edit(make(limit + 1))
    # A breach is not a syntax error (WIRE_FORMAT §21.2 rule 2), so it is not told as one.
    assert isinstance(r, Err) and r.error.startswith("GridEdit: not json within the wire limits (LIMIT_EXCEEDED): "), r
    assert name in r.error


def test_a_grid_edit_nested_thousands_deep_is_refused_and_never_raises() -> None:
    r = decode_grid_edit(_nested(2000))
    assert isinstance(r, Err) and "LIMIT_EXCEEDED" in r.error


# ── values that are parsed already ───────────────────────────────────────────


def _literal(value: int) -> dict[str, object]:
    return {"$type": "lit", "cell": {"$type": "Float", "value": value}}


def _step(value: int) -> dict[str, object]:
    predicate = {"$type": "binary", "op": "gt", "left": {"$type": "col", "name": "x"}, "right": _literal(value)}
    return {"$type": "filter", "pred": predicate}


def _source(*values: float, ty: str) -> dict[str, object]:
    columns = {"x": {"validity": [True] * len(values), "values": list(values)}}
    return {"columns": columns, "schema": [{"name": "x", "type": ty}]}


LITERALS: dict[str, Callable[[int], object]] = {
    "decode_expr": lambda n: decode_expr(_literal(n)),
    "decode_expr, an item of in": lambda n: decode_expr(
        {"$type": "in", "expr": {"$type": "col", "name": "x"}, "items": [_literal(n)]}
    ),
    "decode_transform": lambda n: decode_transform(_step(n)),
    "decode_pipeline_json": lambda n: decode_pipeline_json([_step(n)]),
}
COLUMNS: dict[str, Callable[[int], object]] = {
    "a float column": lambda n: decode_source_json(_source(n, ty="float")),
    "an inferred column": lambda n: decode_source_json({"columns": {"x": [n]}}),
    "an inferred column after 0.5": lambda n: decode_source_json({"columns": {"x": [0.5, n]}}),
    "the source of a union": lambda n: decode_pipeline_json([{"$type": "union", "source": _source(n, ty="float")}]),
}


@pytest.mark.parametrize("place", [*LITERALS, *COLUMNS])
def test_a_parsed_whole_number_no_float_holds_is_a_type_mismatch(place: str) -> None:
    read = {**LITERALS, **COLUMNS}[place]
    said = "lit: bad value for Float" if place in LITERALS else "column 'x': "
    assert isinstance(read(10**308), Ok)
    for n in PAST:
        r = read(n)
        assert isinstance(r, Err) and r.error.code == "TYPE_MISMATCH"
        assert r.error.detail.startswith(said) and RANGE in r.error.detail and len(r.error.detail) < 100


def test_a_parsed_grid_edit_refuses_a_float_literal_no_float_holds() -> None:
    def edit(value: int) -> dict[str, object]:
        return {"$type": "GridEdit", "key": "k", "op": {"$type": "applyTransform", "pipeline": [_step(value)]}}

    assert isinstance(decode_grid_edit_json(edit(10**308)), Ok)
    for n in PAST:
        r = decode_grid_edit_json(edit(n))
        assert isinstance(r, Err) and r.error.startswith("GridEdit: op: lit: bad value for Float") and RANGE in r.error


def test_an_int_column_refuses_a_number_too_long_to_print() -> None:
    r = decode_source_json(_source(10**5000, ty="int"))
    assert isinstance(r, Err) and r.error.code == "TYPE_MISMATCH"
    assert "an int column holds signed 32-bit integers" in r.error.detail and len(r.error.detail) < 150


# ── authoring ────────────────────────────────────────────────────────────────

AUTHORED: dict[str, Callable[[int], object]] = {
    "lit": ui.lit,
    "a comparison": lambda n: ui.col("x") > n,
    "is_in": lambda n: ui.col("x").is_in([n]),
    "frame, inferred": lambda n: ui.frame({"x": [n]}),
    "frame, inferred after 0.5": lambda n: ui.frame({"x": [0.5, n]}),
    "frame, a float column": lambda n: ui.frame({"x": [n]}, {"x": "float"}),
}


@pytest.mark.parametrize("place", AUTHORED)
def test_authoring_refuses_a_whole_number_no_float_holds(place: str) -> None:
    AUTHORED[place](10**308)
    for n in PAST:
        with pytest.raises(ValueError, match=RANGE):
            AUTHORED[place](n)


def test_authoring_an_int_column_names_the_reason_for_a_number_too_long_to_print() -> None:
    with pytest.raises(ValueError, match="an int column holds signed 32-bit integers"):
        ui.frame({"x": [10**5000]}, {"x": "int"})


def test_authoring_still_takes_a_float_that_is_not_finite() -> None:
    text = ui.frame({"x": [1]}).filter(ui.col("x") < float("inf")).to_pipeline_json()
    assert '"cell":{"$type":"Float","value":"Infinity"}' in text
    text = ui.frame({"x": [1]}).filter(ui.col("x").eq(ui.lit(float("nan")))).to_pipeline_json()
    assert '"cell":{"$type":"Float","value":"NaN"}' in text


# ── what did not move ────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("token", "written"),
    [
        ("9007199254740992", "9007199254740992"),
        ("9007199254740994", "9007199254740994"),
        ("1.0", "1"),
        ("-0", "0"),
        ("1e308", None),
    ],
)
def test_a_float_in_a_grid_edit_reads_as_it_did(token: str, written: str | None) -> None:
    for place in (_float_cell, _float_literal):
        r = decode_grid_edit(place(token))
        assert isinstance(r, Ok), r
        text = encode_grid_edit(r.value)
        assert decode_grid_edit(text) == r
        if written is not None:
            assert f":{written}}}" in text


def test_a_float_column_reads_as_it_did() -> None:
    tokens = ["9007199254740992", "9007199254740994", "1.0", "-0", "1e308"]
    text = json.dumps(_source(*[0.5] * len(tokens), ty="float")).replace(
        ", ".join(["0.5"] * len(tokens)), ", ".join(tokens)
    )
    r = decode_source(text)
    assert isinstance(r, Ok) and isinstance(r.value, Embedded)
    assert r.value.table.columns[0].cells == [cell_float(float(t)) for t in tokens]
