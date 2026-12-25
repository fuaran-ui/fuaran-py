"""An aggregate over finite values answers a finite figure or is refused by name (Phase 3265).

A sum past the float range or the int32 band is an ``OVERFLOW_ERROR``; a mean and a median past the
range of their plain formula are taken another way. Each figure is the reference's, by a group and by
a pivot.
"""

from __future__ import annotations

import math
import struct
import sys

import pytest

from fuaran_ui.dataframe import (
    NULL,
    Agg,
    Cell,
    Column,
    EvalError,
    GroupBy,
    Pivot,
    PivotSpec,
    Result,
    Table,
    cell_float,
    cell_int,
    cell_str,
    eval_pipeline,
)
from fuaran_ui.dataframe.model import OVERFLOW_ERROR

GREATEST = sys.float_info.max
INF, NAN = math.inf, math.nan
#: Twenty values of the greatest magnitude, whose deviation rounds past the range.
DEVIATES = [GREATEST if sign == "+" else -GREATEST for sign in "++++-++---+---+---++"]
#: A decimal no float holds.
PAST = "1" + "0" * 400
LARGE = Cell("decimal", "17" + "0" * 307)


def _floats(*xs: float) -> list[Cell]:
    return [cell_float(x) for x in xs]


def _ints(*xs: int) -> list[Cell]:
    return [cell_int(x) for x in xs]


def _bits(c: Cell) -> object:
    """A cell compared by its bits, every NaN one value."""
    if not isinstance(c.value, float):
        return c
    return "NaN" if math.isnan(c.value) else struct.pack(">d", c.value)


def _aggregates(fn: str, ty: str, cells: list[Cell]) -> list[Result[Table, EvalError]]:
    """One aggregate over one group of ``cells``, by a group and by a pivot."""
    table = Table(
        [("k", "string"), ("y", ty)],
        [Column("k", "string", [cell_str("a") for _ in cells]), Column("y", ty, cells)],
    )
    return [
        eval_pipeline([step], table) for step in (GroupBy([], [Agg("a", fn, "y")]), Pivot(PivotSpec([], "k", "y", fn)))
    ]


@pytest.mark.parametrize(
    ("fn", "ty", "cells", "detail"),
    [
        ("sum", "float", _floats(1.7e308, 1.7e308), "y: sum overflowed the float range"),
        ("sum", "float", _floats(-1.7e308, -1.7e308), "y: sum overflowed the float range"),
        # A float total has no second form: one that left the range on the way is refused.
        ("sum", "float", _floats(1.7e308, 1.7e308, -1.7e308), "y: sum overflowed the float range"),
        ("stddev", "float", _floats(*DEVIATES), "y: stddev overflowed the float range"),
        *(
            (
                fn,
                "decimal",
                [LARGE, Cell("decimal", PAST)],
                f"y: the decimal {PAST} is past the float range, and {fn} is a float",
            )
            for fn in ("mean", "median", "stddev")
        ),
        ("sum", "int", _ints(2147483647, 1), "sum overflowed int32: 2147483648"),
        ("sum", "int", [*_ints(-2147483648, -1), NULL], "sum overflowed int32: -2147483649"),
    ],
)
def test_an_aggregate_past_its_range_is_refused(fn: str, ty: str, cells: list[Cell], detail: str) -> None:
    for result in _aggregates(fn, ty, cells):
        assert not result.ok, result
        assert result.error == EvalError(OVERFLOW_ERROR, detail)


@pytest.mark.parametrize(
    ("fn", "ty", "cells", "want"),
    [
        ("mean", "float", _floats(1.7e308, 1.7e308), cell_float(1.7e308)),
        ("mean", "float", [*_floats(GREATEST, GREATEST, GREATEST), NULL], cell_float(GREATEST)),
        ("median", "float", _floats(1.7e308, 1.7e308), cell_float(1.7e308)),
        ("median", "float", _floats(-1.7e308, -1.0, -1.7e308, -1.7e308), cell_float(-1.7e308)),
        ("mean", "decimal", [LARGE, LARGE], cell_float(1.7e308)),
        ("median", "decimal", [LARGE, LARGE], cell_float(1.7e308)),
        ("sum", "int", _ints(2147483646, 1), cell_int(2147483647)),
        ("sum", "int", _ints(-2147483647, -1), cell_int(-2147483648)),
        ("sum", "int", _ints(2147483647, 1, -2), cell_int(2147483646)),
        # Below here nothing overflows over finite values, and every answer is as it was.
        ("sum", "float", _floats(INF, 1.7e308, 1.7e308), cell_float(INF)),
        ("sum", "float", _floats(1.7e308, 1.7e308, -INF), cell_float(NAN)),
        ("sum", "float", _floats(NAN, 1.0), cell_float(NAN)),
        ("mean", "float", _floats(-INF, 1.0), cell_float(-INF)),
        ("mean", "float", _floats(INF, -INF), cell_float(NAN)),
        ("median", "float", _floats(1.7e308, INF), cell_float(INF)),
        ("median", "float", _floats(1.0, NAN), cell_float(NAN)),
        ("stddev", "float", _floats(1.0, INF), cell_float(NAN)),
        ("sum", "float", _floats(0.1, 0.2, 0.3), cell_float(0.6000000000000001)),
        ("mean", "float", _floats(0.1, 0.2, 0.3), cell_float(0.20000000000000004)),
        ("median", "float", _floats(0.1, 0.2), cell_float(0.15000000000000002)),
        ("mean", "int", _ints(2147483647, 2147483647), cell_float(2147483647.0)),
        ("sum", "int", [NULL], NULL),
        ("sum", "float", [NULL], NULL),
    ],
)
def test_an_aggregate_inside_its_range_answers(fn: str, ty: str, cells: list[Cell], want: Cell) -> None:
    for result in _aggregates(fn, ty, cells):
        assert result.ok, result
        (column,) = result.value.columns
        assert [_bits(c) for c in column.cells] == [_bits(want)]
