"""Integer arithmetic stays inside the int32 band (Phase 2444).

A result outside it is an ``OVERFLOW_ERROR`` naming the operation and the exact result; its in-band
neighbours answer as ints, and a null operand and a float beside an int are as they were.
"""

from __future__ import annotations

import pytest

from fuaran_ui.dataframe import (
    NULL,
    ApplyFn,
    Binary,
    Cell,
    Col,
    ColExpr,
    Column,
    Derive,
    EvalError,
    Filter,
    Lit,
    Result,
    Table,
    Transform,
    cell_float,
    cell_int,
    eval_pipeline,
)
from fuaran_ui.dataframe.model import OVERFLOW_ERROR


def _expr(op: str, left: ColExpr, right: ColExpr) -> ColExpr:
    if op == "abs":
        return ApplyFn(op, [left])
    return ApplyFn(op, [left, right]) if op == "pow" else Binary(op, left, right)


def _over_a(a: Cell, step: Transform) -> Result[Table, EvalError]:
    """``step`` over one column ``a``: the value, then a null."""
    return eval_pipeline([step], Table([("a", a.kind)], [Column("a", a.kind, [a, NULL])]))


@pytest.mark.parametrize(
    ("op", "a", "b", "exact"),
    [
        ("add", 2147483647, 1, 2147483648),
        ("add", -2147483648, -1, -2147483649),
        ("sub", 2147483647, -1, 2147483648),
        ("sub", -2147483648, 1, -2147483649),
        ("mul", -2147483648, -1, 2147483648),
        ("mul", -65536, 32769, -2147549184),
        ("mul", 2147483647, 2147483647, 4611686014132420609),
        ("mul", 2**32, 2**32, 2**64),
        ("pow", 2, 31, 2147483648),
        ("pow", -1291, 3, -2151685171),
        ("pow", 94906267, 2, 9007199515875289),
        ("abs", -2147483648, 0, 2147483648),
    ],
)
def test_a_result_outside_int32_is_refused(op: str, a: int, b: int, exact: int) -> None:
    want = EvalError(OVERFLOW_ERROR, f"{op} overflowed int32: {exact}")
    expr = _expr(op, Col("a"), Lit(cell_int(b)))
    for step in (Derive("o", expr), Filter(Binary("gt", expr, Lit(cell_int(0))))):
        result = _over_a(cell_int(a), step)
        assert not result.ok, result
        assert result.error == want


@pytest.mark.parametrize(
    ("op", "a", "b", "want"),
    [
        ("add", cell_int(2147483646), cell_int(1), cell_int(2147483647)),
        ("add", cell_int(-2147483647), cell_int(-1), cell_int(-2147483648)),
        ("sub", cell_int(2147483646), cell_int(-1), cell_int(2147483647)),
        ("sub", cell_int(-2147483647), cell_int(1), cell_int(-2147483648)),
        ("mul", cell_int(65536), cell_int(32767), cell_int(2147418112)),
        ("mul", cell_int(65536), cell_int(-32768), cell_int(-2147483648)),
        ("mul", cell_int(2147483647), cell_int(-1), cell_int(-2147483647)),
        ("pow", cell_int(-2), cell_int(31), cell_int(-2147483648)),
        ("pow", cell_int(1290), cell_int(3), cell_int(2146689000)),
        ("pow", cell_int(-1290), cell_int(3), cell_int(-2146689000)),
        ("abs", cell_int(-2147483647), NULL, cell_int(2147483647)),
        ("add", cell_int(2147483647), cell_float(1.0), cell_float(2147483648.0)),
        ("sub", cell_int(-2147483648), cell_float(1.0), cell_float(-2147483649.0)),
        ("mul", cell_float(65536.0), cell_int(65536), cell_float(4294967296.0)),
    ],
)
def test_a_result_inside_int32_a_null_and_a_float_answer(op: str, a: Cell, b: Cell, want: Cell) -> None:
    result = _over_a(a, Derive("o", _expr(op, Col("a"), Lit(b))))
    assert result.ok, result
    assert result.value.schema[1] == ("o", want.kind)
    assert result.value.columns[1].cells == [want, NULL]
