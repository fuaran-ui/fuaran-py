"""Phase 3304 — a duration and a relative time show an infinity and NaN by their words, and a bound
grid shows its headings and its formatted cells in email and in markdown as it does in HTML."""

from __future__ import annotations

import json
import math
import re
from typing import Any

import pytest

from fuaran_ui import decode_node
from fuaran_ui.model import Arr, Node, Obj
from fuaran_ui.renderer import (
    project_speech,
    render_email,
    render_html,
    render_markdown,
    speech_plain_text,
)
from fuaran_ui.renderer.bindings import BindingSources, format_duration, format_relative_english

INF = math.inf
WORDS = pytest.mark.parametrize(
    ("value", "words"), [(INF, "Infinity"), (-INF, "-Infinity"), (math.nan, "NaN")], ids=["inf", "-inf", "nan"]
)
STYLES = ["Compact", "Clock", "Long"]


def _decoded(node: dict[str, Any]) -> Node:
    decoded = decode_node(json.dumps(node))
    assert decoded.ok, decoded
    return decoded.value


def _node(tag: str, **fields: Any) -> dict[str, Any]:
    return {"id": "n", "kind": {"$type": tag, **fields}}


# ── the two formats ──────────────────────────────────────────────────────────


@WORDS
@pytest.mark.parametrize("style", STYLES)
@pytest.mark.parametrize("unit", ["Seconds", "Minutes", "Hours"])
def test_a_duration_shows_the_words(unit: str, style: str, value: float, words: str) -> None:
    assert format_duration(unit, style, value) == words


@WORDS
@pytest.mark.parametrize("unit", ["Second", "Minute", "Hour", "Day", "Week", "Month", "Quarter", "Year"])
def test_a_relative_time_shows_the_words(unit: str, value: float, words: str) -> None:
    assert format_relative_english(unit, value) == words


@pytest.mark.parametrize("style", STYLES)
@pytest.mark.parametrize("unit", ["Minutes", "Hours"])
def test_a_duration_whose_seconds_pass_the_range_of_a_float_is_an_infinity(unit: str, style: str) -> None:
    assert format_duration(unit, style, 1e308) == "Infinity"
    assert format_duration(unit, style, -1e308) == "-Infinity"


@pytest.mark.parametrize(("number", "words"), [(10**5000, "Infinity"), (-(10**5000), "-Infinity")], ids=["+", "-"])
def test_a_whole_number_too_long_to_print_is_an_infinity(number: int, words: str) -> None:
    assert format_duration("Seconds", "Clock", number) == words
    assert format_relative_english("Day", number) == words


def test_a_finite_value_keeps_its_digits() -> None:
    assert format_duration("Seconds", "Compact", 2**31) == "596523h 14m"
    assert format_duration("Seconds", "Clock", 2**33) == "2386092:56:32"
    assert format_duration("Hours", "Long", -(10**10)) == "-10000000000 hours"
    assert format_duration("Seconds", "Clock", 1e308) == f"{int(1e308) // 3600}:{int(1e308) % 3600 // 60:02d}:56"
    assert format_duration("Seconds", "Long", -0.4) == "0 minutes"
    assert format_relative_english("Day", 2**31) == "in 2147483648 days"
    assert format_relative_english("Day", -1e308) == f"{int(1e308)} days ago"
    assert format_relative_english("Day", 10**400) == f"in {10**400} days"
    assert format_relative_english("Second", 5e-324) == "this second"


DURATION = {"$type": "Duration", "unit": "Hours", "style": "Clock"}
RELATIVE = {"$type": "RelativeTime", "unit": "Day"}


def _outputs(node: dict[str, Any], sources: Any = None) -> dict[str, str]:
    """The words of each output, its markup dropped."""
    tree = _decoded(node)
    script, _ = project_speech(tree, sources)
    return {
        "html": re.sub(r"<[^>]*>", " ", render_html(tree, sources)),
        "markdown": render_markdown(tree, sources),
        "email": re.sub(r"<[^>]*>", " ", render_email(tree, sources)),
        "speech": speech_plain_text(script),
    }


@pytest.mark.parametrize("output", ["html", "markdown", "email", "speech"])
@pytest.mark.parametrize("fmt", [DURATION, RELATIVE], ids=["Duration", "RelativeTime"])
@WORDS
def test_a_metric_in_a_document_shows_the_words(fmt: dict[str, Any], value: float, words: str, output: str) -> None:
    node = _node("Metric", label="L", value={"$type": "Static", "value": words}, format=fmt)
    shown = _outputs(node)[output]
    assert words in shown.replace("negative infinity", "-Infinity")
    assert not re.search(r"\bin Inf|ago|days", shown)


@pytest.mark.parametrize("output", ["html", "markdown", "email", "speech"])
@pytest.mark.parametrize(
    "fmt",
    [DURATION, RELATIVE, {"$type": "Since"}, {"$type": "Since", "unit": "Day"}],
    ids=["Duration", "RelativeTime", "Since", "Since Day"],
)
@WORDS
def test_a_format_binding_shows_the_words(fmt: dict[str, Any], value: float, words: str, output: str) -> None:
    source = {"$type": "State", "key": "k"}
    bound = {"$type": "Format", "source": source, "format": fmt, "locale": {"$type": "Ambient"}}
    node = _node("Text", text={"$type": "Bound", "binding": bound})
    sources = BindingSources({"k": value}, now="2026-12-29T00:00:00Z")
    assert _outputs(node, sources)[output].replace("\\-", "-").split() == [words]


# ── bound grids ──────────────────────────────────────────────────────────────

GBP = {"$type": "Currency", "code": "GBP"}
COMPACT = {"$type": "Duration", "unit": "Seconds", "style": "Compact"}
QUERY = {"$type": "Query", "name": "q"}


def _column(field: str, label: str | None, fmt: dict[str, Any] | None = None) -> dict[str, Any]:
    column: dict[str, Any] = {"field": field, "kind": {"$type": "Text"}}
    if label is not None:
        column["label"] = label
    if fmt is not None:
        column["format"] = fmt
    return column


COLUMNS = [
    _column("a", "Name"),
    _column("q", "Qty"),
    _column("m", "Cost", GBP),
    _column("b", "Ok"),
    _column("d", "Took", COMPACT),
]
ROWS = [
    {"a": "x", "q": 7, "m": 1234.5, "b": True, "d": 90},
    {"q": 2.5, "b": False, "d": 3661},
]


def _grid(columns: list[dict[str, Any]], rows: list[dict[str, Any]]) -> tuple[Node, dict[str, Any]]:
    return _decoded(_node("DataGrid", columns=columns, source=QUERY)), {"q": Arr([Obj(None, r) for r in rows])}


def _cells(html: str, tag: str) -> list[str]:
    """The text of each such cell of the grid's own table, which is the innermost one."""
    html = html[html.rindex("<table") :]
    return [re.sub(r"<[^>]*>", "", c) for c in re.findall(rf"<{tag}\b[^>]*>(.*?)</{tag}>", html, re.S)]


def test_an_email_grid_shows_the_headings_and_cells_its_html_shows() -> None:
    grid, sources = _grid(COLUMNS, ROWS)
    email, html = render_email(grid, sources), render_html(grid, sources)
    assert _cells(email, "th") == _cells(html, "th") == ["Name", "Qty", "Cost", "Ok", "Took"]
    assert _cells(email, "td") == _cells(html, "td")
    assert _cells(email, "td") == ["x", "7", "GBP 1234.50", "true", "1m 30s", "", "2.5", "", "false", "1h 1m"]


def test_a_markdown_grid_shows_its_headings_and_its_formatted_cells() -> None:
    grid, sources = _grid(COLUMNS, ROWS)
    assert render_markdown(grid, sources).splitlines() == [
        "| Name | Qty | Cost | Ok | Took |",
        "| --- | --- | --- | --- | --- |",
        "| x | 7 | GBP 1234.50 | true | 1m 30s |",
        "|  | 2.5 |  | false | 1h 1m |",
    ]


@pytest.mark.parametrize("fmt", [DURATION, RELATIVE], ids=["Duration", "RelativeTime"])
@WORDS
def test_a_grid_cell_shows_the_words(fmt: dict[str, Any], value: float, words: str) -> None:
    grid, sources = _grid([_column("v", "V", fmt)], [{"v": value}])
    assert _cells(render_html(grid, sources), "td") == [words]
    assert _cells(render_email(grid, sources), "td") == [words]
    assert render_markdown(grid, sources).splitlines()[-1] == f"| {words} |"


def test_a_column_with_no_label_has_an_empty_heading() -> None:
    grid, sources = _grid([_column("q", None), _column("a", "Name")], ROWS[:1])
    assert _cells(render_email(grid, sources), "th") == ["", "Name"]
    assert render_markdown(grid, sources).splitlines()[0] == "|  | Name |"


def test_headings_and_formatted_cells_are_escaped() -> None:
    grid, sources = _grid([_column("a", "A|<b>", GBP)], [{"a": "x|<i>"}])
    email = render_email(grid, sources)
    assert "A|&lt;b&gt;" in email and "x|&lt;i&gt;" in email
    assert render_markdown(grid, sources).splitlines()[::2] == [r"| A&#124;\<b> |", r"| x&#124;\<i> |"]


def test_a_markdown_cell_in_a_column_with_no_format_keeps_its_text() -> None:
    """A list has no text in a markdown cell, and the column's format is what asks for the HTML cell's."""
    grid, sources = _grid([_column("v", "V"), _column("a", "A")], [{"v": Arr([1, 2]), "a": "x"}])
    assert render_markdown(grid, sources).splitlines()[-1] == "|  | x |"
