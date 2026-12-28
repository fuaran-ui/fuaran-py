"""The integer remainder takes the dividend's sign, and a float cast to int is total.

``mod`` of two ints is the remainder of a truncating division. A cast to int truncates a finite
float inside the int32 band toward zero and refuses every other float by name.
"""

from __future__ import annotations

import math
import struct

import pytest

from fuaran_ui.dataframe import (
    NULL,
    ApplyFn,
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
    cell_str,
    cell_timestamp,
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


# ── a cast to int, float, date and timestamp, as the reference's is (Phase 3266) ─────────────────────
# A shared error vector says only that a pipeline is refused, so the class and the text are pinned here,
# with the values the wire has no number for.

ZEROS, NINES = "0" * 5000, "9" * 5000


def _refusal(expr: ColExpr) -> EvalError:
    """The refusal of ``expr``, met where the cell would enter a column and inside a filter."""
    errors = []
    for step in (Derive("o", expr), Filter(IsNull(expr))):
        result = _over_a(cell_int(1), step)
        assert not result.ok, result
        errors.append(result.error)
    assert errors[0] == errors[1]
    return errors[0]


def _answer(expr: ColExpr) -> object:
    """The cell ``expr`` answers, a float by its bits and every NaN one value."""
    c = _derived(cell_int(1), expr)[0]
    return _bits(c)


def _bits(c: Cell) -> object:
    if not isinstance(c.value, float):
        return c
    return "NaN" if math.isnan(c.value) else struct.pack(">d", c.value)


@pytest.mark.parametrize(
    ("ty", "cell", "code", "detail"),
    [
        ("int", Cell("float", math.nan), TYPE_ERROR, "cannot cast a non-finite float to int"),
        ("int", Cell("float", math.inf), TYPE_ERROR, "cannot cast a non-finite float to int"),
        ("int", Cell("float", -math.inf), TYPE_ERROR, "cannot cast a non-finite float to int"),
        ("int", Cell("float", 2147483648.0), OVERFLOW_ERROR, "float→int cast out of int32 range: 2147483648"),
        # The bound is on the float, before it is truncated.
        ("int", Cell("float", 2147483647.5), OVERFLOW_ERROR, "float→int cast out of int32 range: 2147483647.5"),
        ("int", Cell("float", -2147483648.5), OVERFLOW_ERROR, "float→int cast out of int32 range: -2147483648.5"),
        ("int", Cell("decimal", "2147483648"), OVERFLOW_ERROR, "decimal→int cast out of int32 range: 2147483648"),
        ("int", Cell("decimal", "-2147483649"), OVERFLOW_ERROR, "decimal→int cast out of int32 range: -2147483649"),
        (
            "date",
            Cell("timestamp", "2026-12-25"),
            TYPE_ERROR,
            "cannot cast '2026-12-25' to date: not a canonical instant",
        ),
        # Below here is a cast the phase does not name, which is refused as it was.
        ("int", Cell("date", "2026-12-25"), TYPE_ERROR, "cannot cast to int"),
        ("float", Cell("bool", True), TYPE_ERROR, "cannot cast to float"),
        (
            "float",
            Cell("decimal", "1" + "0" * 400),
            TYPE_ERROR,
            "cannot cast decimal '1" + "0" * 400 + "' to float: outside the float range",
        ),
        ("bool", Cell("string", "true"), TYPE_ERROR, "cannot cast to bool"),
        ("date", Cell("int", 1), TYPE_ERROR, "cannot cast to date"),
        ("timestamp", Cell("date", "2026-12-25"), TYPE_ERROR, "cannot cast to timestamp"),
        ("timestamp_ms", Cell("int", 1), TYPE_ERROR, "cannot cast to timestamp"),
        ("decimal", Cell("string", "1e3x"), TYPE_ERROR, "cannot cast '1e3x' to decimal"),
        ("decimal", Cell("float", math.inf), TYPE_ERROR, "cannot cast a non-finite float to decimal"),
    ],
)
def test_a_cast_is_refused_by_class_and_text(ty: str, cell: Cell, code: str, detail: str) -> None:
    assert _refusal(Cast(ty, Lit(cell))) == EvalError(code, detail)


@pytest.mark.parametrize(
    "text",
    [
        "",
        "+",
        "5.0",
        "1e3",
        "1_000",
        "0x10",
        "5 5",
        "--5",
        "5\x00",
        "2147483648",
        "-2147483649",
        "\u00a05",
        "\u20035",
        "\u00855",
        "\ufeff5",
        "\u0665",
        NINES,
        ZEROS + "x",
    ],
)
def test_text_that_is_no_int32_is_refused(text: str) -> None:
    assert _refusal(Cast("int", Lit(cell_str(text)))) == EvalError(TYPE_ERROR, f"cannot cast '{text}' to int")


@pytest.mark.parametrize(
    "text",
    [
        "",
        ".",
        "1e",
        "+-5",
        "1_000",
        "0x10",
        "0x1p4",
        "inf",
        "-Inf",
        "5\x00",
        "NaN\x00",
        "- NaN",
        "\u00a05",
        "\u20035",
        "\u00855",
        "\ufeff5",
        "\u0665",
        "\u0130nfinity",
        "\u0131nfinity",
        "\u2003NaN",
        NINES + "x",
    ],
)
def test_text_that_is_no_number_is_refused(text: str) -> None:
    assert _refusal(Cast("float", Lit(cell_str(text)))) == EvalError(TYPE_ERROR, f"cannot cast '{text}' to float")


@pytest.mark.parametrize(
    "text",
    [
        "",
        "2026-1-1",
        "2023-02-29",
        "2026-13-01",
        "2026-12-25T00:00:00Z",
        " 2026-12-25",
        "10000-01-01",
        "2026-12-2\u0665",
        "25/12/2026",
    ],
)
def test_text_that_is_no_canonical_date_is_refused(text: str) -> None:
    detail = f"cannot cast '{text}' to date: not a canonical YYYY-MM-DD"
    assert _refusal(Cast("date", Lit(cell_str(text)))) == EvalError(TYPE_ERROR, detail)


@pytest.mark.parametrize(
    ("ty", "text"),
    [
        ("timestamp", "2026-12-25"),
        ("timestamp", "2026-12-25T24:00:00Z"),
        ("timestamp", "2026-12-25T10:20:60Z"),
        ("timestamp", "2026-12-25T10:20:30+00:00"),
        ("timestamp", "2023-02-29T00:00:00Z"),
        ("timestamp", "2026-12-25T10:20:30.5Z"),
        ("timestamp_ms", "2026-12-25T10:20:30.50Z"),
        ("timestamp_ms", "2026-12-25T10:20:30.Z"),
        ("timestamp_ms", "2026-12-25T10:20:30.1234Z"),
        ("timestamp_us", "2026-12-25T10:20:30.1234567Z"),
        ("timestamp_ns", "2026-12-25T10:20:30.1234567891Z"),
    ],
)
def test_text_that_is_no_canonical_instant_of_its_unit_is_refused(ty: str, text: str) -> None:
    detail = f"cannot cast '{text}' to timestamp: not a canonical instant of its unit"
    assert _refusal(Cast(ty, Lit(cell_str(text)))) == EvalError(TYPE_ERROR, detail)


@pytest.mark.parametrize(
    ("ty", "cell", "want"),
    [
        ("int", Cell("float", 2147483647.0), Cell("int", 2147483647)),
        ("int", Cell("float", -2147483648.0), Cell("int", -2147483648)),
        ("int", Cell("float", -2.9), Cell("int", -2)),
        ("int", Cell("float", -0.5), Cell("int", 0)),
        # A decimal is truncated first, so its bound is on the integer.
        ("int", Cell("decimal", "2147483647.5"), Cell("int", 2147483647)),
        ("int", Cell("decimal", "-2147483648.9"), Cell("int", -2147483648)),
        ("int", Cell("string", " \t\n\x0b\x0c\r+5 \t\n\x0b\x0c\r"), Cell("int", 5)),
        ("int", Cell("string", "-2147483648"), Cell("int", -2147483648)),
        ("int", Cell("string", "-0"), Cell("int", 0)),
        ("int", Cell("string", ZEROS + "7"), Cell("int", 7)),
        ("float", Cell("string", " \t\n\x0b\x0c\r-.5e1 \t\n\x0b\x0c\r"), Cell("float", -5.0)),
        ("float", Cell("string", "5."), Cell("float", 5.0)),
        ("float", Cell("string", "1e999"), Cell("float", math.inf)),
        ("float", Cell("string", "-1e999"), Cell("float", -math.inf)),
        ("float", Cell("string", NINES), Cell("float", math.inf)),
        ("float", Cell("string", "1e-999"), Cell("float", 0.0)),
        ("float", Cell("string", "-1e-999"), Cell("float", -0.0)),
        ("float", Cell("string", ZEROS + "7"), Cell("float", 7.0)),
        ("float", Cell("string", "nAn"), Cell("float", math.nan)),
        ("float", Cell("string", "-NaN"), Cell("float", math.nan)),
        ("float", Cell("string", " Infinity "), Cell("float", math.inf)),
        ("float", Cell("string", "+INFINITY"), Cell("float", math.inf)),
        ("float", Cell("string", "-infinity"), Cell("float", -math.inf)),
        ("date", Cell("string", "0000-02-29"), Cell("date", "0000-02-29")),
        ("date", Cell("string", "9999-12-31"), Cell("date", "9999-12-31")),
        ("date", Cell("timestamp", "2026-12-25T23:59:59.999999999Z"), Cell("date", "2026-12-25")),
        ("date", Cell("timestamp", "1969-12-31T23:59:59.5Z"), Cell("date", "1969-12-31")),
        ("timestamp", Cell("string", "2026-12-25T10:20:30Z"), Cell("timestamp", "2026-12-25T10:20:30Z")),
        ("timestamp_ms", Cell("string", "2026-12-25T10:20:30Z"), Cell("timestamp", "2026-12-25T10:20:30Z")),
        ("timestamp_ms", Cell("string", "2026-12-25T10:20:30.123Z"), Cell("timestamp", "2026-12-25T10:20:30.123Z")),
        (
            "timestamp_us",
            Cell("string", "2026-12-25T10:20:30.123456Z"),
            Cell("timestamp", "2026-12-25T10:20:30.123456Z"),
        ),
        (
            "timestamp_ns",
            Cell("string", "2026-12-25T10:20:30.123456789Z"),
            Cell("timestamp", "2026-12-25T10:20:30.123456789Z"),
        ),
        # Below here is a cast the phase does not name, which answers as it did.
        ("int", Cell("int", -3), Cell("int", -3)),
        ("int", Cell("bool", True), Cell("int", 1)),
        ("float", Cell("int", 3), Cell("float", 3.0)),
        ("float", Cell("float", math.nan), Cell("float", math.nan)),
        ("float", Cell("decimal", "0.1"), Cell("float", 0.1)),
        ("bool", Cell("int", 2), Cell("bool", True)),
        ("date", Cell("date", "2026-12-25"), Cell("date", "2026-12-25")),
        ("timestamp", Cell("timestamp", "2026-12-25T10:20:30Z"), Cell("timestamp", "2026-12-25T10:20:30Z")),
        ("string", Cell("float", 0.5), Cell("string", "0.5")),
        ("string", Cell("timestamp", "2026-12-25T10:20:30Z"), Cell("string", "2026-12-25T10:20:30Z")),
        ("decimal", Cell("string", "12.50"), Cell("decimal", "12.5")),
        ("decimal", Cell("float", 0.1), Cell("decimal", "0.1")),
        ("int", NULL, NULL),
    ],
)
def test_a_cast_answers(ty: str, cell: Cell, want: Cell) -> None:
    assert _answer(Cast(ty, Lit(cell))) == _bits(want)


# ── a cast of an instant to a timestamp unit (Phase 3294) ────────────────────────────────────────────
# The unit holds the instant's fraction, or the cast is refused. The value decides, not its column's type.

UNITS = ("timestamp", "timestamp_ms", "timestamp_us", "timestamp_ns")


def _finer(text: str, ty: str, need: str) -> EvalError:
    return EvalError(
        TYPE_ERROR,
        f"cannot cast '{text}' to {ty}: a {ty} value's fraction is finer than the target unit holds: "
        f"{need} or finer is needed",
    )


@pytest.mark.parametrize("ty", UNITS)
@pytest.mark.parametrize(
    ("fraction", "coarsest"),
    [("", 0), (".5", 1), (".123", 1), (".1234", 2), (".000001", 2), (".1234567", 3), (".000000001", 3)],
)
def test_an_instant_is_cast_only_to_a_unit_that_holds_it(ty: str, fraction: str, coarsest: int) -> None:
    text = f"1969-12-31T23:59:59{fraction}Z"
    cast = Cast(ty, Lit(cell_timestamp(text)))
    if UNITS.index(ty) >= coarsest:
        assert _answer(cast) == cell_timestamp(text)
    else:
        assert _refusal(cast) == _finer(text, ty, UNITS[coarsest])


@pytest.mark.parametrize("ty", UNITS)
@pytest.mark.parametrize("cell", [NULL, cell_timestamp("2026-12-25"), cell_timestamp("2026-12-25T10:20:30.50Z")])
def test_a_null_and_a_cell_that_is_no_canonical_instant_are_cast_as_they_were(ty: str, cell: Cell) -> None:
    assert _answer(Cast(ty, Lit(cell))) == cell


_TO_SECOND = Cast("timestamp", Col("a"))


@pytest.mark.parametrize(
    "expr",
    [
        _TO_SECOND,
        Binary("eq", _TO_SECOND, Col("a")),
        IsNull(_TO_SECOND),
        Cast("timestamp_ms", _TO_SECOND),
        Cast("string", _TO_SECOND),
        Cast("date", _TO_SECOND),
    ],
)
def test_the_refusal_is_the_casts_own_though_no_column_takes_its_answer(expr: ColExpr) -> None:
    def over(text: str) -> Result[Table, EvalError]:
        column = Column("a", "timestamp_ms", [cell_timestamp(text)])
        return eval_pipeline([Derive("o", expr)], Table([("a", "timestamp_ms")], [column]))

    refused = over("2026-12-25T10:20:30.5Z")
    assert not refused.ok, refused
    assert refused.error == _finer("2026-12-25T10:20:30.5Z", "timestamp", "timestamp_ms")
    assert over("2026-12-25T10:20:30Z").ok


def _part(part: str, text: str) -> ColExpr:
    return ApplyFn("datePart", [Lit(cell_str(part)), Lit(cell_str(text))])


def test_date_part_reads_digits_alone() -> None:
    assert _answer(_part("month", "2026-12-25")) == cell_int(12)
    for text in (" 202-12-25", "1_00-12-25", "\u00a0202-12-25", "202\x00-12-25"):
        assert _refusal(_part("year", text)) == EvalError(TYPE_ERROR, f"datePart: unparseable component in '{text}'")


@pytest.mark.parametrize(
    ("part", "text", "want"),
    [
        ("year", "0000-01-01", 0),
        ("year", "9999-12-31", 9999),
        ("month", "2024-02-29", 2),
        ("day", "2024-02-29", 29),
        ("day", "1969-12-31", 31),
        # Text that names no day, which datePart answers.
        ("day", "2026-02-31", 31),
        ("month", "2026-13-01", 13),
        # A character counts its UTF-16 units: one below U+10000, two above.
        ("month", "202\u00e9-12-25", 12),
        ("day", "202\u65e5-12-25", 25),
        ("month", "\U0001f60026-12-25", 12),
        ("day", "\U0001f60026-12-25", 25),
        ("day", "2026-12-25\U0001f600", 25),
    ],
)
def test_date_part_counts_utf16_units(part: str, text: str, want: int) -> None:
    assert _answer(_part(part, text)) == cell_int(want)


@pytest.mark.parametrize(
    ("part", "text"),
    [
        ("year", "202\u00e9-12-25"),
        # The slice cuts a surrogate pair: at its end, and at its start.
        ("year", "202\U0001f600-12-25"),
        ("month", "2026-1\U0001f600-25"),
        ("day", "2026-12-2\U0001f600"),
        ("day", "2026-12\U0001f60025"),
        # Four units, and two code points.
        ("year", "\U0001f600\U0001f600"),
    ],
)
def test_date_part_refuses_a_slice_it_cannot_read(part: str, text: str) -> None:
    assert _refusal(_part(part, text)) == EvalError(TYPE_ERROR, f"datePart: unparseable component in '{text}'")


@pytest.mark.parametrize(("part", "text"), [("year", "\U0001f6002"), ("day", "2026-12\u00e92")])
def test_date_part_refuses_a_text_too_short(part: str, text: str) -> None:
    assert _refusal(_part(part, text)) == EvalError(TYPE_ERROR, f"datePart: '{text}' too short for {part}")


_NO_SUCH_DATE = (
    "2026-02-31",
    "2025-02-29",
    "1900-02-29",
    "2026-13-01",
    "2026-00-10",
    "2026-01-00",
    "+026-01-01",
    "2026- 1-01",
    "2026-02-31T10:20:30Z",
    "2026-12-2\U0001f600",
    "",
)


def _diff(start: str, end: str) -> ColExpr:
    return ApplyFn("dateDiffDays", [Lit(cell_str(start)), Lit(cell_str(end))])


@pytest.mark.parametrize("text", _NO_SUCH_DATE)
def test_date_diff_days_refuses_text_that_names_no_day(text: str) -> None:
    want = EvalError(TYPE_ERROR, f"dateDiffDays: '{text}' is not YYYY-MM-DD[...]")
    assert _refusal(_diff(text, "2026-12-25")) == want
    assert _refusal(_diff("2026-12-25", text)) == want


@pytest.mark.parametrize(
    ("start", "end", "want"),
    [
        ("1970-01-01", "1969-12-31", -1),
        ("2024-02-28", "2024-03-01", 2),
        ("0000-01-01", "1970-01-01", 719528),
        ("0000-01-01", "9999-12-31", 3652424),
        # What follows the first ten characters is not read.
        ("2026-12-24\u65e5", "2026-12-25 25:61\U0001f600", 1),
    ],
)
def test_date_diff_days_answers(start: str, end: str, want: int) -> None:
    assert _answer(_diff(start, end)) == cell_int(want)


@pytest.mark.parametrize(
    ("part", "text"),
    [
        # A signed part, and one with white space beside its digits.
        ("year", "+026-12-25"),
        ("year", "-026-12-25"),
        ("month", "2026--5-07"),
        ("month", "2026-+5-07"),
        ("day", "2026-12-+5"),
        ("year", " 026-12-25"),
        ("month", "2026- 5-07"),
        ("month", "2026-\t5-07"),
        ("day", "2026-12-5 "),
        ("month", "2026-0\u0665-07"),
        # A superscript and a full-width digit, which other readings of a digit take.
        ("month", "2026-0\u00b2-07"),
        ("month", "2026-0\uff15-07"),
        ("month", "\u00e92026-12-25"),
    ],
)
def test_date_part_refuses_a_part_that_is_not_all_digits(part: str, text: str) -> None:
    assert _refusal(_part(part, text)) == EvalError(TYPE_ERROR, f"datePart: unparseable component in '{text}'")


@pytest.mark.parametrize(
    ("part", "date", "want"),
    [
        ("year", Cell("string", "2026-12-25"), 2026),
        ("month", Cell("date", "2026-05-07"), 5),
        ("day", Cell("timestamp", "2026-05-07T23:59:59Z"), 7),
        ("year", Cell("string", "0000-00-00"), 0),
        # A part is not held to a range.
        ("month", Cell("string", "2026-99-01"), 99),
    ],
)
def test_date_part_answers_digits(part: str, date: Cell, want: int) -> None:
    assert _answer(ApplyFn("datePart", [Lit(cell_str(part)), Lit(date)])) == cell_int(want)


@pytest.mark.parametrize(
    ("text", "want"),
    [("", 0), ("abc", 3), ("caf\u00e9", 4), ("\u20ac", 1), ("a\U0001f600b", 4), ("\ud83d", 1), ("\ude00\ud83d", 2)],
)
def test_length_counts_utf16_units(text: str, want: int) -> None:
    assert _answer(ApplyFn("length", [Lit(cell_str(text))])) == cell_int(want)


def _cut(text: str, start: int, length: int) -> ColExpr:
    return ApplyFn("substr", [Lit(cell_str(text)), Lit(cell_int(start)), Lit(cell_int(length))])


@pytest.mark.parametrize(
    ("text", "start", "length", "want"),
    [
        # No character above U+FFFF: these answers do not move.
        ("hello", 1, 3, "ell"),
        ("hello", -2, 2, "he"),
        ("hello", 3, 99, "lo"),
        ("hello", 99, 1, ""),
        ("hello", 2, 0, ""),
        ("hello", 2, -1, ""),
        ("", 0, 1, ""),
        ("\u00e9\u20ac\uffff", 1, 2, "\u20ac\uffff"),
        # One above it is two units, taken whole.
        ("a\U0001f600b", 1, 2, "\U0001f600"),
        ("a\U0001f600b", 3, 1, "b"),
        ("\U0001f600hello", 0, 3, "\U0001f600h"),
        ("a\U0001f600b", 1, 0, ""),
        ("a\U0001f600b", 3, -1, ""),
        ("a\U0001f600", 1, 99, "\U0001f600"),
        ("\U0001f600\U0001f601", 2, 2, "\U0001f601"),
        # Half a pair the text already holds is no character, so it is cut as any unit is.
        ("a\ud83db", 1, 1, "\ud83d"),
        ("a\ud83db", 2, 1, "b"),
        ("a\ude00b", 1, 1, "\ude00"),
        ("\ude00\ud83d", 1, 1, "\ud83d"),
        ("\ud83d\ud83d\ude00", 1, 2, "\U0001f600"),
    ],
)
def test_substr_answers(text: str, start: int, length: int, want: str) -> None:
    assert _answer(_cut(text, start, length)) == cell_str(want)


@pytest.mark.parametrize(
    ("text", "start", "length", "at"),
    [
        ("a\U0001f600b", 2, 2, 2),  # the start
        ("a\U0001f600b", 1, 1, 2),  # the end
        ("a\U0001f600b", -5, 2, 2),  # the end, from a start below zero
        ("a\U0001f600b", 2, 0, 2),  # no length
        ("a\U0001f600b", 2, -1, 2),  # a negative length
        ("a\U0001f600b", 2, 99, 2),  # a length past the end
        ("\U0001f600\U0001f601", 1, 2, 1),  # both: the start is named
        ("\U0001f600\U0001f601", 0, 3, 3),  # the end alone, inside the second
        ("\ud83d\ud83d\ude00", 2, 1, 2),  # a pair after a half that stands alone
    ],
)
def test_substr_refuses_a_cut_inside_a_character(text: str, start: int, length: int, at: int) -> None:
    want = EvalError(TYPE_ERROR, f"substr: a cut at position {at} splits a character above U+FFFF")
    assert _refusal(_cut(text, start, length)) == want
