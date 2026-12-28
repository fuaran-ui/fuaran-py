"""The Compute-layer Python leg, certified against the reference evaluator's own answers.

The oracle is the corpus ``laws/`` family ``dataframeParity`` (Phase 1938): one named
(source, pipeline) pair per evaluator feature, each answer computed by the reference
evaluator at emit time and the file carried with a recorded producer commit in
``laws/manifest.json``. (Until Phase 1938 this host carried the same cases as its own
``tests/fixtures/dataframe_parity.json``, with hand-recorded answers and no producer.)
Three legs pin the Python host to it:

* **codec round-trip** — ``encode(decode(source))`` and ``encode(decode(pipeline))`` are
  byte-identical to the reference's canonical wire;
* **evaluator parity** — decode the source + pipeline, evaluate with the Python
  evaluator, encode the result, and assert it is **byte-identical** to the reference's
  ``expected.table`` (or that both sides refuse);
* **totality** — the evaluator returns a structured result, never throws.

The family travels in the bundled snapshot (``conformance/sync_corpus.py``), so the leg
reads ``CORPUS_ROOT`` and never skips.
"""

from __future__ import annotations

import json
import math
import random
import warnings

import pytest

from _corpus import CORPUS_ROOT
from fuaran_ui import decode_node, encode_node
from fuaran_ui._core.dataframe.codec import decode_source_json
from fuaran_ui._core.dataframe.evaluate import _compare_text
from fuaran_ui.canonical import utf16_order_key
from fuaran_ui.dataframe import (
    Agg,
    ApplyFn,
    Binary,
    Cast,
    Cell,
    ColExpr,
    Column,
    Derive,
    Embedded,
    EvalError,
    GroupBy,
    Lit,
    Pivot,
    PivotSpec,
    Sort,
    Table,
    Transform,
    Window,
    WindowSpec,
    cell_float,
    cell_int,
    cell_str,
    decode_pipeline,
    decode_source,
    encode_pipeline,
    encode_source,
    eval_pipeline,
)
from fuaran_ui.dataframe.model import TYPE_ERROR

FAMILY = "dataframeParity"


def _vectors() -> list[dict]:
    laws = CORPUS_ROOT / "laws"
    manifest = json.loads((laws / "manifest.json").read_text(encoding="utf-8"))
    rows = [f for f in manifest["families"] if f["id"] == FAMILY]
    assert len(rows) == 1, f"laws/manifest.json declares {len(rows)} {FAMILY} families"
    vectors = json.loads((laws / rows[0]["file"]).read_text(encoding="utf-8"))["vectors"]
    assert vectors, f"the {FAMILY} family carries no vectors"
    return vectors


_NO_EFFECTIVE_N = "this host's evaluator has no weighted aggregate: its codec does not decode an effectiveN group-by"
_NO_KMEANS = "this host's evaluator has no k-means step: its codec does not decode a kmeans pipeline"
_NO_INT64 = "this host's table model holds no 64-bit integer column: its codec does not decode an int64 source"

#: The vectors this host does not evaluate, each by name and with its reason (Phase 356's rule: never
#: a silent skip). A name the family does not carry fails the leg, so the list cannot go stale.
NOT_RUN = {
    "kmeans-past-range": _NO_KMEANS,
    "kmeans-standardised-past-range": _NO_KMEANS,
    "int64-filter-past-2-53": _NO_INT64,
    "int64-groupby-sum-exact": _NO_INT64,
    "int64-derive-int-exact": _NO_INT64,
    "err-int64-beside-float": _NO_INT64,
    "effectiven-small-weights": _NO_EFFECTIVE_N,
}

ALL_VECTORS = _vectors()
VECTORS = [v for v in ALL_VECTORS if v["id"] not in NOT_RUN]
IDS = [v["id"] for v in VECTORS]


def test_the_vectors_not_run_are_named() -> None:
    """Every name in ``NOT_RUN`` is a vector of the family, and the run output reports each one."""
    carried = {v["id"] for v in ALL_VECTORS}
    assert set(NOT_RUN) <= carried, f"NOT_RUN names vectors the family does not carry: {set(NOT_RUN) - carried}"
    lines = [f"{vid} — {reason}" for vid, reason in NOT_RUN.items()]
    warnings.warn(f"dataframeParity: {len(lines)} vector(s) not run:\n" + "\n".join(lines), stacklevel=1)


@pytest.mark.parametrize("vector", VECTORS, ids=IDS)
def test_source_codec_round_trip(vector: dict) -> None:
    source = vector["input"]["source"]
    decoded = decode_source(source)
    assert decoded.ok, f"{vector['id']}: source decode failed: {getattr(decoded, 'error', None)}"
    assert encode_source(decoded.value) == source


@pytest.mark.parametrize("vector", VECTORS, ids=IDS)
def test_pipeline_codec_round_trip(vector: dict) -> None:
    pipeline = vector["input"]["pipeline"]
    decoded = decode_pipeline(pipeline)
    assert decoded.ok, f"{vector['id']}: pipeline decode failed: {getattr(decoded, 'error', None)}"
    assert encode_pipeline(decoded.value) == pipeline


@pytest.mark.parametrize("vector", VECTORS, ids=IDS)
def test_evaluator_byte_identical_to_reference(vector: dict) -> None:
    src = decode_source(vector["input"]["source"])
    pipe = decode_pipeline(vector["input"]["pipeline"])
    assert src.ok and pipe.ok
    assert isinstance(src.value, Embedded)

    result = eval_pipeline(pipe.value, src.value.table)
    expected = vector["expected"]

    if expected["verdict"] == "ok":
        assert result.ok, f"{vector['id']}: evaluator errored, reference succeeded: {getattr(result, 'error', None)}"
        wire = encode_source(Embedded(result.value))
        assert wire == expected["table"], f"{vector['id']}: evaluator ≠ reference"
    else:
        assert not result.ok, f"{vector['id']}: evaluator succeeded, reference refused"


def _evaluated(pipeline: str, y_type: str, ys: str) -> dict[str, list[object]]:
    keys = ["a", "a", "b", "b", "c", "c"][: len(json.loads(ys))]
    source = (
        '{"columns":{"k":{"values":' + json.dumps(keys) + '},"y":{"values":' + ys + "}},"
        '"schema":[{"name":"k","type":"string"},{"name":"y","type":"' + y_type + '"}]}'
    )
    src, pipe = decode_source(source), decode_pipeline(pipeline)
    assert src.ok and pipe.ok
    assert isinstance(src.value, Embedded)
    result = eval_pipeline(pipe.value, src.value.table)
    assert result.ok, getattr(result, "error", None)
    return {c.name: [cell.value for cell in c.cells] for c in result.value.columns}


def test_a_standard_deviation_answers_small_values() -> None:
    """A standard deviation over very small values, and over values whose squares overflow, answers
    the reference's figure (fuaran-core#623) on every path that computes one: a group, a pivot and a
    decimal column. No window function of this evaluator is a standard deviation; its rolling mean
    over the same small values is held beside them."""
    floats = "[1e-200,3e-200,2e-310,6e-310,1e200,-1e200]"
    group = '[{"$type":"groupBy","aggs":[{"fn":"stddev","name":"sd","of":"y"}],"keys":["k"]}]'
    pivot = '[{"$type":"pivot","agg":"stddev","index":[],"on":"k","values":"y"}]'
    window = '[{"$type":"window","as":"m","fn":"rollingMean","of":"y","orderBy":[],"partitionBy":["k"]}]'
    zeros = "0." + "0" * 199

    assert _evaluated(group, "float", floats)["sd"] == [1e-200, 2e-310, 1e200]
    assert _evaluated(pivot, "float", floats) == {"a": [1e-200], "b": [2e-310], "c": [1e200]}
    assert _evaluated(group, "decimal", f'["{zeros}1","{zeros}3"]')["sd"] == [1e-200]
    means = _evaluated(window, "float", floats)["m"]
    assert [means[1], means[3]] == [2e-200, 4e-310]


def _derived(expr: ColExpr) -> object:
    """What ``expr`` answers over a one-row table: its cell, or its refusal."""
    table = Table([("k", "int")], [Column("k", "int", [cell_int(1)])])
    result = eval_pipeline([Derive("o", expr)], table)
    return result.value.columns[1].cells[0] if result.ok else result.error


@pytest.mark.parametrize(("f", "text"), [(math.nan, '"NaN"'), (math.inf, '"Infinity"'), (-math.inf, '"-Infinity"')])
def test_a_float_that_is_not_finite_is_written_as_its_token(f: float, text: str) -> None:
    """Phase 3277: the quote marks are part of the text, wherever a cell becomes text."""
    lit = Lit(cell_float(f))
    assert _derived(Cast("string", lit)) == cell_str(text)
    assert _derived(ApplyFn("concat", [Lit(cell_str("a")), lit, Lit(cell_float(1.5))])) == cell_str(f"a{text}1.5")


@pytest.mark.parametrize("ty", ["timestamp", "timestamp_ms", "timestamp_us", "timestamp_ns"])
@pytest.mark.parametrize("cell", [cell_int(1), cell_float(1.5), Cell("bool", True), Cell("date", "2026-12-27")])
def test_a_cast_to_any_timestamp_unit_is_refused_in_the_same_words(ty: str, cell: Cell) -> None:
    """Phase 3277: the refusal does not name the unit."""
    assert _derived(Cast(ty, Lit(cell))) == EvalError(TYPE_ERROR, "cannot cast to timestamp")


#: Texts in the reference's order, by UTF-16 unit: a character above U+FFFF stands below U+E000 to
#: U+FFFF, alone and after a shared opening. The texts that hold none above it stand in the order of
#: their characters.
_IN_ORDER = [
    *["", "A", "a", "ab", "a\u00e9", "a\ud7ff", "a\U0001f600", "a\ue000", "a\uff21", "a\uffff", "b", "\u00e9"],
    *["\ud7ff", "\U00010000"],
    *["\U0001f600", "\U0001f600a", "\U0001f601", "\U0010ffff", "\ue000", "\uff21", "\uff21a", "\uffff"],
]


def _over_the_texts(step: Transform) -> dict[str, list[object]]:
    """What ``step`` answers over the texts from the last to the first (``x``), one key (``k``) and
    the place of each text (``n``)."""
    size = len(_IN_ORDER)
    columns = [
        Column("x", "string", [cell_str(s) for s in reversed(_IN_ORDER)]),
        Column("k", "string", [cell_str("k")] * size),
        Column("n", "int", [cell_int(i) for i in range(size, 0, -1)]),
    ]
    result = eval_pipeline([step], Table([(c.name, c.type) for c in columns], columns))
    assert result.ok, getattr(result, "error", None)
    return {c.name: [cell.value for cell in c.cells] for c in result.value.columns}


def test_text_is_ordered_as_the_reference_orders_it() -> None:
    """Phase 3278: every step that orders text orders it by UTF-16 unit."""
    backwards = _IN_ORDER[::-1]
    assert _over_the_texts(Sort([("x", "asc")]))["x"] == _IN_ORDER
    assert _over_the_texts(Sort([("x", "desc")]))["x"] == backwards
    assert _over_the_texts(Sort([("k", "asc"), ("x", "asc")]))["x"] == _IN_ORDER

    def window(fn: str) -> list[object]:
        return _over_the_texts(Window(WindowSpec(["k"], [("x", "asc")], fn, "x", "o")))["o"]

    places = list(range(len(_IN_ORDER), 0, -1))
    assert window("rank") == window("rowNumber") == places
    assert window("lag") == [*backwards[1:], None]
    assert window("lead") == [None, *backwards[:-1]]
    assert list(_over_the_texts(Pivot(PivotSpec(["k"], "x", "n", "min")))) == ["k", *_IN_ORDER]


@pytest.mark.parametrize("i", range(len(_IN_ORDER)), ids=ascii)
def test_two_texts_compare_as_the_reference_compares_them(i: int) -> None:
    """Phase 3278: the comparisons, ``least`` and ``greatest``, ``min`` and ``max``."""
    a = cell_str(_IN_ORDER[i])
    for j, text in enumerate(_IN_ORDER):
        b = cell_str(text)
        wants = {"eq": i == j, "ne": i != j, "lt": i < j, "le": i <= j, "gt": i > j, "ge": i >= j}
        for op, want in wants.items():
            assert _derived(Binary(op, Lit(a), Lit(b))) == Cell("bool", want), (op, text)
        low, high = cell_str(_IN_ORDER[min(i, j)]), cell_str(_IN_ORDER[max(i, j)])
        assert _derived(ApplyFn("least", [Lit(a), Lit(b)])) == low
        assert _derived(ApplyFn("greatest", [Lit(a), Lit(b)])) == high
        two = Table([("x", "string")], [Column("x", "string", [a, b])])
        result = eval_pipeline([GroupBy([], [Agg("lo", "min", "x"), Agg("hi", "max", "x")])], two)
        assert result.ok
        assert [c.cells for c in result.value.columns] == [[low], [high]]


def test_the_order_of_text_is_the_order_of_its_units() -> None:
    """Phase 3278: ``_compare_text`` answers the canonical key order for every two texts, a lone
    surrogate among them, and the order by character where neither holds one above U+FFFF."""
    below = "\0ab\x7f\x80\u00e9\u07ff\u0800\ud7ff\ue000\uefff\uff21\uffff"
    every = below + "\ud83d\ude00\U00010000\U0001f600\U0001f601\U0010ffff"
    draw = random.Random(3278)

    def text(characters: str) -> str:
        return "".join(draw.choices(characters, k=draw.randrange(5)))

    def order(x: object, y: object) -> int:
        return (x > y) - (x < y)  # type: ignore[operator]

    for _ in range(20000):
        a, b = text(every), text(every)
        assert _compare_text(a, b) == order(utf16_order_key(a), utf16_order_key(b)), (a, b)
        a, b = text(below), text(below)
        assert _compare_text(a, b) == order(a, b), (a, b)
    lone_high, lone_low = "\ud83d", "\ude00"
    assert _compare_text("\ud7ff", lone_high) == _compare_text(lone_high, "\U0001f600") == -1
    assert _compare_text("\U0001f600", lone_low) == _compare_text(lone_low, "\ue000") == -1


def _inferred(source: object) -> list[str]:
    """The column order a source with no schema is given, inside a node's transform."""
    kind = {"$type": "Metric", "label": "L", "value": {"$type": "Transform", "pipeline": [], "source": source}}
    decoded = decode_node(json.dumps({"id": "m", "kind": kind}))
    assert decoded.ok, decoded.error
    return [f["name"] for f in json.loads(encode_node(decoded.value))["kind"]["value"]["source"]["schema"]]


@pytest.mark.parametrize("form", ["columns", "rows"])
def test_inferred_columns_stand_in_the_order_of_their_names_units(form: str) -> None:
    """Phase 3285: with no schema, the columns are the names by UTF-16 unit."""
    names = _IN_ORDER[::-1]
    columns = {"columns": {name: [1] for name in names}}
    assert _inferred(columns if form == "columns" else [dict.fromkeys(names, 1)]) == _IN_ORDER


def test_a_source_decoded_alone_infers_the_same_order() -> None:
    """Phase 3285: the table's columns stand as its schema does."""
    names = _IN_ORDER[::-1]
    decoded = decode_source(json.dumps({"columns": {name: [1] for name in names}}))
    assert decoded.ok and isinstance(decoded.value, Embedded)
    assert [c.name for c in decoded.value.table.columns] == _IN_ORDER


@pytest.mark.parametrize("opening", ["", "ab"])
@pytest.mark.parametrize("other", ["\ue000", "\uff21", "\uffff"], ids=ascii)
def test_the_first_column_that_cannot_be_inferred_is_the_one_named(opening: str, other: str) -> None:
    """Phase 3285: of two such columns, the refusal names the first in the order of the units."""
    emoji = f"{opening}\U0001f600"
    refused = decode_source(json.dumps({"columns": {f"{opening}{other}": [None], emoji: [None]}}))
    assert not refused.ok
    assert refused.error.detail.startswith(f"{emoji}: cannot infer")


def test_names_with_no_character_above_the_bmp_keep_their_order() -> None:
    """Phase 3285: those are inferred in the order of their characters, as they were."""
    draw = random.Random(3285)
    for _ in range(500):
        names = ["".join(draw.choices("aZ0\u00e9\ud7ff\ue000\uff21\uffff", k=draw.randrange(1, 5))) for _ in range(6)]
        assert _inferred({"columns": {name: [1] for name in names}}) == sorted(set(names)), names


def test_a_lone_surrogate_in_a_name_is_answered_or_refused() -> None:
    """Phase 3285: JSON text never holds one, but a source built in the process can."""
    lone = "\ud83d"
    answered = decode_source_json({"columns": {"\U0001f600": [1], lone: [1], "\uff21": [1], "a": [1]}})
    assert answered.ok and isinstance(answered.value, Embedded)
    assert [c.name for c in answered.value.table.columns] == ["a", lone, "\U0001f600", "\uff21"]
    refused = decode_source_json({"columns": {"\uff21": [None], lone: [None]}})
    assert not refused.ok and refused.error.detail.startswith(lone)


_NAN = float("nan")


def _nan_pivot(index: list[str]) -> dict[str, list[object]]:
    i = [_NAN, 1.5, _NAN, None, _NAN, 0.0, -0.0, math.inf, None, math.inf]
    j = ["p", "p", "q", "p", "p", "p", "p", "p", "p", "p"]
    on = ["a", "a", "a", "a", "b", "a", "a", "a", "a", "a"]
    columns = [
        Column("i", "float", [Cell("null", None) if v is None else cell_float(v) for v in i]),
        Column("j", "string", [cell_str(v) for v in j]),
        Column("on", "string", [cell_str(v) for v in on]),
        Column("v", "int", [cell_int(2**n) for n in range(len(i))]),
    ]
    source = Table([(c.name, c.type) for c in columns], columns)
    result = eval_pipeline([Pivot(PivotSpec(index, "on", "v", "sum"))], source)
    assert result.ok, getattr(result, "error", None)
    return {c.name: [cell.value for cell in c.cells] for c in result.value.columns}


def test_a_pivot_gives_one_row_for_every_nan_in_its_index() -> None:
    """Phase 3290: wherever the NaNs stand, their row aggregates all of them. The zeros are one key,
    and so are the nulls and the infinities, as they were."""
    one = _nan_pivot(["i"])
    assert [repr(v) for v in one["i"]] == ["nan", "1.5", "None", "0.0", "inf"]
    assert one["a"] == [1 + 4, 2, 8 + 256, 32 + 64, 128 + 512]
    assert one["b"] == [16, None, None, None, None]


def test_a_pivot_keys_a_nan_beside_another_index_column() -> None:
    two = _nan_pivot(["i", "j"])
    assert [(repr(i), j) for i, j in zip(two["i"], two["j"], strict=True)] == [
        ("nan", "p"),
        ("1.5", "p"),
        ("nan", "q"),
        ("None", "p"),
        ("0.0", "p"),
        ("inf", "p"),
    ]
    assert two["a"] == [1, 2, 4, 8 + 256, 32 + 64, 128 + 512]
    assert two["b"] == [16, None, None, None, None, None]
