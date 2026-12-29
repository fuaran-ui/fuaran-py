"""Phase 3303 — a host's whole number past the range of a float is shown, and never raised.

Such a number reaches a renderer only from the host: a number slot reads it as no number, a text
slot prints its digits, and one too long for Python to print reads as the words for it."""

from __future__ import annotations

import json
import math
import re
from collections.abc import Callable
from typing import Any

import pytest

from fuaran_ui import decode_node
from fuaran_ui.model import Arr, Obj
from fuaran_ui.renderer import (
    MarkdownOptions,
    project_speech,
    render_email,
    render_html,
    render_markdown,
    speech_plain_text,
)
from fuaran_ui.renderer.bindings import format_number

PAST = 10**309
TOO_LONG = 10**5000
WORDS = "a whole number past the range of a float"
K = {"$type": "State", "key": "k"}
QUERY = {"$type": "Query", "name": "q"}
BOTH = pytest.mark.parametrize(
    "number", [PAST, -PAST, 2**1024, TOO_LONG], ids=["10^309", "-10^309", "2^1024", "10^5000"]
)


def _node(tag: str, **fields: Any) -> dict[str, Any]:
    return {"id": "n", "kind": {"$type": tag, **fields}}


def _html(node: dict[str, Any], sources: dict[str, Any]) -> str:
    decoded = decode_node(json.dumps(node))
    assert decoded.ok, decoded
    return render_html(decoded.value, sources)


def _outputs(node: dict[str, Any], sources: dict[str, Any]) -> dict[str, str]:
    """The words of each output, its markup dropped."""
    decoded = decode_node(json.dumps(node))
    assert decoded.ok, decoded
    script, _ = project_speech(decoded.value, sources)
    return {
        "html": re.sub(r"<[^>]*>", " ", render_html(decoded.value, sources)),
        "markdown": render_markdown(decoded.value, sources),
        "email": re.sub(r"<[^>]*>", " ", render_email(decoded.value, sources)),
        "speech": speech_plain_text(script),
    }


def _text(binding: dict[str, Any]) -> dict[str, Any]:
    return _node("Text", text={"$type": "Bound", "binding": binding})


def _derived(name: str = "x") -> dict[str, Any]:
    """Two rows whose column ``name`` is the host's number."""
    return {
        "$type": "Transform",
        "source": {
            "columns": {"z": {"values": ["a", "b"], "validity": [True, True]}},
            "schema": [{"name": "z", "type": "string"}],
        },
        "pipeline": [{"$type": "derive", "name": name, "expr": {"$type": "param", "name": "p"}}],
        "params": [{"name": "p", "from": K}],
    }


# ── number slots ─────────────────────────────────────────────────────────────


@BOTH
@pytest.mark.parametrize("output", ["html", "markdown", "email", "speech"])
@pytest.mark.parametrize(
    "node",
    [
        _node("Metric", label="L", value=K, trend=K, comparisons=[{"label": "c", "value": K}]),
        _node("LabelValueRow", label="L", value=K, format={"$type": "Number", "decimals": 2}),
        {
            "id": "s",
            "kind": {
                "$type": "SummaryList",
                "children": [_node("LabelValueRow", label="L", value=K)],
            },
        },
    ],
    ids=["Metric", "LabelValueRow", "SummaryList"],
)
def test_a_number_slot_shows_that_it_has_no_value(node: dict[str, Any], output: str, number: int) -> None:
    shown = _outputs(node, {"k": number})[output]
    assert ("no value" if output == "speech" else "—") in shown
    assert not re.search(r"\d", shown.replace("—", "")) or output == "email"
    assert WORDS not in shown


@BOTH
def test_a_progress_is_empty_and_is_spoken_as_unknown(number: int) -> None:
    node = _node("Progress", label="L", fraction=K)
    outputs = _outputs(node, {"k": number})
    assert "width:0.000000%" in _html(node, {"k": number})
    assert "0%" in outputs["markdown"]
    assert "0%" in outputs["email"]
    assert "progress unknown" in outputs["speech"]


@BOTH
def test_a_slider_stands_at_zero(number: int) -> None:
    slider = {"$type": "Slider", "min": -5, "max": 5, "value": K}
    form = _node(
        "Form",
        fields=[{"id": "f", "label": "F", "kind": slider}],
        submitLabel="Go",
        onSubmit={"$type": "Chain", "ops": []},
    )
    assert ' value="0"' in _html(form, {"k": number})


@BOTH
@pytest.mark.parametrize(
    "fmt",
    [
        {"$type": "Number", "decimals": 2},
        {"$type": "Currency", "isoCode": "GBP"},
        {"$type": "Percent"},
        {"$type": "DateTime", "dateStyle": "Short"},
        {"$type": "Duration", "unit": "Seconds", "style": "Clock"},
        {"$type": "RelativeTime", "unit": "Hour"},
        {"$type": "Since"},
    ],
    ids=lambda f: f["$type"],
)
def test_a_formatted_number_shows_what_a_missing_one_does(fmt: dict[str, Any], number: int) -> None:
    node = _text({"$type": "Format", "source": K, "format": fmt, "locale": {"$type": "Ambient"}})
    assert _outputs(node, {"k": number}) == _outputs(node, {})


# ── text slots ───────────────────────────────────────────────────────────────


@pytest.mark.parametrize("output", ["html", "markdown", "email", "speech"])
@pytest.mark.parametrize("held", [TOO_LONG, -TOO_LONG, [1, TOO_LONG]], ids=["number", "negative", "list"])
def test_a_text_slot_names_only_a_number_too_long_to_print(held: object, output: str) -> None:
    assert WORDS in _outputs(_text(K), {"k": held})[output]
    assert str(PAST) in _outputs(_text(K), {"k": PAST})[output]


def test_an_accessible_name_and_a_transform_cell_are_text_slots() -> None:
    named = {**_node("Button", label="B", onClick={"$type": "Chain", "ops": []}), "accessibility": {"label": K}}
    assert f'aria-label="{WORDS}"' in _html(named, {"k": TOO_LONG})
    assert f'aria-label="{PAST}"' in _html(named, {"k": PAST})
    cell = _text({"$type": "Expr", "expr": {"$type": "param", "name": "p"}, "params": [{"name": "p", "from": K}]})
    assert WORDS in _html(cell, {"k": TOO_LONG})
    assert str(PAST) in _html(cell, {"k": PAST})


@pytest.mark.parametrize("output", ["html", "markdown", "email", "speech"])
@pytest.mark.parametrize("selector", [{"stateKey": "k"}, {"on": K}], ids=["stateKey", "on"])
def test_a_switch_takes_its_default(selector: dict[str, Any], output: str) -> None:
    literal = lambda s: {**_node("Text", text=s), "id": s}  # noqa: E731
    node = _node("Switch", cases=[{"match": "7", "child": literal("seven")}], default=literal("other"), **selector)
    assert "other" in _outputs(node, {"k": TOO_LONG})[output]
    assert "seven" in _outputs(node, {"k": 7})[output]


def test_a_select_option_is_text() -> None:
    node = _node("Select", label="L", source=QUERY, value=K, onChange={"$type": "Chain", "ops": []})
    for number, text in ((PAST, str(PAST)), (TOO_LONG, WORDS)):
        rows = Arr([Obj(None, {"value": number, "label": "a"})])
        assert f'<option value="{text}">a</option>' in _html(node, {"q": rows})


# ── series and drawings ──────────────────────────────────────────────────────


@BOTH
def test_a_sparkline_reads_it_as_nan_in_its_place(number: int) -> None:
    node = _node("Sparkline", source=K)
    html = _html(node, {"k": [1, number, 3]})
    assert html == _html(node, {"k": [1, math.nan, 3]})
    assert html != _html(node, {"k": [1, 3]})
    decoded = decode_node(json.dumps(node))
    assert decoded.ok, decoded
    table = render_markdown(decoded.value, {"k": Arr([1, number, 3])}, MarkdownOptions(charts="table"))
    assert [line.strip("| ") for line in table.strip().splitlines()[-3:]] == ["1", "NaN", "3"]


def _drawing(**style: Any) -> dict[str, Any]:
    shape = {"$type": "Rectangle", "x": 1, "y": 1, "width": 2, "height": 2, "style": style}
    box = {"minX": 0, "minY": 0, "width": 9, "height": 9}
    return _node("Drawing", viewBox=box, shapes=[shape], style={})


@pytest.mark.parametrize(("slot", "attribute"), [("opacity", "opacity"), ("strokeWidth", "stroke-width")])
def test_a_drawing_leaves_out_a_number_too_long_to_print(slot: str, attribute: str) -> None:
    assert _html(_drawing(**{slot: K}), {"k": TOO_LONG}) == _html(_drawing(), {})
    assert f' {attribute}="{PAST}"' in _html(_drawing(**{slot: K}), {"k": PAST})


@pytest.mark.parametrize("slot", ["fill", "stroke"])
def test_a_paint_that_is_no_colour_paints_nothing(slot: str) -> None:
    node = _drawing(**{slot: K})
    assert f' {slot}="none"' in _html(node, {"k": TOO_LONG})
    assert _html(node, {"k": TOO_LONG}) == _html(node, {"k": PAST})


# ── rows ─────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("fmt", [None, {"$type": "Number", "decimals": 2}, {"$type": "Percent"}])
@pytest.mark.parametrize("output", ["html", "markdown"])
def test_a_derived_grid_cell_shows_its_digits(output: str, fmt: dict[str, Any] | None) -> None:
    column = {"field": "x", "label": "X", "kind": {"$type": "Numeric"}, **({"format": fmt} if fmt else {})}
    node = _node("DataGrid", columns=[column], source=_derived())
    assert str(PAST) in _outputs(node, {"k": PAST})[output]
    assert WORDS in _outputs(node, {"k": TOO_LONG})[output]


def test_a_host_paged_grid_names_a_page_too_long_to_print() -> None:
    node = _node(
        "DataGrid",
        columns=[{"field": "z", "label": "Z", "kind": {"$type": "Text"}}],
        source={**QUERY, "dependsOn": ["p"]},
        pageStateKey="p",
        pageSize=1,
    )
    rows = Arr([Obj(None, {"z": "a"})])
    assert f"Page {WORDS}<" in _html(node, {"q": rows, "p": {"page": TOO_LONG}})
    assert f"Page {PAST}<" in _html(node, {"q": rows, "p": {"page": PAST}})


def test_a_map_marker_reads_it_as_no_coordinate() -> None:
    node = _node("Map", centreLatitude=1, centreLongitude=1, zoom=3, source=QUERY)
    marker = Obj(None, {"label": "a", "latitude": PAST, "longitude": TOO_LONG})
    assert "a @ (0.0000, 0.0000)" in _html(node, {"q": Arr([marker])})


def _chart(y_fields: list[str], **fields: Any) -> dict[str, Any]:
    return _node("Chart", kind="Line", xField="z", yFields=y_fields, source=QUERY, **fields)


def _rows(*cells: tuple[object, object, bool]) -> dict[str, Any]:
    return {"q": Arr([Obj(None, {"z": z, "n": n, "w": w}) for z, n, w in cells])}  # type: ignore[dict-item]


@BOTH
@pytest.mark.parametrize("y_fields", [["n"], []], ids=["named", "derived"])
def test_a_chart_draws_a_gap_for_it(y_fields: list[str], number: int) -> None:
    held, missing = (_rows(("a", 1, False), ("b", n, False), ("c", 3, False)) for n in (number, math.nan))
    assert _html(_chart(y_fields), held) == _html(_chart(y_fields), missing)


def test_a_chart_names_a_category_by_its_digits_and_a_table_prints_them() -> None:
    assert str(PAST) in _html(_chart(["n"]), _rows((PAST, 1, False)))
    assert WORDS in _html(_chart(["n"]), _rows((TOO_LONG, 1, False)))
    decoded = decode_node(json.dumps(_chart(["n"])))
    assert decoded.ok, decoded
    for number, text in ((PAST, str(PAST)), (TOO_LONG, WORDS)):
        table = render_markdown(decoded.value, _rows(("a", number, False)), MarkdownOptions(charts="table"))
        assert f"| a | {text} |" in table


def test_a_withheld_row_keeps_a_derived_series() -> None:
    held, plain = (_rows(("a", 1, False), ("b", n, True), ("c", 3, False)) for n in (PAST, 2))
    assert _html(_chart([], withheldField="w"), held) == _html(_chart([], withheldField="w"), plain)


# ── what did not move ────────────────────────────────────────────────────────


@BOTH
def test_the_formatter_prints_it_unformatted(number: int) -> None:
    expected = WORDS if number == TOO_LONG else str(number)
    assert format_number({"$type": "Number"}, number) == expected  # type: ignore[arg-type]
    assert format_number(Obj("Percent", {}), number) == expected


@pytest.mark.parametrize(
    ("value", "shown"),
    [(math.inf, "Infinity"), (math.nan, "NaN"), (10**308, str(int(float(10**308)))), (True, "—"), ("7", "—"), (7, "7")],
)
def test_every_other_value_reads_as_it_did(value: object, shown: str) -> None:
    row: Callable[[object], str] = lambda v: _html(_node("LabelValueRow", label="L", value=K), {"k": v})  # noqa: E731
    assert f">{shown}</span>" in row(value)
