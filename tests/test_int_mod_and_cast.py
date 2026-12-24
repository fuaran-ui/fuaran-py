"""The integer remainder takes the dividend's sign, and a float cast to int is total.

``mod`` of two ints is the remainder of a truncating division. A cast to int truncates a finite
float inside the int32 band toward zero and refuses every other float by name.
"""

from __future__ import annotations

import math

import pytest

from fuaran_ui.dataframe import (
    NULL,
    Binary,
    Cast,
    Cell,
    Col,
    ColExpr,
    Column,
    Derive,
    EvalError,
    Filter,
    IsNull,
    Lit,
    Result,
    Table,
    Transform,
    cell_float,
    cell_int,
    eval_pipeline,
)
from fuaran_ui.dataframe.model import OVERFLOW_ERROR, TYPE_ERROR


def _over_a(a: Cell, step: Transform) -> Result[Table, EvalError]:
    """``step`` over one column ``a``: the value, then a null."""
    return eval_pipeline([step], Table([("a", a.kind)], [Column("a", a.kind, [a, NULL])]))


def _derived(a: Cell, expr: ColExpr) -> list[Cell]:
    result = _over_a(a, Derive("o", expr))
    assert result.ok, result
    return result.value.columns[1].cells


@pytest.mark.parametrize(
    ("a", "b", "want"),
    [
        (7, 3, 1),
        (-7, 3, -1),
        (7, -3, 1),
        (-7, -3, -1),
        (-6, 3, 0),
        (-1, 2147483647, -1),
        (2147483647, -2147483648, 2147483647),
        (-2147483648, 2147483647, -1),
        (-2147483648, -1, 0),
    ],
)
def test_an_int_remainder_takes_the_dividends_sign(a: int, b: int, want: int) -> None:
    assert _derived(cell_int(a), Binary("mod", Col("a"), Lit(cell_int(b)))) == [cell_int(want), NULL]


@pytest.mark.parametrize("a", [-7, 0, 7, -2147483648])
def test_an_int_remainder_by_zero_is_null(a: int) -> None:
    assert _derived(cell_int(a), Binary("mod", Col("a"), Lit(cell_int(0)))) == [NULL, NULL]


@pytest.mark.parametrize(("a", "b"), [(cell_float(-7.0), cell_int(3)), (cell_int(-7), cell_float(3.0))])
def test_a_remainder_beside_a_float_is_refused(a: Cell, b: Cell) -> None:
    result = _over_a(a, Derive("o", Binary("mod", Col("a"), Lit(b))))
    assert not result.ok, result
    assert result.error == EvalError(TYPE_ERROR, "mod requires integer operands")


@pytest.mark.parametrize(
    ("f", "want"),
    [
        (math.nan, EvalError(TYPE_ERROR, "cannot cast a non-finite float to int")),
        (math.inf, EvalError(TYPE_ERROR, "cannot cast a non-finite float to int")),
        (-math.inf, EvalError(TYPE_ERROR, "cannot cast a non-finite float to int")),
        (2147483648.0, EvalError(OVERFLOW_ERROR, "float→int cast out of int32 range: 2147483648")),
        (-2147483649.0, EvalError(OVERFLOW_ERROR, "float→int cast out of int32 range: -2147483649")),
        # The bound is on the float, before it is truncated.
        (2147483647.5, EvalError(OVERFLOW_ERROR, "float→int cast out of int32 range: 2147483647.5")),
        (-2147483648.5, EvalError(OVERFLOW_ERROR, "float→int cast out of int32 range: -2147483648.5")),
    ],
)
def test_a_float_with_no_int32_is_refused(f: float, want: EvalError) -> None:
    cast = Cast("int", Col("a"))
    for step in (Derive("o", cast), Filter(IsNull(cast))):
        result = _over_a(cell_float(f), step)
        assert not result.ok, result
        assert result.error == want


@pytest.mark.parametrize(
    ("f", "want"),
    [
        (2147483647.0, 2147483647),
        (-2147483648.0, -2147483648),
        (2147483646.5, 2147483646),
        (-2147483647.5, -2147483647),
        (2.9, 2),
        (-2.9, -2),
        (-0.0, 0),
    ],
)
def test_a_float_inside_int32_truncates_toward_zero(f: float, want: int) -> None:
    assert _derived(cell_float(f), Cast("int", Col("a"))) == [cell_int(want), NULL]
